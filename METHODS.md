# Resale-to-Retail Trend Lead Study: complete methods

This is the single-file version of the study's methodology: the mechanics of
every stage, from raw sources through the statistical tests, in order, with
the numerical outputs each stage produced. Interpretation and discussion of
the findings live in the report ([OVERVIEW.html](OVERVIEW.html)); this file
states procedures and numbers. Each section links to the per-directory doc
that sits next to the code; how to run every stage is
[dataset/RUNBOOK.md](dataset/RUNBOOK.md).

---

## 1. The question and the design

Does a garment trend appear in secondhand resale before it appears in
mainstream retail, and if so, by how many months?

The design builds two independent monthly time series of the *same* garment
attributes, measured by the *same* computer-vision model, on two venues:

| | Independent variable | Dependent variable |
|---|---|---|
| Venue | Depop sold listings | Mainstream retailers' mens/womens shop walls |
| What it measures | Resale demand (an item sold) | Retail assortment and placement (what the wall showed) |
| Timestamp | Sold date, recovered per item | Wayback capture date, exact |
| Split | Gender (Depop category taxonomy) | Gender (the wall itself is gendered) |

The hypothesis splits into two claims, tested separately: **co-occurrence**
(the two venues' attribute histories are not unrelated) and **timing** (when
they align, resale moves first). The null is that the histories are
unrelated, or that any alignment has no consistent ordering.

Three design choices follow. Both venues are measured by the same
computer-vision model on the same vocabulary, so nothing depends on how a
seller or retailer described a product. Everything is compared as a
**monthly share** (of all classified items in a venue, gender and month,
what fraction reads as *baggy*, *corduroy*, *y2k*), so the venues never need
a common price, size or product identity. And every series is kept **split
by gender**, because a trend can run in menswear and be flat in womenswear;
a pooled series hides it.

---

## 2. Independent variable: Depop sold items

Full detail: [depop/seller_match/PIPELINE.md](depop/seller_match/PIPELINE.md).

### 2.1 Harvest

Depop has no way to browse sold items and strips dates from every live
surface. The harvest (`dataset/depop_harvest.py`) works around both:

1. **Seed sellers.** 197 numeric `seller_id`s extracted once from archived
   Depop product pages (`depop/seller_match/extract_sellers.py`). The
   numeric id is stable and sufficient: Depop's shop endpoints accept it
   directly, so seller renames never break recovery (verified on renamed
   shops: the old username 404s, the numeric-id sold list still works).
2. **Session.** One headless Playwright + `playwright-stealth` Chromium
   lands on `depop.com` to acquire cookies; plain `requests` is
   TLS-fingerprint blocked (403). All `transcend-cdn.com` requests are
   aborted, because the consent script wraps `window.fetch` and
   intermittently kills API calls. Every fetch is retried: a transient
   failure must never be read as end-of-list.
3. **Pagination.** For each seller, an in-page `fetch()` walks
   `webapi.depop.com/api/v2/shop/{seller_id}/filteredProducts/sold/?limit=100&offset_id={cursor}`
   backward through the entire sold history. Each item object already
   carries every field the study needs, so no per-item detail call is made.

Ops discipline: single worker, 2.5s with jitter, escalating cooloffs on any
403/429 with a hard halt after three consecutive blocks, a daily request
cap, per-seller checkpointing, a STOP-file kill switch. Both full multi-day
harvests completed with zero blocks.

**Result: 174,249 sold-item rows across 152 live seller catalogs** (of 197
seeds; the remainder deleted or empty).

### 2.2 Sold-date recovery

The sold date is recovered from the pagination cursor, which decodes as
`base64(productId | ISO-8601 timestamp | index)`, where the timestamp is the
item's **sold or marked-sold event** and the list is sorted strictly
descending by it. Walking the cursor backward through a seller's history
therefore dates every item: exact at every 100-item page boundary,
bracketed to at most a 100-item window in between (`bracket_low/high`,
`date_precision` = `exact` | `interpolated`). Rows whose bracket sits inside
one calendar month are month-safe regardless, and months are all the
analysis uses. Verification (2026-07): cursor timestamps are unordered in
product-id terms, a 2019-created item carried a 2020-11 timestamp, and four
Wayback cross-checks bracketed correctly in both directions.

