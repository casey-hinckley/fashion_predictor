"""Echo-artifact diagnostic for the YoY anomaly in trend_lead.py (v3: 2021+).

Hazard: a_t = x_t - x_{t-12} reads normal levels as positive anomaly the year
after a trough ("easy comp"). Such a signal is a recovery, not heat.

Diagnostic: at each entry signal, compare Depop's RAW share to the pattern's
own trailing median (up to 24 mo, whatever exists inside the 2021+ window).
"elevated" = raw level above that median; "echo suspect" = positive-anomaly
signal at an unremarkable level. Re-run the backtest on the elevated subset
only (controls reweighted to that subset's level distribution). If the edge
survives, contamination is negligible.

Also prints, for reference only, the backtest under a two-prior-year baseline
a_t = x_t - mean(x_{t-12}, x_{t-24}) — the candidate fix if contamination is
real (note: on 2021+ data those anomalies only start 2023-01, so this
reference is thin). Same knobs as trend_lead.py throughout.
"""
import json
import os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "pattern_shares_20260805.json")

DATA_START = "2021-01"
MOM_W = 3
Z_ENTRY = 1.0
REFRACTORY = 12
HIT = 0.25
H = (3, 12)
MED_W = 24

dash = json.load(open(DATA))
i0 = dash["months"].index(DATA_START)
months = dash["months"][i0:]
n = len(months)
patterns = [p for p in dash["patterns"] if p != "Solid"]


def arr(v):
    return np.array([np.nan if x is None else x for x in v[i0:]], float)


RAW = {(p, s): arr((dash["depop"] if s == "dep" else dash["retail_eq"])[p]["raw"])
       for p in patterns for s in ("dep", "ret")}


def yoy1(x):
    out = np.full(n, np.nan)
    out[12:] = x[12:] - x[:-12]
    return out


def yoy2(x):
    out = np.full(n, np.nan)
    out[24:] = x[24:] - 0.5 * (x[12:-12] + x[:-24])
    return out


def momentum(a):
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


def backtest(anom):
    """Same rule as trend_lead.py. Returns signals [(p,i,level,hit)] and
    controls [(p,level,hit)]."""
    A = {(p, s): anom(RAW[(p, s)]) for p in patterns for s in ("dep", "ret")}
    M = {k: momentum(a) for k, a in A.items()}
    sig, ctl = [], []
    for p in patterns:
        a_ret = A[(p, 'ret')]
        md, mr = M[(p, 'dep')], M[(p, 'ret')]
        rsd = np.nanstd(a_ret) or 1.0
        lvl = (a_ret - np.nanmean(a_ret)) / rsd

        def hit(i):
            w = a_ret[i + H[0]:min(n, i + H[1])]
            w = w[~np.isnan(w)]
            if len(w) < 4 or np.isnan(a_ret[i]):
                return None
            return (np.max(w) - a_ret[i]) / rsd >= HIT

        last = -99
        for i in range(n):
            if np.isnan(md[i]) or np.isnan(mr[i]) or np.isnan(lvl[i]):
                continue
            h = hit(i)
            if h is None:
                continue
            if mr[i] <= Z_ENTRY:
                ctl.append((p, lvl[i], h))
            entry_now = md[i] > Z_ENTRY and mr[i] <= Z_ENTRY
            entry_prev = (i > 0 and not np.isnan(md[i - 1]) and not np.isnan(mr[i - 1])
                          and md[i - 1] > Z_ENTRY and mr[i - 1] <= Z_ENTRY)
            if entry_now and not entry_prev and i - last > REFRACTORY:
                last = i
                sig.append((p, i, lvl[i], h))
    return sig, ctl


def report(tag, sig, ctl, keep=None):
    s = [x for x in sig if keep is None or keep(x)]
    if not s:
        print(f"{tag}: no signals")
        return
    sh = np.array([x[3] for x in s], float)
    sl = np.array([x[2] for x in s])
    cl = np.array([c[1] for c in ctl])
    ch = np.array([c[2] for c in ctl], float)
    m = matched_rate(sl, cl, ch)
    print(f"{tag}: n={len(s)}  hit={100 * sh.mean():.0f}%  matched-ctl={100 * m:.0f}%"
          f"  edge={100 * (sh.mean() - m):+.0f}pp")


# ---- diagnostic on the (1-yr YoY) signals ---------------------------------
sig, ctl = backtest(yoy1)
print(f"== Signal-level audit ({DATA_START}+ data): depop RAW share vs trailing <=24-mo median ==")
print(f"{'pattern':14s} {'month':7s} {'raw':>6} {'median':>7} {'vs med':>7}  {'t-12 pctile':>11}  class")
elevated = set()
for p, i, lvl, h in sig:
    x = RAW[(p, 'dep')]
    w = x[max(0, i - MED_W + 1):i + 1]
    med = np.nanmedian(w)
    elev = x[i] > med
    if elev:
        elevated.add((p, i))
    base_pct = 100 * np.nanmean(w <= x[i - 12])
    print(f"{p:14s} {months[i]:7s} {x[i]:6.2f} {med:7.2f} "
          f"{x[i] - med:+7.2f}  {base_pct:10.0f}%  "
          f"{'elevated' if elev else 'ECHO?':8s} {'hit' if h else 'miss'}")

n_e = len(elevated)
print(f"\nelevated: {n_e}/{len(sig)}   echo-suspect: {len(sig) - n_e}/{len(sig)}")
print()
report("all signals        ", sig, ctl)
report("elevated-level only", sig, ctl, keep=lambda s: (s[0], s[1]) in elevated)
report("echo-suspect only  ", sig, ctl, keep=lambda s: (s[0], s[1]) not in elevated)

# ---- reference: 2-prior-year baseline (thin on 2021+ data) ----------------
sig2, ctl2 = backtest(yoy2)
print()
report("2yr-baseline (ref) ", sig2, ctl2)
