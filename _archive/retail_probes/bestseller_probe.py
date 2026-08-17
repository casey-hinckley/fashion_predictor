#!/usr/bin/env python3
"""Rank retailer bestseller pages by Wayback backfill viability.

Per target URL:
  1. CDX capture history  -> count, span, captures/month, median daily gap
  2. Fetch 3 raw captures (early/middle/late) -> server-rendered product cards?
     explicit rank attribute? prices? embedded state JSON? JSON-LD ItemList?
  3. If the exact URL has almost no captures, run a discovery query on the
     domain for archived URLs containing 'best' (catches URL migrations like
     H&M's /deals/bestsellers.html -> /seasonal-trending/best-sellers.html)

Output: ranked build-priority table + bestseller_probe_results.csv

Run:    python bestseller_probe.py            (built-in target list)
        python bestseller_probe.py urls.txt   (one URL per line, # comments ok)
Notes:  sequential + throttled (Wayback ~15 req/min). A full run of the
        default list takes ~20-30 min. Written without live Wayback access —
        sanity-check one site first.
"""

import csv
import json
import re
import statistics
import sys
import time
from datetime import datetime

import requests

HEADERS = {"User-Agent": "research-probe/1.0"}
TIMEOUT = 30
DELAY = 4.0
CDX = "http://web.archive.org/cdx/search/cdx"
MIN_CAPTURES = 5          # below this, exact URL considered dead -> discovery
SAMPLES = 3               # raw captures fetched per URL

TARGETS = [
    # (label, url, rank_basis)  rank_basis: 'dedicated' = bestseller by construction
    ("nike_mens_best", "https://www.nike.com/w/mens-best-76m50znik1", "dedicated"),
    ("nike_womens_best", "https://www.nike.com/w/womens-best-5e1x6", "dedicated"),
    ("amazon_fashion_zgbs", "https://www.amazon.com/gp/bestsellers/fashion", "dedicated"),
    ("hm_women_best_new", "https://www2.hm.com/en_us/women/seasonal-trending/best-sellers.html", "dedicated"),
    ("hm_women_best_old", "https://www2.hm.com/en_us/women/deals/bestsellers.html", "dedicated"),
    ("hm_men_best_new", "https://www2.hm.com/en_us/men/seasonal-trending/best-sellers.html", "dedicated"),
    ("adidas_best", "https://www.adidas.com/us/best_sellers", "dedicated"),
    ("uo_womens_best", "https://www.urbanoutfitters.com/womens-best-sellers", "dedicated"),
    ("uo_mens_best", "https://www.urbanoutfitters.com/mens-bestsellers", "dedicated"),
    ("freepeople_best", "https://www.freepeople.com/best-sellers", "unverified-url"),
    ("anthro_best", "https://www.anthropologie.com/best-sellers", "unverified-url"),
    ("revolve_hotlist", "https://www.revolve.com/hot-list", "unverified-url"),
    ("aritzia_best", "https://www.aritzia.com/us/en/best-sellers", "unverified-url"),
    ("pacsun_best", "https://www.pacsun.com/best-sellers/", "unverified-url"),
    ("zumiez_best", "https://www.zumiez.com/best-sellers.html", "unverified-url"),
    ("puma_best", "https://us.puma.com/us/en/best-sellers", "unverified-url"),
    ("newbalance_best", "https://www.newbalance.com/best-sellers/", "unverified-url"),
    ("lulu_wmtm_neg", "https://shop.lululemon.com/c/we-made-too-much", "markdown-page"),
]

CARD_HINTS = re.compile(
    r'product-card|product-grid|product-tile|product-item|productCard|plp-card', re.I)
RANK_ATTRS = re.compile(
    r'data-product-position|data-position|data-index="?\d|"position"\s*:\s*\d', re.I)
PRICE_PAT = re.compile(r'[$£€]\s?\d{1,4}(?:\.\d{2})?')
STATE_PAT = re.compile(
    r'__NEXT_DATA__|INITIAL_REDUX_STATE|__PRELOADED_STATE__|window\.__remixContext|INITIAL_STATE', re.I)
ITEMLIST_PAT = re.compile(r'"@type"\s*:\s*"ItemList"')


def get(url, as_json=False):
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        return r.json() if as_json else r.text
    except (requests.RequestException, ValueError):
        return None


def cdx(params):
    q = CDX + "?" + "&".join(f"{k}={v}" for k, v in params.items())
    data = get(q, as_json=True)
    time.sleep(DELAY)
    return data[1:] if data and len(data) > 1 else []


def capture_history(url):
    """Daily-collapsed 200-status capture timestamps for exact URL."""
    rows = cdx({"url": url, "output": "json", "fl": "timestamp",
                "filter": "statuscode:200", "collapse": "timestamp:8",
                "limit": 20000})
    return sorted(r[0] for r in rows)


