# analysis/ : from parquet rows to the report's numbers

This is the study's statistical chain. Everything in the final report's
results sections is produced by the scripts in this directory, from the CV
rows and observation files upstream. This document walks the chain in order
and ends with a map from every reported number to the script and data file
behind it.

Run everything as `.venv-vision/bin/python analysis/<script>.py` from the
repo root; operational notes are in
[../dataset/RUNBOOK.md](../dataset/RUNBOOK.md) section 3.

## 1. `cv_consistency.py`: which attribute categories to trust

A model that reads the same garment differently across photos of the same
item cannot carry a time series. This script measures, per category,
within-product agreement of the top-1 label across multiple images of the
same Depop item (Cohen's kappa), and the analysis universe is fixed at the
categories with kappa >= 0.40. Kept: collar 0.61, detail 0.60, wash 0.58,
pattern 0.58, silhouette 0.57, fabric 0.50, era_style 0.49, rise 0.42.
Dropped: fit 0.19, hem_length 0.19, closure 0.24, neckline 0.25, top_length
0.25, sleeve_length 0.38. Color was dropped separately on principle
(photographed colorway is arbitrary). Result: **8 categories, 61 terms**.

## 2. `build_gender_walls_series.py`: the monthly share series

Reads the CV parquet rows (Depop: `vision_data/rows/{sem_pass,full_run}/`;
retail: `vision_data/rows/gender_sem/`), the Depop manifest and the wall
products file, and emits one JSON with, per **term x gender**, three monthly
series over **116 months (2017-01 to 2026-08)**:

- `dep`: the Depop sold-item share,
- `panel`: the equal-weight mean of each retailer's within-wall share (one
  vote per retailer, so a high-capture retailer cannot dominate),
- `retailers`: each retailer's own share, kept for inspection.

A share is **soft**: the mean softmax probability of the term across the
month's items, not a count of top-1 wins. Top-1 labels flip under small
perturbations and correlated flips distort a count share; the mean
probability degrades gracefully, with ambiguous items contributing a little
to several terms. The builder asserts per category that the stored vector
order matches the term-bank order before aggregating.

Coverage floors are applied here, upstream of everything, so the analysis
never sees a thin cell. Cells that fail a floor are **null, not zero**:

| Guard | Rule |
|---|---|
| Wall cell (retailer, gender, month) votes | >= 15 covered members for ungated categories, >= 6 for bottoms-gated, >= 5 for jeans/outerwear-gated |
| Panel value exists | >= 3 voting retailers, else null |
| Depop month | >= 30 classified items of that gender, else null |
| Dedupe | unique image within retailer x gender x month |

For the ungated categories (pattern, fabric, era_style), non-clothing top-1s
(shoes, bags, hats, jewelry) are excluded before shares are taken.

The resulting asymmetry is structural: Depop reaches back to 2017-01, the
retail panel effectively starts 2020. Section 5 below explains why that
forces two analysis frames.

Outputs: `data/gender_walls_20260813.json` (the 2017-01 build) and
`data/gender_walls_20260812.json` (the earlier 2020-01 build, kept because
the matched-window frame and the live dashboard read it; regenerating it
means setting `START = "2020-01"` and the old output name in the builder).

## 3. `trend_episodes.py`: what counts as a trend

Most movement in the series is not a trend: floral and linen rise every
summer, and single months jump on a handful of items. The detector converts
each series into discrete, dated **episodes**, sustained deviations from the
series' own seasonal norm, by a rule applied identically on both venues:

1. **Deseasonalize against a fixed early baseline.**
   `d(t) = share(t) - mean(share in the same calendar month over the
   venue's earliest three covered years)`. An early reference rather than
   the full-history mean matters: a series that is one long trend inflates
   its own full-history mean and suppresses its own signal.
2. **Smooth**: 3-month centered mean, requiring 2 of 3 months present. This
   also implements the gap rules: a 1-month coverage hole is filled from its
   neighbors; holes of 2 or more stay missing and split runs.
3. **Threshold on noise, not level.** An episode is a maximal run of months
   with smoothed `d >= +floor` (or `<= -floor` for declines), where
   `floor = max(0.3pp, REL x median|delta d| / sqrt(2))`. The scale term is
   the series' own month-to-month noise, so a jittery series needs a bigger
   move than a smooth one. One non-qualifying month is bridged if both
   neighbors qualify; runs shorter than `K` months are discarded. Declines
   count the same as rises (going out of style is an episode too), and an
   episode still running at the data edge is kept with its end marked open.
4. **Calibration of `K x REL`** used three criteria: few episodes on known
   seasonal terms, hits on five hand-known anchor trends (womens polka dots
   up, mens and womens baggy up, womens low rise up, womens skinny down),
   and the false-positive rate on year-shuffled surrogate copies of each
   series.

**Shipped rule: K = 15, REL = 1.5.** On the extended frame it yields **153
episodes** (104 Depop: 50 up, 54 down; 49 retail: 28 up, 21 down) across 234
scannable series-sides, hits 5/5 anchors, and false-fires about 0.049
episodes per series-side on the surrogates (roughly once per 20 series). 71
of the 153 episodes are right-censored by the 15-month minimum run. Each
episode carries term, gender, venue, direction, start, end, duration, mean
and peak elevation, cumulative area, the floor it cleared, and censoring
flags.

