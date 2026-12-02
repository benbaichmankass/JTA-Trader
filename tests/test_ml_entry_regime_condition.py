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


def test_gate_mute_definitions_and_nan_mutes():
    import pandas as pd
    w = pd.DataFrame({"ret_72": [1.0, -1.0, np.nan], "btc_ret168": [-1.0, 1.0, 1.0]})
    assert list(M.gate_mute(w, "own_symbol")) == [False, True, True]
    assert list(M.gate_mute(w, "btc_168")) == [True, False, False]


def test_grade_gate_registered_thresholds():
    import pandas as pd
    rng = np.random.default_rng(5)
    n = 6000
    ts = pd.date_range("2025-10-01", periods=n, freq="3h", tz="UTC")
    base = rng.normal(0, 1, n)
    keep = rng.random(n) < 0.6
    assert M.grade_gate(base, ts, base[keep], ts[keep])["verdict"] != "pass"                       # null can never pass
    lose = base - 0.4 * (~keep)
    g = M.grade_gate(lose, ts, lose[keep], ts[keep])
    assert g["verdict"] == "pass" and g["delta"] >= 0.05 and g["n_kept"] >= 3000 and g["t"] >= 2.24
    assert M.grade_gate(lose[:800], ts[:800], lose[:800][keep[:800]], ts[:800][keep[:800]])["verdict"] != "pass"   # n_kept < 3000
    win = base + 0.4 * (~keep)                                                                       # muted longs WON: the gate hurts
    assert M.grade_gate(win, ts, win[keep], ts[keep])["verdict"] == "fail"


def test_gated_books_end_to_end_on_a_synthetic_table(monkeypatch, tmp_path):
    """Exercise gated_books with the real ml_decision_entry.policy and stubbed data readers: a muted long falls back to the short side."""
    import types

    import ml_decision_entry as E
    import pandas as pd
    n = 40
    ts = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    tab = pd.DataFrame({"symbol": "AAAUSDT", "ts": ts, "i": np.arange(n), "ret_72": np.where(np.arange(n) % 2 == 0, 1.0, -1.0),
                        "f1": 0.0, "bars_long": 0, "bars_short": 0, "net_long": 0.3, "net_short": 0.2, "gross_long": 0.4, "gross_short": 0.3,
                        "cost_long": 0.1, "cost_short": 0.1, "reason_long": 0, "reason_short": 0})

    class Stub:
        def __init__(self, v):
            self.v = v

        def predict(self, X):
            return np.full(len(X), self.v)
    meta = {"features": ["f1"], "tau": 0.1, "model_id": "stub", "train_end_exclusive": "2025-09-22 19:00:00+00:00"}
    monkeypatch.setattr(E, "_frozen_models", lambda p: (meta, {"long": Stub(0.5), "short": Stub(0.4)}))
    monkeypatch.setattr(E, "build_table", lambda cache, uni: tab)
    monkeypatch.setattr(E, "universe", lambda: ["AAAUSDT"])
    monkeypatch.setattr(E, "regime_columns", lambda cache, uni, t: pd.DataFrame({"btc_ret168": np.where(np.arange(len(t)) < 20, 1.0, -1.0)}))
    args = types.SimpleNamespace(cache=str(tmp_path), served="x", fetch=False, run_date="2026-12-01")
    r = M.gated_books(args, "2026-01-05", "2026-01-07")
    base, w1, w3 = r["books"]["base"], r["books"]["W1_own_symbol"], r["books"]["W3_btc_168"]
    assert set(base.side) == {"long"} and len(base) == n                       # long score 0.5 > short 0.4 everywhere
    assert set(w1.side) == {"long", "short"}                                   # muted bars (ret_72 < 0) fall back to the short
    assert (w1[w1.ts.isin(ts[1::2])].side == "short").all() and (w1[w1.ts.isin(ts[0::2])].side == "long").all()
    assert (w3[w3.ts.isin(ts[20:])].side == "short").all()
    assert r["muted"]["W1_own_symbol"]["muted_base_longs"] == n // 2 and r["muted"]["W3_btc_168"]["muted_base_longs"] == n - 20
    assert 0.0 <= r["mute_agreement_share_rows"] <= 1.0
