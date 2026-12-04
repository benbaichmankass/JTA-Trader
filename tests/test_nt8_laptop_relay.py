"""NT8-LAPTOP-SCRIPTS: the VM side of the unattended laptop package.

Covers (a) per-host live state + per-account equity recorded from the bridge poll and shown on /status, (b) the
sign-in code relay (operator POST / Telegram -> 3-minute, single-use, handed out only while the host is in
needs_code, never echoed), (c) ONE operator alert on entering needs_human / needs_code, and the /nt8code command.
"""
from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from src.units.accounts.nt8 import bridge_store as bs
from src.units.accounts.nt8.bridge_store import BridgeStore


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


# ---------------------------------------------------------------- store: live state
def test_live_state_transitions_open_and_resolve_one_attention_row(store):
    assert store.record_host_state("LAPTOP", None) == {"live_state": None, "previous": None, "changed": False,
                                                       "alert": False}
    r = store.record_host_state("LAPTOP", "connected")
    assert r == {"live_state": "connected", "previous": None, "changed": True, "alert": False}
    assert store.record_host_state("LAPTOP", "connected")["changed"] is False
    r = store.record_host_state("LAPTOP", "needs_code")
    assert r["changed"] and r["previous"] == "connected"
    store.record_host_state("LAPTOP", "needs_code")
    att = [a for a in store.needs_attention() if a["kind"] == "live_needs_code"]
    assert len(att) == 1 and att[0]["request_id"] == "host:LAPTOP"
    store.record_host_state("LAPTOP", "connected")
    assert not [a for a in store.needs_attention() if a["kind"].startswith("live_")]


def test_a_flapping_operator_state_alerts_once_per_hour(store, clock):
    assert store.record_host_state("LAPTOP", "needs_human")["alert"] is True
    store.record_host_state("LAPTOP", "signing_in")              # nt8-ensure's 10-min Live retry
    r = store.record_host_state("LAPTOP", "needs_human")
    assert r["changed"] is True and r["alert"] is False          # same state again within the hour: no page
    assert store.record_host_state("LAPTOP", "needs_code")["alert"] is True    # a different ask does page
    clock.t += bs.ALERT_REPEAT_S + 1
    store.record_host_state("LAPTOP", "signing_in")
    assert store.record_host_state("LAPTOP", "needs_human")["alert"] is True


def test_unknown_live_state_is_stored_as_unknown_not_an_error(store):
    assert store.record_host_state("LAPTOP", "bogus; drop table")["live_state"] == "unknown"
    assert store.host_live_state("LAPTOP") == "unknown"


# ---------------------------------------------------------------- store: equity
def test_equity_unread_values_stay_null_and_an_all_null_read_writes_nothing(store, clock):
    assert store.record_equity("LAPTOP", "1753042") is False
    assert store.record_equity("LAPTOP", "1753042", cash="51,234.50", net_liq="", buying_power="nan",
                               source="grid") is True
    eq = store.status()["equity"]
    assert eq == [{"host": "LAPTOP", "account": "1753042", "cash": 51234.5, "net_liq": None, "buying_power": None,
                   "source": "grid", "reported_at": eq[0]["reported_at"], "age_s": 0.0}]
    clock.t += 30
    assert store.record_equity("LAPTOP", "1753042", cash=None) is False   # an unread poll never refreshes the age
    assert store.status()["equity"][0]["age_s"] == 30.0


def test_status_says_none_reported_rather_than_an_empty_zero(store):
    s = store.status()
    assert s["hosts"] == [] and s["hosts_read_state"] == "none_reported"
    assert s["equity"] == [] and s["equity_read_state"] == "none_reported"


# ---------------------------------------------------------------- store: code relay
def test_code_is_handed_out_once_and_only_while_needs_code(store, clock):
    store.put_code("123456")
    assert store.take_code("LAPTOP") is None                  # host never reported
    store.record_host_state("LAPTOP", "connected")
    assert store.take_code("LAPTOP") is None                  # not asking
    assert store.code_pending("LAPTOP") is True
    store.record_host_state("LAPTOP", "needs_code")
    assert store.take_code("LAPTOP") == "123456"
    assert store.take_code("LAPTOP") is None                  # single use
    assert store.code_pending() is False


