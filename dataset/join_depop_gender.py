#!/usr/bin/env python3
"""Annotate depop rows with gender via the numeric category taxonomy.

Depop's sold-list API returns only a numeric category_id, but the category
tree itself is gendered at the top level (Menswear=1, Womenswear=8, Kids=22,
plus non-apparel verticals). out/depop_categories_v1.json holds that tree,
fetched once from webapi /api/v1/categories/ through the stealth browser
session (direct curl gets 403).

Adds to every observations_depop.jsonl row:
  gender               "men" | "women" | "kids" | null  (null = non-apparel
                                                         or retired/unknown)
  category_top         top-level node text ("Menswear", "Jewellery", ...)
  category_path        full path, e.g. "Womenswear > Tops > Blouses"
  garment_type_listed  canonical CV garment type when the taxonomy leaf is
                       determinate (vision term-bank vocabulary), else null
  garment_zone_listed  "lower" | "upper" | "dress" | "nonbody" | null —
                       body zone implied by the taxonomy section; set even
                       when the leaf is missing/ambiguous ("Bottoms" alone)
and joins all of it onto cv_manifest.jsonl depop rows by product_id
(manifest rows carry no category_id). Retail rows untouched. The vision
pipeline treats garment_type_listed as authoritative (seller-declared
taxonomy beats title mining) and uses garment_zone_listed to veto
resolution candidates from the wrong body zone.

Idempotent. Rerun safe. Atomic rewrite (tmp + os.replace).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import OUT_DIR                                     # noqa: E402

CATS = os.path.join(OUT_DIR, "depop_categories_v1.json")
DEPOP_OBS = os.path.join(OUT_DIR, "observations_depop.jsonl")
MANIFEST = os.path.join(OUT_DIR, "cv_manifest.jsonl")

GENDER_OF_TOP = {"Menswear": "men", "Womenswear": "women", "Kids": "kids"}

ZONE_OF_SECTION = {"Bottoms": "lower", "Tops": "upper", "Outerwear": "upper",
                   "Dresses": "dress", "Shoes": "nonbody",
                   "Accessories": "nonbody", "Lingerie": "nonbody",
                   "Underwear": "nonbody"}

# taxonomy leaf -> canonical garment type (vision term-bank vocabulary),
# scoped by section because leaf names repeat with different meanings
# ("Vests" = tank top under Tops, gilet under Outerwear; "Other" = anything).
# Only determinate leaves map; ambiguous ones stay None (zone still applies).
TYPE_OF_LEAF = {
    "Bottoms": {
        "Jeans": "jeans", "Bootcut jeans": "jeans", "Boyfriend jeans": "jeans",
        "Flare jeans": "jeans", "High waisted jeans": "jeans",
        "Mom Jeans": "jeans", "Ripped jeans": "jeans", "Skinny jeans": "jeans",
        "Wide leg jeans": "jeans", "Jeggings": "jeans",
        "Casual trousers": "trousers", "Dress trousers": "trousers",
        "Joggers": "trousers", "Sweatpants": "trousers",
        "Tracksuits": "trousers", "Culottes": "trousers",
        "Leggings": "leggings", "Shorts": "shorts",
        "Skirts": "skirt", "Maxi skirts": "skirt", "Mini skirts": "skirt",
        "Pencil Skirts": "skirt", "Pleated Skirts": "skirt",
    },
    "Tops": {
        "T-shirts": "t-shirt", "Tank tops": "t-shirt",
        "Polo shirts": "t-shirt", "Jerseys": "t-shirt",
        "Hoodies": "hoodie", "Sweatshirts": "hoodie",
        "Sweaters": "sweater", "Jumpers": "sweater", "Cardigans": "sweater",
        "Casual shirts": "shirt", "Dress shirts": "shirt",
        "Blouses": "shirt", "Shirts": "shirt",
    },
    "Outerwear": {
        "Bomber jackets": "jacket", "Denim jackets": "jacket",
        "Leather jackets": "jacket", "Puffer jackets": "jacket",
        "Track jackets": "jacket", "Windbreakers": "jacket",
        "Blazers": "jacket",
        "Parkas": "coat", "Pea coats": "coat", "Trench coats": "coat",
        "Faux fur coats": "coat",
    },
    "Accessories": {
        "Hats": "hat", "Caps": "hat",
        "Bags": "bag", "Bags & Purses": "bag",
    },
    "Lingerie": {"Swimwear": "swimwear", "Bras": "underwear",
                 "Underwear": "underwear"},
    "Underwear": {"Swimwear": "swimwear", "Boxers": "underwear",
                  "Briefs": "underwear"},
}
# one-piece leaves under Dresses that are NOT dresses — no type, no zone
NOT_A_DRESS = {"Jumpsuits", "Rompers", "Suits"}


def listed_of(path_parts):
    """(garment_type_listed, garment_zone_listed) from a taxonomy path.
    Only Menswear/Womenswear get zones — Kids sizes/shapes differ too much
    for the adult geometry templates, so Kids stays unconstrained."""
    if len(path_parts) < 2 or path_parts[0] not in ("Menswear", "Womenswear"):
        return None, None
    section = path_parts[1]
    leaf = path_parts[2] if len(path_parts) > 2 else None
    if section == "Dresses":
        if leaf in NOT_A_DRESS:
            return None, None
        return "dress", "dress"
    if section == "Shoes":
        return "shoes", "nonbody"
    zone = ZONE_OF_SECTION.get(section)
    gtype = TYPE_OF_LEAF.get(section, {}).get(leaf) if leaf else None
    if gtype is None and section == "Accessories" and leaf:
        gtype = "jewelry or accessory"
    return gtype, zone


def load_category_map():
    flat = {}

    def walk(node, path):
        p = path + [node["text"]]
        flat[node["id"]] = p
        for c in node.get("children", []):
            walk(c, p)

    for top in json.load(open(CATS)):
        walk(top, [])
    return flat


def main():
    if not os.path.exists(CATS):
        sys.exit(f"no {CATS} — fetch /api/v1/categories/ via the browser "
                 f"session first")
    if not os.path.exists(DEPOP_OBS):
        sys.exit(f"no {DEPOP_OBS}")
    flat = load_category_map()

    gender_of_pid = {}
    n = unknown = 0
    tmp = DEPOP_OBS + ".tmp"
    with open(tmp, "w") as fh:
        for line in open(DEPOP_OBS):
            row = json.loads(line)
            n += 1
            path = flat.get(row.get("category_id"))
            if path:
                row["category_top"] = path[0]
                row["category_path"] = " > ".join(path)
                row["gender"] = GENDER_OF_TOP.get(path[0])
                gtype, zone = listed_of(path)
            else:
                row["category_top"] = row["category_path"] = None
                row["gender"] = None
                gtype = zone = None
                unknown += 1
            row["garment_type_listed"] = gtype
            row["garment_zone_listed"] = zone
            gender_of_pid[f"depop:{row['product_id']}"] = (
                row["gender"], row["category_path"], gtype, zone)
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, DEPOP_OBS)
    print(f"observations: {n} rows annotated, {unknown} unknown category",
          flush=True)

    if os.path.exists(MANIFEST):
        joined = miss = 0
        tmp = MANIFEST + ".tmp"
        with open(tmp, "w") as fh:
            for line in open(MANIFEST):
                row = json.loads(line)
                if row.get("source") == "depop":
                    g = gender_of_pid.get(row["product_id"])
                    if g:
                        (row["gender"], row["category_path"],
                         row["garment_type_listed"],
                         row["garment_zone_listed"]) = g
                        joined += 1
                    else:
                        miss += 1
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(tmp, MANIFEST)
        print(f"manifest: {joined} depop rows joined, {miss} without a "
              f"matching observation", flush=True)

    # refresh duckdb tables so downstream queries see the new columns
    try:
        import duckdb
        db = duckdb.connect(os.path.join(OUT_DIR, "observations.duckdb"))
        db.execute("CREATE OR REPLACE TABLE obs_depop AS SELECT * FROM "
                   "read_json_auto(?, union_by_name=true)", [DEPOP_OBS])
        if os.path.exists(MANIFEST):
            db.execute("CREATE OR REPLACE TABLE products AS SELECT * FROM "
                       "read_json_auto(?, union_by_name=true, "
                       "maximum_object_size=20000000)", [MANIFEST])
        db.close()
        print("rebuilt observations.duckdb (obs_depop, products)", flush=True)
    except Exception as e:
        print(f"duckdb rebuild skipped: {e}", flush=True)


if __name__ == "__main__":
    main()
