# Runbook: the live pipeline

How to (re)run every stage of the resale-to-retail trend lead study, in
order. What each stage is and why it exists is in the per-directory docs
([../README.md](../README.md) is the map:
[../depop/seller_match/PIPELINE.md](../depop/seller_match/PIPELINE.md),
[../dependent variables/retail_bestsellers/README.md](../dependent%20variables/retail_bestsellers/README.md),
[../vision/README.md](../vision/README.md),
[../analysis/README.md](../analysis/README.md)); this file is only the
operational side: which script, from where, what it reads and writes, how to
watch it.

Everything runs from the repo root. Two interpreters are in play:

| Interpreter | Has | Use for |
|---|---|---|
| system `python3` | playwright, playwright_stealth, duckdb, requests | harvesters, joins, image pulls (stages 1a-1d, 2a-2e) |
| `.venv-vision/bin/python` | torch, open_clip, pyarrow, pandas | anything touching the model or parquet rows (1e, 2f, all of `analysis/`) |

```bash
cd fashion_predictor
VPY=.venv-vision/bin/python
```

Every long-running script follows the same ops contract (`dataset/common.py`
and the equivalents inside the DV scripts):

- **Checkpoints** per unit of work (seller, capture, image). Relaunching
  resumes; completed work never re-runs.
- **Status heartbeat**: a one-line `*_status.txt` next to the script,
  overwritten each step with a timestamp. Stale for more than 10 minutes
  while the machine is awake means stuck. `DONE`, `HALTED: <why>`,
  `STOPPED`, `BANNED` are terminal.
- **Kill switch**: `touch dataset/STOP` (or the `STOP` file the DV script
  names in its header). Every run exits cleanly at its next step. Remove the
  file before relaunching.
- **Block breaker**: any 403/429 on the host you actually connect to triggers
  escalating cooloffs (60s, 5m, 15m); a third consecutive block halts the
  run. Dead upstream CDNs are skipped, never grind, never halt.
- Launch pattern for anything that takes hours:
  `nohup caffeinate -i python3 <script> >> <name>_run.log 2>&1 &`

**Verify output distributions, not just ops metrics.** After any harvest,
histogram the dates in the output before trusting it (the 2026-07 Depop crawl
looked perfect on rows/blocks while every sold date was crawl-time garbage).
And never trust a `*_done.txt` checkpoint without confirming the data file it
protects still exists with a plausible row count.

---

## 1. Independent variable: Depop sold items

| # | Script | Reads | Writes | Notes |
|---|---|---|---|---|
| 1a | `dataset/depop_harvest.py` | `depop/seller_match/sellers.json` (197 seed ids) | `dataset/out/observations_depop.jsonl`, `out/depop_taxonomy.json`, ckpt `out/depop_done.txt`, status `dataset/depop_status.txt` | Playwright + stealth session, in-page `fetch()` of the sold endpoint, cursor decoded to sold date. ~2.5 h for the full seed set. `DEPOP_PROXY=http://...` routes the browser through a proxy. **No sold-date floor by default**; `DEPOP_MIN_SOLD_TS=<epoch>` reinstates one for experiments only. |
| 1b | `dataset/join_depop_gender.py` | `out/depop_categories_v1.json` (Depop category tree, fetched once through the stealth session), the observations file, the manifest | rewrites `observations_depop.jsonl` and `cv_manifest.jsonl` in place; rebuilds `out/observations.duckdb` | Adds `gender`, `category_path`, `garment_type_listed`, `garment_zone_listed`. Idempotent. |
| 1c | `dataset/pull_images_fast.py depop` | `observations_depop.jsonl` | `dataset/images/depop/<pid>/<j>.jpg`, `out/cv_manifest.jsonl`, status `dataset/pull_images_status.txt` | 16 workers against `media-photos.depop.com` (robust CDN, ~25 img/s). `DEPOP_IMGS` = photos per item (default 2). The `retail` / `both` modes belong to the retired bestseller panel; do not use them. |
| 1d | `dataset/join_depop_dates.py` | observations + manifest | patches sold dates onto manifest rows by `product_id`, rebuilds the duckdb | Pure metadata merge, no re-download. Only needed if 1c ran against a stale observations file. Idempotent. |
| 1e | semantics pass | manifest + images | `vision_data/rows/sem_pass/*.parquet` | The full Depop pass was run once via the original semantics loop; the top-up for pre-2020 items is `dataset/pull_pre2020_images.py <pids.txt>` then `dataset/sem_pre2020_pass.py` (reads `out/cv_manifest_pre2020_missing.jsonl`, writes `sem_pass/rows_pre2020.parquet`). Both idempotent. |

