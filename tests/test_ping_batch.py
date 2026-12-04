"""TELEGRAM-BATCH-DIGEST (operator 2026-12-03 ~21:40Z, verbatim: "If a review session does a big batch of changes, then send them all in one ping
instead of all the separate ones ... if we open or close lots of trades at the same time, then those also come in batches"). Manager 12-03d approved
the design: coalesce in the drainer, group = (kind, optional group id), 30 s window from the FIRST ping of a group, a lone ping unchanged, and a
never-held list. Every change stays visible; only the Telegram grouping changes."""
from __future__ import annotations

import asyncio
import json
import os
import time

from src.runtime import ping_batch as pb

T0 = 1_000_000.0


def E(name, kind="trade-update", age=0.0, digest="ETHUSDT · bybit_2 · SL → 1605", priority="normal", **extra):
    payload = {"priority": priority, "body": f"<b>{kind} {name}</b>", "parse_mode": "HTML", "kind": kind, "channel": "trades"}
    if digest is not None:
        payload["digest"] = digest
    payload.update(extra)
    return {"name": name, "payload": payload, "mtime": T0 - age}


def test_a_group_inside_its_window_is_held_and_nothing_is_sent():
    p = pb.plan([E("a", age=5), E("b", age=1)], T0)
    assert p["hold"] == ["a", "b"] and p["send_now"] == [] and p["batches"] == []


def test_the_window_runs_from_the_FIRST_ping_so_the_delay_is_bounded_by_it():
    p = pb.plan([E("a", age=30), E("b", age=2)], T0)               # the oldest reached 30 s: the whole group goes, the younger one with it
    assert [b["names"] for b in p["batches"]] == [["a", "b"]] and p["hold"] == [] and p["send_now"] == []
    assert pb.WINDOW_S == 30.0


def test_a_lone_ping_goes_out_unchanged_at_the_window_mark_never_as_a_one_line_digest():
    p = pb.plan([E("solo", age=31)], T0)
    assert p["send_now"] == ["solo"] and p["batches"] == [] and p["hold"] == []


def test_the_digest_lists_every_change_and_keeps_the_updated_phrase_the_policy_rule_matches():
    p = pb.plan([E("a", age=40, digest="ETHUSDT · bybit_2 · SL → 1605"), E("b", age=20, digest="ADAUSDT · bybit_2 · SL → 0.139")], T0)
    d = p["batches"][0]["payload"]
    assert d["kind"] == "trade-update" and d["channel"] == "trades" and d["parse_mode"] == "HTML" and d["priority"] == "normal"
    assert "TRADE UPDATED" in d["body"] and "2 changes" in d["body"]       # config/telegram_policy.yaml paper_trade_updated matches "TRADE UPDATED"
    assert "ETHUSDT · bybit_2 · SL → 1605" in d["body"] and "ADAUSDT · bybit_2 · SL → 0.139" in d["body"]
    assert p["batches"][0]["key"] and isinstance(p["batches"][0]["key"], str)


def test_digest_text_is_html_escaped():
    p = pb.plan([E("a", age=40, digest="X<script>&"), E("b", age=40, digest="Y")], T0)
    assert "<script>" not in p["batches"][0]["payload"]["body"] and "&lt;script&gt;&amp;" in p["batches"][0]["payload"]["body"]


def test_kinds_do_not_mix_and_opens_and_closes_batch_on_their_own():
    p = pb.plan([E("u1", age=40), E("u2", age=40), E("o1", "trade-open", age=40, digest="BTCUSDT LONG · bybit_2 · entry 99000"),
                 E("o2", "trade-open", age=40, digest="SOLUSDT SHORT · bybit_2 · entry 100"), E("c1", "trade-close", age=5, digest="ETH · −3.0")], T0)
    by = {b["payload"]["kind"]: b["names"] for b in p["batches"]}
    assert by == {"trade-update": ["u1", "u2"], "trade-open": ["o1", "o2"]} and p["hold"] == ["c1"]
    assert "TRADES OPENED" in next(b for b in p["batches"] if b["payload"]["kind"] == "trade-open")["payload"]["body"]


def test_an_explicit_group_id_keeps_two_apply_jobs_apart_inside_one_window():
    p = pb.plan([E("a1", age=40, group="job-A"), E("a2", age=40, group="job-A"), E("b1", age=40, group="job-B")], T0)
    assert [b["names"] for b in p["batches"]] == [["a1", "a2"]] and p["send_now"] == ["b1"]       # job-B has ONE ping: unchanged


