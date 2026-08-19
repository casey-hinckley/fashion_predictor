#!/usr/bin/env python3
"""Basic cross-venue lead-lag over certified trend episodes.

Input: analysis/data/trend_episodes_20260813_ext2017.csv (from
trend_episodes.py). Pairs depop/retail episodes within the same
(category, term, gender, direction) key when their spans overlap or sit
within MAX_SPAN_GAP months of each other (greedy nearest-start match).

Gap = retail start - depop start, months. Positive = depop first.

Honesty notes baked in:
  - pairs are NOT independent (mirror up/down of one wave, both genders of
    one trend); a (term, gender)-collapsed and a term-collapsed summary are
    printed alongside the pair-level one
  - start_censored on either side -> onset is a bound, not a date; such
    pairs are flagged and excluded from the primary point estimates
  - retail's noisier panel means higher floors and potentially LATER
    certification of a simultaneous move; the floor-asymmetry check tests
    whether gaps track (retail floor - depop floor)
  - profile sensitivity: gaps recomputed from full-profile-only and
    baseline-profile-only starts where both sides carry them

Output: analysis/data/lead_pairs_ext2017.csv, analysis/figs/lead_gaps_ext2017.png
        EPISODES_FRAME=window2020 -> analysis/data/lead_pairs_20260813.csv
        (n=28, median +10.5, the report's matched-window headline frame) and
        analysis/figs/lead_gaps.png.
Run: .venv-vision/bin/python analysis/lead_lag.py
     EPISODES_FRAME=window2020 .venv-vision/bin/python analysis/lead_lag.py
"""
import math
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
# Frame follows trend_episodes.py (EPISODES_FRAME, default ext2017):
#   ext2017    -> lead_pairs_ext2017.csv (23 pairs, extended frame)
#   window2020 -> lead_pairs_20260813.csv (28 pairs, matched-window
#                 certified-start frame: the +10.5 / 19-9 headline)
FRAME = os.environ.get("EPISODES_FRAME", "ext2017")
if FRAME == "ext2017":
    EPS_CSV = os.path.join(HERE, "data", "trend_episodes_20260813_ext2017.csv")
    OUT_CSV = os.path.join(HERE, "data", "lead_pairs_ext2017.csv")
    OUT_PNG = os.path.join(HERE, "figs", "lead_gaps_ext2017.png")
elif FRAME == "window2020":
    EPS_CSV = os.path.join(HERE, "data", "trend_episodes_20260813.csv")
    OUT_CSV = os.path.join(HERE, "data", "lead_pairs_20260813.csv")
    OUT_PNG = os.path.join(HERE, "figs", "lead_gaps.png")
else:
    raise SystemExit(f"unknown EPISODES_FRAME={FRAME!r} (ext2017 | window2020)")

MAX_SPAN_GAP = 12  # months between spans for a non-overlapping match
KEY = ["category", "term", "gender", "direction"]


def mi(ym):
    """'YYYY-MM' -> month index."""
    if not isinstance(ym, str) or not ym:
        return None
    return (int(ym[:4]) - 2020) * 12 + int(ym[5:7]) - 1


