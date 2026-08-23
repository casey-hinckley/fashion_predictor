# _archive — superseded / out-of-scope material

Nothing here is read by the live pipeline (see `../PROJECT_REPORT.md` and
`../dataset/RUNBOOK.md`). Everything was **moved, not deleted**, and every move
after 2026-08-17 is a `git mv`, so `git log --follow` and a reverse `git mv`
restore any path. Two passes:

- **2026-08-04** (`out_of_scope/`, `depop_gen1/`, `retail_probes/`): driven by
  the cleanup audit in `docs/METHODOLOGY_DATA_EXTRACTION.md` §7.
- **2026-08-12** (`depop_cleanup_20260812/`, git-ignored): Depop pipeline
  leftovers, see its own README.
- **2026-08-17** (`docs/`, `bestseller_panel_v1/`, `shopify_shelf_flow/`,
  `vision_geometry/`, `superseded_20260817/`, `run_logs_20260817/`): the
  three retired branches the final report deliberately excludes, plus
  stale docs and superseded scripts. Details in the second half of this file.
- **2026-08-21** (additions to `docs/` and `vision_geometry/`): the in-repo
  methods report and the old Depop design doc, superseded when the
  documentation was distributed into per-directory markdown files; and the
  last unused vision modules. Details at the end of this file.

## Contents & original locations

### out_of_scope/  — earlier independent data-source explorations (not part of the Depop×Retail study)
| archived path | restore to |
|---|---|
| `out_of_scope/poshmark/` | `../poshmark/` |
| `out_of_scope/stockx/`   | `../stockx/` |
| `out_of_scope/tiktok/`   | `../tiktok/` |

### depop_gen1/  — Gen-1 Depop bootstrap (Wayback/Common-Crawl). Its two derived outputs (`sellers.json`, `id_date_pairs.json`) were KEPT in `../depop/seller_match/`; production needs only those.
| archived path | restore to | note |
|---|---|---|
| `depop_gen1/pages/` | `../depop/pages/` | 6.2 GB, 30,074 archived HTML pages — source for the two kept JSONs. **Deleted from disk 2026-08-17** (along with `depop/index/` and `sizeo.duckdb`); `sellers.json` / `id_date_pairs.json` are the surviving derived outputs; regenerating them means re-crawling |
| `depop_gen1/sizeo.duckdb` | `../depop/sizeo.duckdb` | Gen-1 parse DB (unused model) |
| `depop_gen1/parse_audit.log`, `crawl_progress.log` | `../depop/` | Gen-1 logs |
| `depop_gen1/depop_crawl.py`, `depop_fetch.py`, `depop_index.py`, `depop_parse_store.py`, `depop_backfill.py` | `../depop/` | superseded by `dataset/depop_harvest.py`; import only each other |
| `depop_gen1/cc_category_probe.py`, `cc_category_backfill.py` | `../depop/` | abandoned Common-Crawl category route |
| `depop_gen1/seller_match/match_sellers.py`, `probe_sold.py` | `../depop/seller_match/` | one-off validation probes |
| `depop_gen1/seller_match/verify_wayback.py`, `verify2.py` | `../depop/seller_match/` | near-duplicate sold-date cross-validation scripts |
| `depop_gen1/seller_match/sold_jasmine_eye_jewels.json` | `../depop/seller_match/` | 5.2 MB sample API dump |

