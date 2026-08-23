#!/usr/bin/env python3
"""Per-retailer parsers for archived bestseller walls.

parse(label, html, base_url) -> list of product dicts:
  rank, product_url, title, price, price_compare, image_url, flags, extra
(extra = retailer-specific bonuses, e.g. gymshark inventory counts)

Architecture: a hardened generic DOM pass (anchors matching a product-link
pattern + a card window around each for image/title/price/flags), merged
where available with an embedded-JSON pass (Shopify analytics meta, Gymshark
prefetch hits, Nike __NEXT_DATA__, ...) joined on the product URL slug.
JSON supplies clean titles/prices; DOM supplies rank order and image URLs.

Developed against bestseller-era capture samples (now in
_archive/bestseller_panel_v1/ with their test_parsers.py harness). After
edits, run test_gender_parsers.py: every gender parser goes through this
machinery.
"""

import html as html_mod
import json
import re
from urllib.parse import urljoin, urlparse

# ---------------------------------------------------------------- helpers

PRICE_RE = re.compile(r'[$£€]\s?(\d{1,4}(?:\.\d{2})?)')
WAS_NOW_RE = re.compile(r'was\s+\$?(\d+\.?\d*)[,\s]+now\s+\$?(\d+\.?\d*)', re.I)
FLAG_RE = re.compile(
    r'best\s?seller|back in stock|sold out|low stock|almost gone|new arrival|'
    r'just in|\d{1,2}%\s?off|trending|only \d+ left', re.I)
ANCHOR_RE = re.compile(r'<a\b[^>]*?href=["\']([^"\']+)["\']', re.I)
IMGTAG_RE = re.compile(r'<(?:img|source)\b[^>]*>', re.I | re.S)
SRC_WHOLE_RE = re.compile(
    r'(?:data-src|data-original|data-image|src)\s*=\s*["\']([^"\']+)["\']', re.I)
SRCSET_RE = re.compile(r'(?:data-srcset|srcset)\s*=\s*["\']([^"\']+)["\']', re.I)
SRCSET_SPLIT = re.compile(r',(?=\s*(?:https?:|//|/))')
RAW_IMG_RE = re.compile(
    r'https?://[^"\'\s\\<>]+?\.(?:jpe?g|png|webp)(?:\?[^"\'\s\\<>]*)?', re.I)
ALT_RE = re.compile(r'alt\s*=\s*["\']([^"\']*)["\']', re.I)
IMG_OK = re.compile(r'\.jpe?g|\.png|\.webp|/is/image|cloudfront|cdn|scene7|'
                    r'demandware|shopify|nike\.com/|adidas|amazon|hmgoepprod|'
                    r'image/upload|urbndata|hollisterco|image\.hm\.com', re.I)
IMG_BAD = re.compile(r'\.svg|logo|sprite|icon|placeholder|^data:|blank\.|'
                     r'pixel|loading|swatch|_sw[?&]|qrcode', re.I)
IMG_PREFER = re.compile(r'model|_main|front|portrait|_01|_1\b|prod\b', re.I)
ITEMPROP_PRICE_RE = re.compile(
    r'itemprop=["\']price["\'][^>]*content=["\'](\d+\.?\d*)["\']', re.I)
TAG_RE = re.compile(r'<[^>]+>')
PART_TAG_RE = re.compile(r'<[^>]*$')
WS_RE = re.compile(r'\s+')


def clean(s):
    s = PART_TAG_RE.sub(" ", s or "")
    return WS_RE.sub(" ", TAG_RE.sub(" ", s)).strip()


def slugify(s):
    return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', (s or "").lower())).strip('-')


def norm_url(u):
    u = html_mod.unescape((u or "").strip())
    if u.startswith("//"):
        u = "https:" + u
    return u