### 2.3 Gender and taxonomy

`dataset/join_depop_gender.py` fetches Depop's numeric category tree once
(through the same stealth session) and joins it onto every row by
`category_id`. The tree is gendered at the top level (Menswear, Womenswear,
Kids), which yields `gender`, `category_path`, and the seller-declared
`garment_type_listed` / `garment_zone_listed` that the vision layer treats
as authoritative.

### 2.4 What the IV contains

| | |
|---|---|
| Sold items | **174,249** (1 sale = 1 product) |
| Seller catalogs | 152 |
| Sold-date span | 2015-06 to 2026-07, dense from 2018 |
| Gender | 89,471 men, 71,828 women, 1,209 kids, 11,652 unlabeled |
| Fields per item | product_id, seller_id, title, full description, listed price, brand_id, category_id, sizes, status (`PURCHASED` 57% / `MARKED_AS_SOLD` 43%), up to 8 image URLs |

Rows by sold year:

| 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 (part) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 11 | 845 | 4,294 | 9,055 | 13,839 | 22,603 | 19,705 | 21,635 | 23,367 | 21,357 | 24,295 | 13,154 |

Price is the **listed** price (private offers are invisible), carried as a
bonus field and not used in the analysis.

---

## 3. Dependent variable: retail gender walls

Full detail:
[dependent variables/retail_bestsellers/README.md](dependent%20variables/retail_bestsellers/README.md).

### 3.1 What is measured

Retailers do not publish sales by product, so the measured surface is each
retailer's **mens and womens general shop pages sorted by "featured"**, as
captured by the Wayback Machine. A capture is a snapshot of the assortment
the retailer chose to place forward, per gender, on a known date. The
gender label comes free because the wall itself is gendered.

### 3.2 Source and era discovery

Candidate URLs were profiled with a Wayback CDX density probe
(`gender_probe2.py`), then sampled per era (`fetch_gender_samples.py`) to
check that product data actually exists in the archived HTML. The result is
**30 source labels across 10 retailers, of which 28 labels across 9
retailers yield product rows** (Aeropostale's two labels fetched but parsed
to nothing). Several retailers stitch two URL generations to cover the
span: Hollister `/guys|girls` to 2022-10 then `/mens|womens`; Zumiez
`.html` era then modern; American Eagle Endeca era then Ember, with tops
and bottoms category pages filling months where the general wall
server-renders nothing.

### 3.3 Harvest

`harvest_gender_walls.py` runs three checkpointed stages: full
daily-collapsed CDX listing per source, a plan of up to **2 captures per
source-month** (preferring 200s, spread across the month), then fetch of
the raw un-rewritten snapshot (`web/{ts}id_/{url}`) and parse. Politeness:
single request stream, 4s delay, 120s cooldown after a connection refusal,
per-source consecutive-failure breaker.

Per-retailer parsers (`gender_parsers.py`, built on the hardened card
machinery in `parsers.py`) add the era handling each site needs:

- **Abercrombie / Hollister**: PDP links plus, for 2023+, Apollo
  `Product:<id>` records giving the primary face-out image key, from which
  the `img.abercrombie.com` URL is constructed.
- **American Eagle**: tiles carry a placeholder SVG, so the image URL is
  constructed as `s7d2.scene7.com/is/image/aeo/<pid>_of`, which still
  serves retired products live.
- **Nike**: 2026-era pages are chunked RSC payloads; all `products` arrays
  are merged, not just the first.
- **Zumiez**: `data-index` is an explicit rank.
- **adidas, H&M, Zara, Free People**: DOM cards plus embedded JSON where
  present.

### 3.4 Images

Wall product images are fetched from the **live retailer CDNs**
(`fetch_gender_images.py`, multi-threaded), which still serve most retired
products and keep web.archive.org free for the harvester. Misses are
retried through a Wayback `im_` fallback pass
(`wayback_image_fallback_mt.py`, four workers behind a global ban gate),
queued only where the CDX inventory proves the image is archived. The image
set is **frozen as of 2026-08-17** at the 39,863 unique images the CV pass
measured on 2026-08-13.

### 3.5 What the DV contains

