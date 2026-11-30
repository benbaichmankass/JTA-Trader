"""D2 regime-conditioning grader (scripts/research/ml_entry_regime_condition.py): label, mask, and the registered verdicts."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import ml_entry_regime_condition as M  # noqa: E402


def test_self_test_passes():
    assert M.self_test() == 0


def test_label_and_counter_mask():
    lab = M.trend_label(np.array([1.0, -1.0, 1.0, np.nan]), np.array([1.0, -1.0, -1.0, 1.0]))
    assert list(lab) == ["up", "down", "neutral", "neutral"]
    side = np.array(["long", "short", "long", "short"])
    assert list(M.counter_mask(side, np.array(["down", "up", "up", "down"]))) == [True, True, False, False]


def test_removed_decision_counts_zero_and_delta_is_negative_sum_over_n():
    r = np.array([1.0, -2.0, 0.5, 0.5])
    side = np.array(["long", "long", "short", "short"])
    label = np.array(["down", "down", "neutral", "neutral"], dtype=object)   # first two are counter-label
    g = M.grade(r, side, label, np.array([0, 0, 1, 1]))
    assert abs(g["delta"] - (-(1.0 - 2.0) / 4)) < 1e-12 and g["verdict"] == "indeterminate"      # n < 300
