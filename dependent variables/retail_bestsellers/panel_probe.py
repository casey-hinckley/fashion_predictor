#!/usr/bin/env python3
"""Panel-expansion probe: test candidate bestseller pages across style subgenres.

Goal: pick the retailer panel (gender x subgenre coverage) BEFORE building the
harvester. Per candidate URL:
  1. live check (browser UA)  -> does the URL exist / redirect away / block bots?
     429s are retried sequentially (parallel fetch trips Shopify rate limits)
  2. Wayback CDX capture count -> is backfill even possible? (n, span, per-month)
  3. if every URL on a domain has zero captures, run a domain discovery query
     for bestseller-ish archived URLs and CDX-count the best two finds.

Controls: the already-confirmed backbone URLs (nike/adidas/hm/...) run through
the same pipeline so new candidates are comparable on one table. CDX calls get
retries — single-shot queries can return empty under throttling (nike
mens-best "0 caps" on 07-02 vs 1,516 on rerun).

Checkpointing: every completed CDX row is appended to panel_probe_results.csv
immediately; a rerun skips labels already present, so a killed run loses at
most one query. Final pass rewrites the file sorted by capture count.

Run:    python panel_probe.py     (~6-10 min fresh, less on resume)
"""

import concurrent.futures
import csv
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import urlencode, urlparse

import requests

CDX = "http://web.archive.org/cdx/search/cdx"
CDX_HEADERS = {"User-Agent": "research-probe/1.0"}
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 20
DELAY = 3.0
LIVE_WORKERS = 12
RESULTS = "panel_probe_results.csv"
STATUS = "panel_probe_status.txt"
FIELDS = ["label", "subgenre", "gender", "status", "n", "per_month", "span",
          "live_status", "live_cards", "best_mentions", "title", "url",
          "final_url"]

CARD_HINTS = re.compile(
    r'product-card|product-grid|product-tile|product-item|productCard|plp-card|'
    r'grid-product|ProductItem|product_card', re.I)
BEST_PAT = re.compile(r'best[\s\-_]?sellers?', re.I)
TITLE_PAT = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)

