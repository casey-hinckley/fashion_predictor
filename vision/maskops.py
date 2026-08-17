"""Binary-mask utilities shared by both branches: cleanup, run-length scans
with gap merging, occluder bridging. Pure numpy/scipy — no model deps."""

import numpy as np
from scipy import ndimage


def clean_mask(mask, close_kernel_frac=0.01):
    """Largest connected component -> morphological close (kernel ~1% of the
    image min dimension) -> fill holes."""
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        return mask
    labels, n = ndimage.label(mask)
    if n > 1:
        sizes = ndimage.sum_labels(mask, labels, index=np.arange(1, n + 1))
        mask = labels == (1 + int(np.argmax(sizes)))
    k = max(3, int(round(close_kernel_frac * min(mask.shape))))
    mask = ndimage.binary_closing(mask, structure=np.ones((k, k)))
    mask = ndimage.binary_fill_holes(mask)
    return mask


def runs_1d(row, gap_tol=0, min_len=1):
    """Run-length encode a boolean 1-D array.

    Runs separated by gaps <= gap_tol are merged (kills rips, seams, mask
    speckle sitting next to a leg), then runs shorter than min_len are
    dropped (kills isolated speckle). Returns [(start, stop)] half-open."""
    idx = np.flatnonzero(np.asarray(row, dtype=bool))
    if idx.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(idx) > gap_tol + 1)
    starts = np.concatenate(([idx[0]], idx[breaks + 1]))
    stops = np.concatenate((idx[breaks], [idx[-1]])) + 1
    return [(int(a), int(b)) for a, b in zip(starts, stops) if b - a >= min_len]


def bridge_unknown(mask_row, unknown_row):
    """Fill unknown (occluder) pixels that lie strictly between garment
    pixels — interpolates the silhouette boundary across bags/scarves without
    bridging the real between-legs gap."""
    out = np.asarray(mask_row, dtype=bool).copy()
    for a, b in runs_1d(unknown_row, gap_tol=0, min_len=1):
        if a > 0 and b < out.size and out[a - 1] and out[b]:
            out[a:b] = True
    return out


def row_run_counts(mask, gap_tol, min_len):
    """Per-row run counts and max single-run width. Rows with no pixels get
    count 0."""
    h = mask.shape[0]
    counts = np.zeros(h, dtype=int)
    max_run = np.zeros(h, dtype=int)
    for y in range(h):
        rr = runs_1d(mask[y], gap_tol, min_len)
        counts[y] = len(rr)
        if rr:
            max_run[y] = max(b - a for a, b in rr)
    return counts, max_run


def mask_bbox(mask, pad_frac=0.0):
    """(y0, y1, x0, x1) half-open bbox of True pixels, optionally padded."""
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    if pad_frac:
        py = int(round((y1 - y0) * pad_frac))
        px = int(round((x1 - x0) * pad_frac))
        y0, x0 = max(0, y0 - py), max(0, x0 - px)
        y1 = min(mask.shape[0], y1 + py)
        x1 = min(mask.shape[1], x1 + px)
    return int(y0), int(y1), int(x0), int(x1)