The 15-month minimum is a deliberate trade: short-lived trends and seasonal
spikes proved very hard to separate, so the study detects long-running
trends only.

## 4. `lead_lag.py`: pairing episodes across venues

A Depop episode and a retail episode are paired when they share **category,
term, gender and direction** and their spans overlap or sit within 12 months
of each other, greedy nearest-start. The pair's gap is
`retail start - depop start` in months, so **positive means resale moved
first**. On the extended frame, 153 episodes produce **23 pairs**; 81 Depop
episodes and 26 retail episodes never find a partner.

A detection-latency check confirms the gaps are not an artifact of the
noisier retail panel certifying later: the Spearman correlation between the
gap and (retail floor - depop floor) is -0.17, near zero.

## 5. Two frames, one switch

`trend_episodes.py`, `lead_lag.py` and `pair_null.py` read the env var
`EPISODES_FRAME` (default `ext2017`):

| `EPISODES_FRAME` | Series | Baseline | Episodes | Pairs | Used for |
|---|---|---|---|---|---|
| `ext2017` | `gender_walls_20260813.json` (2017-01 on) | Depop 2017-19, retail 2020-22 | 153 (`trend_episodes_20260813_ext2017.csv`) | 23 (`lead_pairs_ext2017.csv`) | Claim 1 (co-occurrence), the audit, the episode inventory |
| `window2020` | `gender_walls_20260812.json` (2020-01 on) | 2020-22, both venues | 180 (`trend_episodes_20260813.csv`) | 28 (`lead_pairs_20260813.csv`) | Claim 2 (ordering): the +10.5 headline frame |

Why two frames: ordering can only be read when both venues are treated
identically. On the extended frame the permutation null itself comes out
depop-first (median +19), a pure window effect: retail's 2020-22 baseline
swallows early retail moves and pushes retail certified starts later, while
Depop starts can date from 2020. On the matched window the null is centered
(median 0.0), so the ordering test discriminates. **Never quote a
cross-venue gap from an unmatched frame.** Co-occurrence, by contrast, does
not compare dates across venues, so it uses the extended frame where the
episode inventory is richest.

## 6. `audit_pairs.py`: symmetric audit of every pair

Every pair is re-checked against raw yearly levels, in both directions, and
sorted into three bins:

- **Clean** (13 pairs): both sides show a real move and both onsets are
  observable. These carry the measurable gaps.
- **NOISE** (3 pairs, removed): one side's "episode" is a sub-1pp wiggle on
  a tiny base; there is no co-movement to keep.
- **CENSORED** (7 pairs, kept for claim 1, excluded from timing): the
  co-movement is real but one side's true onset is not observable, so the
  gap is a bound, not a measurement (for example a second wave that must
  clear the first wave's inflated norm before certifying). The censored set
  is symmetric by construction: it removes thesis-friendly and
  thesis-hostile gaps alike.

A face-value sensitivity (bounds included as point values) is computed
alongside to check that the censoring sharpens the estimate rather than
creating it, and the headline ordering test runs on the matched-window
frame, untouched by the audit either way.

## 7. `pair_null.py`: the co-occurrence test (claim 1)

The null: retail's entire episode histories (real dates, durations,
directions, areas) are reassigned to random term keys within gender, Depop
stays fixed, and the identical pairing rule and scoring re-run, 1,000
times. Only the attribute labels change, so the null preserves each
venue's real episode timing and sizes (episodes cluster in calendar time,
so unrelated histories still produce some pairs; the null measures how
many).

The primary statistic: each side of a pair has an area (deviation from norm
summed over the episode), and a pair scores the **minimum of the two
areas**, summed over all pairs; the minimum discounts a pair whose episode
is substantial on only one venue. The pair count is the secondary
statistic. Each gets a one-sided permutation p-value against the 1,000
shuffles (printed to stdout), and the claim is evaluated on the audited
pair inventory (20 real pairs: 13 measurable plus 7 censored, minus the 3
noise removals):

| Statistic | Real | Null mean | Null 5th-95th | p |
|---|---|---|---|---|
| Min-area score (primary) | 2,482 | 1,555 | [839, 2,403] | **0.033** |
| Pair count | 23 | 15.6 | [11, 21] | **0.012** |

## 8. Claim 2: the ordering test on the matched window

Ordering is read on the symmetric 2020-onward frame only (see section 5):
both venues cut to 2020-01, deseasonalized against the same 2020-22
reference, episodes re-detected and re-paired. The test statistic is the
**median start-to-start gap** across the matched pairs, with the
resale-first/retail-first split, and a permutation p-value from the same
1,000-relabel null, which is centered on zero on this frame and so can
discriminate.

Two corroborations run alongside:

