#!/usr/bin/env python3
"""Build monthly attribute-share series from the gender-wall harvest: the
head of the analysis chain (feeds trend_episodes.py) and the gender-walls
dashboard.

Sample = products on each retailer's mens/womens "featured" wall that month
(Wayback captures, <=2 per month, deduped by image within retailer-gender-
month). Shares are SOFT (mean softmax probability per term) over CV-covered
wall members.

Series per term x gender:
  panel      equal-retailer mean of within-wall share, >= MIN_RETAILERS cells
  retailers  per-retailer within-wall share (null when cell n < MIN_K)
  dep        depop sold-item soft share among that month's classified sold
             items of the same gender (gender = Depop category taxonomy via
             join_depop_gender.py; men->mens, women->womens; kids/null dropped)

Guards:
  - cell (retailer, gender, month) needs >= MIN_K CV-covered members to vote;
    floors scale with the garment gate (ungated / bottoms / jeans+outerwear)
  - panel value needs >= MIN_RETAILERS voting cells
  - ungated categories (pattern/fabric/era_style) computed over clothing only;
    gated categories filter themselves (vector is null off-gate)
  - category universe = the 8 consistency-gated categories (see
    analysis/cv_consistency.py; no color, no fit/hem_length/closure/
    neckline/top_length/sleeve_length)

Output: analysis/data/gender_walls_20260813.json (116 months, 2017-01 on).
        The earlier 2020-start build (gender_walls_20260812.json) is kept
        because the shipped dashboard HTML inlines it.
Run: .venv-vision/bin/python analysis/build_gender_walls_series.py
"""
import glob
import hashlib
import json
import os
from collections import defaultdict

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
ROWS_DIR = os.path.join(ROOT, "vision_data", "rows", "gender_sem")
DEPOP_ROWS = os.path.join(ROOT, "vision_data", "rows")
MANIFEST = os.path.join(ROOT, "dataset", "out", "cv_manifest.jsonl")
PRODUCTS = os.path.join(ROOT, "dependent variables", "retail_bestsellers",
                        "out", "gender_walls_products.jsonl")
# 2026-08-13: START extended to 2017-01 after the pre-2020 depop restore
# (rows_pre2020.parquet in sem_pass, manifest reinclusion). Retail walls
# still begin 2020; panel cells before that are null. Old 2020-start output
# (gender_walls_20260812.json) kept for the live dashboard.
OUT = os.path.join(HERE, "data", "gender_walls_20260813.json")
BANK = json.load(open(os.path.join(ROOT, "vision", "configs", "term_banks_v1.json")))

START = "2017-01"
MIN_K_BY_CAT = {"pattern": 15, "fabric": 15, "era_style": 15,
                "silhouette": 6, "detail": 6, "rise": 6,
                "wash_texture": 5, "collar": 5}
# monthly floor for the per-gender depop sold sample (2026-08-13 Casey:
# flat >=30 for all categories; share SE at n=30 is ~9pp worst-case, rely
# on 3-mo smoothing in the dashboard)
MIN_K_DEP_BY_CAT = {c: 30 for c in ["pattern", "fabric", "era_style",
                                    "silhouette", "detail", "rise",
                                    "wash_texture", "collar"]}
UNGATED = {"pattern", "fabric", "era_style"}
NON_CLOTHING = {"shoes", "jewelry or accessory", "bag", "hat"}
MIN_RETAILERS = 3
CATS = list(MIN_K_BY_CAT)
GENDERS = ["mens", "womens"]

# ---------------- wall membership ----------------
seen = set()
members = []  # (retailer, gender, month, pid)
for ln in open(PRODUCTS):
    r = json.loads(ln)
    u = r.get("image_url")
    if not u:
        continue
    month = r["capture_ts"][:4] + "-" + r["capture_ts"][4:6]
    pid = f"gw:{r['retailer']}:{hashlib.sha1(u.encode()).hexdigest()[:16]}"
    key = (r["retailer"], r["gender"], month, pid)
    if key in seen:
        continue
    seen.add(key)
    members.append(key)
mem = pd.DataFrame(members, columns=["retailer", "gender", "month", "product_id"])
print(f"membership: {len(mem)} unique (retailer, gender, month, image) slots")

# ---------------- CV rows ----------------
cols = ["product_id", "sem_garment_type_top1"]
for c in CATS:
    cols += [f"sem_{c}_top1", f"sem_{c}_vector"]
frames = [pd.read_parquet(f, columns=cols)
          for f in sorted(glob.glob(os.path.join(ROWS_DIR, "*.parquet")))]
cv = pd.concat(frames, ignore_index=True).drop_duplicates("product_id")
print(f"cv: {len(cv)} classified wall images")

df = mem.merge(cv, on="product_id", how="inner")
print(f"joined: {len(df)} covered member-months "
      f"({100 * len(df) / len(mem):.0f}% of membership)")
df = df[df.month >= START]

# ---------------- depop side (gender-split) ----------------
dep_cols = ["product_id", "source", "sem_garment_type_top1"]
for c in CATS:
    dep_cols += [f"sem_{c}_top1", f"sem_{c}_vector"]
frames = []
for run in ("full_run", "sem_pass"):
    for f in sorted(glob.glob(os.path.join(DEPOP_ROWS, run, "rows_*.parquet"))):
        d = pd.read_parquet(f, columns=dep_cols)
        frames.append(d[d.source == "depop"].assign(_run=run))
dep = (pd.concat(frames, ignore_index=True)
       .sort_values("_run").drop_duplicates("product_id", keep="first"))
