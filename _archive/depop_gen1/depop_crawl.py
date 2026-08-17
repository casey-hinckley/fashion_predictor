"""Depop backfill crawl: cached index -> even sample -> paced fetch -> DuckDB.

Sampling: reads the local per-year CDX index (build once with depop_index.py),
buckets by capture week, and water-fills to ~target/year for smooth temporal
coverage. Fully offline - no CDX calls at crawl time.

The sampling axis is the Wayback *capture* week (all we know before fetching).
The true listing date (listed_at) is recovered from each page during parsing;
if even spacing by listed_at is needed, resample from the DB afterward.

Fetching: single-worker paced state machine (see depop_fetch.py) - Wayback's
per-IP ceiling makes concurrency counterproductive; ~30k pages is a 35-40h
job that survives interruption. Kill and re-run any time: pages already on
disk are skipped, and the parse step upserts with ON CONFLICT DO NOTHING.
Progress goes to crawl_progress.log.

Usage:
    python3 depop_crawl.py 2020 2025 5000        # 5000/year, evenly spread
    python3 depop_crawl.py 2023 2023 5000 dry    # sample+report only, no fetch
"""

import os
import re
import sys
import random
from collections import Counter
from datetime import datetime, timezone

# listing slugs are "username-title-words"; anything with query/equals chars
# is a category or root page the wildcard swept in
_SLUG_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

from depop_index import load_year_index
from depop_fetch import fetch_paced
from depop_parse_store import run, PAGES_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRESS_LOG = os.path.join(HERE, "crawl_progress.log")


def log(msg):
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    with open(PROGRESS_LOG, "a") as f:
        f.write(line + "\n")


def _iso_week(ts14):
    return datetime.strptime(ts14[:8], "%Y%m%d").isocalendar()[1]


def _waterfill(buckets, target, rng):
    """Allocate `target` picks across week buckets as evenly as possible:
    sparse weeks contribute all they have, their deficit flows to richer weeks.
    Result sums to min(target, total available) with the flattest distribution
    the data allows."""
    picked, remaining = [], target
    weeks = sorted(buckets, key=lambda w: len(buckets[w]))  # scarcest first
    for i, wk in enumerate(weeks):
        quota = remaining // (len(weeks) - i)   # re-divided each step
        rows = buckets[wk][:]
        rng.shuffle(rows)
        take = rows[:max(quota, 0)]
        picked.extend(take)
        remaining -= len(take)
    return picked


def sample_year_evenly(year, target=5000, seed=0):
    """~target rows for the year, spread as evenly as possible over ISO weeks.
    Reads the cached local index (build via depop_index.py) - no network - then
    buckets by capture week and water-fills to target. Returns [] if the index
    for the year has not been built yet."""
    rng = random.Random(seed)
    rows_all = load_year_index(year)
    if not rows_all:
        log(f"{year}: no cached index - run 'python3 depop_index.py {year}' first")
        return []
    # the CDX wildcard also matches non-listing URLs like /products/?country_
    # code=GB; a real listing slug never carries query characters
    rows_all = [r for r in rows_all
                if _SLUG_OK.match(r["original"].rstrip("/").rsplit("/", 1)[-1])]
    for r in rows_all:
        r["year"] = year

    buckets = {}
    for r in rows_all:
        buckets.setdefault(_iso_week(r["timestamp"]), []).append(r)
    picked = _waterfill(buckets, target, rng)
    log(f"{year}: {len(rows_all)} distinct captured, sampled {len(picked)} "
        f"across {len(buckets)}/53 weeks")
    return picked


def _week_histogram(rows):
    """ISO-week distribution of a sample, for eyeballing evenness."""
    c = Counter()
    for r in rows:
        wk = datetime.strptime(r["timestamp"][:8], "%Y%m%d").isocalendar()[1]
        c[wk] += 1
    return dict(sorted(c.items()))


def crawl(start, end, per_year=5000, dry=False):
    all_rows = []
    for year in range(start, end + 1):
        rows = sample_year_evenly(year, target=per_year)
        all_rows.extend(rows)
        if dry:
            hist = _week_histogram(rows)
            if hist:
                vals = list(hist.values())
                log(f"{year}: weekly counts min={min(vals)} max={max(vals)} "
                    f"weeks_covered={len(hist)} -> {hist}")

    if dry:
        log(f"DRY RUN: would fetch {len(all_rows)} pages total")
        return

    # Shuffle across years (fixed seed) so an interrupted run still leaves
    # proportional coverage of every year/week, not "2020 done, 2025 empty".
    random.Random(1).shuffle(all_rows)
    log(f"fetching {len(all_rows)} pages, paced sequential, resumable")
    fetch_paced(all_rows, PAGES_DIR, PROGRESS_LOG)

    n_pages = len([f for f in os.listdir(PAGES_DIR) if f.endswith(".html")])
    log(f"crawl done, {n_pages} pages on disk; parsing to DuckDB")
    counts = run()
    log(f"parse done: {counts}")


if __name__ == "__main__":
    args = sys.argv[1:]
    start = int(args[0]) if len(args) > 0 else 2020
    end = int(args[1]) if len(args) > 1 else 2025
    per_year = int(args[2]) if len(args) > 2 else 5000
    dry = len(args) > 3 and args[3].lower().startswith("dry")
    crawl(start=start, end=end, per_year=per_year, dry=dry)
