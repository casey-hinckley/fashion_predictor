# Depop sold items: how the independent variable was recovered

The study's independent variable is a dated record of items that **sold** on
Depop. Depop exposes no way to browse sold items and strips dates from every
live surface, so the record had to be reconstructed. This document explains
the mechanism; the operating side (scripts, flags, checkpoints) is
[../../dataset/RUNBOOK.md](../../dataset/RUNBOOK.md) section 1.

**Shipped dataset: 174,249 sold rows across 152 live seller catalogs, sold
dates 2015-06 to 2026-07** (dense from 2018), each row carrying title, full
description, listed price, brand id, category id, sizes, sale status and up
to 8 image URLs, plus a gender label joined from Depop's category tree.

Rows by sold year (the reference distribution for any re-harvest check):

| 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 (part) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 11 | 845 | 4,294 | 9,055 | 13,839 | 22,603 | 19,705 | 21,635 | 23,367 | 21,357 | 24,295 | 13,154 |

## 1. Everything is keyed on numeric ids

`product_id` and `seller_id` are stable global integers. Usernames are not
stable (sellers rename freely) and are treated as display data only. All the
endpoints used accept the numeric id directly, so seller renames never break
recovery. This was verified on renamed shops: the old username 404s while
the numeric-id sold list still works.

## 2. Seed: archived product pages give seller ids

`extract_sellers.py` (one-shot) parsed roughly 30k Wayback-archived Depop
product pages for numeric seller ids, yielding **197 seed shops**
(`sellers.json`) that had demonstrably been active for years. At harvest
time 152 of them were still live; the rest were deleted or empty. The
archived pages themselves were bulk material from the gen-1 crawl and were
deleted from disk on 2026-08-17; `sellers.json` is the surviving derived
output and is all the harvest needs.

Because only long-lived shops can be seeded this way, the early years of the
dataset carry seller survivorship. The report lists this as a standing
limitation.

## 3. Spine: the shop API lists the full sold catalog

For each seller,
`webapi.depop.com/api/v2/shop/{seller_id}/filteredProducts/sold/?limit=100&offset_id={cursor}`
walks backward through the shop's entire sold history. Each item object
already carries every field the study needs (title, description, price,
brand_id, category_id, sizes, pictures, status), so no per-item detail call
is made.

## 4. The sold date comes from the paging cursor

The response's `meta.last_offset_id` cursor is base64 of
`productId|timestamp|index`, where the timestamp is the item's **sold or
marked-sold event**, and the list is sorted strictly descending by it.
Decoding the cursor therefore dates the catalog: exact at every 100-item
page boundary, bracketed to at most a 100-item window in between
(`bracket_low/high`, `date_precision` = `exact` | `interpolated`). Rows
whose bracket sits inside one calendar month are month-safe either way,
and months are all the analysis uses.

Verification (2026-07): cursor timestamps are unordered in product-id terms
(so they are not listing dates), a 2019-created item carried a 2020-11
timestamp, and four Wayback cross-checks bracketed correctly in both
directions (items on sale at capture sold strictly after it; items already
sold at capture sold before it).

## 5. Access mechanics

Plain `curl`/`requests` is TLS-fingerprint blocked (403). The harvest uses
one headless Playwright + `playwright-stealth` Chromium session that lands
on `depop.com` for cookies, then issues in-page `fetch()` calls. All
`transcend-cdn.com` requests are aborted (the consent script wraps
`window.fetch` and intermittently kills API calls), and every fetch is
retried, because a transient failure must never be read as end-of-list.
Pacing: single worker, 2.5s with jitter, escalating cooloffs on 403/429,
per-seller checkpoints, a daily request cap and a STOP-file kill switch.
Both full multi-day harvests completed with zero blocks.

## 6. Gender and garment type ride on the category tree

Depop's category tree (fetched once through the same session) is gendered at
the top level (Menswear, Womenswear, Kids). `dataset/join_depop_gender.py`
joins it on `category_id`, which yields the gender split (89,471 men /
71,828 women / 1,209 kids / 11,652 unlabeled), the category path, and the
seller-declared garment type that the vision layer treats as authoritative.

## Designed but not used

The full design doc explored more than shipped: a product-id to
creation-date curve (retired, never used downstream; its anchors survive in
`id_date_pairs.json`), active-listing negatives, per-item detail calls,
broader seller-discovery strata, and several Depop-side dependent variables
(price, time-to-sell, sell-through). None of it is part of the study; the
complete design doc with all of that reasoning is preserved at
[`_archive/docs/DEPOP_SOLD_PIPELINE_DESIGN.md`](../../_archive/docs/DEPOP_SOLD_PIPELINE_DESIGN.md).

## Files in this folder

| File | Role |
|---|---|
| `extract_sellers.py` | One-shot seed extraction from the archived pages (its input pages are deleted; kept as provenance) |
| `sellers.json` | The 197 seed sellers the harvest consumes |
| `match_results.json`, `verify_candidates.json` | Username to live-id verification runs |
| `product_detail_sample.json` | One full product-detail API example |
| `id_date_pairs.json` | Anchors of the retired creation-date curve, kept as evidence |

One-off probes from the verification work live in
`_archive/depop_gen1/seller_match/`.
