#!/usr/bin/env python3
"""Weekly-granularity stats + wave-2 extractability check for the panel.

Per source (all archive-viable panel members):
  A. Full daily-collapsed capture timestamp list from CDX
     -> saved to captures/<label>.txt   (harvester will reuse these)
     -> weekly coverage: % of ISO weeks in span with >=1 capture, longest gap,
        per-year coverage
  B. For sources whose archived HTML was never inspected (wave-2 finds +
     Revolve recheck + Amazon), fetch 3 raw captures (early/mid/late) and test
     extractability: product-card classes, PRODUCT LINKS (more robust across
     markup styles), prices, explicit rank attrs, embedded state JSON, JSON-LD.
     Middle capture's HTML saved to capture_samples/ for parser development.

Verdict: server_rendered (links or cards >= 20) / sparse / shell (big page,
no products in HTML -> JS-hydrated, backfill useless).

Checkpoint: a source is skipped if its captures/<label>.txt exists AND it has
a row in wave2_check_results.csv. Heartbeat: wave2_check_status.txt.

Run: python wave2_check.py    (~10-15 min)
"""

import csv
import json
import os
import re
import statistics
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

import requests

CDX = "http://web.archive.org/cdx/search/cdx"
HEADERS = {"User-Agent": "research-probe/1.0"}
DELAY = 3.0
RESULTS = "wave2_check_results.csv"
STATUS = "wave2_check_status.txt"
TS_DIR = "captures"
SAMPLE_DIR = "capture_samples"
MAX_BODY = 2_500_000

FIELDS = ["label", "url", "n", "span", "weekly_cov", "max_gap_days",
          "cov_by_year", "inspected", "cards_med", "links_med", "prices_med",
          "rank_attr", "state_json", "itemlist_ld", "bytes_med", "verdict",
          "sample_file"]

CARD_HINTS = re.compile(
    r'product-card|product-grid|product-tile|product-item|productCard|plp-card|'
    r'grid-product|ProductItem|product_card|zg-item|zg_item|p13n', re.I)
RANK_ATTRS = re.compile(
    r'data-product-position|data-position|data-index="?\d|"position"\s*:\s*\d', re.I)
PRICE_PAT = re.compile(r'[$£€]\s?\d{1,4}(?:\.\d{2})?')
STATE_PAT = re.compile(
    r'__NEXT_DATA__|INITIAL_REDUX_STATE|__PRELOADED_STATE__|window\.__remixContext|'
    r'INITIAL_STATE|__NUXT__|shopify', re.I)
ITEMLIST_PAT = re.compile(r'"@type"\s*:\s*"ItemList"')
HREF_PAT = re.compile(r'href=["\']([^"\']+)["\']', re.I)
PRODUCT_LINK_PAT = re.compile(
    r'/products?/|/dp/|productpage|/p/[A-Za-z0-9]|Product-Show|\.html\?dwvar|'
    r'/shop/p/', re.I)

