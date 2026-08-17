"""
stockx_scraper.py

Scrapes StockX apparel: trending product list + full price history per product.

Two phases run in one browser session:
  Phase 1 — Navigate apparel category, intercept browse GraphQL to collect
             product URL keys (no DOM slug guessing).
  Phase 2 — For each URL key, navigate to the product page, scroll to the
             price chart, and capture:
               • salesChart.series[]  — timestamped sale prices
               • market.state         — current lowest ask / highest bid
               • market.statistics    — annual & 90-day stats, volatility
               • media.imageUrl       — high-res product image

Anti-bot strategy:
  • playwright-stealth hides automation signals
  • Cookie persistence across runs (stockx_cookies.json) — avoids fresh fingerprint
  • Browser warm-up (home page + scroll) before touching category/products
  • Human-like random delays between all actions and between products
  • Explicit scroll-to-chart to trigger lazy-loaded salesChart GraphQL query

Output:
  stockx_products.json   — one record per product with nested price_history
  stockx_products.csv    — flat summary (no history array)
  stockx_images/<id>.jpg — downloaded product images

Usage:
    python stockx_scraper.py --debug air-jordan-5-retro-black-university-blue-2026
    python stockx_scraper.py
"""

import argparse
import asyncio
import csv
import json
import os
import random
import re
import sys
from datetime import datetime, UTC
from pathlib import Path

import httpx
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

# ── Config ────────────────────────────────────────────────────────────────────

APPAREL_URL    = "https://stockx.com/category/apparel"
MAX_PRODUCTS   = 30
OUTPUT_DIR     = Path("stockx_images")
OUTPUT_JSON    = "stockx_products.json"
OUTPUT_CSV     = "stockx_products.csv"
COOKIE_FILE    = "stockx_cookies.json"
GRAPHQL_URL    = "https://stockx.com/api/graphql"

STEALTH        = Stealth()

# Product categories that are NOT apparel/clothing — skip these URL keys
_NON_APPAREL_CATEGORIES = {"sneakers", "shoes", "electronics", "collectibles", "trading-cards"}

# Non-product path prefixes to reject during DOM scraping
_SKIP_PREFIXES = (
    "category/", "brands/", "how-it-works", "about", "help",
    "sell", "buy", "login", "signup", "account", "news",
    "deals", "most-active", "trending", "search", "collections",
)


def _looks_like_product_slug(slug: str) -> bool:
    """
    StockX product slugs look like 'nike-air-force-1-low-white-2024'.
    Reject nav links, category names, and other junk.
    """
    if not slug or "/" in slug or "?" in slug or "#" in slug:
        return False
    if any(slug.startswith(p) for p in _SKIP_PREFIXES):
        return False
    parts = slug.split("-")
    return len(parts) >= 3 and len(slug) >= 15


# ── Anti-bot helpers ──────────────────────────────────────────────────────────

async def _delay(min_s=1.5, max_s=4.0):
    await asyncio.sleep(random.uniform(min_s, max_s))


async def _human_scroll(page, total_px=6000, steps=6):
    """Scroll down in irregular increments to look human."""
    for _ in range(steps):
        delta = total_px // steps + random.randint(-300, 300)
        await page.mouse.wheel(0, max(200, delta))
        await asyncio.sleep(random.uniform(0.6, 2.2))


async def _accept_cookies(page):
    """Dismiss cookie/consent dialogs if present."""
    selectors = [
        "text=Accept All Cookies",
        "text=Accept All",
        "button[id*='accept']",
        "button[class*='accept']",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=2000):
                await btn.click()
                await _delay(0.8, 1.5)
                return
        except Exception:
            pass


async def _warmup(page):
    """
    Visit the StockX home page before scraping to establish a believable
    browser session.  Mimics landing on the site organically.
    """
    print("  Warming up browser on home page...")
    await page.goto("https://stockx.com", wait_until="domcontentloaded", timeout=30000)
    await _delay(3, 6)
    await _accept_cookies(page)
    await _human_scroll(page, total_px=2500, steps=4)
    await _delay(2, 4)