# (label, subgenre, gender, status, url)
# status: 'confirmed' = verified live + archived in the 07-02 run (control row)
#         'candidate' = new guess, needs both live + archive verification
TARGETS = [
    # ---- athletic (confirmed backbone) ----
    ("nike_mens_best", "athletic", "M", "confirmed", "https://www.nike.com/w/mens-best-76m50znik1"),
    ("nike_womens_shoes_best", "athletic", "W", "confirmed", "https://www.nike.com/w/womens-best-shoes-5e1x6z76m50zy7ok"),
    ("nike_womens_clothing_best", "athletic", "W", "confirmed", "https://www.nike.com/w/womens-best-clothing-5e1x6z6ymx6z76m50"),
    ("adidas_all_best", "athletic", "all", "confirmed", "https://www.adidas.com/us/best_sellers"),
    ("adidas_men_best", "athletic", "M", "confirmed", "https://www.adidas.com/us/men-best_sellers"),
    ("adidas_women_best", "athletic", "W", "confirmed", "https://www.adidas.com/us/women-best_sellers"),
    ("puma_women_best", "athletic", "W", "confirmed", "https://us.puma.com/en/us/women/best-sellers"),
    ("puma_men_best", "athletic", "M", "confirmed", "https://us.puma.com/en/us/men/best-sellers"),
    ("newbalance_best", "athletic", "all", "candidate", "https://www.newbalance.com/best-sellers/"),
    # ---- athleisure ----
    ("lulu_women_best", "athleisure", "W", "confirmed", "https://shop.lululemon.com/c/women-bestsellers/n16o10znskl"),
    ("lulu_men_best", "athleisure", "M", "confirmed", "https://shop.lululemon.com/c/men-bestsellers/n1nrqwznskl"),
    ("alo_best", "athleisure", "W", "candidate", "https://www.aloyoga.com/collections/bestsellers"),
    ("gymshark_best", "athleisure", "all", "candidate", "https://www.gymshark.com/collections/bestsellers"),
    ("gymshark_best_alt", "athleisure", "all", "candidate", "https://www.gymshark.com/collections/best-sellers"),
    ("vuori_men_best", "athleisure", "M", "candidate", "https://vuoriclothing.com/collections/mens-bestsellers"),
    ("vuori_women_best", "athleisure", "W", "candidate", "https://vuoriclothing.com/collections/womens-bestsellers"),
    # ---- fast fashion ----
    ("hm_women_best_new", "fastfashion", "W", "confirmed", "https://www2.hm.com/en_us/women/seasonal-trending/best-sellers.html"),
    ("hm_men_best_new", "fastfashion", "M", "confirmed", "https://www2.hm.com/en_us/men/seasonal-trending/best-sellers.html"),
    ("hm_women_best_old", "fastfashion", "W", "confirmed", "https://www2.hm.com/en_us/women/deals/bestsellers.html"),
    ("hm_men_best_old", "fastfashion", "M", "confirmed", "https://www2.hm.com/en_us/men/deals/bestsellers.html"),
    ("uniqlo_best_a", "fastfashion", "all", "candidate", "https://www.uniqlo.com/us/en/special-feature/best-sellers"),
    ("uniqlo_best_b", "fastfashion", "all", "candidate", "https://www.uniqlo.com/us/en/spl/best-sellers"),
    ("shein_best", "fastfashion", "W", "candidate", "https://us.shein.com/best-sellers.html"),
    ("forever21_best", "fastfashion", "W", "candidate", "https://www.forever21.com/collections/best-sellers"),
    ("mango_women_best", "fastfashion", "W", "candidate", "https://shop.mango.com/us/en/c/women/best-sellers"),
    ("cider_best", "fastfashion", "W", "candidate", "https://www.shopcider.com/collection/bestsellers"),
    ("asos_best", "fastfashion", "all", "candidate", "https://www.asos.com/us/best-sellers"),
    # ---- trendy / y2k / going-out (core Depop demo) ----
    ("revolve_all_best", "trendy", "W", "confirmed", "https://www.revolve.com/bestSeller/all-best-sellers/br/2022d4/"),
    ("princesspolly_best", "trendy", "W", "candidate", "https://us.princesspolly.com/collections/best-sellers"),
    ("petalandpup_best", "trendy", "W", "candidate", "https://petalandpup.com/collections/best-sellers"),
    ("whitefox_best", "trendy", "W", "candidate", "https://www.whitefoxboutique.com/collections/bestsellers"),
    ("whitefox_best_alt", "trendy", "W", "candidate", "https://www.whitefoxboutique.com/collections/best-sellers"),
    ("edikted_best", "trendy", "W", "candidate", "https://www.edikted.com/collections/best-sellers"),
    ("motelrocks_best", "trendy", "W", "candidate", "https://www.motelrocks.com/collections/bestsellers"),
    ("brandymelville_best", "trendy", "W", "candidate", "https://us.brandymelville.com/collections/best-sellers"),
    # ---- boho / indie (URBN; archive-thin, forward targets) ----
    ("freepeople_best", "boho", "W", "confirmed", "https://www.freepeople.com/best-sellers"),
    ("anthro_best", "boho", "W", "confirmed", "https://www.anthropologie.com/best-sellers"),
    ("uo_womens_best", "indie", "W", "confirmed", "https://www.urbanoutfitters.com/womens-best-sellers"),
    ("uo_mens_best", "indie", "M", "confirmed", "https://www.urbanoutfitters.com/mens-bestsellers"),
    ("uo_mens_best_alt", "indie", "M", "candidate", "https://www.urbanoutfitters.com/mens-best-sellers"),
    # ---- streetwear / skate / surf ----
    ("pacsun_best", "streetwear", "all", "candidate", "https://www.pacsun.com/best-sellers/"),
    ("zumiez_best", "streetwear", "all", "candidate", "https://www.zumiez.com/best-sellers.html"),
    ("tillys_best", "streetwear", "all", "candidate", "https://www.tillys.com/best-sellers/"),
    ("hollister_best", "streetwear", "all", "candidate", "https://www.hollisterco.com/shop/us/best-sellers"),
    # ---- preppy / teen classic ----
    ("abercrombie_best", "preppy", "all", "candidate", "https://www.abercrombie.com/shop/us/best-sellers"),
    ("ae_best", "preppy", "all", "candidate", "https://www.ae.com/us/en/c/best-sellers"),
    ("jcrew_womens_best", "preppy", "W", "candidate", "https://www.jcrew.com/plp/womens/categories/best-sellers"),
    ("oldnavy_best", "mass", "all", "candidate", "https://oldnavy.gap.com/browse/best-sellers"),
    # ---- denim / workwear ----
    ("levis_best", "denim", "all", "candidate", "https://www.levi.com/US/en_US/best-sellers"),
    ("madewell_best", "denim", "W", "candidate", "https://www.madewell.com/best-sellers"),
    ("carhartt_best", "workwear", "all", "candidate", "https://www.carhartt.com/best-sellers"),
    # ---- outdoor / gorpcore ----
    ("tnf_best", "outdoor", "all", "candidate", "https://www.thenorthface.com/en-us/bestsellers"),
    ("patagonia_best", "outdoor", "all", "candidate", "https://www.patagonia.com/best-sellers/"),
    ("rei_best", "outdoor", "all", "candidate", "https://www.rei.com/c/best-sellers"),
    # ---- contemporary / premium ----
    ("aritzia_best", "contemporary", "W", "candidate", "https://www.aritzia.com/us/en/best-sellers"),
    ("reformation_best", "contemporary", "W", "candidate", "https://www.thereformation.com/best-sellers"),
    ("everlane_best", "contemporary", "all", "candidate", "https://www.everlane.com/collections/best-sellers"),
    # ---- mass market ----
    ("amazon_fashion_zgbs", "mass", "all", "confirmed", "https://www.amazon.com/gp/bestsellers/fashion"),
    ("target_best", "mass", "all", "candidate", "https://www.target.com/c/best-selling-clothing"),
    # ---- plus size ----
    ("torrid_best", "plussize", "W", "candidate", "https://www.torrid.com/best-sellers/"),
    # ---- wave 2: real URLs found by nav_discover.py (retailer nav/sitemaps/
    #      collections.json/archived homepages) — no more slug guessing ----
    ("f21_womens_best", "fastfashion", "W", "wave2", "https://www.forever21.com/collections/womens-bestsellers"),
    ("f21_mens_best", "fastfashion", "M", "wave2", "https://www.forever21.com/collections/mens-bestsellers"),
    ("f21_plus_best", "plussize", "W", "wave2", "https://www.forever21.com/collections/plus-bestsellers"),
    ("gymshark_musthave_w", "athleisure", "W", "wave2", "https://www.gymshark.com/collections/must-have/womens"),
    ("gymshark_musthave_m", "athleisure", "M", "wave2", "https://www.gymshark.com/collections/must-have/mens"),
    ("pacsun_womens_best", "streetwear", "W", "wave2", "https://www.pacsun.com/bestsellers/womens/"),
    ("pacsun_mens_best", "streetwear", "M", "wave2", "https://www.pacsun.com/bestsellers/mens/"),
    ("reformation_bestofref", "contemporary", "W", "wave2", "https://www.thereformation.com/clothing/best-of-ref"),
    ("everlane_womens_best", "contemporary", "W", "wave2", "https://www.everlane.com/collections/womens-best-sellers"),
    ("everlane_mens_best", "contemporary", "M", "wave2", "https://www.everlane.com/collections/mens-best-sellers"),
    ("whitefox_tops_best", "trendy", "W", "wave2", "https://whitefoxboutique.com/collections/best-selling-tops"),
    ("whitefox_dresses_best", "trendy", "W", "wave2", "https://whitefoxboutique.com/collections/best-selling-dresses"),
    ("cider_bestseller3", "fastfashion", "W", "wave2", "https://www.shopcider.com/collection/best-seller-3"),
    ("cider_clothing_best", "fastfashion", "W", "wave2", "https://www.shopcider.com/collection/best-selling-clothing"),
    ("motel_bestselling_top", "trendy", "W", "wave2", "https://www.motelrocks.com/collections/tt-bestselling-top-of-the-season"),
    ("hollister_womens_best", "streetwear", "W", "wave2", "https://www.hollisterco.com/shop/us/womens-bestsellers"),
    ("hollister_mens_best", "streetwear", "M", "wave2", "https://www.hollisterco.com/shop/us/mens-bestsellers"),
    ("ae_womens_best", "preppy", "W", "wave2", "https://www.ae.com/us/en/c/women/bestsellers/brg_dyn_kk6r6txkiw"),
    ("ae_mens_best", "preppy", "M", "wave2", "https://www.ae.com/us/en/c/men/bestsellers/brg_dyn_q2quyg3luh"),
    ("madewell_womens_best", "denim", "W", "wave2", "https://www.madewell.com/womens/best-sellers/"),
    ("madewell_mens_best", "denim", "M", "wave2", "https://www.madewell.com/mens/featured-shops/best-selling-styles/"),
    ("tnf_mens_best", "outdoor", "M", "wave2", "https://www.thenorthface.com/en-us/c/mens/mens-featured/mens-best-sellers-226103"),
    ("tnf_womens_best", "outdoor", "W", "wave2", "https://www.thenorthface.com/en-us/c/womens/womens-featured/womens-best-sellers-302292"),
    ("levis_us_mens_best", "denim", "M", "wave2", "https://www.levi.com/US/en_US/best-sellers/men/c/levi_clothing_men_bestsellers_us"),
    ("levis_us_womens_best", "denim", "W", "wave2", "https://www.levi.com/US/en_US/best-sellers/women/c/levi_clothing_women_bestsellers_us"),
    ("uniqlo_au_w_pants_top", "fastfashion", "W", "wave2", "https://www.uniqlo.com/au/en/women/bottoms/pants/top-sellers"),
    ("uniqlo_us_w_pants_top", "fastfashion", "W", "wave2", "https://www.uniqlo.com/us/en/women/bottoms/pants/top-sellers"),
    # ---- wave 3 (2026-08-01): trendy/streetwear Shopify expansion. URLs
    #      confirmed live via brand-site discovery; density from cdx_probe.
    #      All reuse parse_shopify. n from CDX collapse:8, statuscode:200.
    #      -- women's trendy / going-out / Y2K --
    ("beginningboutique_best", "trendy", "W", "wave3", "https://www.beginningboutique.com/collections/best-sellers"),  # n=73 2014+
    ("dollskill_best", "trendy", "W", "wave3", "https://www.dollskill.com/collections/best-sellers"),  # n=42 alt/Y2K
    ("meshki_best", "trendy", "W", "wave3", "https://www.meshki.us/collections/best-sellers"),  # n=24
    ("showmeyourmumu_best", "boho", "W", "wave3", "https://showmeyourmumu.com/collections/bestsellers"),  # n=24
    ("selfieleslie_best", "trendy", "W", "wave3", "https://www.selfieleslie.com/collections/best-sellers"),  # n=14 (thin)
    ("hellomolly_best", "trendy", "W", "wave3", "https://www.hellomolly.com/collections/best-sellers"),  # n=10 (thin)
    ("nakedwardrobe_best", "trendy", "W", "wave3", "https://nakedwardrobe.com/collections/best-sellers"),  # n=9 fwd-only
    ("peppermayo_best", "trendy", "W", "wave3", "https://peppermayo.com/collections/all-best-sellers"),  # n=8 fwd-only
    ("vergegirl_best", "trendy", "W", "wave3", "https://www.vrggrl.com/collections/best-sellers"),  # n=4 fwd-only
    ("ohpolly_best", "trendy", "W", "wave3", "https://www.ohpolly.com/collections/bestsellers"),  # n=2 fwd-only
    #      -- men's / streetwear --
    ("trueclassic_best", "basics", "M", "wave3", "https://www.trueclassictees.com/collections/best-sellers"),  # n=48 mens
    ("culturekings_best", "streetwear", "all", "wave3", "https://www.culturekings.com/collections/best-sellers"),  # n=26 mens-lean
    ("asrv_best", "athleisure", "M", "wave3", "https://www.asrv.com/collections/bestsellers"),  # n=18 mens
    ("represent_best", "streetwear", "M", "wave3", "https://representclo.com/collections/best-sellers"),  # n=14 mens (thin)
    ("cuts_best", "basics", "M", "wave3", "https://www.cutsclothing.com/collections/best-sellers"),  # n=0 fwd-only
]

