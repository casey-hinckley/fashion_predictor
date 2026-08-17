"""Reverse event study (v4: 90 attributes): of the retail trends that
happened, did Depop rise first?

Same design as v3 (see git/file history) over the expanded universe from
common.py: retail momentum +1z crossings as events, 3-12mo Depop lookback,
exhaustive non-event base rate, mirrored placebo, quiet-months robustness,
category-cluster bootstrap. FRAMING RULE: same dataset as the forward
backtest viewed from the other end — consistency, not replication.
"""
import numpy as np

from common import (MED_W, REFRACTORY, Z, cluster_bootstrap, load_attrs,
                    momentum, yoy)

LB = (3, 12)
MIN_LOOKBACK = 4

months, ATTRS = load_attrs()
n = len(months)
rng = np.random.default_rng(7)
categories = sorted({v["category"] for v in ATTRS.values()})
cat_of = {k: v["category"] for k, v in ATTRS.items()}

A = {k: {"dep": yoy(v["dep"]), "ret": yoy(v["ret"])} for k, v in ATTRS.items()}
M = {k: {"dep": momentum(a["dep"]), "ret": momentum(a["ret"])} for k, a in A.items()}


def above_median(k, side, j):
    x = ATTRS[k][side]
    w = x[max(0, j - MED_W + 1):j + 1]
    return x[j] > np.nanmedian(w)


def spikes(k, side):
    m = M[k][side]
    out, last = [], -99
    for i in range(1, n):
        if np.isnan(m[i]) or np.isnan(m[i - 1]):
            continue
        if m[i] > Z and m[i - 1] <= Z and i - last > REFRACTORY:
            last = i
            out.append(i)
    return out


def lookback_flags(k, side, i):
    m = M[k][side]
    js = [j for j in range(max(0, i - LB[1]), i - LB[0] + 1) if not np.isnan(m[j])]
    if len(js) < MIN_LOOKBACK:
        return None
    elev = [j for j in js if m[j] > Z]
    conf = [j for j in elev if above_median(k, side, j)]
    lead = i - min(elev) if elev else None
    return bool(elev), bool(conf), lead


def event_study(evt_side, look_side):
    out = {}
    for k in ATTRS:
        ev, ev_months = [], set()
        for i in spikes(k, evt_side):
            f = lookback_flags(k, look_side, i)
            if f is None:
                continue
            ev.append((i,) + f)
            ev_months.add(i)
        ctl = []
        m = M[k][evt_side]
        for i in range(n):
            if i in ev_months or np.isnan(m[i]):
                continue
            f = lookback_flags(k, look_side, i)
            if f is None:
                continue
            ctl.append(f[:2])
        out[k] = (ev, ctl)
    return out


def pooled(study_items, use_conf=False):
    idx = 1 if use_conf else 0
    k = N = 0
    base_num = base_den = 0.0
    for ev, ctl in study_items:
        k += sum(1 for e in ev if e[1 + idx])
        N += len(ev)
        if ctl and ev:
            base_num += len(ev) * np.mean([c[idx] for c in ctl])
            base_den += len(ev)
    base = base_num / base_den if base_den else np.nan
    return k, N, base


def report(tag, study, use_conf=False):
    k, N, base = pooled(study.values(), use_conf)

    def gap_stat(chosen_cats):
        items = [study[a] for a in study if cat_of[a] in set(chosen_cats)]
        kk, NN, bb = pooled(items, use_conf)
        return kk / NN - bb if NN and not np.isnan(bb) else None

    boot = cluster_bootstrap(gap_stat, categories, rng)
    lo, hi = np.percentile(boot, [5, 95])
    print(f"{tag}: led {k}/{N} ({100 * k / N:.0f}%)  base {100 * base:.0f}%  "
          f"gap {100 * (k / N - base):+.0f}pp  CI [{100 * lo:+.0f}, {100 * hi:+.0f}]pp  "
          f"P(gap<=0)={100 * (boot <= 0).mean():.0f}%")
    return k, N, base


# ---- forward-in-time: retail spikes, depop lookback -----------------------
study = event_study("ret", "dep")
N_ev = sum(len(ev) for ev, _ in study.values())
print(f"== Reverse event study, expanded universe: {N_ev} retail momentum spikes "
      f"across {len(ATTRS)} attributes ==")
print(f"\n{'category':14s} {'events':>6} {'led':>4} {'led-conf':>8}")
for cat in categories:
    evs = [e for a in study if cat_of[a] == cat for e in study[a][0]]
    if evs:
        print(f"{cat:14s} {len(evs):6d} {sum(1 for e in evs if e[1]):4d} "
              f"{sum(1 for e in evs if e[2]):8d}")

print()
report("elevated       ", study)
report("level-confirmed", study, use_conf=True)
leads = [e[3] for ev, _ in study.values() for e in ev if e[3] is not None]
print(f"lead distribution among led events (mo): median {np.median(leads):.0f}  "
      f"(edge-biased stat — see v3 caveat)")

# quiet-months robustness: base rate from months >=12mo from any event
q = {}
for a, (ev, _) in study.items():
    ev_i = [e[0] for e in ev]
    m = M[a]["ret"]
    flags = []
    for i in range(n):
        if np.isnan(m[i]) or any(abs(i - j) < 12 for j in ev_i):
            continue
        f = lookback_flags(a, "dep", i)
        if f is not None:
            flags.append(f[:2])
    q[a] = (ev, flags)
n_quiet = sum(len(c) for _, c in q.values())
kq, Nq, baseq = pooled(q.values())
kqc, _, baseqc = pooled(q.values(), use_conf=True)
print(f"quiet-months robustness ({n_quiet} control attr-months): "
      f"base {100 * baseq:.0f}% (gap {100 * (kq / Nq - baseq):+.0f}pp), "
      f"level-confirmed base {100 * baseqc:.0f}% (gap {100 * (kqc / Nq - baseqc):+.0f}pp)")

# ---- placebo direction ----------------------------------------------------
print()
placebo = event_study("dep", "ret")
report("PLACEBO (mirrored)", placebo)
print("\nNOTE: same dataset as the forward backtest, viewed from the other end "
      "— consistency, not independent replication.")
