# Data Extraction Methodology — Depop (IV) × Retail Bestsellers (DV)

**Scope of this document.** This is a methods write-up covering *only* how the two
data sides for the lead–lag study are extracted, cleaned, and packaged for the CV
pipeline:

- **IV (independent variable) = Depop sold resale items** — demand signal from the
  secondary market, timestamped by *sold date*.
- **DV-1 = retailer "bestseller"-wall product observations** — demand signal from
  primary retail, timestamped by *archive capture date*. Kept as the
  demand-confirmation panel for the mass segment (Nike/adidas/H&M/Revolve/Amazon…).
- **DV-2 (added 2026-08) = trendy-retailer shelf/flow observations** — *adoption*
  signal from the trend-chasing segment: what each store had available for
  purchase (shelf) and introduced (flow), reconstructed from live Shopify
  catalogs + Wayback-archived product sitemaps (§3B). Added because the wall
  panel's pre-2025 composition is effectively athletic-only (§3B.1); the testable
  chain becomes **resale demand → trendy-retailer adoption → mass-retail demand**.

It intentionally omits the trend analysis, results, and modeling (still in
progress). It documents variable-by-variable what we pull, how we pull it, the
historical-volume strategy, and — critically — the *reliability* of each measure.
The computer-vision extraction is split into two buckets: **§5 semantic/robust**
(intended for the main report) and **§6 geometric** (kept separate; reliability
not yet established — may be dropped from the official report). §7 is a cleanup /
dead-code audit.

> **Not part of this study.** The top-level `poshmark/`, `stockx/`, and `tiktok/`
> directories are earlier, independent data-source explorations. No code in
> `dataset/`, `vision/`, `depop/`, or `dependent variables/` imports them (verified
> by grep — the only "hits" are a tracker-blocking regex and one code comment).
> They are out of scope and are cleanup candidates (§7).

---

## 0. Headline numbers (current materialized dataset)

| | Depop (IV) | Retail (DV) |
|---|---|---|
| Observation rows | **174,249** | **161,826** |
| Unique products | 174,249 (1 sale = 1 product) | **21,614** |
| Distinct months of coverage | 135 (92 with ≥1,000 rows) | 121 |
| Time span | 2015-06 → 2026-07 (dense 2018-08+) | 2016-02 → 2026-07 |
| Distinct sources | 152 seller catalogs | **19 retailers** |
| Rows with ≥1 downloaded image | 131,267 (75.4%) | ~17k (varies by retailer, §3.2) |
| Avg images / item | 4.34 (max 8) | 1 |

Unified CV manifest (`dataset/out/cv_manifest.jsonl`): **195,774 rows**
(174,160 Depop + 21,614 retail); 148,538 (75.9%) have at least one local image.

**DV-2 shelf/flow dataset (added 2026-08, §3B):**

| | Trendy shelf/flow (DV-2) |
|---|---|
| Unique products (CV-attributed) | **244,453** (86,731 live-catalog + 157,722 dead-shelf) |
| Full known universe (incl. unsampled dead) | ~500k (Dolls Kill alone 198k) |
| Stores | 23 Shopify trendy/streetwear/athleisure |
| Flow (`created_at`) span | 2019 → 2026 (survivor-biased before ~2023, §3B.4) |
| Shelf (sitemap) span | **2022-06 → 2026-02, ~monthly**, 672/785 store-months |
| Images | 244k+ local @640px (~89% of materialized set) |
| CV | semantics-only SigLIP rows in `vision_data/rows/catalog_sem/` |

**Important sampling note.** The pipeline is designed to subsample to ≤5,000
observations/month/side, but *no month on either side reached that cap*
(`package_report.txt`: harvested == sampled for every month). So the analysis set
is effectively the **entire harvest**, with zero downsampling. Early months are
thin, not sampled-down.

---

## 1. Unified data model

Both sides emit one JSONL row per **observation** into a shared schema so the two
harvests union cleanly. Shared columns:
`side, source, obs_ts, obs_month, item_key, title, price, currency, image_url,
date_precision`. Each side adds its own columns (retail: `wall, division, rank,
price_compare, flags`; depop: `product_id, seller_id, description, brand_id,
category_id, sizes, status, image_urls[], bracket_low/high, cursor_raw, crawl_date`).
Fields with no meaning on a side are hard-`None` (retail has no `description`;
depop has no `rank`).

Outputs (all under `dataset/out/`):
- `observations_retail.jsonl` / `observations_depop.jsonl` — full harvests.
- `sampled_observations.jsonl` — the ≤5k/month/side analysis set (currently = full).
- `cv_manifest.jsonl` — CV-spec rows with **local** image paths + resolved dates.
- `observations.duckdb` — `observations` + `products` tables for the lead-lag join
  (built with `union_by_name=true` to tolerate the two row shapes).
- `package_report.txt` — per side×month harvested-vs-sampled counts (**the
  trust-this-month gate**).

Shared ops libraries live in `dataset/common.py` (thread-capped fetch, circuit
breakers, disk guard, status/heartbeat files, `STOP`-file kill switch). The whole
system is checkpoint-driven: every unit of work (capture / seller / image) is
recorded so a relaunch resumes and never re-does completed work.

---

## 2. IV — Depop resale extraction

There are **two generations** of Depop code. Only Gen-2 is the production harvest.

- **Gen-1 (bootstrap, now static):** Wayback + Common-Crawl crawlers under
  `depop/*.py` that scraped *archived* Depop product pages to (a) discover sellers
  and (b) build the product-id→date anchor set. Its committed outputs
  (`sellers.json`, `id_date_pairs.json`) are still consumed; its code no longer runs.
- **Gen-2 (production):** `dataset/depop_harvest.py` — a live Playwright+stealth
  session against Depop's private `webapi`, paginating each seed seller's *sold*
  catalog and deriving sold dates from the pagination cursor.

### 2.1 Seller discovery (Gen-1, one-time)

