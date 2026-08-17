"""
poshmark_viz.py

Visualizes Poshmark jorts data: price distributions broken down by
extracted fashion attributes (wash, cut, rise, distressing, era, etc.)

Reads:  poshmark_attributes.json  (from poshmark_extractor.py)

Outputs:
  poshmark_price_by_wash.png        — price distribution per wash type
  poshmark_price_by_cut.png         — price by cut (baggy, straight, etc.)
  poshmark_price_by_era.png         — price by era aesthetic
  poshmark_attribute_freq.png       — how common each attribute is
  poshmark_sold_vs_listed.png       — sold vs. available price comparison
  poshmark_price_over_time.png      — listed price vs. listing date (ObjectId-decoded)
"""

import json
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import seaborn as sns

# ── Load data ────────────────────────────────────────────────────────────────────

if not Path("poshmark_attributes.json").exists():
    print("ERROR: poshmark_attributes.json not found.")
    print("Run: python poshmark_scraper.py && python poshmark_extractor.py")
    raise SystemExit(1)

with open("poshmark_attributes.json") as f:
    raw = json.load(f)

records = [v for v in raw.values() if "error" not in v and v.get("listed_price")]
df = pd.DataFrame(records)
df["listed_price"] = pd.to_numeric(df["listed_price"], errors="coerce")
df = df.dropna(subset=["listed_price"])
df["is_sold"] = df["is_sold"].astype(bool)
df["listing_created_at"] = pd.to_datetime(df["listing_created_at"], errors="coerce", utc=True)

print(f"Loaded {len(df)} valid listings (of {len(raw)} total)")
print(f"  Price range: ${df['listed_price'].min():.0f} – ${df['listed_price'].max():.0f}")
print(f"  Sold: {df['is_sold'].sum()} | Available: {(~df['is_sold']).sum()}")

plt.rcParams.update({
    "font.family": "sans-serif",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.facecolor": "white",
})

DENIM_PALETTE = ["#d4e8f5", "#97c4e0", "#5a9dc8", "#2b6fa8", "#1a3f6f",
                 "#0a1e3d", "#4a3728", "#2c1f18", "#8c6b4a", "#c9a882"]


# ── Helper ────────────────────────────────────────────────────────────────────────

def price_by_attr(col: str, title: str, fname: str, min_count: int = 2):
    """Box plot of listed_price grouped by a categorical attribute column."""
    if col not in df.columns:
        print(f"  Skipping {fname} — column '{col}' not in data")
        return

    counts = df[col].value_counts()
    valid_cats = counts[counts >= min_count].index.tolist()
    sub = df[df[col].isin(valid_cats)].copy()
    if sub.empty:
        print(f"  Skipping {fname} — not enough data")
        return

    order = sub.groupby(col)["listed_price"].median().sort_values(ascending=False).index.tolist()

    fig, ax = plt.subplots(figsize=(10, 5))
    sns.boxplot(data=sub, x=col, y="listed_price", order=order,
                hue=col, palette=DENIM_PALETTE[:len(order)], legend=False,
                width=0.5, ax=ax,
                flierprops={"marker": "o", "markersize": 4, "alpha": 0.5})
    ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:.0f}"))
    ax.set_xlabel("")
    ax.set_ylabel("Listed Price (USD)")
    ax.set_title(title, fontsize=13, pad=14)

    # Annotate with counts
    for i, cat in enumerate(order):
        n = counts.get(cat, 0)
        ax.text(i, ax.get_ylim()[0] - (ax.get_ylim()[1] - ax.get_ylim()[0]) * 0.07,
                f"n={n}", ha="center", fontsize=8, color="gray")

    plt.tight_layout()
    plt.savefig(fname, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Saved {fname}")


# ── 1. Price by wash ──────────────────────────────────────────────────────────────

price_by_attr("wash", "Listed Price by Wash Type", "poshmark_price_by_wash.png")


# ── 2. Price by cut ───────────────────────────────────────────────────────────────

price_by_attr("cut", "Listed Price by Cut", "poshmark_price_by_cut.png")


# ── 3. Price by era aesthetic ─────────────────────────────────────────────────────

price_by_attr("era_aesthetic", "Listed Price by Era / Aesthetic", "poshmark_price_by_era.png")


# ── 4. Attribute frequency overview ──────────────────────────────────────────────

ATTR_COLS = {
    "Wash":        "wash",
    "Cut":         "cut",
    "Rise":        "rise",
    "Length":      "length",
    "Distressing": "distressing",
    "Era":         "era_aesthetic",
    "Color":       "color_family",
}

fig, axes = plt.subplots(3, 3, figsize=(15, 12))
axes = axes.flatten()

for i, (label, col) in enumerate(ATTR_COLS.items()):
    ax = axes[i]
    if col not in df.columns:
        ax.set_visible(False)
        continue
    counts = df[col].value_counts().head(8)
    colors = DENIM_PALETTE[:len(counts)]
    ax.barh(counts.index[::-1], counts.values[::-1], color=colors[::-1], edgecolor="none")
    ax.set_title(label, fontsize=11, pad=8)
    ax.set_xlabel("# listings")
    ax.tick_params(axis="y", labelsize=8)

# Hide unused subplots
for j in range(len(ATTR_COLS), len(axes)):
    axes[j].set_visible(False)

fig.suptitle("Attribute Frequency Across Jorts Listings", fontsize=14, y=1.01)
plt.tight_layout()
plt.savefig("poshmark_attribute_freq.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved poshmark_attribute_freq.png")


# ── 5. Sold vs. available price comparison ────────────────────────────────────────

fig, axes = plt.subplots(1, 2, figsize=(12, 5))

# Box plot
df["sold_label"] = df["is_sold"].map({False: "Available", True: "Sold"})
sns.boxplot(data=df, x="sold_label", y="listed_price",
            hue="sold_label", palette={"Available": "#5a9dc8", "Sold": "#e07050"},
            order=["Available", "Sold"], legend=False, ax=axes[0], width=0.4,
            flierprops={"marker": "o", "markersize": 4, "alpha": 0.5})
axes[0].set_xlabel("")
axes[0].set_ylabel("Listed Price (USD)")
axes[0].set_title("Price: Available vs. Sold", fontsize=12)
axes[0].yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:.0f}"))

