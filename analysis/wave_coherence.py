#!/usr/bin/env python3
"""Inverted architecture (Casey 2026-08-13): existence = JOINT detection.

Per-series wave detection is near-unidentifiable (surrogate test: AR(1)
twins produce MORE excursions than real series). The identifying feature is
cross-venue co-occurrence: independent noise excursions don't co-time;
a shared latent trend by definition shows up in both venues. The swing
detector is retained purely as an excursion finder.

Existence test (population + per term x gender):
  A series "has a joint wave" iff some depop onset and some retail onset
  fall within +/-J months of each other (J=3 primary, 6 sensitivity).
  Null: NSUR mixed pairings per series — real depop onsets vs onsets from
  an AR(1) surrogate of the retail series, and vice versa (full-series
  AR(1) fit: its EXTRA waves make coincidence easier, i.e. the null is
  conservative). Population: real joint-rate vs null distribution.
  Per series: p_joint = fraction of mixed reps with a joint pair.

Certification score per term x gender (validated against hand-known list):
  S1 co-timing tightness  = max(0, 1 - best |dep-ret| onset gap / 6)
  S2 smoothness           = fraction of own AR(1) surrogates with MORE
                            excursions than the real series (real series
                            being smoother than their noise twin is the one
                            per-series feature that survived)
  S3 cross-year recurrence= lag-12 autocorrelation of the raw series
                            (seasonal envelope recurrence), clipped to >=0
  composite = mean(S1, S2_dep, S2_ret, S3_dep, S3_ret)
  If polka dots / baggy anchors rank top, the score works; if not, the CV
  axes aren't resolving the trends we think they are.

Run: MODE=swing .venv-vision/bin/python analysis/wave_coherence.py
"""
import importlib.util
import os

import numpy as np

os.environ.setdefault("MODE", "swing")
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("wo", os.path.join(HERE, "wave_onsets.py"))
wo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wo)
sspec = importlib.util.spec_from_file_location("ws", os.path.join(HERE, "wave_surrogate.py"))

NSUR = int(os.environ.get("NSUR", "40"))
rng = np.random.default_rng(0)

series = {}
for cat, cd in wo.j["categories"].items():
    for t, v in cd["terms"].items():
        for g in ("mens", "womens"):
            dep, ret = wo.arr(v[g]["dep"]), wo.arr(v[g]["panel"])
            if not (wo.FLOOR <= np.nanmean(dep) <= wo.CAP) or (~np.isnan(ret)).sum() < 30:
                continue
            series[(cat, t, g)] = {"dep": dep, "ret": ret}


def ar1_surrogate(x, k):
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


def onset_list(x):
    w, _ = wo.onsets(x)
    return [a for a, _, _ in w]


def joint(d_onsets, r_onsets, J):
    best = min((abs(d - r) for d in d_onsets for r in r_onsets), default=None)
    return best is not None and best <= J, best


def lag12_ac(x):
    f = wo.fill_gaps(x)
    a, b = f[:-12], f[12:]
    m = ~(np.isnan(a) | np.isnan(b))
    if m.sum() < 24:
        return 0.0
    aa, bb = a[m] - a[m].mean(), b[m] - b[m].mean()
    d = np.sqrt((aa ** 2).sum() * (bb ** 2).sum())
    return float(np.clip((aa * bb).sum() / d if d else 0.0, 0, 1))


print(f"MODE={wo.MODE}  {len(series)} series, {NSUR} surrogate mixes/series\n")
rows = {}
for sid, s in series.items():
    d_on, r_on = onset_list(s["dep"]), onset_list(s["ret"])
    sur_d = ar1_surrogate(s["dep"], NSUR)
    sur_r = ar1_surrogate(s["ret"], NSUR)
    sur_d_on = [onset_list(y) for y in sur_d]
    sur_r_on = [onset_list(y) for y in sur_r]
    entry = {"d_on": d_on, "r_on": r_on,
             "s2_dep": float(np.mean([len(o) > len(d_on) for o in sur_d_on])) if sur_d_on else np.nan,
             "s2_ret": float(np.mean([len(o) > len(r_on) for o in sur_r_on])) if sur_r_on else np.nan,
             "s3_dep": lag12_ac(s["dep"]), "s3_ret": lag12_ac(s["ret"])}
    for J in (3, 6):
        entry[f"joint{J}"], entry[f"gap{J}"] = joint(d_on, r_on, J)
        mixes = []
        for so in sur_r_on:
            mixes.append(joint(d_on, so, J)[0])
        for so in sur_d_on:
            mixes.append(joint(so, r_on, J)[0])
        entry[f"pnull{J}"] = float(np.mean(mixes)) if mixes else np.nan
    rows[sid] = entry

for J in (3, 6):
    real_rate = np.mean([r[f"joint{J}"] for r in rows.values()])
    null_rate = np.nanmean([r[f"pnull{J}"] for r in rows.values()])
    # population null spread via per-series Bernoulli draws
    ps = np.array([r[f"pnull{J}"] for r in rows.values()])
    ps = ps[~np.isnan(ps)]
    draws = rng.random((2000, len(ps))) < ps
    dr = draws.mean(axis=1)
    p = float((dr >= real_rate).mean())
    print(f"J=+/-{J}mo: real joint-rate {real_rate:.1%} of {len(rows)} series | "
          f"mixed-surrogate null {null_rate:.1%} "
          f"[{np.percentile(dr, 5):.1%}, {np.percentile(dr, 95):.1%}]  "
          f"excess {real_rate - null_rate:+.1%}  p={p:.4f}")

# ---------------- certification ranking ----------------
scored = []
for sid, r in rows.items():
    gap = r["gap3"] if r["gap3"] is not None else (r["gap6"] if r["gap6"] is not None else None)
    s1 = max(0.0, 1 - gap / 6) if gap is not None else 0.0
    comp = np.nanmean([s1, r["s2_dep"], r["s2_ret"], r["s3_dep"], r["s3_ret"]])
    scored.append((comp, s1, sid, r))
scored.sort(reverse=True)

print(f"\n-- certification ranking (composite of co-timing, smoothness, recurrence) --")
print(f"{'rank':>4} {'term':32} {'g':7} {'comp':>5} {'S1co':>5} {'S2d':>4} {'S2r':>4} "
      f"{'S3d':>4} {'S3r':>4} {'gap':>4} {'p_joint3':>8}")
anchors = {("pattern", "polka dots", "womens"), ("silhouette", "baggy", "mens"),
           ("silhouette", "baggy", "womens")}
for i, (comp, s1, sid, r) in enumerate(scored):
    mark = " <== anchor" if sid in anchors else ""
    if i < 20 or sid in anchors:
        gap = r["gap3"] if r["gap3"] is not None else r["gap6"]
        print(f"{i + 1:>4} {sid[0] + ': ' + sid[1]:32} {sid[2]:7} {comp:5.2f} {s1:5.2f} "
              f"{r['s2_dep']:4.2f} {r['s2_ret']:4.2f} {r['s3_dep']:4.2f} {r['s3_ret']:4.2f} "
              f"{'-' if gap is None else gap:>4} {r['pnull3']:8.2f}{mark}")
print(f"\nanchor ranks: " + ", ".join(
    f"{sid[1]} {sid[2][0].upper()}: {next(i + 1 for i, (_, _, s, _) in enumerate(scored) if s == sid)}"
    for sid in anchors if any(s == sid for _, _, s, _ in scored)))
