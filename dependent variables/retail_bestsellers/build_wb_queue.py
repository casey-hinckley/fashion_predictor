#!/usr/bin/env python3
"""Intersect failed image URLs with the CDX archived-image inventory and
write out/wb_queue.txt — only URLs Wayback provably archived (statuscode
200), so the fallback fetch loop wastes nothing on 404s.

Identifier matching per host family (canonicalization differs between our
URLs and CDX 'original' forms):
  KIC hosts (anf/hollister scene7 + vanity):  kic_<digits-dashes>[_faceout]
  lp2.hm.com:   source[/xx/yy/<sha>.jpg] sha
  everything else: lowercased path, query stripped
Hosts absent from the inventory (small sets) are kept in the queue whole.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
MAP = os.path.join(HERE, "out", "gender_images_map.jsonl")
INV = os.path.join(HERE, "out", "wb_image_inventory.txt")
OUT = os.path.join(HERE, "out", "wb_queue.txt")

KIC_RE = re.compile(r'(kic_[0-9-]+(?:_[a-z0-9]+)?)', re.I)
HM_RE = re.compile(r'source\[/?([0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{20,}\.jpg)\]', re.I)
# Only hosts whose inventory pull completed WITHOUT truncation may be used
# as skip-evidence; truncated hosts are fetched whole (absence proves nothing).
INV_HOSTS = ("anf.scene7.com", "abercrombie.com", "hollisterco.com",
             "lp2.hm.com", "www2.hm.com")


def key_for(url):
    low = url.lower()
    m = KIC_RE.search(low)
    if ("scene7.com/is/image/anf" in low or "abercrombie.com" in low
            or "hollisterco.com" in low) and m:
        return "kic:" + m.group(1).split("_")[1]      # style code, faceout-agnostic
    if "lp2.hm.com" in low:
        m = HM_RE.search(low)
        if m:
            return "hm:" + m.group(1)
    return "p:" + re.sub(r'^https?://', "", low).split("?")[0]


def main():
    inv = set()
    for ln in open(INV):
        inv.add(key_for(ln.strip()))
    print(f"inventory keys: {len(inv)}")
    state = {}
    for ln in open(MAP):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        state[r["u"]] = r
    failed = [(u, r["r"]) for u, r in state.items() if not r["ok"]]
    # rank-cap: an image is worth fetching only if it sits in the top
    # RANK_CAP of some wall (source, month) — shares don't need the tail.
    RANK_CAP = 45
    best_rank = {}
    products = os.path.join(HERE, "out", "gender_walls_products.jsonl")
    for ln in open(products):
        try:
            p = json.loads(ln)
        except ValueError:
            continue
        u = p.get("image_url") or ""
        if not u:
            continue
        key = (p["source"], (p.get("capture_ts") or "")[:6])
        rank = p.get("rank") or 9999
        cur = best_rank.get(u)
        if cur is None or rank < cur:
            best_rank[u] = rank
    keep, skip_inv, skip_rank = [], 0, 0
    for u, retailer in failed:
        # Abercrombie: recover EVERYTHING archived (no rank cap) — 2026-08-12
        if retailer != "abercrombie" and best_rank.get(u, 9999) > RANK_CAP:
            skip_rank += 1
            continue
        low = u.lower()
        if not any(h in low for h in INV_HOSTS):
            keep.append(u)                  # no inventory for host — try it
        elif key_for(u) in inv:
            keep.append(u)
        else:
            skip_inv += 1
    with open(OUT, "w") as f:
        for u in keep:
            f.write(u + "\n")
    print(f"failed={len(failed)}  keep={len(keep)}  "
          f"skip_not_archived={skip_inv}  skip_rank>{RANK_CAP}={skip_rank}")


if __name__ == "__main__":
    main()
