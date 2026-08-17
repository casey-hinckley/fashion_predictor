#!/usr/bin/env python3
"""Historical SHELF (stock) series from Wayback-archived Shopify sitemaps.

Wayback has swept {store}/sitemap_products_*.xml on a roughly monthly rhythm
since ~2022-06 — even for stores whose shop pages were never archived. Each
capture enumerates EVERY product live on the site that day (handle + title +
image URL + lastmod), dead products included, so the series has no
survivorship bias: the capture was taken while the products were alive.

Two outputs (join on `digest` — identical file contents are fetched once):
  out/shelf_captures.jsonl  one row per CDX capture:
      {source, ts, original, digest}
  out/shelf_products.jsonl  one row per unique file content:
      {digest, source, n_products, products:[{handle,title,image,lastmod}]}
Analysis reconstructs the shelf at any capture date by unioning the products
of all sitemap chunk files captured near that date.

Checkpoints: out/shelf_cdx_done.txt (store-level: CDX listed + capture rows
written) and out/shelf_digest_done.txt (content-level: file fetched+parsed).
Wayback is the single shared connect host: Pacer block-escalation protects
the IP; STOP file honored between fetches.
"""

import html
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (OUT_DIR, Pacer, fetch, jsonl_append, jsonl_iter,
                    status_write, stop_requested)  # noqa: E402
from shopify_catalog_harvest import STORES, WALLED  # noqa: E402

# Wayback is the connect host here, so stores that 403 *us* live are still
# harvestable from the archive
STORES = {**STORES, **WALLED}

CAPS = os.path.join(OUT_DIR, "shelf_captures.jsonl")
PRODS = os.path.join(OUT_DIR, "shelf_products.jsonl")
CDX_DONE = os.path.join(OUT_DIR, "shelf_cdx_done.txt")
DIG_DONE = os.path.join(OUT_DIR, "shelf_digest_done.txt")
STATUS = "shelf_status.txt"

CDX = ("http://web.archive.org/cdx/search/cdx?url={domain}/sitemap_products_"
       "&matchType=prefix&filter=statuscode:200&fl=timestamp,original,digest"
       "&limit=4000")

URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.S)
LOC = re.compile(r"<loc>\s*([^<]+?)\s*</loc>")
LASTMOD = re.compile(r"<lastmod>\s*([^<]+?)\s*</lastmod>")
IMG_LOC = re.compile(r"<image:loc>\s*([^<]+?)\s*</image:loc>")
IMG_TITLE = re.compile(r"<image:title>(.*?)</image:title>", re.S)
HANDLE = re.compile(r"/products/([^/?#<\s]+)")


def read_done(path):
    if not os.path.exists(path):
        return set()
    with open(path) as fh:
        return {ln.strip() for ln in fh if ln.strip()}


def mark_done(path, key):
    with open(path, "a") as fh:
        fh.write(key + "\n")


def parse_sitemap(body):
    products = []
    for block in URL_BLOCK.findall(body):
        loc = LOC.search(block)
        if not loc:
            continue
        h = HANDLE.search(loc.group(1))
        if not h:
            continue                       # homepage / non-product url
        lm = LASTMOD.search(block)
        im = IMG_LOC.search(block)
        ti = IMG_TITLE.search(block)
        products.append({
            "handle": html.unescape(h.group(1)),
            "title": html.unescape(ti.group(1)).strip() if ti else None,
            "image": html.unescape(im.group(1)) if im else None,
            "lastmod": lm.group(1) if lm else None,
        })
    return products


def list_captures(source, domain, pacer):
    pacer.wait()
    code, body, _ = fetch(CDX.format(domain=domain), max_body=10_000_000)
    if code in (403, 429):
        pacer.blocked(f"cdx {source}")
        return None                        # retry next run
    if code != 200 or not body:
        print(f"  {source}: CDX failed (http={code})", flush=True)
        return None
    pacer.clear_blocks()
    rows = []
    for ln in body.decode("utf-8", "replace").splitlines():
        parts = ln.split(" ")
        if len(parts) == 3:
            rows.append({"source": source, "ts": parts[0],
                         "original": parts[1], "digest": parts[2]})
    return rows


