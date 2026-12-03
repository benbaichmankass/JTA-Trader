"""Live pullback entry cooldown == scripts/backtest_pullback.py ``--cooldown-bars`` (STRAT-COOLDOWN16-LIVE-IMPL).

The harness sets ``next_idx = exit_idx + 1 + cooldown_bars`` after each trade. The live builder decides bar ``i`` on a
frame whose last row is ``i``, reads the strategy's newest ``closed_at`` from the journal, and allows the entry only when
``bars_after(closed_at) >= cooldown_bars + 1``. These tests run the REAL harness on one seeded bar series and check the
live gate against every trade boundary it produced, with the close stamped anywhere inside the exit bar.

Population: one seeded 2h random-walk tape (1,500 bars), cooldown 16 (the D4 value) plus 1 and 0. Offline.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.units.strategies import htf_pullback_trend_2h as unit
import src.runtime.strategy_signal_builders as ssb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from backtest_pullback import run_backtest  # noqa: E402

_T0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
_TF = timedelta(hours=2)


def _tape(n: int = 1500, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    drift = np.sin(np.arange(n) / 90.0) * 0.004          # alternating trends so both sides fire
    rets = drift + rng.normal(0.0, 0.012, n)
    close = 100.0 * np.exp(np.cumsum(rets))
    opn = np.concatenate([[close[0]], close[:-1]])
    spread = np.abs(rng.normal(0.0, 0.006, n)) * close
    return pd.DataFrame({
        "timestamp": [_T0 + i * _TF for i in range(n)],
        "open": opn, "high": np.maximum(opn, close) + spread, "low": np.minimum(opn, close) - spread,
        "close": close, "volume": 1.0,
    })


def _harness(df: pd.DataFrame, cooldown_bars: int):
    out: list = []
    run_backtest(df, trend_lookback=40, pullback_lookback=10, pullback_frac=0.5, atr_period=14,
                 atr_stop_mult=2.5, trail_mult=6.0, timeout_bars=200, cooldown_bars=cooldown_bars,
                 timeframe="2h", symbol="XRPUSDT", trades_out=out)
    return out


@pytest.fixture(scope="module")
def tape():
    return _tape()


@pytest.fixture(scope="module")
def cd16(tape):
    return (_harness(tape, 16))


def _live(cd: int, df: pd.DataFrame, i: int, closed_at: datetime) -> str:
    """The live gate deciding bar ``i`` (frame = bars 0..i), last close at ``closed_at``."""
    return unit.entry_cooldown_state(cd, ("found", closed_at), df.iloc[: i + 1])


def test_harness_tape_is_not_vacuous(tape, cd16):
    assert len(cd16) >= 10, f"tape produced only {len(cd16)} cd16 trades -- the parity below would be vacuous"
    cd0 = (_harness(tape, 0))
    gaps0 = [b.entry_index - a.exit_index for a, b in zip(cd0, cd0[1:])]
    # Positive control: without the cooldown the harness DOES re-enter inside 16 bars, so cd16 is a real constraint here.
    assert any(g <= 16 for g in gaps0), "no re-entry within 16 bars at cd0 -- the tape cannot tell cd16 from no cooldown"


@pytest.mark.parametrize("offset", [timedelta(0), timedelta(minutes=1), timedelta(minutes=67), _TF - timedelta(seconds=1)])
def test_live_gate_matches_every_harness_boundary(tape, cd16, offset):
    cd = 16
    n = len(tape)
    for prev, nxt in pairwise(cd16):
        x = prev.exit_index
        closed_at = tape["timestamp"].iloc[x].to_pydatetime() + offset   # anywhere inside the exit bar
        # Harness: the next entry is never before exit_idx + 1 + cd.
        assert nxt.entry_index >= x + 1 + cd
        # Live: every bar the harness skipped for the cooldown is cooling; the first allowed bar is clear.
        for i in range(x + 1, min(x + 1 + cd, n)):
            assert _live(cd, tape, i, closed_at) == "cooling", (x, i)
        if x + 1 + cd < n:
            assert _live(cd, tape, x + 1 + cd, closed_at) == "clear", x
        # Live allows the bar the harness actually entered on.
        assert _live(cd, tape, nxt.entry_index, closed_at) == "clear"


def test_cooldown_one_matches_the_harness_default(tape):
    """The harness's own default (1) agrees too: bar exit+1 cooling, exit+2 clear."""
    trades = (_harness(tape, 1))
    assert len(trades) >= 10
    for prev in trades[:-1]:
        x = prev.exit_index
        closed_at = tape["timestamp"].iloc[x].to_pydatetime() + timedelta(minutes=30)
        assert _live(1, tape, x + 1, closed_at) == "cooling"
        assert _live(1, tape, x + 2, closed_at) == "clear"


