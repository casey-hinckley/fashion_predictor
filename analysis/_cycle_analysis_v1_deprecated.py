"""Reviewer-fixed cycle analysis.

1. Deseasonalize with FAMILY-pooled seasonal profiles (hierarchical shrink:
   attribute profile -> family profile -> zero).
2. States from trailing-window OLS slope t-stats (replaces first-difference +
   deadband + persistence).
3. Whole-cycle tests:
   a. ordered phase-sequence test: are E->M->S->F transitions more common than
      their reverses?
   b. hysteresis: signed loop area of (depop anomaly, retail anomaly), with a
      circular-shift permutation null; CCF peak lag for lead time.
4. Entry backtest with LEVEL-MATCHED controls (retail not-rising AND matched on
   retail anomaly level via bin-reweighting).
"""
import json
import numpy as np

SP = '/private/tmp/claude-501/-Users-casey-Documents-Quantworks-fashion-predictor/147d2464-bf89-455e-8bd1-8cc21a77f601/scratchpad'
dash = json.load(open(f'{SP}/dash_data.json'))
baggy = json.load(open(f'{SP}/baggy_data.json'))
months = dash['months']; n = len(months)
rng = np.random.default_rng(7)

FAMILIES = {
    'floral-adjacent': ['Pattern: Floral', 'Pattern: Polka dots', 'Pattern: Paisley'],
    'bold-print': ['Pattern: Graphic print', 'Pattern: Tie-dye', 'Pattern: Colorblock', 'Pattern: Animal print'],
    'heritage-print': ['Pattern: Plaid', 'Pattern: Stripes', 'Pattern: Camo'],
    'silhouette-wide': ['Silhouette: Wide share', 'Silhouette: Baggy', 'Silhouette: Wide Leg',
                        'Silhouette: Relaxed', 'Silhouette: Flared', 'Silhouette: Barrel'],
    'silhouette-narrow': ['Silhouette: Skinny', 'Silhouette: Slim', 'Silhouette: Straight',
                          'Silhouette: Bootcut', 'Silhouette: Cargo'],
}
FAMILY_OF = {a: f for f, mem in FAMILIES.items() for a in mem}

def arr(v): return np.array([np.nan if x is None else x for x in v], float)

def raw_series(name, side):
    kind, p = name.split(': ', 1)
    src = dash if kind == 'Pattern' else baggy
    return arr(src['depop'][p]['raw'] if side == 'dep' else src['retail_eq'][p]['raw'])

def detrended_residuals(r):
    ma = np.full(n, np.nan)
    for i in range(n):
        w = r[max(0, i-6):min(n, i+7)]; w = w[~np.isnan(w)]
        if len(w) >= 6: ma[i] = w.mean()
    return r - ma

def month_profile(res_list):
    """Pooled month-of-year means from a list of residual arrays (z-scaled per
    series so big series don't dominate the family profile shape)."""
    seas = np.zeros(12); cnt = np.zeros(12)
    for res in res_list:
        s = np.nanstd(res)
        if not s or np.isnan(s): continue
        z = res / s
        for i in range(n):
            if not np.isnan(z[i]): seas[i % 12] += z[i]; cnt[i % 12] += 1
    prof = np.array([seas[m]/cnt[m] if cnt[m] > 0 else 0.0 for m in range(12)])
    if (cnt > 0).any(): prof -= prof[cnt > 0].mean()
    return prof, cnt

names = [f'Pattern: {p}' for p in dash['patterns'] if p != 'Solid'] + \
        [f'Silhouette: {p}' for p in baggy['patterns']]

