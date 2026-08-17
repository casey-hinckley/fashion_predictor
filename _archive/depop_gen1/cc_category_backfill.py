"""Depop CATEGORY (wall) page backfill via Common Crawl.

Confirmed viable 2026-07-08: individual /products/{id} pages are a dead end
on CC (domain-wide query returned thousands of depop.com URLs per monthly
snapshot, zero matched a /products/ filter across 6 snapshots -> CC's crawler
never reaches product pages, probably because they're only linked via JS).
Category pages are a different story - they're linked from the site nav/
sitemap, so CC actually crawls them, and each one is server-rendered with a
full grid of product cards: slug, price (+ markdown), seller, brand. One
category-page capture is worth ~20-25 products at once, no need to enumerate
product URLs at all.

Caveat: CC truncates large WARC payloads (~1MB) and Depop's __NEXT_DATA__
blob is enormous (embeds a giant brand lookup table near the end), so on
truncated captures ("truncated": "length" in the CDX record) the JSON blob
itself won't parse cleanly. Card-level scraping works anyway because product
cards render as plain HTML *before* the trailing JSON blob, and the regexes
below never touch __NEXT_DATA__ - only rendered markup.

Companion to depop_backfill.py (which handles individual product pages via
Wayback). Same CDX-shaped querying idea, different backend: Common Crawl has
no single continuous index like Wayback - each monthly crawl (CC-MAIN-YYYY-WW)
has its own CDX endpoint, so "enumerate everything" means looping collections
from collinfo.json and unioning results.

index.commoncrawl.org has no API key and enforces politeness via a hard
IP/UA block (connection reset, no 429) rather than graceful rate-limiting -
confirmed by tripping it during development. Keep requests sequential, keep
DELAY as-is, don't raise per-query limits.
"""

import gzip
import json
import re
import sys
import time
from collections import defaultdict

import requests

COLLINFO = "https://index.commoncrawl.org/collinfo.json"
DATA = "https://data.commoncrawl.org/{filename}"
UA = {"User-Agent": "depop-backfill-research/0.1"}
DELAY = 2.0
FROM_YEAR = 2019


