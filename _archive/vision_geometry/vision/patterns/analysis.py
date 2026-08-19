"""Trend analysis over pattern rows: the polka-dot share time series.

Design mirrors the baggy analysis, but the sort is one step (pattern), not
two, and there is no geometry basis — the semantic vector IS the measurement.

  1. aggregate per-image rows to one vector per product (mean of the product's
     image vectors, optionally excluding detail crops)
  2. a product is "target pattern" when the aggregated vector's argmax is the
     target term AND its probability clears the floor
  3. per (source, period): target share + the FULL pattern-mix shares (every
     term's share of products), since the softmax gives them for free

Following the study's relative-distribution framing: never mix sources in one
share; the number to trust is each source's share MOVING over time, not its
absolute level (SigLIP's per-term bias is a source-invariant offset). All
knobs live in TREND so a re-cut never edits code.
"""

import numpy as np
import pandas as pd

from . import config

TREND = {
    "target_term": None,        # None -> config.TARGET_TERM
    "prob_min": None,           # None -> config.DETECT["prob_min"]
    # presentation modes dropped before aggregation (close-up fabric crops
    # over-state pattern prevalence). None -> config.DETECT["exclude_modes"].
    "exclude_modes": None,
    # product aggregation across its images: "mean" (robust, default) or
    # "max" (any image showing the pattern flags the product).
    "aggregate": "mean",
    "period": "M",              # pandas period alias: M, Q, W
    "date_col": "first_seen_date",
    # emit per-term share columns for every pattern term, not just the target
    "emit_full_mix": True,
}


def _cfg(cfg, key, fallback):
    v = cfg.get(key)
    return fallback if v is None else v


def _terms(df):
    """Pattern term order — from the row provenance, so analysis stays aligned
    with whatever vocab produced the rows (never a hardcoded list)."""
    if "pattern_terms" in df and df["pattern_terms"].notna().any():
        return df["pattern_terms"].dropna().iloc[0].split("|")
    return config.pattern_terms()


def aggregate_products(df, cfg=TREND):
    """One row per (product_id, source) with the mean/max pattern vector and
    the resulting target flag. Returns a product-level DataFrame."""
    terms = _terms(df)
    target = _cfg(cfg, "target_term", config.TARGET_TERM)
    prob_min = _cfg(cfg, "prob_min", config.DETECT["prob_min"])
    exclude = set(_cfg(cfg, "exclude_modes", config.DETECT["exclude_modes"]))

    d = df.copy()
    if exclude and "presentation_mode" in d:
        keep = ~d["presentation_mode"].isin(exclude)
        # never drop a product entirely: if excluding leaves it imageless,
        # fall back to all of its images
        counts = keep.groupby(d["product_id"]).transform("sum")
        d = d[keep | (counts == 0)]

    mat = np.vstack(d["pattern_vector"].map(
        lambda v: np.asarray(v, dtype=np.float32)).to_numpy())
    vec_df = pd.DataFrame(mat, columns=[f"p__{t}" for t in terms], index=d.index)
    d = pd.concat([d[["product_id", "source", cfg["date_col"]]], vec_df], axis=1)

    agg = "max" if cfg["aggregate"] == "max" else "mean"
    grp = d.groupby(["product_id", "source"], as_index=False).agg(
        {**{c: agg for c in vec_df.columns},
         cfg["date_col"]: "first"})

    pcols = [f"p__{t}" for t in terms]
    argmax = grp[pcols].to_numpy().argmax(axis=1)
    grp["pattern_top1"] = [terms[i] for i in argmax]
    grp["target_prob"] = grp[f"p__{target}"]
    grp["is_target"] = (grp["pattern_top1"] == target) & \
        (grp["target_prob"] >= prob_min)
    grp.attrs["terms"] = terms
    grp.attrs["target"] = target
    return grp


def trend_table(df, cfg=TREND):
    """Per (source, period): product counts, target share, and (optionally)
    every pattern's share of products."""
    prod = aggregate_products(df, cfg)
    terms = prod.attrs["terms"]
    target = prod.attrs["target"]

    dates = pd.to_datetime(prod[cfg["date_col"]], errors="coerce")
    prod = prod[dates.notna()].assign(
        period=dates[dates.notna()].dt.to_period(cfg["period"]).astype(str))

    out = (prod.groupby(["source", "period"])
               .agg(n_products=("product_id", "size"),
                    n_target=("is_target", "sum"),
                    mean_target_prob=("target_prob", "mean"))
               .reset_index())
    out["target_term"] = target
    out["target_share"] = np.where(
        out.n_products > 0, out.n_target / out.n_products, np.nan)

    if cfg["emit_full_mix"]:
        # share of products whose argmax is each term
        top = prod.assign(period=prod["period"])
        mix = (top.groupby(["source", "period", "pattern_top1"])
                  .size().rename("n").reset_index())
        wide = mix.pivot_table(index=["source", "period"],
                               columns="pattern_top1", values="n",
                               fill_value=0)
        wide = wide.reindex(columns=terms, fill_value=0)
        shares = wide.div(wide.sum(axis=1), axis=0)
        shares.columns = [f"share__{t}" for t in shares.columns]
        out = out.merge(shares.reset_index(), on=["source", "period"],
                        how="left")
    return out


def summarize(rows_path, cfg=TREND):
    df = pd.read_parquet(rows_path)
    table = trend_table(df, cfg)
    return {
        "target_term": _cfg(cfg, "target_term", config.TARGET_TERM),
        "prob_min": _cfg(cfg, "prob_min", config.DETECT["prob_min"]),
        "aggregate": cfg["aggregate"],
        "table": table,
    }
