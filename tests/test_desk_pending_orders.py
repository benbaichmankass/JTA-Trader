"""UI backend item 3: approved desk / macro limits not yet filled (src/runtime/desk_pending_orders.py + the route)."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

from src.runtime import desk_pending_orders as dpo

NOW = datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc)


def _row(did, *, at=NOW - timedelta(hours=1), bars=4, tf="1h", book=None, side="long", level=100.0, stop=95.0, tp=110.0, **kw):
    r = {"at": at.isoformat(), "decision_id": did, "intent_id": f"MI-{did}", "source": "desk_macro",
         "proposal": {"symbol": "BTC/USDT", "side": side, "timeframe": tf,
                      "entry": {"type": "limit", "level": level, "good_till_bars": bars},
                      "stop": {"level": stop}, "tp": {"level": tp}}}
    if book:
        r["book"] = book
        r["approval"] = {"decided_at": (at + timedelta(minutes=1)).isoformat()}
    r.update(kw)
    return r


def _queue(tmp_path, rows):
    p = tmp_path / "accepted_proposals.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


ACCTS = lambda: {"claude_desk": ["bybit_1"], "claude_desk_macro": ["bybit_2", "alpaca_live"]}  # noqa: E731


def test_pending_filled_expired_and_unknown_are_told_apart(tmp_path):
    q = _queue(tmp_path, [
        _row("A/T1", book="real_money"),                                  # window open, no package -> pending
        _row("B/T1", at=NOW - timedelta(hours=9)),                        # window passed, no package -> expired
        _row("C/T1"),                                                      # a package carries it -> filled
        _row("D/T1", bars=0),                                              # window unreadable -> unknown
    ])
    pk = {"C/T1": [{"status": "open", "linked_trade_id": 77}]}
    out = dpo.read_pending(include_resolved=True, now=NOW, queue_path=q, packages_fn=lambda: pk, accounts_fn=ACCTS)
    by = {r["decision_id"]: r for r in out["rows"]}
    assert out["read_state"] == "read" and out["packages_read_state"] == "read"
    assert {k: v["state"] for k, v in by.items()} == {"A/T1": "accepted", "B/T1": "expired", "C/T1": "filled", "D/T1": "unknown"}
    a = by["A/T1"]
    assert (a["symbol"], a["side"], a["limit_price"], a["stop_loss"], a["take_profit"], a["order_type"]) == ("BTCUSDT", "long", 100.0, 95.0, 110.0, "limit")
    assert a["id"] == "A/T1" and a["source"] == "macro_desk" and a["qty"] is None and a["notional"] is None
    assert a["leg"] == "claude_desk_macro" and a["accounts"] == ["bybit_2", "alpaca_live"]
    assert a["good_till"] == (NOW - timedelta(hours=1) + timedelta(hours=4)).isoformat()
    assert a["approved_at"] == (NOW - timedelta(hours=1) + timedelta(minutes=1)).isoformat()
    assert by["C/T1"]["linked_trade_id"] == 77 and by["C/T1"]["package_status"] == "open"
    assert by["C/T1"]["leg"] == "claude_desk" and by["C/T1"]["accounts"] == ["bybit_1"]
    assert out["counts"] == {"accepted": 1, "expired": 1, "filled": 1, "unknown": 1}
    assert [r["decision_id"] for r in out["rows"]][0] == "A/T1"            # pending first


def test_default_response_is_pending_and_unknown_only(tmp_path):
    q = _queue(tmp_path, [_row("A/T1"), _row("B/T1", at=NOW - timedelta(hours=9)), _row("C/T1")])
    out = dpo.read_pending(now=NOW, queue_path=q, packages_fn=lambda: {"C/T1": [{"status": "open"}]}, accounts_fn=ACCTS)
    assert [r["decision_id"] for r in out["rows"]] == ["A/T1"]
    assert out["counts"]["filled"] == 1 and out["counts"]["expired"] == 1      # still counted


def test_an_unreadable_journal_never_makes_a_row_pending(tmp_path):
    q = _queue(tmp_path, [_row("A/T1")])
    out = dpo.read_pending(now=NOW, queue_path=q, packages_fn=lambda: None, accounts_fn=ACCTS)
    assert out["packages_read_state"] == "could_not_look"
    assert [r["state"] for r in out["rows"]] == ["unknown"] and out["rows"][0]["package_count"] is None


def test_missing_queue_is_an_empty_read_not_could_not_look_and_a_bad_one_is_could_not_look(tmp_path, monkeypatch):
    out = dpo.read_pending(now=NOW, queue_path=tmp_path / "nope.jsonl", packages_fn=lambda: {}, accounts_fn=ACCTS)
    assert out["read_state"] == "empty" and out["rows"] == [] and out["counts"] == {}
    monkeypatch.setattr(dpo, "_read_queue", lambda p: None)
    out = dpo.read_pending(now=NOW, packages_fn=lambda: {}, accounts_fn=ACCTS)
    assert out["read_state"] == "could_not_look" and out["rows"] is None and out["why"]


def test_unreadable_roster_gives_null_accounts_not_a_guess(tmp_path):
    q = _queue(tmp_path, [_row("A/T1")])
    out = dpo.read_pending(now=NOW, queue_path=q, packages_fn=lambda: {}, accounts_fn=lambda: {})
    assert out["rows"][0]["accounts"] is None


def test_route_serves_the_payload(monkeypatch):
    from src.web.api.routers import desk_pending_orders as route

    monkeypatch.setattr(route.dpo, "read_pending", lambda include_resolved=False: {"read_state": "read", "rows": [], "x": include_resolved})
    assert asyncio.run(route.desk_pending_orders(include_resolved=True))["x"] is True
