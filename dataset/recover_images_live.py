#!/usr/bin/env python3
"""Recover retail images that Wayback + direct-CDN couldn't get, via the LIVE
product page (Playwright + stealth — the same wall-bypass the depop crawler
uses). The time-series signal already came from Wayback; this only backfills
the IMAGE for still-live products.

Input : out/retail_image_failures.jsonl (written by pull_images_fast.py —
        product_id, source, product_url, title)
Method: one stealth browser session; per product navigate to product_url
        (domcontentloaded — og:image is in the server-rendered <head>, no full
        render needed), read og:image / twitter:image / JSON-LD image, then
        download it (plain fetch of the image CDN first; in-page fetch as a
        fallback if the CDN is also walled). Save to the SAME path the main
        puller uses: images/retail/<source>/<sha1(item_key)[:16]>.jpg, then
        patch image_paths onto that product's row in cv_manifest.jsonl.

Honest limits: only STILL-LIVE products recover — a product from a 2020
capture is usually discontinued (live PDP 404) and stays imageless. That's
inherent (Wayback was its only hope and already failed), not a bug.

Protections: single browser, polite pacing, per-retailer block breaker
(consecutive 403/429 → cooloff → skip that retailer), STOP file, disk guard,
heartbeat status. Checkpoint: recovered/attempted logged to
out/recover_done.jsonl so reruns skip finished products.

Run:  python recover_images_live.py            (all flagged failures)
      python recover_images_live.py nike adidas (only these sources)
      LIMIT=30 python recover_images_live.py    (smoke test on 30)
"""

import asyncio
import hashlib
import json
import os
import re
import sys
import time

from playwright.async_api import async_playwright
from playwright_stealth import Stealth

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (IMG_DIR, OUT_DIR, check_disk, fetch,     # noqa: E402
                    status_write, stop_requested)

FAILURES = os.path.join(OUT_DIR, "retail_image_failures.jsonl")
MANIFEST = os.path.join(OUT_DIR, "cv_manifest.jsonl")
DONE = os.path.join(OUT_DIR, "recover_done.jsonl")
STATUS = "recover_status.txt"

LIMIT = int(os.environ.get("LIMIT", "0")) or None
PACE_MS = 1200
# a walled retailer (adidas/nike/tnf/lulu) can't be beaten by headless stealth,
# so discover it FAST and move on — short cooloffs, skip after 2 strikes.
BLOCK_COOLOFF = [5, 10]
MAX_RETAILER_STRIKES = 2          # consecutive blocks on ONE retailer → skip it
MIN_FREE_GB = 15

OG_JS = """() => {
  const pick = (sel, attr) => {
    const el = document.querySelector(sel);
    return el ? el.getAttribute(attr) : null;
  };
  let u = pick('meta[property="og:image"]', 'content')
       || pick('meta[name="og:image"]', 'content')
       || pick('meta[property="og:image:secure_url"]', 'content')
       || pick('meta[name="twitter:image"]', 'content');
  if (!u) {
    for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        const walk = (o) => {
          if (!o) return null;
          if (typeof o === 'string' && /\\.(jpe?g|png|webp)/i.test(o)) return o;
          if (Array.isArray(o)) { for (const x of o) { const r = walk(x); if (r) return r; } }
          else if (typeof o === 'object') {
            if (o.image) { const r = walk(o.image); if (r) return r; }
            for (const k in o) { const r = walk(o[k]); if (r) return r; }
          }
          return null;
        };
        u = walk(JSON.parse(s.textContent));
        if (u) break;
      } catch (e) {}
    }
  }
  return u;
}"""


def img_path(source, product_id):
    fn = hashlib.sha1(product_id.encode()).hexdigest()[:16] + ".jpg"
    return os.path.join(IMG_DIR, "retail", source, fn)


def load_done():
    done = set()
    if os.path.exists(DONE):
        for line in open(DONE):
            try:
                done.add(json.loads(line)["product_id"])
            except (ValueError, KeyError):
                pass
    return done


async def get_og_image(page, url):
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=25000)
    except Exception:
        return None, "nav_error"
    status = resp.status if resp else 0
    if status in (403, 429):
        return None, f"block_{status}"
    if status == 404 or status >= 500:
        return None, f"http_{status}"
    try:
        img = await page.evaluate(OG_JS)
    except Exception:
        img = None
    return (img, "ok") if img else (None, "no_og")


async def download(page, img_url, path):
    """CDN first (fast, usually open); in-page fetch as fallback (inherits the
    session that got past the wall)."""
    if img_url.startswith("//"):
        img_url = "https:" + img_url
    code, body, _ = fetch(img_url, deadline=20, retries=1, timeout=20)
    if not (code == 200 and body and len(body) > 2000):
        try:
            b64 = await page.evaluate(
                """async (u) => {
                  try {
                    const r = await fetch(u);
                    if (!r.ok) return null;
                    const buf = await r.arrayBuffer();
                    let s = ''; const a = new Uint8Array(buf);
                    for (let i = 0; i < a.length; i++) s += String.fromCharCode(a[i]);
                    return btoa(s);
                  } catch (e) { return null; }
                }""", img_url)
            import base64
            body = base64.b64decode(b64) if b64 else None
        except Exception:
            body = None
    if body and len(body) > 2000:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(body)
        return True
    return False


