"""Does a same-gender depop spike lead the gender-wall panel (DV-1 revival)?

Adapted 2026-08-13 from catalog_lead.py: DV = equal-retailer wall panel share
per gender (mens/womens), IV = gender-split depop sold share, from
analysis/data/gender_walls_20260812.json. ANOM defaults to fe (the settled
spec — YoY echo artifacts killed the earlier positive). Machinery otherwise
identical: see catalog_lead.py docstring.

Original docstring follows for the shared knobs:
Does a depop spike above expectation lead DV-2 (trendy flow / shelf)?

Same standardization as trend_lead v3/v4: YoY anomalies (x[t]-x[t-12]) kill
seasonality, 3v3 momentum z-scores define "spike above expectation", and the
one test is the entry backtest with level-matched controls (knobs identical:
Z=1, HIT=0.25, H=(3,12), REFRACTORY=12). Run twice: DV = flow (intro share)
and DV = shelf (IPW live-assortment share), from catalog_vs_depop_20260810.json
(full 2019-01..2026-07 series, not the dashboard's trimmed window).

Term filter mirrors build_attr_series: pooled mean in [1, 50] pp on BOTH the
depop side and the DV side (drops never-seen terms and dominant mirrors like
'a solid color').

Extras vs trend_lead: a pooled event-study curve of the DV anomaly (z) at
offsets -6..+12 around each signal, against the level-matched control curve —
the direct picture of "was a depop spike followed by a DV spike".

Power caveat printed with results: shelf anomalies exist only 2023-06..2026-02
(~33 months), so signal counts are small; treat point estimates accordingly.

Env switches: ANOM=fe swaps YoY for month-fixed-effects + centered-trend
residuals (no single base year owns the baseline — kills YoY echo/easy-comp
artifacts); HIT=0.5 raises the hit bar (counters the short-series ceiling).
The report always includes the elevated-vs-echo-suspect validity split
(raw depop level vs its trailing 24-mo median at signal time).
"""
import json
import os

import numpy as np

from common import H, HIT, REFRACTORY, Z, matched_rate, momentum, yoy

HIT = float(os.environ.get("HIT", HIT))  # robustness: HIT=0.5 counters ceiling
ANOM = os.environ.get("ANOM", "fe")     # yoy | fe (month fixed effects + trend)
HIT_MODE = os.environ.get("HIT_MODE", "rise")  # rise: max rise >= HIT*SD |
                                               # spike: DV momentum z>Z in window
DV_MOM_W = int(os.environ.get("DV_MOM_W", 3))  # DV momentum recent-window months;
                                               # 1 = impulse detector (flow bursts)
MED_W = 24                               # trailing window for the elevated audit

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "data", os.environ.get(
    "DATA", "gender_walls_20260812.json"))  # DATA=catalog_vs_depop_vec_… for soft shares
FLOOR, CAP = 1.0, 50.0
MAXLAG = 12
MIN_OVERLAP = 18   # shelf anomaly span is ~33 months; v4's 24 would blank it
EV_LO, EV_HI = -6, 12

j = json.load(open(SRC))
months = j["months"]
n = len(months)


def arr(v):
    return np.array([np.nan if x is None else x for x in v], float)


MONTH_IX = np.array([int(m[5:7]) - 1 for m in months])
GENDERS = ("mens", "womens")


def fe_anom(x, half=6, min_trend=9, min_season=2):
    """Anomaly = x - centered-MA trend - month-of-year effect.

    Trend: mean over t-6..t+6 (>= min_trend non-nan, else nan — kills the
    ragged edges instead of biasing them). Season: per calendar month, mean
    of the detrended residual across years (>= min_season obs), re-centered
    to sum 0. Unlike YoY, no single year owns the baseline."""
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


anom = fe_anom if ANOM == "fe" else yoy


def momentum_rw(a, rw=DV_MOM_W, pw=3):
    """mean(last rw months) - mean(prior pw months) of the anomaly, z-scored.
    rw=1 is an impulse detector: this month vs the prior-quarter baseline —
    right for burst-shaped series like intro flow."""
    n_ = len(a)
    m = np.full(n_, np.nan)
    for i in range(rw + pw - 1, n_):
        rec = a[i - rw + 1:i + 1]
        pri = a[i - rw - pw + 1:i - rw + 1]
        if np.isnan(rec).all() or np.isnan(pri).all():
            continue
        m[i] = np.nanmean(rec) - np.nanmean(pri)
    s = np.nanstd(m)
    return m / s if s else m


