#!/usr/bin/env python3
"""Fast, parallel, DATE-INDEPENDENT image pull for the CV pipeline.

Why this exists (2026-08-01): the depop sold-date cursor decoder was broken
and is being re-crawled for correct dates. But product identity, image URLs,
title, price, brand/category were always correct even in the bad-dates
harvest, and the CV vision stages never read dates (passthrough metadata).
So image-pulling need not wait on the date re-crawl.

  - retail images: from the (correct) retail harvest, fetched via Wayback
    (web.archive.org) — a SHARED, rate-delicate host → gentle concurrency.
  - depop images: from the FROZEN bad-dates file (image URLs are correct),
    fetched from Depop's live image CDN — a robust host → high concurrency.
    Rows get dates_pending=true; join_depop_dates.py patches real sold/listing
    dates by product_id AFTER the re-crawl, without touching image_paths.
  - images keyed by product_id on disk (date-independent), so the later date
    join is a pure metadata merge — no re-download.

Failure model (see common.Pacer): a DEAD upstream CDN is skipped, never halts;
only sustained 403/429 BLOCK signals on the shared fetch host halt the run
(IP protection). An early-health gate halts a phase if the success rate is
catastrophic (network/Wayback down) rather than burning the whole list.

Idempotent: existing image files are skipped, so this is safe to STOP
(touch dataset/STOP) and resume, or rerun after the date crawl to top up.
No monthly cap — at current volumes (~1.6k/mo depop, <4k/mo retail) the
5k/month cap is not binding, so every unique product is pulled.
"""

import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (IMG_DIR, OUT_DIR, Pacer, check_disk, fetch,  # noqa: E402
                    jsonl_iter, status_write, stop_requested)

STATUS = "pull_images_status.txt"
RETAIL_OBS = os.path.join(OUT_DIR, "observations_retail.jsonl")
# prefer the fresh (correct-date) depop harvest; fall back to the frozen
# bad-dates file only if the re-crawl hasn't produced one yet. Image URLs are
# identical in both; using the fresh file keeps the image product set aligned
# with the dates join_depop_dates.py will apply.
_FRESH_DEPOP = os.path.join(OUT_DIR, "observations_depop.jsonl")
_FROZEN_DEPOP = os.path.join(OUT_DIR, "observations_depop.jsonl.baddates_20260801")
DEPOP_BADDATES = _FRESH_DEPOP if os.path.exists(_FRESH_DEPOP) else _FROZEN_DEPOP
TAXONOMY = os.path.join(OUT_DIR, "depop_taxonomy.json")
MANIFEST = os.path.join(OUT_DIR, "cv_manifest.jsonl")

RETAIL_WORKERS = int(os.environ.get("RETAIL_WORKERS", "6"))    # Wayback: gentle
DEPOP_WORKERS = int(os.environ.get("DEPOP_WORKERS", "16"))     # CDN: fast
DEPOP_IMGS_PER_ITEM = int(os.environ.get("DEPOP_IMGS", "2"))
IMG_DEADLINE = 15          # short: a dead asset fails fast, then host is skipped
MIN_FREE_GB = 15
DISK_CHECK_EVERY = 200
HEALTH_AFTER = 400         # attempts before the catastrophic-rate gate arms
HEALTH_MIN_RATE = 0.06     # < this success rate after HEALTH_AFTER → halt phase


def host_of(url):
    try:
        return urlparse(url).netloc or "?"
    except ValueError:
        return "?"