# ---- 1. family-hierarchical deseasonalization ----------------------------
DES = {}
for side in ('dep', 'ret'):
    res_by_attr = {a: detrended_residuals(raw_series(a, side)) for a in names}
    fam_prof = {f: month_profile([res_by_attr[a] for a in mem])[0]
                for f, mem in FAMILIES.items()}
    for a in names:
        res = res_by_attr[a]; s = np.nanstd(res) or 1
        own, cnt = month_profile([res])
        fam = fam_prof[FAMILY_OF[a]]
        K = 4.0
        w = np.array([cnt[m]/(cnt[m]+K) for m in range(12)])
        prof_z = w*own + (1-w)*fam          # shrink own toward family (z-units)
        prof = prof_z * s                    # back to pp for this series
        r = raw_series(a, side)
        des = np.array([r[i]-prof[i % 12] if not np.isnan(r[i]) else np.nan
                        for i in range(n)])
        sm = np.full(n, np.nan)              # light 3-mo smooth
        for i in range(n):
            w2 = des[max(0, i-1):i+2]; w2 = w2[~np.isnan(w2)]
            if len(w2) >= 2: sm[i] = w2.mean()
        DES[(a, side)] = sm

def z(a):
    s = np.nanstd(a); m = np.nanmean(a)
    return (a-m)/s if s else a*0

# ---- 2. slope-t states ----------------------------------------------------
WIN = 6; TTHR = 1.0
def slope_t(y):
    out = np.full(n, np.nan)
    x = np.arange(WIN, dtype=float)
    for i in range(WIN-1, n):
        yy = y[i-WIN+1:i+1]
        m = ~np.isnan(yy)
        if m.sum() < 4: continue
        xx, yv = x[m], yy[m]
        b, a0 = np.polyfit(xx, yv, 1)
        resid = yv-(b*xx+a0)
        dof = m.sum()-2
        se = np.sqrt((resid**2).sum()/dof / ((xx-xx.mean())**2).sum()) if dof > 0 else np.nan
        out[i] = b/se if se and se > 0 else np.nan
    return out

def states(a):
    td, tr = slope_t(DES[(a, 'dep')]), slope_t(DES[(a, 'ret')])
    st = []
    for i in range(n):
        if np.isnan(td[i]) or np.isnan(tr[i]): st.append(None); continue
        du, dd_ = td[i] > TTHR, td[i] < -TTHR
        ru, rd_ = tr[i] > TTHR, tr[i] < -TTHR
        if du and ru: st.append('M')
        elif du: st.append('E')
        elif ru: st.append('S')
        elif dd_ or rd_: st.append('F')
        else: st.append('Q')
    return st, td, tr

# ---- 3a. ordered phase-sequence test -------------------------------------
NEXT = {'E': 'M', 'M': 'S', 'S': 'F', 'F': 'E'}
PREV = {v: k for k, v in NEXT.items()}
fwd = back = other = 0
for a in names:
    st, _, _ = states(a)
    runs = []
    for s in st:
        if s in (None, 'Q'): continue
        if runs and runs[-1][0] == s: runs[-1][1] += 1
        else: runs.append([s, 1])
    runs = [r for r in runs if r[1] >= 2]
    for k in range(1, len(runs)):
        p, q = runs[k-1][0], runs[k][0]
        if NEXT[p] == q: fwd += 1
        elif PREV[p] == q: back += 1
        else: other += 1
tot = fwd+back
from math import comb
pbin = sum(comb(tot, k) for k in range(fwd, tot+1))/2**tot if tot else 1.0
print("== Cycle-order test (state runs >=2, slope-t states) ==")
print(f"forward transitions (E>M,M>S,S>F,F>E): {fwd}  reverse: {back}  other(skips): {other}")
print(f"forward share of directed pairs: {100*fwd/max(tot,1):.0f}%   one-sided binomial p={pbin:.3f}"
      f"   (dependence across attrs NOT corrected)")

# ---- 3b. hysteresis loop area + CCF lag ----------------------------------
def loop_area(zd, zr):
    m = ~(np.isnan(zd) | np.isnan(zr))
    x, y = zd[m], zr[m]
    if len(x) < 24: return np.nan, 0
    cr = x[:-1]*y[1:] - x[1:]*y[:-1]
    return np.nansum(cr)/len(x), len(x)

