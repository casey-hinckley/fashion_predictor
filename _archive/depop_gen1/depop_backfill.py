import re
import os
import time
import json
import numpy as np
import requests
from collections import defaultdict
from datetime import datetime, timezone

CDX = "http://web.archive.org/cdx/search/cdx"
WB = "http://web.archive.org/web"
UA = {"User-Agent": "depop-backfill-research/0.1"}


def _get(url, params=None, tries=4, backoff=2.0, timeout=(10, 45)):
    """timeout is a (connect, read) tuple, not a scalar: a bare number caps
    each socket read but not the whole call, so a server trickling bytes can
    hang forever (this stalled a crawl for ~24h). The tuple bounds connect and
    between-read gaps, so a call can't exceed ~tries * read_timeout."""
    wait = backoff
    n = 0
    while n < tries:
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 503):
                time.sleep(wait)
                wait *= 2
                n += 1
                continue
            return r
        except requests.RequestException:
            time.sleep(wait)
            wait *= 2
            n += 1
    return None


# --- CDX index ---

def _cdx_rows(r):
    """Parse a CDX json response into row dicts. Wayback intermittently serves
    a 200 with an HTML throttle/error body instead of JSON; treat any
    unparseable or empty response as no rows so one bad call can't kill a
    long crawl."""
    if r is None or not r.text.strip():
        return []
    try:
        rows = r.json()
    except ValueError:
        return []
    if not rows:
        return []
    head, *data = rows
    return [dict(zip(head, row)) for row in data]


def enumerate_listings(from_ts=None, to_ts=None, limit=20000):
    """One row per distinct captured product URL (collapse on urlkey)."""
    params = {
        "url": "depop.com/products/*",
        "output": "json",
        "fl": "urlkey,original,timestamp,statuscode,digest",
        "filter": "statuscode:200",
        "collapse": "urlkey",
        "limit": limit,
    }
    if from_ts:
        params["from"] = from_ts
    if to_ts:
        params["to"] = to_ts
    return _cdx_rows(_get(CDX, params))


def enumerate_by_year(start=2014, end=None, limit=50000):
    """Window the prefix query by year to get past CDX single-call caps."""
    end = end or datetime.now(timezone.utc).year
    out = []
    y = start
    while y <= end:
        rows = enumerate_listings(from_ts=str(y), to_ts=str(y), limit=limit)
        for row in rows:
            row["year"] = y
        out.extend(rows)
        time.sleep(1.0)
        y += 1
    return out


def find_transitions(original_url):
    """All content-distinct captures of one URL (collapse on digest).
    Adjacent digest changes bracket when the page content changed -
    e.g. an onsale -> sold flip, if both states were captured."""
    params = {
        "url": original_url,
        "output": "json",
        "fl": "timestamp,statuscode,digest,length",
        "collapse": "digest",
    }
    return _cdx_rows(_get(CDX, params))


# --- archived page fetch + parse ---

def fetch_archived_html(original_url, timestamp, tries=2, timeout=(8, 20)):
    """Raw archived response (id_ = unmodified, no Wayback rewriting).

    Defaults are tuned for bulk fetching: fail fast rather than tie up a worker.
    Wayback occasionally stalls a response for tens of seconds; a long read
    timeout x4 retries let one bad URL block a worker for minutes and tanked
    throughput to 0.29/s. A short read timeout and 2 tries skip a stuck page
    quickly - dropping a few of 5000/year is harmless and re-runnable."""
    r = _get(f"{WB}/{timestamp}id_/{original_url}", tries=tries, timeout=timeout)
    if r is None or r.status_code != 200:
        return None
    return r.text


