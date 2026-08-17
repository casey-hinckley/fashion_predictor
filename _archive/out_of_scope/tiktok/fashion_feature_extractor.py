"""
Converts raw fashion_attributes.json into ML-ready feature vectors.

Outputs:
  fashion_features.csv     — one row per image, multi-hot attribute flags + trend label
  fashion_trend_profiles.csv — one row per trend hashtag, attribute frequencies (0–1)
"""

import json
import pandas as pd
from collections import defaultdict

# ---------------------------------------------------------------------------
# Bucket taxonomies  (keyword → canonical bucket)
# ---------------------------------------------------------------------------

COLOR_BUCKETS = {
    "black":    ["black", "jet", "onyx", "charcoal", "dark grey", "dark gray"],
    "white":    ["white", "off-white", "chalk", "snow"],
    "gray":     ["gray", "grey", "silver", "ash", "slate"],
    "beige":    ["beige", "cream", "ivory", "tan", "nude", "camel", "oatmeal", "sand", "ecru", "natural"],
    "brown":    ["brown", "cognac", "chocolate", "tobacco", "espresso", "mocha", "toffee"],
    "red":      ["red", "crimson", "burgundy", "wine", "maroon", "cherry", "scarlet", "brick"],
    "pink":     ["pink", "blush", "rose", "mauve", "fuchsia", "magenta", "coral", "peach", "salmon", "baby pink", "dusty pink", "light pink"],
    "orange":   ["orange", "amber", "apricot", "pumpkin"],
    "yellow":   ["yellow", "mustard", "lemon", "butter", "canary", "golden"],
    "green":    ["green", "olive", "sage", "forest", "mint", "emerald", "hunter", "army", "lime", "teal", "moss", "pistachio"],
    "blue":     ["blue", "navy", "cobalt", "royal", "sky", "powder", "baby blue", "light blue", "indigo", "aqua", "periwinkle", "denim blue"],
    "purple":   ["purple", "lavender", "lilac", "violet", "plum", "grape", "eggplant"],
    "gold":     ["gold", "metallic gold", "champagne"],
    "silver":   ["silver", "metallic silver", "chrome"],
    "multi":    ["multi", "mixed", "colorful", "rainbow", "tie-dye"],
}

PATTERN_BUCKETS = {
    "solid":        ["solid", "plain", "monochrome", "single color", "one color"],
    "floral":       ["floral", "flower", "botanical", "daisy", "rose print", "bloom"],
    "plaid_check":  ["plaid", "check", "gingham", "tartan", "houndstooth", "grid", "windowpane"],
    "stripe":       ["stripe", "striped", "pinstripe", "nautical stripe"],
    "animal_print": ["animal", "leopard", "snake", "zebra", "cheetah", "tiger", "croc", "reptile"],
    "graphic":      ["graphic", "logo", "text", "slogan", "print", "photographic", "illustration"],
    "abstract":     ["abstract", "tie-dye", "marble", "camouflage", "camo", "dip dye", "swirl"],
    "lace":         ["lace"],
    "embroidered":  ["embroidered", "embroidery", "needlework"],
}

MATERIAL_BUCKETS = {
    "denim":          ["denim", "jean"],
    "cotton":         ["cotton", "jersey", "poplin", "canvas", "chambray"],
    "leather":        ["leather", "faux leather", "suede", "patent", "vegan leather", "pvc"],
    "silk_satin":     ["silk", "satin"],
    "chiffon":        ["chiffon"],
    "linen":          ["linen", "linen blend"],
    "knit_wool":      ["knit", "wool", "cashmere", "sweater", "ribbed", "cable", "fleece", "crochet", "mohair"],
    "velvet":         ["velvet"],
    "sheer_mesh":     ["mesh", "sheer", "tulle", "organza", "fishnet"],
    "lace":           ["lace"],
    "rubber_plastic": ["rubber", "plastic"],
    "metal":          ["metal", "chain", "hardware"],
    "woven_natural":  ["straw", "woven", "rattan", "jute", "raffia", "bamboo", "wicker"],
}

FIT_BUCKETS = {
    "fitted":     ["fitted", "tight", "slim", "body-con", "bodycon", "snug", "tailored", "form-fitting"],
    "relaxed":    ["relaxed", "oversized", "loose", "baggy", "boxy", "wide", "slouchy", "flowy", "flowy"],
    "structured": ["structured", "sharp", "stiff"],
}

