"""Extract seller (username, numeric id) from each archived depop product page."""
import json
import os
import re
import sys

# One-shot. Its input (30k archived product pages, originally depop/pages/, then
# _archive/depop_gen1/pages/) was deleted from disk on 2026-08-17; the outputs
# sellers.json and id_date_pairs.json are what the harvest consumes. To re-run,
# re-crawl the pages via CDX into the path below (or override PAGES).
PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                     "_archive", "depop_gen1", "pages")

NEXT_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>',
    re.S,
)


def walk_for_seller(obj):
    """Find a dict that looks like a seller/user record with id+username."""
    hits = []
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if "username" in cur and "id" in cur:
                hits.append(cur)
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return hits


def extract(path):
    html = open(path, encoding="utf-8", errors="replace").read()
    m = NEXT_RE.search(html)
    if m:
        try:
            data = json.loads(m.group(1))
            hits = [h for h in walk_for_seller(data)
                    if h.get("username") and h.get("id")]
            if hits:
                # prefer the richest record (product.seller carries initials/itemsSold)
                hits.sort(key=lambda h: ("initials" in h or "itemsSold" in h,
                                         "picture" in h), reverse=True)
                best = hits[0]
                return best.get("username"), best.get("id"), "next_data"
        except json.JSONDecodeError:
            pass
    # 2025-era RSC payload: seller JSON is backslash-escaped inside script strings
    m = re.search(r'\\"seller\\":\{\\"id\\":(\d+),\\"username\\":\\"([A-Za-z0-9_.-]+)\\"', html)
    if m:
        return m.group(2), int(m.group(1)), "rsc"
    # regex fallbacks
    m = re.search(r'"seller":\{[^{]*?"id":(\d+)', html)
    sid = int(m.group(1)) if m else None
    m2 = re.search(r'"username":"([A-Za-z0-9_.-]+)"', html)
    uname = m2.group(1) if m2 else None
    if uname or sid:
        return uname, sid, "regex"
    return None, None, "none"


def main():
    rows = []
    for fn in sorted(os.listdir(PAGES)):
        if not fn.endswith(".html"):
            continue
        uname, sid, how = extract(os.path.join(PAGES, fn))
        rows.append({"file": fn, "username": uname, "seller_id": sid, "method": how})
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sellers.json")
    json.dump(rows, open(out, "w"), indent=1)
    ok = [r for r in rows if r["username"]]
    print(f"pages: {len(rows)}, with seller: {len(ok)}")
    uniq = {}
    for r in ok:
        uniq.setdefault((r["username"], r["seller_id"]), 0)
        uniq[(r["username"], r["seller_id"])] += 1
    print(f"unique sellers: {len(uniq)}")
    for (u, s), n in sorted(uniq.items(), key=lambda x: -x[1])[:15]:
        print(f"  {u} (id={s}) x{n}")
    misses = [r["file"] for r in rows if not r["username"]]
    print(f"misses: {len(misses)}")
    for f in misses[:10]:
        print("  MISS", f)


if __name__ == "__main__":
    main()