def ccf_peak(zd, zr, maxlag=18):
    best, bl = -9, 0
    for L in range(-maxlag, maxlag+1):
        if L >= 0: a, b = zd[:n-L], zr[L:]
        else: a, b = zd[-L:], zr[:n+L]
        m = ~(np.isnan(a) | np.isnan(b))
        if m.sum() < 24: continue
        c = np.corrcoef(a[m], b[m])[0, 1]
        if c > best: best, bl = c, L
    return bl, best

print("\n== Hysteresis (signed loop area, + = counterclockwise = depop leads) ==")
print(f"{'attribute':26s} {'area':>7} {'perm pct':>8} {'CCF lag':>7} {'r':>5}")
areas = []; pcts = []
for a in names:
    zd, zr = z(DES[(a, 'dep')]), z(DES[(a, 'ret')])
    A, npts = loop_area(zd, zr)
    if np.isnan(A): continue
    null = []
    for _ in range(200):
        k = rng.integers(13, n-13)
        zr2 = np.roll(zr, k)
        null.append(loop_area(zd, zr2)[0])
    pct = 100*np.mean(A > np.array(null))
    lag, r = ccf_peak(zd, zr)
    areas.append(A); pcts.append(pct)
    print(f"{a[:26]:26s} {A:+7.3f} {pct:7.0f}% {lag:+7d} {r:5.2f}")
areas = np.array(areas); pcts = np.array(pcts)
print(f"\npositive-area attrs: {(areas>0).sum()}/{len(areas)}   "
      f"median perm percentile: {np.median(pcts):.0f}%  (>50 = beats its own shifted null)")

# ---- 4. entry backtest, level-matched controls ---------------------------
H = (3, 12)
sig_hits = []; sig_levels = []
ctl = []   # (level, hit)
for a in names:
    st, td, tr = states(a)
    zr_lvl = z(DES[(a, 'ret')]); rsd = np.nanstd(DES[(a, 'ret')]) or 1
    def hit(i):
        w = DES[(a, 'ret')][i+H[0]:min(n, i+H[1])]
        w = w[~np.isnan(w)]
        if len(w) < 4: return None
        return (np.max(w) - DES[(a, 'ret')][i])/rsd >= 0.25 if not np.isnan(DES[(a,'ret')][i]) else None
    last = -99
    for i in range(1, n):
        if st[i] is None or np.isnan(zr_lvl[i]): continue
        not_rising = tr[i] <= TTHR
        h = hit(i)
        if h is None: continue
        if not_rising: ctl.append((zr_lvl[i], h))
        if st[i] == 'E' and (st[i-1] != 'E') and i-last > 12:
            last = i; sig_hits.append(h); sig_levels.append(zr_lvl[i])
sig_hits = np.array(sig_hits, float); sig_levels = np.array(sig_levels)
ctl_lvl = np.array([c[0] for c in ctl]); ctl_hit = np.array([c[1] for c in ctl], float)
bins = np.quantile(ctl_lvl, [0, .25, .5, .75, 1.0]); bins[0] -= 1; bins[-1] += 1
sb = np.digitize(sig_levels, bins)-1; cb = np.digitize(ctl_lvl, bins)-1
wctl = 0; wtot = 0
for b in range(4):
    ns = (sb == b).sum()
    if ns == 0: continue
    ch = ctl_hit[cb == b]
    if len(ch) == 0: continue
    wctl += ns*ch.mean(); wtot += ns
matched = wctl/max(wtot, 1)
print("\n== Entry backtest: E-state onset -> retail anomaly gains >=0.25sd within 3-12mo ==")
print(f"signals n={len(sig_hits)}  hit-rate={100*sig_hits.mean():.0f}%")
print(f"controls (not-rising, level-REWEIGHTED to signal distribution): {100*matched:.0f}%"
      f"   raw unmatched control: {100*ctl_hit.mean():.0f}%")
se = 100*np.sqrt(0.25/max(len(sig_hits), 1))
print(f"edge vs matched: {100*sig_hits.mean()-100*matched:+.0f}pp  (~{(100*sig_hits.mean()-100*matched)/se:.1f} SE)")