### retail_probes/  — superseded panel-selection probes + the end-to-end pilot. KEPT in place: `parsers.py`, `panel_probe.py`, `nav_discover.py`, `wave2_check.py`, `test_parsers.py`, `fetch_samples.py`, `PANEL.md`, current result CSVs, `captures/`, `capture_samples/`.
| archived path | restore to | note |
|---|---|---|
| `retail_probes/bestseller_probe.py` (+ `_results.csv`, `bestseller_urls.txt`) | `../dependent variables/retail_bestsellers/` | first-cut probe, superseded by `panel_probe.py` |
| `retail_probes/cc_probe.py` | `../dependent variables/retail_bestsellers/` | dead-end Common-Crawl check |
| `retail_probes/pilot_extract.py` (+ `pilot_run.log`, `pilot.pid`, `pilot/`) | `../dependent variables/retail_bestsellers/` | proof-of-concept; logic generalized into `parsers.py`/`dataset/retail_harvest.py` |
| `retail_probes/panel_probe_results_20260717.csv`, `panel_probe_run_20260717.log` | `../dependent variables/retail_bestsellers/` | dated snapshot of current results |

## 2026-08-17 pass: retired branches

Everything below is preserved verbatim at its new path. Original locations are
the same relative path with the branch directory stripped and
`dependent_variables/` read as `dependent variables/`.

### docs/  — superseded root documents
| archived path | was | why |
|---|---|---|
| `docs/METHODOLOGY_DATA_EXTRACTION.md` | `../METHODOLOGY_DATA_EXTRACTION.md` | 2026-08-10 methods writeup for the 19-retailer bestseller panel (DV-1), the Shopify shelf/flow DV (DV-2) and the geometry CV bucket. Predates the gender-wall pivot; PROJECT_REPORT.md §2-4 and `dataset/RUNBOOK.md` now cover the live chain. Still the best record of how the retired DVs were built and why they were dropped (§3B.1, §3B.4 survivorship measurement, §6.3). |
| `docs/Depop_Pipeline_Summary.pdf` | `../Depop_Pipeline_Summary.pdf` | 2026-08-12 one-page export. Its numbers (146,205 rows 2020+, 168 sellers, 2020 floor) predate the pre-2020 restore; PROJECT_REPORT.md §2 supersedes it. |

### bestseller_panel_v1/  — the 19-retailer "bestseller wall" DV (July 2026)
The first dependent variable: mixed-gender bestseller walls of 19 retailers,
161,826 observations. Retired 2026-08-11 for the gendered featured walls
(pre-2025 composition was effectively Nike/adidas only, no gender label).
| archived path | note |
|---|---|
| `dataset/retail_harvest.py` | Wayback harvest of ~5,900 wall captures -> `dataset/out/observations_retail.jsonl` (file still on disk, git-ignored) |
| `dataset/retail_live_snapshot.py`, `retail_live_snapshot_browser.py`, `pull_live_images.py` | 2026-08-05 live-wall snapshot experiment |
| `dataset/recover_images_live.py` | three-tier retail image recovery (live PDP og:image) |
| `dependent_variables/retail_bestsellers/PANEL.md` | source-selection decision doc (2026-07-21); its tiers and "confirmed unavailable" verdicts are about *bestseller* pages and do not describe the live gender-wall sources |
| `dependent_variables/retail_bestsellers/{panel_probe,nav_discover,wave2_check}.py` + result CSVs, `fetch_samples.py`, `captures/` | panel probes and their CDX listings |
| `dependent_variables/retail_panel_summary.csv` | 20-row panel rollup |
| `analysis/common.py`, `trend_lead.py`, `reverse_event_study.py`, `echo_diagnostic.py`, `build_attr_series.py`, `gender_lead.py` | the YoY-anomaly / momentum backtest analyses over that panel (`gender_lead.py` ran the same method on the early gender-wall series; superseded by `trend_episodes.py` + `lead_lag.py`) |
| `analysis/data/attr_shares_20260806.json`, `pattern_shares_20260805.json`, `clock_data.json`; `analysis/dashboards/pattern_dashboard.html`, `clock_dashboard.html` | their series and dashboards |

Kept live because the gender-wall parsers import it: `dependent variables/
retail_bestsellers/parsers.py`. Its own test harness (`test_parsers.py` +
`capture_samples/`) followed the branch here on 2026-08-21: it scores
bestseller-era samples and reads `wave2_check_results.csv`, which this pass
had already archived, so it no longer ran. The live parser fixtures are
`test_gender_parsers.py` + `gender_capture_samples/`.

