"""DESK-MERGED-SETUP-BUILD item 5: cash-like ETFs (BIL/SHV ex-distribution drops) are excluded from the screens and named."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))

import desk_macro_analysis as dma  # noqa: E402
import desk_macro_packet as dmp  # noqa: E402


def _sym(ret1, ret5=0.0):
    return {"read_state": "measured", "atr14_pct": 1.0, "ret_1d_pct": ret1, "ret_5d_pct": ret5, "range_last_atr": 0.5}


def test_a_cash_like_ex_distribution_drop_is_not_the_biggest_mover_and_is_named():
    prices = {"symbols": {"SPY": _sym(-0.5), "QQQ": _sym(0.4), "BIL": _sym(-9.0), "SHV": _sym(-8.0)}}
    out = dmp.part_screen(prices)
    movers = [r["symbol"] for r in out["down_1d"] + out["up_1d"]]
    assert "BIL" not in movers and "SHV" not in movers
    assert out["excluded_cash_like"] == ["BIL", "SHV"] and out["read_state"] == "measured"


def test_only_cash_like_symbols_is_could_not_look_with_the_names_kept():
    out = dmp.part_screen({"symbols": {"BIL": _sym(-9.0)}})
    assert out["read_state"] == "could_not_look" and out["excluded_cash_like"] == ["BIL"]


def test_rv_screen_skips_cash_like_and_names_them():
    base = [100.0 + i * 0.1 for i in range(61)]
    shocked = base[:-1] + [base[-1] * 0.9]
    pk = {"parts": {"prices": {"symbols": {
        "SPY": {"read_state": "measured", "closes_61": base},
        "BIL": {"read_state": "measured", "closes_61": shocked},
        "XLU": {"read_state": "measured", "closes_61": [x * 1.01 + (i % 3) * 0.05 for i, x in enumerate(base)]}}}}}
    out = dma.part_rv_screen(pk)
    assert "BIL" not in {r["symbol"] for r in out.get("rich", []) + out.get("cheap", [])}
    assert out["excluded_cash_like"] == ["BIL"]
