#!/usr/bin/env python3
"""Historical assortment FLOW harvest from live Shopify catalogs.

Walks https://{store}/products.json?limit=250&page=N for every Shopify store
in the trendy panel. Each surviving product carries created_at = the date the
retailer introduced it, so the walk reconstructs a multi-year "what entered
the shelf each month" series retroactively — the retail-side analog of the
Depop sold-date series (dated adoption events, no exit dates needed).

Known bias, by design: SURVIVORSHIP. Delisted products are invisible, so old
cohorts are thinned toward long-sellers. This is a flow-of-introductions
series, not a shelf-stock series; keep it in its own file and side.

Rows go to out/observations_shopify_catalog.jsonl with side="retail_catalog"
(never mixed into the bestseller-wall observations). obs_ts/obs_month come
from created_at (published_at gets bumped on republish — do not use it).
Currency is assumed USD (US storefront domains); price is a bonus field.

Checkpoint: out/shopify_catalog_done.txt, one label per fully-harvested
store — rows are appended only after a store completes, so resume never
duplicates. STOP file honored between requests.
"""

import html
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (OUT_DIR, Pacer, fetch, jsonl_append, status_write,
                    stop_requested)  # noqa: E402

OUT = os.path.join(OUT_DIR, "observations_shopify_catalog.jsonl")
DONE = os.path.join(OUT_DIR, "shopify_catalog_done.txt")
STATUS = "shopify_catalog_status.txt"

LIMIT = 250
MAX_PAGES = 400          # 100k products — no real store should hit this
DESC_CAP = 2000

# label -> live storefront domain (US storefront where one exists). A store
# that 404s / isn't Shopify is logged and skipped — fix the domain and rerun.
STORES = {
    # panel-materialized trendy sources
    "edikted": "edikted.com",
    "princesspolly": "us.princesspolly.com",
    "forever21": "www.forever21.com",
    # Tier-2 Shopify (PANEL.md)
    "petalandpup": "www.petalandpup.com",
    "beginningboutique": "www.beginningboutique.com",
    "trueclassic": "www.trueclassic.com",
    "dollskill": "dollskill.com",
    "meshki": "meshki.us",
    "showmeyourmumu": "www.showmeyourmumu.com",
    "asrv": "asrv.com",
    "selfieleslie": "www.selfieleslie.com",
    # forward-crawl-only / wave-3 trendy Shopify (PANEL.md)
    "whitefox": "whitefoxboutique.com",
    "motelrocks": "us.motelrocks.com",
    "hellomolly": "www.hellomolly.com",
    "nakedwardrobe": "www.nakedwardrobe.com",
    "peppermayo": "www.peppermayo.com",
    "vergegirl": "www.vergegirl.com",
    "ohpolly": "us.ohpolly.com",
    "cuts": "cutsclothing.com",
    # panel members killed for Wayback backfill (JS shells) but on Shopify —
    # the catalog walk needs no wall page
    "alo": "www.aloyoga.com",
    "culturekings": "culturekings.com",
    # dropped at panel discovery only for lacking a bestseller collection —
    # irrelevant for the flow series
    "kith": "kith.com",
    "stussy": "www.stussy.com",
    "golfwang": "golfwang.com",
    # hard-walled (403 even to curl): hellomolly, gymshark — need Playwright
}

# stores that 403 plain requests; kept out of STORES so the run stays clean
WALLED = {
    "hellomolly": "www.hellomolly.com",
    "gymshark": "www.gymshark.com",
}

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

TAG_RE = re.compile(r"<[^>]+>")
SIZE_OPT = re.compile(r"size", re.I)


def strip_html(s):
    return html.unescape(TAG_RE.sub(" ", s or "")).strip()[:DESC_CAP]


def min_price(variants):
    vals = []
    for v in variants:
        try:
            vals.append(float(v.get("price")))
        except (TypeError, ValueError):
            pass
    return min(vals) if vals else None