def test_NEVER_HELD_high_priority_errors_manager_system_and_anything_without_a_digest_line():
    entries = [E("hi", age=0, priority="high"), E("crit", age=0, priority="critical"), E("nodigest", age=0, digest=None),
               E("exec", "execution_alert", age=0), E("sys", "system_action", age=0), E("flag", "red_flag", age=0),
               E("rej", "exchange_rejected", age=0), E("untyped", None, age=0)]
    p = pb.plan(entries, T0)
    assert p["hold"] == [] and p["batches"] == [] and p["send_now"] == [e["name"] for e in entries]
    assert pb.never_held({"kind": "trade-update", "priority": "HIGH", "digest": "x"}) is True


def test_a_never_held_ping_does_not_drag_its_group_mates_out_early():
    p = pb.plan([E("a", age=5), E("urgent", age=0, priority="high")], T0)
    assert p["send_now"] == ["urgent"] and p["hold"] == ["a"]


def test_the_planner_is_pure_and_total_over_garbage_entries():
    p = pb.plan([{"name": "x", "payload": None, "mtime": T0}, {"name": "y", "payload": {"kind": "trade-update"}, "mtime": None}, E("z", age=40)], T0)
    assert set(p["send_now"]) >= {"x", "y"} and "z" in p["send_now"]                # unreadable -> sent as before, never lost, never raising


# ───────────────────────────── the drainer ─────────────────────────────
class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kw):
        self.sent.append(kw["text"])
        return True


class _Ctx:
    def __init__(self):
        self.bot = _Bot()


def _write(d, name, payload, age):
    p = d / name
    p.write_text(json.dumps(payload))
    os.utime(p, (time.time() - age, time.time() - age))


def _drain(tmp_path, monkeypatch, files, ledger):
    from src.bot import cloud_notifier as cn
    d = tmp_path / "pings"
    d.mkdir()
    for name, payload, age in files:
        _write(d, name, payload, age)

    async def via_channel(payload, text, parse_mode, name):      # the isolated TRADES bot is not configured in a test: fall to the bot
        return False
    monkeypatch.setattr(cn, "_deliver_via_channel", via_channel)
    monkeypatch.setattr(cn, "_ledger_batched", lambda members, key, channel: ledger.append((sorted(m["name"] for m in members), key)))
    ctx = _Ctx()
    asyncio.run(cn._drain_one_ping_dir(ctx, "1", str(d)))
    return d, ctx.bot.sent


def _payload(n, **kw):
    base = {"priority": "normal", "body": f"<b>TRADE UPDATED {n}</b>", "parse_mode": "HTML", "kind": "trade-update", "channel": "trades",
            "digest": f"SYM{n} · acct · SL → {n}"}
    base.update(kw)
    return base


def test_the_drainer_sends_ONE_digest_for_a_batch_and_deletes_every_member(tmp_path, monkeypatch):
    ledger = []
    d, sent = _drain(tmp_path, monkeypatch, [("1-trade-update.json", _payload(1), 33), ("2-trade-update.json", _payload(2), 16)], ledger)
    assert len(sent) == 1 and "SYM1" in sent[0] and "SYM2" in sent[0] and "2 changes" in sent[0]
    assert sorted(os.listdir(d)) == [] and ledger and ledger[0][0] == ["1-trade-update.json", "2-trade-update.json"]   # all visible in the ledger


def test_inside_the_window_nothing_is_sent_and_the_files_stay_for_the_next_tick(tmp_path, monkeypatch):
    d, sent = _drain(tmp_path, monkeypatch, [("1-trade-update.json", _payload(1), 3), ("2-trade-update.json", _payload(2), 1)], [])
    assert sent == [] and sorted(os.listdir(d)) == ["1-trade-update.json", "2-trade-update.json"]


def test_a_lone_ping_is_delivered_as_its_original_body_and_a_high_priority_one_at_once(tmp_path, monkeypatch):
    d, sent = _drain(tmp_path, monkeypatch, [("1-trade-update.json", _payload(1), 40),
                                              ("2-trade-close.json", _payload(2, kind="trade-close", priority="high"), 0)], [])
    assert sorted(sent) == sorted(["<b>TRADE UPDATED 1</b>", "<b>TRADE UPDATED 2</b>"]) and os.listdir(d) == []