_PID = re.compile(r"depop://product/(\d+)")
_PID_FALLBACK = re.compile(r"productId=(\d+)")
_BRAND = re.compile(r"brandIds?=(\d+)")
_SELLER = re.compile(r"Sold by @([^\s\"<]+)")
_SELLER_FALLBACK = re.compile(r"depop\.com/([^/?\"]+)/\?[^\"]*productId=")
_OG = re.compile(r'<meta[^>]+(?:property|name)="og:([^"]+)"[^>]+content="([^"]*)"', re.I)
# Groups: (full_url, account_id, photo_id) — P0.jpg = one canonical size per photo.
# CDN timeline: cloudfront (~2019-2020) → pictures.depop.com (2021) →
# media-pictures.depop.com (late 2021) → media-photos.depop.com (2022+).
# The cloudfront era's hash segment is a mixed-case nanoid, not hex, and its
# own account_id path segment (428567-style) differs from the seller's - so
# it's scoped via og:image account_id like the others. Found via a 7.4k-page
# no_image spike across the full crawl (25% of the corpus); the earlier
# small spot-check (3 pages, all 2024-2025) never hit this era.
# repop_<orig_listing>_<ts>/ inserts an extra path segment for a relisted
# item; optional group keeps account_id/photo_id captures in the same slots.
# Hash segment charset: originally assumed lowercase-hex ([0-9a-f]); a
# no_image spot-check found pictures.depop.com hashes that are mixed-case
# alphanumeric nanoids (e.g. "UXqHnR3ADb"), same as the cloudfront era. Hex
# is a subset of alphanumeric, so broadening can only gain matches.
# Bucket letter prefix: "b" throughout, but late-2025 captures switched to
# "r" (e.g. r1/28268256/...) - both confirmed present across the corpus.
_PHOTO_NEW  = re.compile(r'(https?://media-photos\.depop\.com/[br]\d+/(\d+)/(?:repop_\d+_\d+/)?(\d+)_[0-9A-Za-z]+/P0\.jpg)')
_PHOTO_MID  = re.compile(r'(https?://media-pictures\.depop\.com/b\d+/(\d+)/(\d+)_[0-9A-Za-z]+/P0\.jpg)')
_PHOTO_OLD  = re.compile(r'(https?://pictures\.depop\.com/b\d+/(\d+)/(\d+)_[0-9A-Za-z]+/P0\.jpg)')
_PHOTO_CF   = re.compile(r'(https?://d2h1pu99sxkfvn\.cloudfront\.net/b\d+/(\d+)/(\d+)_[0-9A-Za-z]+/P0\.jpg)')
_HASH = re.compile(r"#(\w+)")
# present only on older / fuller captures:
_NEXT = re.compile(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_PRICE = re.compile(r'"price[^"]*"\s*:\s*"?([\d.]+)"?', re.I)
_STATUS = re.compile(r'"(?:status|state)"\s*:\s*"([A-Z_]+)"')
# "Listed X ago" element - present across both site builds (2020-2025+ verified).
_TIME_TAG = re.compile(r'<time[^>]*dateTime="([^"]+)"')
# schema.org block - only present on the 2025+ site rebuild, which dropped
# __NEXT_DATA__'s Redux state.
_JSONLD = re.compile(r'<script[^>]*data-testid="meta__jsonLd"[^>]*>(.*?)</script>', re.S)
# rendered attribute chip ("Size L") - testid renamed productAttributes ->
# productPrimaryAttributes in the 2025+ rebuild; matches either.
_ATTR_SIZE = re.compile(r'data-testid="product(?:Primary)?Attributes"[^>]*>\s*<p[^>]*>([^<]+)</p>')


def _names_from(items):
    """Normalize a Redux 'sizes'/'colour' list to clean name strings. Shape
    varies across capture eras: entries can be plain strings (early 2020s
    colour), dicts with a string name (2022+), or dicts whose name is itself
    a locale map like {"en": "UK 10", "it": "UK 10"} (early 2020s sizes).
    Found via a wave of parse_failed rows across the full crawl; the earlier
    small spot-check (3 pages, 2024-2025 only) never hit these shapes."""
    out = []
    for item in items or []:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str):
                out.append(name)
            elif isinstance(name, dict):
                out.append(name.get("en") or next(iter(name.values()), None))
    return [n for n in out if n]


def _extract_photos(pattern, html, account_id_filter=None, seen=None, wb_wrap=None):
    """Return de-duped photo URLs from html matching pattern.
    Filters to account_id_filter when provided; skips photo_ids already in seen."""
    if seen is None:
        seen = set()
    urls = []
    for m in pattern.finditer(html):
        full_url, acct, pid_str = m.group(1), m.group(2), m.group(3)
        if account_id_filter and acct != account_id_filter:
            continue
        if pid_str in seen:
            continue
        seen.add(pid_str)
        urls.append(f"{wb_wrap}{full_url}" if wb_wrap else full_url)
    return urls, seen


