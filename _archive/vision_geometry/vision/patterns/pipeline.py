"""Manifest -> per-image pattern rows -> parquet.

For each product in ``cv_manifest.jsonl``: classify every downloaded image
(pattern softmax + optional presentation mode), emit one row per image. No
geometry, no image selection — pattern is visible in every photo, and keeping
all images lets analysis weight or filter them (e.g. drop detail crops)
without re-inference.

Reuses ``vision.pipeline.iter_manifest`` for reading. Per-product errors are
recorded and skipped, never fatal.
"""

import os

from .. import cache, pipeline as vpipeline
from . import config, detect, schema


def _presentation_mode(image_path):
    if not config.DETECT["record_presentation_mode"]:
        return None
    try:
        from .. import routing
        return routing.classify_image(image_path)["mode"]
    except Exception:                       # noqa: BLE001 — mode is optional
        return None


def process_product(product, bank=None):
    """-> list of per-image rows (one per existing image path)."""
    bank = bank or config.load_bank()
    rows = []
    for p in product.get("image_paths", []) or []:
        if not os.path.exists(p):
            continue
        det = detect.classify_image(p, bank=bank)
        rows.append(schema.image_row(
            product, p, cache.image_hash(p), det,
            _presentation_mode(p), bank=bank))
    return rows


def run_manifest(manifest_path=None, out_path=None, limit=None, sources=None,
                 progress=True):
    """End-to-end over the packaged manifest -> parquet.

    ``sources`` optionally restricts to a set/list of source slugs (e.g.
    {"revolve"}) — useful while image coverage is uneven across retailers."""
    config.ensure_dirs()
    bank = config.load_bank()
    src_filter = set(sources) if sources else None
    rows, errors, n_products = [], [], 0
    for i, product in enumerate(vpipeline.iter_manifest(manifest_path)):
        if limit is not None and n_products >= limit:
            break
        if src_filter and product.get("source") not in src_filter:
            continue
        if not any(os.path.exists(p)
                   for p in product.get("image_paths", []) or []):
            continue                        # no downloaded images: skip silently
        n_products += 1
        try:
            rows.extend(process_product(product, bank=bank))
        except Exception as e:              # noqa: BLE001 — long batch runs
            errors.append({"product_id": product.get("product_id"),
                           "error": f"{type(e).__name__}: {e}"})
        if progress and n_products % 100 == 0:
            print(f"  {n_products} products, {len(rows)} rows, "
                  f"{len(errors)} errors")
    out_path = out_path or os.path.join(config.ROWS_DIR, "pattern_rows.parquet")
    if rows:
        schema.write_parquet(rows, out_path)
    return {"rows": len(rows), "products": n_products, "errors": errors,
            "out_path": out_path}
