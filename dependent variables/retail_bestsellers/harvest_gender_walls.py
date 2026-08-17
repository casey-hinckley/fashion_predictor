#!/usr/bin/env python3
"""Wayback harvester for mens/womens 'featured' gender walls (v1 revival).

Stages (all checkpointed, safe to kill + re-run):
  1. CDX: full daily-collapsed timestamp list per source
     -> captures_gender/<label>.txt   ("<ts> <statuscode>" lines)
  2. Plan: up to MAX_PER_MONTH captures per source-month (prefer 200s,
     spread across the month; non-200 kept as fallback — origin-blocked
     captures are sometimes stored with content).
  3. Fetch+parse: raw page (id_), gunzip if needed, parse via
     gender_parsers.parse, append rows to out/gender_walls_products.jsonl
     and capture meta to out/gender_walls_captures.jsonl.
     Checkpoint: out/gender_walls_done.txt  ("<label> <ts>" lines).

Politeness: single stream, DELAY between fetches, 120s cooldown after
connection-refused (Wayback soft-ban), consecutive-failure circuit breaker
per source. Heartbeat in gender_harvest_status.txt.
"""
import gzip
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import defaultdict

import gender_parsers as gp

HERE = os.path.dirname(os.path.abspath(__file__))
CAP_DIR = os.path.join(HERE, "captures_gender")
OUT_DIR = os.path.join(HERE, "out")
STATUS = os.path.join(HERE, "gender_harvest_status.txt")
LOG_MISS = os.path.join(OUT_DIR, "gender_walls_misses.jsonl")
DONE = os.path.join(OUT_DIR, "gender_walls_done.txt")
PRODUCTS = os.path.join(OUT_DIR, "gender_walls_products.jsonl")
CAPTURES = os.path.join(OUT_DIR, "gender_walls_captures.jsonl")

DELAY = 4.0
MAX_BODY = 4_000_000
MAX_PER_MONTH = 2
GLOBAL_MIN_TS = "2020"   # 2026-08-12 Casey: nothing pre-2020 needed
MIN_ROWS_OK = 8          # fewer parsed rows than this = treat as empty page
BREAKER = 8              # consecutive failures -> skip rest of source
UA = {"User-Agent": "research-probe/1.0"}

# sources not worth fetching (JS shells / dead eras) get era guards:
# label -> (min_ts, max_ts) fetch window
WINDOWS = {
    "zumiez_m":   ("2014", "202312"),
    "zumiez_w":   ("2014", "202312"),
    "zumiez_m2":  ("2014", "202312"),
    "zumiez_w2":  ("2014", "202312"),
    "hco_m":      ("2017", "202212"),   # 2014-16 era unparseable; breaker-safe
    "hco_w":      ("2017", "202212"),
    "fp_w2":      ("2016", "9999"),     # pre-2016 era unparseable
    "adidas_m":   ("2018", "9999"),
    "adidas_w":   ("2018", "9999"),
    "anf_m":      ("2019", "9999"),
    "anf_w":      ("2019", "9999"),
    "ae_m_gen":   ("201906", "9999"),
    "ae_w_gen":   ("201906", "9999"),
    "ae_m_bot":   ("201906", "9999"),
    "ae_m_top":   ("201906", "9999"),
    "ae_w_bot":   ("201906", "9999"),
    "ae_w_top":   ("201906", "9999"),
}

# AE Ember-era SSR comes and goes for years at a time (shell pages parse to
# 0 rows); the breaker must not skip the later good eras, and featured
# modules can be as small as 6-8 tiles.
NO_BREAKER = {"ae_m_gen", "ae_w_gen", "ae_m_bot", "ae_m_top",
              "ae_w_bot", "ae_w_top"}
MIN_ROWS_BY_LABEL = {l: 5 for l in NO_BREAKER}


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def fetch(url, timeout=60, tries=3):
    req = urllib.request.Request(url, headers=UA)
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(MAX_BODY)
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except Exception:
                    pass
            return body
        except urllib.error.HTTPError as e:
            if e.code in (404, 403):
                return None
            time.sleep(10 * (i + 1))
        except Exception as e:
            if "refused" in str(e).lower():
                status(f"cooldown 120s ({url[:80]})")
                time.sleep(120)
            else:
                time.sleep(8 * (i + 1))
    return None


