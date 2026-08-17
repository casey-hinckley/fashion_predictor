"""§3.6 validation harness — the acceptance test for the retailer branch.

Retail titles carry fit labels ("wide leg", "baggy", "skinny", ...). Per
retailer: AUC of the geometric bagginess score for wide/baggy vs skinny/slim
titles, plus score distributions per label. Poor separation on a retailer
means the branch is BROKEN for that retailer and its series must not enter
the analysis. Rerun on every pipeline_version bump.

Secondary: FashionSigLIP silhouette vs geometric score correlation, and
parser-vs-siglip garment-type disagreement rate per month.
"""

import os
import re

import numpy as np

from . import config

# ordered: first match wins ("baggy wide leg jeans" -> baggy)
FIT_PATTERNS = [
    ("baggy", r"\bbagg?y\b"),
    ("wide leg", r"\bwide[\s-]?leg(ged)?\b|\bwide\b(?=.*\b(jean|pant|trouser)s?\b)"),
    ("flared", r"\bflared?\b"),
    ("bootcut", r"\bboot[\s-]?cut\b"),
    ("relaxed", r"\brelaxed\b"),
    ("straight", r"\bstraight\b"),
    ("skinny", r"\bskinn?y\b"),
    ("slim", r"\bslim\b"),
]
WIDE_LABELS = {"baggy", "wide leg"}
NARROW_LABELS = {"skinny", "slim"}


def extract_fit_label(title):
    if not title:
        return None
    for label, pat in FIT_PATTERNS:
        if re.search(pat, title, re.IGNORECASE):
            return label
    return None


def auc(pos, neg):
    """Mann-Whitney AUC of pos > neg, rank-based, tie-aware. numpy only."""
    pos = np.asarray(pos, dtype=float)
    neg = np.asarray(neg, dtype=float)
    if pos.size == 0 or neg.size == 0:
        return float("nan")
    both = np.concatenate([pos, neg])
    order = np.argsort(both, kind="mergesort")
    ranks = np.empty(both.size)
    ranks[order] = np.arange(1, both.size + 1)
    # average ranks over ties
    sorted_vals = both[order]
    i = 0
    while i < both.size:
        j = i
        while j + 1 < both.size and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        if j > i:
            ranks[order[i:j + 1]] = ranks[order[i:j + 1]].mean()
        i = j + 1
    u = ranks[:pos.size].sum() - pos.size * (pos.size + 1) / 2
    return float(u / (pos.size * neg.size))


def spearman(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    keep = ~(np.isnan(a) | np.isnan(b))
    a, b = a[keep], b[keep]
    if a.size < 3:
        return float("nan")
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    ra -= ra.mean()
    rb -= rb.mean()
    denom = np.sqrt((ra ** 2).sum() * (rb ** 2).sum())
    return float((ra * rb).sum() / denom) if denom > 0 else float("nan")


def validate_rows(df, min_group=10):
    """df = the output-row table (on_model branch). Returns per-retailer
    report dicts; poor AUC -> that retailer's series must not enter the
    analysis."""
    df = df[(df["branch"] == "on_model") & df["geometry_valid"]].copy()
    df["fit_label"] = df["title"].map(extract_fit_label)
    rank_map = config.SEMANTICS["silhouette_width_rank"]
    reports = []
    for source, g in df.groupby("source"):
        wide = g[g.fit_label.isin(WIDE_LABELS)]["bagginess_score"].dropna()
        narrow = g[g.fit_label.isin(NARROW_LABELS)]["bagginess_score"].dropna()
        rep = {
            "source": source,
            "n_rows": int(len(g)),
            "n_wide_titled": int(len(wide)),
            "n_narrow_titled": int(len(narrow)),
            "auc_wide_vs_narrow": (auc(wide, narrow)
                                   if min(len(wide), len(narrow)) >= min_group
                                   else float("nan")),
            "label_score_stats": {
                lab: {"n": int(len(s)), "mean": float(s.mean()),
                      "p10": float(s.quantile(0.1)),
                      "p90": float(s.quantile(0.9))}
                for lab, s in g.dropna(subset=["fit_label"])
                              .groupby("fit_label")["bagginess_score"]
                if len(s)
            },
        }
        if "sem_silhouette_top1" in g:
            rep["spearman_siglip_vs_geometry"] = spearman(
                g["sem_silhouette_top1"].map(rank_map).astype(float),
                g["bagginess_score"])
        reports.append(rep)
    return reports


def plot_distributions(df, out_dir=None):
    """Score distributions per title fit label, one figure per retailer."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out_dir = out_dir or config.REPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    df = df[(df["branch"] == "on_model") & df["geometry_valid"]].copy()
    df["fit_label"] = df["title"].map(extract_fit_label)
    paths = []
    for source, g in df.dropna(subset=["fit_label"]).groupby("source"):
        fig, ax = plt.subplots(figsize=(8, 4.5))
        labels = [l for l, _ in FIT_PATTERNS if l in set(g.fit_label)]
        for lab in labels:
            s = g[g.fit_label == lab]["bagginess_score"].dropna()
            if len(s) >= 3:
                ax.hist(s, bins=30, alpha=0.5, density=True,
                        label=f"{lab} (n={len(s)})")
        ax.set_title(f"{source}: bagginess score by title fit label")
        ax.set_xlabel("bagginess score")
        ax.legend()
        p = os.path.join(out_dir, f"validate_{source}.png")
        fig.savefig(p, dpi=120, bbox_inches="tight")
        plt.close(fig)
        paths.append(p)
    return paths
