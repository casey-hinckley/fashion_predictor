"""Trend analysis over §4 rows: the baggy-bottoms ratio time series.

Two-step sort, matching the study design:
  1. bottoms vs everything else — garment_type_resolved in BOTTOMS_TYPES
     (category hint > siglip, resolved upstream)
  2. within bottoms: baggy vs other — geometric bagginess score when
     geometry_valid (thresholded), else the FashionSigLIP silhouette label

Emits per-period counts and ratios:
  baggy_share_of_bottoms  = baggy bottoms / bottoms      (fit mix shift)
  bottoms_share           = bottoms / all items          (category mix shift)
  baggy_share_of_all      = baggy bottoms / all items

Standardize/compare across sources downstream — never mix sources in one
ratio. All knobs live in TREND so a re-cut never edits code.
"""

import numpy as np
import pandas as pd

TREND = {
    "bottoms_types": {"jeans", "trousers", "shorts"},
    # siglip silhouette labels counted as baggy; "strict" excludes relaxed
    "baggy_labels": {"baggy", "wide leg", "relaxed"},
    "baggy_labels_strict": {"baggy", "wide leg"},
    # cut labels (from calibrated bands) counted as baggy
    "baggy_cut_labels": {"baggy", "wide leg", "relaxed"},
    "baggy_cut_labels_strict": {"baggy", "wide leg"},
    # is_baggy basis:
    #   "calibrated" — nearest ordinal cut band from a TITLE-supervised
    #                  anchor calibration (vision/cut_calibration.py).
    #                  DEFAULT: the boundary is anchored to what "skinny"/
    #                  "slim" titled items vs "baggy"/"relaxed"/"wide leg"
    #                  titled items actually measure, so "wide" means what
    #                  a buyer would call wide.
    #   "archetype"  — nearest UNSUPERVISED geometric cluster (vision/
    #                  cut_clusters.py), zero title text involved. Confirms
    #                  the geometry has one dominant narrow/wide axis (k=2
    #                  beats every finer k on silhouette score) — good for
    #                  validating that finding, NOT recommended as the
    #                  production metric: on the anchor set its "wide"
    #                  cluster also swallows 88% of straight-titled and 74%
    #                  of slim-titled items (unsupervised Euclidean
    #                  clustering on the full profile doesn't reproduce the
    #                  narrow-straight-wide ordering the way the anchored
    #                  scalar band does). Use for exploration/QA, not trends.
    #   "semantic"   — siglip silhouette label (no anchor set needed)
    #   "geometry"   — legacy in-corpus midpoint threshold; DO NOT use on a
    #                  corpus with no narrow examples to anchor against
    #                  (e.g. 2026 Depop resale — see cut_calibration.py)
    "basis": "calibrated",
    "archetypes_path": None,    # None = cut_clusters.DEFAULT_ARCHETYPES_PATH
    # how many of the widest unsupervised clusters (from
    # clusters_narrow_to_wide, read off the archetypes file itself — never
    # a hardcoded cluster id, those are arbitrary per k-means run) count as
    # "wide". 1 = only the single widest cluster.
    "n_wide_archetype_clusters": 1,
    "calibration_path": None,   # None = cut_calibration.DEFAULT_CALIBRATION_PATH
    "baggy_score_min": None,    # explicit threshold overrides calibration
    "period": "M",              # pandas period alias: M, Q, W
    "date_col": "first_seen_date",
}


def _dedupe_products(df):
    """One row per product: prefer geometry-valid rows, then flat_lay."""
    df = df.copy()
    df["_pref"] = (~df["geometry_valid"].astype(bool)).astype(int) * 2 \
        + (df["branch"] != "flat_lay").astype(int)
    df = df.sort_values("_pref").drop_duplicates(
        subset=["product_id", "source"], keep="first")
    return df.drop(columns="_pref")


def calibrate_score_threshold(df, cfg=TREND):
    """Midpoint of median geometric scores: semantically-baggy vs
    semantically-narrow rows (both geometry-valid). Returns None if either
    side is too thin to trust."""
    g = df[df["geometry_valid"].astype(bool)].dropna(
        subset=["bagginess_score"])
    if "sem_silhouette_top1" not in g:
        return None
    baggy = g[g["sem_silhouette_top1"].isin(cfg["baggy_labels"])]
    narrow = g[g["sem_silhouette_top1"].isin({"skinny", "slim", "straight"})]
    if len(baggy) < 10 or len(narrow) < 10:
        return None
    return float((baggy["bagginess_score"].median()
                  + narrow["bagginess_score"].median()) / 2)


