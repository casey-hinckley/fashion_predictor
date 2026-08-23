#!/usr/bin/env python3
"""Run parsers.py against every capture_samples/*.html and score field
completeness. Pure-local, instant iteration — no network.

Usage: python test_parsers.py [label-substring]
"""

import glob
import os
import re
import sys

import parsers

BASES = {}          # label -> wall URL (for urljoin)
import csv
with open("wave2_check_results.csv") as fh:
    for r in csv.DictReader(fh):
        BASES[r["label"]] = r["url"]

filt = sys.argv[1] if len(sys.argv) > 1 else ""
files = sorted(glob.glob("capture_samples/*.html"))
rows = []
for f in files:
    name = os.path.basename(f)[:-5]
    label, date = name.rsplit("_", 1)
    if filt and filt not in label:
        continue
    html = open(f, errors="ignore").read()
    prods = parsers.parse(label, html, BASES.get(label, "https://example.com/"))
    n = len(prods)
    if n == 0:
        rows.append((label, date, 0, 0, 0, 0, 0, None))
        continue
    pct = lambda f_: round(100 * sum(1 for p in prods if f_(p)) / n)
    dirty = sum(1 for p in prods if "<" in p["title"])
    rows.append((label, date, n,
                 pct(lambda p: p["title"] and "<" not in p["title"]),
                 pct(lambda p: p["price"]),
                 pct(lambda p: p["image_url"]),
                 dirty, prods[0]))

print(f'{"source":<28}{"date":<10}{"n":>4}{"title%":>8}{"price%":>8}'
      f'{"img%":>6}{"dirty":>6}')
for label, date, n, t, pr, im, dirty, first in rows:
    print(f'{label:<28}{date:<10}{n:>4}{t:>8}{pr:>8}{im:>6}{dirty:>6}')

if filt:
    print("\n--- first product of each filtered file ---")
    for label, date, n, t, pr, im, dirty, first in rows:
        if first:
            print(f'[{label} {date}] {first["title"][:70]} | ${first["price"]}'
                  f'{" (was $" + first["price_compare"] + ")" if first["price_compare"] else ""}'
                  f' | {first["image_url"][:70]}'
                  f'{" | " + first["extra"] if first["extra"] else ""}')