async def main():
    sources_filter = set(sys.argv[1:])
    if not os.path.exists(FAILURES):
        sys.exit(f"no {FAILURES} — run pull_images_fast.py retail first")
    fails = [json.loads(l) for l in open(FAILURES)]
    if sources_filter:
        fails = [f for f in fails if f["source"] in sources_filter]
    done = load_done()
    todo = [f for f in fails if f["product_id"] not in done and f.get("product_url")]
    if LIMIT:
        todo = todo[:LIMIT]
    print(f"{len(fails)} flagged, {len(done)} already tried, {len(todo)} to do"
          f"{' (LIMIT)' if LIMIT else ''}", flush=True)
    if not todo:
        return

    recovered = attempted = 0
    strikes = {}                       # per-retailer consecutive block count
    dead_retailers = set()
    done_fh = open(DONE, "a")

    async with Stealth().use_async(async_playwright()) as pw:
        browser = await pw.chromium.launch(headless=True)
        ctx = await browser.new_context(
            viewport={"width": 1440, "height": 900}, locale="en-US",
            user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36"))
        # kill heavy third-party junk to speed nav (keep the product's own hosts)
        await ctx.route(re.compile(r"(googletagmanager|google-analytics|"
                                   r"facebook|doubleclick|hotjar|transcend-cdn|"
                                   r"fonts\.googleapis|tiktok|snapchat)\."),
                        lambda r: r.abort())
        page = await ctx.new_page()

        for i, f in enumerate(todo, 1):
            if stop_requested():
                status_write(STATUS, f"STOPPED at {i}/{len(todo)}")
                break
            src = f["source"]
            if src in dead_retailers:
                done_fh.write(json.dumps({"product_id": f["product_id"],
                              "result": "retailer_skipped"}) + "\n")
                continue
            if i % 25 == 0:
                try:
                    free = check_disk(MIN_FREE_GB)
                except Exception as e:
                    status_write(STATUS, f"HALTED: {e}")
                    break
                status_write(STATUS, f"{i}/{len(todo)} recovered={recovered}"
                             f"/{attempted} (free={free:.0f}GB) src={src}")
            path = img_path(src, f["product_id"])
            if os.path.exists(path) and os.path.getsize(path) > 2000:
                done_fh.write(json.dumps({"product_id": f["product_id"],
                              "result": "already"}) + "\n")
                continue

            attempted += 1
            img, reason = await get_og_image(page, f["product_url"])
            await page.wait_for_timeout(PACE_MS)
            if reason.startswith("block_"):
                strikes[src] = strikes.get(src, 0) + 1
                # ALWAYS log (so reruns skip it), then decide on the retailer
                done_fh.write(json.dumps({"product_id": f["product_id"],
                              "result": reason}) + "\n")
                done_fh.flush()
                if strikes[src] >= MAX_RETAILER_STRIKES:
                    dead_retailers.add(src)
                    print(f"  {src}: hard-walled ({strikes[src]} blocks) → "
                          f"skipping retailer", flush=True)
                else:
                    await page.wait_for_timeout(
                        BLOCK_COOLOFF[min(strikes[src] - 1, 1)] * 1000)
                continue
            strikes[src] = 0
            ok = False
            if img:
                ok = await download(page, img, path)
            recovered += ok
            done_fh.write(json.dumps({"product_id": f["product_id"],
                          "result": "ok" if ok else reason,
                          "image_paths": [path] if ok else []}) + "\n")
            done_fh.flush()
            if i % 20 == 0:
                print(f"  {time.strftime('%H:%M:%S')} {i}/{len(todo)} "
                      f"recovered={recovered}/{attempted}", flush=True)
        await browser.close()

    print(f"DONE — recovered {recovered}/{attempted} "
          f"({100*recovered/max(1,attempted):.0f}%)", flush=True)
    status_write(STATUS, f"DONE recovered={recovered}/{attempted}")
    patch_manifest()


def patch_manifest():
    """Fold recovered image_paths into cv_manifest.jsonl by product_id."""
    if not os.path.exists(MANIFEST):
        return
    recovered = {}
    for line in open(DONE):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("image_paths"):
            recovered[r["product_id"]] = r["image_paths"]
    if not recovered:
        return
    rows, n = [], 0
    for line in open(MANIFEST):
        row = json.loads(line)
        if not row.get("image_paths") and row["product_id"] in recovered:
            row["image_paths"] = recovered[row["product_id"]]
            n += 1
        rows.append(row)
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, MANIFEST)
    print(f"patched {n} manifest rows with recovered images", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
