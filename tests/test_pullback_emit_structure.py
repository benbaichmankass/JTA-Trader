"""backtest_pullback --emit-structure (row AFFORDABILITY-PROXY-QQQM): an OPT-IN additive emit field; off = byte-identical rows, on = no behaviour change."""
import importlib.util
import json
import os
import sys

import pytest

pd = pytest.importorskip("pandas")
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO)
_spec = importlib.util.spec_from_file_location("_pb_struct", os.path.join(_REPO, "scripts/backtest_pullback.py"))
PB = importlib.util.module_from_spec(_spec)
sys.modules["_pb_struct"] = PB
_spec.loader.exec_module(PB)

BASE = dict(trend_lookback=40, pullback_lookback=10, pullback_frac=0.5, atr_period=14, atr_stop_mult=2.5, trail_mult=5.0,
            timeout_bars=200, cooldown_bars=1, timeframe="5min", symbol="BTCUSDT")


def _candles():
    df = pd.read_csv(os.path.join(_REPO, "data/backtest_candles.csv"))
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return (df.set_index("timestamp").resample("5min", label="right", closed="right")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna().reset_index())


def _rows(p):
    return [json.loads(ln) for ln in open(p) if ln.strip()]


def test_emit_structure_is_off_by_default_and_changes_no_trade(tmp_path):
    off, on = str(tmp_path / "off.jsonl"), str(tmp_path / "on.jsonl")
    s_off = PB.run_backtest(_candles(), **BASE, emit_path=off)
    s_on = PB.run_backtest(_candles(), **BASE, emit_path=on, emit_structure=True)
    ro, rn = _rows(off), _rows(on)
    assert ro and len(ro) == len(rn) and s_off["total_trades"] > 0
    assert all("range_top_r" not in r for r in ro)                                   # default rows carry no new key (the goldens)
    assert all(isinstance(r["range_top_r"], float) for r in rn)
    assert [{k: v for k, v in r.items() if k != "range_top_r"} for r in rn] == ro     # nothing else moves
    assert s_off["total_trades"] == s_on["total_trades"]


def test_range_top_r_is_the_favourable_edge_distance_in_r(tmp_path):
    p = str(tmp_path / "on.jsonl")
    PB.run_backtest(_candles(), **BASE, emit_path=p, emit_structure=True)
    for r in _rows(p):
        risk = abs(float(r["entry"]) - float(r["sl"]))
        assert risk > 0 and r["range_top_r"] * risk > -1e-9 * max(1.0, abs(float(r["entry"])))   # at or beyond the entry, never behind it
