#!/usr/bin/env python3
"""Parsers for mens/womens 'featured'-sorted gender wall pages (v1 revival,
2026-08-11). Reuses the hardened card machinery in parsers.py; adds retailers
that never had bestseller pages (Abercrombie, Zumiez, Zara) and era handling
for the gender walls specifically.

Every parsed row gets: rank, product_url, title, price, price_compare,
image_url, flags, extra  (same schema as parsers.py) — gender/retailer are
carried by the SOURCE label, stamped on by the harvester.
"""
import json
import re
from urllib.parse import urljoin, urlparse

from parsers import (balanced_json, clean, dom_cards, norm_url, parse_adidas,
                     parse_hm, parse_hollister, parse_nike, parse_urbn,
                     slugify)

# ------------------------------------------------------------------ sources
# label -> (retailer, gender, url).  Density/spans from gender_probe_results
# + discovery (2026-08-11). Hollister + Zumiez stitch two URL generations.
SOURCES = {
    "anf_m":      ("abercrombie", "mens",   "https://www.abercrombie.com/shop/us/mens"),
    "anf_w":      ("abercrombie", "womens", "https://www.abercrombie.com/shop/us/womens"),
    "hco_m":      ("hollister",   "mens",   "https://www.hollisterco.com/shop/us/guys"),      # ->2022-10
    "hco_w":      ("hollister",   "womens", "https://www.hollisterco.com/shop/us/girls"),     # thin
    "hco_m2":     ("hollister",   "mens",   "https://www.hollisterco.com/shop/us/mens"),      # 2015->2026
    "hco_w2":     ("hollister",   "womens", "https://www.hollisterco.com/shop/us/womens"),
    "ae_m_f":     ("ae",          "mens",   "https://www.ae.com/us/en/c/men/1hnv8q2Z1266xyj-filtered"),
    "ae_w_f":     ("ae",          "womens", "https://www.ae.com/us/en/c/women/11gj7jfZ1266xyj-filtered"),
    # Ember-era general walls (2019-06+, SSR "featured" modules only; the
    # main grid is client-rendered). Some years SSR no products -> tops+
    # bottoms category pages fill those months (Casey-provided URLs).
    "ae_m_gen":   ("ae",          "mens",   "https://www.ae.com/us/en/c/men/mens"),
    "ae_w_gen":   ("ae",          "womens", "https://www.ae.com/us/en/c/women/womens"),
    "ae_m_bot":   ("ae",          "mens",   "https://www.ae.com/us/en/c/men/bottoms/cat10027"),
    "ae_m_top":   ("ae",          "mens",   "https://www.ae.com/us/en/c/men/tops/cat10025"),
    "ae_w_bot":   ("ae",          "womens", "https://www.ae.com/us/en/c/women/bottoms/cat10051"),
    "ae_w_top":   ("ae",          "womens", "https://www.ae.com/us/en/c/women/tops/cat10049"),
    "zumiez_m":   ("zumiez",      "mens",   "https://www.zumiez.com/mens.html"),
    "zumiez_w":   ("zumiez",      "womens", "https://www.zumiez.com/womens.html"),
    "zumiez_m2":  ("zumiez",      "mens",   "https://www.zumiez.com/mens"),
    "zumiez_w2":  ("zumiez",      "womens", "https://www.zumiez.com/womens"),
    "aero_m_old": ("aeropostale", "mens",   "https://www.aeropostale.com/guys-clothing/bottoms/jeans/family.jsp"),
    "aero_w_old": ("aeropostale", "womens", "https://www.aeropostale.com/girls-clothing/bottoms/jeans/family.jsp"),
    "hm_m":       ("hm",          "mens",   "https://www2.hm.com/en_us/men/products/view-all.html"),
    "hm_w":       ("hm",          "womens", "https://www2.hm.com/en_us/ladies/shop-by-product/view-all.html"),
    "zara_m":     ("zara",        "mens",   "https://www.zara.com/us/en/man-all-products-l7465.html"),
    "zara_w_ni":  ("zara",        "womens", "https://www.zara.com/us/en/woman-new-in-l1180.html"),  # new-in, not featured
    "fp_w":       ("freepeople",  "womens", "https://www.freepeople.com/womens-clothes/"),
    "fp_w2":      ("freepeople",  "womens", "https://www.freepeople.com/clothes/"),
    "nike_m":     ("nike",        "mens",   "https://www.nike.com/w/mens-clothing-6ymx6znik1"),
    "nike_w":     ("nike",        "womens", "https://www.nike.com/w/womens-clothing-5e1x6z6ymx6"),
    "adidas_m":   ("adidas",      "mens",   "https://www.adidas.com/us/men-clothing"),
    "adidas_w":   ("adidas",      "womens", "https://www.adidas.com/us/women-clothing"),
}


