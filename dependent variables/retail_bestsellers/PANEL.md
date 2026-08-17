# Retail Bestseller Panel — source selection (2026-07-21)

> **2026-07-21 wave-2 check update** (`wave2_check.py` / `wave2_check_results.csv`,
> capture date lists in `captures/`, sample HTML in `capture_samples/`):
>
> - **Extractability: 24/27 inspected sources are server-rendered** (products,
>   prices, and usually explicit rank attrs present in raw archived HTML).
> - **KILLED for backfill — archived pages are JS shells:** Alo Yoga (all 87
>   captures empty) and Everlane W+M (81/49 captures empty/sparse). Both move
>   to forward-crawl-only. Athleisure W keeps Gymshark; **contemporary men's
>   now has NO backfill source** (was Everlane M only).
> - **Revolve confirmed usable** (nonstandard markup, but ~98 `/dp/` product
>   links per capture; rank = grid order, no explicit attr).
> - **Cider caution:** verdict rests on card-class hits (136) with zero
>   product links — verify against `capture_samples/cider_bestseller3_*.html`
>   before building its parser.
> - **Weekly granularity:** a weekly DV is supportable only for athletic —
>   Nike men (>=90% of weeks covered most years 2019–2024), Nike women shoes
>   (2021–2023), adidas M/W (2019–2024) — plus Edikted from 2025. Everything
>   else runs 6–45% of weeks → monthly (with interpolation) or quarterly.
>   Panel-wide, an average week 2022–2024 has ~6–7 sources with a capture.
> - **Archive density decays in 2025–26 across nearly all sources** (Nike
>   2025: 60% of weeks, 2026: 18%; adidas 2025: ~10%). The freshest year is
>   the archive's weakest — strengthens the eventual forward-crawl case.
>
> **2026-07-22 pilot extraction** (`pilot_extract.py`, `pilot/pilot_products.csv`,
> 383 images in `pilot/images/`): end-to-end pipeline PROVEN — 813 products
> extracted across 35 sources × ~5 sampled months each; images verified as
> full-quality on-model product photos (H&M 2020, Edikted 2025 spot-checked).
> Raw image save rate 47%, but decomposed: ~27% of products failed on
> EXTRACTOR gaps (Nike/Puma/Reformation/Madewell card markup; fixable),
> true archive misses only ~10% (worst: Gymshark 2024+ images, AE, 2026-era
> lag at 25%). Achievable rate after parser hardening ≈ 70–80%; 2024–25
> captures already save at 60–67% raw. Titles 100% (some need markup
> scrubbing), prices 90–100% on legacy retailers but near-0% on Shopify
> walls (price lives in embedded JSON — per-retailer parse needed), badge
> flags (bestseller/trending/% off) extracting correctly. Cider confirmed
> needs a custom parser (3 products/capture via generic path). Fetch-ops
> lessons: thread-cap every fetch (DNS/redirect hangs), consecutive-failure
> circuit breaker per capture, nohup+caffeinate for laptop runs (battery
> sleep pauses/resumes cleanly via checkpoints).

> **2026-08-01 panel expansion — Petal & Pup added** (`petalandpup_best` in
> `panel_probe.py` + `parsers.py`): women's trendy/Y2K candidate checked at
> request. Shopify store, `petalandpup.com/collections/best-sellers` (~51 live
> best-sellers). Wayback: 33 caps, 2021-06→2026-04, 0.6/mo → **quarterly** DV,
> but the longest trendy/Y2K backfill after Revolve (starts pre-Edikted,
> pre-Cider, pre-PP). Reuses `parse_shopify` (no custom parser). Validated on 3
> archived eras: 2026 full extract (47 products, all price+image), 2024 meta-only
> path (50 products, price, no image — same client-rendered-wall behavior as PP),
> 2021 sparse (17 products, images, era client-side prices). Sibling check:
> Princess Polly + Urban Outfitters were ALREADY in the panel (PP Tier 2 dense;
> UO Tier 3 thin-archive/forward target, URBN parser ~99%).

