"""Build monthly depop-vs-trendy-retailer share series for the DV-2 study.

Three series per attribute term (pattern + silhouette categories):

  dep    depop sold-item share of that month's classified sales (IV)
  flow   trendy-retailer INTRODUCTION share: among products entering a
         store's assortment that month (created_at for survivors, first
         sitemap capture for dead), within-store share averaged across
         eligible stores (equal-store vote)
  shelf  trendy-retailer SHELF share: among products live on the store's
         sitemap that month, IPW-weighted within-store share averaged
         across eligible stores. Weights correct the per-(store,
         entry-cohort) image-sampling (cap 1000/cohort) so attributed
         products stand in for the full shelf universe.

Guards:
  - bulk-import cliffs excluded from flow (created_at invalid at/before)
  - each store's left-censored first-capture cohort of DEAD products is
    excluded from flow (they are "already on shelf", not introductions)
  - pattern shares computed over clothing only (no shoes/jewelry/bag/hat),
    same filter on both sides; silhouette is bottoms-gated by the vocab
  - store-month needs >= MIN_K attributed products to vote

Output: analysis/data/catalog_vs_depop_20260810.json
"""
import glob
import json
import os
from collections import defaultdict

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
ROWS = os.path.join(ROOT, "vision_data", "rows")
OUT_DIR = os.path.join(ROOT, "dataset", "out")

# AGG=top1: share = fraction of products whose top-1 is the term (hard).
# AGG=vector: share = mean softmax probability of the term (soft) — the
# relative-distribution-faithful aggregation; keeps each image's uncertainty
# instead of snapping boundary cases to a winner. Same gates either way.
AGG = os.environ.get("AGG", "top1")
OUT = os.path.join(HERE, "data",
                   f"catalog_vs_depop{'_vec' if AGG == 'vector' else ''}_20260810.json")
BANK = json.load(open(os.path.join(ROOT, "vision", "configs", "term_banks_v1.json")))

START, END = "2019-01", "2026-07"
MIN_K_FLOW, MIN_K_SHELF = 5, 30
MIN_STORES = 3  # a retail month needs >= this many voting stores to emit a share
# Category universe = CV categories passing the gates in common.py: color is
# conceptually non-trending (colorway-arbitrary image); fit/hem_length/closure/
# neckline/top_length/sleeve_length fail cross-image consistency (kappa<0.40).
# Monthly depop classified-n floors scale with each category's garment gate:
# ungated ~2k/mo -> 200; bottoms-gated -> 100; jeans/outerwear-gated -> 60.
MIN_K_DEP_BY_CAT = {"pattern": 200, "fabric": 200, "era_style": 200,
                    "silhouette": 100, "detail": 100, "rise": 100,
                    "wash_texture": 60, "collar": 60}
UNGATED = {"pattern", "fabric", "era_style"}  # scored for every garment type
NON_CLOTHING = {"shoes", "jewelry or accessory", "bag", "hat"}
# store: last invalid month (created_at stamped by platform migration)
BULK_CLIFFS = {"forever21": "2025-07", "selfieleslie": "2022-01",
               "showmeyourmumu": "2019-06"}
CATS = list(MIN_K_DEP_BY_CAT)

months = pd.period_range(START, END, freq="M").astype(str).tolist()
midx = {m: i for i, m in enumerate(months)}

# ---------------- depop side ----------------
frames = []
SEM_COLS = [f"sem_{c}_top1" for c in CATS]
for run in ("full_run", "sem_pass"):
    for f in sorted(glob.glob(os.path.join(ROWS, run, "rows_*.parquet"))):
        frames.append(pd.read_parquet(f, columns=[
            "product_id", "source", "sem_garment_type_top1"] + SEM_COLS).assign(_run=run))
dep = pd.concat(frames, ignore_index=True)
dep = dep[dep.source == "depop"].sort_values("_run").drop_duplicates("product_id", keep="first")

sold = {}
with open(os.path.join(OUT_DIR, "cv_manifest.jsonl")) as f:
    for ln in f:
        r = json.loads(ln)
        if r.get("source") == "depop" and r.get("sold_date"):
            sold[r["product_id"]] = r["sold_date"][:7]
dep["ym"] = dep.product_id.map(sold)
dep = dep[dep.ym.notna() & (dep.ym >= START) & (dep.ym <= END)]
print(f"depop: {len(dep)} classified sold items in window")

# ---------------- retail catalog side ----------------
frames = []
for f in sorted(glob.glob(os.path.join(ROWS, "catalog_sem", "shard_*.parquet"))):
    frames.append(pd.read_parquet(f, columns=[
        "product_id", "source", "first_seen_date",
        "sem_garment_type_top1"] + SEM_COLS))
cat = pd.concat(frames, ignore_index=True).drop_duplicates("product_id")
cat["handle"] = cat.product_id.str.split("|", n=2).str[2]
cat["ym"] = cat.first_seen_date.str[:7]

status = {}
with open(os.path.join(OUT_DIR, "cv_manifest_catalog.jsonl")) as f:
    for ln in f:
        r = json.loads(ln)
        status[r["product_id"]] = r["shelf_status"]