| | |
|---|---|
| Retailers | **9**: Abercrombie, American Eagle, Nike, Hollister, H&M, adidas, Zumiez, Zara, Free People |
| Source labels (URL generations) | 30 defined, 28 productive |
| Archived captures parsed | **2,632** |
| Product observations | **135,090** (63,565 mens / 71,525 womens) |
| Observations with an image URL | 122,948 |
| Unique wall images | 47,116 |
| Usable span | 2020 to 2026, isolated earlier months only |

Two composition notes carried into the series metadata: Zara's archived
womens page is new-in rather than featured, and Free People's wall tiles
are skeletons in most eras, so both contribute thin coverage.

---

## 4. Attribute measurement

Full detail: [vision/README.md](vision/README.md).

### 4.1 Model and pass

One pass per unique image (`sem_gender_loop.py` for walls,
`sem_pre2020_pass.py` and the original full pass for Depop), running
**`Marqo/marqo-fashionSigLIP`** through `open_clip` on Apple MPS at roughly
30 images/second. Per image the pipeline stores:

1. The full L2-normalized image embedding, so any re-scoring is a pure
   function of stored data and never needs the model again.
2. Per attribute category, cosine similarity against each term's text
   embedding, softmaxed **within** the category: top-1 term, its
   probability, and the **full probability vector**.

Because the whole vector is stored, the target term, the threshold and the
aggregation are all re-tunable with zero re-inference.

### 4.2 Vocabulary and gating

The term bank (`vision/configs/term_banks_v1.json`, v3) defines 16
categories, each declaring `applies_to` so only the categories valid for
the resolved garment type are scored. The analysis uses **8 categories, 61
terms**:

| Category | Scored on | Terms |
|---|---|---|
| pattern | all clothing | a solid color, stripes, plaid, a floral print, polka dots, a graphic print, camouflage, an animal print, colorblocking, tie-dye, paisley |
| fabric | all clothing | denim, cotton, knit fabric, leather, fleece, silk, linen, corduroy, nylon, wool, velvet |
| era_style | all clothing | y2k, 90s, vintage, workwear, minimal, streetwear |
| silhouette | jeans, trousers, shorts, leggings | skinny, slim, straight, bootcut, flared, wide leg, baggy, relaxed, barrel, cargo |
| detail | jeans, trousers, shorts, skirt | cargo pockets, carpenter loops, embroidered, patchwork, plain, pleated |
| rise | jeans, trousers, shorts, skirt | low rise, mid rise, high rise |
| wash_texture | jeans | light wash, medium wash, dark wash, black, raw, acid wash, stone wash, distressed, ripped, clean |
| collar | jacket, coat, shirt | collared shirt, lapel collar, hooded top, collarless top |

The eight are what survive two exclusions. **Color** is dropped on
principle: many products are offered in several colorways and the
photographed one is arbitrary. Six categories are dropped by a measurement
gate (`analysis/cv_consistency.py`): within-product top-1 agreement across
multiple images of the same item, measured as kappa, below 0.40. Dropped:
fit 0.19, hem_length 0.19, closure 0.24, neckline 0.25, top_length 0.25,
sleeve_length 0.38. Kept: collar 0.61, detail 0.60, wash 0.58, pattern
0.58, silhouette 0.57, fabric 0.50, era_style 0.49, rise 0.42.

For ungated categories (pattern, fabric, era_style), non-clothing top-1s
(shoes, bags, hats, jewelry) are excluded before shares are taken.

### 4.3 Soft shares

A share is the **mean softmax probability** of the term across items, not
the count of top-1 wins. Top-1 labels flip under small perturbations and
correlated flips distort a count; the mean probability degrades gracefully,
with an ambiguous item contributing a little to several terms instead of
flipping wholesale. The series builder asserts, per category, that the
stored vector order matches the term-bank order before it aggregates.

### 4.4 CV volumes

| | Depop | Retail walls |
|---|---|---|
| Classified products | 136,617 (78% of the sold set) | 39,863 unique wall images |
| Feeding the series (with gender, 2017+) | 125,992 (74,958 mens / 51,034 womens) | 75,832 covered member-months (87% of membership) |

---

## 5. Monthly share series

`analysis/build_gender_walls_series.py` emits one JSON with, per
**term x gender**, three series over **116 months (2017-01 to 2026-08)**:

- **`panel`**: the equal-retailer mean of each retailer's within-wall
  share. Equal weighting, not pooled, so a high-capture retailer cannot
  dominate the panel.
