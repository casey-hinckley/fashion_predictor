# Resale-to-Retail Trend Lead Study

**Current state of the pipeline, 2026-08-19.**

---

## 1. The question

Does a garment trend appear in secondhand resale demand before it appears in
mainstream retail, and if so, by how many months?

The design answers that by building two independent monthly time series of the
*same* garment attributes, measured by the *same* computer-vision model, on two
venues:

| | Independent variable | Dependent variable |
|---|---|---|
| Venue | Depop sold listings | Mainstream retailers' mens/womens shop walls |
| What it measures | Resale demand (an item sold) | Retail assortment and placement (what the wall showed) |
| Timestamp | Sold date, recovered per item | Wayback capture date, exact |
| Split | Gender (Depop category taxonomy) | Gender (the wall itself is gendered) |

Everything is compared as a **monthly share**: of all classified items in a
venue, gender and month, what fraction reads as (say) *baggy*, *low rise*,
*corduroy*, *y2k*. Shares are the only currency in the analysis, so the two
venues never need a common price, size or product identity.

The gender split is first-class because a trend can run in menswear and be flat
in womenswear; a pooled series hides it.

---

## 2. Independent variable: Depop sold items

### 2.1 Harvest

Depop has no way to browse sold items and strips dates from every live surface.
The harvest (`dataset/depop_harvest.py`) works around both:

1. **Seed sellers.** 197 numeric `seller_id`s extracted once from archived Depop
   product pages (`depop/seller_match/extract_sellers.py`). The numeric id is
   stable and sufficient: Depop's shop endpoints accept it directly, so seller
   renames never break recovery.
2. **Session.** One headless Playwright + `playwright_stealth` Chromium lands on
   `depop.com` to acquire cookies. Plain `requests` is TLS-fingerprint blocked
   (403). All `transcend-cdn.com` requests are aborted, because the consent
   script wraps `window.fetch` and intermittently kills API calls.
3. **Pagination.** For each seller, an in-page `fetch()` walks
   `webapi.depop.com/api/v2/shop/{seller_id}/filteredProducts/sold/?limit=100&offset_id={cursor}`
   backward through the entire sold history, up to 400 pages per seller.

Ops discipline: single worker, 2.5s +/- 1.0s jitter, first five sellers at
double delay as a probe phase, escalating cooloff (60s, 5m, 15m) on any 403/429
with a hard halt after three consecutive blocks, 20,000 request/day cap,
per-seller checkpointing, `STOP`-file kill switch. Both full multi-day harvests
completed with zero blocks.

**Result: 174,249 sold-item rows across 152 live seller catalogs** (of 197
seeds; the remainder deleted or empty).

### 2.2 Sold-date recovery

The sold date is recovered from the pagination cursor, which decodes as
`base64(productId | ISO-8601 timestamp | index)` where the timestamp is the
**sold/exit event** of the item. The sold list is sorted strictly descending by
that timestamp, so walking the cursor backward through a seller's history dates
every item in it. This is the IV timestamp, and it is the only date the pipeline
materializes.

### 2.3 Gender and taxonomy

`dataset/join_depop_gender.py` fetches Depop's numeric category tree once
(`webapi /api/v1/categories/`, through the same stealth session) and joins it
onto every row by `category_id`. The tree is gendered at the top level
(Menswear, Womenswear, Kids), which yields:

- `gender`: men / women / kids / null
- `category_path`: e.g. `Womenswear > Tops > Blouses`
- `garment_type_listed` and `garment_zone_listed`: the seller-declared garment
  type in the CV vocabulary, plus the body zone (lower / upper / dress /
  nonbody). The vision layer treats the declared type as authoritative over
  title mining, and uses the zone to veto candidates from the wrong body zone.

### 2.4 What the IV contains

| | |
|---|---|
| Rows in the CV manifest | **174,160** |
| Seller catalogs | 152 |
| Sold-date span | 2015-06 to 2026-07 |
| Gender | 89,471 men, 71,828 women, 1,209 kids, 11,652 unlabeled |
| Fields per item | product_id, seller_id, title, full seller description, listed price, brand_id, category_id, sizes, status (`PURCHASED` 57% / `MARKED_AS_SOLD` 43%), up to 8 image URLs |

