# _archive — superseded / out-of-scope material (moved 2026-08-04)

Nothing here is read by the production harvest or the running CV pipeline. Files
were **moved, not deleted** (repo has no git backup), so everything is fully
restorable by moving a path back to its original location (shown below).

Cleanup driven by `../METHODOLOGY_DATA_EXTRACTION.md` §7. Code-edit cleanups
(§7.4/§7.5) were intentionally **deferred** — the CV pipeline was mid-run over
`vision/` at archive time; do those in-place edits only after the run finishes.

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
| `depop_gen1/pages/` | `../depop/pages/` | 6.2 GB, 30,074 archived HTML pages — source for the two kept JSONs; re-crawl needed only if regenerating them |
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

## Deferred (NOT done — do after the CV run ends), from METHODOLOGY §7.4/§7.5
- `dataset/retail_harvest.py`: remove the inert `DEAD` set + orphan `captures/*.txt`.
- `parsers.py`: drop unreachable `parse_generic` branches shadowed by REGISTRY.
- `common.py`/`parsers.py`: remove legacy `Pacer.failed()/ok()` API.
- `vision/`: SCHP stub, dead `schema.GEOM_NAN_FIELDS`, legacy `basis="geometry"`,
  reconcile diverged `FIT_PATTERNS` between `cut_calibration.py` and `validate_retail.py`.
