#!/usr/bin/env python3
"""Pilot extraction: can we actually pull products + IMAGES out of the panel?

Per verified source (server-rendered walls only):
  1. sample up to MONTHS_PER_SOURCE months, evenly spaced across the capture
     history (captures/<label>.txt from wave2_check.py; middle capture of each
     sampled month)
  2. fetch the raw archived page (id_), extract top MAX_PRODUCTS product cards:
     product_url, title (img alt -> aria-label -> anchor text -> slug),
     price + second price (markdown), badge flags, image URL
  3. fetch each image via Wayback's nearest-capture resolver
     (web.archive.org/web/<ts>im_/<img_url>) and SAVE it to
     pilot/images/<label>/  -> proves end-to-end storability
  4. report per-source productivity: products/capture, %title, %price,
     %img_url, %img_fetched — the numbers that decide harvester viability

Checkpoint: per (label, capture_ts) in pilot/pilot_products.csv; rerun resumes.
Heartbeat: pilot_status.txt. Run: python pilot_extract.py  (~30-45 min)
"""

import csv
import html as html_mod
import json
import os
import re
import threading
import time
from urllib.parse import urlencode, urljoin, urlparse

import requests

RESULTS = os.path.join("pilot", "pilot_products.csv")
STATUS = "pilot_status.txt"
IMG_DIR = os.path.join("pilot", "images")
TS_DIR = "captures"
MONTHS_PER_SOURCE = 5
MAX_PRODUCTS = 10
PAGE_DELAY = 2.5
IMG_DELAY = 1.0
MAX_BODY = 2_500_000
HEADERS = {"User-Agent": "research-probe/1.0"}

FIELDS = ["label", "capture_ts", "rank", "product_url", "title", "price",
          "price2", "flags", "img_url", "img_status", "img_bytes",
          "img_archived_ts", "img_file"]

GENERIC_LINK = r'/products?/|/dp/|productpage|/p/[A-Za-z0-9]|/pd/|/shop/[a-z0-9-]{10,}'
# (label, product-link pattern override or None)
SOURCES = [
    ("nike_mens_best", r'/t/'),
    ("nike_womens_shoes_best", r'/t/'),
    ("nike_womens_clothing_best", r'/t/'),
    ("adidas_men_best", r'/[A-Z0-9]{5,8}\.html'),
    ("adidas_women_best", r'/[A-Z0-9]{5,8}\.html'),
    ("hm_men_best_new", r'productpage\.\d+\.html'),
    ("hm_women_best_old", r'productpage\.\d+\.html'),
    ("revolve_all_best", r'/dp/'),
    ("edikted_best", r'/products/'),
    ("gymshark_musthave_w", r'/products/'),
    ("gymshark_musthave_m", r'/products/'),
    ("reformation_bestofref", r'/products/'),
    ("everlane_womens_best", None),          # known shell — kept as control row
    ("levis_us_mens_best", r'/p/[0-9]'),
    ("levis_us_womens_best", r'/p/[0-9]'),
    ("madewell_womens_best", None),
    ("madewell_mens_best", None),
    ("carhartt_best", r'/p/[A-Za-z0-9]'),
    ("princesspolly_best", r'/products/'),
    ("cider_bestseller3", None),
    ("hollister_womens_best", r'/p/'),
    ("hollister_mens_best", r'/p/'),
    ("ae_womens_best", r'/p/'),
    ("ae_mens_best", r'/p/'),
    ("tnf_mens_best", None),
    ("tnf_womens_best", None),
    ("f21_womens_best", r'/products/'),
    ("f21_mens_best", r'/products/'),
    ("f21_plus_best", r'/products/'),
    ("amazon_fashion_zgbs", r'/dp/'),
    ("uo_womens_best", r'/shop/'),
    ("uo_mens_best_alt", r'/shop/'),
    ("freepeople_best", r'/shop/'),
    ("puma_women_best", r'/pd/'),
    ("puma_men_best", r'/pd/'),
    ("lulu_women_best", r'/p/'),
    ("lulu_men_best", r'/p/'),
]
URLS = {}   # label -> original wall URL, loaded from wave2_check_results.csv