# ── Cookie persistence ────────────────────────────────────────────────────────

async def _save_cookies(context):
    cookies = await context.cookies()
    with open(COOKIE_FILE, "w") as f:
        json.dump(cookies, f, indent=2)


async def _load_cookies(context):
    if Path(COOKIE_FILE).exists():
        with open(COOKIE_FILE) as f:
            cookies = json.load(f)
        await context.add_cookies(cookies)
        print(f"  Loaded {len(cookies)} cookies from {COOKIE_FILE}")


# ── Misc helpers ──────────────────────────────────────────────────────────────

def _proxy():
    server = os.environ.get("STOCKX_PROXY")
    if not server:
        return None
    return {
        "server": server,
        "username": os.environ.get("STOCKX_PROXY_USER"),
        "password": os.environ.get("STOCKX_PROXY_PASS"),
    }


def _ua():
    return (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )


def _image_url(raw: str | None) -> str | None:
    if not raw:
        return None
    url = re.sub(r"fm=webp", "fm=jpg", raw)
    url = re.sub(r"w=\d+", "w=700", url)
    url = re.sub(r"h=\d+", "h=700", url)
    return url


# ── Response parsers ──────────────────────────────────────────────────────────

def _gql_data(resp_body: dict) -> dict:
    """
    StockX GraphQL responses use either:
      {"data": {"data": {<operation>: ...}}}   (product pages)
      {"data": {<operation>: ...}}             (browse / category)
    Try both.
    """
    outer = resp_body.get("data", {})
    if not isinstance(outer, dict):
        return {}
    # Standard GraphQL: {"data": {"product": ...}} stored as {"data": {"data": {"product": ...}}}
    inner = outer.get("data")
    if isinstance(inner, dict):
        return inner
    return outer


def _parse_browse_response(resp_body: dict) -> list[str]:
    """Extract urlKey values from a StockX browse GraphQL response."""
    data = _gql_data(resp_body)
    browse = data.get("browse", {})
    if not isinstance(browse, dict):
        return []
    edges = browse.get("results", {}).get("edges", [])
    keys = []
    for edge in edges:
        node = edge.get("node", {})
        if not isinstance(node, dict):
            continue
        category = (node.get("productCategory") or "").lower()
        if category in _NON_APPAREL_CATEGORIES:
            continue
        uk = node.get("urlKey")
        if uk:
            keys.append(uk)
    return keys


def _parse_product_page(responses: list[dict], url_key: str) -> dict:
    """Merge all GraphQL responses from one product page into a single record."""
    record: dict = {
        "url_key": url_key,
        "url": f"https://stockx.com/{url_key}",
        "scraped_at": datetime.now(UTC).isoformat(),
        "id": None,
        "title": None,
        "product_category": None,
        "image_url": None,
        "lowest_ask": None,
        "highest_bid": None,
        "annual_low": None,
        "annual_high": None,
        "avg_price_90d": None,
        "sales_count_90d": None,
        "volatility": None,
        "price_premium": None,
        "price_history": [],
    }

    for resp in responses:
        data = _gql_data(resp)
        product = data.get("product")
        if not isinstance(product, dict):
            continue

        if product.get("id") and not record["id"]:
            record["id"] = product["id"]
        if product.get("title") and not record["title"]:
            record["title"] = product["title"]
        if product.get("urlKey"):
            record["url_key"] = product["urlKey"]
        if product.get("productCategory") and not record["product_category"]:
            record["product_category"] = product["productCategory"]

        media = product.get("media", {})
        if isinstance(media, dict) and media.get("imageUrl") and not record["image_url"]:
            record["image_url"] = _image_url(media["imageUrl"])

        market = product.get("market", {})
        if isinstance(market, dict):
            state = market.get("state", {})
            if isinstance(state, dict):
                ask = state.get("lowestAsk", {})
                if isinstance(ask, dict) and ask.get("amount") and not record["lowest_ask"]:
                    record["lowest_ask"] = ask["amount"]
                bid = state.get("highestBid", {})
                if isinstance(bid, dict) and bid.get("amount") and not record["highest_bid"]:
                    record["highest_bid"] = bid["amount"]

            stats = market.get("statistics", {})
            if isinstance(stats, dict):
                annual = stats.get("annual", {})
                if annual.get("annualLow") and not record["annual_low"]:
                    record["annual_low"] = annual["annualLow"]
                if annual.get("annualHigh") and not record["annual_high"]:
                    record["annual_high"] = annual["annualHigh"]
                d90 = stats.get("last90Days", {})
                if d90.get("averagePrice") and not record["avg_price_90d"]:
                    record["avg_price_90d"] = d90["averagePrice"]
                if d90.get("salesCount") and not record["sales_count_90d"]:
                    record["sales_count_90d"] = d90["salesCount"]

            info = market.get("salesInformation", {})
            if isinstance(info, dict):
                if info.get("volatility") is not None and record["volatility"] is None:
                    record["volatility"] = info["volatility"]
                if info.get("pricePremium") is not None and record["price_premium"] is None:
                    record["price_premium"] = info["pricePremium"]

        chart = product.get("salesChart", {})
        if isinstance(chart, dict) and chart.get("series") and not record["price_history"]:
            record["price_history"] = [
                {"timestamp": pt["xValue"], "price": pt["yValue"]}
                for pt in chart["series"]
                if pt.get("yValue")
            ]

    return record


