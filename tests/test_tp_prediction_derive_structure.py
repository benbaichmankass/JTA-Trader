"""tp_prediction_derive --structure (row AFFORDABILITY-PROXY-QQQM): the structure target m x range_top_r; planted controls that must be able to fail."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]
import tp_prediction_derive as D  # noqa: E402


def _rows(n, mfe_mult, net_mult, structure=True):
    rows = []
    for i in range(n):
        scale = 1.0 + (i % 5) * 0.4                      # the structure distance varies 1.0 .. 2.6 R across trades
        rows.append({"leg": "L", "t": f"2025-01-{1 + i // 10:02d}T{i % 10:02d}:00:00Z", "mfe": mfe_mult * scale, "net": net_mult * scale,
                     "cost": -0.05, "cap_r": 99.0, "risk_pct": 0.01, "adx": None, "scale": scale if structure else 1.0})
    return rows


def test_planted_structure_target_is_found_and_graded_pass(monkeypatch):
    monkeypatch.setattr(D, "STRUCTURE", True)
    g = D.grade_unconditioned(_rows(200, 1.6, 0.2), 50.0, False)       # every trade runs 1.6x its structure distance; the trail exit keeps only 0.2x
    assert g["verdict"] == "pass" and g["k_star"] in D.STRUCT_GRID and g["k_star"] >= 1.0, g
    assert g["reach_oos_kstar"] >= D.REACH_FLOOR and g["calibration_gap"] <= D.CAL_TOL and g["oos_delta_mean"] > 0
    assert g["target_kind"].startswith("structure")


def test_planted_unreachable_structure_is_never_a_pass(monkeypatch):
    monkeypatch.setattr(D, "STRUCTURE", True)
    g = D.grade_unconditioned(_rows(200, 0.3, 0.1), 50.0, False)       # trades never get near the prior swing: no m is reachable
    assert g["verdict"] != "pass" and g["k_star"] is None, g


def test_structure_flag_off_is_the_r_multiple_rule_unchanged(monkeypatch):
    monkeypatch.setattr(D, "STRUCTURE", False)
    rows = _rows(200, 4.0, 0.5, structure=False)
    assert D.k_eff(rows[0], 3.0) == 3.0 and D.cf_net(rows[0], 3.0) == 3.0 - 0.05 and D._grid() == D.GRID
    assert D.k_eff({"scale": 2.0, "cap_r": 99.0}, 1.5, struct=True) == 3.0       # struct: k x scale
    monkeypatch.setattr(D, "STRUCTURE", True)
    assert D._grid() == D.STRUCT_GRID


def test_structure_rows_without_range_top_r_are_unreadable_not_defaulted(monkeypatch):
    monkeypatch.setattr(D, "STRUCTURE", True)
    raw = [{"entry": 100.0, "sl": 98.0, "net_r": 0.5, "gross_r": 0.55, "entry_time": "2025-01-01T00:00:00Z", "mfe_r": 2.0},
           {"entry": 100.0, "sl": 98.0, "net_r": 0.5, "gross_r": 0.55, "entry_time": "2025-01-02T00:00:00Z", "mfe_r": 2.0, "range_top_r": 1.5}]
    rows, bad = D.parse_rows(raw, "L")
    assert len(rows) == 1 and bad == 1 and rows[0]["scale"] == 1.5