`depop/seller_match/extract_sellers.py` walks ~30k archived HTML pages in
`depop/pages/`, pulling `(username, numeric seller_id)` from three HTML eras
(2020 `__NEXT_DATA__`, 2021–23 Redux state, 2025 escaped-RSC payload), with loose
regex fallbacks. Result: `sellers.json` = **197 seed sellers** (196 usable).

Key finding that makes the whole pull possible (from validation scripts
`match_sellers.py`, `probe_sold.py`, `verify_wayback.py`): the **numeric seller
id is stable and sufficient** — Depop's webapi shop endpoints accept it directly,
so username renames don't break recovery, and no username→id resolution step is
needed at harvest time.

### 2.2 Live sold-catalog harvest (production, `dataset/depop_harvest.py`)

Flow per run:
1. Load the 197 seed `seller_id`s (deduped).
2. Bring up one headless stealth Chromium (`playwright_stealth`), `goto depop.com`
   to acquire cookies, **abort all `**/transcend-cdn.com/**`** requests (the
   `airgap.js` consent script otherwise wraps `window.fetch` and randomly kills
   API calls). Optional `DEPOP_PROXY` routes the whole session so the office IP
   never touches Depop.
3. For each seller, paginate the private endpoint **inside the page** via
   `fetch()` (plain `requests` is TLS-fingerprint-blocked):
   `webapi.depop.com/api/v2/shop/{seller_id}/filteredProducts/sold/?limit=100&offset_id={cursor}`
   — up to 400 pages/seller, walking the full sold history backward in time.
4. Each page returns `products[]` + `meta{last_offset_id, end}`. The
   `last_offset_id` **cursor is the date source** (§2.4). Terminate on
   `meta.end` / empty / no cursor.

Result: **174,249 sold-item rows across 152 live seller catalogs** (of 197 seeds;
the rest deleted or empty).

### 2.3 Variables extracted per Depop item

Every field is pulled straight from the sold-list API object (row construction at
`depop_harvest.py:155-182`):

| Field | Source | Meaning / notes |
|---|---|---|
| `product_id` | `item.id` | numeric listing id (also the id→date curve input) |
| `seller_id` | seed | numeric shop id |
| `product_url` | `…/products/{slug}/` | canonical listing URL |
| `title` | first line of `description`, ≤160 char | short title (Depop has no title field) |
| `description` | `item.description` | full seller-written text (rich: brand, measurements, hashtags) |
| `price` / `currency` | `pricing.*.total_price` | **listed** price (private offers are invisible — see reliability) |
| `brand_id` | `item.brand_id` | joins to `depop_taxonomy.json` brand names |
| `category_id` | `item.category_id` | numeric; mapped to garment type via keyword map (§5.1) |
| `sizes` | `item.sizes` | list; often empty |
| `status` | `item.status` | `PURCHASED` (real checkout, 57%) vs `MARKED_AS_SOLD` (seller-marked, 43%) |
| `has_video` | `item.has_video` | bool |
| `image_urls[]` | `item.pictures` | up to 8 photos, ~640px preferred; avg 4.34/item |
| `obs_ts` / `obs_month` | cursor-derived sold date | the IV timestamp |
| `date_precision` | derived | `exact` / `interpolated` / `page_boundary` (§2.4) |
| `bracket_low/high` | page cursors | sold-date bracket bounds (for month-safety filtering) |
| `cursor_raw` | `meta.last_offset_id` | raw base64 cursor, stored so any decode bug is fixable offline |

### 2.4 Sold-date recovery — the cursor decode (core technique)

Depop exposes **no date field** on any sold item or live product surface. The sold
date is recovered from the pagination cursor, which is
`base64(productId|ISO-8601-timestamp|index)` where the timestamp is the
**sold/exit event** of the *last* item on that page.

- `parse_cursor_ts` handles the real format — ISO-8601 with nanosecond fraction
  (`2024-07-22T17:52:11.807653000Z`) — plus epoch fallbacks. A plausibility gate
  rejects any decoded ts outside `(2008, now+1d)`.
- **Precision is honest per row:**
  - **`exact`** — the last item on each page carries the true cursor timestamp.
  - **`interpolated`** — interior items are linearly interpolated by index-fraction
    between the two surrounding page-boundary timestamps. With `limit=100`, each
    bracket spans ≤100 consecutive sales, so error is small; `bracket_low/high` are
    stored so downstream can require the bracket to sit inside one calendar month.
  - **`page_boundary`** — degenerate fallback.
  - Current split: **172,425 interpolated / 1,824 exact.** (Exact rate rises if a
    future run uses `limit=1`.)

**Cross-validation (Gen-1):** the sold-date hypothesis was checked 4/4 against
Wayback ground truth in both directions — items on-sale at capture sold strictly
*after* capture (one +8-month gap, impossible for a listing date), items already
sold at capture sold within `[posted, capture]`. This is the evidence the cursor
is a sold/exit date, not a listing date.

**A prior data-loss incident, now guarded (see `dataset-harvest-ops` memory):** an
earlier crawl parsed the cursor as epoch-ms, silently failed on every row, and
stamped all 174k rows with crawl time (everything landed in 2026-07). Fixes now in
place: (1) the crawler **HALTS loudly** if ≥5 cursor decodes fail with zero
successes; (2) every row stores `cursor_raw` for offline repair; (3) per-seller
logs print the sold-date span for an instant visual check. **Lesson baked in:
after any harvest, check the output date histogram, never just ops metrics.**

### 2.5 Listing-date estimation — the product-id → date curve

Sold date ≠ listing date. The listing (first-seen) date is estimated because
product ids are a **single global creation-ordered counter** (verified monotonic
2015→2025 via the lower envelope of ~196 archived `(id, date)` anchors).

`dataset/join_depop_dates.py` builds the curve from two anchor sources:
1. **`depop/seller_match/id_date_pairs.json`** — 196 Wayback-derived
   `(product_id, listing_date)` pairs (min per id = lower envelope, since relists
   push `date_updated` upward).
2. A **synthetic lower envelope** from the fresh harvest: bucket ids into 5M-wide
   bands, take min `sold_ts` per band (sold ≥ listed), anchor at the band midpoint.

