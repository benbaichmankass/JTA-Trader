"""UI backend item 1: prop trades in the open- and closed-trade shapes (src/prop/prop_wire.py), include_prop on the routes."""
from __future__ import annotations

import asyncio
import json

from fastapi import Response

# collapsed-state: unverified — these tests pin the prop P&L provenance word (measured | unverified), not the R-basis r_state.
from src.prop import prop_wire
from src.prop.prop_overview import annotate_trade_state, attach_trade_brackets


def _fills():
    opener = {"id": 10, "account_id": "velotrade_1", "ticket_id": "T1", "symbol": "ETHUSDT", "direction": "long", "qty": 0.36,
              "entry_price": 1500.0, "status": "open", "sl": 1550.0, "tp": 1700.0, "opened_at": "2026-12-03T20:00:00+00:00",
              "reported_at": "2026-12-03T20:01:00+00:00",
              "amendments": json.dumps([{"at": "x", "sl_before": 1450.0, "sl": 1550.0, "tp_before": 1700.0, "tp": 1700.0}])}
    closer = {"id": 11, "account_id": "velotrade_1", "ticket_id": "T1", "symbol": "ETHUSDT", "direction": "long", "qty": 0.36,
              "entry_price": 1500.0, "exit_price": 1600.0, "pnl": 36.0, "pnl_percent": None, "status": "closed", "reason": "manual",
              "closed_at": "2026-12-04T01:03:09+00:00", "reported_at": "2026-12-04T01:13:09+00:00", "sl": None, "tp": None,
              "raw": json.dumps({"pnl_basis": "venue fills: (exit - entry fill) x size"})}
    fills = [opener, closer]
    annotate_trade_state(fills)
    attach_trade_brackets(fills)
    return fills


def test_closed_row_carries_bracket_r_and_provenance():
    (row,) = prop_wire.closed_rows(_fills())
    assert row["id"] == "prop-11" and row["source"] == "prop_journal" and row["accountClass"] == "prop"
    assert row["side"] == "buy" and row["account"] == "velotrade_1"
    assert row["stopLoss"] == 1550.0 and row["takeProfit"] == 1700.0          # the opening row's levels
    assert row["entryStopLoss"] == 1450.0 and row["bracketReadState"] == "measured"
    assert row["rMultiple"] == 2.0 and row["rProvenance"] == "estimated"      # (1600-1500)/(1500-1450): the OPENING stop
    assert row["realizedPnl"] == 36.0 and row["pnlProvenance"] == "measured"
    assert row["closeReason"] == "manual" and row["closeReasonLabel"]
    assert row["direction"] == "long" and row["side"] == "buy" and row["assetClass"] and row["orderPackageId"] is None
    assert row["r"] == {"closedR": 2.0, "rProvenance": "estimated"}


def test_closed_row_with_no_levels_has_null_r_and_a_named_read_state_never_zero():
    f = _fills()
    for r in f:
        r["sl"] = r["tp"] = None
        r["amendments"] = None
    attach_trade_brackets(f)
    (row,) = prop_wire.closed_rows(f)
    assert row["stopLoss"] is None and row["takeProfit"] is None
    assert row["rMultiple"] is None and row["rProvenance"] is None
    assert row["bracketReadState"] == "no_record"


def test_pnl_without_a_venue_basis_is_unverified_and_no_pnl_is_null():
    f = _fills()
    f[1]["raw"] = "{}"
    assert prop_wire.closed_rows(f)[0]["pnlProvenance"] == "unverified"
    f[1]["pnl"] = None
    row = prop_wire.closed_rows(f)[0]
    assert row["realizedPnl"] is None and row["pnlProvenance"] is None


def test_venue_states_map_to_broker():
    for state in ("venue_snapshot", "venue_position"):
        row = prop_wire.open_wire_row({"id": 1, "account_id": "a", "symbol": "X", "side": "long", "entry_price": 1.0,
                                       "unrealized_pnl": 3.0, "unrealized_state": state, "unrealized_provenance": "measured"})
        assert row["unrealizedPnlSource"] == "broker" and row["unrealizedPnlProvenance"] == "measured"


def test_short_r_and_since_filter():
    assert prop_wire.closed_r_multiple("sell", 100.0, 90.0, 105.0) == 2.0
    assert prop_wire.closed_r_multiple("sell", 100.0, 110.0, 105.0) == -2.0
    assert prop_wire.closed_r_multiple("buy", 100.0, 110.0, 105.0) is None      # a stop on the wrong side is no R
    assert prop_wire.closed_rows(_fills(), "2026-12-05T00:00:00+00:00") == []