# (label, url, inspect?)  inspect=False -> extractability already verified 07-02
SOURCES = [
    ("nike_mens_best", "https://www.nike.com/w/mens-best-76m50znik1", False),
    ("nike_womens_shoes_best", "https://www.nike.com/w/womens-best-shoes-5e1x6z76m50zy7ok", False),
    ("nike_womens_clothing_best", "https://www.nike.com/w/womens-best-clothing-5e1x6z6ymx6z76m50", False),
    ("adidas_men_best", "https://www.adidas.com/us/men-best_sellers", False),
    ("adidas_women_best", "https://www.adidas.com/us/women-best_sellers", False),
    ("adidas_all_best", "https://www.adidas.com/us/best_sellers", False),
    ("hm_men_best_new", "https://www2.hm.com/en_us/men/seasonal-trending/best-sellers.html", False),
    ("hm_women_best_old", "https://www2.hm.com/en_us/women/deals/bestsellers.html", False),
    ("puma_women_best", "https://us.puma.com/en/us/women/best-sellers", False),
    ("puma_men_best", "https://us.puma.com/en/us/men/best-sellers", False),
    ("freepeople_best", "https://www.freepeople.com/best-sellers", False),
    ("lulu_women_best", "https://shop.lululemon.com/c/women-bestsellers/n16o10znskl", False),
    ("lulu_men_best", "https://shop.lululemon.com/c/men-bestsellers/n1nrqwznskl", False),
    # ---- inspection needed ----
    ("edikted_best", "https://www.edikted.com/collections/best-sellers", True),
    ("revolve_all_best", "https://www.revolve.com/bestSeller/all-best-sellers/br/2022d4/", True),
    ("alo_best", "https://www.aloyoga.com/collections/bestsellers", True),
    ("cider_bestseller3", "https://www.shopcider.com/collection/best-seller-3", True),
    ("gymshark_musthave_w", "https://www.gymshark.com/collections/must-have/womens", True),
    ("gymshark_musthave_m", "https://www.gymshark.com/collections/must-have/mens", True),
    ("reformation_bestofref", "https://www.thereformation.com/clothing/best-of-ref", True),
    ("everlane_womens_best", "https://www.everlane.com/collections/womens-best-sellers", True),
    ("everlane_mens_best", "https://www.everlane.com/collections/mens-best-sellers", True),
    ("levis_us_mens_best", "https://www.levi.com/US/en_US/best-sellers/men/c/levi_clothing_men_bestsellers_us", True),
    ("levis_us_womens_best", "https://www.levi.com/US/en_US/best-sellers/women/c/levi_clothing_women_bestsellers_us", True),
    ("madewell_womens_best", "https://www.madewell.com/womens/best-sellers/", True),
    ("madewell_mens_best", "https://www.madewell.com/mens/featured-shops/best-selling-styles/", True),
    ("carhartt_best", "https://www.carhartt.com/c/best-sellers", True),
    ("princesspolly_best", "https://us.princesspolly.com/collections/best-sellers", True),
    ("hollister_womens_best", "https://www.hollisterco.com/shop/us/womens-bestsellers", True),
    ("hollister_mens_best", "https://www.hollisterco.com/shop/us/mens-bestsellers", True),
    ("ae_womens_best", "https://www.ae.com/us/en/c/women/bestsellers/brg_dyn_kk6r6txkiw", True),
    ("ae_mens_best", "https://www.ae.com/us/en/c/men/bestsellers/brg_dyn_q2quyg3luh", True),
    ("tnf_mens_best", "https://www.thenorthface.com/en-us/c/mens/mens-featured/mens-best-sellers-226103", True),
    ("tnf_womens_best", "https://www.thenorthface.com/en-us/c/womens/womens-featured/womens-best-sellers-302292", True),
    ("f21_womens_best", "https://www.forever21.com/collections/womens-bestsellers", True),
    ("f21_mens_best", "https://www.forever21.com/collections/mens-bestsellers", True),
    ("f21_plus_best", "https://www.forever21.com/collections/plus-bestsellers", True),
    ("amazon_fashion_zgbs", "https://www.amazon.com/gp/bestsellers/fashion", True),
    ("uo_womens_best", "https://www.urbanoutfitters.com/womens-best-sellers", True),
    ("uo_mens_best_alt", "https://www.urbanoutfitters.com/mens-best-sellers", True),
]


def now():
    return time.strftime("%H:%M:%S")


def status(msg):
    with open(STATUS, "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def fetch(url, deadline=75, retries=3, timeout=30):
    """GET with hard wall-clock deadline on body read. Returns bytes or None."""
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout, stream=True)
            if r.status_code == 200:
                start, chunks, size = time.time(), [], 0
                ok = True
                for c in r.iter_content(65536):
                    chunks.append(c)
                    size += len(c)
                    if time.time() - start > deadline or size > MAX_BODY:
                        ok = size > MAX_BODY   # size cap keeps partial body
                        break
                r.close()
                if ok:
                    time.sleep(DELAY)
                    return b"".join(chunks)
        except requests.RequestException:
            pass
        time.sleep(DELAY * (attempt + 1))
    return None


def get_timestamps(label, url):
    path = os.path.join(TS_DIR, f"{label}.txt")
    if os.path.exists(path):
        with open(path) as fh:
            return [ln.strip() for ln in fh if ln.strip()]
    raw = fetch(CDX + "?" + urlencode(
        {"url": url, "output": "json", "fl": "timestamp",
         "filter": "statuscode:200", "collapse": "timestamp:8", "limit": 20000}))
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        data = []
    ts = sorted(r[0] for r in data[1:]) if len(data) > 1 else []
    with open(path, "w") as fh:
        fh.write("\n".join(ts))
    return ts


def weekly_stats(ts):
    if len(ts) < 2:
        return {"weekly_cov": 0, "max_gap_days": "", "cov_by_year": ""}
    days = [datetime.strptime(t[:8], "%Y%m%d") for t in ts]
    weeks = {d.isocalendar()[:2] for d in days}
    total_weeks = max(1, int((days[-1] - days[0]).days / 7) + 1)
    gaps = [(days[i + 1] - days[i]).days for i in range(len(days) - 1)]
    by_year = {}
    for y in range(days[0].year, days[-1].year + 1):
        y_weeks = {w for (yy, w) in weeks if yy == y}
        start = max(days[0], datetime(y, 1, 1))
        end = min(days[-1], datetime(y, 12, 31))
        denom = max(1, int((end - start).days / 7) + 1)
        by_year[y] = round(len(y_weeks) / denom, 2)
    return {"weekly_cov": round(len(weeks) / total_weeks, 2),
            "max_gap_days": max(gaps) if gaps else "",
            "cov_by_year": " ".join(f"{y}:{c}" for y, c in by_year.items())}