Checks after 1a: `wc -l dataset/out/observations_depop.jsonl` should be
about 174k; the per-seller log line prints each seller's sold-date span, and
the by-year table in `depop/seller_match/PIPELINE.md` is the reference
distribution.

Sold dates are exact at every 100-item page boundary and interpolated between
(bracket stored as `bracket_low/high`, `date_precision` = `exact` |
`interpolated`). Rows whose bracket sits inside one calendar month are
month-safe regardless.

---

## 2. Dependent variable: retail gender walls

All scripts live in `dependent variables/retail_bestsellers/` and write to its
`out/`. Run them from the repo root, quoting the path. **Wayback tolerates one
request stream at a time**: never run a CDX probe and a page fetch in
parallel, keep 4-5 s between requests, back off 120 s on a connection refusal.

| # | Script | Reads | Writes | Notes |
|---|---|---|---|---|
| 2a | `gender_probe2.py` | candidate URLs in the script | `gender_probe_results.csv`, `gender_probe_discovery.txt` | One-shot CDX density probe. Done; re-run only when adding a retailer. |
| 2b | `fetch_gender_samples.py` | the `SOURCES` map | `gender_capture_samples/*.html` (git-ignored) | Per-era HTML samples used to develop the parsers. `test_gender_parsers.py` scores the parsers against them. |
| 2c | `harvest_gender_walls.py` | `gender_parsers.SOURCES` (30 labels; 28 across 9 retailers yield rows, Aeropostale's two do not) | `captures_gender/<label>.txt` (CDX listing, tracked), `out/gender_walls_products.jsonl`, `out/gender_walls_captures.jsonl`, `out/gender_walls_misses.jsonl`, ckpt `out/gender_walls_done.txt`, status `gender_harvest_status.txt` | Three checkpointed stages: CDX listing, plan (2 captures per source-month, prefer 200s, spread), fetch raw `id_` snapshot + parse. Per-source consecutive-failure breaker. |
| 2d | `fetch_gender_images.py` | `out/gender_walls_products.jsonl` | `dataset/images/retail_gender/<retailer>/<sha1>.jpg`, `out/gender_images_map.jsonl`, status `gender_images_status.txt` | Live retailer CDNs, multi-threaded (keeps web.archive.org free for 2c). Misses recorded as `ok=false`, never dropped. |
| 2e | `fetch_cdx_exact_ts.py`, `build_wb_queue.py`, `wayback_image_fallback_mt.py` | the map's `ok=false` rows, `out/wb_image_inventory.txt`, `out/wb_exact_ts.jsonl` | `out/wb_queue.txt`, appends recoveries to `gender_images_map.jsonl`, status `gender_wbfallback_status.txt` | Wayback `im_` retry for images the live CDN no longer serves. Only queues URLs the CDX inventory proves are archived. Four workers behind a global ban gate. **Frozen 2026-08-17**: the wall image set is fixed at the 39,863 images the CV pass measured on 2026-08-13; 63 later recoveries were deleted and marked `ok=false, frozen=...` in the map. Do not relaunch unless you intend to re-measure and rerun the whole analysis chain. |
| 2f | `sem_gender_loop.py` | images on disk + `gender_walls_products.jsonl` | `vision_data/rows/gender_sem/shard_*.parquet`, `out/gender_sem_errors.jsonl`, status `gender_sem_status.txt` | Semantics-only SigLIP pass, one row per unique image. Loops while 2d is running; exits after a final pass once `gender_images_status.txt` says complete. 39,863 rows as of 2026-08-13; the image map agrees exactly (39,865 ok = 39,863 rows + 2 non-image files logged in `gender_sem_errors.jsonl`). |

`parsers.py` (the hardened card machinery from the original wall parsers) is
imported by `gender_parsers.py`; keep both. `test_gender_parsers.py` +
the git-ignored `gender_capture_samples/` (from `fetch_gender_samples.py`)
are the parser fixtures.

---

## 3. Measurement and analysis chain

All in `analysis/`, run as `$VPY analysis/<script>.py` from the repo root.
Each script reads the previous one's output; the file names are hard-coded at
the top of each script.

| # | Script | Reads | Writes |
|---|---|---|---|
| 3a | `cv_consistency.py` | `vision_data/rows/full_run/` | stdout: per-category within-product kappa. The 8-category universe (kappa >= 0.40) is fixed from this. |
| 3b | `build_gender_walls_series.py` | `vision_data/rows/gender_sem/`, `vision_data/rows/{sem_pass,full_run}/`, `dataset/out/cv_manifest.jsonl`, `out/gender_walls_products.jsonl`, `vision/configs/term_banks_v1.json` | `data/gender_walls_20260813.json` (116 months, 2017-01 on) |
| 3c | `trend_episodes.py` | `data/gender_walls_20260813.json` | `data/trend_episodes_20260813_ext2017.csv`, `figs/trend_episodes_top30_ext2017.png` |
| 3d | `lead_lag.py` | the episodes CSV | `data/lead_pairs_ext2017.csv`, `figs/lead_gaps_ext2017.png` |
| 3e | `audit_pairs.py` | episodes, pairs, series | `data/pair_audit_20260813.csv` |
| 3f | `pair_null.py` | episodes (imports `trend_episodes`) | stdout: co-occurrence permutation null |
| 3g | `raw_onset.py` | series, episodes, audit, and `data/trend_episodes_20260813.csv` | stdout: profile-free onset dating on the unmatched frame (for the record; never quotable) and on the matched window (both venues from 2020-01, `ONSET_MATCH_FROM`; the corroboration row quoted in the report), raw-dated null, decomposition |
| 3h | `trigger_backtest.py` | series, episodes, pairs, audit | `data/trigger_backtest_20260819.csv`, `data/trigger_fires_20260819.csv`, `figs/trigger_frontier.png`: the confirmed-to-start lead (analysis/README.md §9): causal trigger on the Depop series swept over confirmation length k, lead remaining to the retail start, and precision (share of fires on moves retail followed) |

**Two frames, one switch.** `trend_episodes.py`, `lead_lag.py` and
`pair_null.py` read `EPISODES_FRAME` (default `ext2017`):

| `EPISODES_FRAME` | Series | Baseline | Rule | Episodes | Pairs | Used for |
|---|---|---|---|---|---|---|
| `ext2017` | `gender_walls_20260813.json` (2017-01 on) | depop 2017-19 / retail 2020-22 | single baseline profile | 153 (`trend_episodes_20260813_ext2017.csv`) | 23 (`lead_pairs_ext2017.csv`) | claim 1 co-occurrence (score p=.033, count p=.012), the audit, the episode inventory (analysis/README.md §3, §6, §7) |
| `window2020` | `gender_walls_20260812.json` (2020-01 on) | 2020-22 both venues | dual-profile union (neither single profile passes calibration) | 180 (`trend_episodes_20260813.csv`) | 28 (`lead_pairs_20260813.csv`) | claim 2 ordering headline (median +10.5, 19/9, permutation p=.027), the only frame whose null is centred (analysis/README.md §5, §8) |

Both frames were regenerated on 2026-08-17. The window2020 files matched the
frozen ones byte-for-byte. The ext2017 series was then rebuilt on all 39,863
CV rows (the shipped 08-13 build had missed one 413-row shard written that
night) and the chain rerun on 2026-08-18 (153 episodes, 23 pairs, 13
measurable after audit, co-occurrence p=.033/.012, matched raw onset +9).
The headline frame was unaffected.
`raw_onset.py` reads both episode tables (the 2020-window one
as `OLD`) and needs no switch. `gender_walls_20260812.json` is the
2020-start build of the series builder; regenerating it would mean setting
`START = "2020-01"` and the old output name in `build_gender_walls_series.py`,
which is why it is kept as a file.

**Dashboard.** `dashboards/gender_walls_dashboard.html` is
`gender_walls_dashboard.template.html` with the series JSON substituted for
the `__DATA__` token. It currently inlines the 2020-start
`gender_walls_20260812.json`; to refresh it, substitute
`gender_walls_20260813.json` and check the month axis handles 116 months.

---

## 4. Disk

Nothing under `dataset/out/`, `dataset/images/`, `vision_data/{cache,rows,
models,logs}/` or `dependent variables/retail_bestsellers/out/` is committed.
The live chain needs, in round numbers: Depop images 1 GB, wall images 3 GB,
`siglip_embed` cache 2.4 GB, live parquet rows 1 GB, observation and manifest
files 0.7 GB. Everything else on disk belongs to retired branches (see
`_archive/README.md`). `common.check_disk()` halts image pulls below 15 GB
free.
