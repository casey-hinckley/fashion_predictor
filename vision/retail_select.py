"""Retail branch §3.1 — pick the PDP image with the best usable pose.

Score = min confidence over the 6 lower-body keypoints; require both ankles
in frame and a front-facing body. When shoulders are present the frontal
check is shoulder/hip separation within a band of the frontal norm; on
headless/waist-down crops (no shoulders) it uses the shoulder-free hip-sep /
femur proxy instead. Each qualifying image reports the scale_ref geometry
should use. No qualifying image -> geometry_valid=False, no_usable_pose_image.
"""

from . import config, landmarks, pose, reasons

R = config.RETAIL


def image_pose_score(image_path):
    """-> {"image_path", "qualifies": bool, "score": float,
           "landmarks", "size", "frontal_ratio", "why": str|None}"""
    det = pose.detect(image_path)
    lms, size = det["landmarks"], det["size"]
    out = {"image_path": image_path, "landmarks": lms, "size": size,
           "qualifies": False, "score": 0.0, "frontal_ratio": None,
           "scale_ref": None, "why": None}
    if not lms:
        out["why"] = "no_person"
        return out
    missing = [n for n in landmarks.LOWER_BODY if n not in lms]
    if missing:
        out["why"] = "missing_lower_keypoints"
        return out
    out["score"] = min(lms[n][2] for n in landmarks.LOWER_BODY)
    if not (pose.in_frame(lms, "left_ankle", size)
            and pose.in_frame(lms, "right_ankle", size)):
        out["why"] = "ankles_out_of_frame"
        return out
    if pose.shoulders_reliable(lms):
        ratio = pose.frontal_ratio(lms)
        out["frontal_ratio"] = ratio
        lo, hi = R["frontal_ratio_band"]
        norm = R["frontal_ratio_norm"]
        if ratio is None or not (lo * norm <= ratio <= hi * norm):
            out["why"] = "turned_pose"
            return out
        out["scale_ref"] = "shoulder_hip_midpoint"
    else:
        # shoulders absent or too low-confidence (waist-down / headless crop):
        # gate on the shoulder-free hip-sep/femur proxy instead
        if not R.get("waist_down_enabled", True):
            out["why"] = "no_shoulders"
            return out
        proxy = pose.hipsep_femur_ratio(lms)
        lo, hi = R["hipsep_femur_band"]
        if proxy is None or not (lo <= proxy <= hi):
            out["why"] = "turned_pose"
            return out
        out["scale_ref"] = "hip_knee_femur"
    out["qualifies"] = True
    return out


def select_best_image(image_paths):
    """-> best candidate dict, or {"image_path": None, "reject_reason":
    no_usable_pose_image, "candidates": [...]} when nothing qualifies."""
    scored = [image_pose_score(p) for p in image_paths]
    usable = [s for s in scored if s["qualifies"]]
    if not usable:
        return {"image_path": None,
                "reject_reason": reasons.NO_USABLE_POSE_IMAGE,
                "candidates": scored}
    best = max(usable, key=lambda s: s["score"])
    best["reject_reason"] = None
    return best
