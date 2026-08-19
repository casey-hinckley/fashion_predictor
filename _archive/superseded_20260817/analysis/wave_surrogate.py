#!/usr/bin/env python3
"""Detector validation (Casey 2026-08-13): does the swing detector find
"waves" in no-trend data, and do the known trends dominate by amplitude?

Check 1 — surrogate test. Per series, fit AR(1) in log space to the
gap-filled deseasonalized series (mean, lag-1 rho, innovation variance),
simulate N surrogates with the SAME missing-month mask, run the IDENTICAL
swing detector (which re-deseasonalizes internally — the spurious-month-
effect overfit is symmetric between real and surrogate). Secondary
surrogate: circular block bootstrap (L=8) of the raw filled series —
conservative against the detector, since displaced seasonality adds wobble.

Per series: p_count = P(surrogate waves >= real waves), p_amp =
P(surrogate max rise >= real max rise). A series SURVIVES when its biggest
wave is bigger than 95% of surrogate maxima (p_amp < 0.05).

Check 2 — amplitude ranking. All real waves ranked by rise; where do the
hand-known trends (womens polka dots, mens/womens baggy) sit? Then Task A
(signed pairing, permutation null) rerun with both sides' wave sets
restricted to the top quartile / top decile by rise.

Run: MODE=swing .venv-vision/bin/python analysis/wave_surrogate.py
"""
import importlib.util
import os

import numpy as np

os.environ.setdefault("MODE", "swing")
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("wo", os.path.join(HERE, "wave_onsets.py"))
wo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wo)

NSUR = int(os.environ.get("NSUR", "100"))
BLOCK = 8
WINDOW = 30
REPS = int(os.environ.get("REPS", "500"))
rng = np.random.default_rng(0)

series = {}
for cat, cd in wo.j["categories"].items():
    for t, v in cd["terms"].items():
        for g in ("mens", "womens"):
            dep, ret = wo.arr(v[g]["dep"]), wo.arr(v[g]["panel"])
            if not (wo.FLOOR <= np.nanmean(dep) <= wo.CAP) or (~np.isnan(ret)).sum() < 30:
                continue
            series[(cat, t, g)] = {"dep": dep, "ret": ret}


def resid_surrogate(x, k):
    """Residual-calibrated null (the corrected test, Casey 2026-08-13):
    fit AR(1) to the residuals around the smooth trend (log space), then
    surrogate = flat median level + that noise process. Asks 'could
    month-to-month noise alone produce this excursion?' — the full-series
    AR(1) fit is contaminated: it inherits the trend's own variance and
    persistence, so real trends can never beat it."""
    mask = np.isnan(x)
    f = wo.fill_gaps(x)
    ds = wo.deseason(f)
    lx = np.where(np.isnan(ds) | (ds <= 0), np.nan, np.log(np.maximum(ds, 1e-6)))
    half = 6
    trend = np.full(wo.n, np.nan)
    for i in range(wo.n):
        w = lx[max(0, i - half):min(wo.n, i + half + 1)]
        if (~np.isnan(w)).sum() >= 7:
            trend[i] = np.nanmean(w)
    r = lx - trend
    v = r[~np.isnan(r)]
    if len(v) < 12:
        return []
    sd = v.std()
    d0, d1 = v[:-1] - v.mean(), v[1:] - v.mean()
    rho = float(np.clip((d0 * d1).mean() / (d0.var() + 1e-12), 0, 0.95))
    inn = sd * np.sqrt(max(1e-9, 1 - rho * rho))
    mu = float(np.nanmedian(lx))
    out = []
    for _ in range(k):
        e = rng.normal(0, inn, wo.n)
        s = np.empty(wo.n)
        s[0] = mu + rng.normal(0, sd)
        for i in range(1, wo.n):
            s[i] = mu + rho * (s[i - 1] - mu) + e[i]
        y = np.exp(s)
        y[mask] = np.nan
        out.append(y)
    return out


def ar1_surrogate(x, k):
    """k AR(1) surrogates in log space, same NaN mask."""
    mask = np.isnan(x)
    f = wo.fill_gaps(x)
    lx = np.log(np.maximum(wo.deseason(f), 1e-6))
    v = lx[~np.isnan(lx)]
    if len(v) < 12:
        return []
    mu, sd = v.mean(), v.std()
    d0, d1 = v[:-1] - mu, v[1:] - mu
    rho = float(np.clip((d0 * d1).mean() / (d0.var() + 1e-12), 0, 0.98))
    inn = sd * np.sqrt(max(1e-9, 1 - rho * rho))
    out = []
    for _ in range(k):
        e = rng.normal(0, inn, wo.n)
        s = np.empty(wo.n)
        s[0] = mu + rng.normal(0, sd)
        for i in range(1, wo.n):
            s[i] = mu + rho * (s[i - 1] - mu) + e[i]
        y = np.exp(s)
        y[mask] = np.nan
        out.append(y)
    return out


def block_surrogate(x, k):
    mask = np.isnan(x)
    f = wo.fill_gaps(x)
    v = f[~np.isnan(f)]
    if len(v) < 12:
        return []
    out = []
    for _ in range(k):
        parts = []
        while sum(map(len, parts)) < wo.n:
            s0 = rng.integers(0, len(v))
            parts.append(np.take(v, range(s0, s0 + BLOCK), mode="wrap"))
        y = np.concatenate(parts)[:wo.n].astype(float)
        y[mask] = np.nan
        out.append(y)
    return out


