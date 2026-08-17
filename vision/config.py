"""Central config: paths, thresholds, model choices, channel groups.

Everything that affects a row's values lives here (or in the versioned vocab
file) and is folded into PIPELINE_VERSION. Bump PIPELINE_VERSION on any change
to thresholds, vocab, templates, or model checkpoints — mixed-version series
are not comparable downstream.
"""

import json
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VISION_DIR = os.path.dirname(os.path.abspath(__file__))

PIPELINE_VERSION = "0.4.3"   # 0.4.3: flat-lay fast path — text-resolved
                             #        non-bottoms skip candidate masking +
                             #        geometry; semantics embed the primary image.
                             # 0.4.2: title/description garment noun now leads
                             #        (text > category_hint > siglip).
                             # 0.4.1: garment type mined from title/description.
                             # 0.4.0: full per-garment semantic schema (vocab v3)
                             #        + garment-type-gated, present-but-null attrs.
                             # 0.3.1: waist-down path keys on shoulder CONFIDENCE
                             #        (rtmpose hallucinates low-conf shoulders on
                             #        headless crops), not mere presence.
                             # 0.3.0: recalibrated frontal band + shoulder-free
                             #        waist-down retail geometry (femur scale).
                             # 0.2.0: rtmpose pose backend (keeps waist-down crops)

