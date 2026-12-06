"""DESK-TRIGGER-TABLE (scripts/research/desk_trigger_table.py, unit RQ-20261206-5384-10): the harness self-test runs in CI."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))


def _mod():
    spec = importlib.util.spec_from_file_location("desk_trigger_table", REPO / "scripts/research/desk_trigger_table.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["desk_trigger_table"] = m
    spec.loader.exec_module(m)
    return m


def test_the_harness_self_test_passes():
    assert _mod().self_test() == 0


def test_the_registered_cells_and_windows_are_the_rule():
    m = _mod()
    assert m.M_CELLS == 48 and len({m.cell_name(c) for c in m.CELLS}) == 48
    assert (m.ABS_SELECT, m.ABS_CONFIRM, m.N_MIN, m.COST_MAX) == (0.10, 0.05, 100, 0.20)
    assert m.SELECT[1] < m.CONFIRM_B[0] and m.CONFIRM_B[1] < m.CONFIRM_C[0] and m.CONFIRM_C[1] < m.FORWARD[0]


def test_select_verdict_refuses_each_clause():
    m = _mod()
    base = {"n": 500, "median_cost_r": 0.12, "abs": {"mean": 0.12, "p_one_sided": 0.0001}, "holm_reject": True, "holm_level": 0.001}
    assert m.select_verdict(base)[0] is True
    assert m.select_verdict(dict(base, n=50))[0] is False
    assert m.select_verdict(dict(base, median_cost_r=0.5))[0] is False
    assert m.select_verdict(dict(base, abs={"mean": 0.05, "p_one_sided": 0.0001}))[0] is False
    assert m.select_verdict(dict(base, holm_reject=False))[0] is False
