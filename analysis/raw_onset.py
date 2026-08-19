#!/usr/bin/env python3
"""Raw-level onset re-dating + valid ordering null + mechanical decomposition.

PRE-REGISTERED 2026-08-13 (before first run), per Casey's spec:

Onset rule (zero seasonal-profile machinery, identical both venues): on the
3-month-centered-smoothed RAW share, direction up: m* = global smoothed max,
m0 = smoothed min before m*; onset = first month in (m0, m*] crossing
lo + X*(hi-lo) and sustaining >= SUSTAIN consecutive months (all remaining
months if fewer than SUSTAIN remain). Down: mirrored. X = 0.20 headline,
{0.10, 0.30} sensitivity. SUSTAIN = 3.

Decision rule, part 1 (13 audited surviving pairs, X=20): raw median
>= +15 -> ext re-dating vindicated; <= +12 -> ordering headline reverts to
the 2020-window +10.5 / p=0.027; in (12, 15) -> intermediate, reported.

MATCHED WINDOW (added 2026-08-13 after the first run, formalized 2026-08-17):
searching depop's full 2017+ history while retail can only be searched from
2020 floors every gap by depop's head start (the unmatched null itself sat
at +35). The decision rule is therefore applied to the onsets found with
BOTH venues restricted to MATCH_FROM (2020-01) onward, identical rule. The
unmatched numbers are still printed, labelled, for the record; they must
not be quoted as a lead.

Part 2: identical raw dating applied inside the pair_null permutation
(retail side dated on the SOURCE series its episode-set came from). If the
null depop-first share recenters to ~50%, the real raw-dated sign count
tests against it; if it stays depop-first, that is a finding (series-shape
asymmetry no dating rule removes) and ordering claims come only from the
2020 window.

Part 3: per surviving pair, retail start under the ext profile vs under the
2020-window profile (old union table) — the spread is the measured
mechanical component of the +22.

Run: .venv-vision/bin/python analysis/raw_onset.py
"""
import json
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
GW = json.load(open(os.path.join(HERE, "data", "gender_walls_20260813.json")))
EPS = pd.read_csv(os.path.join(HERE, "data",
                               "trend_episodes_20260813_ext2017.csv"))
AUDIT = pd.read_csv(os.path.join(HERE, "data", "pair_audit_20260813.csv"))
OLD = pd.read_csv(os.path.join(HERE, "data", "trend_episodes_20260813.csv"))

MONTHS = GW["months"]
MIDX = {m: i for i, m in enumerate(MONTHS)}
X_MAIN, X_SENS = 0.20, (0.10, 0.30)
SUSTAIN = 3
MATCH_FROM = os.environ.get("ONSET_MATCH_FROM", "2020-01")  # matched-window start
N_PERM = 1000
MAX_SPAN_GAP = 12


def smooth3(d):
    ok = ~np.isnan(d)
    sums = np.convolve(np.where(ok, d, 0.0), np.ones(3), "same")
    cnts = np.convolve(ok.astype(float), np.ones(3), "same")
    out = np.full(len(d), np.nan)
    use = cnts >= 2
    out[use] = sums[use] / cnts[use]
    return out


def series(cat, term, gender, venue):
    td = GW["categories"][cat]["terms"][term][gender]
    raw = td["dep" if venue == "depop" else "panel"]
    return np.array([np.nan if v is None else float(v) for v in raw])


def raw_onset(sm, direction, x):
    """Month index of the sustained x-fraction crossing, or None."""
    if np.all(np.isnan(sm)):
        return None
    sgn = 1 if direction == "up" else -1
    v = sgn * sm
    m_star = int(np.nanargmax(v))
    if m_star == 0:
        return None
    seg = v[:m_star + 1]
    m0 = int(np.nanargmin(seg))
    lo, hi = v[m0], v[m_star]
    if not (hi > lo):
        return None
    thr = lo + x * (hi - lo)
    for t in range(m0 + 1, m_star + 1):
        end = min(t + SUSTAIN, len(v))
        win = v[t:end]
        win = win[~np.isnan(win)]
        if len(win) and np.all(win >= thr) and not np.isnan(v[t]):
            return t
    return None


ONSET_CACHE = {}


