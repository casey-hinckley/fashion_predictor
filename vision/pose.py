"""Pose-estimation wrapper. Backend-agnostic output: canonical landmark names
-> (x_px, y_px, visibility), plus the image size. MediaPipe is the default;
RTMPose (COCO-17) is the accuracy upgrade path — swapping backends must not
touch any consumer, which is why indices live in landmarks.py only."""

import numpy as np

from . import cache, config, landmarks

_STATE = {}


def model_id():
    backend = config.MODELS["pose_backend"]
    return f"pose:{backend}"


POSE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/"
                  "pose_landmarker/pose_landmarker_full/float16/latest/"
                  "pose_landmarker_full.task")


def _ensure_pose_model():
    import os
    import ssl
    import urllib.request
    path = os.path.join(config.DATA_DIR, "models", "pose_landmarker_full.task")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        with urllib.request.urlopen(POSE_MODEL_URL, context=ctx) as resp, \
                open(path, "wb") as fh:
            fh.write(resp.read())
    return path


def _ensure_ca_bundle():
    """rtmlib downloads its ONNX checkpoints with plain urllib, which on macOS
    misses the system CA bundle (the same failure _ensure_pose_model dodges
    via certifi). Point urllib's default context at certifi's bundle before any
    rtmlib model fetch. Idempotent; harmless if certifi is absent."""
    import os
    try:
        import certifi
    except ImportError:
        return
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())


def _load_rtmpose():
    """rtmlib Body = YOLOX person detector + RTMPose (COCO-17), top-down. Unlike
    BlazePose it is not head-anchored, so it locks onto headless waist-down
    product crops. Instance is cached; models download once to ~/.cache/rtmlib."""
    if "rtm" in _STATE:
        return _STATE["rtm"]
    _ensure_ca_bundle()
    try:
        from rtmlib import Body
    except ImportError as e:
        raise ImportError("rtmpose backend needs rtmlib: pip install rtmlib") \
            from e
    _STATE["rtm"] = Body(mode=config.MODELS["rtmpose_mode"],
                         backend="onnxruntime",
                         device=config.MODELS["rtmpose_device"])
    return _STATE["rtm"]


def _load_mediapipe():
    """MediaPipe <1.0 exposes the legacy solutions API; 1.0+ only the Tasks
    API (needs a downloaded .task model). Support both behind one handle."""
    if "mp" in _STATE:
        return _STATE["mp"]
    try:
        import mediapipe as mp
    except ImportError as e:
        raise ImportError("pose needs mediapipe: pip install mediapipe") from e
    if hasattr(mp, "solutions"):
        _STATE["mp"] = ("legacy", mp.solutions.pose.Pose(
            static_image_mode=True, model_complexity=1))
    else:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision
        opts = mp_vision.PoseLandmarkerOptions(
            base_options=mp_python.BaseOptions(
                model_asset_path=_ensure_pose_model()),
            running_mode=mp_vision.RunningMode.IMAGE)
        _STATE["mp"] = ("tasks", mp_vision.PoseLandmarker
                        .create_from_options(opts))
    return _STATE["mp"]


def detect(image_path, force=False):
    """Run pose on an image (cached by image hash).

    Returns {"found": bool, "size": (w, h),
             "landmarks": {name: (x_px, y_px, visibility)}} — landmarks only
    contains the canonical set; absent/never-detected names are omitted."""
    ihash = cache.image_hash(image_path)

    def compute():
        from PIL import Image
        backend = config.MODELS["pose_backend"]
        img = Image.open(image_path).convert("RGB")
        w, h = img.size
        if backend == "mediapipe":
            api, pose_h = _load_mediapipe()
            lms = {}
            if api == "legacy":
                res = pose_h.process(np.asarray(img))
                pts = res.pose_landmarks.landmark if res.pose_landmarks \
                    else None
            else:
                import mediapipe as mp
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB,
                                  data=np.asarray(img))
                res = pose_h.detect(mp_img)
                pts = res.pose_landmarks[0] if res.pose_landmarks else None
            if pts is not None:
                for name, idx in landmarks.MEDIAPIPE.items():
                    p = pts[idx]
                    vis = getattr(p, "visibility", None)
                    lms[name] = (float(p.x * w), float(p.y * h),
                                 float(vis if vis is not None else 1.0))
            return {"found": bool(lms), "size": (w, h), "landmarks": lms}
        if backend == "rtmpose":
            body = _load_rtmpose()
            # rtmlib/cv2 convention is BGR; PIL gives RGB. Coords are unaffected
            # but the ImageNet normalization expects the BGR channel order the
            # ONNX models were exported with.
            bgr = np.ascontiguousarray(np.asarray(img)[:, :, ::-1])
            bboxes = np.asarray(body.det_model(bgr), dtype=float).reshape(-1, 4)
            lms = {}
            if len(bboxes):
                # largest-area detection = the product's model; ignore smaller
                # boxes (background people, mannequins, props)
                areas = ((bboxes[:, 2] - bboxes[:, 0])
                         * (bboxes[:, 3] - bboxes[:, 1]))
                bbox = bboxes[int(np.argmax(areas))]
                kpts, scores = body.pose_model(bgr, bbox[None, :])
                kpts, scores = np.asarray(kpts), np.asarray(scores)
                if len(kpts):
                    kp, sc = kpts[0], scores[0]
                    for name, idx in landmarks.COCO17.items():
                        lms[name] = (float(kp[idx][0]), float(kp[idx][1]),
                                     float(sc[idx]))
            # no detection -> no person: leave landmarks empty so routing falls
            # through to the SigLIP flat_lay/hanger/detail_crop path unchanged
            return {"found": bool(lms), "size": (w, h), "landmarks": lms}
        raise ValueError(f"unknown pose backend {backend!r}")

    return cache.cached("pose", ihash, compute, force=force)