def test_code_expires_after_the_ttl(store, clock):
    store.record_host_state("LAPTOP", "needs_code")
    store.put_code("654321")
    clock.t += bs.CODE_TTL_S + 1
    assert store.take_code("LAPTOP") is None
    assert store.code_pending() is False


def test_host_specific_code_wins_over_any_host(store):
    store.record_host_state("LAPTOP", "needs_code")
    store.put_code("111111", "*")
    store.put_code("222222", "LAPTOP")
    assert store.take_code("LAPTOP") == "222222"
    assert store.take_code("LAPTOP") == "111111"


@pytest.mark.parametrize("bad", ["", "12", "12 34", "1;DROP", "a" * 30, None, 123456, "G--1"])
def test_malformed_codes_are_refused(store, bad):
    assert BridgeStore.valid_code(bad) is False
    with pytest.raises(ValueError):
        store.put_code(bad)


@pytest.mark.parametrize("good", ["123456", "G-123456", "abcDEF12"])
def test_valid_codes(good):
    assert BridgeStore.valid_code(good) is True


def test_router_constants_mirror_the_store():
    from src.web.api.routers import nt8_bridge as r
    assert r.OPERATOR_STATES == bs.OPERATOR_LIVE_STATES
    assert r.CODE_TTL_S == bs.CODE_TTL_S


# ---------------------------------------------------------------- routes
@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    monkeypatch.setenv("NT8_BRIDGE_TOKEN", "t0k")
    from src.web.api import main
    yield TestClient(main.app, raise_server_exceptions=False)
    main.app.dependency_overrides.clear()


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    from src.web.api.routers import nt8_bridge as r
    monkeypatch.setattr(r, "_send_live_state_alert", lambda host, state, prev: sent.append((host, state, prev)))
    return sent


H = {"X-NT8-Bridge-Token": "t0k"}


def test_poll_records_live_state_equity_and_alerts_once(api, alerts):
    q = "/api/bot/nt8/requests?account=1753042&host=LAPTOP"
    assert api.get(q + "&live_state=connected&cash=50000&net_liq=50250.5&buying_power=12000&equity_source=grid",
                   headers=H).status_code == 200
    assert api.get(q + "&live_state=needs_code", headers=H).status_code == 200
    assert api.get(q + "&live_state=needs_code", headers=H).status_code == 200
    assert api.get("/api/bot/nt8/requests?account=Sim101&host=LAPTOP&live_state=needs_code",
                   headers=H).status_code == 200
    assert alerts == [("LAPTOP", "needs_code", "connected")]
    s = api.get("/api/bot/nt8/status", headers=H).json()
    assert s["hosts"][0]["host"] == "LAPTOP" and s["hosts"][0]["live_state"] == "needs_code"
    assert s["equity"][0]["account"] == "1753042" and s["equity"][0]["net_liq"] == 50250.5


def test_old_laptop_poll_without_new_params_still_works(api, alerts):
    r = api.get("/api/bot/nt8/requests?account=Sim101&host=LAPTOP", headers=H)
    assert r.status_code == 200 and r.json()["requests"] == []
    assert alerts == []
    assert api.get("/api/bot/nt8/status", headers=H).json()["hosts"] == []


def test_a_side_record_failure_never_fails_the_order_poll(api, alerts, monkeypatch):
    def boom(self, *a, **k):
        raise RuntimeError("disk")
    monkeypatch.setattr(BridgeStore, "record_host_state", boom)
    assert api.get("/api/bot/nt8/requests?account=Sim101&host=LAPTOP&live_state=connected",
                   headers=H).status_code == 200


def test_post_code_requires_an_operator_session(api, monkeypatch):
    monkeypatch.delenv("SITE_AUTH_ENFORCE", raising=False)
    assert api.post("/api/bot/nt8/code", json={"code": "123456"}).status_code == 401
    # the laptop's bridge token is NOT an operator credential
    assert api.post("/api/bot/nt8/code", headers=H, json={"code": "123456"}).status_code == 401


