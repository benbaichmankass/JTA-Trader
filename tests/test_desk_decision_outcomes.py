"""UI backend item 4: what became of each desk decision (src/runtime/desk_decision_outcomes.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.runtime import desk_decision_outcomes as dko

NOW = datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc)
ACCTS = {"claude_desk": ["bybit_1"], "claude_desk_macro": ["bybit_2"]}


def _q(did, at=NOW - timedelta(hours=1), book=None, bars=4):
    r = {"at": at.isoformat(), "decision_id": did, "proposal": {"symbol": "BTCUSDT", "side": "long", "timeframe": "1h",
         "entry": {"type": "limit", "level": 100.0, "good_till_bars": bars}, "stop": {"level": 95.0}, "tp": {"level": 110.0}}}
    if book:
        r["book"] = book
    return r


def _run(rows, queue=(), packages=None, trades=None):
    state = dko.enrich(rows, now=NOW, queue_fn=lambda: list(queue), packages_fn=lambda: packages, trades_fn=lambda ids: trades,
                       accounts_fn=lambda: ACCTS)
    return state, {r["decision_id"]: r for r in rows}


def test_each_verdict_maps_to_an_outcome_and_unknown_is_null_never_false():
    rows = [{"decision_id": "hold1", "action": "hold", "verdict": "not_dispatchable"},
            {"decision_id": "ref1", "action": "propose_entry", "verdict": "refused", "verdict_detail": "both_brackets_required"},
            {"decision_id": "dis1", "action": "tighten_stop", "verdict": "dispatched"},
            {"decision_id": "unk1", "action": "propose_entry", "verdict": None},
            {"decision_id": "nt1", "action": "no_trade", "verdict": None}]
    state, by = _run(rows, packages={})
    assert state == "read"
    assert (by["hold1"]["implemented"], by["hold1"]["order_status"]) == (False, "none")
    assert (by["ref1"]["implemented"], by["ref1"]["order_status"], by["ref1"]["refusal_reason"]) == (False, "refused", "both_brackets_required")
    assert (by["dis1"]["implemented"], by["dis1"]["order_status"]) == (True, "placed")
    assert by["unk1"]["implemented"] is None and by["unk1"]["order_status"] is None and by["unk1"]["fill"] is None
    assert (by["nt1"]["implemented"], by["nt1"]["order_status"]) == (False, "none")


def test_an_accepted_queue_row_is_working_then_filled_with_the_trades_fill_then_cancelled_when_the_window_passed():
    rows = [{"decision_id": "w/T1", "action": "propose_entry", "verdict": "accepted"},
            {"decision_id": "f/T1", "action": "propose_entry", "verdict": "accepted_real_money"},
            {"decision_id": "c/T1", "action": "propose_entry", "verdict": "accepted"}]
    queue = [_q("w/T1"), _q("f/T1", book="real_money"), _q("c/T1", at=NOW - timedelta(hours=9))]
    packages = {"f/T1": [{"order_package_id": "pkg-1", "status": "open", "linked_trade_id": 77}]}
    trades = {"77": {"account_id": "bybit_2", "entry_price": 100.5, "position_size": 0.01, "timestamp": "2026-12-04T04:30:00Z"}}
    state, by = _run(rows, queue=queue, packages=packages, trades=trades)
    assert (by["w/T1"]["implemented"], by["w/T1"]["order_status"], by["w/T1"]["accounts"]) == (True, "working", ["bybit_1"])
    f = by["f/T1"]
    assert (f["order_status"], f["order_package_id"], f["accounts"]) == ("filled", "pkg-1", ["bybit_2"])
    assert f["fill"] == {"price": 100.5, "qty": 0.01, "filled_at": "2026-12-04T04:30:00Z"}
    assert (by["c/T1"]["order_status"], by["c/T1"]["refusal_reason"]) == ("cancelled", "entry_window_expired")


def test_an_unreadable_journal_never_turns_an_accepted_row_into_working_or_no_fill():
    rows = [{"decision_id": "a/T1", "action": "propose_entry", "verdict": "accepted"}]
    state, by = _run(rows, queue=[_q("a/T1")], packages=None)
    assert state == "could_not_look" and by["a/T1"]["order_status"] is None and by["a/T1"]["fill"] is None


def test_a_package_not_yet_linked_to_a_trade_is_working_and_an_unreadable_trade_leaves_the_fill_null():
    rows = [{"decision_id": "p/T1", "action": "propose_entry", "verdict": "accepted"},
            {"decision_id": "t/T1", "action": "propose_entry", "verdict": "accepted"}]
    packages = {"p/T1": [{"order_package_id": "pkg-p", "status": "open", "linked_trade_id": None}],
                "t/T1": [{"order_package_id": "pkg-t", "status": "open", "linked_trade_id": 5}]}
    state, by = _run(rows, queue=[_q("p/T1"), _q("t/T1")], packages=packages, trades=None)
    assert by["p/T1"]["order_status"] == "working" and by["p/T1"]["fill"] is None
    assert by["t/T1"]["order_status"] == "filled" and by["t/T1"]["fill"] is None     # filled, fill details unknown (trades unreadable)


def test_one_bad_row_never_breaks_the_page(monkeypatch):
    monkeypatch.setattr(dko, "outcome_for", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    rows = [{"decision_id": "x", "action": "hold"}]
    dko.enrich(rows, now=NOW, queue_fn=lambda: [], packages_fn=lambda: {}, trades_fn=lambda ids: {}, accounts_fn=lambda: {})
    assert rows[0]["implemented"] is None and rows[0]["order_status"] is None