def visible(lms, names, thresh=None):
    """Subset of `names` present with visibility >= thresh."""
    thresh = (config.ROUTING["pose_visibility_min"]
              if thresh is None else thresh)
    return [n for n in names if n in lms and lms[n][2] >= thresh]


def in_frame(lms, name, size, margin=0.0):
    if name not in lms:
        return False
    x, y, _ = lms[name]
    w, h = size
    return -margin * w <= x <= (1 + margin) * w and \
           -margin * h <= y <= (1 + margin) * h


def frontal_ratio(lms):
    """Shoulder horizontal separation / hip horizontal separation. A turned
    body compresses shoulders first, so this drops below the frontal norm.
    None when shoulders are absent (headless/waist-down crop) — callers fall
    back to hipsep_femur_ratio for the frontal check."""
    try:
        ls, rs = lms["left_shoulder"], lms["right_shoulder"]
        lh, rh = lms["left_hip"], lms["right_hip"]
    except KeyError:
        return None
    hip_sep = abs(lh[0] - rh[0])
    if hip_sep < 1e-6:
        return None
    return abs(ls[0] - rs[0]) / hip_sep


def shoulders_reliable(lms, thresh=None):
    """Both shoulders detected ABOVE the pose-visibility threshold and sitting
    above the hips. RTMPose emits all 17 COCO keypoints unconditionally, so on
    a headless/waist-down crop it still returns shoulder points — but with low
    confidence and often placed at the crop's top edge or among the legs. Gate
    on confidence (same threshold routing uses) so those hallucinated shoulders
    are treated as absent and geometry takes the waist-down (femur) path."""
    if len(visible(lms, landmarks.SHOULDERS, thresh)) < 2:
        return False
    try:
        sh_y = (lms["left_shoulder"][1] + lms["right_shoulder"][1]) / 2
        hip_y = (lms["left_hip"][1] + lms["right_hip"][1]) / 2
    except KeyError:
        return True
    return sh_y < hip_y            # shoulders above hips (image y grows downward)


def hipsep_femur_ratio(lms):
    """Hip separation / mean femur length — a shoulder-free frontal proxy for
    waist-down crops. A turned/profile body collapses hip separation while the
    femur (hip->knee) stays roughly constant, so this drops when turned."""
    try:
        lh, rh = lms["left_hip"], lms["right_hip"]
        lk, rk = lms["left_knee"], lms["right_knee"]
    except KeyError:
        return None
    femur = (((lh[0] - lk[0]) ** 2 + (lh[1] - lk[1]) ** 2) ** 0.5
             + ((rh[0] - rk[0]) ** 2 + (rh[1] - rk[1]) ** 2) ** 0.5) / 2
    if femur < 1e-6:
        return None
    return abs(lh[0] - rh[0]) / femur


def person_bbox(lms, size, pad_frac=0.15):
    """Padded bbox around all detected landmarks -> (y0, y1, x0, x1)."""
    if not lms:
        return None
    xs = [v[0] for v in lms.values()]
    ys = [v[1] for v in lms.values()]
    w, h = size
    px = (max(xs) - min(xs)) * pad_frac
    py = (max(ys) - min(ys)) * pad_frac
    return (int(max(0, min(ys) - py)), int(min(h, max(ys) + py)),
            int(max(0, min(xs) - px)), int(min(w, max(xs) + px)))