sold, dgen = {}, {}
for ln in open(MANIFEST):
    r = json.loads(ln)
    if r.get("source") == "depop" and r.get("sold_date"):
        sold[r["product_id"]] = r["sold_date"][:7]
        dgen[r["product_id"]] = r.get("gender")
dep["ym"] = dep.product_id.map(sold)
dep["gender"] = dep.product_id.map(dgen).map({"men": "mens", "women": "womens"})
dep = dep[dep.ym.notna() & (dep.ym >= START) & dep.gender.notna()]
print(f"depop: {len(dep)} classified sold items with gender, {START}+")

m1 = max(df.month.max(), dep.ym.max())
months = pd.period_range(START, m1, freq="M").astype(str).tolist()
midx = {m: i for i, m in enumerate(months)}
retailers = sorted(df.retailer.unique())

out = {"months": months, "retailers": retailers, "categories": {}, "meta": {
    "generated": "2026-08-12", "agg": "vector", "start": START,
    "min_k": MIN_K_BY_CAT, "min_k_dep": MIN_K_DEP_BY_CAT,
    "min_retailers": MIN_RETAILERS,
    "pattern_excludes": sorted(NON_CLOTHING),
    "notes": {
        "zara_womens": "archived wall is new-in, not featured",
        "coverage": "wall images frozen at the 2026-08-13 CV pass (39,863 "
                    "unique images); cells below MIN_K are null, not zero",
        "freepeople": "wall tiles are skeletons in most eras (thin coverage)"}}}

for c in CATS:
    terms = list(BANK["categories"][c]["terms"])
    vcol, tcol = f"sem_{c}_vector", f"sem_{c}_top1"
    sub = df.dropna(subset=[vcol])
    if c in UNGATED:
        sub = sub[~sub.sem_garment_type_top1.isin(NON_CLOTHING)]
    chk = sub.head(3000)
    agree = float(np.mean([terms[int(np.argmax(v))] == t1
                           for v, t1 in zip(chk[vcol], chk[tcol])]))
    assert agree > 0.995, f"{c}: vector/term-bank order mismatch ({agree:.3f})"

    V = pd.DataFrame(np.vstack(sub[vcol].to_numpy()), columns=terms, index=sub.index)
    grp = V.groupby([sub.retailer, sub.gender, sub.month])
    cell_n = grp.size()                    # (retailer, gender, month) -> n
    cell_share = grp.mean() * 100.0        # mean prob per term, in %

    # depop gender-split monthly soft shares
    dsub = dep.dropna(subset=[vcol])
    if c in UNGATED:
        dsub = dsub[~dsub.sem_garment_type_top1.isin(NON_CLOTHING)]
    dchk = dsub.head(3000)
    dagree = float(np.mean([terms[int(np.argmax(v))] == t1
                            for v, t1 in zip(dchk[vcol], dchk[tcol])]))
    assert dagree > 0.995, f"{c}: depop vector/term-bank order mismatch ({dagree:.3f})"
    DV = pd.DataFrame(np.vstack(dsub[vcol].to_numpy()), columns=terms, index=dsub.index)
    dgrp = DV.groupby([dsub.gender, dsub.ym])
    dep_n = dgrp.size()
    dep_share = dgrp.mean() * 100.0
    MIN_K_DEP = MIN_K_DEP_BY_CAT[c]

    MIN_K = MIN_K_BY_CAT[c]
    ok = cell_n[cell_n >= MIN_K]
    nmeta = {}
    for g in GENDERS:
        gcells = ok.xs(g, level="gender") if g in ok.index.get_level_values("gender") else pd.Series(dtype=int)
        voting = [0] * len(months)
        total = [0] * len(months)
        r_n = defaultdict(lambda: [0] * len(months))
        for (r, m), n in gcells.items():
            voting[midx[m]] += 1
            total[midx[m]] += int(n)
            r_n[r][midx[m]] = int(n)
        nmeta[g] = {"voting": voting, "total_n": total, "r_n": dict(r_n),
                    "dep_n": [int(dep_n.get((g, m), 0)) for m in months]}

    tdata = {}
    for t in terms:
        entry = {}
        for g in GENDERS:
            panel = [None] * len(months)
            rser = {}
            acc = defaultdict(list)  # month idx -> votes
            for (r, gg, m) in (i for i in ok.index if i[1] == g):
                v = round(float(cell_share.loc[(r, g, m), t]), 2)
                rser.setdefault(r, [None] * len(months))[midx[m]] = v
                acc[midx[m]].append(v)
            for i, votes in acc.items():
                if len(votes) >= MIN_RETAILERS:
                    panel[i] = round(float(np.mean(votes)), 2)
            dser = [round(float(dep_share.loc[(g, m), t]), 2)
                    if dep_n.get((g, m), 0) >= MIN_K_DEP else None
                    for m in months]
            vals = [v for v in panel if v is not None]
            entry[g] = {"panel": panel, "retailers": rser, "dep": dser,
                        "mean": round(float(np.mean(vals)), 2) if vals else None}
        tdata[t] = entry

    out["categories"][c] = {"terms": tdata, "n": nmeta}
    pv = [len([v for v in tdata[t][g]["panel"] if v is not None])
          for t in terms[:1] for g in GENDERS]
    print(f"{c}: {len(terms)} terms | wall n={len(sub)} dep n={len(dsub)} | "
          f"panel months mens/womens {pv[0]}/{pv[1]} | max voting m/w "
          f"{max(nmeta['mens']['voting'])}/{max(nmeta['womens']['voting'])}")

os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(out, open(OUT, "w"))
print(f"wrote {OUT} ({os.path.getsize(OUT) // 1024} KB)")