def test_open_row_has_one_upnl_with_its_source_and_r_from_the_mark():
    row = prop_wire.open_wire_row(
        {"id": 5, "account_id": "velotrade_1", "symbol": "SOLUSDT", "side": "short", "qty": 6.82, "entry_price": 87.64,
         "sl": 89.1, "tp": 80.0, "ticket_id": "T9", "opened_at": "t", "unrealized_pnl": -4.2,
         "unrealized_provenance": "estimated", "unrealized_state": "mark_estimate", "unrealized_mark": 88.0},
        {"final_sl": 89.5, "final_tp": 80.0, "read_state": "measured"})
    assert row["id"] == "prop-5" and row["side"] == "sell" and row["accountClass"] == "prop"
    assert row["stopLoss"] == 89.5 and row["takeProfit"] == 80.0                # the journal's amended stop wins
    assert row["unrealizedPnl"] == -4.2 and row["unrealizedPnlSource"] == "estimate" and row["unrealizedPnlState"] == "mark_estimate"
    assert row["direction"] == "short" and row["assetClass"] and row["orderPackageId"] is None
    assert row["unrealizedPnlProvenance"] == "estimated" and row["unrealizedPnlReadState"] == "read"
    assert row["r"]["openR"] == round((87.64 - 88.0) / (89.5 - 87.64), 4) and row["r"]["rProvenance"] == "estimated"
    # a stop moved past entry (locked profit) leaves no risk distance: R is null, never a negative or zero stand-in
    locked = prop_wire.open_wire_row({"id": 7, "account_id": "a", "symbol": "X", "side": "short", "entry_price": 87.64,
                                      "sl": 85.5, "unrealized_mark": 88.0})
    assert locked["stopLoss"] == 85.5 and locked["r"] is None


def test_open_row_without_a_number_says_not_reported_not_zero():
    row = prop_wire.open_wire_row({"id": 6, "account_id": "a", "symbol": "X", "side": "long", "entry_price": 1.0,
                                   "unrealized_pnl": None, "unrealized_state": "not_reported"})
    assert row["unrealizedPnl"] is None and row["unrealizedPnlReadState"] == "not_reported" and row["unrealizedPnlSource"] == "unavailable"
    assert row["stopLoss"] is None and row["r"] is None


def test_positions_route_include_prop_appends_rows_and_a_failed_read_is_a_header_not_an_empty_list(monkeypatch):
    from src.web.api.routers import dashboard as dash

    async def fake_swr(self_or_key, *a, **k):  # pragma: no cover - replaced below
        return [], 0.0, "fresh"

    class _Swr:
        async def aget(self, key, build):
            return [{"id": "1", "account": "bybit_2"}], 0.1, "fresh"

    monkeypatch.setattr(dash, "_POSITIONS_SWR", _Swr())
    monkeypatch.setattr(prop_wire, "open_rows", lambda: [{"id": "prop-5", "accountClass": "prop"}])
    resp = Response()
    out = asyncio.run(dash.get_positions(include_paper=False, include_demo=False, include_prop=True, response=resp))
    assert [r["id"] for r in out] == ["1", "prop-5"] and resp.headers["X-Prop-State"] == "read"

    def boom():
        raise RuntimeError("journal locked")

    monkeypatch.setattr(prop_wire, "open_rows", boom)
    resp = Response()
    out = asyncio.run(dash.get_positions(include_paper=False, include_demo=False, include_prop=True, response=resp))
    assert [r["id"] for r in out] == ["1"] and resp.headers["X-Prop-State"] == "unreadable"

    resp = Response()      # not asked: untouched, and a direct caller's default object never turns it on
    out = asyncio.run(dash.get_positions(include_paper=False, include_demo=False, response=resp))
    assert [r["id"] for r in out] == ["1"] and resp.headers["X-Prop-State"] == "not_requested"


def test_closed_page_merge_states_and_paging(monkeypatch):
    main = [{"id": "1", "closedAt": "2026-12-04T00:00:00+00:00"}]
    monkeypatch.setattr(prop_wire, "read_prop_fills", lambda: _fills())
    assert prop_wire.merge_into_closed_page(main, 1, limit=200, offset=0, since=None, wanted=False) == (main, 1, "not_requested")
    assert prop_wire.merge_into_closed_page(main, 1, limit=200, offset=50, since=None, wanted=True) == (main, 1, "first_page_only")
    rows, total, state = prop_wire.merge_into_closed_page(main, 1, limit=200, offset=0, since=None, wanted=True)
    assert state == "read" and total == 2 and [r["id"] for r in rows] == ["prop-11", "1"]     # newest first across both
    rows, total, state = prop_wire.merge_into_closed_page(main, 1, limit=1, offset=0, since=None, wanted=True)
    assert len(rows) == 1 and total == 2                                                         # the limit cap stays
    def boom():
        raise RuntimeError("locked")
    monkeypatch.setattr(prop_wire, "read_prop_fills", boom)
    assert prop_wire.merge_into_closed_page(main, 1, limit=200, offset=0, since=None, wanted=True) == (main, 1, "unreadable")


