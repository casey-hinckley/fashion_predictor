"""Landmark index constants, per pose model, defined in ONE place — never
inline indices at call sites.

Left/right are the SUBJECT's left/right, which appear mirrored in a
front-facing photo: the subject's left hip sits on the image's right side.
The crossed-legs gate compares ankle x-order to hip x-order — done that way
it is mirror-invariant, but only if both come from the same convention, which
is why every consumer goes through canonical names below.
"""

# MediaPipe Pose: 33-landmark schema
MEDIAPIPE = {
    "left_shoulder": 11, "right_shoulder": 12,
    "left_hip": 23, "right_hip": 24,
    "left_knee": 25, "right_knee": 26,
    "left_ankle": 27, "right_ankle": 28,
}

# RTMPose / COCO-17 schema
COCO17 = {
    "left_shoulder": 5, "right_shoulder": 6,
    "left_hip": 11, "right_hip": 12,
    "left_knee": 13, "right_knee": 14,
    "left_ankle": 15, "right_ankle": 16,
}

BY_BACKEND = {"mediapipe": MEDIAPIPE, "rtmpose": COCO17}

LOWER_BODY = ("left_hip", "right_hip", "left_knee", "right_knee",
              "left_ankle", "right_ankle")
SHOULDERS = ("left_shoulder", "right_shoulder")
CANONICAL = SHOULDERS + LOWER_BODY
