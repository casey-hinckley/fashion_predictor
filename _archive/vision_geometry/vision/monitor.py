"""Rejection / disagreement monitoring (§2.5, §3.5, §3.6 secondary).

Baggy items are more likely photographed worn — rejection is NON-RANDOM and
correlated with the trend variable. This log, stratified by (source, month,
siglip silhouette label), is the only way to detect/reweight that bias. A
retailer photography refresh also shows up here first (per-retailer monthly
rejection spike) and would otherwise masquerade as a trend signal.

Every geometry attempt is logged — accepts and rejects — so rates have
denominators.
"""

import json
import os
import time

from . import config

EVENTS_FILE = os.path.join(config.LOG_DIR, "geometry_events.jsonl")


def log_geometry_event(product, branch, valid, reject_reason,
                       silhouette_top1=None, path=None):
    config.ensure_dirs()
    month = str(product.get("first_seen_date") or "")[:7] or None
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "product_id": str(product.get("product_id")),
        "source": product.get("source"),
        "branch": branch,
        "month": month,
        "silhouette": silhouette_top1,
        "valid": bool(valid),
        "reject_reason": reject_reason,
        "pipeline_version": config.PIPELINE_VERSION,
    }
    with open(path or EVENTS_FILE, "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def log_disagreement(product, kind, a, b, path=None):
    """kind e.g. "parser_vs_siglip_garment_type" — a rising monthly rate is
    either the trend leaking into the error term or domain shift; surface it,
    never silently absorb it."""
    config.ensure_dirs()
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "product_id": str(product.get("product_id")),
        "source": product.get("source"),
        "month": str(product.get("first_seen_date") or "")[:7] or None,
        "kind": kind, "a": a, "b": b,
        "pipeline_version": config.PIPELINE_VERSION,
    }
    p = path or os.path.join(config.LOG_DIR, "disagreements.jsonl")
    with open(p, "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def rejection_report(path=None):
    """Rejection rates stratified by (source, month, silhouette) and reason
    counts per (source, month). Returns dict of pandas DataFrames."""
    import pandas as pd
    p = path or EVENTS_FILE
    if not os.path.exists(p):
        return {}
    df = pd.read_json(p, lines=True)
    if df.empty:
        return {}
    by_stratum = (df.groupby(["source", "month", "silhouette"], dropna=False)
                    .agg(n=("valid", "size"),
                         rejected=("valid", lambda v: int((~v).sum())))
                    .assign(reject_rate=lambda d: d.rejected / d.n)
                    .reset_index())
    by_reason = (df[~df.valid]
                 .groupby(["source", "month", "reject_reason"])
                 .size().rename("n").reset_index())
    monthly = (df.groupby(["source", "month"])
                 .agg(n=("valid", "size"),
                      reject_rate=("valid", lambda v: float((~v).mean())))
                 .reset_index())
    return {"by_stratum": by_stratum, "by_reason": by_reason,
            "monthly": monthly}
