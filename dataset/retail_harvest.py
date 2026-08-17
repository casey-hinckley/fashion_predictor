#!/usr/bin/env python3
"""Retail DV harvest: every archived capture of every viable bestseller wall
-> one JSONL row per product-observation, via the hardened parsers.py.

Output: out/observations_retail.jsonl with rows:
  side='retail', source (retailer slug), wall (label), obs_ts (wayback 14-digit),
  obs_month, rank, item_key (stable per product), product_url, title, price,
  price_compare, currency='USD', image_url, flags, extra, date_precision='exact'

Images are NOT fetched here — sample_and_package.py downloads images only for
the sampled subset (far cheaper, and dedupes by product first).

Checkpoint: done capture (label, ts) pairs tracked in out/retail_done.txt.
Heartbeat: retail_status.txt. STOP file halts gracefully. ~5,900 pages ≈ 6-8h.
"""

import csv
import os
import re
import sys
import time
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
RB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "dependent variables", "retail_bestsellers")
sys.path.insert(0, RB)

import parsers                                          # noqa: E402
from common import (OUT_DIR, Pacer, fetch, jsonl_append,  # noqa: E402
                    status_write, stop_requested, wayback_month)

STATUS = "retail_status.txt"
OUT = os.path.join(OUT_DIR, "observations_retail.jsonl")
DONE = os.path.join(OUT_DIR, "retail_done.txt")

DEAD = {"alo_best", "everlane_womens_best", "everlane_mens_best",
        "cider_bestseller3", "carhartt_best"}
# retailer slug + division hint per wall label
SOURCE_INFO = {
    "nike_mens_best": ("nike", "mens"),
    "nike_womens_shoes_best": ("nike", "womens-shoes"),
    "nike_womens_clothing_best": ("nike", "womens-clothing"),
    "adidas_men_best": ("adidas", "mens"),
    "adidas_women_best": ("adidas", "womens"),
    "adidas_all_best": ("adidas", "all"),
    "hm_men_best_new": ("hm", "mens"),
    "hm_women_best_old": ("hm", "womens"),
    "puma_women_best": ("puma", "womens"),
    "puma_men_best": ("puma", "mens"),
    "freepeople_best": ("freepeople", "womens"),
    "lulu_women_best": ("lululemon", "womens"),
    "lulu_men_best": ("lululemon", "mens"),
    "edikted_best": ("edikted", "womens"),
    "revolve_all_best": ("revolve", "womens"),
    "gymshark_musthave_w": ("gymshark", "womens"),
    "gymshark_musthave_m": ("gymshark", "mens"),
    "reformation_bestofref": ("reformation", "womens"),
    "levis_us_mens_best": ("levis", "mens"),
    "levis_us_womens_best": ("levis", "womens"),
    "madewell_womens_best": ("madewell", "womens"),
    "madewell_mens_best": ("madewell", "mens"),
    "princesspolly_best": ("princesspolly", "womens"),
    "hollister_womens_best": ("hollister", "womens"),
    "hollister_mens_best": ("hollister", "mens"),
    "ae_womens_best": ("ae", "womens"),
    "ae_mens_best": ("ae", "mens"),
    "tnf_mens_best": ("tnf", "mens"),
    "tnf_womens_best": ("tnf", "womens"),
    "f21_womens_best": ("forever21", "womens"),
    "f21_mens_best": ("forever21", "mens"),
    "f21_plus_best": ("forever21", "plus"),
    "amazon_fashion_zgbs": ("amazon", "all"),
    "uo_womens_best": ("urbanoutfitters", "womens"),
    "uo_mens_best_alt": ("urbanoutfitters", "mens"),
}


def item_key(source, product_url):
    """Stable per-product key: retailer slug + normalized URL path tail."""
    path = urlparse(product_url).path.rstrip("/")
    tail = "/".join(path.split("/")[-2:]) if path else product_url
    return f"{source}:{re.sub(r'[^A-Za-z0-9._-]', '-', tail)[:120]}"


def main():
    bases = {}
    with open(os.path.join(RB, "wave2_check_results.csv")) as fh:
        for r in csv.DictReader(fh):
            bases[r["label"]] = r["url"]

    done = set()
    if os.path.exists(DONE):
        with open(DONE) as fh:
            done = {ln.strip() for ln in fh if ln.strip()}

    jobs = []
    for label, (source, division) in SOURCE_INFO.items():
        if label in DEAD:
            continue
        ts_path = os.path.join(RB, "captures", f"{label}.txt")
        if not os.path.exists(ts_path):
            continue
        with open(ts_path) as fh:
            for ts in (ln.strip() for ln in fh):
                if ts and f"{label}|{ts}" not in done:
                    jobs.append((label, source, division, ts))
    # interleave sources so a block on one host doesn't stall the whole run
    jobs.sort(key=lambda j: (j[3], j[0]))
    print(f"{len(jobs)} capture-jobs to run ({len(done)} checkpointed)", flush=True)

    pacer = Pacer(base_delay=2.4, jitter=0.9)
    done_fh = open(DONE, "a")
    for i, (label, source, division, ts) in enumerate(jobs, 1):
        if stop_requested():
            status_write(STATUS, f"STOPPED by STOP file at {i}/{len(jobs)}")
            print("STOP file found — exiting cleanly", flush=True)
            return
        status_write(STATUS, f"{i}/{len(jobs)} {label} @ {ts[:8]} "
                             f"(reqs={pacer.requests_made})")
        url = bases[label]
        code, body, _ = fetch(f"http://web.archive.org/web/{ts}id_/{url}")
        pacer.wait()
        try:
            if code in (403, 429):
                pacer.blocked(f"wayback {code}")
                continue                     # job retried next run (not marked done)
            if code is None:
                pacer.failed("wayback fetch")
                continue
            pacer.ok()
        except Pacer.Halt as e:
            status_write(STATUS, f"HALTED: {e}")
            print(f"HALTED: {e}", flush=True)
            return
        rows = []
        if code == 200 and body:
            html = body.decode("utf-8", "ignore")
            for p in parsers.parse(label, html, url):
                rows.append({
                    "side": "retail", "source": source, "wall": label,
                    "division": division, "obs_ts": ts,
                    "obs_month": wayback_month(ts),
                    "rank": p.get("rank", 0),
                    "item_key": item_key(source, p["product_url"]),
                    "product_url": p["product_url"],
                    "title": p["title"], "description": None,
                    "price": p["price"], "price_compare": p["price_compare"],
                    "currency": "USD", "image_url": p["image_url"],
                    "flags": p["flags"], "extra": p.get("extra", ""),
                    "date_precision": "exact",
                })
        jsonl_append(OUT, rows)
        done_fh.write(f"{label}|{ts}\n")
        done_fh.flush()
        if i % 25 == 0:
            print(f"  {time.strftime('%H:%M:%S')} {i}/{len(jobs)} done "
                  f"(last: {label} {ts[:8]}, {len(rows)} rows)", flush=True)

    status_write(STATUS, "DONE")
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
