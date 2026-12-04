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


def test_a_partial_near_signal_read_carries_the_found_items_and_names_the_gap():
    from datetime import timedelta
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 500 * 3600, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}]
    ns_item = {"order_package_id": None, "leg": "example_trend_1d", "symbol": "ETHUSDT", "side": "long", "timeframe": "1d",
               "status": "near_signal", "bars_to_signal": 1, "entry": None, "sl": None, "tp": None}
    kw = dict(cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": _bars("1h", 600, t0)}, horizons=(4,), lookback=300,
              system_book=[], desk_book=[], near_signals=[ns_item], built_at=cutoff + timedelta(seconds=30))
    p = dsp.build_scan_packet(**kw, near_signals_state="partial", near_signals_why="1 of 2 probeable looked; not looked: x/NONE")
    sb = p["system_book"]
    assert sb["near_signals_read_state"] == "partial" and [i["symbol"] for i in sb["items"]] == ["ETHUSDT"]
    assert any(m.startswith("system_book.near_signals") for m in p["meta"]["missing_inputs"])
    assert dsp.validate(p) == []
    assert dw.novelty_for(p, "ETHUSDT", "long") == "duplicates_near_signal"   # a found item is visible
    assert dw.novelty_for(p, "ETHUSDT", "short") == "unverifiable"            # not found != new while the read is partial
    # a partial read whose gap is not named is refused (could-not-look is never silent)
    bad = dsp.build_scan_packet(**kw, near_signals_state="partial", near_signals_why="x")
    bad["meta"]["missing_inputs"] = [m for m in bad["meta"]["missing_inputs"] if not m.startswith("system_book.near_signals")]
    assert any("near_signals" in x for x in dsp.validate(bad))


def test_geometry_prior_is_context_only_and_labelled_with_the_walk_forward_result():
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 86400 * 400, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}, {"symbol": "NODATA", "venue": "bybit", "classes": ["paper"]}]
    p = dsp.build_scan_packet(
        cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": _bars("1h", 3000, t0), "NODATA": None}, horizons=(1,),
        lookback=300, extra_candles={"4h": {}, "1d": {"ETHUSDT": _bars("1d", 400, t0)}})
    g = p["history"]["geometry_prior"]
    assert g["use"] == "context_only" and g["trade_gate"] == "closed"
    assert g["walk_forward"]["verdict"] == "INDETERMINATE" and g["walk_forward"]["unit"] == "RQ-20261203-d35c-03"
    assert g["read_state"] == "partial" and "NODATA" in g["unread"]  # a missing symbol is named, never dropped
    assert {r["side"] for r in g["rows"]} == {"long", "short"}
    r = g["rows"][0]
    assert r["n_used"] > 0 and r["state_used"] in ("conditional", "all_sample")
    assert abs(r["shrunk_net_r"]) <= abs(r["mean_r_gross"] - r["mean_cost_r"]) + 1e-6  # shrinkage never inflates
    assert dsp.validate(p) == []


def test_no_daily_candles_no_block():
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 86400 * 300, tz=timezone.utc)
    p = dsp.build_scan_packet(cutoff=cutoff, tf="1h", universe=[{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}],
                              candles={"ETHUSDT": _bars("1h", 3000, t0)}, horizons=(1,), lookback=300)
    assert "geometry_prior" not in p["history"]


def test_today_so_far_is_the_move_since_the_prior_daily_close_in_daily_atr():
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 86400 * 400, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}, {"symbol": "NODATA", "venue": "bybit", "classes": ["paper"]}]
    h1, d1 = _bars("1h", 3000, t0), _bars("1d", 400, t0)
    p = dsp.build_scan_packet(cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": h1, "NODATA": None}, horizons=(1,),
                              lookback=300, extra_candles={"1d": {"ETHUSDT": d1}})
    t = p["history"]["today_so_far"]
    assert t["read_state"] == "partial" and t["unread"] == ["NODATA"]
    r = t["rows"][0]
    last1h = dsp.closed_before(h1, "1h", cutoff)[-1]["close"]
    prior = dsp.closed_before(d1, "1d", cutoff)[-1]["close"]
    assert r["last_close"] == last1h and r["prior_daily_close"] == prior
    assert abs(r["move_atr"] - (last1h - prior) / r["daily_atr"]) < 1e-4
    assert dsp.validate(p) == []


