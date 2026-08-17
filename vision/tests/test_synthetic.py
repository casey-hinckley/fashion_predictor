"""Synthetic-mask tests for every pure-numpy stage — no model deps, runnable
today without any images. `python3 -m vision.tests.test_synthetic` or pytest.

These verify the geometry logic (run scan, perpendicular width correction,
orientation, gating, retail leg-axis measurement) on masks with known ground
truth, so when real images arrive only the model-backed stages are unproven.
"""

import numpy as np
from scipy import ndimage

from .. import config, geometry_common, maskops, reasons, validate_retail
from ..depop_geometry import flat_lay_geometry, run_scan, straighten
from ..retail_geometry import on_model_geometry


# ------------------------------------------------------------ mask builders

def make_pants(h=400, w=600, waist=(20, 90), waist_x=(150, 450),
               leg_centers=(250, 350), leg_width=60, hem_width=None,
               splay_px=0, hem_y=380):
    """Flat-lay pants: waist block + two legs, optional linear taper/flare
    and outward splay. Splayed legs are drawn with horizontal width
    w/cos(theta) — the physically correct flat-lay projection — so the
    perpendicular measurement should recover w."""
    mask = np.zeros((h, w), dtype=bool)
    y0, y1 = waist
    mask[y0:y1, waist_x[0]:waist_x[1]] = True
    hem_width = leg_width if hem_width is None else hem_width
    span = hem_y - y1
    slope = splay_px / span if span else 0.0
    inflate = np.sqrt(1 + slope * slope)
    for y in range(y1, hem_y):
        f = (y - y1) / span
        wy = leg_width + (hem_width - leg_width) * f
        wh = wy * inflate
        off = splay_px * f
        for sign, c in zip((-1, 1), leg_centers):
            cx = c + sign * off
            a, b = int(round(cx - wh / 2)), int(round(cx + wh / 2))
            mask[y, max(0, a):min(w, b)] = True
    return mask


