"""Calibrate cut bands (skinny -> baggy) from a labeled ANCHOR set, then
apply the calibration to representative (unlabeled-basis) rows.

Why this exists: analysis.py's original auto-calibration took the midpoint
between semantically-baggy and semantically-narrow geometry-valid rows IN
THE SAME CORPUS being measured. That fails when the corpus itself is
lopsided — 2026 Depop resale is almost all baggy-coded, so there's nothing
narrow to anchor against locally. The fix is the standard split: calibrate
on a DELIBERATELY balanced, label-rich anchor set (dataset/
make_cut_anchor_batch.py samples ~70 listings per title fit-word, evenly
across years), then apply that fixed calibration to the representative
sample used for the actual trend. Calibrate once upstream, measure downstream
— never re-calibrate per slice, or trends become incomparable across time.

Cut labels are ORDINAL (config.SEMANTICS["silhouette_width_rank"]): skinny <
slim < straight < bootcut < relaxed < wide leg ~ baggy. Band edges are the
midpoints between adjacent labels' median bagginess_score, so a bagginess
score maps to the nearest cut by rank, not just a binary split.
"""

import json
import re

import numpy as np
import pandas as pd

from . import config

DEFAULT_CALIBRATION_PATH = config.VISION_DIR + "/configs/cut_calibration.json"

# same regex set as validate_retail.FIT_PATTERNS / make_cut_anchor_batch,
# duplicated here (not imported) because this module must stay usable
# without dataset/ on the path — it only ever reads already-downloaded rows
FIT_PATTERNS = [
    ("baggy", r"\bbagg?y\b"),
    ("wide leg", r"\bwide[\s-]?leg(ged)?\b"),
    ("bootcut", r"\bboot[\s-]?cut\b"),
    ("relaxed", r"\brelaxed\b"),
    ("straight", r"\bstraight\b"),
    ("skinny", r"\bskinn?y\b"),
    ("slim", r"\bslim\b"),
]
EXCLUDE = {
    "skinny": r"\bbagg?y\b|\bwide[\s-]?leg|\brelaxed\b",
    "slim": r"\bbagg?y\b|\bwide[\s-]?leg|\brelaxed\b|\bskinn?y\b",
    "straight": r"\bbagg?y\b|\bwide[\s-]?leg|\bskinn?y\b|\bslim\b",
    "bootcut": r"\bbagg?y\b|\bwide[\s-]?leg|\bskinn?y\b|\bslim\b",
    "relaxed": r"\bskinn?y\b|\bslim\b",
    "wide leg": r"\bskinn?y\b|\bslim\b",
    "baggy": r"\bskinn?y\b|\bslim\b",
}
RANK = config.SEMANTICS["silhouette_width_rank"]


def extract_fit_label(title):
    if not title:
        return None
    for label, pat in FIT_PATTERNS:
        if re.search(pat, title, re.IGNORECASE) and \
                not re.search(EXCLUDE[label], title, re.IGNORECASE):
            return label
    return None


def anchor_distributions(anchor_df, min_n=8):
    """anchor_df = §4 rows from the anchor manifest. -> per-label geometry-
    valid stats, ordered narrow->wide. Labels below min_n are dropped (too
    thin to trust) with a note — never silently averaged into neighbors."""
    df = anchor_df.copy()
    df["fit_label"] = df["title"].map(extract_fit_label)
    g = df[df["geometry_valid"].astype(bool)].dropna(subset=["fit_label"])
    rows, dropped = [], []
    for label, sub in g.groupby("fit_label"):
        if len(sub) < min_n:
            dropped.append((label, len(sub)))
            continue
        s = sub["bagginess_score"]
        rows.append({
            "label": label, "rank": RANK.get(label),
            "n_total": int((df.fit_label == label).sum()),
            "n_geometry_valid": int(len(sub)),
            "median_score": float(s.median()),
            "p25": float(s.quantile(0.25)), "p75": float(s.quantile(0.75)),
            "mean_hem_hip": float(sub["hem_hip_ratio"].mean()),
        })
    out = pd.DataFrame(rows).sort_values("rank").reset_index(drop=True)
    return out, dropped


