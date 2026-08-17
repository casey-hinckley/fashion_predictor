"""
poshmark_scraper.py

Scrapes Poshmark search results for a given query (default: "jorts") and
downloads listing images. Pulls both available and sold listings.

Anti-bot strategy mirrors the StockX scraper:
  • playwright-stealth hides automation signals
  • Cookie persistence across runs
  • Browser warm-up before hitting search
  • Randomized delays and scroll increments

Output:
  poshmark_listings.json      — one record per listing
  poshmark_listings.csv       — flat CSV version
  poshmark_images/<id>.jpg    — downloaded listing images

Usage:
    python poshmark_scraper.py                     # scrape jorts
    python poshmark_scraper.py --query "mom jeans" --target 30
    python poshmark_scraper.py --debug             # screenshot + DOM dump
"""

import argparse
import asyncio
import csv
import datetime
import json
import random
import re
import sys
from pathlib import Path

import httpx
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

# ── Config ─────────────────────────────────────────────────────────────────────

DEFAULT_QUERY  = "jorts"
TARGET         = 30          # listings to collect
OUTPUT_DIR     = Path("poshmark_images")
OUTPUT_JSON    = "poshmark_listings.json"
OUTPUT_CSV     = "poshmark_listings.csv"
COOKIE_FILE    = "poshmark_cookies.json"
STEALTH        = Stealth()

# ── ObjectId timestamp decoder ─────────────────────────────────────────────────

def decode_objectid_ts(oid: str) -> datetime.datetime | None:
    """First 4 bytes (8 hex chars) of a Mongo ObjectId = Unix timestamp."""
    try:
        ts = int(oid[:8], 16)
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)
    except Exception:
        return None


# ── Anti-bot helpers ────────────────────────────────────────────────────────────

async def _delay(min_s=1.5, max_s=4.0):
    await asyncio.sleep(random.uniform(min_s, max_s))


async def _human_scroll(page, delta_px: int):
    """Single scroll step with slight randomness."""
    await page.mouse.wheel(0, delta_px + random.randint(-80, 80))
    await asyncio.sleep(random.uniform(0.8, 2.0))


async def _accept_cookies(page):
    for sel in ["button[data-et-name='accept_all']", "text=Accept All Cookies",
                "button[id*='accept']", "button[class*='accept']"]:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=2000):
                await btn.click()
                await _delay(0.5, 1.2)
                return
        except Exception:
            pass


async def _warmup(page):
    print("  Warming up on Poshmark home page...")
    await page.goto("https://poshmark.com", wait_until="domcontentloaded", timeout=30000)
    await _delay(3, 5)
    await _accept_cookies(page)
    for _ in range(3):
        await _human_scroll(page, 700)
    await _delay(2, 3)


# ── Cookie persistence ──────────────────────────────────────────────────────────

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


# ── Browser factory ─────────────────────────────────────────────────────────────

def _ua():
    return (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )


async def _make_browser(p, headless=False):
    browser = await p.chromium.launch(
        headless=headless,
        args=["--disable-blink-features=AutomationControlled", "--no-first-run"],
    )
    context = await browser.new_context(
        user_agent=_ua(),
        viewport={"width": 1440, "height": 900},
        locale="en-US",
        timezone_id="America/Los_Angeles",
    )
    page = await context.new_page()
    await STEALTH.apply_stealth_async(page)
    return browser, context, page


# ── Tile parsing ─────────────────────────────────────────────────────────────────

async def parse_tiles(page, query: str, seen_ids: set) -> list[dict]:
    """
    Parse all listing tiles currently in the DOM and return new ones.

    Poshmark renders tiles as <div class="tile-grid-redesign..."> with
    data-et-prop-listing_id and data-et-prop-lister_id attributes.
    Falls back to href-based ID extraction when data attributes are absent.
    """
    tiles = await page.evaluate(r"""() => {
        const results = [];

        // Primary: data-attribute tiles
        document.querySelectorAll('[data-et-prop-listing_id]').forEach(el => {
            const anchor = el.querySelector('a[href*="/listing/"]') || el.closest('a[href*="/listing/"]');
            const img = el.querySelector('img');

            const priceEl = el.querySelector('[class*="price"]');
            const priceText = priceEl ? priceEl.innerText : '';
            const titleEl = el.querySelector('[class*="title"]');
            const sizeEl = el.querySelector('[class*="size"]');

            const soldBadge = el.querySelector('[class*="sold"], [class*="SOLD"]');

            results.push({
                listing_id:   el.getAttribute('data-et-prop-listing_id') || '',
                lister_id:    el.getAttribute('data-et-prop-lister_id') || '',
                title:        titleEl ? titleEl.innerText.trim() : '',
                price_text:   priceText.trim(),
                size:         sizeEl ? sizeEl.innerText.trim() : '',
                image_url:    img ? (img.src || img.getAttribute('data-src') || '') : '',
                listing_url:  anchor ? anchor.href : '',
                is_sold:      !!soldBadge,
            });
        });

        // Fallback: any anchor pointing to /listing/
        if (results.length === 0) {
            document.querySelectorAll('a[href*="/listing/"]').forEach(anchor => {
                const match = anchor.href.match(/\/listing\/([a-f0-9]{24})/);
                if (!match) return;
                const img = anchor.querySelector('img');
                const priceEl = anchor.querySelector('[class*="price"]');
                const titleEl = anchor.querySelector('[class*="title"]');
                const soldBadge = anchor.querySelector('[class*="sold"], [class*="SOLD"]');
                results.push({
                    listing_id: match[1],
                    lister_id: '',
                    title: titleEl ? titleEl.innerText.trim() : anchor.title || '',
                    price_text: priceEl ? priceEl.innerText.trim() : '',
                    size: '',
                    image_url: img ? img.src : '',
                    listing_url: anchor.href,
                    is_sold: !!soldBadge,
                });
            });
        }

        return results;
    }""")

    new_listings = []
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    for t in tiles:
        lid = t.get("listing_id", "").strip()
        if not lid or lid in seen_ids:
            continue
        seen_ids.add(lid)

        # Parse price — strip $, commas; take first number found
        price_raw = t.get("price_text", "")
        prices = re.findall(r"[\d,]+\.?\d*", price_raw.replace(",", ""))
        listed_price = float(prices[0]) if prices else None
        original_price = float(prices[1]) if len(prices) > 1 else None

        new_listings.append({
            "listing_id":        lid,
            "lister_id":         t.get("lister_id", ""),
            "query":             query,
            "title":             t.get("title", ""),
            "listed_price":      listed_price,
            "original_price":    original_price,
            "size":              t.get("size", ""),
            "image_url":         t.get("image_url", ""),
            "listing_url":       t.get("listing_url", ""),
            "is_sold":           t.get("is_sold", False),
            "listing_created_at": decode_objectid_ts(lid).isoformat() if decode_objectid_ts(lid) else None,
            "captured_at":       now,
        })

    return new_listings


