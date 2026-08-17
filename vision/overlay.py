"""Visual QA overlays for the flat-lay branch (§5 milestone 2: eyeball
crotch/hem detection on real images before trusting the numbers).

Each panel: original photo | straightened mask with waist/crotch/hem lines
and per-leg fitted axes | normalized width profile. Rejected images render
with their reason code so failure modes are visible too."""

import os

import numpy as np

from . import config, depop_geometry, depop_mask, geometry_common


def _geometry_detail(image_path):
    """Re-derive the straightened mask + scan for drawing (pure numpy on the
    cached mask — cheap; geometry_stage caches only the final numbers)."""
    m = depop_mask.mask_stage(image_path)
    o = depop_geometry.straighten(m["mask"])
    cands = [(o["mask"], False)]
    cands.append((np.rot90(o["mask"]), True))
    for cand, rot90 in cands:
        if rot90:
            cand, _, amb = depop_geometry._resolve_flip(cand)
            if amb:
                continue
        scan = depop_geometry.run_scan(cand)
        if scan.get("ok"):
            return cand, scan
    return o["mask"], depop_geometry.run_scan(o["mask"])


def overlay_flat_lay(image_path, out_path=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image

    geom = depop_geometry.geometry_stage(image_path)
    mask, scan = _geometry_detail(image_path)

    fig, axes = plt.subplots(1, 3, figsize=(13, 4.5))
    axes[0].imshow(Image.open(image_path))
    axes[0].set_title(os.path.basename(os.path.dirname(image_path)) + "/" +
                      os.path.basename(image_path), fontsize=8)
    axes[1].imshow(mask, cmap="gray")
    status = "OK" if geom.get("ok") else f"REJECT: {geom.get('reject_reason')}"
    axes[1].set_title(status, fontsize=9,
                      color="tab:green" if geom.get("ok") else "tab:red")
    if scan.get("ok"):
        for y, label, c in ((scan["y_waist"], "waist", "tab:blue"),
                            (scan["y_crotch"], "crotch", "tab:orange"),
                            (scan["y_hem"], "hem", "tab:red")):
            axes[1].axhline(y, color=c, lw=1)
            axes[1].text(2, y - 3, label, color=c, fontsize=7)
    if geom.get("ok"):
        prof = np.asarray(geom["width_profile"])
        t = np.linspace(0, 1, len(prof))
        axes[2].plot(t, prof, marker=".")
        axes[2].set_ylim(0, max(1.2, prof.max() * 1.1))
        axes[2].set_xlabel("t (crotch→hem)")
        axes[2].set_ylabel("width / hip")
        axes[2].set_title(
            f"hem/hip={geom['hem_hip_ratio']:.2f} rise={geom['rise']:.2f} "
            f"baggy={geometry_common.bagginess_score(prof):.2f}", fontsize=9)
    else:
        axes[2].axis("off")
    for ax in axes[:2]:
        ax.set_xticks([]), ax.set_yticks([])
    out_path = out_path or os.path.join(
        config.REPORT_DIR, "overlays",
        os.path.basename(os.path.dirname(image_path)) + "_" +
        os.path.basename(image_path).replace(".jpg", ".png"))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fig.savefig(out_path, dpi=110, bbox_inches="tight")
    plt.close(fig)
    return out_path


def contact_sheet(image_paths, out_path, cols=4):
    """Grid of straightened masks with lines only — fast bulk eyeballing."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    n = len(image_paths)
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(3 * cols, 3.4 * rows))
    axes = np.atleast_1d(axes).ravel()
    for ax, p in zip(axes, image_paths):
        geom = depop_geometry.geometry_stage(p)
        mask, scan = _geometry_detail(p)
        ax.imshow(mask, cmap="gray")
        if scan.get("ok"):
            for y, c in ((scan["y_waist"], "tab:blue"),
                         (scan["y_crotch"], "tab:orange"),
                         (scan["y_hem"], "tab:red")):
                ax.axhline(y, color=c, lw=1)
        ok = geom.get("ok")
        label = (f"hem/hip {geom['hem_hip_ratio']:.2f}" if ok
                 else geom.get("reject_reason"))
        ax.set_title(label, fontsize=8,
                     color="tab:green" if ok else "tab:red")
        ax.set_xticks([]), ax.set_yticks([])
    for ax in axes[n:]:
        ax.axis("off")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fig.savefig(out_path, dpi=100, bbox_inches="tight")
    plt.close(fig)
    return out_path
