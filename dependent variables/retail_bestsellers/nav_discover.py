#!/usr/bin/env python3
"""Find each retailer's real bestseller URL from its own surfaces (no guessing).

Per domain, four discovery methods, cheapest first:
  nav        — fetch the live homepage, harvest <a> links whose href OR link
               text looks bestseller-ish
  shopify    — /collections.json lists every collection handle; a 'best'
               handle there is definitive (and its absence on a working
               Shopify store is a definitive no)
  sitemap    — robots.txt Sitemap: lines + /sitemap.xml; follow up to 3
               collection/category sub-sitemaps, grep entries for 'best'
  archived_nav — if the live homepage bot-blocks (403 etc.), pull the most
               recent ARCHIVED homepage from Wayback (availability API) and
               harvest its nav links instead — the crawler got past the wall

Every candidate found is then live-tested (status, product-card count, title).
A 403 on a candidate still means "URL exists" (blocked != missing); only a
404/redirect-to-home means the path is dead.

Checkpointing: rows append to nav_discover_results.csv per domain; rerun
skips checkpointed domains. Heartbeat: nav_discover_status.txt (stale
timestamp = stuck; DONE = finished).

Run: python nav_discover.py     (~5-10 min, 5 domains in parallel)
"""

import concurrent.futures
import csv
import gzip
import json
import os
import re
import threading
import time
from urllib.parse import urljoin, urlparse

import requests

RESULTS = "nav_discover_results.csv"
STATUS = "nav_discover_status.txt"
FIELDS = ["domain", "method", "candidate_url", "live_status", "cards",
          "title", "note"]
TIMEOUT = 25
WORKERS = 5
DELAY = 1.5
AVAIL = "https://archive.org/wayback/available"

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
BEST_URL_PAT = re.compile(r'best[-_ ]?sell|bestseller|top[-_ ]?seller', re.I)
LINK_PAT = re.compile(
    r'<a\b[^>]*?href=["\']([^"\']+)["\'][^>]*>(.{0,160}?)</a>', re.I | re.S)
CARD_HINTS = re.compile(
    r'product-card|product-grid|product-tile|product-item|productCard|plp-card|'
    r'grid-product|ProductItem|product_card', re.I)
TITLE_PAT = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
SKIP_EXT = (".css", ".js", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".ico",
            ".woff", ".pdf", ".xml")

# (domain, homepage) — the unresolved/zero-archive retailers plus the live-
# confirmed ones whose exact URL set is worth completing.
DOMAINS = [
    ("uniqlo.com", "https://www.uniqlo.com/us/en/"),
    ("shein.com", "https://us.shein.com/"),
    ("asos.com", "https://www.asos.com/us/"),
    ("mango.com", "https://shop.mango.com/us/en"),
    ("forever21.com", "https://www.forever21.com/"),
    ("gymshark.com", "https://www.gymshark.com/"),
    ("vuoriclothing.com", "https://vuoriclothing.com/"),
    ("pacsun.com", "https://www.pacsun.com/"),
    ("zumiez.com", "https://www.zumiez.com/"),
    ("tillys.com", "https://www.tillys.com/"),
    ("hollisterco.com", "https://www.hollisterco.com/shop/us"),
    ("abercrombie.com", "https://www.abercrombie.com/shop/us"),
    ("ae.com", "https://www.ae.com/us/en"),
    ("jcrew.com", "https://www.jcrew.com/"),
    ("oldnavy.gap.com", "https://oldnavy.gap.com/"),
    ("target.com", "https://www.target.com/"),
    ("madewell.com", "https://www.madewell.com/"),
    ("levi.com", "https://www.levi.com/US/en_US/"),
    ("thenorthface.com", "https://www.thenorthface.com/en-us"),
    ("patagonia.com", "https://www.patagonia.com/home/"),
    ("rei.com", "https://www.rei.com/"),
    ("aritzia.com", "https://www.aritzia.com/us/en/home"),
    ("thereformation.com", "https://www.thereformation.com/"),
    ("everlane.com", "https://www.everlane.com/"),
    ("torrid.com", "https://www.torrid.com/"),
    ("anthropologie.com", "https://www.anthropologie.com/"),
    ("urbanoutfitters.com", "https://www.urbanoutfitters.com/"),
    ("whitefoxboutique.com", "https://www.whitefoxboutique.com/"),
    ("motelrocks.com", "https://www.motelrocks.com/"),
    ("us.brandymelville.com", "https://us.brandymelville.com/"),
    ("shopcider.com", "https://www.shopcider.com/"),
    ("newbalance.com", "https://www.newbalance.com/"),
    ("nordstrom.com", "https://www.nordstrom.com/"),
]