- **`retailers`**: each retailer's own within-wall share, kept for
  inspection.
- **`dep`**: the Depop sold-item share for the same gender and month.

Coverage floors, applied upstream so the analysis never sees a thin cell;
cells that fail a floor are **null, not zero**:

| Guard | Rule |
|---|---|
| Wall cell (retailer, gender, month) votes | >= 15 covered members for ungated categories, >= 6 for bottoms-gated, >= 5 for jeans/outerwear-gated |
| Panel value exists | >= 3 voting retailers, else null |
| Depop month | >= 30 classified items of that gender, else null |
| Dedupe | unique image within retailer x gender x month |

Resulting coverage (panel months with >= 3 retailers, mens / womens, then
Depop months):

| Category | Panel | Depop |
|---|---|---|
| pattern, fabric, era_style | 77 / 76 (2020-01 onward, plus two isolated mens months in 2018-19) | 115 / 115 |
| silhouette | 75 / 75 | 111 / 100 |
| detail, rise | 75 / 72 | 111 / 104 |
| collar | 55 / 41 | 113 / 112 |
| wash_texture | 30 / 34 | 47 / 7 |

The asymmetry is structural: Depop reaches back to 2017-01, the retail
panel effectively starts 2020. Section 7.3 explains why that forces a
matched comparison window for any ordering claim.

---

## 6. Trend-episode detection

`analysis/trend_episodes.py` converts each series into discrete, dated
**episodes**: sustained deviations from the series' own seasonal norm, by a
rule applied identically on both venues.

1. **Deseasonalize against a fixed early baseline.**
   `d(t) = share(t) - mean(share in the same calendar month over the
   venue's earliest three covered years)`, Depop 2017-2019 and retail
   2020-2022. An early reference rather than the full-history mean matters:
   a series that is one long trend inflates its own full-history mean and
   suppresses its own signal.
2. **Smooth.** 3-month centered mean, requiring 2 of 3 months present. This
   also implements the gap rules: a 1-month coverage hole is filled from
   its neighbors; holes of 2 or more stay missing and split runs.
3. **Threshold on noise, not on level.** An episode is a maximal run of
   months with smoothed `d >= +floor` (or `<= -floor` for declines), where
   `floor = max(0.3pp, REL x median|delta d| / sqrt(2))`. The scale term is
   the series' own month-to-month noise, robust to slow trends, so `REL`
   reads as "sustained elevation of at least REL noise sigmas". One
   non-qualifying month is bridged if both neighbors qualify; runs shorter
   than `K` months are discarded. Declines count the same as rises (an
   attribute falling out of style is an episode too), and an episode still
   running at the data edge is kept with its end marked open.
4. **Calibrate `K x REL`** against three criteria: episode count on known
   seasonal terms (want few), hit/miss on five hand-known anchor trends
   (womens polka dots up, mens and womens baggy up, womens low rise up,
   womens skinny down), and the surrogate false-positive rate from
   year-shuffled copies of each series.

**Shipped rule: K = 15, REL = 1.5.** On the extended frame it yields **153
episodes** (104 Depop: 50 up, 54 down; 49 retail: 28 up, 21 down) across
234 scannable series-sides, hits **5/5 anchors**, leaves 19 episodes on
seasonal terms, and measures a surrogate false-positive rate of **0.049
episodes per side** (roughly once per 20 series). 71 of the 153 episodes
are right-censored by the 15-month minimum run. Each episode carries
category, term, gender, venue, direction, start, end, duration, mean and
peak elevation, cumulative area, the floor it cleared, and censoring flags.

The 15-month minimum is a deliberate trade: short-lived spikes and ordinary
seasonal swings proved very hard to separate, so the study detects
long-running trends only.

---

## 7. Cross-venue pairing, audit, and null models

### 7.1 Pairing

`analysis/lead_lag.py` pairs a Depop episode with a retail episode only
when they share **category, term, gender and direction** and their spans
overlap or sit within 12 months of each other, greedy nearest-start. The
gap is `retail start - depop start` in months, so **positive means resale
moved first**. On the extended frame, 153 episodes produce **23 pairs**; 81
Depop episodes and 26 retail episodes never find a partner.