def balanced_json(html, anchor, opener="["):
    """Extract a balanced JSON array/object starting at the first opener
    after `anchor`. Returns parsed value or None."""
    i = html.find(anchor)
    if i < 0:
        return None
    j = html.find(opener, i)
    if j < 0:
        return None
    closer = "]" if opener == "[" else "}"
    depth, in_str, esc = 0, False, False
    for k in range(j, min(len(html), j + 3_000_000)):
        c = html[k]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[j:k + 1])
                except ValueError:
                    return None
    return None


def pick_image(window, base_url):
    """Collect all image candidates in the window, prefer model/front shots."""
    found = []          # (preferred, order, url, alt)
    order = 0
    for tag in IMGTAG_RE.findall(window):
        cands = list(SRC_WHOLE_RE.findall(tag))
        for ss in SRCSET_RE.findall(tag):
            cands += [e.strip().split(" ")[0] for e in SRCSET_SPLIT.split(ss)]
        for raw in cands:
            cand = norm_url(raw)
            if IMG_BAD.search(cand) or not IMG_OK.search(cand):
                continue
            alt = ALT_RE.search(tag)
            found.append((0 if IMG_PREFER.search(cand) else 1, order,
                          urljoin(base_url, cand),
                          clean(alt.group(1) if alt else "")))
            order += 1
    if found:
        _, _, url, alt = sorted(found)[0]
        return url, alt
    for m in RAW_IMG_RE.finditer(window.replace("\\/", "/")):
        cand = html_mod.unescape(m.group(0).rstrip("\\\"'"))
        if not IMG_BAD.search(cand) and IMG_OK.search(cand):
            return cand, ""
    return "", ""


def window_prices(window):
    """(price, compare_at) from a card window; handles Was/Now pairs and
    SFCC itemprop microdata (Reformation)."""
    m = WAS_NOW_RE.search(window)
    if m:
        return m.group(2), m.group(1)
    found = PRICE_RE.findall(window)
    if not found:
        found = ITEMPROP_PRICE_RE.findall(window)
    if not found:
        return "", ""
    if len(found) >= 2 and found[0] != found[1]:
        lo, hi = sorted(found[:2], key=float)
        return lo, hi
    return found[0], ""


def dom_cards(html, base_url, link_re, max_n=200, win_before=2000, win_after=3500):
    out, seen = [], set()
    for m in ANCHOR_RE.finditer(html):
        href = m.group(1)
        if not link_re.search(href):
            continue
        full = urljoin(base_url, html_mod.unescape(href.split("#")[0]))
        key = urlparse(full).path.rstrip("/")
        if not key or key in seen:
            continue
        seen.add(key)
        window = html[max(0, m.start() - win_before): m.start() + win_after]
        img_url, alt = pick_image(window, base_url)
        anchor_end = html.find(">", m.end())
        atext = clean(html[anchor_end + 1: anchor_end + 400].split("</a>")[0]) \
            if anchor_end > 0 else ""
        slug = key.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ")
        title = alt or atext[:120] or slug
        if "<" in title:
            title = clean(title) or slug
        price, compare = window_prices(window)
        flags = "|".join(sorted({f.lower() for f in FLAG_RE.findall(window)})[:5])
        out.append({"product_url": full, "title": title[:160], "price": price,
                    "price_compare": compare, "image_url": img_url,
                    "flags": flags, "extra": ""})
        if len(out) >= max_n:
            break
    for i, p in enumerate(out, 1):
        p["rank"] = i
    return out


def merge_json_map(products, jmap):
    """Overlay JSON-derived title/price onto DOM products, joined by URL slug."""
    for p in products:
        handle = slugify(urlparse(p["product_url"]).path.rstrip("/").split("/")[-1])
        hit = jmap.get(handle)
        if not hit:  # prefix match (handles carry color/size suffixes sometimes)
            hit = next((v for k, v in jmap.items()
                        if k and (handle.startswith(k) or k.startswith(handle))), None)
        if hit:
            p["title"] = hit.get("title") or p["title"]
            p["price"] = hit.get("price") or p["price"]
            p["price_compare"] = hit.get("compare") or p["price_compare"]
            if hit.get("extra"):
                p["extra"] = hit["extra"]
    return products