> **2026-08-01 wave-3 — trendy/streetwear + men's Shopify expansion** (15
> candidates in `panel_probe.py`/`parsers.py` all mapped to `parse_shopify`;
> URLs from live brand-site discovery, density from `scratchpad/cdx_probe.csv`,
> extractability validated per-retailer on archived captures). Motivation: thin
> trendy/Y2K backfill and near-zero men's-trendy coverage. **Capture count did
> NOT predict extractability — validation was decisive** (same lesson as
> Alo/Cider). Results:
> - **Backfill-viable, clean extract → real sources:** Beginning Boutique (W,
>   73 caps, **2014+** — now the panel's longest single series), True Classic
>   (M, 48, menswear basics — some eras need title scrub), Dolls Kill (W, 42 —
>   `parse_dollskill`, see note below),
>   Meshki (W, 24, clean), Show Me Your Mumu (W, 24, clean), ASRV (M, 18,
>   clean — men's athleisure/streetwear), Selfie Leslie (W, 14, clean —
>   over-performs its capture count).
> - **KILLED for backfill (JS shells — archived HTML has no product data
>   despite captures; live is JS too → forward-crawl needs headless):** Culture
>   Kings (26 caps → junk), Represent (14 caps → junk).
> - **Too thin / forward-crawl-only:** Hello Molly (10, latest cap empty —
>   uncertain), Naked Wardrobe (9), Peppermayo (8), Verge Girl (4), Oh Polly (2,
>   us.ohpolly newer than main), Cuts (0 archive).
> - **Dropped at discovery (not Shopify / no best-seller collection):** Lucy in
>   the Sky (custom platform), Superdown (Revolve platform — needs Revolve
>   parser), Stussy / Golf Wang / Kith (Shopify but merchandise no best-sellers
>   collection; would need a new-arrivals/category proxy → changes DV meaning).
> - **Men's outcome:** True Classic + ASRV are the two clean men's Shopify
>   sources; Culture Kings + Represent viable only via a future headless
>   forward-crawler. Trendy/Y2K is still structurally women-dominant — no clean
>   men's *trendy* best-seller series exists; men's adds are basics (TC) and
>   athleisure/streetwear (ASRV).

> **2026-08-01 `parse_dollskill`** (custom parser, `parsers.py`; fixtures
> `capture_samples/dollskill_best_20250729.html` + `_20260618.html`, scored in
> `test_parsers.py`): the earlier wave-3 "swatch junk / needs custom parser"
> verdict was an artifact of testing only the 2026 capture. Dolls Kill runs the
> same ShopifyAnalytics meta block in **two eras**: 2023–2025 = standard shape
> (`variants[].name` + cents price) → `parse_shopify` already gives 100% clean
> title + price; 2026+ = a client-hydration **stub** (handle only, title="",
> price 0) with a fully client-rendered grid. `parse_dollskill` keeps the
> standard path and, when it yields <10 priced/clean rows, falls back to the
> ordered 50-handle stub list → rank + url + title-from-handle (price blank,
> client-side that era). Deliberately emits **no image**: the 2026 DOM's 50
> image-bearing `/products/` anchors are ALL "you might also like" drawer items
> (zero overlap with the best-seller grid) — `parse_shopify`'s old "50 img" was
> attaching recommendation images to best-seller slots. Net: Dolls Kill is a
> rank+title source across 2023–2026, +price for 2023–2025, no product images
> any era (grid client-rendered).

Decision doc for which retailers feed the dependent variable. Built from three
evidence passes, all reproducible from files in this folder:

- `panel_probe.py` / `panel_probe_results.csv` — Wayback archive density per
  bestseller URL (n = daily-collapsed 200-status captures; per_month = density).
  Full run reproduced 2026-07-17 and 2026-07-21 with 56/59 rows identical —
  zeros are real, not throttling flakes.
- `nav_discover.py` / `nav_discover_results.csv` — each retailer's REAL
  bestseller URL harvested from its own homepage nav, sitemaps, Shopify
  collections.json, or (for bot-walled sites) its archived homepage nav.
- `panel_probe_results_20260717.csv` — first full run, kept for the diff.

Capture density caps the DV's temporal resolution per retailer:
~15+/mo → weekly DV; ~2-8/mo → monthly; <1/mo → quarterly. Weighting
(rank-position vs equal) stays a downstream choice — rank order is preserved
in the raw page HTML for every Tier 1 source.

## Tier 1 — backbone (dense + long history; build harvester first)

| source | span | caps | /mo | subgenre | gender |
|---|---|---|---|---|---|
| Nike mens-best | 2019–2026 | 1,516 | 18 | athletic | M |
| Nike womens-best shoes / clothing | 2019–2026 | 1,319 / 264 | 16 / 3.8 | athletic | W |
| adidas men / women / all | 2016–2026 | 514 / 501 / 406 | ~4 | athletic | M+W |
| Edikted | 2023–2026 | 218 | 7.3 | trendy/Y2K | W |
| H&M men (seasonal-trending) + women (deals) — stitch URL generations | 2020–2025 | 151 + 99 | 2.5–7.4 | fast fashion | M+W |
| Revolve all-best-sellers | 2016–2026 | 146 | 1.2 | trendy/going-out | W |

## Tier 2 — monthly/quarterly resolution, multi-year history

| source | span | caps | /mo | subgenre | gender |
|---|---|---|---|---|---|
| Everlane women / men | 2023–2026 | 81 / 49 | 2.5 / 1.5 | contemporary-minimal | W+M |
| Cider (best-seller-3) | 2022–2026 | 75 | 1.5 | fast fashion Gen-Z | W |
| Gymshark must-have women / men | 2019–2026 | 62 / 64 | 0.8 | athleisure | W+M |
| Reformation best-of-ref | 2022–2026 | 60 | 1.2 | contemporary | W |
| Levi's US men / women | 2019–2026 | 44 / 37 | 0.5 | denim | M+W |
| Alo Yoga | 2020–2026 | 87 | 1.2 | athleisure | W |
| Carhartt /c/best-sellers | 2024–2026 | 36 | 1.3 | workwear | all |
| Madewell men / women | 2019–2026 | 29 / 26 | 0.4 | denim/casual | M+W |
| Princess Polly | 2024–2026 | 28 | 1.2 | trendy/Y2K | W |
| Petal & Pup (Shopify) | 2021–2026 | 33 | 0.6 | trendy/Y2K | W |
| Beginning Boutique (Shopify) | 2014–2026 | 73 | 0.5 | trendy/Y2K | W |
| True Classic (Shopify) | 2019–2025 | 48 | 0.7 | menswear basics | M |
| Dolls Kill (Shopify) — `parse_dollskill` | 2023–2026 | 42 | 1.0 | alt/Y2K | W |
| Meshki (Shopify) | 2021–2026 | 24 | 0.4 | going-out | W |
| Show Me Your Mumu (Shopify) | 2019–2026 | 24 | 0.3 | boho/occasion | W |
| ASRV (Shopify) | 2021–2026 | 18 | 0.3 | athleisure/streetwear | M |
| Selfie Leslie (Shopify) | 2022–2026 | 14 | 0.3 | trendy/Y2K | W |
| Amazon fashion zgbs | 2017–2025 | 81 | 0.8 | mass (coarse) | all |
| Puma women / men | 2019–2021 only | 22 / 21 | 0.9 | athletic | W+M |

## Tier 3 — archive starts 2025+ (thin backfill, good forward targets)

Hollister W/M (19/14), AE W/M (10/18), North Face M/W (13/13), Forever 21
women/men/plus (~9 each), Urban Outfitters W/M (2 each), Free People (24,
2025-08→), Lululemon W/M (12/6). All live-verified with full product grids
(or exact bot-walled URLs recovered from archived navs).

## Forward-crawl-only (live page confirmed, zero/thin archive)

PacSun /bestsellers/womens|mens, White Fox best-selling-* (6 category walls),
Motel Rocks, Cider category walls, Uniqlo per-category top-sellers.
Deferred per 2026-07-21 decision until hypothesis evidence is stronger.
Wave-3 additions (2026-08-01): Hello Molly (10 caps, extract uncertain),
Naked Wardrobe (9), Peppermayo (8, 2025+ only), Verge Girl (4), Oh Polly (2),
Cuts (0 archive) — all Shopify, `parse_shopify` ready when forward-crawled.

## Killed for backfill — JS shells (captures exist but archived HTML has no
## product data; live pages are JS-rendered too, so a forward crawl needs a
## headless browser)

Alo Yoga, Everlane W+M (see 2026-07-21 note); Carhartt, Cider, H&M 2025+
(see 2026-07-28 note); **Culture Kings (26 caps → junk), Represent (14 caps →
junk)** (wave-3, 2026-08-01).

## Confirmed unavailable (no page, or fully walled — checked nav+sitemap+archive)

Aritzia, Anthropologie, Nordstrom, Target, Torrid, Zumiez, Tilly's, J.Crew US,
Old Navy, Shein, ASOS, Mango, Brandy Melville, Abercrombie, Patagonia, REI,
Vuori, New Balance, Zara (structurally: no bestseller merchandising).

## Coverage matrix (backfillable history by subgenre)

| subgenre | women | men | notes |
|---|---|---|---|
| athletic | 2019+ dense | 2019+ dense | over-served; Nike+adidas anchor |
| athleisure | 2019+ (Gymshark, Alo) | 2019+ (Gymshark) | Lulu only 2025+ |
| fast fashion | 2022+ (Cider), 2024+ (H&M) | 2020–2025 (H&M) | H&M men = only long male fast-fashion series |
| trendy/Y2K | 2014+ (Beginning Boutique), 2016+ (Revolve), 2021+ (Petal & Pup), 2022+ (Selfie Leslie), 2023+ (Edikted, Dolls Kill) | — | subgenre is women-dominant; no clean male trendy best-seller series exists. Meshki/SMYM add going-out + occasion depth |
| contemporary | 2022+ (Ref, Everlane) | 2023+ (Everlane) | Aritzia unavailable |
| denim | 2019+ (Levi's, Madewell) | 2019+ (Levi's, Madewell) | quarterly resolution |
| workwear | 2024+ (Carhartt) | 2024+ (Carhartt) | short |
| streetwear/surf | 2025+ (Hollister) | 2019+ (True Classic basics), 2021+ (ASRV), 2025+ (Hollister) | wave-3 adds men's: True Classic (basics) + ASRV (athleisure/streetwear). Culture Kings/Represent JS-dead. PacSun forward-only |
| preppy/teen mall | 2025+ (AE) | 2025+ (AE) | A&F unavailable |
| boho/indie | 2025+ (FP, UO) | 2025+ (UO) | weakest women's backfill |
| outdoor | 2025+ (TNF) | 2025+ (TNF) | Patagonia/REI unavailable |
| plus-size | 2025+ (F21 plus) | — | Torrid unavailable |
| mass | 2017+ (Amazon, coarse) | same | item-level rank only, no share-of-assortment denominator |

## Known gaps to state in any writeup

- Pre-2022 coverage outside athletic is thin: only Revolve (trendy), H&M men,
  Levi's/Madewell (denim), Gymshark. Any 2019–2021 DV skews athletic.
- Men's non-athletic before 2023 ≈ H&M men + Levi's/Madewell, plus (wave-3)
  True Classic (basics, 2019+) and ASRV (athleisure/streetwear, 2021+).
- No luxury signal anywhere (no bestseller merchandising exists); Revolve is
  the closest premium proxy.
- Puma dies after 2021; Amazon zgbs markup needs its own parser and has no
  assortment denominator.

> **2026-07-28 parser hardening** (`parsers.py` + `test_parsers.py`, local
> iteration against 73 sample pages in `capture_samples/`): **3,126 products,
> 100% clean titles / 76% price / 84% image URL** (pilot generic extractor:
> ~40% image URL, polluted titles). Per-retailer strategies: Shopify analytics
> meta JSON (Edikted incl. SKU-handle join, PP, F21), Gymshark prefetch-hits
> JSON (incl. inventory counts), Nike three JSON eras (2019 Redux / 2022
> NEXT_DATA / 2024+ groupKey schema), URBN JSON-LD ItemList (FP+UO now ~99%),
> adidas escaped DATA_STORE, AE scene7 URL construction (verified: resolves in
> Wayback), H&M/Levi's/Madewell/Revolve/Amazon/Hollister DOM.
> New DEAD-for-backfill findings: **Carhartt** (Angular shell all eras — the
> earlier "server_rendered" verdict was nav-link false positive), **Cider**
> (empty INITIAL_STATE, skeleton pages), H&M 2025+ (northstar rebuild),
> Reformation 2026+, adidas pre-2017. Era-specific price gaps (client-side
> prices): adidas ~2021, Puma 2020-21, Lululemon all eras, PP/TNF partial.
> Harvester TODOs: Nike 2019-20 image recovery via CDX style-code lookup
> (DotCom construction doesn't resolve); Hollister images ~20% (lazy-loaded
> below fold); TNF Nuxt payload prices.

## Next steps (in order)

1. Wayback harvester + per-retailer parsers for Tier 1 (normalized schema:
   retailer, division, capture_ts, rank_position, product_name, brand, price,
   sale_price, product_url, style_code, image_url).
2. Image fetcher (nearest-capture image retrieval; measure coverage early —
   CV work depends on it).
3. Extend harvester to Tier 2.
4. Assortment denominators per retailer-date (facet counts / category totals /
   products.json) for share-of-assortment.
5. Forward crawler for Tier 3 + forward-only list (deferred).
