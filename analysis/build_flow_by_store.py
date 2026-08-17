"""Emit PER-STORE monthly flow (introduction) counts per attribute term.

Same universe, filters, and flow-validity guards as
build_catalog_vs_depop_series.py (bulk-import cliffs, left-censored dead
first-capture cohorts, clothing-only for pattern, silhouette bottoms-gated) —
but keeps the (store, month) cells instead of averaging them, so analyses can
use cross-store structure (breadth of adoption) instead of a single vote mean.

Output: analysis/data/flow_by_store_20260810.json
  {months, min_k, categories: {cat: {stores: [...],
     tot: {store: [months]}, cnt: {term: {store: [months]}}}}}
tot = classified intro count for that category's denominator; cnt = intros
whose top-1 is the term. Ints, aligned to months.
"""
import glob
import json
import os
from collections import defaultdict

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
ROWS = os.path.join(ROOT, "vision_data", "rows")
OUT_DIR = os.path.join(ROOT, "dataset", "out")
OUT = os.path.join(HERE, "data", "flow_by_store_20260810.json")

START, END = "2019-01", "2026-07"
NON_CLOTHING = {"shoes", "jewelry or accessory", "bag", "hat"}
BULK_CLIFFS = {"forever21": "2025-07", "selfieleslie": "2022-01",
               "showmeyourmumu": "2019-06"}
# same consistency-gated universe as build_catalog_vs_depop_series.py
CATS = ["pattern", "silhouette", "fabric", "era_style", "detail", "rise",
        "wash_texture", "collar"]
UNGATED = {"pattern", "fabric", "era_style"}

months = pd.period_range(START, END, freq="M").astype(str).tolist()
midx = {m: i for i, m in enumerate(months)}

frames = []
for f in sorted(glob.glob(os.path.join(ROWS, "catalog_sem", "shard_*.parquet"))):
    frames.append(pd.read_parquet(f, columns=[
        "product_id", "source", "first_seen_date",
        "sem_garment_type_top1"] + [f"sem_{c}_top1" for c in CATS]))
cat = pd.concat(frames, ignore_index=True).drop_duplicates("product_id")
cat["ym"] = cat.first_seen_date.str[:7]

status = {}
with open(os.path.join(OUT_DIR, "cv_manifest_catalog.jsonl")) as f:
    for ln in f:
        r = json.loads(ln)
        status[r["product_id"]] = r["shelf_status"]
cat["dead"] = cat.product_id.map(status).eq("dead")

store_first_capture = {}
seen = set()
for ln in open(os.path.join(OUT_DIR, "shelf_captures.jsonl")):
    c = json.loads(ln)
    ym = c["ts"][:4] + "-" + c["ts"][4:6]
    if c["source"] not in seen or ym < store_first_capture[c["source"]]:
        store_first_capture[c["source"]] = ym
        seen.add(c["source"])

flow_ok = cat.ym.notna() & (cat.ym >= START) & (cat.ym <= END)
for s, cliff in BULK_CLIFFS.items():
    flow_ok &= ~((cat.source == s) & (cat.ym <= cliff))
first_cap = cat.source.map(store_first_capture)
flow_ok &= ~(cat.dead & first_cap.notna() & (cat.ym == first_cap))
cat = cat[flow_ok]

out = {"months": months, "min_k": 5, "categories": {}}
for c in CATS:
    col = f"sem_{c}_top1"
    sub = cat
    if c in UNGATED:
        sub = sub[~sub.sem_garment_type_top1.isin(NON_CLOTHING)]
    sub = sub.dropna(subset=[col])
    tot = defaultdict(lambda: [0] * len(months))
    cnt = defaultdict(lambda: defaultdict(lambda: [0] * len(months)))
    for s, ym, t in zip(sub.source, sub.ym, sub[col]):
        i = midx[ym]
        tot[s][i] += 1
        cnt[t][s][i] += 1
    out["categories"][c] = {
        "stores": sorted(tot),
        "tot": dict(tot),
        "cnt": {t: dict(d) for t, d in cnt.items()}}
    print(f"{c}: {len(tot)} stores, {len(cnt)} terms, {len(sub)} intro events")

json.dump(out, open(OUT, "w"))
print(f"wrote {OUT} ({os.path.getsize(OUT) // 1024} KB)")
