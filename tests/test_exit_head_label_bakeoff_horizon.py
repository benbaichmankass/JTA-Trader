"""Horizon label arms (ML-PRIMARY 2026-12-02): holding_pays_h<H> derived from the rows' own per-bar open_r + final_r (no rebuild)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import exit_head_label_bakeoff as B  # noqa: E402


def _trade(key="A", opens=(0.0, 0.2, 0.5, 0.1, 0.9, 1.2), final=1.2):
    return [{"trade_key": key, "age_bars": i, "open_r": o, "final_r": final} for i, o in enumerate(opens)]


def test_horizon_label_matches_hand_computation():
    rows = _trade()
    rep = B.derive_horizon_labels(rows, (2,))
    lab = [r["holding_pays_h2"] for r in rows]
    # age0: open_r@2=0.5 -0.0=0.5 -> 1; age1: @3=0.1-0.2=-0.1 -> 0; age2: @4=0.9-0.5=0.4 -> 1;
    # age3: @5=1.2-0.1=1.1 -> 1; age4: no bar 6 -> final 1.2-0.9=0.3 -> 1; age5: final 1.2-1.2=0 -> 0
    assert lab == [1, 0, 1, 1, 1, 0]
    assert rep["horizons"]["2"] == {"already_labelled": 0, "derived": 6, "not_derivable": 0}


def test_trade_ending_inside_horizon_equals_champion_label():
    rows = _trade(opens=(0.0, 0.3, 0.1), final=0.6)
    B.derive_horizon_labels(rows, (24,))
    # horizon longer than the trade: value is final_r, i.e. exactly the champion's future_r_delta >= 0.25
    assert [r["holding_pays_h24"] for r in rows] == [int((0.6 - o) >= 0.25) for o in (0.0, 0.3, 0.1)]


def test_missing_fields_are_not_imputed_and_existing_labels_untouched():
    rows = _trade() + [{"trade_key": None, "age_bars": 0, "open_r": 0.1, "final_r": 1.0},
                       {"trade_key": "B", "age_bars": 0, "open_r": 0.1, "final_r": 1.0, "holding_pays_h2": 0}]
    rep = B.derive_horizon_labels(rows, (2,))
    assert "holding_pays_h2" not in rows[6] and rows[7]["holding_pays_h2"] == 0
    assert rep["horizons"]["2"]["not_derivable"] == 1 and rep["horizons"]["2"]["already_labelled"] == 1


def test_arm_registered_and_with_target_uses_the_stamped_column():
    assert "hor_h12" in B.TARGETS and "hor_h24" in B.TARGETS and B.TARGETS["hor_h12"][0] == "holding_pays_h12"
    rows = _trade()
    assert B.with_target(rows, "hor_h12") is None                      # not stamped yet: could_not_look, never trained
    B.derive_horizon_labels(rows, (12,))
    tr = B.with_target(rows, "hor_h12")
    assert tr and all(r[B.CHAMPION] == r["holding_pays_h12"] for r in tr)
