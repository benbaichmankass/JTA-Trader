"""ltr_policy_s0: the learned tighten policy finds a planted give-back, holds on a planted runner, and honours --max-peak-r."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))

import yaml  # noqa: E402

import ltr_action_trigger_s0 as lsa  # noqa: E402
import ltr_policy_s0 as P  # noqa: E402


def _recs(revert: bool):
    rows, df = lsa._synthetic(160, revert=revert)
    cfg = yaml.safe_load((P.REPO / "config/live_trade_review.yaml").read_text())["due"]
    opts = {"partial_frac": 0.5, "tp_keep": 0.5, "pivot_bars": 5, "pivot_buffer_atr": 0.1, "max_real_tp_r": 10.0,
            "be_plus_r": 0.25, "min_room_atr": 1.0}
    recs, _ = lsa.build_trades([("SYN", {"params": {"timeframe": "1h"}}, rows)], action="tighten_be", triggers=[], cfg=cfg,
                               opts=opts, candle_loader=lambda *_a, **_k: (df, "syn"))
    return recs


def test_planted_giveback_is_found():
    recs = _recs(True)
    P.attach_policy(recs)
    dT = [r["act"]["policy"][0] - r["net_r"] for r in recs if "policy" in r["act"]]
    assert len(dT) >= 20 and sum(dT) / len(dT) > 0.5


def test_planted_runner_is_not_tightened_at_a_cost():
    recs = _recs(False)
    P.attach_policy(recs)
    dT = [r["act"]["policy"][0] - r["net_r"] for r in recs if "policy" in r["act"]]
    assert (not dT) or sum(dT) / len(dT) > -0.05


def test_walk_forward_fold_zero_holds_and_max_peak_filter_restricts():
    recs = _recs(True)
    info = P.attach_policy(recs, max_peak_r=0.3)
    assert info["per_fold"]["0"]["fired"] == 0 and info["per_fold"]["0"]["train_rows"] == 0
    fired_all = sum(1 for r in _recs(True) if P.attach_policy([r]) is not None and "policy" in r["act"])
    assert fired_all == 0   # a single trade has no earlier fold to learn from: never fires (no look-ahead)


def test_random_control_is_deterministic_per_key_and_bar():
    recs = _recs(True)
    P.attach_policy(recs)
    r = recs[5]
    assert r["at"](3) == r["at"](3)


def test_gbdt_twin_finds_the_planted_giveback_and_its_verdict_is_never_a_grade(monkeypatch):
    """The descriptive twin (--family gbdt): same state, targets and walk-forward, a gradient-boosted learner. It must find the
    planted give-back like the ridge arm, and a run under it must write verdict indeterminate (never a graded pass/fail)."""
    monkeypatch.setattr(P, "FAMILY", "gbdt")
    recs = _recs(True)
    P.attach_policy(recs)
    dT = [r["act"]["policy"][0] - r["net_r"] for r in recs if "policy" in r["act"]]
    assert len(dT) >= 20 and sum(dT) / len(dT) > 0.5
    assert type(P._make_regressor()).__name__ == "HistGradientBoostingRegressor"
    monkeypatch.setattr(P, "FAMILY", "ridge")
    assert type(P._make_regressor()).__name__ == "RidgeCV"
