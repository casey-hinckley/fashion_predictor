"""Depop branch §2.2–2.5 — flat-lay geometry: orientation, run-count scan,
leg width profile, gating. Pure numpy/scipy on binary masks; the model-backed
mask lives in depop_mask.py. Reject with a reason code, never impute."""

import numpy as np
from scipy import ndimage

from . import cache, config, geometry_common, maskops, reasons

G = config.GEOMETRY


# ---------------------------------------------------------------- orientation

def _principal_angle(mask):
    """Angle (deg) of the mask's principal axis measured from vertical,
    in (x, y) pixel coords."""
    ys, xs = np.nonzero(mask)
    pts = np.c_[xs - xs.mean(), ys - ys.mean()]
    cov = pts.T @ pts / len(pts)
    evals, evecs = np.linalg.eigh(cov)
    vx, vy = evecs[:, int(np.argmax(evals))]
    if vy < 0:
        vx, vy = -vx, -vy
    return float(np.degrees(np.arctan2(vx, vy)))


def _resolve_flip(rot, orient_fallback=None):
    """Resolve the 180° ambiguity of a vertically straightened mask: the
    waist end is the end where the widest single run sits closest to the
    extremity. orient_fallback() -> "top"|"bottom"|None is the FashionSigLIP
    zero-shot hook for the ambiguous band."""
    counts, max_run = maskops.row_run_counts(rot, gap_tol=0, min_len=1)
    rows = np.flatnonzero(counts > 0)
    if rows.size == 0:
        return rot, False, True
    y0, y1 = rows[0], rows[-1]
    rel = (int(np.argmax(max_run)) - y0) / max(1, y1 - y0)

    lo, hi = G["orient_ambiguous_band"]
    flipped, ambiguous = False, False
    if rel > hi:
        flipped = True                      # waist at bottom -> flip
    elif rel >= lo:                          # widest run near the middle
        side = orient_fallback() if orient_fallback else None
        if side == "bottom":
            flipped = True
        elif side != "top":
            ambiguous = True
    if flipped:
        rot = np.flipud(rot)
    return rot, flipped, ambiguous


def straighten(mask, orient_fallback=None):
    """Rotate so the PCA principal axis is vertical, then resolve the 180°
    flip. -> {"mask", "angle_deg", "flipped", "ambiguous"}

    Caveat handled by the caller: on heavily splayed flat lays the x-variance
    can exceed the y-variance, making the principal axis horizontal — the
    run scan then fails and flat_lay_geometry retries rotated 90°."""
    angle = _principal_angle(mask)
    rot = ndimage.rotate(mask.astype(np.uint8), angle,
                         reshape=True, order=0).astype(bool)
    # rotation sign conventions differ by axis layout — verify, don't trust
    if abs(_principal_angle(rot)) > abs(_principal_angle(mask)) or \
       abs(_principal_angle(rot)) > 2.0:
        alt = ndimage.rotate(mask.astype(np.uint8), -angle,
                             reshape=True, order=0).astype(bool)
        if abs(_principal_angle(alt)) < abs(_principal_angle(rot)):
            rot = alt
    rot, flipped, ambiguous = _resolve_flip(rot, orient_fallback)
    return {"mask": rot, "angle_deg": angle, "flipped": flipped,
            "ambiguous": ambiguous}


# ---------------------------------------------------------------- run scan

