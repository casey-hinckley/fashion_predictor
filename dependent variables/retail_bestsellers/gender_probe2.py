#!/usr/bin/env python3
"""CDX density probe v2 for mens/womens 'featured'-sorted shop pages.

Appends to gender_probe_results.csv (checkpointed by label — safe to re-run).
Adds: retries with backoff, longer timeout, expanded candidates, and
wildcard DISCOVERY queries (written to gender_probe_discovery.txt) to find
real archived paths for retailers whose guessed URLs came back empty.
NOTE: totals counted WITHOUT statuscode filter — blocked-but-stored (403/-)
captures still matter.
"""
import csv
import os
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "gender_probe_results.csv")
DISC = os.path.join(HERE, "gender_probe_discovery.txt")
STATUS = os.path.join(HERE, "gender_probe_status.txt")

CANDIDATES = {
    # label: (retailer, gender, url)
    # -- retries of timed-out labels from v1 run --
    "anf_w_shop":      ("abercrombie", "womens", "abercrombie.com/shop/us/womens"),
    "hco_w_girls":     ("hollister", "womens", "www.hollisterco.com/shop/us/girls"),
    "ae_m_c":          ("ae", "mens",   "www.ae.com/us/en/c/mens/cat90012"),
    "ae_m_c2":         ("ae", "mens",   "www.ae.com/us/en/c/men/cat90012"),
    "zumiez_m":        ("zumiez", "mens",   "www.zumiez.com/mens.html"),
    "zumiez_m2":       ("zumiez", "mens",   "www.zumiez.com/mens"),
    "zumiez_w2":       ("zumiez", "womens", "www.zumiez.com/womens"),
    # -- hollister post-2022 alternates (guys page span ends 202210) --
    "hco_m_guys2":     ("hollister", "mens",   "hollisterco.com/shop/us/guys"),
    "hco_m_mens":      ("hollister", "mens",   "www.hollisterco.com/shop/us/mens"),
    "hco_w_womens":    ("hollister", "womens", "www.hollisterco.com/shop/us/womens"),
    # -- unprobed retailers --
    "aero_m":          ("aeropostale", "mens",   "www.aeropostale.com/mens/"),
    "aero_w":          ("aeropostale", "womens", "www.aeropostale.com/womens/"),
    "aero_m2":         ("aeropostale", "mens",   "www.aeropostale.com/guys/"),
    "aero_w2":         ("aeropostale", "womens", "www.aeropostale.com/girls/"),
    "aero_m3":         ("aeropostale", "mens",   "www.aeropostale.com/mens"),
    "aero_w3":         ("aeropostale", "womens", "www.aeropostale.com/womens"),
    "hm_m_viewall":    ("hm", "mens",   "www2.hm.com/en_us/men/products/view-all.html"),
    "hm_w_viewall":    ("hm", "womens", "www2.hm.com/en_us/ladies/shop-by-product/view-all.html"),
    "hm_w_viewall2":   ("hm", "womens", "www2.hm.com/en_us/ladies/products/view-all.html"),
    "hm_m_new":        ("hm", "mens",   "www.hm.com/en_us/men/products/view-all.html"),
    "hm_w_new":        ("hm", "womens", "www.hm.com/en_us/ladies/shop-by-product/view-all.html"),
    "zara_m":          ("zara", "mens",   "www.zara.com/us/en/man-all-products-l7465.html"),
    "zara_w":          ("zara", "womens", "www.zara.com/us/en/woman-all-products-l1180.html"),
    "fp_w_clothes":    ("freepeople", "womens", "www.freepeople.com/womens-clothes/"),
    "fp_w_clothes2":   ("freepeople", "womens", "www.freepeople.com/clothes/"),
    "nike_m_clothing": ("nike", "mens",   "www.nike.com/w/mens-clothing-6ymx6znik1"),
    "nike_w_clothing": ("nike", "womens", "www.nike.com/w/womens-clothing-6ymx6z5e1x6"),
    "nike_m_land":     ("nike", "mens",   "www.nike.com/men"),
    "nike_w_land":     ("nike", "womens", "www.nike.com/women"),
    "adidas_m":        ("adidas", "mens",   "www.adidas.com/us/men"),
    "adidas_w":        ("adidas", "womens", "www.adidas.com/us/women"),
    "adidas_m_cl":     ("adidas", "mens",   "www.adidas.com/us/men-clothing"),
    "adidas_w_cl":     ("adidas", "womens", "www.adidas.com/us/women-clothing"),
}

# Wildcard discovery: find what paths ARE archived where guesses failed.
DISCOVERY = {
    "ae_c_men":     "www.ae.com/us/en/c/men*",
    "ae_c_women":   "www.ae.com/us/en/c/women*",
    "ae_old":       "www.ae.com/men*",
    "ae_old_w":     "www.ae.com/women*",
    "zara_man":     "www.zara.com/us/en/man-*",
    "zara_woman":   "www.zara.com/us/en/woman-*",
    "nike_w_mens":  "www.nike.com/w/mens-clothing*",
    "nike_w_wmns":  "www.nike.com/w/womens-clothing*",
    "aero_root":    "www.aeropostale.com/*",
    "hco_shop":     "www.hollisterco.com/shop/us/*",
}


def fetch(q, timeout=60, tries=3):
    req = urllib.request.Request(q, headers={"User-Agent": "research-probe/1.0"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(10 * (i + 1))


def cdx(url):
    q = ("http://web.archive.org/cdx/search/cdx?url="
         + urllib.parse.quote(url, safe="")
         + "&output=text&fl=timestamp,statuscode&collapse=timestamp:8&limit=3000")
    return fetch(q)


def cdx_discover(pattern):
    q = ("http://web.archive.org/cdx/search/cdx?url="
         + urllib.parse.quote(pattern, safe="")
         + "&matchType=prefix&output=text&fl=urlkey,timestamp,original"
         + "&collapse=urlkey&limit=200")
    return fetch(q)


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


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
        todo = [x for x in CANDIDATES if x not in done]
        for i, label in enumerate(todo):
            ret, gen, url = CANDIDATES[label]
            status(f"candidates {i+1}/{len(todo)}: {label}")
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

    disc_done = set()
    if os.path.exists(DISC):
        with open(DISC) as f:
            disc_done = {ln.split("\t")[0] for ln in f if "\t" in ln}
    with open(DISC, "a") as f:
        todo = [k for k in DISCOVERY if k not in disc_done]
        for i, (key, pattern) in enumerate((k, DISCOVERY[k]) for k in todo):
            status(f"discovery {i+1}/{len(todo)}: {key}")
            try:
                body = cdx_discover(pattern)
            except Exception as e:
                print(f"disc {key}: CDX error {e}", flush=True)
                time.sleep(8)
                continue
            n = 0
            for ln in body.splitlines():
                if ln.strip():
                    f.write(f"{key}\t{ln}\n")
                    n += 1
            f.flush()
            print(f"disc {key}: {n} urlkeys", flush=True)
            time.sleep(3.0)
    status("DONE")
    print("probe complete", flush=True)


if __name__ == "__main__":
    main()