cat["dead"] = cat.product_id.map(status).eq("dead")
print(f"catalog: {len(cat)} attributed products, {cat.source.nunique()} stores")

# ---------------- shelf membership ----------------
digest_handles = {}
for ln in open(os.path.join(OUT_DIR, "shelf_products.jsonl")):
    r = json.loads(ln)
    digest_handles[r["digest"]] = [p["handle"] for p in r["products"]]

# (store, ym) -> set of handles live that month
shelf = defaultdict(set)
for ln in open(os.path.join(OUT_DIR, "shelf_captures.jsonl")):
    c = json.loads(ln)
    hs = digest_handles.get(c["digest"])
    if hs:
        shelf[(c["source"], c["ts"][:4] + "-" + c["ts"][4:6])].update(hs)

# entry cohort per (store, handle) = first shelf month containing it
cohort = {}
for (s, ym) in sorted(shelf):
    for h in shelf[(s, ym)]:
        cohort.setdefault((s, h), ym)
store_first_capture = {}
for (s, ym) in sorted(shelf):
    store_first_capture.setdefault(s, ym)

# cohort universe counts
uni = defaultdict(int)
for (s, h), ym in cohort.items():
    uni[(s, ym)] += 1
# cohort attributed counts
att_set = set(zip(cat.source, cat.handle))
att = defaultdict(int)
for (s, h), ym in cohort.items():
    if (s, h) in att_set:
        att[(s, ym)] += 1
w_cohort = {k: uni[k] / att[k] for k in uni if att.get(k)}
ws = np.array(list(w_cohort.values()))
print(f"shelf: {len(shelf)} store-months, {len(cohort)} (store,handle) pairs; "
      f"IPW weights median {np.median(ws):.2f} p95 {np.percentile(ws, 95):.1f} max {ws.max():.0f}")

cat["shelf_cohort"] = [cohort.get((s, h)) for s, h in zip(cat.source, cat.handle)]
cat["w"] = [w_cohort.get((s, c), np.nan) for s, c in zip(cat.source, cat.shelf_cohort)]

# flow validity: drop bulk cliffs + left-censored dead first-capture cohorts
flow_ok = cat.ym.notna() & (cat.ym >= START) & (cat.ym <= END)
for s, cliff in BULK_CLIFFS.items():
    flow_ok &= ~((cat.source == s) & (cat.ym <= cliff))
first_cap = cat.source.map(store_first_capture)
flow_ok &= ~(cat.dead & first_cap.notna() & (cat.ym == first_cap))
cat_flow = cat[flow_ok]
print(f"flow: {len(cat_flow)} introduction events kept "
      f"({len(cat) - len(cat_flow)} dropped by cliffs/censoring/window)")

# ---------------- share computation ----------------
def clothing(df, catcol):
    # ungated categories are scored on accessories/shoes too — restrict those
    # to clothing; gated categories (bottoms/jeans/outerwear) filter themselves
    if catcol.removeprefix("sem_").removesuffix("_top1") in UNGATED:
        df = df[~df.sem_garment_type_top1.isin(NON_CLOTHING)]
    return df.dropna(subset=[catcol])


def load_vec_map(c):
    """product_id -> softmax vector for category c, both sides.
    catalog ids are disjoint from depop ids; full_run wins over sem_pass."""
    vcol = f"sem_{c}_vector"
    parts = []
    for f in sorted(glob.glob(os.path.join(ROWS, "catalog_sem", "shard_*.parquet"))):
        parts.append(pd.read_parquet(f, columns=["product_id", vcol]).dropna(subset=[vcol]))
    for run in ("full_run", "sem_pass"):
        for f in sorted(glob.glob(os.path.join(ROWS, run, "rows_*.parquet"))):
            parts.append(pd.read_parquet(f, columns=["product_id", vcol]).dropna(subset=[vcol]))
    m = pd.concat(parts, ignore_index=True).drop_duplicates("product_id")
    return m.set_index("product_id")[vcol]

out = {"months": months, "categories": {}, "meta": {
    "generated": "2026-08-10",
    "agg": AGG,
    "min_k": {"flow": MIN_K_FLOW, "shelf": MIN_K_SHELF, "dep": MIN_K_DEP_BY_CAT},
    "bulk_cliffs": BULK_CLIFFS,
    "min_stores": MIN_STORES,
    "shelf_window": [min(ym for _, ym in shelf if ym >= START),
                     max(ym for _, ym in shelf if ym <= END)],
    "pattern_excludes": sorted(NON_CLOTHING),
    "excluded_categories": {
        "color": "colorway-arbitrary image, non-trending",
        "fit|hem_length|closure|neckline|top_length|sleeve_length":
            "CV cross-image consistency kappa < 0.40 (cv_consistency.py)"}}}

