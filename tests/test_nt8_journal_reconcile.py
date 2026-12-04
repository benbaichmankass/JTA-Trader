"""NT8-JOURNAL-RECONCILE: entry_rejected attention, laptop read-backs -> trade journal, first-fill ping, alert poster."""
from __future__ import annotations

import json

import pytest

from src.units.accounts.nt8.bridge_store import BridgeStore
from src.units.accounts.nt8.journal_reconcile import (
    ALERT_KINDS,
    ENTRY_UNFILLED,
    FLAT_UNATTRIBUTED,
    decide,
    post_attention_alerts,
    reconcile_nt8_journal,
)
from src.units.db.database import Database

CFGS = {"nt8_live": {"exchange": "ninjatrader"}, "bybit_1": {"exchange": "bybit"}}


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return BridgeStore(str(tmp_path / "nt8.db"), clock=clock)


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "journal.db"))


class Pings:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def __call__(self, text, *, kind, channel, dedup_key):
        self.sent.append({"text": text, "kind": kind, "channel": channel, "key": dedup_key})
        return self.ok


def _res(rid, state="", event="STATE", filled="0", avg="0", t="2026-12-04T10:00:00Z"):
    return {"t": t, "id": rid, "event": event, "state": state, "filled": filled, "avg": avg, "oif": "x.txt"}


def _bracket(store, base="JT1", account="1753042", side="BUY"):
    store.enqueue_bracket(account=account, instrument="MES 12-26", side=side, qty=2, sl=5900.0, tp=6100.0,
                          base_id=base)


def _trade(db, base="JT1", account="nt8_live", klass="real_money", direction="long"):
    return db.insert_trade({
        "timestamp": "2026-12-04T09:59:00+00:00", "symbol": "MES", "direction": direction, "entry_price": 6000.0,
        "stop_loss": 5900.0, "take_profit_1": 6100.0, "position_size": 2, "setup_type": "t", "status": "open",
        "is_backtest": 0, "account_class": klass, "is_demo": 0, "strategy_name": "s", "account_id": account,
        "notes": json.dumps({"trade_id": base, "entry_price_source": "plan"}), "broker_order_id": base,
        "sl_order_id": f"{base}-SL", "tp_order_id": f"{base}-TP"})


def _row(db, tid):
    return db.get_trades(filters={"id": tid})[0]


def _fill_entry(store, base="JT1", avg="6001.25"):
    store.record_results([_res(f"{base}-E", "WORKING"), _res(f"{base}-E", "FILLED", filled="2", avg=avg)])


def _legs_working(store, base="JT1"):
    store.record_results([_res(f"{base}-SL", "WORKING"), _res(f"{base}-TP", "WORKING")])


def _run(db, store, pings, cascade=None, tg=None):
    return reconcile_nt8_journal(db, cfgs=CFGS, store=store, cascade=cascade, notify=pings,
                                 telegram=tg if tg is not None else Pings())


# ------------------------------------------------------------------ (1) entry_rejected attention
def test_entry_rejected_raises_attention_with_the_result_line(store):
    _bracket(store)
    store.record_results([_res("JT1-E", "REJECTED", filled="0")])
    rows = [a for a in store.needs_attention() if a["kind"] == "entry_rejected"]
    assert len(rows) == 1 and rows[0]["request_id"] == "JT1-E" and rows[0]["account"] == "1753042"
    assert "REJECTED" in rows[0]["detail"] and rows[0]["seq"]
    # the held exits were retired, nothing partial
    assert store.read_back("JT1-SL")["request_status"] == "terminal"
    # a re-post of the same line adds no second row
    store.record_results([_res("JT1-E", "REJECTED", filled="0")])
    assert len([a for a in store.needs_attention() if a["kind"] == "entry_rejected"]) == 1


