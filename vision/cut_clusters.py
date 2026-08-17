"""Unsupervised silhouette ARCHETYPES from width profiles — geometry first,
naming later.

cut_calibration.py answers "does this garment match a seller's title word"
(supervised by title labels) and found that relaxed/wide-leg/baggy titles
are genuinely geometrically indistinguishable from each other — sellers use
three different words for what is, physically, one silhouette. That's a
finding about MARKETING language, not about the garments.

This module instead asks the geometry-first question directly: ignoring
titles entirely, what DISTINCT shapes does the width-profile data actually
contain? Cluster the raw 24-point profiles (k-means, k chosen by silhouette
score), and each cluster's centroid IS "the ideal product" for that
archetype — a concrete, physical reference curve. Title words get
cross-tabbed against clusters afterward, as a soft naming aid, never as the
thing being fit.

Everything here runs on the already-stored width_profile column — no
re-parsing, no sklearn dependency (plain numpy Lloyd's k-means + silhouette,
fine at this n and dimensionality).
"""

import json

import numpy as np
import pandas as pd

from . import config

DEFAULT_ARCHETYPES_PATH = config.VISION_DIR + "/configs/cut_archetypes.json"


def _pairwise_sq_dists(a, b):
    """||a_i - b_j||^2 for all i, j -> (len(a), len(b))."""
    a2 = (a * a).sum(axis=1)[:, None]
    b2 = (b * b).sum(axis=1)[None, :]
    return a2 + b2 - 2 * a @ b.T


def kmeans(X, k, n_init=12, max_iter=200, seed=0):
    """Lloyd's k-means, best of n_init random-partition restarts by inertia.
    -> (labels, centroids, inertia)."""
    rng = np.random.default_rng(seed)
    best = None
    for init in range(n_init):
        idx = rng.choice(len(X), size=k, replace=False)
        centroids = X[idx].copy()
        labels = np.zeros(len(X), dtype=int)
        for _ in range(max_iter):
            d2 = _pairwise_sq_dists(X, centroids)
            new_labels = d2.argmin(axis=1)
            if np.array_equal(new_labels, labels) and _ > 0:
                break
            labels = new_labels
            for c in range(k):
                mask = labels == c
                if mask.any():
                    centroids[c] = X[mask].mean(axis=0)
                else:
                    centroids[c] = X[rng.integers(len(X))]
        inertia = float(_pairwise_sq_dists(X, centroids)[
            np.arange(len(X)), labels].sum())
        if best is None or inertia < best[2]:
            best = (labels.copy(), centroids.copy(), inertia)
    return best


def silhouette_score(X, labels):
    """Mean silhouette coefficient, plain numpy (O(n^2), fine under ~1000
    rows). Returns nan if any cluster has size 1 or there's only one cluster."""
    n = len(X)
    k = len(np.unique(labels))
    if k < 2 or k >= n:
        return float("nan")
    D = np.sqrt(np.maximum(_pairwise_sq_dists(X, X), 0))
    sil = np.zeros(n)
    for i in range(n):
        own = labels[i]
        same = (labels == own)
        same[i] = False
        if not same.any():
            sil[i] = 0.0
            continue
        a = D[i, same].mean()
        b = min(D[i, labels == c].mean() for c in np.unique(labels) if c != own)
        sil[i] = (b - a) / max(a, b) if max(a, b) > 0 else 0.0
    return float(sil.mean())


def choose_k(X, k_range=range(2, 7), seed=0, min_cluster_frac=0.05):
    """Evaluate each k by silhouette score; returns list of
    {"k", "silhouette", "labels", "centroids"} sorted best-first.

    A k whose smallest cluster is below min_cluster_frac of n is penalized
    to -inf rather than dropped — k-means happily carves off a handful of
    outlier points into their own trivially-tight "cluster", which inflates
    silhouette score without representing a real archetype. Run
    trim_outliers() first; this guards what slips through."""
    n = len(X)
    min_size = max(3, int(min_cluster_frac * n))
    results = []
    for k in k_range:
        labels, centroids, inertia = kmeans(X, k, seed=seed)
        sizes = np.bincount(labels, minlength=k)
        sil = silhouette_score(X, labels)
        degenerate = sizes.min() < min_size
        results.append({"k": k, "silhouette": sil, "inertia": inertia,
                        "labels": labels, "centroids": centroids,
                        "cluster_sizes": sizes.tolist(),
                        "degenerate": bool(degenerate)})
    return sorted(
        results,
        key=lambda r: np.inf if (r["degenerate"] or np.isnan(r["silhouette"]))
        else -r["silhouette"])


def trim_outliers(df, score_col="bagginess_score", iqr_mult=2.5):
    """Drop rows with implausible scores (folded/occluded garments that
    passed the geometry gates) before clustering — values up to ~1.4 were
    visible in the anchor distribution chart, well beyond anything a real
    garment measures. IQR-based (not a fixed percentile): a percentile trim
    always removes the same FRACTION regardless of whether outliers are
    actually present; IQR trim removes none when the distribution is clean
    and more when it's not."""
    q1, q3 = df[score_col].quantile([0.25, 0.75])
    iqr = q3 - q1
    lo, hi = q1 - iqr_mult * iqr, q3 + iqr_mult * iqr
    return df[(df[score_col] >= lo) & (df[score_col] <= hi)].copy(), (lo, hi)


