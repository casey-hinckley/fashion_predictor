"""Pattern-pipeline config: paths, target term, thresholds, versioning.

Everything that affects a pattern row's values lives here or in the versioned
``pattern_banks_v1.json`` and is folded into ``PATTERN_PIPELINE_VERSION``. Bump
it on any change to terms, template, threshold, or the aggregation policy —
mixed-version series are not comparable downstream.

Deliberately does NOT touch ``vision.config.PIPELINE_VERSION`` or the baggy
term bank; the two pipelines share only the image-embedding cache.
"""

import json
import os

from .. import config as vconfig

PATTERN_PIPELINE_VERSION = "0.1.0"

# ------------------------------------------------------------------ paths
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
BANK_FILE = os.path.join(PKG_DIR, "pattern_banks_v1.json")

# own output tree under vision_data/, disjoint from the baggy rows
DATA_DIR = os.path.join(vconfig.DATA_DIR, "patterns")
ROWS_DIR = os.path.join(DATA_DIR, "rows")
REPORT_DIR = os.path.join(DATA_DIR, "reports")

# shared, by design — the FashionSigLIP image-embedding cache
MANIFEST_DEFAULT = vconfig.MANIFEST_DEFAULT

# ------------------------------------------------------------ detection
# the term (must appear verbatim in the bank's "pattern" terms) whose presence
# defines the trend variable. Change the *trend target* here without touching
# the vocab — every other pattern's share is emitted too.
TARGET_TERM = "polka dot"

DETECT = {
    # per-image: flag the image as target-pattern when the softmax top-1 is
    # TARGET_TERM and its probability clears this floor. Stored per row; the
    # product-level decision is made in analysis from the full vectors, so
    # this floor is re-tunable there without re-running the model.
    "prob_min": 0.35,
    # presentation modes excluded from the trend by default: close-up fabric
    # crops over-represent whatever pattern they isolate and bias the share.
    # Kept ON the rows (nothing dropped at inference) — filtered in analysis.
    "exclude_modes": ["detail_crop"],
    # record routing.presentation_mode per image (siglip-only fallback when no
    # pose backend is installed). Cheap and cached; needed for exclude_modes.
    "record_presentation_mode": True,
}


def load_bank(path=BANK_FILE):
    with open(path) as fh:
        return json.load(fh)


def target_index(bank=None):
    """Index of TARGET_TERM within the pattern category's term list."""
    bank = bank or load_bank()
    terms = bank["categories"]["pattern"]["terms"]
    return terms.index(TARGET_TERM)


def pattern_terms(bank=None):
    bank = bank or load_bank()
    return list(bank["categories"]["pattern"]["terms"])


def ensure_dirs():
    for d in (DATA_DIR, ROWS_DIR, REPORT_DIR):
        os.makedirs(d, exist_ok=True)


def provenance(bank=None):
    """Everything that affects a pattern row's values — stamped on every row
    and hashed for a compact fingerprint. Includes the shared SigLIP model id
    so a checkpoint swap is visible in pattern rows too."""
    bank = bank or load_bank()
    return {
        "pattern_pipeline_version": PATTERN_PIPELINE_VERSION,
        "pattern_vocab_version": bank.get("pattern_vocab_version"),
        "siglip": vconfig.MODELS["siglip"],
        "template": bank["categories"]["pattern"]["template"],
        "terms": bank["categories"]["pattern"]["terms"],
        "target_term": TARGET_TERM,
        "detect": DETECT,
    }


def fingerprint(bank=None):
    import hashlib
    blob = json.dumps(provenance(bank), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]