# ---------------------------------------------------------------- families

def shopify_meta_map(html):
    """ShopifyAnalytics meta products: [{id, vendor, type, variants:
    [{price(cents), name 'Title - Variant', ...}]}] -> slug map."""
    prods = balanced_json(html, '"products":[{"id"', "[")
    if not prods:
        return {}
    jmap = {}
    for pr in prods:
        variants = pr.get("variants") or []
        if not variants:
            continue
        name = (variants[0].get("name") or "").split(" - ")[0].strip()
        cents = [v.get("price") for v in variants if isinstance(v.get("price"), (int, float))]
        if not name or not cents:
            continue
        entry = {
            "title": name,
            "price": f"{min(cents) / 100:.2f}",
            "compare": f"{max(cents) / 100:.2f}" if max(cents) != min(cents) else "",
            "extra": f'type={pr.get("type", "")}',
        }
        jmap.setdefault(slugify(name), entry)
        # some stores (Edikted) use SKU-style handles that live in `vendor`,
        # not in the product name — key those too
        vendor = pr.get("vendor") or ""
        if vendor and " " not in vendor.strip():
            jmap.setdefault(slugify(vendor), entry)
    return jmap


def _handles_name_like(prods):
    """True if most product handles read as name slugs (several word groups).
    Name-like handles that DON'T match the analytics meta mean the DOM links
    are a side module, not the wall (PP 2025+). Opaque numeric handles (F21)
    simply can't match — the DOM is still the wall there."""
    if not prods:
        return False
    n = sum(1 for p in prods if re.match(
        r'^[a-z]+(-[a-z0-9]+){2,}$',
        slugify(urlparse(p["product_url"]).path.rstrip("/").split("/")[-1])))
    return n >= len(prods) / 2


