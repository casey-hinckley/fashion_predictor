"""
StockX product data visualizations.

Outputs:
  stockx_price_history.png   — price over time for all products
  stockx_price_overview.png  — ask / avg / annual range comparison
  stockx_demand_value.png    — sales volume vs avg price (market demand map)
  stockx_premium_vol.png     — price premium and volatility per product
"""

import json
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.ticker as mtick
import matplotlib.dates as mdates
import seaborn as sns
from datetime import datetime

# ---------------------------------------------------------------------------
# Load & prep
# ---------------------------------------------------------------------------

with open("stockx_products.json") as f:
    raw = json.load(f)

df = pd.DataFrame([{
    "title":          p["title"],
    "lowest_ask":     p["lowest_ask"],
    "highest_bid":    p["highest_bid"],
    "annual_low":     p["annual_low"],
    "annual_high":    p["annual_high"],
    "avg_price_90d":  p["avg_price_90d"],
    "sales_count_90d":p["sales_count_90d"],
    "volatility":     p["volatility"],
    "price_premium":  p["price_premium"],
} for p in raw])

# Short display names
def shorten(title: str) -> str:
    title = title.replace("x ", "× ")
    parts = title.split()
    # Keep first ~5 meaningful words, drop trailing color/details
    short = " ".join(parts[:6])
    return short if len(short) <= 42 else short[:40] + "…"

df["short_name"] = df["title"].apply(shorten)

PALETTE = sns.color_palette("tab20", n_colors=len(df))
NAME_COLORS = dict(zip(df["short_name"], PALETTE))

plt.rcParams.update({
    "font.family": "sans-serif",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.facecolor": "white",
})

# ---------------------------------------------------------------------------
# 1. Price history — all products over time
# ---------------------------------------------------------------------------

fig, ax = plt.subplots(figsize=(14, 7))

for p, color in zip(raw, PALETTE):
    history = p["price_history"]
    if not history:
        continue
    dates  = [datetime.fromisoformat(h["timestamp"].replace("Z", "+00:00")) for h in history]
    prices = [h["price"] for h in history]
    short  = shorten(p["title"])
    ax.plot(dates, prices, label=short, color=color, linewidth=1.6, alpha=0.85)

ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=1))
plt.setp(ax.xaxis.get_majorticklabels(), rotation=30, ha="right")
ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:,.0f}"))
ax.set_title("StockX Price History — All Products", fontsize=14, pad=14)
ax.set_ylabel("Sale Price (USD)")
ax.legend(fontsize=7.5, loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False)
plt.tight_layout()
plt.savefig("stockx_price_history.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved stockx_price_history.png")


# ---------------------------------------------------------------------------
# 2. Price overview — current ask, 90d avg, annual range
# ---------------------------------------------------------------------------

df_sorted = df.sort_values("avg_price_90d", ascending=True).reset_index(drop=True)
y = range(len(df_sorted))
colors = [NAME_COLORS[n] for n in df_sorted["short_name"]]

fig, ax = plt.subplots(figsize=(12, 7))

# Annual range bars (background)
for i, row in df_sorted.iterrows():
    ax.barh(i, row["annual_high"] - row["annual_low"],
            left=row["annual_low"], height=0.5,
            color=colors[i], alpha=0.2, zorder=1)

# 90d avg marker
ax.scatter(df_sorted["avg_price_90d"], y, color=colors, s=80, zorder=3, label="90d Avg Price")

# Current ask marker
ax.scatter(df_sorted["lowest_ask"], y, color=colors, marker="|", s=200,
           linewidths=2, zorder=3, label="Current Ask")

ax.set_yticks(list(y))
ax.set_yticklabels(df_sorted["short_name"], fontsize=9)
ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:,.0f}"))
ax.set_title("Price Overview per Product\n(bar = annual range, dot = 90d avg, line = current ask)", fontsize=13, pad=14)
ax.set_xlabel("Price (USD)")
ax.legend(loc="lower right", fontsize=9)
plt.tight_layout()
plt.savefig("stockx_price_overview.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved stockx_price_overview.png")


# ---------------------------------------------------------------------------
# 3. Demand vs. value map — sales volume × avg price
# ---------------------------------------------------------------------------

fig, ax = plt.subplots(figsize=(11, 7))

for i, row in df.iterrows():
    color = NAME_COLORS[row["short_name"]]
    ax.scatter(row["avg_price_90d"], row["sales_count_90d"],
               color=color, s=120, zorder=3)
    ax.annotate(
        row["short_name"],
        xy=(row["avg_price_90d"], row["sales_count_90d"]),
        xytext=(6, 4), textcoords="offset points",
        fontsize=7.5, color="#333333",
    )

ax.set_xlabel("90-Day Average Sale Price (USD)")
ax.set_ylabel("90-Day Sales Volume")
ax.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"${x:,.0f}"))
ax.yaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"{x:,.0f}"))
ax.set_title("Market Demand Map\n90-Day Sales Volume vs. Average Price", fontsize=13, pad=14)
ax.axhline(df["sales_count_90d"].median(), color="gray", linestyle="--", linewidth=0.8, alpha=0.6)
ax.axvline(df["avg_price_90d"].median(), color="gray", linestyle="--", linewidth=0.8, alpha=0.6)
ax.text(df["avg_price_90d"].median() + 3, ax.get_ylim()[0] + 10,
        "median price", fontsize=7, color="gray")
plt.tight_layout()
plt.savefig("stockx_demand_value.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved stockx_demand_value.png")


# ---------------------------------------------------------------------------
# 4. Price premium & volatility
# ---------------------------------------------------------------------------

df_sorted2 = df.sort_values("price_premium", ascending=True).reset_index(drop=True)
colors2 = [NAME_COLORS[n] for n in df_sorted2["short_name"]]

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 6))

# Price premium
bars = ax1.barh(df_sorted2["short_name"], df_sorted2["price_premium"],
                color=colors2, edgecolor="none")
ax1.xaxis.set_major_formatter(mtick.FuncFormatter(lambda x, _: f"{x:.0%}"))
ax1.axvline(0, color="black", linewidth=0.8)
ax1.set_title("Price Premium Above Retail", fontsize=12, pad=12)
ax1.set_xlabel("Premium (0% = at retail)")
ax1.tick_params(axis="y", labelsize=8.5)
for bar, val in zip(bars, df_sorted2["price_premium"]):
    ax1.text(val + 0.01, bar.get_y() + bar.get_height() / 2,
             f"{val:.0%}", va="center", fontsize=8)

# Volatility (drop None)
df_vol = df_sorted2.dropna(subset=["volatility"])
colors_vol = [NAME_COLORS[n] for n in df_vol["short_name"]]
ax2.barh(df_vol["short_name"], df_vol["volatility"],
         color=colors_vol, edgecolor="none")
ax2.set_title("Price Volatility", fontsize=12, pad=12)
ax2.set_xlabel("Volatility score (higher = more price swings)")
ax2.tick_params(axis="y", labelsize=8.5)

fig.suptitle("Market Signal: Premium & Volatility per Product", fontsize=14, y=1.02)
plt.tight_layout()
plt.savefig("stockx_premium_vol.png", dpi=150, bbox_inches="tight")
plt.close()
print("Saved stockx_premium_vol.png")

print("\nDone.")