# ── Main scrape loop ─────────────────────────────────────────────────────────────

async def scrape_poshmark(query: str, target: int, debug: bool = False) -> list[dict]:
    search_url = f"https://poshmark.com/search?query={query.replace(' ', '+')}&type=listings"

    async with async_playwright() as p:
        browser, context, page = await _make_browser(p, headless=not debug)
        await _load_cookies(context)
        await _warmup(page)

        print(f"\n  Loading search: {search_url}")
        await page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        await _delay(3, 5)
        await _accept_cookies(page)

        # Wait for first tiles to appear
        try:
            await page.wait_for_selector(
                '[data-et-prop-listing_id], a[href*="/listing/"]',
                timeout=10000
            )
        except Exception:
            print("  No listing tiles found — check poshmark_debug.png")
            await page.screenshot(path="poshmark_debug.png")
            await browser.close()
            return []

        if debug:
            await page.screenshot(path="poshmark_debug.png")
            print("  Screenshot saved to poshmark_debug.png")

        listings: list[dict] = []
        seen_ids: set = set()
        stall_count = 0
        max_stalls = 12

        while len(listings) < target and stall_count < max_stalls:
            prev_count = len(listings)
            new = await parse_tiles(page, query, seen_ids)
            listings.extend(new)

            if len(listings) > prev_count:
                stall_count = 0
                print(f"    {len(listings)}/{target} listings collected...")
            else:
                stall_count += 1

            if len(listings) >= target:
                break

            await _human_scroll(page, random.randint(800, 1200))

        await _save_cookies(context)

        if debug:
            await page.screenshot(path="poshmark_debug_end.png")

        await browser.close()

    return listings[:target]


# ── Image download ───────────────────────────────────────────────────────────────

async def download_images(listings: list[dict]):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    headers = {"User-Agent": _ua(), "Referer": "https://poshmark.com/"}

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=30) as client:
        for listing in listings:
            url = listing.get("image_url", "")
            if not url or not url.startswith("http"):
                listing["local_image"] = None
                continue

            lid = listing["listing_id"]
            fpath = OUTPUT_DIR / f"{lid}.jpg"
            listing["local_image"] = str(fpath)

            if fpath.exists():
                continue
            try:
                r = await client.get(url)
                r.raise_for_status()
                fpath.write_bytes(r.content)
                downloaded += 1
            except Exception as e:
                print(f"    Image download failed [{lid}]: {e}")
                listing["local_image"] = None

    print(f"Downloaded {downloaded} new images to {OUTPUT_DIR}/")


def write_outputs(listings: list[dict]):
    with open(OUTPUT_JSON, "w") as f:
        json.dump(listings, f, indent=2)
    print(f"Saved {OUTPUT_JSON} ({len(listings)} listings)")

    if not listings:
        return
    with open(OUTPUT_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(listings[0].keys()))
        w.writeheader()
        w.writerows(listings)
    print(f"Saved {OUTPUT_CSV}")


# ── Entry point ───────────────────────────────────────────────────────────────────

async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query",  default=DEFAULT_QUERY, help="Search query")
    parser.add_argument("--target", type=int, default=TARGET, help="Number of listings to collect")
    parser.add_argument("--debug",  action="store_true", help="Run with visible browser + screenshots")
    args = parser.parse_args()

    # Load existing to allow resuming
    existing: list[dict] = []
    if Path(OUTPUT_JSON).exists():
        with open(OUTPUT_JSON) as f:
            existing = json.load(f)
        print(f"Resuming — {len(existing)} listings already saved")

    if len(existing) >= args.target:
        print(f"Already have {len(existing)} listings. Done.")
        return

    new_listings = await scrape_poshmark(
        query=args.query,
        target=args.target - len(existing),
        debug=args.debug,
    )

    all_listings = existing + new_listings
    print(f"\nCollected {len(new_listings)} new listings ({len(all_listings)} total)")

    if new_listings:
        await download_images(all_listings)
        write_outputs(all_listings)
    else:
        print("No new listings found.")


if __name__ == "__main__":
    asyncio.run(main())