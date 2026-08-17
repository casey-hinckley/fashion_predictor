"""Disk cache keyed by (stage, image_hash, params_fingerprint).

Contract: every stage checks the cache before computing and saves after, so
re-running a downstream stage never re-runs upstream ones. The params
fingerprint (config.params_fingerprint) is baked into the path — editing
thresholds or vocab silently invalidates stale intermediates instead of
serving them.

Values are arbitrary picklable objects (dicts of numpy arrays mostly); the
cache is derived data and can always be deleted and rebuilt.
"""

import hashlib
import os

import numpy as np

from . import config


def image_hash(path):
    """Content hash of the image file — the join key for every cached stage
    and the image_hash column of the output row."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _path(stage, key):
    d = os.path.join(config.CACHE_DIR, stage, config.stage_fingerprint(stage))
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{key}.npy")


def load(stage, key):
    """Return the cached value or None on miss."""
    p = _path(stage, key)
    if not os.path.exists(p):
        return None
    try:
        return np.load(p, allow_pickle=True).item()
    except Exception:
        return None      # corrupt cache entry == miss; it will be rewritten


def save(stage, key, value):
    p = _path(stage, key)
    np.save(p, np.array(value, dtype=object), allow_pickle=True)
    return value


def cached(stage, key, fn, force=False):
    """cached("depop_mask", ihash, lambda: compute(...)) — the standard
    per-stage pattern. `force=True` recomputes and overwrites."""
    if not force:
        hit = load(stage, key)
        if hit is not None:
            return hit
    return save(stage, key, fn())