Rows by sold year:

| 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 (part) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 11 | 845 | 4,294 | 9,055 | 13,839 | 22,603 | 19,705 | 21,635 | 23,367 | 21,357 | 24,295 | 13,154 |

Price is the **listed** price (private offers are invisible), so it is carried
as a bonus field and is not used in the analysis.

---

## 3. Dependent variable: retail gender walls

### 3.1 What is measured

For each retailer, the **mens and womens general shop pages sorted by
"featured"**, as captured by the Wayback Machine. That page reflects what the
retailer was carrying and choosing to place forward, per gender, at a known
date. The gender label comes free because the wall itself is gendered.

### 3.2 Source and era discovery

Candidate URLs were profiled with a Wayback CDX density probe
(`gender_probe2.py`), then sampled per era (`fetch_gender_samples.py`) to check
that product data actually exists in the archived HTML.

The resulting map is 30 source labels across 10 retailers, of which 28 labels
across 9 retailers yield product rows (Aeropostale's two labels were fetched
but parsed to nothing). Several retailers stitch two URL generations to cover
the whole span (Hollister
`/guys|girls` to 2022-10 then `/mens|womens`; Zumiez `.html` era then modern;
American Eagle Endeca era then Ember, with tops and bottoms category pages
filling the months where the general wall server-renders nothing).

### 3.3 Harvest

`harvest_gender_walls.py` runs three checkpointed stages: full daily-collapsed
CDX listing per source, a plan of up to **2 captures per source-month**
(preferring 200s, spread across the month), then fetch of the raw
un-rewritten snapshot (`web/{ts}id_/{url}`) and parse. Politeness: single
request stream, 4s delay,
120s cooldown after a connection refusal (Wayback soft-ban), per-source
consecutive-failure breaker.

Per-retailer parsers (`gender_parsers.py`) reuse the hardened card machinery
from the v1 wall parsers and add the era handling each site needs, for example:

- **Abercrombie / Hollister**: PDP links plus, for 2023+, Apollo
  `Product:<id>` records giving the primary face-out image key, from which the
  `img.abercrombie.com` URL is constructed.
- **American Eagle**: tiles carry a placeholder SVG, so the image URL is
  constructed as `s7d2.scene7.com/is/image/aeo/<pid>_of`, which still serves
  retired products live.
- **Nike**: 2026-era pages are chunked RSC payloads; all `products` arrays are
  merged, not just the first.
- **Zumiez**: `data-index` is an explicit rank.
- **adidas, H&M, Zara, Free People**: DOM cards plus embedded JSON where present.

### 3.4 Images

Wall product images are fetched from the **live retailer CDNs**
(`fetch_gender_images.py`, multi-threaded), which keeps web.archive.org as a
single stream for the harvester. Misses are retried through a Wayback `im_`
fallback pass (`wayback_image_fallback_mt.py`, four workers behind a global
ban gate).

### 3.5 What the DV contains

| | |
|---|---|
| Retailers | **9**: Abercrombie, American Eagle, Nike, Hollister, H&M, adidas, Zumiez, Zara, Free People |
| Source labels (URL generations) | 30 defined, 28 productive |
| Archived captures parsed | **2,632** |
| Product observations | **135,090** (63,565 mens / 71,525 womens) |
| Observations with an image URL | 122,948 |
| Unique wall images | 47,116 |
| Membership slots (retailer x gender x month x image) | 87,635 |

Two known composition notes are carried in the series metadata: Zara's archived
womens page is *new-in*, not featured, and Free People's wall tiles are
skeletons in most eras, so both contribute thin coverage.

---

## 4. Attribute measurement

### 4.1 Model and pass

One pass per unique image (`sem_gender_loop.py` for walls,
`sem_pre2020_pass.py` and the earlier full pass for Depop), running
**`Marqo/marqo-fashionSigLIP`** through `open_clip` on MPS at roughly 30
images/second.

