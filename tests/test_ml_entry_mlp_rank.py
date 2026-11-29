"""V2-B mlp_rank: the MLP finds a planted per-side signal; the shuffled-label placebo does not; rule constants registered."""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.research import ml_decision_entry as M
from scripts.research import ml_entry_fix_arms as A


def _frame(n_bars: int, n_sym: int, seed: int, signal: float) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = np.repeat(pd.date_range("2024-01-01", periods=n_bars, freq="h", tz="UTC"), n_sym)
    d = pd.DataFrame(rng.normal(size=(len(ts), len(M.FEATURES))), columns=M.FEATURES)
    d["ts"] = ts
    f0 = d[M.FEATURES[0]].to_numpy()
    d["net_long"] = signal * f0 + rng.normal(scale=0.5, size=len(d))
    d["net_short"] = -signal * f0 + rng.normal(scale=0.5, size=len(d))
    return d


def test_mlp_finds_planted_signal_and_placebo_does_not():
    tr, te = _frame(500, 6, 1, 1.0), _frame(200, 6, 2, 1.0)
    pl, ps = A.mlp_predict(tr, te)
    f0r = te.groupby("ts")[M.FEATURES[0]].rank().to_numpy()
    assert np.corrcoef(pl, f0r)[0, 1] > 0.5 and np.corrcoef(ps, f0r)[0, 1] < -0.5
    ql, _ = A.mlp_predict(tr, te, placebo_seed=3)
    assert abs(np.corrcoef(ql, f0r)[0, 1]) < 0.3


def test_registered_rule_and_arm_listed():
    assert "mlp_rank" in A.ARMS and A.MLP_RULE["min_t"] == 2.39 and A.MLP_RULE["min_delta_r"] == 0.010
    assert A.MLP_RULE["id"] == "RULE-ML-ENTRY-V2B-20261129"
