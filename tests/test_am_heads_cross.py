"""am_heads_fit --feats cross (row AM-V2-CROSS-STATE): the xctx columns load, the cross rule shares the richer bars, dump refuses cross."""
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]
pytest.importorskip("lightgbm")
import am_heads_fit as F  # noqa: E402


def _row(k, with_x):
    feats = {"open_r": 0.1 * k, "peak_r": 0.2 * k, "mae_r": -0.1, "bars_since_peak": 0, "bars_open": k, "range_atr_k": 1.0}
    labels = {"censored": False, "fwd_mfe_r": 1.0, "reach_1": 1, "reach_2": 0, "stop_first": 0, "dip_recovers": 0}
    ctx = {key: 0.5 for key in ("fav_ext_r", "adv_ext_r", "range_pos", "trend_atr", "atr_ratio", "r0_atr")}
    row = {"k": k, "features": feats, "labels": labels, "ctx": ctx}
    if with_x:
        row["xctx"] = {"x_ret_fill_atr": 0.3, "x_ret6_atr": None, "x_trend_atr": -0.2, "x_atr_ratio": 1.1}
    return row


def _write(tmp_path, with_x):
    d = tmp_path / "labels"
    d.mkdir()
    rec = {"trade_key": "t1", "strategy": "s", "symbol": "ETHUSDT", "timeframe": "1h", "direction": "long", "rows": [_row(1, with_x), _row(2, with_x)]}
    with gzip.open(d / "a.jsonl.gz", "wt") as fh:
        fh.write(json.dumps(rec) + "\n")
    return d


def test_load_cross_reads_xctx_columns_and_nan_for_none(tmp_path):
    jobs = {"t1": {"entry_time": 1000.0, "exit_time": 9000.0}}
    arr, tidx, te_, tend, meta = F.load([_write(tmp_path, True)], jobs, {"1h": 3600.0}, rich=True, cross=True)
    assert set(F.XCTX_FEATS) <= set(arr) and meta["n_rows_with_xctx"] == 2
    assert np.allclose(arr["xctx_x_ret_fill_atr"], 0.3) and np.isnan(arr["xctx_x_ret6_atr"]).all()      # None -> NaN, never filled
    assert F.CROSS_FEATS == F.RICH_FEATS + F.XCTX_FEATS


def test_load_cross_without_xctx_is_all_nan_and_counts_zero(tmp_path):
    jobs = {"t1": {"entry_time": 1000.0, "exit_time": 9000.0}}
    arr, *_rest, meta = F.load([_write(tmp_path, False)], jobs, {"1h": 3600.0}, rich=True, cross=True)
    assert meta["n_rows_with_xctx"] == 0 and np.isnan(arr["xctx_x_trend_atr"]).all()


def test_cross_rule_has_its_own_id_and_the_richer_bars():
    assert F.CROSS_RULE["id"] == "RULE-AM-HEADS-CROSS-20261130" != F.RICHER_RULE["id"]
    assert {k: v for k, v in F.CROSS_RULE.items() if k != "id"} == {k: v for k, v in F.RICHER_RULE.items() if k != "id"}
    # +0.012 mean, 7 of 8 folds positive, positive holdout -> pass; the same deltas with a negative holdout do not pass
    d = [0.012] * 7 + [-0.001]
    assert F.richer_head_verdict(d, 0.01, F.CROSS_RULE) == "pass" and F.richer_head_verdict(d, -0.01, F.CROSS_RULE) == "indeterminate"


def test_dump_refuses_cross_instead_of_silently_dumping_base_heads():
    import types
    a = types.SimpleNamespace(feats="cross")
    with pytest.raises(SystemExit):
        F.dump(a)
