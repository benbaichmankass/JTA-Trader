"""V2-C resid_pair: trailing beta is past-only and recovers a planted value; the pair label hedges the BTC move, charges both legs and
negates by side; the ridge scorer finds a planted signal and nothing in shuffled labels; the registered rule is listed."""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.research import ml_entry_fix_arms as A
from scripts.research import ml_decision_entry as M


def test_beta_recovers_planted_value_and_is_nan_without_history():
    rng = np.random.default_rng(0)
    rb = rng.normal(0, 0.01, 2000)
    rc = 1.5 * rb + rng.normal(0, 0.002, 2000)
    beta = A.resid_beta(rc, rb)
    assert np.isnan(beta[: A.BETA_MIN_BARS - 1]).all()
    assert abs(np.nanmedian(beta[800:]) - 1.5) < 0.05


def test_beta_is_past_only():
    rng = np.random.default_rng(1)
    rb = rng.normal(0, 0.01, 1500)
    rc = rng.normal(0, 0.01, 1500)
    b0 = A.resid_beta(rc, rb)
    rc2 = rc.copy()
    rc2[1000:] = rng.normal(0, 0.05, 500)           # change only the FUTURE of bar 999
    b1 = A.resid_beta(rc2, rb)
    assert np.allclose(b0[:1000], b1[:1000], equal_nan=True)


def _klines(n, drift, mult, seed):
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC")
    ret = rng.normal(0, 0.004, n) + drift
    close = 100.0 * np.exp(np.cumsum(mult * ret))
    open_ = np.r_[close[0], close[:-1]]
    hi, lo = np.maximum(open_, close) * 1.001, np.minimum(open_, close) * 0.999
    return pd.DataFrame({"ts": ts, "open": open_, "high": hi, "low": lo, "close": close, "volume": 1.0}), ret


def test_pair_label_hedges_btc_negates_by_side_and_charges_both_legs(tmp_path):
    n = 1400
    btc, rb = _klines(n, 0.0, 1.0, 2)
    coin, _ = _klines(n, 0.0, 1.0, 3)
    # coin = 1.5 x BTC's moves exactly, so the beta-hedged residual is ~0 by construction
    c = 100.0 * np.exp(np.cumsum(1.5 * rb))
    coin["close"] = c
    coin["open"] = np.r_[c[0], c[:-1]]
    coin["high"], coin["low"] = np.maximum(coin.open, coin.close) * 1.001, np.minimum(coin.open, coin.close) * 0.999
    pd.to_pickle(btc, tmp_path / "BTCUSDT.pkl")
    pd.to_pickle(coin, tmp_path / "XXXUSDT.pkl")
    tab = pd.DataFrame({"symbol": "XXXUSDT", "ts": coin["ts"]})
    lab = A.pair_labels(tmp_path, ["XXXUSDT"], tab)
    ok = lab["net_long"].notna()
    assert ok.sum() > 100
    lab = lab[ok]
    assert np.allclose(lab["gross_short"], -lab["gross_long"])
    assert (lab["bars_long"] == M.HORIZON_H).all() and (lab["reason_long"] == 0).all()
    assert (lab["cost_long"] > 0).all() and np.allclose(lab["cost_long"], lab["cost_short"])
    # a perfectly beta-explained coin leaves ~no residual: the pair's gross R is far smaller than the unhedged coin's move would give
    assert lab["resid_gross_long"].abs().median() < 0.5
    assert np.allclose(lab["net_long"], lab["gross_long"] - lab["cost_long"])


def _frame(n_bars, rows, signal, seed):
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2024-01-01", periods=n_bars, freq="4h", tz="UTC")
    t = pd.DataFrame({"ts": np.repeat(ts, rows)})
    for f in M.FEATURES:
        t[f] = rng.normal(size=len(t))
    y = signal * t[M.FEATURES[0]].to_numpy() + rng.normal(scale=1.0, size=len(t))
    return t, y


def test_planted_signal_is_found_and_trades_only_the_confident_tail():
    tr, ytr = _frame(300, 8, 0.5, 4)
    te, yte = _frame(120, 8, 0.5, 5)
    pred, tau = A.resid_predict(tr, te, ytr)
    take = np.abs(pred) > tau
    assert 0.05 < take.mean() < 0.4                       # roughly the 1 - RESID_Q tail
    realised = np.sign(pred[take]) * yte[take]
    assert realised.mean() > 0.3                          # the side is right where it trades


def test_shuffled_labels_find_nothing():
    tr, ytr = _frame(300, 8, 0.5, 6)
    te, yte = _frame(120, 8, 0.5, 7)
    pred, tau = A.resid_predict(tr, te, np.random.default_rng(8).permutation(ytr))
    take = np.abs(pred) > tau
    assert abs((np.sign(pred[take]) * yte[take]).mean()) < 0.15


def test_registered_rule_and_arm_listed():
    assert "resid_pair" in A.ARMS and A.RESID_RULE["min_t"] == 2.39 and A.RESID_RULE["min_delta_r"] == 0.010
    assert A.RESID_RULE["id"] == "RULE-ML-ENTRY-V2C-20261129" and A.RESID_Q == 0.80 and "BTCUSDT" in A.RESID_DROP


def test_v2d_quantile_arms_are_registered_with_their_own_rule_and_a_higher_cut():
    """V2-D (lower-cost expression of the V2-C pair): q95 arm use the same pair and ridge at a higher train-span quantile, never
    a test-span one, and carry the Sidak-over-four bar (2.49), not V2-C's 2.39."""
    assert set(A.RESID_ARMS) == {"resid_pair", "resid_pair_q95"}
    assert all(a in A.ARMS for a in A.RESID_ARMS)
    assert A.RESID_QS["resid_pair"] < A.RESID_QS["resid_pair_q95"]
    assert A.RESID_RULE["min_t"] == 2.39 and A.RESID_RULE_D["min_t"] == 2.49 and A.RESID_RULE_D["id"] != A.RESID_RULE["id"]
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(0)
    feats = list(A.M.FEATURES)
    n_ts, n_sym = 60, 8                      # the features are ranked per decision bar, so a bar needs several symbols
    tr = pd.DataFrame(rng.normal(size=(n_ts * n_sym, len(feats))), columns=feats)
    tr["ts"] = np.repeat(pd.date_range("2024-01-01", periods=n_ts, freq="h", tz="UTC"), n_sym)
    tr["symbol"] = np.tile([f"S{k}USDT" for k in range(n_sym)], n_ts)
    y = tr[feats[0]].to_numpy() * 0.3 + rng.normal(size=n_ts * n_sym) * 0.1
    _, tau80 = A.resid_predict(tr, tr, y, q=0.80)
    _, tau95 = A.resid_predict(tr, tr, y, q=0.95)
    assert tau80 < tau95
