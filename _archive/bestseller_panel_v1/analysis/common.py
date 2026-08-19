"""Shared machinery for the trend-lead analyses (v4: expanded attributes).

Universe (ATTRS): one monthly depop-share + equal-retailer retail-share pair
per attribute, 2021-01..2026-07, percentage points, grouped into categories:

  pattern (10)     from pattern_shares_20260805.json — the validated series
  silhouette (10)  from baggy_data.json ('Wide share' aggregate dropped — it
                   double-counts its member styles inside the cluster)
  13 new categories (~70) from attr_shares_20260806.json (build_attr_series.py
                   over the full_run + sem_pass semantic rows)

PROVENANCE NOTE: pattern/silhouette retail series were built with the
original vector-mean aggregation; the new categories use first-row top-1
shares (see build_attr_series.py). Depop sides agree at r=1.00 where they
overlap; retail sides differ in the r=0.3-0.8 range. Cross-category
comparisons should keep that in mind.

Inference clusters at the CATEGORY level (15 clusters) — attributes within a
category are mechanically dependent (shares sum toward 1) and silhouette/
pattern families co-move, so attribute-level clusters would overstate
independence.

Shared knobs (identical to v3): MOM_W=3, Z=1.0, REFRACTORY=12, HIT=0.25,
H=(3,12), MED_W=24.
"""
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_START, DATA_END = "2021-01", "2026-07"

# v5 pruning. color: conceptually non-trending for this measurement — many
# products are offered in multiple colorways and the image shows an arbitrary
# one. The rest fail the CV cross-image consistency check (cv_consistency.py,
# within-product top-1 kappa < 0.40; measured on 25-150 multi-image products
# per category, so a coarse gate): fit 0.19, hem_length 0.19, closure 0.24,
# neckline 0.25, top_length 0.25, sleeve_length 0.38.
EXCLUDED_CATEGORIES = {"color", "fit", "hem_length", "closure", "neckline",
                       "top_length", "sleeve_length"}

MOM_W = 3
Z = 1.0
REFRACTORY = 12
HIT = 0.25
H = (3, 12)
MED_W = 24


def _arr(v, n):
    a = np.array([np.nan if x is None else x for x in v], float)
    assert len(a) == n, f"series length {len(a)} != {n}"
    return a


def load_attrs():
    """Returns (months, attrs) with attrs[name] = dict(category, dep, ret)."""
    pat = json.load(open(os.path.join(HERE, "data", "pattern_shares_20260805.json")))
    bag = json.load(open(os.path.join(HERE, "data", "baggy_data.json")))
    new = json.load(open(os.path.join(HERE, "data", "attr_shares_20260806.json")))

    months = new["months"]
    n = len(months)
    i0 = pat["months"].index(DATA_START)
    i1 = pat["months"].index(DATA_END) + 1
    assert pat["months"][i0:i1] == months and bag["months"][i0:i1] == months

    attrs = {}
    for p in pat["patterns"]:
        if p == "Solid":
            continue
        attrs[f"pattern: {p}"] = {
            "category": "pattern",
            "dep": _arr(pat["depop"][p]["raw"][i0:i1], n),
            "ret": _arr(pat["retail_eq"][p]["raw"][i0:i1], n)}
    for p in bag["patterns"]:
        if p == "Wide share":
            continue
        attrs[f"silhouette: {p}"] = {
            "category": "silhouette",
            "dep": _arr(bag["depop"][p]["raw"][i0:i1], n),
            "ret": _arr(bag["retail_eq"][p]["raw"][i0:i1], n)}
    for name, v in new["attrs"].items():
        if v["category"] in ("pattern", "silhouette"):
            continue        # validated originals win for these categories
        if v["category"] in EXCLUDED_CATEGORIES:
            continue
        attrs[name] = {"category": v["category"],
                       "dep": _arr(v["dep"], n), "ret": _arr(v["ret"], n)}
    return months, attrs


def yoy(x):
    out = np.full(len(x), np.nan)
    out[12:] = x[12:] - x[:-12]
    return out


def momentum(a):
    """mean(last MOM_W) - mean(prior MOM_W) of the anomaly, z-scored."""
    n = len(a)
    m = np.full(n, np.nan)
    for i in range(2 * MOM_W - 1, n):
        rec = a[i - MOM_W + 1:i + 1]
        pri = a[i - 2 * MOM_W + 1:i - MOM_W + 1]
        if np.isnan(rec).all() or np.isnan(pri).all():
            continue
        m[i] = np.nanmean(rec) - np.nanmean(pri)
    s = np.nanstd(m)
    return m / s if s else m


def matched_rate(sig_lvl, ctl_lvl, ctl_hit):
    """Control hit rate reweighted to the signal level distribution
    (quartile bins of control levels)."""
    bins = np.quantile(ctl_lvl, [0, .25, .5, .75, 1.0])
    bins[0] -= 1
    bins[-1] += 1
    sb = np.digitize(sig_lvl, bins) - 1
    cb = np.digitize(ctl_lvl, bins) - 1
    num = den = 0.0
    for b in range(4):
        ns = (sb == b).sum()
        ch = ctl_hit[cb == b]
        if ns == 0 or len(ch) == 0:
            continue
        num += ns * ch.mean()
        den += ns
    return num / den if den else np.nan


def cluster_bootstrap(stat_fn, clusters, rng, B=2000):
    """Resample clusters (list of keys) with replacement; stat_fn(chosen)
    returns a scalar or None. Returns array of stats."""
    out = []
    for _ in range(B):
        chosen = [clusters[j] for j in rng.choice(len(clusters), len(clusters), replace=True)]
        s = stat_fn(chosen)
        if s is not None and not np.isnan(s):
            out.append(s)
    return np.array(out)
