#!/usr/bin/env python3
"""Depop IV harvest: full sold catalogs for the seed seller set, via the
verified pipeline (PIPELINE.md): Playwright+stealth session on depop.com,
in-page fetch() against webapi, sold-list pagination with cursor-derived
sold dates.

Sold-date model (limit=100 pages): the page-boundary cursor timestamp is the
EXACT sold date of the last item on the page; interior items are linearly
interpolated between the surrounding boundaries by index, with the true
bracket stored (bracket_low/high). date_precision = 'exact' | 'interpolated'.
Rows whose bracket sits inside one calendar month are month-safe regardless.

Date floor: OFF by default. The 2020-01-01 floor applied 2026-08-12 was
reverted 2026-08-13 (pre-2020 rows are part of the shipped dataset, see
depop/seller_match/PIPELINE.md). To reinstate a floor for an experiment set
DEPOP_MIN_SOLD_TS=<epoch seconds>; rows sold before it are skipped and a
seller's pagination stops once the cursor crosses it (the list is
date-descending).

IP protection (the office keeps its access):
- single worker, jittered ~2.5s pacing between API calls, slower probe phase
  for the first PROBE_SELLERS sellers
- any 403/429: escalating cooloffs; 3 consecutive -> HALT and exit
- daily request cap (REQ_CAP); STOP file exits gracefully
- optional proxy: set DEPOP_PROXY=http://user:pass@host:port and the browser
  session (and therefore every API call) routes through it — office IP never
  touches Depop. Strongly recommended for the full run.

Checkpoint: per-seller (out/depop_done.txt). Heartbeat: depop_status.txt.
Output: out/observations_depop.jsonl + out/depop_taxonomy.json
"""

import asyncio
import base64
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone

from playwright.async_api import async_playwright
from playwright_stealth import Stealth

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (OUT_DIR, jsonl_append, status_write,   # noqa: E402
                    stop_requested, month_of)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SELLERS_JSON = os.path.join(ROOT, "depop", "seller_match", "sellers.json")
STATUS = "depop_status.txt"
OUT = os.path.join(OUT_DIR, "observations_depop.jsonl")
DONE = os.path.join(OUT_DIR, "depop_done.txt")
TAXONOMY = os.path.join(OUT_DIR, "depop_taxonomy.json")

PAGE_LIMIT = 100
# Optional sold-date floor (epoch seconds). Default None = keep everything.
# The 2020-01-01 floor (1577836800.0) used on 2026-08-12 was reverted the next
# day; leaving it hard-coded would silently re-drop 28k pre-2020 rows on rerun.
MIN_SOLD_TS = float(os.environ["DEPOP_MIN_SOLD_TS"]) if os.environ.get("DEPOP_MIN_SOLD_TS") else None
BASE_DELAY = 2.5
JITTER = 1.0
PROBE_SELLERS = 5          # first N sellers run at 2x delay, watching for blocks
REQ_CAP = 20000            # hard daily request cap
MAX_STRIKES = 3


class Halt(Exception):
    pass


