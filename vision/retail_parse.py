"""Retail branch §3.3 — human parsing -> lower-garment mask.

Critical detail: the channel union happens ON LOGITS, BEFORE argmax, with the
logits bilinearly upsampled to crop resolution FIRST. ATR misclassifies
wide-leg pants as skirt precisely when the leg gap disappears — a failure
rate that rises with the trend variable — so pants/skirt/dress(/belt)
evidence is combined and garment type is deferred to FashionSigLIP + the
category hint, which already resolved it.

bag/scarf pixels are UNKNOWN, not background: the measurement stage
interpolates the silhouette boundary across them. Shoes are never unioned —
the pants/shoe boundary defines the hem.

Backends: SegFormer-B2 clothes checkpoint (pip-installable, implemented) and
SCHP-ATR (spec default, needs its own repo — stub with instructions). Both
use the ATR 18-class layout in config.ATR_CLASSES.
"""

import numpy as np

from . import cache, config, maskops, pose

_STATE = {}


def model_id():
    b = config.MODELS["parse_backend"]
    return (f"segformer:{config.MODELS['segformer_checkpoint']}"
            if b == "segformer" else "schp:atr")


def _load_segformer():
    if "seg" in _STATE:
        return _STATE["seg"]
    try:
        import torch
        from transformers import (AutoModelForSemanticSegmentation,
                                  SegformerImageProcessor)
    except ImportError as e:
        raise ImportError(
            "retail parse needs transformers + torch: "
            "pip install torch transformers") from e
    ckpt = config.MODELS["segformer_checkpoint"]
    _STATE["seg"] = {
        "torch": torch,
        "proc": SegformerImageProcessor.from_pretrained(ckpt),
        "model": AutoModelForSemanticSegmentation.from_pretrained(ckpt).eval(),
    }
    return _STATE["seg"]


def _logits(crop_rgb):
    """(K, h, w) float32 class logits at crop resolution (upsampled BEFORE
    any argmax — full-frame downsizing starves the garment of pixels, and
    argmax-then-upsample quantizes the boundary)."""
    backend = config.MODELS["parse_backend"]
    if backend == "segformer":
        st = _load_segformer()
        torch = st["torch"]
        with torch.no_grad():
            inputs = st["proc"](images=crop_rgb, return_tensors="pt")
            logits = st["model"](**inputs).logits          # (1, K, h/4, w/4)
            logits = torch.nn.functional.interpolate(
                logits, size=crop_rgb.shape[:2],
                mode="bilinear", align_corners=False)
        return logits.squeeze(0).float().numpy()
    if backend == "schp":
        raise NotImplementedError(
            "SCHP backend: run SCHP (ATR checkpoint) on the crop, return "
            "(18, h, w) logits at crop resolution; keep ATR class order.")
    raise ValueError(f"unknown parse backend {backend!r}")


def _logsumexp(a, axis=0):
    m = np.max(a, axis=axis, keepdims=True)
    return (m + np.log(np.sum(np.exp(a - m), axis=axis, keepdims=True))) \
        .squeeze(axis)


def union_mask(logits, garment_type):
    """Channel union on logits -> (mask, unknown, parse_confidence)."""
    group_names = config.CHANNEL_GROUPS[garment_type]
    idx = config.ATR_INDEX
    group = sorted(idx[n] for n in group_names)
    rest = sorted(i for n, i in idx.items() if n not in group_names)

    group_logit = _logsumexp(logits[group], axis=0)
    rest_logit = _logsumexp(logits[rest], axis=0)
    mask = group_logit > rest_logit

    # occluders are unknown, not background — measurement bridges across them
    argmax = np.argmax(logits, axis=0)
    occ = sorted(idx[n] for n in config.OCCLUDER_CLASSES)
    unknown = np.isin(argmax, occ) & ~mask

    # mean softmax prob of the group over the mask
    probs = np.exp(logits - logits.max(axis=0, keepdims=True))
    probs /= probs.sum(axis=0, keepdims=True)
    group_prob = probs[group].sum(axis=0)
    conf = float(group_prob[mask].mean()) if mask.any() else 0.0

    # majority PRE-union argmax class inside the mask, among garment classes
    # only — feeds the parser-vs-siglip disagreement monitor (§3.6)
    top_class = None
    if mask.any():
        garment_idx = [idx[n] for n in ("pants", "skirt", "dress",
                                        "upper-clothes")]
        inside = argmax[mask]
        counts = [(int((inside == i).sum()), i) for i in garment_idx]
        n, best = max(counts)
        if n > 0:
            top_class = config.ATR_CLASSES[best]
    return mask, unknown, conf, top_class


def parse_stage(image_path, garment_type, force=False):
    """Cached: crop to the person bbox (from pose) -> parse at native model
    resolution -> channel union -> cleanup -> paste back to full frame.

    -> {"mask", "unknown", "parse_confidence", "bbox"} (full-image coords)"""
    if garment_type not in config.CHANNEL_GROUPS:
        raise ValueError(f"no channel group for garment type {garment_type!r}")
    ihash = cache.image_hash(image_path)
    key = f"{ihash}_{garment_type}"

    def run():
        from PIL import Image
        img = np.asarray(Image.open(image_path).convert("RGB"))
        det = pose.detect(image_path)
        bbox = pose.person_bbox(det["landmarks"], det["size"]) \
            or (0, img.shape[0], 0, img.shape[1])
        y0, y1, x0, x1 = bbox
        crop = img[y0:y1, x0:x1]
        mask_c, unknown_c, conf, top_class = union_mask(_logits(crop),
                                                       garment_type)
        mask_c = maskops.clean_mask(
            mask_c, close_kernel_frac=config.GEOMETRY["close_kernel_frac"])
        mask = np.zeros(img.shape[:2], dtype=bool)
        unknown = np.zeros(img.shape[:2], dtype=bool)
        mask[y0:y1, x0:x1] = mask_c
        unknown[y0:y1, x0:x1] = unknown_c
        return {"mask": mask, "unknown": unknown, "parse_confidence": conf,
                "parser_top_class": top_class, "bbox": bbox}

    return cache.cached("retail_parse", key, run, force=force)
