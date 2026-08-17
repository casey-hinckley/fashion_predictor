"""Per-category CV consistency: does the classifier agree with itself across
images of the SAME product?

For every full_run product with >=2 non-detail-crop images classified in a
category, compute mean pairwise top-1 agreement across its images, then
chance-correct it into a kappa: kappa = (obs - exp) / (1 - exp), where
exp = sum_t p_t^2 over the category's term shares (probability two random
draws agree). kappa ~ 0 means the top-1 is image-noise; kappa ~ 1 means it is
a stable product property. This is the mechanical basis for dropping
categories whose measurement is too unstable to trend.
"""
import glob
import os
from itertools import combinations

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = os.path.join(HERE, "..", "vision_data", "rows", "full_run")

files = sorted(glob.glob(os.path.join(ROWS, "rows_*.parquet")))
probe = pd.read_parquet(files[0])
cat_cols = [c for c in probe.columns
            if c.startswith("sem_") and c.endswith("_top1")
            and c != "sem_garment_type_top1"]
use = ["product_id", "presentation_mode"] + cat_cols
d = pd.concat([pd.read_parquet(f, columns=use) for f in files], ignore_index=True)
d = d[d.presentation_mode != "detail_crop"]

print(f"{'category':14s} {'products':>8} {'imgs/prod':>9} {'obs agree':>9} {'chance':>7} {'kappa':>6}")
rows = []
for col in cat_cols:
    cat = col[len("sem_"):-len("_top1")]
    sub = d[["product_id", col]].dropna()
    counts = sub.groupby("product_id").size()
    multi = counts[counts >= 2].index
    sub = sub[sub.product_id.isin(multi)]
    if not len(sub):
        continue
    shares = sub[col].value_counts(normalize=True)
    exp = float((shares ** 2).sum())
    agrees, pairs = 0, 0
    for _, g in sub.groupby("product_id"):
        vals = g[col].to_numpy()
        for a, b in combinations(vals, 2):
            agrees += a == b
            pairs += 1
    obs = agrees / pairs
    kappa = (obs - exp) / (1 - exp)
    rows.append((cat, kappa))
    print(f"{cat:14s} {len(multi):8d} {len(sub) / len(multi):9.1f} "
          f"{100 * obs:8.0f}% {100 * exp:6.0f}% {kappa:6.2f}")

rows.sort(key=lambda r: -r[1])
print("\nranked:", ", ".join(f"{c} {k:.2f}" for c, k in rows))