`est(pid)` binary-searches and linearly interpolates in id-space; it returns
`None` (no estimate) outside the anchor range — **no extrapolation**. Merged onto
the manifest as `first_seen_date` + `first_seen_source ∈ {id_curve, unknown}`.

**Accuracy:** ±~1–3 weeks in the dense 2020+ region; coarser (month/year) pre-2020
and unreliable beyond the anchor range (global id rate ~doubles after 2025). So
lead-lag magnitude that depends on the listing date is a **range, not a point** —
the sold date (cursor) is the precise timestamp; the listing date is approximate.

### 2.6 Historical volume strategy

The 197 seed sellers are long-lived resellers whose *full sold catalogs* go back
years, so a small seller set yields deep history at volume. Coverage by sold-year:

| Year | Rows | | Year | Rows |
|---|---|---|---|---|
| 2015 | 11 | | 2021 | 19,705 |
| 2016 | 845 | | 2022 | 21,635 |
| 2017 | 4,294 | | 2023 | 23,367 |
| 2018 | 9,055 | | 2024 | 21,357 |
| 2019 | 13,839 | | 2025 | 24,295 |
| 2020 | 22,603 | | 2026 (partial) | 13,243 |

**92 of 135 months have ≥1,000 rows** (2018-08 → 2026-07); pre-2017 is a thin tail
(single/double-digit months). If early months need more depth, seller discovery is
additive — expand seeds and re-crawl; checkpoints make it incremental.

### 2.7 Anti-ban / ops (Depop)

- Single worker, `2.5s ± 1.0s` jitter; first 5 sellers run at **2× delay** as a
  gentle probe phase.
- **Block circuit breaker:** any 403/429 → escalating cooloff `[60s, 5m, 15m]`; 3
  consecutive with no success → **HALT** (protects the IP). Strikes reset on any 200.
- Soft-failure guard (non-200/non-dict): retry same page; >8 → halt. Never
  truncates a seller on a transient failure.
- Daily request cap 20,000. `STOP`-file kill switch. Per-seller checkpoint
  (`depop_done.txt`) + heartbeat status file.
- **Result: both full multi-day harvests completed with zero blocks/halts** — the
  protections never had to trip.

### 2.8 Reliability summary (Depop)

| Measure | Reliability |
|---|---|
| Sold date | **High** for `exact` rows; **good** for `interpolated` (≤100-sale bracket), month-safe when bracket ⊂ one month. Cross-validated 4/4 vs Wayback. |
| Listing date | **Approximate** (±1–3 wk 2020+, coarser earlier); range not point. |
| Price | **Listed price only** — accepted offers are invisible, so realized price may be lower. Treat as a bonus field. |
| Title/description | High — verbatim seller text; description is rich (brand, flat measurements, hashtags). |
| Brand/category id | High (from API), but numeric category needs the keyword→type map (§5.1). |
| `status` | Exact from API; distinguishes true checkout vs manual mark. |
| Images | 4.34/item avg, 75% of items have ≥1 local image downloaded. |

---

## 3. DV — Retail bestseller extraction

### 3.1 Panel selection (a 4-stage evidence funnel)

Retailers were chosen by a reproducible probe funnel, each stage a checkpointed
script writing a CSV the next stage reads (all in
`dependent variables/retail_bestsellers/`):

1. **`panel_probe.py`** — Wayback **CDX density probe** per candidate bestseller
   URL (`collapse=timestamp:8, filter=statuscode:200`), yielding distinct-day
   capture count, span, and `per_month` density. This sets each source's **temporal
   resolution ceiling** (~15+/mo → weekly, 2–8/mo → monthly, <1/mo → quarterly) and
   its tier. Reproduced twice (56/59 rows identical — zeros are real, not throttling).
2. **`nav_discover.py`** — finds each retailer's *real* bestseller URL from its own
   homepage nav, `collections.json` (Shopify), sitemaps, or archived homepage nav
   (for bot-walled sites). 403 = "exists but walled" (kept); 404/redirect = dead.
3. **`wave2_check.py`** — the decisive **extractability** check: fetches 3 archived
   captures per source, classifies markup as `server_rendered` / `shell` (JS-only,
   backfill-useless) / `sparse`, and **writes the `captures/{label}.txt` timestamp
   lists the harvester walks** + saves sample HTML to `capture_samples/` for parser
   development. **Core lesson: capture count does *not* predict extractability** —
   several high-capture sources (Alo, Cider, Carhartt, Culture Kings) are JS shells
   with no product data in archived HTML.
4. **`pilot_extract.py`** — one-time end-to-end proof (813 products + 383 verified
   CV-quality images); its logic was later hardened into the production
   `parsers.py` + `retail_harvest.py`.

The full aspirational panel (`PANEL.md`) lists ~40 sources across tiers/subgenres.
**The materialized dataset currently contains 19 retailers** (below) — the ones
that harvested cleanly. The panel doc is the roadmap; the table in §3.2 is reality.

### 3.2 Retailers in the current dataset

Rows / unique products / months / span computed from `observations_retail.jsonl`;
image coverage from `cv_manifest.jsonl`; subgenre·gender·tier from `PANEL.md`;
parser from `parsers.py`.