# ── Browser factory ───────────────────────────────────────────────────────────

async def _make_browser(p, proxy):
    browser = await p.chromium.launch(
        headless=False,
        proxy=proxy,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
        ],
    )
    context = await browser.new_context(
        user_agent=_ua(),
        viewport={"width": 1440, "height": 900},
        locale="en-US",
        timezone_id="America/New_York",
        permissions=["geolocation"],
    )
    page = await context.new_page()
    await STEALTH.apply_stealth_async(page)
    return browser, context, page


# ── Phase 1: URL key collection via browse GraphQL ────────────────────────────

async def collect_url_keys(page, max_keys=MAX_PRODUCTS) -> list[str]:
    """
    Navigate the apparel category page and collect product URL keys.

    StockX SSR-renders the product grid (Next.js), so no client-side browse
    GraphQL fires — we read URL keys straight from the DOM.  The GraphQL
    intercept runs in parallel as a bonus in case it does fire (e.g. on
    infinite-scroll pagination loads).
    """
    seen: set[str] = set()
    keys: list[str] = []

    async def on_response(resp):
        """Catch browse GraphQL if StockX switches to CSR pagination."""
        try:
            if "json" not in resp.headers.get("content-type", ""):
                return
            body = await resp.json()
            if not isinstance(body, dict):
                return
            data = _gql_data(body)
            if "browse" not in data:
                return
            for uk in _parse_browse_response(body):
                if uk not in seen:
                    seen.add(uk)
                    keys.append(uk)
        except Exception:
            pass

    page.on("response", on_response)

    print(f"  Loading {APPAREL_URL}")
    try:
        await page.goto(APPAREL_URL, wait_until="domcontentloaded", timeout=30000)
        await _delay(3, 5)
        await _accept_cookies(page)
    except Exception as e:
        print(f"  Navigation error: {e}")
        page.remove_listener("response", on_response)
        return keys

    # Wait for at least one product link to appear before scraping
    try:
        await page.wait_for_selector("a[href]", timeout=8000)
    except Exception:
        pass

    stall = 0
    prev = 0
    while len(keys) < max_keys and stall < 15:
        # DOM scrape — primary method since StockX uses SSR
        hrefs = await page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => e.getAttribute('href'))"
        )
        for href in hrefs:
            if not href:
                continue
            slug = href.strip("/")
            if _looks_like_product_slug(slug) and slug not in seen:
                seen.add(slug)
                keys.append(slug)

        if len(keys) == prev:
            stall += 1
        else:
            stall = 0
            prev = len(keys)
            print(f"    {len(keys)} products found...")

        # Scroll slowly so lazy-loaded cards have time to render
        await page.mouse.wheel(0, random.randint(600, 1000))
        await _delay(2.0, 3.5)

    page.remove_listener("response", on_response)
    print(f"  Collected {len(keys)} apparel product URL keys")
    return keys[:max_keys]


