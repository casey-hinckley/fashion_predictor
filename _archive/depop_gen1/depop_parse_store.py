"""Parse stored Depop listing pages into a DuckDB table.

Flow: walk pages_dir -> parse_listing() per page -> dedup on listing_id ->
batch insert into sizeo.duckdb -> audit log (ok / parse_failed / no_image).
Parse only: values go in as the page carries them, no cleaning.

Page files are named {capture_ts}__{slug}.html so the original URL is
recoverable from the filename (https://www.depop.com/products/{slug}/).
"""

import os
import re
import glob
import duckdb
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from depop_backfill import fetch_archived_html, parse_listing

HERE = os.path.dirname(os.path.abspath(__file__))
PAGES_DIR = os.path.join(HERE, "pages")
IMAGES_DIR = os.path.join(HERE, "test_images")
DB_PATH = os.path.join(HERE, "sizeo.duckdb")
AUDIT_LOG = os.path.join(HERE, "parse_audit.log")

_HASH = re.compile(r"#(\w+)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    listing_id            TEXT PRIMARY KEY,
    listed_at             TIMESTAMP,
    capture_date          TIMESTAMP,
    description           TEXT,
    hashtags              TEXT[],
    size                  TEXT,
    price                 DOUBLE,
    sold_status           TEXT,
    seller_id             BIGINT,
    seller_name           TEXT,
    seller_reviews_rating DOUBLE,
    seller_reviews_total  INTEGER,
    seller_items_sold     INTEGER,
    seller_last_seen      TIMESTAMP,
    image_urls            TEXT[],
    image_paths           TEXT[]
);
"""

INSERT = """
INSERT INTO listings VALUES
($listing_id,$listed_at,$capture_date,$description,$hashtags,$size,
 $price,$sold_status,$seller_id,$seller_name,$seller_reviews_rating,
 $seller_reviews_total,$seller_items_sold,$seller_last_seen,
 $image_urls,$image_paths)
ON CONFLICT (listing_id) DO NOTHING
"""


# --- page store ---

def _page_path(row, pages_dir):
    slug = row["original"].rstrip("/").rsplit("/", 1)[-1]
    return os.path.join(pages_dir, f"{row['timestamp']}__{slug}.html")


def _fetch_one(row, pages_dir):
    """Fetch + save one page. Returns (path, status) where status is
    'saved', 'cached' (already on disk), or 'missing' (fetch failed)."""
    fpath = _page_path(row, pages_dir)
    if os.path.exists(fpath):
        return fpath, "cached"
    html = fetch_archived_html(row["original"], row["timestamp"])
    if html is None:
        return fpath, "missing"
    tmp = f"{fpath}.part"  # write-then-rename so a killed run leaves no half file
    with open(tmp, "w") as f:
        f.write(html)
    os.replace(tmp, fpath)
    return fpath, "saved"


def store_pages(cdx_rows, pages_dir=PAGES_DIR, workers=6):
    """Fetch archived HTML for CDX rows into pages_dir, concurrently.

    Skips files already on disk, so re-runs resume where they left off.
    `workers` bounds concurrency against web.archive.org - keep it modest
    (~6); _get() already backs off on 429/503, but the pool size is the real
    politeness throttle. Bumping it much higher risks IP throttling that ends
    up slower overall."""
    os.makedirs(pages_dir, exist_ok=True)
    saved = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(_fetch_one, r, pages_dir): r for r in cdx_rows}
        for fut in as_completed(futures):
            fpath, status = fut.result()
            if status != "missing":
                saved.append(fpath)
    return saved


def walk_pages(pages_dir=PAGES_DIR):
    """Yield (path, capture_ts, original_url) for every stored page."""
    for fpath in sorted(glob.glob(os.path.join(pages_dir, "*.html"))):
        name = os.path.basename(fpath)[:-len(".html")]
        capture_ts, _, slug = name.partition("__")
        yield fpath, capture_ts, f"https://www.depop.com/products/{slug}/"


# --- row building ---

def _ts(iso_str):
    """Naive UTC datetime - DuckDB TIMESTAMP is tz-naive and silently
    localizes tz-aware inputs, so strip the tz after normalizing to UTC."""
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return None


def _capture_ts(ts14):
    """Wayback timestamps are already UTC; keep naive."""
    try:
        return datetime.strptime(ts14, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _image_paths(product_id, images_dir=IMAGES_DIR):
    """Local files saved by download_images() ({pid}_p{n}.jpg), page order."""
    if not product_id:
        return []
    hits = glob.glob(os.path.join(images_dir, "**", f"{product_id}_p*.*"),
                     recursive=True)
    return sorted(hits, key=lambda p: int(re.search(r"_p(\d+)\.", p).group(1)))


def page_to_row(html, capture_ts, original_url):
    d = parse_listing(html, capture_ts)
    desc = d.get("description") or ""
    return {
        "listing_id": original_url,
        "listed_at": _ts(d.get("post_date")),
        "capture_date": _capture_ts(capture_ts),
        "description": d.get("description"),
        "hashtags": _HASH.findall(desc),
        "size": d.get("size"),
        "price": d.get("price"),
        "sold_status": d.get("status"),
        "seller_id": d.get("seller_id"),
        "seller_name": d.get("seller"),
        "seller_reviews_rating": d.get("seller_reviews_rating"),
        "seller_reviews_total": d.get("seller_reviews_total"),
        "seller_items_sold": d.get("seller_items_sold"),
        "seller_last_seen": _ts(d.get("seller_last_seen")),
        "image_urls": d.get("photo_urls") or [],
        "image_paths": _image_paths(d.get("product_id")),
    }


# --- pipeline ---

def run(pages_dir=PAGES_DIR, db_path=DB_PATH, audit_log=AUDIT_LOG,
        batch_size=100):
    con = duckdb.connect(db_path)
    con.execute(SCHEMA)

    seen_ids = set()
    batch = []
    counts = {"ok": 0, "parse_failed": 0, "no_image": 0, "dup_skipped": 0}

    def flush():
        if batch:
            con.executemany(INSERT, batch)
            batch.clear()

    with open(audit_log, "a") as log:
        log.write(f"# run {datetime.now(timezone.utc).isoformat()}\n")
        for fpath, capture_ts, url in walk_pages(pages_dir):
            fname = os.path.basename(fpath)
            if url in seen_ids:
                counts["dup_skipped"] += 1
                log.write(f"dup_skipped\t{fname}\n")
                continue
            seen_ids.add(url)
            try:
                with open(fpath) as f:
                    html = f.read()
                row = page_to_row(html, capture_ts, url)
            except Exception as e:
                counts["parse_failed"] += 1
                log.write(f"parse_failed\t{fname}\t{e}\n")
                continue
            # a listing page with no listing id or date never parsed properly
            if row["listed_at"] is None and row["description"] is None:
                counts["parse_failed"] += 1
                log.write(f"parse_failed\t{fname}\tno fields extracted\n")
                continue
            status = "ok" if row["image_urls"] else "no_image"
            counts[status] += 1
            log.write(f"{status}\t{fname}\n")
            batch.append(row)
            if len(batch) >= batch_size:
                flush()
        flush()
    con.close()
    return counts


if __name__ == "__main__":
    print(run())