def make_on_model(leg_width=40, hip_sep=80, cx=300, h=420, w=600,
                  crossed=False):
    """Frontal on-model scene: hip band + two vertical legs + landmarks
    tuned to pass the frontal-ratio gate (shoulder sep / hip sep = 1.35)."""
    mask = np.zeros((h, w), dtype=bool)
    mask[80:111, cx - 80:cx + 80] = True                    # hip band
    lc, rc = cx - 55, cx + 55
    mask[110:381, lc - leg_width // 2:lc + leg_width // 2] = True
    mask[110:381, rc - leg_width // 2:rc + leg_width // 2] = True
    hx = hip_sep / 2
    sx = 1.35 * hip_sep / 2
    lms = {
        "left_shoulder": (cx + sx, 30.0, 0.99),
        "right_shoulder": (cx - sx, 30.0, 0.99),
        "left_hip": (cx + hx, 110.0, 0.99),
        "right_hip": (cx - hx, 110.0, 0.99),
        "left_knee": (cx + 55.0, 245.0, 0.99),
        "right_knee": (cx - 55.0, 245.0, 0.99),
        "left_ankle": (cx + 55.0, 380.0, 0.99),
        "right_ankle": (cx - 55.0, 380.0, 0.99),
    }
    if crossed:
        lms["left_ankle"], lms["right_ankle"] = \
            lms["right_ankle"], lms["left_ankle"]
    unknown = np.zeros_like(mask)
    return mask, unknown, lms


# ------------------------------------------------------------ maskops

def test_runs_1d():
    row = np.zeros(50, dtype=bool)
    row[5:15] = True
    row[17:27] = True      # gap of 2 -> merged at gap_tol>=2
    row[40:42] = True      # short speckle -> dropped at min_len=3
    assert maskops.runs_1d(row, gap_tol=0, min_len=1) == \
        [(5, 15), (17, 27), (40, 42)]
    assert maskops.runs_1d(row, gap_tol=2, min_len=3) == [(5, 27)]


def test_bridge_unknown():
    m = np.zeros(30, dtype=bool)
    m[5:12] = True
    m[15:22] = True
    unk = np.zeros(30, dtype=bool)
    unk[12:15] = True                          # occluder between garment runs
    out = maskops.bridge_unknown(m, unk)
    assert out[5:22].all()
    unk2 = np.zeros(30, dtype=bool)
    unk2[25:28] = True                         # occluder NOT between garment
    assert not maskops.bridge_unknown(m, unk2)[25:28].any()


def test_clean_mask_keeps_largest_cc():
    m = np.zeros((100, 100), dtype=bool)
    m[10:60, 10:60] = True
    m[80:83, 80:83] = True
    out = maskops.clean_mask(m)
    assert out[30, 30] and not out[81, 81]


# ------------------------------------------------------------ depop scan

def test_run_scan_crotch_hem_rise():
    mask = make_pants()
    scan = run_scan(mask)
    assert scan["ok"], scan
    assert abs(scan["y_crotch"] - 90) <= 3
    assert scan["y_hem"] >= 375
    assert abs(scan["rise"] - (90 - 20) / (380 - 20)) < 0.03
    assert abs(scan["hip_width_px"] - 300) <= 5


def test_run_scan_rejects_folded():
    mask = np.zeros((300, 300), dtype=bool)
    mask[50:250, 100:200] = True               # single block, no leg split
    scan = run_scan(mask)
    assert not scan["ok"] and scan["reject_reason"] == reasons.NO_TWO_RUNS


def test_baggy_vs_skinny_ordering():
    skinny = flat_lay_geometry(make_pants(leg_width=40))
    baggy = flat_lay_geometry(make_pants(leg_width=70, hem_width=110))
    assert skinny["ok"] and baggy["ok"]
    assert baggy["hem_hip_ratio"] > skinny["hem_hip_ratio"] + 0.1
    b_s = geometry_common.bagginess_score(skinny["width_profile"])
    b_b = geometry_common.bagginess_score(baggy["width_profile"])
    assert b_b > b_s


def test_splay_perpendicular_correction():
    straight = flat_lay_geometry(make_pants(leg_width=60))
    splayed = flat_lay_geometry(make_pants(leg_width=60, splay_px=150))
    assert straight["ok"] and splayed["ok"]
    # horizontal width is inflated by 1/cos(theta) (~13% here); the
    # perpendicular measurement should cancel it
    rel_err = abs(splayed["hem_hip_ratio"] - straight["hem_hip_ratio"]) \
        / straight["hem_hip_ratio"]
    assert rel_err < 0.06, rel_err


def test_orientation_recovery():
    mask = make_pants()
    rot = ndimage.rotate(mask.astype(np.uint8), 25,
                         reshape=True, order=0).astype(bool)
    out = straighten(rot)
    assert not out["ambiguous"]
    scan = run_scan(out["mask"])
    assert scan["ok"]
    # waist (widest run) must sit near the top after straightening
    assert scan["y_crotch"] < out["mask"].shape[0] * 0.45


def test_orientation_flip():
    upside_down = np.flipud(make_pants())
    out = straighten(upside_down)
    assert out["flipped"] and not out["ambiguous"]
    assert run_scan(out["mask"])["ok"]


def test_area_gate():
    tiny = np.zeros((300, 300), dtype=bool)
    tiny[100:110, 100:110] = True
    res = flat_lay_geometry(tiny)
    assert res["reject_reason"] == reasons.MASK_AREA_IMPLAUSIBLE


# ------------------------------------------------------------ retail branch

def test_on_model_measures():
    mask, unknown, lms = make_on_model(leg_width=40)
    res = on_model_geometry(mask, unknown, lms, "jeans", 0.9)
    assert res["ok"], res
    assert res["t_hem"] > 0.9
    assert abs(res["hip_width_px"] - 160) <= 6
    # constant-width rectangle legs: hem ~ thigh
    assert abs(res["hem_knee_ratio"] - 1.0) < 0.1


def test_on_model_baggy_vs_skinny():
    m1, u1, l1 = make_on_model(leg_width=36)
    m2, u2, l2 = make_on_model(leg_width=90)
    r1 = on_model_geometry(m1, u1, l1, "jeans", 0.9)
    r2 = on_model_geometry(m2, u2, l2, "jeans", 0.9)
    assert r1["ok"] and r2["ok"]
    b1 = geometry_common.bagginess_score(r1["width_profile"])
    b2 = geometry_common.bagginess_score(r2["width_profile"])
    assert b2 > b1 * 1.5


def test_on_model_crossed_legs_gate():
    mask, unknown, lms = make_on_model(crossed=True)
    res = on_model_geometry(mask, unknown, lms, "jeans", 0.9)
    assert not res["ok"] and res["reject_reason"] == reasons.CROSSED_LEGS


def test_on_model_parse_confidence_gate():
    mask, unknown, lms = make_on_model()
    res = on_model_geometry(mask, unknown, lms, "jeans", 0.2)
    assert res["reject_reason"] == reasons.LOW_PARSE_CONFIDENCE


def test_on_model_unknown_bridging():
    mask, unknown, lms = make_on_model(leg_width=60)
    base = on_model_geometry(mask, unknown, lms, "jeans", 0.9)
    # occluder strip punched through the left leg, marked unknown
    occl = mask.copy()
    occl[200:260, 230:250] = False
    unk = np.zeros_like(mask)
    unk[200:260, 230:250] = True
    bridged = on_model_geometry(occl, unk, lms, "jeans", 0.9)
    assert base["ok"] and bridged["ok"]
    d = abs(geometry_common.bagginess_score(bridged["width_profile"])
            - geometry_common.bagginess_score(base["width_profile"]))
    assert d < 0.02, d


# ------------------------------------------------------------ common utils

def test_resample_and_average():
    t = np.linspace(0, 1, 100)
    avg, dis = geometry_common.average_legs(t, np.full(100, 50.0),
                                            t, np.full(100, 60.0))
    assert avg.shape == (config.GEOMETRY["profile_points"],)
    assert np.allclose(avg, 55.0) and abs(dis - 10.0) < 1e-6


def test_bagginess_projection():
    p = np.linspace(0.5, 1.0, 24)
    grid = np.linspace(0, 1, 24)
    expect = p[grid >= 0.15].mean()
    assert abs(geometry_common.bagginess_score(p) - expect) < 1e-9


def test_fit_label_extraction():
    f = validate_retail.extract_fit_label
    assert f("Baggy Wide Leg Jeans") == "baggy"
    assert f("Levi's 94 Baggy jean") == "baggy"
    assert f("Wide-leg carpenter pant") == "wide leg"
    assert f("Super Skinny stretch") == "skinny"
    assert f("Straight fit chino") == "straight"
    assert f("Crewneck sweatshirt") is None


def test_auc():
    assert validate_retail.auc([2, 3, 4], [0, 1, 1.5]) == 1.0
    assert abs(validate_retail.auc([1, 2], [1, 2]) - 0.5) < 1e-9
    mid = validate_retail.auc([1, 3], [2, 2])
    assert abs(mid - 0.5) < 1e-9


def test_spearman():
    a = [1, 2, 3, 4, 5]
    assert abs(validate_retail.spearman(a, a) - 1.0) < 1e-9
    assert abs(validate_retail.spearman(a, a[::-1]) + 1.0) < 1e-9


# ------------------------------------------------------------ runner

def run_all():
    tests = sorted((k, v) for k, v in globals().items()
                   if k.startswith("test_") and callable(v))
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  ok    {name}")
        except Exception as e:              # noqa: BLE001
            failed.append((name, e))
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed")
    return not failed


if __name__ == "__main__":
    import sys
    sys.exit(0 if run_all() else 1)
