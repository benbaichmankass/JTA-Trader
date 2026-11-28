"""RQ-20261128-e2c0-02: the TiRex-2 forecast rank-IC read (descriptive, off the GBDT) finds a planted signal and refuses noise."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import ml_decision_entry as M  # noqa: E402


def _tab(n=40000, signal=0.0, seed=0):
    rng = np.random.default_rng(seed)
    ts = pd.Timestamp("2022-01-01", tz="UTC") + pd.to_timedelta(rng.integers(0, 4 * 365 * 24, n), unit="h")
    ts = ts.sort_values()
    f = rng.normal(size=(n, len(M.TIREX_FEATURES))).astype(np.float32)
    y = signal * f[:, M.TIREX_FEATURES.index("tx_med_24")] + rng.normal(size=n)
    tab = pd.DataFrame({"ts": ts.to_numpy(), "net_long": y / 2.0, "net_short": -y / 2.0})
    return tab, f


def test_planted_signal_passes_and_noise_does_not():
    rule = dict(M.TIREX_IC_RULE, boot=300)
    tab, f = _tab(signal=0.12)
    ic = M.tirex_rank_ic(tab, f, rule)
    assert M.tirex_ic_verdict(ic, rule)[0] == "pass", ic["cols"]["tx_med_24"]
    tab, f = _tab(signal=0.0, seed=1)
    ic = M.tirex_rank_ic(tab, f, rule)
    assert M.tirex_ic_verdict(ic, rule)[0] in ("indeterminate", "fail")      # never a pass on noise
    assert abs(ic["cols"]["tx_med_24"]["ic"]) < 0.03


def test_the_sealed_window_is_never_read():
    rule = dict(M.TIREX_IC_RULE, boot=50)
    tab, f = _tab(signal=0.0)
    tab["ts"] = pd.Timestamp(M.HOLDOUT_START, tz="UTC") + pd.to_timedelta(np.arange(len(tab)), unit="h")   # every row is held-out
    ic = M.tirex_rank_ic(tab, f, rule)
    assert ic["dev_rows"] == 0 and ic["cols"]["tx_med_24"]["ic"] is None
    assert M.tirex_ic_verdict(ic, rule)[0] == "indeterminate"