def test_calendar_extras_reads_the_next_bar_and_leaves_unmapped_symbols_could_not_look():
    """DESK-INFRA 2026-12-04: nothing passed `calendar`, so every live packet row read could_not_look."""
    from datetime import timedelta
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 500 * 3600, tz=timezone.utc)
    cal = {"symbol_event_classes": {"ETH": ["nfp", "cpi"], "MES": ["nfp"]},
           "events": [{"class": "nfp", "time": (cutoff + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"), "impact": 0.9},
                      {"class": "cpi", "time": (cutoff + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ"), "impact": 0.9},
                      {"class": "nfp", "time": (cutoff - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "impact": 0.9}]}
    ex = dsp.calendar_extras(["ETHUSDT", "SPY"], cutoff, "1h", cal=cal)
    assert list(ex) == ["ETHUSDT"] and len(ex["ETHUSDT"]["calendar"]) == 1 and ex["ETHUSDT"]["calendar"][0].startswith("nfp ")
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}, {"symbol": "SPY", "venue": "alpaca", "classes": ["paper"]}]
    bars = _bars("1h", 600, t0)
    p = dsp.build_scan_packet(cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": bars, "SPY": bars}, horizons=(4,),
                              lookback=300, system_book=[], desk_book=[], near_signals=[], extras=ex,
                              built_at=cutoff + timedelta(seconds=30))
    rows = {u["symbol"]: u["calendar"] for u in p["universe"]}
    assert rows["ETHUSDT"]["read_state"] == "read" and len(rows["ETHUSDT"]["events_next_bar"]) == 1
    assert rows["SPY"]["read_state"] == "could_not_look"                      # unmapped: never claimed empty
    assert any(m.startswith("universe.SPY.calendar") for m in p["meta"]["missing_inputs"])
    assert dsp.validate(p) == []
    assert dsp.calendar_extras(["ETHUSDT"], cutoff, "1h", cal={"symbol_event_classes": {"ETH": ["nfp"]}, "events": []}) == {
        "ETHUSDT": {"calendar": []}}                                          # mapped and nothing dated: read, empty


def test_desk_book_carries_the_desks_open_positions_from_the_open_package_read(tmp_path):
    """DESK-INFRA 2026-12-04: desk_book held only pending proposals, so an open claude_desk_macro BTC long (a brief release, no
    propose_entry row) was absent and a fresh wake could not see the desk already held it."""
    from datetime import timedelta
    sb = [{"order_package_id": "pkg-532c", "leg": "claude_desk_macro", "symbol": "BTCUSDT", "side": "long", "timeframe": "1d",
           "status": "open", "bars_to_signal": None, "entry": 1.0, "sl": 0.9, "tp": 1.2},
          {"order_package_id": "pkg-abc", "leg": "gld_pullback_1d", "symbol": "GLD", "side": "short", "timeframe": "1d",
           "status": "open", "bars_to_signal": None, "entry": 1.0, "sl": 1.1, "tp": 0.8}]
    dec = tmp_path / "decisions.jsonl"
    dec.write_text('{"action": "propose_entry", "decision_id": "DD-20261204T1000Z-scan-1h-SPY-x-1", "order_package_id": "pkg-spy"}\n')
    items = dsp.desk_open_from_system_book(sb + [{"order_package_id": "pkg-spy", "leg": "claude_desk", "symbol": "SPY",
                                                  "side": "long", "timeframe": "1h", "status": "open"}], dec)
    assert [(i["symbol"], i["side"], i["status"]) for i in items] == [("BTCUSDT", "long", "open"), ("SPY", "long", "open")]
    assert items[0]["decision_id"] is None and items[1]["decision_id"] == "DD-20261204T1000Z-scan-1h-SPY-x-1"
    assert [i["leg"] for i in items] == ["claude_desk_macro", "claude_desk"]       # (c) the leg rides on each item, never null
    assert (items[0]["entry"], items[0]["sl"], items[0]["tp"]) == (1.0, 0.9, 1.2)   # the live bracket rides on each open item
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    cutoff = datetime.fromtimestamp(t0 + 500 * 3600, tz=timezone.utc)
    p = dsp.build_scan_packet(cutoff=cutoff, tf="1h", universe=[{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}],
                              candles={"ETHUSDT": _bars("1h", 600, t0)}, horizons=(4,), lookback=300, system_book=sb,
                              desk_book=items, near_signals=[], built_at=cutoff + timedelta(seconds=30))
    assert dsp.validate(p) == []                       # a null decision_id on an open item conforms
    assert [i["order_package_id"] for i in p["desk_book"]["items"]] == ["pkg-532c", "pkg-spy"]
    assert p["features_at_review"]["n_desk_open"] == 2