def _pava(values, weights):
    """Pool-Adjacent-Violators: the weighted least-squares fit of `values`
    to a non-decreasing sequence. Returns (fitted, pool_id) where pool_id
    groups indices that got merged into one block."""
    n = len(values)
    v = list(values)
    w = list(weights)
    idx = list(range(n))         # each block's member index range, as a list
    blocks = [([i], v[i], w[i]) for i in range(n)]
    i = 0
    while i < len(blocks) - 1:
        (idx_a, v_a, w_a), (idx_b, v_b, w_b) = blocks[i], blocks[i + 1]
        if v_a > v_b:             # violation: merge, weighted average
            merged = (idx_a + idx_b, (v_a * w_a + v_b * w_b) / (w_a + w_b),
                      w_a + w_b)
            blocks[i:i + 2] = [merged]
            i = max(i - 1, 0)
        else:
            i += 1
    fitted = np.empty(n)
    pool_id = np.empty(n, dtype=int)
    for block_i, (members, val, _) in enumerate(blocks):
        for m in members:
            fitted[m] = val
            pool_id[m] = block_i
    return fitted, pool_id


def fit_band_edges(dist):
    """Band edges from ISOTONIC (non-decreasing) medians, not raw medians —
    raw per-label medians are noisy and NOT guaranteed monotonic in rank
    (confirmed on the v1 anchor set: bootcut/relaxed/wide-leg/baggy medians
    are within noise of each other and locally non-monotonic). Taking
    midpoints of a non-monotonic sequence produces INVERTED, EMPTY bands
    that silently never match any score — isotonic regression (PAVA) pools
    labels the data can't actually separate into one band instead, which is
    the honest outcome: those labels get identical (merged) bands rather
    than a fake, wrong split between them.

    Returns [(label, lo, hi), ...] covering (-inf, inf), ordered narrow->wide,
    each carrying `pooled_with` = the other labels sharing its band."""
    dist = dist.sort_values("rank").reset_index(drop=True)
    meds = dist["median_score"].to_numpy()
    weights = dist["n_geometry_valid"].to_numpy(dtype=float)
    fitted, pool_id = _pava(meds, weights)

    pooled_with = [dist.label[pool_id == pid].tolist() for pid in pool_id]
    block_vals = sorted(set(fitted))
    edges = [-np.inf] + [(block_vals[i] + block_vals[i + 1]) / 2
                        for i in range(len(block_vals) - 1)] + [np.inf]
    band_of_val = {v: i for i, v in enumerate(block_vals)}
    return [(dist.label[i], edges[band_of_val[fitted[i]]],
             edges[band_of_val[fitted[i]] + 1], pooled_with[i])
            for i in range(len(dist))]


def classify_by_score(scores, band_edges):
    """Vectorized nearest-band lookup: score -> label, from (label, lo, hi)
    triples as returned by load_calibration (labels there are already
    merged_label — a joined name like "bootcut+relaxed+wide leg+baggy" when
    PAVA pooled several original labels into one band)."""
    scores = np.asarray(scores, dtype=float)
    out = np.full(scores.shape, None, dtype=object)
    for label, lo, hi in band_edges:
        out[(scores >= lo) & (scores < hi)] = label
    return out


def _shape_residuals(profiles):
    """De-mean each row's width profile — removes overall width LEVEL,
    leaving only the along-leg SHAPE. Scalar summaries (bagginess_score,
    hem_knee_ratio) collapse a profile to one or two numbers dominated by
    level; the full centered profile keeps where-along-the-leg information
    that turns out to carry real signal (see module docstring addendum)."""
    return profiles - profiles.mean(axis=1, keepdims=True)


