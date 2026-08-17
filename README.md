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
  variables, the CV pipeline, and current findings.
- [METHODOLOGY_DATA_EXTRACTION.md](METHODOLOGY_DATA_EXTRACTION.md) documents how
  the data was obtained.
- [dataset/RUNBOOK.md](dataset/RUNBOOK.md) covers running the harvesters.

## Layout

| Path | What lives there |
|---|---|
| [dataset/](dataset/) | Harvesters and manifest builders for both venues (Depop sold catalogs, Shopify product feeds, retailer sitemaps, image pulls) |
| [depop/](depop/) | Depop seller-match pipeline: archived sellers to live profiles to full sold catalogs, plus date and gender recovery |
| [dependent variables/](dependent%20variables/) | Retailer bestseller and gendered-wall panel: Wayback capture harvest and per-retailer parsers |
| [vision/](vision/) | The CV framework: pose, landmarks, masking, geometry, semantics, routing, and the stage-cached pipeline |
| [analysis/](analysis/) | Series builders, lead-lag and trend-episode detectors, dashboards, and figures |
| [_archive/](_archive/) | Superseded or out-of-scope work kept for provenance (gen1 crawlers, TikTok/Poshmark/StockX experiments) |

## Data is not in this repo

The pipeline produces roughly 59 GB of raw images, embedding caches, model
weights, and bulk observation files. None of it is committed. What stays out:

- `dataset/images/` and all harvested listing photos (about 28 GB)
- `vision_data/cache/`, `vision_data/rows/`, `vision_data/models/` (about 18 GB)
- `dataset/out/` observation and manifest files, several of which exceed
  GitHub's 100 MB per-file limit
- `_archive/depop_gen1/pages/`, 30k raw HTML captures
- Logs, pidfiles, run-status files, and scraping session cookies

What is committed: all code, all documentation, the analysis dashboards and
figures, and the small derived series files under [analysis/data/](analysis/data/)
that those dashboards read.

## Environment

Python, with the CV stack pinned in [vision/requirements.txt](vision/requirements.txt).
The local virtualenv (`.venv-vision/`) is not committed.
