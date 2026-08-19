#!/usr/bin/env python3
"""Re-resolve garment types for already-extracted depop CV rows using the
seller-declared taxonomy (garment_type_listed / garment_zone_listed added by
join_depop_gender.py), and repair the rows in place.

Three phases, safe to interrupt before the rewrite:
  1. PLAN     scan vision_data/rows/{sem_pass,full_run} shards; for every
              depop row recompute resolve_garment_type with the listed
              fields (siglip fallback reconstructed from the row's stored
              sem_garment_type top-1/prob — same value the original run saw)
  2. RERUN    full pipeline (pipeline.process_product) for full_run products
              whose geometry outcome changes: previously skipped as
              NOT_LOWER_BODY but taxonomy says lower-body, or an on_model
              geometry row whose lower-body type changed (template routing).
              New rows -> full_run/rows_relisted_patch.parquet
  3. REWRITE  per shard (backed up to rows/_backup_pre_listed_types/ first):
              drop old rows of successfully re-run products; for every other
              changed row re-classify attributes from the STORED embedding
              (no image work) and update garment_type_resolved + sem_*
              columns; rows whose type left the lower-body set get geometry
              invalidated (NOT_LOWER_BODY, metrics nulled).

Semantics-only updates never touch the embedding — attribute vectors are a
pure function of (stored embedding, term bank, garment type applicability).

Run from repo root:  .venv-vision/bin/python dataset/refresh_depop_garment_types.py
"""

import glob
import json
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from common import OUT_DIR                                     # noqa: E402
from vision import config, reasons, semantics                  # noqa: E402

MANIFEST = os.path.join(OUT_DIR, "cv_manifest.jsonl")
ROWS_ROOT = os.path.join(ROOT, "vision_data", "rows")
RUNS = ("sem_pass", "full_run")
BACKUP_DIR = os.path.join(ROWS_ROOT, "_backup_pre_listed_types")
PATCH = os.path.join(ROWS_ROOT, "full_run", "rows_relisted_patch.parquet")

GEOM_NULL = {"width_profile": None, "scale_ref": None, "t_hem": None,
             "parse_confidence": None}
GEOM_NAN = ("lr_disagreement", "hip_width_raw_px", "thigh_hip_ratio",
            "knee_hip_ratio", "hem_hip_ratio", "hem_knee_ratio", "rise",
            "bagginess_score")


def load_manifest_depop():
    prods = {}
    for line in open(MANIFEST):
        r = json.loads(line)
        if r.get("source") == "depop":
            prods[r["product_id"]] = r
    return prods


def new_resolution(prod, row):
    """Recompute the garment type as the pipeline now would, using the row's
    stored siglip garment_type result as the image-model fallback."""
    top1, prob = row["sem_garment_type_top1"], row["sem_garment_type_prob"]
    sem = ({"garment_type": {"top1": top1, "prob": prob}}
           if top1 is not None and prob is not None else None)
    return semantics.resolve_garment_type(
        prod.get("category_hint"), sem,
        title=prod.get("title"), description=prod.get("description"),
        listed_type=prod.get("garment_type_listed"),
        listed_zone=prod.get("garment_zone_listed"))


def plan(prods):
    """-> (changes, rerun_pids, counts). changes: {(run, shard, row_idx):
    new_gtype} for offline updates (may include rows of rerun pids — those
    get dropped instead if the rerun succeeds)."""
    import pandas as pd
    lower = config.SEMANTICS["lower_body_types"]
    changes, rerun_pids = {}, set()
    counts = {"depop_rows": 0, "changed": 0, "not_in_manifest": 0,
              "geom_invalidated": 0, "geom_missed": 0, "geom_retemplate": 0}
    for run in RUNS:
        for shard in sorted(glob.glob(
                os.path.join(ROWS_ROOT, run, "rows_*.parquet"))):
            if os.path.abspath(shard) == os.path.abspath(PATCH):
                continue
            df = pd.read_parquet(shard)
            for idx, row in df[df["source"] == "depop"].iterrows():
                counts["depop_rows"] += 1
                prod = prods.get(row["product_id"])
                if prod is None:
                    counts["not_in_manifest"] += 1
                    continue
                new_g = new_resolution(prod, row)
                old_g = row["garment_type_resolved"]
                if isinstance(old_g, float):    # parquet null reads as NaN
                    old_g = None
                if new_g == old_g:
                    continue
                counts["changed"] += 1
                changes[(run, shard, idx)] = new_g
                if run != "full_run":
                    continue
                was_lower, is_lower = old_g in lower, new_g in lower
                if is_lower and not was_lower \
                        and row["reject_reason"] == reasons.NOT_LOWER_BODY:
                    counts["geom_missed"] += 1
                    rerun_pids.add(row["product_id"])
                elif was_lower and not is_lower and row["geometry_valid"]:
                    counts["geom_invalidated"] += 1
                elif was_lower and is_lower and row["geometry_valid"] \
                        and row["branch"] == "on_model":
                    counts["geom_retemplate"] += 1   # parse template changed
                    rerun_pids.add(row["product_id"])
    return changes, rerun_pids, counts