def parse_listing(html, timestamp=None):
    og = {k.lower(): v for k, v in _OG.findall(html)}
    pid = _PID.search(html) or _PID_FALLBACK.search(html)
    brand = _BRAND.search(html)
    seller = _SELLER.search(html) or _SELLER_FALLBACK.search(html)
    desc = og.get("description", "")
    title = og.get("title", "").replace(" | Depop", "").strip() or None

    # Scope to this listing's seller account using og:image account_id
    og_img = og.get("image", "")
    acct_m = (_PHOTO_NEW.search(og_img) or _PHOTO_MID.search(og_img)
              or _PHOTO_OLD.search(og_img) or _PHOTO_CF.search(og_img))
    account_id = acct_m.group(2) if acct_m else None

    seen = set()
    wb = f"{WB}/{timestamp}id_/" if timestamp else None
    new_urls,  seen = _extract_photos(_PHOTO_NEW, html, account_id, seen)
    mid_urls,  seen = _extract_photos(_PHOTO_MID, html, account_id, seen)
    old_urls,  seen = _extract_photos(_PHOTO_OLD, html, account_id, seen, wb_wrap=wb)
    cf_urls,   seen = _extract_photos(_PHOTO_CF, html, account_id, seen, wb_wrap=wb)
    photo_urls = new_urls + mid_urls + old_urls + cf_urls

    out = {
        "product_id": int(pid.group(1)) if pid else None,
        "seller": seller.group(1) if seller else None,
        "brand_id": int(brand.group(1)) if brand else None,
        "title": title,
        "hashtags": _HASH.findall(desc),
        "image_count": len(photo_urls),
        "photo_urls": photo_urls,
        "og_url": og.get("url"),
        "price": None,
        "status": None,
        "post_date": None,
        "description": None,
        "size": None,
        "colour": None,
        "seller_id": None,
        "seller_reviews_rating": None,
        "seller_reviews_total": None,
        "seller_items_sold": None,
        "seller_last_seen": None,
    }

    t = _TIME_TAG.search(html)
    out["post_date"] = t.group(1) if t else None

    # price / status are client-rendered on current Depop; only older
    # captures (or ones that archived __NEXT_DATA__) carry them.
    blob = _NEXT.search(html)
    src = blob.group(1) if blob else html
    p = _PRICE.search(src)
    s = _STATUS.search(src)
    out["price"] = float(p.group(1)) if p else None
    out["status"] = s.group(1) if s else None

    # Structured product object: only present on the pre-2025 site build
    # (Redux state embedded in __NEXT_DATA__). Carries seller review stats
    # that have no fallback on newer captures.
    product = None
    if blob:
        try:
            product = (json.loads(blob.group(1))["props"]["initialReduxState"]
                       ["product"]["product"])
        except (json.JSONDecodeError, KeyError, TypeError):
            product = None

    if product:
        out["description"] = product.get("description") or out["description"]
        out["size"] = ", ".join(_names_from(product.get("sizes"))) or None
        out["colour"] = ", ".join(_names_from(product.get("colour"))) or None
        sellr = product.get("seller") or {}
        out["seller_id"] = sellr.get("id")
        out["seller_reviews_rating"] = sellr.get("reviewsRating")
        out["seller_reviews_total"] = sellr.get("reviewsTotal")
        out["seller_items_sold"] = sellr.get("itemsSold")
        out["seller_last_seen"] = sellr.get("lastSeen")
    else:
        # 2025+ rebuild: no Redux state on the page. description/price come
        # from the JSON-LD block; size from the rendered attribute chip.
        # Seller review stats are genuinely gone from this capture era -
        # fetched client-side now, not embedded in the archived HTML.
        ld = _JSONLD.search(html)
        if ld:
            try:
                ldj = json.loads(ld.group(1))
                out["description"] = ldj.get("description") or out["description"]
                offers = ldj.get("offers") or {}
                if out["price"] is None and offers.get("price"):
                    out["price"] = float(offers["price"])
                # schema.org URL like ".../InStock" or ".../SoldOut" - take
                # the enum tail as the status equivalent for this era.
                avail = offers.get("availability")
                if out["status"] is None and avail:
                    out["status"] = avail.rsplit("/", 1)[-1]
            except json.JSONDecodeError:
                pass
        attr = _ATTR_SIZE.search(html)
        if attr:
            text = attr.group(1).strip()
            out["size"] = text[5:].strip() if text.lower().startswith("size ") else text
        # numeric seller id lives in the RSC payload as
        # \"id\":123,\"username\":\"name\" (quotes escaped inside script
        # strings) - anchor on the username we already parsed so we don't
        # pick up some other user object on the page.
        if out["seller"]:
            sid = re.search(
                r'\\?"id\\?":(\d+),\\?"username\\?":\\?"'
                + re.escape(out["seller"]) + r'\\?"', html)
            out["seller_id"] = int(sid.group(1)) if sid else None

    return out