# Histogram overlay
for is_sold, color, label in [(False, "#5a9dc8", "Available"), (True, "#e07050", "Sold")]:
    sub = df[df["is_sold"] == is_sold]["listed_price"]
    if not sub.empty:
        axes[1].hist(sub, bins=10, color=color, label=label, alpha=0.6, edgecolor="white")
axes[1].set_xlabel("Listed Price (USD)")
axes[1].set_ylabel("# Listings")
axes[1].set_title("Price Distribution", fontsize=12)
axes[1].xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:.0f}"))
axes[1].legend()

plt.suptitle("Sold vs. Available Listings", fontsize=13, y=1.02)
plt.tight_layout()
plt.savefig("poshmark_sold_vs_listed.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved poshmark_sold_vs_listed.png")


# ── 6. Price over time (listing_created_at from ObjectId) ─────────────────────────

time_df = df.dropna(subset=["listing_created_at", "listed_price"]).copy()

if len(time_df) >= 5:
    fig, ax = plt.subplots(figsize=(12, 5))

    colors_time = [("#e07050" if sold else "#5a9dc8") for sold in time_df["is_sold"]]
    ax.scatter(time_df["listing_created_at"], time_df["listed_price"],
               c=colors_time, alpha=0.75, s=60, zorder=3)

    # Trend line
    time_df["ts_num"] = time_df["listing_created_at"].astype("int64") // 1e9
    if time_df["ts_num"].nunique() > 1:
        import numpy as np
        z = np.polyfit(time_df["ts_num"], time_df["listed_price"], 1)
        p = np.poly1d(z)
        x_range = pd.date_range(time_df["listing_created_at"].min(),
                                 time_df["listing_created_at"].max(), periods=50)
        x_num = x_range.astype("int64") // 1e9
        ax.plot(x_range, p(x_num), color="gray", linewidth=1.2,
                linestyle="--", alpha=0.7, label="trend")

    from matplotlib.patches import Patch
    legend_els = [Patch(color="#5a9dc8", label="Available"),
                  Patch(color="#e07050", label="Sold")]
    ax.legend(handles=legend_els, fontsize=9)
    ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:.0f}"))
    ax.set_xlabel("Listing Created At (decoded from ObjectId)")
    ax.set_ylabel("Listed Price (USD)")
    ax.set_title("Listed Price vs. Listing Date", fontsize=13, pad=14)
    plt.tight_layout()
    plt.savefig("poshmark_price_over_time.png", dpi=150, bbox_inches="tight")
    plt.close()
    print("Saved poshmark_price_over_time.png")
else:
    print("Skipping price-over-time chart (not enough dated listings)")


print("\nDone.")