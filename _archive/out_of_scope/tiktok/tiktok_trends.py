# tiktok_trends.py
#
# Scrapes photo-slideshow posts from TikTok for a list of fashion hashtags,
# then downloads the images to disk.
#
# Approach: drive a real browser with Playwright and intercept the JSON the
# page fetches itself. We do NOT reimplement TikTok's request signing -- letting
# the page make its own signed calls is what keeps this working.
#
# Caveats:
# - TikTok has aggressive anti-bot on the main app. Expect blocks/captchas
#   without residential proxies. headless=False helps a lot.
# - Endpoint paths and JSON shapes change often. If results come back empty,
#   open devtools on the live page, watch XHR calls, and adjust the matched
#   URL substrings and field names in the parsers below.

import asyncio
import csv
import json
import os
import httpx
from pathlib import Path
from playwright.async_api import async_playwright

APP_TAG_URL = "https://www.tiktok.com/tag/{tag}"

FASHION_TAGS = [
    "ootd", "fashiontiktok", "streetstyle", "outfitinspo", "grwm",
    "styleinspo", "fashiontrends", "aestheticoutfit", "cottagecore", "y2kfashion",
]

# Number of posts to collect per hashtag
POSTS_PER_TAG = 20

def _proxy():
    # Set TT_PROXY / TT_PROXY_USER / TT_PROXY_PASS env vars to use a proxy.
    server = os.environ.get("TT_PROXY")
    if not server:
        return None
    return {
        "server": server,
        "username": os.environ.get("TT_PROXY_USER"),
        "password": os.environ.get("TT_PROXY_PASS"),
    }


async def debug_tag(tag, proxy=None):
    """Navigate to one tag page, dump the item_list response to a file, and save a screenshot."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, proxy=proxy)
        page = await browser.new_page()

        async def on_response(resp):
            u = resp.url
            if "item_list" in u:
                try:
                    data = await resp.json()
                    with open(f"debug_{tag}_item_list.json", "w") as f:
                        json.dump(data, f, indent=2)
                    items = data.get("itemList") or data.get("items") or []
                    print(f"  item_list hit: {len(items)} items")
                    print(f"  top-level keys: {list(data.keys())}")
                    if items:
                        print(f"  first item keys: {list(items[0].keys())}")
                        has_image = sum(1 for i in items if "imagePost" in i)
                        print(f"  items with imagePost: {has_image}/{len(items)}")
                except Exception as e:
                    print(f"  item_list parse error: {e}")

        page.on("response", on_response)
        await page.goto(APP_TAG_URL.format(tag=tag.lstrip("#")),
                        wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(4000)
        await page.mouse.wheel(0, 4000)
        await page.wait_for_timeout(3000)
        await page.screenshot(path=f"debug_{tag}.png")
        print(f"Screenshot saved to debug_{tag}.png")
        await browser.close()


async def get_posts_for_all_tags(tags, n=20, proxy=None):
    """Open one browser and scrape video posts for every tag.
    Extracts cover images (no video downloading needed) for outfit analysis."""
    result = {}

    FEED_URL_PATTERNS = ["item_list", "challenge/item", "video/list", "api/post"]

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, proxy=proxy)
        page = await browser.new_page()

        for t in tags:
            tag = t["hashtag"]
            posts = []

            async def on_response(resp):
                u = resp.url
                if any(pat in u for pat in FEED_URL_PATTERNS):
                    try:
                        data = await resp.json()
                        for item in (data.get("itemList") or data.get("items") or []):
                            if "video" in item:
                                posts.append(parse_video(item))
                    except Exception:
                        pass

            page.on("response", on_response)
            await page.goto(APP_TAG_URL.format(tag=tag.lstrip("#")),
                            wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(3000)

            scroll_attempts = 0
            while len(posts) < n and scroll_attempts < 20:
                await page.mouse.wheel(0, 4000)
                await page.wait_for_timeout(2000)
                scroll_attempts += 1

            page.remove_listener("response", on_response)

            seen, out = set(), []
            for pst in posts:
                if pst["id"] not in seen:
                    seen.add(pst["id"])
                    out.append(pst)
            result[tag] = out[:n]
            print(f"  {tag}: {len(result[tag])} posts found")

        await browser.close()

    return result


def parse_video(item):
    """Extract cover images and metadata from a TikTok video item."""
    v = item.get("video", {})
    # originCover is the highest-quality static frame; cover is the selected thumbnail.
    covers = [url for url in [v.get("originCover"), v.get("cover")] if url]
    return {
        "id": item["id"],
        "url": "https://www.tiktok.com/@{}/video/{}".format(
            item.get("author", {}).get("uniqueId", "unknown"), item["id"]),
        "desc": item.get("desc"),
        "covers": covers,
        "likes": item.get("stats", {}).get("diggCount"),
        "views": item.get("stats", {}).get("playCount"),
    }


async def download_covers(result, output_dir="images"):
    """Download cover images to images/<hashtag>/<post_id>.jpg"""
    out_path = Path(output_dir)
    total = 0

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.tiktok.com/",
    }

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=30) as client:
        for tag, posts in result.items():
            tag_dir = out_path / tag.lstrip("#")
            tag_dir.mkdir(parents=True, exist_ok=True)
            for p in posts:
                if not p["covers"]:
                    continue
                fpath = tag_dir / f"{p['id']}.jpg"
                if fpath.exists():
                    continue
                try:
                    r = await client.get(p["covers"][0])
                    r.raise_for_status()
                    fpath.write_bytes(r.content)
                    total += 1
                except Exception as e:
                    print(f"    download failed {p['covers'][0][:60]}: {e}")

    print(f"Downloaded {total} cover images to {output_dir}/")


def write_csv(result, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["hashtag", "post_id", "post_url", "cover_url", "likes", "views", "desc"])
        for tag, posts in result.items():
            for p in posts:
                w.writerow([tag, p["id"], p["url"],
                            p["covers"][0] if p["covers"] else "",
                            p["likes"], p["views"], p["desc"]])


async def main():
    proxy = _proxy()
    tags = [{"hashtag": h} for h in FASHION_TAGS]

    print("Scraping posts for:", [t["hashtag"] for t in tags])
    result = await get_posts_for_all_tags(tags, n=POSTS_PER_TAG, proxy=proxy)

    with open("tiktok_fashion_posts.json", "w") as f:
        json.dump(result, f, indent=2)
    write_csv(result, "tiktok_fashion_posts.csv")
    print("Saved tiktok_fashion_posts.json and .csv")

    print("\nDownloading cover images...")
    await download_covers(result)


if __name__ == "__main__":
    asyncio.run(main())
