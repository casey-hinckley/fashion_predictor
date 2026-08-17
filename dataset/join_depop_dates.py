#!/usr/bin/env python3
"""Patch real depop dates onto the manifest AFTER the date-fix re-crawl.

Run once `depop_harvest.py` (with the fixed cursor decoder) finishes. It reads
the fresh observations_depop.jsonl (correct sold dates), and for every manifest
row with dates_pending=true it fills:
  sold_date, sold_month, date_precision   (from the sold-list cursor)
  dates_pending -> false
(The id-curve listing estimate previously written to first_seen_date was
dropped 2026-08-12 — never used downstream. Depop rows now carry no
first_seen_* fields; this script strips stale ones on rerun.)
image_paths and every other field are preserved untouched — this is a pure
metadata merge keyed on product_id, so NO image is re-downloaded.

Also rebuilds observations.duckdb (observations + products tables) with
union_by_name=true so the retail/depop row-shape difference doesn't break the
JSON schema auto-detect (the bug that crashed the old sample_and_package.py).

Idempotent. Rerun safe. Retail rows pass through unchanged.
"""

import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import IMG_DIR, OUT_DIR                           # noqa: E402

DEPOP_IMGS_PER_ITEM = 2


def disk_image_paths(product_id, source):
    """Source of truth = files on disk. Retail: one sha1-named jpg under the
    source dir. Depop: up to N numbered jpgs under the product-id dir."""
    if source == "depop":
        pid = product_id.split(":", 1)[1]
        d = os.path.join(IMG_DIR, "depop", pid)
        out = []
        for j in range(1, DEPOP_IMGS_PER_ITEM + 1):
            p = os.path.join(d, f"{j}.jpg")
            if os.path.exists(p) and os.path.getsize(p) > 2000:
                out.append(p)
        return out
    fn = hashlib.sha1(product_id.encode()).hexdigest()[:16] + ".jpg"
    p = os.path.join(IMG_DIR, "retail", source, fn)
    return [p] if os.path.exists(p) and os.path.getsize(p) > 2000 else []

DEPOP_OBS = os.path.join(OUT_DIR, "observations_depop.jsonl")
MANIFEST = os.path.join(OUT_DIR, "cv_manifest.jsonl")


def datestr(epoch):
    return time.strftime("%Y-%m-%d", time.gmtime(epoch)) if epoch else None


def monthstr(epoch):
    return time.strftime("%Y-%m", time.gmtime(epoch)) if epoch else None


def main():
    if not os.path.exists(DEPOP_OBS):
        sys.exit(f"no {DEPOP_OBS} — run the date-fix depop_harvest.py first")
    if not os.path.exists(MANIFEST):
        sys.exit(f"no {MANIFEST} — run pull_images_fast.py first")

    # depop product_id -> sold info (each depop product = one sale, 1:1)
    sold = {}
    for r in open(DEPOP_OBS):
        r = json.loads(r)
        pid = r.get("product_id")
        ts = r.get("obs_ts")
        if pid is None:
            continue
        sold[f"depop:{pid}"] = {"sold_ts": ts,
                                "precision": r.get("date_precision")}
    print(f"loaded {len(sold)} depop products with real dates", flush=True)

    rows = [json.loads(l) for l in open(MANIFEST)]
    patched = missing = with_img = 0
    src_of = {}
    for row in rows:
        # reconcile image_paths from DISK (source of truth) — folds in images
        # from every pull/recovery process regardless of who wrote the manifest
        src = row.get("source")
        src_of[row["product_id"]] = src
        row["image_paths"] = disk_image_paths(row["product_id"], src)
        if row["image_paths"]:
            with_img += 1
        # depop rows never had a real first-seen date — the id-curve estimate
        # was dropped 2026-08-12 (unused); strip stale values on rerun
        if src == "depop":
            row.pop("first_seen_date", None)
            row.pop("first_seen_source", None)
        # apply real depop dates
        if not row.get("dates_pending"):
            continue
        info = sold.get(row["product_id"])
        if not info or not info["sold_ts"]:
            missing += 1
            continue
        row["sold_date"] = datestr(info["sold_ts"])
        row["sold_month"] = monthstr(info["sold_ts"])
        row["date_precision"] = info["precision"]
        row["dates_pending"] = False
        patched += 1

    tmp = MANIFEST + ".tmp"
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, MANIFEST)
    print(f"patched {patched} depop dates; {missing} missing dates; "
          f"{with_img}/{len(rows)} rows have images on disk", flush=True)

    # rebuild duckdb with union_by_name (retail/depop shapes differ)
    try:
        import duckdb
        db = duckdb.connect(os.path.join(OUT_DIR, "observations.duckdb"))
        db.execute("CREATE OR REPLACE TABLE products AS SELECT * FROM "
                   "read_json_auto(?, union_by_name=true, maximum_object_size=20000000)",
                   [MANIFEST])
        for src, tbl in ((os.path.join(OUT_DIR, "observations_retail.jsonl"),
                          "obs_retail"),
                         (DEPOP_OBS, "obs_depop")):
            if os.path.exists(src):
                db.execute(f"CREATE OR REPLACE TABLE {tbl} AS SELECT * FROM "
                           "read_json_auto(?, union_by_name=true)", [src])
        db.close()
        print("rebuilt observations.duckdb (products, obs_retail, obs_depop)",
              flush=True)
    except Exception as e:
        print(f"duckdb rebuild skipped: {e}", flush=True)


if __name__ == "__main__":
    main()
