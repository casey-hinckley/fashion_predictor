#!/usr/bin/env python3
"""Re-pull depop CDN images for pre-2020 sold items missing CV rows.

One-off top-up (2026-08-13): the depop image corpus was cleaned after the CV
runs; 5,350 pre-2020 items never got classified. URLs come from
observations_depop.jsonl.pre2020_20260812; images land in the standard
dataset/images/depop/{pid}/{j}.jpg layout so the vision pipeline can run
unchanged. Idempotent: existing files are skipped.

Run: .venv-vision/bin/python dataset/pull_pre2020_images.py <missing_pids.txt>
"""
import json
import os
import ssl
import sys
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

import certifi

SSL_CTX = ssl.create_default_context(cafile=certifi.where())

HERE = os.path.dirname(os.path.abspath(__file__))
OBS = os.path.join(HERE, "out", "observations_depop.jsonl.pre2020_20260812")
IMG = os.path.join(HERE, "images", "depop")
MAX_IMGS = 4  # routing picks the best image; 4 is plenty
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}


def pull(job):
    pid, urls = job
    d = os.path.join(IMG, pid)
    os.makedirs(d, exist_ok=True)
    got, errs = 0, []
    for j, u in enumerate(urls[:MAX_IMGS]):
        path = os.path.join(d, f"{j}.jpg")
        if os.path.exists(path) and os.path.getsize(path) > 0:
            got += 1
            continue
        try:
            req = urllib.request.Request(u, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30,
                                        context=SSL_CTX) as r:
                data = r.read()
            if data:
                with open(path, "wb") as f:
                    f.write(data)
                got += 1
        except Exception as e:  # noqa: BLE001 — count, never halt the batch
            errs.append(f"{type(e).__name__}")
    return pid, got, errs


def main():
    want = set(open(sys.argv[1]).read().split())
    jobs = {}
    for ln in open(OBS):
        r = json.loads(ln)
        pid = str(r.get("product_id"))
        if pid in want and pid not in jobs:
            urls = r.get("image_urls") or ([r["image_url"]]
                                           if r.get("image_url") else [])
            if urls:
                jobs[pid] = urls
    print(f"{len(want)} wanted, {len(jobs)} with URLs in observations backup")
    done = ok = 0
    err_kinds = Counter()
    with ThreadPoolExecutor(24) as ex:
        futs = [ex.submit(pull, item) for item in jobs.items()]
        for f in as_completed(futs):
            pid, got, errs = f.result()
            done += 1
            ok += bool(got)
            err_kinds.update(errs)
            if done % 500 == 0:
                print(f"  {done}/{len(jobs)} products, {ok} with >=1 image, "
                      f"errors {dict(err_kinds)}", flush=True)
    print(f"done: {done} products, {ok} with >=1 image, "
          f"errors {dict(err_kinds)}")


if __name__ == "__main__":
    main()