A detection-latency check confirms the gaps are not an artifact of the
noisier retail panel certifying later: the Spearman correlation between the
gap and (retail floor - depop floor) is -0.17, near zero.

### 7.2 Symmetric audit

`analysis/audit_pairs.py` re-checks every pair, in both directions, against
raw yearly levels rather than the detector's output, and sorts pairs into
three bins:

- **Clean** (13 pairs): both sides show a real move and both onsets are
  observable. These carry the measurable gaps.
- **NOISE** (3 pairs, removed): one side's "episode" is a sub-1pp wiggle on
  a tiny base; there is no co-movement to keep.
- **CENSORED** (7 pairs, kept for claim 1, excluded from timing): the
  co-movement is real but one side's true onset is not observable, so the
  gap is a bound, not a measurement. When the follower was already partway
  through its move at the window edge, the true gap is smaller than
  measured (an upper bound; 3 pairs). When the leader's onset predates the
  window, or its certification was demonstrably delayed relative to raw
  levels (a floor-flickering slow climb, or a second wave that must clear a
  high first-wave norm before certifying, as with mens baggy), the true gap
  is larger than measured (a lower bound; 4 pairs). A bound carries no
  usable sign or magnitude, so censored pairs sit outside every median and
  sign test, but they remain in the pair table as real, bounded
  co-movements.

The audit is symmetric by construction: the censored set contains both
thesis-friendly gaps (womens high rise, <= +27) and thesis-hostile ones
(womens low rise, >= -19; mens baggy, >= -5). A face-value sensitivity
(bounds included as point values) is computed alongside: median +15.5, 14
resale-first / 6 retail-first, sign p = 0.12. The ordering test runs on
the matched-window frame, untouched by the audit either way.

### 7.3 Null models and the two frames

**The co-occurrence statistic** (`analysis/pair_null.py`). Each side of a
pair has its own area (deviation from norm summed over the episode's
months), measured independently on its own venue. A pair scores the
**minimum of the two areas**, and the statistic is that score summed across
all pairs; the minimum discounts a pair whose episode is substantial on
only one venue. The pair count is kept as a secondary statistic.

**The null.** Retail's entire episode histories (real dates, durations,
directions, areas untouched) are reassigned to random term keys within
gender; Depop stays fixed; the identical pairing rule and scoring re-run,
1,000 times. Only the attribute labels change, so the null preserves each
venue's real episode timing and sizes.

**Two frames, one switch** (`EPISODES_FRAME`, read by `trend_episodes.py`,
`lead_lag.py`, `pair_null.py`):

| Frame | Series | Baseline | Episodes / pairs | Used for |
|---|---|---|---|---|
| `ext2017` | 2017-01 on | Depop 2017-19, retail 2020-22 | 153 / 23 | Claim 1 (co-occurrence), the audit, the episode inventory |
| `window2020` | 2020-01 on | 2020-22, both venues | 180 / 28 | Claim 2 (ordering) |

