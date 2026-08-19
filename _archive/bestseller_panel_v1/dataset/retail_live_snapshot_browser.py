#!/usr/bin/env python3
"""Browser fallback for retail_live_snapshot.py: re-fetch walls that the plain
HTTP pass could not get (bot-protected 403s, JS-rendered pages) with headless
Chromium via Playwright, then parse the rendered DOM with the same parsers.

Targets: walls whose label has no rows in today's live snapshot file.
Appends to the same out/observations_retail_live.jsonl with extra
'live_snapshot_browser' so provenance stays visible.
"""

import csv
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
RB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "dependent variables", "retail_bestsellers")
sys.path.insert(0, RB)

import parsers                                          # noqa: E402
from common import OUT_DIR, jsonl_append, status_write  # noqa: E402
from retail_harvest import DEAD, SOURCE_INFO, item_key  # noqa: E402

STATUS = "retail_live_status.txt"
OUT = os.path.join(OUT_DIR, "observations_retail_live.jsonl")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def walls_with_rows_today(today):
    have = set()
    if os.path.exists(OUT):
        with open(OUT) as fh:
            for ln in fh:
                try:
                    r = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if r.get("obs_ts", "").startswith(today):
                    have.add(r["wall"])
    return have


def main():
    from playwright.sync_api import sync_playwright

    bases = {}
    with open(os.path.join(RB, "wave2_check_results.csv")) as fh:
        for r in csv.DictReader(fh):
            bases[r["label"]] = r["url"]

    today = time.strftime("%Y%m%d", time.gmtime())
    have = walls_with_rows_today(today)
    jobs = [(label, source, division)
            for label, (source, division) in SOURCE_INFO.items()
            if label not in DEAD and label in bases and label not in have]
    print(f"{len(jobs)} walls need the browser pass", flush=True)
    if not jobs:
        return

    headful = os.environ.get("HEADFUL") == "1"
    with sync_playwright() as pw:
        if headful:
            # real Chrome, visible window: a genuine page load for walls that
            # reject any headless client. Low volume (~1 load per wall).
            browser = pw.chromium.launch(
                channel="chrome", headless=False,
                args=["--disable-blink-features=AutomationControlled"])
            ctx = browser.new_context(locale="en-US",
                                      viewport={"width": 1440, "height": 1200})
        else:
            browser = pw.chromium.launch()
            ctx = browser.new_context(user_agent=UA, locale="en-US",
                                      viewport={"width": 1440, "height": 2200})
        page = ctx.new_page()
        results = []
        for i, (label, source, division) in enumerate(jobs, 1):
            url = bases[label]
            status_write(STATUS, f"browser {i}/{len(jobs)} {label}")
            obs_ts = time.strftime("%Y%m%d%H%M%S", time.gmtime())
            rows = []
            try:
                page.goto(url, timeout=45000, wait_until="commit")
                page.wait_for_timeout(9000 if headful else 4000)
                for sel in ['button#onetrust-accept-btn-handler',
                            'button:has-text("Accept all")']:
                    try:
                        if page.locator(sel).first.is_visible(timeout=1000):
                            page.locator(sel).first.click(timeout=2000)
                            page.wait_for_timeout(2500)
                            break
                    except Exception:                    # noqa: BLE001
                        pass
                # nudge lazy grids
                for _ in range(3):
                    page.mouse.wheel(0, 1800)
                    page.wait_for_timeout(900)
                try:
                    html = page.content()
                except Exception:                        # noqa: BLE001
                    page.wait_for_timeout(4000)          # adidas mid-navigation
                    html = page.content()
                prods = parsers.parse(label, html, url)
                if not prods:
                    # live DOM drifted from the archived-era parser (madewell):
                    # generic card fallback
                    prods = parsers.dom_cards(
                        html, url,
                        re.compile(r"/p/[A-Za-z0-9]|productpage", re.I))
                    for p in prods:
                        p.setdefault("rank", 0)
                        p.setdefault("extra", "")
                        if re.fullmatch(r"[A-Z]{2}\d{3}", p.get("title") or ""):
                            slug = [s for s in p["product_url"].split("/")
                                    if s and "?" not in s
                                    and not re.fullmatch(r"[A-Z]{2}\d{3}", s)]
                            if slug:
                                p["title"] = slug[-1].replace("-", " ").title()
                for p in prods:
                    rows.append({
                        "side": "retail", "source": source, "wall": label,
                        "division": division, "obs_ts": obs_ts,
                        "obs_month": f"{obs_ts[:4]}-{obs_ts[4:6]}",
                        "rank": p.get("rank", 0),
                        "item_key": item_key(source, p["product_url"]),
                        "product_url": p["product_url"],
                        "title": p["title"], "description": None,
                        "price": p["price"],
                        "price_compare": p["price_compare"],
                        "currency": "USD", "image_url": p["image_url"],
                        "flags": p["flags"], "extra": "live_snapshot_browser",
                        "date_precision": "exact",
                    })
            except Exception as e:                       # noqa: BLE001
                print(f"  {label:28s} ERROR {type(e).__name__}: {e}",
                      flush=True)
            jsonl_append(OUT, rows)
            results.append((label, len(rows)))
            print(f"  {label:28s} rows={len(rows)}", flush=True)
        browser.close()

    ok = sum(1 for _, n in results if n)
    status_write(STATUS, f"BROWSER DONE {today}: {ok}/{len(results)} recovered")
    print(f"\nBROWSER DONE: {ok}/{len(results)} walls recovered")


if __name__ == "__main__":
    main()
