#!/usr/bin/env python3
"""Fill capture_samples/ for parser development: raw archived HTML for the
sources with no local sample yet, plus extra ERAS for sources whose markup
likely changed over the years (parsers must survive redesigns).

Picks up to N_ERAS capture timestamps evenly across each source's history
(captures/<label>.txt), fetches the raw page (id_), saves
capture_samples/<label>_<YYYYMMDD>.html. Skips files that already exist.
Checkpointed by file existence; heartbeat in fetch_samples_status.txt.
"""

import csv
import os
import re
import threading
import time

import requests

TS_DIR = "captures"
OUT_DIR = "capture_samples"
STATUS = "fetch_samples_status.txt"
N_ERAS = 3
DELAY = 3.0
MAX_BODY = 2_500_000
HEADERS = {"User-Agent": "research-probe/1.0"}

# sources with no sample at all + multi-era refreshes for the backbone
LABELS = [
    "nike_mens_best", "nike_womens_shoes_best", "nike_womens_clothing_best",
    "adidas_men_best", "adidas_women_best",
    "hm_men_best_new", "hm_women_best_old",
    "puma_women_best", "puma_men_best",
    "freepeople_best", "lulu_women_best", "lulu_men_best",
    # era refreshes (one mid-history sample exists; add early + late)
    "edikted_best", "revolve_all_best", "gymshark_musthave_w",
    "levis_us_mens_best", "madewell_womens_best", "hollister_womens_best",
    "reformation_bestofref", "f21_womens_best", "carhartt_best",
    "princesspolly_best", "cider_bestseller3", "amazon_fashion_zgbs",
    "ae_womens_best", "tnf_mens_best", "uo_womens_best",
]


def status(msg):
    with open(STATUS, "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def fetch(url, deadline=75, retries=3, timeout=30):
    box = {}

    def run():
        for attempt in range(retries):
            try:
                r = requests.get(url, headers=HEADERS, timeout=(10, timeout),
                                 stream=True, allow_redirects=True)
                if r.status_code == 200:
                    start, chunks, size = time.time(), [], 0
                    for c in r.iter_content(65536):
                        chunks.append(c)
                        size += len(c)
                        if size > MAX_BODY or time.time() - start > deadline:
                            break
                    r.close()
                    box["v"] = b"".join(chunks)
                    return
                if r.status_code in (404, 403):
                    box["v"] = b""
                    return
            except requests.RequestException:
                pass
            time.sleep(2 * (attempt + 1))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(deadline + 90)
    return box.get("v")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    jobs = []
    for label in LABELS:
        path = os.path.join(TS_DIR, f"{label}.txt")
        if not os.path.exists(path):
            continue
        with open(path) as fh:
            ts = [l.strip() for l in fh if l.strip()]
        if not ts:
            continue
        idx = sorted({0, len(ts) // 2, len(ts) - 1})[:N_ERAS]
        for i in idx:
            t = ts[i]
            out = os.path.join(OUT_DIR, f"{label}_{t[:8]}.html")
            if not os.path.exists(out):
                jobs.append((label, t, out))

    # need wall URLs
    urls = {}
    with open("wave2_check_results.csv") as fh:
        for r in csv.DictReader(fh):
            urls[r["label"]] = r["url"]

    print(f"{len(jobs)} sample pages to fetch", flush=True)
    for j, (label, t, out) in enumerate(jobs, 1):
        status(f"{j}/{len(jobs)} {label} @ {t[:8]}")
        body = fetch(f"http://web.archive.org/web/{t}id_/{urls[label]}")
        time.sleep(DELAY)
        if body:
            with open(out, "wb") as fh:
                fh.write(body)
            print(f"  {time.strftime('%H:%M:%S')} saved {out} ({len(body)//1024}KB)",
                  flush=True)
        else:
            print(f"  {time.strftime('%H:%M:%S')} FAILED {label} {t[:8]}", flush=True)
    status("DONE")


if __name__ == "__main__":
    main()