ANCHOR_PAT = re.compile(r'<a\b[^>]*?href=["\']([^"\']+)["\']', re.I)
IMG_TAG_PAT = re.compile(r'<(?:img|source)\b[^>]*>', re.I | re.S)
# whole-URL attrs — never split these (H&M etc. embed commas in query strings)
SRC_WHOLE_PAT = re.compile(
    r'(?:data-src|data-original|data-image|src)\s*=\s*["\']([^"\']+)["\']', re.I)
# srcset attrs — comma-separated entries, split only before a URL start
SRCSET_PAT = re.compile(r'(?:data-srcset|srcset)\s*=\s*["\']([^"\']+)["\']', re.I)
SRCSET_SPLIT = re.compile(r',(?=\s*(?:https?:|//|/))')
# last-resort: any image-file URL in the window (catches JSON-embedded and
# noscript/lazy-load cases like Nike's static.nike.com URLs)
RAW_IMG_URL_PAT = re.compile(
    r'https?://[^"\'\s\\<>]+?\.(?:jpe?g|png|webp)(?:\?[^"\'\s\\<>]*)?', re.I)
ALT_PAT = re.compile(r'alt\s*=\s*["\']([^"\']*)["\']', re.I)
ARIA_PAT = re.compile(r'aria-label\s*=\s*["\']([^"\']+)["\']', re.I)
PRICE_PAT = re.compile(r'[$£€]\s?(\d{1,4}(?:\.\d{2})?)')
FLAG_PAT = re.compile(
    r'best\s?seller|back in stock|sold out|low stock|almost gone|new arrival|'
    r'just in|\d{1,2}%\s?off|sale|trending', re.I)
IMG_URL_OK = re.compile(r'\.jpe?g|\.png|\.webp|/is/image|cloudfront|cdn|scene7|'
                        r'demandware|shopify|nike\.com/|adidas|amazon', re.I)
IMG_URL_BAD = re.compile(r'\.svg|logo|sprite|icon|placeholder|^data:|blank\.|'
                         r'pixel|loading', re.I)
TAG_STRIP = re.compile(r'<[^>]+>')
WS = re.compile(r'\s+')


def now():
    return time.strftime("%H:%M:%S")


def status(msg):
    with open(STATUS, "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def fetch(url, deadline=75, retries=3, timeout=30, max_body=MAX_BODY):
    """_fetch_inner behind a hard thread cap: bounds EVERY hang mode (DNS,
    redirect chains, slow-drip servers) that per-read timeouts can't —
    a Gymshark image host hung fetches for 10-30 min on 2026-07-21."""
    box = {}

    def run():
        box["v"] = _fetch_inner(url, deadline, retries, timeout, max_body)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(deadline + 90)
    return box.get("v", (None, None))


def _fetch_inner(url, deadline, retries, timeout, max_body):
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=(10, timeout),
                             stream=True, allow_redirects=True)
            if r.status_code == 200:
                start, chunks, size = time.time(), [], 0
                ok = True
                for c in r.iter_content(65536):
                    chunks.append(c)
                    size += len(c)
                    if size > max_body:
                        break
                    if time.time() - start > deadline:
                        ok = False
                        break
                r.close()
                if ok:
                    return r.url, b"".join(chunks)
            elif r.status_code in (404, 403):
                return r.url, b""          # definitive miss, don't retry
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    return None, None


def clean(s):
    return WS.sub(" ", TAG_STRIP.sub(" ", s or "")).strip()


def _normalize(cand):
    cand = html_mod.unescape(cand.strip())
    if cand.startswith("//"):
        cand = "https:" + cand
    return cand