def download_images(parsed, out_dir, sleep=0.3):
    """Fetch and save all photo_urls from a parsed listing. Returns list of saved paths."""
    os.makedirs(out_dir, exist_ok=True)
    saved = []
    pid = parsed.get("product_id") or "unknown"
    for i, url in enumerate(parsed.get("photo_urls", [])):
        r = _get(url, timeout=20)
        if r is None or r.status_code != 200:
            continue
        ct = r.headers.get("content-type", "")
        ext = "jpg" if "jpeg" in ct else ("png" if "png" in ct else "bin")
        fpath = os.path.join(out_dir, f"{pid}_p{i+1}.{ext}")
        with open(fpath, "wb") as f:
            f.write(r.content)
        saved.append(fpath)
        time.sleep(sleep)
    return saved


# --- id -> date calibration (same idea as Poshmark ObjectId decode) ---

def calibrate(pairs):
    """pairs: list of (product_id, created_at datetime). Returns estimator.
    Monotone interpolation; clamps outside the observed id range, where
    estimates are unreliable - widen the calibration set to cover it."""
    pairs = sorted(pairs)
    ids = np.array([float(p) for p, _ in pairs])
    secs = np.array([d.astimezone(timezone.utc).timestamp() for _, d in pairs])

    def estimate(pid):
        t = float(np.interp(float(pid), ids, secs))
        return datetime.fromtimestamp(t, tz=timezone.utc)

    return estimate


def calibration_residuals(pairs, estimator):
    """Leave-in fit error in days, to sanity-check monotonicity."""
    err = []
    for pid, d in pairs:
        pred = estimator(pid)
        err.append(abs((pred - d.astimezone(timezone.utc)).total_seconds()) / 86400.0)
    err = np.array(err)
    return {"median_days": float(np.median(err)), "max_days": float(np.max(err))}


# --- coverage probe: how much survives per capture era ---

def coverage_probe(rows, per_year=20, sleep=1.0):
    """Sample captures per year, fetch + parse, report the fraction that
    yield each field. Tells you whether older eras carry price/status
    before you commit to a full crawl."""
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["timestamp"][:4]].append(r)

    report = {}
    track = ["product_id", "seller", "brand_id", "title", "price", "status"]
    for year in sorted(buckets):
        sample = buckets[year][:per_year]
        hits = defaultdict(int)
        n = 0
        for r in sample:
            html = fetch_archived_html(r["original"], r["timestamp"])
            if html is None:
                continue
            n += 1
            d = parse_listing(html)
            for k in track:
                if d.get(k):
                    hits[k] += 1
            time.sleep(sleep)
        report[year] = {"n": n}
        if n:
            for k in track:
                report[year][k] = round(hits[k] / n, 3)
    return report


# --- volume counting (distinct captured listings per year) ---

def _count_window(from_ts, to_ts, limit=150000):
    """Distinct captured product URLs in a time window, plus a capped flag.
    Text output avoids JSON truncation on large result sets."""
    params = {
        "url": "depop.com/products/*",
        "output": "text",
        "fl": "urlkey",
        "filter": "statuscode:200",
        "collapse": "urlkey",
        "limit": limit,
        "from": from_ts,
        "to": to_ts,
    }
    r = _get(CDX, params)
    if r is None or not r.text.strip():
        return 0, False
    n = len([l for l in r.text.splitlines() if l.strip()])
    return n, n >= limit


def volume_by_year(years, limit=150000, sleep=1.0):
    """Count distinct captured listings per year. If a year hits the cap,
    re-count it month by month and sum, so dense years aren't truncated."""
    out = {}
    for y in years:
        n, capped = _count_window(str(y), str(y), limit)
        if not capped:
            out[y] = {"distinct_listings": n, "method": "year"}
            time.sleep(sleep)
            continue
        total = 0
        warnings = []
        m = 1
        while m <= 12:
            cn, ccap = _count_window(f"{y}{m:02d}01", f"{y}{m:02d}31", limit)
            total += cn
            if ccap:
                warnings.append(f"{y}-{m:02d} still capped, drop to weekly")
            time.sleep(sleep)
            m += 1
        out[y] = {"distinct_listings": total, "method": "monthly", "warnings": warnings}
    return out


if __name__ == "__main__":
    vol = volume_by_year([2021, 2022, 2023, 2024, 2025, 2026])
    print(json.dumps(vol, indent=2))
