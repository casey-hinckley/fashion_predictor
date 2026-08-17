"""Depop branch §2.1 — garment-vs-background segmentation for flat lays.

Type-agnostic background removal, not garment classification. Default backend
rembg (isnet-general-use / u2net); if edge quality is insufficient on eval
images, switch config to SAM (ViT-B) prompted with a center-of-mass positive
point + corner negative points.
"""

import numpy as np

from . import cache, config, maskops

_STATE = {}


def model_id():
    b = config.MODELS["depop_mask_backend"]
    if b == "rembg":
        return f"rembg:{config.MODELS['rembg_model']}"
    return f"sam:{config.MODELS['sam_checkpoint']}"


def _rembg_session():
    if "rembg" in _STATE:
        return _STATE["rembg"]
    try:
        from rembg import new_session
    except ImportError as e:
        raise ImportError("depop mask needs rembg: pip install rembg") from e
    _STATE["rembg"] = new_session(config.MODELS["rembg_model"])
    return _STATE["rembg"]


def _sam():
    """SamModel + processor, memoized. transformers is already a dep (the
    retail parser uses it), so no extra install; weights auto-download."""
    if "sam" in _STATE:
        return _STATE["sam"]
    try:
        import torch
        from transformers import SamModel, SamProcessor
    except ImportError as e:
        raise ImportError("SAM backend needs transformers + torch: "
                          "pip install torch transformers") from e
    ckpt = config.MODELS["sam_checkpoint"]
    # CPU on purpose: SAM's internal positional encoding uses float64, which
    # MPS cannot convert ("Cannot convert a MPS Tensor to float64"). The mask
    # stage is cached per image, so the one-time CPU cost is amortized.
    device = "cpu"
    _STATE["sam"] = {
        "torch": torch,
        "proc": SamProcessor.from_pretrained(ckpt),
        "model": SamModel.from_pretrained(ckpt).to(device).eval(),
        "device": device,
    }
    return _STATE["sam"]


def _sam_prompt(w, h):
    """Positive points down the garment's likely body (upper-centre, where a
    flat-lay bottom is solid for every cut — the lower centre can fall in the
    open leg gap of wide/baggy pants, exactly the cuts we must not drop) plus
    four corner negatives for the background."""
    pos = [[w * 0.5, h * 0.30], [w * 0.5, h * 0.45]]
    neg = [[w * 0.03, h * 0.03], [w * 0.97, h * 0.03],
           [w * 0.03, h * 0.97], [w * 0.97, h * 0.97]]
    pts = [pos + neg]                       # one image, N points
    labels = [[1] * len(pos) + [0] * len(neg)]
    return pts, labels


def _sam_mask(img):
    """Prompted SAM segmentation -> the highest-IoU-score mask (bool HxW)."""
    st = _sam()
    torch = st["torch"]
    w, h = img.size
    points, labels = _sam_prompt(w, h)
    inputs = st["proc"](img, input_points=points, input_labels=labels,
                        return_tensors="pt").to(st["device"])
    with torch.no_grad():
        out = st["model"](**inputs)
    masks = st["proc"].image_processor.post_process_masks(
        out.pred_masks.cpu(), inputs["original_sizes"].cpu(),
        inputs["reshaped_input_sizes"].cpu())[0][0]   # (n_masks, H, W) bool
    scores = out.iou_scores.cpu()[0][0]               # (n_masks,)
    return np.asarray(masks[int(torch.argmax(scores))], dtype=bool)


def compute_mask(image_path):
    """Raw binary garment mask (pre-cleanup)."""
    backend = config.MODELS["depop_mask_backend"]
    from PIL import Image
    img = Image.open(image_path).convert("RGB")
    if backend == "rembg":
        from rembg import remove
        out = remove(img, session=_rembg_session(), only_mask=True)
        return np.asarray(out) > 127
    if backend == "sam":
        return _sam_mask(img)
    raise ValueError(f"unknown depop mask backend {backend!r}")


def _cleaned(raw):
    m = maskops.clean_mask(
        raw, close_kernel_frac=config.GEOMETRY["close_kernel_frac"])
    return m, (float(m.mean()) if m.size else 0.0)


def mask_stage(image_path, force=False):
    """Cached cleaned mask: largest CC -> close (~1% min dim) -> fill holes.
    -> {"mask": bool HxW, "area_frac": float, "backend_used": str}

    Cascade: if the primary backend is rembg and its cleaned area is
    implausible (the light-on-light failure collapses it toward 0) and
    mask_fallback_sam is on, retry once with SAM and keep it only if SAM's
    area is plausible. This confines SAM's cost to the failures, which skew
    light/wide/baggy — the very cut the study must not systematically drop."""
    ihash = cache.image_hash(image_path)

    def run():
        backend = config.MODELS["depop_mask_backend"]
        mask, area = _cleaned(compute_mask(image_path))
        used = backend
        lo, hi = config.GEOMETRY["mask_area_bounds"]
        if (backend == "rembg" and config.MODELS["mask_fallback_sam"]
                and not (lo <= area <= hi)):
            from PIL import Image
            sam_mask, sam_area = _cleaned(
                _sam_mask(Image.open(image_path).convert("RGB")))
            if lo <= sam_area <= hi:
                mask, area, used = sam_mask, sam_area, "sam_fallback"
        return {"mask": mask, "area_frac": area, "backend_used": used}

    return cache.cached("depop_mask", ihash, run, force=force)
