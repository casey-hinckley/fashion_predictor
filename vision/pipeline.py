"""Per-product orchestration.

LIVE PATH (2026-08): `_semantics_only_row` — SigLIP embedding + per-category
softmax vectors, no routing, no geometry. This is what sem_gender_loop.py and
dataset/sem_pre2020_pass.py call.

RETIRED PATH: `process_product` (route every image, run the flat-lay or
on-model geometry branch, emit §4 rows). Its geometry modules were archived
to _archive/vision_geometry/ on 2026-08-17, so process_product will raise on
its lazy imports; the module-level imports below are kept only so the live
path and cached fingerprints stay stable.

A product can legitimately yield BOTH a flat_lay row and an on_model row
(Depop products routinely mix modes across their photos — never assume the
source implies the mode). Products with no geometry-capable image still get
a semantics-only row (geometry_valid=False, reason recorded).
"""

import os

import numpy as np

from . import (cache, config, maskops, monitor, pose, reasons, routing,
               schema, semantics)

# parser class -> compatible resolved garment types (disagreement monitor)
_PARSER_CLASS_TYPES = {
    "pants": {"jeans", "trousers", "shorts"},
    "skirt": {"skirt"},
    "dress": {"dress"},
    "upper-clothes": {"t-shirt", "shirt", "hoodie", "jacket", "coat",
                      "sweater"},
}


def model_versions(branch):
    from . import depop_mask, retail_parse
    mv = {"siglip": semantics.model_id(),
          "params_fingerprint": config.params_fingerprint()}
    if branch == "flat_lay":
        mv["mask"] = depop_mask.model_id()
    elif branch == "on_model":
        mv["pose"] = pose.model_id()
        mv["parse"] = retail_parse.model_id()
    return mv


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


def _flat_lay_row(product, image_paths):
    """Depop-branch row: among flat_lay images, prefer candidates with a
    plausible mask area, take the first with valid geometry; if all reject,
    keep the first candidate's rejected result (reason preserved).

    Fast path: when the listing TEXT already names a non-lower-body garment
    (text resolution outranks siglip anyway), geometry could never attach —
    so skip the per-candidate rembg masking + geometry entirely and mask only
    the primary image for the embedding bbox. rembg dominates depop wall time."""
    from . import depop_geometry, depop_mask
    text_gtype = semantics.resolve_garment_type(
        product.get("category_hint"), None,
        title=product.get("title"), description=product.get("description"),
        listed_type=product.get("garment_type_listed"),
        listed_zone=product.get("garment_zone_listed"))
    if text_gtype and not semantics.is_lower_body(text_gtype):
        p = image_paths[0]
        m = depop_mask.mask_stage(p)
        bbox = maskops.mask_bbox(m["mask"], pad_frac=0.05)
        emb, sem, gtype = _semantics_for(p, bbox, product)
        row = schema.base_row(product, p, cache.image_hash(p),
                              "flat_lay", "flat_lay")
        schema.attach_semantics(row, emb, sem, gtype)
        row["geometry_valid"] = False
        row["reject_reason"] = reasons.NOT_LOWER_BODY
        monitor.log_geometry_event(
            product, "flat_lay", False, row["reject_reason"],
            silhouette_top1=row.get("sem_silhouette_top1"))
        return schema.finalize_row(row, model_versions("flat_lay"))

    lo, hi = config.GEOMETRY["mask_area_bounds"]
    candidates = []
    for p in image_paths:
        m = depop_mask.mask_stage(p)
        plausible = lo <= m["area_frac"] <= hi
        candidates.append((not plausible, abs(m["area_frac"] - 0.35), p, m))
    candidates.sort(key=lambda c: c[:2])

    chosen = None
    for _, _, p, m in candidates:
        geom = depop_geometry.geometry_stage(p)
        if chosen is None:
            chosen = (p, m, geom)
        if geom["ok"]:
            chosen = (p, m, geom)
            break
    p, m, geom = chosen
    ihash = cache.image_hash(p)

    bbox = maskops.mask_bbox(m["mask"], pad_frac=0.05)
    emb, sem, gtype = _semantics_for(p, bbox, product)

    row = schema.base_row(product, p, ihash, "flat_lay", "flat_lay")
    schema.attach_semantics(row, emb, sem, gtype)
    if not semantics.is_lower_body(gtype):
        row["geometry_valid"] = False
        row["reject_reason"] = reasons.NOT_LOWER_BODY
    else:
        schema.attach_geometry(row, geom, scale_ref="garment_hip")
    monitor.log_geometry_event(
        product, "flat_lay", row["geometry_valid"], row["reject_reason"],
        silhouette_top1=row.get("sem_silhouette_top1"))
    return schema.finalize_row(row, model_versions("flat_lay"))