def test_entry_filled_or_cancelled_raises_no_entry_rejected(store):
    _bracket(store, "A1")
    _bracket(store, "A2")
    store.record_results([_res("A1-E", "FILLED", filled="2", avg="6000"), _res("A2-E", "CANCELLED")])
    assert not [a for a in store.needs_attention() if a["kind"] == "entry_rejected"]


def test_status_route_payload_carries_the_entry_rejected_row(store):
    _bracket(store)
    store.record_results([_res("JT1-E", "REJECTED")])
    assert any(a["kind"] == "entry_rejected" for a in store.status()["needs_attention"])


# ------------------------------------------------------------------ alert poster
def test_poster_sends_one_alert_per_entry_rejected_row_and_is_idempotent(store):
    _bracket(store)
    store.record_results([_res("JT1-E", "REJECTED")])
    p = Pings()
    assert post_attention_alerts(store, notify=p) == 1
    assert post_attention_alerts(store, notify=p) == 0
    assert len(p.sent) == 1 and p.sent[0]["kind"] == "alert" and p.sent[0]["channel"] == "system"
    assert "entry_rejected" in p.sent[0]["text"] and "1753042" in p.sent[0]["text"]
    assert "entry_rejected" in ALERT_KINDS


def test_poster_retries_when_the_send_fails_and_skips_non_money_kinds(store):
    _bracket(store)
    store.record_results([_res("JT1-E", "REJECTED")])
    store.raise_attention("X", "entry_expired", "ttl")          # not a money-risk kind: never alerted
    bad = Pings(ok=False)
    assert post_attention_alerts(store, notify=bad) == 0
    good = Pings()
    assert post_attention_alerts(store, notify=good) == 1
    assert all("entry_expired" not in s["text"] for s in good.sent)