def parse_shopify(label, html, base_url):
    prods = dom_cards(html, base_url, re.compile(r'/products/', re.I))
    jmap = shopify_meta_map(html)
    if len(jmap) >= 10:
        def handle_of(p):
            return slugify(urlparse(p["product_url"]).path.rstrip("/").split("/")[-1])
        matched = [p for p in prods if any(
            k and (handle_of(p).startswith(k) or k.startswith(handle_of(p)))
            for k in jmap)]
        dom_with_img = sum(1 for p in prods if p["image_url"])
        if len(matched) >= max(5, len(prods) // 2):
            # drop nav junk (gift cards, footer links) that matches /products/
            # but isn't in the wall's analytics payload
            prods = matched
            for i, p in enumerate(prods, 1):
                p["rank"] = i
        elif len(matched) < 5 and (dom_with_img < 5 or _handles_name_like(prods)):
            # wall grid is client-rendered (PP 2025+): DOM /products/ links are
            # nav junk, but the analytics meta lists the wall in order —
            # build from it (no images, but rank/title/price are solid)
            seen_ids, out = set(), []
            for k, v in jmap.items():
                if id(v) in seen_ids:
                    continue
                seen_ids.add(id(v))
                out.append({"rank": len(out) + 1,
                            "product_url": urljoin(base_url, "/products/" + k),
                            "title": v["title"], "price": v["price"],
                            "price_compare": v["compare"], "image_url": "",
                            "flags": "", "extra": "from_meta"})
            return out
    return merge_json_map(prods, jmap)


def _titleize_handle(h):
    """Shopify product handle -> readable title. Apostrophes/'&' are lost in
    the handle (dollskill 'chained-n-dangerous' <- "Chained N' Dangerous"), but
    identity/rank is preserved, which is what the DV needs."""
    return " ".join(w[:1].upper() + w[1:] for w in
                    (h or "").replace("_", "-").split("-") if w)


def parse_dollskill(label, html, base_url):
    """Dolls Kill has two eras of the same ShopifyAnalytics meta block:
      2023-2025: standard shape (variants[].name + cents price) -> parse_shopify
                 extracts clean titles + prices directly.
      2026+:     client-hydration STUB (handle only; title="" price 0) with the
                 grid client-rendered. The ordered handle list is then the only
                 reliable signal -> recover rank + url + title-from-handle, join
                 grid images from the DOM by handle. Price is client-side that
                 era, so left blank (better than the swatch-junk parse_shopify
                 falls back to)."""
    prods = parse_shopify(label, html, base_url)
    good = sum(1 for p in prods
               if p.get("price") and "|" not in p.get("title", ""))
    if good >= 10:
        return prods
    stub = balanced_json(html, '"products":[{"id"', "[") or []
    handles, seen = [], set()
    for p in stub:
        h = p.get("handle")
        if not h or h in seen:
            continue
        seen.add(h)
        price = ""
        for v in p.get("variants") or []:
            pv = v.get("price")
            amt = pv.get("amount") if isinstance(pv, dict) else pv
            if isinstance(amt, (int, float)) and amt:
                # dict amount is dollars (storefront money); bare int is cents
                price = f"{amt:.2f}" if isinstance(pv, dict) else f"{amt / 100:.2f}"
                break
        handles.append((h, price))
    if len(handles) < 5:
        return prods
    img_by_handle = {}
    for d in dom_cards(html, base_url, re.compile(r'/products/', re.I)):
        hh = urlparse(d["product_url"]).path.rstrip("/").split("/")[-1]
        if d.get("image_url"):
            img_by_handle.setdefault(hh, d["image_url"])
    out = []
    for i, (h, price) in enumerate(handles, 1):
        out.append({"rank": i,
                    "product_url": urljoin(base_url, "/products/" + h),
                    "title": _titleize_handle(h), "price": price,
                    "price_compare": "", "image_url": img_by_handle.get(h, ""),
                    "flags": "", "extra": "from_handle_stub"})
    return out


def parse_gymshark(label, html, base_url):
    hits = balanced_json(html, '"hits":[', "[")
    out = []
    for h in hits or []:
        if not isinstance(h, dict) or "handle" not in h:
            continue
        sizes = h.get("availableSizes") or []
        prices = [s.get("price") for s in sizes if isinstance(s.get("price"), (int, float))]
        inv = sum(s.get("inventoryQuantity", 0) for s in sizes
                  if isinstance(s.get("inventoryQuantity"), int))
        media = h.get("featuredMedia") or {}
        title = h.get("title") or h.get("name") or \
            h.get("handle", "").replace("-", " ")
        out.append({"rank": len(out) + 1,
                    "product_url": urljoin(base_url, "/products/" + h["handle"]),
                    "title": str(title)[:160],
                    "price": f"{min(prices):.2f}" if prices else "",
                    "price_compare": f"{max(prices):.2f}"
                                     if prices and max(prices) != min(prices) else "",
                    "image_url": norm_url(media.get("src") or ""),
                    "flags": "", "extra": f"inventory={inv}" if inv else ""})
    if out:
        return out
    return dom_cards(html, base_url, re.compile(r'/products/', re.I))


def _nike_fill_images(prods):
    """Legacy eras ship no image markup/keys: construct the old scene7 DotCom
    URL from the style-color code that ends every Nike PDP href."""
    for p in prods:
        if not p["image_url"]:
            m = re.search(r'/([A-Z0-9]{6})-([0-9]{3})/?$',
                          urlparse(p["product_url"]).path)
            if m:
                p["image_url"] = (f"https://images.nike.com/is/image/DotCom/"
                                  f"{m.group(1)}_{m.group(2)}")
                p["extra"] = "img_constructed"
    return prods


def parse_nike(label, html, base_url):
    # era 3 (2024+) FIRST — its array also matches the era-1 anchor
    prods = balanced_json(html, '"products":[{"groupKey"', "[")
    if prods:
        out = []
        for pr in prods:
            prices = pr.get("prices") or {}
            imgs = pr.get("colorwayImages") or {}
            copy = pr.get("copy") if isinstance(pr.get("copy"), dict) else {}
            title = copy.get("title") or pr.get("displayName") or ""
            url = pr.get("pdpUrl") or ""
            if isinstance(url, dict):
                url = url.get("url") or url.get("path") or ""
            if not url and pr.get("productCode"):
                url = f'/t/{pr.get("groupKey", "")}/{pr["productCode"]}'
            cur, init = prices.get("currentPrice"), prices.get("initialPrice")
            if not (title and url):
                continue
            out.append({"rank": len(out) + 1,
                        "product_url": urljoin("https://www.nike.com/", str(url)),
                        "title": str(title)[:160],
                        "price": str(cur or ""),
                        "price_compare": str(init) if init and init != cur else "",
                        "image_url": norm_url(imgs.get("portraitURL") or
                                              imgs.get("squarishURL") or ""),
                        "flags": pr.get("badgeLabel") or "", "extra": ""})
        if len(out) >= 5:
            return _nike_fill_images(out)
    # eras 1-2 (2019-2023): Redux wall state / __NEXT_DATA__
    for anchor in ('"products":[{"', '"objects":[{"'):
        arr = balanced_json(html, anchor, "[")
        out = []
        for pr in arr or []:
            if not isinstance(pr, dict):
                continue
            node = pr.get("productInfo", pr)
            title = pr.get("title") or pr.get("subtitle") or \
                (node.get("productContent") or {}).get("fullTitle") or ""
            price_obj = pr.get("price") or (node.get("merchPrice") or {})
            price = price_obj.get("currentPrice") if isinstance(price_obj, dict) else None
            full = price_obj.get("fullPrice") if isinstance(price_obj, dict) else None
            img = (pr.get("images") or {})
            img_url = img.get("portraitURL") or img.get("squarishURL") or ""
            url = pr.get("url") or ""
            if not (isinstance(url, str) and title):
                continue
            out.append({"rank": len(out) + 1,
                        "product_url": urljoin("https://www.nike.com/",
                                               url.replace("{countryLang}", "")),
                        "title": str(title)[:160],
                        "price": str(price or ""),
                        "price_compare": str(full or "")
                                         if full and full != price else "",
                        "image_url": norm_url(str(img_url)),
                        "flags": "", "extra": ""})
        if len(out) >= 5:
            return _nike_fill_images(out)
    return _nike_fill_images(dom_cards(html, base_url, re.compile(r'/t/', re.I)))


def parse_urbn(label, html, base_url):
    """URBN brands (Free People, UO): JSON-LD ItemList carries name, url,
    image, position for the whole wall — far better than their DOM."""
    out = []
    for m in re.finditer(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        items = data.get("itemListElement") if isinstance(data, dict) else None
        if not items:
            continue
        for el in items:
            item = el.get("item", el) if isinstance(el, dict) else {}
            if not isinstance(item, dict) or not item.get("name"):
                continue
            offers = item.get("offers") or {}
            price = offers.get("price") or offers.get("lowPrice") or ""
            img = item.get("image") or ""
            if isinstance(img, list):
                img = img[0] if img else ""
            out.append({"rank": el.get("position", len(out) + 1),
                        "product_url": urljoin(base_url, item.get("url", "")),
                        "title": str(item["name"])[:160],
                        "price": str(price), "price_compare": "",
                        "image_url": norm_url(str(img)),
                        "flags": "", "extra": ""})
        if len(out) >= 5:
            out.sort(key=lambda p: p["rank"])
            return out
    dom = dom_cards(html, base_url, re.compile(r'/shop/', re.I))
    if out and not dom:
        return sorted(out, key=lambda p: p["rank"])
    # merge: DOM order wins, ld+json fills prices/images by slug
    jmap = {slugify(urlparse(p["product_url"]).path.rstrip("/").split("/")[-1]):
            {"title": p["title"], "price": p["price"], "compare": "",
             "extra": "", "img": p["image_url"]} for p in out}
    for p in dom:
        handle = slugify(urlparse(p["product_url"]).path.rstrip("/").split("/")[-1])
        hit = jmap.get(handle)
        if hit:
            p["title"] = hit["title"] or p["title"]
            p["price"] = hit["price"] or p["price"]
            if not p["image_url"]:
                p["image_url"] = hit["img"]
    return dom


def parse_reformation(label, html, base_url):
    # SFCC: price block sits well below the anchor — widen the window
    return dom_cards(html, base_url, re.compile(r'/products/', re.I),
                     win_before=3000, win_after=8000)


def parse_hollister(label, html, base_url):
    # cards are long (two model shots + swatch row): widen the window
    return dom_cards(html, base_url, re.compile(r'/p/', re.I),
                     win_before=3000, win_after=6000)


# 2019-2022 era: wall state lives in escaped JSON (window.DATA_STORE =
# JSON.parse("...")). Each product object lists, IN ORDER, link -> displayName
# -> image.src. There are ~6x more displayName keys than products (nested in
# colourVariations/recommendations), so a span-limited productId..displayName..
# src regex grabbed a NEIGHBOUR's name/image -> wrong image on ~25% of products.
# Anchor on `link` and forbid crossing the next `link`, so displayName + image
# are guaranteed to come from the SAME product object.
_ADIDAS_JSON_PROD = re.compile(
    r'\\"link\\":\\"(/us/[^"\\]+?\.html)\\"'
    r'(?:(?!\\"link\\").)*?\\"displayName\\":\\"((?:[^"\\]|\\\\.)*?)\\"'
    r'(?:(?!\\"link\\").)*?\\"image\\":\{[^}]*?\\"src\\":\\"(https://[^"\\]+?)\\"',
    re.S)


def _adidas_unescape(s):
    s = re.sub(r'\\+u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    return s.replace("\\/", "/").replace('\\"', '"')


def parse_adidas(label, html, base_url):
    prods = dom_cards(html, base_url, re.compile(r'/[A-Z0-9]{5,8}\.html', re.I))
    jmap = {}
    for link, name, src in _ADIDAS_JSON_PROD.findall(html):
        code = link.rstrip(".html").split("/")[-1].lower()
        jmap[code] = {"title": _adidas_unescape(name),
                      "img": _adidas_unescape(src)}
    # The JSON image is authoritative and correctly paired, so it OVERRIDES the
    # window-scanned dom_cards image (which can drift to a neighbour's card).
    for p in prods:
        code = urlparse(p["product_url"]).path.rstrip(".html").split("/")[-1].lower()
        hit = jmap.get(code)
        if hit:
            p["title"] = hit["title"] or p["title"]
            p["image_url"] = hit["img"] or p["image_url"]
    return prods


def parse_madewell(label, html, base_url):
    # 2019-2023: product pages at root /<name><CODE>.html;
    # 2024+: /p/<division>/<cats>/<slug>/<CODE>/
    return dom_cards(html, base_url,
                     re.compile(r'/[a-z0-9-]+[A-Z]{1,3}\d{3,5}\.html'
                                r'|/p/[a-z].+/[A-Z]{2}\d{3}/?$'))


def parse_ae(label, html, base_url):
    prods = dom_cards(html, base_url, re.compile(r'/p/', re.I))
    # AE ships no product imagery in served HTML; scene7 URL is derivable
    # from the product code that ends every PDP href (0381_3769_915)
    for p in prods:
        if not p["image_url"]:
            m = re.search(r'/(\d{3,4}_\d{3,4}_\d{3})/?$',
                          urlparse(p["product_url"]).path)
            if m:
                p["image_url"] = (f"https://s7d2.scene7.com/is/image/aeo/"
                                  f"{m.group(1)}_of")
                p["extra"] = "img_constructed"
    return prods


def parse_tnf(label, html, base_url):
    # Nuxt indexed payload: "CODE","Title","/en-us/p/..." triples
    trip = re.findall(r'"(NF0[A-Z0-9]{5,8})","([^"]{5,90})","(/en-us/p/[^"]+?)"', html)
    prods = dom_cards(html, base_url, re.compile(r'/p/', re.I))
    titles = {slugify(u.split("/")[-1]): t for _, t, u in trip}
    for p in prods:
        handle = slugify(urlparse(p["product_url"]).path.split("/")[-1])
        if handle in titles:
            p["title"] = titles[handle]
    return prods


def parse_hm(label, html, base_url):
    prods = dom_cards(html, base_url, re.compile(r'productpage\.\d+\.html', re.I))
    for p in prods:
        p["title"] = re.sub(r'(Model|Image)$', "", p["title"]).strip()
    return prods


def parse_generic(label, html, base_url):
    pats = {
        "adidas": r'/[A-Z0-9]{5,8}\.html',
        "revolve": r'/dp/',
        "amazon": r'/dp/',
        "levis": r'/p/[0-9]',
        "carhartt": r'/p/[A-Za-z0-9]',
        "ae_": r'/p/',
        "puma": r'/pd/',
        "lulu": r'/p/',
        "uo_": r'/shop/',
        "freepeople": r'/shop/',
        "madewell": r'/products?/|/shop/|/x/',
        "reformation": r'/products/',
    }
    pat = next((v for k, v in pats.items() if label.startswith(k) or k in label),
               r'/products?/|/dp/|productpage|/p/[A-Za-z0-9]|/pd/|/shop/[a-z0-9-]{10,}')
    return dom_cards(html, base_url, re.compile(pat, re.I))


REGISTRY = {
    "edikted_best": parse_shopify,
    "princesspolly_best": parse_shopify,
    "petalandpup_best": parse_shopify,
    # wave 3 (2026-08-01): trendy/streetwear Shopify expansion — all parse_shopify
    "beginningboutique_best": parse_shopify,
    "dollskill_best": parse_dollskill,
    "meshki_best": parse_shopify,
    "showmeyourmumu_best": parse_shopify,
    "selfieleslie_best": parse_shopify,
    "hellomolly_best": parse_shopify,
    "nakedwardrobe_best": parse_shopify,
    "peppermayo_best": parse_shopify,
    "vergegirl_best": parse_shopify,
    "ohpolly_best": parse_shopify,
    "trueclassic_best": parse_shopify,
    "culturekings_best": parse_shopify,
    "asrv_best": parse_shopify,
    "represent_best": parse_shopify,
    "cuts_best": parse_shopify,
    "f21_womens_best": parse_shopify,
    "f21_mens_best": parse_shopify,
    "f21_plus_best": parse_shopify,
    "gymshark_musthave_w": parse_gymshark,
    "gymshark_musthave_m": parse_gymshark,
    "nike_mens_best": parse_nike,
    "nike_womens_shoes_best": parse_nike,
    "nike_womens_clothing_best": parse_nike,
    "hm_men_best_new": parse_hm,
    "hm_women_best_old": parse_hm,
    "hollister_womens_best": parse_hollister,
    "hollister_mens_best": parse_hollister,
    "tnf_mens_best": parse_tnf,
    "tnf_womens_best": parse_tnf,
    "adidas_men_best": parse_adidas,
    "adidas_women_best": parse_adidas,
    "adidas_all_best": parse_adidas,
    "madewell_womens_best": parse_madewell,
    "madewell_mens_best": parse_madewell,
    "ae_womens_best": parse_ae,
    "ae_mens_best": parse_ae,
    "freepeople_best": parse_urbn,
    "uo_womens_best": parse_urbn,
    "uo_mens_best_alt": parse_urbn,
    "reformation_bestofref": parse_reformation,
}


def parse(label, html, base_url):
    fn = REGISTRY.get(label, parse_generic)
    prods = fn(label, html, base_url)
    for p in prods:
        p.setdefault("rank", 0)
        p.setdefault("extra", "")
    return prods