def _on_model_row(product, image_paths):
    from . import retail_geometry, retail_parse, retail_select
    sel = retail_select.select_best_image(image_paths)
    if sel["image_path"] is None:
        # semantics-only row on the least-bad candidate
        p = image_paths[0]
        row = schema.base_row(product, p, cache.image_hash(p),
                              "on_model", "on_model")
        emb, sem, gtype = _semantics_for(p, None, product)
        schema.attach_semantics(row, emb, sem, gtype)
        row["reject_reason"] = reasons.NO_USABLE_POSE_IMAGE
        monitor.log_geometry_event(
            product, "on_model", False, row["reject_reason"],
            silhouette_top1=row.get("sem_silhouette_top1"))
        return schema.finalize_row(row, model_versions("on_model"))

    p = sel["image_path"]
    ihash = cache.image_hash(p)
    bbox = pose.person_bbox(sel["landmarks"], sel["size"])
    emb, sem, gtype = _semantics_for(p, bbox, product)

    row = schema.base_row(product, p, ihash, "on_model", "on_model")
    schema.attach_semantics(row, emb, sem, gtype)
    if not semantics.is_lower_body(gtype) or gtype not in config.CHANNEL_GROUPS:
        row["reject_reason"] = reasons.NOT_LOWER_BODY
    else:
        geom = retail_geometry.geometry_stage(p, gtype)
        schema.attach_geometry(
            row, geom,
            scale_ref=geom.get("scale_ref") or "shoulder_hip_midpoint")
        parsed = retail_parse.parse_stage(p, gtype)
        top_class = parsed.get("parser_top_class")
        if top_class and gtype not in _PARSER_CLASS_TYPES.get(top_class, set()):
            monitor.log_disagreement(product, "parser_vs_siglip_garment_type",
                                     top_class, gtype)
    monitor.log_geometry_event(
        product, "on_model", row["geometry_valid"], row["reject_reason"],
        silhouette_top1=row.get("sem_silhouette_top1"))
    return schema.finalize_row(row, model_versions("on_model"))


def _semantics_only_row(product, image_path, mode):
    row = schema.base_row(product, image_path, cache.image_hash(image_path),
                          mode, "none")
    emb, sem, gtype = _semantics_for(image_path, None, product)
    schema.attach_semantics(row, emb, sem, gtype)
    row["reject_reason"] = reasons.UNUSABLE_PRESENTATION
    return schema.finalize_row(row, {"siglip": semantics.model_id()})


def process_product(product):
    """-> list of §4 rows (0-2 geometry rows + at most 1 semantics-only
    fallback row)."""
    paths = [p for p in product.get("image_paths", []) if os.path.exists(p)]
    if not paths:
        return []
    by_mode = routing.route_product_images(paths)
    rows = []
    if by_mode.get("flat_lay"):
        rows.append(_flat_lay_row(product, by_mode["flat_lay"]))
    if by_mode.get("on_model"):
        rows.append(_on_model_row(product, by_mode["on_model"]))
    if not rows:
        # hanger / detail_crop / other only: semantics, no geometry
        mode, imgs = next(iter(by_mode.items()))
        rows.append(_semantics_only_row(product, imgs[0], mode))
    return rows


def iter_manifest(path=None):
    import json
    path = path or config.MANIFEST_DEFAULT
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def run_manifest(manifest_path=None, out_path=None, limit=None,
                 progress=True):
    """End-to-end over the packaged manifest -> parquet. Per-product errors
    are recorded and skipped, never fatal to the run."""
    config.ensure_dirs()
    rows, errors = [], []
    for i, product in enumerate(iter_manifest(manifest_path)):
        if limit is not None and i >= limit:
            break
        try:
            rows.extend(process_product(product))
        except Exception as e:              # noqa: BLE001 — long batch runs
            errors.append({"product_id": product.get("product_id"),
                           "error": f"{type(e).__name__}: {e}"})
        if progress and (i + 1) % 25 == 0:
            print(f"  {i + 1} products, {len(rows)} rows, "
                  f"{len(errors)} errors")
    out_path = out_path or os.path.join(config.ROWS_DIR, "rows.parquet")
    if rows:
        schema.write_parquet(rows, out_path)
    return {"rows": len(rows), "errors": errors, "out_path": out_path}