def test_code_relay_end_to_end_never_echoes_the_code(api, alerts, caplog):
    from src.web.api import main
    from src.web.api.auth import require_device_session
    main.app.dependency_overrides[require_device_session] = lambda: {"email": "op"}
    with caplog.at_level(logging.DEBUG):
        p = api.post("/api/bot/nt8/code", json={"code": "987654"})
        assert p.status_code == 200 and p.json()["stored"] is True
        assert "987654" not in p.text
        assert api.post("/api/bot/nt8/code", json={"code": "9 8"}).status_code == 400
        # not asking yet: nothing handed out
        g = api.get("/api/bot/nt8/code?host=LAPTOP&live_state=connected", headers=H).json()
        assert g["code"] is None
        # the login script reports needs_code on the same call it asks with
        g = api.get("/api/bot/nt8/code?host=LAPTOP&live_state=needs_code", headers=H).json()
        assert g["code"] == "987654" and g["live_state"] == "needs_code"
        assert api.get("/api/bot/nt8/code?host=LAPTOP", headers=H).json()["code"] is None
    assert alerts == [("LAPTOP", "needs_code", "connected")]
    assert not any("987654" in rec.getMessage() for rec in caplog.records)
    assert api.get("/api/bot/nt8/code?host=LAPTOP").status_code == 401


def test_code_routes_reachable_through_the_site_gate(api, monkeypatch):
    monkeypatch.setenv("SITE_AUTH_ENFORCE", "1")
    assert api.get("/api/bot/nt8/code?host=LAPTOP", headers=H).status_code == 200
    assert api.post("/api/bot/nt8/code", json={"code": "123456"}).status_code == 401


def test_alert_text_tells_the_operator_what_to_do():
    from src.web.api.routers.nt8_bridge import _alert_text
    assert "/nt8code" in _alert_text("LAPTOP", "needs_code", "connected")
    assert "1753042" in _alert_text("LAPTOP", "needs_human", None)


def test_alert_goes_through_notify_with_high_priority(monkeypatch):
    from src.runtime import notify
    from src.web.api.routers import nt8_bridge as r
    calls = []
    monkeypatch.setattr(notify, "send_telegram_direct", lambda msg, **kw: calls.append((msg, kw)) or True)

    class SyncThread:
        def __init__(self, target, **kw):
            self._t = target

        def start(self):
            self._t()
    monkeypatch.setattr(r.threading, "Thread", SyncThread)
    r._send_live_state_alert("LAPTOP", "needs_human", "connected")
    assert calls and calls[0][1]["priority"] == "high" and calls[0][1]["kind"] == "alert"
    assert calls[0][1]["dedup_key"] == "nt8_live_state:LAPTOP:needs_human"


# ---------------------------------------------------------------- /nt8code
def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _update(chat_id="1"):
    upd = MagicMock()
    upd.effective_chat.id = chat_id
    upd.effective_chat.send_message = AsyncMock()
    upd.message.reply_text = AsyncMock()
    upd.message.delete = AsyncMock()
    return upd


def test_nt8code_refuses_an_unauthorised_chat_and_stores_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    from src.bot.nt8_code_command import build_nt8code_handler
    upd = _update()
    ctx = MagicMock(args=["123456"])
    _run(build_nt8code_handler(lambda u: False)(upd, ctx))
    assert upd.message.reply_text.call_args.args[0] == "⛔ Unauthorised."
    assert BridgeStore(str(tmp_path / "nt8.db")).code_pending() is False


