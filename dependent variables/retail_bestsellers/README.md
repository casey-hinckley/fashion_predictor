# Retail gender walls: how the dependent variable was built

The study's dependent variable is a dated record of what mainstream
retailers put forward. Retailers do not publish sales by product, so the
measured surface is each retailer's **mens and womens general shop page
sorted by "featured"**, as preserved by the Wayback Machine: a capture of
that page is a snapshot of the assortment the retailer chose to place
forward, for that gender, on a known date. The gender label comes free
because the wall itself is gendered.

**Shipped dataset: 135,090 product observations (63,565 mens / 71,525
womens) parsed from 2,632 archived captures of 9 retailers** (Abercrombie,
American Eagle, Nike, Hollister, H&M, adidas, Zumiez, Zara, Free People),
with 47,116 unique wall images fetched. Usable coverage begins around 2020.

Run order and flags are in [../../dataset/RUNBOOK.md](../../dataset/RUNBOOK.md)
section 2. This document explains what each step does and why.

## 1. Source discovery: which URLs, which eras

`gender_probe2.py` profiled candidate wall URLs against the Wayback CDX
index for capture density (output: `gender_probe_results.csv`), and
`fetch_gender_samples.py` pulled per-era HTML samples to confirm product
data actually exists in the archived pages. The result is a map of **30
source labels across 10 retailers, of which 28 labels across 9 retailers
yield product rows** (Aeropostale's two labels fetched but parsed to
nothing). Several retailers need two stitched URL generations to cover the
span: Hollister `/guys|girls` until 2022-10 then `/mens|womens`, Zumiez
`.html` era then modern, American Eagle Endeca era then Ember (with tops and
bottoms category pages filling months where the general wall server-renders
nothing).

The map lives as `SOURCES` in `gender_parsers.py` and is the single place
retailers, URLs and eras are defined.

## 2. Harvest: `harvest_gender_walls.py`

Three checkpointed stages, resumable at any point:

1. **List**: full daily-collapsed CDX capture listing per source label
   (written to `captures_gender/<label>.txt`).
2. **Plan**: select up to **2 captures per source and month**, preferring
   HTTP 200 captures and spreading them across the month. Two per month is a
   deliberate cap: it bounds load on the archive while still giving each
   month two independent looks at the wall.
3. **Fetch and parse**: download the raw un-rewritten snapshot
   (`web/{ts}id_/{url}`) and run the retailer's parser.

Politeness is strict because Wayback tolerates one request stream at a time:
single stream, 4s delay, 120s cooldown after a connection refusal, and a
per-source consecutive-failure breaker. Outputs:
`out/gender_walls_products.jsonl` (one row per product observation),
`out/gender_walls_captures.jsonl` (capture bookkeeping),
`out/gender_walls_misses.jsonl` (planned captures that yielded nothing).

## 3. Parsing: `gender_parsers.py` on top of `parsers.py`

`parsers.py` is the hardened card-extraction machinery (balanced-JSON
scanning, DOM card walking, URL normalization, per-retailer parse
functions); `gender_parsers.py` adds the era handling each site needs.
Representative cases:

- **Abercrombie / Hollister**: PDP links plus, for 2023+, Apollo
  `Product:<id>` records giving the primary face-out image key, from which
  the `img.abercrombie.com` URL is constructed.
- **American Eagle**: tiles carry a placeholder SVG, so the image URL is
  constructed as `s7d2.scene7.com/is/image/aeo/<pid>_of`, which still serves
  retired products live.
- **Nike**: 2026-era pages are chunked RSC payloads; all `products` arrays
  are merged, not just the first.
- **Zumiez**: `data-index` is an explicit rank.
- **adidas, H&M, Zara, Free People**: DOM cards plus embedded JSON where
  present.

Two composition caveats are carried into the series metadata: Zara's
archived womens page is new-in rather than featured, and Free People's wall
tiles are skeletons in most eras, so both contribute thin coverage.

Tests: `test_gender_parsers.py` scores every parser against the per-era
fixtures in the git-ignored `gender_capture_samples/` (regenerate them with
`fetch_gender_samples.py`). This exercises `parsers.py` too, since every
gender parser runs through its machinery.

## 4. Images: live CDNs first, Wayback fallback second

`fetch_gender_images.py` fetches wall images multi-threaded from the **live
retailer CDNs**, which still serve most retired products and keep
web.archive.org free for the harvester. Every URL's outcome is recorded in
`out/gender_images_map.jsonl`; misses are marked `ok=false`, never dropped.

The fallback chain for images the live CDN no longer serves:
`fetch_cdx_exact_ts.py` (find exact archived timestamps) and
`build_wb_queue.py` (queue only URLs the CDX inventory proves are archived)
feed `wayback_image_fallback_mt.py` (four workers behind a global ban gate)
which retries them through Wayback `im_` snapshots.

**The image set is frozen as of 2026-08-17** at the 39,863 unique images the
CV pass measured on 2026-08-13. Do not relaunch the fallback unless you
intend to re-measure and rerun the whole analysis chain.

## 5. Measurement: `sem_gender_loop.py`

One FashionSigLIP semantics pass per unique image (see
[../../vision/README.md](../../vision/README.md)), writing one parquet row
per image to `vision_data/rows/gender_sem/`. The loop runs concurrently with
the image fetch and exits after a final pass once the fetch reports
complete. 39,863 rows as of 2026-08-13, agreeing exactly with the image map
(39,865 ok = 39,863 rows + 2 non-image files logged in
`out/gender_sem_errors.jsonl`).

From here the data flows into `analysis/build_gender_walls_series.py`, which
turns the rows into the monthly retail share series (equal weight per
retailer, coverage floors). See
[../../analysis/README.md](../../analysis/README.md).

## History

This directory name predates the design: the first dependent variable was a
19-retailer mixed-gender "bestseller wall" panel, retired 2026-08-11 because
its pre-2025 composition was effectively Nike/adidas only and it carried no
gender label. Its scripts, decision doc, test harness and fixtures are in
`_archive/bestseller_panel_v1/`; only `parsers.py` was kept, because the
gender-wall parsers build on it.
