# Depop Historical Sold-Items Pipeline — Design Doc

**Goal:** Build a large, time-stamped dataset of *sold* Depop items, the
independent variable of the resale-to-retail trend lead study. Depop exposes no
way to browse or filter sold items, and strips dates from all live surfaces, but
the data is recoverable by combining Wayback-archived product pages (as a seed)
with live seller catalogs (as the spine). Every claim below was empirically
verified 2026-07 (see `## Evidence`).

> **Status 2026-08-17.** This is the design doc; the shipped harvest is
> `dataset/depop_harvest.py` and its operating notes are in
> `dataset/RUNBOOK.md` §1. Shipped dataset: **174,249 sold rows across 152 live
> seller catalogs, sold dates 2015-06 to 2026-07** (PROJECT_REPORT.md §2). Of
> the surfaces below only #1 (seed) and #2 (spine) were used; #3 to #6, the
> creation-date curve (§3), the broader sourcing strata (§7b) and every
> candidate DV in §10 were not built. The gen-1 seed material
> (`depop/pages/`, `depop/index/`) was archived on 2026-08-04 and deleted from
> disk on 2026-08-17; `sellers.json` and `id_date_pairs.json` are what survives
> of it, and they are all the harvest needs.

---

## 1. Core principle: everything is keyed on numeric IDs

- **`product_id`** and **`seller_id`** are stable global integers. Usernames are NOT
  stable (sellers rename freely) — treat them as display data only.
- All data endpoints accept the **numeric seller id** and **numeric product id**
  directly. The only username-keyed endpoint (`api/v1/shop/{username}/`) is a
  convenience we don't need.
- Consequence: seller **renames are invisible** to us, and we never depend on a name.

---

## 2. Data surfaces (what each gives)

| # | Surface | Endpoint / source | Yields |
|---|---------|-------------------|--------|
| 1 | Wayback product page | 30k archived pages (`depop/pages/`, deleted 2026-08-17; re-crawlable via CDX) | **seed**: numeric `seller_id`; one `product_id` + its date; point-in-time seller stats (2021–23 era) |
| 2 | Live sold list | `webapi.depop.com/api/v2/shop/{SELLER_ID}/filteredProducts/sold/?lang=en&offset_id=&limit=N` | **spine**: full sold catalog — `product_id` + exact **sold date** (from cursor) + `status` per item |
| 3 | Live active list | `webapi.depop.com/api/v3/shop/{SELLER_ID}/products/?limit=N` | current active listings (same item shape) |
| 4 | Live product detail | `webapi.depop.com/api/v3/product/{PRODUCT_ID}/` | brand, 4-level category, price breakdown, `like_count`, description, image URLs, current seller stats. **No dates.** |
| 5 | Wayback CDX (per slug) | `web.archive.org/cdx/search/cdx?url=depop.com/products/{slug}/` | opportunistic exact **created_at** where a while-live capture exists |
| 6 | Wayback shop-page captures | `web.archive.org/cdx/...url=depop.com/{username}/` | sparse point-in-time seller stats (NOT products). *Coverage too thin to rely on — deprioritized.* |

