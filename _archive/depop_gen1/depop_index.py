"""Cache the Wayback CDX index per year to disk once, then sample offline.

Why this exists: every live CDX query risks throttling, and our earlier
windowed samplers fired ~200 requests/year (4 enum retries x 4 http retries x
12 months) - which is what got us throttled into empty responses. This makes
ONE enumerate call per year, writes (original, timestamp) to
index/depop_YYYY.jsonl, and never queries CDX again. All sampling reads the
cached file: offline, instant, unthrottleable.

Capped years (2022, 2025 hit the 150k ceiling) come back alphabetically
truncated, but bucketed by capture week they still span the whole year, so
even-weekly sampling holds.
"""

import os
import json
import time

from depop_backfill import enumerate_listings, _get, CDX

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_DIR = os.path.join(HERE, "index")


def index_path(year):
    return os.path.join(INDEX_DIR, f"depop_{year}.jsonl")


def _count_lines(path):
    with open(path) as f:
        return sum(1 for _ in f)


def build_year_index(year, limit=150000, tries=5, base_wait=5.0, force=False):
    """One CDX call -> local jsonl. Idempotent: returns the cached count
    immediately if the file already exists (unless force). Returns row count,
    or 0 if every retry came back empty (CDX throttling - try later)."""
    os.makedirs(INDEX_DIR, exist_ok=True)
    path = index_path(year)
    if os.path.exists(path) and os.path.getsize(path) > 0 and not force:
        return _count_lines(path)

    wait = base_wait
    for _ in range(tries):
        rows = enumerate_listings(from_ts=str(year), to_ts=str(year), limit=limit)
        if rows:
            tmp = path + ".part"
            with open(tmp, "w") as f:
                for r in rows:
                    f.write(json.dumps({"u": r["original"],
                                        "t": r["timestamp"]}) + "\n")
            os.replace(tmp, path)
            return len(rows)
        time.sleep(wait)
        wait *= 1.6
    return 0


def build_year_index_full(year, page_limit=50000, sleep=15.0, max_pages=40):
    """Complete index for a year that exceeds the 150k single-call cap, via
    CDX resumeKey pagination: each call picks up exactly where the last
    stopped, so no alphabetical truncation. Writes/updates index/depop_YYYY
    .jsonl. Generous sleep between pages - don't run while the page crawl is
    active; the shared IP budget goes to page fetching.

    JSON + showResumeKey format: [...rows..., [], ["<key>"]] when more
    results remain; no trailing key on the final page."""
    os.makedirs(INDEX_DIR, exist_ok=True)
    path = index_path(year)
    seen, out = set(), []
    resume_key = None

    for _ in range(max_pages):
        params = {
            "url": "depop.com/products/*",
            "output": "json",
            "fl": "urlkey,original,timestamp,statuscode,digest",
            "filter": "statuscode:200",
            "collapse": "urlkey",
            "limit": page_limit,
            "from": str(year), "to": str(year),
            "showResumeKey": "true",
        }
        if resume_key:
            params["resumeKey"] = resume_key
        r = _get(CDX, params)
        try:
            rows = r.json() if r is not None and r.text.strip() else []
        except ValueError:
            rows = []
        if not rows:
            break

        resume_key = None
        if len(rows) >= 2 and rows[-2] == [] and len(rows[-1]) == 1:
            resume_key = rows[-1][0]
            rows = rows[:-2]

        head, *data = rows
        for row in data:
            d = dict(zip(head, row))
            if d["original"] not in seen:
                seen.add(d["original"])
                out.append(d)

        if not resume_key:
            break
        time.sleep(sleep)

    if out:
        tmp = path + ".part"
        with open(tmp, "w") as f:
            for d in out:
                f.write(json.dumps({"u": d["original"], "t": d["timestamp"]}) + "\n")
        os.replace(tmp, path)
    return len(out)


def load_year_index(year):
    """Cached rows as [{'original', 'timestamp'}], or [] if not built yet."""
    path = index_path(year)
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            d = json.loads(line)
            out.append({"original": d["u"], "timestamp": d["t"], "year": None})
    return out


if __name__ == "__main__":
    import sys
    yrs = [int(a) for a in sys.argv[1:]] or [2020, 2021, 2022, 2023, 2024, 2025]
    for y in yrs:
        n = build_year_index(y)
        state = "cached" if os.path.exists(index_path(y)) else "FAILED"
        print(f"{y}: {n} rows ({state})", flush=True)
        time.sleep(2.0)
