#!/usr/bin/env python3
"""Wayback fallback for dead-product images the live CDN 404'd.

Reads out/catalog_image_failures.jsonl (written by pull_catalog_images.py),
dedupes by (source, handle), skips anything whose image has since landed,
and tries Wayback's image endpoint: /web/{ts}im_/{original_url} with a year
hint — Wayback redirects to the nearest capture if ANY capture of that CDN
asset exists, 404 otherwise. Successes land in the same
images/catalog/{source}/ tree, so the manifest builder picks them up on its
next pass with zero extra wiring.

Wayback is the shared connect host: 4 workers, Pacer block-escalation.
Never run concurrently with sitemap_shelf_harvest.py (same host budget).
"""

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (OUT_DIR, Pacer, check_disk, fetch,  # noqa: E402
                    status_write, stop_requested)
from pull_catalog_images import (FAILS, img_path, safe_iter)  # noqa: E402

STATUS = "pull_wayback_images_status.txt"
MISSES = os.path.join(OUT_DIR, "catalog_image_unrecoverable.jsonl")


def main():
    jobs, seen = [], set()
    for r in safe_iter(FAILS):
        key = (r["source"], r["handle"])
        if key in seen:
            continue
        seen.add(key)
        if not os.path.exists(img_path(r["source"], r["handle"])):
            jobs.append(r)
    print(f"{len(jobs)} missed images to try via Wayback", flush=True)

    pacer = Pacer(base_delay=1.2, jitter=0.4)
    lock = threading.Lock()
    state = {"ok": 0, "fail": 0, "halt": None}
    stop = threading.Event()
    miss_fh = open(MISSES, "a")

    def work(r):
        if stop.is_set() or stop_requested():
            stop.set()
            return
        pacer.wait()
        url = r["image_url"].replace("&amp;", "&")
        wb = f"http://web.archive.org/web/2024im_/{url}"
        code, body, _ = fetch(wb, max_body=4_000_000, retries=2, timeout=30)
        if code in (403, 429):
            try:
                pacer.blocked("wayback im_")
            except Pacer.Halt as e:
                state["halt"] = str(e)
                stop.set()
            return
        if code == 200 and body and len(body) > 1000:
            with open(img_path(r["source"], r["handle"]), "wb") as fh:
                fh.write(body)
            pacer.clear_blocks()
            with lock:
                state["ok"] += 1
                n = state["ok"]
            if n % 250 == 0:
                check_disk(min_free_gb=15)
                status_write(STATUS, f"{n} recovered, {state['fail']} gone "
                                     f"of {len(jobs)}")
                print(f"  {n} recovered, {state['fail']} gone", flush=True)
        else:
            with lock:
                state["fail"] += 1
                miss_fh.write(json.dumps(r) + "\n")

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(work, jobs))
    miss_fh.close()

    if state["halt"]:
        print(f"HALT: {state['halt']}", flush=True)
        status_write(STATUS, f"halted: {state['halt']}")
        return 1
    status_write(STATUS, f"complete: {state['ok']} recovered, "
                         f"{state['fail']} unrecoverable")
    print(f"done: {state['ok']} recovered, {state['fail']} unrecoverable",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