# ── the lean open-trades build (the first version reused build_overview: 15-30 s live, always over the route's 6 s budget) ──────
def _patch_journal(monkeypatch, fills, status=None):
    from src.prop import prop_journal, prop_overview

    monkeypatch.setattr(prop_wire, "_OPEN_CACHE", {"at": 0.0, "rows": None})
    monkeypatch.setattr("src.config.accounts_loader.load_accounts_dict", lambda *a, **k: {"velotrade_1": {"exchange": "prop"}})
    monkeypatch.setattr(prop_overview, "prop_account_ids", lambda accounts: ["velotrade_1"])
    monkeypatch.setattr(prop_journal, "latest_account_status", lambda aid: status)
    monkeypatch.setattr(prop_journal, "list_fills", lambda **k: [dict(f) for f in fills])
    monkeypatch.setattr(prop_journal, "get_opening_fill", lambda a, t, e: None)

    def boom(*a, **k):
        raise AssertionError("build_overview must not run on the positions path")

    monkeypatch.setattr(prop_overview, "build_overview", boom)


def test_open_rows_are_built_lean_with_the_journal_bracket_and_the_snapshot_upnl(monkeypatch):
    opener = {"id": 20, "account_id": "velotrade_1", "ticket_id": "T9", "symbol": "SOLUSDT", "direction": "short", "qty": 6.82,
              "entry_price": 87.64, "status": "open", "sl": 89.5, "tp": 80.0, "opened_at": "2026-12-04T03:00:00+00:00"}
    from src.prop import prop_overview

    monkeypatch.setattr(prop_overview, "_mark_estimate", lambda f: None)
    _patch_journal(monkeypatch, [opener], status={"unrealized": -4.2, "reported_at": "2026-12-04T05:00:00+00:00", "equity": 5000.0})
    monkeypatch.setattr("src.prop.prop_reconcile._status_freshness", lambda snap: (0.2, "ok"))
    (row,) = prop_wire.open_rows()
    assert row["id"] == "prop-20" and row["accountClass"] == "prop" and row["side"] == "sell" and row["direction"] == "short"
    assert row["stopLoss"] == 89.5 and row["takeProfit"] == 80.0 and row["bracketReadState"] == "measured"
    # the account's only open trade + a fresh snapshot: the venue's number, measured, source "broker"
    assert row["unrealizedPnl"] == -4.2 and row["unrealizedPnlSource"] == "broker" and row["unrealizedPnlProvenance"] == "measured"


def test_open_rows_with_no_open_trade_is_an_empty_read_and_a_closed_trade_is_not_listed(monkeypatch):
    closed = {"id": 31, "account_id": "velotrade_1", "ticket_id": "T1", "symbol": "ETHUSDT", "direction": "long", "status": "closed",
              "entry_price": 1.0, "exit_price": 2.0}
    opener = {"id": 30, "account_id": "velotrade_1", "ticket_id": "T1", "symbol": "ETHUSDT", "direction": "long", "status": "open"}
    _patch_journal(monkeypatch, [closed, opener])
    monkeypatch.setattr("src.prop.prop_reconcile._status_freshness", lambda snap: (None, "absent"))
    assert prop_wire.open_rows() == []


def test_open_rows_are_cached_briefly_and_a_read_fault_propagates(monkeypatch):
    calls = []
    monkeypatch.setattr(prop_wire, "_OPEN_CACHE", {"at": 0.0, "rows": None})
    monkeypatch.setattr(prop_wire, "_build_open_rows", lambda: calls.append(1) or [{"id": "prop-1"}])
    assert prop_wire.open_rows(now=100.0) == [{"id": "prop-1"}] and prop_wire.open_rows(now=110.0) == [{"id": "prop-1"}]
    assert len(calls) == 1                                                       # inside OPEN_CACHE_S
    prop_wire.open_rows(now=120.0)
    assert len(calls) == 2                                                       # expired
    monkeypatch.setattr(prop_wire, "_OPEN_CACHE", {"at": 0.0, "rows": None})
    def boom():
        raise RuntimeError("locked")
    monkeypatch.setattr(prop_wire, "_build_open_rows", boom)
    import pytest
    with pytest.raises(RuntimeError):
        prop_wire.open_rows(now=500.0)
