"""D7 v3 build B3: scripts/backtest_pullback.run_backtest(trades_out=...) hands an in-process caller the engine's Trade objects
(as backtest_trend does); default off is byte-identical; main(argv, trades_out=) passes it through."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backtest_pullback as bp  # noqa: E402


def _df():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    up = [100.0 + 1.5 * i for i in range(20)]
    closes = up + [127.0, 125.5, 124.5, 125.2, 125.0, 126.0, 127.0, 128.0] + [118.0] * 10
    return pd.DataFrame([{"timestamp": start + timedelta(hours=i), "open": c, "high": c + 0.5, "low": c - 0.5, "close": c, "volume": 1.0}
                         for i, c in enumerate(closes)])


KW = {"trend_lookback": 10, "pullback_lookback": 5, "pullback_frac": 0.5, "atr_period": 5, "atr_stop_mult": 2.0, "trail_mult": 3.0,
      "timeout_bars": 50, "cooldown_bars": 1, "timeframe": "1h", "symbol": "BTCUSDT"}


def test_trades_out_collects_the_engine_trades_and_changes_nothing_else(tmp_path):
    df = _df()
    base = bp.run_backtest(df.copy(), emit_path=str(tmp_path / "a.jsonl"), **KW)
    got: list = []
    out = bp.run_backtest(df.copy(), emit_path=str(tmp_path / "b.jsonl"), trades_out=got, **KW)
    assert base["total_trades"] >= 1 and len(got) == base["total_trades"]            # not a vacuous equality
    assert json.dumps(base, sort_keys=True, default=str) == json.dumps(out, sort_keys=True, default=str)
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    t = got[0]
    assert all(hasattr(t, f) for f in ("entry_index", "entry_time", "direction", "entry", "risk", "exit_index", "r_multiple", "outcome"))


def test_main_passes_trades_out_through(tmp_path):
    df = _df()
    csv = tmp_path / "c.csv"
    df.to_csv(csv, index=False)
    got: list = []
    rc = bp.main(["backtest_pullback", "--data", str(csv), "--symbol", "BTCUSDT", "--timeframe", "1h", "--trend-lookback", "10", "--pullback-lookback", "5",
                  "--pullback-frac", "0.5", "--atr-period", "5", "--atr-stop-mult", "2.0", "--trail-mult", "3.0", "--timeout-bars", "50"], trades_out=got)
    assert rc == 0 and len(got) >= 1