def onset(cat, term, gender, venue, direction, x, frm=None):
    """frm: month string; months before it are masked out BEFORE smoothing
    so both venues are searched on the same window."""
    key = (cat, term, gender, venue, direction, x, frm)
    if key not in ONSET_CACHE:
        arr = series(cat, term, gender, venue).copy()
        if frm is not None:
            arr[:MIDX[frm]] = np.nan
        ONSET_CACHE[key] = raw_onset(smooth3(arr), direction, x)
    return ONSET_CACHE[key]


def part1():
    ok = AUDIT[AUDIT.verdict == "OK"]
    print(f"PART 1 — raw-level onset re-dating, {len(ok)} surviving pairs")
    for frm, label in ((None, "UNMATCHED window (depop searched from 2017, "
                              "retail from 2020) — NOT a comparable lead, "
                              "for the record only"),
                       (MATCH_FROM, f"MATCHED window (both venues from "
                                    f"{MATCH_FROM}) — the frame the decision "
                                    "rule is applied to")):
        _part1_frame(ok, frm, label)
    return ok


def _part1_frame(ok, frm, label):
    print(f"\n  [{label}]")
    for x in (X_MAIN, *X_SENS):
        rows = []
        for p in ok.itertuples():
            od = onset(p.category, p.term, p.gender, "depop", p.direction, x,
                       frm)
            orr = onset(p.category, p.term, p.gender, "retail", p.direction, x,
                        frm)
            rows.append((p.term, p.gender, p.direction, p.gap,
                         None if od is None or orr is None else orr - od))
        gaps = [r[4] for r in rows if r[4] is not None]
        g = np.array(gaps)
        print(f"  X={int(x * 100)}%: n={len(g)} median {np.median(g):+.1f} "
              f"depop-first {int((g > 0).sum())}/retail-first "
              f"{int((g < 0).sum())}"
              + (f"  ({len(rows) - len(g)} undatable)" if len(rows) > len(g)
                 else ""))
        if x == X_MAIN:
            print(f"  {'term':>15s} {'g':>2s} {'dir':>4s} {'profile':>8s} "
                  f"{'raw':>5s}")
            for t, gd, d, pg, rg in sorted(
                    rows, key=lambda r: -(r[4] if r[4] is not None else -99)):
                print(f"  {t:>15s} {gd[0].upper():>2s} {d:>4s} {pg:>+8d} "
                      f"{'--' if rg is None else f'{rg:+d}':>5s}")
            med = float(np.median(g))
            if frm is None:
                print(f"  (unmatched median {med:+.1f}: window artifact, "
                      "no decision taken here)")
            else:
                verdict = ("ext re-dating VINDICATED" if med >= 15 else
                           "REVERT ordering headline to 2020-window "
                           "+10.5/p=.027" if med <= 12
                           else "INTERMEDIATE — report both frames")
                print(f"  DECISION (pre-registered rule, matched window): "
                      f"median {med:+.1f} -> {verdict}")