# ── Phase 2: price history per product ───────────────────────────────────────

async def scrape_product(page, url_key: str) -> dict:
    """
    Navigate to a product page, land on the price chart, and dwell there
    long enough for the salesChart GraphQL query to fire.

    The chart sits roughly 1200-1400px from the top of the page.
    Two small scrolls get us there without blowing past it.
    """
    url = f"https://stockx.com/{url_key}"
    captured = []

    async def on_response(resp):
        try:
            if "json" not in resp.headers.get("content-type", ""):
                return
            body = await resp.json()
            if isinstance(body, dict):
                captured.append(body)
        except Exception:
            pass

    page.on("response", on_response)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await _delay(3, 5)

        # Step 1: scroll ~600px to clear the hero image
        await page.mouse.wheel(0, 600 + random.randint(-50, 50))
        await _delay(1.5, 2.5)

        # Step 2: scroll ~700px to land on the chart area (total ~1300px)
        await page.mouse.wheel(0, 700 + random.randint(-50, 50))
        await _delay(8, 12)   # long dwell — let the chart query fire

        # Nudge slightly (simulates reading the chart)
        await page.mouse.wheel(0, 150 + random.randint(-30, 30))
        await _delay(2, 4)
        await page.mouse.wheel(0, -100)
        await _delay(2, 3)

    except Exception as e:
        print(f"    Navigation error ({url_key}): {e}")
    finally:
        page.remove_listener("response", on_response)

    return _parse_product_page(captured, url_key)


# ── Image downloader ──────────────────────────────────────────────────────────

async def download_images(products: list[dict]):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    headers = {"User-Agent": _ua(), "Referer": "https://stockx.com/"}

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=30) as client:
        for p in products:
            if not p.get("image_url"):
                continue
            safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", p.get("id") or p["url_key"])
            fpath = OUTPUT_DIR / f"{safe_id}.jpg"
            p["local_image"] = str(fpath)
            if fpath.exists():
                continue
            try:
                r = await client.get(p["image_url"])
                r.raise_for_status()
                fpath.write_bytes(r.content)
                downloaded += 1
            except Exception as e:
                print(f"    Image download failed [{p['url_key']}]: {e}")
                p["local_image"] = None

    print(f"Downloaded {downloaded} images to {OUTPUT_DIR}/")


