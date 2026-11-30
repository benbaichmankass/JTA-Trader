"""edge_portfolio_discovery grid 'zrm' (xsec-crypto attempt 6, DAILY horizon): the new grid is registered with its prior count, a spec's `L`
reaches the engine, a daily rebalance of a 1-day rank on a top-10 universe is dollar-neutral, and the committed grids' behaviour is untouched."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import edge_portfolio_discovery as E  # noqa: E402


def test_zrm_grid_is_registered_with_prior_30_and_control_first():
    arms = E.ITER_GRIDS["zrm"]["xsec"]
    assert list(arms) == ["A0", "Z1", "Z2"] and E.ITER_GRID_PRIOR["zrm"]["xsec"] == 30
    assert arms["Z1"]["L"] == 1 and arms["Z2"]["L"] == 3 and all(a["rb"] == 1 and a["n"] == 10 for k, a in arms.items() if k != "A0")
    assert E.ITER_GRID_PRIOR["f1a5"]["xsec"] == 27 and E.ITER_GRIDS["d1f3"] is E.ITER_ARMS      # committed grids unchanged


def test_daily_one_day_rank_is_dollar_neutral_and_uses_the_one_day_return():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2020-01-01", periods=300, freq="D", tz="UTC")
    cols = [f"S{i}USDT" for i in range(15)] + ["BTCUSDT"]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.03, (300, 16)), axis=0)), index=idx, columns=cols)
    qv = pd.DataFrame(1.0, index=idx, columns=cols)
    cfg = {**E.XSEC_CONFIGS["X1"], "L": 1}
    W = E.xsec_weights(close, qv, cfg, n_univ=10, rebalance=1)
    row = W.iloc[250]
    assert abs(row.sum()) < 1e-9 and abs(row.abs().sum() - 1.0) < 1e-9 and int((row != 0).sum()) == 6
    r1 = close.iloc[249] / close.iloc[248] - 1                     # decision at row 250 ranks closes 249 over 248 (L = 1, skip 0)
    longs, shorts = list(row[row > 0].index), list(row[row < 0].index)
    assert min(r1[longs]) >= max(r1[shorts])                    # every long out-ranked every short on the 1-day return
    # the registered L=1 differs from the X1 28-day book on the same panel
    W28 = E.xsec_weights(close, qv, E.XSEC_CONFIGS["X1"], n_univ=10, rebalance=1)
    assert not W.iloc[250].equals(W28.iloc[250])
