"""
Fashion trend data visualizations.

Outputs:
  viz_trend_heatmap.png        — attribute frequency heatmap across trends
  viz_top_differentiators.png  — features that vary most across trends
  viz_garment_types.png        — garment type breakdown per trend
  viz_color_profiles.png       — top color per trend (tops + bottoms)
  viz_materials.png            — material breakdown per trend
"""

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import seaborn as sns

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

features = pd.read_csv("fashion_features.csv")
profiles = pd.read_csv("fashion_trend_profiles.csv", index_col="trend")

feature_cols = [c for c in features.columns if c not in ["trend", "post_id", "image_path"]]

TREND_ORDER = sorted(profiles.index.tolist())
PALETTE = sns.color_palette("tab10", n_colors=10)
TREND_COLORS = dict(zip(TREND_ORDER, PALETTE))

plt.rcParams.update({
    "font.family": "sans-serif",
    "axes.spines.top": False,
    "axes.spines.right": False,
})

def clean_label(col: str) -> str:
    """Convert feature column name to readable label."""
    col = col.replace("top_", "Top: ").replace("bot_", "Bottom: ").replace("shoe_", "Shoe: ").replace("acc_", "Acc: ")
    col = col.replace("_color_", " ").replace("_pattern_", " ").replace("_material_", " ").replace("_fit_", " ").replace("_type_", " ")
    col = col.replace("_", " ").title()
    return col


# ---------------------------------------------------------------------------
# 1. Trend heatmap — top 35 most variable features
# ---------------------------------------------------------------------------

variance = profiles.var()
top_cols = variance.sort_values(ascending=False).head(35).index.tolist()

heatmap_data = profiles[top_cols].T
heatmap_data.index = [clean_label(c) for c in heatmap_data.index]
heatmap_data.columns = [c.replace("_", "\n") for c in heatmap_data.columns]

fig, ax = plt.subplots(figsize=(14, 12))
sns.heatmap(
    heatmap_data,
    annot=True,
    fmt=".0%",
    cmap="YlOrRd",
    linewidths=0.4,
    linecolor="#e0e0e0",
    cbar_kws={"label": "% of posts in trend", "shrink": 0.6},
    ax=ax,
)
ax.set_title("Fashion Attribute Frequency by Trend\n(top 35 most differentiating features)", fontsize=14, pad=16)
ax.set_xlabel("")
ax.set_ylabel("")
ax.tick_params(axis="x", labelsize=8)
ax.tick_params(axis="y", labelsize=9)
plt.tight_layout()
plt.savefig("viz_trend_heatmap.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_trend_heatmap.png")


# ---------------------------------------------------------------------------
# 2. Top differentiating features — horizontal bar chart per trend
# ---------------------------------------------------------------------------

top15 = variance.sort_values(ascending=False).head(15).index.tolist()

profile_top15 = profiles[top15].copy()
profile_top15.columns = [clean_label(c) for c in profile_top15.columns]

fig, ax = plt.subplots(figsize=(12, 7))
profile_top15.T.plot(
    kind="barh",
    ax=ax,
    color=[TREND_COLORS[t] for t in profile_top15.index],
    width=0.8,
    legend=True,
)
ax.xaxis.set_major_formatter(mtick.PercentFormatter(xmax=1))
ax.set_title("Top 15 Trend-Differentiating Features\n(highest variance across trends)", fontsize=13, pad=14)
ax.set_xlabel("% of posts in trend")
ax.legend(title="Trend", bbox_to_anchor=(1.01, 1), loc="upper left", fontsize=8)
ax.tick_params(axis="y", labelsize=9)
plt.tight_layout()
plt.savefig("viz_top_differentiators.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_top_differentiators.png")


# ---------------------------------------------------------------------------
# 3. Garment types — stacked bar per trend
# ---------------------------------------------------------------------------

garment_cols = {
    "Cami/Tank":    "top_type_cami_tank",
    "Tee":          "top_type_tee",
    "Blouse/Shirt": "top_type_blouse_shirt",
    "Sweater":      "top_type_sweater",
    "Crop Top":     "top_type_crop",
    "Corset":       "top_type_corset",
    "Blazer/Jacket":"top_type_blazer_jacket",
    "Jeans":        "bot_type_jeans",
    "Shorts":       "bot_type_shorts",
    "Mini Skirt":   "bot_type_mini_skirt",
    "Midi Skirt":   "bot_type_midi_skirt",
    "Maxi Skirt":   "bot_type_maxi_skirt",
    "Trousers":     "bot_type_trousers",
    "Boots":        "shoe_type_boots",
    "Sneakers":     "shoe_type_sneakers",
    "Heels":        "shoe_type_heels",
    "Sandals":      "shoe_type_sandals",
}

garment_data = profiles[[c for c in garment_cols.values() if c in profiles.columns]].copy()
garment_data.columns = [k for k, v in garment_cols.items() if v in profiles.columns]
garment_data = garment_data.loc[TREND_ORDER]

