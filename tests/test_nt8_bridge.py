"""NT8-VM-BRIDGE-AND-GOLIVE-LIST: the VM side of the NinjaTrader laptop bridge.

Covers the queue (bracket hold/release, idempotency, at-least-once delivery, read-back, expiry, close sequencing,
needs-attention), the fail-closed token routes, the executor/integrator wiring and the contract-month resolver.
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.units.accounts.nt8.bridge_store import BridgeStore
from src.units.accounts.nt8.client import (
    NT8BridgeClient,
    nt8_client_for,
    nt8_contract_name,
)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return BridgeStore(str(tmp_path / "nt8.db"), clock=clock)


def _res(rid, event="STATE", state="", filled="0", avg="0"):
    return {"t": "2026-11-29T23:06:00Z", "id": rid, "event": event, "state": state, "filled": filled, "avg": avg,
            "oif": "x.txt"}


def _bracket(store, **kw):
    args = {"account": "Sim101", "instrument": "MES 12-26", "side": "BUY", "qty": 1, "sl": 5900.0, "tp": 6100.0,
            "base_id": "JT1"}
    args.update(kw)
    return store.enqueue_bracket(**args)


def test_bracket_entry_first_exits_held_until_fill(store):
    _bracket(store)
    first = store.pending_requests("Sim101", "LAPTOP")
    assert [r["id"] for r in first] == ["JT1-E"]
    e = first[0]
    assert e == {"id": "JT1-E", "action": "PLACE", "account": "Sim101", "instrument": "MES 12-26", "side": "BUY",
                 "qty": 1, "type": "MARKET", "limit": 0, "stop": 0, "tif": "DAY", "oco": "", "orderid": "JT1-E"}
    # at-least-once: re-delivered until the laptop reports anything for it
    assert [r["id"] for r in store.pending_requests("Sim101", "LAPTOP")] == ["JT1-E"]
    store.record_results([_res("JT1-E", "SENT"), _res("JT1-E", state="WORKING")])
    assert store.pending_requests("Sim101", "LAPTOP") == []
    store.record_results([_res("JT1-E", state="FILLED", filled="1", avg="6000.25")])
    legs = {r["id"]: r for r in store.pending_requests("Sim101", "LAPTOP")}
    assert set(legs) == {"JT1-SL", "JT1-TP"}
    assert legs["JT1-SL"]["type"] == "STOP" and legs["JT1-SL"]["stop"] == 5900.0 and legs["JT1-SL"]["side"] == "SELL"
    assert legs["JT1-TP"]["type"] == "LIMIT" and legs["JT1-TP"]["limit"] == 6100.0
    assert legs["JT1-SL"]["oco"] == legs["JT1-TP"]["oco"] == "JT1-OCO"
    assert legs["JT1-SL"]["tif"] == "GTC"
    st = store.read_back("JT1-E")
    assert st["read_state"] == "read" and st["state"] == "FILLED" and st["avg"] == 6000.25


def test_enqueue_and_results_are_idempotent(store):
    _bracket(store)
    _bracket(store)  # same base id: no duplicate rows
    assert len(store.pending_requests("Sim101")) == 1
    line = _res("JT1-E", state="WORKING")
    assert store.record_results([line]) == {"accepted": 1, "duplicate": 0, "invalid": 0}
    assert store.record_results([line]) == {"accepted": 0, "duplicate": 1, "invalid": 0}
    assert store.record_results([{"id": "JT1-E"}, "junk"])["invalid"] == 2


def test_tp_doctrine_and_shape_refusals_write_nothing(store):
    with pytest.raises(ValueError):
        _bracket(store, tp=0)
    with pytest.raises(ValueError):
        _bracket(store, sl=6100.0, tp=5900.0)  # inverted for a BUY
    with pytest.raises(ValueError):
        _bracket(store, qty=1.5)
    assert store.pending_requests("Sim101") == []


def test_entry_rejected_retires_held_exits_and_flags(store):
    _bracket(store)
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-E", state="REJECTED")])
    assert store.pending_requests("Sim101") == []
    store.record_results([_res("JT1-E", "REFUSED")])
    kinds = {a["kind"] for a in store.needs_attention()}
    assert "refused" in kinds


def test_unpicked_entry_expires_never_sent_late(store, clock):
    _bracket(store, entry_ttl_s=120)
    clock.t += 121
    assert store.pending_requests("Sim101") == []
    assert any(a["kind"] == "entry_expired" for a in store.needs_attention())


def test_exit_leg_rejected_is_a_red_flag(store):
    _bracket(store)
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-E", state="FILLED", filled="1", avg="6000")])
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-SL", state="REJECTED")])
    assert any(a["kind"] == "exit_leg_rejected" for a in store.needs_attention())


def test_close_cancels_legs_then_market(store):
    _bracket(store)
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-E", state="FILLED", filled="1", avg="6000")])
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-SL", state="WORKING"), _res("JT1-TP", state="WORKING")])
    store.enqueue_close(account="Sim101", base_id="JT1", instrument="MES 12-26", entry_side="BUY", qty=1)
    ids = [r["id"] for r in store.pending_requests("Sim101")]
    assert ids == ["JT1-SL-X", "JT1-TP-X"]  # market leg held until both cancels read back
    store.record_results([_res("JT1-SL-X", state="CANCELLED"), _res("JT1-TP-X", state="CANCELLED")])
    nxt = store.pending_requests("Sim101")
    assert [r["id"] for r in nxt] == ["JT1-MX"] and nxt[0]["side"] == "SELL" and nxt[0]["type"] == "MARKET"
    assert store.read_back("JT1-SL")["request_status"] == "terminal"


def test_close_after_exit_leg_filled_sends_no_market(store):
    _bracket(store)
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-E", state="FILLED", filled="1", avg="6000")])
    store.pending_requests("Sim101")
    store.record_results([_res("JT1-TP", state="FILLED", filled="1", avg="6100"),
                          _res("JT1-SL", state="CANCELLED")])
    store.enqueue_close(account="Sim101", base_id="JT1", instrument="MES 12-26", entry_side="BUY", qty=1)
    assert store.pending_requests("Sim101") == []
    assert store.read_back("JT1-MX")["request_status"] == "terminal"


def test_change_is_idempotent_and_closes_on_working(store):
    a = store.enqueue_change(account="Sim101", orderid="JT1-SL", instrument="MES 12-26", side="SELL", qty=1,
                             order_type="STOP", stop=5950.0)
    b = store.enqueue_change(account="Sim101", orderid="JT1-SL", instrument="MES 12-26", side="SELL", qty=1,
                             order_type="STOP", stop=5950.0)
    assert a == b
    reqs = store.pending_requests("Sim101")
    assert len(reqs) == 1 and reqs[0]["action"] == "CHANGE" and reqs[0]["orderid"] == "JT1-SL"
    store.record_results([_res(a, state="WORKING")])
    assert store.read_back(a)["request_status"] == "terminal"


def test_silent_laptop_and_no_result_are_computed_attention(store, clock):
    _bracket(store, entry_ttl_s=0)
    assert any(a["kind"] == "laptop_silent" for a in store.needs_attention())
    store.pending_requests("Sim101", "LAPTOP")
    clock.t += 200
    kinds = {a["kind"] for a in store.needs_attention()}
    assert {"delivered_no_result", "laptop_silent"} <= kinds


def test_unknown_result_id_is_kept_and_flagged(store):
    assert store.record_results([_res("HAND-1", state="WORKING")])["accepted"] == 1
    assert any(a["kind"] == "result_for_unknown_id" for a in store.needs_attention())


# ---------------------------------------------------------------- contract months
@pytest.mark.parametrize("sym,today,want", [
    ("MES", date(2026, 11, 29), "MES 12-26"),
    ("MES", date(2026, 12, 12), "MES 03-27"),
    ("MGC", date(2026, 11, 29), "MGC 02-27"),
    ("MHG", date(2026, 11, 29), "MHG 03-27"),
])
def test_contract_names(sym, today, want):
    assert nt8_contract_name(sym, today) == want


# ---------------------------------------------------------------- client + executor wiring
def test_client_requires_nt8_account(store):
    assert nt8_client_for({"account_id": "x"}, store=store) is None
    assert isinstance(nt8_client_for({"account_id": "x", "nt8_account": "Sim101"}, store=store), NT8BridgeClient)


def test_executor_branch_queues_bracket(store):
    from src.units.accounts.execute import _submit_order
    cli = NT8BridgeClient({"account_id": "nt8_sim", "nt8_account": "Sim101"}, store=store)
    base = _submit_order(cli, {"symbol": "MES", "side": "Buy", "qty": 1, "sl": 5900.0, "tp": 6100.0},
                         {"exchange": "ninjatrader", "account_id": "nt8_sim"})
    reqs = store.pending_requests("Sim101")
    assert [r["id"] for r in reqs] == [f"{base}-E"] and reqs[0]["side"] == "BUY"
    with pytest.raises(RuntimeError):
        _submit_order(cli, {"symbol": "MES", "side": "Buy", "qty": 1, "sl": 0, "tp": 6100.0},
                      {"exchange": "ninjatrader", "account_id": "nt8_sim"})


def test_modify_and_close_branches(store):
    from src.units.accounts.execute import close_open_position, modify_open_order
    cli = NT8BridgeClient({"account_id": "nt8_sim", "nt8_account": "Sim101"}, store=store)
    cfg = {"exchange": "ninjatrader", "account_id": "nt8_sim"}
    r = modify_open_order(cli, cfg, symbol="MES", sl=5950.0, side="long", qty=1, entry_order_id="JT9")
    assert r["ok"] is True
    assert store.pending_requests("Sim101")[0]["orderid"] == "JT9-SL"
    c = close_open_position(cli, cfg, symbol="MES", side="long", qty=1, sl_order_id="JT9-SL")
    assert c["ok"] is True and c["exchange_order_id"] == "JT9-MX"


def test_registry_and_caps():
    from src.units.accounts.clients import exchange_management_caps
    from src.units.accounts.integrator import EXCHANGE_MAP
    assert "ninjatrader" in EXCHANGE_MAP
    assert {"modify", "close"} <= exchange_management_caps("ninjatrader")


# ---------------------------------------------------------------- routes
@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    monkeypatch.setenv("NT8_BRIDGE_TOKEN", "t0k")
    from src.web.api import main
    return TestClient(main.app, raise_server_exceptions=False)


H = {"X-NT8-Bridge-Token": "t0k"}


def test_routes_fail_closed(api, monkeypatch):
    assert api.get("/api/bot/nt8/requests?account=Sim101").status_code == 401
    assert api.get("/api/bot/nt8/requests?account=Sim101", headers={"X-NT8-Bridge-Token": "no"}).status_code == 401
    assert api.post("/api/bot/nt8/results", json={"results": []}).status_code == 401
    monkeypatch.delenv("NT8_BRIDGE_TOKEN")
    assert api.get("/api/bot/nt8/requests?account=Sim101", headers=H).status_code == 503
    assert api.get("/api/bot/nt8/status", headers=H).status_code == 503


def test_round_trip_over_http(api, tmp_path):
    BridgeStore(str(tmp_path / "nt8.db")).enqueue_bracket(
        account="Sim101", instrument="MES 12-26", side="BUY", qty=1, sl=5900.0, tp=6100.0, base_id="NTBRT1",
        entry_type="LIMIT", limit=6000.0)
    r = api.get("/api/bot/nt8/requests?account=Sim101&host=LAPTOP", headers=H)
    assert r.status_code == 200 and [q["id"] for q in r.json()["requests"]] == ["NTBRT1-E"]
    p = api.post("/api/bot/nt8/results", headers=H,
                 json={"host": "LAPTOP", "results": [_res("NTBRT1-E", "SENT"), _res("NTBRT1-E", state="WORKING")]})
    assert p.status_code == 200 and p.json()["accepted"] == 2
    assert api.post("/api/bot/nt8/results", headers=H, json={"oops": 1}).status_code == 400
    s = api.get("/api/bot/nt8/status", headers=H).json()
    assert s["heartbeats"][0]["host"] == "LAPTOP" and s["results_stored"] == 2


def test_site_gate_lets_the_laptop_reach_the_router(api, monkeypatch):
    monkeypatch.setenv("SITE_AUTH_ENFORCE", "1")
    assert api.get("/api/bot/nt8/requests?account=Sim101", headers=H).status_code == 200
    assert api.post("/api/bot/nt8/results", headers=H, json={"results": []}).status_code == 200
    assert api.get("/api/bot/nt8/requests?account=Sim101").status_code == 401