def write_csv(products: list[dict]):
    if not products:
        return
    flat_fields = [k for k in products[0] if k != "price_history"]
    with open(OUTPUT_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=flat_fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(products)
    print(f"Saved {OUTPUT_CSV}")


# ── Debug probe ───────────────────────────────────────────────────────────────

async def debug_probe(url_key: str, proxy=None):
    print(f"=== DEBUG PROBE: stockx.com/{url_key} ===\n")
    for f in Path(".").glob("stockx_debug_*.json"):
        f.unlink()

    async with async_playwright() as p:
        browser, context, page = await _make_browser(p, proxy)
        await _load_cookies(context)

        captured = []

        async def on_response(resp):
            if GRAPHQL_URL not in resp.url:
                return
            try:
                body = await resp.json()
                captured.append(body)
            except Exception:
                pass

        page.on("response", on_response)

        await _warmup(page)

        await page.goto(
            f"https://stockx.com/{url_key}",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await _delay(3, 5)

        # Scroll slowly to trigger chart
        for step_px in [800, 800, 1200, 1200, 1500, 1500, 2000]:
            await page.mouse.wheel(0, step_px)
            await _delay(1.0, 2.0)
        await _delay(5, 8)

        page.remove_listener("response", on_response)

        for i, body in enumerate(captured, 1):
            fname = f"stockx_debug_{i:02d}.json"
            with open(fname, "w") as f:
                json.dump(body, f, indent=2)
            data = _gql_data(body)
            keys = list(data.keys())
            print(f"  [{i}] {fname}: {keys}")

        await page.screenshot(path="stockx_debug_screenshot.png")
        await _save_cookies(context)

        record = _parse_product_page(captured, url_key)
        print(f"\nParsed:")
        print(f"  title:         {record['title']}")
        print(f"  lowest_ask:    ${record['lowest_ask']}")
        print(f"  highest_bid:   ${record['highest_bid']}")
        print(f"  avg_90d:       ${record['avg_price_90d']}")
        print(f"  annual range:  ${record['annual_low']} – ${record['annual_high']}")
        print(f"  price_history: {len(record['price_history'])} data points")
        print(f"  image_url:     {(record['image_url'] or '')[:80]}")

        await browser.close()


# ── Main ──────────────────────────────────────────────────────────────────────

async def main(debug=False):
    proxy = _proxy()

    if debug:
        url_key = debug if isinstance(debug, str) else "supreme-box-logo-hoodie-fw24-black"
        await debug_probe(url_key, proxy=proxy)
        return

    existing: dict[str, dict] = {}
    if Path(OUTPUT_JSON).exists():
        with open(OUTPUT_JSON) as f:
            try:
                existing = {
                    p["url_key"]: p
                    for p in json.load(f)
                    if p.get("url_key") and _looks_like_product_slug(p["url_key"])
                }
            except Exception:
                pass
        print(f"Resuming — {len(existing)} valid products already scraped")

    async with async_playwright() as p:
        browser, context, page = await _make_browser(p, proxy)
        await _load_cookies(context)

        # Warm up the browser before scraping
        await _warmup(page)

        # Phase 1 — get product URL keys
        if len(existing) >= MAX_PRODUCTS:
            url_keys = list(existing.keys())[:MAX_PRODUCTS]
            print(f"Already have {len(url_keys)} products, skipping Phase 1")
        else:
            print("Phase 1 — collecting apparel URL keys via GraphQL intercept...")
            url_keys = await collect_url_keys(page, max_keys=MAX_PRODUCTS)
            if not url_keys:
                print("No products found. Check stockx_debug_screenshot.png for a bot block.")
                await page.screenshot(path="stockx_debug_screenshot.png")
                await browser.close()
                sys.exit(1)
            print(f"Found {len(url_keys)} products\n")

        # Phase 2 — price history per product page
        to_scrape = [k for k in url_keys if k not in existing]
        print(f"Phase 2 — scraping {len(to_scrape)} product pages (slow, ~10-20s between products)...")
        products = list(existing.values())

        for i, url_key in enumerate(to_scrape, 1):
            print(f"  [{i}/{len(to_scrape)}] {url_key}")
            record = await scrape_product(page, url_key)
            pts = len(record["price_history"])
            ask = f"${record['lowest_ask']}" if record["lowest_ask"] else "n/a"
            print(f"    {record['title'] or '?'} | ask {ask} | {pts} history pts")
            products.append(record)
            existing[url_key] = record

            # Save checkpoint every 5 products
            if i % 5 == 0:
                with open(OUTPUT_JSON, "w") as f:
                    json.dump(products, f, indent=2)
                await _save_cookies(context)
                print(f"    Checkpoint saved ({len(products)} products)")

            # Human-like inter-product pause — longer = less detectable
            if i < len(to_scrape):
                wait = random.uniform(10, 20)
                print(f"    Waiting {wait:.1f}s before next product...")
                await asyncio.sleep(wait)

        await _save_cookies(context)
        await browser.close()

    with open(OUTPUT_JSON, "w") as f:
        json.dump(products, f, indent=2)

    print(f"\nDownloading images...")
    await download_images(products)
    write_csv(products)

    no_history = sum(1 for p in products if not p["price_history"])
    print(f"\nDone. {len(products)} products in {OUTPUT_JSON} ({no_history} missing price history)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--debug", metavar="URL_KEY", nargs="?", const=True,
        help="Probe a single product page and dump raw GraphQL responses",
    )
    args = parser.parse_args()
    asyncio.run(main(debug=args.debug))