def _loo_centroid_auc(shapes, in_pool_mask):
    """Leave-one-out AUC of "distance to the OTHER group's centroid minus
    distance to OWN group's centroid" — a proper (not self-referential)
    check of whether shape residuals separate in_pool_mask from ~in_pool_mask
    within the rows passed in."""
    from .validate_retail import auc
    a_idx = np.flatnonzero(in_pool_mask)
    b_idx = np.flatnonzero(~in_pool_mask)
    a_sum, b_sum = shapes[a_idx].sum(axis=0), shapes[b_idx].sum(axis=0)
    na, nb = len(a_idx), len(b_idx)
    scores = np.empty(len(shapes))
    for i in a_idx:
        own = (a_sum - shapes[i]) / max(na - 1, 1)
        other = b_sum / nb
        scores[i] = np.sqrt(np.mean((shapes[i] - other) ** 2)) - \
            np.sqrt(np.mean((shapes[i] - own) ** 2))
    for i in b_idx:
        own = (b_sum - shapes[i]) / max(nb - 1, 1)
        other = a_sum / na
        scores[i] = np.sqrt(np.mean((shapes[i] - own) ** 2)) - \
            np.sqrt(np.mean((shapes[i] - other) ** 2))
    return auc(scores[a_idx], scores[b_idx]), scores


def fit_shape_refinement(anchor_df, pool_labels, min_n=8, auc_min=0.65):
    """Within a primary band that pooled several labels together (PAVA
    couldn't separate them on bagginess_score alone), test whether the FULL
    width-profile SHAPE — width as a function of position along the leg,
    residual from each candidate's mean shape — can still split one label
    out from the rest. Tries every label in the pool as the "split off"
    candidate; keeps the best if its leave-one-out AUC clears auc_min.

    Returns a refinement dict (with the two reference centroids, JSON-able)
    or None if nothing in the pool clears the bar — in which case the pool
    stays merged. Never forces a split the data doesn't support."""
    df = anchor_df.copy()
    df["fit_label"] = df["title"].map(extract_fit_label)
    g = df[df["geometry_valid"].astype(bool) & df["fit_label"].isin(pool_labels)]
    if len(g) < 2 * min_n:
        return None
    profiles = np.stack(g["width_profile"].to_numpy())
    labels = g["fit_label"].to_numpy()
    shapes = _shape_residuals(profiles)

    best = None
    for label in pool_labels:
        mask = labels == label
        if mask.sum() < min_n or (~mask).sum() < min_n:
            continue
        auc_score, _ = _loo_centroid_auc(shapes, mask)
        if best is None or auc_score > best[1]:
            best = (label, auc_score, mask)
    if best is None or best[1] < auc_min:
        return None

    split_label, auc_score, mask = best
    remaining = sorted(set(pool_labels) - {split_label})
    return {
        "pool": sorted(pool_labels),
        "split_off_label": split_label,
        "remaining_label": "+".join(remaining) if len(remaining) > 1 else remaining[0],
        "split_centroid": shapes[mask].mean(axis=0).tolist(),
        "remaining_centroid": shapes[~mask].mean(axis=0).tolist(),
        "auc": float(auc_score),
        "n_split": int(mask.sum()), "n_remaining": int((~mask).sum()),
    }


def classify_cut(df, calib):
    """Row-wise cut_label from a full calibration dict: primary bands on
    bagginess_score, then any shape_refinements applied within the pool(s)
    they refine. Needs bagginess_score + width_profile columns (both always
    stored on §4 rows — no re-parse required)."""
    edges, _ = _edges_from_calib(calib)
    primary = pd.Series(classify_by_score(df["bagginess_score"], edges),
                        index=df.index)
    out = primary.copy()
    for ref in calib.get("shape_refinements", []):
        pool_label = "+".join(sorted(ref["pool"]))
        mask = (primary == pool_label) & df["width_profile"].notna()
        if not mask.any():
            continue
        profiles = np.stack(df.loc[mask, "width_profile"].to_numpy())
        shapes = _shape_residuals(profiles)
        split_c = np.asarray(ref["split_centroid"])
        rest_c = np.asarray(ref["remaining_centroid"])
        d_split = np.sqrt(np.mean((shapes - split_c) ** 2, axis=1))
        d_rest = np.sqrt(np.mean((shapes - rest_c) ** 2, axis=1))
        labels = np.where(d_split < d_rest, ref["split_off_label"],
                          ref["remaining_label"])
        out.loc[mask] = labels
    return out