_print_lock = threading.Lock()
_csv_lock = threading.Lock()
_status_state = {}


def now():
    return time.strftime("%H:%M:%S")


def say(msg):
    with _print_lock:
        print(f"  {now()} {msg}", flush=True)


def status_update(domain, msg):
    """Heartbeat file shows per-worker state; stale mtime = stuck."""
    with _csv_lock:
        _status_state[domain] = msg
        done = sum(1 for v in _status_state.values() if v == "done")
        with open(STATUS, "w") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                     f"{done}/{len(DOMAINS)} domains done\n")
            for d, m in sorted(_status_state.items()):
                if m != "done":
                    fh.write(f"  {d}: {m}\n")


def append_rows(rows):
    with _csv_lock:
        new = not os.path.exists(RESULTS)
        with open(RESULTS, "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerows(rows)


def get(url, as_bytes=False):
    try:
        r = requests.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT)
        body = r.content if as_bytes else r.text
        return r.status_code, body, r.url
    except requests.RequestException as e:
        return type(e).__name__, None, ""


def harvest_links(html, base_url):
    """Bestseller-ish hrefs from anchor href OR anchor text."""
    found = []
    for href, text in LINK_PAT.findall(html or ""):
        text_plain = re.sub(r"<[^>]+>", " ", text)
        if not (BEST_URL_PAT.search(href) or BEST_URL_PAT.search(text_plain)):
            continue
        if href.startswith(("javascript:", "mailto:", "#")):
            continue
        u = urljoin(base_url, href.split("#")[0])
        if u.lower().endswith(SKIP_EXT):
            continue
        found.append(u)
    # de-dupe preserving order
    seen, out = set(), []
    for u in found:
        k = u.rstrip("/")
        if k not in seen:
            seen.add(k)
            out.append(u)
    return out


def strip_wayback(u):
    """Turn an archived link (web.archive.org/web/<ts>/<orig>) into <orig>."""
    m = re.match(r"https?://web\.archive\.org/web/[^/]+/(https?://.+)", u)
    return m.group(1) if m else u


def shopify_collections(domain, homepage):
    """Definitive on Shopify: list collections, filter for bestseller-ish."""
    host = urlparse(homepage).netloc
    code, body, _ = get(f"https://{host}/collections.json?limit=250")
    time.sleep(DELAY)
    if code != 200 or not body:
        return None, f"collections.json -> {code}"
    try:
        cols = json.loads(body).get("collections", [])
    except (ValueError, AttributeError):
        return None, "collections.json -> not json"
    hits = [f"https://{host}/collections/{c['handle']}"
            for c in cols
            if BEST_URL_PAT.search(c.get("handle", "") + " " + c.get("title", ""))]
    return hits, f"shopify store, {len(cols)} collections listed"


def sitemap_candidates(domain, homepage):
    """robots.txt sitemaps + /sitemap.xml; follow plausible sub-sitemaps."""
    host = urlparse(homepage).netloc
    roots = []
    code, body, _ = get(f"https://{host}/robots.txt")
    time.sleep(DELAY)
    if code == 200 and body:
        roots += re.findall(r"(?im)^sitemap:\s*(\S+)", body)
    roots.append(f"https://{host}/sitemap.xml")
    hits, fetched = [], 0
    queue = list(dict.fromkeys(roots))
    while queue and fetched < 5:
        sm = queue.pop(0)
        fetched += 1
        code, raw, _ = get(sm, as_bytes=True)
        time.sleep(DELAY)
        if code != 200 or not raw:
            continue
        if sm.endswith(".gz") or raw[:2] == b"\x1f\x8b":
            try:
                raw = gzip.decompress(raw)
            except OSError:
                continue
        text = raw.decode("utf-8", "ignore")
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text)
        subs = [u for u in locs if u.lower().endswith((".xml", ".xml.gz"))]
        hits += [u for u in locs if u not in subs and BEST_URL_PAT.search(u)]
        # prefer category/collection sub-sitemaps
        queue += [u for u in subs
                  if re.search(r"collection|categor|page|c[-_]?sitemap", u, re.I)][:3]
    return list(dict.fromkeys(hits))[:10]


