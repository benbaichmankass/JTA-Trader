#!/usr/bin/env python3
# wiring: scripts/ops/build_strategy_evidence.py (build_record stamps net_r_oos_markout_adjusted beside net_r_oos); tests/test_markout_adjust.py. Row COST-STACK-MARKOUT-TERM (lane INFRA-BUILD-20261128).
"""REPORT-ONLY markout-adjusted net R: the unseen +1 h markout cost RQ-20261118-a5b3-03 measured, charged to a trade list beside its net R.

WHAT. The harness cost stacks (fee + slippage + funding) leave out a term the journal also never saw: the +1 h markout of a fill
against its mid ("UNDERSTATED: pooled +1 h (markout cost - recorded cost) +3.78 bps, CI [+0.36, +7.34]", n 2,375 fills over 1,189 trades,
``research/results/RQ-20261118-a5b3-03``). This module charges that gap to every trade of a list, ``fills_per_trade`` (2: entry and exit)
x ``gap_bps_per_fill`` x (entry / risk) in R, and returns the adjusted pooled net R BESIDE the unadjusted one. Operator 2026-11-25 (W48 planning
doc, Q5, verbatim choice): "Report it beside the current net for 2 weeks, then decide (Recommended)". **Nothing grades on it**; a grader that
reads ``net_r_oos`` is unchanged.

WHAT IT IS NOT. The gap is a POOLED ESTIMATE (provenance ESTIMATED): 1,790 of the 2,375 fills are bybit_1 (demo) fills, the per-account means
range from +1.2 bps (bybit_1) to +167 bps (alpaca_live, n 8), and equities, futures and options are barely represented. Applying one number to
every leg is a placeholder for a per-venue term, and the record says so (``population``). The CI bound is carried (``gap_bps_lo`` / ``_hi``) so a
reader sees the adjusted net at both ends.

    python3 scripts/research/markout_adjust.py --self-test
    python3 scripts/research/markout_adjust.py --trades A__trades.jsonl        # prints the adjusted net for one trade file
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
RESULT_GLOB = "research/results/RQ-20261118-a5b3-03/*.jsonl"
FILLS_PER_TRADE = 2


def load_gap(root: Path = REPO) -> Dict[str, Any]:
    """The committed pooled +1 h gap, read from the unit's result row. ``{"read_state": "could_not_look"}`` when it is absent or unreadable:
    never a guessed 0 (RULE ONE: a count that reads 0 may mean we could not look)."""
    for p in sorted(glob.glob(str(root / RESULT_GLOB))):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                m = json.loads(fh.readline())["measurement"]
            g = m["pooled_gap_1h"]
            return {"read_state": "measured", "gap_bps_per_fill": float(g["mean"]), "gap_bps_lo": float(g["lo"]), "gap_bps_hi": float(g["hi"]),
                    "n_fills": int(g["n"]), "n_trades": int(g.get("trades") or 0), "source": str(Path(p).relative_to(root)), "provenance": "ESTIMATED"}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return {"read_state": "could_not_look", "gap_bps_per_fill": None, "source": RESULT_GLOB}


def extra_cost_r(trade: Dict[str, Any], gap_bps: float, fills: int = FILLS_PER_TRADE) -> Optional[float]:
    """R charged to one trade: fills x gap (bps of the entry price) / the stop distance (as a share of the entry). None when the row has no usable
    entry / risk (counted by the caller, never charged as 0)."""
    try:
        entry, risk = abs(float(trade["entry"])), abs(float(trade["risk"]))
    except (KeyError, TypeError, ValueError):
        return None
    if entry <= 0 or risk <= 0:
        return None
    return fills * gap_bps / 1e4 * entry / risk


def adjust(trades: List[Dict[str, Any]], gap: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """``{net_r_oos_markout_adjusted, markout_adjustment}``. Every field is None / could_not_look rather than a fabricated number."""
    gap = gap if gap is not None else load_gap()
    base: Dict[str, Any] = {"read_state": gap.get("read_state"), "fills_per_trade": FILLS_PER_TRADE, "report_only": True,
                            "population": ("pooled +1 h markout-minus-recorded-cost gap over 2,375 closed journal fills / 1,189 trades "
                                           "(RQ-20261118-a5b3-03); 1,790 of the fills are bybit_1; applied to every leg as a PLACEHOLDER for a per-venue term")}
    if gap.get("read_state") != "measured" or not trades:
        return {"net_r_oos_markout_adjusted": None, "markout_adjustment": {**base, "read_state": gap.get("read_state") if trades else "no_trades"}}
    ex = [extra_cost_r(t, gap["gap_bps_per_fill"]) for t in trades]
    ok = [e for e in ex if e is not None]
    if not ok:
        return {"net_r_oos_markout_adjusted": None, "markout_adjustment": {**base, "read_state": "rows_lack_entry_or_risk", "n_trades_unadjustable": len(trades)}}
    net = sum(float(t.get("net_r") or 0.0) for t in trades)
    lo = sum(extra_cost_r(t, gap["gap_bps_lo"]) or 0.0 for t in trades)
    hi = sum(extra_cost_r(t, gap["gap_bps_hi"]) or 0.0 for t in trades)
    return {"net_r_oos_markout_adjusted": round(net - sum(ok), 4),
            "markout_adjustment": {**base, "read_state": "measured", "gap_bps_per_fill": gap["gap_bps_per_fill"], "gap_bps_lo": gap["gap_bps_lo"],
                                   "gap_bps_hi": gap["gap_bps_hi"], "source": gap["source"], "n_trades_adjusted": len(ok),
                                   "n_trades_unadjustable": len(trades) - len(ok), "total_extra_cost_r": round(sum(ok), 4),
                                   "mean_extra_cost_r": round(sum(ok) / len(ok), 4),
                                   "net_r_oos_adjusted_at_ci_ends": [round(net - hi, 4), round(net - lo, 4)], "provenance": "ESTIMATED"}}


def _self_test() -> None:
    gap = {"read_state": "measured", "gap_bps_per_fill": 4.0, "gap_bps_lo": 0.0, "gap_bps_hi": 8.0, "n_fills": 10, "n_trades": 5, "source": "x"}
    # a trade whose stop is 1 % of the entry: 2 fills x 4 bps / 100 bps = 0.08 R
    t = {"entry": 100.0, "risk": 1.0, "net_r": 1.0}
    assert abs(extra_cost_r(t, 4.0) - 0.08) < 1e-12
    r = adjust([t, {**t, "net_r": -1.0}], gap)
    assert r["net_r_oos_markout_adjusted"] == round(0.0 - 0.16, 4), r
    m = r["markout_adjustment"]
    assert m["n_trades_adjusted"] == 2 and m["report_only"] and m["net_r_oos_adjusted_at_ci_ends"] == [round(-0.32, 4), 0.0], m
    # a tighter stop costs more R for the same bps: the adjustment is a COST-per-R effect, not a flat per-trade number
    assert extra_cost_r({"entry": 100.0, "risk": 0.5}, 4.0) == 2 * extra_cost_r(t, 4.0)
    # no usable entry/risk: counted, never charged as 0
    assert extra_cost_r({"entry": 100.0}, 4.0) is None and extra_cost_r({"entry": 100.0, "risk": 0.0}, 4.0) is None
    r2 = adjust([t, {"net_r": 5.0}], gap)
    assert r2["markout_adjustment"]["n_trades_unadjustable"] == 1 and r2["markout_adjustment"]["n_trades_adjusted"] == 1
    assert adjust([{"net_r": 1.0}], gap)["markout_adjustment"]["read_state"] == "rows_lack_entry_or_risk"
    # absent evidence: None + could_not_look, never a guessed 0
    ns = adjust([t], {"read_state": "could_not_look"})
    assert ns["net_r_oos_markout_adjusted"] is None and ns["markout_adjustment"]["read_state"] == "could_not_look"
    assert adjust([], gap)["markout_adjustment"]["read_state"] == "no_trades"
    # the committed result is readable and carries the numbers the row cites
    g = load_gap()
    if g["read_state"] == "measured":
        assert abs(g["gap_bps_per_fill"] - 3.78) < 0.01 and g["n_fills"] == 2375, g
        print(f"markout_adjust self-test OK (committed gap read: {g['gap_bps_per_fill']:.2f} bps/fill, CI [{g['gap_bps_lo']:.2f}, {g['gap_bps_hi']:.2f}], n {g['n_fills']})")
    else:
        print("markout_adjust self-test OK (synthetic only: the committed result is not in this checkout)")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--trades")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not a.trades:
        ap.error("--trades is required")
    rows = []
    with open(a.trades, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    print(json.dumps(adjust(rows), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
