"""Tests for nt8_e2e_roundtrip.run against the REAL BridgeStore (temp DB) and a simulated laptop.

The laptop sim pulls pending_requests and posts RESULT lines through record_results on every sleep tick, exactly as
nt8-bridge.ps1 / nt8-exec.ps1 do, so the held-exit release, the cancel path and the held-flatten release are the
store's own code, not a hand fake.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import nt8_e2e_roundtrip as rt  # noqa: E402
from src.units.accounts.nt8.bridge_store import BridgeStore  # noqa: E402

T0 = datetime(2026, 12, 3, 7, 0, tzinfo=timezone.utc)   # Thu 07:00Z: inside the allowed window
FILL = 7411.25


class World:
    def __init__(self, tmp_path, *, fill=True, legs=True, change=True, tp_hit_after=None, connected=True,
                 now=T0, break_change=False, change_latency=0.0):
        self.t = now.timestamp()
        self.store = BridgeStore(str(tmp_path / "nt8.db"), clock=self.clock)
        self.fill, self.legs, self.change, self.tp_hit_after = fill, legs, change, tp_hit_after
        self.break_change = break_change
        self.change_latency = change_latency
        self.delayed: list[tuple[float, dict]] = []      # (post_at, result) -- a slow laptop round trip
        self.sent: list[dict] = []
        self.fill_t = None
        self.store.record_host_state("SHAY", "connected" if connected else "needs_code")
        self.store.record_equity("SHAY", rt.ACCOUNT, cash="200", net_liq="200", buying_power="0", source="addon")
        self.store.pending_requests(rt.ACCOUNT, "SHAY")      # heartbeat
        if break_change:
            def boom(**kw):
                raise RuntimeError("simulated failure inside enqueue_change")
            self.store.enqueue_change = boom

    def clock(self):
        return self.t

    def now_dt(self):
        return datetime.fromtimestamp(self.t, timezone.utc)

    def price(self, now_ts):
        return FILL - 1.0, now_ts - 15 * 60          # a 15-min delayed 5m bar

    def res(self, rid, state, avg=""):
        return {"t": self.now_dt().isoformat(), "id": rid, "event": "STATE", "state": state,
                "filled": "1" if state == "FILLED" else "0", "avg": str(avg)}

    def sleep(self, s):
        self.t += s
        self.store.record_host_state("SHAY", "connected")
        self.store.record_equity("SHAY", rt.ACCOUNT, net_liq="200", source="addon")
        out = []
        for rq in self.store.pending_requests(rt.ACCOUNT, "SHAY"):
            rid, act = rq["id"], rq["action"]
            if rid in {x["id"] for x in self.sent}:
                continue
            self.sent.append(rq)
            if act == "PLACE" and rid.endswith("-E"):
                if self.fill:
                    out.append(self.res(rid, "FILLED", FILL))
                    self.fill_t = self.t
                else:
                    out.append(self.res(rid, "WORKING"))
            elif act == "PLACE" and (rid.endswith("-SL") or rid.endswith("-TP")):
                if self.legs:
                    out.append(self.res(rid, "WORKING"))
            elif act == "CHANGE":
                if self.change:
                    if self.change_latency:
                        self.delayed.append((self.t + self.change_latency, self.res(rid, "WORKING")))
                    else:
                        out.append(self.res(rid, "WORKING"))
            elif act == "CANCEL":
                out.append(self.res(rid, "CANCELLED"))
                out.append(self.res(rq["orderid"], "CANCELLED"))
            elif act == "PLACE" and rid.endswith("-MX"):
                out.append(self.res(rid, "FILLED", FILL + 0.5))
        due = [r for (at, r) in self.delayed if at <= self.t]
        self.delayed = [(at, r) for (at, r) in self.delayed if at > self.t]
        out.extend(due)
        if self.tp_hit_after and self.fill_t and self.t - self.fill_t >= self.tp_hit_after:
            base = next(x["id"][:-2] for x in self.sent if x["id"].endswith("-E"))
            if not any(x.get("_tp_done") for x in self.sent):
                out.append(self.res(f"{base}-TP", "FILLED", FILL + 4))
                out.append(self.res(f"{base}-SL", "CANCELLED"))
                self.sent.append({"id": "_", "_tp_done": True})
        if out:
            self.store.record_results(out, host="SHAY")

    def run(self):
        return rt.run(self.store, "MES 12-26", price_fn=self.price, clock=self.clock, sleep=self.sleep,
                      now_dt=self.now_dt)


def kinds(out):
    return [e["event"] for e in out["events"]]


def test_happy_path_time_exit_flattens(tmp_path):
    w = World(tmp_path)
    code, out = w.run()
    assert code == 0, out
    assert out["result"] == "flattened_time"
    assert out["fill"]["price"] == FILL
    assert out["bracket"] == {"sl": FILL - 4, "tp": FILL + 4}
    assert out["exit"]["reason"] == "time" and out["exit"]["price"] == FILL + 0.5
    assert out["ids"]["entry"].startswith("NTLIVE1-0700")
    assert {"enqueued", "entry_filled", "exit_legs_working", "bracket_confirmed", "close_enqueued", "flat"} <= set(kinds(out))
    # the laptop saw the two leg cancels BEFORE the flatten market order (held until cancels read back)
    order = [x["id"] for x in w.sent if x.get("id") != "_"]
    assert order.index(f"{out['base_id']}-MX") > max(order.index(f"{out['base_id']}-SL-X"), order.index(f"{out['base_id']}-TP-X"))
    held = next(x for x in w.sent if x["id"].endswith("-SL"))
    assert held["stop"] == pytest.approx(FILL - 1 - 10)      # enqueued wide around the delayed price


def test_tp_hit_completes_without_close_order(tmp_path):
    w = World(tmp_path, tp_hit_after=30)
    code, out = w.run()
    assert code == 0, out
    assert out["result"] == "completed_tp" and out["exit"]["reason"] == "tp"
    assert not any(x["id"].endswith("-MX") for x in w.sent)


def test_no_fill_cancels_entry_and_places_nothing_else(tmp_path):
    w = World(tmp_path, fill=False)
    code, out = w.run()
    assert code == 3 and out["result"] == "aborted_no_fill", out
    assert any(x["id"].endswith("-E-X") for x in w.sent)          # entry cancel sent
    assert not any(x["id"].endswith(("-SL", "-TP", "-MX")) for x in w.sent)   # legs never released, no flatten


def test_exit_legs_missing_flattens_at_once(tmp_path):
    w = World(tmp_path, legs=False)
    code, out = w.run()
    assert "exit_legs_not_working" in kinds(out)
    assert any(x["id"].endswith("-MX") for x in w.sent), out
    assert out["result"] == "flattened_deviation" and code == 3


def test_bracket_change_unconfirmed_flattens(tmp_path):
    w = World(tmp_path, change=False)
    code, out = w.run()
    assert "bracket_change_unconfirmed" in kinds(out)
    assert out["result"] == "flattened_deviation" and code == 3


def test_exception_after_entry_flattens(tmp_path):
    w = World(tmp_path, break_change=True)
    code, out = w.run()
    assert "exception" in kinds(out) and "simulated failure" in out["exception"]
    assert any(x["id"].endswith("-MX") for x in w.sent), out
    assert out["result"] == "flattened_exception" and code == 3


def test_preflight_not_connected_places_nothing(tmp_path):
    w = World(tmp_path, connected=False)
    code, out = w.run()
    assert code == 2 and out["result"] == "aborted_preflight"
    assert any("connected" in r for r in out["reasons"])
    assert w.store.read_back("NTLIVE1-0700-E")["request_status"] is None


def test_preflight_open_attention_places_nothing(tmp_path):
    w = World(tmp_path)
    w.store.enqueue_bracket(account="Sim101", instrument="MES 12-26", side="BUY", qty=1, sl=1, tp=2, base_id="OLD",
                            entry_ttl_s=1)
    w.t += 5
    w.store.pending_requests("Sim101", "X")     # expires OLD-E -> an entry_expired attention row
    code, out = w.run()
    assert code == 2 and any("attention" in r for r in out["reasons"]), out


@pytest.mark.parametrize("when,why", [
    (datetime(2026, 12, 3, 22, 30, tzinfo=timezone.utc), "halt"),
    (datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc), "weekend"),
    (datetime(2026, 12, 3, 14, 30, tzinfo=timezone.utc), "open edge"),
])
def test_window_refusals(tmp_path, when, why):
    w = World(tmp_path, now=when)
    code, out = w.run()
    assert code == 2 and any(why in r for r in out["reasons"]), out


def test_stale_price_places_nothing(tmp_path):
    w = World(tmp_path)
    w.price = lambda now_ts: (_ for _ in ()).throw(RuntimeError("MES price too old"))
    code, out = w.run()
    assert code == 2 and "price" in out["reasons"][0]


def test_tick_rounding():
    assert rt.tick(7411.13) == 7411.25 and rt.tick(7411.1) == 7411.0 and rt.tick(7407.37) == 7407.25


def test_entry_rejected_aborts_and_retires_legs(tmp_path):
    w = World(tmp_path)
    orig = w.res
    w.res = lambda rid, state, avg="": orig(rid, "REJECTED" if rid.endswith("-E") else state, avg)
    code, out = w.run()
    assert code == 3 and out["result"] == "aborted_entry_rejected", out
    assert not any(x["id"].endswith(("-SL", "-TP", "-MX")) for x in w.sent)
    assert w.store.read_back(f"{out['base_id']}-SL")["request_status"] == "terminal"   # held leg retired


def test_sl_hit_completes(tmp_path):
    w = World(tmp_path, tp_hit_after=30)
    orig_sleep = w.sleep

    def sleep(s):
        # swap the sim's TP fill for an SL fill
        w.tp_hit_after = None
        orig_sleep(s)
        if w.fill_t and w.t - w.fill_t >= 30 and not any(x.get("_sl") for x in w.sent):
            base = next(x["id"][:-2] for x in w.sent if x["id"].endswith("-E"))
            w.store.record_results([w.res(f"{base}-SL", "FILLED", FILL - 4), w.res(f"{base}-TP", "CANCELLED")], host="SHAY")
            w.sent.append({"id": "_", "_sl": True})
    w.sleep = sleep
    code, out = w.run()
    assert code == 0 and out["result"] == "completed_sl" and out["exit"]["price"] == FILL - 4, out
    assert not any(x["id"].endswith("-MX") for x in w.sent)



def test_attempt2_slow_change_readback_is_confirmed_not_flattened(tmp_path):
    """Attempt 2 (2026-12-03 08:28Z): NT8 applied the CHANGE in 3 s but the read-back reached the VM later than the
    old 10 s window (which, polling every 5 s, also never read at the deadline). A 12 s round trip must confirm."""
    w = World(tmp_path, change_latency=12)
    code, out = w.run()
    assert "bracket_confirmed" in kinds(out) and "bracket_change_unconfirmed" not in kinds(out), out
    assert code == 0 and out["result"] == "flattened_time"


def test_change_readback_beyond_the_timeout_still_flattens(tmp_path):
    w = World(tmp_path, change_latency=rt.CHANGE_TIMEOUT_S + 5)
    code, out = w.run()
    assert "bracket_change_unconfirmed" in kinds(out) and out["result"] == "flattened_deviation" and code == 3


def test_every_deadline_loop_reads_at_the_deadline():
    """The old loops were `while clock() < deadline: read; sleep(5)` -- the read at the deadline was skipped."""
    import inspect
    src = inspect.getsource(rt)
    assert "while clock() < deadline" not in src
    assert src.count("while True:  # read first") == src.count("if clock() >= deadline:")


def test_sim101_override(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("NT8_E2E_ACCOUNT", "Sim101")
    m = importlib.reload(rt)
    try:
        assert m.ACCOUNT == "Sim101"
        st = BridgeStore(str(tmp_path / "s.db"))
        st.record_host_state("SHAY", "connected")
        st.record_equity("SHAY", "Sim101", net_liq="100000")
        st.pending_requests("Sim101", "SHAY")
        assert m.preflight(st, 0) == []
    finally:
        monkeypatch.delenv("NT8_E2E_ACCOUNT")
        importlib.reload(rt)