def product_row(label, p, crawl_date):
    created = p.get("created_at") or ""
    variants = p.get("variants") or []
    images = [i.get("src") for i in (p.get("images") or []) if i.get("src")]
    size_idx = [i for i, o in enumerate(p.get("options") or [])
                if SIZE_OPT.search(o.get("name") or "")]
    sizes = sorted({v.get(f"option{i + 1}") for v in variants for i in size_idx
                    if v.get(f"option{i + 1}")}) if size_idx else []
    return {
        "side": "retail_catalog",
        "source": label,
        "obs_ts": created,
        "obs_month": created[:7] or None,
        "item_key": f"catalog|{label}|{p.get('handle')}",
        "product_id": p.get("id"),
        "handle": p.get("handle"),
        "product_url": f"https://{STORES[label]}/products/{p.get('handle')}",
        "title": p.get("title"),
        "description": strip_html(p.get("body_html")),
        "price": min_price(variants),
        "currency": "USD",
        "compare_at_price": None,
        "image_url": images[0] if images else None,
        "image_urls": images,
        "product_type": p.get("product_type"),
        "tags": p.get("tags") or [],
        "vendor": p.get("vendor"),
        "sizes": sizes,
        "available": any(v.get("available") for v in variants) or None,
        "published_at": p.get("published_at"),
        "updated_at": p.get("updated_at"),
        "date_precision": "exact",
        "crawl_date": crawl_date,
    }


def harvest_store(label, domain, pacer, crawl_date):
    """Full catalog walk for one store. Returns rows, or None on dead/blocked."""
    rows, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        if stop_requested():
            raise Pacer.Halt("STOP file")
        pacer.wait()
        url = f"https://{domain}/products.json?limit={LIMIT}&page={page}"
        code, body, _ = fetch(url, headers=BROWSER_HEADERS,
                              max_body=30_000_000)
        if code in (403, 429):
            # per-store block, other stores are different hosts: back off
            # once, retry, then abandon this store (never halt the run)
            print(f"  {label}: HTTP {code} on page {page}, cooling 90s",
                  flush=True)
            time.sleep(90)
            code, body, _ = fetch(url, headers=BROWSER_HEADERS,
                                  max_body=30_000_000)
            if code in (403, 429):
                print(f"  {label}: blocked twice — skipping store", flush=True)
                return None
        if code in (404, 410):
            print(f"  {label}: HTTP {code} — not Shopify / wrong domain",
                  flush=True)
            return None
        if code != 200 or not body:
            if pacer.note_dead(domain):
                print(f"  {label}: host dead — skipping store", flush=True)
                return None
            continue                      # transient: retry same page
        try:
            products = json.loads(body).get("products", [])
        except (ValueError, AttributeError):
            print(f"  {label}: unparseable page {page} "
                  f"({len(body)} bytes) — skipping store", flush=True)
            return None
        pacer.ok(domain)
        if not products:
            break                         # end of catalog
        for p in products:
            if p.get("id") in seen:       # catalog shifted mid-walk
                continue
            seen.add(p.get("id"))
            rows.append(product_row(label, p, crawl_date))
        status_write(STATUS, f"{label} page {page} rows {len(rows)}")
    return rows


def main():
    crawl_date = time.strftime("%Y-%m-%d", time.gmtime())
    done = set()
    if os.path.exists(DONE):
        with open(DONE) as fh:
            done = {ln.strip() for ln in fh if ln.strip()}

    pacer = Pacer(base_delay=1.8, jitter=0.6)
    todo = [(l, d) for l, d in STORES.items() if l not in done]
    print(f"{len(todo)} stores to harvest ({len(done)} already done)",
          flush=True)

    for label, domain in todo:
        t0 = time.time()
        try:
            rows = harvest_store(label, domain, pacer, crawl_date)
        except Pacer.Halt as e:
            print(f"HALT: {e}", flush=True)
            status_write(STATUS, f"halted: {e}")
            return 1
        if rows is None:
            continue                      # dead/blocked store: no checkpoint
        # date-sanity print — never trust a harvest without eyeballing dates
        months = sorted(m for m in {r["obs_month"] for r in rows} if m)
        span = f"{months[0]} -> {months[-1]}" if months else "EMPTY"
        jsonl_append(OUT, rows)
        with open(DONE, "a") as fh:
            fh.write(label + "\n")
        print(f"  {label}: {len(rows)} products, created_at {span} "
              f"({time.time() - t0:.0f}s)", flush=True)
    status_write(STATUS, "complete")
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
