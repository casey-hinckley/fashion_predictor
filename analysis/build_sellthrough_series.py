"""Sell-through (fast-exit) demand series from the archived shelf data.

Motivation: the shelf/flow series measure SUPPLY (what stores stocked). Demand
shows up in the shelf data as EXIT SPEED — trendy stores auto-hide sold-out
products (live catalog shows zero available=False), so a product seen in
exactly one monthly sitemap capture and gone by the next sold through (or was
pulled) within weeks. That's the bestseller signature, measurable per product
for every store 2022-06 -> 2026-02 — the demand-side DV the wall panel can't
provide for the trendy segment.

Per (store, handle): entry = first capture month containing it, exit = last.
Classification (capture-cadence aware, using each store's own capture
calendar):
  censored  exit is the store's final capture month (may still be alive), OR
            single-sighting whose next capture is > MAX_GAP months later
            (can't distinguish fast from slow) -> excluded
  fast      seen in exactly ONE capture month and the store's next capture
            was <= MAX_GAP months after entry (gone within ~a month or two)
  slow      everything else (survived >= 2 captures)
Interior absences don't create exits (span = first..last sighting).

Series per attribute term (soft mean-probability, same as the dashboard):
  fast[m] = equal-store vote of the term's mean prob among FAST products
            entering month m (store votes with >= MIN_K_FAST classified fast
            entrants)
  all[m]  = same among ALL classified entrants (the flow composition,
            restricted to classifiable-exit products)
fast > all  => the attribute is over-represented among quick sell-outs =
demand heat beyond what assortment share shows.

Caveats: exits also include quick clearance pulls (assumed minority for
1-capture lifetimes); right-censoring truncates the last ~2 months of the
window; per-store capture gaps handled by the MAX_GAP rule, not ignored.

Output: analysis/data/sellthrough_20260810.json
Prototype categories: pattern + silhouette (extension to the other six is
mechanical — same vector maps as build_catalog_vs_depop_series AGG=vector).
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
OUT = os.path.join(HERE, "data", "sellthrough_20260810.json")

START, END = "2022-06", "2026-02"
ENTRY_END = "2025-11"  # entries after this lack follow-up: survivors are
                       # right-censored out, so "all" degenerates into "fast"
MAX_GAP = 2        # months to the store's next capture for a fast call

# Store tiers (2026-08-10 decision):
#   culturekings: EXCLUDED — 21% of its fast exits are rename churn
#   dollskill:    held out of the headline (marketplace/dropship: delisting
#                 strands no inventory, so removal is ambiguous; also 53% of
#                 all fast exits would dominate any pooled series) — emitted
#                 as its own diagnostic series (fast_dk) to test empirically
#                 whether its removals track heat (sell-out) or anti-track
#                 (failure delisting)
EXCLUDE = {"culturekings"}
HOLDOUT = "dollskill"
MIN_K_FAST = 5     # store-month classified fast entrants to vote
MIN_K_ALL = 10     # store-month classified entrants to vote
MIN_STORES = 3
MIN_DK_FAST = 20   # dollskill pooled monthly floor
CATS = ["pattern", "silhouette"]
NON_CLOTHING = {"shoes", "jewelry or accessory", "bag", "hat"}
UNGATED = {"pattern"}
BANK = json.load(open(os.path.join(ROOT, "vision", "configs", "term_banks_v1.json")))

months = pd.period_range(START, END, freq="M").astype(str).tolist()
midx = {m: i for i, m in enumerate(months)}


def mdiff(a, b):
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


# ---- shelf membership ----
digest_handles = {}
for ln in open(os.path.join(OUT_DIR, "shelf_products.jsonl")):
    r = json.loads(ln)
    digest_handles[r["digest"]] = [p["handle"] for p in r["products"]]
shelf = defaultdict(set)
for ln in open(os.path.join(OUT_DIR, "shelf_captures.jsonl")):
    c = json.loads(ln)
    hs = digest_handles.get(c["digest"])
    ym = c["ts"][:4] + "-" + c["ts"][4:6]
    if hs and ym >= START:
        shelf[(c["source"], ym)].update(hs)

cap_months = defaultdict(list)          # store -> sorted capture months
for (s, ym) in sorted(shelf):
    cap_months[s].append(ym)

# ---- per-(store,handle) lifespan -> fast/slow/censored ----
seen = defaultdict(set)                  # (store, handle) -> capture months
for (s, ym), hs in shelf.items():
    for h in hs:
        seen[(s, h)].add(ym)

klass = {}                               # (store, handle) -> (entry, 'fast'|'slow')
n_cens = 0
for (s, h), ms_ in seen.items():
    entry, exit_ = min(ms_), max(ms_)
    C = cap_months[s]
    if exit_ == C[-1]:
        n_cens += 1
        continue
    if len(ms_) == 1:
        nxt = next((c for c in C if c > entry), None)
        if nxt is None or mdiff(entry, nxt) > MAX_GAP:
            n_cens += 1
            continue
        klass[(s, h)] = (entry, "fast")
    else:
        klass[(s, h)] = (entry, "slow")

n_fast = sum(1 for _, k in klass.values() if k == "fast")
print(f"lifespans: {len(seen)} (store,handle) | classified {len(klass)} "
      f"({n_fast} fast = {100 * n_fast / len(klass):.1f}%) | censored {n_cens}")

# ---- attributes (soft vectors) ----
gt = {}
for f in sorted(glob.glob(os.path.join(ROWS, "catalog_sem", "shard_*.parquet"))):
    d = pd.read_parquet(f, columns=["product_id", "sem_garment_type_top1"])
    gt.update(zip(d.product_id, d.sem_garment_type_top1))

out = {"months": months, "categories": {}, "meta": {
    "generated": "2026-08-10", "max_gap": MAX_GAP, "entry_end": ENTRY_END,
    "exclude": sorted(EXCLUDE), "holdout": HOLDOUT,
    "min_k": {"fast": MIN_K_FAST, "all": MIN_K_ALL, "stores": MIN_STORES},
    "fast_rate": round(n_fast / len(klass), 4)}}

for c in CATS:
    terms = list(BANK["categories"][c]["terms"])
    vcol = f"sem_{c}_vector"
    vmap = {}
    for f in sorted(glob.glob(os.path.join(ROWS, "catalog_sem", "shard_*.parquet"))):
        d = pd.read_parquet(f, columns=["product_id", vcol]).dropna(subset=[vcol])
        vmap.update(zip(d.product_id, d[vcol]))

    # per (store, entry-month, class): sum vector + count
    acc = defaultdict(lambda: [np.zeros(len(terms)), 0])
    for (s, h), (entry, k) in klass.items():
        if entry > ENTRY_END or entry not in midx or s in EXCLUDE:
            continue
        pid = f"cat|{s}|{h}"
        v = vmap.get(pid)
        if v is None:
            continue
        if c in UNGATED and gt.get(pid) in NON_CLOTHING:
            continue
        for key in ((s, entry, k), (s, entry, "all")):
            a = acc[key]
            a[0] += v
            a[1] += 1

    stores = sorted({s for (s, m, k) in acc if s != HOLDOUT})

    def voters(m):
        return [s for s in stores
                if acc.get((s, m, "fast"), [None, 0])[1] >= MIN_K_FAST
                and acc.get((s, m, "all"), [None, 0])[1] >= MIN_K_ALL]

    vstores = {m: voters(m) for m in months}
    cdata = {"terms": {},
             "fast_stores": [len(vstores[m]) for m in months],
             "fast_n": [int(sum(acc.get((s, m, "fast"), [None, 0])[1]
                                for s in vstores[m])) for m in months]}
    for ti, t in enumerate(terms):
        fast_s, all_s, dk_s = [], [], []
        for m in months:
            vs = vstores[m]
            fv = [acc[(s, m, "fast")][0][ti] / acc[(s, m, "fast")][1] for s in vs]
            av = [acc[(s, m, "all")][0][ti] / acc[(s, m, "all")][1] for s in vs]
            fast_s.append(round(100 * float(np.mean(fv)), 3) if len(vs) >= MIN_STORES else None)
            all_s.append(round(100 * float(np.mean(av)), 3) if len(vs) >= MIN_STORES else None)
            dk = acc.get((HOLDOUT, m, "fast"))
            dk_s.append(round(100 * dk[0][ti] / dk[1], 3)
                        if dk and dk[1] >= MIN_DK_FAST else None)
        means = {}
        for k, ser in (("fast", fast_s), ("all", all_s), ("fast_dk", dk_s)):
            vals = [v for v in ser if v is not None]
            if vals:
                means[k] = round(float(np.mean(vals)), 2)
        cdata["terms"][t] = {"fast": fast_s, "all": all_s, "fast_dk": dk_s,
                             "means": means}
    out["categories"][c] = cdata
    ok = sum(1 for m in months if len(vstores[m]) >= MIN_STORES)
    print(f"{c}: {len(terms)} terms | months with >={MIN_STORES} voting stores: "
          f"{ok}/{len(months)} | voting-store max {max(len(v) for v in vstores.values())}")

json.dump(out, open(OUT, "w"))
print(f"wrote {OUT} ({os.path.getsize(OUT) // 1024} KB)")

# ---- quick validation prints ----
print("\n== heat check: fast (sell-through) vs all (assortment) ==")
for c, t in (("pattern", "polka dots"), ("silhouette", "baggy"), ("silhouette", "skinny")):
    d = out["categories"][c]["terms"][t]
    pairs = [(m, f, a) for m, f, a in zip(months, d["fast"], d["all"])
             if f is not None and a is not None]
    print(f"{t:12s} means fast={d['means'].get('fast')} all={d['means'].get('all')}")
    for m, f, a in pairs[-6:]:
        print(f"   {m}  fast {f:5.1f}  all {a:5.1f}  ratio {f / a if a else float('nan'):.2f}")

# construct validation vs the wall (bestseller demand) where both exist
print("\n== correlation with WALL bestseller series (demand construct check) ==")
wallp = json.load(open(os.path.join(HERE, "data", "pattern_shares_20260805.json")))
wallb = json.load(open(os.path.join(HERE, "data", "baggy_data.json")))
for label, wall, wm, c, t in (("Polka dots", wallp["retail_eq"]["Polka dots"]["raw"], wallp["months"], "pattern", "polka dots"),
                              ("Baggy", wallb["retail_eq"]["Baggy"]["raw"], wallb["months"], "silhouette", "baggy")):
    w = {m: v for m, v in zip(wm, wall) if v is not None}
    d = out["categories"][c]["terms"][t]
    for k in ("fast", "all", "fast_dk"):
        xs, ys = [], []
        for m, v in zip(months, d[k]):
            if v is not None and m in w:
                xs.append(v)
                ys.append(w[m])
        if len(xs) >= 12:
            r = float(np.corrcoef(xs, ys)[0, 1])
            print(f"  {label:12s} wall vs {k:7s}: r={r:+.2f} (n={len(xs)} months)")

# dollskill diagnostic: does its fast composition co-move with the boutique
# consensus (sell-out reading) or anti-move (failure-delisting reading)?
print("\n== dollskill fast vs boutique-consensus fast, per term ==")
for c in CATS:
    rs = []
    for t, d in out["categories"][c]["terms"].items():
        xs = [(f, k) for f, k in zip(d["fast"], d["fast_dk"])
              if f is not None and k is not None]
        if len(xs) >= 12 and np.std([x[0] for x in xs]) > 0 and np.std([x[1] for x in xs]) > 0:
            rs.append(float(np.corrcoef([x[0] for x in xs], [x[1] for x in xs])[0, 1]))
    if rs:
        print(f"  {c}: median r={np.median(rs):+.2f} over {len(rs)} terms "
              f"(positive = dollskill removals track heat)")
