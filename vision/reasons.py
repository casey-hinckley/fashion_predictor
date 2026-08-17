"""Machine-readable rejection reason codes. Rejected rows are logged and
counted, never imputed — see monitor.py for the stratified rejection log."""

# routing / selection
UNUSABLE_PRESENTATION = "unusable_presentation_mode"   # hanger/detail/other only
NO_USABLE_POSE_IMAGE = "no_usable_pose_image"          # §3.1: no image passed selection
NOT_LOWER_BODY = "not_lower_body_garment"              # resolved type skips pants geometry

# depop / flat-lay geometry
MASK_AREA_IMPLAUSIBLE = "mask_area_implausible"        # mask/image area outside bounds
ORIENTATION_AMBIGUOUS = "orientation_ambiguous"        # 180° flip unresolved
NO_TWO_RUNS = "no_two_run_region"                      # folded / skirt / misrouted worn shot
RUN_COUNT_UNSTABLE = "run_count_unstable"              # crossed legs, occlusion
CROTCH_TOO_LOW = "crotch_too_low"                      # rise > max: detail crop / misdetection
LR_DISAGREEMENT = "lr_profile_disagreement"

# retail / on-model geometry
CROSSED_LEGS = "crossed_legs"                          # ankle x-order flipped vs hip x-order
LEG_AREA_ASYMMETRY = "leg_area_asymmetry"
TURNED_POSE = "turned_pose"
HEM_ABOVE_KNEE = "hem_above_knee"                      # full-length type, short mask
WIDTH_DISCONTINUITY = "width_discontinuity"
LOW_PARSE_CONFIDENCE = "low_parse_confidence"
NO_LEG_PIXELS = "no_leg_pixels"                        # parse produced nothing below hip

ALL = {v for k, v in list(globals().items()) if k.isupper() and isinstance(v, str)}