def part2(ok):
    print(f"\nPART 2 — raw-dated permutation null ({N_PERM} perms)")
    mi = lambda ym: MIDX[ym]  # noqa: E731
    dep_sets, ret_sets = {}, {}
    for cat, cd in GW["categories"].items():
        for term, td in cd["terms"].items():
            for g in ("mens", "womens"):
                dep_sets.setdefault((cat, term, g), [])
                ret_sets.setdefault((cat, term, g), [])
    for e in EPS.itertuples():
        key = (e.category, e.term, e.gender)
        tgt = dep_sets if e.venue == "depop" else ret_sets
        tgt[key].append(dict(direction=e.direction,
                             s=mi(e.start), e=mi(e.end)))

    def pairs_for(assign):
        """assign: dst key -> (src key, episode list). Yields raw gaps."""
        out = []
        for key, deps in dep_sets.items():
            src, rets = assign.get(key, (key, []))
            used = set()
            for d in sorted(deps, key=lambda q: q["s"]):
                best = None
                for j, r in enumerate(rets):
                    if j in used or r["direction"] != d["direction"]:
                        continue
                    if max(r["s"] - d["e"], d["s"] - r["e"]) > MAX_SPAN_GAP:
                        continue
                    dist = abs(r["s"] - d["s"])
                    if best is None or dist < best[0]:
                        best = (dist, j)
                if best:
                    used.add(best[1])
                    od = onset(*key, "depop", d["direction"], X_MAIN)
                    orr = onset(*src, "retail", d["direction"], X_MAIN)
                    if od is not None and orr is not None:
                        out.append(orr - od)
        return out

    real = pairs_for({k: (k, v) for k, v in ret_sets.items()})
    rg = np.array(real)
    rng = np.random.default_rng(20260813)
    shares, medians = [], []
    for _ in range(N_PERM):
        assign = {}
        for g in ("mens", "womens"):
            keys = [k for k in ret_sets if k[2] == g]
            for kd, i in zip(keys, rng.permutation(len(keys))):
                assign[kd] = (keys[i], ret_sets[keys[i]])
        gp = np.array(pairs_for(assign))
        if len(gp):
            shares.append(float(np.mean(gp > 0)))
            medians.append(float(np.median(gp)))
    shares, medians = np.array(shares), np.array(medians)
    print(f"  null raw-dated: median-gap 5th-95th "
          f"[{np.percentile(medians, 5):+.1f}, "
          f"{np.percentile(medians, 95):+.1f}] (mean "
          f"{medians.mean():+.1f}); depop-first share 5th-95th "
          f"[{np.percentile(shares, 5):.2f}, {np.percentile(shares, 95):.2f}]"
          f" (mean {shares.mean():.2f})")
    print(f"  real raw-dated (all {len(rg)} matched pairs): median "
          f"{np.median(rg):+.1f}, share {np.mean(rg > 0):.2f}  ->  "
          f"p(null median >= real) = {np.mean(medians >= np.median(rg)):.4f},"
          f" p(null share >= real) = "
          f"{np.mean(shares >= np.mean(rg > 0)):.4f}")
    okg = []
    for p in ok.itertuples():
        od = onset(p.category, p.term, p.gender, "depop", p.direction, X_MAIN)
        orr = onset(p.category, p.term, p.gender, "retail", p.direction,
                    X_MAIN)
        if od is not None and orr is not None:
            okg.append(orr - od)
    okg = np.array(okg)
    print(f"  real raw-dated (13 audited): median {np.median(okg):+.1f}, "
          f"share {np.mean(okg > 0):.2f}  ->  p(null median >= real) = "
          f"{np.mean(medians >= np.median(okg)):.4f}, p(null share >= real) "
          f"= {np.mean(shares >= np.mean(okg > 0)):.4f}")
    print("  recentering check: null share ~0.50 means raw dating is "
          "symmetric machinery; persistently >0.50 means series shapes "
          "themselves carry the asymmetry")


def part3(ok):
    print("\nPART 3 — mechanical decomposition (retail start: ext profile "
          "vs 2020-window profile)")
    old_ret = OLD[OLD.venue == "retail"]
    rows = []
    for p in ok.itertuples():
        cand = old_ret[(old_ret.category == p.category)
                       & (old_ret.term == p.term)
                       & (old_ret.gender == p.gender)
                       & (old_ret.direction == p.direction)]
        best = None
        for c in cand.itertuples():
            if c.start <= p.retail_end and c.end >= p.retail_start:
                d = abs(MIDX.get(c.start, 999) - MIDX[p.retail_start])
                if best is None or d < best[0]:
                    best = (d, c)
        if best:
            c = best[1]
            shift = MIDX[p.retail_start] - MIDX[c.start]
            rows.append((p.term, p.gender, p.direction, p.retail_start,
                         c.start, shift))
    if rows:
        sh = np.array([r[5] for r in rows])
        for r in rows:
            print(f"  {r[0]:>15s} {r[1][0].upper()} {r[2]:>4s}  ext "
                  f"{r[3]}  2020win {r[4]}  shift {r[5]:+d} mo")
        print(f"  matched {len(rows)}/{len(ok)} pairs; median shift "
              f"{np.median(sh):+.1f} mo, mean {sh.mean():+.1f} "
              f"(positive = ext profile dates retail LATER)")
    else:
        print("  no old-table retail matches found")


if __name__ == "__main__":
    ok = part1()
    part2(ok)
    part3(ok)