def rerun(prods, rerun_pids):
    """Full pipeline for products whose geometry outcome changes. Returns the
    set of pids that produced fresh rows (only those get their old rows
    dropped)."""
    from vision import pipeline, schema
    ok_pids, rows, errors = set(), [], 0
    todo = sorted(rerun_pids)
    for i, pid in enumerate(todo, 1):
        prod = prods[pid]
        try:
            new_rows = pipeline.process_product(prod)
        except Exception as e:              # noqa: BLE001 — long batch
            print(f"  rerun error {pid}: {type(e).__name__}: {e}", flush=True)
            errors += 1
            continue
        if new_rows:
            rows.extend(new_rows)
            ok_pids.add(pid)
        if i % 25 == 0:
            print(f"  rerun {i}/{len(todo)} ({len(rows)} rows, "
                  f"{errors} errors)", flush=True)
    if rows:
        schema.write_parquet(rows, PATCH)
        print(f"rerun: {len(ok_pids)}/{len(todo)} products -> {PATCH} "
              f"({len(rows)} rows, {errors} errors)", flush=True)
    return ok_pids


def reclassify_columns(row, new_g, banks):
    """sem_* column updates for one row from its stored embedding."""
    emb = np.asarray(row["embedding"], dtype=np.float32)
    sem = semantics.classify(emb, garment_type=new_g)
    out = {"garment_type_resolved": new_g}
    for cat in banks["categories"]:
        r = sem.get(cat)
        out[f"sem_{cat}_top1"] = r["top1"] if r else None
        out[f"sem_{cat}_prob"] = r["prob"] if r else None
        out[f"sem_{cat}_vector"] = (r["vector"].tolist() if r else None)
    return out


def rewrite(changes, dropped_pids):
    import pandas as pd
    banks = config.load_term_banks()
    lower = config.SEMANTICS["lower_body_types"]
    by_shard = {}
    for (run, shard, idx), new_g in changes.items():
        by_shard.setdefault(shard, []).append((idx, new_g))
    updated = dropped = 0
    for shard, items in sorted(by_shard.items()):
        run = os.path.basename(os.path.dirname(shard))
        bdir = os.path.join(BACKUP_DIR, run)
        os.makedirs(bdir, exist_ok=True)
        bpath = os.path.join(bdir, os.path.basename(shard))
        if not os.path.exists(bpath):
            shutil.copy2(shard, bpath)
        df = pd.read_parquet(shard)
        # make every sem/geometry column we may write nullable-object safe
        for idx, new_g in items:
            row = df.loc[idx]
            if row["product_id"] in dropped_pids:
                continue
            upd = reclassify_columns(row, new_g, banks)
            if row["garment_type_resolved"] in lower and new_g not in lower \
                    and row["geometry_valid"]:
                upd.update(geometry_valid=False,
                           reject_reason=reasons.NOT_LOWER_BODY, **GEOM_NULL)
                for f in GEOM_NAN:
                    upd[f] = float("nan")
            for col, val in upd.items():
                if isinstance(val, list):
                    if df[col].dtype != object:
                        df[col] = df[col].astype(object)
                    df.at[idx, col] = val
                else:
                    df.at[idx, col] = val
            updated += 1
        if dropped_pids:
            keep = ~df["product_id"].isin(dropped_pids)
            dropped += int((~keep).sum())
            df = df[keep]
        tmp = shard + ".tmp"
        df.to_parquet(tmp, index=False)
        os.replace(tmp, shard)
        print(f"  rewrote {os.path.relpath(shard, ROWS_ROOT)} "
              f"({len(items)} planned)", flush=True)
    print(f"rewrite: {updated} rows updated in place, {dropped} old rows "
          f"dropped (superseded by patch shard)", flush=True)


def main():
    prods = load_manifest_depop()
    print(f"{len(prods)} depop products in manifest", flush=True)
    changes, rerun_pids, counts = plan(prods)
    print("plan:", json.dumps(counts), flush=True)
    print(f"{len(rerun_pids)} products need a full pipeline re-run",
          flush=True)
    ok_pids = rerun(prods, rerun_pids) if rerun_pids else set()
    failed = rerun_pids - ok_pids
    if failed:
        print(f"{len(failed)} re-runs produced no rows (missing images?) — "
              f"their old rows stay, semantics updated offline", flush=True)
    rewrite(changes, ok_pids)


if __name__ == "__main__":
    main()