### The sold-list cursor (surface #2) — the key mechanism
`meta.last_offset_id` is base64 of `productId|timestamp|index`. The **timestamp is the
exact sold date** (purchase or marked-sold event), not the listing date. The list is
sorted strictly descending by it.
- `limit=1` → exact sold date for **every** item (1 request/item).
- `limit=100` → the cursor date only at each page boundary; interior items' sold dates
  are bracketed to ≤100-item windows (cheap; use when exact per-item date isn't needed).

---

## 2b. Taxonomy resolution (one-time, confirmed)

Item records carry numeric `brand_id` / `category_id` only. Resolve to names by fetching
two dictionaries **once** at crawl start and joining locally — no per-item cost:

- **Brands:** `webapi.depop.com/api/v2/search/attributes/brands/byId/` → dict of **18,071**
  entries `{id: {name, slug}}` (verified: `1667 → {"Other","unbranded"}`).
- **Categories:** `webapi.depop.com/api/v3/search/categoryFilters/?lang=en-US` → returns
  `categoryFilters` (tree) + `subcategoryFilterDictionary` (id→category map). The 4-level
  hierarchy (group → category → product_type) resolves from here.

Cache both to disk; refresh occasionally (brands/categories change slowly). This is what
makes the lean sold-list-only crawl fully labeled without the per-item detail call.

---

## 3. The date model (per sold item)

> **STATUS 2026-08-12:** the creation-date estimate was RETIRED — never used
> downstream. The id-curve fill was removed from `dataset/join_depop_dates.py`
> and the `first_seen_date`/`first_seen_source` values stripped from depop
> manifest rows (backup: `out/cv_manifest.jsonl.estdates_20260812`). Only the
> exact **sold date** is materialized. The method below is kept for reference;
> anchors remain in `id_date_pairs.json`.
>
> **STATUS 2026-08-13:** the 2020-01-01 sold-date floor applied on 2026-08-12
> (28,044 rows dropped) was **reverted the next day**; the pre-2020 rows are
> back in `observations_depop.jsonl` and the manifest and are part of the
> shipped dataset. `depop_harvest.py` no longer carries a floor by default
> (`DEPOP_MIN_SOLD_TS` env var reinstates one for experiments).

| Date | Availability | Source |
|------|-------------|--------|
| **Sold date** | **Always**, all eras | sold-list cursor (exact, second precision) |
| **Creation date — exact** | Only if a while-live Wayback capture exists | `created_at` (2024+ captures) or `date_updated` (pre-2024, ≈creation if never relisted) |
| **Creation date — estimated** | Always (fallback) | global `product_id → date` curve |

### product_id → creation-date curve
- Product IDs are a **single global creation-ordered counter** (verified: min-date-per-
  ID-band is cleanly monotonic 2015→2026 across dozens of sellers). An ID maps to an
  **absolute** date, not just relative order.
- Rate is **locally smooth but non-linear** (~130k–260k IDs/day across 2020–24; ~2M/mo
  in 2018; roughly doubles after 2025). So **interpolate between era-local anchors;
  never extrapolate past the anchor range.**
- **Calibrate on clean creation signals only** — relists push `date_updated` late, so
  use the **lower envelope** (min date per ID band) or exact `created_at` anchors.
- **Best anchor source = self-calibration:** harvest `(product_id, sold_date)` across
  all crawled sellers (thousands of points), take the lower envelope per ID band. Since
  many items sell within days of listing, that envelope hugs the true creation curve —
  denser and cleaner than the ~196 Wayback anchors.
- Accuracy (leave-one-out on current sparse anchors): **~2–25 days** in dense 2020+
  regions, degrading where anchors are sparse. Tightens as the self-cal set grows.

---

## 4. Access mechanics (hard-won)

- `depop.com` and `webapi.depop.com` **block plain curl/requests** (TLS fingerprinting →
  403). Use **headless Playwright + `playwright-stealth`**, land on `depop.com` once, then
  make **in-page `fetch()`** calls to the API.
- **Must block `**/transcend-cdn.com/**`** — the consent script (`airgap.js`) wraps
  `window.fetch` and intermittently throws `TypeError: Failed to fetch`.
- **Every fetch must be wrapped in a retry loop.** A transient failure must NEVER be
  treated as end-of-list (this silently truncated early runs).
- **Pacing:** single worker, polite adaptive delay (same discipline as the Wayback
  crawl). archive.org CDX is separately slow — budget for it.

---

## 5. Per-seller crawl flow

```
0. Discover seller_ids via stratified discovery (§7b); tag each with discovery_source.
   Load the taxonomy maps once (§2b).

for each seller_id:
    1. Paginate sold list by SELLER_ID (surface #2)
         → items[]: (product_id, sold_date, status) + core fields (brand_id, category_id,
           pricing, description, sizes, pictures, has_video) that ride in the response
         → if empty/404: seller truly deleted → emit Wayback-snapshot rows only
    2. (optional) Pull active listings by SELLER_ID (surface #3) → not-sold-yet negatives
    3. for each sold item:
         a. join taxonomy maps → brand/category/group/product_type names (§2b, no call)
         b. (optional) product detail by PRODUCT_ID (surface #4) → like_count, address
         c. (optional) CDX lookup on slug (surface #5) → exact created_at if captured
         d. estimate creation date from product_id curve (§3)
         e. emit joined row (§6)
    4. feed all (product_id, sold_date) into the self-calibration anchor set (§3)
```

- **Liveness = sold-list-by-id returns items** (covers alive AND renamed). Only
  both-404 (shop + products) = genuine deletion.
- **Cost:** ~1 sold-list page (batched) + 1 product-detail call per item. Exact per-item
  sold date needs `limit=1` (1 req/item) or accept bracketed dates from `limit=100`.

---

## 6. Output schema (one row per sold item)

**Item-intrinsic (safe features — fixed at listing):**
`product_id, brand_id, brand_name, category_id/name, group/name, product_type/name,
price_amount, currency, is_reduced, shipping_amount, shipping_boundary, description,
variants/sizes, image_urls[], n_pictures, has_video, country_code, address`

**Outcome / labels:**
`sold_date (exact), status (PURCHASED | MARKED_AS_SOLD)`

**Dates (estimated + provenance):**
`est_created_date, created_date_source (wayback_created_at | wayback_date_updated |
id_curve_estimate), created_date_error_days (est.)`

**⚠️ Point-in-time — FLAG, do not blindly train on:**
`like_count` and live seller stats (`seller_items_sold, seller_reviews_total,
seller_reviews_rating, seller_last_seen`) are **current-state**, not as-of-sale →
**leakage risk** for historical models. Keep in a separate namespace
(`current_*`). Where a **2021–23 Wayback capture** of the item exists, also emit
`pit_seller_items_sold / pit_reviews_* / pit_followers` (as-of-capture, leak-free).

**Seller keys:**
`seller_id, current_username`

**Caveats to encode:**
- Price = **listed** price, not necessarily accepted-offer price (Depop private offers
  not visible).
- `est_created_date` targets *original* creation (product_id never changes on relist) —
  arguably more faithful to "first listed" than a relist-bumped `date_updated`.

---

## 7. Coverage expectations

- **Live/renamed sellers (~75%+ of seeds):** full sold catalog + detail. Renames
  auto-recovered via numeric id.
- **Deleted sellers (~15%):** Wayback-snapshot rows only (no catalog, no sold dates;
  product API 404s — no enrichment).
- **Exact creation date:** only the sliver with a while-live Wayback capture (exact for
  2024+, proxy before). Everything else = id-curve estimate. Make it a filterable flag
  so a gold-standard exactly-dated subset can be sliced on demand.
- **Point-in-time seller stats:** only 2021–23 captures (rich); 2020 & 2024+ captures
  are lean. Shop-page time-series deprioritized (coverage too sparse).

---

## 7b. Sourcing strategy (seller discovery)

Discovery method doesn't limit historical depth — any seller's sold list goes back to
their first sale. So the goal is a *seller sample* with the right temporal + behavioral
coverage. Use **stratified discovery** and tag each seller with `discovery_source`:

| Stratum | How | Role / bias |
|---------|-----|-------------|
| **Wayback pages** | parse `depop/pages/*.html` (+ CDX) for `seller_id` | **temporal spread** — sellers active across the whole target window, incl. churned ones live discovery can't see. Also the created_at / date_updated calibration anchors. |
| **Broad search / category** | `api/v2/search/users/?query=` (returns seller `id`+username, ~5/query, sweep brand/style/category terms) + parse RSC search-result pages for card `seller_id`s | the **representative middle** — casual sellers, slower movers |
| **Trending / curated** | parse RSC of `/explore/` + curated `cms` collections for `seller_id`s | **high-signal winners** — proven, high-volume trend-sellers. ⚠️ amplifies success/survivorship bias; skews to resellers/boutiques |
| **Snowball** | related-products / "more from" links on product pages | cheap expansion of any stratum |

Notes:
- "Trending seller" is a **current, seller-level** signal — NOT a per-item historical
  trend label. A trending seller may have sold mundane items years ago.
- Prefer deriving trend-relevance **endogenously**: once sold_date + brand/category are
  collected dataset-wide, compute rolling brand/category **sales velocity around each
  item's sale date** as a real per-item trend feature.
- **Selection effect (all sources):** we only see *sold* items. Capture live active
  listings (`api/v3/shop/{id}/products/`) as the only source of *not-sold(-yet)*
  (right-censored) negatives — required for any "will it sell / time-to-sell" model.
- All discovery is **anonymous** (no account); seller-search product-grid/explore are
  RSC-rendered → parse the page HTML like the archived pages (same technique).

---

## 8. Request budget & rate limits

**Observed:** zero rate-limiting (no 429s) across many hundreds of Playwright/in-page
requests during development, and **zero blocks across both full multi-day harvests**
(174k items). The only block is the TLS-fingerprint **403 on plain curl**
(connection-time bot detection) — solved by Playwright.

**Key lever — most features need NO per-item call.** The sold-list item object already
carries `brand_id, category_id, pricing (full), description, sizes, pictures, has_video,
status`. The per-item `api/v3/product/{id}/` call only adds `like_count`, `address`/
`country_code`, human-readable **names** (brand/category/group/product_type), `variants`,
and the (leaky) seller block. Names are ID→name maps — fetch Depop's taxonomy once
(brand byId, categoryFilters endpoints) and join locally. So the per-item detail call is
**optional** (only like_count/address are unique to it).

**Budget (≈38k-item estimate):**

| Mode | Requests | Notes |
|------|----------|-------|
| Exact sold date + all core features (`limit=1` walk) | ~1/item (~38k) | date **and** full item ride in each response |
| Bracketed date + core features (`limit=100`) | ~1/100 items (~380) | 100 full item objects/response, 1 exact date (page boundary); interior dates bracketed |
| + per-item detail (like_count/address) | +1/item (~38k) | skip for v1 |

Exact per-item sold dates fundamentally need `limit=1` (one cursor per item) — this is
the cost driver. Use `limit=100` where bracketed dates suffice.

**Mitigations:** single worker + adaptive pacing with **hard backoff on 429/403** (reuse
`Pacer` in `depop_fetch.py`); **per-seller checkpointing** for cheap resume; **probe
gently first** (5–10 sellers, watch for the first 429, let the observed ceiling set the
rate). **archive.org CDX** (optional created_at lookup) throttles harder than Depop —
sample/skip, never per-slug at scale.

---

## 9. Storage & footprint

**Format:** one row per sold item. Shipped as JSONL (`dataset/out/observations_depop.jsonl`)
plus a DuckDB mirror (`dataset/out/observations.duckdb`). Alternative: Parquet/JSONL shards. Keep the
taxonomy maps and the calibration anchor set as separate small tables.

**Footprint — metadata is cheap; images are the driver (~1000× larger):**

| Scale | Metadata rows (~1–2 KB/row) | Images if downloaded (~4 photos, ~250 KB–1 MB/item) |
|-------|------------------------------|------------------------------------------------------|
| 40k items (Wayback seeds only) | ~40–80 MB | ~10–40 GB |
| 500k items | ~0.5–1 GB | ~125–500 GB |
| 5M items (broad live crawl) | ~5–10 GB | ~1.25–5 TB |

**Recommendation:** store **image URLs only** by default (metadata stays in the GB range
even at millions of items — trivial). Download images **only for a labeled modeling
subset**, and downscale (e.g. 320–640px) — a vision model rarely needs 1280px. Caveat:
CDN image URLs (`media-photos.depop.com`) can rot if a listing/account is deleted, so
snapshot images for any subset you actually train on rather than relying on hotlinks.

---

## 10. Dependent variables (historical; superseded)

> None of these were used. The study's dependent variable is the retail
> gender-wall panel (PROJECT_REPORT.md §3), and Depop enters only as monthly
> attribute shares of sold items. Kept for the record.

The pipeline is DV-agnostic — it collects the raw material. Candidate targets and what
each needs from the data:

| Candidate DV | Requires | Precision / caveat |
|--------------|----------|--------------------|
| **Sale price** | `price_amount` (have it) | listed price, not accepted-offer price; multi-currency → normalize |
| **Time-to-sell** | sold_date − listing_date | listing_date exact only where Wayback capture exists; else id-curve est (±days–weeks) — noisy label |
| **Sell-through / will-it-sell** | positives (sold) + **negatives (active listings, §3)** | active = right-censored (may sell later) → survival model, not naive binary |
| **Demand / desirability** | `like_count` (leaky, current-state) | not as-of-sale; use with care or derive endogenously |
| **Trend / velocity** | brand·category rolling sales rate around sold_date | endogenous from the dataset itself; the cleanest per-item trend signal |

Key constraint driving DV design: the dataset is **sold-only**. Any target about *whether/
how fast* something sells needs the active-listings negatives; targets *conditional on
having sold* (price, what sold) work on the sold set alone.

---

## 11. Build status (closed 2026-08-13)

- ✅ **Settled/verified:** cursor=sold-date, numeric-ID crawl + rename recovery, endpoint
  set, no-live-date-field, global monotonic ID counter, anonymous access, taxonomy fetch,
  discovery mechanisms.
- ✅ **Built and run:** `dataset/depop_harvest.py` (two full harvests, zero blocks),
  `dataset/join_depop_gender.py` (gender + garment type from the category tree),
  `dataset/join_depop_dates.py`, image pull, semantics pass. See `dataset/RUNBOOK.md`.
- ✅ **Rate limit:** never hit; sustained single-worker 2.5 s pacing is fine.
- ❌ **Retired:** ID→date creation curve (§3), active-listing negatives, per-item detail
  calls, all §10 DVs.

---

## Evidence (verification log)

- **Cursor = sold date:** sorted strictly descending by cursor timestamp while product
  IDs (creation order) are scrambled; a ~2019-created item carried a 2020-11 timestamp
  (>1yr gap, impossible for a listing date). `status` field ties each timestamp to a
  sale event.
- **Wayback cross-check (4/4, both directions):** items ONSALE at capture → sold strictly
  after (hapacoreana +8mo; nolansellsstuff +8d); items already sold at capture → sold
  within [post, capture] (abbieknight, stillprettyvintage).
- **No live date field:** `api/v3/product/{id}/` returns rich data for any era incl. 2018
  sold items but zero date fields; live product pages carry only cache/related-content
  timestamps + an unfilled `"Listed on {dateAdded}"` template.
- **Numeric-id crawl / rename recovery:** gavinc99→id 11878611 (now "patchworkcartier")
  and luz42→id 19475271 (now "luzdepop") — old username 404s, sold list + products work
  by numeric id.
- **Global monotonic id counter:** lower-envelope min-date-per-25M-band monotonic
  2015→2026; leave-one-out interpolation ~2–25d in dense 2020+ regions.

## Artifacts (this folder)
`extract_sellers.py` (parse archived pages → seller/product; one-shot, its
input pages were deleted 2026-08-17), `sellers.json` (the 197 seed sellers the harvest
consumes), `match_results.json` and `verify_candidates.json` (username→live-id
verification), `product_detail_sample.json` (one full detail example),
`id_date_pairs.json` (anchors for the retired creation-date curve, kept as evidence).
The one-off probes named in the Evidence log (`match_sellers.py`, `probe_sold.py`,
`verify_wayback.py`, `verify2.py`, `sold_jasmine_eye_jewels.json`) live in
`_archive/depop_gen1/seller_match/`.
