#!/usr/bin/env python3
"""One live snapshot of every viable bestseller wall, TODAY, no Wayback.

Same parsers, same row schema as retail_harvest.py, but fetched from the live
sites so the panel gets a current-date observation point. Rows go to a SEPARATE
file (out/observations_retail_live.jsonl) so the archival harvest stays clean;
analysis concatenates the two.

obs_ts is the UTC fetch time (14-digit, same shape as a Wayback timestamp).
Checkpoint: out/retail_live_done.txt as label|YYYYMMDD — re-running the same
day skips walls already captured; a later day captures everything again.

Live sites see a browser-ish UA (the archival probe UA gets blocked by several
CDNs). One fetch per wall, ~35 walls, a few minutes total.
"""

import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
RB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "dependent variables", "retail_bestsellers")
sys.path.insert(0, RB)

import parsers                                          # noqa: E402
from common import OUT_DIR, fetch, jsonl_append, status_write  # noqa: E402
from retail_harvest import DEAD, SOURCE_INFO, item_key  # noqa: E402

STATUS = "retail_live_status.txt"
OUT = os.path.join(OUT_DIR, "observations_retail_live.jsonl")
DONE = os.path.join(OUT_DIR, "retail_live_done.txt")

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "en-US,en;q=0.9",
}


def main():
    bases = {}
    with open(os.path.join(RB, "wave2_check_results.csv")) as fh:
        for r in csv.DictReader(fh):
            bases[r["label"]] = r["url"]

    today = time.strftime("%Y%m%d", time.gmtime())
    done = set()
    if os.path.exists(DONE):
        with open(DONE) as fh:
            done = {ln.strip() for ln in fh if ln.strip()}

    jobs = [(label, source, division)
            for label, (source, division) in SOURCE_INFO.items()
            if label not in DEAD and label in bases
            and f"{label}|{today}" not in done]
    print(f"{len(jobs)} live walls to fetch for {today}", flush=True)

    done_fh = open(DONE, "a")
    results = []
    for i, (label, source, division) in enumerate(jobs, 1):
        url = bases[label]
        status_write(STATUS, f"{i}/{len(jobs)} {label}")
        obs_ts = time.strftime("%Y%m%d%H%M%S", time.gmtime())
        code, body, final_url = fetch(url, headers=BROWSER_HEADERS)
        rows = []
        if code == 200 and body:
            html = body.decode("utf-8", "ignore")
            for p in parsers.parse(label, html, url):
                rows.append({
                    "side": "retail", "source": source, "wall": label,
                    "division": division, "obs_ts": obs_ts,
                    "obs_month": f"{obs_ts[:4]}-{obs_ts[4:6]}",
                    "rank": p.get("rank", 0),
                    "item_key": item_key(source, p["product_url"]),
                    "product_url": p["product_url"],
                    "title": p["title"], "description": None,
                    "price": p["price"], "price_compare": p["price_compare"],
                    "currency": "USD", "image_url": p["image_url"],
                    "flags": p["flags"], "extra": "live_snapshot",
                    "date_precision": "exact",
                })
        jsonl_append(OUT, rows)
        # only checkpoint definitive outcomes; None (network fail) retries
        if code is not None:
            done_fh.write(f"{label}|{today}\n")
            done_fh.flush()
        results.append((label, code, len(rows)))
        print(f"  {label:28s} http={code} rows={len(rows)}", flush=True)
        time.sleep(1.5)

    ok = sum(1 for _, c, n in results if c == 200 and n > 0)
    empty = [(l, c) for l, c, n in results if not n]
    status_write(STATUS, f"DONE {today}: {ok}/{len(results)} walls with rows")
    print(f"\nDONE: {ok}/{len(results)} walls returned rows")
    if empty:
        print("no rows from:", ", ".join(f"{l}({c})" for l, c in empty))


if __name__ == "__main__":
    main()
