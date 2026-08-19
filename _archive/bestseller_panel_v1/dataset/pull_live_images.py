#!/usr/bin/env python3
"""Download product images for today's unlabeled live-snapshot products and
emit a cv_manifest-style JSONL for a vision-pipeline run.

Input:  out/live_unlabeled_20260805.jsonl (unique products, nk = normalized key)
Output: images/live20260805/<sanitized-nk>.jpg
        out/cv_manifest_live20260805.jsonl (product_id = normalized key)

Princess Polly rows have no card image; recovered via the Shopify
/products/<handle>.js endpoint.
"""

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import OUT_DIR, fetch  # noqa: E402

IMG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "images", "live20260805")
os.makedirs(IMG_DIR, exist_ok=True)
SRC = os.path.join(OUT_DIR, "live_unlabeled_20260805.jsonl")
MANIFEST = os.path.join(OUT_DIR, "cv_manifest_live20260805.jsonl")

UA = {"User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                     "AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/126.0.0.0 Safari/537.36")}


def clean_img_url(u):
    if not u:
        return None
    u = u.strip()
    if u.startswith("//"):
        u = "https:" + u
    u = u.replace("{width}", "800").replace("%7Bwidth%7D", "800")
    if not u.startswith("http"):
        return None
    return u


def pp_image(product_url):
    """Princess Polly: Shopify product JS endpoint carries the image list."""
    code, body, _ = fetch(product_url.split("?")[0] + ".js", headers=UA)
    if code == 200 and body:
        try:
            d = json.loads(body)
            imgs = d.get("images") or []
            if imgs:
                return clean_img_url(imgs[0])
        except (json.JSONDecodeError, TypeError):
            pass
    return None


def main():
    prods = [json.loads(ln) for ln in open(SRC) if ln.strip()]
    print(f"{len(prods)} unlabeled products", flush=True)

    def job(p):
        nk = p["nk"]
        fname = re.sub(r"[^A-Za-z0-9._-]", "-", nk)[:120] + ".jpg"
        dest = os.path.join(IMG_DIR, fname)
        if os.path.exists(dest) and os.path.getsize(dest) > 4000:
            return nk, dest
        url = clean_img_url(p.get("image_url"))
        if not url and p["source"] == "princesspolly":
            url = pp_image(p["product_url"])
        if not url:
            return nk, None
        code, body, _ = fetch(url, headers=UA)
        if code == 200 and body and len(body) > 4000:
            with open(dest, "wb") as fh:
                fh.write(body)
            return nk, dest
        return nk, None

    got = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, (nk, dest) in enumerate(ex.map(job, prods), 1):
            got[nk] = dest
            if i % 100 == 0:
                ok = sum(1 for v in got.values() if v)
                print(f"  {i}/{len(prods)} fetched ({ok} ok)", flush=True)

    n_ok = 0
    with open(MANIFEST, "w") as out:
        for p in prods:
            dest = got.get(p["nk"])
            if not dest:
                continue
            n_ok += 1
            out.write(json.dumps({
                "product_id": p["nk"], "source": p["source"],
                "title": p.get("title"), "description": None,
                "price": None, "currency": "USD",
                "category_hint": f"{p['wall']}|{p['division']}",
                "product_url": p["product_url"], "dates_pending": False,
                "image_paths": [dest],
                "first_seen_date": "2026-08-05",
                "snapshot_date": "2026-08-05",
            }) + "\n")
    print(f"DONE: {n_ok}/{len(prods)} products with images -> {MANIFEST}")


if __name__ == "__main__":
    main()