The ordering test runs only on the matched frame: on the extended frame the
permutation null itself comes out depop-first (median +19, a window effect
of retail's later start), while on the matched window the null is centered
(median 0.0). **Never quote a cross-venue gap from an unmatched frame.**

A second, profile-free dating method (`analysis/raw_onset.py`) applies the
same matched-window rule: on the 3-month-smoothed **raw** share, the onset
is the first month after the pre-peak minimum that crosses 20% of the
in-window move and sustains for 3 months. No seasonal machinery, identical
on both venues.

---

## 8. The statistics

### 8.1 Co-occurrence (claim 1)

Two statistics against the 1,000 label-shuffled null runs of Section 7.3,
each with a one-sided permutation p-value: the **summed min-area score**
(primary) and the **matched-pair count**. Computed on the extended frame,
where the episode inventory is richest; co-occurrence does not compare
dates across venues, so the unequal spans do not bias it. The claim is
evaluated on the audited pair inventory (20 real pairs: 13 measurable plus
7 censored, minus the 3 noise removals).

| Statistic | Real | Null mean | Null 5th-95th | p |
|---|---|---|---|---|
| Min-area score (primary) | 2,482 | 1,555 | [839, 2,403] | **0.033** |
| Pair count | 23 | 15.6 | [11, 21] | **0.012** |

### 8.2 Ordering (claim 2)

The test statistic is the **median start-to-start gap** across matched
pairs, with the resale-first/retail-first split and a permutation p-value
from the same relabeling null, read on the matched-window frame only
(Section 7.3). The profile-free raw-onset dating runs on the same window as
a corroboration. Only measurable gaps enter; censored pairs contribute
nothing.

| Frame | n | Median gap | Depop-first / retail-first | p |
|---|---|---|---|---|
| Matched window, certified starts (headline) | 28 | **+10.5 mo** | 19 / 9 | **0.027** |
| Matched window, profile-free raw onset | 13 | **+9 mo** | 8 / 4 | (no valid null) |
| Extended frame, all pairs | 23 | +15 mo | 16 / 7 | 0.093 |
| Extended frame, measurable after audit | 13 | +22 mo | 11 / 2 | 0.022 |

The extended-frame rows are window artifacts (the Depop series reaches
three years further back, so a Depop onset can be dated where retail has no
data); they are listed for completeness and are not the estimate. Because
the pairs are not independent (both genders of one trend, up and down legs
of one wave), a term-collapsed summary is computed alongside: 18 keys,
median +13, sign p = 0.096.

### 8.3 The pairs

Positive = resale first; direction "down" means the attribute is receding
on both venues. The 13 measurable pairs of the extended frame:

| Term | Gender | Direction | Depop start | Retail start | Gap |
|---|---|---|---|---|---|
| corduroy | mens | up | 2020-12 | 2023-10 | +34 |
| plaid | womens | down | 2020-08 | 2023-03 | +31 |
| y2k | mens | up | 2022-12 | 2025-06 | +30 |
| a solid color | womens | up | 2021-01 | 2023-01 | +24 |
| 90s | mens | down | 2020-02 | 2021-12 | +22 |
| slim | womens | down | 2021-11 | 2023-09 | +22 |
| bootcut | womens | up | 2022-08 | 2024-06 | +22 |
| skinny | mens | down | 2021-03 | 2022-12 | +21 |
| cargo | mens | up | 2021-09 | 2023-01 | +16 |
| a solid color | mens | up | 2021-09 | 2022-12 | +15 |
| 90s | womens | down | 2021-09 | 2021-12 | +3 |
| linen | mens | up | 2024-09 | 2024-01 | -8 |
| mid rise | mens | down | 2025-04 | 2024-07 | -9 |

(These are extended-frame dates; the claim 2 estimate comes from the 28
matched-window pairs in `analysis/data/lead_pairs_20260813.csv`.)

The seven timing-censored pairs (claim 1 only; gaps are bounds, not
measurements):

| Term | Gender | Direction | Gap bound | Censored side |
|---|---|---|---|---|
| high rise | womens | down | <= +27 | retail onset predates its certified start |
| straight | mens | up | <= +10 | retail onset inside its own baseline window |
| skinny | womens | down | <= +3 | retail onset predates its certified start |
| y2k | womens | up | >= -3 | depop onset predates the 2017 window |
| slim | mens | down | >= -3 | depop onset predates its certified start |
| baggy | mens | up | >= -5 | depop second-wave certification floor-delayed |
| low rise | womens | up | >= -19 | depop certification floor-delayed by years |

### 8.4 Real-time confirmation backtest

The start-to-start gaps are hindsight numbers: the detector needs a
15-month qualifying run plus a month of centered smoothing before it
certifies, so nobody watching live could act on a "start".
`analysis/trigger_backtest.py` therefore replays the Depop series as a live
observer would have seen them: trailing 3-month smoothing (no look-ahead),
the noise floor computed from past months only, fire on the first month
where the deviation has cleared the floor for `k` consecutive months, with
`k` swept from 2 to 15, on the matched window. Each fire is scored against
the certified tables: whether it lands in a Depop episode that paired with
a retail episode, in a certified episode retail never followed, or in
nothing certified; and for the followed ones, the months remaining to the
retail certified start.

Lead remaining falls about one month per month of confirmation (to a close
approximation, the start-to-start gap minus `k`):

| Confirmation `k` | All 23 pairs: median lead remaining | 13 audited pairs: median lead remaining | Audited pairs still ahead of retail |
|---|---|---|---|
| 3 | +12 | +19 | 10 / 13 |
| 6 | +9 | +16 | 10 / 13 |
| 9 | +6 | +13 | 10 / 13 |
| 12 | +3 | +9.5 | 9 / 13 |
| 15 (the shipped detector) | 0 | +6.5 | 8 / 13 |

The report's operating point is **k = 10**: 76% of runs that sustain ten
months go on to become full certified episodes (roughly half do at six
months, 93% at fifteen), and the trends retail followed still offered a
median 5 months of usable lead at that setting.

Precision and follow rate per `k`: at `k = 9` the rule fires 174 times
across the 112 Depop series, of which 25 sit in a Depop episode retail
followed, 89 in a certified Depop episode retail never followed, and 60 in
nothing certified. The share of fires landing on a move that reached these
retail walls plateaus at roughly one in five at every `k`, and restricting
to fires before mid-2023 (giving retail two years to respond) gives the
same one in five. Followed episodes are somewhat larger (median area 163
vs 109) and longer (30 vs 24 months) than unfollowed ones, with heavy
overlap; per-category crossover rates: silhouette and rise about 44%, era
style 31%, fabric 16%, pattern 12%, detail 9%, collar 0 of 8. The full
frontier is in `analysis/data/trigger_backtest_20260819.csv`, every fire
in `analysis/data/trigger_fires_20260819.csv`, the figure in
`analysis/figs/trigger_frontier.png`. The backtest is in-sample on the
same pairs the detector certified.

---

## 9. Measurement caveats

Properties of the pipeline that any reading of its output has to carry:

- The Depop seed set is 152 long-lived seller catalogs, so early years
  carry survivorship: only sellers still alive at harvest time contribute
  history.
- Retail months are built from at most 2 archived captures, so a month is a
  sample of the wall, not the whole month.
- Only the timing of a shift is comparable across venues, never the level:
  product mix, photography and garment-type composition differ between
  Depop and the retail walls.
- The retail wall is what the retailer carried and placed forward, one step
  upstream of the transaction; it is a proxy for sales, not a measurement
  of them.
- Attributes already elevated in the baseline years are flagged late or not
  at all: a trend running during the baseline inflates its own norm, and a
  second wave must clear the first wave's average.
- Only long-running trends are detected: the 15-month minimum run
  deliberately gives up on short-lived trends and seasonal spikes.
- 71 of 153 episodes are right-censored by the 15-month minimum run, so
  their end dates are bounds.
- The shipped detector's surrogate false-positive rate is 0.049 episodes
  per series side.
- Pairs are not independent (both genders of one trend, up and down legs
  of one wave), which is why the term-collapsed summary is computed
  alongside the pair-level statistics.
- Coverage before 2020 on the retail side, and before 2017 on the resale
  side, does not exist.

---

## Appendix: pipeline map

```
SOURCES                    HARVEST                       MEASUREMENT              SERIES                    ANALYSIS

Depop webapi          dataset/depop_harvest.py     FashionSigLIP            build_gender_walls_       trend_episodes.py
(sold catalogs)   ->  174k sold items          ->  semantics-only pass  ->  series.py             ->  153 episodes
                      cursor -> sold date          full prob vector          116 months                    |
                      join_depop_gender.py         + embedding               61 terms x gender x 2 venues  v
                                                                             coverage floors           lead_lag.py
Wayback Machine       harvest_gender_walls.py                                                          23 pairs
(9 retailers,     ->  2,632 captures           ->  39,863 wall images   ->                                 |
 mens/womens          135k wall observations       75,832 covered                                          v
 featured walls)      gender_parsers.py             member-months                                   audit_pairs.py -> 13 measurable
                      fetch_gender_images.py                                                        pair_null.py   -> co-occurrence p
                                                                                                    raw_onset.py   -> profile-free dating
                                                                                                    trigger_backtest.py -> confirmed-to-start lead
```

Per-directory docs, which this file condenses:
[depop/seller_match/PIPELINE.md](depop/seller_match/PIPELINE.md) (IV),
[dependent variables/retail_bestsellers/README.md](dependent%20variables/retail_bestsellers/README.md) (DV),
[vision/README.md](vision/README.md) (measurement),
[analysis/README.md](analysis/README.md) (series to results, with the
number-to-file map), [dataset/RUNBOOK.md](dataset/RUNBOOK.md) (how to run
everything).
