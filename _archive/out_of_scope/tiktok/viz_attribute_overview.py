"""
Generates viz_attribute_overview.png — overall attribute frequency across all
200 TikTok posts, broken down by category (no hashtag separation).
"""

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick

features = pd.read_csv("fashion_features.csv")
feature_cols = [c for c in features.columns if c not in ["trend", "post_id", "image_path"]]
freq = features[feature_cols].mean()

# ---------------------------------------------------------------------------
# Group columns by category and strip the prefix for clean labels
# ---------------------------------------------------------------------------

GROUPS = {
    "Top — Color":     ("top_color_",    "#a8c4e0"),
    "Top — Pattern":   ("top_pattern_",  "#b8d4b0"),
    "Top — Material":  ("top_material_", "#d4b8d4"),
    "Top — Fit":       ("top_fit_",      "#f0d0a0"),
    "Top — Type":      ("top_type_",     "#f0b8a0"),
    "Bottom — Color":  ("bot_color_",    "#7aaec8"),
    "Bottom — Pattern":("bot_pattern_",  "#90c490"),
    "Bottom — Material":("bot_material_","#c098c0"),
    "Bottom — Fit":    ("bot_fit_",      "#e8c080"),
    "Bottom — Type":   ("bot_type_",     "#e89880"),
    "Shoe — Color":    ("shoe_color_",   "#5090b0"),
    "Shoe — Type":     ("shoe_type_",    "#d08888"),
    "Accessories":     ("acc_",          "#a0a0d0"),
}

def label(col, prefix):
    return col[len(prefix):].replace("_", " ").title()

# Filter to groups with at least one value > 2%
panels = []
for title, (prefix, color) in GROUPS.items():
    cols = {c: freq[c] for c in feature_cols if c.startswith(prefix) and freq[c] > 0.02}
    if cols:
        panels.append((title, cols, color))

# ---------------------------------------------------------------------------
# Layout: 3-column grid of horizontal bar charts
# ---------------------------------------------------------------------------

NCOLS = 3
NROWS = -(-len(panels) // NCOLS)   # ceiling division

fig, axes = plt.subplots(NROWS, NCOLS, figsize=(16, NROWS * 3.2))
axes = axes.flatten()

for i, (title, cols, color) in enumerate(panels):
    ax = axes[i]
    sorted_cols = sorted(cols.items(), key=lambda x: x[1])
    labels = [label(c, next(p for _, (p, _) in GROUPS.items() if c.startswith(p))) for c, _ in sorted_cols]
    values = [v for _, v in sorted_cols]

    bars = ax.barh(labels, values, color=color, edgecolor="white", linewidth=0.5)
    ax.xaxis.set_major_formatter(mtick.PercentFormatter(xmax=1, decimals=0))
    ax.set_title(title, fontsize=10, fontweight="bold", pad=6)
    ax.tick_params(axis="y", labelsize=8)
    ax.tick_params(axis="x", labelsize=7)
    ax.set_xlim(0, min(1.0, max(values) * 1.35))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # Value labels on bars
    for bar, val in zip(bars, values):
        ax.text(val + 0.01, bar.get_y() + bar.get_height() / 2,
                f"{val:.0%}", va="center", fontsize=7, color="#444")

# Hide unused panels
for j in range(len(panels), len(axes)):
    axes[j].set_visible(False)

fig.suptitle("Fashion Attribute Breakdown — All 200 TikTok Posts", fontsize=14, y=1.01)
plt.tight_layout()
plt.savefig("viz_attribute_overview.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_attribute_overview.png")