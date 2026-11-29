"""V2-A abstain_state scorer: leak-free label, state-only, abstains on missing state (planted positive and negative)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.research import ml_entry_fix_arms as A


def _tab(n_bars: int, rows: int, signal: float, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2024-01-01", periods=n_bars, freq="h", tz="UTC")
    st = pd.DataFrame(rng.normal(size=(n_bars, len(A.ABSTAIN_STATE))), columns=A.ABSTAIN_STATE)
    st["ts"] = ts
    t = st.loc[st.index.repeat(rows)].reset_index(drop=True)
    t["ret_168"] = rng.normal(size=len(t))
    bar_effect = signal * t["btc_ret24"].to_numpy()
    noise = rng.normal(scale=0.5, size=(len(t), 2))
    t["net_long"] = bar_effect + noise[:, 0]
    t["net_short"] = bar_effect + noise[:, 1]
    return t


def test_planted_positive_abstains_where_state_predicts_loss():
    tr, te = _tab(600, 5, 1.0, 1), _tab(300, 5, 1.0, 2)
    sc = A.abstain_scores(tr, te)
    take = sc > 0
    y = np.where(te.ret_168 > 0, te.net_long, te.net_short)
    assert y[take].mean() > y[~take].mean() + 0.5  # state carries the bar's rule-side R


def test_planted_negative_no_signal_gives_no_edge():
    tr, te = _tab(600, 5, 0.0, 3), _tab(300, 5, 0.0, 4)
    take = A.abstain_scores(tr, te) > 0
    y = np.where(te.ret_168 > 0, te.net_long, te.net_short)
    assert abs(y[take].mean() - y[~take].mean()) < 0.15


def test_missing_state_abstains_and_short_train_abstains():
    tr, te = _tab(600, 5, 1.0, 5), _tab(50, 5, 1.0, 6)
    te.loc[te.index[:10], "btc_vol24"] = np.nan
    sc = A.abstain_scores(tr, te)
    assert np.isneginf(sc[:10]).all()
    assert np.isneginf(A.abstain_scores(_tab(10, 5, 1.0, 7), te)).all()


def test_registered_rule_and_arm_listed():
    assert "abstain_state" in A.ARMS and A.ABSTAIN_RULE["min_t"] == 2.39 and A.ABSTAIN_RULE["min_delta_r"] == 0.010
