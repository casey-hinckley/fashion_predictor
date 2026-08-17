"""Pattern row schema — one row per (product, image), written as parquet.

Deliberately flat and geometry-free. Every row stores the FULL pattern
probability vector and the FULL image embedding, so the trend can be re-cut
for a different pattern, a different threshold, or a different aggregation
without ever re-running the model (same invariant the baggy schema enforces).

Product-level aggregation happens downstream in ``analysis`` — rows are raw
per-image observations, exactly like the baggy pipeline's per-image rows.
"""

import numpy as np

from .. import schema as vschema
from . import config

# columns holding vectors that write_parquet must listify
VECTOR_COLS = ("embedding", "pattern_vector")


def image_row(product, image_path, image_hash, det, presentation_mode,
              bank=None):
    """det = output of detect.classify_image."""
    bank = bank or config.load_bank()
    prov = config.provenance(bank)
    return {
        "product_id": str(product["product_id"]),
        "source": product["source"],
        "image_path": image_path,
        "image_hash": image_hash,
        "presentation_mode": presentation_mode,
        "title": product.get("title"),
        "price": _to_float(product.get("price")),
        "currency": product.get("currency"),
        "first_seen_date": product.get("first_seen_date"),
        "snapshot_date": product.get("snapshot_date"),
        "category_hint": product.get("category_hint"),
        # detection
        "pattern_top1": det["top1"],
        "pattern_prob": det["prob"],
        "pattern_vector": np.asarray(det["vector"], dtype=np.float32),
        "target_term": config.TARGET_TERM,
        "target_prob": det["target_prob"],
        "is_target_image": bool(det["is_target"]),
        "embedding": np.asarray(det["embedding"], dtype=np.float32),
        # provenance
        "pattern_pipeline_version": prov["pattern_pipeline_version"],
        "pattern_vocab_version": prov["pattern_vocab_version"],
        "pattern_terms": "|".join(prov["terms"]),
        "siglip": prov["siglip"],
    }


def write_parquet(rows, path):
    """Reuses the baggy pipeline's parquet writer (it listifies any column
    named 'embedding' or ending '_vector'); 'pattern_vector' qualifies."""
    return vschema.write_parquet(rows, path)


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")
