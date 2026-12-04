"""DRAINER-POLICY (2026-12-04): a channel-less ping delivered on the drainer's own bot gets the telegram_policy decisions and a ledger row."""
from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

from src.bot import cloud_notifier as cn

AFFORD = "ℹ️ No account could size this signal (affordability: cash tied up)\nStrategy: eth_pullback_2h | Symbol: ETHUSDT"
INFO = "🔎 Stuck-strategy watchdog (informational — no action)\nstrategy x"
REAL = "🚨 ALL accounts failed to dispatch\nFailures:\n  • bybit_2: exchange_rejected"


class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)


class _Ctx:
    def __init__(self):
        self.bot = _Bot()


@pytest.fixture
def env(tmp_path, monkeypatch):
    from src.runtime import alerts_ledger, telegram_policy as tp

    ledger_path = tmp_path / "alerts_ledger.jsonl"
    monkeypatch.setattr(alerts_ledger, "ledger_path", lambda: ledger_path)
    policy = {"ledger_only": [{"name": "stuck_info", "contains": "Stuck-strategy watchdog (informational"},
                              {"name": "afford", "contains": "No account could size this signal"}],
              "paper_alerts": {"route": "off"}}
    monkeypatch.setattr(tp, "load_policy", lambda *a, **k: policy)

    async def via_channel(payload, text, parse_mode, name):
        return False

    monkeypatch.setattr(cn, "_deliver_via_channel", via_channel)

    def drain(files, **kw):
        d = tmp_path / "pings"
        d.mkdir(exist_ok=True)
        for name, payload in files:
            p = d / name
            p.write_text(json.dumps(payload))
            os.utime(p, (time.time() - 60, time.time() - 60))
        ctx = _Ctx()
        asyncio.run(cn._drain_one_ping_dir(ctx, "1", str(d), **kw))
        rows = [json.loads(x) for x in ledger_path.read_text().splitlines()] if ledger_path.exists() else []
        return d, ctx.bot.sent, rows

    return drain


def test_an_expected_class_is_recorded_not_pushed_and_the_file_is_consumed(env):
    d, sent, rows = env([("1-allfail.json", {"priority": "low", "body": AFFORD}), ("2-stuckstrat.json", {"priority": "normal", "body": INFO})])
    assert sent == [] and os.listdir(d) == []
    assert sorted((r["delivered"], r["reason"]) for r in rows) == [("suppressed_by_policy", "ledger_only:afford"),
                                                                    ("suppressed_by_policy", "ledger_only:stuck_info")]


def test_a_real_failure_is_still_pushed_and_ledgered_as_sent(env):
    d, sent, rows = env([("1-allfail.json", {"priority": "high", "body": REAL}), ("2-allfail.json", {"priority": "low", "body": AFFORD})])
    assert len(sent) == 1 and "ALL accounts failed" in sent[0] and os.listdir(d) == []
    assert [(r["delivered"], r["priority"]) for r in rows if "ALL accounts" in r["body"]] == [("telegram_ok", "high")]
    assert [r["delivered"] for r in rows if "No account could size" in r["body"]] == ["suppressed_by_policy"]


def test_the_claude_inbox_and_the_legacy_twin_are_never_policy_gated(env):
    d, sent, rows = env([("1-claude.json", {"priority": "normal", "body": INFO})], deliver_only_older_than_s=0.0001)
    assert len(sent) == 1 and os.listdir(d) == []      # delivered untouched: the manager's / bridge's inbox is not the operator's


def test_a_broken_policy_over_sends_never_silences(env, monkeypatch):
    from src.runtime import telegram_policy as tp

    def boom(*a, **k):
        raise RuntimeError("bad yaml")

    monkeypatch.setattr(tp, "ledger_only_reason", boom)
    d, sent, rows = env([("1-allfail.json", {"priority": "low", "body": AFFORD})])
    assert len(sent) == 1 and os.listdir(d) == []