Per image the pipeline stores:

1. The full L2-normalized image embedding, so any re-scoring is a pure function
   of stored data and never needs the model again.
2. Per attribute category, cosine similarity against each term's text embedding,
   softmaxed **within** the category: top-1 term, its probability, and the
   **full probability vector**.

Because the whole vector is stored, the target term, the threshold and the
aggregation are all re-tunable with zero re-inference.

### 4.2 Vocabulary and gating

Vocabulary v3 defines 16 categories. Each category declares `applies_to`, so
only the categories valid for the resolved garment type are scored. The analysis
uses **8 categories, 61 terms**:

| Category | Gate | Terms |
|---|---|---|
| pattern | all clothing | a solid color, stripes, plaid, a floral print, polka dots, a graphic print, camouflage, an animal print, colorblocking, tie-dye, paisley |
| fabric | all clothing | denim, cotton, knit fabric, leather, fleece, silk, linen, corduroy, nylon, wool, velvet |
| era_style | all clothing | y2k, 90s, vintage, workwear, minimal, streetwear |
| silhouette | jeans, trousers, shorts, leggings | skinny, slim, straight, bootcut, flared, wide leg, baggy, relaxed, barrel, cargo |
| detail | jeans, trousers, shorts, skirt | cargo pockets, carpenter loops, embroidered, patchwork, plain, pleated |
| rise | jeans, trousers, shorts, skirt | low rise, mid rise, high rise |
| wash_texture | jeans | light wash, medium wash, dark wash, black, raw, acid wash, stone wash, distressed, ripped, clean |
| collar | jacket, coat, shirt | collared shirt, lapel collar, hooded top, collarless top |

The eight are what survive two exclusions. **Color** is dropped conceptually:
many products are offered in several colorways and the photographed one is
arbitrary. Six categories are dropped on a measurement gate
(`analysis/cv_consistency.py`): within-product agreement across multiple images
of the same item, measured as top-1 kappa, below 0.40. Dropped: fit 0.19,
hem_length 0.19, closure 0.24, neckline 0.25, top_length 0.25, sleeve_length
0.38. Kept: collar 0.61, detail 0.60, wash 0.58, pattern 0.58, silhouette 0.57,
fabric 0.50, era_style 0.49, rise 0.42.

For ungated categories (pattern, fabric, era_style) non-clothing top-1s (shoes,
bags, hats, jewelry) are excluded before shares are taken.

### 4.3 Soft shares

A share is the **mean softmax probability** of the term across items, not the
count of top-1 wins. Soft aggregation is what the series serve, because top-1
labels flip under small perturbations and correlated flips distort a share; the
mean probability degrades gracefully. The builder asserts, per category, that
the stored vector order matches the term-bank order before it aggregates.

### 4.4 CV volumes

| | Depop | Retail walls |
|---|---|---|
| Classified products | 136,617 (78% of the sold set) | 39,863 unique wall images |
| Feeding the series (with gender, 2017+) | 125,992 (74,958 mens / 51,034 womens) | 75,832 covered member-months (87% of membership) |

---

## 5. Monthly share series

`analysis/build_gender_walls_series.py` emits one JSON with, per **term x gender**,
three series over **116 months (2017-01 to 2026-08)**:

- **`panel`**: the equal-retailer mean of each retailer's within-wall share.
  Equal weighting, not pooled, so a high-capture retailer cannot dominate the
  panel.
- **`retailers`**: each retailer's own within-wall share, kept for inspection.
- **`dep`**: the Depop sold-item share for the same gender and month.

Coverage floors, applied upstream so the analysis never sees a thin cell:

| Guard | Rule |
|---|---|
| Wall cell (retailer, gender, month) votes | >= 15 covered members for ungated categories, >= 6 for bottoms-gated, >= 5 for jeans/outerwear-gated |
| Panel value exists | >= 3 voting retailers, else null |
| Depop month | >= 30 classified items of that gender, else null |
| Dedupe | unique image within retailer x gender x month |

