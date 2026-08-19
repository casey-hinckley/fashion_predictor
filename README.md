# fashion_predictor

Research pipeline for the **Resale-to-Retail Trend Lead Study**: does a garment
trend show up in secondhand resale demand before it shows up in mainstream
retail, and if so, by how many months?

The design builds two independent monthly time series of the same garment
attributes, measured by the same computer-vision model, on two venues:

| | Independent variable | Dependent variable |
|---|---|---|
| Venue | Depop sold listings | Mainstream retailers' mens/womens shop walls |
| Measures | Resale demand (an item sold) | Retail assortment and placement |
| Timestamp | Sold date, recovered per item | Wayback capture date, exact |

Everything is compared as a monthly share, so the two venues never need a common
price, size, or product identity.

## Start here

- [PROJECT_REPORT.md](PROJECT_REPORT.md) is the full writeup: question, both
  variables, the CV pipeline, the detector, and the results.
- [dataset/RUNBOOK.md](dataset/RUNBOOK.md) is the operational side: every live
  script in order, what it reads and writes, how to watch and stop it.
- [depop/seller_match/PIPELINE.md](depop/seller_match/PIPELINE.md) is the
  design doc for the Depop side (how sold items and their dates are recovered).
- [vision/README.md](vision/README.md) describes the attribute measurement.

## Layout

| Path | What lives there |
|---|---|
| [dataset/](dataset/) | Depop harvest, gender and date joins, image pull, semantics top-up, shared ops harness (`common.py`) |
| [depop/](depop/) | Depop seed extraction and design doc: archived product pages to numeric seller ids |
| [dependent variables/retail_bestsellers/](dependent%20variables/retail_bestsellers/) | Retail gender-wall DV: CDX probe, per-retailer parsers, Wayback harvest, image fetch and fallback, semantics loop |
| [vision/](vision/) | FashionSigLIP semantics: term banks, embedding and per-category softmax, stage cache, row schema |
| [analysis/](analysis/) | Series builder, trend-episode detector, lead-lag pairing, audit, permutation nulls, raw-onset dating, the gender-walls dashboard and figures |
| [_archive/](_archive/) | Retired work kept for provenance: the 19-retailer bestseller panel, the Shopify shelf/flow DV, the geometry/baggy CV branch, gen-1 crawlers, out-of-scope venue experiments, superseded docs. Nothing in it is imported by the live code. See its README for what each thing was and why it was dropped. |

## Data is not in this repo

The pipeline produces tens of gigabytes of images, embedding caches and bulk
observation files. None of it is committed. What stays out:

- `dataset/images/` (Depop item photos, retail wall images)
- `vision_data/cache/`, `vision_data/rows/`, `vision_data/models/`
- `dataset/out/` and `dependent variables/retail_bestsellers/out/`
  observation, manifest and checkpoint files (several exceed GitHub's 100 MB
  per-file limit)
- Logs, pidfiles and run-status files

What is committed: all code, all documentation, the dashboard and figures, and
the small derived series files under [analysis/data/](analysis/data/) that the
analysis scripts and the dashboard read.

## Environment

Two interpreters (see the RUNBOOK): the system `python3` runs the harvesters
and joins (playwright, playwright-stealth, duckdb, requests); the local
`.venv-vision/` (not committed, pinned in
[vision/requirements.txt](vision/requirements.txt)) runs anything that touches
the model or the parquet rows, including all of `analysis/`.