def ccf_peak(x, y):
    best, bl = np.nan, None
    for L in range(-MAXLAG, MAXLAG + 1):
        a = x[:n - L] if L >= 0 else x[-L:]
        b = y[L:] if L >= 0 else y[:n + L]
        m = ~(np.isnan(a) | np.isnan(b))
        if m.sum() < MIN_OVERLAP:
            continue
        c = np.corrcoef(a[m], b[m])[0, 1]
        if np.isnan(best) or c > best:
            best, bl = c, L
    return bl, best


def wilson(p, k):
    if k == 0:
        return np.nan, np.nan
    z = 1.645
    d = 1 + z * z / k
    c = (p + z * z / (2 * k)) / d
    h = z * np.sqrt(p * (1 - p) / k + z * z / (4 * k * k)) / d
    return c - h, c + h


for dv in GENDERS:
    # ---- universe: term filter on this DV ----
    attrs = {}
    for cat, cd in j["categories"].items():
        for t, v in cd["terms"].items():
            dep, ret = arr(v[dv]["dep"]), arr(v[dv]["panel"])
            md, mr = np.nanmean(dep), np.nanmean(ret)
            if FLOOR <= md <= CAP and FLOOR <= mr <= CAP:
                attrs[f"{cat}: {t}"] = {"cat": cat, "dep": dep, "ret": ret}

    A = {k: {"dep": anom(v["dep"]), "ret": anom(v["ret"])} for k, v in attrs.items()}
    M = {k: {"dep": momentum(a["dep"]), "ret": momentum_rw(a["ret"])} for k, a in A.items()}

    spans = [(~np.isnan(A[k]["ret"])).sum() for k in attrs]
    print(f"\n{'=' * 72}\nGENDER = {dv.upper()} (wall panel vs same-gender depop)   anomaly={ANOM}  HIT={HIT:g}   {len(attrs)} terms   "
          f"DV-anomaly months/term median {int(np.median(spans))}")

    # ---- CCF peak lags ----
    print(f"-- CCF peak lag on {ANOM} anomalies (+ = depop leads), interior peaks r>=0.30 --")
    n_pos = n_neg = 0
    lines = []
    for k in attrs:
        L, r = ccf_peak(A[k]["dep"], A[k]["ret"])
        if L is None or abs(L) >= MAXLAG:
            continue
        n_pos += (L > 0)
        n_neg += (L < 0)
        if r >= 0.30:
            lines.append((r, f"  {k:30s} lag {L:+3d}  r {r:.2f}"))
    for _, ln in sorted(lines, reverse=True):
        print(ln)
    print(f"interior peaks: depop leads {n_pos}, {dv} leads {n_neg}")

    # ---- entry backtest ----
    sig, ctl = [], []
    ev_sig, ev_ctl = [], []   # (term-standardized DV anomaly curves around index)
    for k in attrs:
        a_ret = A[k]["ret"]
        md, mr = M[k]["dep"], M[k]["ret"]
        rsd = np.nanstd(a_ret) or 1.0
        lvl = (a_ret - np.nanmean(a_ret)) / rsd

        def hit(i):
            if HIT_MODE == "spike":
                w = mr[i + H[0]:min(n, i + H[1])]
                w = w[~np.isnan(w)]
                if len(w) < 4 or np.isnan(a_ret[i]):
                    return None
                return bool((w > Z).any())
            w = a_ret[i + H[0]:min(n, i + H[1])]
            w = w[~np.isnan(w)]
            if len(w) < 4 or np.isnan(a_ret[i]):
                return None
            return (np.max(w) - a_ret[i]) / rsd >= HIT

        def curve(i):
            c = np.full(EV_HI - EV_LO + 1, np.nan)
            for o in range(EV_LO, EV_HI + 1):
                if 0 <= i + o < n:
                    c[o - EV_LO] = lvl[i + o]
            return c

        last = -99
        for i in range(n):
            if np.isnan(md[i]) or np.isnan(mr[i]) or np.isnan(lvl[i]):
                continue
            h = hit(i)
            if h is None:
                continue
            if mr[i] <= Z:
                ctl.append((k, lvl[i], h))
                ev_ctl.append(curve(i))
            entry_now = md[i] > Z and mr[i] <= Z
            entry_prev = (i > 0 and not np.isnan(md[i - 1]) and not np.isnan(mr[i - 1])
                          and md[i - 1] > Z and mr[i - 1] <= Z)
            if entry_now and not entry_prev and i - last > REFRACTORY:
                last = i
                sig.append((k, i, lvl[i], h))
                ev_sig.append(curve(i))

    sig_hit = np.array([s[3] for s in sig], float)
    cl = np.array([c[1] for c in ctl])
    ch = np.array([c[2] for c in ctl], float)
    match = matched_rate(np.array([s[2] for s in sig]), cl, ch)
    hr = sig_hit.mean() if len(sig) else np.nan
    lo, hi = wilson(hr, len(sig))
    hitdesc = (f"{dv} momentum z>{Z:g} in +{H[0]}..+{H[1] - 1}" if HIT_MODE == "spike"
               else f"max rise >= {HIT:g}*SD in +{H[0]}..+{H[1] - 1}")
    print(f"-- Entry backtest: depop momentum z>{Z:g}, {dv} not-rising; hit = {hitdesc} --")
    print(f"signals n={len(sig)}  hit-rate={100 * hr:.0f}%  (Wilson 90% [{100 * lo:.0f}, {100 * hi:.0f}])")
    print(f"level-matched control: {100 * match:.0f}%   raw control ({len(ctl)} attr-months): "
          f"{100 * np.mean([c[2] for c in ctl]):.0f}%")
    print(f"edge vs matched: {100 * (hr - match):+.0f}pp")

    # validity split: was depop's RAW share actually high at signal time?
    elev = np.array([attrs[k]["dep"][i] > np.nanmedian(attrs[k]["dep"][max(0, i - MED_W + 1):i + 1])
                     for k, i, _, _ in sig]) if sig else np.array([], bool)
    for tag, mask in (("elevated-level only", elev), ("echo-suspect only  ", ~elev)):
        s = [x for x, m in zip(sig, mask) if m]
        if not s:
            print(f"  {tag}: no signals")
            continue
        sh = np.array([x[3] for x in s], float)
        m = matched_rate(np.array([x[2] for x in s]), cl, ch)
        print(f"  {tag}: n={len(s)}  hit={100 * sh.mean():.0f}%  matched-ctl={100 * m:.0f}%  "
              f"edge={100 * (sh.mean() - m):+.0f}pp")
    for (k, i, lv, h), e in sorted(zip(sig, elev), key=lambda s: s[0][1]):
        print(f"    {months[i]}  {k:30s} lvl {lv:+.1f}  {'HIT ' if h else 'miss'} "
              f"{'elevated' if e else 'echo?'}")

    # ---- event-study curve ----
    es, ec = np.array(ev_sig), np.array(ev_ctl)
    print(f"-- Event study: mean {dv} anomaly (z, per-term) around signal month --")
    print("offset:  " + " ".join(f"{o:+5d}" for o in range(EV_LO, EV_HI + 1, 3)))
    for name, m in (("signal", es), ("control", ec)):
        if not len(m):
            continue
        row = np.nanmean(m, axis=0)
        print(f"{name:8s}" + " ".join(f"{row[o - EV_LO]:+5.2f}" for o in range(EV_LO, EV_HI + 1, 3)))
    if len(es):
        post = np.nanmax(es[:, -EV_LO + H[0]:], axis=1) - es[:, -EV_LO]
        postc = np.nanmax(ec[:, -EV_LO + H[0]:], axis=1) - ec[:, -EV_LO]
        print(f"max rise vs t0 in months +{H[0]}..+{EV_HI}: signals {np.nanmean(post):+.2f}z "
              f"vs controls {np.nanmean(postc):+.2f}z")
