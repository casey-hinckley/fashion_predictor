"""Output row schema (§4) — identical for both branches, one row per
(product, selected image), written as parquet.

Rules enforced here:
- the full 24-point width profile and the full embedding are ALWAYS stored;
  the bagginess projection will change and rows must not need re-parsing
- cross-source standardization happens downstream per (source, branch) —
  never baked into the row
- every row carries pipeline_version + every model checkpoint used on it
"""

import json

import numpy as np

from . import config, geometry_common

GEOM_NAN_FIELDS = ("lr_disagreement", "hip_width_raw_px", "thigh_hip_ratio",
                   "knee_hip_ratio", "hem_hip_ratio", "hem_knee_ratio",
                   "rise", "bagginess_score")


def base_row(product, image_path, image_hash, presentation_mode, branch):
    row = {
        "product_id": str(product["product_id"]),
        "source": product["source"],
        "branch": branch,                       # "flat_lay" | "on_model"
        "image_path": image_path,
        "image_hash": image_hash,
        "presentation_mode": presentation_mode,
        "title": product.get("title"),
        "price": _to_float(product.get("price")),
        "currency": product.get("currency"),
        "first_seen_date": product.get("first_seen_date"),
        "snapshot_date": product.get("snapshot_date"),
        "category_hint": product.get("category_hint"),
        # semantics (filled by attach_semantics)
        "embedding": None,
        "garment_type_resolved": None,
        # geometry defaults: invalid until a branch fills them
        "geometry_valid": False,
        "reject_reason": None,
        "width_profile": None,
        "lr_disagreement": float("nan"),
        "hip_width_raw_px": float("nan"),
        "scale_ref": None,          # garment_hip | shoulder_hip_midpoint | hip_knee_femur
        "thigh_hip_ratio": float("nan"),
        "knee_hip_ratio": float("nan"),
        "hem_hip_ratio": float("nan"),
        "hem_knee_ratio": float("nan"),
        "rise": float("nan"),
        "t_hem": None,              # on_model only
        "parse_confidence": None,   # on_model only
        "bagginess_score": float("nan"),
        # provenance
        "pipeline_version": config.PIPELINE_VERSION,
        "model_versions": None,     # json str, set by finalize_row
    }
    return row


def attach_semantics(row, embedding, sem, garment_type_resolved):
    """Fixed schema: EVERY term-bank category becomes a column. Categories that
    don't apply to this garment type (absent from `sem`) are present-but-null,
    so rows are rectangular and "N/A" is distinguishable from "not computed"."""
    row["embedding"] = np.asarray(embedding, dtype=np.float32)
    row["garment_type_resolved"] = garment_type_resolved
    for cat in config.load_term_banks()["categories"]:
        r = sem.get(cat)
        row[f"sem_{cat}_top1"] = r["top1"] if r else None
        row[f"sem_{cat}_prob"] = r["prob"] if r else None
        row[f"sem_{cat}_vector"] = (np.asarray(r["vector"], dtype=np.float32)
                                    if r else None)
    return row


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


def finalize_row(row, model_versions):
    row["model_versions"] = json.dumps(model_versions, sort_keys=True)
    return row


def write_parquet(rows, path):
    """Vectors stored as list columns; requires pyarrow."""
    import pandas as pd
    df = pd.DataFrame(rows)
    for col in df.columns:
        if col == "embedding" or col.endswith("_vector") \
                or col == "width_profile":
            df[col] = df[col].map(
                lambda v: None if v is None else np.asarray(v, np.float32).tolist())
    df.to_parquet(path, index=False)
    return path


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")
