"""Stage-by-stage CLI. Every stage caches by image hash, so re-running a
downstream stage never re-runs upstream ones.

  python -m vision.cli route    --manifest dataset/out/cv_manifest.jsonl
  python -m vision.cli depop    [--limit N]        # flat-lay geometry only
  python -m vision.cli retail   [--limit N]        # on-model geometry only
  python -m vision.cli run      [--limit N] [--out rows.parquet]   # full
  python -m vision.cli validate --rows vision_data/rows/rows.parquet
  python -m vision.cli report                       # rejection monitoring
  python -m vision.cli calibrate --anchor-rows vision_data/rows/rows_anchors.parquet
  python -m vision.cli archetypes --rows vision_data/rows/rows_anchors.parquet
"""

import argparse
import json
import sys


def _products(args):
    from . import pipeline
    for i, p in enumerate(pipeline.iter_manifest(args.manifest)):
        if args.limit is not None and i >= args.limit:
            return
        yield p


def cmd_route(args):
    from . import routing
    counts = {}
    for prod in _products(args):
        for p in prod.get("image_paths", []):
            mode = routing.classify_image(p)["mode"]
            counts[mode] = counts.get(mode, 0) + 1
    print(json.dumps(counts, indent=2))


def cmd_depop(args):
    from . import depop_geometry
    ok = bad = 0
    for prod in _products(args):
        if prod.get("source") != "depop":
            continue
        for p in prod.get("image_paths", []):
            g = depop_geometry.geometry_stage(p, force=args.force)
            ok += bool(g["ok"])
            bad += not g["ok"]
    print(f"flat-lay geometry: {ok} valid, {bad} rejected")


def cmd_retail(args):
    from . import pipeline
    n = 0
    for prod in _products(args):
        if prod.get("source") == "depop":
            continue
        pipeline._on_model_row(prod, prod.get("image_paths", []))
        n += 1
    print(f"retail branch: {n} products processed")


def cmd_run(args):
    from . import pipeline
    res = pipeline.run_manifest(args.manifest, args.out, args.limit)
    print(f"{res['rows']} rows -> {res['out_path']}")
    if res["errors"]:
        print(f"{len(res['errors'])} product errors:", file=sys.stderr)
        for e in res["errors"][:20]:
            print(f"  {e['product_id']}: {e['error']}", file=sys.stderr)


def cmd_validate(args):
    import pandas as pd
    from . import validate_retail
    df = pd.read_parquet(args.rows)
    reports = validate_retail.validate_rows(df)
    print(json.dumps(reports, indent=2, default=str))
    if args.plots:
        for p in validate_retail.plot_distributions(df):
            print(f"wrote {p}")


def cmd_trend(args):
    from . import analysis
    analysis.TREND["period"] = args.period
    res = analysis.summarize(args.rows)
    print(f"baggy score threshold: {res['threshold']}")
    print(res["table"].to_string(index=False))


def cmd_calibrate(args):
    from . import cut_calibration
    calib = cut_calibration.build_calibration(args.anchor_rows,
                                             min_n=args.min_n)
    path = cut_calibration.save_calibration(calib, args.out)
    print(f"calibration saved -> {path}")
    print(json.dumps(calib["distributions"], indent=2))
    if calib["dropped_labels"]:
        print(f"dropped (too few geometry-valid anchors): "
              f"{calib['dropped_labels']}", file=sys.stderr)
    sep = cut_calibration.validate_separation(args.anchor_rows)
    print(f"\nseparation check (baggy/wide-leg vs skinny/slim on anchors): "
          f"{json.dumps(sep)}")


def cmd_archetypes(args):
    from . import cut_calibration, cut_clusters
    label_fn = cut_calibration.extract_fit_label if args.title_labels else None
    arch = cut_clusters.discover_archetypes(
        args.rows, k_range=range(args.k_min, args.k_max + 1),
        title_label_fn=label_fn)
    path = cut_clusters.save_archetypes(arch, args.out)
    print(f"archetypes saved -> {path}")
    print(cut_clusters.describe_archetypes(arch))


def cmd_report(args):
    from . import monitor
    rep = monitor.rejection_report()
    if not rep:
        print("no geometry events logged yet")
        return
    for name, df in rep.items():
        print(f"\n== {name} ==")
        print(df.to_string(index=False))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vision")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in [("route", cmd_route), ("depop", cmd_depop),
                     ("retail", cmd_retail), ("run", cmd_run)]:
        p = sub.add_parser(name)
        p.add_argument("--manifest", default=None)
        p.add_argument("--limit", type=int, default=None)
        p.add_argument("--force", action="store_true")
        if name == "run":
            p.add_argument("--out", default=None)
        p.set_defaults(fn=fn)
    p = sub.add_parser("validate")
    p.add_argument("--rows", required=True)
    p.add_argument("--plots", action="store_true")
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("report")
    p.set_defaults(fn=cmd_report)
    p = sub.add_parser("trend")
    p.add_argument("--rows", required=True)
    p.add_argument("--period", default="M")
    p.set_defaults(fn=cmd_trend)
    p = sub.add_parser("calibrate")
    p.add_argument("--anchor-rows", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--min-n", type=int, default=8)
    p.set_defaults(fn=cmd_calibrate)
    p = sub.add_parser("archetypes")
    p.add_argument("--rows", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--k-min", type=int, default=2)
    p.add_argument("--k-max", type=int, default=6)
    p.add_argument("--title-labels", action="store_true",
                   help="cross-tab clusters against title fit-words (naming "
                        "aid only — never influences clustering)")
    p.set_defaults(fn=cmd_archetypes)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
