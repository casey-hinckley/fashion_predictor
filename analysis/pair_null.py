#!/usr/bin/env python3
"""Permutation null for the cross-venue pair count.

Question: given each venue's episodes at their actual times, how many
term-matched pairs arise by coincidence? Depop episodes stay fixed; retail
episode-SETS (each scannable retail series' full episode list, real dates/
durations/directions attached, including empty lists) are randomly
reassigned across retail (category, term) keys WITHIN gender (conservative:
preserves gender structure, gives coincidence its best shot). The identical
pairing rule then runs: same key, same direction, spans overlap or within
12 months, greedy nearest-start.

Report: real pair count vs null mean / 5th-95th / p; null gap distribution
(should be ~symmetric around 0, companion check for the observed ordering).
Run: .venv-vision/bin/python analysis/pair_null.py
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import trend_episodes as te  # noqa: E402

N_PERM = 1000
MAX_SPAN_GAP = 12
mi = lambda ym: (int(ym[:4]) - 2020) * 12 + int(ym[5:7]) - 1  # noqa: E731

# Frame follows trend_episodes.py (EPISODES_FRAME env, default ext2017).
# ext2017 -> co-occurrence stats of analysis/README.md §7 (score p=.033, count
# p=.012; ordering null NOT centered there). window2020 -> the matched-window
# ordering test of analysis/README.md §8 (null centered on 0; median +10.5,
# p=.027).
eps = pd.read_csv(te.OUT_CSV)
print(f"frame={te.FRAME}: episodes from {os.path.basename(te.OUT_CSV)}")
series = te.load_series()

# episode lists per venue key; scannable-but-quiet retail keys = empty sets
dep_sets, ret_sets = {}, {}
for s in series:
    key = (s["cat"], s["term"], s["gender"])
    (dep_sets if s["venue"] == "depop" else ret_sets).setdefault(key, [])
for e in eps.itertuples():
    key = (e.category, e.term, e.gender)
    tgt = dep_sets if e.venue == "depop" else ret_sets
    tgt.setdefault(key, []).append(
        dict(direction=e.direction, s=mi(e.start), e=mi(e.end),
             a=float(e.cum_area)))


def count_pairs(assign):
    """assign: retail key -> episode list. Returns (n_pairs, gaps, score).
    score = sum over pairs of min(cum_area_depop, cum_area_retail): the
    PRIMARY co-occurrence statistic (pre-specified 2026-08-13; the count is
    the baseline). A real shared trend is substantial on BOTH venues; a
    coincidence pair is typically one real episode grazing a noise-grade
    one, so its min is small."""
    n, gaps, score = 0, [], 0.0
    for key, deps in dep_sets.items():
        rets = assign.get(key, [])
        used = set()
        for d in sorted(deps, key=lambda x: x["s"]):
            best = None
            for j, r in enumerate(rets):
                if j in used or r["direction"] != d["direction"]:
                    continue
                if max(r["s"] - d["e"], d["s"] - r["e"]) > MAX_SPAN_GAP:
                    continue
                dist = abs(r["s"] - d["s"])
                if best is None or dist < best[0]:
                    best = (dist, j)
            if best:
                used.add(best[1])
                n += 1
                gaps.append(rets[best[1]]["s"] - d["s"])
                score += min(d["a"], rets[best[1]]["a"])
    return n, gaps, score


real_n, real_gaps, real_score = count_pairs(ret_sets)
print(f"real pairing: {real_n} pairs (must match lead_lag.py's count), "
      f"score {real_score:.0f}")

rng = np.random.default_rng(20260813)
null_ns, null_scores, null_gaps, null_medians, null_posfrac = [], [], [], [], []
for _ in range(N_PERM):
    assign = {}
    for g in ("mens", "womens"):
        keys = [k for k in ret_sets if k[2] == g]
        sets_ = [ret_sets[k] for k in keys]
        for k, i in zip(keys, rng.permutation(len(keys))):
            assign[k] = sets_[i]
    n, gp, sc = count_pairs(assign)
    null_ns.append(n)
    null_scores.append(sc)
    null_gaps.extend(gp)
    if gp:
        null_medians.append(float(np.median(gp)))
        null_posfrac.append(float(np.mean(np.array(gp) > 0)))

null_ns = np.array(null_ns)
null_scores = np.array(null_scores)
p = float(np.mean(null_ns >= real_n))
ps = float(np.mean(null_scores >= real_score))
print(f"\nnull ({N_PERM} perms, retail episode-sets shuffled within gender):")
print(f"  PRIMARY min-cum-area score: real {real_score:.0f}  null mean "
      f"{null_scores.mean():.0f}  5th-95th "
      f"[{np.percentile(null_scores, 5):.0f}, "
      f"{np.percentile(null_scores, 95):.0f}]  max {null_scores.max():.0f}")
print(f"  p(null >= real) = {ps:.4f}"
      + (f"  (0/{N_PERM} -> report as p < {1 / N_PERM:.3f})" if ps == 0
         else ""))
print(f"  baseline pair count: real {real_n}  null mean {null_ns.mean():.1f}"
      f"  5th-95th [{np.percentile(null_ns, 5):.0f}, "
      f"{np.percentile(null_ns, 95):.0f}]  p = {p:.4f}")
ng = np.array(null_gaps)
print(f"\nnull gap distribution (pooled, n={len(ng)}): "
      f"median {np.median(ng):+.1f}  mean {ng.mean():+.1f}  "
      f"depop-first {100 * np.mean(ng > 0):.0f}% / retail-first "
      f"{100 * np.mean(ng < 0):.0f}%")
rg = np.array(real_gaps)
print(f"real gap distribution              (n={len(rg)}): "
      f"median {np.median(rg):+.1f}  mean {rg.mean():+.1f}  "
      f"depop-first {100 * np.mean(rg > 0):.0f}% / retail-first "
      f"{100 * np.mean(rg < 0):.0f}%")

# ordering significance: per-permutation median gap and depop-first share
nm, npf = np.array(null_medians), np.array(null_posfrac)
rmed, rpos = float(np.median(rg)), float(np.mean(rg > 0))
print(f"\nordering vs null (per-permutation statistics):")
print(f"  median gap: null 5th-95th [{np.percentile(nm, 5):+.1f}, "
      f"{np.percentile(nm, 95):+.1f}]  real {rmed:+.1f}  "
      f"p(null >= real) = {np.mean(nm >= rmed):.4f}")
print(f"  depop-first share: null 5th-95th [{np.percentile(npf, 5):.2f}, "
      f"{np.percentile(npf, 95):.2f}]  real {rpos:.2f}  "
      f"p(null >= real) = {np.mean(npf >= rpos):.4f}")
