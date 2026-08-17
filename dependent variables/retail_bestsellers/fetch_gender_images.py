#!/usr/bin/env python3
"""Continuous image fetcher for gender-wall products.

Loops while harvest_gender_walls.py runs: each pass scans
out/gender_walls_products.jsonl for image URLs not yet fetched, downloads
them from the retailer CDNs (LIVE hosts — scene7/img.abercrombie/nike/
adidas/zara/hm; deliberately NOT web.archive.org, which must stay a single
stream for the harvester), and records every outcome in
out/gender_images_map.jsonl. Exits after a final pass once the harvest
status file says DONE. Failures are recorded (ok=false) for a later
Wayback-fallback pass — never silently dropped.

Layout: ../../dataset/images/retail_gender/<retailer>/<sha1[:2]>/<sha1>.jpg
"""
import hashlib
import json
import os
import queue
import ssl
import threading
import time
import urllib.request

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:                       # last resort: unverified (public CDNs)
    SSL_CTX = ssl._create_unverified_context()

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PRODUCTS = os.path.join(HERE, "out", "gender_walls_products.jsonl")
HARVEST_STATUS = os.path.join(HERE, "gender_harvest_status.txt")
MAP = os.path.join(HERE, "out", "gender_images_map.jsonl")
STATUS = os.path.join(HERE, "gender_images_status.txt")
IMG_ROOT = os.path.join(ROOT, "dataset", "images", "retail_gender")

THREADS = 8
TIMEOUT = 25
MAX_BODY = 3_000_000
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/127.0.0.0 Safari/537.36"}


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def sha(u):
    return hashlib.sha1(u.encode()).hexdigest()


def img_path(retailer, url):
    h = sha(url)
    return os.path.join(IMG_ROOT, retailer, h[:2], h + ".jpg")


def known_urls():
    seen = {}
    if os.path.exists(MAP):
        for ln in open(MAP):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            seen[r["u"]] = r["ok"]
    return seen


def scan_products(seen):
    """Yield (retailer, url) for unseen image urls."""
    out, dedup = [], set()
    if not os.path.exists(PRODUCTS):
        return out
    for ln in open(PRODUCTS):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        u = r.get("image_url") or ""
        if (not u or u in seen or u in dedup
                or u.startswith("data:") or "web.archive.org" in u):
            continue
        dedup.add(u)
        out.append((r.get("retailer") or "unknown", u))
    return out


def fetch_one(retailer, url):
    path = img_path(retailer, url)
    if os.path.exists(path):
        return True, os.path.getsize(path)
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT,
                                    context=SSL_CTX) as r:
            body = r.read(MAX_BODY)
        if len(body) < 2000:            # error pages / empty pixels
            return False, len(body)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(body)
        os.rename(tmp, path)
        return True, len(body)
    except Exception:
        return False, 0


def one_pass(seen):
    todo = scan_products(seen)
    if not todo:
        return 0, 0
    q = queue.Queue()
    for job in todo:
        q.put(job)
    lock = threading.Lock()
    stats = {"ok": 0, "fail": 0}
    mf = open(MAP, "a")

    def worker():
        while True:
            try:
                retailer, url = q.get_nowait()
            except queue.Empty:
                return
            ok, size = fetch_one(retailer, url)
            with lock:
                stats["ok" if ok else "fail"] += 1
                mf.write(json.dumps({"u": url, "r": retailer, "ok": ok,
                                     "b": size}) + "\n")
                n = stats["ok"] + stats["fail"]
                if n % 200 == 0:
                    mf.flush()
                    status(f"pass: {n}/{len(todo)} "
                           f"(ok={stats['ok']} fail={stats['fail']})")

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    mf.close()
    for _, u in todo:
        seen[u] = True          # actual ok/fail already recorded in MAP
    return stats["ok"], stats["fail"]


def harvest_done():
    try:
        return "DONE" in open(HARVEST_STATUS).read()
    except OSError:
        return False


def main():
    os.makedirs(IMG_ROOT, exist_ok=True)
    os.makedirs(os.path.dirname(MAP), exist_ok=True)
    seen = known_urls()
    print(f"resuming with {len(seen)} known urls", flush=True)
    while True:
        final = harvest_done()
        ok, fail = one_pass(seen)
        print(f"pass: +{ok} ok, +{fail} fail (known {len(seen)})", flush=True)
        if final:
            status(f"complete: {len(seen)} urls")
            print("harvest DONE and final image pass finished", flush=True)
            return
        time.sleep(120)


if __name__ == "__main__":
    main()
