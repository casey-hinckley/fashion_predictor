#!/usr/bin/env python3
"""Image pull for the Shopify catalog/shelf universe — direct live CDN.

Sources (deduped by (source, handle), catalog wins — it has richer metadata):
  1. out/observations_shopify_catalog.jsonl  (live-catalog survivors)
  2. out/shelf_products.jsonl                (archived-sitemap products,
     dead ones included — probe showed ~95% of dead-product images still
     resolve on cdn.shopify.com; misses are logged for a Wayback fallback)

One image per product (the primary/front shot), downscaled by the CDN via
?width=640 (the CV spec prefers ~640px). Files land at
images/catalog/{source}/{safe_handle}.jpg — existence = checkpoint, so the
run is idempotent and STOP/resume-safe. Failures append to
out/catalog_image_failures.jsonl for the Wayback fallback pass.

cdn.shopify.com is a robust commercial CDN (same posture as the depop image
pull): 8 workers, light pacing, dead-host skip, disk floor guard.
"""

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (IMG_DIR, OUT_DIR, Pacer, check_disk, fetch,  # noqa: E402
                    jsonl_append, jsonl_iter, status_write, stop_requested)

CATALOG = os.path.join(OUT_DIR, "observations_shopify_catalog.jsonl")
SHELF = os.path.join(OUT_DIR, "shelf_products.jsonl")
FAILS = os.path.join(OUT_DIR, "catalog_image_failures.jsonl")
STATUS = "pull_catalog_images_status.txt"
DEST = os.path.join(IMG_DIR, "catalog")

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
}

SAFE = re.compile(r"[^A-Za-z0-9._-]")


def sized(url):
    url = url.replace("&amp;", "&")
    return url + ("&" if "?" in url else "?") + "width=640"


def img_path(source, handle):
    return os.path.join(DEST, source, SAFE.sub("_", handle)[:120] + ".jpg")


def safe_iter(path):
    """jsonl_iter that tolerates a torn final line while another process is
    appending (the sitemap harvester writes SHELF concurrently)."""
    if not os.path.exists(path):
        return
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except ValueError:
                    return                # torn tail: picked up next run


def iter_jobs():
    seen = set()
    if os.path.exists(CATALOG):
        for r in safe_iter(CATALOG):
            key = (r["source"], r["handle"])
            if r.get("image_url") and key not in seen:
                seen.add(key)
                yield r["source"], r["handle"], r["image_url"]
    if os.path.exists(SHELF):
        for rec in safe_iter(SHELF):
            for p in rec.get("products", []):
                key = (rec["source"], p["handle"])
                if p.get("image") and key not in seen:
                    seen.add(key)
                    yield rec["source"], p["handle"], p["image"]


def main():
    os.makedirs(DEST, exist_ok=True)
    jobs = [(s, h, u) for s, h, u in iter_jobs()
            if not os.path.exists(img_path(s, h))]
    print(f"{len(jobs)} images to fetch", flush=True)
    for s in {j[0] for j in jobs}:
        os.makedirs(os.path.join(DEST, s), exist_ok=True)

    pacer = Pacer(base_delay=0.25, jitter=0.15)
    lock = threading.Lock()
    state = {"ok": 0, "fail": 0}
    stop = threading.Event()

    def work(job):
        source, handle, url = job
        if stop.is_set() or stop_requested():
            stop.set()
            return
        host = urlparse(url).netloc
        if pacer.is_dead(host):
            return
        pacer.wait()
        code, body, _ = fetch(sized(url), headers=BROWSER_HEADERS,
                              max_body=4_000_000, retries=2, timeout=20)
        if code == 200 and body and len(body) > 1000:
            tmp = img_path(source, handle)
            with open(tmp, "wb") as fh:
                fh.write(body)
            pacer.ok_host(host)
            with lock:
                state["ok"] += 1
                n = state["ok"]
            if n % 500 == 0:
                check_disk(min_free_gb=15)
                status_write(STATUS, f"{n}/{len(jobs)} ok, "
                                     f"{state['fail']} failed")
                print(f"  {n}/{len(jobs)} images "
                      f"({state['fail']} failed)", flush=True)
        else:
            if code in (403, 429):
                pacer.note_dead(host)     # CDN throttle: back off via skip
            elif code is None:
                pacer.note_dead(host)
            with lock:
                state["fail"] += 1
            jsonl_append(FAILS, [{"source": source, "handle": handle,
                                  "image_url": url, "http": code}])

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work, jobs))

    status_write(STATUS, f"complete: {state['ok']} ok, {state['fail']} failed")
    print(f"done: {state['ok']} ok, {state['fail']} failed", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
