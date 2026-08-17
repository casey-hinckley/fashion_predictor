#!/usr/bin/env python3
"""Build url -> exact Wayback timestamp map for wb_queue.txt URLs.

One CDX prefix query per host (cheap, proven no-ban), collapse=urlkey,
statuscode 200 only. Output: out/wb_exact_ts.jsonl {"u": url, "ts": ts}.
URLs not resolved here keep the old approximate-timestamp fallback path.
"""
import json
import os
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.path.join(HERE, "out", "wb_queue.txt")
OUT = os.path.join(HERE, "out", "wb_exact_ts.jsonl")
UA = {"User-Agent": "research-probe/1.0"}

PREFIXES = [
    "lp2.hm.com/hmgoepprod",
    "image.hm.com/assets/",
    "assets.adidas.com/images/",
    "img.abercrombie.com/is/image/anf/",
    "img.hollisterco.com/is/image/anf/",
    "static.zara.net/",
    "static.nike.com/",
    "s7d2.scene7.com/is/image/aeo/",
    "scene7.zumiez.com/",
]


def main():
    want = {ln.strip() for ln in open(QUEUE) if ln.strip()}
    found = {}
    for pfx in PREFIXES:
        if not any(pfx.split("/")[0] in u for u in want):
            continue
        q = ("http://web.archive.org/cdx/search/cdx?url="
             + urllib.parse.quote(pfx, safe="")
             + "&matchType=prefix&output=text&fl=original,timestamp"
             + "&filter=statuscode:200&collapse=urlkey&limit=900000")
        t0 = time.time()
        try:
            req = urllib.request.Request(q, headers=UA)
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read().decode("utf-8", "replace")
        except Exception as e:
            print(f"{pfx}: FAIL {e}", flush=True)
            time.sleep(10)
            continue
        n = 0
        for ln in body.splitlines():
            parts = ln.rsplit(" ", 1)
            if len(parts) != 2:
                continue
            orig, ts = parts
            if orig in want and orig not in found:
                found[orig] = ts
                n += 1
        print(f"{pfx}: {n} matched in {time.time()-t0:.0f}s "
              f"(total {len(found)}/{len(want)})", flush=True)
        time.sleep(5)
    with open(OUT, "w") as f:
        for u, ts in found.items():
            f.write(json.dumps({"u": u, "ts": ts}) + "\n")
    print(f"wrote {len(found)} exact timestamps -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
