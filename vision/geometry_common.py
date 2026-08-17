"""Geometry utilities shared by both branches: fixed-length profile
resampling, scalar extraction, the bagginess projection. Pure numpy."""

import numpy as np

from . import config

N_POINTS = config.GEOMETRY["profile_points"]


def resample_profile(t, w, n=N_POINTS):
    """Resample a (t, width) sequence onto n evenly spaced points spanning
    [t.min(), t.max()]. Returns (t_grid, w_grid) float32."""
    t = np.asarray(t, dtype=float)
    w = np.asarray(w, dtype=float)
    order = np.argsort(t)
    t, w = t[order], w[order]
    t_grid = np.linspace(t[0], t[-1], n)
    return t_grid.astype(np.float32), np.interp(t_grid, t, w).astype(np.float32)


def average_legs(left_t, left_w, right_t, right_w, n=N_POINTS):
    """Resample each leg to n points on its own span, average, and report the
    L/R disagreement (mean abs difference of the resampled profiles)."""
    _, lw = resample_profile(left_t, left_w, n)
    _, rw = resample_profile(right_t, right_w, n)
    avg = (lw + rw) / 2.0
    disagreement = float(np.mean(np.abs(lw - rw)))
    return avg, disagreement


def profile_scalars(profile, hip_width, thigh_t=None, knee_t=None):
    """Named ratios off the RAW (unnormalized) leg-averaged profile.
    profile[i] lives at t = i/(n-1) of the profile's own span."""
    thigh_t = config.GEOMETRY["thigh_t"] if thigh_t is None else thigh_t
    knee_t = config.GEOMETRY["knee_t"] if knee_t is None else knee_t
    n = len(profile)
    grid = np.linspace(0.0, 1.0, n)
    thigh = float(np.interp(thigh_t, grid, profile))
    knee = float(np.interp(knee_t, grid, profile))
    hem = float(np.median(profile[-3:]))    # robust to a noisy last sample
    hip = float(hip_width) if hip_width else float("nan")
    return {
        "thigh_hip_ratio": thigh / hip,
        "knee_hip_ratio": knee / hip,
        "hem_hip_ratio": hem / hip,
        "hem_knee_ratio": hem / knee if knee > 0 else float("nan"),
    }


def bagginess_score(width_profile, t_grid=None, spec=None):
    """Scalar projection of the normalized width profile, defined in config.
    v1: mean normalized width over t >= t_min. Rows always store the full
    profile, so redefining this never requires re-parsing images."""
    spec = spec or config.BAGGINESS
    p = np.asarray(width_profile, dtype=float)
    t = (np.linspace(0.0, 1.0, len(p)) if t_grid is None
         else np.asarray(t_grid, dtype=float))
    if spec["type"] == "mean":
        sel = t >= spec.get("t_min", 0.0)
        return float(np.mean(p[sel])) if sel.any() else float("nan")
    if spec["type"] == "projection":     # future: corpus-fit PC1 weights
        wvec = np.asarray(spec["weights"], dtype=float)
        return float(np.dot(p, wvec))
    raise ValueError(f"unknown bagginess spec type {spec['type']!r}")


def fit_leg_axis(ys, mid_xs):
    """Least-squares line x = slope*y + b through per-row run midpoints.
    Returns (slope, intercept, cos_theta) where theta is the axis angle from
    vertical — horizontal widths overestimate true width by 1/cos(theta)."""
    ys = np.asarray(ys, dtype=float)
    mid_xs = np.asarray(mid_xs, dtype=float)
    if ys.size < 2:
        return 0.0, float(mid_xs[0]) if mid_xs.size else 0.0, 1.0
    slope, intercept = np.polyfit(ys, mid_xs, 1)
    cos_theta = 1.0 / np.sqrt(1.0 + slope * slope)
    return float(slope), float(intercept), float(cos_theta)
