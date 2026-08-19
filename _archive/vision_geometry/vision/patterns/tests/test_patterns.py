"""Model-free tests for the pattern pipeline — the aggregation, trend, and
validation logic on synthetic vectors. No torch/SigLIP/images required.

    python3 -m vision.patterns.tests.test_patterns      # or pytest
"""

import numpy as np
import pandas as pd

from .. import analysis, config, validate

TERMS = config.pattern_terms()
TI = config.target_index()          # index of "polka dot"
STRIPE_I = TERMS.index("striped")
SOLID_I = TERMS.index("solid color")


def _vec(peak_idx, peak=0.8):
    """A softmax-like vector peaked at one term."""
    v = np.full(len(TERMS), (1.0 - peak) / (len(TERMS) - 1), dtype=np.float32)
    v[peak_idx] = peak
    return v


def _row(pid, source, vec, title, date, mode="on_model"):
    top = int(np.argmax(vec))
    return {
        "product_id": pid, "source": source, "image_path": f"/x/{pid}.jpg",
        "image_hash": pid, "presentation_mode": mode, "title": title,
        "price": 10.0, "currency": "USD", "first_seen_date": date,
        "snapshot_date": date, "category_hint": None,
        "pattern_top1": TERMS[top], "pattern_prob": float(vec[top]),
        "pattern_vector": vec, "target_term": config.TARGET_TERM,
        "target_prob": float(vec[TI]),
        "is_target_image": bool(TERMS[top] == config.TARGET_TERM
                                and vec[top] >= config.DETECT["prob_min"]),
        "embedding": np.zeros(4, np.float32),
        "pattern_pipeline_version": "test", "pattern_vocab_version": "v1",
        "pattern_terms": "|".join(TERMS), "siglip": "test",
    }


def _frame(rows):
    return pd.DataFrame(rows)


def test_aggregate_flags_polka_products():
    df = _frame([
        _row("a", "revolve", _vec(TI), "Polka Dot Midi Dress", "2026-01-15"),
        _row("b", "revolve", _vec(STRIPE_I), "Striped Tee", "2026-01-20"),
        _row("c", "revolve", _vec(SOLID_I), "Black Trousers", "2026-01-22"),
    ])
    prod = analysis.aggregate_products(df)
    flags = dict(zip(prod["product_id"], prod["is_target"]))
    assert flags["a"] is np.True_ or flags["a"], flags
    assert not flags["b"] and not flags["c"], flags


def test_mean_aggregation_across_images():
    # product with two images: one polka, one solid -> mean still polka-peaked
    df = _frame([
        _row("a", "revolve", _vec(TI, 0.9), "Dot Dress", "2026-02-01"),
        _row("a", "revolve", _vec(SOLID_I, 0.5), "Dot Dress", "2026-02-01"),
        _row("b", "revolve", _vec(SOLID_I), "Plain", "2026-02-02"),
    ])
    prod = analysis.aggregate_products(df, {**analysis.TREND,
                                            "aggregate": "mean"})
    assert len(prod) == 2
    assert bool(prod.set_index("product_id").loc["a", "is_target"])


def test_detail_crops_excluded_but_not_orphaning_product():
    # product 'a' has ONLY a detail crop -> must not vanish (fallback keeps it)
    df = _frame([
        _row("a", "revolve", _vec(TI), "Dot Top", "2026-03-01",
             mode="detail_crop"),
        _row("b", "revolve", _vec(TI), "Dot Top", "2026-03-01",
             mode="on_model"),
        _row("b", "revolve", _vec(SOLID_I), "Dot Top", "2026-03-01",
             mode="detail_crop"),
    ])
    prod = analysis.aggregate_products(df)
    assert set(prod["product_id"]) == {"a", "b"}


def test_trend_table_shares_sum_and_target():
    rows = []
    for i in range(6):
        rows.append(_row(f"p{i}", "revolve", _vec(TI), "Polka", "2026-01-10"))
    for i in range(4):
        rows.append(_row(f"s{i}", "revolve", _vec(STRIPE_I), "Stripe",
                         "2026-01-11"))
    out = analysis.trend_table(_frame(rows))
    row = out[(out.source == "revolve") & (out.period == "2026-01")].iloc[0]
    assert row["n_products"] == 10
    assert row["n_target"] == 6
    assert abs(row["target_share"] - 0.6) < 1e-9
    share_cols = [c for c in out.columns if c.startswith("share__")]
    assert abs(out[share_cols].iloc[0].sum() - 1.0) < 1e-6


def test_validate_auc_separates():
    rows = []
    for i in range(15):
        rows.append(_row(f"pos{i}", "revolve", _vec(TI, 0.85),
                         "Polka Dot Blouse", "2026-01-10"))
    for i in range(15):
        rows.append(_row(f"neg{i}", "revolve", _vec(STRIPE_I, 0.85),
                         "Striped Shirt", "2026-01-11"))
    rep = validate.validate_rows(_frame(rows))["revolve"]
    assert rep["n_title_pos"] == 15 and rep["n_title_neg"] == 15
    assert rep["auc"] > 0.95, rep
    assert rep["trustworthy"], rep


def test_title_label():
    assert validate.title_label("Polka-dot mini dress") == 1
    assert validate.title_label("Striped linen shirt") == 0
    assert validate.title_label("Black skinny jeans") is None


def _run():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"  ok {fn.__name__}")
    print(f"{len(fns)} passed")


if __name__ == "__main__":
    _run()