# ------------------------------------------------------------- abercrombie
_ANF_KIC_CARD = re.compile(r'data-(?:intl)?kic="(KIC_[0-9A-Za-z-]+)"', re.I)
_ANF_APOLLO = re.compile(
    r'"Product:(\d+)":\{[^{}]*?"imageSet":\{[^{}]*?'
    r'"primaryFaceOutImage":"([^"]+)"', re.S)
_ANF_CARD_BLOCK = re.compile(
    r'data-aui="product-card"[^>]*?data-(?:intl)?kic="(KIC_[0-9A-Za-z-]+)"'
    r'(.{0,3000}?)(?=data-aui="product-card"|</ul|$)', re.S)
_ANF_CARD_IMG = re.compile(
    r'<img\s+alt="([^"]*)"[^>]*src="(https://img\.(?:abercrombie|hollisterco)'
    r'[^"]+)"', re.I)


def _anf_img(faceout):
    return (f"https://img.abercrombie.com/is/image/anf/{faceout}"
            f"?policy=product-medium")


def parse_anf(label, html, base_url):
    """Abercrombie & Hollister-family gender walls.
    Most eras: PDP links /shop/us/p/<slug>-<id>. Images:
      2020-22 era: scene7 img present in card (or data-kic on the <li>);
      2023+  era: Apollo cache Product:<id> -> imageSet.primaryFaceOutImage.
    2023-transition era renders cards with EMPTY hrefs -> card-block path:
    title from img alt, image from img src, KIC code as identity.
    """
    prods = dom_cards(html, base_url, re.compile(r'/p/', re.I),
                      win_before=3000, win_after=6000)
    apollo = {pid: face for pid, face in _ANF_APOLLO.findall(html)}
    for p in prods:
        m = re.search(r'-(\d{6,10})/?$', urlparse(p["product_url"]).path)
        pid = m.group(1) if m else ""
        if pid and pid in apollo and not p["image_url"]:
            p["image_url"] = _anf_img(apollo[pid])
            p["extra"] = "img_apollo"
    if len(prods) >= 10:
        return prods
    # empty-href era: walk card blocks directly
    out = []
    for kic, block in _ANF_CARD_BLOCK.findall(html):
        m = _ANF_CARD_IMG.search(block)
        alt, src = (m.group(1), m.group(2)) if m else ("", "")
        title = clean(alt) or ""
        if not (title or src):
            continue
        out.append({"rank": len(out) + 1,
                    "product_url": f"kic:{kic}",
                    "title": title[:160],
                    "price": "", "price_compare": "",
                    "image_url": norm_url(src) or _anf_img(kic + "_prod1"),
                    "flags": "", "extra": "card_block"})
    return out if len(out) >= 10 else prods


# ------------------------------------------------------------------ zumiez
# 2022-era grid: <a href=... title=... data-prodsku data-prodid data-index
# class="product-image"><img data-srcset=scene7>. Legacy (2014-2021) grid:
# same product-image anchors, no data-index -> use document order.
_ZUMIEZ_CARD = re.compile(
    r'<a\s+href="(https?://www\.zumiez\.com/[^"]+?\.html)"\s+'
    r'title="([^"]*)"([^>]*?)class="[^"]*product-image[^"]*"[^>]*>(.*?)</a>',
    re.S)
_ZUMIEZ_ATTR = re.compile(r'data-(prodsku|prodid|index)="(\d*)"')
_ZUMIEZ_IMG = re.compile(r'(?:data-srcset|data-src|srcset|src)="'
                         r'(https?://[^"\s]*(?:scene7|zumiez)[^"\s]*)')
_ZUMIEZ_PRICE_NEAR = re.compile(r'\$\s*([\d,]+\.?\d*)')


