#!/usr/bin/env python3
"""Symmetric forensics for the lead-lag pairs + union-rule FP measurement.

Part 1: the shipped certification is an OR of two seasonal profiles; the
measured surrogate FP rate (0.012/side) was single-profile. Re-run the same
shuffle-year surrogates through the exact shipped rule (either profile
certifies, overlapping same-direction episodes merged) on the episode-free
series subset.

Part 2: evidence dump for EVERY onset-clean pair (not just thesis-hostile
ones): yearly raw levels both venues, episode amplitude vs floor, per-side
profile tier. Criteria applied identically to all pairs, stated here:
  FAKE-LEAD  follower was already at/near its episode level at the 2020
             window edge (its real move predates the window; certified
             episode is a later leg)
  NOISE      both sides' episodes are ~1pp-scale wiggles (knit-mens bar)
Run: .venv-vision/bin/python analysis/audit_pairs.py
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import trend_episodes as te  # noqa: E402

K, REL = 15, 1.5
# 2026-08-13 ext2017 rerun: single per-venue-baseline table
EPS = pd.read_csv(os.path.join(HERE, "data",
                               "trend_episodes_20260813_ext2017.csv"))
PAIRS = pd.read_csv(os.path.join(HERE, "data", "lead_pairs_ext2017.csv"))
GW = json.load(open(os.path.join(HERE, "data", "gender_walls_20260813.json")))


def union_count(s, k, rel):
    """Episode count under the exact shipped rule: either profile, merged
    same-direction overlapping spans."""
    eps = (te.episodes_for(s, k, rel)
           + te.episodes_for(s, k, rel, baseline=te.BASELINE))
    n = 0
    for direc in ("up", "down"):
        spans = sorted((te.MIDX[e["start"]], te.MIDX[e["end"]])
                       for e in eps if e["direction"] == direc)
        end = -10
        for a, b in spans:
            if a > end + 1:
                n += 1
            end = max(end, b)
    return n


def union_surrogate_fp(series, n_perm=30, seed=20260813):
    has_ep = [s for s in series if union_count(s, K, REL) == 0]
    rng = np.random.default_rng(seed)
    total = 0
    for s in has_ep:
        for _ in range(n_perm):
            fake = dict(s, share=te.year_permute(s["share"], rng))
            total += union_count(fake, K, REL)
    return len(has_ep), total / (len(has_ep) * n_perm)


def yearly(series_list):
    out = {}
    for m, v in zip(GW["months"], series_list):
        if v is not None:
            out.setdefault(m[:4], []).append(v)
    return {y: round(float(np.mean(v)), 1) for y, v in sorted(out.items())}


def main():
    # shipped rule is now baseline-single; its FP (0.049/side) is measured
    # in trend_episodes.py itself, so no union FP re-measurement here.
    ecols = ["mean_elev", "peak_elev", "floor", "profile"]
    ei = EPS.set_index(["category", "term", "gender", "direction",
                        "venue", "start"])
    print("\n" + "=" * 78)
    for p in PAIRS.sort_values("gap", ascending=False).itertuples():
        if p.onset_uncertain:
            continue
        cat = p.category
        td = GW["categories"][cat]["terms"][p.term][p.gender]
        dy, ry = yearly(td["dep"]), yearly(td["panel"])
        de = ei.loc[(cat, p.term, p.gender, p.direction, "depop",
                     p.depop_start)]
        re_ = ei.loc[(cat, p.term, p.gender, p.direction, "retail",
                      p.retail_start)]
        lead = "DEPOP-first" if p.gap > 0 else "retail-first"
        print(f"\n{p.term} · {p.gender} · {p.direction}   gap {p.gap:+d} "
              f"({lead})")
        print(f"  depop  yearly {dy}")
        print(f"  retail yearly {ry}")
        print(f"  depop  ep {p.depop_start}..{p.depop_end} elev "
              f"{de.mean_elev:+.1f} peak {de.peak_elev:+.1f} "
              f"floor {de.floor:.2f} [{de.profile}]")
        print(f"  retail ep {p.retail_start}..{p.retail_end} elev "
              f"{re_.mean_elev:+.1f} peak {re_.peak_elev:+.1f} "
              f"floor {re_.floor:.2f} [{re_.profile}]")


# ---------------------------------------------------------------------------
# Verdicts from reading the evidence above, criteria applied to BOTH sides.
# Two kinds of verdict (reframed 2026-08-20; the old EDGE/LAG labels both
# meant "gap untrustworthy" and were presented as removals):
#   NOISE      REMOVED. One side's "episode" is a sub-1pp wiggle on a tiny
#              base (|mean_elev| < 1.0, |peak| < 2.0): not a real move, so
#              there is no co-movement to keep.
#   CENSORED   KEPT as a real co-movement, but the GAP IS A BOUND, not a
#              measurement: one side's true onset is not observable, because
#              its move was already substantially (>~30%) underway at the
#              2020 window edge, predates the 2017 window, or its certified
#              start is demonstrably delayed relative to raw levels
#              (floor-flicker on a slow climb, or a second wave that must
#              clear a high earlier-wave norm before certifying).
#              bound="upper": the FOLLOWER's true start is earlier, so the
#              true gap <= measured. bound="lower": the LEADER-side onset is
#              earlier/unobservable, so the true gap >= measured. Either way
#              the pair carries no usable sign or magnitude, so censored
#              pairs are excluded from medians and sign tests (numerically
#              identical to the old removal) but reported as bounds.
#   ARTIFACT   certified episode with no corresponding raw-level move.
# Claim mapping (analysis/README.md §6-§8): OK pairs support Claim 1 (co-occurrence)
# AND Claim 2 (timing); CENSORED pairs support Claim 1 only; NOISE supports
# neither.
# ext2017 verdicts, re-judged from scratch against the evidence dump
# (2020-window verdicts do not transfer). Entries: (verdict, bound, reason).
VERDICTS = {
    ("high rise", "womens", "down"): ("CENSORED", "upper", "retail (follower) fell 67->57 in 2020-23 before its certified 2024 start (~50% of move); venues declined ~in parallel from 2021, so the true gap is <= +27 and likely near 0"),
    ("patchwork", "mens", "down"): ("NOISE", "", "retail side elev -0.8 peak -1.3 on ~1-2% base"),
    ("minimal", "mens", "up"): ("NOISE", "", "depop side elev +0.8 peak +1.5 on 1-3% base"),
    ("wool", "mens", "up"): ("NOISE", "", "retail side elev +0.9 peak +1.4, raw 2.6->4.2->3.2 wiggle"),
    ("straight", "mens", "up"): ("CENSORED", "upper", "retail (follower) climbed 4.5->6.7 in 2020-22 inside its own baseline window (~31% of move) before certified 2023-08 start; true gap <= +10"),
    ("skinny", "womens", "down"): ("CENSORED", "upper", "retail (follower) fell 40->29 in 2020-22 (35% of move) before certified 2023-01 start; true gap <= +3"),
    ("slim", "mens", "down"): ("CENSORED", "lower", "depop declined steadily from 2020 (4.6->3.4 by 2023) before its certified 2024-01 start; true depop onset earlier, so true gap >= -3"),
    ("y2k", "womens", "up"): ("CENSORED", "lower", "depop climbed 29->40.7 through 2017-2020 (never returning to its 2017 level); its onset predates the window, so true gap >= -3"),
    ("baggy", "mens", "up"): ("CENSORED", "lower", "two-wave: depop's 2020-21 elevation fell BELOW its 2017-19 norm in 2022 (trough 19% vs 30%), then a real second wave built from late 2024; certifying it requires clearing the high first-wave norm, so the certified 2025-03 start is floor-delayed vs the raw turn — true gap >= -5"),
    ("low rise", "womens", "up"): ("CENSORED", "lower", "depop at 24.2% in 2022 vs 16.8% pre-covid norm (elevated years before certification) but floor-flicker delayed certification to 2024-08; true depop onset earlier, so true gap >= -19"),
}


def recompute():
    pr = PAIRS[~PAIRS.onset_uncertain].copy()
    _dflt = ("OK", "", "")
    pr["verdict"] = [VERDICTS.get((p.term, p.gender, p.direction), _dflt)[0]
                     for p in pr.itertuples()]
    pr["bound"] = [VERDICTS.get((p.term, p.gender, p.direction), _dflt)[1]
                   for p in pr.itertuples()]
    pr["reason"] = [VERDICTS.get((p.term, p.gender, p.direction), _dflt)[2]
                    for p in pr.itertuples()]
    ei = EPS.set_index(["category", "term", "gender", "direction",
                        "venue", "start"])
    pr["dep_profile"] = [ei.loc[(p.category, p.term, p.gender, p.direction,
                                 "depop", p.depop_start)].profile
                         for p in pr.itertuples()]
    pr["ret_profile"] = [ei.loc[(p.category, p.term, p.gender, p.direction,
                                 "retail", p.retail_start)].profile
                         for p in pr.itertuples()]
    pr.to_csv(os.path.join(HERE, "data", "pair_audit_20260813.csv"),
              index=False)

    ok = pr[pr.verdict == "OK"]
    import math

    def stat(sub, label):
        g = sub.gap.to_numpy()
        if not len(g):
            print(f"  {label}: none")
            return
        pos, neg = int((g > 0).sum()), int((g < 0).sum())
        n = pos + neg
        p = (min(1.0, 2 * sum(math.comb(n, i)
                              for i in range(min(pos, neg) + 1)) / 2 ** n)
             if n else float("nan"))
        print(f"  {label}: n={len(g)} median {np.median(g):+.1f} "
              f"range [{g.min():+d}, {g.max():+d}] depop-first {pos}/"
              f"retail-first {neg} sign p={p:.3f}")

    cen = pr[pr.verdict == "CENSORED"]
    print(f"\nAFTER SYMMETRIC AUDIT: {len(ok)}/{len(pr)} pairs with "
          f"measurable gaps; {len(cen)} timing-censored "
          f"({(cen.bound == 'upper').sum()} bounded above, "
          f"{(cen.bound == 'lower').sum()} bounded below), "
          f"{(pr.verdict == 'NOISE').sum()} removed as noise, "
          f"{(pr.verdict == 'ARTIFACT').sum()} artifact")
    stat(ok, "measurable           ")
    stat(ok[ok.direction == "up"], "climbs               ")
    stat(ok[ok.direction == "down"], "declines             ")
    print("\nmeasurable pairs:")
    print(ok[["term", "gender", "direction", "gap", "dep_profile",
              "ret_profile", "still_growing"]]
          .sort_values("gap", ascending=False).to_string(index=False))
    print("\ncensored pairs (gap is a bound: upper = true gap <= shown, "
          "lower = true gap >= shown):")
    print(cen[["term", "gender", "direction", "gap", "bound", "reason"]]
          .sort_values("gap", ascending=False).to_string(index=False))
    print("\nremoved pairs:")
    print(pr[pr.verdict == "NOISE"][["term", "gender", "direction", "gap",
                                     "reason"]]
          .sort_values("gap", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()
    recompute()
