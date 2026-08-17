#!/usr/bin/env python3
"""Score gender_parsers against every sample in gender_capture_samples/.
Usage: python3 test_gender_parsers.py [label_filter]"""
import glob
import os
import re
import sys

import gender_parsers as gp

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "gender_capture_samples")


def main():
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    files = sorted(glob.glob(os.path.join(SAMPLES, "*.html")))
    print(f"{'sample':26s} {'n':>4s} {'title%':>6s} {'img%':>5s} {'price%':>6s}  first title")
    for f in files:
        base = os.path.basename(f)[:-5]
        m = re.match(r'(.+)_(\d{6})$', base)
        if not m:
            continue
        label = m.group(1)
        if filt and filt not in base:
            continue
        if label not in gp.SOURCES:
            continue
        html = open(f, encoding="utf-8", errors="replace").read()
        try:
            rows = gp.parse(label, html)
        except Exception as e:
            print(f"{base:26s} ERROR {e}")
            continue
        n = len(rows)
        if not n:
            print(f"{base:26s} {0:4d}")
            continue
        t = sum(1 for r in rows if r["title"] and len(r["title"]) > 3
                and not r["title"].startswith("http"))
        i = sum(1 for r in rows if r["image_url"])
        p = sum(1 for r in rows if r["price"])
        print(f"{base:26s} {n:4d} {100*t//n:5d}% {100*i//n:4d}% {100*p//n:5d}%  "
              f"{rows[0]['title'][:40]}")


if __name__ == "__main__":
    main()
