"""OPTIONS-FILLED-ENTRY-ORPHANED (Manager 12-03d; verified in code 2026-12-03 23:55Z).

MEASURED: both debit spreads that ever FILLED on alpaca_options_paper became orphans within ~2 minutes (SLV 11-25, GDX 12-02: row 8852's entry mleg
filled 16:44:05Z, its legs were adopted as orphans 8901/8902 at 16:44:39Z and the row itself was closed `exchange_flat_reconciled` at 16:45:39Z).
ROOT CAUSE (code): `_reconcile_orphan_exchange_positions` keys the venue snapshot and the journal by plain (symbol, side). An options-expression row
carries the UNDERLYING (``GDX``) with its contracts under ``notes.options.legs[].symbol``, while the venue holds the legs under their OCC symbols. So
(1) the row's (GDX, long) is never in the snapshot -> "absent" -> after the confirm window and a per-symbol 404 on ``GDX`` it is closed as flat while the
legs are still open; and (2) each OCC leg matches no open row -> adopted as an orphan -> later flattened at market with no pnl.
FIX: for an options-expression account, an open row with recorded legs is PRESENT while ANY of its legs is in the snapshot (never armed or closed), and a
position that is a leg of an open options row is never adopted as an orphan. Equity accounts and an options row with no recorded legs are unchanged."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from src.runtime.order_monitor import _reconcile_orphan_exchange_positions
from src.units.db.database import Database

LONG_LEG, SHORT_LEG = "GDX261224C00080000", "GDX261224C00080500"
_CFGS = {
    "alpaca_options_paper": {"account_id": "alpaca_options_paper", "exchange": "alpaca", "mode": "live",
                             "options": {"express_as": "debit_vertical"}},
    "alpaca_live": {"account_id": "alpaca_live", "exchange": "alpaca", "mode": "live", "options": None},
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    p = tmp_path / "trade_journal.db"
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(p))
    monkeypatch.setenv("RECONCILER_CLOSE_CONFIRM_SECONDS", "0")
    import src.runtime.order_monitor as om
    for d in (om._PENDING_SNAPSHOT_DISAPPEAR_CONFIRM, om._PENDING_ORPHAN_DISAPPEAR_CONFIRM, om._RESET_ALERT_LATCHED,
              om._RESET_SUSPECT_ROWS, om._RESET_SUSPECT_FLAGGED):
        d.clear()
    monkeypatch.setattr(om, "_send_reset_alert", lambda msg, caller: None)
    monkeypatch.setattr("src.runtime.order_monitor._load_account_cfgs_for_reconcile", lambda: _CFGS)
    monkeypatch.setattr("src.runtime.execution_diagnostics.enqueue_exchange_orphan_adoption", lambda **kw: None)
    monkeypatch.setenv("ORPHAN_POSITION_POLICY", "adopt")
    yield Database(db_path=str(p))


def _spread_row(db, account="alpaca_options_paper", legs=True):
    notes = {"options": {"legs": [{"symbol": LONG_LEG, "side": "buy"}, {"symbol": SHORT_LEG, "side": "sell"}]}} if legs else {}
    db.insert_trade({"timestamp": "2026-12-02T14:53:29+00:00", "symbol": "GDX", "direction": "long", "entry_price": 0.38, "position_size": 1.0,
                     "setup_type": "gdx_pullback_1d", "status": "open", "is_backtest": 0, "strategy_name": "gdx_pullback_1d",
                     "account_id": account, "notes": json.dumps(notes)})
    c = db.connect()
    try:
        return int(c.execute("SELECT id FROM trades ORDER BY id DESC LIMIT 1").fetchone()[0])
    finally:
        c.close()


def _legs_on_venue():
    return [{"symbol": LONG_LEG, "side": "long", "size": 1.0, "entry_price": 2.95, "unrealised_pnl": 0.0},
            {"symbol": SHORT_LEG, "side": "short", "size": 1.0, "entry_price": 2.57, "unrealised_pnl": 0.0}]


def _rows(db):
    c = db.connect()
    try:
        c.row_factory = __import__("sqlite3").Row
        return [dict(r) for r in c.execute("SELECT id, symbol, status, strategy_name, exit_reason FROM trades ORDER BY id")]
    finally:
        c.close()


def _run(db, positions, present=False, passes=3, account="alpaca_options_paper"):
    """The venue snapshot belongs to ONE account (the other configured account sees an empty book)."""
    out = []
    by_account = lambda cfg: positions if (cfg or {}).get("account_id") == account else []  # noqa: E731
    with patch("src.units.accounts.clients.account_open_positions", side_effect=by_account), \
            patch("src.units.accounts.clients.account_position_present", return_value=present), \
            patch("src.runtime.order_monitor.account_position_present", return_value=present, create=True):
        for _ in range(passes):
            out.append(_reconcile_orphan_exchange_positions(db))
    return out


def test_a_filled_spread_keeps_its_row_open_and_its_legs_are_not_adopted(db):
    tid = _spread_row(db)
    # `present=False` is exactly what the per-symbol read answers for the UNDERLYING (GET /v2/positions/GDX is a 404: the legs are OCC symbols)
    _run(db, _legs_on_venue(), present=False)
    rows = _rows(db)
    assert [(r["id"], r["status"], r["strategy_name"]) for r in rows] == [(tid, "open", "gdx_pullback_1d")]      # no orphan rows, the spread row stays open


def test_one_leg_still_on_the_venue_keeps_the_row_present(db):
    tid = _spread_row(db)
    _run(db, [_legs_on_venue()[0]], present=False)
    assert [(r["id"], r["status"]) for r in _rows(db) if r["id"] == tid] == [(tid, "open")]


def test_when_every_leg_is_gone_the_row_closes_as_before(db):
    tid = _spread_row(db)
    _run(db, [], present=False)
    r = next(x for x in _rows(db) if x["id"] == tid)
    assert r["status"] == "closed" and r["exit_reason"] == "exchange_flat_reconciled"


def test_an_options_row_with_no_recorded_legs_is_unchanged(db):
    tid = _spread_row(db, legs=False)
    _run(db, _legs_on_venue(), present=False)
    rows = _rows(db)
    assert next(x for x in rows if x["id"] == tid)["status"] == "closed"                    # legacy: nothing to match on, behaviour untouched
    assert any(x["strategy_name"] == "orphan_adopt" for x in rows)


def test_an_unrelated_option_position_is_still_an_orphan(db):
    tid = _spread_row(db)
    other = [{"symbol": "SLV261231P00034000", "side": "short", "size": 1.0, "entry_price": 1.5, "unrealised_pnl": 0.0}]
    _run(db, _legs_on_venue() + other, present=False)
    rows = _rows(db)
    assert next(x for x in rows if x["id"] == tid)["status"] == "open"
    adopted = [x for x in rows if x["strategy_name"] == "orphan_adopt"]
    assert [x["symbol"] for x in adopted] == ["SLV261231P00034000"]                          # only the position no row owns


def test_an_equity_account_is_untouched(db):
    db.insert_trade({"timestamp": "2026-12-02T14:53:29+00:00", "symbol": "SPY", "direction": "long", "entry_price": 600.0, "position_size": 2.0,
                     "setup_type": "x", "status": "open", "is_backtest": 0, "strategy_name": "spy_trend_long_1d",
                     "account_id": "alpaca_live", "notes": "{}"})
    _run(db, [], present=False, account="alpaca_live")
    assert [(r["symbol"], r["status"]) for r in _rows(db)] == [("SPY", "closed")]