def main():
    pacer = Pacer(base_delay=1.6, jitter=0.5)
    cdx_done = read_done(CDX_DONE)
    dig_done = read_done(DIG_DONE)

    # phase 1: CDX capture lists (one query per store, checkpointed)
    for source, domain in STORES.items():
        if source in cdx_done or stop_requested():
            continue
        rows = list_captures(source, domain, pacer)
        if rows is None:
            continue
        jsonl_append(CAPS, rows)
        mark_done(CDX_DONE, source)
        months = {r["ts"][:6] for r in rows}
        print(f"  {source}: {len(rows)} sitemap captures, "
              f"{len(months)} distinct months", flush=True)

    # phase 2: fetch each unique digest once (earliest capture of it)
    todo = {}
    for r in jsonl_iter(CAPS):
        key = r["digest"]
        if key not in dig_done and (key not in todo
                                    or r["ts"] < todo[key]["ts"]):
            todo[key] = r
    todo = sorted(todo.values(), key=lambda r: r["ts"])

    # priority order: the first capture of each (store, month) alone yields
    # the full ~monthly analysis series — fetch those before the redundant
    # intra-month captures
    seen_months, first_of_month = set(), set()
    for r in todo:
        key = (r["source"], r["ts"][:6])
        if key not in seen_months:
            seen_months.add(key)
            first_of_month.add(r["digest"])
    todo.sort(key=lambda r: (r["digest"] not in first_of_month, r["ts"]))
    if os.environ.get("SHELF_PRIORITY_ONLY"):
        todo = [r for r in todo if r["digest"] in first_of_month]
        print(f"priority-only mode: {len(todo)} store-month files", flush=True)
    print(f"{len(todo)} unique sitemap files to fetch "
          f"({len(first_of_month)} priority store-months first)", flush=True)

    # 4 workers: same gentle-parallel posture as the retail image puller
    # (shared Wayback host, block-breaker shared via the thread-safe Pacer)
    lock = threading.Lock()
    stop = threading.Event()
    state = {"fetched": 0, "empty": 0, "failed": 0, "halt": None}

    def work(r):
        if stop.is_set() or stop_requested():
            stop.set()
            return
        pacer.wait()
        url = f"http://web.archive.org/web/{r['ts']}id_/{r['original']}"
        code, body, _ = fetch(url, max_body=40_000_000)
        if code in (403, 429):
            try:
                pacer.blocked(f"fetch {r['source']} {r['ts']}")
            except Pacer.Halt as e:
                state["halt"] = str(e)
                stop.set()
            return                        # this digest retries next run
        if code != 200 or not body:
            with lock:
                state["failed"] += 1
                nf = state["failed"]
            if nf % 100 == 0:
                print(f"  {nf} fetch failures so far (http={code} latest)",
                      flush=True)
            return                        # transient; retries next run
        pacer.clear_blocks()
        products = parse_sitemap(body.decode("utf-8", "replace"))
        with lock:
            if not products:
                state["empty"] += 1       # e.g. redirect page; count it
            jsonl_append(PRODS, [{"digest": r["digest"],
                                  "source": r["source"],
                                  "ts_first": r["ts"],
                                  "n_products": len(products),
                                  "products": products}])
            mark_done(DIG_DONE, r["digest"])
            state["fetched"] += 1
            n, e = state["fetched"], state["empty"]
        if n % 25 == 0:
            status_write(STATUS, f"{n}/{len(todo)} files ({e} empty)")
            print(f"  {n}/{len(todo)} files fetched "
                  f"({e} empty/non-product)", flush=True)

    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(work, todo))

    if state["halt"]:
        print(f"HALT: {state['halt']}", flush=True)
        status_write(STATUS, f"halted: {state['halt']}")
        return 1
    if stop.is_set():
        print("STOP requested", flush=True)
        return 1
    status_write(STATUS, f"complete: {state['fetched']} fetched, "
                         f"{state['empty']} empty")
    print(f"done: {state['fetched']} files fetched, {state['empty']} empty",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