def classify_rows(df, cfg=TREND):
    """Adds is_bottoms, is_baggy, is_baggy_strict, baggy_basis, cut_label
    columns (product-level)."""
    df = _dedupe_products(df)
    df["is_bottoms"] = df["garment_type_resolved"].isin(cfg["bottoms_types"])

    sil = df.get("sem_silhouette_top1",
                 pd.Series(index=df.index, dtype=object))
    sem_baggy = sil.isin(cfg["baggy_labels"])
    sem_strict = sil.isin(cfg["baggy_labels_strict"])
    df["cut_label"] = sil        # default: semantic label as the cut

    thresh = cfg["baggy_score_min"]
    geo_ok = pd.Series(False, index=df.index)
    geo_baggy = geo_strict = None
    valid_score = df["geometry_valid"].astype(bool) & df["bagginess_score"].notna()

    if cfg["basis"] == "archetype" and thresh is None:
        from . import cut_clusters
        try:
            archetypes = cut_clusters.load_archetypes(cfg["archetypes_path"])
        except FileNotFoundError:
            archetypes = None    # no archetypes built yet: stays semantic
        if archetypes is not None:
            geo_ok = df["width_profile"].notna() & valid_score
            # nearest_archetype: pure geometry, title-blind — no title text
            # is read anywhere in this branch. clusters_narrow_to_wide is an
            # OBJECTIVE ordering by mean centroid width, computed once at
            # archetype-build time; never a hardcoded cluster id here, since
            # k-means ids are arbitrary per run.
            cluster_id = cut_clusters.nearest_archetype(df, archetypes)
            df["cut_label"] = np.where(geo_ok, cluster_id.map(
                lambda c: f"cluster_{c}" if c is not None else None), sil)
            wide_ids = set(archetypes["clusters_narrow_to_wide"]
                          [-cfg["n_wide_archetype_clusters"]:])
            geo_baggy = cluster_id.isin(wide_ids)
            # archetypes carry no finer distinction than narrow/wide by
            # construction (see cut_clusters.py — k=2 was the statistically
            # best partition); strict has nothing extra to offer, semantic only
            geo_strict = sem_strict
    elif cfg["basis"] == "calibrated" and thresh is None:
        from . import cut_calibration
        try:
            _, calib = cut_calibration.load_calibration(
                cfg["calibration_path"] or
                cut_calibration.DEFAULT_CALIBRATION_PATH)
        except FileNotFoundError:
            calib = None    # no anchor calibration built yet: stays semantic
        if calib is not None:
            geo_ok = valid_score
            # classify_cut: primary bands on bagginess_score, THEN a shape-
            # residual refinement (width-as-function-of-leg-position,
            # de-meaned, compared to anchor centroids) that pulls apart
            # labels the primary score alone couldn't — see
            # cut_calibration.fit_shape_refinement. Rows with NaN
            # bagginess_score (geometry-invalid) match no band and come
            # back None automatically, no pre-masking needed.
            cut_from_score = cut_calibration.classify_cut(df, calib)
            df["cut_label"] = np.where(geo_ok, cut_from_score, sil)
            # a calibrated band can be a POOLED merged_label ("bootcut+
            # relaxed+wide leg+baggy") when the anchor set couldn't
            # separate those cuts geometrically — membership means "any
            # pooled sub-label is in the target set"
            cut_parts = df["cut_label"].fillna("").astype(str).str.split("+")
            geo_baggy = cut_parts.map(
                lambda parts: bool(set(parts) & cfg["baggy_cut_labels"]))
            # the STRICT split (baggy+wide-leg vs bootcut+relaxed) is
            # exactly the distinction the anchor set couldn't resolve
            # within a pooled band — stays semantic on every row
            geo_strict = sem_strict
    elif cfg["basis"] == "geometry" and thresh is None:
        thresh = calibrate_score_threshold(df, cfg)

    # geo_baggy/geo_strict are set above ONLY when the requested basis's
    # reference data (archetypes file / calibration file) was actually
    # found; otherwise fall back to a threshold if one is available, else
    # pure semantic (sil-based) below.
    if geo_baggy is None:
        if thresh is not None:
            geo_ok = valid_score
            geo_baggy = df["bagginess_score"] >= thresh
            geo_strict = geo_baggy
        else:
            geo_baggy = geo_strict = pd.Series(False, index=df.index)

    df["baggy_basis"] = np.where(geo_ok, "geometry", "semantic")
    df["is_baggy"] = df["is_bottoms"] & np.where(geo_ok, geo_baggy, sem_baggy)
    df["is_baggy_strict"] = df["is_bottoms"] & np.where(
        geo_ok, geo_strict, sem_strict)
    df.attrs["baggy_score_threshold"] = thresh
    return df


def trend_table(df, cfg=TREND):
    """Per (source, period) counts and the three ratios."""
    df = classify_rows(df, cfg)
    dates = pd.to_datetime(df[cfg["date_col"]], errors="coerce")
    df = df[dates.notna()].assign(
        period=dates[dates.notna()].dt.to_period(cfg["period"]).astype(str))

    df["_gv_bottoms"] = df.is_bottoms & df.geometry_valid.astype(bool)
    geo = df[df["_gv_bottoms"]]
    med_score = (geo.groupby(["source", "period"])["bagginess_score"]
                 .median().rename("median_bagginess"))

    out = (df.groupby(["source", "period"])
             .agg(n_items=("product_id", "size"),
                  n_bottoms=("is_bottoms", "sum"),
                  n_baggy_bottoms=("is_baggy", "sum"),
                  n_baggy_strict=("is_baggy_strict", "sum"),
                  n_geom_valid_bottoms=("_gv_bottoms", "sum"))
             .join(med_score, on=["source", "period"])
             .reset_index())
    out["bottoms_share"] = out.n_bottoms / out.n_items
    out["baggy_share_of_bottoms"] = np.where(
        out.n_bottoms > 0, out.n_baggy_bottoms / out.n_bottoms, np.nan)
    out["baggy_share_strict"] = np.where(
        out.n_bottoms > 0, out.n_baggy_strict / out.n_bottoms, np.nan)
    out["baggy_share_of_all"] = out.n_baggy_bottoms / out.n_items
    out.attrs["baggy_score_threshold"] = df.attrs.get("baggy_score_threshold")
    return out


def summarize(rows_path, cfg=TREND):
    df = pd.read_parquet(rows_path)
    table = trend_table(df, cfg)
    return {
        "threshold": table.attrs.get("baggy_score_threshold"),
        "table": table,
    }
