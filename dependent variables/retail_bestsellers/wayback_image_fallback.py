#!/usr/bin/env python3
"""Wayback fallback for gender-wall images whose live-CDN fetch failed.

For each ok=false URL in out/gender_images_map.jsonl (latest record wins),
fetch web.archive.org/web/<ts>im_/<url> where <ts> is the capture timestamp
of a wall page that referenced the image (from gender_walls_products.jsonl).
Successes are appended to the map as ok=true (sem_gender_loop picks them up).

SINGLE STREAM + polite delay: must never run alongside another Wayback
consumer. Priority order: abercrombie, hm first (largest recoverable sets).
Checkpointed via the map itself (latest record per URL wins).
"""
import json
import os
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MAP = os.path.join(HERE, "out", "gender_images_map.jsonl")
PRODUCTS = os.path.join(HERE, "out", "gender_walls_products.jsonl")
STATUS = os.path.join(HERE, "gender_wbfallback_status.txt")
IMG_ROOT = os.path.join(ROOT, "dataset", "images", "retail_gender")

DELAY = 3.0
MAX_BODY = 3_000_000
UA = {"User-Agent": "research-probe/1.0"}
PRIORITY = ["abercrombie", "hm", "nike", "zara", "hollister", "zumiez",
            "ae", "freepeople", "adidas"]

import hashlib


def sha(u):
    return hashlib.sha1(u.encode()).hexdigest()


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def main():
    # latest state per URL
    state = {}
    for ln in open(MAP):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        state[r["u"]] = r
    failed = {u: r for u, r in state.items() if not r["ok"]}
    queue_file = os.path.join(HERE, "out", "wb_queue.txt")
    if os.path.exists(queue_file):
        allowed = {ln.strip() for ln in open(queue_file) if ln.strip()}
        before = len(failed)
        failed = {u: r for u, r in failed.items() if u in allowed}
        print(f"wb_queue filter: {before} -> {len(failed)} urls", flush=True)
    # capture ts per image url (any wall capture that listed it)
    ts_for = {}
    for ln in open(PRODUCTS):
        try:
            p = json.loads(ln)
        except ValueError:
            continue
        u = p.get("image_url") or ""
        if u in failed and u not in ts_for:
            ts_for[u] = p.get("capture_ts", "")
    jobs = [(r["r"], u, ts_for.get(u, "2023")) for u, r in failed.items()]
    jobs.sort(key=lambda j: (PRIORITY.index(j[0]) if j[0] in PRIORITY else 99))
    print(f"{len(jobs)} failed urls to try via Wayback", flush=True)
    mf = open(MAP, "a")
    ok = fail = 0
    delay = DELAY          # adaptive: speed up while clean, reset on refusal
    clean_streak = 0
    for i, (retailer, url, ts) in enumerate(jobs, 1):
        h = sha(url)
        path = os.path.join(IMG_ROOT, retailer, h[:2], h + ".jpg")
        if os.path.exists(path):
            mf.write(json.dumps({"u": url, "r": retailer, "ok": True,
                                 "b": os.path.getsize(path),
                                 "via": "wayback"}) + "\n")
            ok += 1
            continue
        wb = f"http://web.archive.org/web/{ts}im_/{url}"
        got = False
        while True:                      # retry SAME item across ban windows
            try:
                req = urllib.request.Request(wb, headers=UA)
                with urllib.request.urlopen(req, timeout=20) as r:
                    body = r.read(MAX_BODY)
                if len(body) >= 2000 and body[:5] not in (b"<!DOC", b"<html"):
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    tmp = path + ".tmp"
                    with open(tmp, "wb") as f:
                        f.write(body)
                    os.rename(tmp, path)
                    got = True
                break                    # definitive answer (got or not-stored)
            except urllib.error.HTTPError:
                break                    # 404/403 = definitively not archived
            except Exception as e:
                if "refused" not in str(e).lower():
                    break                # timeout/other: count as miss, move on
                # BANNED: go fully silent, probe before touching the queue
                delay = DELAY            # refusal resets adaptive pace
                clean_streak = 0
                wait = 300
                while True:
                    status(f"banned at {i}/{len(jobs)} — silent {wait//60}min "
                           f"(wb-ok={ok})")
                    time.sleep(wait)
                    try:
                        probe = urllib.request.Request(
                            "http://web.archive.org/web/2020/https://example.com/",
                            headers=UA)
                        urllib.request.urlopen(probe, timeout=15).read(1024)
                        break            # ban lifted — resume queue
                    except Exception:
                        wait = min(wait * 2, 3600)
        if got:
            ok += 1
            mf.write(json.dumps({"u": url, "r": retailer, "ok": True,
                                 "b": os.path.getsize(path),
                                 "via": "wayback"}) + "\n")
        else:
            fail += 1
        clean_streak += 1
        if clean_streak % 200 == 0 and delay > 1.5:
            delay = max(1.5, delay - 0.5)
        if i % 50 == 0:
            mf.flush()
            status(f"{i}/{len(jobs)} wb-ok={ok} wb-fail={fail} "
                   f"delay={delay:.1f}")
        time.sleep(delay)
    mf.close()
    status(f"complete: wb-ok={ok} wb-fail={fail}")
    print(f"wayback fallback done: {ok} recovered, {fail} unrecoverable",
          flush=True)


if __name__ == "__main__":
    main()
