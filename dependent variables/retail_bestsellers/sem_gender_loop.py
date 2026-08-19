#!/usr/bin/env python3
"""Semantics-ONLY incremental CV over gender-wall product images.

SigLIP semantics-only pass (vision.pipeline._semantics_only_row), one row per unique
image, no geometry. Loops while fetch_gender_images.py downloads: each pass
processes images on disk whose product_id has no row yet, appends a parquet
shard to vision_data/rows/gender_sem/. Exits after one final pass once the
image fetch status reports complete.

product_id = "gw:<retailer>:<sha1(image_url)[:16]>" — one row per unique
image; wall membership/rank/month joins back later via
out/gender_walls_products.jsonl (image_url -> sha1).

IMPORTANT (July + depop ghost incidents): a processing error does NOT mark
the product done — errored ids go to out/gender_sem_errors.jsonl and are
retried only when the image file changes; ids with an error record are
skipped within a run but never written to a shard, so coverage checks stay
truthful.

Run from repo root:  .venv-vision/bin/python "dependent variables/retail_bestsellers/sem_gender_loop.py"
"""
import glob
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

MAP = os.path.join(HERE, "out", "gender_images_map.jsonl")
PRODUCTS = os.path.join(HERE, "out", "gender_walls_products.jsonl")
FETCH_STATUS = os.path.join(HERE, "gender_images_status.txt")
ERRORS = os.path.join(HERE, "out", "gender_sem_errors.jsonl")
ROWS_DIR = os.path.join(ROOT, "vision_data", "rows", "gender_sem")
STATUS = os.path.join(HERE, "gender_sem_status.txt")
IMG_ROOT = os.path.join(ROOT, "dataset", "images", "retail_gender")
STOP = os.path.join(HERE, "STOP_SEM")
FLUSH_EVERY = 1000


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def sha(u):
    return hashlib.sha1(u.encode()).hexdigest()


def product_meta():
    """First-seen meta per image url (title/gender/retailer/source)."""
    meta = {}
    if not os.path.exists(PRODUCTS):
        return meta
    for ln in open(PRODUCTS):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        u = r.get("image_url") or ""
        if u and u not in meta:
            meta[u] = {"title": r.get("title") or "",
                       "gender": r.get("gender") or "",
                       "retailer": r.get("retailer") or "",
                       "source": r.get("source") or "",
                       "product_url": r.get("product_url") or ""}
    return meta


def done_ids():
    import pandas as pd
    ids = set()
    for f in glob.glob(os.path.join(ROWS_DIR, "shard_*.parquet")):
        ids.update(pd.read_parquet(f, columns=["product_id"])["product_id"])
    return ids


def error_ids():
    ids = set()
    if os.path.exists(ERRORS):
        for ln in open(ERRORS):
            try:
                ids.add(json.loads(ln)["product_id"])
            except (ValueError, KeyError):
                continue
    return ids


def flush(rows):
    import pandas as pd
    if not rows:
        return
    path = os.path.join(ROWS_DIR,
                        f"shard_{int(time.time())}_{len(rows)}.parquet")
    pd.DataFrame(rows).to_parquet(path)


def one_pass(done, errs, meta):
    from vision import pipeline
    n = err = skip = 0
    t0 = time.time()
    batch = []
    ef = open(ERRORS, "a")
    if not os.path.exists(MAP):
        return 0, 0
    for ln in open(MAP):
        if os.path.exists(STOP):
            break
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not r.get("ok"):
            continue
        url, retailer = r["u"], r["r"]
        h = sha(url)
        pid = f"gw:{retailer}:{h[:16]}"
        if pid in done or pid in errs:
            continue
        path = os.path.join(IMG_ROOT, retailer, h[:2], h + ".jpg")
        if not os.path.exists(path):
            skip += 1
            continue
        m = meta.get(url, {})
        prod = {"product_id": pid, "source": f"gw_{m.get('source', retailer)}",
                "title": m.get("title", ""), "description": None,
                "category_hint": f"{retailer}|{m.get('gender', '')}",
                "product_url": m.get("product_url", ""),
                "image_paths": [path]}
        try:
            row = pipeline._semantics_only_row(prod, path, "unrouted")
            row["gender"] = m.get("gender", "")
            row["retailer"] = retailer
            row["image_url_sha"] = h
            batch.append(row)
            done.add(pid)
            n += 1
        except Exception as e:              # noqa: BLE001 — long batch run
            err += 1
            errs.add(pid)
            ef.write(json.dumps({"product_id": pid, "url": url,
                                 "err": str(e)[:200]}) + "\n")
            continue
        if len(batch) >= FLUSH_EVERY:
            flush(batch)
            batch = []
            rate = n / max(time.time() - t0, 1)
            status(f"pass: {n} rows ({err} err, {skip} pending, {rate:.1f}/s)")
            print(f"  {n} rows ({err} err, {rate:.1f}/s)", flush=True)
    flush(batch)
    ef.close()
    return n, err


def fetch_done():
    try:
        return "complete" in open(FETCH_STATUS).read()
    except OSError:
        return False


def main():
    os.makedirs(ROWS_DIR, exist_ok=True)
    while True:
        if os.path.exists(STOP):
            print("STOP requested", flush=True)
            return 1
        final = fetch_done()
        meta = product_meta()
        done = done_ids()
        errs = error_ids()
        n, err = one_pass(done, errs, meta)
        print(f"pass done: {n} new rows, {err} errors "
              f"(total {len(done)})", flush=True)
        if final:
            status(f"complete: {len(done)} images")
            print("image fetch complete and final sem pass done", flush=True)
            return 0
        time.sleep(180)


if __name__ == "__main__":
    sys.exit(main())
