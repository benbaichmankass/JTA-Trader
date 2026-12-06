"""DESK-DECISION-COVERAGE (scripts/research/desk_decision_coverage.py, row DESK-SCAN-EDGE-TABLES QW3)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("desk_decision_coverage", REPO / "scripts/research/desk_decision_coverage.py")
ddc = importlib.util.module_from_spec(_spec)
sys.modules["desk_decision_coverage"] = ddc
_spec.loader.exec_module(ddc)


def _d(kind, sym, text="x", alt_src="base_rate", action="no_trade"):
    return {"trigger_event": kind, "rationale": text, "action": action,
            "alternatives": [{"action": "no_trade", "symbol": sym, "source": alt_src}]}


def test_coverable_needs_a_qw1_family_and_one_of_the_six_symbols():
    rows = [_d("level_break", "BTCUSDT"), _d("liquidity_sweep", "SLVUSD"), _d("bar_close", "ETHUSDT"), _d("atr_burst", None, "SOLUSDT atr burst")]
    r = ddc.audit(rows)
    assert r["coverage"] == {"coverable": 2, "symbol_not_in_six_or_unknown": 1, "no_qw1_family": 1}
    assert r["coverable_share"] == 0.5 and r["n"] == 4


def test_themes_and_sources_are_counted_not_inferred():
    rows = [_d("level_break", "BTCUSDT", "negative net of cost at 5m"), _d("atr_burst", "ETHUSDT", "symbol already held by ml_entry", alt_src="not_priced")]
    r = ddc.audit(rows)
    assert r["themes_all"] == {"negative_net_of_cost": 1, "symbol_already_held": 1}
    assert r["alternatives_source"] == {"base_rate": 1, "not_priced": 1}
    assert r["action_among_coverable"] == {"no_trade": 2}