def run_scan(mask):
    """§2.3 row-by-row run-length scan of the straightened mask.

    -> {"ok", "reject_reason", "y_waist", "y_crotch", "y_hem", "rise",
        "gap_tol", "min_len", "counts", "max_run", "hip_width_px"}"""
    counts0, _ = maskops.row_run_counts(mask, gap_tol=0, min_len=1)
    widths0 = mask.sum(axis=1)
    max_width = int(widths0.max()) if widths0.size else 0
    if max_width == 0:
        return {"ok": False, "reject_reason": reasons.NO_TWO_RUNS}
    gap_tol = max(1, int(round(G["gap_tol_frac"] * max_width)))
    min_len = max(1, int(round(G["min_run_frac"] * max_width)))
    counts, max_run = maskops.row_run_counts(mask, gap_tol, min_len)

    rows = np.flatnonzero(counts > 0)
    y_waist, y_bottom = int(rows[0]), int(rows[-1])
    height = y_bottom - y_waist
    k = max(1, int(round(G["crotch_persist_frac"] * height)))

    # crotch = first row where count==2 and stays 2 for the next k rows
    is2 = counts == 2
    y_crotch = None
    for y in range(y_waist, y_bottom - k + 1):
        if is2[y:y + k].all():
            y_crotch = y
            break
    if y_crotch is None:
        return {"ok": False, "reject_reason": reasons.NO_TWO_RUNS,
                "counts": counts, "y_waist": y_waist}
    y_hem = int(np.flatnonzero(is2).max())

    below = counts[y_crotch:y_hem + 1]
    unstable_frac = float(np.mean(below != 2)) if below.size else 1.0
    if unstable_frac > G["unstable_row_frac_max"]:
        return {"ok": False, "reject_reason": reasons.RUN_COUNT_UNSTABLE,
                "counts": counts, "y_waist": y_waist, "y_crotch": y_crotch,
                "y_hem": y_hem, "unstable_frac": unstable_frac}

    # hip width = max single-run width above the crotch (normalizer)
    hip_width = int(max_run[y_waist:y_crotch + 1].max()) if y_crotch > y_waist \
        else int(max_run[y_crotch])
    rise = (y_crotch - y_waist) / max(1, y_hem - y_waist)
    if rise > G["rise_max"]:
        return {"ok": False, "reject_reason": reasons.CROTCH_TOO_LOW,
                "counts": counts, "y_waist": y_waist, "y_crotch": y_crotch,
                "y_hem": y_hem, "rise": float(rise)}
    return {"ok": True, "reject_reason": None,
            "y_waist": y_waist, "y_crotch": y_crotch, "y_hem": y_hem,
            "rise": float(rise), "gap_tol": gap_tol, "min_len": min_len,
            "counts": counts, "max_run": max_run,
            "hip_width_px": float(hip_width),
            "unstable_frac": unstable_frac}


# ---------------------------------------------------------------- leg profile

def leg_profile(mask, scan):
    """§2.4 per-leg width profile, measured PERPENDICULAR to each leg's
    fitted axis — flat lays splay the legs and horizontal width overestimates
    by 1/cos(theta), worst at the hem, exactly where the baggy signal lives.

    -> {"ok", "reject_reason", "width_profile" (normalized 24), "raw_profile",
        "lr_disagreement", "hip_width_px", scalars...}"""
    y_crotch, y_hem = scan["y_crotch"], scan["y_hem"]
    gap_tol, min_len = scan["gap_tol"], scan["min_len"]
    hip = scan["hip_width_px"]

    legs = {"left": {"y": [], "mid": [], "w": []},
            "right": {"y": [], "mid": [], "w": []}}
    for y in range(y_crotch, y_hem + 1):
        rr = maskops.runs_1d(mask[y], gap_tol, min_len)
        if len(rr) != 2:
            continue
        rr = sorted(rr, key=lambda r: (r[0] + r[1]) / 2)
        for side, (a, b) in zip(("left", "right"), rr):
            legs[side]["y"].append(y)
            legs[side]["mid"].append((a + b) / 2)
            legs[side]["w"].append(b - a)

    if min(len(legs["left"]["y"]), len(legs["right"]["y"])) < 2:
        return {"ok": False, "reject_reason": reasons.NO_TWO_RUNS}

    span = max(1, y_hem - y_crotch)
    per_leg = {}
    for side, d in legs.items():
        ys = np.asarray(d["y"], dtype=float)
        _, _, cos_theta = geometry_common.fit_leg_axis(ys, d["mid"])
        w_perp = np.asarray(d["w"], dtype=float) * cos_theta
        # angled hems end in a corner sliver (width -> a few px over the last
        # rows); trim trailing rows below half this leg's median width so the
        # hem sample measures the hem, not the corner
        med = np.median(w_perp)
        last = len(w_perp)
        while last > 2 and w_perp[last - 1] < 0.5 * med:
            last -= 1
        ys, w_perp = ys[:last], w_perp[:last]
        t = (ys - y_crotch) / span
        per_leg[side] = (t, w_perp)

    raw24, lr_px = geometry_common.average_legs(*per_leg["left"],
                                               *per_leg["right"])
    lr_norm = lr_px / hip if hip > 0 else float("inf")
    out = {
        "ok": True, "reject_reason": None,
        "raw_profile": raw24,
        "width_profile": (raw24 / hip).astype(np.float32),
        "lr_disagreement": float(lr_norm),
        "hip_width_px": float(hip),
        "rise": scan["rise"],
    }
    out.update(geometry_common.profile_scalars(raw24, hip))
    if lr_norm > G["lr_disagreement_max"]:
        out["ok"] = False
        out["reject_reason"] = reasons.LR_DISAGREEMENT
    return out


