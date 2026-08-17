"""Breadth-based 'trending' measure for the flow series + depop lead test.

Motivation: intro flow is impulse-shaped — a trend bet is a 1-2 month burst
of themed introductions, and a single store's big bet can move the equal-store
mean. 'Trending' is better defined as BREADTH: many stores introducing the
attribute at above-their-own-baseline rates in the same month.

Breadth statistic, per (term, month):
  voting store  = >= MIN_K classified intros that month
  elevated      = store's intro share of the term > that store's own median
                  share across all its voting months (for rare terms the
                  median is 0, so elevated = introduced ANY)
  breadth z     = (k_elevated - n*p_term) / sqrt(n*p_term*(1-p_term)),
                  p_term = pooled elevation rate across all store-months
  spike         = breadth z >= 2 with >= MIN_STORES voting stores

Depop side: FE-standardized anomaly (month FE + centered trend), 3v3 momentum
z > 1, fresh crossing, 12-mo refractory — no DV gate (breadth is the DV).

Test (both directions):
  P(breadth spike within +1..+LEAD months of a depop signal)   vs
  base rate = fraction of all valid LEAD-month windows containing a spike.
Also the reverse (breadth spike -> depop momentum spike) to read direction.

Caveats printed with output: elevation baseline uses the full window (no
look-ahead-free trailing median — symmetric in time, fine for direction-
reading, not for tradeable-signal claims); for rare terms, months when stores
introduce MORE of everything mechanically raise P(any>0).
"""
import json
import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_K = 5
MIN_STORES = 6
BREADTH_Z = 2.0
LEAD = 6
Z = 1.0
REFRACTORY = 12

fb = json.load(open(os.path.join(HERE, "data", "flow_by_store_20260810.json")))
cd = json.load(open(os.path.join(HERE, "data", os.environ.get(
    "DATA", "catalog_vs_depop_20260810.json"))))  # depop spike source (breadth stays count-based)
months = fb["months"]
assert months == cd["months"]
n = len(months)
MONTH_IX = np.array([int(m[5:7]) - 1 for m in months])


def fe_anom(x, half=6, min_trend=9, min_season=2):
    n_ = len(x)
    trend = np.full(n_, np.nan)
    for i in range(n_):
        w = x[max(0, i - half):min(n_, i + half + 1)]
        if (~np.isnan(w)).sum() >= min_trend:
            trend[i] = np.nanmean(w)
    r = x - trend
    season = np.full(12, np.nan)
    for m in range(12):
        v = r[MONTH_IX == m]
        v = v[~np.isnan(v)]
        if len(v) >= min_season:
            season[m] = v.mean()
    if not np.isnan(season).all():
        season = season - np.nanmean(season)
    return r - season[MONTH_IX]


def momentum(a, rw=3, pw=3):
    m = np.full(n, np.nan)
    for i in range(rw + pw - 1, n):
        rec, pri = a[i - rw + 1:i + 1], a[i - rw - pw + 1:i - rw + 1]
        if np.isnan(rec).all() or np.isnan(pri).all():
            continue
        m[i] = np.nanmean(rec) - np.nanmean(pri)
    s = np.nanstd(m)
    return m / s if s else m


def spikes_of(z_series, thresh, refractory):
    """Fresh upward crossings with a refractory period."""
    out, last = [], -99
    for i in range(n):
        if np.isnan(z_series[i]) or z_series[i] <= thresh:
            continue
        if i - last > refractory:
            out.append(i)
        last = i
    return out


def window_hit(events, i, lo=1, hi=LEAD):
    return any(i + lo <= e <= i + hi for e in events)


def base_rate(events, valid):
    """Fraction of valid start-months whose +1..+LEAD window holds an event."""
    starts = [i for i in range(n) if valid[i] and i + LEAD < n]
    if not starts:
        return np.nan, 0
    hits = sum(window_hit(events, i) for i in starts)
    return hits / len(starts), len(starts)


print(f"breadth: voting store >= {MIN_K} intros; spike = breadth z >= {BREADTH_Z:g} "
      f"with >= {MIN_STORES} stores; lead window +1..+{LEAD} months\n")

