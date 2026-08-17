"""Presentation-mode classifier (§0.1) — every image gets classified before
anything else; never assume a source implies a mode.

  full lower body detected            -> on_model   (retail-branch geometry)
  no person, siglip zero-shot argmax  -> flat_lay | hanger | detail_crop
  partial person (torso, cropped legs)-> other      (unusable for pants geometry)

hanger / detail_crop / other get semantics only, geometry_valid=False.
"""

from . import cache, config, landmarks, pose, semantics

GEOMETRY_MODES = {"on_model": "on_model", "flat_lay": "flat_lay"}


def classify_image(image_path, force=False):
    """-> {"mode": str, "pose_found": bool, "n_lower_visible": int,
           "zero_shot_prob": float|None}. Cached by image hash."""
    ihash = cache.image_hash(image_path)

    def compute():
        try:
            det = pose.detect(image_path)
        except ImportError:
            # no pose backend installed: siglip-only routing; on_model images
            # land in "other" (geometry couldn't run without pose anyway)
            label, prob = semantics.zero_shot_pick(
                image_path, config.ROUTING["presentation_prompts"])
            return {"mode": "other" if label == "on_model" else label,
                    "pose_found": False, "n_lower_visible": 0,
                    "zero_shot_prob": prob}
        lms = det["landmarks"]
        vis_lower = pose.visible(lms, landmarks.LOWER_BODY)
        vis_upper = pose.visible(lms, landmarks.SHOULDERS + ("left_hip", "right_hip"))
        if len(vis_lower) == len(landmarks.LOWER_BODY):
            return {"mode": "on_model", "pose_found": True,
                    "n_lower_visible": len(vis_lower), "zero_shot_prob": None}
        if vis_upper or vis_lower:
            # torso-only / cropped legs: person present but unusable geometry
            return {"mode": "other", "pose_found": True,
                    "n_lower_visible": len(vis_lower), "zero_shot_prob": None}
        # no person: flat_lay vs hanger vs detail_crop via FashionSigLIP
        label, prob = semantics.zero_shot_pick(
            image_path, config.ROUTING["presentation_prompts"])
        if label == "on_model":
            # siglip sees a person the pose model missed — geometry would be
            # untrustworthy either way
            label = "other"
        return {"mode": label, "pose_found": False,
                "n_lower_visible": 0, "zero_shot_prob": prob}

    return cache.cached("routing", ihash, compute, force=force)


def route_product_images(image_paths):
    """Classify every image; return {mode: [image_path, ...]} preserving the
    product's image order."""
    by_mode = {}
    for p in image_paths:
        mode = classify_image(p)["mode"]
        by_mode.setdefault(mode, []).append(p)
    return by_mode