TOP_TYPE_BUCKETS = {
    "cami_tank":      ["camisole", "cami", "tank", "tube top", "strapless", "spaghetti"],
    "tee":            ["tee", "t-shirt", "tshirt", "graphic tee"],
    "blouse_shirt":   ["blouse", "shirt", "button", "button-up", "woven top"],
    "bodysuit":       ["bodysuit"],
    "sweater":        ["sweater", "pullover", "hoodie", "sweatshirt", "cardigan", "knitwear"],
    "crop":           ["crop top", "cropped"],
    "corset":         ["corset", "bustier", "bralette"],
    "blazer_jacket":  ["blazer", "jacket", "coat", "trench", "bomber"],
    "peplum":         ["peplum"],
}

BOTTOM_TYPE_BUCKETS = {
    "jeans":        ["jeans", "denim pants", "denim jeans"],
    "shorts":       ["shorts", "cutoffs", "cut-off"],
    "mini_skirt":   ["mini skirt", "micro skirt", "mini"],
    "midi_skirt":   ["midi skirt", "midi"],
    "maxi_skirt":   ["maxi skirt", "maxi", "long skirt", "floor-length skirt"],
    "trousers":     ["trousers", "slacks", "chinos", "wide leg", "wide-leg", "straight leg", "flare", "cargo"],
    "leggings":     ["leggings", "tights", "bike shorts"],
}

SHOE_TYPE_BUCKETS = {
    "sneakers": ["sneaker", "trainer", "athletic shoe", "tennis shoe", "running shoe"],
    "boots":    ["boot", "bootie", "chelsea", "combat", "knee-high", "ankle boot", "western boot"],
    "heels":    ["heel", "pump", "stiletto", "wedge", "kitten heel", "platform heel", "high heel"],
    "sandals":  ["sandal", "flip flop", "slide", "thong sandal", "strappy"],
    "flats":    ["flat", "ballet", "loafer", "mule", "oxford", "mary jane", "espadrille"],
}

ACCESSORY_TYPE_BUCKETS = {
    "bag":        ["bag", "purse", "tote", "clutch", "backpack", "crossbody", "handbag", "satchel", "pouch"],
    "necklace":   ["necklace", "chain", "pendant", "choker"],
    "belt":       ["belt"],
    "hat":        ["hat", "cap", "beret", "beanie", "bucket hat", "fedora", "cowboy hat", "baseball cap"],
    "sunglasses": ["sunglasses", "glasses", "shades"],
    "bracelet":   ["bracelet", "cuff", "bangle"],
    "ring":       ["ring"],
    "earring":    ["earring", "hoop", "stud earring"],
    "scarf":      ["scarf", "wrap", "bandana"],
}

# ---------------------------------------------------------------------------
# Matching helpers
# ---------------------------------------------------------------------------

def match_buckets(text: str, buckets: dict) -> list[str]:
    """Return all bucket keys whose keywords appear in `text`."""
    if not text:
        return []
    text_lower = text.lower()
    return [key for key, kws in buckets.items() if any(kw in text_lower for kw in kws)]


