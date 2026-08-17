"""Paced sequential page fetcher, built to survive a 30-40h Wayback crawl.

Design (learned the hard way + IA crawling folklore):
- Single worker, fixed-ish pace. Concurrency doesn't raise throughput at
  Wayback's per-IP ceiling; it just trips the temporary IP ban faster.
- Failure = state machine, not a retry. On any failure (429, 5xx,
  ConnectionError - the block manifests as instant connection refusal), STOP
  for a long cooldown; hammering during a ban extends it. Resume at half
  speed, ramp back up slowly.
- Adaptive pacing finds the day's real ceiling: after every `streak` clean
  fetches the delay tightens 10%; any failure doubles it.
- Checkpoint per page: HTML hits disk immediately (write-then-rename);
  re-runs skip existing files, so interruption costs nothing.

Every failure and cooldown is timestamped in the progress log - if 429s
cluster at certain hours, shift the schedule (overnight US is gentler).
"""

import os
import time
import requests
from datetime import datetime, timezone

from depop_backfill import WB, UA

# one keep-alive session for the whole crawl: reusing the TCP/TLS connection
# avoids per-request handshakes, which IA's load balancer resets far more
# readily than traffic on an established connection
_session = requests.Session()
_session.headers.update(UA)


class Pacer:
    def __init__(self, base_delay=4.5, min_delay=2.5, max_delay=90.0,
                 streak=20, cooldown=360.0, max_cooldown=1800.0):
        self.delay = base_delay
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.streak = streak
        self.cooldown = cooldown
        self.max_cooldown = max_cooldown
        self._clean = 0
        self._consec_fails = 0

    def ok(self):
        self._clean += 1
        self._consec_fails = 0
        if self._clean >= self.streak:
            self._clean = 0
            self.delay = max(self.delay * 0.9, self.min_delay)
        return self.delay

    def fail(self):
        """Returns cooldown seconds to sleep. Consecutive failures escalate
        the cooldown; the working delay doubles (half speed) for the resume."""
        self._clean = 0
        self._consec_fails += 1
        self.delay = min(self.delay * 2, self.max_delay)
        return min(self.cooldown * self._consec_fails, self.max_cooldown)


def _log(logf, msg):
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    with open(logf, "a") as f:
        f.write(line + "\n")


def _fetch_classified(original_url, timestamp):
    """One fetch attempt, classified so the pacer reacts proportionately.
    Returns (html_or_None, kind):
      ok       - saved
      banlike  - connection refused / 429 / 503: back off hard (cooldown)
      slow     - read timeout etc: Wayback hiccup, skip page, tiny penalty
      dead     - other HTTP status (404, ...): page is gone, no penalty
    Treating every failure as ban-like cost a 6-min cooldown per transient
    stall - at ~5% of pages, that alone would have added ~150h."""
    url = f"{WB}/{timestamp}id_/{original_url}"
    try:
        r = _session.get(url, timeout=(10, 30))
    except requests.exceptions.ConnectionError:
        return None, "banlike"
    except requests.RequestException:
        return None, "slow"
    if r.status_code == 200:
        return r.text, "ok"
    if r.status_code in (429, 503):
        return None, "banlike"
    return None, "dead"


def fetch_paced(rows, pages_dir, log_path, pacer=None, log_every=25,
                max_banlike_per_url=3, ban_window=90.0):
    # ban_window: natural connection-churn resets arrive ~every 4-6 min, so a
    # wide window pairs unrelated resets into false bans. 90s means only "the
    # 30s retry of a just-reset URL failed too" confirms a ban - matching the
    # real signature (every request refused back-to-back).
    """Fetch rows sequentially with adaptive pacing. Skips files already on
    disk. Ban-like failures cool down and RETRY the same URL (it wasn't the
    page's fault); slow/dead pages are skipped without a cooldown - a later
    re-run picks up the slow ones. Returns (n_saved, n_skipped)."""
    os.makedirs(pages_dir, exist_ok=True)
    pacer = pacer or Pacer()
    n_saved = n_slow = n_dead = n_cached = 0
    t0 = time.time()

    from collections import deque
    queue = deque(rows)
    ban_retries = {}
    last_banlike = 0.0
    last_banlike_url = None
    total = len(rows)

    while queue:
        r = queue.popleft()
        slug = r["original"].rstrip("/").rsplit("/", 1)[-1]
        fpath = os.path.join(pages_dir, f"{r['timestamp']}__{slug}.html")
        if os.path.exists(fpath):
            n_cached += 1
            continue

        html, kind = _fetch_classified(r["original"], r["timestamp"])

        if kind == "ok":
            tmp = fpath + ".part"
            with open(tmp, "w") as f:
                f.write(html)
            os.replace(tmp, fpath)
            n_saved += 1
            if n_saved % log_every == 0:
                rate = n_saved / max(time.time() - t0, 1)
                eta_h = len(queue) / max(rate, 1e-9) / 3600
                _log(log_path,
                     f"{n_saved} saved ({n_cached} cached, {n_slow} slow-skipped, "
                     f"{n_dead} dead) | {rate:.2f}/s | delay {pacer.delay:.1f}s | "
                     f"~{eta_h:.1f}h left")
            time.sleep(pacer.ok())

        elif kind == "banlike":
            tries = ban_retries.get(r["original"], 0) + 1
            ban_retries[r["original"]] = tries
            now = time.time()
            # Isolated connection resets are IA background churn, not a ban
            # (the same URL fetches fine seconds later); a real ban refuses
            # everything back-to-back. Confirm a ban only when the 30s retry
            # of the SAME url fails again inside ban_window - unrelated
            # resets on different URLs stay cheap.
            recent = (now - last_banlike < ban_window
                      and last_banlike_url == r["original"])
            last_banlike = now
            last_banlike_url = r["original"]
            if recent:
                cool = pacer.fail()
                _log(log_path,
                     f"BAN-CONFIRMED {r['original']} (try {tries}) -> "
                     f"cooldown {cool:.0f}s, delay now {pacer.delay:.1f}s")
                time.sleep(cool)
            else:
                _log(log_path,
                     f"RESET {r['original']} (try {tries}) -> 30s pause, "
                     f"delay unchanged {pacer.delay:.1f}s")
                time.sleep(30)
            if tries < max_banlike_per_url:
                queue.appendleft(r)      # retry same URL
            else:
                n_slow += 1              # give up on it this run

        elif kind == "slow":
            n_slow += 1
            pacer.delay = min(pacer.delay * 1.2, pacer.max_delay)
            _log(log_path, f"SLOW-SKIP {r['original']} "
                           f"(delay bumped to {pacer.delay:.1f}s)")
            time.sleep(pacer.delay)

        else:  # dead
            n_dead += 1
            time.sleep(pacer.ok())

    _log(log_path, f"run done: {n_saved} saved, {n_cached} already cached, "
                   f"{n_slow} slow-skipped (re-run to retry), {n_dead} dead, "
                   f"of {total} requested")
    return n_saved, n_slow
