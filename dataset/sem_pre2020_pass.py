#!/usr/bin/env python3
"""Semantics-ONLY pass over the pre-2020 top-up manifest (2026-08-13).

Same shape as the original depop sem_pass and sem_catalog_loop: one
semantics row per product from its primary image (SigLIP zero-shot vectors),
no pose/mask/parse/geometry. Output shard goes into
vision_data/rows/sem_pass/ where build_gender_walls_series.py already looks.

Run: .venv-vision/bin/python dataset/sem_pre2020_pass.py
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

MANIFEST = os.path.join(HERE, "out", "cv_manifest_pre2020_missing.jsonl")
OUT = os.path.join(ROOT, "vision_data", "rows", "sem_pass",
                   "rows_pre2020.parquet")


def main():
    import pandas as pd
    from vision import pipeline
    rows, err = [], 0
    t0 = time.time()
    with open(MANIFEST) as fh:
        for i, line in enumerate(fh):
            prod = json.loads(line)
            try:
                rows.append(pipeline._semantics_only_row(
                    prod, prod["image_paths"][0], "unrouted"))
            except Exception:               # noqa: BLE001 — long batch run
                err += 1
            if (i + 1) % 250 == 0:
                rate = (i + 1) / max(time.time() - t0, 1)
                print(f"  {i + 1} products ({err} errors, {rate:.1f}/s)",
                      flush=True)
    pd.DataFrame(rows).to_parquet(OUT)
    print(f"done: {len(rows)} rows, {err} errors -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