def item_text(item: dict, *fields) -> str:
    return " ".join(item.get(f, "") or "" for f in fields)


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def extract_row(entry: dict) -> dict:
    feats: dict = {}
    outfits = entry.get("outfits", [])
    outfit = outfits[0] if outfits else {}

    # --- Tops ---
    tops = outfit.get("tops", [])
    feats["has_tops"] = int(bool(tops))
    top_colors = sum((match_buckets(item_text(t, "color"), COLOR_BUCKETS) for t in tops), [])
    top_patterns = sum((match_buckets(item_text(t, "pattern"), PATTERN_BUCKETS) for t in tops), [])
    top_materials = sum((match_buckets(item_text(t, "material"), MATERIAL_BUCKETS) for t in tops), [])
    top_fits = sum((match_buckets(item_text(t, "fit"), FIT_BUCKETS) for t in tops), [])
    top_types = sum((match_buckets(item_text(t, "cut", "style_notes"), TOP_TYPE_BUCKETS) for t in tops), [])
    for b in COLOR_BUCKETS:    feats[f"top_color_{b}"]    = int(b in top_colors)
    for b in PATTERN_BUCKETS:  feats[f"top_pattern_{b}"]  = int(b in top_patterns)
    for b in MATERIAL_BUCKETS: feats[f"top_material_{b}"] = int(b in top_materials)
    for b in FIT_BUCKETS:      feats[f"top_fit_{b}"]      = int(b in top_fits)
    for b in TOP_TYPE_BUCKETS: feats[f"top_type_{b}"]     = int(b in top_types)

    # --- Bottoms ---
    bots = outfit.get("bottoms", [])
    feats["has_bottoms"] = int(bool(bots))
    bot_colors = sum((match_buckets(item_text(b, "color"), COLOR_BUCKETS) for b in bots), [])
    bot_patterns = sum((match_buckets(item_text(b, "pattern"), PATTERN_BUCKETS) for b in bots), [])
    bot_materials = sum((match_buckets(item_text(b, "material"), MATERIAL_BUCKETS) for b in bots), [])
    bot_fits = sum((match_buckets(item_text(b, "fit"), FIT_BUCKETS) for b in bots), [])
    bot_types = sum((match_buckets(item_text(b, "cut", "style_notes", "length"), BOTTOM_TYPE_BUCKETS) for b in bots), [])
    for b in COLOR_BUCKETS:      feats[f"bot_color_{b}"]    = int(b in bot_colors)
    for b in PATTERN_BUCKETS:    feats[f"bot_pattern_{b}"]  = int(b in bot_patterns)
    for b in MATERIAL_BUCKETS:   feats[f"bot_material_{b}"] = int(b in bot_materials)
    for b in FIT_BUCKETS:        feats[f"bot_fit_{b}"]      = int(b in bot_fits)
    for b in BOTTOM_TYPE_BUCKETS: feats[f"bot_type_{b}"]    = int(b in bot_types)

    # --- Shoes ---
    shoes = outfit.get("shoes", [])
    feats["has_shoes"] = int(bool(shoes))
    shoe_colors = sum((match_buckets(item_text(s, "color"), COLOR_BUCKETS) for s in shoes), [])
    shoe_types = sum((match_buckets(item_text(s, "cut", "style_notes"), SHOE_TYPE_BUCKETS) for s in shoes), [])
    for b in COLOR_BUCKETS:    feats[f"shoe_color_{b}"] = int(b in shoe_colors)
    for b in SHOE_TYPE_BUCKETS: feats[f"shoe_type_{b}"] = int(b in shoe_types)

    # --- Accessories ---
    accs = outfit.get("accessories", [])
    feats["has_accessories"] = int(bool(accs))
    for b, kws in ACCESSORY_TYPE_BUCKETS.items():
        has = any(
            any(kw in item_text(a, "cut", "style_notes").lower() for kw in kws)
            for a in accs
        )
        feats[f"acc_{b}"] = int(has)

    return feats


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    with open("fashion_attributes.json") as f:
        data = json.load(f)

    rows = []
    for img_path, entry in data.items():
        feats = extract_row(entry)
        feats["trend"]      = entry.get("hashtag", "")
        feats["post_id"]    = entry.get("post_id", "")
        feats["image_path"] = img_path
        rows.append(feats)

    df = pd.DataFrame(rows)

    # Move label + id cols to front
    meta_cols = ["trend", "post_id", "image_path"]
    feature_cols = [c for c in df.columns if c not in meta_cols]
    df = df[meta_cols + feature_cols]

    df.to_csv("fashion_features.csv", index=False)
    print(f"fashion_features.csv  →  {len(df)} rows × {len(feature_cols)} features")
    print(f"\nTrend distribution:\n{df['trend'].value_counts().to_string()}")

    # Feature coverage (% of posts where flag == 1)
    coverage = df[feature_cols].mean().sort_values(ascending=False)
    print(f"\nTop 20 most common features:")
    print(coverage.head(20).to_string())

    # --- Trend profiles: frequency of each attribute per trend ---
    profile = df.groupby("trend")[feature_cols].mean()
    profile.to_csv("fashion_trend_profiles.csv")
    print(f"\nfashion_trend_profiles.csv  →  {profile.shape[0]} trends × {profile.shape[1]} features")

    # Show which features best differentiate trends (highest variance across trends)
    variance = profile.var()
    top_differentiators = variance.sort_values(ascending=False).head(15)
    print(f"\nTop 15 features that vary most across trends (best trend indicators):")
    print(top_differentiators.to_string())


if __name__ == "__main__":
    main()