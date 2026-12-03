"""HARNESS-PULLBACK-GAPFILL: a stop touched on a bar that OPENS through it fills at the OPEN (as live and backtest_trend.py do), not
at the stop price. gap_fill_at_open=False reproduces the old at-the-level fill (kept so earlier evidence can be re-run)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backtest_pullback as bp  # noqa: E402

KW = {"trend_lookback": 10, "pullback_lookback": 5, "pullback_frac": 0.5, "atr_period": 5, "atr_stop_mult": 2.0, "trail_mult": 3.0,
      "timeout_bars": 50, "cooldown_bars": 1, "timeframe": "1h", "symbol": "BTCUSDT"}


def _df():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    up = [100.0 + 1.5 * i for i in range(20)]
    closes = up + [127.0, 125.5, 124.5, 125.2, 125.0, 126.0, 127.0, 128.0] + [118.0] * 10     # the last leg GAPS down through the stop
    return pd.DataFrame([{"timestamp": start + timedelta(hours=i), "open": c, "high": c + 0.5, "low": c - 0.5, "close": c, "volume": 1.0}
                         for i, c in enumerate(closes)])


def _run(**extra):
    got: list = []
    bp.run_backtest(_df(), trades_out=got, **KW, **extra)
    return got


def test_a_gapped_stop_fills_at_the_open_not_at_the_stop():
    new, old = _run(), _run(gap_fill_at_open=False)
    assert new and len(new) == len(old)
    gapped = [(n, o) for n, o in zip(new, old) if n.exit_index == o.exit_index and n.r_multiple < o.r_multiple - 1e-9]
    assert gapped, "no trade was stopped on the gap bar, so the fixture proves nothing"
    n, o = gapped[0]
    assert o.r_multiple > -1.5                          # old: booked near -1R at the stop price
    assert n.r_multiple < o.r_multiple - 0.5            # new: the gap is paid


def test_flag_off_is_the_old_behaviour_every_trade_at_the_level():
    old = _run(gap_fill_at_open=False)
    assert old and all(t.r_multiple >= -1.5 for t in old)   # the gap bar is booked near -1R, never the gap
    assert [t.r_multiple for t in old] == [t.r_multiple for t in _run(gap_fill_at_open=False)]


def test_env_arm_off_equals_the_flag_off(monkeypatch):
    """scripts/research/pullback_gapfill_ab.py runs its 'off' arm through JTA_PULLBACK_GAP_FILL=0 (the evidence builder passes no flag)."""
    flag_off = [t.r_multiple for t in _run(gap_fill_at_open=False)]
    monkeypatch.setenv("JTA_PULLBACK_GAP_FILL", "0")
    assert [t.r_multiple for t in _run()] == flag_off
    monkeypatch.delenv("JTA_PULLBACK_GAP_FILL")
    assert [t.r_multiple for t in _run()] != flag_off
