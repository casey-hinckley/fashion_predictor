#!/usr/bin/env python3
"""Check Common Crawl coverage for URLs Wayback doesn't have (URBN bestsellers).

CC has no unified index: each monthly crawl (CC-MAIN-YYYY-WW) has its own CDX
endpoint. This enumerates collections from collinfo.json and queries each one
per target URL. Includes nike mens-best as a POSITIVE CONTROL: if CC has Nike
but zero URBN, URBN is robots-blocked/unseeded (real zero); if CC has neither,
suspect the method before the archive.

Output: cc_probe_results.csv (per-collection hits) + per-URL summary.
Each hit row includes WARC filename/offset/length -> fetch the actual HTML with:
  curl -s -r {offset}-{offset+length-1} https://data.commoncrawl.org/{filename} \
    | gunzip | less        (it's a gzip member at that byte range)

Run: python cc_probe.py            (default URBN + control targets)
     python cc_probe.py urls.txt   (custom, one URL per line)
Note: index.commoncrawl.org throws 503s routinely — retries are load-bearing.
~90 collections x N urls at ~1.5s each: expect 10-25 min for defaults.
"""

import csv
import sys
import time
from datetime import datetime

import requests

HEADERS = {"User-Agent": "research-probe/1.0"}
TIMEOUT = 30
DELAY = 1.5
COLLINFO = "https://index.commoncrawl.org/collinfo.json"
FROM_YEAR = 2019          # skip collections older than the Depop window

TARGETS = [
    ("uo_womens_best", "urbanoutfitters.com/womens-best-sellers"),
    ("uo_mens_best", "urbanoutfitters.com/mens-bestsellers"),
    ("fp_best", "freepeople.com/best-sellers"),
    ("anthro_best", "anthropologie.com/best-sellers"),
    ("CONTROL_nike_mens_best", "nike.com/w/mens-best-76m50znik1"),
]


def get_json(url, retries=4):
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.text
            if r.status_code == 404:      # valid response: URL not in this crawl
                return "NOT_FOUND"
            time.sleep(DELAY * (2 ** attempt))
        except requests.RequestException:
            time.sleep(DELAY * (2 ** attempt))
    return None


def collections():
    raw = get_json(COLLINFO)
    if not raw or raw == "NOT_FOUND":
        sys.exit("could not fetch collinfo.json")
    import json
    cols = json.loads(raw)
    keep = []
    for c in cols:
        cid = c["id"]                     # CC-MAIN-YYYY-WW
        year = int(cid.split("-")[2])
        if year >= FROM_YEAR:
            keep.append((cid, c["cdx-api"]))
    return sorted(keep)                   # oldest first


def query(cdx_api, url):
    """Return list of hit dicts (status 200 only), [] if none, None if failed."""
    import json
    q = f"{cdx_api}?url={url}&output=json&limit=20"
    raw = get_json(q)
    time.sleep(DELAY)
    if raw is None:
        return None
    if raw == "NOT_FOUND" or not raw.strip():
        return []
    hits = []
    for line in raw.strip().split("\n"):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("status") == "200":
            hits.append(rec)
    return hits


def main():
    if len(sys.argv) > 1:
        targets = []
        with open(sys.argv[1]) as f:
            for ln in f:
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    targets.append((ln.replace("/", "_")[:40], ln))
    else:
        targets = TARGETS

    cols = collections()
    print(f"{len(cols)} collections since {FROM_YEAR}, {len(targets)} urls\n")

    rows, summary = [], {label: {"hits": 0, "cols": 0, "first": "", "last": "",
                                 "failed": 0} for label, _ in targets}
    for cid, api in cols:
        for label, url in targets:
            hits = query(api, url)
            if hits is None:
                summary[label]["failed"] += 1
                continue
            if not hits:
                continue
            s = summary[label]
            s["hits"] += len(hits)
            s["cols"] += 1
            ts = sorted(h["timestamp"] for h in hits)
            s["first"] = min(filter(None, [s["first"], ts[0]])) if s["first"] else ts[0]
            s["last"] = max(s["last"], ts[-1])
            for h in hits:
                rows.append({"label": label, "collection": cid,
                             "timestamp": h["timestamp"], "url": h.get("url", url),
                             "digest": h.get("digest", ""),
                             "warc": h.get("filename", ""),
                             "offset": h.get("offset", ""),
                             "length": h.get("length", "")})
            print(f'  HIT {cid} {label}: {len(hits)}')

    with open("cc_probe_results.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["label", "collection", "timestamp",
                                           "url", "digest", "warc", "offset",
                                           "length"])
        w.writeheader()
        w.writerows(rows)

    print("\n=== per-URL summary ===")
    for label, s in summary.items():
        print(f'{label:<28} captures={s["hits"]:<4} collections={s["cols"]:<4} '
              f'span={s["first"][:8]}-{s["last"][:8] if s["last"] else ""}  '
              f'(failed queries: {s["failed"]})')
    print("\nwritten: cc_probe_results.csv")
    print("fetch any hit's HTML: curl -s -r OFFSET-(OFFSET+LENGTH-1) "
          "https://data.commoncrawl.org/WARC | gunzip")


if __name__ == "__main__":
    main()