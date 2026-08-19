#!/usr/bin/env python3
"""Sampled image top-up for dead-shelf products discovered after the main
pull's queue snapshot (the late CDX successes: Dolls Kill's deep universe,
Culture Kings, Kith, Hello Molly, Gymshark...).

Policy (2026-08-10): random sample capped at CAP products per (store,
entry-month), seed logged below — consistent with the pipeline's existing
<=5k/month observation sampling. Monthly attribute shares don't need every
SKU of a 200k-product store; the cap trims only the mega-stores.

Entry month for a dead product = month of its FIRST appearance across all
fetched sitemap captures. Skips products that already have an image on disk,
and products already proven unrecoverable (CDN 404 + Wayback miss). New CDN
404s append to the shared failures file as usual.
"""

import json
import os
import random
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (OUT_DIR, Pacer, check_disk, fetch,  # noqa: E402
                    jsonl_append, status_write, stop_requested)
from pull_catalog_images import (BROWSER_HEADERS, DEST, FAILS,  # noqa: E402
                                 SHELF, img_path, safe_iter, sized)

SEED = 20260810
CAP = 1000            # products per (store, entry-month)
STATUS = "pull_topup_status.txt"
UNREC = os.path.join(OUT_DIR, "catalog_image_unrecoverable.jsonl")


def main():
    dead_tried = set()
    for r in safe_iter(UNREC):
        dead_tried.add((r["source"], r["handle"]))
    for r in safe_iter(FAILS):
        if r.get("http") == 404:          # asset gone; retrying is pointless
            dead_tried.add((r["source"], r["handle"]))

    # first-seen month + an image url per (source, handle)
    first = {}
    img = {}
    for rec in safe_iter(SHELF):
        ym = rec["ts_first"][:6]
        for p in rec.get("products", []):
            key = (rec["source"], p["handle"])
            if key not in first or ym < first[key]:
                first[key] = ym
            if p.get("image") and key not in img:
                img[key] = p["image"]

    groups = defaultdict(list)
    for key, ym in first.items():
        if key in dead_tried or key not in img:
            continue
        if os.path.exists(img_path(*key)):
            continue
        groups[(key[0], ym)].append(key)

    rng = random.Random(SEED)
    jobs = []
    dropped = 0
    for g, keys in sorted(groups.items()):
        if len(keys) > CAP:
            keys = rng.sample(sorted(keys), CAP)
            dropped += len(groups[g]) - CAP
        jobs.extend((s, h, img[(s, h)]) for s, h in keys)
    rng.shuffle(jobs)
    print(f"top-up: {len(jobs)} images sampled (seed {SEED}, cap {CAP}/"
          f"store-month; {dropped} dropped by cap over {len(groups)} groups)",
          flush=True)

    for s in {j[0] for j in jobs}:
        os.makedirs(os.path.join(DEST, s), exist_ok=True)
    pacer = Pacer(base_delay=0.25, jitter=0.15)
    lock = threading.Lock()
    state = {"ok": 0, "fail": 0, "skipped": 0}
    stop = threading.Event()

    def work(job):
        source, handle, url = job
        if stop.is_set() or stop_requested():
            stop.set()
            return
        host = urlparse(url).netloc
        if pacer.is_dead(host):
            with lock:
                state["skipped"] += 1
            return
        pacer.wait()
        code, body, _ = fetch(sized(url), headers=BROWSER_HEADERS,
                              max_body=4_000_000, retries=2, timeout=20)
        if code == 200 and body and len(body) > 1000:
            with open(img_path(source, handle), "wb") as fh:
                fh.write(body)
            pacer.ok_host(host)
            with lock:
                state["ok"] += 1
                n = state["ok"]
            if n % 1000 == 0:
                check_disk(min_free_gb=15)
                status_write(STATUS, f"{n}/{len(jobs)} ok, "
                                     f"{state['fail']} failed")
                print(f"  {n}/{len(jobs)} images ({state['fail']} failed)",
                      flush=True)
        else:
            # only real block signals count toward host-dead; code=None is a
            # transient (connection reset under sustained CDN load) and 404s
            # are per-asset — neither should shut off the whole CDN
            if code in (403, 429):
                pacer.note_dead(host)
            with lock:
                state["fail"] += 1
            jsonl_append(FAILS, [{"source": source, "handle": handle,
                                  "image_url": url, "http": code}])

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work, jobs))

    status_write(STATUS, f"complete: {state['ok']} ok, {state['fail']} "
                         f"failed, {state['skipped']} skipped")
    print(f"done: {state['ok']} ok, {state['fail']} failed, "
          f"{state['skipped']} host-dead-skipped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