def archived_homepage_links(domain, homepage):
    """Bot wall fallback: harvest nav links from the newest archived homepage."""
    try:
        r = requests.get(AVAIL, params={"url": homepage},
                         headers={"User-Agent": "research-probe/1.0"}, timeout=30)
        snap = (r.json().get("archived_snapshots") or {}).get("closest") or {}
    except (requests.RequestException, ValueError):
        return [], "availability api failed"
    if not snap.get("url"):
        return [], "no archived homepage"
    ts = snap.get("timestamp", "")
    raw_url = re.sub(r"/web/(\d+)/", r"/web/\1id_/", snap["url"])
    code, body, _ = get(raw_url)
    time.sleep(DELAY)
    if code != 200 or not body:
        return [], f"archived homepage fetch -> {code}"
    links = [strip_wayback(u) for u in harvest_links(body, homepage)]
    return links, f"archived homepage {ts[:8]}"


def live_test(url):
    code, body, final = get(url)
    time.sleep(DELAY)
    row = {"live_status": str(code), "cards": 0, "title": ""}
    if code == 200 and body:
        m = TITLE_PAT.search(body)
        if m:
            row["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:90]
        row["cards"] = len(CARD_HINTS.findall(body))
    fp = urlparse(final).path if final else ""
    if final and fp in ("", "/") and urlparse(url).path not in ("", "/"):
        row["live_status"] += " (redirect->home)"
    return row


def process_domain(domain, homepage):
    rows = []
    seen = set()

    def add(method, urls, note=""):
        for u in urls:
            k = u.rstrip("/").lower()
            if k in seen:
                continue
            seen.add(k)
            status_update(domain, f"testing {u[:60]}")
            rows.append({"domain": domain, "method": method,
                         "candidate_url": u, "note": note, **live_test(u)})

    status_update(domain, "homepage")
    code, body, final = get(homepage)
    time.sleep(DELAY)
    home_ok = code == 200 and body
    if home_ok:
        add("nav", harvest_links(body, final or homepage))

    status_update(domain, "collections.json")
    shop_hits, shop_note = shopify_collections(domain, homepage)
    if shop_hits is not None:
        if shop_hits:
            add("shopify", shop_hits, shop_note)
        else:
            rows.append({"domain": domain, "method": "shopify",
                         "candidate_url": "", "live_status": "", "cards": "",
                         "title": "", "note": f"NO bestseller collection ({shop_note})"})

    status_update(domain, "sitemaps")
    add("sitemap", sitemap_candidates(domain, homepage))

    if not home_ok:
        status_update(domain, "archived homepage")
        links, note = archived_homepage_links(domain, homepage)
        add("archived_nav", links, note)
        if not links:
            rows.append({"domain": domain, "method": "archived_nav",
                         "candidate_url": "", "live_status": "", "cards": "",
                         "title": "", "note": f"homepage {code}; {note}"})

    if not rows:
        rows.append({"domain": domain, "method": "none", "candidate_url": "",
                     "live_status": str(code), "cards": "", "title": "",
                     "note": "no bestseller-ish links found anywhere"})
    append_rows(rows)
    status_update(domain, "done")
    say(f"{domain:<24} {sum(1 for r in rows if r['candidate_url']):>2} candidates")
    return rows


def main():
    done = set()
    if os.path.exists(RESULTS):
        with open(RESULTS) as fh:
            done = {r["domain"] for r in csv.DictReader(fh)}
    todo = [(d, h) for d, h in DOMAINS if d not in done]
    for d, _ in DOMAINS:
        if d in done:
            _status_state[d] = "done"
    print(f"{len(DOMAINS)} domains ({len(done)} checkpointed, {len(todo)} to run)",
          flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        list(ex.map(lambda t: process_domain(*t), todo))

    # summary of live-confirmed bestseller pages
    with open(RESULTS) as fh:
        rows = list(csv.DictReader(fh))
    print("\n=== live-confirmed bestseller pages (200 + product cards) ===")
    for r in rows:
        try:
            cards = int(r["cards"])
        except (ValueError, TypeError):
            cards = 0
        if r["live_status"].startswith("200") and cards > 20:
            print(f'  {r["domain"]:<24} cards={cards:<5} [{r["method"]}] '
                  f'{r["candidate_url"]}')
    print("\n=== blocked candidates (403 = exists but bot-walled) ===")
    for r in rows:
        if r["live_status"].startswith("403") and r["candidate_url"]:
            print(f'  {r["domain"]:<24} [{r["method"]}] {r["candidate_url"]}')
    print("\nwritten: " + RESULTS)
    with open(STATUS, "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  DONE\n")


if __name__ == "__main__":
    main()
