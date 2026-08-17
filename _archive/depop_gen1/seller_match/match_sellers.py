"""Match archived depop sellers to live profiles.

One headless browser session (passes bot check once), then in-page fetch()
against webapi shop endpoints for each seller. Verifies identity via the
stable numeric seller id extracted from the archived pages.
"""
import asyncio
import json
import random
import sys

from playwright.async_api import async_playwright
from playwright_stealth import Stealth

SELLERS_FILE = "sellers.json"
OUT = "match_results.json"


async def main(sample_n):
    rows = json.load(open(SELLERS_FILE))
    uniq = {}
    for r in rows:
        if r["username"]:
            key = r["username"]
            if key not in uniq:
                uniq[key] = {"username": r["username"],
                             "archived_id": r["seller_id"],
                             "capture": r["file"][:8]}
    sellers = sorted(uniq.values(), key=lambda s: s["capture"])
    if sample_n and sample_n < len(sellers):
        # stratify: spread across capture years
        step = len(sellers) / sample_n
        sellers = [sellers[int(i * step)] for i in range(sample_n)]
    print(f"testing {len(sellers)} sellers")

    results = []
    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(viewport={"width": 1440, "height": 900},
                                        locale="en-US")
        page = await ctx.new_page()
        # warm up: land on the site once so cookies/clearance exist
        await page.goto("https://www.depop.com/", wait_until="domcontentloaded",
                        timeout=45000)
        await page.wait_for_timeout(3000)

        for s in sellers:
            u = s["username"]
            js = """
            async (u) => {
              const out = {};
              for (const url of [
                `https://webapi.depop.com/api/v1/shop/${u}/`,
                `https://webapi.depop.com/api/v2/shop/${u}/`,
              ]) {
                try {
                  const r = await fetch(url, {headers: {accept: 'application/json'}});
                  out[url] = {status: r.status, body: r.status === 200 ? await r.json() : null};
                  if (r.status === 200) break;
                } catch (e) { out[url] = {error: String(e)}; }
              }
              return out;
            }
            """
            try:
                res = await page.evaluate(js, u)
            except Exception as e:
                res = {"error": str(e)}
            live = None
            for url, r in (res or {}).items():
                if isinstance(r, dict) and r.get("status") == 200 and r.get("body"):
                    live = r["body"]
                    break
            statuses = {url.split("/api/")[1].split("/")[0]: r.get("status")
                        for url, r in res.items() if isinstance(r, dict)}
            rec = {**s, "live": bool(live), "statuses": statuses}
            if live:
                rec["live_id"] = live.get("id")
                rec["id_match"] = (live.get("id") == s["archived_id"])
                rec["items_sold"] = live.get("items_sold") or live.get("itemsSold")
                rec["last_seen"] = live.get("last_seen") or live.get("lastSeen")
                rec["first_name"] = live.get("first_name")
            results.append(rec)
            flag = "LIVE" if live else "gone"
            extra = ""
            if live:
                extra = f" id_match={rec['id_match']} sold={rec.get('items_sold')} last_seen={rec.get('last_seen')}"
            print(f"  [{s['capture']}] {u}: {flag} {statuses}{extra}", flush=True)
            await page.wait_for_timeout(random.uniform(1500, 3000))

        await browser.close()

    json.dump(results, open(OUT, "w"), indent=1)
    live_n = sum(1 for r in results if r["live"])
    match_n = sum(1 for r in results if r.get("id_match"))
    print(f"\nlive: {live_n}/{len(results)}, id-verified: {match_n}")


asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
