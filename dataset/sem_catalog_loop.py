#!/usr/bin/env python3
"""Semantics-ONLY incremental CV over the catalog/shelf universe.

Replaces the full-pipeline loop per 2026-08-07 decision: the shelf analysis
needs attribute shares (semantic zero-shot vectors), not geometry — so skip
pose routing, masking, parsing entirely. Same shape as the earlier depop
`sem_pass` (vision_data/rows/sem_pass): one semantics row per product from
its primary image, SigLIP on MPS, embedding + full per-category probability
vectors cached by image hash.

Runs as a loop while images download: each pass rebuilds the manifest from
images on disk, processes only product_ids not already in a shard, appends
a new parquet shard to vision_data/rows/catalog_sem/. Exits after one final
pass once the sitemap harvest and image pull both report complete.

Run from repo root:  .venv-vision/bin/python dataset/sem_catalog_loop.py
"""

import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from common import OUT_DIR, status_write, stop_requested  # noqa: E402

MANIFEST = os.path.join(OUT_DIR, "cv_manifest_catalog.jsonl")
ROWS_DIR = os.path.join(ROOT, "vision_data", "rows", "catalog_sem")
STATUS = "sem_catalog_status.txt"
FLUSH_EVERY = 2000


def build_manifest():
    import build_catalog_manifest
    build_catalog_manifest.main()


def done_ids():
    import pandas as pd
    ids = set()
    for f in glob.glob(os.path.join(ROWS_DIR, "shard_*.parquet")):
        ids.update(pd.read_parquet(f, columns=["product_id"])["product_id"])
    return ids


def flush(rows):
    import pandas as pd
    if not rows:
        return
    path = os.path.join(ROWS_DIR, f"shard_{int(time.time())}_{len(rows)}.parquet")
    pd.DataFrame(rows).to_parquet(path)


def one_pass(done):
    """Process every manifest product not in `done`. Returns rows written."""
    from vision import pipeline
    n = err = 0
    t0 = time.time()
    batch = []
    with open(MANIFEST) as fh:
        for line in fh:
            if stop_requested():
                break
            prod = json.loads(line)
            pid = prod["product_id"]
            if pid in done:
                continue
            try:
                row = pipeline._semantics_only_row(
                    prod, prod["image_paths"][0], "unrouted")
                batch.append(row)
                done.add(pid)
                n += 1
            except Exception:               # noqa: BLE001 — long batch run
                err += 1
                done.add(pid)               # don't retry a broken image
                continue
            if len(batch) >= FLUSH_EVERY:
                flush(batch)
                batch = []
                rate = n / max(time.time() - t0, 1)
                status_write(STATUS, f"pass: {n} new rows ({err} errors, "
                                     f"{rate:.1f}/s)")
                print(f"  {n} rows this pass ({err} errors, {rate:.1f}/s)",
                      flush=True)
    flush(batch)
    return n, err


def main():
    os.makedirs(ROWS_DIR, exist_ok=True)
    while True:
        if stop_requested():
            print("STOP requested", flush=True)
            return 1
        final = all(
            os.path.exists(os.path.join(HERE, f)) and
            "complete" in open(os.path.join(HERE, f)).read()
            for f in ("pull_catalog_images_status.txt", "shelf_status.txt"))
        build_manifest()
        done = done_ids()
        n, err = one_pass(done)
        print(f"pass done: {n} new rows, {err} errors "
              f"(total {len(done)})", flush=True)
        if final:
            status_write(STATUS, f"complete: {len(done)} products")
            print("harvest+pull complete and final sem pass done", flush=True)
            return 0
        time.sleep(120)


if __name__ == "__main__":
    sys.exit(main())
