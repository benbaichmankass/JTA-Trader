"""UI-POSITION-MARK: last-known mark, market state, and ESTIMATED P&L / R on /positions rows."""
from __future__ import annotations

import asyncio

import pytest

from src.web.api import _position_mark as pm
from src.web.api.routers import dashboard as dash

BAR_OPEN = 1796417700            # Fri 2026-12-04 20:55Z, the last regular-session 5m bar
CLOSE = BAR_OPEN + 300


@pytest.fixture(autouse=True)
def _fresh():
    pm.reset_cache()
    yield
    pm.reset_cache()


def _row(**kw):
    r = {"symbol": "XLU", "side": "buy", "qty": 3.0, "entryPrice": 44.6465, "stopLoss": 43.6465, "unrealizedPnl": None,
         "unrealizedPnlSource": "unavailable", "unrealizedPnlProvenance": "unverified"}
    r.update(kw)
    return r


def test_mark_for_takes_latest_bar_and_reports_its_close_time():
    bars = [{"time": BAR_OPEN - 300, "close": 44.0}, {"time": BAR_OPEN, "close": 44.39}]
    assert pm.mark_for("xlu", fetch=lambda s: bars) == {"price": 44.39, "asof_epoch": CLOSE}


def test_mark_for_failure_and_empty_are_none_not_zero():
    def boom(s):
        raise RuntimeError("x")
    assert pm.mark_for("XLU", fetch=boom) is None
    pm.reset_cache()
    assert pm.mark_for("XLU", fetch=lambda s: []) is None
    pm.reset_cache()
    assert pm.mark_for("XLU", fetch=lambda s: [{"time": BAR_OPEN, "close": 0}]) is None


def test_closed_market_estimates_pnl_and_r_and_labels_them():
    rows = [_row()]
    pm.apply(rows, {"XLU": {"price": 44.39, "asof_epoch": CLOSE}}, now_epoch=CLOSE + 14 * 3600)
    r = rows[0]
    assert (r["markPrice"], r["marketState"], r["markAsOf"]) == (44.39, "closed", "2026-12-04T21:00:00Z")
    assert r["markSource"] == pm.MARK_SOURCE
    assert r["unrealizedPnl"] == round((44.39 - 44.6465) * 3, 2)           # -0.77
    assert r["unrealizedPnlSource"] == "markprice_local" and r["unrealizedPnlProvenance"] == "estimated"
    assert r["estimatedOpenR"] == round((44.39 - 44.6465) / 1.0, 4)


def test_open_market_state_and_short_side_sign():
    rows = [_row(side="sell", stopLoss=45.6465)]
    pm.apply(rows, {"XLU": {"price": 44.0, "asof_epoch": CLOSE}}, now_epoch=CLOSE + 120)
    assert rows[0]["marketState"] == "open"
    assert rows[0]["unrealizedPnl"] > 0 and rows[0]["estimatedOpenR"] > 0


def test_broker_value_is_never_overwritten():
    rows = [_row(unrealizedPnl=-0.71, unrealizedPnlSource="bybit_positions", unrealizedPnlProvenance="measured")]
    pm.apply(rows, {"XLU": {"price": 44.39, "asof_epoch": CLOSE}}, now_epoch=CLOSE + 60)
    assert rows[0]["unrealizedPnl"] == -0.71 and rows[0]["unrealizedPnlProvenance"] == "measured"
    assert rows[0]["markPrice"] == 44.39


def test_no_mark_leaves_everything_null_and_no_r_without_a_stop():
    rows = [_row()]
    pm.apply(rows, {}, now_epoch=CLOSE)
    assert rows[0]["markPrice"] is None and rows[0]["marketState"] is None and rows[0]["unrealizedPnl"] is None
    rows = [_row(stopLoss=None)]
    pm.apply(rows, {"XLU": {"price": 44.39, "asof_epoch": CLOSE}}, now_epoch=CLOSE)
    assert rows[0]["estimatedOpenR"] is None and rows[0]["unrealizedPnl"] is not None


def test_positions_build_carries_the_mark_fields(monkeypatch):
    row = (1, "alpaca_live", "XLU", "long", 3.0, 44.6465, "2026-12-03T19:59:32Z", None, None, "p", 0, "real_money", None, "pkg-1")
    monkeypatch.setattr(dash, "_fetch_open_position_rows", lambda include: [row])
    monkeypatch.setattr(dash, "_telemetry_map", lambda: {})
    monkeypatch.setattr(dash, "_account_exchanges", lambda: {})
    monkeypatch.setattr(dash, "_attach_last_ltr_review", lambda rows: rows)

    async def none_pnl(fn, *a):
        return None, "unavailable"
    monkeypatch.setattr(dash, "run_account_read", none_pnl)
    monkeypatch.setattr(pm, "_default_fetch", lambda s: [{"time": BAR_OPEN, "close": 44.39}])
    out = asyncio.run(dash._build_positions(True))
    assert out[0]["markPrice"] == 44.39 and out[0]["unrealizedPnlSource"] == "markprice_local"
    assert out[0]["unrealizedPnlProvenance"] == "estimated"


def test_mark_attach_failure_degrades_to_null_fields(monkeypatch):
    row = (1, "alpaca_live", "XLU", "long", 3.0, 44.6465, "2026-12-03T19:59:32Z", None, None, "p", 0, "real_money", None, None)
    monkeypatch.setattr(dash, "_fetch_open_position_rows", lambda include: [row])
    monkeypatch.setattr(dash, "_telemetry_map", lambda: {})
    monkeypatch.setattr(dash, "_account_exchanges", lambda: {})
    monkeypatch.setattr(dash, "_attach_last_ltr_review", lambda rows: rows)

    async def none_pnl(fn, *a):
        return None, "unavailable"
    monkeypatch.setattr(dash, "run_account_read", none_pnl)

    async def boom(rows):
        raise RuntimeError("x")
    monkeypatch.setattr(dash, "_attach_marks", boom)
    out = asyncio.run(dash._build_positions(True))
    assert out[0]["markPrice"] is None and out[0]["marketState"] is None