DISC_PATH_PAT = re.compile(r'best[\-_]?sell|bestseller', re.I)
DISC_SKIP = (".css", ".js", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".ico", ".woff")


def live_check(url):
    """GET with browser UA. Returns dict describing what the URL is now."""
    out = {"live_status": "", "final_url": "", "title": "", "live_cards": 0,
           "best_mentions": 0}
    try:
        r = requests.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT,
                         allow_redirects=True)
    except requests.RequestException as e:
        out["live_status"] = type(e).__name__
        return out
    out["live_status"] = str(r.status_code)
    out["final_url"] = r.url
    if r.status_code == 200 and r.text:
        m = TITLE_PAT.search(r.text)
        if m:
            out["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:90]
        out["live_cards"] = len(CARD_HINTS.findall(r.text))
        out["best_mentions"] = len(BEST_PAT.findall(r.text))
    if out["final_url"]:
        fp = urlparse(out["final_url"]).path
        op = urlparse(url).path
        if fp in ("", "/") and op not in ("", "/"):
            out["live_status"] += " (redirect->home)"
    return out


def cdx_query(params, retries=3, deadline=90):
    """Return CDX rows (list), [] for genuinely empty, None if all tries failed.

    Reads the body in chunks under a hard wall-clock deadline: CDX sometimes
    trickles bytes forever, which a per-read timeout never trips (a run on
    07-17 hung 40+ min on one query that way).
    """
    q = CDX + "?" + urlencode(params)
    for attempt in range(retries):
        try:
            r = requests.get(q, headers=CDX_HEADERS, timeout=30, stream=True)
            if r.status_code == 200:
                start, chunks = time.time(), []
                timed_out = False
                for chunk in r.iter_content(65536):
                    chunks.append(chunk)
                    if time.time() - start > deadline:
                        timed_out = True
                        break
                r.close()
                if not timed_out:
                    time.sleep(DELAY)
                    try:
                        data = json.loads(b"".join(chunks))
                    except ValueError:
                        return []
                    return data[1:] if data and len(data) > 1 else []
        except requests.RequestException:
            pass
        time.sleep(DELAY * (attempt + 1))
    return None


def capture_stats(url):
    rows = cdx_query({"url": url, "output": "json", "fl": "timestamp",
                      "filter": "statuscode:200", "collapse": "timestamp:8",
                      "limit": 20000})
    if rows is None:
        return {"n": "CDX_FAIL", "span": "", "per_month": ""}
    ts = sorted(r[0] for r in rows)
    if len(ts) < 2:
        return {"n": len(ts), "span": ts[0][:8] if ts else "", "per_month": 0}
    days = [datetime.strptime(t[:8], "%Y%m%d") for t in ts]
    span_days = max((days[-1] - days[0]).days, 1)
    return {"n": len(ts), "span": f"{ts[0][:8]}-{ts[-1][:8]}",
            "per_month": round(len(ts) / (span_days / 30.4), 1)}


def discover(domain):
    """Bestseller-ish archived URLs on this domain (URL guesses may be wrong)."""
    rows = cdx_query({"url": domain, "matchType": "domain", "output": "json",
                      "fl": "original", "filter": "original:.*best.*",
                      "collapse": "urlkey", "limit": 150})
    if not rows:
        return []
    seen = []
    for r in rows:
        u = r[0]
        if (_path_is_bestseller(u)
                and not u.lower().endswith(DISC_SKIP)
                and "?" not in u
                and u not in seen):
            seen.append(u)
    return seen[:8]


def _path_is_bestseller(u):
    try:
        return bool(DISC_PATH_PAT.search(urlparse(u).path))
    except ValueError:
        return False


def now():
    return time.strftime("%H:%M:%S")


def status(msg):
    """Heartbeat: overwrite the status file so `cat panel_probe_status.txt`
    always shows current progress + a timestamp. Stale timestamp = stuck."""
    with open(STATUS, "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def load_done():
    """Labels already checkpointed (with a usable n) from a prior partial run."""
    done = {}
    if os.path.exists(RESULTS):
        with open(RESULTS) as fh:
            for r in csv.DictReader(fh):
                if r.get("n", "") not in ("", "CDX_FAIL"):
                    done[r["label"]] = r
    return done


def append_row(row):
    new = not os.path.exists(RESULTS)
    with open(RESULTS, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    done = load_done()
    todo = [t for t in TARGETS if t[0] not in done]
    print(f"{len(TARGETS)} targets ({len(done)} checkpointed, {len(todo)} to run)",
          flush=True)
    status(f"starting: {len(todo)} targets to run, {len(done)} checkpointed")

    live = {}
    if todo:
        print("live checks (parallel) ...", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=LIVE_WORKERS) as ex:
            futs = {ex.submit(live_check, t[4]): t[0] for t in todo}
            for f in concurrent.futures.as_completed(futs):
                live[futs[f]] = f.result()
        # 429 = rate-limited under parallel load, not a dead URL: retry slowly
        url_by_label = {t[0]: t[4] for t in TARGETS}
        for label, r in sorted(live.items()):
            if r["live_status"].startswith("429") or "Timeout" in r["live_status"]:
                time.sleep(5)
                live[label] = live_check(url_by_label[label])
                live[label]["live_status"] += " (seq-retry)"
        for label, r in sorted(live.items()):
            print(f'  live {label:<26} {r["live_status"]:<22} '
                  f'cards={r["live_cards"]:<5} {r["title"][:50]}', flush=True)

    print("\nCDX capture counts (sequential, throttled, checkpointed) ...", flush=True)
    rows = list(done.values())
    for i, (label, subgenre, gender, tstatus, url) in enumerate(todo, 1):
        status(f"cdx {i}/{len(todo)}: {label}")
        st = capture_stats(url)
        row = {"label": label, "subgenre": subgenre, "gender": gender,
               "status": tstatus, "url": url, **st, **live.get(label, {})}
        if st["n"] != "CDX_FAIL":
            append_row(row)
        rows.append(row)
        print(f'  {now()} cdx {i}/{len(todo)} {label:<26} n={st["n"]:<9} '
              f'{st["span"]:<18} {st["per_month"]}/mo', flush=True)

    # domain discovery where every candidate URL on the domain archived to zero
    def n_int(r):
        try:
            return int(r["n"])
        except (ValueError, TypeError):
            return -1
    by_domain = {}
    for row in rows:
        d = re.sub(r"^www\d?\.", "", urlparse(row["url"]).netloc)
        by_domain.setdefault(d, []).append(row)
    disc_done = {re.sub(r"^disc:", "", r["label"]) for r in rows
                 if r["label"].startswith("disc:")}
    print("\ndiscovery on zero-capture domains ...", flush=True)
    for domain, drows in by_domain.items():
        if domain in disc_done or any(n_int(r) > 0 for r in drows):
            continue
        status(f"discovery: {domain}")
        found = discover(domain)
        if not found:
            print(f"  {domain}: nothing archived matching best-sell*", flush=True)
            continue
        print(f"  {domain}: {len(found)} archived candidates", flush=True)
        for u in found[:2]:                    # count captures on best two
            st = capture_stats(u)
            row = {"label": f"disc:{domain}", "subgenre": drows[0]["subgenre"],
                   "gender": "?", "status": "discovered", "url": u, **st,
                   "live_status": "", "final_url": "", "title": "",
                   "live_cards": "", "best_mentions": ""}
            if st["n"] != "CDX_FAIL":
                append_row(row)
            rows.append(row)
            print(f'    {u}  n={st["n"]} {st["span"]}', flush=True)

    rows.sort(key=n_int, reverse=True)
    with open(RESULTS, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    print("\n=== archive-viable (n>=20) ===")
    for r in rows:
        if n_int(r) >= 20:
            print(f'{r["n"]:>6}  {str(r["per_month"]):>5}/mo  {r["subgenre"]:<12} '
                  f'{r["gender"]:<4} {r["label"]}')
    print("\nwritten: " + RESULTS)
    status("DONE")


if __name__ == "__main__":
    main()
