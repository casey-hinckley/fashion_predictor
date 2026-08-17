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
# Verdicts from reading the evidence above, criteria applied to BOTH sides:
#   NOISE      either side's episode has |mean_elev| < 1.0 and |peak| < 2.0
#              (the knit-mens bar that killed a retail-first pair)
#   EDGE       either side's move is substantially (>~30%) complete before
#              the 2020 window edge or its certified start (left-censoring /
#              late-leg certification; the y2k-W bar)
#   ARTIFACT   certified episode with no corresponding raw-level move
#              (level-below-norm era, not a decline; high-rise-M retail)
# ext2017 verdicts, re-judged from scratch against the new evidence dump
# (2020-window verdicts do not transfer). Same mechanical criteria, both
# directions; LAG = leader's raw elevation visibly predates its certified
# start by years (floor-flicker / slow-climb certification lag), so the gap
# contradicts raw levels — the ext2017 sibling of EDGE.
VERDICTS = {
    ("high rise", "womens", "down"): ("EDGE", "retail fell 67->57 in 2020-23 before its certified 2024 start (~50% of move); venues declined ~in parallel from 2021"),
    ("patchwork", "mens", "down"): ("NOISE", "retail side elev -0.8 peak -1.3 on ~1-2% base"),
    ("minimal", "mens", "up"): ("NOISE", "depop side elev +0.8 peak +1.5 on 1-3% base"),
    ("wool", "mens", "up"): ("NOISE", "retail side elev +0.9 peak +1.4, raw 2.6->4.2->3.2 wiggle"),
    ("straight", "mens", "up"): ("EDGE", "retail climbed 4.5->6.7 in 2020-22 inside its own baseline window (~31% of move) before certified 2023-08 start; onset ambiguous"),
    ("skinny", "womens", "down"): ("EDGE", "retail fell 40->29 in 2020-22 (35% of move) before certified 2023-01 start"),
    ("slim", "mens", "down"): ("EDGE", "depop declined steadily from 2020 (4.6->3.4 by 2023) before its certified 2024-01 start; -3 gap contradicts raw timeline"),
    ("y2k", "womens", "up"): ("EDGE", "depop climbed 29->40.7 through 2017-2020 and sat ~2-3x retail's level all window; certified 2023 episode is a later wave"),
    ("baggy", "mens", "up"): ("EDGE", "depop at ~30% in 2017-19 vs retail 6.5 in 2020; resale elevation predates even the 2017 window"),
    ("low rise", "womens", "up"): ("LAG", "depop at 24.2% in 2022 vs 16.8% pre-covid norm (4x retail's level at retail's certified start) but floor-flicker delayed certification to 2024-08; -19 contradicts raw levels"),
}


def recompute():
    pr = PAIRS[~PAIRS.onset_uncertain].copy()
    pr["verdict"] = [VERDICTS.get((p.term, p.gender, p.direction),
                                  ("OK", ""))[0] for p in pr.itertuples()]
    pr["reason"] = [VERDICTS.get((p.term, p.gender, p.direction),
                                 ("OK", ""))[1] for p in pr.itertuples()]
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

    print(f"\nAFTER SYMMETRIC AUDIT: {len(ok)}/{len(pr)} pairs survive "
          f"({(pr.verdict == 'NOISE').sum()} noise, "
          f"{(pr.verdict == 'EDGE').sum()} window-edge, "
          f"{(pr.verdict == 'LAG').sum()} certification-lag, "
          f"{(pr.verdict == 'ARTIFACT').sum()} artifact)")
    stat(ok, "survivors            ")
    stat(ok[ok.direction == "up"], "climbs               ")
    stat(ok[ok.direction == "down"], "declines             ")
    print("\nsurviving pairs:")
    print(ok[["term", "gender", "direction", "gap", "dep_profile",
              "ret_profile", "still_growing"]]
          .sort_values("gap", ascending=False).to_string(index=False))
    print("\nkilled pairs:")
    print(pr[pr.verdict != "OK"][["term", "gender", "direction", "gap",
                                  "verdict", "reason"]]
          .sort_values("gap", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()
    recompute()