def parse_zumiez(label, html, base_url):
    out, seen = [], set()
    for m in _ZUMIEZ_CARD.finditer(html):
        url, title, attrs, inner = m.groups()
        if url in seen:
            continue
        seen.add(url)
        a = dict(_ZUMIEZ_ATTR.findall(attrs))
        img = _ZUMIEZ_IMG.search(inner)
        tail = html[m.end():m.end() + 2500]
        nxt = _ZUMIEZ_CARD.search(tail)
        pm = _ZUMIEZ_PRICE_NEAR.search(tail[:nxt.start()] if nxt else tail)
        out.append({"rank": int(a.get("index") or len(out) + 1),
                    "product_url": url,
                    "title": clean(title)[:160],
                    "price": pm.group(1).replace(",", "") if pm else "",
                    "price_compare": "",
                    "image_url": norm_url(img.group(1)) if img else "",
                    "flags": "", "extra": f"sku={a.get('prodsku', '')}"})
    if len(out) >= 5:
        out.sort(key=lambda p: p["rank"])
        for i, p in enumerate(out, 1):
            p["rank"] = i
        return out
    return dom_cards(html, base_url,
                     re.compile(r'zumiez\.com/[a-z0-9-]+\.html$', re.I))


# -------------------------------------------------------------------- zara
def parse_zara(label, html, base_url):
    """viewPayload -> productGroups[].elements[].commercialComponents[]:
    name, price (cents), sectionName, reference; DOM anchors give order and
    pdp links; payload merged by reference id embedded in the link."""
    comps = []
    pay = balanced_json(html, "viewPayload", "{")
    if pay:
        for g in (pay.get("productGroups") or []):
            for el in (g.get("elements") or []):
                comps.extend(el.get("commercialComponents") or [])
    jmap = {}
    for c in comps:
        ref = str(c.get("reference") or "")
        pid = ref.split("-")[0].lstrip("0")
        xm = c.get("xmedia") or []
        img = ""
        if xm and isinstance(xm[0], dict):
            path = xm[0].get("path") or ""
            name = xm[0].get("name") or ""
            ts = xm[0].get("timestamp") or ""
            if path and name:
                img = (f"https://static.zara.net/photos/{path}/w/563/"
                       f"{name}.jpg?ts={ts}")
        if pid:
            jmap[pid] = {"title": (c.get("name") or "").title(),
                         "price": str((c.get("price") or 0) / 100 or ""),
                         "img": img,
                         "section": c.get("sectionName") or ""}
    prods = dom_cards(html, base_url, re.compile(r'-p\d{6,10}\.html', re.I))
    for p in prods:
        m = re.search(r'-p0*(\d+)\.html', p["product_url"])
        pid = m.group(1) if m else ""
        hit = jmap.get(pid)
        if hit:
            p["title"] = hit["title"] or p["title"]
            p["price"] = hit["price"] or p["price"]
            if not p["image_url"]:
                p["image_url"] = hit["img"]
            p["extra"] = hit["section"].lower()
    return prods


# ------------------------------------------------------------- freepeople
def parse_fp(label, html, base_url):
    """URBN: ld+json ItemList when present (2023+); else PWA tile DOM
    (/shop/<slug>/?category=...). Pre-2022 images are client-rendered —
    known partial."""
    out = parse_urbn(label, html, base_url)
    if len(out) >= 5:
        return out
    return dom_cards(html, base_url, re.compile(r'^/shop/[a-z0-9-]+/?(\?|$)'),
                     win_before=1500, win_after=4000)


# ------------------------------------------------------------------- aero
def parse_aero(label, html, base_url):
    # pre-2018 ATG era: /guys|girls-clothing/.../<name>/<id>.html? cards;
    # generic /p/ or productDetail links; rely on dom_cards heuristics
    return dom_cards(html, base_url,
                     re.compile(r'/(\d{5,9})(\.html)?(\?|$)|productdetail', re.I))


# ------------------------------------------------------------------- ae
_AE_TILE = re.compile(r'data-product-id="(\d{4}_\d{3,5}_\d{3})"'
                      r'(.*?)(?=data-product-id="|$)', re.S)