def _save(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(body)


def dl(url, path, pacer, counters, lock, wayback_ts=None):
    """Download one image to `path`. For retail (wayback_ts set) tries Wayback
    first then falls back to the live CDN — many recent-capture assets that
    Wayback connection-fails on are still live (verified 2026-08-01). For
    depop (no wayback_ts) fetches the CDN directly.

    Returns 'saved' | 'miss' | 'dead' | 'skip'. Raises Pacer.Halt only on
    sustained block signals from a shared fetch host (IP guard).
    A 'miss' means a host RESPONDED (404/small) — that's health, not outage.
    """
    if os.path.exists(path) and os.path.getsize(path) > 2000:
        with lock:
            counters["saved"] += 1
            counters["existing"] += 1
        return "saved"
    origin = host_of(url)
    if pacer.is_dead(origin):
        with lock:
            counters["skip"] += 1
        return "skip"

    # ordered fetch attempts: (target_url, fetch_host, is_shared_host)
    attempts = []
    if wayback_ts:
        attempts.append((f"http://web.archive.org/web/{wayback_ts}im_/{url}",
                         "web.archive.org", True))
    attempts.append((url, origin, False))         # direct live-CDN (always tried)

    responded = False
    for target, fetch_host, shared in attempts:
        code, body, _ = fetch(target, deadline=IMG_DEADLINE, retries=1,
                              timeout=IMG_DEADLINE)
        pacer.wait()
        if code in (403, 429):
            # block only matters on a shared host (Wayback / a CDN we hammer)
            pacer.blocked(f"{fetch_host} {code}")
            with lock:
                counters["block"] += 1
            responded = True
            continue
        if code == 200 and body and len(body) > 2000:
            _save(path, body)
            pacer.clear_blocks()
            pacer.ok_host(origin)
            with lock:
                counters["try"] += 1
                counters["saved"] += 1
            return "saved"
        if code is not None:                       # 404/410/small: host responded
            responded = True
        pacer.clear_blocks()

    with lock:
        counters["try"] += 1
    if responded:                                  # asset genuinely absent
        pacer.ok_host(origin)
        with lock:
            counters["miss"] += 1
        return "miss"
    # pure connection failure on every attempt → host looks dead
    if pacer.note_dead(origin):
        with lock:
            counters["dead"] += 1
        return "dead"
    with lock:
        counters["fail"] += 1
    return "dead"


def build_retail_products():
    first_seen, rows = {}, list(jsonl_iter(RETAIL_OBS))
    for r in rows:
        k = r["item_key"]
        if k not in first_seen or r["obs_ts"] < first_seen[k]:
            first_seen[k] = r["obs_ts"]
    products = {}
    for r in rows:
        k = r["item_key"]
        p = products.setdefault(k, {
            "product_id": k, "source": r["source"], "side": "retail",
            "title": r["title"], "description": None,
            "price": float(r["price"]) if r.get("price") else None,
            "currency": "USD", "category_hint": f'{r["wall"]}|{r["division"]}',
            "product_url": r.get("product_url"),      # for live-PDP recovery
            "dates_pending": False, "image_paths": [], "_img": None})
        if r.get("image_url") and p["_img"] is None:
            p["_img"] = (r["obs_ts"], r["image_url"])       # newest-ish capture
        elif r.get("image_url") and r["obs_ts"] > p["_img"][0]:
            p["_img"] = (r["obs_ts"], r["image_url"])
        if r.get("obs_ts") and r["obs_ts"] >= (p.get("_url_ts") or ""):
            p["product_url"] = r.get("product_url")   # newest capture's live URL
            p["_url_ts"] = r["obs_ts"]
    for k, p in products.items():
        ts14 = first_seen[k]
        p["first_seen_date"] = f"{ts14[:4]}-{ts14[4:6]}-{ts14[6:8]}"
        snap = p["_img"][0] if p["_img"] else ts14
        p["snapshot_date"] = f"{snap[:4]}-{snap[4:6]}-{snap[6:8]}"
    return products


def build_depop_products():
    cat_names = {}
    try:
        tax = json.load(open(TAXONOMY))
        sub = (tax.get("categories") or {}).get("subcategoryFilterDictionary") or {}
        for cid, node in sub.items():
            cat_names[str(cid)] = node.get("name") if isinstance(node, dict) else str(node)
    except (FileNotFoundError, ValueError):
        pass
    products = {}
    if not os.path.exists(DEPOP_BADDATES):
        return products
    for r in jsonl_iter(DEPOP_BADDATES):
        k = r["item_key"]
        products[k] = {
            "product_id": k, "source": "depop", "side": "depop",
            "title": r["title"], "description": r.get("description"),
            "price": float(r["price"]) if r.get("price") else None,
            "currency": r.get("currency") or "USD",
            "first_seen_date": None, "snapshot_date": None,
            "dates_pending": True,                 # patched by join_depop_dates.py
            "category_hint": cat_names.get(str(r.get("category_id"))),
            "image_paths": [],
            "_imgs": list(r.get("image_urls") or [])[:DEPOP_IMGS_PER_ITEM]}
    return products


def retail_task(k, p, pacer, counters, lock):
    if not p["_img"]:
        return
    ts14, url = p["_img"]
    fn = hashlib.sha1(k.encode()).hexdigest()[:16] + ".jpg"
    path = os.path.join(IMG_DIR, "retail", p["source"], fn)
    if dl(url, path, pacer, counters, lock, wayback_ts=ts14) == "saved":
        p["image_paths"] = [path]


def depop_task(k, p, pacer, counters, lock):
    pid = k.split(":", 1)[1]
    paths = []
    for j, url in enumerate(p["_imgs"], 1):
        path = os.path.join(IMG_DIR, "depop", pid, f"{j}.jpg")
        if dl(url, path, pacer, counters, lock) == "saved":
            paths.append(path)
    p["image_paths"] = paths


def run_phase(name, products, task_fn, workers, pacer):
    n = len(products)
    counters = {"saved": 0, "miss": 0, "dead": 0, "fail": 0, "skip": 0,
                "block": 0, "try": 0, "existing": 0}
    lock = threading.Lock()
    done, halted, stopped = 0, None, False
    start = time.time()
    status_write(STATUS, f"[{name}] starting: {n} products, {workers} workers")
    print(f"[{name}] {n} products, {workers} workers", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(task_fn, k, p, pacer, counters, lock): k
                for k, p in products.items()}
        for fut in as_completed(futs):
            done += 1
            try:
                fut.result()
            except Pacer.Halt as e:
                halted = str(e)
                print(f"[{name}] HALTED: {e}", flush=True)
                for f2 in futs:
                    f2.cancel()
                break
            if done % DISK_CHECK_EVERY == 0:
                try:
                    free_gb = check_disk(MIN_FREE_GB)
                except Pacer.Halt as e:
                    halted = str(e)
                    for f2 in futs:
                        f2.cancel()
                    break
                rate = done / max(1e-6, time.time() - start)
                status_write(STATUS, f"[{name}] {done}/{n} saved={counters['saved']} "
                    f"miss={counters['miss']} dead={counters['dead']} "
                    f"skip={counters['skip']} ({rate:.1f}/s, free={free_gb:.0f}GB)")
            # early-health gate: fire ONLY on a true outage — i.e. hosts aren't
            # RESPONDING at all (pure connection failures). A 404/miss means a
            # host answered, which is health; dead hosts self-limit via skip.
            with lock:
                tried = counters["try"]
                responded = (counters["saved"] - counters["existing"]
                             + counters["miss"])
            if tried >= HEALTH_AFTER and responded / max(1, tried) < HEALTH_MIN_RATE:
                halted = (f"catastrophic: only {responded}/{tried} hosts "
                          f"responded after {HEALTH_AFTER} tries — network "
                          f"down? not burning the list; rerun when healthy")
                print(f"[{name}] HALTED: {halted}", flush=True)
                for f2 in futs:
                    f2.cancel()
                break
            if stop_requested():
                stopped = True
                for f2 in futs:
                    f2.cancel()
                break
    elapsed = time.time() - start
    tag = ("HALTED: " + halted if halted else
           "STOPPED" if stopped else "DONE")
    summary = (f"[{name}] {tag} — {done}/{n} products, "
               f"saved={counters['saved']} (new={counters['saved']-counters['existing']}) "
               f"miss={counters['miss']} dead={counters['dead']} skip={counters['skip']} "
               f"block={counters['block']} in {elapsed/60:.1f}min")
    print(summary, flush=True)
    dead = pacer.dead_hosts()
    if dead:
        print(f"[{name}] dead hosts skipped: {', '.join(dead[:12])}"
              f"{' …' if len(dead) > 12 else ''}", flush=True)
    return counters, (halted or stopped), summary


def write_manifest(all_products):
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w") as fh:
        for p in all_products.values():
            row = {k: v for k, v in p.items()
                   if not k.startswith("_") and k != "side"}
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, MANIFEST)          # atomic: never a half-written manifest


