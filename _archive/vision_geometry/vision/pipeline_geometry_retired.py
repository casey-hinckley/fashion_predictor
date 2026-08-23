"""RETIRED geometry orchestration, moved out of vision/pipeline.py 2026-08-21.

These are the functions that routed product images (routing.py), ran the
flat-lay branch (rembg mask via depop_mask + width-profile geometry via
depop_geometry) or the on-model branch (pose + SegFormer parse via
retail_select / retail_geometry / retail_parse), and attached geometry fields
to rows (attach_geometry, formerly in vision/schema.py). None of this fed the
final report: the analysis uses only the semantics-only path
(vision/pipeline._semantics_only_row). See _archive/README.md
("vision_geometry") for why the branch was retired.

REFERENCE ONLY, not runnable as-is: the sibling modules it imports live in
this same archive directory, so resurrecting it means restoring those files
to vision/, re-adding the module imports below, and moving attach_geometry
back into vision/schema.py.
"""

import os

import numpy as np

# formerly, in vision/pipeline.py:
#   from . import (cache, config, maskops, monitor, pose, reasons, routing,
#                  schema, semantics)

# ---------------------------------------------------------------------------
# formerly in vision/schema.py (needs: from . import geometry_common)
# ---------------------------------------------------------------------------

def attach_geometry(row, geom, scale_ref):
    """geom = output of flat_lay_geometry / on_model_geometry."""
    row["geometry_valid"] = bool(geom.get("ok"))
    row["reject_reason"] = geom.get("reject_reason")
    row["scale_ref"] = scale_ref
    if geom.get("width_profile") is not None:
        prof = np.asarray(geom["width_profile"], dtype=np.float32)
        row["width_profile"] = prof
        row["bagginess_score"] = geometry_common.bagginess_score(prof)
    for f in ("lr_disagreement", "hip_width_px", "thigh_hip_ratio",
              "knee_hip_ratio", "hem_hip_ratio", "hem_knee_ratio", "rise"):
        if f in geom and geom[f] is not None:
            row["hip_width_raw_px" if f == "hip_width_px" else f] = geom[f]
    for f in ("t_hem", "parse_confidence"):
        if geom.get(f) is not None:
            row[f] = geom[f]
    return row


# ---------------------------------------------------------------------------
# formerly in vision/pipeline.py
# ---------------------------------------------------------------------------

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
