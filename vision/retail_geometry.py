"""Retail branch §3.4–3.5 — leg-axis width measurement on on-model photos.

Leg axes are the hip->knee->ankle polylines (arc-length parametrized). Mask
pixels below the hip line are assigned to the nearer polyline; widths are
cast along the LOCAL NORMAL through only that leg's pixels, with the same
gap-merge tolerance as flat lay (parses have holes at pockets/seams) and
unknown-pixel bridging (bags/scarves occlude, they don't end the garment).

Scale normalization divides by the shoulder-to-hip-midpoint distance —
body-derived and trend-independent. On headless / waist-down crops (no
shoulders) it falls back to the femur (hip->knee) length rescaled to that
torso distance by the empirical median torso/femur, recorded as
scale_ref="hip_knee_femur". NEVER normalize by a garment-derived length.
Pure numpy; models live in pose.py / retail_parse.py.
"""

import numpy as np

from . import cache, config, geometry_common, maskops, reasons

R = config.RETAIL
G = config.GEOMETRY


# ------------------------------------------------------------ polyline utils

def _polyline(lms, side):
    return np.array([lms[f"{side}_hip"][:2], lms[f"{side}_knee"][:2],
                     lms[f"{side}_ankle"][:2]], dtype=float)


def _arc(poly):
    seg = np.diff(poly, axis=0)
    lens = np.linalg.norm(seg, axis=1)
    total = lens.sum()
    return seg, lens, total


def _point_normal_at(poly, t):
    """Point, unit tangent, unit normal at arc-length fraction t."""
    seg, lens, total = _arc(poly)
    s = np.clip(t, 0.0, 1.0) * total
    cum = np.concatenate(([0.0], np.cumsum(lens)))
    i = min(int(np.searchsorted(cum[1:], s, side="right")), len(seg) - 1)
    frac = (s - cum[i]) / max(lens[i], 1e-9)
    p = poly[i] + frac * seg[i]
    tan = seg[i] / max(lens[i], 1e-9)
    normal = np.array([-tan[1], tan[0]])
    return p, tan, normal


def _pixel_t_and_dist(xs, ys, poly):
    """Per-pixel (arc fraction t, distance) to the nearest polyline point."""
    seg, lens, total = _arc(poly)
    cum = np.concatenate(([0.0], np.cumsum(lens)))
    best_d = np.full(xs.shape, np.inf)
    best_t = np.zeros(xs.shape)
    p = np.c_[xs, ys].astype(float)
    for i in range(len(seg)):
        a, ab, L = poly[i], seg[i], max(lens[i], 1e-9)
        tt = np.clip(((p - a) @ ab) / (L * L), 0.0, 1.0)
        closest = a + tt[:, None] * ab
        d = np.linalg.norm(p - closest, axis=1)
        upd = d < best_d
        best_d[upd] = d[upd]
        best_t[upd] = (cum[i] + tt[upd] * L) / max(total, 1e-9)
    return best_t, best_d


def _ray_width(mask, unknown, p, normal, halfwidth, gap_tol, min_len):
    """Width along the normal through p: the merged run containing the axis
    point (unknown pixels bridged). 0.0 when the ray misses the garment."""
    offsets = np.arange(-halfwidth, halfwidth + 1)
    coords = p[None, :] + offsets[:, None] * normal[None, :]
    xs = np.round(coords[:, 0]).astype(int)
    ys = np.round(coords[:, 1]).astype(int)
    ok = (xs >= 0) & (xs < mask.shape[1]) & (ys >= 0) & (ys < mask.shape[0])
    vals = np.zeros(offsets.shape, dtype=bool)
    unk = np.zeros(offsets.shape, dtype=bool)
    vals[ok] = mask[ys[ok], xs[ok]]
    unk[ok] = unknown[ys[ok], xs[ok]]
    vals = maskops.bridge_unknown(vals, unk)
    center = halfwidth      # index of offset 0
    for a, b in maskops.runs_1d(vals, gap_tol, min_len):
        if a <= center < b:
            return float(b - a)
    return 0.0


# ------------------------------------------------------------ measurement