def sign_test(pos, neg):
    """Exact two-sided sign test p-value (ties dropped upstream)."""
    n = pos + neg
    if n == 0:
        return float("nan")
    tail = sum(math.comb(n, i) for i in range(min(pos, neg) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def summarize(gaps, label):
    g = np.asarray(gaps, float)
    if not len(g):
        print(f"  {label}: no pairs")
        return
    pos, neg = int((g > 0).sum()), int((g < 0).sum())
    print(f"  {label}: n={len(g)}  median {np.median(g):+.1f} mo  "
          f"IQR [{np.percentile(g, 25):+.0f}, {np.percentile(g, 75):+.0f}]  "
          f"depop-first {pos} / retail-first {neg} / tie {len(g) - pos - neg}  "
          f"sign-test p={sign_test(pos, neg):.3f}")


def main():
    eps = pd.read_csv(EPS_CSV).fillna({"start_full": "", "start_base": ""})

    pairs, used = [], set()
    for key, sub in eps.groupby(KEY):
        dep = sub[sub.venue == "depop"].sort_values("start")
        ret = sub[sub.venue == "retail"].sort_values("start")
        for d in dep.itertuples():
            best = None
            for r in ret.itertuples():
                if r.Index in used:
                    continue
                span_gap = max(mi(r.start) - mi(d.end), mi(d.start) - mi(r.end))
                if span_gap > MAX_SPAN_GAP:
                    continue
                dist = abs(mi(r.start) - mi(d.start))
                if best is None or dist < best[0]:
                    best = (dist, r)
            if best:
                r = best[1]
                used.add(r.Index)
                gap_full = (mi(r.start_full) - mi(d.start_full)
                            if r.start_full and d.start_full else None)
                gap_base = (mi(r.start_base) - mi(d.start_base)
                            if r.start_base and d.start_base else None)
                pairs.append(dict(
                    category=d.category, term=d.term, gender=d.gender,
                    direction=d.direction,
                    depop_start=d.start, depop_end=d.end,
                    retail_start=r.start, retail_end=r.end,
                    gap=mi(r.start) - mi(d.start),
                    gap_full=gap_full, gap_base=gap_base,
                    onset_uncertain=bool(d.start_censored or r.start_censored),
                    still_growing=bool(d.end_censored or r.end_censored),
                    depop_floor=d.floor, retail_floor=r.floor,
                    cum_area=round(d.cum_area + r.cum_area, 1)))

    pr = pd.DataFrame(pairs).sort_values("gap", ascending=False)
    pr.to_csv(OUT_CSV, index=False)

    matched_ids = used | set()  # retail matched; depop matched = len(pairs)
    n_dep = (eps.venue == "depop").sum()
    n_ret = (eps.venue == "retail").sum()
    print(f"{len(eps)} episodes -> {len(pr)} cross-venue pairs "
          f"(depop matched {len(pr)}/{n_dep}, retail {len(used)}/{n_ret})")

    clean = pr[~pr.onset_uncertain]
    print(f"\nlead gaps (retail start - depop start; + = depop first):")
    summarize(clean.gap, "pairs, onset-clean       ")
    summarize(pr.gap, "pairs, incl censored     ")
    summarize(clean[clean.direction == "up"].gap, "climbs only              ")
    summarize(clean[clean.direction == "down"].gap, "declines only            ")
    summarize(clean.gap_full.dropna(), "full-profile starts      ")
    summarize(clean.gap_base.dropna(), "baseline-profile starts  ")
    tg = clean.groupby(["term", "gender"]).gap.mean()
    summarize(tg, "collapsed to term x gender")
    summarize(clean.groupby("term").gap.mean(), "collapsed to term        ")

    # measurement-asymmetry check: does "depop first" just track retail's
    # higher detection floor?
    fa = clean.retail_floor - clean.depop_floor
    rho = pd.Series(clean.gap.values).corr(pd.Series(fa.values),
                                           method="spearman")
    print(f"\nfloor-asymmetry check: median retail floor "
          f"{clean.retail_floor.median():.2f} vs depop {clean.depop_floor.median():.2f}; "
          f"spearman(gap, retail_floor - depop_floor) = {rho:+.2f} "
          f"(near 0 = leads are not a detection-latency artifact)")

    print("\npair table (onset-clean, sorted by gap):")
    cols = ["term", "gender", "direction", "depop_start", "retail_start",
            "gap", "gap_full", "gap_base", "still_growing"]
    print(clean[cols].to_string(index=False))
    if len(pr) > len(clean):
        print("\ncensored-onset pairs (gap is a bound, not a date):")
        print(pr[pr.onset_uncertain][cols].to_string(index=False))

    # venue-only episodes: certified one side, nothing matchable on the other
    matched_dep_keys = {(p["category"], p["term"], p["gender"], p["direction"],
                         p["depop_start"]) for p in pairs}
    solo = []
    for e in eps.itertuples():
        k = (e.category, e.term, e.gender, e.direction, e.start)
        if e.venue == "depop" and k not in matched_dep_keys:
            solo.append(e)
        elif e.venue == "retail" and e.Index not in used:
            solo.append(e)
    sv = pd.DataFrame([dict(venue=e.venue, term=e.term, gender=e.gender,
                            direction=e.direction, start=e.start, end=e.end,
                            cum_area=e.cum_area) for e in solo])
    print(f"\nvenue-only episodes: "
          f"{(sv.venue == 'depop').sum()} depop-only, "
          f"{(sv.venue == 'retail').sum()} retail-only; top by cum_area:")
    print(sv.sort_values("cum_area", ascending=False).head(12)
          .to_string(index=False))

    plot(pr)
    return pr


def plot(pr):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    d = pr.sort_values("gap").reset_index(drop=True)
    lab = [f"{r.term} · {r.gender[0].upper()} · {r.direction}"
           for r in d.itertuples()]
    color = ["#2a78d6" if g > 0 else "#eb6834" if g < 0 else "#8a8a8a"
             for g in d.gap]
    fig, ax = plt.subplots(figsize=(7.5, 0.32 * len(d) + 1.6))
    ax.barh(range(len(d)), d.gap, color=color, height=0.62)
    for i, r in enumerate(d.itertuples()):
        if r.onset_uncertain:
            ax.plot(r.gap, i, "o", mfc="white", mec="#555", ms=5, zorder=3)
    ax.axvline(0, color="#444", lw=1)
    ax.set_yticks(range(len(d)), lab, fontsize=7.5)
    ax.set_xlabel("retail start − depop start, months  (bar → toward the "
                  "later venue; blue = depop led, orange = retail led)",
                  fontsize=8.5)
    ax.set_title("Cross-venue lead gaps per matched trend episode\n"
                 "(hollow dot = onset censored at window edge)",
                 fontsize=10, loc="left")
    ax.grid(axis="x", color="#000", alpha=0.07)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax.tick_params(left=False)
    fig.tight_layout()
    fig.savefig(OUT_PNG, dpi=140, facecolor="white")
    print(f"\nwrote {OUT_PNG} and {OUT_CSV}")


if __name__ == "__main__":
    main()
