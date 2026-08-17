# vision/ — garment-attribute CV pipeline

Converts scraped product images into structured attribute rows (parquet) with
an identical schema for the **Depop flat-lay branch** and the **retailer
on-model branch**, so downstream lead-lag analysis can compare resale and
retail series directly. Base trend: baggy denim; the semantic layer and
schema are garment-agnostic.

Input: `dataset/out/cv_manifest.jsonl` (produced by
`dataset/sample_and_package.py`, §0 schema — one JSON object per product with
`image_paths`, `title`, `category_hint`, dates, …).

## Stage map

```
manifest product
  └─ routing.classify_image          every image: flat_lay | on_model | hanger
     (pose → siglip zero-shot)         | detail_crop | other. Never assume
                                       source implies mode.
  ├─ FLAT-LAY branch (per product: best flat_lay image)
  │    depop_mask.mask_stage         rembg → clean (largest CC, close, fill)
  │    depop_geometry.geometry_stage PCA straighten (+90° retry for splayed
  │                                  lays) → run-count scan (crotch/hem/rise)
  │                                  → per-leg PERPENDICULAR width profile
  │                                  → gates
  ├─ ON-MODEL branch (per product: best-pose image, §3.1 selection)
  │    pose.detect                   MediaPipe (indices in landmarks.py ONLY)
  │    retail_parse.parse_stage      person-crop → SegFormer/SCHP → channel
  │                                  union ON LOGITS pre-argmax → mask +
  │                                  unknown(bag/scarf) + parse_confidence
  │    retail_geometry.geometry_stage hip→knee→ankle polyline axes, normal
  │                                  ray widths, shoulder-hip normalization,
  │                                  t_hem, gates
  ├─ semantics.embed_image/classify  FashionSigLIP embedding (stored FULL) +
  │                                  zero-shot over configs/term_banks_v1.json
  └─ schema / pipeline               §4 row, parquet; monitor.py logs every
                                     geometry accept/reject stratified by
                                     (source, month, silhouette)
```

Every stage caches to `vision_data/cache/<stage>/<params_fp>/<image_hash>` —
re-running a downstream stage never re-runs upstream ones, and any change to
thresholds/vocab/checkpoints (via `config.params_fingerprint`) auto-invalidates.

## Commands

```bash
python3 -m vision.tests.test_synthetic          # pure-geometry suite, no models
python3 -m vision.cli route  --limit 100        # presentation-mode counts
python3 -m vision.cli depop  --limit 200        # milestone 2: flat-lay eval
python3 -m vision.cli run    [--limit N]        # full run -> vision_data/rows/
python3 -m vision.cli validate --rows vision_data/rows/rows.parquet --plots
python3 -m vision.cli report                    # rejection-rate monitoring
```

Run from the repo root (`fashion_predictor/`). Install: `pip install -r
vision/requirements.txt` (core numpy/scipy/pillow/pandas suffice for tests).

## Design invariants (do not regress these)

- **Store the full 24-point width profile and full embedding on every row.**
  The bagginess projection (config.BAGGINESS, v1 = mean normalized width over
  t ≥ 0.15) will change; rows must never need re-parsing when it does.
- **Channel union happens on logits, before argmax**, upsampled to crop
  resolution first (`retail_parse.union_mask`). ATR's pants↔skirt confusion
  rises with the trend variable; garment type is decided by category hint +
  FashionSigLIP, not the parser.
- **Widths are measured perpendicular to the leg axis** in both branches —
  horizontal widths overestimate by 1/cos θ, worst at the hem, exactly where
  the baggy signal lives.
- **Retail normalization is body-derived** (shoulder→hip-midpoint), never a
  garment length. Depop normalizes by garment hip width (`scale_ref` column
  records which).
- **Reject, never impute.** Machine-readable reason codes in `reasons.py`;
  every accept/reject is logged stratified because rejection is non-random
  and correlated with bagginess (worn shots, closed leg gaps).
- **Landmark indices live only in `landmarks.py`** (MediaPipe 33 vs COCO-17);
  left/right are the subject's sides — the crossed-legs gate compares
  x-orders, which is mirror-safe.
- Cross-source standardization happens downstream per (source, branch) —
  never baked into rows. Rows carry `pipeline_version` + all checkpoint ids.

## Acceptance test (§3.6 — not optional)

`vision.cli validate` computes, per retailer, the AUC of the geometric
bagginess score separating wide-leg/baggy vs skinny/slim **title** labels
(regexes in `validate_retail.FIT_PATTERNS`). Poor separation ⇒ that
retailer's series must not enter the analysis. Rerun on every
`PIPELINE_VERSION` bump. Secondary: SigLIP-silhouette↔geometry Spearman and
the parser-vs-SigLIP garment-type disagreement log (`vision_data/logs/`).

## Model backends & upgrade paths

| Stage | Default | Upgrade / alternative |
|---|---|---|
| Flat-lay mask | rembg `isnet-general-use` | SAM ViT-B, center +/corner − prompts (stub in `depop_mask.py`) |
| Pose | MediaPipe Pose | RTMPose COCO-17 (stub in `pose.py`) |
| Parsing | SegFormer-B2 `mattmdjaga/segformer_b2_clothes` (pip-installable) | SCHP-ATR (spec default; needs the SCHP repo — stub in `retail_parse.py`) |
| Semantics | `Marqo/marqo-fashionSigLIP` | — |

Both parse backends use the ATR 18-class layout (`config.ATR_CLASSES`).

## Build order status (§5)

1. ✅ term banks + zero-shot module (cached) — awaiting model install to run
2. ⬜ depop branch on 200 hand-checked flat lays + crotch/hem overlays
3. ⬜ retailer branch on one retailer + §3.6 validation
4. ⬜ second retailer (new code must be adapters/config only)
5. ✅ monitoring plumbing (`monitor.py`, `cli report`) — dashboards later

Out of scope by design: per-retailer vision models, upper-body geometry,
imputation of rejected rows.