def test_nt8code_stores_deletes_the_message_and_never_echoes(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    st = BridgeStore(str(tmp_path / "nt8.db"))
    st.record_host_state("LAPTOP", "needs_code")
    from src.bot.nt8_code_command import build_nt8code_handler
    upd = _update()
    with caplog.at_level(logging.DEBUG):
        _run(build_nt8code_handler(lambda u: True)(upd, MagicMock(args=["424242"])))
    upd.message.delete.assert_awaited()
    reply = upd.effective_chat.send_message.call_args.args[0]
    assert "424242" not in reply and "LAPTOP" in reply
    assert not any("424242" in rec.getMessage() for rec in caplog.records)
    assert st.take_code("LAPTOP") == "424242"


def test_nt8code_bad_input_gets_usage(monkeypatch, tmp_path):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    from src.bot.nt8_code_command import build_nt8code_handler
    upd = _update()
    _run(build_nt8code_handler(lambda u: True)(upd, MagicMock(args=[])))
    assert "Usage" in upd.effective_chat.send_message.call_args.args[0]


def test_nt8code_malformed_is_refused_deleted_and_never_echoed(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    from src.bot.nt8_code_command import build_nt8code_handler
    upd = _update()
    with caplog.at_level(logging.DEBUG):
        _run(build_nt8code_handler(lambda u: True)(upd, MagicMock(args=["424242.", "Any", "dummy", "works"])))
    upd.message.delete.assert_awaited()  # a real code buried in extra words must not stay in history
    assert "Usage" in upd.effective_chat.send_message.call_args.args[0]
    assert "424242" not in upd.effective_chat.send_message.call_args.args[0]
    assert not any("424242" in r.getMessage() for r in caplog.records)
    assert BridgeStore(str(tmp_path / "nt8.db")).code_pending() is False


def test_alert_text_names_the_bot_the_alert_arrives_on():
    from src.web.api.routers.nt8_bridge import _alert_text
    t = _alert_text("LAPTOP", "needs_code", None)
    assert "System bot" in t and "/nt8code" in t


def test_system_bot_registers_nt8code_and_relays_to_the_get_code_route(monkeypatch, tmp_path):
    """The alert is sent on SYSTEM (kind alert). A /nt8code to that bot must be accepted (not dropped), refuse bad
    input without echo, and the code must come back ONCE from GET /api/bot/nt8/code while needs_code."""
    import src.bot.telegram_query_bot as tq
    src = open(tq.__file__).read()
    assert "install_nt8code_command(application, is_authorised=is_authorised)" in src
    from src.runtime.telegram_channels import SYSTEM, channel_for
    assert channel_for("alert") == SYSTEM
    monkeypatch.setenv("NT8_BRIDGE_DB", str(tmp_path / "nt8.db"))
    monkeypatch.setattr(tq, "TELEGRAM_CHAT_ID", "777")
    from src.bot.nt8_code_command import build_nt8code_handler
    h = build_nt8code_handler(tq.is_authorised)
    bad = _update("777")
    _run(h(bad, MagicMock(args=["no way!"])))
    assert "Usage" in bad.effective_chat.send_message.call_args.args[0]
    other = _update("999")
    _run(h(other, MagicMock(args=["123456"])))
    assert other.message.reply_text.call_args.args[0] == "⛔ Unauthorised."
    st = BridgeStore(str(tmp_path / "nt8.db"))
    st.record_host_state("LAPTOP", "needs_code")
    ok = _update("777")
    _run(h(ok, MagicMock(args=["515151"])))
    ok.message.delete.assert_awaited()
    monkeypatch.setenv("NT8_BRIDGE_TOKEN", "tok")
    from src.web.api import main
    api = TestClient(main.app, raise_server_exceptions=False)
    H = {"X-NT8-Bridge-Token": "tok"}
    g = api.get("/api/bot/nt8/code?host=LAPTOP&live_state=needs_code", headers=H)
    assert g.status_code == 200 and g.json()["code"] == "515151"
    assert api.get("/api/bot/nt8/code?host=LAPTOP&live_state=needs_code", headers=H).json()["code"] is None


def test_nt8code_is_on_the_claude_bot_menu_not_the_trader_bot():
    import src.bot.claude_decision_bot as cb
    import src.bot.telegram_query_bot as tq
    assert "nt8code" in {n for n, _ in cb._COMMAND_SURFACE}
    assert "nt8code" not in {n for n, _ in tq._COMMAND_SURFACE}