def pick_image(window, base_url):
    """Best product-image URL in a card window. Tries <img>/<source> attrs
    (src kept whole; srcset split per entry), then any raw image URL in the
    window (JSON/noscript lazy-load fallback)."""
    for tag in IMG_TAG_PAT.findall(window):
        cands = [m for m in SRC_WHOLE_PAT.findall(tag)]
        for ss in SRCSET_PAT.findall(tag):
            cands += [e.strip().split(" ")[0] for e in SRCSET_SPLIT.split(ss)]
        for raw in cands:
            cand = _normalize(raw)
            if IMG_URL_BAD.search(cand) or not IMG_URL_OK.search(cand):
                continue
            alt = ALT_PAT.search(tag)
            return urljoin(base_url, cand), clean(alt.group(1) if alt else "")
    # un-escape JSON-embedded URLs (https:\/\/static.nike.com\/...) first
    for m in RAW_IMG_URL_PAT.finditer(window.replace("\\/", "/")):
        cand = html_mod.unescape(m.group(0).rstrip("\\\"'"))
        if not IMG_URL_BAD.search(cand) and IMG_URL_OK.search(cand):
            return cand, ""
    return "", ""


def extract_products(html, base_url, link_re):
    out, seen = [], set()
    for m in ANCHOR_PAT.finditer(html):
        href = m.group(1)
        if not link_re.search(href):
            continue
        full = urljoin(base_url, href.split("#")[0])
        key = urlparse(full).path.rstrip("/")
        if not key or key in seen:
            continue
        seen.add(key)
        window = html[max(0, m.start() - 2000): m.start() + 3500]
        img_url, alt = pick_image(window, base_url)
        anchor_end = html.find(">", m.end())
        anchor_text = clean(html[anchor_end + 1: anchor_end + 400].split("</a>")[0]) \
            if anchor_end > 0 else ""
        aria = ARIA_PAT.search(html[m.start(): m.start() + 600])
        slug = key.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ")
        title = alt or (aria and clean(aria.group(1))) or anchor_text[:120] or slug
        prices = PRICE_PAT.findall(window[1800:])   # bias toward at/after anchor
        flags = sorted({f.lower() for f in FLAG_PAT.findall(window)})[:5]
        out.append({"product_url": full, "title": title[:160],
                    "price": prices[0] if prices else "",
                    "price2": prices[1] if len(prices) > 1 else "",
                    "flags": "|".join(flags), "img_url": img_url})
        if len(out) >= MAX_PRODUCTS:
            break
    return out


def fetch_image(label, ts, rank, img_url):
    wb = f"http://web.archive.org/web/{ts}im_/{img_url}"
    final, body = fetch(wb, deadline=40, retries=2, max_body=3_000_000)
    time.sleep(IMG_DELAY)
    if body is None:
        return {"img_status": "fetch_failed", "img_bytes": 0,
                "img_archived_ts": "", "img_file": ""}
    if not body or len(body) < 2000:
        return {"img_status": "miss_or_tiny", "img_bytes": len(body),
                "img_archived_ts": "", "img_file": ""}
    m = re.search(r"/web/(\d{14})", final or "")
    ext = ".png" if body[:8].startswith(b"\x89PNG") else \
          ".webp" if body[8:12] == b"WEBP" else ".jpg"
    os.makedirs(os.path.join(IMG_DIR, label), exist_ok=True)
    path = os.path.join(IMG_DIR, label, f"{ts}_{rank:02d}{ext}")
    with open(path, "wb") as fh:
        fh.write(body)
    return {"img_status": "saved", "img_bytes": len(body),
            "img_archived_ts": m.group(1) if m else "", "img_file": path}