def inspect(label, url, ts_list):
    picks = sorted({ts_list[0], ts_list[len(ts_list) // 2], ts_list[-1]})
    results, sample_file = [], ""
    for i, t in enumerate(picks):
        status(f"{label}: raw capture {i + 1}/{len(picks)} ({t[:8]})")
        raw = fetch(f"http://web.archive.org/web/{t}id_/{url}")
        if raw is None:
            continue
        html = raw.decode("utf-8", "ignore")
        hrefs = set(HREF_PAT.findall(html))
        plinks = sum(1 for h in hrefs if PRODUCT_LINK_PAT.search(h))
        results.append({"cards": len(CARD_HINTS.findall(html)),
                        "links": plinks,
                        "prices": len(PRICE_PAT.findall(html)),
                        "rank": bool(RANK_ATTRS.search(html)),
                        "state": bool(STATE_PAT.search(html)),
                        "ld": bool(ITEMLIST_PAT.search(html)),
                        "bytes": len(raw)})
        if i == len(picks) // 2:
            sample_file = os.path.join(SAMPLE_DIR, f"{label}_{t[:8]}.html")
            with open(sample_file, "w") as fh:
                fh.write(html[:1_500_000])
    if not results:
        return {"inspected": "fetch_failed", "verdict": "unknown",
                "sample_file": ""}
    med = lambda k: int(statistics.median(r[k] for r in results))
    cards, links = med("cards"), med("links")
    if links >= 20 or cards >= 20:
        verdict = "server_rendered"
    elif med("bytes") > 100_000 and links < 5:
        verdict = "shell"
    else:
        verdict = "sparse"
    return {"inspected": f"{len(results)} captures",
            "cards_med": cards, "links_med": links,
            "prices_med": med("prices"),
            "rank_attr": any(r["rank"] for r in results),
            "state_json": any(r["state"] for r in results),
            "itemlist_ld": any(r["ld"] for r in results),
            "bytes_med": med("bytes"), "verdict": verdict,
            "sample_file": sample_file}


def main():
    os.makedirs(TS_DIR, exist_ok=True)
    os.makedirs(SAMPLE_DIR, exist_ok=True)
    done = set()
    if os.path.exists(RESULTS):
        with open(RESULTS) as fh:
            done = {r["label"] for r in csv.DictReader(fh)
                    if r.get("n") not in ("", "CDX_FAIL")}
    todo = [s for s in SOURCES if s[0] not in done]
    print(f"{len(SOURCES)} sources ({len(done)} checkpointed, {len(todo)} to run)",
          flush=True)

    for i, (label, url, do_inspect) in enumerate(todo, 1):
        status(f"{i}/{len(todo)} {label}: timestamps")
        ts = get_timestamps(label, url)
        if ts is None:
            print(f"  {now()} {label:<26} CDX_FAIL", flush=True)
            continue
        row = {"label": label, "url": url, "n": len(ts),
               "span": f"{ts[0][:8]}-{ts[-1][:8]}" if ts else "",
               "inspected": "prior-run", "verdict": "server_rendered (07-02)",
               "sample_file": ""}
        row.update(weekly_stats(ts))
        if do_inspect and ts:
            row.update(inspect(label, url, ts))
        new = not os.path.exists(RESULTS)
        with open(RESULTS, "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)
        print(f'  {now()} {label:<26} n={len(ts):<5} wk_cov={row["weekly_cov"]:<5} '
              f'gap<={row["max_gap_days"]:<4} {row.get("verdict", "")} '
              f'links={row.get("links_med", "")}', flush=True)

    print("\n=== extractability verdicts (inspected this run) ===")
    with open(RESULTS) as fh:
        for r in csv.DictReader(fh):
            if r["inspected"] not in ("prior-run", "", "fetch_failed"):
                print(f'  {r["label"]:<26} {r["verdict"]:<16} links={r["links_med"]:<5} '
                      f'cards={r["cards_med"]:<5} rank={r["rank_attr"]}')
    status("DONE")
    print("\nwritten: " + RESULTS)


if __name__ == "__main__":
    main()