### shopify_shelf_flow/  — the trendy-store shelf/flow DV (DV-2, 2026-08-07 to 08-10)
Live `products.json` catalogs plus Wayback-archived product sitemaps for ~23
Shopify stores; 415k CV-attributed products. Excluded from the report (its
lead test was null, and the survivorship correction was never closed).
| archived path | note |
|---|---|
| `dataset/shopify_catalog_harvest.py`, `sitemap_shelf_harvest.py` | the two harvesters |
| `dataset/pull_catalog_images.py`, `pull_wayback_images.py`, `pull_topup_images.py`, `build_catalog_manifest.py`, `sem_catalog_loop.py`, `cv_catalog_loop.sh` | images, manifest, semantics loop |
| `dependent_variables/shopify/` | the original collections.json probe |
| `analysis/build_catalog_vs_depop_series.py`, `build_flow_by_store.py`, `build_sellthrough_series.py`, `catalog_lead.py`, `flow_breadth.py` + `analysis/data/{catalog_vs_depop,catalog_vs_depop_vec,flow_by_store,sellthrough}_20260810.json` + `analysis/dashboards/catalog_vs_depop_dashboard.html` | series, lead tests, dashboard |

Its bulk data (`dataset/images/catalog/` 23 GB, the shelf/catalog jsonl files
in `dataset/out/`, `vision_data/rows/catalog_sem/` 1.6 GB) was **deleted from
disk on 2026-08-17**; only the code and the small series JSONs above survive.
Rebuilding means re-running the two harvesters.

### vision_geometry/  — the geometry / baggy-cut CV branch and vision/patterns
The measurement `vision/` was first built for: flat-lay (rembg mask, PCA
straighten, leg width profile) and on-model (pose, SegFormer parse, leg-axis
widths) bagginess geometry with cut calibration and archetype clustering, plus
the `patterns/` polka-dot sibling (never produced rows). Retired because the
semantic FashionSigLIP measurement is what the analysis uses (PROJECT_REPORT §4).
| archived path | note |
|---|---|
| `vision/{analysis,cli,cut_calibration,cut_clusters,depop_geometry,depop_mask,overlay,retail_geometry,retail_parse,retail_select,validate_retail}.py`, `vision/tests/`, `vision/patterns/`, `vision/configs/{cut_archetypes,cut_calibration}.json` | the branch. The orchestration that called it (`process_product` and friends) was removed from `vision/pipeline.py` on 2026-08-21 and preserved here as `pipeline_geometry_retired.py` (see the 2026-08-21 pass below). |
| `vision_data/reports/` | geometry-era plots, CSVs and hand-review HTML sheets (framework/label/waist-down reviews) |
| `dataset/refresh_depop_garment_types.py` | one-off garment-type repair that ran `process_product`; its effect is already in the rows (it made `vision_data/rows/_backup_pre_listed_types/`) |
| `analysis/_cycle_analysis_v1_deprecated.py`, `analysis/data/baggy_data.json`, `human_labels_131112926.json`, `analysis/dashboards/baggy_dashboard.html` | baggy-trend cycle analysis and dashboard |

Its caches (`vision_data/cache/{depop_mask,retail_parse,pose,routing,depop_geometry,retail_geometry}`
~12 GB), the MediaPipe checkpoint, `vision_data/logs/` and the small geometry
parquet files under `vision_data/rows/` were **deleted from disk on 2026-08-17**.