for c in CATS:
    print(f"[{c}] computing series...", flush=True)
    col = f"sem_{c}_top1"
    MIN_K_DEP = MIN_K_DEP_BY_CAT[c]
    dsub = clothing(dep, col)
    fsub = clothing(cat_flow, col)
    ssub = clothing(cat[cat.shelf_cohort.notna() & cat.w.notna()], col)

    if AGG == "vector":
        # soft shares: a product contributes its softmax probability to every
        # term. Represented as expected counts so the emission code below
        # (count / total) is identical for both modes.
        terms = list(BANK["categories"][c]["terms"])
        vmap = load_vec_map(c)
        dsub = dsub.assign(vec=dsub.product_id.map(vmap)).dropna(subset=["vec"])
        fsub = fsub.assign(vec=fsub.product_id.map(vmap)).dropna(subset=["vec"])
        ssub = ssub.assign(vec=ssub.product_id.map(vmap)).dropna(subset=["vec"])
        chk = dsub.head(3000)
        agree = float(np.mean([terms[int(np.argmax(v))] == t1
                               for v, t1 in zip(chk.vec, chk[col])]))
        assert agree > 0.995, f"{c}: vector/term-bank order mismatch (agree={agree:.3f})"

        dep_tot = dsub.groupby("ym").size()
        dep_cnt = (pd.DataFrame(np.vstack(dsub.vec.to_numpy()), columns=terms, index=dsub.index)
                   .groupby(dsub.ym).sum().stack().to_dict())
        f_tot = fsub.groupby(["source", "ym"]).size()
        f_cnt = (pd.DataFrame(np.vstack(fsub.vec.to_numpy()), columns=terms, index=fsub.index)
                 .groupby([fsub.source, fsub.ym]).sum().stack().to_dict())

        ssub = ssub.set_index(["source", "handle"])
        ssubP = pd.DataFrame(np.vstack(ssub.vec.to_numpy()), columns=terms, index=ssub.index)
        rows = []
        for (s, ym), hs in shelf.items():
            if not (START <= ym <= END):
                continue
            idx = ssub.index.intersection([(s, h) for h in hs])
            if len(idx) < MIN_K_SHELF:
                continue
            w = ssub.w.loc[idx]
            sh = ssubP.loc[idx].mul(w, axis=0).sum() / w.sum()
            rows.append((s, ym, len(idx), sh))
    else:
        terms = sorted(set(dsub[col]) | set(fsub[col]) | set(ssub[col]))

        # depop monthly totals/counts
        dep_tot = dsub.groupby("ym").size()
        dep_cnt = dsub.groupby(["ym", col]).size()

        # flow per store-month
        f_tot = fsub.groupby(["source", "ym"]).size()
        f_cnt = fsub.groupby(["source", "ym", col]).size()

        # shelf: explode membership per month (attributed members only)
        ssub = ssub.set_index(["source", "handle"])
        rows = []
        for (s, ym), hs in shelf.items():
            if not (START <= ym <= END):
                continue
            idx = [(s, h) for h in hs]
            sub = ssub.loc[ssub.index.intersection(idx)]
            if len(sub) < MIN_K_SHELF:
                continue
            wsum = sub.w.sum()
            shares = sub.groupby(col, observed=True).w.sum() / wsum
            rows.append((s, ym, len(sub), shares))

    dep_n, flow_k, shelf_k = [], [], []
    for m in months:
        dep_n.append(int(dep_tot.get(m, 0)))
        flow_k.append(int(sum(1 for (s, ym) in f_tot.index if ym == m and f_tot[(s, ym)] >= MIN_K_FLOW)))
        shelf_k.append(int(sum(1 for (s, ym, n, _) in rows if ym == m)))

    tdata = {}
    for t in terms:
        dseries, fseries, sseries = [], [], []
        for m in months:
            tot = dep_tot.get(m, 0)
            dseries.append(round(100.0 * dep_cnt.get((m, t), 0) / tot, 3) if tot >= MIN_K_DEP else None)
            votes = [f_cnt.get((s, m, t), 0) / f_tot[(s, m)]
                     for (s, ym) in f_tot.index if ym == m and f_tot[(s, m)] >= MIN_K_FLOW]
            fseries.append(round(100.0 * float(np.mean(votes)), 3) if len(votes) >= MIN_STORES else None)
            svotes = [float(sh.get(t, 0.0)) for (s, ym, n, sh) in rows if ym == m]
            sseries.append(round(100.0 * float(np.mean(svotes)), 3) if len(svotes) >= MIN_STORES else None)
        means = {k: round(float(np.mean([v for v in ser if v is not None])), 2)
                 for k, ser in (("dep", dseries), ("flow", fseries), ("shelf", sseries))
                 if any(v is not None for v in ser)}
        tdata[t] = {"dep": dseries, "flow": fseries, "shelf": sseries, "means": means}

    out["categories"][c] = {"dep_n": dep_n, "flow_stores": flow_k,
                            "shelf_stores": shelf_k, "terms": tdata}
    print(f"{c}: {len(terms)} terms | dep n range {min(dep_n)}-{max(dep_n)} | "
          f"flow stores max {max(flow_k)} | shelf stores max {max(shelf_k)}")

os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(out, open(OUT, "w"))
print(f"wrote {OUT} ({os.path.getsize(OUT)//1024} KB)")