Cells that fail a floor are **null, not zero**. Resulting coverage:

| Category | Panel months (>= 3 retailers), mens / womens | Depop months, mens / womens |
|---|---|---|
| pattern, fabric, era_style | 77 / 76 (2020-01 onward, plus two isolated mens months in 2018-19) | 115 / 115 |
| silhouette | 75 / 75 | 111 / 100 |
| detail, rise | 75 / 72 | 111 / 104 |
| collar | 55 / 41 | 113 / 112 |
| wash_texture | 30 / 34 | 47 / 7 |

The asymmetry is structural: Depop reaches back to 2017-01, the retail panel
effectively starts 2020. Section 7 explains why that asymmetry forces a matched
comparison window.

---

## 6. Trend-episode detection

`analysis/trend_episodes.py` converts each series into discrete, dated
**episodes**: sustained deviations from that series' own seasonal norm.

1. **Deseasonalize against a fixed early baseline.** `d(t) = share(t) - mean(share in
   the same calendar month over the venue's earliest three covered years)`. The
   baseline windows are Depop 2017-2019 (pre-covid) and retail 2020-2022. Using
   an early reference rather than the full-history mean matters, because a
   series that is one long trend inflates its own full-history mean and
   suppresses its own signal.
2. **Smooth.** 3-month centered mean, requiring 2 of 3 months present. This also
   implements the gap rules: a 1-month coverage hole is filled from its
   neighbors; holes of 2 or more stay missing and split runs.
3. **Threshold on noise, not on level.** An episode is a maximal run of months
   with smoothed `d >= +floor` (or `<= -floor` for declines), where
   `floor = max(0.3pp, REL x median|delta d| / sqrt(2))`. The scale term is the
   series' own month-to-month noise sigma, which is robust to slow trends, so
   `REL` reads as "sustained elevation of at least REL noise sigmas". One
   non-qualifying month is bridged if both neighbors qualify. Runs shorter than
   `K` months are discarded.
4. **Calibrate `K x REL` against three criteria**: episode count on known
   seasonal terms (want few), hit/miss on five hand-known anchor trends
   (womens polka dots up, mens and womens baggy up, womens low rise up, womens
   skinny down), and the surrogate false-positive rate from year-shuffled
   copies of each series.

**Shipped rule: K = 15, REL = 1.5.** It yields **153 episodes** (104 Depop: 50
up, 54 down; 49 retail: 28 up, 21 down) across 234 scannable series-sides, hits
**5/5 anchors**, leaves 19 episodes on seasonal terms, and measures a surrogate
false-positive rate of **0.049 episodes per side** on the episode-free series
subset. 71 of the 153 episodes are right-censored by the 15-month minimum run.

Each episode carries category, term, gender, venue, direction, start, end,
duration, mean and peak elevation, cumulative area, the floor it cleared, and
censoring flags.

---

## 7. Cross-venue pairing and lead-lag

### 7.1 Pairing

`analysis/lead_lag.py` pairs a Depop episode with a retail episode only when
they share **category, term, gender and direction** and their spans overlap or
sit within 12 months of each other, greedy nearest-start. The gap is
`retail start - depop start` in months, so **positive means resale moved
first**.

153 episodes produce **23 pairs**. 81 Depop episodes and 26 retail episodes
never find a partner.

A detection-latency check confirms the gaps are not an artifact of the retail
panel being noisier and therefore certifying later: Spearman correlation between
the gap and (retail floor - depop floor) is **-0.17**, near zero.

### 7.2 Symmetric audit

`analysis/audit_pairs.py` applies the same criteria to every pair, in both
directions, against raw yearly levels rather than the detector's output. It
distinguishes two failure modes, which are handled differently:

- **NOISE** (removed): one side's "episode" is a sub-1pp wiggle on a tiny
  base. Not a real move, so there is no co-movement to keep. 3 pairs.
