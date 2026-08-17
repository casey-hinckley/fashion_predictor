#!/usr/bin/env python3
"""Era sampler for mens/womens featured-page parser development (v1 revival).

For each (label, url) below, fetches the nearest archived capture to fixed
target timestamps (one per half-year 2021-2026 + 2 earlier anchors), saving
raw HTML (id_) to gender_capture_samples/<label>_<target>.html. Gunzips
payloads that arrive as raw gzip. Checkpointed by file existence; heartbeat
in fetch_gender_samples_status.txt. Uses /web/ endpoint only (no CDX), so it
can run alongside the CDX probe.
"""
import gzip
import os
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "gender_capture_samples")
STATUS = os.path.join(HERE, "fetch_gender_samples_status.txt")
DELAY = 5.0
MAX_BODY = 4_000_000

# label -> url  (labels match gender_probe naming: <retailer>_<m|w>)
# round 2: corrected/discovered URLs (2026-08-11)
PAGES = {
    "anf_m":    "https://www.abercrombie.com/shop/us/mens",
    "anf_w":    "https://www.abercrombie.com/shop/us/womens",
    "hco_m":    "https://www.hollisterco.com/shop/us/guys",
    "hco_w":    "https://www.hollisterco.com/shop/us/girls",
    "hco_m2":   "https://www.hollisterco.com/shop/us/mens",
    "hco_w2":   "https://www.hollisterco.com/shop/us/womens",
    "ae_m_f":   "https://www.ae.com/us/en/c/men/1hnv8q2Z1266xyj-filtered",
    "ae_w_f":   "https://www.ae.com/us/en/c/women/11gj7jfZ1266xyj-filtered",
    "zumiez_m": "https://www.zumiez.com/mens.html",
    "zumiez_w": "https://www.zumiez.com/womens.html",
    "zumiez_m2": "https://www.zumiez.com/mens",
    "zumiez_w2": "https://www.zumiez.com/womens",
    "aero_m_old": "https://www.aeropostale.com/guys-clothing/bottoms/jeans/family.jsp",
    "aero_w_old": "https://www.aeropostale.com/girls-clothing/bottoms/jeans/family.jsp",
    "hm_m":     "https://www2.hm.com/en_us/men/products/view-all.html",
    "hm_w":     "https://www2.hm.com/en_us/ladies/shop-by-product/view-all.html",
    "zara_m":   "https://www.zara.com/us/en/man-all-products-l7465.html",
    "zara_w_ni": "https://www.zara.com/us/en/woman-new-in-l1180.html",
    "fp_w":     "https://www.freepeople.com/womens-clothes/",
    "fp_w2":    "https://www.freepeople.com/clothes/",
    "nike_m":   "https://www.nike.com/w/mens-clothing-6ymx6znik1",
    "nike_w":   "https://www.nike.com/w/womens-clothing-5e1x6z6ymx6",
    "adidas_m": "https://www.adidas.com/us/men-clothing",
    "adidas_w": "https://www.adidas.com/us/women-clothing",
}

TARGETS = ["20180615", "20200615",
           "20210615", "20220115", "20220715", "20230115", "20230715",
           "20240115", "20240715", "20250115", "20250715", "20260115",
           "20260601"]


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "research-probe/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(MAX_BODY)
        final = r.geturl()
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except Exception:
            pass
    return body, final


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    jobs = [(lb, t) for lb in PAGES for t in TARGETS]
    todo = [(lb, t) for lb, t in jobs
            if not os.path.exists(os.path.join(OUT_DIR, f"{lb}_{t[:6]}.html"))
            and not os.path.exists(os.path.join(OUT_DIR, f"{lb}_{t[:6]}.miss"))]
    print(f"{len(todo)}/{len(jobs)} samples to fetch", flush=True)
    for i, (lb, t) in enumerate(todo, 1):
        status(f"{i}/{len(todo)} {lb}@{t}")
        out = os.path.join(OUT_DIR, f"{lb}_{t[:6]}.html")
        wb = f"http://web.archive.org/web/{t}id_/{PAGES[lb]}"
        try:
            body, final = fetch(wb)
        except Exception as e:
            print(f"{lb}@{t}: FAIL {e}", flush=True)
            open(os.path.join(OUT_DIR, f"{lb}_{t[:6]}.miss"), "w").write(str(e))
            time.sleep(DELAY)
            continue
        # actual capture ts is embedded in the final URL after redirect
        actual = ""
        parts = final.split("/web/")
        if len(parts) > 1:
            actual = parts[1].split("/")[0].replace("id_", "")
        with open(out, "wb") as f:
            f.write(body)
        with open(os.path.join(OUT_DIR, "actual_ts.tsv"), "a") as f:
            f.write(f"{lb}\t{t}\t{actual}\t{len(body)}\n")
        print(f"{lb}@{t}: {len(body)//1024}KB actual={actual}", flush=True)
        time.sleep(DELAY)
    status("DONE")
    print("sampling complete", flush=True)


if __name__ == "__main__":
    main()
