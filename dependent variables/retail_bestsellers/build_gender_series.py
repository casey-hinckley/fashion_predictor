#!/usr/bin/env python3
"""Build month x retailer x gender attribute-share series from the
gender-wall harvest + gender_sem CV rows.

Join: gender_walls_products.jsonl (source, capture_ts, rank, image_url)
  -> sha1(image_url) -> gender_sem shards (image_url_sha -> sem_* attrs).

Dedupe: within (source, month) a product can appear in up to 2 captures —
keep its best (lowest) rank. Wall membership defines the sample each month;
shares are computed over CV-covered members (coverage column reported).

Outputs:
  out/gender_series.parquet — long form: month, retailer, gender, bank,
      label, share, n_members, n_cv, coverage
  out/gender_series_wide.csv — key banks pivoted for quick inspection
Run: .venv-vision/bin/python build_gender_series.py   (from this dir)
"""
import glob
import hashlib
import json
import os
from collections import defaultdict

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PRODUCTS = os.path.join(HERE, "out", "gender_walls_products.jsonl")
ROWS_DIR = os.path.join(ROOT, "vision_data", "rows", "gender_sem")
OUT_PARQ = os.path.join(HERE, "out", "gender_series.parquet")
OUT_CSV = os.path.join(HERE, "out", "gender_series_wide.csv")

BANKS = ["garment_type", "pattern", "fit", "silhouette", "color",
         "era_style", "rise", "hem_length", "wash_texture"]
TOP1_MIN_PROB = 0.0        # keep all top1s; filter downstream if needed


def sha(u):
    return hashlib.sha1(u.encode()).hexdigest()


def load_sem():
    frames = []
    cols = (["image_url_sha", "retailer", "gender"]
            + [f"sem_{b}_top1" for b in BANKS]
            + [f"sem_{b}_prob" for b in BANKS])
    for f in sorted(glob.glob(os.path.join(ROWS_DIR, "shard_*.parquet"))):
        d = pd.read_parquet(f)
        keep = [c for c in cols if c in d.columns]
        frames.append(d[keep])
    if not frames:
        raise SystemExit("no gender_sem shards found")
    sem = pd.concat(frames, ignore_index=True)
    sem = sem.drop_duplicates(subset=["image_url_sha"], keep="last")
    return sem.set_index("image_url_sha")


def wall_members():
    """(source, retailer, gender, month, product_key) -> image sha, rank."""
    best = {}
    for ln in open(PRODUCTS):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        u = r.get("image_url") or ""
        month = (r.get("capture_ts") or "")[:6]
        if not month:
            continue
        pkey = r.get("product_url") or u or r.get("title", "")
        key = (r["source"], month, pkey)
        rank = r.get("rank") or 9999
        if key not in best or rank < best[key][0]:
            best[key] = (rank, r.get("retailer", ""), r.get("gender", ""),
                         sha(u) if u else "")
    rows = []
    for (source, month, pkey), (rank, retailer, gender, h) in best.items():
        rows.append({"source": source, "retailer": retailer, "gender": gender,
                     "month": month, "rank": rank, "sha": h})
    return pd.DataFrame(rows)


def main():
    sem = load_sem()
    members = wall_members()
    print(f"members: {len(members)} wall-month slots; "
          f"sem rows: {len(sem)}", flush=True)
    joined = members.join(sem.drop(columns=["retailer", "gender"],
                                   errors="ignore"),
                          on="sha", how="left")
    out = []
    grp = joined.groupby(["month", "retailer", "gender"])
    for (month, retailer, gender), g in grp:
        n_members = len(g)
        for b in BANKS:
            col = f"sem_{b}_top1"
            if col not in g.columns:
                continue
            cv = g[g[col].notna()]
            n_cv = len(cv)
            if n_cv == 0:
                continue
            shares = cv[col].value_counts(normalize=True)
            for label, share in shares.items():
                out.append({"month": month, "retailer": retailer,
                            "gender": gender, "bank": b, "label": label,
                            "share": round(float(share), 4),
                            "n_members": n_members, "n_cv": n_cv,
                            "coverage": round(n_cv / n_members, 3)})
    series = pd.DataFrame(out)
    series.to_parquet(OUT_PARQ)
    # quick-look wide file: fit + silhouette + pattern only
    key = series[series["bank"].isin(["fit", "silhouette", "pattern"])]
    wide = key.pivot_table(index=["month", "retailer", "gender"],
                           columns=["bank", "label"], values="share",
                           fill_value=0.0)
    wide.to_csv(OUT_CSV)
    print(f"series rows: {len(series)} -> {OUT_PARQ}", flush=True)
    cov = series.groupby(["retailer", "gender"])["coverage"].mean()
    print("mean CV coverage by retailer/gender:", flush=True)
    print(cov.to_string(), flush=True)


if __name__ == "__main__":
    main()