def wave_stats(x):
    w, _ = wo.onsets(x)
    return len(w), (max((r for _, _, r in w), default=0.0)), w


print(f"MODE={wo.MODE}  {len(series)} series x 2 sides, {NSUR} surrogates each\n")
results = {}
for surname, gen in (("AR1", ar1_surrogate), ("block", block_surrogate)):
    real_counts, sur_counts, survivors = [], [], []
    per = {}
    for sid, s in series.items():
        for side in ("dep", "ret"):
            rc, ramp, _ = wave_stats(s[side])
            sur = gen(s[side], NSUR)
            if not sur:
                continue
            stats = [wave_stats(y)[:2] for y in sur]
            cnts = np.array([c for c, _ in stats])
            amps = np.array([a for _, a in stats])
            p_count = float((cnts >= rc).mean())
            p_amp = float((amps >= ramp).mean()) if ramp > 0 else 1.0
            per[(sid, side)] = (rc, ramp, p_count, p_amp)
            real_counts.append(rc)
            sur_counts.append(cnts.mean())
            if ramp > 0 and p_amp < 0.05:
                survivors.append((sid, side, ramp, p_amp))
    print(f"== {surname} surrogates ==")
    print(f"waves/series: real mean {np.mean(real_counts):.2f} vs surrogate mean "
          f"{np.mean(sur_counts):.2f}")
    print(f"series-sides with >=1 real wave whose max rise beats 95% of surrogate "
          f"maxima: {len(survivors)} of {len(per)}")
    results[surname] = (per, survivors)

per, survivors = results["AR1"]
survivors.sort(key=lambda s: -s[2])
print("\n-- AR1 survivors (top 25 by amplitude) --")
for sid, side, amp, p in survivors[:25]:
    print(f"  {sid[0] + ': ' + sid[1]:32} {sid[2]:7} {side:4} rise {amp:5.1f}pp  p_amp={p:.2f}")

# ---------------- check 2: amplitude ranking ----------------
waves = []
for sid, s in series.items():
    for side in ("dep", "ret"):
        w, _ = wo.onsets(s[side])
        for (a, b, r) in w:
            waves.append((sid, side, a, r))
waves.sort(key=lambda x: -x[3])
ranks = {i: w for i, w in enumerate(waves)}
print(f"\n-- amplitude ranking: {len(waves)} waves total; known-trend positions --")
for want_sid_part, label in ((("pattern", "polka dots", "womens"), "polka dots W"),
                             (("silhouette", "baggy", "mens"), "baggy M"),
                             (("silhouette", "baggy", "womens"), "baggy W")):
    pos = [i for i, (sid, side, a, r) in enumerate(waves) if sid == want_sid_part]
    print(f"  {label:14}: ranks {[(i + 1, waves[i][1], f'{waves[i][3]:.1f}pp') for i in pos]}")

# Task A rerun on top-quantile waves
for q, qlab in ((0.75, "top quartile"), (0.90, "top decile")):
    thr = np.quantile([r for _, _, _, r in waves], q)
    dw, rw = {}, []
    for sid in series:
        dw[sid] = []
    for sid, side, a, r in waves:
        if r < thr:
            continue
        if side == "dep":
            dw[sid].append(a)
        else:
            rw.append((sid, a))
    def signed(mapping):
        leads = []
        unmatched = 0
        for sid, ri in rw:
            c = [ri - d for d in mapping[sid] if abs(ri - d) <= WINDOW]
            if not c:
                unmatched += 1
                continue
            best = min(abs(x) for x in c)
            leads.append(max(x for x in c if abs(x) == best))
        return np.array(leads), unmatched
    leads, um = signed(dw)
    nz = (leads != 0).sum()
    ppos = (leads > 0).sum() / nz if nz else np.nan
    sids = list(dw)
    by_g = {g: [s for s in sids if s[2] == g] for g in ("mens", "womens")}
    null_p = []
    for _ in range(REPS):
        m = {}
        for g, pool in by_g.items():
            perm = rng.permutation(len(pool))
            for a2, b2 in zip(pool, perm):
                m[a2] = dw[pool[b2]]
        l2, _ = signed(m)
        n2 = (l2 != 0).sum()
        if n2:
            null_p.append((l2 > 0).sum() / n2)
    null_p = np.array(null_p)
    print(f"\n-- Task A on {qlab} (rise >= {thr:.1f}pp): {len(rw)} retail waves, "
          f"{len(leads)} matched, {um} unmatched --")
    print(f"  signed leads: {(leads > 0).sum()} depop-first, {(leads < 0).sum()} "
          f"retail-first, {(leads == 0).sum()} zero; "
          f"P(depop first|nonzero) = {ppos:.1%} (n={nz})")
    print(f"  median signed lead {np.median(leads) if len(leads) else float('nan'):+.1f}mo; "
          f"perm null P(depop first) mean {null_p.mean():.1%} "
          f"[{np.percentile(null_p, 5):.1%}, {np.percentile(null_p, 95):.1%}]  "
          f"p(null>=real) = {(null_p >= ppos).mean():.3f}")