def _edges_from_calib(calib):
    return ([(e.get("merged_label", e["label"]), e["lo"], e["hi"])
            for e in calib["band_edges"]], calib)


def build_calibration(anchor_rows_path, min_n=8, shape_auc_min=0.65):
    """End-to-end: anchor rows parquet -> calibration dict (JSON-able)."""
    df = pd.read_parquet(anchor_rows_path)
    dist, dropped = anchor_distributions(df, min_n=min_n)
    if len(dist) < 2:
        raise ValueError(
            f"only {len(dist)} labels had >= {min_n} geometry-valid anchors "
            f"— can't fit ordered bands (dropped: {dropped})")
    edges = fit_band_edges(dist)
    merged = [sorted(pooled) for l, lo, hi, pooled in edges if len(pooled) > 1]
    merged_unique = [list(x) for x in {tuple(m) for m in merged}]

    shape_refinements = []
    for pool in merged_unique:
        ref = fit_shape_refinement(df, pool, min_n=min_n, auc_min=shape_auc_min)
        if ref is not None:
            shape_refinements.append(ref)

    return {
        "pipeline_version": config.PIPELINE_VERSION,
        "n_anchor_rows": int(len(df)),
        "distributions": dist.to_dict(orient="records"),
        "dropped_labels": dropped,
        "merged_bands": merged_unique,     # labels PAVA couldn't separate
        "shape_refinements": shape_refinements,
        # merged_label: the name classify_by_score assigns for this band —
        # a joined name ("bootcut+relaxed+wide leg+baggy") when pooled, so a
        # baggy anchor never gets silently reported as plain "bootcut" (an
        # arbitrary pick among tied labels)
        "band_edges": [{"label": l, "lo": lo, "hi": hi, "pooled_with": p,
                        "merged_label": "+".join(sorted(p)) if len(p) > 1
                        else l}
                       for l, lo, hi, p in edges],
    }


def save_calibration(calib, path=None):
    path = path or DEFAULT_CALIBRATION_PATH
    with open(path, "w") as fh:
        json.dump(calib, fh, indent=2)
    return path


def load_calibration(path=DEFAULT_CALIBRATION_PATH):
    """-> (band_edges, calib_dict) where band_edges is the [(label, lo, hi),
    ...] list classify_by_score expects. Raises FileNotFoundError if no
    calibration has been built yet — callers should fall back to the
    semantic basis, never guess a threshold."""
    with open(path) as fh:
        calib = json.load(fh)
    return _edges_from_calib(calib)[0], calib


def validate_separation(anchor_rows_path, narrow={"skinny", "slim"},
                        wide={"baggy", "wide leg"}):
    """§3.6-style AUC on the anchor set itself: does bagginess_score actually
    separate labeled narrow from labeled wide? This is the acceptance test
    for using geometry (vs. semantics alone) to define cuts."""
    from .validate_retail import auc
    df = pd.read_parquet(anchor_rows_path)
    df["fit_label"] = df["title"].map(extract_fit_label)
    g = df[df["geometry_valid"].astype(bool)]
    w = g[g.fit_label.isin(wide)]["bagginess_score"].dropna()
    n = g[g.fit_label.isin(narrow)]["bagginess_score"].dropna()
    return {"n_wide": int(len(w)), "n_narrow": int(len(n)),
            "auc": auc(w, n) if len(w) >= 5 and len(n) >= 5 else None}