def discover_archetypes(rows_path, k_range=range(2, 7), min_n=8,
                        title_label_fn=None, seed=0):
    """End-to-end: rows parquet -> archetype calibration dict (JSON-able).

    title_label_fn(title) -> str|None is optional and used ONLY to build the
    cross-tab for human naming — it never influences which clusters get
    formed or how rows get assigned to them."""
    df = pd.read_parquet(rows_path)
    g = df[df["geometry_valid"].astype(bool)].dropna(subset=["width_profile"])
    g, (lo, hi) = trim_outliers(g)
    if len(g) < min_n * 2:
        raise ValueError(f"only {len(g)} geometry-valid rows after trimming "
                         f"— too few to cluster")
    profiles = np.stack(g["width_profile"].to_numpy())

    results = choose_k(profiles, k_range=k_range, seed=seed)
    best = results[0]
    k, labels, centroids = best["k"], best["labels"], best["centroids"]

    cross_tab = None
    if title_label_fn is not None:
        fit_labels = g["title"].map(title_label_fn)
        cross_tab = (pd.crosstab(pd.Series(labels, name="cluster"),
                                 fit_labels.reset_index(drop=True).rename("title_label"))
                     .to_dict())

    sizes = {int(c): int((labels == c).sum()) for c in range(k)}
    # k-means cluster ids are arbitrary (depend on random init) — record an
    # objective narrow->wide ORDERING (by mean centroid width) so downstream
    # code never has to hardcode "cluster 1 = wide"; that would silently go
    # stale the next time this is re-run with a different seed or k.
    order = sorted(range(k), key=lambda c: centroids[c].mean())
    return {
        "pipeline_version": config.PIPELINE_VERSION,
        "n_rows_clustered": int(len(g)),
        "outlier_trim_bounds": [float(lo), float(hi)],
        "k": int(k),
        "silhouette_by_k": [{"k": r["k"], "silhouette": r["silhouette"]}
                            for r in results],
        "cluster_sizes": sizes,
        "centroids": {int(c): centroids[c].tolist() for c in range(k)},
        "clusters_narrow_to_wide": [int(c) for c in order],
        "title_label_cross_tab": cross_tab,
    }


def nearest_archetype(df, archetypes):
    """Row-wise nearest-centroid archetype id (int, or None if width_profile
    missing) — pure geometry, no title involved. Works on any §4 rows."""
    centroids = {int(cid): np.asarray(v)
                for cid, v in archetypes["centroids"].items()}
    ids = sorted(centroids)
    C = np.stack([centroids[i] for i in ids])
    out = pd.Series(index=df.index, dtype=object)
    valid = df["width_profile"].notna()
    if valid.any():
        P = np.stack(df.loc[valid, "width_profile"].to_numpy())
        d2 = _pairwise_sq_dists(P, C)
        nearest = np.array(ids)[d2.argmin(axis=1)]
        out.loc[valid] = nearest
    return out


def save_archetypes(archetypes, path=None):
    path = path or DEFAULT_ARCHETYPES_PATH
    with open(path, "w") as fh:
        json.dump(archetypes, fh, indent=2)
    return path


def load_archetypes(path=None):
    with open(path or DEFAULT_ARCHETYPES_PATH) as fh:
        return json.load(fh)


def describe_archetypes(archetypes, top_labels=3):
    """Human-readable summary: per cluster, size, centroid shape at a few
    t-values, and the most-associated title words (naming aid only)."""
    lines = [f"k={archetypes['k']} chosen by silhouette "
            f"(scores: {archetypes['silhouette_by_k']})"]
    ct = archetypes.get("title_label_cross_tab")
    for cid_str, centroid in sorted(archetypes["centroids"].items(),
                                    key=lambda kv: int(kv[0])):
        cid = int(cid_str)
        c = np.asarray(centroid)
        t = np.linspace(0, 1, len(c))
        shape_str = ", ".join(f"t={x:.2f}:{v:.3f}" for x, v in
                              zip([0, .25, .5, .75, 1.0],
                                  np.interp([0, .25, .5, .75, 1.0], t, c)))
        n = archetypes["cluster_sizes"].get(str(cid), archetypes["cluster_sizes"].get(cid))
        line = f"cluster {cid} (n={n}): {shape_str}"
        if ct:
            counts = {label: ct[label].get(cid_str, ct[label].get(cid, 0))
                      for label in ct}
            top = sorted(counts.items(), key=lambda kv: -kv[1])[:top_labels]
            line += "  top titles: " + ", ".join(f"{l}({n})" for l, n in top if n)
        lines.append(line)
    return "\n".join(lines)
