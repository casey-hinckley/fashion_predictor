#!/usr/bin/env python3
"""Build cv_manifest_catalog.jsonl for the Shopify catalog/shelf universe.

Unions live-catalog products (rich metadata) with archived-sitemap products
(dead items: handle+title+image only), deduped by (source, handle) with the
catalog winning. Emits CV-spec rows ONLY for products whose image is already
on disk — safe to re-run while pull_catalog_images.py is still downloading;
each rebuild picks up newly landed images.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import OUT_DIR  # noqa: E402
from pull_catalog_images import (CATALOG, SHELF, img_path,  # noqa: E402
                                 safe_iter)

MANIFEST = os.path.join(OUT_DIR, "cv_manifest_catalog.jsonl")


def main():
    rows, seen = [], set()
    for r in safe_iter(CATALOG):
        key = (r["source"], r["handle"])
        if key in seen:
            continue
        seen.add(key)
        p = img_path(r["source"], r["handle"])
        if not os.path.exists(p):
            continue
        rows.append({
            "product_id": f"cat|{r['source']}|{r['handle']}",
            "source": r["source"],
            "image_paths": [p],
            "title": r.get("title"),
            "description": r.get("description"),
            "price": r.get("price"),
            "currency": r.get("currency"),
            "first_seen_date": (r.get("obs_ts") or "")[:10] or None,
            "snapshot_date": r.get("crawl_date"),
            "category_hint": r.get("product_type") or None,
            "shelf_status": "live",
        })
    for rec in safe_iter(SHELF):
        for p in rec.get("products", []):
            key = (rec["source"], p["handle"])
            if key in seen:
                continue
            seen.add(key)
            path = img_path(rec["source"], p["handle"])
            if not os.path.exists(path):
                continue
            ts = rec.get("ts_first") or ""
            rows.append({
                "product_id": f"cat|{rec['source']}|{p['handle']}",
                "source": rec["source"],
                "image_paths": [path],
                "title": p.get("title"),
                "description": None,
                "price": None,
                "currency": None,
                "first_seen_date": (f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
                                    if len(ts) >= 8 else None),
                "snapshot_date": None,
                "category_hint": None,
                "shelf_status": "dead",
            })
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, MANIFEST)
    n_dead = sum(1 for r in rows if r["shelf_status"] == "dead")
    print(f"manifest: {len(rows)} products with images "
          f"({n_dead} dead-shelf)", flush=True)


if __name__ == "__main__":
    main()
