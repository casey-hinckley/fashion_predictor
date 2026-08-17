#!/usr/bin/env python3
"""Classify DTC Shopify stores by how much demand signal they leak publicly.

For each domain it checks:
  1. Is /products.json open?                       -> catalog, tags, images, timestamps
  2. Do variants expose `available`?               -> depletion signal (your DV primitive)
  3. Does a product page leak a live count?         -> "only X left" -> true units-sold

Buckets: full-count / availability-only / closed  (plus unknown on throttle).

Quantity detection is probabilistic: low-stock displays are thresholded, so a
store showing no number now may still have the feature. `feature_fingerprint`
flags those; re-probe them over time and the numbers surface as stock depletes.

Usage:  python shopify_probe.py domains.txt
        (one domain per line, # comments allowed; falls back to a sample list)
Output: shopify_probe_results.csv
"""

import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

HEADERS = {"User-Agent": "research-probe/1.0", "Accept": "application/json, text/html"}
TIMEOUT = 12
SAMPLE_PAGES = 4        # product pages fetched per store for the count check
WORKERS = 8             # concurrency is across distinct hosts, so no single store is hammered
DELAY = 0.3            # polite pause between requests inside a worker

# a rendered count = strong evidence; an app/theme marker with no number = weak
NUM_PATTERNS = [
    re.compile(r"only\s+(\d{1,4})\s+left", re.I),
    re.compile(r"(\d{1,4})\s+(?:items?\s+)?left\s+in\s+stock", re.I),
    re.compile(r"(\d{1,4})\s+in\s+stock\b", re.I),
    re.compile(r"hurry[^<]{0,40}?(\d{1,4})\s+left", re.I),
    re.compile(r'"inventory_quantity"\s*:\s*(\d{1,5})'),
]
FINGERPRINTS = [
    "inventory--low", "low-inventory", "inventory-quantity", "data-inventory",
    "stock-countdown", "inventora", "gs-inventory", "stock-level",
    "left in stock", "selling fast", "items left",
]


def get(url):
    """Return (status_code, text) or (None, None) on failure. Follows redirects."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        return r.status_code, r.text
    except requests.RequestException:
        return None, None


def normalize(domain):
    return re.sub(r"^https?://", "", domain.strip().rstrip("/"))


def check_products_json(host):
    """Fetch products.json, describe what it exposes."""
    for path in ("/products.json?limit=250", "/collections/all/products.json?limit=250"):
        code, body = get(f"https://{host}{path}")
        if code == 429 or (code and code >= 500):
            return {"open": None, "note": f"http {code}"}          # throttled / server error
        if code != 200 or not body:
            continue
        try:
            data = json.loads(body)
        except ValueError:
            continue                                                # HTML error page, not JSON
        products = data.get("products")
        if products is None:
            continue
        variants = [v for p in products for v in p.get("variants", [])]
        return {
            "open": True,
            "count": len(products),
            "has_available": any("available" in v for v in variants),
            "has_compare_at": any(v.get("compare_at_price") for v in variants),
            "products": products,
        }
    return {"open": False}


def pick_candidates(products):
    """Prefer partially-depleted products; those are likeliest below a low-stock threshold."""
    scored = []
    for p in products:
        avail = [v.get("available") for v in p.get("variants", []) if "available" in v]
        if not avail:
            continue
        n_out = sum(1 for a in avail if a is False)
        partial = 1 if 0 < n_out < len(avail) else 0
        scored.append((partial, n_out, p.get("handle")))
    scored.sort(reverse=True)
    return [h for _, _, h in scored if h][:SAMPLE_PAGES]


def check_quantity_leak(host, handles):
    """Look for a live count on sample pages; fall back to app/theme fingerprints."""
    evidence, detail, sample = "none", "", ""
    for h in handles:
        url = f"https://{host}/products/{h}"
        code, html = get(url)
        time.sleep(DELAY)
        if code != 200 or not html:
            continue
        for pat in NUM_PATTERNS:
            m = pat.search(html)
            if m:
                snippet = re.sub(r"\s+", " ", m.group(0)).strip()[:60]
                return "live_number", snippet, url
        if evidence == "none":
            low = html.lower()
            for fp in FINGERPRINTS:
                if fp in low:
                    evidence, detail, sample = "feature_fingerprint", fp, url
                    break
    return evidence, detail, sample


def classify(domain):
    host = normalize(domain)
    row = {"domain": host, "status": "closed", "products_json": False, "count": "",
           "available": "", "compare_at": "", "quantity_evidence": "",
           "quantity_detail": "", "sample_url": "", "note": ""}

    hosts = [host] if host.startswith("www.") else [host, "www." + host]
    pj = {"open": False}
    for hh in hosts:
        pj = check_products_json(hh)
        if pj.get("open"):
            host, row["domain"] = hh, hh
            break
        if pj.get("open") is None:                                  # throttled, stop trying
            break

    if pj.get("open") is None:
        row["status"], row["note"] = "unknown", pj.get("note", "")
        return row
    if not pj.get("open"):
        return row                                                  # closed

    row.update(products_json=True, count=pj["count"],
               available=pj["has_available"], compare_at=pj["has_compare_at"])

    ev, det, url = check_quantity_leak(host, pick_candidates(pj["products"]))
    row.update(quantity_evidence=ev, quantity_detail=det, sample_url=url)
    row["status"] = "full-count" if ev == "live_number" else "availability-only"
    return row


def load_domains(argv):
    if len(argv) > 1:
        with open(argv[1]) as f:
            return [ln for ln in (l.strip() for l in f) if ln and not ln.startswith("#")]
    return ["allbirds.com", "everlane.com", "gymshark.com"]         # sample fallback


def main():
    domains = load_domains(sys.argv)
    rows = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = {ex.submit(classify, d): d for d in domains}
        for fut in as_completed(futures):
            r = fut.result()
            rows.append(r)
            print(f'{r["status"]:>18}  {r["domain"]}  '
                  f'({r["count"] or 0} products, qty={r["quantity_evidence"] or "-"})')

    fields = ["domain", "status", "products_json", "count", "available", "compare_at",
              "quantity_evidence", "quantity_detail", "sample_url", "note"]
    with open("shopify_probe_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\nsummary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print("written: shopify_probe_results.csv")


if __name__ == "__main__":
    main()