### superseded_20260817/  — replaced live-chain scripts
| archived path | replaced by |
|---|---|
| `analysis/wave_coherence.py`, `wave_surrogate.py` | `analysis/trend_episodes.py` (both import a `wave_onsets.py` that no longer exists) |
| `dependent_variables/retail_bestsellers/gender_probe.py` | `gender_probe2.py` |
| `dependent_variables/retail_bestsellers/wayback_image_fallback.py` | `wayback_image_fallback_mt.py` (4-worker, ban-gated) |
| `dependent_variables/retail_bestsellers/build_gender_series.py` | `analysis/build_gender_walls_series.py` (this one had no readers; its `out/gender_series.parquet` / `_wide.csv` are orphans) |

### run_logs_20260817/  — run logs and status files of the retired pipelines
Git-ignored. Moved out of `dataset/` and `dependent variables/retail_bestsellers/`
so that the status files left in place are only those of the live chain.

## 2026-08-21 pass: documentation restructure + last vision ballast

Context: the project's methods documentation was moved out of a single root
report file and into per-directory markdown files (root `README.md` is the
map), so that the repo documents exactly what the final report used and the
report links to the repo for specifics.

### docs/ additions
| archived path | was | why |
|---|---|---|
| `docs/PROJECT_REPORT_20260820.md` | `../PROJECT_REPORT.md` | The in-repo methods report (last updated 2026-08-20). Superseded by the distributed docs: root `README.md` (design and map), `depop/seller_match/PIPELINE.md` (IV), `dependent variables/retail_bestsellers/README.md` (DV), `vision/README.md` (measurement), `analysis/README.md` (detector, pairing, audit, nulls, backtest, results). All of its content was carried over; nothing was dropped. |
| `docs/DEPOP_SOLD_PIPELINE_DESIGN.md` | `../depop/seller_match/PIPELINE.md` | The full Depop design doc. Most of its sections describe capabilities that were designed but never used (the product-id creation-date curve, active-listing negatives, per-item detail calls, stratified seller discovery, Depop-side candidate DVs, request budgets). The new PIPELINE.md at the same path covers only the shipped mechanism and links here for the rest. |

### vision_geometry/ additions
The 2026-08-17 pass archived the geometry branch but left six helper modules
in `vision/` because `vision/pipeline.py` still imported them at module
level. On 2026-08-21 the live pipeline was trimmed to the semantics-only
path, so the helpers moved here too, none of them called on the live path:
| archived path | note |
|---|---|
| `vision_geometry/vision/{routing,pose,landmarks,maskops,monitor,geometry_common}.py` | image-mode routing, pose estimation, landmark math, mask operations, geometry-event logging, width-profile math |
| `vision_geometry/vision/pipeline_geometry_retired.py` | verbatim copy of the retired functions removed from `vision/pipeline.py` (`process_product`, `run_manifest`, both geometry branches, `model_versions`) and `schema.attach_geometry`. Reference only; resurrecting it means restoring the sibling modules to `vision/`. |

Cache fingerprints were verified unchanged by the trim (they hash config
values only; `vision/config.py` was not touched): params `789d3732dfae`,
`siglip_embed` `3058ed7a7aa3`, `siglip_text` `6f3551b3f02d` before and
after.

### bestseller_panel_v1/ additions
| archived path | note |
|---|---|
| `bestseller_panel_v1/dependent_variables/retail_bestsellers/test_parsers.py`, `capture_samples/` (git-ignored) | the v1 panel's parser test harness and bestseller-era fixtures. Broken since 2026-08-17 (reads the archived `wave2_check_results.csv`) and exercises only the retired panel's parsing; the live fixtures are `test_gender_parsers.py` + `gender_capture_samples/`. `parsers.py` itself stays live (imported by `gender_parsers.py`). |

## Deferred code tidy-ups (still not done, low value)
- `parsers.py`: unreachable `parse_generic` branches shadowed by REGISTRY.
- `dataset/common.py` / `parsers.py`: legacy `Pacer.failed()/ok()` API.
- `vision/schema.py` still carries `GEOM_NAN_FIELDS` and the geometry
  columns in `base_row`; deliberate, the parquet schema of already-written
  rows must not fork.