- **CENSORED** (kept, gap treated as a bound): the co-movement is real, but
  one side's true onset is not observable, so the gap is not a measurement.
  When the *follower* was already partway through its move at the window
  edge, the true gap is smaller than measured (an upper bound; 3 pairs).
  When the *leader's* onset predates the window, or its certification was
  demonstrably delayed relative to raw levels (a floor-flickering slow
  climb, or a second wave that must clear a high first-wave norm before
  certifying, as with mens baggy: elevated 2020-21, back below its 2017-19
  norm by 2022, second wave from late 2024), the true gap is larger than
  measured (a lower bound; 4 pairs). A bound carries no usable sign or
  magnitude, so censored pairs are excluded from the medians and sign tests,
  which is numerically identical to removing them, but they remain in the
  pair table as real, bounded co-movements. The audit checks raw levels for
  a return to baseline before calling an early elevation a continuation: a
  series that was elevated, fell back to its norm, and rose again is a new
  episode, not a censored one.

13 of 23 pairs carry measurable gaps; 7 are timing-censored (3 bounded above,
4 below); 3 are removed as noise. The audit is symmetric by construction: the
censored set contains both thesis-friendly gaps (womens high rise, +27) and
thesis-hostile ones (womens low rise, -19; mens baggy, -5). Taking all 20
real pairs at face value instead (bounds included as point values) gives
median +15.5, 14 resale-first / 6 retail-first (sign p = 0.12): the direction
is unchanged, so the censoring sharpens the estimate rather than creating
it, though the significance of the extended-frame sign count does rest on
using only the measurable gaps. The headline ordering test (Section 8.2)
uses the matched-window frame and is untouched by the audit either way.

### 7.3 Null models

**What the co-occurrence statistic is.** A Depop episode and a retail episode
become candidate partners only when they share category, term, gender and
direction, and their spans overlap or sit within 12 months of each other: that
timing-and-label rule is what creates a pair at all. Each side of a pair has its
own area (Section 6), measured independently on its own venue. A pair's score
is the **smaller of the two areas**, and the statistic is that score **summed
across every matched pair**. Two real pairs show the range: corduroy, mens, up
(Depop area 163.2, retail area 135.7, score 135.7) has both venues independently
registering something substantial; wool, mens, up (Depop area 15.3, retail area
37.7, score 15.3) has one venue registering something marginal.