def stage1_cdx():
    os.makedirs(CAP_DIR, exist_ok=True)
    for label, (ret, gen, url) in gp.SOURCES.items():
        path = os.path.join(CAP_DIR, f"{label}.txt")
        if os.path.exists(path):
            continue
        status(f"cdx {label}")
        q = ("http://web.archive.org/cdx/search/cdx?url="
             + urllib.parse.quote(url.split("://", 1)[1], safe="")
             + "&output=text&fl=timestamp,statuscode&collapse=timestamp:8"
             + "&limit=5000")
        body = fetch(q, timeout=90)
        if body is None:
            print(f"cdx {label}: FAILED", flush=True)
            continue
        with open(path + ".tmp", "wb") as f:
            f.write(body)
        os.rename(path + ".tmp", path)
        n = len(body.splitlines())
        print(f"cdx {label}: {n} captures", flush=True)
        time.sleep(DELAY)


def plan():
    jobs = []
    for label in gp.SOURCES:
        path = os.path.join(CAP_DIR, f"{label}.txt")
        if not os.path.exists(path):
            continue
        lo, hi = WINDOWS.get(label, ("2014", "9999"))
        lo = max(lo, GLOBAL_MIN_TS)
        by_month = defaultdict(list)
        for ln in open(path):
            parts = ln.split()
            if not parts:
                continue
            ts, sc = parts[0], (parts[1] if len(parts) > 1 else "-")
            if not (lo <= ts[:6] <= hi):
                continue
            by_month[ts[:6]].append((ts, sc))
        for month, caps in sorted(by_month.items()):
            ok = [c for c in caps if c[1] == "200"]
            pool = ok if ok else caps
            # spread: first + last capture of the month (dedup)
            picks = [pool[0]]
            if len(pool) > 1 and MAX_PER_MONTH > 1:
                picks.append(pool[-1])
            for ts, sc in picks[:MAX_PER_MONTH]:
                jobs.append((label, ts, sc))
    return jobs


def stage3_fetch(jobs):
    os.makedirs(OUT_DIR, exist_ok=True)
    done = set()
    if os.path.exists(DONE):
        done = {tuple(l.split()) for l in open(DONE) if l.strip()}
    todo = [(lb, ts, sc) for lb, ts, sc in jobs if (lb, ts) not in done]
    print(f"fetch plan: {len(todo)}/{len(jobs)} captures to go", flush=True)
    breaker = defaultdict(int)
    pf = open(PRODUCTS, "a")
    cf = open(CAPTURES, "a")
    dn = open(DONE, "a")
    mf = open(LOG_MISS, "a")
    for i, (label, ts, sc) in enumerate(todo, 1):
        if label not in NO_BREAKER and breaker[label] >= BREAKER:
            continue
        ret, gen, url = gp.SOURCES[label]
        status(f"{i}/{len(todo)} {label}@{ts} (breaker={breaker[label]})")
        body = fetch(f"http://web.archive.org/web/{ts}id_/{url}")
        time.sleep(DELAY)
        ok, n_rows, err = False, 0, ""
        if body:
            html = body.decode("utf-8", "replace")
            try:
                rows = gp.parse(label, html, url)
            except Exception as e:
                rows, err = [], f"parse:{e}"
            n_rows = len(rows)
            if n_rows >= MIN_ROWS_BY_LABEL.get(label, MIN_ROWS_OK):
                ok = True
                for r in rows:
                    r["capture_ts"] = ts
                    pf.write(json.dumps(r, ensure_ascii=False) + "\n")
            else:
                err = err or f"thin:{n_rows}"
        else:
            err = "fetch_fail"
        cf.write(json.dumps({"source": label, "ts": ts, "sc": sc, "ok": ok,
                             "rows": n_rows, "err": err}) + "\n")
        dn.write(f"{label} {ts}\n")
        if not ok:
            mf.write(json.dumps({"source": label, "ts": ts, "err": err}) + "\n")
            breaker[label] += 1
        else:
            breaker[label] = 0
        if i % 20 == 0:
            for f in (pf, cf, dn, mf):
                f.flush()
    for f in (pf, cf, dn, mf):
        f.close()
    status("DONE")
    print("harvest complete", flush=True)


if __name__ == "__main__":
    stage1_cdx()
    jobs = plan()
    from collections import Counter
    c = Counter(j[0] for j in jobs)
    print("plan by source:", dict(c), flush=True)
    stage3_fetch(jobs)