def test_a_paper_only_alert_goes_to_the_manager_first_then_is_sent_once_flagged(env, monkeypatch, tmp_path):
    from src.runtime import telegram_policy as tp

    routes = iter([tp.PAPER_ALERT_MANAGER, tp.PAPER_ALERT_ESCALATE])
    monkeypatch.setattr(tp, "ledger_only_reason", lambda *a, **k: None)
    monkeypatch.setattr(tp, "paper_alert_route", lambda *a, **k: next(routes))
    monkeypatch.setattr(tp, "load_policy", lambda *a, **k: {"paper_alerts": {"escalate_after_minutes": 120}})
    d, sent, rows = env([("1-x.json", {"priority": "high", "body": "🚨 paper thing on bybit_1"})])
    assert sent == [] and [r["reason"] for r in rows] == ["paper_alert_to_manager"] and rows[0]["priority"] == "high"
    d, sent, rows = env([("2-x.json", {"priority": "high", "body": "🚨 paper thing on bybit_1"})])
    assert len(sent) == 1 and sent[0].startswith("🚩 STILL FAILING")      # asked ONCE per ping, so the escalation text is kept


# ── the shipped policy file (config/telegram_policy.yaml) and the paper mechanical-failure exemption ──────────────────────────
def _tp():
    from src.runtime import telegram_policy as tp
    return tp


@pytest.mark.parametrize("text", [
    "ℹ️ No account could size this signal (affordability: cash tied up)\nStrategy: eth_pullback_2h | Symbol: ETHUSDT",
    "🔎 Stuck-strategy watchdog (informational — no action)\nbybit_2 x",
    "[OK] Trader heartbeat recovered", "[OK] ict-web-api recovered (04:00 UTC)",
    "✅ Close wedge CLEARED — confirmed close observed",
    "🎯 Stop-loss exit detected by reconciler\nbybit_1 ETHUSDT", "🧹 Stuck linked-package sweep fired\nalpaca_paper",
])
def test_the_shipped_policy_records_the_expected_behaviour_classes(text):
    assert (_tp().ledger_only_reason("unclassified", text, "system") or "").startswith("ledger_only:")


@pytest.mark.parametrize("text", [
    "🎯 Stop-loss exit detected by reconciler\nbybit_2 ETHUSDT",            # real money keeps its routing
    "🚨 ALL accounts failed to dispatch\n  • bybit_2: exchange_rejected",
    "🚨 NAKED POSITION — open trade has no valid SL/TP\nbybit_1",
    "⚠️ MONITOR BLIND — open position has no live dynamic exit\nalpaca_paper",
    "[CRITICAL] Trader heartbeat stale",
])
def test_the_shipped_policy_still_pushes_real_money_and_mechanical_failures(text):
    assert _tp().ledger_only_reason("unclassified", text, "system") is None


def test_a_paper_only_mechanical_failure_is_never_routed_to_the_manager_first(monkeypatch, tmp_path):
    tp = _tp()
    pol = {"paper_alerts": {"route": "manager_then_escalate", "escalate_after_minutes": 120, "reset_after_hours": 24}}
    accts = {"bybit_1": {"account_class": "paper", "paper_role": "testing"}}
    monkeypatch.setattr(tp, "account_class", lambda a, accounts=None: tp.TESTING_PAPER)
    for text in ("🚨 NAKED POSITION — open trade has no valid SL/TP\nbybit_1", "⚠️ MONITOR BLIND — open position has no live dynamic exit\nbybit_1",
                 "🚩🚩 ORPHAN TRADE CREATED — needs reconciliation\nbybit_1"):
        assert tp.paper_alert_route("unclassified", text, "system", policy=pol, accounts=accts, directory=tmp_path) == tp.PAPER_ALERT_SEND
    other = "🚨 ALL accounts failed to dispatch\n  • bybit_1: exchange_rejected"
    assert tp.paper_alert_route("unclassified", other, "system", policy=pol, accounts=accts, directory=tmp_path) == tp.PAPER_ALERT_MANAGER
