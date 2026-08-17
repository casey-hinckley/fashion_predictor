"""Build monthly share series for EVERY semantic attribute category.

Sources: vision_data/rows/full_run (full pipeline; all retail + part of
depop) + vision_data/rows/sem_pass (semantics-only pass over the depop
remainder). One row per product (first image row). For each category
(pattern, color, fabric, era_style, detail, rise, silhouette, wash_texture,
neckline, sleeve_length, fit, top_length, hem_length, closure, collar):

  depop share  = fraction of that month's classified depop products whose
                 top-1 is the term
  retail share = equal-retailer vote: within-retailer share per month
                 (retailer-months with >=MIN_K classified products), averaged
                 across retailers

Term filter is MECHANICAL, not curated: keep a term iff its pooled mean
share is in [FLOOR, CAP] on BOTH sources (drops both never-seen terms and
dominant defaults like 'a solid color' / 'regular fit', whose movements are
just the mirror of everything else).

Output: analysis/data/attr_shares_<stamp>.json
  {months: [...], attrs: {"category: term": {category, dep: [...], ret: [...]}}}
Shares are in percentage points, matching pattern_shares_20260805.json.
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROWS = os.path.join(HERE, "..", "vision_data", "rows")
OUT = os.path.join(HERE, "data", "attr_shares_20260806.json")

START, END = "2021-01", "2026-07"
MIN_K = 5      # retailer-month must have >= this many classified products
FLOOR, CAP = 1.0, 50.0   # pp, pooled mean share on both sources

cat_cols = None
frames = []
for run in ("full_run", "sem_pass"):
    for f in sorted(glob.glob(os.path.join(ROWS, run, "rows_*.parquet"))):
        cols = pd.read_parquet(f, columns=[]).columns  # cheap schema read
        if cat_cols is None:
            all_cols = pd.read_parquet(f).columns
            cat_cols = [c for c in all_cols
                        if c.startswith("sem_") and c.endswith("_top1")
                        and c != "sem_garment_type_top1"]
        use = ["product_id", "source", "first_seen_date"] + cat_cols
        df = pd.read_parquet(f, columns=use)
        df["_run"] = run
        frames.append(df)

d = pd.concat(frames, ignore_index=True)
# one row per product; full_run (richer, image-aggregable) wins over sem_pass
d = d.sort_values("_run").drop_duplicates("product_id", keep="first")

# depop dates: the rows carry first_seen_date = estimated LISTING date, but
# the depop series is a share of SALES — join real sold_date from the manifest
sold = {}
with open(os.path.join(HERE, "..", "dataset", "out", "cv_manifest.jsonl")) as f:
    for ln in f:
        r = json.loads(ln)
        if r.get("source") == "depop" and r.get("sold_date"):
            sold[r["product_id"]] = r["sold_date"]
is_dep = d.source == "depop"
d.loc[is_dep, "first_seen_date"] = d.loc[is_dep, "product_id"].map(sold)
d = d[d.first_seen_date.notna()]

d["ym"] = pd.to_datetime(d["first_seen_date"], errors="coerce").dt.to_period("M").astype(str)
d = d[(d.ym >= START) & (d.ym <= END)]
months = pd.period_range(START, END, freq="M").astype(str).tolist()
categories = [c[len("sem_"):-len("_top1")] for c in cat_cols]
print(f"{len(d)} products in window ({(d.source == 'depop').sum()} depop, "
      f"{(d.source != 'depop').sum()} retail, {d[d.source != 'depop'].source.nunique()} retailers)")

attrs = {}
for cat, col in zip(categories, cat_cols):
    sub = d[["source", "ym", col]].dropna(subset=[col])
    terms = sorted(sub[col].unique())

    dep = sub[sub.source == "depop"]
    dep_tot = dep.groupby("ym").size()
    dep_cnt = dep.groupby(["ym", col]).size()

    ret = sub[sub.source != "depop"]
    rm = ret.groupby(["source", "ym"]).size()
    ok = rm[rm >= MIN_K].index          # eligible retailer-months
    ret = ret.set_index(["source", "ym"]).loc[ret.set_index(["source", "ym"]).index.isin(ok)].reset_index()
    ret_tot = ret.groupby(["source", "ym"]).size()
    ret_cnt = ret.groupby(["source", "ym", col]).size()

    for t in terms:
        dep_s, ret_s = [], []
        for m in months:
            tot = dep_tot.get(m, 0)
            dep_s.append(100.0 * dep_cnt.get((m, t), 0) / tot if tot else None)
            votes = []
            for r in ret_tot.index.get_level_values(0).unique():
                tt = ret_tot.get((r, m), 0)
                if tt:
                    votes.append(ret_cnt.get((r, m, t), 0) / tt)
            ret_s.append(100.0 * float(np.mean(votes)) if votes else None)
        mdep = np.nanmean([v for v in dep_s if v is not None] or [np.nan])
        mret = np.nanmean([v for v in ret_s if v is not None] or [np.nan])
        if FLOOR <= mdep <= CAP and FLOOR <= mret <= CAP:
            attrs[f"{cat}: {t}"] = {"category": cat, "dep": dep_s, "ret": ret_s,
                                    "mean_dep": round(float(mdep), 2),
                                    "mean_ret": round(float(mret), 2)}

json.dump({"months": months, "attrs": attrs}, open(OUT, "w"))
print(f"\nkept {len(attrs)} series across {len(set(v['category'] for v in attrs.values()))} categories -> {OUT}")
for cat in categories:
    ks = [k for k, v in attrs.items() if v["category"] == cat]
    if ks:
        print(f"  {cat:14s} {len(ks):2d}: " + ", ".join(k.split(': ', 1)[1] for k in ks))
