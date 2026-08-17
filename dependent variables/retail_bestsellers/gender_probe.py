#!/usr/bin/env python3
"""CDX density probe for mens/womens 'featured'-sorted shop pages (v1 revival,
2026-08-10). For each candidate URL: total captures, 200-captures, distinct
months, span. NOTE: blocked-but-stored captures matter (statuscode 403/-),
so totals are counted WITHOUT a statuscode filter; the 200 count is advisory.

Writes gender_probe_results.csv (checkpointed by URL — safe to re-run).
"""
import csv
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "gender_probe_results.csv")

CANDIDATES = {
    # label: (retailer, gender, url)
    "anf_m_shop":      ("abercrombie", "mens",   "abercrombie.com/shop/us/mens"),
    "anf_w_shop":      ("abercrombie", "womens", "abercrombie.com/shop/us/womens"),
    "anf_m_shopwww":   ("abercrombie", "mens",   "www.abercrombie.com/shop/us/mens"),
    "anf_w_shopwww":   ("abercrombie", "womens", "www.abercrombie.com/shop/us/womens"),
    "hco_m_guys":      ("hollister", "mens",   "www.hollisterco.com/shop/us/guys"),
    "hco_w_girls":     ("hollister", "womens", "www.hollisterco.com/shop/us/girls"),
    "ae_m_c":          ("ae", "mens",   "www.ae.com/us/en/c/mens/cat90012"),
    "ae_w_c":          ("ae", "womens", "www.ae.com/us/en/c/womens/cat90010"),
    "ae_m_c2":         ("ae", "mens",   "www.ae.com/us/en/c/men/cat90012"),
    "ae_w_c2":         ("ae", "womens", "www.ae.com/us/en/c/women/cat90010"),
    "zumiez_m":        ("zumiez", "mens",   "www.zumiez.com/mens.html"),
    "zumiez_w":        ("zumiez", "womens", "www.zumiez.com/womens.html"),
    "zumiez_m2":       ("zumiez", "mens",   "www.zumiez.com/mens"),
    "zumiez_w2":       ("zumiez", "womens", "www.zumiez.com/womens"),
    "aero_m":          ("aeropostale", "mens",   "www.aeropostale.com/mens/"),
    "aero_w":          ("aeropostale", "womens", "www.aeropostale.com/womens/"),
    "aero_m2":        ("aeropostale", "mens",   "www.aeropostale.com/guys/"),
    "aero_w2":        ("aeropostale", "womens", "www.aeropostale.com/girls/"),
    "hm_m_viewall":    ("hm", "mens",   "www2.hm.com/en_us/men/products/view-all.html"),
    "hm_w_viewall":    ("hm", "womens", "www2.hm.com/en_us/ladies/shop-by-product/view-all.html"),
    "hm_w_viewall2":   ("hm", "womens", "www2.hm.com/en_us/ladies/products/view-all.html"),
    "zara_m":          ("zara", "mens",   "www.zara.com/us/en/man-all-products-l7465.html"),
    "zara_w":          ("zara", "womens", "www.zara.com/us/en/woman-all-products-l1180.html"),
    "fp_w_clothes":    ("freepeople", "womens", "www.freepeople.com/womens-clothes/"),
    "nike_m_clothing": ("nike", "mens",   "www.nike.com/w/mens-clothing-6ymx6znik1"),
    "nike_w_clothing": ("nike", "womens", "www.nike.com/w/womens-clothing-6ymx6z5e1x6"),
    "adidas_m":        ("adidas", "mens",   "www.adidas.com/us/men"),
    "adidas_w":        ("adidas", "womens", "www.adidas.com/us/women"),
    "adidas_m_cl":     ("adidas", "mens",   "www.adidas.com/us/men-clothing"),
    "adidas_w_cl":     ("adidas", "womens", "www.adidas.com/us/women-clothing"),
}


def cdx(url):
    q = ("http://web.archive.org/cdx/search/cdx?url="
         + urllib.parse.quote(url, safe="")
         + "&output=text&fl=timestamp,statuscode&collapse=timestamp:8&limit=3000")
    req = urllib.request.Request(q, headers={"User-Agent": "research-probe/1.0"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read().decode("utf-8", "replace")


def main():
    done = set()
    if os.path.exists(OUT):
        with open(OUT) as f:
            done = {row["label"] for row in csv.DictReader(f)}
    new_file = not os.path.exists(OUT)
    with open(OUT, "a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["label", "retailer", "gender", "url", "captures",
                        "n200", "months", "first", "last"])
        for label, (ret, gen, url) in CANDIDATES.items():
            if label in done:
                continue
            try:
                body = cdx(url)
            except Exception as e:
                print(f"{label}: CDX error {e}", flush=True)
                time.sleep(8)
                continue
            rows = [ln.split() for ln in body.splitlines() if ln.strip()]
            months = sorted({r[0][:6] for r in rows})
            n200 = sum(1 for r in rows if len(r) > 1 and r[1] == "200")
            w.writerow([label, ret, gen, url, len(rows), n200, len(months),
                        months[0] if months else "", months[-1] if months else ""])
            f.flush()
            print(f"{label:18s} caps={len(rows):4d} n200={n200:4d} "
                  f"months={len(months):3d} span={months[0] if months else '-'}"
                  f"->{months[-1] if months else '-'}", flush=True)
            time.sleep(3.0)
    print("probe complete")


if __name__ == "__main__":
    main()