def test_zero_or_absent_is_clear_without_a_read(tape):
    assert unit.entry_cooldown_state(0, ("error", None), tape) == "clear"
    assert unit.resolve_cooldown_bars({}) == 0
    assert unit.resolve_cooldown_bars({"cooldown_bars": None}) == 0
    assert unit.resolve_cooldown_bars({"cooldown_bars": "junk"}) == 0
    assert unit.resolve_cooldown_bars({"cooldown_bars": 16}) == 16


def test_builder_helper_off_never_touches_the_journal(tape, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("journal read with cooldown off")
    monkeypatch.setattr(unit, "last_strategy_close", boom)
    assert ssb._pullback_cooldown_skip("xrp_pullback_2h", {}, tape) == (None, True)
    assert ssb._pullback_cooldown_skip("xrp_pullback_2h", {"cooldown_bars": 0}, tape) == (None, True)


def test_builder_helper_three_states(tape, monkeypatch):
    frame = tape.iloc[:300]
    last_bar = frame["timestamp"].iloc[-1].to_pydatetime()
    cases = {
        ("found", last_bar - 16 * _TF + timedelta(minutes=5)): (False, True),   # 16 bars after -> cooling at cd16
        ("found", last_bar - 17 * _TF + timedelta(minutes=5)): (True, True),    # 17 bars after -> clear
        ("none", None): (True, True),                                          # never closed a trade
        ("error", None): (False, False),                                       # could not look: skip, do not record
    }
    for last, (clear, record) in cases.items():
        monkeypatch.setattr(unit, "last_strategy_close", lambda *_a, _l=last: _l)
        reason, rec = ssb._pullback_cooldown_skip("xrp_pullback_2h", {"cooldown_bars": 16}, frame)
        assert (reason is None) is clear, (last, reason)
        assert rec is record, last


def test_last_strategy_close_reads_live_closes_across_accounts(tmp_path):
    db = tmp_path / "j.db"
    assert unit.last_strategy_close("ada_pullback_2h", str(db))[0] == "error"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE trades (strategy_name TEXT, status TEXT, closed_at TEXT, is_backtest BOOLEAN, account_id TEXT)")
    assert unit.last_strategy_close("ada_pullback_2h", str(db)) == ("none", None)
    with sqlite3.connect(db) as c:
        c.executemany("INSERT INTO trades VALUES (?,?,?,?,?)", [
            ("ada_pullback_2h", "closed", "2026-12-01T10:00:00+00:00", 0, "bybit_2"),
            ("ada_pullback_2h", "closed", "2026-12-01T10:00:05+00:00", 0, "bybit_portfolio"),
            ("ada_pullback_2h", "closed", "2026-12-02T00:00:00+00:00", 1, "bybit_2"),       # backtest row: ignored
            ("ada_pullback_2h", "open", None, 0, "bybit_2"),                                  # open: ignored
            ("ada_pullback_2h_hd", "closed", "2026-12-02T00:00:00+00:00", 0, "bybit_1"),     # other leg: ignored
        ])
    st, dt = unit.last_strategy_close("ada_pullback_2h", str(db))
    assert st == "found" and dt == datetime(2026, 12, 1, 10, 0, 5, tzinfo=timezone.utc)
