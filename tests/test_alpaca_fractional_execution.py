"""FRACTIONAL-ETF-EXECUTION (2026-11-29): fractional-share longs on Alpaca.

Venue facts this encodes (measured on paper, run ids in
docs/plans/fractional-etf-execution-design.md): a fractional order must be a
SIMPLE ``day`` order (bracket / OCO refused, run 45251691248); a resting
fractional stop holds every share, so no take-profit can rest beside it; a
fractional DAY stop placed while the market is closed is accepted and queued
(run 45399132227). So: whole shares keep the GTC bracket; a long refused on
whole shares is sized fractionally, protected by a venue DAY stop (re-armed by
the naked sweep each session) and a system-held take-profit.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.core.coordinator import OrderPackage
from src.units.accounts.alpaca_client import AlpacaClient, is_fractional_qty
from src.units.accounts.risk import (
    RiskManager,
    fractional_fallback_ok,
    is_fractional_entry,
    size_order_from_cfg,
)

_RISK = {"risk_pct": 0.01, "daily_usd": 100_000, "min_balance_usd": 50}


def _pkg(symbol="IWM", direction="long", entry=298.50, sl=282.02, tp=328.05):
    return OrderPackage(strategy="s", symbol=symbol, direction=direction,
                        entry=entry, sl=sl, tp=tp, meta={"strategy_name": "s"})


# ── sizing ────────────────────────────────────────────────────────────────
def test_sub_one_share_falls_back_to_fractional():
    # balance 1k, 1% = $10 budget, $16.48 risk/share -> 0.6 sh. Without the
    # fallback the whole path now trades 1 share (MIN-ONE-UNIT-WHOLE-UNIT-SIZING (operator 2026-12-02)); with
    # it, the fractional-capable long keeps normal risk sizing.
    rm = RiskManager(dict(_RISK))
    assert rm.position_size(_pkg(), 1_000, whole_units=True) == 1.0
    q = rm.position_size(_pkg(), 1_000, whole_units=True, fractional_fallback=True)
    assert 0.5 < q < 1.0
    assert q * 16.48 <= 10.0 + 1e-6  # never more than the risk budget


def test_unaffordable_share_sized_to_available_cash():
    # $30 free, $298.50 share: whole-share margin cap -> 0; fractional fits the cash.
    rm = RiskManager(dict(_RISK, risk_pct=0.5))
    q = rm.position_size(_pkg(), 194, whole_units=True, available_usd=30.0,
                         fractional_fallback=True)
    assert 0 < q < 1.0
    assert q * 298.50 <= 30.0


def test_whole_share_preferred_when_it_fits():
    rm = RiskManager(dict(_RISK))
    assert rm.position_size(_pkg(), 100_000, whole_units=True,
                            fractional_fallback=True) == float(
        rm.position_size(_pkg(), 100_000, whole_units=True))


def test_below_min_notional_refused():
    rm = RiskManager(dict(_RISK, risk_pct=0.00003))  # $0.03 budget -> 0.001 sh = $0.30 < $1
    assert rm.position_size(_pkg(), 1_000, whole_units=True, fractional_fallback=True) == 0.0


def test_fallback_scope():
    assert fractional_fallback_ok("alpaca", "long", "UPRO")
    assert not fractional_fallback_ok("alpaca", "short", "UPRO")
    assert not fractional_fallback_ok("bybit", "long", "BTCUSDT")
    assert not fractional_fallback_ok("alpaca", "long", "SLV251219C00030000")  # option
    assert is_fractional_entry("alpaca", "Buy", "SPY", 0.4)
    assert not is_fractional_entry("alpaca", "Buy", "SPY", 1.4)
    assert not is_fractional_entry("alpaca", "Sell", "SPY", 0.4)


def test_size_order_from_cfg_uses_fallback_for_alpaca_long_only():
    cfg = {"exchange": "alpaca", "risk": dict(_RISK)}
    cfg.update(_RISK)
    assert 0 < size_order_from_cfg(_pkg(), cfg, 1_000) < 1
    # a short cannot be fractional: one share (MIN-ONE-UNIT-WHOLE-UNIT-SIZING (operator 2026-12-02))
    assert size_order_from_cfg(_pkg(direction="short", sl=314.98, tp=268.95), cfg, 1_000) == 1.0


# ── client ────────────────────────────────────────────────────────────────
def _client(monkeypatch, status="filled", fill_qty="0.4"):
    cli = AlpacaClient(api_key="k", api_secret="s", env="paper")
    posts: List[Dict[str, Any]] = []

    def fake(method, path, json_body=None):
        if method == "POST":
            posts.append(dict(json_body))
            return {"retCode": 0, "result": {"id": f"o{len(posts)}"}}
        if method == "GET" and path.startswith("/v2/orders/"):
            return {"retCode": 0, "result": {"status": status, "filled_qty": fill_qty,
                                              "filled_avg_price": "100.5"}}
        return {"retCode": 0, "result": []}

    monkeypatch.setattr(cli, "_request", fake)
    monkeypatch.setenv("ALPACA_PLACE_CONFIRM_S", "1")
    return cli, posts


def test_fractional_entry_is_simple_day_then_day_stop(monkeypatch):
    cli, posts = _client(monkeypatch)
    out = cli.place({"symbol": "UPRO", "side": "Buy", "qty": 0.4, "sl": 95.0, "tp": 110.0})
    assert out["retCode"] == 0 and out["result"]["fractional"] is True
    entry, stop = posts
    assert entry == {"symbol": "UPRO", "qty": "0.4", "side": "buy",
                     "type": "market", "time_in_force": "day"}
    assert stop["type"] == "stop" and stop["time_in_force"] == "day"
    assert stop["qty"] == "0.4" and stop["side"] == "sell" and stop["stop_price"] == "95.00"
    assert "order_class" not in stop  # no OCO / bracket for fractional
    assert out["result"]["target"] == "system_held"


def test_fractional_entry_unfilled_leaves_stop_to_sweep(monkeypatch):
    cli, posts = _client(monkeypatch, status="new")
    monkeypatch.setenv("ALPACA_PLACE_CONFIRM_S", "0.3")
    out = cli.place({"symbol": "UPRO", "side": "Buy", "qty": 0.4, "sl": 95.0, "tp": 110.0})
    assert out["retCode"] == 0 and len(posts) == 1 and "protection" not in out


def test_whole_share_entry_unchanged(monkeypatch):
    cli, posts = _client(monkeypatch, fill_qty="2")
    cli.place({"symbol": "UPRO", "side": "Buy", "qty": 2, "sl": 95.0, "tp": 110.0})
    assert posts[0]["order_class"] == "bracket" and posts[0]["time_in_force"] == "gtc"


def test_fractional_rearm_places_day_stop_not_oco(monkeypatch):
    cli, posts = _client(monkeypatch)
    monkeypatch.setattr(cli, "_scoped_rearm_cancel", lambda *a, **k: (None, []))
    out = cli.place_protective({"symbol": "UPRO", "direction": "long", "qty": 0.4,
                                "sl": 95.0, "tp": 110.0, "sibling_qtys": []})
    assert out["retCode"] == 0 and out["target"] == "system_held"
    assert posts == [{"symbol": "UPRO", "qty": "0.4", "side": "sell", "type": "stop",
                      "time_in_force": "day", "stop_price": "95.00"}]


def test_place_stop_only_fractional(monkeypatch):
    cli, posts = _client(monkeypatch)
    assert cli.place_stop_only("UPRO", "long", 0.4, 95.0)["retCode"] == 0
    assert posts[0]["qty"] == "0.4" and posts[0]["time_in_force"] == "day"


def test_is_fractional_qty():
    assert is_fractional_qty(0.4) and is_fractional_qty("0.123456789")
    assert not is_fractional_qty(3) and not is_fractional_qty("16.000000000")
    assert not is_fractional_qty(None) and not is_fractional_qty(0)


# ── system-held take-profit ────────────────────────────────────────────────
class _Cli:
    def __init__(self, px, age=5.0):
        self._lt = {"price": px, "age_s": age}

    def latest_trade(self, symbol):
        return self._lt


def _row(tp=110.0, direction="long"):
    return {"id": 1, "take_profit_1": tp, "direction": direction, "position_size": 0.4}


@pytest.fixture
def om(monkeypatch):
    from src.runtime import order_monitor as m
    calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(m, "_exit_alpaca_row",
                        lambda db, row, a, s, *, reason, why: calls.append(
                            {"reason": reason, "why": why}) or "exited")
    monkeypatch.setattr(m, "_us_equity_session", lambda now=None: "rth")
    return m, calls


def test_tp_watch_exits_when_crossed(om):
    m, calls = om
    assert m._fractional_tp_watch(None, _Cli(110.2), "alpaca_live", "UPRO", _row()) == "exited"
    assert calls and calls[0]["reason"] == "tp"


def test_tp_watch_armed_below_tp(om):
    m, calls = om
    assert m._fractional_tp_watch(None, _Cli(109.9), "a", "UPRO", _row()) == "armed" and not calls


def test_tp_watch_never_sends_off_session(om, monkeypatch):
    m, calls = om
    monkeypatch.setattr(m, "_us_equity_session", lambda now=None: "extended")
    assert m._fractional_tp_watch(None, _Cli(120.0), "a", "UPRO", _row()) == "off_session"
    assert not calls


def test_tp_watch_stale_price_does_nothing(om):
    m, calls = om
    assert m._fractional_tp_watch(None, _Cli(120.0, age=900), "a", "UPRO", _row()) == "no_price"
    assert not calls


def test_fractional_row_detection():
    from src.runtime import order_monitor as m
    assert m._is_fractional_row({"position_size": 0.4})
    assert not m._is_fractional_row({"position_size": 8.0})