| Source | Rows | Uniq prod | Months | Span | Subgenre · Gender | Tier | Parser | Img cov. |
|---|---|---|---|---|---|---|---|---|
| nike | 57,981 | 4,447 | 78 | 2019-07→2026-07 | athletic · M+W | 1 | `parse_nike` (3 JSON eras) | 81% |
| adidas | 50,437 | 5,348 | 103 | 2016-02→2026-05 | athletic · M+W | 1 | `parse_adidas` (DATA_STORE) | 65% |
| hm | 15,975 | 860 | 19 | 2020-09→2024-06 | fast fashion · M+W | 1 | `parse_hm` (DOM) | **7%** ⚠ |
| edikted | 14,204 | 1,113 | 15 | 2023-11→2026-04 | trendy/Y2K · W | 1 | `parse_shopify` | 98% |
| revolve | 5,573 | 3,426 | 50 | 2016-03→2026-05 | trendy/going-out · W | 1 | `parse_generic` | 100% |
| gymshark | 3,962 | 1,015 | 32 | 2019-11→2026-06 | athleisure · M+W | 2 | `parse_gymshark` (prefetch JSON) | 92% |
| amazon | 2,855 | 916 | 35 | 2017-01→2025-06 | mass · all | 2 | `parse_generic` | 95% |
| levis | 2,034 | 540 | 31 | 2019-01→2026-07 | denim · M+W | 2 | `parse_generic` | 98% |
| freepeople | 1,108 | 225 | 8 | 2025-08→2026-07 | boho/indie · W | 3 | `parse_urbn` (JSON-LD) | 63% |
| hollister | 1,105 | 487 | 7 | 2025-08→2026-07 | streetwear/surf · M+W | 3 | `parse_hollister` | 71% |
| reformation | 1,086 | 595 | 31 | 2022-01→2026-05 | contemporary · W | 2 | `parse_reformation` | 100% |
| tnf | 1,023 | 264 | 10 | 2025-03→2026-06 | outdoor · M+W | 3 | `parse_tnf` (Nuxt) | 40% |
| princesspolly | 904 | 560 | 11 | 2024-04→2026-02 | trendy/Y2K · W | 2 | `parse_shopify` | 88% |
| puma | 803 | 450 | 14 | 2019-08→2021-08 | athletic · M+W | 2 | `parse_generic` | 72% |
| forever21 | 774 | 367 | 5 | 2025-10→2026-04 | fast fashion/plus · W | 3 | `parse_shopify` | 100% |
| madewell | 635 | 328 | 14 | 2019-09→2024-05 | denim/casual · M+W | 2 | `parse_madewell` | 99% |
| ae | 570 | 336 | 10 | 2025-10→2026-07 | preppy/teen · M+W | 3 | `parse_ae` (scene7) | 100% |
| lululemon | 528 | 116 | 7 | 2025-07→2026-03 | athleisure · M+W | 3 | `parse_generic` | 100% |
| urbanoutfitters | 269 | 221 | 3 | 2025-10→2026-07 | boho/indie · M+W | 3 | `parse_urbn` (JSON-LD) | 55% |
| **TOTAL** | **161,826** | **21,614** | | 2016-02→2026-07 | | | | |