fig, ax = plt.subplots(figsize=(14, 6))
garment_data.plot(kind="bar", ax=ax, colormap="tab20", width=0.8, legend=True)
ax.yaxis.set_major_formatter(mtick.PercentFormatter(xmax=1))
ax.set_title("Garment Type Breakdown by Trend", fontsize=13, pad=14)
ax.set_xlabel("")
ax.set_ylabel("% of posts")
ax.set_xticklabels([t.replace("_", " ") for t in TREND_ORDER], rotation=30, ha="right")
ax.legend(title="Garment", bbox_to_anchor=(1.01, 1), loc="upper left", fontsize=8, ncol=1)
plt.tight_layout()
plt.savefig("viz_garment_types.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_garment_types.png")


# ---------------------------------------------------------------------------
# 4. Color profiles — top colors for tops and bottoms
# ---------------------------------------------------------------------------

color_buckets = ["black", "white", "gray", "beige", "brown", "red", "pink",
                 "orange", "yellow", "green", "blue", "purple", "gold", "silver", "multi"]

top_color_cols  = {c: f"top_color_{c}" for c in color_buckets if f"top_color_{c}" in profiles.columns}
bot_color_cols  = {c: f"bot_color_{c}" for c in color_buckets if f"bot_color_{c}" in profiles.columns}

top_colors = profiles[[v for v in top_color_cols.values()]].copy()
top_colors.columns = list(top_color_cols.keys())
bot_colors = profiles[[v for v in bot_color_cols.values()]].copy()
bot_colors.columns = list(bot_color_cols.keys())

color_palette = {
    "black": "#1a1a1a", "white": "#f5f5f5", "gray": "#9e9e9e", "beige": "#d4b896",
    "brown": "#795548", "red": "#e53935", "pink": "#f48fb1", "orange": "#fb8c00",
    "yellow": "#fdd835", "green": "#43a047", "blue": "#1e88e5", "purple": "#8e24aa",
    "gold": "#d4af37", "silver": "#b0bec5", "multi": "#ff7043",
}

fig, axes = plt.subplots(2, 1, figsize=(14, 10), sharex=True)
for ax, df, title in zip(axes, [top_colors, bot_colors], ["Top Colors", "Bottom Colors"]):
    df.loc[TREND_ORDER].plot(
        kind="bar", ax=ax, stacked=False, width=0.8,
        color=[color_palette.get(c, "#cccccc") for c in df.columns],
        legend=True,
    )
    ax.yaxis.set_major_formatter(mtick.PercentFormatter(xmax=1))
    ax.set_title(title, fontsize=12)
    ax.set_ylabel("% of posts")
    ax.legend(title="Color", bbox_to_anchor=(1.01, 1), loc="upper left", fontsize=8, ncol=1)

axes[1].set_xticklabels([t.replace("_", " ") for t in TREND_ORDER], rotation=30, ha="right")
fig.suptitle("Color Distribution by Trend", fontsize=14, y=1.01)
plt.tight_layout()
plt.savefig("viz_color_profiles.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_color_profiles.png")


# ---------------------------------------------------------------------------
# 5. Materials — top + bottom materials per trend
# ---------------------------------------------------------------------------

material_buckets = ["denim", "cotton", "leather", "silk_satin", "chiffon",
                    "linen", "knit_wool", "velvet", "sheer_mesh", "lace"]

top_mat_cols = {m.replace("_", "/"): f"top_material_{m}" for m in material_buckets if f"top_material_{m}" in profiles.columns}
bot_mat_cols = {m.replace("_", "/"): f"bot_material_{m}" for m in material_buckets if f"bot_material_{m}" in profiles.columns}

top_mats = profiles[[v for v in top_mat_cols.values()]].copy()
top_mats.columns = list(top_mat_cols.keys())
bot_mats = profiles[[v for v in bot_mat_cols.values()]].copy()
bot_mats.columns = list(bot_mat_cols.keys())

fig, axes = plt.subplots(2, 1, figsize=(14, 10), sharex=True)
for ax, df, title in zip(axes, [top_mats, bot_mats], ["Top Materials", "Bottom Materials"]):
    df.loc[TREND_ORDER].plot(kind="bar", ax=ax, colormap="Set2", width=0.8, legend=True)
    ax.yaxis.set_major_formatter(mtick.PercentFormatter(xmax=1))
    ax.set_title(title, fontsize=12)
    ax.set_ylabel("% of posts")
    ax.legend(title="Material", bbox_to_anchor=(1.01, 1), loc="upper left", fontsize=8)

axes[1].set_xticklabels([t.replace("_", " ") for t in TREND_ORDER], rotation=30, ha="right")
fig.suptitle("Material Distribution by Trend", fontsize=14, y=1.01)
plt.tight_layout()
plt.savefig("viz_materials.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved viz_materials.png")

print("\nDone. All charts saved.")