"""DESK-MULTI-TIMEFRAME-ROWS (merged-desk item 1): 4h / 1d base-rate rows keyed by timeframe, and the ETF session stop."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "trading-desk"))

import desk_scan_packet as dsp  # noqa: E402
import desk_write as dw  # noqa: E402


def _bars(tf: str, n: int, t0: int):
    sec = dsp.TF_SECONDS[tf]
    return [{"time": t0 + sec * i, "open": 100 + i % 7, "high": 102 + i % 7, "low": 98 + i % 7,
             "close": 100 + (i * 3) % 11} for i in range(n)]


def test_packet_carries_4h_and_1d_rows_beside_the_1h_rows():
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 86400 * 300, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}]
    p = dsp.build_scan_packet(
        cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": _bars("1h", 3000, t0)}, horizons=(1, 4), lookback=300,
        extra_candles={"4h": {"ETHUSDT": _bars("4h", 1000, t0)}, "1d": {"ETHUSDT": _bars("1d", 300, t0)}})
    keys = {(r["timeframe"], r["horizon_bars"]) for r in p["history"]["rows"]}
    assert {("1h", 1), ("1h", 4), ("4h", 3), ("4h", 30), ("1d", 1), ("1d", 5)} <= keys
    assert len(keys) == len(p["history"]["rows"]) // 2  # one row per side, no duplicate (symbol, tf, side, h)
    assert not [x for x in dsp.validate(p) if "history" in x]


def test_history_row_is_keyed_by_timeframe_and_defaults_to_the_universe_one():
    packet = {"universe": [{"symbol": "S", "timeframe": "1h"}],
              "history": {"rows": [{"symbol": "S", "timeframe": "1h", "side": "long", "horizon_bars": 4, "n": 1},
                                   {"symbol": "S", "timeframe": "4h", "side": "long", "horizon_bars": 4, "n": 2}]}}
    assert dw.history_row(packet, "S", "long", 4)["n"] == 1
    assert dw.history_row(packet, "S", "long", 4, "4h")["n"] == 2
    assert dw.history_row(packet, "S", "long", 4, "1d") is None


def test_sessions_stop_skips_weekends():
    fri = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    assert dw.sessions_to_max_hold_min(fri, 1) == 3 * 1440  # Fri -> Mon
    assert dw.sessions_to_max_hold_min(fri, 5) == 7 * 1440
    assert dw.sessions_to_max_hold_min(datetime(2026, 12, 7, 15, tzinfo=timezone.utc), 2) == 2 * 1440