**Coverage skew to state plainly:** athletic (Nike+adidas) is **67% of all rows**.
Pre-2022, non-athletic backfill is thin (Revolve, H&M men, Levi's/Madewell). Most
trendy/Y2K and contemporary sources begin 2022–2025. Any pre-2022 DV skews athletic.

### 3.3 Harvest — walking the archive (`dataset/retail_harvest.py`)

For each non-dead source, read its `captures/{label}.txt` timestamp list and, per
capture, fetch the **raw un-rewritten** Wayback snapshot
(`web.archive.org/web/{ts}id_/{url}`), parse it into product rows, checkpoint
`label|ts` to `retail_done.txt`. Jobs are **sorted by timestamp across all sources**
so one blocked host can't stall the run and early years complete first. Images are
*not* fetched here (deferred to §3.6). One row per product × capture; `rank` = grid
order (or explicit attribute for URBN); `date_precision` always `exact` (capture
time is exact). Result: **161,826 rows**.

### 3.4 Per-retailer parsers (`parsers.py`)

A `REGISTRY` maps each wall label to a parse function; unregistered labels fall to
`parse_generic`. The shared engine (`dom_cards`) walks product-link anchors,
scans a byte window around each for image/title/price/flags, assigns rank by DOM
order, then **merges an embedded-JSON pass** joined on the URL slug ("JSON supplies
clean titles/prices; DOM supplies rank order and images"). Per-retailer strategies:

- **Shopify analytics meta JSON** (`parse_shopify`): Edikted, Princess Polly, Petal
  & Pup, F21, Meshki, etc. — reads `ShopifyAnalytics` `products[].variants[]`
  (name + cents price) merged by slug.
- **`parse_dollskill`** — two eras: 2023–25 standard Shopify (clean title+price);
  2026+ client-hydration stub → rank+title-from-handle only, no price/image.
- **`parse_gymshark`** — prefetch `"hits":[…]` JSON (min/max price + **inventory
  counts**).
- **`parse_nike`** — **three JSON schemas by era** (2024+ `groupKey`, 2019–23
  Redux/`__NEXT_DATA__`), with scene7 image-URL **constructed from the style-color
  code** when none is present.
- **`parse_adidas`** — escaped `window.DATA_STORE` JSON with a neighbor-drift-safe
  regex (fixes ~25% wrong-image attribution); JSON image overrides DOM.
- **`parse_urbn`** (Free People, UO) — JSON-LD `ItemList` with **explicit `position`
  = true rank**.
- **`parse_ae`** — scene7 image URL **constructed from the product code** (AE ships
  no imagery in HTML; verified to resolve in Wayback).
- **`parse_hm` / `parse_hollister` / `parse_tnf` / `parse_madewell` /
  `parse_reformation`** — DOM parsers with era-specific patterns / widened windows.
- **`parse_generic`** — Revolve, Amazon, Levi's, Puma, Lululemon (plain DOM cards).

### 3.5 Variables extracted per retail row

Emitted fields: `rank, product_url, title, price, price_compare, image_url, flags,
extra` normalized into the shared schema. Notes:
- **rank** — grid/DOM order for most; explicit `position` attribute only for URBN.
  Rank is a demand signal (rank 3 ≫ rank 90) and is preserved for all Tier 1.
- **price / price_compare** — was/now pairs where present. **Price completeness
  varies by era**: client-side-priced eras (adidas ~2021, Puma 2020–21, Lululemon
  all eras, Dolls Kill 2026+, PP/TNF partial) leave price blank. Price is a bonus
  field; the DV runs on attribute shares.
- **flags** — badge text (bestseller / trending / % off).
- **description** — always `None` (retail walls carry none).
- **brand** — implicit in the source (single-brand walls); no separate column.

### 3.6 Image fetching (three tiers)

Retail images are fetched *after* harvest, keyed on disk by `item_key` hash, using
the **newest** capture's image URL per product:
1. **Wayback `im_`** — `web.archive.org/web/{ts}im_/{url}` (shared host; 6 gentle
   workers).
2. **Direct live CDN** — the original asset URL (recovers recent products Wayback
   connection-fails on).
3. **Live-PDP `og:image`** (`recover_images_live.py`) — for products that failed 1+2
   but are still sold: Playwright navigates the live PDP, extracts
   og:image/twitter:image/JSON-LD image, patches the manifest by `product_id`.

Coverage is per-retailer (§3.2 table). Recoverable: Shopify/URBN/scene7 retailers.
**Hard-walled even with headless stealth** (Akamai-class + discontinued products):
adidas, nike, tnf, lululemon — recent products come via tier-2, old-capture misses
are unrecoverable (the product is gone). **H&M is the notable gap at 7%** — worth
investigating before relying on H&M images.

### 3.7 Anti-ban / ops (retail)

`common.py` provides: hard **thread-capped fetch** (bounds DNS/redirect hangs that
per-read timeouts miss), and a **two-class failure model** — (1) BLOCK (403/429) on
the shared connect host (Wayback) → escalating cooloff, halt after strikes = IP
protection; (2) DEAD upstream CDN (timeout on a specific host) → skip after 12
fails, never halt (this distinction was added after one dead adidas CDN halted a
195k-product run). Plus an early-health gate (halt a phase if success rate is
catastrophic after 400 tries = outage) and a 15 GB disk floor.

### 3.8 Reliability summary (retail)

| Measure | Reliability |
|---|---|
| Capture (obs) date | **Exact** (Wayback timestamp). |
| Product identity (`item_key`) | High (URL-slug derived, stable across captures). |
| Rank | High where explicit (URBN); **grid-order proxy** elsewhere — trustworthy as ordinal demand but depends on wall layout. |
| Title | ~100% after markup scrub. |
| Price | 76–100% on legacy retailers; **near-0% on client-side-priced eras** (bonus field). |
| Image | 84% URL-extract → per-retailer local save 7%–100% (§3.2). |
| Server-rendered vs shell | Decisive: shells (Alo/Cider/Carhartt/CultureKings) excluded — no backfill. |
| Temporal resolution | Capped by capture density: weekly (Nike/adidas 2019–24) down to quarterly (long-tail Shopify). |

---

## 3B. DV-2 — Trendy-segment shelf & flow extraction (added 2026-08)

### 3B.1 Why the pivot

The wall panel (§3) measures demand, but its pre-2025 composition makes it a
poor instrument for the *trendy* segment the study cares about most:

- Pre-2025, Nike+adidas are **77.8%** of wall rows (89.6% with H&M); all
  athletic ≈ 80%. Lululemon/TNF contribute zero pre-2025.
- The equal-retailer vote (analysis layer) had a **median of 4 voters/month**
  in 2021–2024, minimum 2 — four months are literally Nike+adidas only — and
  the trendy segment had 0–1 voters until late 2025.
- Cause, not fixable within the wall method: Wayback rarely captured trendy
  stores' *shop pages* before ~2025. Capture density is per-URL.

The reframe: for the trendy segment, measure **what was available for purchase
/ introduced** (adoption, full population, no curation) instead of bestseller
rank. This mirrors the Depop side (dated events over the full population) and
splits the causal chain into two testable lags:
**resale demand (IV) → trendy adoption (DV-2) → mass-retail demand (DV-1).**
A DV-2 lead means retail *follows* the trend (buyers' bets), not that the bet
sold — state this asymmetry wherever DV-2 results are reported. Shelf-life
(exit speed) is itself a demand trace, as are sold-out flags in live data.

### 3B.2 Flow — live Shopify catalogs (`dataset/shopify_catalog_harvest.py`)

Every Shopify storefront exposes `/{store}/products.json?limit=250&page=N` —
the full live catalog with `created_at` (= **assortment-entry date**), title,
`body_html`, price, tags, `product_type`, variant sizes/availability, and up
to ~8 CDN image URLs. One polite walk (~40–90 requests/store) reconstructs a
multi-year introduction history retroactively. **87,830 products / 18 stores**
on the first pass. Rows: `out/observations_shopify_catalog.jsonl`,
`side=retail_catalog`, `obs_ts=created_at`, `date_precision=exact`.

Hard-won caveats:
- **Use `created_at`, never `published_at`** (republish-bumped).
- **Bulk-import cliffs**: platform migrations stamp `created_at` = migration
  date. Detected by single-month spikes: Forever 21 2025-07 (**80% of its
  catalog**), Selfie Leslie 2022-01, Show Me Your Mumu 2019-06. `created_at`
  is invalid at/before each store's cliff.
- Blocked live: Hello Molly + Gymshark (TLS-level 403 even to curl);
  Culture Kings/Kith/Stussy/Golf Wang 429 after ~50k same-day requests
  (Shopify edge; retry slower). All recovered via §3B.3 anyway.

### 3B.3 Shelf — Wayback-archived product sitemaps
(`dataset/sitemap_shelf_harvest.py`)

The decisive discovery: Wayback has swept `/{store}/sitemap_products_*.xml`
on a **~monthly rhythm since ~2022-06** — even for stores whose shop pages
were never archived and whose live APIs block us (sitemaps are crawl seeds).
Each capture enumerates **every product live that day** (handle + title +
image URL + lastmod): a point-in-time shelf with **no survivorship bias**,
because the capture was taken while the products were alive.

Method: CDX list per store → fetch each **unique digest** once (identical
captures dedup; ~5k unique files) → `out/shelf_captures.jsonl` (capture
index) + `out/shelf_products.jsonl` (per-digest product lists; join on
digest). Priority order fetches the first capture of each store-month first,
so the monthly analysis series lands before intra-month redundancy.
Coverage: **672/785 store-months**; the 113 gaps are small stores (ASRV,
Golf Wang, Gymshark…) — top up anytime with `SHELF_PRIORITY_ONLY=1` at low
concurrency (Wayback resets connections under sustained bulk load).

Shelf yields per product: entry ≈ first capture containing the handle, exit ≈
last, **shelf-life** = the bracket (short life = short-cycle trend signature).
Boundary: **nothing before 2022-06 by this route** — earlier history is
survivor-only flow (§3B.2) and must carry that caveat.

### 3B.4 Survivorship — measured, large, and trend-correlated

Live catalogs retain only ~30–55% of each cohort per year going back (June-
2022 Edikted shelf: 1,104 products, **118 survive today**). Measured on the
2022-07→2023-06 entry cohort, dead vs surviving products differ exactly in
the trend variables (CV top-1 shares):

| attribute | dead | survivors |
|---|---|---|
| skinny | **33.6%** | 16.5% |
| wide leg | 3.5% | **17.0%** |
| baggy | 10.8% | **19.5%** |
| solid color | 44.4% | **62.4%** |
| graphic print | **17.8%** | 4.5% |

Survivors are re-selected by *today's* taste — a live-catalog-only history
back-projects current preferences and suppresses exactly the short-cycle
trend signal under study. **Rule: all historical shares come from the shelf
series (dead products included); the survivor-only flow is usable alone only
for recent cohorts (~2023+) or with this bias explicitly modeled.**

### 3B.5 Images + CV

- One primary image/product @640px (CDN-resized) from **live
  `cdn.shopify.com`** — ~95% of *dead* products' images still resolve
  (retailers delete pages, not assets). 244,422 pulled, 15 GB.
- Exception: some stores purge (Hello Molly: 11k of its dead pool 404s).
  Wayback `im_` fallback recovered only **31 of 29,106** misses — purged
  images are gone; those products contribute via title/dates only.
- CV: **semantics-only** pass (`dataset/sem_catalog_loop.py`) — SigLIP on
  MPS at ~30 rows/s, no pose/geometry (per 2026-08-07 decision; the shelf
  analysis needs attribute shares, and §6 geometry stays quarantined).
  **244,453 products attributed, 0 errors** → parquet shards in
  `vision_data/rows/catalog_sem/`, each row tagged `shelf_status=live|dead`.
- Late-discovered dead products (~200k+, mostly Dolls Kill/Culture
  Kings/Kith) are image-sampled, not exhaustive: random **cap 1,000 per
  (store, entry-month), seed 20260810** (`dataset/pull_topup_images.py`) —
  consistent with the pipeline's ≤5k/month sampling design.

### 3B.6 Reliability & analysis constraints (DV-2)

| Measure | Reliability |
|---|---|
| Entry date (survivors) | Exact (`created_at`), except at bulk-import cliffs |
| Entry/exit (dead) | Bracketed by ~monthly capture cadence |
| Shelf composition 2022-06+ | High — dead included, no survivorship bias |
| Flow pre-2022-06 | Survivor-biased (§3B.4) — use with the measured caveat |
| Titles | ~100% (sitemap `image:title` / catalog title) |
| Images | ~89% of materialized set; Hello Molly the known gap |
| Price/description | Survivors only (catalog); dead products lack both |

Do NOT pool DV-2 with DV-1 (different retailer sets; supply vs demand). Keep
per-store validity windows (bulk cliffs). Non-apparel (Dolls Kill accessories,
Culture Kings caps…) must be filtered by CV garment-type before shares.

---

## 4. Packaging into the CV manifest (`dataset/sample_and_package.py`)

Joins both observation files into `cv_manifest.jsonl` (CV-spec §0 rows:
`product_id, source, image_paths[]` (local), `title, description, price, currency,
first_seen_date, snapshot_date, category_hint`), samples ≤5k/month/side (currently
a no-op — nothing hit the cap), downloads images for the sample only, and builds
`observations.duckdb`. Depop `first_seen_date` comes from the id-curve
(§2.5); retail from the first Wayback capture of the product. `category_hint` is the
Depop taxonomy category or the retail `wall|division`.

---

## 5. Computer-vision extraction — SEMANTIC / robust (Bucket A)

This is the CV that is reliable enough to feature in the main report: zero-shot
attribute reads from a fashion vision-language model, no geometry required. Runs as
`.venv-vision/bin/python -m vision.cli …`; input is `cv_manifest.jsonl`; model is
**`Marqo/marqo-fashionSigLIP`** via `open_clip`.

### 5.1 Image routing (`routing.py`)

Every image is classified **pose-first, SigLIP-fallback** into
`on_model` (all 6 lower-body keypoints visible) / `flat_lay` / `hanger` /
`detail_crop` / `other`. Pose backend is **rtmpose** (top-down YOLOX + RTMPose
COCO-17, CPU) — chosen over MediaPipe because retailer pants shots are frequently
headless/waist-down and BlazePose is head-anchored (switching backend lifted
geometry-eligible images ~+46% on a retail sample). Modes other than
on_model/flat_lay get semantics only.

Depop `category_id` is numeric and not in the taxonomy JSON, so garment type is
resolved by a **keyword map** (title > description > category_hint > SigLIP top-1):
e.g. 35=jeans, 37/3=trousers, 41/101=shorts, 100=skirt, 11=dress, 46=hoodie,
5/13=jacket, 43/2/87/88=t-shirt.

### 5.2 Semantic attributes (`semantics.py` + `configs/term_banks_v1.json`)

Per selected image the pipeline stores (a) the **full L2-normalized image
embedding** and (b) a zero-shot **softmax over a closed vocab** (vocab_version v3,
16 categories): `garment_type` (18 terms), `pattern`, `color`, `fabric`,
`era_style`, plus type-gated banks — `silhouette / rise / detail` (bottoms),
`neckline / sleeve_length / fit / top_length` (tops), `wash_texture` (jeans),
`hem_length` (dress/skirt), `closure / collar` (outerwear). Only categories whose
`applies_to` includes the resolved garment type are scored. For each category the
row stores `top1`, `prob`, and the **full probability vector** — so the target
term / threshold / aggregation are all re-tunable with **zero re-inference**.

The `silhouette` bank (skinny/slim/straight/bootcut/flared/wide leg/baggy/relaxed/
barrel/cargo) is the **semantic baggy signal** used when geometry is invalid or
disabled — i.e. this is the fallback that makes the width trend measurable without
the geometry in §6.

### 5.3 Pattern / polka-dot pipeline (`vision/patterns/`)

A geometry-free sibling track measuring **pattern prevalence** (target = "polka
dot"). Pure FashionSigLIP zero-shot softmax over an **11-term pattern vocab in a
separate file** (`pattern_banks_v1.json`) — deliberately separate so it can't bump
the baggy `vocab_version` or invalidate its caches; it reuses the shared image-
embedding cache (a pure win). Per-image rows store the full pattern vector +
embedding; products aggregate by mean/max; analysis emits `target_share` +
full pattern-mix per (source, period). Validation (`validate.py`) mirrors the baggy
gate: title weak-labels (polka vs a competing named pattern) → per-source
Mann-Whitney AUC + precision/recall, `trustworthy` at n≥10/group and **AUC ≥ 0.70**.
**Blocker: depop images aren't downloaded yet**, so the pattern trend isn't
meaningful until the sampler pulls them.

### 5.4 Output schema & caching

Rows (`schema.py`) are per-image/branch with identity/provenance, listing metadata,
the full semantic block, and (if run) the geometry block. Products aggregate one
row/product. **Stage caching** (`cache.py`) keys each stage on
`(stage, image_hash, stage_fingerprint)` where the fingerprint hashes only the
params that stage reads — so bumping a geometry threshold invalidates geometry
caches but **not** the expensive SigLIP embeddings. `image_hash` = sha256 of file
bytes (also the row join key).

### 5.5 Reliability (Bucket A)

- Zero-shot semantics need **no calibration** and produce a full, re-scoreable
  probability vector per attribute — robust to threshold choices.
- Validated by title weak-labels per source (AUC gate), same framework as patterns.
- Independent of the geometry's fragilities (masking, pose, normalization).
- **This is the recommended backbone** for both the width-silhouette signal
  (semantic fallback) and the pattern-prevalence signal.

---

## 6. Computer-vision GEOMETRIC measurement — SEPARATE / uncertain (Bucket B)

> **Keep this section separable from the official report.** The geometry produces a
> continuous garment-width measurement, but its reliability is **not yet
> established** and several failure modes correlate with the trend variable itself.
> Below is an honest account of what it does and why it's fragile — decide later
> whether to include it.

### 6.1 What it measures

A continuous "how baggy" number per pant, via two branches that both output a
normalized **24-point along-leg width profile** and a scalar `bagginess_score`
(mean normalized width over the lower leg):

- **Flat-lay (`depop_geometry` + `depop_mask`)** — for flat/hanger garment shots.
  Masking cascade: **rembg** primary → **SAM fallback** only when rembg's area is
  implausible (the light-on-light collapse). PCA-straighten → run-length scan to
  find crotch/hem → per-leg **perpendicular** width profile (widths ×cos θ so the
  hem isn't overestimated) → normalize by **garment hip width**.
- **On-model (`retail_geometry` + `retail_parse` + `retail_select`)** — for worn
  shots. rtmpose landmarks → SegFormer-B2 garment parse (logit **channel-union** so
  wide-leg pants aren't misread as skirt) → widths along leg polylines → normalize
  by **body scale** (shoulder→hip distance, or a femur proxy when headless).

### 6.2 Calibration (`cut_calibration.py`)

Calibrated on a dedicated **balanced anchor set** (490 items, ~70 per title
fit-word, deliberately non-representative because the 2026 resale corpus has ~zero
narrow examples). Band edges are set by **isotonic (PAVA) regression** on per-label
medians, which correctly **pools** labels the geometry can't separate rather than
inventing inverted/empty bands.

**Committed result (n=499, `cut_calibration.json`):**
- skinny / slim / straight **are** separable (medians 0.374 / 0.402 / 0.422).
- bootcut / relaxed / wide-leg / baggy medians are **flat (0.431–0.436)** → PAVA
  merged all four into one "wide" band. The scalar cannot separate anything wider
  than "straight."
- Narrow-vs-wide AUC ≈ **0.77** (decent, not excellent).
- A **shape-residual** refinement (de-mean the profile, compare curve shape) recovers
  **bootcut** alone at LOO-AUC **0.783**; relaxed/wide/baggy remain inseparable by
  every method tried.
- **Unsupervised k-means** (`cut_clusters.py`, title-blind) independently confirms
  one dominant narrow/wide axis (k=2 silhouette 0.56) — good for *validation*, but
  its boundary doesn't match the colloquial "baggy," so it's QA-only, not the
  production classifier.

### 6.3 Why it barely runs / is fragile (from the code + partial run)

1. **The scalar barely separates the trend variable.** The whole "wide" family
   (relaxed/wide-leg/baggy) is one indistinguishable bucket — exactly the region the
   study cares about.
2. **Low, non-random yield.** On the partial full run: on_model **~27% geometry-
   valid**, flat-lay **~24%** on real candidates. The top killer is
   `width_discontinuity` (occluders/parse holes), and the monitor's own logic flags
   that rejection **correlates with bagginess** (baggy items are shot worn, legs
   closed) — so survivors are a biased subsample.
3. **Retail geometry is dominated by its weakest normalization.** ~87% of valid
   retail rows use the headless **femur-proxy** scale, whose per-image scatter is
   large (config: IQR/median 0.88) and which must **never be pooled** with
   shoulder-normalized rows.
4. **Failure modes align with the trend.** rembg light-on-light collapse and
   SegFormer pants→skirt confusion both worsen for light/wide/baggy garments; SAM
   fallback and logit-union are mitigations, not fixes.
5. **Flat-lay vs worn mismatch.** Depop (garment-hip normalized) and retail (body
   normalized) measure different physical quantities — comparable only after
   per-(source, branch) standardization, never on absolute levels.
6. **Small n / staleness.** Calibration n=499 (wide-leg n=16); committed calibration
   is at an older `pipeline_version` than the current code and would need rebuilding.

### 6.4 How its reliability is (or could be) tested

- **`validate_retail.py` (§3.6 AUC gate)** — per-source AUC of `bagginess_score` for
  title-labeled wide/baggy vs skinny/slim; "poor separation ⇒ that source must not
  enter the analysis." Runnable, but **hasn't gated anything yet** (full run ~6%
  complete; no depop flat-lay images downloaded).
- **Per-era AUC** is the key design idea (run AUC *per era*, not pooled) so that
  photography-style drift over time doesn't masquerade as a real width trend —
  **aspirational, not yet run.**
- **`monitor.py`** logs every accept/reject stratified by (source, month, silhouette)
  with denominators, so rejection bias is measurable.

**Recommended framing if included:** use geometry only as a **within-source,
relative-over-time** width distribution (median/p75 vs a frozen baseline-era
cutoff), never as a calibrated absolute "is-baggy" classifier — the ordinal width
axis is the one thing the geometry does reliably. Otherwise, the semantic silhouette
signal (§5.2) carries the width story on its own.

---

## 7. Cleanup / dead code / inefficiencies

### 7.1 Out-of-scope top-level directories (safe to archive)
- `poshmark/` (13 MB), `stockx/` (6.4 MB), `tiktok/` (20 MB) — earlier independent
  explorations, not imported by any in-scope code.

### 7.2 Gen-1 Depop archive (bootstrap; only two derived files still needed)
- **`depop/pages/` — 6.2 GB, 30,074 archived HTML files.** Consumed once to produce
  `sellers.json` (197) and `id_date_pairs.json` (196). Production needs **only those
  two JSONs**; the raw pages can be archived off-machine.
- `depop/sizeo.duckdb` (32 MB), `depop/parse_audit.log` (1.9 MB),
  `depop/crawl_progress.log`, `seller_match/sold_jasmine_eye_jewels.json` (5.2 MB) —
  Gen-1 byproducts, unread by production.
- Superseded Gen-1 code (no longer run): `depop/depop_crawl.py`, `depop_fetch.py`,
  `depop_index.py`, `depop_parse_store.py`, `depop_backfill.py`,
  `cc_category_probe.py`, `cc_category_backfill.py`. In `seller_match/`:
  `match_sellers.py`, `probe_sold.py`, and the **near-duplicate pair**
  `verify_wayback.py` / `verify2.py` (keep one). `extract_sellers.py` is the one
  bootstrap script worth keeping (regenerates `sellers.json`).
- **Three separate id→date interpolators** exist (`depop_backfill.calibrate` [numpy,
  unused], `join_depop_dates.est` [production], and the inline sold-date interp).
  Only `join_depop_dates` is live. Likewise **two `Pacer` classes** + the harvester's
  inline breaker — three back-off implementations.

### 7.3 Retail probe scripts (superseded once the panel was frozen)
- `bestseller_probe.py` (+ its CSV/`bestseller_urls.txt`) — first-cut probe,
  superseded by `panel_probe.py`.
- `cc_probe.py` — dead-end Common-Crawl check, nothing consumes it.
- `pilot_extract.py` + the whole **`pilot/` dir (31 MB)** — proof-of-concept, logic
  now generalized into `parsers.py`/`retail_harvest.py`. Its `pick_image`/`IMG_OK`
  helpers are a weaker duplicate of the production ones.
- Dated snapshots `panel_probe_results_20260717.csv` + `..._run_20260717.log`.

### 7.4 Live-code dead branches to tidy
- `retail_harvest.py` `DEAD` set is **inert** — none of its labels are keys in
  `SOURCE_INFO`, so its `continue` never fires (exclusion is by omission). Harmless
  but misleading; also several orphan `captures/*.txt` (alo, carhartt, cider,
  everlane) are never harvested.
- `parse_generic`'s pattern table has **unreachable branches** (adidas, madewell,
  reformation, ae_, uo_) that are shadowed by their dedicated REGISTRY functions.
- `parsers.py`/`common.py` carry a legacy `Pacer.failed()/ok()` API alongside the
  newer two-class methods.

### 7.5 Vision stubs / dead constants
- **SCHP parse backend** raises `NotImplementedError` yet is documented as the "spec
  default" — only SegFormer is implemented.
- `schema.GEOM_NAN_FIELDS` — defined, referenced nowhere (dead constant).
- `analysis.calibrate_score_threshold` / `basis="geometry"` — explicitly labeled
  "DO NOT use" legacy, still wired as a fallback.
- `basis="archetype"` — full implementation the code itself says is QA-only.
- **Diverged duplicated regex**: `FIT_PATTERNS`/`EXCLUDE` in `cut_calibration.py`
  vs `validate_retail.py` have drifted (`validate_retail` has a `flared` pattern the
  other lacks) — a real anchor-labeling-vs-validation inconsistency to reconcile.
- Stale per-version cache dirs under `vision_data/cache/*_geometry/` (harmless,
  never GC'd).

---

## 8. Open items that affect the writeup (not blockers)
- **Depop images for the CV pipeline are not fully downloaded** → patterns and
  flat-lay geometry can't run at scale on the IV side yet.
- **H&M image coverage is 7%** — investigate before relying on H&M imagery.
- The materialized wall panel is **19 retailers**, not the ~40 in `PANEL.md` — the
  report should describe what's *in the data*, using PANEL.md as the roadmap.
- Athletic is 67% of wall rows — state the composition/skew explicitly wherever a
  pooled DV-1 is used. (DV-2 §3B now carries the trendy segment.)
- **DV-2 follow-ups:** build the shelf attribute-share series (analog of
  `analysis/build_attr_series.py` over `catalog_sem` rows joined to shelf
  months); filter non-apparel via CV garment type; 113 small-store sitemap
  store-months still unfetched (gentle `SHELF_PRIORITY_ONLY=1` rerun);
  Hello Molly historical images unrecoverable (titles only); wall-vs-shelf
  product join (slug match) enables "intro → bestseller" velocity for the
  3 overlap stores.
