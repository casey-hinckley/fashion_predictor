#!/usr/bin/env python3
"""Shared infrastructure for the dataset harvest runs.

Design contract (see RUNBOOK.md):
- every long run checkpoints per unit of work and writes a heartbeat status
  file (stale mtime = stuck; watchdogs key off it)
- a STOP file in dataset/ halts every harvester gracefully at the next step
- all fetches run behind a hard thread-cap (bounds DNS/redirect/slow-drip
  hangs) and a circuit breaker that BACKS OFF then HALTS on sustained
  block signals (403/429) — the run dies before the IP gets banned
"""

import json
import os
import random
import threading
import time

import requests

DATASET_DIR = os.path.dirname(os.path.abspath(__file__))
STOP_FILE = os.path.join(DATASET_DIR, "STOP")
OUT_DIR = os.path.join(DATASET_DIR, "out")
IMG_DIR = os.path.join(DATASET_DIR, "images")
HEADERS = {"User-Agent": "research-probe/1.0"}


def status_write(name, msg):
    with open(os.path.join(DATASET_DIR, name), "w") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")


def stop_requested():
    return os.path.exists(STOP_FILE)


def jsonl_append(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def jsonl_iter(path):
    if not os.path.exists(path):
        return
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def fetch(url, deadline=75, retries=3, timeout=30, max_body=3_000_000,
          headers=None):
    """GET behind a hard thread cap. Returns (status_code, bytes|None, final_url).
    status_code is None when every attempt failed."""
    box = {}

    def run():
        for attempt in range(retries):
            try:
                r = requests.get(url, headers=headers or HEADERS,
                                 timeout=(10, timeout), stream=True,
                                 allow_redirects=True)
                if r.status_code == 200:
                    start, chunks, size = time.time(), [], 0
                    for c in r.iter_content(65536):
                        chunks.append(c)
                        size += len(c)
                        if size > max_body or time.time() - start > deadline:
                            break
                    r.close()
                    box["v"] = (200, b"".join(chunks), r.url)
                    return
                box["v"] = (r.status_code, b"", r.url)
                if r.status_code in (403, 404, 410, 429):
                    return                      # definitive; caller decides
            except requests.RequestException:
                pass
            time.sleep(2 * (attempt + 1))

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(deadline + 90)
    return box.get("v", (None, None, ""))


class Pacer:
    """Polite pacing + block-signal circuit breaker. Thread-safe: safe to
    share one instance across a ThreadPoolExecutor.

    Two DISTINCT failure classes, deliberately handled differently:

    1. BLOCK signal (403/429) from the shared host we actually connect to
       (web.archive.org for retail images, the Depop CDN for depop images).
       This is the IP-ban risk. `blocked()` escalates cooloffs and raises
       Halt once `max_strikes` accumulate without an intervening success —
       the run dies before the office IP gets banned. A success calls
       `clear_blocks()` so isolated transients don't accumulate to a false
       halt; a genuine sustained block produces no successes and halts fast.

    2. DEAD origin host — a specific upstream CDN whose assets can't be
       retrieved (old retailer image domain Wayback never archived, DNS-dead
       host, etc.). This is NOT an IP risk. `note_dead()` counts per-host
       failures and, once a host crosses `dead_host_threshold`, marks it dead
       so callers `is_dead()`-skip its remaining URLs instantly. It NEVER
       halts the run — one retailer's broken CDN must not stop everything.
       (The 2026-08-01 smoke test halted the whole 195k-product run on a
       single dead adidas CDN precisely because this distinction was missing.)
    """

    class Halt(Exception):
        pass

    def __init__(self, base_delay=2.5, jitter=0.8, max_strikes=3,
                 dead_host_threshold=12, soft_fail_limit=10, soft_cooloff=600,
                 max_soft_cycles=3):
        self.base_delay = base_delay
        self.jitter = jitter
        self.max_strikes = max_strikes
        self.dead_host_threshold = dead_host_threshold
        self.soft_fail_limit = soft_fail_limit
        self.soft_cooloff = soft_cooloff
        self.max_soft_cycles = max_soft_cycles
        self.strikes = 0
        self.soft_fails = 0
        self.soft_cycles = 0
        self.requests_made = 0
        self._lock = threading.Lock()
        self._host_fails = {}

    def wait(self):
        with self._lock:
            self.requests_made += 1
        d = self.base_delay + random.uniform(-self.jitter, self.jitter)
        if d > 0:
            time.sleep(d)

    # ---- class 1: block signals on the shared connect host (IP protection)
    def blocked(self, where=""):
        with self._lock:
            self.strikes += 1
            strikes = self.strikes
        if strikes >= self.max_strikes:
            raise Pacer.Halt(f"{strikes} block signals ({where}) with no "
                             f"intervening success — halting to protect the IP")
        time.sleep([30, 120, 300, 600][min(strikes - 1, 3)])

    def clear_blocks(self):
        with self._lock:
            self.strikes = 0

    # ---- class 2: dead upstream host (skip, never halt)
    def note_dead(self, host):
        """Record a hard (connection/timeout) failure on `host`. Returns True
        once the host is considered dead so the caller skips its rest."""
        with self._lock:
            self._host_fails[host] = self._host_fails.get(host, 0) + 1
            return self._host_fails[host] >= self.dead_host_threshold

    def is_dead(self, host):
        with self._lock:
            return self._host_fails.get(host, 0) >= self.dead_host_threshold

    def ok_host(self, host):
        with self._lock:
            if host in self._host_fails:
                self._host_fails[host] = 0

    def dead_hosts(self):
        with self._lock:
            return sorted(h for h, n in self._host_fails.items()
                          if n >= self.dead_host_threshold)

    # ---- backward-compatible API for the sequential harvesters -----------
    # (retail_harvest.py etc. predate the class-1/class-2 split above)
    def failed(self, where="", host=None):
        """host given → treat as a dead-host note (skip semantics, never
        halts here). No host → legacy global soft-failure ladder that halts
        only after sustained, repeated failure cycles."""
        if host is not None:
            self.note_dead(host)
            return
        with self._lock:
            self.soft_fails += 1
            if self.soft_fails < self.soft_fail_limit:
                return
            self.soft_cycles += 1
            self.soft_fails = 0
            cycles = self.soft_cycles
        if cycles >= self.max_soft_cycles:
            raise Pacer.Halt(f"persistent fetch failures ({where})")
        time.sleep(self.soft_cooloff)

    def ok(self, host=None):
        self.clear_blocks()
        if host is not None:
            self.ok_host(host)
        else:
            with self._lock:
                self.soft_fails = 0


def free_bytes(path="/"):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def check_disk(min_free_gb=10, path="/"):
    """Raise Pacer.Halt if free space drops below the floor. Call periodically
    during any bulk-download loop — cheaper than discovering a full disk."""
    free_gb = free_bytes(path) / 1e9
    if free_gb < min_free_gb:
        raise Pacer.Halt(f"disk free space {free_gb:.1f}GB below floor "
                         f"{min_free_gb}GB — halting before it fills")
    return free_gb


def month_of(ts):
    """YYYY-MM from a 14-digit wayback ts, epoch seconds, or epoch ms."""
    if isinstance(ts, str) and len(ts) >= 6 and ts[:6].isdigit() and not ts.isdigit():
        return f"{ts[:4]}-{ts[4:6]}"
    v = float(ts)
    if v > 1e12:
        v /= 1000.0
    lt = time.gmtime(v)
    return f"{lt.tm_year:04d}-{lt.tm_mon:02d}"


def wayback_month(ts14):
    return f"{ts14[:4]}-{ts14[4:6]}"