rows = []
for c, cdata in fb["categories"].items():
    stores = cdata["stores"]
    tot = {s: np.array(cdata["tot"].get(s, [0] * n), float) for s in stores}
    for term, per_store in sorted(cdata["cnt"].items()):
        dep_raw = cd["categories"][c]["terms"].get(term, {}).get("dep")
        if dep_raw is None:
            continue
        dep_raw = np.array([np.nan if x is None else x for x in dep_raw], float)
        if not (1.0 <= np.nanmean(dep_raw) <= 50.0):
            continue

        # per-store shares + own-baseline elevation
        share = np.full((len(stores), n), np.nan)
        for si, s in enumerate(stores):
            cnt = np.array(per_store.get(s, [0] * n), float)
            v = tot[s] >= MIN_K
            share[si, v] = cnt[v] / tot[s][v]
        med = np.nanmedian(share, axis=1, keepdims=True)   # store-term baseline
        elev = share > med
        voting = ~np.isnan(share)
        k = elev.sum(axis=0).astype(float)
        nv = voting.sum(axis=0).astype(float)
        p = k[nv >= MIN_STORES].sum() / nv[nv >= MIN_STORES].sum()
        bz = np.full(n, np.nan)
        ok = nv >= MIN_STORES
        bz[ok] = (k[ok] - nv[ok] * p) / np.sqrt(nv[ok] * p * (1 - p))

        b_spikes = spikes_of(bz, BREADTH_Z, 1)
        dep_m = momentum(fe_anom(dep_raw))
        d_sigs = spikes_of(dep_m, Z, REFRACTORY)

        valid_dep = ~np.isnan(dep_m)
        br, nb = base_rate(b_spikes, ~np.isnan(bz))
        hits = [window_hit(b_spikes, i) for i in d_sigs if i + LEAD < n]
        # reverse: breadth spike -> depop momentum spike
        d_events = [i for i in range(n) if not np.isnan(dep_m[i]) and dep_m[i] > Z]
        rbr, _ = base_rate(d_events, valid_dep)
        rhits = [window_hit(d_events, i) for i in b_spikes if i + LEAD < n]
        rows.append((c, term, len(b_spikes), d_sigs, hits, br, rhits, rbr))

# ---- pooled report ----
tot_sig = sum(len(r[4]) for r in rows)
tot_hit = sum(sum(r[4]) for r in rows)
exp = sum(len(r[4]) * r[5] for r in rows if not np.isnan(r[5]))
rtot = sum(len(r[6]) for r in rows)
rhit = sum(sum(r[6]) for r in rows)
rexp = sum(len(r[6]) * r[7] for r in rows if not np.isnan(r[7]))

print(f"{'term':32s} {'b-spikes':>8} {'dep sigs':>8} {'dep->b':>7} {'base':>6}")
for c, term, nbs, d_sigs, hits, br, rhits, rbr in rows:
    if not hits and not nbs:
        continue
    hs = f"{sum(hits)}/{len(hits)}" if hits else "-"
    print(f"{c[:3]}: {term:27s} {nbs:8d} {len(d_sigs):8d} {hs:>7} {br:6.0%}")

print(f"\nDEPOP -> FLOW-BREADTH: after a depop spike, breadth spike within +1..+{LEAD}: "
      f"{tot_hit}/{tot_sig} = {tot_hit / tot_sig:.0%}  vs base {exp / tot_sig:.0%}  "
      f"edge {100 * (tot_hit - exp) / tot_sig:+.0f}pp")
print(f"FLOW-BREADTH -> DEPOP: after a breadth spike, depop momentum z>1 within +1..+{LEAD}: "
      f"{rhit}/{rtot} = {rhit / rtot:.0%}  vs base {rexp / rtot:.0%}  "
      f"edge {100 * (rhit - rexp) / rtot:+.0f}pp")

# simple binomial-ish sanity on the pooled forward edge
se = np.sqrt(max(exp / tot_sig * (1 - exp / tot_sig), 1e-9) / tot_sig)
print(f"forward edge z ~= {((tot_hit - exp) / tot_sig) / se:+.1f} "
      f"(signals treated independent — optimistic; terms within a category co-move)")
