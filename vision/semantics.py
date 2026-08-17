"""Semantic layer — Marqo-FashionSigLIP (both branches, runs first).

Two outputs per selected image:
  1. the raw image embedding (stored in full — future similarity/clustering
     work must never require re-running the model)
  2. zero-shot classification against the versioned term banks: per category,
     cosine sim against each term's text embedding, softmaxed WITHIN the
     category; store top-1, its prob, and the full probability vector.

Model deps (torch, open_clip) are imported lazily so the rest of the package
works without them installed.
"""

import re

import numpy as np

from . import cache, config

_STATE = {}      # memoized model handles


def model_id():
    return config.MODELS["siglip"]


def _load():
    if "model" in _STATE:
        return _STATE
    try:
        import open_clip
        import torch
    except ImportError as e:
        raise ImportError(
            "semantics needs torch + open-clip-torch: "
            "pip install torch open_clip_torch"
        ) from e
    model, _, preprocess = open_clip.create_model_and_transforms(model_id())
    model.eval()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = model.to(device)
    _STATE.update(
        model=model,
        preprocess=preprocess,
        tokenizer=open_clip.get_tokenizer(model_id()),
        torch=torch,
        device=device,
    )
    return _STATE


# ------------------------------------------------------------- embeddings

def embed_image(image_path, bbox=None, force=False):
    """Full FashionSigLIP image embedding (L2-normalized float32).

    bbox = (y0, y1, x0, x1) person/garment crop — improves everything
    downstream; None embeds the full frame. Cached by image hash + bbox."""
    ihash = cache.image_hash(image_path)
    key = f"{ihash}_{'full' if bbox is None else '_'.join(map(str, bbox))}"

    def compute():
        from PIL import Image
        st = _load()
        img = Image.open(image_path).convert("RGB")
        if bbox is not None:
            y0, y1, x0, x1 = bbox
            img = img.crop((x0, y0, x1, y1))
        with st["torch"].no_grad():
            x = st["preprocess"](img).unsqueeze(0).to(st["device"])
            v = st["model"].encode_image(x)
            v = v / v.norm(dim=-1, keepdim=True)
        return {"embedding":
                v.squeeze(0).float().cpu().numpy().astype(np.float32)}

    return cache.cached("siglip_embed", key, compute, force=force)["embedding"]


def embed_texts(prompts):
    """L2-normalized text embeddings, cached by prompt list."""
    import hashlib
    key = hashlib.sha256("\x1f".join(prompts).encode()).hexdigest()[:16]

    def compute():
        st = _load()
        with st["torch"].no_grad():
            toks = st["tokenizer"](prompts).to(st["device"])
            v = st["model"].encode_text(toks)
            v = v / v.norm(dim=-1, keepdim=True)
        return {"embeddings": v.float().cpu().numpy().astype(np.float32)}

    return cache.cached("siglip_text", key, compute)["embeddings"]


def _logit_scale():
    st = _load()
    with st["torch"].no_grad():
        return float(st["model"].logit_scale.exp())


def _softmax(x):
    x = x - np.max(x)
    e = np.exp(x)
    return e / e.sum()


# ------------------------------------------------------------- zero-shot

_UNSET = object()


def category_applies(spec, garment_type):
    """A category applies to a garment type if its applies_to is "all" or
    lists that type. garment_type None (unresolved) -> only "all" categories."""
    a = spec.get("applies_to", "all")
    return a == "all" or (garment_type is not None and garment_type in a)


def classify(embedding, banks=None, garment_type=_UNSET, only=None):
    """Zero-shot over term-bank categories. Returns
    {category: {"top1": term, "prob": float, "vector": float32[V]}}.

    garment_type gates which categories are scored (denim washes make no sense
    on a t-shirt): pass the resolved type to score only applicable categories,
    None to score only the universal ("all") ones, or omit to score every
    category (used to resolve the garment type itself, and by the pattern
    package with its own single-category bank). `only` restricts to an explicit
    set of category names regardless of applicability."""
    banks = banks or config.load_term_banks()
    scale = _logit_scale()
    out = {}
    for cat, spec in banks["categories"].items():
        if only is not None and cat not in only:
            continue
        if garment_type is not _UNSET and not category_applies(spec, garment_type):
            continue
        prompts = [spec["template"].format(term=t) for t in spec["terms"]]
        tvecs = embed_texts(prompts)
        probs = _softmax(scale * (tvecs @ np.asarray(embedding, dtype=np.float32)))
        top = int(np.argmax(probs))
        out[cat] = {
            "top1": spec["terms"][top],
            "prob": float(probs[top]),
            "vector": probs.astype(np.float32),
        }
    return out


def zero_shot_pick(image_path, prompt_map, bbox=None):
    """argmax over an ad-hoc {label: prompt} map (used by routing and the
    orientation fallback). Returns (label, prob)."""
    emb = embed_image(image_path, bbox=bbox)
    labels = list(prompt_map)
    tvecs = embed_texts([prompt_map[k] for k in labels])
    probs = _softmax(_logit_scale() * (tvecs @ emb))
    top = int(np.argmax(probs))
    return labels[top], float(probs[top])


# ------------------------------------------------- garment-type resolution

def _match(patterns, text):
    for pattern, gtype in patterns:
        if re.search(pattern, text, re.IGNORECASE):
            return gtype
    return None


def resolve_garment_type(category_hint, sem, title=None, description=None,
                         listed_type=None, listed_zone=None):
    """Priority: listed_type (seller-declared marketplace taxonomy leaf,
    depop garment_type_listed — structured ground truth, wins outright) >
    garment noun mined from the product TITLE > from the DESCRIPTION >
    retailer category_hint (coarse merchandising section) > siglip
    garment_type top-1 (if prob above threshold) > None.

    listed_zone (lower/upper/dress/nonbody) covers listings whose taxonomy
    names only a section ("Bottoms") — it can't name the type, but any
    candidate from a DIFFERENT body zone is vetoed and resolution falls
    through to the next source.

    Among the unlisted sources, the listing's own text names the specific
    product and is far more reliable than either the section it was scraped
    from or zero-shot on an image crop, so text leads and siglip (identifying
    the garment ourselves from the image) is a last resort. Required input to
    the retail mask stage (channel union) and to geometry-template routing."""
    S = config.SEMANTICS
    if listed_type:
        return listed_type
    zones = S["type_zones"]

    def zone_ok(t):
        return listed_zone is None or zones.get(t) == listed_zone

    for text in (title, description):
        if text and str(text).strip():
            hit = _match(S["garment_text_patterns"], str(text))
            if hit and zone_ok(hit):
                return hit
    if category_hint:
        hit = _match(S["category_hint_patterns"], str(category_hint))
        if hit and zone_ok(hit):
            return hit
    gt = sem.get("garment_type") if sem else None
    if gt and gt["prob"] >= S["garment_type_prob_min"] and zone_ok(gt["top1"]):
        return gt["top1"]
    return None


def is_lower_body(garment_type):
    return garment_type in config.SEMANTICS["lower_body_types"]