def on_model_geometry(mask, unknown, lms, garment_type, parse_confidence):
    """-> geometry dict mirroring depop's flat_lay_geometry: ok flag, reason
    code, normalized 24-point profile, scalars, t_hem, parse_confidence."""
    out = {"ok": False, "reject_reason": None,
           "parse_confidence": parse_confidence, "t_hem": None}

    if parse_confidence < R["parse_confidence_min"]:
        out["reject_reason"] = reasons.LOW_PARSE_CONFIDENCE
        return out

    # crossed legs: ankle x-order flipped vs hip x-order. Comparing orders
    # (not raw left/right) keeps this correct under mirroring — landmark
    # left/right are the SUBJECT's sides.
    hip_order = np.sign(lms["left_hip"][0] - lms["right_hip"][0])
    ankle_order = np.sign(lms["left_ankle"][0] - lms["right_ankle"][0])
    if hip_order != 0 and ankle_order != 0 and hip_order != ankle_order:
        out["reject_reason"] = reasons.CROSSED_LEGS
        return out

    from . import pose as pose_mod
    polys = {"left": _polyline(lms, "left"), "right": _polyline(lms, "right")}
    hip_mid = (np.asarray(lms["left_hip"][:2])
               + np.asarray(lms["right_hip"][:2])) / 2

    if pose_mod.shoulders_reliable(lms):
        # shoulders present: frontal gate + torso (shoulder->hip-mid) scale
        ratio = pose_mod.frontal_ratio(lms)
        lo, hi = R["frontal_ratio_band"]
        if ratio is None or not (lo * R["frontal_ratio_norm"] <= ratio
                                 <= hi * R["frontal_ratio_norm"]):
            out["reject_reason"] = reasons.TURNED_POSE
            return out
        sho_mid = (np.asarray(lms["left_shoulder"][:2])
                   + np.asarray(lms["right_shoulder"][:2])) / 2
        body_axis = hip_mid - sho_mid                    # points down the torso
        scale = float(np.linalg.norm(body_axis))         # trend-independent
        scale_ref = "shoulder_hip_midpoint"
    else:
        # waist-down crop: no shoulders. Frontal proxy on hip-sep/femur, and a
        # femur-derived scale rescaled to the shoulder->hip torso so bagginess
        # stays comparable to shoulder-present rows.
        if not R.get("waist_down_enabled", True):
            out["reject_reason"] = reasons.TURNED_POSE
            return out
        proxy = pose_mod.hipsep_femur_ratio(lms)
        lo, hi = R["hipsep_femur_band"]
        if proxy is None or not (lo <= proxy <= hi):
            out["reject_reason"] = reasons.TURNED_POSE
            return out
        knee_mid = (np.asarray(lms["left_knee"][:2])
                    + np.asarray(lms["right_knee"][:2])) / 2
        femur = (np.linalg.norm(np.asarray(lms["left_hip"][:2])
                                - np.asarray(lms["left_knee"][:2]))
                 + np.linalg.norm(np.asarray(lms["right_hip"][:2])
                                  - np.asarray(lms["right_knee"][:2]))) / 2
        body_axis = knee_mid - hip_mid                   # points down the legs
        scale = float(femur * R["femur_torso_ratio"])
        scale_ref = "hip_knee_femur"
    if scale < 1e-6:
        out["reject_reason"] = reasons.TURNED_POSE
        return out
    out["scale_ref"] = scale_ref

    # ---- assign mask pixels below the hip line to the nearer leg polyline
    ys_all, xs_all = np.nonzero(mask)
    below = ys_all > hip_mid[1]
    xs_b, ys_b = xs_all[below], ys_all[below]
    if xs_b.size == 0:
        out["reject_reason"] = reasons.NO_LEG_PIXELS
        return out
    t_l, d_l = _pixel_t_and_dist(xs_b, ys_b, polys["left"])
    t_r, d_r = _pixel_t_and_dist(xs_b, ys_b, polys["right"])
    to_left = d_l <= d_r

    areas = {"left": int(to_left.sum()), "right": int((~to_left).sum())}
    if min(areas.values()) == 0:
        out["reject_reason"] = reasons.NO_LEG_PIXELS
        return out
    area_ratio = areas["left"] / areas["right"]
    lo_a, hi_a = R["leg_area_ratio_bounds"]
    if not (lo_a <= area_ratio <= hi_a):
        out.update(reject_reason=reasons.LEG_AREA_ASYMMETRY,
                   leg_area_ratio=float(area_ratio))
        return out

    # per-leg mask images (rays must see only that leg's pixels)
    leg_masks, leg_t = {}, {"left": t_l[to_left], "right": t_r[~to_left]}
    for side, sel in (("left", to_left), ("right", ~to_left)):
        m = np.zeros_like(mask)
        m[ys_b[sel], xs_b[sel]] = True
        leg_masks[side] = m

    # gap tolerance in garment-width units, as in flat lay
    max_width = int(mask.sum(axis=1).max())
    gap_tol = max(1, int(round(G["gap_tol_frac"] * max_width)))
    min_len = max(1, int(round(G["min_run_frac"] * max_width)))
    halfwidth = int(R["ray_halfwidth_frac"] * min(mask.shape))

    # ---- per-leg width profile along the polyline
    per_leg, t_hems, knee_ts = {}, {}, {}
    for side in ("left", "right"):
        poly = polys[side]
        _, lens, total = _arc(poly)
        knee_ts[side] = lens[0] / max(total, 1e-9)
        t_hem = float(np.percentile(leg_t[side], R["t_hem_percentile"]))
        t_hems[side] = t_hem
        if t_hem <= R["t_start"]:
            out.update(reject_reason=reasons.HEM_ABOVE_KNEE, t_hem=t_hem)
            return out
        ts = np.linspace(R["t_start"], t_hem, 48)
        ws = []
        for t in ts:
            p, _, n = _point_normal_at(poly, t)
            ws.append(_ray_width(leg_masks[side], unknown, p, n,
                                 halfwidth, gap_tol, min_len))
        per_leg[side] = (ts, np.asarray(ws))

    t_hem = float(np.mean(list(t_hems.values())))
    t_knee = float(np.mean(list(knee_ts.values())))
    out["t_hem"] = t_hem

    # hem above knee on a full-length garment = cropped mask / parse failure
    if garment_type in R["full_length_types"] and \
            t_hem < t_knee + R["hem_above_knee_margin"]:
        out["reject_reason"] = reasons.HEM_ABOVE_KNEE
        return out

    raw24, lr_px = geometry_common.average_legs(*per_leg["left"],
                                               *per_leg["right"])

    # discontinuity: a step > 30% of local width = occluder / parse hole
    local = np.maximum(raw24[:-1], 1e-6)
    if raw24.size > 1 and float(np.max(np.abs(np.diff(raw24)) / local)) \
            > R["width_discontinuity_max"]:
        out["reject_reason"] = reasons.WIDTH_DISCONTINUITY
        return out

    # ---- hip width: single combined width perpendicular to the body axis
    # (torso when shoulders are present, else the hip->knee leg direction)
    torso = body_axis / max(np.linalg.norm(body_axis), 1e-9)
    hip_normal = np.array([-torso[1], torso[0]])
    hip_width = _ray_width(mask, unknown, hip_mid, hip_normal,
                           halfwidth, gap_tol, min_len)

    # ---- rise (waist -> crotch relative to garment length), best effort:
    # crotch = first sustained two-run row below the hip line. A genuinely
    # closed leg gap (very baggy) yields NaN — recorded, never rejected.
    rise = float("nan")
    y_top_rows = np.flatnonzero(mask.any(axis=1))
    if y_top_rows.size:
        y_top, y_bot = int(y_top_rows[0]), int(y_top_rows[-1])
        counts, _ = maskops.row_run_counts(mask, gap_tol, min_len)
        k = max(1, int(round(G["crotch_persist_frac"] * max(1, y_bot - y_top))))
        is2 = counts == 2
        for y in range(int(hip_mid[1]), y_bot - k + 1):
            if is2[y:y + k].all():
                rise = (y - y_top) / max(1, y_bot - y_top)
                break

    lr_norm = lr_px / hip_width if hip_width > 0 else float("inf")
    out.update(
        ok=True,
        raw_profile=raw24,
        width_profile=(raw24 / scale).astype(np.float32),
        lr_disagreement=float(lr_norm),
        hip_width_px=float(hip_width),
        scale_px=scale,
        scale_ref=scale_ref,
        rise=rise,
        leg_area_ratio=float(area_ratio),
    )
    if lr_norm > G["lr_disagreement_max"]:
        out.update(ok=False, reject_reason=reasons.LR_DISAGREEMENT)
        return out

    # scalar positions on the profile's own [0,1] span ([t_start, t_hem])
    span = max(t_hem - R["t_start"], 1e-9)
    rel_knee = float(np.clip((t_knee - R["t_start"]) / span, 0.0, 1.0))
    out.update(geometry_common.profile_scalars(
        raw24, hip_width, thigh_t=0.0, knee_t=rel_knee))
    return out


def geometry_stage(image_path, garment_type, force=False):
    """Cached end-to-end for one selected image: pose + parse -> measure."""
    from . import pose, retail_parse
    ihash = cache.image_hash(image_path)
    key = f"{ihash}_{garment_type}"

    def run():
        det = pose.detect(image_path)
        parsed = retail_parse.parse_stage(image_path, garment_type)
        return on_model_geometry(parsed["mask"], parsed["unknown"],
                                 det["landmarks"], garment_type,
                                 parsed["parse_confidence"])

    return cache.cached("retail_geometry", key, run, force=force)
