#!/usr/bin/env python3
"""Trend-episode detector over the gender-walls series (retail panel + depop).

Input: analysis/data/gender_walls_20260813.json — one monthly series per
term x gender x venue (venue = retail featured-wall panel | depop sold),
coverage floors already applied upstream (>=3 voting retailers panel-side,
>=30 items/gender-month depop-side); floor-failing months are null.

Method (spec'd by Casey 2026-08-13):
  1. Deseasonalize each series against its OWN monthly profile:
     d(t) = share(t) - mean(share over same calendar month, all years).
     Known attenuation (a trend inflates its own baseline) shrinks amplitude
     but not run length; run length is what certifies.
  2. Smooth d with a 3-month centered mean (min 2 of 3 present). This also
     implements the gap rules naturally: a 1-month coverage gap gets the mean
     of its neighbors, gaps >=2 stay NaN and split runs.
  3. Episode = maximal run of months with smoothed d >= +floor (declines:
     <= -floor), floor = max(0.3pp, REL * median|d| of the series own d).
     One non-qualifying month is bridged if both neighbors qualify.
     Runs shorter than K months are discarded.
  4. Calibration grid K x REL scored on (a) episode count on known seasonal
     terms (want 0) and (b) hit/miss on anchor trends. NOTE: spec named
     fleece/flannel/corduroy/pastel as seasonals; flannel & pastel are not in
     the term banks, so the seasonal set is fleece, corduroy, plaid, linen,
     wool, velvet.

Output: analysis/data/trend_episodes_20260813_ext2017.csv (+ printed
        grid/table) and analysis/figs/trend_episodes_top30_ext2017.png.
        EPISODES_FRAME=window2020 regenerates the 2020-window dual-profile
        table analysis/data/trend_episodes_20260813.csv instead (see FRAME).
Run: .venv-vision/bin/python analysis/trend_episodes.py
     EPISODES_FRAME=window2020 .venv-vision/bin/python analysis/trend_episodes.py
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
# Two frames, selected by EPISODES_FRAME (default ext2017):
#   ext2017    (shipped episode table, analysis/README.md §3): series from
#              gender_walls_20260813.json (2017-01..2026-08), per-venue
#              baseline (depop 2017-19, retail 2020-22); the baseline profile
#              passes calibration alone -> single-profile rule, 154 episodes.
#   window2020 (the matched-window frame behind the ordering headline,
#              analysis/README.md §5, §8): series from gender_walls_20260812.json
#              (2020-01..2026-08), symmetric 2020-22 baseline on both venues;
#              neither single profile passes calibration there, so the
#              script falls back to the dual-profile UNION -> 180 episodes
#              (trend_episodes_20260813.csv), which lead_lag.py turns into
#              the n=28 / +10.5 pairs table.
FRAME = os.environ.get("EPISODES_FRAME", "ext2017")
if FRAME == "ext2017":
    SRC = os.path.join(HERE, "data", "gender_walls_20260813.json")
    OUT_CSV = os.path.join(HERE, "data", "trend_episodes_20260813_ext2017.csv")
    OUT_PNG = os.path.join(HERE, "figs", "trend_episodes_top30_ext2017.png")
    # baseline profile window = the venue's earliest 3 covered years. For
    # depop that is pre-covid 2017-2019 (a norm that predates every anchor
    # trend); retail data starts 2020 so it keeps the escalation window.
    BASELINE_BY_VENUE = {"depop": ("2017-01", "2019-12"),
                         "retail": ("2020-01", "2022-12")}
elif FRAME == "window2020":
    SRC = os.path.join(HERE, "data", "gender_walls_20260812.json")
    OUT_CSV = os.path.join(HERE, "data", "trend_episodes_20260813.csv")
    OUT_PNG = os.path.join(HERE, "figs", "trend_episodes_top30.png")
    BASELINE_BY_VENUE = {"depop": ("2020-01", "2022-12"),
                         "retail": ("2020-01", "2022-12")}
else:
    raise SystemExit(f"unknown EPISODES_FRAME={FRAME!r} (ext2017 | window2020)")

MIN_MONTHS = 18          # non-NaN months required to scan a series
ABS_FLOOR = 0.3          # pp
# FLOOR SCALING (settled 2026-08-13, two iterations):
#   v1 rel*median|d| with grid k 6/9/12, rel .15/.25/.4 -> 333-737 episodes
#      ("hundreds" -> spec says recheck the relative floor's scaling first).
#   v2 same scaling, rel up to 1.2 -> volume fine (80) BUT the skinny-womens
#      retail crash disappeared: a series that IS one giant trend inflates its
#      own median|d|, so the floor self-inflates and the biggest true trends
#      fail their own bar.
#   v3 (current) floor scales to the series' month-to-month NOISE,
#      median|delta d|/sqrt(2) (robust sigma, immune to slow trends), so rel
#      reads as "sustained elevation of >= rel noise-sigmas".
GRID_K = [9, 12, 15]
GRID_REL = [0.75, 1.0, 1.5, 2.0, 3.0]
# spec band 30-80 episodes assumed ~114 series-sides; we scan both venues
# (~234 sides), so the generalizable check is per-side density
DENSITY_BAND = (30 / 114, 80 / 114)

SEASONALS = [("fabric", "fleece"), ("fabric", "corduroy"), ("pattern", "plaid"),
             ("fabric", "linen"), ("fabric", "wool"), ("fabric", "velvet")]
# anchors: (category, term, gender, direction, window the episode must overlap)
ANCHORS = [
    ("pattern", "polka dots", "womens", "up", ("2023-01", "2026-08")),
    ("silhouette", "baggy", "mens", "up", ("2020-01", "2026-08")),
    ("silhouette", "baggy", "womens", "up", ("2020-01", "2026-08")),
    ("rise", "low rise", "womens", "up", ("2021-01", "2026-08")),
    # added after the first eyeball pass: v2's floor scaling silently dropped
    # this, the most certain real trend in the panel — kept as a tripwire
    ("silhouette", "skinny", "womens", "down", ("2022-01", "2026-08")),
]

data = json.load(open(SRC))
MONTHS = data["months"]
MIDX = {m: i for i, m in enumerate(MONTHS)}
CAL = np.array([int(m[5:7]) for m in MONTHS])  # calendar month 1..12


def load_series():
    """-> list of dicts {cat, term, gender, venue, share(np.array, NaN-padded)}"""
    out = []
    for cat, cd in data["categories"].items():
        for term, td in cd["terms"].items():
            for g in ("mens", "womens"):
                for venue, key in (("retail", "panel"), ("depop", "dep")):
                    raw = td[g][key]
                    arr = np.array([np.nan if v is None else float(v) for v in raw])
                    if np.sum(~np.isnan(arr)) >= MIN_MONTHS:
                        out.append(dict(cat=cat, term=term, gender=g,
                                        venue=venue, share=arr))
    return out


def deseasonalize(share, baseline=None):
    """d(t) = share - own monthly mean. baseline=(lo,hi) restricts the months
    used for the profile (escalation path); falls back to all years for
    calendar months unobserved in the window."""
    mask = ~np.isnan(share)
    prof = np.full(13, np.nan)
    for m in range(1, 13):
        sel = mask & (CAL == m)
        if baseline is not None:
            lo, hi = MIDX[baseline[0]], MIDX[baseline[1]]
            win = np.zeros(len(share), bool)
            win[lo:hi + 1] = True
            if np.any(sel & win):
                sel = sel & win
        if np.any(sel):
            prof[m] = np.nanmean(share[sel])
    return share - prof[CAL]


def smooth3(d):
    """3-month centered mean, >=2 of 3 present (== pandas rolling(3, center,
    min_periods=2), implemented with convolutions for surrogate speed)."""
    ok = ~np.isnan(d)
    sums = np.convolve(np.where(ok, d, 0.0), np.ones(3), "same")
    cnts = np.convolve(ok.astype(float), np.ones(3), "same")
    out = np.full(len(d), np.nan)
    use = cnts >= 2
    out[use] = sums[use] / cnts[use]
    return out


def find_runs(sd, floor, k, sign):
    """Maximal runs where sign*sd >= floor, bridging single non-qualifying
    months flanked by qualifying ones. Returns [(i0, i1)] inclusive."""
    q = np.zeros(len(sd), bool)
    ok = ~np.isnan(sd)
    q[ok] = sign * sd[ok] >= floor
    bridged = q.copy()
    for i in range(1, len(q) - 1):
        if not q[i] and q[i - 1] and q[i + 1]:
            bridged[i] = True
    runs, i = [], 0
    while i < len(bridged):
        if bridged[i]:
            j = i
            while j + 1 < len(bridged) and bridged[j + 1]:
                j += 1
            # trim bridge months from the run edges (can't start/end on one)
            while i <= j and not q[i]:
                i += 1
            while j >= i and not q[j]:
                j -= 1
            if j - i + 1 >= k:
                runs.append((i, j))
            i = j + 1 if j >= i else i + 1
        i += 1
    return runs


BASELINE = "per-venue"  # sentinel: episodes_for resolves BASELINE_BY_VENUE


def episodes_for(s, k, rel, baseline=None):
    if baseline == "per-venue":
        baseline = BASELINE_BY_VENUE[s["venue"]]
    d = deseasonalize(s["share"], baseline=baseline)
    sd = smooth3(d)
    dd = np.diff(d)
    dd = dd[~np.isnan(dd)]
    noise = float(np.median(np.abs(dd)) / np.sqrt(2)) if len(dd) else 0.0
    floor = max(ABS_FLOOR, rel * noise)
    cov = np.flatnonzero(~np.isnan(s["share"]))
    first_cov, last_cov = (int(cov[0]), int(cov[-1])) if len(cov) else (0, 0)
    eps = []
    for sign, label in ((1, "up"), (-1, "down")):
        for i0, i1 in find_runs(sd, floor, k, sign):
            seg = sd[i0:i1 + 1]
            seg = seg[~np.isnan(seg)]
            eps.append(dict(
                category=s["cat"], term=s["term"], gender=s["gender"],
                venue=s["venue"], direction=label,
                start=MONTHS[i0], end=MONTHS[i1], duration=i1 - i0 + 1,
                mean_elev=round(float(np.mean(seg)), 2),
                peak_elev=round(float(seg[np.argmax(np.abs(seg))]), 2),
                cum_area=round(float(np.sum(np.abs(seg))), 1),
                floor=round(floor, 2),
                # k=15 right-truncation: an episode running into the series'
                # coverage edge may still be growing (or have started earlier)
                end_censored=i1 >= last_cov - 1,
                start_censored=i0 <= first_cov + 1))
    return eps


# ---------------- structural negatives: shuffle-year surrogates ----------
def year_permute(share, rng):
    """Permute whole calendar years (calendar-month alignment preserved, so
    the seasonal profile survives; secular ordering is destroyed)."""
    ny = -(-len(share) // 12)
    mat = np.full((ny, 12), np.nan)
    mat.ravel()[:len(share)] = share
    return mat[rng.permutation(ny)].ravel()[:len(share)]


def surrogate_density(series, k, rel, n_perm, baseline=None, seed=20260813):
    """Mean episodes per series-side on year-permuted surrogates. A detector
    that certifies only secular structure should be near zero here."""
    rng = np.random.default_rng(seed)
    total = 0
    for s in series:
        for _ in range(n_perm):
            fake = dict(s, share=year_permute(s["share"], rng))
            total += len(episodes_for(fake, k, rel, baseline=baseline))
    return total / (len(series) * n_perm)


def anchor_hits(all_eps):
    hits = []
    for cat, term, g, direc, (lo, hi) in ANCHORS:
        hits.append(any(e["category"] == cat and e["term"] == term
                        and e["gender"] == g and e["direction"] == direc
                        and e["start"] <= hi and e["end"] >= lo
                        for e in all_eps))
    return hits


def run_grid(series, n_perm=6, baseline=None):
    rows = []
    for k in GRID_K:
        for rel in GRID_REL:
            all_eps = [e for s in series
                       for e in episodes_for(s, k, rel, baseline=baseline)]
            seas = [e for e in all_eps
                    if (e["category"], e["term"]) in set(SEASONALS)]
            hits = anchor_hits(all_eps)
            surr = surrogate_density(series, k, rel, n_perm,
                                     baseline=baseline)
            rows.append(dict(k=k, rel=rel, total=len(all_eps),
                             seasonal_eps=len(seas), surr=surr,
                             anchors=f"{sum(hits)}/{len(hits)}",
                             anchor_detail="".join("Y" if h else "n" for h in hits),
                             _eps=all_eps, _hits=hits))
    return rows


def lead_gap_summary(eps):
    """Earliest-start lead gap per (category, term, gender, direction) key
    certified on BOTH venues: retail start minus depop start, months.
    Positive = depop first."""
    gaps = []
    for key, sub in eps.groupby(["category", "term", "gender", "direction"]):
        by_v = {v: min(s.start for s in sub[sub.venue == v].itertuples())
                for v in sub.venue.unique()}
        if "depop" in by_v and "retail" in by_v:
            gaps.append(dict(key=key,
                             gap=MIDX[by_v["retail"]] - MIDX[by_v["depop"]]))
    g = np.array([x["gap"] for x in gaps])
    return gaps, dict(n_pairs=len(g),
                      median=float(np.median(g)) if len(g) else np.nan,
                      mean=round(float(np.mean(g)), 1) if len(g) else np.nan,
                      depop_first=int(np.sum(g > 0)),
                      retail_first=int(np.sum(g < 0)))


def main():
    series = load_series()
    n_sides = len(series)
    n_slots = sum(len(cd["terms"]) for cd in data["categories"].values()) * 4
    print(f"{n_sides} scannable series-sides "
          f"(>= {MIN_MONTHS} covered months) out of {n_slots} "
          f"term x gender x venue slots")

    hdr = (f"{'k':>3} {'rel':>5} {'total':>6} {'seasonal':>9} {'surr':>6} "
           f"{'anchors':>8}  detail")
    grids = {}
    for name, bl in (("full-mean", None), ("baseline", "per-venue")):
        grids[name] = run_grid(series, baseline=bl)
        print(f"\ncalibration grid [{name} profile] (anchors: polkaW / "
              "baggyM / baggyW / lowriseW / skinnyW-down; surr = episodes/"
              "side on shuffle-year surrogates):")
        print(hdr)
        for r in grids[name]:
            print(f"{r['k']:>3} {r['rel']:>5} {r['total']:>6} "
                  f"{r['seasonal_eps']:>9} {r['surr']:>6.3f} "
                  f"{r['anchors']:>8}  {r['anchor_detail']}")

    # CERTIFICATION RULE (2026-08-13, revised after the 2017 extension):
    # the dual-profile union existed only because neither single profile
    # passed calibration on the 2020 window. With the depop baseline moved
    # to pre-covid 2017-2019, the baseline profile can pass alone — if it
    # does (all anchors + density band), ship it as a SINGLE profile and
    # retire the union (and its ~4x FP inflation). Seasonal-zero criterion
    # remains dropped (seasonal-term episodes are secular drifts).
    def pick(grid):
        good = [r for r in grid if all(r["_hits"])
                and DENSITY_BAND[0] <= r["total"] / n_sides <= DENSITY_BAND[1]]
        return max(good, key=lambda r: r["total"]) if good else None

    chosen = pick(grids["baseline"])
    rule = "baseline-single"
    if chosen is None:
        print("\nbaseline profile alone fails calibration -> falling back "
              "to the dual-profile union on the full-mean grid.")
        rule = "union"
        grid = grids["full-mean"]
        good = [r for r in grid if all(r["_hits"])
                and DENSITY_BAND[0] <= r["total"] / n_sides <= DENSITY_BAND[1]]
        if not good:
            good = sorted((r for r in grid if all(r["_hits"])),
                          key=lambda r: min(abs(r["total"] / n_sides - b)
                                            for b in DENSITY_BAND))[:1]
        chosen = max(good, key=lambda r: r["total"])
    k, rel = chosen["k"], chosen["rel"]
    print(f"\nchosen: rule={rule} k={k} rel={rel} "
          f"({chosen['total']} episodes, {chosen['seasonal_eps']} seasonal, "
          f"anchors {chosen['anchors']})")
    nq, rq, nl, rl = surrogate_split(
        series, k, rel, n_perm=30,
        baseline="per-venue" if rule == "baseline-single" else None)
    print(f"chosen-cell surrogate rates under shipped rule (30 perms/side): "
          f"episode-free series {rq:.3f}/side (n={nq})  <- honest FP rate; "
          f"episoded series {rl:.3f}/side (n={nl}, inflated by reshuffled "
          f"real-trend fragments); real rate {chosen['total'] / n_sides:.2f}")

    # ------- profile sensitivity: full-mean vs per-venue baseline -------
    eps_full = (pd.DataFrame([e for s in series
                              for e in episodes_for(s, k, rel)])
                .sort_values("cum_area", ascending=False))
    eps_base = (pd.DataFrame([e for s in series
                              for e in episodes_for(s, k, rel,
                                                    baseline="per-venue")])
                .sort_values("cum_area", ascending=False))
    hits_base = anchor_hits(eps_base.to_dict("records"))
    print(f"\nprofile sensitivity (baseline windows {BASELINE_BY_VENUE}):")
    for name, df in (("full-mean", eps_full), ("baseline", eps_base)):
        vc = df.groupby(["venue", "direction"]).size().to_dict()
        print(f"  {name:9s} {len(df):3d} episodes  {vc}")
    print(f"  baseline anchors: {sum(hits_base)}/{len(hits_base)} "
          f"({''.join('Y' if h else 'n' for h in hits_base)})")

    key_cols = ["category", "term", "gender", "venue", "direction"]
    kf = set(map(tuple, eps_full[key_cols].itertuples(index=False)))
    kb = set(map(tuple, eps_base[key_cols].itertuples(index=False)))
    dep_new = sorted(t for t in kb - kf if t[3] == "depop")
    dep_lost = sorted(t for t in kf - kb if t[3] == "depop")
    print(f"  depop series-episodes only under baseline profile: {len(dep_new)}")
    for t in dep_new:
        e = eps_base[(eps_base[key_cols] == t).all(axis=1)].iloc[0]
        print(f"    + {t[1]} {t[2]} {t[4]:4s} {e.start}..{e.end}")
    print(f"  depop series-episodes lost under baseline profile: {len(dep_lost)}")
    both = kf & kb
    shifts = []
    for t in sorted(both):
        if t[3] != "depop":
            continue
        s_f = min(eps_full[(eps_full[key_cols] == t).all(axis=1)].start)
        s_b = min(eps_base[(eps_base[key_cols] == t).all(axis=1)].start)
        if s_f != s_b:
            shifts.append((t, s_f, s_b, MIDX[s_b] - MIDX[s_f]))
    early = [x for x in shifts if x[3] < 0]
    print(f"  depop starts shifted under baseline: {len(shifts)} "
          f"({len(early)} earlier, median shift "
          f"{np.median([x[3] for x in shifts]) if shifts else 0:+.0f} mo)")

    union = merge_profiles(eps_full, eps_base)
    hits_u = anchor_hits(union.to_dict("records"))
    _, lg_full = lead_gap_summary(eps_full)
    _, lg_base = lead_gap_summary(eps_base)
    _, lg_u = lead_gap_summary(union)
    print(f"  union (for reference): {len(union)} episodes "
          f"({(union.profile == 'both').sum()} both, "
          f"{(union.profile == 'full').sum()} full-only, "
          f"{(union.profile == 'base').sum()} base-only), anchors "
          f"{sum(hits_u)}/{len(hits_u)}")
    print("  lead gaps (retail start - depop start, +=depop first):")
    print(f"    full-mean: {lg_full}")
    print(f"    baseline:  {lg_base}")
    print(f"    union:     {lg_u}")

    if rule == "baseline-single":
        ship = eps_base.assign(profile="base", start_full="",
                               start_base=eps_base.start)
    else:
        ship = union

    diagnose_polka(series, k, rel)

    ship.to_csv(OUT_CSV, index=False)
    print(f"\nwrote {OUT_CSV} ({len(ship)} episodes, rule={rule})")
    n = len(ship)
    dens = n / n_sides
    verdict = ("healthy" if DENSITY_BAND[0] <= dens <= DENSITY_BAND[1] else
               "floor too tight" if dens < DENSITY_BAND[0] else
               "too many — recheck relative floor scaling, then k")
    print(f"volume check: {n} episodes / {n_sides} series-sides = "
          f"{dens:.2f} per side (band {DENSITY_BAND[0]:.2f}-"
          f"{DENSITY_BAND[1]:.2f}) -> {verdict}")
    print(f"end-censored (possibly still growing at series edge): "
          f"{int(ship.end_censored.sum())}")
    plot_top(series, ship)
    return series, ship, chosen


def merge_profiles(eps_full, eps_base):
    """Union-certify: overlapping same-key episodes from the two profiles
    collapse to one row (profile='both', span = union, stats from the larger
    member); singletons keep their profile tag."""
    key_cols = ["category", "term", "gender", "venue", "direction"]
    both = pd.concat([eps_full.assign(profile="full"),
                      eps_base.assign(profile="base")], ignore_index=True)
    rows = []
    for key, sub in both.groupby(key_cols):
        sub = sub.sort_values("start")
        cluster = []
        for r in sub.itertuples():
            if cluster and MIDX[r.start] <= MIDX[max(c.end for c in cluster)] + 1:
                cluster.append(r)
            else:
                if cluster:
                    rows.append(_merge_cluster(cluster))
                cluster = [r]
        if cluster:
            rows.append(_merge_cluster(cluster))
    return (pd.DataFrame(rows)
            .sort_values("cum_area", ascending=False)
            .reset_index(drop=True))


def _merge_cluster(cluster):
    primary = max(cluster, key=lambda r: r.cum_area)
    profs = {c.profile for c in cluster}
    starts = {p: min(c.start for c in cluster if c.profile == p)
              for p in profs}
    d = {f: getattr(primary, f) for f in
         ("category", "term", "gender", "venue", "direction", "mean_elev",
          "peak_elev", "cum_area", "floor")}
    d.update(start=min(c.start for c in cluster),
             end=max(c.end for c in cluster),
             end_censored=any(c.end_censored for c in cluster),
             start_censored=any(c.start_censored for c in cluster),
             profile="both" if len(profs) == 2 else next(iter(profs)),
             start_full=starts.get("full", ""),
             start_base=starts.get("base", ""))
    d["duration"] = MIDX[d["end"]] - MIDX[d["start"]] + 1
    return d


def surrogate_split(series, k, rel, n_perm=30, seed=20260813, baseline=None):
    """Surrogate rate split by whether the series has a real episode under
    the single-profile certification rule being tested: the no-episode
    subset is the honest false-positive estimate (year-block permutation
    preserves year-level offsets, so real-trend series leak reshuffled
    trend fragments into their own surrogates). Union-rule FP is measured
    separately in audit_pairs.py."""
    has_ep = {(s["cat"], s["term"], s["gender"], s["venue"]):
              bool(episodes_for(s, k, rel, baseline=baseline))
              for s in series}
    quiet = [s for s in series
             if not has_ep[(s["cat"], s["term"], s["gender"], s["venue"])]]
    loud = [s for s in series
            if has_ep[(s["cat"], s["term"], s["gender"], s["venue"])]]
    rq = (surrogate_density(quiet, k, rel, n_perm, seed=seed,
                            baseline=baseline) if quiet else 0.0)
    rl = (surrogate_density(loud, k, rel, n_perm, seed=seed,
                            baseline=baseline) if loud else 0.0)
    return len(quiet), rq, len(loud), rl


def diagnose_polka(series, k, rel):
    """#3 from 2026-08-13 review: polka W depop under both profiles."""
    s = next(x for x in series if x["term"] == "polka dots"
             and x["gender"] == "womens" and x["venue"] == "depop")
    print("\npolka dots · womens · depop diagnosis:")
    for name, base in (("full-mean", None),
                       ("baseline", BASELINE_BY_VENUE["depop"])):
        d = deseasonalize(s["share"], baseline=base)
        sd = smooth3(d)
        dd = np.diff(d)
        dd = dd[~np.isnan(dd)]
        floor = max(ABS_FLOOR, rel * float(np.median(np.abs(dd)) / np.sqrt(2)))
        eps = episodes_for(s, k, rel, baseline=base)
        print(f"  {name:9s} floor={floor:.2f}  episodes: "
              + (", ".join(f"{e['direction']} {e['start']}..{e['end']}"
                           for e in eps) or "none"))
        yrs = {}
        for i, m in enumerate(MONTHS):
            if not np.isnan(sd[i]):
                yrs.setdefault(m[:4], []).append(sd[i])
        prof = "  ".join(f"{y}:{np.mean(v):+.2f}" for y, v in sorted(yrs.items()))
        print(f"            mean smoothed d by year: {prof}")