def sample_months(ts_list):
    by_month = {}
    for t in ts_list:
        by_month.setdefault(t[:6], []).append(t)
    months = sorted(by_month)
    if len(months) > MONTHS_PER_SOURCE:
        idx = [round(i * (len(months) - 1) / (MONTHS_PER_SOURCE - 1))
               for i in range(MONTHS_PER_SOURCE)]
        months = [months[i] for i in sorted(set(idx))]
    return [by_month[mo][len(by_month[mo]) // 2] for mo in months]


def main():
    os.makedirs("pilot", exist_ok=True)
    os.makedirs(IMG_DIR, exist_ok=True)
    with open("wave2_check_results.csv") as fh:
        for r in csv.DictReader(fh):
            URLS[r["label"]] = r["url"]

    done = set()
    if os.path.exists(RESULTS):
        with open(RESULTS) as fh:
            done = {(r["label"], r["capture_ts"]) for r in csv.DictReader(fh)}

    jobs = []
    for label, pat in SOURCES:
        ts_path = os.path.join(TS_DIR, f"{label}.txt")
        if label not in URLS or not os.path.exists(ts_path):
            continue
        with open(ts_path) as fh:
            ts_list = [l.strip() for l in fh if l.strip()]
        if not ts_list:
            continue
        link_re = re.compile(pat or GENERIC_LINK, re.I)
        for t in sample_months(ts_list):
            if (label, t) not in done:
                jobs.append((label, t, link_re))
    print(f"{len(jobs)} capture-jobs to run ({len(done)} checkpointed)", flush=True)

    new_file = not os.path.exists(RESULTS)
    fh_out = open(RESULTS, "a", newline="")
    writer = csv.DictWriter(fh_out, fieldnames=FIELDS, extrasaction="ignore")
    if new_file:
        writer.writeheader()

    for j, (label, t, link_re) in enumerate(jobs, 1):
        status(f"{j}/{len(jobs)} {label} @ {t[:8]}")
        url = URLS[label]
        _, body = fetch(f"http://web.archive.org/web/{t}id_/{url}")
        time.sleep(PAGE_DELAY)
        if not body:
            writer.writerow({"label": label, "capture_ts": t, "rank": 0,
                             "img_status": "page_fetch_failed"})
            fh_out.flush()
            print(f"  {now()} {label} {t[:8]}  PAGE FETCH FAILED", flush=True)
            continue
        html = body.decode("utf-8", "ignore")
        prods = extract_products(html, url, link_re)
        n_img = 0
        consec_fail = 0
        for rank, p in enumerate(prods, 1):
            row = {"label": label, "capture_ts": t, "rank": rank, **p}
            if p["img_url"] and consec_fail >= 3:
                # this capture's image host is dead/hanging — stop burning time
                row.update({"img_status": "skipped_budget", "img_bytes": 0,
                            "img_archived_ts": "", "img_file": ""})
            elif p["img_url"]:
                status(f"{j}/{len(jobs)} {label} @ {t[:8]} img {rank}/{len(prods)}")
                row.update(fetch_image(label, t, rank, p["img_url"]))
                n_img += row["img_status"] == "saved"
                consec_fail = consec_fail + 1 \
                    if row["img_status"] == "fetch_failed" else 0
            else:
                row.update({"img_status": "no_img_url", "img_bytes": 0,
                            "img_archived_ts": "", "img_file": ""})
            writer.writerow(row)
        fh_out.flush()
        print(f"  {now()} {label:<26} {t[:8]}  products={len(prods):<3} "
              f"imgs_saved={n_img}", flush=True)
    fh_out.close()

    # productivity summary
    stats = {}
    with open(RESULTS) as fh:
        for r in csv.DictReader(fh):
            if int(r["rank"] or 0) == 0:
                stats.setdefault(r["label"], []).append(None)
                continue
            stats.setdefault(r["label"], []).append(r)
    print("\n=== pilot productivity (per source) ===")
    print(f'{"source":<26} {"prods":>5} {"title%":>7} {"price%":>7} '
          f'{"imgurl%":>8} {"imgok%":>7}')
    tot_p = tot_i = 0
    for label, rows in sorted(stats.items()):
        rows = [r for r in rows if r]
        if not rows:
            print(f"{label:<26} {'0':>5}  (all page fetches failed)")
            continue
        n = len(rows)
        pc = lambda f: f"{100 * sum(1 for r in rows if f(r)) / n:.0f}"
        n_ok = sum(1 for r in rows if r["img_status"] == "saved")
        tot_p += n
        tot_i += n_ok
        print(f'{label:<26} {n:>5} {pc(lambda r: r["title"]):>7} '
              f'{pc(lambda r: r["price"]):>7} {pc(lambda r: r["img_url"]):>8} '
              f'{100 * n_ok / n:>6.0f}')
    print(f"\nTOTAL products={tot_p}  images_saved={tot_i} "
          f"({100 * tot_i / max(tot_p, 1):.0f}%)")
    status("DONE")
    print("written:", RESULTS)


if __name__ == "__main__":
    main()