def interleave_by_source(products):
    """Round-robin products across sources so the health gate sees a
    representative mix (not all of one dead retailer up front)."""
    from collections import defaultdict, deque
    buckets = defaultdict(deque)
    for k, p in products.items():
        buckets[p["source"]].append((k, p))
    out, qs = {}, list(buckets.values())
    while qs:
        for q in list(qs):
            if q:
                k, p = q.popleft()
                out[k] = p
            else:
                qs.remove(q)
    return out


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "both"   # retail | depop | both
    os.makedirs(os.path.join(IMG_DIR, "retail"), exist_ok=True)
    os.makedirs(os.path.join(IMG_DIR, "depop"), exist_ok=True)

    retail = build_retail_products() if which in ("retail", "both") else {}
    depop = build_depop_products() if which in ("depop", "both") else {}
    print(f"phase={which}: {len(retail)} retail + {len(depop)} depop products",
          flush=True)

    # merged manifest always covers BOTH sides (so a retail-only run still
    # flags depop rows dates_pending, and vice versa) — load the other side's
    # rows without image work if not selected this run.
    all_products = {}
    all_products.update(retail if retail else
                        (build_retail_products() if which == "depop" else {}))
    all_products.update(depop if depop else
                        (build_depop_products() if which == "retail" else {}))
    for p in all_products.values():
        p.setdefault("image_paths", [])

    summaries = []
    # phases are INDEPENDENT: a retail halt must never stop the depop bulk
    if retail:
        rp = Pacer(base_delay=0.15, jitter=0.1, max_strikes=5)
        _, _, r_sum = run_phase("retail", interleave_by_source(retail),
                                retail_task, RETAIL_WORKERS, rp)
        summaries.append(r_sum)
        write_manifest(all_products)
        # flag retail products that got no image → live-PDP recovery pipeline
        fails = [{"product_id": p["product_id"], "source": p["source"],
                  "product_url": p.get("product_url"), "title": p["title"]}
                 for k, p in retail.items()
                 if not p["image_paths"] and p.get("product_url")]
        with open(os.path.join(OUT_DIR, "retail_image_failures.jsonl"), "w") as fh:
            for row in fails:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"[retail] flagged {len(fails)} products with no image → "
              f"retail_image_failures.jsonl (for recover_images_live.py)",
              flush=True)
    if depop:
        dp = Pacer(base_delay=0.05, jitter=0.05, max_strikes=6)
        _, _, d_sum = run_phase("depop", depop, depop_task, DEPOP_WORKERS, dp)
        summaries.append(d_sum)
        # SKIP_MANIFEST avoids racing another pull process on cv_manifest.jsonl;
        # join_depop_dates.py reconciles image_paths from disk at the end.
        if not os.environ.get("SKIP_MANIFEST"):
            write_manifest(all_products)

    status_write(STATUS, "DONE — " + " | ".join(summaries))
    print(f"manifest: {MANIFEST} ({len(all_products)} rows)", flush=True)
    if any(p.get("dates_pending") for p in all_products.values()):
        print("NOTE: depop rows have dates_pending=true — run "
              "join_depop_dates.py after the date re-crawl finishes.", flush=True)


if __name__ == "__main__":
    main()