# ---------------------------------------------------------------- end-to-end

def flat_lay_geometry(mask, area_frac=None, orient_fallback=None):
    """mask -> full flat-lay geometry result. Never raises on bad garments —
    returns ok=False + reason code, keeping whatever was measurable."""
    if area_frac is None:
        area_frac = float(np.mean(mask))
    lo, hi = G["mask_area_bounds"]
    if not (lo <= area_frac <= hi):
        return {"ok": False, "reject_reason": reasons.MASK_AREA_IMPLAUSIBLE,
                "area_frac": area_frac}

    o = straighten(mask, orient_fallback=orient_fallback)

    # candidate orientations: PCA-vertical, then rotated 90° (PCA picks the
    # horizontal axis on heavily splayed flat lays — which skew baggy, so
    # rejecting them would bias exactly the trend variable)
    first_reason = None
    chosen = None
    for m_cand, rotated_90 in ((o["mask"], False),
                               (np.rot90(o["mask"]), True)):
        if rotated_90:
            m_cand, flipped, ambiguous = _resolve_flip(m_cand,
                                                       orient_fallback)
        else:
            flipped, ambiguous = o["flipped"], o["ambiguous"]
        if ambiguous:
            first_reason = first_reason or reasons.ORIENTATION_AMBIGUOUS
            continue
        scan = run_scan(m_cand)
        if scan["ok"]:
            chosen = (m_cand, scan, flipped, rotated_90)
            break
        first_reason = first_reason or scan["reject_reason"]

    if chosen is None:
        return {"ok": False, "reject_reason": first_reason,
                "area_frac": area_frac, "angle_deg": o["angle_deg"]}

    m_final, scan, flipped, rotated_90 = chosen
    prof = leg_profile(m_final, scan)
    prof.update(area_frac=area_frac, angle_deg=o["angle_deg"],
                flipped=flipped, rotated_90=rotated_90)
    return prof


def geometry_stage(image_path, force=False):
    """Cached end-to-end: cleaned mask stage -> geometry. The orientation
    fallback is FashionSigLIP zero-shot on the original image."""
    from . import depop_mask, semantics
    ihash = cache.image_hash(image_path)

    def run():
        m = depop_mask.mask_stage(image_path)

        def orient_fallback():
            try:
                label, _ = semantics.zero_shot_pick(image_path, {
                    "top": "a flat lay photo of pants with the waistband at the top",
                    "bottom": "a flat lay photo of pants with the waistband at the bottom",
                })
                return label
            except ImportError:
                return None
        return flat_lay_geometry(m["mask"], area_frac=m["area_frac"],
                                 orient_fallback=orient_fallback)

    return cache.cached("depop_geometry", ihash, run, force=force)
