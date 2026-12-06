"""ltr_action_trigger_s0.py add_to_winner (C of row DESK-SCAN-EDGE-TABLES): the harness self-test, including the planted pass/fail/gate cases."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))


def test_the_harness_self_test_passes_including_add_to_winner():
    spec = importlib.util.spec_from_file_location("ltr_action_trigger_s0", REPO / "scripts/research/ltr_action_trigger_s0.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["ltr_action_trigger_s0"] = m
    spec.loader.exec_module(m)
    assert "add_to_winner" in m.ACTIONS and "add_to_winner" in m.PRICERS
    assert m._self_test() == 0