_AE_LINK = re.compile(r'href="(/us/en/p/[^"]+)"')
_AE_ALT = re.compile(r'<img[^>]+alt="([^"]*)"')
_AE_S7 = re.compile(r'(https://s7d2\.scene7\.com/is/image/aeo/[^"\'\s\\)]+)')


def parse_ae_ember(label, html, base_url):
    """2019-06+ FastBoot/Ember era: SSR product tiles (XM featured modules)
    carry data-product-id + /us/en/p/ link. Tile <img> is a lazy-load
    placeholder; image is constructed from the product id on scene7
    (damImageBaseUrl), which still serves retired products."""
    out, seen = [], set()
    for pid, block in _AE_TILE.findall(html):
        if pid in seen:
            continue
        link = _AE_LINK.search(block)
        if not link:
            continue
        href = link.group(1)
        title = ""
        alt = _AE_ALT.search(block)
        if alt and alt.group(1).strip().lower() not in ("", "product image"):
            title = alt.group(1).strip()
        if not title:
            segs = [s for s in href.split("?")[0].split("/") if s]
            if len(segs) >= 2:
                title = segs[-2].replace("-", " ")
        s7 = _AE_S7.search(block)
        img = s7.group(1) if s7 and pid in s7.group(1) else \
            f"https://s7d2.scene7.com/is/image/aeo/{pid}_of"
        seen.add(pid)
        out.append({"rank": len(out) + 1,
                    "product_url": urljoin("https://www.ae.com/", href),
                    "title": title[:160], "price": "", "price_compare": "",
                    "image_url": img, "flags": "", "extra": pid})
    return out


def parse_ae_wall(label, html, base_url):
    rows = parse_ae_ember(label, html, base_url)
    if len(rows) >= 5:
        return rows
    from parsers import parse_ae
    rows = parse_ae(label, html, base_url)
    for r in rows:
        r["title"] = re.sub(r'^Link to product\s+', "", r["title"]).strip()
    return rows


# ------------------------------------------------------------------- nike
def parse_nike_wall(label, html, base_url):
    """2026 era streams the wall as MANY small '"products":[{"groupKey"...'
    chunks (RSC flight payload); v1 parse_nike reads only the first. Merge
    every chunk, dedupe by url, keep stream order; else defer to v1."""
    anchors = [m.start() for m in
               re.finditer(r'"products":\[\{"groupKey"', html)]
    if len(anchors) >= 2:
        out, seen = [], set()
        for i in anchors:
            arr = balanced_json(html[i:], '"products":[{"groupKey"', "[") or []
            for pr in arr:
                if not isinstance(pr, dict):
                    continue
                url = pr.get("pdpUrl") or ""
                if isinstance(url, dict):
                    url = url.get("url") or url.get("path") or ""
                copy = pr.get("copy") if isinstance(pr.get("copy"), dict) else {}
                title = copy.get("title") or pr.get("displayName") or ""
                if not (url and title) or url in seen:
                    continue
                seen.add(url)
                prices = pr.get("prices") or {}
                imgs = pr.get("colorwayImages") or {}
                cur, init = prices.get("currentPrice"), prices.get("initialPrice")
                out.append({"rank": len(out) + 1,
                            "product_url": urljoin("https://www.nike.com/", str(url)),
                            "title": str(title)[:160],
                            "price": str(cur or ""),
                            "price_compare": str(init) if init and init != cur else "",
                            "image_url": norm_url(imgs.get("portraitURL") or
                                                  imgs.get("squarishURL") or ""),
                            "flags": pr.get("badgeLabel") or "", "extra": ""})
        if len(out) >= 10:
            return out
    return parse_nike(label, html, base_url)


PARSERS = {
    "abercrombie": parse_anf,
    "hollister":   parse_anf,      # same platform (A&F co); falls back cleanly
    "ae":          parse_ae_wall,
    "zumiez":      parse_zumiez,
    "aeropostale": parse_aero,
    "hm":          parse_hm,
    "zara":        parse_zara,
    "freepeople":  parse_fp,
    "nike":        parse_nike_wall,
    "adidas":      parse_adidas,
}


def parse(label, html, base_url=None):
    retailer, gender, url = SOURCES[label]
    rows = PARSERS[retailer](label, html, base_url or url)
    for r in rows:
        r["retailer"] = retailer
        r["gender"] = gender
        r["source"] = label
    return rows