def _get(url, params=None, tries=4, backoff=2.0, timeout=60, headers=None):
    wait = backoff
    n = 0
    while n < tries:
        try:
            r = requests.get(url, params=params, headers=headers or UA, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (404,):     # valid: not in this crawl
                return r
            if r.status_code in (429, 503):
                time.sleep(wait)
                wait *= 2
                n += 1
                continue
            return r
        except requests.RequestException:
            time.sleep(wait)
            wait *= 2
            n += 1
    return None


# --- collection discovery ---

def list_collections(from_year=FROM_YEAR):
    """All CC-MAIN-* collections from from_year onward, oldest first."""
    r = _get(COLLINFO)
    if r is None or r.status_code != 200:
        return []
    cols = r.json()
    out = []
    for c in cols:
        cid = c["id"]
        year = int(cid.split("-")[2])
        if year >= from_year:
            out.append((cid, c["cdx-api"]))
    return sorted(out)


# --- CDX querying (NDJSON, one collection at a time) ---

def cdx_query(cdx_api, url, match_type="prefix", limit=1000, collapse="urlkey"):
    """Query one collection's CDX endpoint. Returns list of row dicts, [] if
    no captures, None on failure (caller should count this separately from
    a genuine zero - a failed query is not evidence of no coverage)."""
    params = {"url": url, "output": "json", "limit": limit}
    if match_type:
        params["matchType"] = match_type
    if collapse:
        params["collapse"] = collapse
    r = _get(cdx_api, params)
    time.sleep(DELAY)
    if r is None:
        return None
    if r.status_code == 404 or not r.text.strip():
        return []
    rows = []
    for line in r.text.strip().split("\n"):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def enumerate_category_captures(category_prefixes, collections=None, limit=200):
    """category_prefixes: e.g. ["depop.com/category/mens/", "depop.com/category/womens/"]
    Returns list of capture rows (status 200 only) across all given collections,
    deduped on (urlkey, timestamp)."""
    collections = collections or list_collections()
    seen = set()
    out = []
    for cid, api in collections:
        for prefix in category_prefixes:
            rows = cdx_query(api, prefix, match_type="prefix", limit=limit)
            if not rows:
                continue
            for row in rows:
                if row.get("status") != "200":
                    continue
                key = (row["urlkey"], row["timestamp"])
                if key in seen:
                    continue
                seen.add(key)
                row["collection"] = cid
                out.append(row)
    return out


# --- WARC record fetch ---

def fetch_warc_html(filename, offset, length, tries=3):
    """Range-GET one WARC record from data.commoncrawl.org, gunzip it, and
    split off the HTML payload from the WARC + HTTP headers. Returns
    (html, truncated) - truncated True means CC cut the payload short
    (~1MB cap), so trailing JSON blobs like __NEXT_DATA__ may be cut off,
    but the leading rendered product grid is intact."""
    offset = int(offset)
    length = int(length)
    url = DATA.format(filename=filename)
    headers = dict(UA, Range=f"bytes={offset}-{offset + length - 1}")
    r = _get(url, headers=headers, tries=tries)
    if r is None or r.status_code not in (200, 206):
        return None, False
    try:
        raw = gzip.decompress(r.content)
    except OSError:
        return None, False
    sep = b"\r\n\r\n"
    i1 = raw.find(sep)
    if i1 == -1:
        return None, False
    rest = raw[i1 + 4:]
    i2 = rest.find(sep)
    if i2 == -1:
        return None, False
    body = rest[i2 + 4:]
    html = body.decode("utf-8", errors="replace")
    truncated = len(raw) >= length  # CC sets length to the (possibly capped) capture size
    return html, truncated


# --- product card parsing ---

_CARD_SPLIT = 'class="styles__ProductCardContainer'
_HREF = re.compile(r'href="(/products/[^"]+)"')
_PRICE_FULL = re.compile(r'aria-label="(?:Price|Full price)"[^>]*>([^<]+)<', re.I)
_PRICE_DISCOUNT = re.compile(r'aria-label="Discounted price"[^>]*>([^<]+)<', re.I)
_SELLER = re.compile(r'alt="item listed by ([^"]+)"')
_BRAND = re.compile(r'StyledBrandNameText[^>]*>([^<]*)<')


def parse_category_page(html):
    """Split rendered HTML into product cards and pull structured fields out
    of each. Returns a list of dicts; a card missing a href is dropped."""
    cards = html.split(_CARD_SPLIT)[1:]
    out = []
    for c in cards:
        href = _HREF.search(c)
        if not href:
            continue
        full = _PRICE_FULL.search(c)
        discount = _PRICE_DISCOUNT.search(c)
        seller = _SELLER.search(c)
        brand = _BRAND.search(c)
        out.append({
            "product_url": href.group(1),
            "slug": href.group(1).strip("/").split("/")[-1],
            "price": discount.group(1) if discount else (full.group(1) if full else None),
            "list_price": full.group(1) if (full and discount) else None,
            "seller": seller.group(1) if seller else None,
            "brand": brand.group(1) if brand else None,
        })
    return out


# --- end-to-end: capture rows -> product records ---

def backfill_categories(category_prefixes, collections=None, limit=200, sleep=0.5):
    """Enumerate category-page captures, fetch each, parse product cards.
    Returns (products, meta) where products is a list of records with
    capture context (timestamp, category url, collection) attached, and
    meta reports fetch/parse yield so you can sanity-check before trusting
    the output."""
    captures = enumerate_category_captures(category_prefixes, collections, limit)
    products = []
    fetched = parsed_ok = truncated_n = failed = 0
    for row in captures:
        html, truncated = fetch_warc_html(row["filename"], row["offset"], row["length"])
        time.sleep(sleep)
        if html is None:
            failed += 1
            continue
        fetched += 1
        if truncated:
            truncated_n += 1
        cards = parse_category_page(html)
        if cards:
            parsed_ok += 1
        for card in cards:
            card["timestamp"] = row["timestamp"]
            card["category_url"] = row["url"]
            card["collection"] = row["collection"]
            products.append(card)
    meta = {
        "captures_found": len(captures),
        "fetched": fetched,
        "fetch_failed": failed,
        "pages_with_products": parsed_ok,
        "truncated_pages": truncated_n,
        "products_extracted": len(products),
        "distinct_slugs": len({p["slug"] for p in products}),
    }
    return products, meta


if __name__ == "__main__":
    cats = sys.argv[1:] or [
        "depop.com/category/mens/accessories/",
        "depop.com/category/mens/bottoms/",
    ]
    products, meta = backfill_categories(cats, limit=50)
    print(json.dumps(meta, indent=2))
    by_seller = defaultdict(int)
    for p in products:
        if p["seller"]:
            by_seller[p["seller"]] += 1
    print(f"\n{len(products)} product cards, {meta['distinct_slugs']} distinct slugs, "
          f"{len(by_seller)} distinct sellers")
    for p in products[:5]:
        print(" ", p)