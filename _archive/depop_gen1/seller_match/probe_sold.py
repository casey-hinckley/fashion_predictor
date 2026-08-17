"""Probe sold-catalog pagination + product-detail dates for one seller."""
import asyncio
import json
import sys

from playwright.async_api import async_playwright
from playwright_stealth import Stealth

USERNAME = sys.argv[1] if len(sys.argv) > 1 else "jasmine_eye_jewels"
PAGES = int(sys.argv[2]) if len(sys.argv) > 2 else 3


async def main():
    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(viewport={"width": 1440, "height": 900},
                                        locale="en-US")
        page = await ctx.new_page()
        # transcend's airgap.js wraps window.fetch and blocks unconsented calls
        await ctx.route("**/transcend-cdn.com/**", lambda route: route.abort())
        await page.goto("https://www.depop.com/", wait_until="domcontentloaded",
                        timeout=45000)
        await page.wait_for_timeout(2500)

        shop = await page.evaluate(
            "async (u) => (await fetch(`https://webapi.depop.com/api/v1/shop/${u}/`,"
            "{headers:{accept:'application/json'}})).json()", USERNAME)
        sid = shop["id"]
        print(f"shop id={sid} sold={shop.get('items_sold')}")

        # paginate sold catalog
        all_prods, offset = [], ""
        for i in range(PAGES):
            d = await page.evaluate(
                """async ([sid, off]) => {
                  const r = await fetch(`https://webapi.depop.com/api/v2/shop/${sid}/filteredProducts/sold/?lang=en&offset_id=${off}&limit=200`,
                    {headers:{accept:'application/json'}});
                  return {status: r.status, body: r.status===200 ? await r.json() : await r.text()};
                }""", [sid, offset])
            if d["status"] != 200:
                print("sold page fetch failed:", d["status"], str(d["body"])[:200])
                break
            body = d["body"]
            prods = body.get("products", [])
            all_prods.extend(prods)
            meta = body.get("meta", {})
            print(f"  page {i}: {len(prods)} products, end={meta.get('end')}, next offset={meta.get('last_offset_id')}")
            offset = meta.get("last_offset_id") or ""
            if meta.get("end"):
                break
            await page.wait_for_timeout(1200)

        print(f"total sold products fetched: {len(all_prods)}")
        ids = [p["id"] for p in all_prods]
        if ids:
            print(f"product id range: {min(ids)} .. {max(ids)}")

        # product detail for a few: oldest, middle, newest
        sample = []
        if all_prods:
            sp = sorted(all_prods, key=lambda x: x["id"])
            sample = [sp[0], sp[len(sp)//2], sp[-1]]
        for prod in sample:
            slug = prod["slug"]
            d = await page.evaluate(
                """async (slug) => {
                  const out = {};
                  for (const url of [
                    `https://webapi.depop.com/api/v2/product/${slug}/`,
                    `https://webapi.depop.com/api/v3/product/${slug}/`,
                    `https://webapi.depop.com/presentation/api/v2/product/${slug}/`,
                  ]) {
                    try {
                      const r = await fetch(url, {headers:{accept:'application/json'}});
                      out[url] = {status: r.status, body: r.status===200 ? await r.json() : null};
                      if (r.status===200) break;
                    } catch (e) { out[url] = {status: 'ERR', error: String(e)}; }
                  }
                  return out;
                }""", slug)
            for url, r in d.items():
                if r.get("status") == 200 and r.get("body"):
                    b = r["body"]
                    datefields = {k: v for k, v in b.items()
                                  if any(t in k.lower() for t in ("date", "time", "_at", "created"))}
                    print(f"  {slug[:50]}: id={b.get('id')} dates={datefields}")
                    break
            else:
                print(f"  {slug[:50]}: detail fetch failed {[ (u.split('api/')[1][:2], r.get('status')) for u,r in d.items() ]}")
            await page.wait_for_timeout(1200)

        json.dump(all_prods, open(f"sold_{USERNAME}.json", "w"), indent=1)
        await browser.close()


asyncio.run(main())