# ------------------------------------------------------------------ (1) journal reconcile
def test_entry_fill_writes_the_venue_avg_and_keeps_the_plan(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    _legs_working(store)
    r = _run(db, store, Pings())
    assert r["entry_filled"] == 1 and r["errors"] == 0
    row = _row(db, tid)
    n = json.loads(row["notes"])
    assert row["status"] == "open" and row["entry_price"] == 6001.25
    assert n["entry_price_source"] == "nt8_fill" and n["package_entry"] == 6000.0
    assert row["sl_order_id"] == "JT1-SL" and row["tp_order_id"] == "JT1-TP"      # the legs stay on the row
    assert _run(db, store, Pings())["entry_filled"] == 0                            # idempotent


def test_entry_rejected_closes_the_row_entry_unfilled_and_cascades(db, store):
    _bracket(store)
    tid = _trade(db)
    store.record_results([_res("JT1-E", "REJECTED")])
    called = []
    r = _run(db, store, Pings(), cascade=lambda d, t, **kw: called.append((t, kw["close_reason"])))
    assert r["unfilled"] == 1
    row = _row(db, tid)
    assert row["status"] == "closed" and row["exit_reason"] == ENTRY_UNFILLED and row["exit_price"] is None
    assert called == [(tid, ENTRY_UNFILLED)]


def test_stop_fill_closes_the_row_at_the_leg_fill_with_its_reason(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    _legs_working(store)
    store.record_results([_res("JT1-SL", "FILLED", filled="2", avg="5900.0", t="2026-12-04T11:30:00Z"),
                          _res("JT1-TP", "CANCELLED")])
    called = []
    r = _run(db, store, Pings(), cascade=lambda d, t, **kw: called.append(kw["close_reason"]))
    assert r["closed"] == 1
    row = _row(db, tid)
    assert (row["status"], row["exit_reason"], row["exit_price"]) == ("closed", "sl", 5900.0)
    assert row["closed_at"].startswith("2026-12-04T11:30:00")
    assert json.loads(row["notes"])["exit_price_source"] == "nt8_fill" and called == ["sl"]


def test_target_fill_closes_as_tp(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    store.record_results([_res("JT1-TP", "FILLED", filled="2", avg="6100.0"), _res("JT1-SL", "CANCELLED")])
    _run(db, store, Pings())
    row = _row(db, tid)
    assert (row["exit_reason"], row["exit_price"]) == ("tp", 6100.0)


def test_laptop_side_close_the_vm_never_requested_closes_unattributed_and_flags_it(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    _legs_working(store)
    store.record_results([_res("JT1-SL", "CANCELLED"), _res("JT1-TP", "CANCELLED")])    # hand flatten + cancels
    r = _run(db, store, Pings())
    assert r["closed"] == 1
    row = _row(db, tid)
    assert row["status"] == "closed" and row["exit_reason"] == FLAT_UNATTRIBUTED and row["exit_price"] is None
    assert json.loads(row["notes"])["exit_price_source"] == "unmeasured"
    assert any(a["kind"] == "closed_unattributed" for a in store.needs_attention())


def test_vm_requested_flatten_in_flight_is_not_called_unattributed(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    _legs_working(store)
    store.enqueue_close(account="1753042", base_id="JT1", instrument="MES 12-26", entry_side="BUY", qty=2)
    store.record_results([_res("JT1-SL", "CANCELLED"), _res("JT1-TP", "CANCELLED")])
    _run(db, store, Pings())
    assert _row(db, tid)["status"] == "open"
    assert not any(a["kind"] == "closed_unattributed" for a in store.needs_attention())


def test_flatten_fill_prices_a_row_the_monitor_already_closed(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    _legs_working(store)
    store.enqueue_close(account="1753042", base_id="JT1", instrument="MES 12-26", entry_side="BUY", qty=2)
    # the monitor journals the close when the flatten is QUEUED (exit price = its own mark)
    db.update_trade(tid, {"status": "closed", "exit_reason": "time_stop", "exit_price": 6010.0,
                          "closed_at": "2026-12-04T12:00:00+00:00"})
    store.record_results([_res("JT1-SL", "CANCELLED"), _res("JT1-TP", "CANCELLED"),
                          _res("JT1-MX", "FILLED", filled="2", avg="6012.5")])
    _run(db, store, Pings())
    row = _row(db, tid)
    assert row["status"] == "closed" and row["exit_reason"] == "time_stop" and row["exit_price"] == 6012.5
    assert "nt8_exit_fill" in row["notes"]


def test_a_priced_closed_row_is_never_rewritten(db, store):
    _bracket(store)
    tid = _trade(db)
    _fill_entry(store)
    store.enqueue_close(account="1753042", base_id="JT1", instrument="MES 12-26", entry_side="BUY", qty=2)
    db.update_trade(tid, {"status": "closed", "exit_reason": "x", "exit_price": 6010.0, "pnl": 40.0,
                          "closed_at": "2026-12-04T12:00:00+00:00"})
    store.record_results([_res("JT1-SL", "CANCELLED"), _res("JT1-TP", "CANCELLED"),
                          _res("JT1-MX", "FILLED", filled="2", avg="6012.5")])
    _run(db, store, Pings())
    assert _row(db, tid)["exit_price"] == 6010.0


def test_rows_not_in_the_bridge_and_other_exchanges_are_untouched(db, store):
    tid = _trade(db, base="DRY-1")                       # dry / foreign id: never queued
    other = _trade(db, base="JT9", account="bybit_1")
    r = _run(db, store, Pings())
    assert r["entry_filled"] == r["closed"] == r["unfilled"] == 0
    assert _row(db, tid)["status"] == "open" and _row(db, other)["status"] == "open"


def test_no_ninjatrader_account_means_no_store_is_opened(db):
    assert reconcile_nt8_journal(db, cfgs={"bybit_1": {"exchange": "bybit"}}, store=None)["scanned"] == 0


# ------------------------------------------------------------------ (2) first-fill ping
def test_first_fill_pings_once_with_symbol_side_qty_avg_and_venue_protection(db, store):
    _bracket(store)
    _trade(db)
    _fill_entry(store)
    _legs_working(store)
    p = Pings()
    r = _run(db, store, p)
    assert r["pinged"] == 1 and len(p.sent) == 1
    s = p.sent[0]
    assert s["kind"] == "nt8_fill" and s["channel"] == "trades" and s["key"] == "first_fill:JT1"
    for frag in ("MES", "LONG", "2", "6001.25", "SL at venue: YES", "TP at venue: YES"):
        assert frag in s["text"]
    _run(db, store, p)
    _run(db, store, p)
    assert len(p.sent) == 1                                   # idempotent per entry id


def test_first_fill_waits_for_leg_read_backs_then_says_not_confirmed(db, store, clock):
    import time as _t
    _bracket(store)
    _trade(db)
    store.record_results([_res("JT1-E", "FILLED", filled="2", avg="6001.25")])
    p = Pings()
    _run(db, store, p)
    assert p.sent == []                                       # legs not read back yet, entry fill is fresh
    # age the fill past the confirm wait
    with store._conn() as c:
        c.execute("UPDATE nt8_results SET received_at=? WHERE id='JT1-E'", (_t.time() - 200,))
    _run(db, store, p)
    assert len(p.sent) == 1 and "SL at venue: NOT CONFIRMED" in p.sent[0]["text"]


def test_first_fill_is_retried_after_a_failed_send(db, store):
    _bracket(store)
    _trade(db)
    _fill_entry(store)
    _legs_working(store)
    assert _run(db, store, Pings(ok=False))["pinged"] == 0
    good = Pings()
    assert _run(db, store, good)["pinged"] == 1 and len(good.sent) == 1


def test_paper_account_fill_is_not_pinged(db, store):
    _bracket(store, account="Sim101")
    _trade(db, account="nt8_live", klass="paper")
    _fill_entry(store)
    _legs_working(store)
    p = Pings()
    _run(db, store, p)
    assert p.sent == []


def test_default_path_is_a_ledger_row_plus_one_first_ever_telegram(db, store, tmp_path, monkeypatch):
    """Default notify: alert-ledger row (suppressed_by_policy, high, wakes the manager); send_telegram_direct untouched."""
    from src.runtime import alerts_ledger, notify
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(alerts_ledger, "ledger_path", lambda: path)
    tg = []
    from src.runtime import ping_inbox
    inbox = tmp_path / "pings"
    monkeypatch.setattr(ping_inbox, "PENDING_PINGS_DIR", inbox)
    monkeypatch.setattr(notify, "send_telegram_direct", lambda text, **k: tg.append((text, k)) or True)
    _bracket(store)
    _trade(db)
    _fill_entry(store)
    _legs_working(store)
    store.record_results([_res("JT2-E", "REJECTED")])           # unknown id: only the fill row is expected
    r = reconcile_nt8_journal(db, cfgs=CFGS, store=store)
    assert r["pinged"] == 1
    reconcile_nt8_journal(db, cfgs=CFGS, store=store)            # idempotent
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    fills = [x for x in rows if x["kind"] == "nt8_fill"]
    assert len(fills) == 1 and fills[0]["priority"] == "high" and fills[0]["delivered"] == "suppressed_by_policy"
    assert fills[0]["reason"] == "first_fill_manager_path" and "6001.25" in fills[0]["body"]
    assert alerts_ledger.wakes_manager(fills[0])
    # and exactly ONE real Telegram message (first-ever fill), labelled so ledger_only rules cannot swallow it
    # (insert_trade's own OPEN ping from the trades bot also lands in `tg`: that is case B, observed here)
    fill_msgs = [m for m in tg if m[1].get("kind") == "nt8_fill"]
    # TELEGRAM-OPERATOR-PINGS-FIX: insert_trade's OPEN line is no longer sent directly; it is written to the ping inbox for the
    # drainer's batcher (several opens in two minutes arrive as ONE digest), so it is asserted there, not in `tg`.
    opened = [json.loads(f.read_text()) for f in sorted(inbox.glob("*trade_opened.json"))]
    assert len(opened) == 1 and opened[0]["digest"].startswith("MES") and opened[0]["channel"] == "trades"
    assert not any(m[0].startswith("\U0001f7e9 OPEN") for m in tg)
    assert len(fill_msgs) == 1 and "6001.25" in fill_msgs[0][0] and "SL at venue: YES" in fill_msgs[0][0]


def test_entry_rejected_alert_is_a_manager_ledger_row_too(store, tmp_path, monkeypatch):
    from src.runtime import alerts_ledger, notify
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(alerts_ledger, "ledger_path", lambda: path)
    monkeypatch.setattr(notify, "send_telegram_direct", lambda *a, **k: pytest.fail("telegram"))   # ledger-only
    _bracket(store)
    store.record_results([_res("JT1-E", "REJECTED")])
    assert post_attention_alerts(store) == 1 and post_attention_alerts(store) == 0
    row = json.loads(path.read_text().splitlines()[0])
    assert row["kind"] == "alert" and row["channel"] == "system" and alerts_ledger.wakes_manager(row)
    assert row["reason"] == "attention_manager_path"


def test_decide_is_pure_and_reads_states():
    assert decide({"known": False})["action"] == "skip"
    base = {"known": True, "legs": {"entry": {"state": "WORKING", "filled": 0, "request_status": "acked"},
                                    "sl": None, "tp": None, "close": None}}
    assert decide(base)["action"] == "wait"
    base["legs"]["entry"] = {"state": None, "filled": None, "request_status": "expired"}
    assert decide(base)["action"] == "unfilled"


# ------------------------------------------------------------------ first-ever Telegram ping
def test_telegram_pings_only_for_the_first_ever_fill_ledger_row_for_both(db, store):
    _bracket(store, "JT1")
    _bracket(store, "JT2")
    _trade(db, "JT1")
    _trade(db, "JT2")
    _fill_entry(store, "JT1")
    _legs_working(store, "JT1")
    led, tg = Pings(), Pings()
    _run(db, store, led, tg=tg)
    _run(db, store, led, tg=tg)
    assert len(tg.sent) == 1 and tg.sent[0]["key"] == "first_ever_fill:nt8_live" and "MES" in tg.sent[0]["text"]
    # a second fill later: ledger row yes, Telegram no
    _fill_entry(store, "JT2", avg="6010.0")
    _legs_working(store, "JT2")
    _run(db, store, led, tg=tg)
    _run(db, store, led, tg=tg)
    assert len(tg.sent) == 1
    assert [x["key"] for x in led.sent] == ["first_fill:JT1", "first_fill:JT2"]


def test_first_ever_survives_a_restart_a_new_store_object_on_the_same_db(db, store, tmp_path, clock):
    _bracket(store)
    _trade(db)
    _fill_entry(store)
    _legs_working(store)
    tg = Pings()
    _run(db, store, Pings(), tg=tg)
    again = BridgeStore(str(tmp_path / "nt8.db"), clock=clock)
    _run(db, again, Pings(), tg=tg)
    assert len(tg.sent) == 1


def test_first_ever_telegram_failure_retries_and_ledger_row_is_still_written(db, store):
    _bracket(store)
    _trade(db)
    _fill_entry(store)
    _legs_working(store)
    led, bad = Pings(), Pings(ok=False)
    _run(db, store, led, tg=bad)
    assert len(led.sent) == 1 and len(bad.sent) == 1          # ledger written despite the Telegram failure
    good = Pings()
    _run(db, store, led, tg=good)
    _run(db, store, led, tg=good)
    assert len(good.sent) == 1 and len(led.sent) == 1


def test_paper_account_never_pings_telegram(db, store):
    _bracket(store, account="Sim101")
    _trade(db, klass="paper")
    _fill_entry(store)
    _legs_working(store)
    tg = Pings()
    _run(db, store, Pings(), tg=tg)
    assert tg.sent == []
