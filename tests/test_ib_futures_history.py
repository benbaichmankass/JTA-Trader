"""IB deep futures history (scripts/ops/ib_futures_history.py): the chunk planner, front-month stitcher and output writer, against a fake gateway."""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_self_test_passes():
    spec = importlib.util.spec_from_file_location("ib_futures_history", REPO / "scripts/ops/ib_futures_history.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.self_test() == 0


def test_every_desk_future_has_a_root_row_and_micros_name_their_standard_proxy():
    spec = importlib.util.spec_from_file_location("ib_futures_history2", REPO / "scripts/ops/ib_futures_history.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for micro, std in (("MES", "ES"), ("MNQ", "NQ"), ("MYM", "YM"), ("M2K", "RTY"), ("MGC", "GC"), ("MHG", "HG")):
        assert m.ROOTS[micro][3] == std and std in m.ROOTS