def cadence(ts):
    if len(ts) < 2:
        return {"n": len(ts), "span": "", "per_month": 0, "median_gap": ""}
    days = [datetime.strptime(t[:8], "%Y%m%d") for t in ts]
    span_days = max((days[-1] - days[0]).days, 1)
    gaps = [(days[i + 1] - days[i]).days for i in range(len(days) - 1)]
    gaps = [g for g in gaps if g > 0] or [span_days]
    return {"n": len(ts),
            "span": f"{ts[0][:8]}-{ts[-1][:8]}",
            "per_month": round(len(ts) / (span_days / 30.4), 1),
            "median_gap": int(statistics.median(gaps))}


def inspect_capture(url, ts):
    """Fetch one raw capture and report what the served HTML contains."""
    raw = get(f"http://web.archive.org/web/{ts}id_/{url}")
    time.sleep(DELAY)
    if not raw:
        return None
    return {"cards": len(CARD_HINTS.findall(raw)),
            "rank_attr": bool(RANK_ATTRS.search(raw)),
            "prices": len(PRICE_PAT.findall(raw)),
            "state_json": bool(STATE_PAT.search(raw)),
            "itemlist_ld": bool(ITEMLIST_PAT.search(raw)),
            "bytes": len(raw)}


def sample_captures(url, ts_list):
    picks = sorted({ts_list[0], ts_list[len(ts_list) // 2], ts_list[-1]})[:SAMPLES]
    results = [r for t in picks if (r := inspect_capture(url, t))]
    if not results:
        return {}
    return {"cards_med": int(statistics.median(r["cards"] for r in results)),
            "prices_med": int(statistics.median(r["prices"] for r in results)),
            "rank_attr": any(r["rank_attr"] for r in results),
            "state_json": any(r["state_json"] for r in results),
            "itemlist_ld": any(r["itemlist_ld"] for r in results),
            "sampled": len(results)}


def discover(domain):
    """Find archived URLs on this domain containing 'best' (URL migrations)."""
    rows = cdx({"url": domain, "matchType": "domain", "output": "json",
                "fl": "original", "filter": "original:.*best.*",
                "collapse": "urlkey", "limit": 40})
    seen = []
    for r in rows:
        u = r[0]
        if u not in seen and not u.endswith((".css", ".js", ".png", ".jpg", ".svg")):
            seen.append(u)
    return seen[:15]


def score(row):
    """Build priority: archive density x extractability x rank explicitness."""
    s = 0.0
    s += min(row["per_month"], 30) * 2            # up to 60: capture density
    if isinstance(row["median_gap"], int):
        s += max(0, 20 - row["median_gap"])        # up to 20: tight cadence
    s += min(row.get("cards_med", 0), 20)          # up to 20: cards in raw HTML
    if row.get("rank_attr"):
        s += 25                                    # explicit rank = huge
    if row.get("itemlist_ld"):
        s += 10
    if row.get("state_json"):
        s += 5
    if row.get("prices_med", 0) >= 10:
        s += 10
    if row["rank_basis"] != "dedicated":
        s -= 10                                    # URL/sort needs verification
    return round(s, 1)


def probe(label, url, rank_basis):
    row = {"label": label, "url": url, "rank_basis": rank_basis,
           "n": 0, "span": "", "per_month": 0, "median_gap": "",
           "cards_med": 0, "prices_med": 0, "rank_attr": False,
           "state_json": False, "itemlist_ld": False, "sampled": 0,
           "discovered_urls": "", "score": 0}
    ts = capture_history(url)
    row.update(cadence(ts))
    if row["n"] >= MIN_CAPTURES:
        row.update(sample_captures(url, ts))
    else:
        domain = re.sub(r"^https?://(www\d?\.)?", "", url).split("/")[0]
        row["discovered_urls"] = " | ".join(discover(domain))
    row["score"] = score(row)
    return row


def load_targets(argv):
    if len(argv) > 1:
        out = []
        with open(argv[1]) as f:
            for ln in f:
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    out.append((re.sub(r"\W+", "_", ln)[:40], ln, "unverified-url"))
        return out
    return TARGETS


def main():
    rows = []
    for label, url, basis in load_targets(sys.argv):
        print(f"probing {label} ...", flush=True)
        r = probe(label, url, basis)
        rows.append(r)
        print(f'  caps={r["n"]} ({r["per_month"]}/mo, gap={r["median_gap"]}d) '
              f'cards={r["cards_med"]} rank_attr={r["rank_attr"]} '
              f'score={r["score"]}')
        if r["discovered_urls"]:
            print(f'  low coverage -> candidate URLs: {r["discovered_urls"]}')

    rows.sort(key=lambda r: r["score"], reverse=True)
    fields = ["label", "score", "n", "per_month", "median_gap", "span",
              "cards_med", "prices_med", "rank_attr", "state_json",
              "itemlist_ld", "rank_basis", "url", "discovered_urls"]
    with open("bestseller_probe_results.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    print("\n=== build priority ===")
    for r in rows:
        print(f'{r["score"]:>6}  {r["label"]:<24} {r["per_month"]:>5}/mo  '
              f'rank_attr={r["rank_attr"]}')
    print("\nwritten: bestseller_probe_results.csv")


if __name__ == "__main__":
    main()
