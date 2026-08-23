# vision/ : attribute measurement (FashionSigLIP semantics)

Turns a product image into a row of garment-attribute probabilities, with an
identical schema for Depop sold items and retail wall images, so the two
venues can be compared as monthly shares. Both venues are read by the same
model with the same vocabulary: nothing in the study depends on how a seller
or a retailer described a product.

What ships is the **semantics-only path**: one pass of
`Marqo/marqo-fashionSigLIP` (via `open_clip`) per unique image, no pose, no
masks, no geometry. The package originally also carried a geometry branch
(flat-lay and on-model width profiles for a pants-bagginess score); it was
retired in August 2026 because the semantic measurement is what the analysis
uses, and it now lives in `_archive/vision_geometry/` (see
`_archive/README.md` for what it was and why it was dropped).

## Live path

```
image path
  └─ pipeline._semantics_only_row(...)
       schema.base_row            product / image identity, source, dates
       semantics.embed_image      FashionSigLIP image embedding, L2-normalized,
                                  stored in FULL on the row (cached)
       semantics.resolve_garment_type
                                  listed taxonomy type is authoritative
                                  (Depop category tree, join_depop_gender.py);
                                  else title/description mining; else the
                                  garment_type bank's zero-shot top-1
       semantics.classify         per category in configs/term_banks_v1.json:
                                  cosine vs each term's text embedding,
                                  softmax WITHIN the category -> top-1 term,
                                  its probability, and the full vector.
                                  Only categories whose applies_to matches the
                                  resolved garment type are scored.
       schema.attach_semantics / finalize_row -> parquet row
```

Two design points matter downstream:

- **The full probability vector and the full embedding are stored on every
  row**, so the target term, the threshold and the aggregation are all
  re-tunable from stored data; nothing downstream ever needs the model
  again.
- **Garment-type gating**: a category is only scored where it makes sense
  (silhouette on pants and shorts, wash on jeans, collar on jackets, coats
  and shirts). Inapplicable categories are present-but-null on the row, so
  "not applicable" is distinguishable from "not computed".

Callers:

| Entry point | Images | Rows |
|---|---|---|
| `dependent variables/retail_bestsellers/sem_gender_loop.py` | retail wall images (`dataset/images/retail_gender/`) | `vision_data/rows/gender_sem/` |
| `dataset/sem_pre2020_pass.py` | Depop pre-2020 top-up | `vision_data/rows/sem_pass/rows_pre2020.parquet` |
| the original Depop pass (same function) | Depop images | `vision_data/rows/sem_pass/`, `vision_data/rows/full_run/` |

`analysis/build_gender_walls_series.py` reads those parquet trees and turns
them into soft shares (mean softmax probability per term); see
`analysis/README.md`.

## Vocabulary

`configs/term_banks_v1.json`, `vocab_version` v3: 16 categories, each with an
`applies_to` gate (`all` or a list of garment types). The analysis uses 8 of
them, 61 terms:

| Category | Scored on | Terms |
|---|---|---|
| pattern | all clothing | a solid color, stripes, plaid, a floral print, polka dots, a graphic print, camouflage, an animal print, colorblocking, tie-dye, paisley |
| fabric | all clothing | denim, cotton, knit fabric, leather, fleece, silk, linen, corduroy, nylon, wool, velvet |
| era_style | all clothing | y2k, 90s, vintage, workwear, minimal, streetwear |
| silhouette | jeans, trousers, shorts, leggings | skinny, slim, straight, bootcut, flared, wide leg, baggy, relaxed, barrel, cargo |
| detail | jeans, trousers, shorts, skirt | cargo pockets, carpenter loops, embroidered, patchwork, plain, pleated |
| rise | jeans, trousers, shorts, skirt | low rise, mid rise, high rise |
| wash_texture | jeans | light wash, medium wash, dark wash, black, raw, acid wash, stone wash, distressed, ripped, clean |
| collar | jacket, coat, shirt | collared shirt, lapel collar, hooded top, collarless top |

The other 8 categories are excluded on stated grounds. **Color** is excluded
by design: many products are offered in several colorways and the
photographed one is arbitrary. Six categories are excluded by the
within-product consistency gate in `analysis/cv_consistency.py` (top-1
agreement across multiple photos of the same item, measured as kappa, below
0.40): fit 0.19, hem_length 0.19, closure 0.24, neckline 0.25, top_length
0.25, sleeve_length 0.38. `garment_type` is used only for resolution and
gating, never as a series.

Do not edit the term list in place: `analysis/build_gender_walls_series.py`
asserts that the stored vector order matches the bank order per category
before aggregating, and every cached row carries the vector in bank order.

## Modules

| Module | Role |
|---|---|
| `config.py` | paths, model ids, `SEMANTICS` params, `PIPELINE_VERSION`, params fingerprints (a fingerprint change invalidates caches, so treat edits here as re-inference) |
| `cache.py` | disk cache keyed `(stage, image_hash, params_fp)` under `vision_data/cache/<stage>/`; the live stages are `siglip_embed` and `siglip_text` |
| `semantics.py` | model load (`open_clip`, MPS), embedding, softmax classification, garment-type resolution |
| `schema.py` | row construction and parquet writing. The geometry columns in `base_row` stay even though nothing fills them: every existing row carries them and the parquet schema must not fork |
| `pipeline.py` | `_semantics_only_row`, the single live entry point |
| `reasons.py` | reason-code constants (only `UNUSABLE_PRESENTATION` reaches live rows) |

The retired geometry orchestration (`process_product`, image routing, both
geometry branches, `attach_geometry`) is preserved verbatim in
`_archive/vision_geometry/vision/pipeline_geometry_retired.py` alongside the
modules it calls. Cache fingerprints hash config values only, so the move
does not invalidate any cache.

## Environment

`.venv-vision/` (not committed, pinned in `requirements.txt`): numpy,
pillow, pandas, pyarrow, torch, open_clip_torch, matplotlib for the analysis
figures. Runs on Apple MPS at roughly 30 images/s.
