#!/usr/bin/env python3
"""Concurrent Wayback image fallback with a GLOBAL ban-gate.

4 workers, ~1s pacing each (~3-4 req/s aggregate). On ANY connection-refused,
every worker freezes on a shared gate; one prober waits (5min doubling to
60min) until Wayback answers again, then all resume. Items hit during a ban
are retried, never consumed. Reads out/wb_queue.txt (built by
build_wb_queue.py); checkpoint = map records + file existence, so kill+rerun
is always safe. Heartbeat in gender_wbfallback_status.txt.
"""
import hashlib
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MAP = os.path.join(HERE, "out", "gender_images_map.jsonl")
PRODUCTS = os.path.join(HERE, "out", "gender_walls_products.jsonl")
QUEUE_FILE = os.path.join(HERE, "out", "wb_queue.txt")
EXACT_TS = os.path.join(HERE, "out", "wb_exact_ts.jsonl")
STATUS = os.path.join(HERE, "gender_wbfallback_status.txt")
IMG_ROOT = os.path.join(ROOT, "dataset", "images", "retail_gender")

WORKERS = 1
DELAY = float(os.environ.get("WB_DELAY", "3.0"))
# exact-ts fetches are 1 req/item (no redirect), so 3s ≈ old 5s load.
# 2026-08-13: Wayback throttling im_ hard (burst-then-refuse cycles) —
# run with WB_DELAY=8 on hot days.
MAX_BODY = 3_000_000
UA = {"User-Agent": "research-probe/1.0"}
PRIORITY = ["hm", "abercrombie", "hollister", "nike", "zara", "zumiez",
            "ae", "freepeople", "adidas"]


def sha(u):
    return hashlib.sha1(u.encode()).hexdigest()


def status(msg):
    with open(STATUS, "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


class BanGate:
    """All workers wait while banned; one prober clears the gate."""

    def __init__(self):
        self.open = threading.Event()
        self.open.set()
        self.lock = threading.Lock()
        self.bans = 0

    def trip(self):
        with self.lock:
            if not self.open.is_set():
                return                       # someone is already probing
            self.open.clear()
            self.bans += 1
            threading.Thread(target=self._probe, daemon=True).start()

    def _probe(self):
        wait = 300
        while True:
            status(f"BANNED (#{self.bans}) — all workers silent {wait//60}min")
            time.sleep(wait)
            try:
                req = urllib.request.Request(
                    "http://web.archive.org/web/2020/https://example.com/",
                    headers=UA)
                urllib.request.urlopen(req, timeout=15).read(1024)
                self.open.set()
                return
            except Exception:
                wait = min(wait * 2, 3600)


def main():
    state = {}
    for ln in open(MAP):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        state[r["u"]] = r
    allowed = {ln.strip() for ln in open(QUEUE_FILE) if ln.strip()}
    failed = {u: r for u, r in state.items()
              if not r["ok"] and u in allowed}
    ts_for = {}
    for ln in open(PRODUCTS):
        try:
            p = json.loads(ln)
        except ValueError:
            continue
        u = p.get("image_url") or ""
        if u in failed and u not in ts_for:
            ts_for[u] = p.get("capture_ts", "2022")
    exact = set()
    if os.path.exists(EXACT_TS):
        for ln in open(EXACT_TS):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r["u"] in failed:
                ts_for[r["u"]] = r["ts"]      # exact snapshot: no redirect
                exact.add(r["u"])
        print(f"{len(exact)} urls have exact CDX timestamps", flush=True)
    jobs = sorted(failed.items(),
                  key=lambda kv: (PRIORITY.index(kv[1]["r"])
                                  if kv[1]["r"] in PRIORITY else 99))
    q = queue.Queue()
    for u, r in jobs:
        q.put((r["r"], u, ts_for.get(u, "2022")))
    total = q.qsize()
    print(f"{total} urls queued ({WORKERS} workers)", flush=True)
    gate = BanGate()
    lock = threading.Lock()
    stats = {"ok": 0, "fail": 0, "done": 0}
    mf = open(MAP, "a")

    def worker():
        while True:
            try:
                retailer, url, ts = q.get_nowait()
            except queue.Empty:
                return
            h = sha(url)
            path = os.path.join(IMG_ROOT, retailer, h[:2], h + ".jpg")
            got = os.path.exists(path)
            while not got:
                t0 = time.time()
                gate.open.wait()
                if time.time() - t0 > 1:          # just resumed from a ban:
                    time.sleep(1 + 3 * (threading.get_ident() % 3))  # stagger
                wb = f"http://web.archive.org/web/{ts}im_/{url}"
                try:
                    req = urllib.request.Request(wb, headers=UA)
                    with urllib.request.urlopen(req, timeout=20) as r:
                        body = r.read(MAX_BODY)
                    if (len(body) >= 2000
                            and body[:5] not in (b"<!DOC", b"<html")):
                        os.makedirs(os.path.dirname(path), exist_ok=True)
                        tmp = path + f".tmp{threading.get_ident()}"
                        with open(tmp, "wb") as f:
                            f.write(body)
                        os.rename(tmp, path)
                        got = True
                    break
                except urllib.error.HTTPError:
                    break                     # definitively not archived
                except Exception as e:
                    if "refused" in str(e).lower():
                        gate.trip()           # retry same item after gate
                        continue
                    break                     # timeout etc. — move on
            with lock:
                stats["done"] += 1
                stats["ok" if got else "fail"] += 1
                if got:
                    mf.write(json.dumps({"u": url, "r": retailer, "ok": True,
                                         "b": os.path.getsize(path),
                                         "via": "wayback"}) + "\n")
                if stats["done"] % 50 == 0:
                    mf.flush()
                    status(f"{stats['done']}/{total} wb-ok={stats['ok']} "
                           f"wb-fail={stats['fail']} bans={gate.bans}")
            time.sleep(DELAY)

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(WORKERS)]
    for k, t in enumerate(threads):
        t.start()
        time.sleep(3 * (k + 1))            # staggered start, no burst
    for t in threads:
        t.join()
    mf.close()
    status(f"complete: wb-ok={stats['ok']} wb-fail={stats['fail']} "
           f"bans={gate.bans}")
    print(f"done: {stats['ok']} recovered, {stats['fail']} missed, "
          f"{gate.bans} ban events", flush=True)


if __name__ == "__main__":
    main()