# ---------------------------------------------------------------- paths
DATA_DIR = os.path.join(REPO_ROOT, "vision_data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
LOG_DIR = os.path.join(DATA_DIR, "logs")
ROWS_DIR = os.path.join(DATA_DIR, "rows")
REPORT_DIR = os.path.join(DATA_DIR, "reports")
MANIFEST_DEFAULT = os.path.join(REPO_ROOT, "dataset", "out", "cv_manifest.jsonl")

TERM_BANK_FILE = os.path.join(VISION_DIR, "configs", "term_banks_v1.json")

# ---------------------------------------------------------------- models
MODELS = {
    "siglip": "hf-hub:Marqo/marqo-fashionSigLIP",
    # rtmpose (top-down YOLOX+RTMPose, COCO-17) is head-independent, so it
    # keeps waist-down / headless product crops that BlazePose drops. mediapipe
    # stays available as a fallback backend.
    "pose_backend": "rtmpose",            # "rtmpose" | "mediapipe"
    "rtmpose_mode": "balanced",           # "lightweight" | "balanced" | "performance"
    "rtmpose_device": "cpu",              # onnxruntime device
    "depop_mask_backend": "rembg",        # "rembg" | "sam"
    "rembg_model": "isnet-general-use",   # fallback: "u2net"
    "sam_checkpoint": "facebook/sam-vit-base",   # used when backend == "sam"
    # cascade: when the primary backend yields an implausible mask area (the
    # light-on-light failure collapses it to ~0), retry once with SAM. Keeps
    # rembg's clean pants masks where they work and only pays SAM's cost on
    # the failures — which skew light/wide/baggy, i.e. the trend variable.
    "mask_fallback_sam": True,
    "parse_backend": "segformer",         # "schp" (spec default) | "segformer"
    "segformer_checkpoint": "mattmdjaga/segformer_b2_clothes",
}

# ---------------------------------------------------------------- routing
ROUTING = {
    # a keypoint counts as detected above this pose-visibility score
    "pose_visibility_min": 0.5,
    # full lower body = all 6 of hips/knees/ankles visible
    # partial person = any shoulder/hip visible but lower body incomplete
    "presentation_prompts": {
        "flat_lay": "a flat lay photo of clothing",
        "hanger": "clothing on a hanger",
        "detail_crop": "a close-up detail photo of fabric",
        "on_model": "a photo of a person wearing clothes",
    },
}

# ---------------------------------------------------------------- semantics
SEMANTICS = {
    "garment_type_prob_min": 0.4,   # below this, siglip top-1 doesn't resolve type
    # regex (case-insensitive) over category_hint -> canonical garment type;
    # first match wins. Retail hints look like "nike_w_pants|pants" or a
    # category-page label; depop hints are taxonomy names.
    "category_hint_patterns": [
        (r"jean|denim", "jeans"),
        (r"trouser|pant|chino|slack", "trousers"),
        (r"short(?!s?leeve)", "shorts"),
        (r"skirt", "skirt"),
        (r"dress|gown", "dress"),
        (r"t-?shirt|tee\b", "t-shirt"),
        (r"hoodie|sweatshirt", "hoodie"),
        (r"jacket", "jacket"),
        (r"coat|parka", "coat"),
        (r"sweater|knit|jumper", "sweater"),
        (r"shirt|blouse", "shirt"),
    ],
    # Garment noun mined from free text (title + description). Ordered, first
    # match wins; garments commonly modified by a fabric word ("denim jacket",
    # "knit dress") come BEFORE jeans/trousers so the HEAD noun wins, and bare
    # "denim" is a last resort. Used when category_hint carries no garment.
    "garment_text_patterns": [
        (r"\bdress shirt\b", "shirt"),        # guard: "dress shirt" is a shirt
        (r"\b(gown|dress|frock)\b", "dress"),
        (r"\bskirt\b", "skirt"),
        (r"\b(jacket|windbreaker|bomber jacket|denim jacket)\b", "jacket"),
        (r"\b(overcoat|coat|parka|puffer|trench)\b", "coat"),
        (r"\b(hoodie|sweatshirt)\b", "hoodie"),
        (r"\b(sweater|jumper|cardigan|pullover|knitwear)\b", "sweater"),
        (r"\b(t-?shirts?|tees?|tank tops?)\b", "t-shirt"),
        (r"\b(blouse|button[- ]?ups?|button[- ]?downs?|flannel|shirts?)\b", "shirt"),
        (r"\b(jeans|jean)\b", "jeans"),
        (r"\b(cargos?|chinos?|trousers?|slacks?|pants?|leggings?|joggers?|sweatpants?)\b", "trousers"),
        (r"\b(shorts|jorts)\b", "shorts"),
        (r"\bdenim\b", "jeans"),
    ],
    "lower_body_types": {"jeans", "trousers", "shorts", "skirt"},
    # body zone per canonical type — used to veto resolution candidates that
    # contradict the listing's own taxonomy section (garment_zone_listed)
    "type_zones": {
        "jeans": "lower", "trousers": "lower", "shorts": "lower",
        "skirt": "lower", "leggings": "lower",
        "t-shirt": "upper", "shirt": "upper", "hoodie": "upper",
        "sweater": "upper", "jacket": "upper", "coat": "upper",
        "dress": "dress",
        "shoes": "nonbody", "bag": "nonbody", "hat": "nonbody",
        "jewelry or accessory": "nonbody", "swimwear": "nonbody",
        "underwear": "nonbody",
    },
    # ordinal width rank for silhouette terms, used only by the validation
    # harness's correlation check (never by the pipeline itself)
    "silhouette_width_rank": {
        "skinny": 0, "slim": 1, "straight": 2, "bootcut": 3, "relaxed": 4,
        "flared": 5, "barrel": 6, "cargo": 6, "wide leg": 7, "baggy": 8,
    },
}

# ---------------------------------------------------------------- geometry
GEOMETRY = {
    "profile_points": 24,           # fixed-length width vector
    "gap_tol_frac": 0.02,           # of max garment width — run merge tolerance
    "min_run_frac": 0.02,           # of max garment width — drop shorter runs
    "crotch_persist_frac": 0.05,    # of garment height — k rows of stable count==2
    "close_kernel_frac": 0.01,      # of image min dim — morphological close
    "mask_area_bounds": (0.05, 0.90),   # mask/image area plausibility
    "unstable_row_frac_max": 0.10,  # rows below crotch allowed to deviate from 2 runs
    "lr_disagreement_max": 0.15,    # mean |L-R| of normalized profiles
    "orient_ambiguous_band": (0.40, 0.60),  # widest-row relative position
    # scalar sample positions along the profile (t in [0,1] crotch->hem)
    "thigh_t": 0.10, "knee_t": 0.50,
    # crotch detected below this fraction of garment length = misdetection
    # (waistband detail crops produce fake "legs" at the bottom edge; real
    # bottoms, even short-shorts, have rise <= ~0.75)
    "rise_max": 0.80,
}

RETAIL = {
    "t_start": 0.15,                # first sample along hip->ankle arc
    # Frontal check: shoulder-sep / hip-sep. Norm+band recalibrated from 178
    # retail images (median 1.64, p5..p95 = 1.01..2.08); the old (1.35, 0.8-1.3)
    # band = [1.08, 1.755] falsely rejected 26% of frontal shots. A turned body
    # compresses shoulders, so it is the LOW side that signals "turned".
    "frontal_ratio_norm": 1.64,
    "frontal_ratio_band": (0.62, 1.40),   # multiplier band -> [1.02, 2.30]
    # Waist-down (headless/shoulderless crops): RTMPose still finds the lower
    # body, but there is no shoulder->hip torso to gate or normalize by. Gate on
    # a shoulder-free frontal proxy (hip-sep / mean-femur; median 0.51) and set
    # the scale from femur length, roughly centered on the shoulder->hip torso
    # by the clean-subset median torso/femur (1.389). This centering only
    # removes the systematic offset — per-image torso/femur scatter is large
    # (clean IQR/median 0.88), so waist-down rows carry scale_ref="hip_knee_femur"
    # and their torso-normalized bagginess MUST be standardized per scale_ref
    # downstream, never pooled with shoulder_hip_midpoint rows. The scale-free
    # hip-relative ratios (hem/knee/thigh over hip) transfer exactly and are the
    # comparable trend signal for these rows.
    "waist_down_enabled": True,
    "hipsep_femur_band": (0.30, 2.0),
    "femur_torso_ratio": 1.389,     # clean-subset median torso/femur (centering only)
    "leg_area_ratio_bounds": (0.6, 1.67),
    "width_discontinuity_max": 0.30,     # |dW| / local width between samples
    "parse_confidence_min": 0.5,
    "hem_above_knee_margin": 0.05,  # t_hem must exceed t_knee + margin for full-length
    "full_length_types": {"jeans", "trousers"},
    "t_hem_percentile": 99.0,       # of leg-pixel arc positions
    "ray_halfwidth_frac": 0.5,      # ray extent as fraction of image min dim
}

# ---------------------------------------------------------------- parsing
# ATR 18-class label set; the SegFormer b2_clothes checkpoint uses the same
# names/order. SCHP-ATR likewise. One name->index map serves both backends.
ATR_CLASSES = [
    "background", "hat", "hair", "sunglasses", "upper-clothes", "skirt",
    "pants", "dress", "belt", "left-shoe", "right-shoe", "face",
    "left-leg", "right-leg", "left-arm", "right-arm", "bag", "scarf",
]
ATR_INDEX = {name: i for i, name in enumerate(ATR_CLASSES)}

# Channel union groups (union on LOGITS, before argmax — see retail_parse.py).
# ATR misclassifies wide-leg pants as skirt exactly when the leg gap closes,
# a failure mode correlated with the trend variable; the union collapses that
# boundary and defers garment type to FashionSigLIP + category hint.
# belt is unioned for lower garments (sits at the waist landmark);
# shoes deliberately NOT unioned — the pants/shoe boundary defines the hem.
CHANNEL_GROUPS = {
    "jeans":    {"pants", "skirt", "dress", "belt"},
    "trousers": {"pants", "skirt", "dress", "belt"},
    "shorts":   {"pants", "skirt", "dress", "belt"},
    "skirt":    {"skirt", "pants", "dress", "belt"},
    "dress":    {"dress", "upper-clothes", "skirt"},
    # upper-body groups exist but upper-body geometry is out of scope v1
    # (ATR's single upper-clothes class merges layered outfits — cannot be
    # fixed by unioning)
}
# pixels of these classes are UNKNOWN, not background: the silhouette boundary
# is interpolated across them during measurement
OCCLUDER_CLASSES = {"bag", "scarf"}

# ---------------------------------------------------------------- bagginess
# Projection of the 24-point width profile into a scalar. Initially the mean
# normalized width over t >= 0.15; later a corpus-fit PC1 (swap type, bump
# PIPELINE_VERSION). Rows always carry the full profile so this never forces
# a re-parse.
BAGGINESS = {"type": "mean", "t_min": 0.15}


def load_term_banks(path=TERM_BANK_FILE):
    with open(path) as fh:
        banks = json.load(fh)
    return banks


def ensure_dirs():
    for d in (DATA_DIR, CACHE_DIR, LOG_DIR, ROWS_DIR, REPORT_DIR):
        os.makedirs(d, exist_ok=True)


# bump a stage's number when its LOGIC changes (params changes are captured
# automatically by stage_fingerprint); bumping one stage never invalidates
# the others' caches — re-embedding a corpus because a geometry threshold
# moved would cost hours
STAGE_VERSIONS = {
    "depop_geometry": 2,     # v2: per-leg trailing-taper trim at the hem
    "retail_geometry": 3,    # v3: waist-down keyed on shoulder confidence
                             # v2: shoulder-free waist-down scale + wider frontal band
}


def stage_fingerprint(stage):
    """Cache-key fingerprint for one stage: its logic version + only the
    params that stage actually reads."""
    import hashlib
    m = MODELS
    if stage == "siglip_embed":
        sub = {"model": m["siglip"]}
    elif stage == "siglip_text":
        sub = {"model": m["siglip"],
               "vocab": load_term_banks().get("vocab_version")}
    elif stage == "pose":
        sub = {"backend": m["pose_backend"], "mode": m["rtmpose_mode"]}
    elif stage == "routing":
        sub = {"backend": m["pose_backend"], "mode": m["rtmpose_mode"],
               "model": m["siglip"], "routing": ROUTING}
    elif stage == "depop_mask":
        sub = {"backend": m["depop_mask_backend"], "rembg": m["rembg_model"],
               "sam": m["sam_checkpoint"],
               "fallback_sam": m["mask_fallback_sam"],
               "area_bounds": GEOMETRY["mask_area_bounds"],
               "close": GEOMETRY["close_kernel_frac"]}
    elif stage == "depop_geometry":
        sub = {"geometry": GEOMETRY}
    elif stage == "retail_parse":
        sub = {"backend": m["parse_backend"],
               "ckpt": m["segformer_checkpoint"],
               "groups": {k: sorted(v) for k, v in CHANNEL_GROUPS.items()},
               "occluders": sorted(OCCLUDER_CLASSES),
               "close": GEOMETRY["close_kernel_frac"]}
    elif stage == "retail_geometry":
        sub = {"geometry": GEOMETRY,
               "retail": {k: sorted(v) if isinstance(v, set) else v
                          for k, v in RETAIL.items()}}
    else:
        sub = {"params": params_fingerprint()}
    blob = json.dumps({"stage": stage, "v": STAGE_VERSIONS.get(stage, 1),
                       "sub": sub}, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def params_fingerprint():
    """Stable hash over everything that affects row values — provenance for
    output rows (cache keys use the narrower stage_fingerprint)."""
    import hashlib
    blob = json.dumps(
        {
            "pipeline_version": PIPELINE_VERSION,
            "models": MODELS,
            "routing": ROUTING,
            "semantics": {k: sorted(v) if isinstance(v, set) else v
                          for k, v in SEMANTICS.items()},
            "geometry": GEOMETRY,
            "retail": {k: sorted(v) if isinstance(v, set) else v
                       for k, v in RETAIL.items()},
            "groups": {k: sorted(v) for k, v in CHANNEL_GROUPS.items()},
            "bagginess": BAGGINESS,
            "vocab": load_term_banks().get("vocab_version"),
        },
        sort_keys=True, default=str,
    ).encode()
    return hashlib.sha256(blob).hexdigest()[:12]
