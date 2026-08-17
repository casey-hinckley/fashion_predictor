"""Does Depop lead retail? — forward entry backtest + CCF (v4: 90 attributes).

v4 change: the universe expands from 10 patterns to ~90 attributes across 15
semantic categories (see common.py for the universe, provenance notes, and
the shared knobs). Inference clusters at the CATEGORY level. Everything else
is v3: 2021+ data only, YoY anomalies, 3v3 momentum, one test (the entry
backtest with level-matched controls), CCF peak lag as the lead estimate.
"""
import numpy as np

from common import (H, HIT, REFRACTORY, Z, cluster_bootstrap, load_attrs,
                    matched_rate, momentum, yoy)

MAXLAG = 12
MIN_R = 0.30    # display floor for the CCF table only — not a test

months, ATTRS = load_attrs()
n = len(months)
rng = np.random.default_rng(7)
categories = sorted({v["category"] for v in ATTRS.values()})

A = {k: {"dep": yoy(v["dep"]), "ret": yoy(v["ret"])} for k, v in ATTRS.items()}
M = {k: {"dep": momentum(a["dep"]), "ret": momentum(a["ret"])} for k, a in A.items()}


def ccf_peak(x, y, maxlag=MAXLAG, min_overlap=24):
    best, bl = np.nan, None
    for L in range(-maxlag, maxlag + 1):
        a = x[:n - L] if L >= 0 else x[-L:]
        b = y[L:] if L >= 0 else y[:n + L]
        m = ~(np.isnan(a) | np.isnan(b))
        if m.sum() < min_overlap:
            continue
        c = np.corrcoef(a[m], b[m])[0, 1]
        if np.isnan(best) or c > best:
            best, bl = c, L
    return bl, best


print(f"== CCF peak lag on YoY anomalies (+ = depop leads; showing r>={MIN_R}, not at search edge) ==")
ccf = {k: ccf_peak(A[k]["dep"], A[k]["ret"]) for k in ATTRS}
n_pos = sum(1 for l, r in ccf.values() if l is not None and 0 < l < MAXLAG)
n_neg = sum(1 for l, r in ccf.values() if l is not None and -MAXLAG < l < 0)
shown = sorted((k for k, (l, r) in ccf.items()
                if l is not None and abs(l) < MAXLAG and r >= MIN_R),
               key=lambda k: -ccf[k][1])
for k in shown:
    l, r = ccf[k]
    print(f"  {k:34s} lag {l:+3d}  r {r:.2f}")
print(f"interior-peak attrs: depop leads {n_pos}, retail leads {n_neg} "
      f"(rest at edge/undefined; a ~50/50 split = co-movement, not lead)")

# ---- THE test: entry backtest, level-matched controls ---------------------
sig, ctl = [], []
for k in ATTRS:
    a_ret = A[k]["ret"]
    md, mr = M[k]["dep"], M[k]["ret"]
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
        if mr[i] <= Z:
            ctl.append((k, lvl[i], h))
        entry_now = md[i] > Z and mr[i] <= Z
        entry_prev = (i > 0 and not np.isnan(md[i - 1]) and not np.isnan(mr[i - 1])
                      and md[i - 1] > Z and mr[i - 1] <= Z)
        if entry_now and not entry_prev and i - last > REFRACTORY:
            last = i
            sig.append((k, i, lvl[i], h))

cat_of = {k: v["category"] for k, v in ATTRS.items()}
sig_hit = np.array([s[3] for s in sig], float)
match = matched_rate(np.array([s[2] for s in sig]),
                     np.array([c[1] for c in ctl]),
                     np.array([c[2] for c in ctl], float))

print(f"\n== Entry backtest (2021+): depop momentum z>{Z:g}, retail not-rising ==")
print(f"signals n={len(sig)}  hit-rate={100 * sig_hit.mean():.0f}%")
print(f"level-matched control: {100 * match:.0f}%   raw control ({len(ctl)} attr-months): "
      f"{100 * np.mean([c[2] for c in ctl]):.0f}%")
print(f"edge vs matched: {100 * (sig_hit.mean() - match):+.0f}pp")

print(f"\n{'category':14s} {'attrs':>5} {'signals':>7} {'hits':>5} {'edge':>6}")
for cat in categories:
    ks = [k for k in ATTRS if cat_of[k] == cat]
    s = [x for x in sig if cat_of[x[0]] == cat]
    c = [x for x in ctl if cat_of[x[0]] == cat]
    if not s or not c:
        continue
    m = matched_rate(np.array([x[2] for x in s]),
                     np.array([x[1] for x in c]),
                     np.array([x[2] for x in c], float))
    hr = np.mean([x[3] for x in s])
    print(f"{cat:14s} {len(ks):5d} {len(s):7d} {sum(x[3] for x in s):5d} "
          f"{100 * (hr - m):+5.0f}pp")


def edge_stat(chosen_cats):
    s_l, s_h, c_l, c_h = [], [], [], []
    for cat in chosen_cats:
        s_l += [x[2] for x in sig if cat_of[x[0]] == cat]
        s_h += [x[3] for x in sig if cat_of[x[0]] == cat]
        c_l += [x[1] for x in ctl if cat_of[x[0]] == cat]
        c_h += [x[2] for x in ctl if cat_of[x[0]] == cat]
    if not s_h or not c_h:
        return None
    return np.mean(s_h) - matched_rate(np.array(s_l), np.array(c_l),
                                       np.array(c_h, float))


boot = cluster_bootstrap(edge_stat, categories, rng)
lo, hi = np.percentile(boot, [5, 95])
print(f"\ncategory-cluster bootstrap ({len(boot)} resamples, {len(categories)} clusters): "
      f"edge 90% CI [{100 * lo:+.0f}, {100 * hi:+.0f}]pp, "
      f"P(edge<=0)={100 * (boot <= 0).mean():.0f}%")
