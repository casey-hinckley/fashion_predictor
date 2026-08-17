"""Pattern-pipeline CLI. Mirrors ``vision.cli`` but geometry-free.

  python3 -m vision.patterns.cli run     [--limit N] [--source revolve ...] [--out P]
  python3 -m vision.patterns.cli trend   --rows P [--period M] [--aggregate mean]
                                         [--include-detail-crops]
  python3 -m vision.patterns.cli validate --rows P
  python3 -m vision.patterns.cli banks                 # show vocab + fingerprint

Run from the repo root (fashion_predictor/).
"""

import argparse
import json
import sys


def cmd_run(args):
    from . import pipeline
    res = pipeline.run_manifest(args.manifest, args.out, args.limit,
                                sources=args.source or None)
    print(f"{res['rows']} rows from {res['products']} products "
          f"-> {res['out_path']}")
    if res["errors"]:
        print(f"{len(res['errors'])} product errors:", file=sys.stderr)
        for e in res["errors"][:20]:
            print(f"  {e['product_id']}: {e['error']}", file=sys.stderr)


def cmd_trend(args):
    from . import analysis
    cfg = dict(analysis.TREND)
    cfg["period"] = args.period
    cfg["aggregate"] = args.aggregate
    if args.include_detail_crops:
        cfg["exclude_modes"] = []
    res = analysis.summarize(args.rows, cfg)
    print(f"target='{res['target_term']}' prob_min={res['prob_min']} "
          f"aggregate={res['aggregate']}")
    cols = ["source", "period", "n_products", "n_target", "target_share",
            "mean_target_prob"]
    print(res["table"][cols].to_string(index=False))


def cmd_validate(args):
    import pandas as pd
    from . import validate
    df = pd.read_parquet(args.rows)
    print(json.dumps(validate.validate_rows(df), indent=2, default=str))


def cmd_banks(args):
    from . import config
    bank = config.load_bank()
    print(f"pattern_vocab_version: {bank.get('pattern_vocab_version')}")
    print(f"fingerprint:           {config.fingerprint(bank)}")
    print(f"target_term:           {config.TARGET_TERM}")
    print(f"template:              {bank['categories']['pattern']['template']}")
    print("terms:")
    for t in config.pattern_terms(bank):
        print(f"  - {t}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vision.patterns")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run")
    p.add_argument("--manifest", default=None)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--source", action="append",
                   help="restrict to source slug(s); repeatable")
    p.add_argument("--out", default=None)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("trend")
    p.add_argument("--rows", required=True)
    p.add_argument("--period", default="M")
    p.add_argument("--aggregate", default="mean", choices=["mean", "max"])
    p.add_argument("--include-detail-crops", action="store_true")
    p.set_defaults(fn=cmd_trend)

    p = sub.add_parser("validate")
    p.add_argument("--rows", required=True)
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("banks")
    p.set_defaults(fn=cmd_banks)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