def test_a_failed_digest_send_loses_nothing_the_files_stay_to_be_retried(tmp_path, monkeypatch):
    from src.bot import cloud_notifier as cn
    d = tmp_path / "pings"
    d.mkdir()
    _write(d, "1-trade-update.json", _payload(1), 40)
    _write(d, "2-trade-update.json", _payload(2), 40)

    async def via_channel(*a):
        return False

    class Boom(_Bot):
        async def send_message(self, **kw):
            raise RuntimeError("telegram 502")
    monkeypatch.setattr(cn, "_deliver_via_channel", via_channel)
    ctx = _Ctx()
    ctx.bot = Boom()
    asyncio.run(cn._drain_one_ping_dir(ctx, "1", str(d)))
    assert sorted(os.listdir(d)) == ["1-trade-update.json", "2-trade-update.json"]


def test_the_claude_inbox_and_the_legacy_twin_are_never_coalesced(tmp_path, monkeypatch):
    from src.bot import cloud_notifier as cn
    d = tmp_path / "pings"
    d.mkdir()
    _write(d, "1-trade-update.json", _payload(1), 3)
    _write(d, "2-trade-update.json", _payload(2), 1)
    sent = []

    async def via_channel(payload, text, parse_mode, name):
        sent.append(text)
        return True
    monkeypatch.setattr(cn, "_deliver_via_channel", via_channel)
    asyncio.run(cn._drain_one_ping_dir(_Ctx(), "1", str(d), deliver_only_older_than_s=0.0001))
    assert len(sent) == 2                                                                  # young pings delivered individually: no hold on the bridge inbox


def test_the_channel_delivery_labels_the_ledger_row_with_the_pings_own_kind(monkeypatch):
    """Side finding: drained trade pings were ledgered kind 'unclassified'."""
    from src.bot import cloud_notifier as cn
    from src.runtime import notify, telegram_channels as tc
    seen = {}
    monkeypatch.setattr(notify, "send_telegram_direct", lambda part, **kw: seen.update(kw) or True)
    monkeypatch.setattr(tc, "channel_route", lambda ch: type("R", (), {"deliverable": True, "isolated": True, "token": "t", "chat_id": "c"})())
    ok = asyncio.run(cn._deliver_via_channel({"channel": "trades", "kind": "trade-update", "priority": "normal"}, "x", "HTML", "n"))
    assert ok is True and seen["kind"] == "trade-update" and seen["channel"] == "trades" and seen["priority"] == "normal"


def test_live_opens_and_closes_batch_inside_a_two_minute_window_and_a_lone_one_waits_it_out():
    """TELEGRAM-OPERATOR-PINGS-FIX: 08:02:51 / 08:03:13 / 08:03:51 opens are one digest; the 30 s default window would have sent three."""
    assert pb.window_for("trade_opened") == 120.0 and pb.window_for("trade-update") == pb.WINDOW_S
    inside = pb.plan([E("a", "trade_opened", age=100, digest="SOLUSDT LONG [live] 1.6 @ 66.97"), E("b", "trade_opened", age=78, digest="XRPUSDT LONG [live] 129.6 @ 0.83"),
                      E("c", "trade_opened", age=40, digest="ADAUSDT LONG [live] 814 @ 0.14")], T0)
    assert inside["hold"] == ["a", "b", "c"] and inside["batches"] == []                  # the oldest has not reached 120 s
    due = pb.plan([E("a", "trade_opened", age=125, digest="SOLUSDT LONG"), E("b", "trade_opened", age=100, digest="XRPUSDT LONG"),
                   E("c", "trade_opened", age=60, digest="ADAUSDT LONG")], T0)
    d = due["batches"][0]["payload"]
    assert [b["names"] for b in due["batches"]] == [["a", "b", "c"]] and d["kind"] == "trade_opened" and "TRADES OPENED — 3" in d["body"]
    solo = pb.plan([E("z", "trade_closed", age=121, digest="BTCUSDT LONG")], T0)
    assert solo["send_now"] == ["z"] and solo["batches"] == []                            # a lone close goes out unchanged
    assert pb.plan([E("u", "trade-update", age=31), E("v", "trade-update", age=31)], T0)["batches"]   # the update window is unchanged (30 s)
    assert pb.plan([E("h", "trade_opened", age=500, priority="high", digest="X")], T0)["send_now"] == ["h"]   # never held
