#!/usr/bin/env python3
"""Confirmed-to-start lead: real-time trigger backtest (analysis/README.md §9).

Question: the certified Depop episode starts are retrospective (the detector
needs a K=15-month run plus a month of centered smoothing before it will call
an episode), so they are not actionable. If we fire on a SHORTER causal
confirmation rule, how much of the lead over retail survives, and how often
would the trigger have fired on something that never reached retail?

Self-contained: reads the shipped series + episode + pair tables, writes only
the three files listed under Output; nothing downstream depends on it.

Trigger family (causal; uses only data available at month t):
  d(t)      = share(t) - fixed 2017-19 calendar-month baseline (same as the
              shipped detector; fixed reference, so causal from 2020 on)
  sd(t)     = TRAILING 3-month mean of d (>= 2 of 3 present)  [no look-ahead]
  floor(t)  = max(0.3pp, REL * median|delta d| over months <= t / sqrt(2))
  fire      = first month t where sign*sd >= MAG*floor(t) for k consecutive
              months; one fire per qualifying run. k swept 2..15, MAG in
              {1.0, 1.5, 2.0}. Scan starts 2020-01 (the matched window: before
              that retail has no data, so a "lead" would be unobservable).

Ground truth (from the shipped ext2017 chain):
  - certified Depop episodes (trend_episodes_20260813_ext2017.csv, venue=depop)
  - pairs with a retail episode (lead_pairs_ext2017.csv, 23 keys) and the
    audit verdict (pair_audit_20260813.csv; 13 survivors)
  A fire is classified by where its month lands:
    paired     inside a certified Depop episode that has a retail partner
    depop-only inside a certified Depop episode with no retail partner
    noise      not inside any certified Depop episode of that key/direction
  For paired fires: lead_remaining = retail certified start - fire month.

Scoring per (k, MAG): fires, precision (paired / all), episode precision
((paired + depop-only) / all), recall (paired keys with a fire BEFORE the
retail start / 23), median lead remaining, share of caught pairs with >= 3
months of lead. Also split by gender (mens vs womens) as a crude
out-of-sample check: the 23 pairs were found on these same series, so a
frontier that only holds in one half is not trustworthy.

Output:
  analysis/data/trigger_backtest_20260819.csv   one row per (k, MAG, subset)
  analysis/data/trigger_fires_20260819.csv      one row per fire
  analysis/figs/trigger_frontier.png            lead remaining vs precision
Run: .venv-vision/bin/python analysis/trigger_backtest.py
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "data", "gender_walls_20260813.json")
EPS = os.path.join(HERE, "data", "trend_episodes_20260813_ext2017.csv")
PAIRS = os.path.join(HERE, "data", "lead_pairs_ext2017.csv")
AUDIT = os.path.join(HERE, "data", "pair_audit_20260813.csv")
OUT_CSV = os.path.join(HERE, "data", "trigger_backtest_20260819.csv")
OUT_FIRES = os.path.join(HERE, "data", "trigger_fires_20260819.csv")
OUT_PNG = os.path.join(HERE, "figs", "trigger_frontier.png")

REL = 1.5                       # shipped detector's noise multiplier
ABS_FLOOR = 0.3                 # pp
BASELINE = ("2017-01", "2019-12")
SCAN_FROM = "2020-01"           # matched window
KS = list(range(2, 16))
MAGS = (1.0, 1.5, 2.0)
MIN_MONTHS = 18

data = json.load(open(SRC))
MONTHS = data["months"]
MIDX = {m: i for i, m in enumerate(MONTHS)}
CAL = np.array([int(m[5:7]) for m in MONTHS])
KEY = ["category", "term", "gender", "direction"]


# ---------------------------------------------------------------- series
def depop_series():
    out = {}
    for cat, cd in data["categories"].items():
        for term, td in cd["terms"].items():
            for g in ("mens", "womens"):
                raw = td[g]["dep"]
                arr = np.array([np.nan if v is None else float(v) for v in raw])
                if np.sum(~np.isnan(arr)) >= MIN_MONTHS:
                    out[(cat, term, g)] = arr
    return out


def deseasonalize(share):
    lo, hi = MIDX[BASELINE[0]], MIDX[BASELINE[1]]
    prof = np.full(13, np.nan)
    for m in range(1, 13):
        sel = (~np.isnan(share)) & (CAL == m)
        sel[:lo] = False
        sel[hi + 1:] = False
        if np.any(sel):
            prof[m] = np.nanmean(share[sel])
    return share - prof[CAL]


def trailing3(d):
    out = np.full(len(d), np.nan)
    for t in range(len(d)):
        win = d[max(0, t - 2):t + 1]
        win = win[~np.isnan(win)]
        if len(win) >= 2:
            out[t] = win.mean()
    return out


def causal_floor(d):
    """floor(t) from |delta d| observed up to and including month t."""
    dd = np.abs(np.diff(d))
    out = np.full(len(d), np.nan)
    for t in range(len(d)):
        hist = dd[:t]
        hist = hist[~np.isnan(hist)]
        noise = float(np.median(hist)) / np.sqrt(2) if len(hist) >= 6 else 0.0
        out[t] = max(ABS_FLOOR, REL * noise)
    return out


def fires_for(sd, floor, sign, k, mag):
    """First month of each run of >= k consecutive qualifying months, scanning
    from SCAN_FROM. One fire per run."""
    start = MIDX[SCAN_FROM]
    q = np.zeros(len(sd), bool)
    ok = ~np.isnan(sd)
    q[ok] = sign * sd[ok] >= mag * floor[ok]
    fires, run, fired = [], 0, False
    for t in range(len(sd)):
        if q[t]:
            run += 1
            if run >= k and not fired and t >= start:
                fires.append(t)
                fired = True
        else:
            run, fired = 0, False
    return fires


# ---------------------------------------------------------------- truth
eps = pd.read_csv(EPS)
dep_eps = eps[eps.venue == "depop"]
ret_eps = eps[eps.venue == "retail"]
pairs = pd.read_csv(PAIRS)
audit = pd.read_csv(AUDIT)
surv = set(map(tuple, audit[audit.verdict == "OK"][KEY].itertuples(index=False)))
pair_keys = set(map(tuple, pairs[KEY].itertuples(index=False)))
pair_row = {tuple(r[KEY]): r for _, r in pairs.iterrows()}


def classify(key, t):
    """-> (kind, retail_start_idx or None, survivor?)"""
    cat, term, g, direc = key
    sub = dep_eps[(dep_eps.category == cat) & (dep_eps.term == term)
                  & (dep_eps.gender == g) & (dep_eps.direction == direc)]
    inside = sub[(sub.start.map(MIDX) <= t) & (sub.end.map(MIDX) >= t)]
    if inside.empty:
        return "noise", None, False
    if key in pair_keys:
        pr = pair_row[key]
        # the pair is anchored on the Depop episode that lead_lag matched;
        # only count it if this fire sits in that episode
        if MIDX[pr.depop_start] <= t <= MIDX[pr.depop_end]:
            return "paired", MIDX[pr.retail_start], key in surv
    return "depop-only", None, False


# ---------------------------------------------------------------- run
series = depop_series()
prepped = {}
for (cat, term, g), share in series.items():
    d = deseasonalize(share)
    prepped[(cat, term, g)] = (trailing3(d), causal_floor(d))

fire_rows = []
for k in KS:
    for mag in MAGS:
        for (cat, term, g), (sd, floor) in prepped.items():
            for sign, direc in ((1, "up"), (-1, "down")):
                key = (cat, term, g, direc)
                for t in fires_for(sd, floor, sign, k, mag):
                    kind, rs, is_surv = classify(key, t)
                    fire_rows.append(dict(
                        k=k, mag=mag, category=cat, term=term, gender=g,
                        direction=direc, fire=MONTHS[t], kind=kind,
                        survivor=is_surv,
                        retail_start=None if rs is None else MONTHS[rs],
                        lead_remaining=None if rs is None else rs - t))
fires = pd.DataFrame(fire_rows)
fires.to_csv(OUT_FIRES, index=False)

# per-(k, mag) scoring, overall and by gender
rows = []
for (k, mag), f in fires.groupby(["k", "mag"]):
    for subset, ff, denom_keys in (
            ("all", f, pair_keys),
            ("mens", f[f.gender == "mens"],
             {x for x in pair_keys if x[2] == "mens"}),
            ("womens", f[f.gender == "womens"],
             {x for x in pair_keys if x[2] == "womens"}),
            ("survivors", f[f.survivor | (f.kind != "paired")], surv)):
        n = len(ff)
        paired = ff[ff.kind == "paired"]
        if subset == "survivors":
            paired = paired[paired.survivor]
        # recall: pair keys where SOME fire lands before the retail start
        caught = {}
        for r in paired.itertuples():
            kk = (r.category, r.term, r.gender, r.direction)
            if r.lead_remaining > 0:
                caught[kk] = max(caught.get(kk, -999), r.lead_remaining)
        leads = np.array(list(caught.values()), float)
        # first fire per pair key (the one you would have acted on)
        first = (paired.sort_values("fire").groupby(KEY).first()
                 if len(paired) else pd.DataFrame())
        fl = first.lead_remaining.astype(float).values if len(first) else np.array([])
        rows.append(dict(
            k=k, mag=mag, subset=subset, fires=n,
            fires_paired=int((ff.kind == "paired").sum()),
            fires_depop_only=int((ff.kind == "depop-only").sum()),
            fires_noise=int((ff.kind == "noise").sum()),
            precision_pair=round(len(paired) / n, 3) if n else np.nan,
            precision_episode=round((ff.kind != "noise").mean(), 3) if n else np.nan,
            pairs_total=len(denom_keys),
            pairs_caught_ahead=len(caught),
            recall_ahead=round(len(caught) / len(denom_keys), 3) if denom_keys else np.nan,
            median_lead_first_fire=float(np.median(fl)) if len(fl) else np.nan,
            median_lead_caught=float(np.median(leads)) if len(leads) else np.nan,
            share_lead_ge3=round(float((fl >= 3).mean()), 3) if len(fl) else np.nan,
            share_first_fire_behind=round(float((fl <= 0).mean()), 3) if len(fl) else np.nan))
res = pd.DataFrame(rows)
res.to_csv(OUT_CSV, index=False)

# ---------------------------------------------------------------- report
pd.set_option("display.width", 200)
print(f"{len(series)} depop series x 2 directions; ground truth "
      f"{len(dep_eps)} certified depop episodes, {len(pair_keys)} pairs, "
      f"{len(surv)} audited survivors. Scan from {SCAN_FROM}.\n")
cols = ["k", "mag", "fires", "fires_paired", "fires_depop_only", "fires_noise",
        "precision_pair", "precision_episode", "recall_ahead",
        "median_lead_first_fire", "share_lead_ge3", "share_first_fire_behind"]
for mag in MAGS:
    print(f"=== MAG = {mag} (sd must clear {mag}x the causal floor), all keys ===")
    print(res[(res.subset == "all") & (res.mag == mag)][cols]
          .to_string(index=False))
    print()
print("=== gender split at MAG=1.0 (out-of-sample sanity: do both halves "
      "show the same shape?) ===")
g = res[(res.mag == 1.0) & (res.subset.isin(["mens", "womens"]))]
print(g.pivot(index="k", columns="subset",
              values=["precision_pair", "recall_ahead", "median_lead_first_fire"])
      .round(2).to_string())
print()
print("=== audited survivors only (13), MAG=1.0 ===")
print(res[(res.subset == "survivors") & (res.mag == 1.0)]
      [["k", "fires", "pairs_caught_ahead", "recall_ahead",
        "median_lead_first_fire", "share_lead_ge3"]].to_string(index=False))

# per-pair view at a couple of operating points
print("\n=== per pair: first fire and lead remaining, MAG=1.0 ===")
view = []
for key in sorted(pair_keys, key=lambda x: -pair_row[x].gap):
    pr = pair_row[key]
    row = dict(term=key[1], g=key[2][0].upper(), dir=key[3],
               surv="OK" if key in surv else "",
               dep_start=pr.depop_start, ret_start=pr.retail_start,
               cert_gap=pr.gap)
    for k in (3, 6, 9, 12, 15):
        f = fires[(fires.k == k) & (fires.mag == 1.0) & (fires.kind == "paired")
                  & (fires.category == key[0]) & (fires.term == key[1])
                  & (fires.gender == key[2]) & (fires.direction == key[3])]
        row[f"k{k}"] = (f"{int(f.lead_remaining.iloc[0]):+d}" if len(f)
                        else "--")
    view.append(row)
print(pd.DataFrame(view).to_string(index=False))

# ---------------------------------------------------------------- figure
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for mag, c in zip(MAGS, ("#2a78d6", "#7a6ba8", "#e34948")):
        r = res[(res.subset == "all") & (res.mag == mag)].sort_values("k")
        axes[0].plot(r.precision_pair, r.median_lead_first_fire, "-o", color=c,
                     ms=4, label=f"MAG {mag}")
        for _, x in r.iterrows():
            if x.k in (2, 4, 6, 9, 12, 15):
                axes[0].annotate(f"k{int(x.k)}", (x.precision_pair,
                                 x.median_lead_first_fire),
                                 fontsize=7, xytext=(3, 3),
                                 textcoords="offset points")
        axes[1].plot(r.k, r.recall_ahead, "-o", color=c, ms=4, label=f"MAG {mag}")
    axes[0].axhline(0, color="#999", lw=.8)
    axes[0].set_xlabel("precision: share of fires inside a Depop episode that reached retail")
    axes[0].set_ylabel("median lead remaining at first fire (months)")
    axes[0].set_title("Trigger frontier (matched window, causal rule)")
    axes[0].legend(fontsize=8)
    axes[1].set_xlabel("k (consecutive qualifying months)")
    axes[1].set_ylabel("recall: pairs fired on before retail start")
    axes[1].set_ylim(0, 1)
    axes[1].set_title("How many of the 23 pairs you would have caught ahead")
    fig.tight_layout()
    fig.savefig(OUT_PNG, dpi=130)
    print(f"\nwrote {OUT_PNG}")
except Exception as e:  # noqa: BLE001
    print("figure skipped:", e)
print(f"wrote {OUT_CSV} and {OUT_FIRES}")