- `raw_onset.py` dates onsets with no seasonal machinery at all: on the
  3-month-smoothed **raw** share, the onset is the first month after the
  pre-peak minimum that crosses 20% of the in-window move and sustains 3
  months, identical on both venues, on the same matched window. It also
  prints the unmatched-frame version for the record; those numbers are
  window artifacts and are never quotable (section 5).
- Because the pairs are not independent (both genders of one trend, up and
  down legs of one wave), a term-collapsed summary is computed alongside
  the pair-level statistics.

Only measurable gaps enter; censored pairs contribute nothing.

| Frame | n | Median gap | Depop-first / retail-first | p |
|---|---|---|---|---|
| Matched window, certified starts (headline) | 28 | **+10.5 mo** | 19 / 9 | **0.027** |
| Matched window, profile-free raw onset | 13 | **+9 mo** | 8 / 4 | (no valid null) |
| Extended frame, all pairs | 23 | +15 mo | 16 / 7 | 0.093 |
| Extended frame, measurable after audit | 13 | +22 mo | 11 / 2 | 0.022 |

The extended-frame rows are window artifacts (section 5) and are not the
estimate. The term-collapsed summary: 18 keys, median +13, sign p = 0.096.
The per-pair tables are in [../METHODS.md](../METHODS.md) section 8.3.

## 9. `trigger_backtest.py`: how much lead survives real-time confirmation

The start-to-start gaps are hindsight numbers: the detector needs a 15-month
run before it certifies an episode, so nobody watching live could act on a
"start". The backtest replays the Depop series as a live observer would
have seen them: trailing 3-month smoothing (no look-ahead), noise floor
computed from past months only, fire on the first month where the deviation
has cleared the floor for `k` consecutive months, `k` swept 2 to 15, on the
matched window.

Each fire is scored against the certified tables: did it land in a Depop
episode retail followed, in a certified episode retail never followed, or
in nothing certified; and for the followed ones, how many months remained
to the retail certified start. Per `k` that yields a precision (fires on
real certified episodes), a follow rate (fires on moves retail followed),
and the distribution of lead remaining. The frontier is written to
`data/trigger_backtest_20260819.csv` (per-`k` summary),
`data/trigger_fires_20260819.csv` (every fire) and
`figs/trigger_frontier.png`.

Headline values: lead remaining falls about one month per month of
confirmation (approximately the start-to-start gap minus `k`). At the
report's operating point of **k = 10**, 76% of runs that sustain ten
months become full certified episodes (roughly half at six months, 93% at
fifteen), and the trends retail followed still offered a median 5 months
of usable lead. The follow rate plateaus at roughly one in five at every
`k` (the same before mid-2023, when retail had two years to respond).
Followed episodes are somewhat larger (median area 163 vs 109) and longer
(30 vs 24 months) than unfollowed ones, with heavy overlap. The backtest
is in-sample on the same pairs the detector certified; the full k-sweep
table is in [../METHODS.md](../METHODS.md) section 8.4.

## 10. Measurement caveats

Properties of the chain that any reading of its output has to carry: the
152-seller seed carries survivorship in the early years; a retail month is
a sample of at most 2 captures, not the whole month; only timing is
comparable across venues, never level (product mix and photography
differ); the wall is one step upstream of the transaction, a proxy for
sales; attributes elevated during the baseline years inflate their own
norm and certify late or not at all; only runs of 15+ months are detected;
71 of 153 episodes are right-censored; the detector's surrogate
false-positive rate is 0.049 episodes per series-side; pairs are not
independent (both genders of one trend, up and down legs of one wave). The
full list with explanations is [../METHODS.md](../METHODS.md) section 9.

## Files

| File | Producer | Content |
|---|---|---|
| `data/gender_walls_20260813.json` | `build_gender_walls_series.py` | Monthly share series, 2017-01 on (ext2017 frame input) |
| `data/gender_walls_20260812.json` | same builder, 2020-01 start | Matched-window frame input; also inlined in the dashboard |
| `data/trend_episodes_20260813_ext2017.csv` | `trend_episodes.py` (ext2017) | The 153 certified episodes |
| `data/trend_episodes_20260813.csv` | `trend_episodes.py` (window2020) | The matched-window episodes |
| `data/lead_pairs_ext2017.csv` | `lead_lag.py` (ext2017) | The 23 extended-frame pairs |
| `data/lead_pairs_20260813.csv` | `lead_lag.py` (window2020) | The 28 matched-window pairs behind the +10.5 headline |
| `data/pair_audit_20260813.csv` | `audit_pairs.py` | Per-pair audit verdicts (clean / NOISE / CENSORED) |
| `data/trigger_backtest_20260819.csv`, `data/trigger_fires_20260819.csv` | `trigger_backtest.py` | Precision and lead-remaining per confirmation length; every fire |
| `figs/` | the detector, pairing and backtest scripts | Episode, gap and frontier figures |
| `dashboards/gender_walls_dashboard.html` | template + series JSON | Interactive series browser (edit the `.template.html`, then re-inject the JSON at the `__DATA__` token) |

`pair_null.py` and `raw_onset.py` print their results to stdout rather than
writing files; the reported values are quoted in the report and above.
