# vision/patterns/ — pattern-prevalence pipeline (polka-dot trend)

A sibling of the baggy-denim geometry pipeline, sharing its semantic layer and
disk cache but doing **no geometry**. Surface pattern is fully visible in any
product photo, so the whole measurement is a FashionSigLIP zero-shot softmax
over a closed pattern vocabulary. The trend variable is the **share of
products classified as polka-dot**, tracked *within each source over time*.

Input: `dataset/out/cv_manifest.jsonl` (same manifest as the baggy pipeline).
Output: per-image rows in `vision_data/patterns/rows/pattern_rows.parquet`,
analyzed entirely separately from the baggy rows.

## Why it does not touch the baggy pipeline

- Its vocabulary lives in `patterns/pattern_banks_v1.json`, **not** in
  `vision/configs/term_banks_v1.json`. Adding a category to that shared file
  would bump its `vocab_version`, invalidating the baggy `siglip_text` cache
  and changing baggy row provenance. This file is read only here.
- It reuses `vision.semantics` / `vision.cache` / `vision.routing` **without
  modifying them**. `semantics.classify(emb, banks=<pattern bank>)` already
  softmaxes within one category and returns the top-1, its prob, and the full
  vector.
- The one shared piece of state is the **image-embedding cache**, keyed by
  model id only (not vocab). That is a pure win: any image the baggy pipeline
  already embedded is classified here for free, and vice-versa.

## Stage map

```
manifest product
  └─ for each downloaded image:
       semantics.embed_image        FashionSigLIP embedding (SHARED cache)
       semantics.classify(banks=…)  softmax over the 11 pattern terms
       routing.classify_image       presentation_mode (optional; for QA /
                                    excluding detail crops from the trend)
     -> one row/image: pattern_top1, pattern_prob, FULL pattern_vector,
        target_prob, is_target_image, FULL embedding, provenance
  analysis  aggregate images -> product (mean|max vector) -> is_target;
            per (source, period): target_share + every pattern's share
  validate  title weak labels (polka vs other-named-pattern) -> per-source
            AUC / precision / recall  (acceptance gate, mirrors baggy §3.6)
```

## Commands

```bash
python3 -m vision.patterns.tests.test_patterns          # model-free logic suite
python3 -m vision.patterns.cli banks                    # show vocab + fingerprint
python3 -m vision.patterns.cli run   [--limit N] [--source revolve] [--out P]
python3 -m vision.patterns.cli trend --rows <P> [--period M|Q] [--aggregate mean|max]
python3 -m vision.patterns.cli validate --rows <P>
```

Run from the repo root (`fashion_predictor/`). The `run` step needs
`torch + open_clip_torch` and the FashionSigLIP checkpoint (same deps as
`vision`); everything else is pure pandas/numpy.

## Design invariants (do not regress)

- **Store the full pattern vector and full embedding on every row.** The trend
  target (`config.TARGET_TERM`), the probability floor, and the aggregation
  policy are all re-tunable downstream with zero re-inference; only a *vocab*
  change (new terms) needs re-running the model — and even then embeddings are
  cached, so it is cheap.
- **Rows are per-image; product aggregation lives in `analysis`.** Keeping
  every image lets the trend exclude detail crops (which over-state pattern
  prevalence) or switch mean/max weighting without re-running anything.
- **Relative distribution, not absolute level.** SigLIP's per-term bias is a
  source-invariant offset; trust each source's share *moving over time*, never
  cross-source absolute comparisons. Never mix sources in one share.
- **Reject a source, never impute.** A source whose title-weak-label AUC is
  poor (or whose labeled support is thin) must not enter the trend — same rule
  as the baggy §3.6 gate.
- **Version discipline.** Any change to terms/template/threshold/aggregation
  bumps `pattern_vocab_version` and `PATTERN_PIPELINE_VERSION`; mixed-version
  series are not comparable. Every row carries both plus the SigLIP id.

## Data-coverage caveat (2026-08)

Images are downloaded only for the sampler's subset. Current coverage is
skewed: revolve ~2.8k products, adidas ~0.9k, then long-tail, and **no depop
images yet**. The pipeline is source-agnostic and runs today on what exists,
but a meaningful polka-dot trend — especially the depop resale distribution —
needs the `dataset/` sampler to pull more images first. That is a `dataset/`
task, upstream of this package.
```
