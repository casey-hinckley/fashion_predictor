"""Per-image pattern detection — the whole model-backed surface of this
pipeline. Reuses ``vision.semantics`` unchanged:

  emb = semantics.embed_image(path)              # shared image-embedding cache
  sem = semantics.classify(emb, banks=<pattern>) # softmax within "pattern"

``classify`` already softmaxes within the single category and returns the
top-1 term, its probability, and the FULL probability vector — everything a
row needs. Text embeddings for the pattern prompts are cached by prompt-string
hash (``semantics.embed_texts``), so they never collide with the baggy vocab
and a pattern-vocab edit invalidates only the changed prompt.
"""

import numpy as np

from .. import semantics
from . import config


def classify_image(image_path, bank=None, bbox=None):
    """-> {"embedding": float32[D], "top1": str, "prob": float,
           "vector": float32[V], "target_prob": float, "is_target": bool}.

    ``is_target`` is the per-image flag (top-1 == target term and prob over the
    floor); the authoritative product-level decision is made in analysis from
    the stored vectors, so this floor stays re-tunable without re-inference."""
    bank = bank or config.load_bank()
    emb = semantics.embed_image(image_path, bbox=bbox)
    sem = semantics.classify(emb, banks=bank)["pattern"]
    vec = np.asarray(sem["vector"], dtype=np.float32)
    ti = config.target_index(bank)
    target_prob = float(vec[ti])
    is_target = (sem["top1"] == config.TARGET_TERM
                 and sem["prob"] >= config.DETECT["prob_min"])
    return {
        "embedding": np.asarray(emb, dtype=np.float32),
        "top1": sem["top1"],
        "prob": float(sem["prob"]),
        "vector": vec,
        "target_prob": target_prob,
        "is_target": bool(is_target),
    }