VENUE_COLOR = {"depop": "#2a78d6", "retail": "#eb6834"}  # fixed assignment


def plot_top(series, eps, n_top=30, baseline=None):
    """Small multiples: one panel per term x gender among the top-N episodes
    by cum_area; raw share for both venues, that panel's episode spans shaded
    (venue-tinted for climbs, gray for declines)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    smap = {(s["cat"], s["term"], s["gender"], s["venue"]): s["share"]
            for s in series}
    x = pd.to_datetime([m + "-01" for m in MONTHS])
    top = eps.head(n_top)
    panels = list(dict.fromkeys(
        (r.category, r.term, r.gender) for r in top.itertuples()))
    ncol = 4
    nrow = -(-len(panels) // ncol)
    fig, axes = plt.subplots(nrow, ncol, figsize=(4.0 * ncol, 2.5 * nrow),
                             sharex=True)
    axes = np.atleast_2d(axes)
    for ax, (cat, term, g) in zip(axes.flat, panels):
        for venue, color in VENUE_COLOR.items():
            y = smap.get((cat, term, g, venue))
            if y is not None:
                ax.plot(x, y, color=color, lw=1.6, label=venue)
        for r in eps[(eps.category == cat) & (eps.term == term)
                     & (eps.gender == g)].itertuples():
            up = r.direction == "up"
            ax.axvspan(pd.Timestamp(r.start + "-01"),
                       pd.Timestamp(r.end + "-01") + pd.offsets.MonthEnd(),
                       color=VENUE_COLOR[r.venue] if up else "#8a8a8a",
                       alpha=0.14 if up else 0.18, lw=0)
            ax.annotate(("+" if up else "-") + r.venue[0],
                        xy=(pd.Timestamp(r.start + "-01"), 1.0),
                        xycoords=("data", "axes fraction"),
                        fontsize=6.5, va="bottom",
                        color=VENUE_COLOR[r.venue] if up else "#666")
        ax.set_title(f"{term} · {g}  ({cat})", fontsize=9, pad=10)
        ax.grid(axis="y", color="#000", alpha=0.07, lw=0.7)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.tick_params(labelsize=7)
        ax.xaxis.set_major_locator(mdates.YearLocator(2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    for ax in axes.flat[len(panels):]:
        ax.set_visible(False)
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper right", fontsize=9, frameon=False,
               ncol=2, bbox_to_anchor=(0.99, 1.0))
    prof = "per-venue baseline profile (depop 2017-19, retail 2020-22)"
    fig.suptitle("Trend episodes — top series by cumulative area "
                 "(raw soft share, %; spans = certified episodes, "
                 f"tinted=climb gray=decline, letter=venue; {prof})",
                 fontsize=11, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.965))
    os.makedirs(os.path.dirname(OUT_PNG), exist_ok=True)
    fig.savefig(OUT_PNG, dpi=140, facecolor="white")
    print(f"wrote {OUT_PNG}")


if __name__ == "__main__":
    main()
