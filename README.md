# fashion_predictor

Research pipeline for the **Resale-to-Retail Trend Lead Study**: does a garment
trend show up in secondhand resale before it shows up in mainstream retail,
and if so, by how many months?

The finished report is the project overview (exported here as
[OVERVIEW.html](OVERVIEW.html)). This repository holds everything behind it:
the harvesters, the computer-vision measurement, the trend detector, and the
statistics. The report states results; the markdown files in this repo state
exactly how each result was produced, close to the code that produced it.
[METHODS.md](METHODS.md) is the complete methodology in one file, condensing
the per-directory docs linked below.

The question is tested as two separately evaluated claims, plus a backtest:
**co-occurrence** (23 matched trend pairs against a chance baseline of 15.6,
p = 0.012 on the count, p = 0.033 on the strength-weighted score),
**timing** (resale first by a median 10.5 months start-to-start on the
shared 2020-onward window, 19 of 28 pairs resale-first, p = 0.027), and a
real-time confirmation backtest (a ten-month confirmation rule reaches 76%
precision with a median 5 months of usable lead remaining). Interpretation
and discussion are in the report; the docs here state the mechanics and the
numbers.

## The design in one pass

1. **Independent variable: what sold on resale.** 174,249 sold items from 152
   long-lived Depop seller shops, each with its sale date recovered (Depop
   never displays one) and a gender label from Depop's own category tree.
   Sellers were seeded from Wayback-archived Depop product pages; the full
   sold catalogs came from Depop's shop API through a stealth browser
   session; the sale date is decoded from the API's paging cursor.
   How: [depop/seller_match/PIPELINE.md](depop/seller_match/PIPELINE.md) and
   [dataset/RUNBOOK.md](dataset/RUNBOOK.md) section 1.

2. **Dependent variable: what retail put forward.** 135,090 product
   observations parsed from 2,632 Wayback captures of nine retailers' mens
   and womens shop walls sorted by "featured" (Abercrombie, American Eagle,
   Nike, Hollister, H&M, adidas, Zumiez, Zara, Free People), at most two
   captures per retailer, gender and month, usable from 2020 on. Retailers do
   not publish sales, so the featured wall stands in: it is what the retailer
   carried and chose to push.
   How: [dependent variables/retail_bestsellers/README.md](dependent%20variables/retail_bestsellers/README.md).

3. **One measurement for both venues.** Every product image runs once through
   FashionSigLIP, a fashion-tuned image-text model. Per image the pipeline
   stores the full embedding and, per attribute category, a softmax
   probability vector over the category's terms. After a consistency gate, 8
   categories and 61 terms survive (patterns, fabrics, era styles, pants
   silhouettes, details, rise, jean washes, collars).
   How: [vision/README.md](vision/README.md).

4. **Monthly share series.** For each term, gender and venue: the mean softmax
   probability across that month's items (a "soft share"). Retail is an
   equal-weight average across retailers, with coverage floors that leave a
   thin month null rather than guessed. Result: two monthly lines per term
   and gender, resale from 2017, retail from 2020.

5. **Trend episodes, pairing, and the tests.** A trend episode is at least 15
   consecutive months clearly above (or below) the series' own seasonal norm,
   scaled to its own noise. Episodes are paired across venues (same term,
   gender, direction, overlapping runs), audited against raw yearly levels,
   and tested against 1,000 label-shuffled null runs. A backtest then replays
   the data as a live observer would have seen it to measure how much lead
   survives real-time confirmation.
   How: [analysis/README.md](analysis/README.md), which also maps every
   number in the report to the script and data file it comes from.

## Repository map

| Path | What lives there |
|---|---|
| [depop/seller_match/](depop/seller_match/) | How the 197 seed sellers were found and the sold-date cursor was verified; the seed and evidence JSONs the harvest consumes |
| [dataset/](dataset/) | Depop harvest, gender and date joins, image pulls, the pre-2020 semantics top-up, shared ops harness; [RUNBOOK.md](dataset/RUNBOOK.md) is the operational how-to-run for every stage of the whole study |
| [dependent variables/retail_bestsellers/](dependent%20variables/retail_bestsellers/) | Retail gender-wall harvest: CDX probe, per-retailer parsers, capture planner, image fetch with Wayback fallback, semantics loop |
| [vision/](vision/) | FashionSigLIP semantics: term banks, embedding, per-category softmax, stage cache, row schema |
| [analysis/](analysis/) | Series builder, consistency gate, trend-episode detector, pairing, audit, permutation nulls, raw-onset check, trigger backtest, dashboard, figures |
| [_archive/](_archive/) | Everything built and not used in the final report, moved not deleted, each entry with what it was for and why it was dropped. See [_archive/README.md](_archive/README.md) |
| [OVERVIEW.html](OVERVIEW.html) | Export of the project overview report |

## What was tried and not used

The study went through several designs before the one above. All of that
work is preserved under [_archive/](_archive/) with per-entry explanations:
a 19-retailer mixed-gender bestseller panel (no gender label, thin pre-2025
composition), a Shopify shelf/flow dependent variable (lead test came out
null, survivorship correction never closed), a geometry branch of the vision
package that measured pants bagginess from width profiles (the semantic
measurement covered the analysis needs without it), gen-1 Depop crawlers,
out-of-scope venue experiments (Poshmark, StockX, TikTok), and the
superseded in-repo methods report that this distributed documentation
replaced.

## Data is not in this repo

The pipeline produces tens of gigabytes of images, embedding caches and bulk
observation files. None of it is committed:

- `dataset/images/` (Depop item photos, retail wall images)
- `vision_data/cache/`, `vision_data/rows/`, `vision_data/models/`
- `dataset/out/` and `dependent variables/retail_bestsellers/out/`
  observation, manifest and checkpoint files (several exceed GitHub's 100 MB
  per-file limit)
- Logs, pidfiles and run-status files

What is committed: all code, all documentation, the dashboard and figures,
and the small derived series files under [analysis/data/](analysis/data/)
that the analysis scripts and the dashboard read. Those series files are
sufficient to reproduce every number in the report without any image or
model work; see [analysis/README.md](analysis/README.md).

## Environment

Two interpreters (see the [RUNBOOK](dataset/RUNBOOK.md)): the system
`python3` runs the harvesters and joins (playwright, playwright-stealth,
duckdb, requests); the local `.venv-vision/` (not committed, pinned in
[vision/requirements.txt](vision/requirements.txt)) runs anything that
touches the model or the parquet rows, including all of `analysis/`.