def parse_cursor_ts(v):
    """Cursor timestamps are ISO 8601 with nanosecond fractions
    ('2024-07-22T17:52:11.807653000Z' — verified live 2026-08-01). Accept
    epoch s/ms too in case the format varies by era."""
    v = (v or "").strip()
    try:
        f = float(v)
        return f / 1000.0 if f > 1e12 else f
    except ValueError:
        pass
    m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.(\d+))?"
                 r"(?:Z|\+00:00)?$", v)
    if not m:
        return None
    dt = datetime.strptime(m.group(1) + " " + m.group(2),
                           "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    ts = dt.timestamp()
    if m.group(3):
        ts += float("0." + m.group(3)[:9])
    return ts


def decode_cursor(offset_id):
    """base64 'productId|timestamp|index' -> (product_id, epoch_seconds).
    Returns (None, None) only on genuine failure — and callers now treat
    repeated failure as fatal instead of silently falling back."""
    s = (offset_id or "").strip().rstrip("=")
    if not s:
        return None, None
    try:
        raw = base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-8", "ignore")
    except (ValueError, TypeError):
        return None, None
    parts = raw.split("|")
    if len(parts) < 2:
        return None, None
    try:
        pid = int(parts[0])
    except ValueError:
        pid = None
    ts = parse_cursor_ts(parts[1])
    # plausibility gate: Depop launched 2011; reject future/ancient values
    if ts is not None and not (1.2e9 < ts < time.time() + 86400):
        ts = None
    return pid, ts


def pick_image_urls(item, max_n=8):
    """Up to max_n photo URLs, preferring ~640px per the CV spec."""
    urls = []
    pics = item.get("pictures") or []
    if not pics and item.get("preview"):
        pics = [item["preview"]]
    for ph in pics[:max_n]:
        if not isinstance(ph, dict):
            continue
        for size in ("640", "480", "1280", "320", "210", "150"):
            if ph.get(size):
                urls.append(ph[size])
                break
    return urls


def price_of(item):
    pr = item.get("pricing") or {}
    for k in ("original_price", "discounted_price", "price"):
        node = pr.get(k)
        if isinstance(node, dict):
            amt = node.get("total_price") or node.get("price_amount")
            cur = node.get("currency_name") or node.get("currency") or ""
            if amt is not None:
                return amt, cur
    return None, ""


def rows_from_page(seller, items, ts_hi, ts_lo, crawl_date, cursor_raw=""):
    """items are sold-order (newest first). ts_hi = boundary above (exact for
    previous page's last item), ts_lo = this page's cursor ts (exact for the
    LAST item in this list). Interpolate interior by index."""
    n = len(items)
    out = []
    for idx, it in enumerate(items):
        if idx == n - 1 and ts_lo:
            sold_ts, precision = ts_lo, "exact"
        elif ts_hi and ts_lo and n > 1:
            frac = (idx + 1) / n
            sold_ts = ts_hi + (ts_lo - ts_hi) * frac
            precision = "interpolated"
        else:
            sold_ts, precision = ts_lo or ts_hi, "page_boundary"
        if not sold_ts or (MIN_SOLD_TS is not None and sold_ts < MIN_SOLD_TS):
            continue
        amt, cur = price_of(it)
        out.append({
            "side": "depop", "source": "depop", "wall": None,
            "division": None,
            "obs_ts": round(sold_ts, 1),
            "obs_month": month_of(sold_ts),
            "rank": None,
            "item_key": f"depop:{it['id']}",
            "product_id": it["id"],
            "seller_id": seller,
            "product_url": f"https://www.depop.com/products/{it.get('slug', '')}/",
            "title": (it.get("description") or "").split("\n")[0][:160],
            "description": it.get("description"),
            "price": amt, "currency": cur,
            "brand_id": it.get("brand_id"),
            "category_id": it.get("category_id"),
            "sizes": it.get("sizes"),
            "status": it.get("status"),
            "has_video": it.get("has_video"),
            "image_urls": pick_image_urls(it),
            "image_url": (pick_image_urls(it) or [""])[0],
            "date_precision": precision,
            "bracket_low": round(ts_lo, 1) if ts_lo else None,
            "bracket_high": round(ts_hi, 1) if ts_hi else None,
            # raw cursor kept so a decode bug is repairable OFFLINE — the
            # 2026-07 crawl had to be redone because we didn't store these
            "cursor_raw": cursor_raw,
            "crawl_date": crawl_date,
        })
    return out


async def api_get(page, url):
    return await page.evaluate(
        """async (url) => {
          try {
            const r = await fetch(url, {headers: {accept: 'application/json'}});
            return {status: r.status,
                    body: r.status === 200 ? await r.json() : null};
          } catch (e) { return {status: -1, body: String(e)}; }
        }""", url)


async def fetch_taxonomy(page):
    if os.path.exists(TAXONOMY):
        return
    brands = await api_get(page,
        "https://webapi.depop.com/api/v2/search/attributes/brands/byId/")
    cats = await api_get(page,
        "https://webapi.depop.com/api/v3/search/categoryFilters/?lang=en-US")
    json.dump({"brands": brands.get("body"), "categories": cats.get("body")},
              open(TAXONOMY, "w"))
    print("taxonomy cached", flush=True)


async def crawl_seller(page, seller_id, pacer_state, crawl_date):
    """Paginate one seller's sold list. Returns row count (-1 = deleted)."""
    offset, ts_hi, total = "", time.time(), 0
    for page_no in range(400):                       # hard page cap per seller
        if stop_requested():
            raise Halt("STOP file")
        if pacer_state["requests"] >= REQ_CAP:
            raise Halt(f"daily request cap {REQ_CAP} reached")
        url = (f"https://webapi.depop.com/api/v2/shop/{seller_id}"
               f"/filteredProducts/sold/?lang=en&offset_id={offset}"
               f"&limit={PAGE_LIMIT}")
        d = await api_get(page, url)
        pacer_state["requests"] += 1
        delay = pacer_state["delay"] + random.uniform(-JITTER, JITTER)
        await page.wait_for_timeout(max(400, int(delay * 1000)))

        if d["status"] in (403, 429):
            pacer_state["strikes"] += 1
            if pacer_state["strikes"] >= MAX_STRIKES:
                raise Halt(f"{pacer_state['strikes']} consecutive "
                           f"{d['status']}s — protecting IP")
            cool = [60, 300, 900][min(pacer_state["strikes"] - 1, 2)]
            status_write(STATUS, f"block signal {d['status']} — cooling "
                                 f"{cool}s (strike {pacer_state['strikes']})")
            await page.wait_for_timeout(cool * 1000)
            continue                                  # retry same page
        if d["status"] == 404:
            return -1                                 # seller deleted
        if d["status"] != 200 or not isinstance(d["body"], dict):
            pacer_state["soft"] += 1
            if pacer_state["soft"] > 8:
                raise Halt("persistent API failures")
            await page.wait_for_timeout(5000)
            continue                                  # retry, never truncate
        pacer_state["strikes"] = 0
        pacer_state["soft"] = 0

        body = d["body"]
        items = body.get("products", [])
        meta = body.get("meta", {})
        cursor = meta.get("last_offset_id") or ""
        _, ts_lo = decode_cursor(cursor) if cursor else (None, None)
        # sold dates come ONLY from cursors — repeated decode failure means
        # every date would be garbage. Die loudly, never write fallback rows
        # at scale (the 2026-07 crawl produced 174k crawl-time-dated rows
        # because this check didn't exist).
        if cursor and ts_lo is None:
            pacer_state["cursor_fail"] += 1
            if pacer_state["cursor_fail"] >= 5 and pacer_state["cursor_ok"] == 0:
                raise Halt(f"cursor decode failed {pacer_state['cursor_fail']}x "
                           f"with zero successes — sold dates would be garbage; "
                           f"sample cursor: {cursor[:60]!r}")
        elif ts_lo is not None:
            pacer_state["cursor_ok"] += 1
        if items:
            rows = rows_from_page(seller_id, items, ts_hi, ts_lo, crawl_date,
                                  cursor_raw=cursor)
            jsonl_append(OUT, rows)
            total += len(rows)
            if ts_lo:
                span = pacer_state.setdefault("span", [ts_lo, ts_lo])
                span[0] = min(span[0], ts_lo)
                span[1] = max(span[1], ts_lo)
        if meta.get("end") or not items or not cursor:
            return total
        if MIN_SOLD_TS is not None and ts_lo and ts_lo < MIN_SOLD_TS:
            return total   # list is sold-date-descending; the rest is below the floor
        ts_hi = ts_lo or ts_hi
        offset = cursor
    return total


async def main():
    sellers = json.load(open(SELLERS_JSON))
    seller_ids = []
    for s in sellers:
        sid = s.get("seller_id")
        if sid and sid not in seller_ids:
            seller_ids.append(sid)
    done = set()
    if os.path.exists(DONE):
        with open(DONE) as fh:
            done = {int(x) for x in (ln.split("|")[0] for ln in fh) if x.strip()}
    todo = [s for s in seller_ids if s not in done]
    print(f"{len(seller_ids)} seed sellers ({len(done)} done, {len(todo)} to go)",
          flush=True)

    crawl_date = time.strftime("%Y-%m-%d")
    proxy = os.environ.get("DEPOP_PROXY")
    launch_kw = {"headless": True}
    if proxy:
        launch_kw["proxy"] = {"server": proxy}
        print(f"routing via proxy: {proxy.split('@')[-1]}", flush=True)

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(**launch_kw)
        ctx = await browser.new_context(
            viewport={"width": 1440, "height": 900}, locale="en-US")
        await ctx.route("**/transcend-cdn.com/**", lambda r: r.abort())
        page = await ctx.new_page()
        await page.goto("https://www.depop.com/",
                        wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)
        await fetch_taxonomy(page)

        pacer_state = {"strikes": 0, "soft": 0, "requests": 0,
                       "cursor_ok": 0, "cursor_fail": 0,
                       "delay": BASE_DELAY * 2}       # probe pace initially
        done_fh = open(DONE, "a")
        for i, sid in enumerate(todo, 1):
            if i > PROBE_SELLERS and pacer_state["delay"] != BASE_DELAY:
                pacer_state["delay"] = BASE_DELAY
                print(f"probe phase clean ({pacer_state['requests']} reqs, "
                      f"0 blocks) — normal pacing", flush=True)
            if stop_requested():
                status_write(STATUS, f"STOPPED by STOP file at seller {i}")
                break
            status_write(STATUS, f"seller {i}/{len(todo)} id={sid} "
                                 f"(reqs={pacer_state['requests']})")
            pacer_state.pop("span", None)
            try:
                n = await crawl_seller(page, sid, pacer_state, crawl_date)
            except Halt as e:
                status_write(STATUS, f"HALTED: {e}")
                print(f"HALTED: {e}", flush=True)
                break
            done_fh.write(f"{sid}|{n}\n")
            done_fh.flush()
            span = pacer_state.get("span")
            span_str = ""
            if span:
                fmt = lambda t: time.strftime("%Y-%m", time.gmtime(t))
                span_str = f", sold {fmt(span[0])}..{fmt(span[1])}"
            print(f"  {time.strftime('%H:%M:%S')} seller {sid}: "
                  f"{'DELETED' if n < 0 else str(n) + ' sold items'}{span_str}",
                  flush=True)
            await page.wait_for_timeout(int(4000 + random.uniform(0, 2000)))
        else:
            status_write(STATUS, "DONE")
            print("DONE", flush=True)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
