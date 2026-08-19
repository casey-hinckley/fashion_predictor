"""Acceptance test (mirrors baggy §3.6): does the semantic polka-dot score
separate products a human would call polka-dot from those they wouldn't?

Ground truth is weak — the product TITLE. Titles that name the pattern
("polka dot", "polka-dot", "dotted", "spotty") are weak positives; titles that
name a DIFFERENT pattern (striped/floral/plaid/...) are weak negatives. Titles
naming no pattern are unlabeled and excluded (absence in a title is not
evidence of absence in the garment).

Per source we report, on the labeled subset:
  n_pos / n_neg          weak-label support
  auc                    P(target_prob(pos) > target_prob(neg)) — rank-based,
                         no sklearn; 0.5 = no separation
  precision / recall     of the per-image is_target flag vs the title label
Sources with too little labeled support (or poor AUC) must not enter the
trend — same rule as the baggy validation. Run on every version bump.
"""

import re

import numpy as np
import pandas as pd

from . import analysis, config

# weak positive: title explicitly names polka dots / spots-as-pattern
POS_PATTERNS = [r"polka", r"\bpolka.?dot", r"\bdotted\b", r"\bspotty\b",
                r"\bspotted\b"]
# weak negative: title names a competing pattern (so it's pattern-labeled but
# not polka) — a much cleaner negative than "title mentions no pattern"
NEG_PATTERNS = [r"\bstripe", r"\bfloral\b", r"\bplaid\b", r"\bcheck(ered)?\b",
                r"\bgingham\b", r"\banimal print\b", r"\bleopard\b",
                r"\bzebra\b", r"\bcamo", r"\btie.?dye\b", r"\bpaisley\b",
                r"\bcolou?rblock\b"]

_POS = re.compile("|".join(POS_PATTERNS), re.IGNORECASE)
_NEG = re.compile("|".join(NEG_PATTERNS), re.IGNORECASE)


def title_label(title):
    """+1 weak positive, 0 weak negative, None unlabeled."""
    if not isinstance(title, str):
        return None
    if _POS.search(title):
        return 1
    if _NEG.search(title):
        return 0
    return None


def _auc(pos_scores, neg_scores):
    """Mann-Whitney U / (n_pos*n_neg) — probability a positive outranks a
    negative, ties counted as 0.5. Returns None if either side is empty."""
    pos = np.asarray(pos_scores, dtype=float)
    neg = np.asarray(neg_scores, dtype=float)
    if len(pos) == 0 or len(neg) == 0:
        return None
    allv = np.concatenate([pos, neg])
    ranks = pd.Series(allv).rank(method="average").to_numpy()
    r_pos = ranks[:len(pos)].sum()
    u = r_pos - len(pos) * (len(pos) + 1) / 2.0
    return float(u / (len(pos) * len(neg)))


def validate_rows(df, cfg=analysis.TREND, min_support=10):
    """Per-source acceptance report on the title-labeled subset. Uses the
    product-level aggregation (so validation matches how the trend counts)."""
    prod = analysis.aggregate_products(df, cfg)
    # aggregate_products dropped the title; rejoin one title per product
    titles = (df.sort_values("image_path")
                .groupby(["product_id", "source"])["title"].first()
                .reset_index())
    prod = prod.merge(titles, on=["product_id", "source"], how="left")
    prod["label"] = prod["title"].map(title_label)

    reports = {}
    for source, g in prod.groupby("source"):
        lab = g[g["label"].notna()]
        n_pos = int((lab["label"] == 1).sum())
        n_neg = int((lab["label"] == 0).sum())
        auc = _auc(lab.loc[lab.label == 1, "target_prob"],
                   lab.loc[lab.label == 0, "target_prob"])
        pred = lab["is_target"].astype(bool)
        truth = lab["label"] == 1
        tp = int((pred & truth).sum())
        fp = int((pred & ~truth).sum())
        fn = int((~pred & truth).sum())
        reports[source] = {
            "n_products": int(len(g)),
            "n_labeled": int(len(lab)),
            "n_title_pos": n_pos,
            "n_title_neg": n_neg,
            "auc": auc,
            "precision": tp / (tp + fp) if (tp + fp) else None,
            "recall": tp / (tp + fn) if (tp + fn) else None,
            "trustworthy": bool(n_pos >= min_support and n_neg >= min_support
                                and auc is not None and auc >= 0.70),
        }
    return reports
