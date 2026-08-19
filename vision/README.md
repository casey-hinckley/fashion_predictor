# vision/ — attribute measurement (FashionSigLIP semantics)

Turns a product image into a row of garment-attribute probabilities, with an
identical schema for Depop sold items and retail wall images so the two venues
can be compared as monthly shares. What ships is the **semantics-only path**:
one FashionSigLIP pass per image, no pose, no masks, no geometry.

The geometry branch this package originally grew around (flat-lay and
on-model width profiles for a baggy-denim score, plus the `patterns/`
polka-dot sibling) was retired in August 2026 and lives in
`_archive/vision_geometry/`. See PROJECT_REPORT.md §4 for why the semantic
measurement is the one the analysis uses.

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

Callers:

| Entry point | Images | Rows |
|---|---|---|
| `dependent variables/retail_bestsellers/sem_gender_loop.py` | retail wall images (`dataset/images/retail_gender/`) | `vision_data/rows/gender_sem/` |
| `dataset/sem_pre2020_pass.py` | Depop pre-2020 top-up | `vision_data/rows/sem_pass/rows_pre2020.parquet` |
| the original Depop pass (same function) | Depop images | `vision_data/rows/sem_pass/`, `vision_data/rows/full_run/` |

`analysis/build_gender_walls_series.py` reads those parquet trees and turns
them into soft shares (mean softmax probability per term), so nothing
downstream ever needs the model again: target term, threshold and
aggregation are all re-tunable from stored vectors.

## Vocabulary

`configs/term_banks_v1.json`, `vocab_version` v3: 16 categories, each with an
`applies_to` gate (`all` or a list of garment types). The analysis uses 8 of
them (pattern, fabric, era_style, silhouette, detail, rise, wash_texture,
collar; 61 terms). Color is excluded by design (colorway is arbitrary), and
six more are excluded by the within-product consistency gate in
`analysis/cv_consistency.py` (top-1 kappa < 0.40: fit, hem_length, closure,
neckline, top_length, sleeve_length). `garment_type` is used only for
resolution and gating, never as a series.

Do not edit the term list in place: `analysis/build_gender_walls_series.py`
asserts that the stored vector order matches the bank order per category
before aggregating, and every cached row carries the vector in bank order.

## Modules

| Module | Role on the live path |
|---|---|
| `config.py` | paths, model ids, `SEMANTICS` params, `PIPELINE_VERSION`, params fingerprints (fingerprint changes invalidate caches, so treat edits here as re-inference) |
| `cache.py` | disk cache keyed `(stage, image_hash, params_fp)` under `vision_data/cache/<stage>/`; the live stages are `siglip_embed` and `siglip_text` |
| `semantics.py` | model load (`open_clip`, MPS), embedding, softmax classification, garment-type resolution |
| `schema.py` | row construction and parquet writing |
| `pipeline.py` | `_semantics_only_row` (live). `process_product` is the retired geometry orchestration and will fail on its lazy imports now that those modules are archived |
| `reasons.py` | reason-code constants (only `UNUSABLE_PRESENTATION` reaches live rows) |
| `routing.py`, `pose.py`, `landmarks.py`, `maskops.py`, `monitor.py`, `geometry_common.py` | imported at module level by `pipeline.py` but never called on the live path; kept so imports and cache fingerprints stay stable. Their heavy dependencies (rtmlib, mediapipe) load lazily and are never touched by the semantics pass |

## Environment

`.venv-vision/` (not committed). `requirements.txt` still lists the geometry
stack; the semantics path needs only `numpy pillow pandas pyarrow torch
open_clip_torch` (plus `scipy`, which `maskops` imports at module load).
Runs on Apple MPS at roughly 30 images/s.
