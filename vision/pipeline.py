"""Per-product orchestration: the semantics-only path.

`_semantics_only_row` is the single live entry point: one FashionSigLIP pass
per image (embedding + per-category softmax vectors), no routing, no
geometry. Callers: `dependent variables/retail_bestsellers/sem_gender_loop.py`
(retail wall images) and `dataset/sem_pre2020_pass.py` (Depop pre-2020
top-up); the original full Depop pass used the same function.

The geometry orchestration this module originally carried (image routing,
flat-lay and on-model branches, `process_product`, `run_manifest`) was
retired: it did not feed the final report. It is preserved verbatim in
`_archive/vision_geometry/vision/pipeline_geometry_retired.py` alongside the
modules it calls. Cache fingerprints are unaffected by that move: they hash
config values only (see config.stage_fingerprint), and config.py is
unchanged.
"""

from . import cache, config, reasons, schema, semantics


def _semantics_for(image_path, bbox, product):
    """Two-phase: resolve the garment type first (category_hint > garment noun
    mined from title/description > siglip garment_type), then score only the
    attribute categories that apply to that type. Inapplicable categories are
    absent from `sem` and land as null in the row. -> (embedding, sem, gtype)."""
    emb = semantics.embed_image(image_path, bbox=bbox)
    gtype = semantics.resolve_garment_type(
        product.get("category_hint"),
        semantics.classify(emb, only={"garment_type"}),
        title=product.get("title"), description=product.get("description"),
        listed_type=product.get("garment_type_listed"),
        listed_zone=product.get("garment_zone_listed"))
    sem = semantics.classify(emb, garment_type=gtype)
    return emb, sem, gtype


def _semantics_only_row(product, image_path, mode):
    row = schema.base_row(product, image_path, cache.image_hash(image_path),
                          mode, "none")
    emb, sem, gtype = _semantics_for(image_path, None, product)
    schema.attach_semantics(row, emb, sem, gtype)
    row["reject_reason"] = reasons.UNUSABLE_PRESENTATION
    return schema.finalize_row(row, {"siglip": semantics.model_id()})
