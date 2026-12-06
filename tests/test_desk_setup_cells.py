"""DESK-SETUP-CELLS harness (scripts/research/desk_setup_cells.py): the planted-null / planted-edge self-test and the registered constants."""
from __future__ import annotations

import importlib.util
import warnings
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("desk_setup_cells", REPO / "scripts/research/desk_setup_cells.py")
    m = importlib.util.module_from_spec(spec)
    import sys
    sys.path[:0] = [str(REPO), str(REPO / "scripts/research")]
    spec.loader.exec_module(m)
    return m


def test_self_test_passes():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert _mod().self_test() == 0


def test_registered_constants_are_the_qw1_rule():
    m = _mod()
    assert (m.N_MIN, m.COST_MAX_R, m.ABS_SELECT, m.ABS_CONFIRM, m.ALPHA) == (100, 0.20, 0.10, 0.05, 0.05)
    assert m.M_CELLS == 48 and len(m.all_cells(m.UNIVERSES["futures_daily"])) == 48
    for u in m.UNIVERSES.values():          # SELECT, CONFIRM-B, CONFIRM-C are disjoint and in time order
        assert u["select"][1] < u["confirm_b"][0] <= u["confirm_b"][1] < u["confirm_c"][0]