**Why the minimum, not the count or the sum.** The timing-and-label rule alone
is not selective enough to trust on its own: episodes cluster in real calendar
time on both venues, so two episodes that have nothing to do with each other can
still land inside a 12-month window by coincidence, and counting matched pairs
cannot tell that apart from a genuine correspondence. Taking the minimum of the
two areas adds a second, independent requirement on top of the timing rule: a
pair only scores high when **both** venues, measured separately, register
something substantial on the same attribute at the same time, which is the
shape a shared underlying trend produces. A coincidental match is typically one
real episode on one side grazing a small, floor-grazing episode on the other
(wool's shape); the minimum caps that pair's contribution near zero even though
a plain sum would still count it.

**What the null isolates** (`analysis/pair_null.py`). The baseline for "how much
of this would happen by coincidence" is built by reassigning retail's entire
episode histories, real dates, durations, directions and areas untouched, to
random term keys within gender. Depop stays fixed. The identical
timing-and-label rule and identical min-area scoring then run on the relabeled
data, 1,000 times. Because retail's real episodes and their real timing never
change, only which attribute name they are filed under, this isolates one
question: does matching the correct attribute on both venues produce more, and
more substantial, pairs than matching some attribute would by timing
coincidence alone?

**What it shows.** Chance timing clustering alone, with attribute labels
scrambled, already produces about 16 look-alike pairs on average (null mean
15.6) and a min-area sum around 1,555: that is the honest baseline this design
is up against, not zero. The real, correctly-labeled data produces more matches
than that (23 vs 15.6, p = 0.012) and the matches it produces are also more
substantial on both sides than the coincidental ones (2,482 vs 1,555, p =
0.033). Together, that is the evidence that Depop and retail attribute
histories are not independent: the same attribute tends to move substantially
on both venues at the same time, more than timing coincidence explains on its
own. It does not say which venue moves first (the ordering test below answers
that) or validate any single pair on its own, which is why every survivor is
also re-checked by hand against raw levels in Section 7.2.

**Ordering**: the same permutation cannot test ordering on the extended frame,
because the null itself comes out depop-first (median +19, 76%). That is a pure
window effect: retail's 2020-2022 baseline swallows early retail moves and
pushes retail certified starts later, while Depop starts can date from 2020. The
ordering test is therefore run on the **matched window with both venues from
2020-01**, where the permutation null is centered (median 0.0, 49/49 split) and
the test discriminates.

The same matched-window rule is applied to a second, profile-free dating method
(`analysis/raw_onset.py`): on the 3-month-smoothed **raw** share, the onset is
the first month after the pre-peak minimum that crosses 20% of the in-window
move and sustains for 3 months. No seasonal machinery, identical on both venues.

---

## 8. Results: two claims

The hypothesis separates into two claims with different evidentiary bases,
and every pair contributes to exactly the claims its evidence supports:

- **Claim 1 (co-occurrence)**: the same attributes move on both venues more
  than chance explains. Evidence: the permutation test over the full pairing
  output, plus the 20 audited real pairs, *including* the seven
  timing-censored ones — a censored pair is a real co-movement whose relative
  timing happens to be unmeasurable, which weakens nothing about claim 1.
- **Claim 2 (timing)**: when the venues co-move, resale moves first. Evidence:
  the matched-window ordering test and the 13 pairs with measurable gaps
  *only*. Censored pairs enter claim 2 solely as directional bounds; they
  carry no sign or magnitude and sit outside every median and sign test.

### 8.1 Claim 1: the venues co-move (co-occurrence is established)

| Statistic | Real | Null mean | Null 5th-95th | p |
|---|---|---|---|---|
| Min-area score (primary) | 2,482 | 1,555 | [839, 2,403] | **0.033** |
| Pair count | 23 | 15.6 | [11, 21] | **0.012** |

The two venues move together on the same attributes more often, and more
substantially, than reshuffled episode sets do. Resale and retail trend
histories are not independent. The permutation statistic is computed on the
full pairing output on both the real and the shuffled side, so it needs no
audit: the min-area score is what discounts a noise-grade match (Section
7.3), and censored timing is irrelevant to whether a co-movement exists.

After the audit, the co-movement inventory behind this claim is **20 real
pairs**: 13 with measurable timing (the table in Section 8.3) and 7 whose
timing is censored. The censored seven belong to this claim and stop here;
their bounds are listed in Section 8.3 for completeness but they contribute
nothing to Claim 2.

### 8.2 Claim 2: resale leads retail by roughly 10 months

| Frame | n | Median gap | Depop-first / retail-first | p |
|---|---|---|---|---|
| Matched window, certified starts (headline) | 28 | **+10.5 mo** | 19 / 9 | **0.027** |
| Matched window, profile-free raw onset | 13 | **+9 mo** | 8 / 4 | (no valid null) |
| Extended frame, all pairs | 23 | +15 mo | 16 / 7 | 0.093 |
| Extended frame, measurable after audit | 13 | +22 mo | 11 / 2 | 0.022 |

The headline is the matched-window certified-start frame at **+10.5 months,
p = 0.027**, because it is the only frame whose permutation null is centered on
zero. Two independent dating methods on that window agree at +9 to +10.5 months.

The extended-frame numbers are larger because the Depop series reaches three
years further back, so a Depop onset can be dated in a period where retail
simply has no data. **Venues must always be compared on a matched window.**

Only measurable gaps enter these frames. The seven censored pairs are
excluded by construction: a bound has no sign or size to contribute. The
face-value sensitivity in Section 7.2 shows Claim 2's direction survives
even without that exclusion; the estimates are quoted from the measurable
set.

### 8.3 The pairs behind each claim

Positive = resale first. Direction "down" means the attribute is receding on
both venues. The 13 measurable pairs (Claims 1 and 2):

| Term | Gender | Direction | Depop start | Retail start | Gap |
|---|---|---|---|---|---|
| corduroy | mens | up | 2020-12 | 2023-10 | +34 |
| plaid | womens | down | 2020-08 | 2023-03 | +31 |
| y2k | mens | up | 2022-12 | 2025-06 | +30 |
| a solid color | womens | up | 2021-01 | 2023-01 | +24 |
| 90s | mens | down | 2020-02 | 2021-12 | +22 |
| slim | womens | down | 2021-11 | 2023-09 | +22 |
| bootcut | womens | up | 2022-08 | 2024-06 | +22 |
| cargo | mens | up | 2021-09 | 2023-01 | +16 |
| a solid color | mens | up | 2021-09 | 2022-12 | +15 |
| skinny | mens | down | 2021-03 | 2022-12 | +21 |
| 90s | womens | down | 2021-09 | 2021-12 | +3 |
| linen | mens | up | 2024-09 | 2024-01 | -8 |
| mid rise | mens | down | 2025-04 | 2024-07 | -9 |

11 of the 13 measurable pairs lead from resale. The two retail-first cases are
at -8 and -9 months, while the resale-first side reaches +34: the magnitude is
asymmetric as well as the sign.

The seven timing-censored pairs (Claim 1 only); their gaps are bounds, not
measurements (Section 7.2):

| Term | Gender | Direction | Gap bound | Censored side |
|---|---|---|---|---|
| high rise | womens | down | <= +27 | retail onset predates its certified start |
| straight | mens | up | <= +10 | retail onset inside its own baseline window |
| skinny | womens | down | <= +3 | retail onset predates its certified start |
| y2k | womens | up | >= -3 | depop onset predates the 2017 window |
| slim | mens | down | >= -3 | depop onset predates its certified start |
| baggy | mens | up | >= -5 | depop second-wave certification floor-delayed |
| low rise | womens | up | >= -19 | depop certification floor-delayed by years |

### 8.4 Episode inventory

153 certified episodes. The largest by cumulative area are dominated by Depop
detail and collar movements (mens carpenter loops up from 2019-10, mens plain
detail down from 2019-01, womens collared shirt down from 2021-01), reflecting
that the resale series is both longer and denser. 81 Depop episodes have no
retail counterpart against 26 the other way, which is consistent with resale
carrying more attribute movement than the mainstream wall registers at all.

### 8.5 From a confirmed Depop episode to the retail start

The gaps above are start-to-start, and the Depop start is retrospective: the
detector needs a 15-month qualifying run, plus a month of centered smoothing,
before it certifies an episode, so in real time the start date is not known
until roughly 16 months after it. `analysis/trigger_backtest.py` asks the
actionable version of the question: if a causal rule had fired once a Depop
move was *confirmed*, how much of the lead over the retail start would have
remained, and how often would it have fired on a move retail never followed.

The rule is the detector's own test made causal: trailing 3-month smoothing
(no look-ahead), the noise floor computed from past months only, fire on the
first month where the deviation has cleared the floor for `k` consecutive
months. `k` is swept from 2 to 15; the scan runs on the matched window
(2020-01 on). Each fire is scored against the certified tables: whether it
lands in a Depop episode that paired with a retail episode, in one that did
not, or in nothing certified; and for the paired ones, the months between the
fire and the retail certified start.

**Lead remaining falls about one month per month of confirmation** (it is,
to a close approximation, the start-to-start gap minus `k`):

| Confirmation `k` | All 23 pairs: median lead remaining | 13 audited pairs: median lead remaining | Audited pairs still ahead of retail |
|---|---|---|---|
| 3 | +12 | +19 | 10 / 13 |
| 6 | +9 | +16 | 10 / 13 |
| 9 | +6 | +13 | 10 / 13 |
| 12 | +3 | +9.5 | 9 / 13 |
| 15 (the shipped detector) | 0 | +6.5 | 8 / 13 |

At nine months of sustained elevation the audited pairs were still, on the
median, a year ahead of the wall (corduroy mens 25 months, plaid womens 22,
y2k mens 21, a solid color womens 15, slim womens 14, bootcut womens 13, 90s
mens 13, skinny mens 12; cargo mens 3 and a solid color mens 6 are tight; the
two retail-first survivors are behind under every rule). The shape is the same
in mens and womens taken separately, with womens leads longer.

**Confirmation does not buy precision.** At `k = 9` the rule fires 174
times across the 112 Depop series: 25 fires sit in a Depop episode that
retail followed, 89 in a certified Depop episode that retail never followed,
60 in nothing certified. Longer confirmation removes the noise (at `k = 15`,
93% of fires are real Depop episodes) but the share on a move that reached
retail plateaus at roughly **one in five**, and requiring larger moves does
not raise it. Restricting to fires before mid-2023, so that retail had two
years to respond, gives the same one in five. What separates followed from
unfollowed Depop episodes is weak: silhouette and rise cross over about 44%
of the time, era style 31%, fabric 16%, pattern 12%, detail 9%, collar 0 of
8; followed episodes are somewhat larger (median area 163 vs 109) and longer
(30 vs 24 months), with heavy overlap.

So the two readings sit side by side. Start to start, resale leads by about
ten months on the matched window. Confirmed to start, a nine-month
confirmation still leaves roughly a year for the trends that do cross over,
but Depop on its own does not say *which* moves will cross over: by this
panel's definition, about four in five confirmed Depop moves never show on
the mainstream wall within the observation window. That number is a floor
more than a rate (the 9-retailer wall is thin, and Depop moves after mid-2023
have not had time to be followed), and the backtest is in-sample on the same
23 pairs, but the order of magnitude is the finding.

---

## 9. What this design supports, and what it does not

**Supported.**

- Timing comparisons of the same attribute across the two venues, on a matched
  window.
- Direction and duration of an attribute's movement within a venue.
- Claim 1, co-occurrence, permutation-tested against a null that preserves
  each venue's real episode structure; all real pairs, censored or not,
  support it.
- Claim 2, ordering, on the matched window and the measurable pairs only.
- The confirmed-to-start reading (Section 8.5): how much of a lead remains
  once a Depop move has been sustained for a given number of months, for the
  moves that did reach retail.

**Not supported.**

- Absolute level comparisons across venues. Product mix, photography and
  garment-type composition differ, so only the timing of a shift is comparable,
  never the height of it.
- Per-pair causal claims. The 23 pairs are not independent (both genders of one
  trend, up and down legs of one wave), so the pair-level p-values are read
  alongside term-collapsed summaries (18 keys, median +13, sign p = 0.096).
- Anything before 2020 on the retail side, and anything before 2017 on the
  resale side.
- Predicting *which* Depop moves retail will follow. Roughly one in five
  confirmed Depop moves pairs with a certified retail episode in this panel,
  and neither category, magnitude nor duration separates them well.
- Retail *demand*. The wall is what the retailer carried and placed forward,
  which includes the retailer's own bet. A resale lead over the wall says resale
  moved before the buyers acted, not before the customer bought.

**Standing measurement caveats.**

- The Depop seed set is 152 long-lived seller catalogs, so early years carry
  survivorship: only sellers still alive at harvest time contribute history.
- Retail months are built from at most 2 archived captures, so a month is a
  sample of the wall, not the whole month.
- 71 of 153 episodes are right-censored by the 15-month minimum run, so their
  end dates are bounds.
- The false-positive rate of the shipped detector is 0.049 episodes per series
  side, measured on year-shuffled surrogates of the episode-free series.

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
 featured walls)      gender_parsers.py             member-months                                   audit_pairs.py -> 13 survivors
                      fetch_gender_images.py                                                        pair_null.py   -> co-occurrence p
                                                                                                    raw_onset.py   -> profile-free dating
                                                                                                    trigger_backtest.py -> confirmed-to-start lead
```
