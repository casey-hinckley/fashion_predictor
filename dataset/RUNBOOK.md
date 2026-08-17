# Dataset Harvest Runbook (initial test runs)

Goal: ~5k observations per month per side, packaged for the CV pipeline.
IV = Depop sold items (sold-date timestamped). DV = retail bestseller-wall
product-observations (capture-date timestamped). One unified schema; the CV
manifest matches the CV spec §0 exactly.

## The three runs (in order)

| script | what | duration | network |
|---|---|---|---|
| `retail_harvest.py` | all ~5,900 archived wall captures → `out/observations_retail.jsonl` | ~6–8 h | web.archive.org only |
| `depop_harvest.py` | sold catalogs for 197 seed sellers → `out/observations_depop.jsonl` | hours (item-count dependent) | depop.com via Playwright |
| `sample_and_package.py` | sample 5k/mo/side → download images for the SAMPLE only → `cv_manifest.jsonl` + `observations.duckdb` | ~2–6 h (image count) | wayback + depop CDN |

Launch (survives closing this session):
```bash
cd dataset
nohup caffeinate -i python3 retail_harvest.py >> retail_run.log 2>&1 & echo $! > retail.pid
nohup caffeinate -i python3 depop_harvest.py  >> depop_run.log  2>&1 & echo $! > depop.pid
```

## Monitoring
- `cat dataset/retail_status.txt` / `depop_status.txt` / `package_status.txt`
  — one line, overwritten each step, with a timestamp. Stale >10 min while
  the machine is awake = stuck. `DONE` / `HALTED: <why>` / `STOPPED` are
  terminal.
- `tail -f dataset/*_run.log` for the live feed.

## Stopping / resuming
- **Kill switch:** `touch dataset/STOP` — every run exits cleanly at its next
  step. Remove the file before relaunching.
- Everything checkpoints (per capture / per seller / per image). Relaunching
  any script resumes; completed work never re-runs. Same sampling seed →
  identical sample.

## Laptop-closed behavior
- `caffeinate -i` prevents idle sleep while **plugged in with the lid open**.
- Lid closed on battery: macOS sleeps; runs PAUSE and resume on wake —
  harmless (checkpoints), just slower wall-clock.
- True lid-closed running: keep it on power and either leave the lid open or
  `sudo pmset -a disablesleep 1` (revert with `0`).

## IP-ban protections (why the office keeps its access)
- **Single worker + jittered pacing** everywhere (retail ~2.4s, depop ~2.5s
  with a 2× slower probe phase for the first 5 sellers).
- **Block-signal circuit breaker:** any 403/429 → cooloffs of 60s → 5min →
  15min; a third consecutive block **HALTS the run** (status shows why).
  We never grind a blocking host.
- **Transient-failure breaker:** repeated timeouts → 10-min cooloff; three
  cycles → halt.
- **Daily request cap** on the Depop crawler (20k).
- **Proxy option (recommended for the full Depop run):**
  `DEPOP_PROXY=http://user:pass@host:port python3 depop_harvest.py`
  routes the whole browser session through the proxy — the local IP never
  touches Depop. Wayback bans are temporary and scoped to archive.org;
  Depop is the one worth proxying.
- Depop uses the verified Playwright+stealth in-page-fetch method (plain
  requests are TLS-fingerprint-blocked); dev observed zero 429s, but the
  probe phase re-verifies gently on every fresh run.

## Outputs → CV pipeline
- `out/observations_retail.jsonl` / `out/observations_depop.jsonl` — full
  harvests, one row per observation. Shared columns: side, source, obs_ts,
  obs_month, item_key, title, price, currency, image_url, date_precision.
  Retail adds wall/division/rank/price_compare/flags; depop adds product_id,
  seller_id, description, brand_id/category_id, sizes, status
  (PURCHASED|MARKED_AS_SOLD), image_urls[], bracket_low/high, crawl_date.
- `out/sampled_observations.jsonl` — the ≤5k/month/side analysis set.
- `out/cv_manifest.jsonl` — CV spec §0 rows: product_id, source,
  image_paths[] (LOCAL files: up to 4 photos per depop item, wall image per
  retail product), title, description, price, currency, first_seen_date
  (depop: id-curve listing estimate + provenance; retail: first Wayback
  capture of the product), snapshot_date, category_hint (retail
  wall|division; depop taxonomy category name).
- `out/observations.duckdb` — tables `observations` + `products` for the
  lead-lag analysis. Join key: item_key/product_id.
- `out/package_report.txt` — per side×month harvested vs sampled counts and
  image success rates. **Check this before trusting any month** — months
  under ~5k get everything harvested, not a sample.

## Known caveats baked into the data
- Depop sold dates: exact at every 100-item page boundary, interpolated
  between (bracket stored). Rows whose bracket spans one calendar month are
  month-safe; filter `date_precision` for stricter cuts.
- Depop price = listed price (offers invisible). Retail price gaps in some
  eras (adidas ~2021, Puma 2020–21, Lululemon) — price is a bonus field, the
  DV runs on attribute shares.
- Retail months before ~2022 won't reach 5k observations; the report shows
  exactly what each month yields. Depop month coverage depends on the seed
  sellers' history — if early months run thin, expand seller discovery
  (PIPELINE.md §7b) and rerun; checkpoints make it additive.
