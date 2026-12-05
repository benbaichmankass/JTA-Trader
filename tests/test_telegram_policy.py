"""TELEGRAM-TRIM (operator 2026-11-04): the one Telegram delivery policy.

Pins: (A) recurring posts are off and no alert kind can be listed as recurring;
(B) the trades channel carries ONE ping per order-package event, classed from
config/accounts.yaml fields (real money + mirror note; paper-portfolio only for
legs real money does not trade; testing paper never); (C) every suppressed
message is recorded; (D) testing-paper rejections are ledger-only. Everything
fails OPEN.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from src.runtime import telegram_channels
from src.runtime import telegram_policy as tp

REPO = Path(__file__).resolve().parents[1]

ACCTS = {
    "rm": {"account_class": "real_money", "strategies": ["leg_a", "proxy_leg"]},
    "rm_mirror": {"account_class": "paper", "paper_role": "portfolio",
                  "strategies": ["leg_a", "underlying_leg", "paper_only_leg"]},
    "test_paper": {"account_class": "paper", "strategies": ["leg_a"]},
    "prop1": {"account_class": "prop", "type": "prop", "strategies": ["leg_p"]},
}


@pytest.fixture
def pairs(monkeypatch):
    monkeypatch.setattr(tp, "_mirror_pairs", lambda: {"rm_mirror": "rm"})
    monkeypatch.setattr(tp, "_proxy_underlying",
                        lambda: {"rm_mirror": {"proxy_leg": "underlying_leg"}})


def _pol():
    return tp.load_policy()


# ── the committed policy file ─────────────────────────────────────────────

def test_policy_file_loads_and_names_the_recurring_posts():
    pol = _pol()
    assert set(pol["recurring_off"]) == {
        "system_health", "trades_snapshot", "hourly_report", "daily_heartbeat", "manager_update",
        "pr_merged", "prop_monitor"}
    assert pol["trades"]["testing_paper"] == "suppress"
    assert pol["trades"]["real_money"] == "send" and pol["trades"]["prop"] == "send"
    assert pol["trades"]["unknown_account"] == "send"
    assert pol["rejections"]["testing_paper"] == "ledger_only"


def test_recurring_kinds_are_known_kinds_and_never_alerts():
    raw = yaml.safe_load((REPO / "config/telegram_policy.yaml").read_text())
    for k in raw["recurring_off"]:
        assert k in telegram_channels.EVENT_CHANNEL, k
        assert k not in telegram_channels.UNMUTABLE, k


def test_an_alert_listed_as_recurring_voids_the_list(tmp_path):
    p = tmp_path / "pol.yaml"
    p.write_text("recurring_off: [system_health, alert]\n")
    assert tp.load_policy(p)["recurring_off"] == []


def test_unreadable_policy_sends_everything(tmp_path):
    pol = tp.load_policy(tmp_path / "missing.yaml")
    assert pol == {}
    assert not tp.recurring_off("system_health", pol)
    d = tp.trade_decision("trade-open", account="test_paper", strategy="leg_a", policy=pol,
                          accounts=ACCTS)
    assert d.send


def test_policy_carries_the_operator_quote():
    text = (REPO / "config/telegram_policy.yaml").read_text()
    assert "For each trade package I should get one update" in text
    assert "Gates this adds or changes" in text


# ── account classification: fields, never names ───────────────────────────

def test_account_class_from_fields():
    assert tp.account_class("rm", ACCTS) == tp.REAL_MONEY
    assert tp.account_class("rm_mirror", ACCTS) == tp.PAPER_PORTFOLIO
    assert tp.account_class("test_paper", ACCTS) == tp.TESTING_PAPER
    assert tp.account_class("prop1", ACCTS) == tp.PROP
    assert tp.account_class("nope", ACCTS) == tp.UNKNOWN
    assert tp.account_class(None, ACCTS) == tp.UNKNOWN


def test_live_accounts_yaml_classes():
    """Over every account in config/accounts.yaml: the class is derived from
    account_class / paper_role, and each testing-paper account is paper with no
    portfolio role."""
    accts = yaml.safe_load((REPO / "config/accounts.yaml").read_text())["accounts"]
    for name, cfg in accts.items():
        cls = tp.account_class(name)
        ac = cfg.get("account_class")
        if ac == "real_money":
            assert cls == tp.REAL_MONEY, name
        elif ac == "prop":
            assert cls == tp.PROP, name
        elif cfg.get("paper_role") == "portfolio":
            assert cls == tp.PAPER_PORTFOLIO, name
        else:
            assert cls == tp.TESTING_PAPER, name


# ── B. trades decisions ─────────────────────────────────────────────────────

def test_testing_paper_is_suppressed(pairs):
    d = tp.trade_decision("trade-open", account="test_paper", strategy="leg_a",
                          policy=_pol(), accounts=ACCTS)
    assert not d.send and d.reason == "testing_paper_suppressed"


def test_real_money_sends_with_mirror_note(pairs):
    d = tp.trade_decision("trade-open", account="rm", strategy="leg_a", package_id="p1",
                          policy=_pol(), accounts=ACCTS)
    assert d.send and d.note == "real money + mirror (rm_mirror)"


def test_real_money_proxy_leg_notes_the_mirror_underlying(pairs):
    d = tp.trade_decision("trade-open", account="rm", strategy="proxy_leg",
                          policy=_pol(), accounts=ACCTS)
    assert d.send and d.note == "real money + mirror (rm_mirror)"


def test_portfolio_leg_also_on_real_money_is_covered(pairs):
    for leg in ("leg_a", "underlying_leg"):   # direct, and the proxy's underlying
        d = tp.trade_decision("trade-close", account="rm_mirror", strategy=leg,
                              policy=_pol(), accounts=ACCTS)
        assert not d.send and d.reason == "covered_by_real_money_ping", leg


def test_portfolio_only_leg_sends_once(pairs):
    d = tp.trade_decision("trade-open", account="rm_mirror", strategy="paper_only_leg",
                          policy=_pol(), accounts=ACCTS)
    assert d.send and d.note.startswith("paper portfolio only")


def test_prop_sends_as_live(pairs):
    assert tp.trade_decision("trade-open", account="prop1", strategy="leg_p",
                             policy=_pol(), accounts=ACCTS).send


def test_unknown_account_sends(pairs):
    assert tp.trade_decision("trade-update", account="desk-intake", strategy="x",
                             policy=_pol(), accounts=ACCTS).send


def test_high_priority_flag_bypasses_the_filter(pairs):
    d = tp.trade_decision("trade-close", account="rm", strategy="orphan_adopt",
                          priority="high", policy=_pol(), accounts=ACCTS)
    assert d.send and d.reason == "priority_bypass"


def test_one_ping_per_package_event_across_paths_and_accounts(pairs, monkeypatch):
    monkeypatch.setattr(tp, "_accounts", lambda path=None: ACCTS)
    kw = dict(strategy="leg_p", package_id="pkg-1", now=1000.0)
    # journal-observer path + enqueue path, two prop accounts' worth
    a = tp.should_send_trade("trade_opened", "x", account="prop1", **kw)
    b = tp.should_send_trade("trade-open", "x", account="prop1", **kw)
    assert a.send and not b.send and b.reason == "duplicate_package_event"
    # a different event on the same package is its own ping
    assert tp.should_send_trade("trade-close", "x", account="prop1", **kw).send


def test_update_bursts_bucket(pairs, monkeypatch):
    monkeypatch.setattr(tp, "_accounts", lambda path=None: ACCTS)
    kw = dict(account="rm", strategy="leg_a", package_id="pkg-2")
    assert tp.should_send_trade("trade-update", "x", now=0.0, **kw).send
    assert not tp.should_send_trade("trade-update", "x", now=60.0, **kw).send
    assert tp.should_send_trade("trade-update", "x", now=11 * 60.0, **kw).send


def test_suppressed_trade_is_recorded(pairs, monkeypatch, tmp_path):
    monkeypatch.setattr(tp, "_accounts", lambda path=None: ACCTS)
    d = tp.should_send_trade("trade-open", "🟢 OPEN body", account="test_paper",
                             strategy="leg_a", symbol="BTCUSDT", package_id="pkg-3")
    assert not d.send
    rows = [json.loads(x) for x in tp.suppressed_log_path().read_text().splitlines()]
    assert rows[-1]["delivered"] == "suppressed_by_policy"
    assert rows[-1]["account"] == "test_paper" and rows[-1]["package_id"] == "pkg-3"
    assert rows[-1]["account_class"] == tp.TESTING_PAPER


def test_claim_store_failure_sends(tmp_path):
    blocker = tmp_path / "f"
    blocker.write_text("not a dir")
    assert tp.claim("k", directory=blocker / "sub")


# ── D. rejections ──────────────────────────────────────────────────────────

def test_rejection_ledger_only_for_testing_paper_only():
    pol = _pol()
    assert tp.rejection_ledger_only("test_paper", accounts=ACCTS, policy=pol)
    for a in ("rm", "rm_mirror", "prop1", "unknown"):
        assert not tp.rejection_ledger_only(a, accounts=ACCTS, policy=pol), a


# ── wiring: the chokepoints consult the policy ─────────────────────────────

def test_channels_send_records_recurring_instead_of_sending(monkeypatch):
    sent = []
    monkeypatch.setattr("src.runtime.notify.send_telegram_direct", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(telegram_channels, "route_for",
                        lambda kind: (telegram_channels.SYSTEM, type("R", (), {
                            "token": "t", "chat_id": "c", "deliverable": True,
                            "describe": lambda self: "R"})()))
    assert telegram_channels.send("system_health", "hourly health") is False
    assert sent == []
    rows = [json.loads(x) for x in tp.suppressed_log_path().read_text().splitlines()]
    assert rows[-1]["kind"] == "system_health" and rows[-1]["reason"] == "recurring_off"
    # an alert still goes
    assert telegram_channels.send("alert", "boom") is True and len(sent) == 1


def test_execution_failure_on_testing_paper_is_ledger_only(monkeypatch, tmp_path):
    from src.runtime import execution_diagnostics as ed

    monkeypatch.setattr(ed, "PENDING_PINGS_DIR", tmp_path / "pp")
    monkeypatch.setattr(ed, "OPERATOR_ALERTS_LOG", tmp_path / "oa.jsonl")
    monkeypatch.setattr(tp, "_accounts", lambda path=None: ACCTS)
    assert ed.enqueue_execution_failure(account="test_paper", strategy="s", symbol="X",
                                        side="buy", qty=1, reason="venue said no") is None
    assert not (tmp_path / "pp").exists() or not list((tmp_path / "pp").iterdir())
    row = json.loads((tmp_path / "oa.jsonl").read_text().splitlines()[-1])
    assert row["route"] == "ledger_only" and row["account"] == "test_paper"
    led = json.loads(tp.suppressed_log_path().read_text().splitlines()[-1])
    assert led["kind"] == "execution_alert" and led["delivered"] == "suppressed_by_policy"
    assert led["reason"] == "rejection_testing_paper_ledger_only" and led["account"] == "test_paper"
    assert ed.enqueue_execution_failure(account="rm", strategy="s", symbol="X",
                                        side="buy", qty=1, reason="venue said no") is not None


def test_trade_open_enqueue_honours_policy(monkeypatch, tmp_path, pairs):
    from src.runtime import execution_diagnostics as ed

    monkeypatch.setattr(ed, "PENDING_PINGS_DIR", tmp_path / "pp")
    monkeypatch.setattr(tp, "_accounts", lambda path=None: ACCTS)
    assert ed.enqueue_trade_open(account="test_paper", strategy="leg_a", symbol="X",
                                 side="long", qty=1, package_id="pk") is None
    p = ed.enqueue_trade_open(account="rm", strategy="leg_a", symbol="X", side="long",
                              qty=1, package_id="pk")
    assert p is not None and "real money + mirror (rm_mirror)" in json.loads(p.read_text())["body"]
    # the mirror's own open of the same leg is covered by the real-money ping
    assert ed.enqueue_trade_open(account="rm_mirror", strategy="leg_a", symbol="X",
                                 side="long", qty=1, package_id="pk") is None


def test_producers_pass_the_package_id():
    """Every lifecycle producer that has a package in scope passes it — without
    it the dedupe falls back to a time bucket."""
    ex = (REPO / "src/units/accounts/execute.py").read_text()
    i = ex.index("enqueue_trade_open(\n")
    assert "package_id=pkg_id" in ex[i:i + 1200]
    om = (REPO / "src/runtime/order_monitor.py").read_text()
    assert om.count("package_id=pkg_id") >= 2
    db = (REPO / "src/units/db/database.py").read_text()
    assert db.count('"order_package_id": row["order_package_id"]') == 3


def test_health_snapshot_workflow_pings_only_off_green():
    wf = (REPO / ".github/workflows/health-snapshot.yml").read_text()
    assert "steps.status.outputs.level != 'ok'" in wf


def test_dry_run_report_covers_every_sender_and_marks_recurring_off():
    from scripts.ops import telegram_policy_report as rep

    table = rep.sender_table(tp.load_policy())
    for path, kinds in telegram_channels.SENDERS.items():
        for k in kinds:
            assert any(r.startswith(f"{path} | {k} |") for r in table), (path, k)
    assert all("OFF" in r for r in table if r.split(" | ")[1] in tp.load_policy()["recurring_off"])
    assert not any("OFF" in r for r in table if r.split(" | ")[1] in telegram_channels.UNMUTABLE)


def test_suppressed_rows_land_in_the_alert_ledger_and_never_wake_the_manager():
    """ALERT-LEDGER-TO-MANAGER fold: one event log, delivered=suppressed_by_policy."""
    from src.runtime import alerts_ledger

    assert tp.record_suppressed("system_health", "hourly health", reason="recurring_off")
    tp.record_suppressed("trade-open", "x", reason="testing_paper_suppressed", account="a",
                         package_id="p", priority_hint=None)
    res = alerts_ledger.read()
    rows = res["rows"]
    assert {r["delivered"] for r in rows} == {"suppressed_by_policy"}
    assert {r["channel"] for r in rows} == {"system", "trades"}
    assert rows[-1]["account"] == "a" and rows[-1]["package_id"] == "p"
    assert not any(alerts_ledger.wakes_manager(r) for r in rows)
    # muting is operator-only (2026-11-10): a suppressed high-priority system kind still wakes
    assert alerts_ledger.wakes_manager(alerts_ledger.build_row(
        "alert", "system", "x", delivered="suppressed_by_policy"))
    assert alerts_ledger.wakes_manager(alerts_ledger.build_row("alert", "system", "x", delivered="telegram_ok"))


def test_high_priority_flag_on_testing_paper_is_recorded_not_sent(pairs):
    """TELEGRAM-TRIM 2026-11-10: the priority bypass never lets a testing-paper trade update through
    (alert ledger 2026-11-09T14:41Z: a not-applied directed close on alpaca_paper reached Telegram)."""
    d = tp.trade_decision("trade-update", account="test_paper", strategy="leg_a",
                          priority="high", policy=_pol(), accounts=ACCTS)
    assert not d.send and d.reason == "testing_paper_suppressed"
    for acct in ("rm", "prop1"):
        assert tp.trade_decision("trade-update", account=acct, strategy="leg_a", priority="high",
                                 policy=_pol(), accounts=ACCTS).reason == "priority_bypass"


# ── TELEGRAM-TRIM phase 3 (operator popups 2026-11-10 "Keep b, trim c" / "Only me; you if unfixed") ──

def test_the_digest_drops_paper_soak_messages_but_keeps_events_and_non_paper_soaks():
    msgs = ["🧪 1 soak(s) changed state:\n• SOAK-stage1-test_paper-leg_a → passed clean",
            "🧪 Soaks at deploy: 2 passed · 0 mechanical_fail",
            "🧪 1 soak(s) changed state:\n• SOAK-rm-leg_a → mechanical_fail",
            "❓ new operator decision: X", "📋 ranked summary"]
    out = tp.digest_event_lines(msgs, policy=_pol(), accounts=ACCTS)
    assert out == ["🧪 1 soak(s) changed state:\n• SOAK-rm-leg_a → mechanical_fail", "❓ new operator decision: X"]


def _route(text, *, kind="alert", channel="system", now=0.0, d=None):
    return tp.paper_alert_route(kind, text, channel, now=now, policy=_pol(), accounts=ACCTS, directory=d)


def test_a_paper_only_alert_goes_to_the_manager_then_escalates_once_if_still_firing(tmp_path):
    a = "🟡 [WARN] test_paper has lost money on 4 consecutive trading days, totalling $44,033.99"
    b = "🟡 [WARN] test_paper has lost money on 5 consecutive trading days, totalling $1,200.00"   # same alert
    after = _pol()["paper_alerts"]["escalate_after_minutes"] * 60
    assert _route(a, now=0, d=tmp_path) == tp.PAPER_ALERT_MANAGER
    assert _route(b, now=after - 60, d=tmp_path) == tp.PAPER_ALERT_MANAGER       # the manager's window
    assert _route(b, now=after + 1, d=tmp_path) == tp.PAPER_ALERT_ESCALATE       # still firing: ONE flag
    assert _route(b, now=after + 600, d=tmp_path) == tp.PAPER_ALERT_MANAGER      # never a second flag
    quiet = after + 600 + _pol()["paper_alerts"]["reset_after_hours"] * 3600 + 1
    assert _route(a, now=quiet, d=tmp_path) == tp.PAPER_ALERT_MANAGER            # a fresh episode after quiet


@pytest.mark.parametrize("text,kind,channel", [
    ("🔴 [ERROR] rm order failed", "alert", "system"),                          # real money
    ("🔴 [ERROR] rm_mirror order failed", "alert", "system"),                   # portfolio mirror keeps pinging
    ("🔴 [ERROR] prop1 stop missing", "alert", "system"),                       # prop
    ("🔴 [ERROR] test_paper and rm diverge", "alert", "system"),                # mixed: over-send
    ("🔴 [ERROR] the trainer is unreachable", "alert", "system"),               # no account named
    ("🔴 [ERROR] test_paper order failed", "trade_opened", "trades"),           # trades channel has its own filter
    ("🔴 [ERROR] test_paper needs you", "decision", "system"),                  # an operator ask
    ("test_paper: weekly note, no alert marker", "alert", "system"),             # not an alert
])
def test_everything_but_a_paper_only_alert_is_sent_as_before(tmp_path, text, kind, channel):
    assert _route(text, kind=kind, channel=channel, d=tmp_path) == tp.PAPER_ALERT_SEND


def test_the_route_fails_open_and_honours_route_send(tmp_path, monkeypatch):
    pol = {**_pol(), "paper_alerts": {"route": "send"}}
    assert tp.paper_alert_route("alert", "🔴 test_paper x", "system", policy=pol, accounts=ACCTS,
                                directory=tmp_path) == tp.PAPER_ALERT_SEND
    monkeypatch.setattr(tp, "load_policy", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bad yaml")))
    assert tp.paper_alert_route("alert", "🔴 test_paper x", "system", accounts=ACCTS,
                                directory=tmp_path) == tp.PAPER_ALERT_SEND


def test_notify_records_a_paper_alert_for_the_manager_and_returns_handled(monkeypatch):
    from src.runtime import notify
    sent, recorded = [], []
    monkeypatch.setattr(notify, "_send_telegram_direct", lambda m, **k: sent.append(m) or True)
    monkeypatch.setattr(notify, "_ledger_record", lambda *a, **k: None)
    monkeypatch.setattr(tp, "paper_alert_route", lambda *a, **k: tp.PAPER_ALERT_MANAGER)
    monkeypatch.setattr(tp, "record_suppressed", lambda kind, text, **k: recorded.append((kind, k)) or True)
    assert notify.send_telegram_direct("🔴 test_paper x", kind="alert", channel="system") is True   # handled
    assert sent == [] and recorded[0][1]["priority"] == "high" and recorded[0][1]["reason"] == "paper_alert_to_manager"
    monkeypatch.setattr(tp, "paper_alert_route", lambda *a, **k: tp.PAPER_ALERT_ESCALATE)
    assert notify.send_telegram_direct("🔴 test_paper x", kind="alert", channel="system") is True
    assert sent and sent[0].startswith("🚩 STILL FAILING") and sent[0].endswith("🔴 test_paper x")


def test_a_suppressed_paper_alert_wakes_the_manager():
    from src.runtime import alerts_ledger
    assert alerts_ledger.wakes_manager({"channel": "system", "kind": "unclassified", "priority": "high",
                                        "delivered": "suppressed_by_policy"})


# ── F. ledger-only by message shape (ALERT-ROUTING-TRIAGE) ────────────────────

def _lo(kind, text, **kw):
    return tp.ledger_only_reason(kind, text, "manager", policy=_pol(), **kw)


def test_ledger_only_rules_are_in_the_committed_policy():
    names = {r["name"] for r in _pol()["ledger_only"]}
    assert {"digest_no_operator_ask", "ops_ok_receipt", "research_queue_health", "clean_restart",
            "paper_trade_updated", "paper_losing_streak", "paper_trail_stop_unconfirmed"} <= names
    # the hold-merge alarm is a ledger row for the manager (operator 2026-12-04 ~13:22Z reversed the 12-02 "not ruled here" call)
    assert _lo("unclassified", "🔔 #26973 (x) merged with no recorded approval: tier 2 PR declared landing: \"hold\"") == "ledger_only:hold_merge_alarm"


def test_digest_with_an_operator_ask_still_sends_and_one_without_is_ledger_only():
    assert _lo("unclassified", "🆕 2026-11-18T00Z — new since last check (1):\n🧱 1 new blocker-watch finding(s)") \
        == "ledger_only:digest_no_operator_ask"
    assert _lo("unclassified", "🆕 2026-11-18T01Z — new since last check (1):\n❓ 1 checklist row(s) waiting on you") is None


def test_ops_ok_receipts_are_ledger_only_failures_send():
    assert _lo("unclassified", "ℹ️ ⚙️ OPS cancel-ib-order · ok (dry-run preview) · tier 2") == "ledger_only:ops_ok_receipt"
    assert _lo("unclassified", "· ⚙️ OPS vm-cpu-sample · ok · tier 1") == "ledger_only:ops_ok_receipt"
    assert _lo("unclassified", "🚨 URGENT ⚙️ OPS mark-entry-unfilled · FAILED (exit 1) · tier 2") is None
    assert _lo("unclassified", "🔔 ⚙️ OPS verify-account-mode · FAILED (exit 1) · tier 2") is None


def test_research_queue_health_is_ledger_only():
    assert _lo("unclassified", "🔔 research-queue health: H1-AUTHOR runnable units 3 < 52") == "ledger_only:research_queue_health"


def test_clean_restart_is_ledger_only_a_restart_with_problems_sends():
    clean = "✅ Trader restarted — all live trades accounted for: 19/19 broker positions tracked"
    assert tp.ledger_only_reason("restart", clean, "system", policy=_pol()) == "ledger_only:clean_restart"
    assert tp.ledger_only_reason("restart", "<b>❌ Trader restarted — 2 problem(s) need attention</b>", "system",
                                 policy=_pol()) is None
    # the rule names kind restart explicitly; any other kind is never silenced by it
    assert tp.ledger_only_reason("alert", clean, "system", policy=_pol()) is None


def test_real_money_only_rules(pairs):
    upd = "<b>✏️ TRADE UPDATED — SOLUSDT</b>\nAccount: {acct} | Strategy: x"
    # real money + prop send; paper / portfolio mirror only is ledger-only; no account named sends (fail-open)
    assert _lo("unclassified", upd.format(acct="bybit_2")) is None
    assert _lo("unclassified", upd.format(acct="breakout_2")) is None
    assert _lo("unclassified", upd.format(acct="bybit_1")) == "ledger_only:paper_trade_updated"
    assert _lo("unclassified", upd.format(acct="bybit_portfolio")) == "ledger_only:paper_trade_updated"
    assert _lo("unclassified", upd.format(acct="")) is None
    warn = "🟡 [WARN] {a} has lost money on 5 consecutive trading days (2026-11-13 → 2026-11-20)"
    assert _lo("unclassified", warn.format(a="alpaca_paper")) == "ledger_only:paper_losing_streak"
    assert _lo("unclassified", warn.format(a="bybit_2")) is None
    assert _lo("unclassified", "🟢 [OK] bybit_1 is no longer on a losing streak: x") == "ledger_only:paper_losing_streak"
    trail = "⚠️ Alpaca trail stop NOT confirmed at the venue — {a} SLV short qty=2.0"
    assert _lo("unclassified", trail.format(a="alpaca_portfolio")) == "ledger_only:paper_trail_stop_unconfirmed"
    assert _lo("unclassified", trail.format(a="alpaca_live")) is None


def test_ledger_only_fails_open():
    assert tp.ledger_only_reason("unclassified", "anything", policy={}) is None
    assert tp.ledger_only_reason("unclassified", "x", policy={"ledger_only": [{"name": "bad", "regex": "("}]}) is None
    assert tp.ledger_only_reason("unclassified", "x", policy={"ledger_only": ["not a mapping", {"startswith": "x"}]}) is None
    # never-list kinds are not matched unless a rule names the kind
    r = {"name": "n", "startswith": "boom"}
    assert tp.ledger_only_reason("alert", "boom", policy={"ledger_only": [r]}) is None
    assert tp.ledger_only_reason("unclassified", "boom", policy={"ledger_only": [r]}) == "ledger_only:n"


def test_send_telegram_direct_records_a_ledger_only_message_instead_of_sending(monkeypatch):
    from src.runtime import notify

    sent = []
    monkeypatch.setattr(notify, "_send_telegram_direct", lambda *a, **k: sent.append(a) or True)
    assert notify.send_telegram_direct("🔔 research-queue health: H1-REFILL runnable units 3 < 52") is True
    assert sent == []
    rows = [json.loads(x) for x in tp.suppressed_log_path().read_text().splitlines()]
    assert rows[-1]["reason"] == "ledger_only:research_queue_health"
    assert notify.send_telegram_direct("🚨 an alert that must send") is True and len(sent) == 1


# ── DEPLOY-WINDOW + RECOVERY PAIRING (operator 2026-12-04 via Manager 2026-12-04a, "(b) + (c)") ──────────────────

WEDGE = "[WARN] ict-web-api wedge detected (05:44:03 UTC)\nHealth endpoint not responding."
RECOVERED = "[OK] ict-web-api recovered (05:46:05 UTC)\nHealth endpoint responding again."
WRITEBACK = "prop-executor velotrade_1: 3 alert(s)\nwrite-back failed for account_status: TimeoutError"


def _pol():
    return tp.load_policy(REPO / "config" / "telegram_policy.yaml")


def _marker(tmp_path, age_s):
    import time

    f = tmp_path / "deploy_restart_window.json"
    f.write_text(json.dumps({"at": time.time() - age_s, "unit": "ict-web-api.service"}))
    return f


def test_in_deploy_window(tmp_path):
    assert tp.in_deploy_window(150, path=_marker(tmp_path, 20))
    assert not tp.in_deploy_window(150, path=_marker(tmp_path, 400))
    assert not tp.in_deploy_window(150, path=tmp_path / "absent.json")        # no marker: not a deploy
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert not tp.in_deploy_window(150, path=bad)


def test_wedge_and_writeback_are_record_only_inside_a_deploy_window_only(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(_marker(tmp_path, 20)))
    assert tp.ledger_only_reason("unclassified", WEDGE, policy=pol, directory=d) == "ledger_only:web_api_wedge_in_deploy"
    assert tp.ledger_only_reason("unclassified", WRITEBACK, policy=pol, directory=d) == "ledger_only:prop_writeback_failed_in_deploy"
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(_marker(tmp_path, 400)))   # outside a deploy: pages
    assert tp.ledger_only_reason("unclassified", WEDGE, policy=pol, directory=d) is None
    # outside a deploy the write-back failure is HELD (recorded, escalated only if it keeps firing), no longer paged at once
    assert tp.ledger_only_reason("unclassified", WRITEBACK, policy=pol, directory=d) == "ledger_only:prop_writeback_failed_held"


def test_recovery_follows_its_failure(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    # failure recorded in a deploy window -> its recovery is recorded too
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(_marker(tmp_path, 20)))
    assert tp.ledger_only_reason("unclassified", WEDGE, policy=pol, directory=d)
    assert tp.ledger_only_reason("unclassified", RECOVERED, policy=pol, directory=d)
    # failure PUSHED (no deploy) -> its recovery is pushed once, then the pairing is spent
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(tmp_path / "absent.json"))
    assert tp.ledger_only_reason("unclassified", WEDGE, policy=pol, directory=d) is None
    assert tp.ledger_only_reason("unclassified", RECOVERED, policy=pol, directory=d) is None
    assert tp.ledger_only_reason("unclassified", RECOVERED, policy=pol, directory=d) == "ledger_only:recovery_unpaired:web_api_wedge"


def test_unpaired_recovery_stays_record_only_and_pairing_fails_open(tmp_path):
    pol, d = _pol(), tmp_path / "claims"
    assert tp.ledger_only_reason("unclassified", "[OK] Something else recovered", policy=pol, directory=d) == "ledger_only:recovery_ok"
    bad = dict(pol, recovery_pairs=[{"name": "x", "failure_contains": "f", "recovery_contains": "r"}])
    (d / "pushed_failures").mkdir(parents=True)
    (d / "pushed_failures" / "x.json").write_text("{not json")
    assert tp.ledger_only_reason("unclassified", "r happened", policy=bad, directory=d) is None


def test_paper_trade_action_ask_is_record_only_real_money_still_asks():
    ask = "🔔 Trade action needs you: avax_pullback_2h (avax_pullback_2h)\n➡️ CLOSE the position\nAccounts: {accts}\nEV vs hold: +0.030R (ev_positive, anecdotal)"
    for paper in ("bybit_1", "alpaca_paper", "ib_paper", "bybit_portfolio", "bybit_1, bybit_portfolio"):
        assert _lo("unclassified", ask.format(accts=paper)) == "ledger_only:paper_trade_action_ask", paper
    for real in ("bybit_2", "breakout_2", "bybit_2, bybit_portfolio", "alpaca_live"):
        assert _lo("unclassified", ask.format(accts=real)) is None, real
    assert _lo("unclassified", ask.format(accts="-")) is None   # no account named: send (fail-open)
    # the decision-ask for an operator no button can carry is a different message and still sends for paper
    assert _lo("unclassified", "🔔 Trade decision needs you: x (x)\nAccounts: bybit_1") is None


# ── HOLD THEN ESCALATE (TELEGRAM-OPERATOR-PINGS-FIX) ──────────────────────────────────────────────────────

PROP_WB = '• [prop-executor] velotrade_1: 3 alert(s), exit 0. First: {"alert": "write-back failed for account_status: TimeoutError: timed out"}'


def _at(monkeypatch, t):
    import time as _time
    monkeypatch.setattr(_time, "time", lambda: t)


def test_a_held_failure_is_recorded_then_sent_once_if_it_keeps_firing(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(tmp_path / "absent.json"))
    t0 = 1_000_000.0
    for dt, want in [(0, "ledger_only:prop_writeback_failed_held"), (30 * 60, "ledger_only:prop_writeback_failed_held"),
                     (119 * 60, "ledger_only:prop_writeback_failed_held"), (121 * 60, None),      # past 120 min: sent ONCE
                     (125 * 60, "ledger_only:prop_writeback_failed_held"), (200 * 60, "ledger_only:prop_writeback_failed_held")]:
        _at(monkeypatch, t0 + dt)
        assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d) == want, dt


def test_a_held_failure_that_stops_firing_starts_a_new_episode(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(tmp_path / "absent.json"))
    _at(monkeypatch, 1_000_000.0)
    assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d)
    _at(monkeypatch, 1_000_000.0 + 4 * 3600)           # silent for > reset_after_hours (3 h): a fresh episode, held again
    assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d) == "ledger_only:prop_writeback_failed_held"
    _at(monkeypatch, 1_000_000.0 + 4 * 3600 + 60)
    assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d) == "ledger_only:prop_writeback_failed_held"


def test_two_accounts_have_separate_hold_clocks(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    monkeypatch.setenv("DEPLOY_RESTART_WINDOW_FILE", str(tmp_path / "absent.json"))
    other = PROP_WB.replace("velotrade_1", "tradeify_1")
    _at(monkeypatch, 1_000_000.0)
    assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d)
    _at(monkeypatch, 1_000_000.0 + 121 * 60)
    assert tp.ledger_only_reason("unclassified", other, policy=pol, directory=d) == "ledger_only:prop_writeback_failed_held"   # its own first sighting
    assert tp.ledger_only_reason("unclassified", PROP_WB, policy=pol, directory=d) is None                                     # the old one escalates


def test_a_recovery_clears_the_hold_clock(tmp_path):
    pol, d = _pol(), tmp_path / "claims"
    rule = {"name": "r", "escalate_after_min": 10, "pair": "pp"}
    pol = dict(pol, ledger_only=[rule], recovery_pairs=[{"name": "pp", "failure_contains": "down", "recovery_contains": "up"}])
    assert tp._hold_then_escalate(rule, None, "feed down", now=0.0, directory=d) is False
    assert tp.ledger_only_reason("unclassified", "feed up", policy=pol, directory=d) == "ledger_only:recovery_unpaired:pp"
    assert not list((d / "holds").glob("r__*.json"))
    assert tp._hold_then_escalate(rule, None, "feed down", now=3600.0, directory=d) is False   # a new episode, not 60 min in


def test_hold_fails_open_when_the_store_is_unwritable(tmp_path):
    f = tmp_path / "claims"
    f.write_text("a file, not a directory")
    assert tp._hold_then_escalate({"name": "r", "escalate_after_min": 10}, None, "x", now=0.0, directory=f) is True


def test_expected_ops_receipts_are_ledger_only_but_failures_still_send(tmp_path):
    pol, d = _pol(), tmp_path / "claims"
    ok = "[ACTION] Autoheal dispatched: systemctl restart ict-trader-live.service (2026-12-04 00:10:09 UTC)\nTrigger: heartbeat stale 7m"
    assert tp.ledger_only_reason("unclassified", ok, policy=pol, directory=d) == "ledger_only:autoheal_dispatched_ok"
    for bad in ("[CRITICAL] Autoheal restart FAILED to dispatch (2026-12-04)\nManual intervention required.",
                "[CRITICAL] Autoheal restart returned rc=1 (2026-12-04)"):
        assert tp.ledger_only_reason("unclassified", bad, policy=pol, directory=d) is None
    wsi = "[WARN] systemd unit FAILED: ict-work-store-import.service (Result=timeout, exit=15)."
    assert tp.ledger_only_reason("unclassified", wsi, policy=pol, directory=d) == "ledger_only:work_store_import_failed"
    assert tp.ledger_only_reason("unclassified", "[WARN] systemd unit FAILED: ict-trader-live.service (Result=exit-code)", policy=pol, directory=d) is None


# ── TELEGRAM-NOISE-CUT (operator 2026-12-04): manager-bound classes are ledger-only ─────────────────────────

def test_noise_cut_rules_record_manager_bound_classes_and_still_send_the_rest():
    hold = ('🔔 #31010 (fix(dispatch): x) merged with no recorded approval: tier 2 PR declared landing: "hold" merged '
            "with no human APPROVED review recorded (pr-landing-hold-merge-alarm, run 1)")
    assert _lo("unclassified", hold) == "ledger_only:hold_merge_alarm"
    assert _lo("alert", "live-review DA-1-tighten_sl-x velotrade_1 tighten_sl: still not confirmed at the venue after 30 min "
                        "(fill row 449); the executor keeps retrying") == "ledger_only:live_review_unconfirmed"
    # the 6 h escalation is a different sentence and is sent
    assert _lo("alert", "live-review DA-1-tighten_sl-x velotrade_1 tighten_sl: STILL unconfirmed at the venue after 6 h (x)") is None
    assert _lo("alert", "live-review LR-1 bybit_2 close: venue confirmed -- fill closed") == "ledger_only:live_review_flagged_resolved"
    assert _lo("alert", "live-review LR-1 bybit_2 close: venue apply_failed -- refused") is None
    assert _lo("unclassified", "🟡 [WARN] EXIT-EVAL RESTART GAP NEAR MISS - the gap was 58.3s") == "ledger_only:exit_eval_near_miss"
    assert _lo("unclassified", "🔴 [ALERT] EXIT-EVAL RESTART GAP BREACHED - the trader restarted") is None
    assert _lo("alert", "⚠️ CONFLICTING EXPOSURE: BTCUSDT is held LONG and SHORT at once\nAlert only: nothing is closed or blocked. "
                        "A live review is queued for the package set.") == "ledger_only:conflicting_exposure_review_queued"
    assert _lo("alert", "⚠️ CONFLICTING EXPOSURE: BTCUSDT is held LONG and SHORT at once\nno review") is None
    assert _lo("unclassified", "🔔 🔁 Live↔replay parity (2026-12-03): COULD NOT CHECK 3 of 12") == "ledger_only:parity_could_not_check"


def test_db_integrity_warning_is_held_then_sent_once_and_its_recovery_pairs(tmp_path, monkeypatch):
    pol, d = _pol(), tmp_path / "claims"
    warn = "[WARN] DB integrity: 1 write-path regression(s) in the last 48h\n• INV-2: 1 recent"
    _at(monkeypatch, 1_000_000.0)
    assert tp.ledger_only_reason("unclassified", warn, policy=pol, directory=d) == "ledger_only:db_integrity_held"
    _at(monkeypatch, 1_000_000.0 + 6 * 3600 + 60)
    assert tp.ledger_only_reason("unclassified", warn, policy=pol, directory=d) is None      # still firing 6 h on: sent once
    assert tp.ledger_only_reason("unclassified", warn, policy=pol, directory=d) == "ledger_only:db_integrity_held"


def test_needs_you_titles_carry_the_marker_and_paper_asks_still_record_only():
    from src.runtime import trade_approvals as ta
    assert ta.NEEDS_YOU == "🙋"
    paper = ("🙋🔔 Trade action needs you: avax (avax)\n➡️ CLOSE the position\nAccounts: bybit_1\nEV")
    real = paper.replace("bybit_1", "bybit_2")
    assert _lo("unclassified", paper) == "ledger_only:paper_trade_action_ask"
    assert _lo("unclassified", real) is None


def test_unfilled_expiry_is_not_an_execution_failure_ping():
    ex = "⚠️ Order execution failed\nAccount: bybit_2\nSymbol: QQQ | Side: buy\nReason: {r}"
    assert _lo("execution_alert", ex.format(r="desk proposal DMB-1/T3#real_money: expired_unfilled")) == "ledger_only:unfilled_expiry_not_failure"
    assert _lo("execution_alert", ex.format(r="insufficient margin")) is None


def test_vm_write_receipt_is_log_only_but_the_needs_ok_ask_and_failures_still_ping():
    assert _lo("system_action", "✅🛠 VM action taken: exec: x\njob OPS-1") == "ledger_only:vm_write_receipt"
    assert _lo("unclassified", "🙋🛠 Ops action needs your OK (Tier 2): exec: x") is None
    assert _lo("system_action", "🔴 ops job OPS-1 FAILED: exec") is None


def _lo2(kind, text):
    return tp.ledger_only_reason(kind, text, "system", policy=_pol())


def test_paper_by_design_refusal_and_paper_ghost_are_record_only_real_money_still_pages():
    af = "{p}🚨 ALL accounts failed to dispatch\nStrategy: s | Symbol: SLV | Side: sell\nAccounts attempted: 1 | Trades placed: 0\nFailures:\n  • {a}: {r}"
    for p in ("", "🔔 "):   # the drainer prefixes 🔔
        assert _lo2("unclassified", af.format(p=p, a="alpaca_paper", r="symbol_held_by_ml_entry_leg")) == "ledger_only:paper_all_failed_by_design"
        assert _lo2("unclassified", af.format(p=p, a="bybit_2", r="symbol_held_by_ml_entry_leg")) is None
        assert _lo2("unclassified", af.format(p=p, a="alpaca_paper", r="insufficient margin")) is None
    ps = "[CRITICAL] alpaca_partial_stop_coverage → detected: {a}/TQQQ: position 1050.0 carries a resting stop for only 0.0"
    assert _lo2("unclassified", ps.format(a="alpaca_paper")) == "ledger_only:paper_partial_stop_coverage"
    assert _lo2("unclassified", ps.format(a="alpaca_live")) is None


def test_first_seen_is_per_trade_id_and_resets_when_the_condition_clears(tmp_path):
    def t(n):
        return f"🟡 [WARN] test_paper/TQQQ trade {n}: re-arm refused (flat) — x"

    after = _pol()["paper_alerts"]["escalate_after_minutes"] * 60
    assert _route(t(9035), now=0, d=tmp_path) == tp.PAPER_ALERT_MANAGER
    # a different trade on the same account+kind does NOT inherit 9035's clock
    assert _route(t(10055), now=after + 1, d=tmp_path) == tp.PAPER_ALERT_MANAGER
    # 9035 was quiet for > the quiet window (cleared): a new episode, not an escalation
    assert _route(t(9035), now=after + 1, d=tmp_path) == tp.PAPER_ALERT_MANAGER
    # a genuinely persisting failure (re-fired hourly) still escalates once
    routes = [_route(t(777), now=i * 3600.0, d=tmp_path / "p") for i in range(0, 4)]
    assert routes.count(tp.PAPER_ALERT_ESCALATE) == 1 and routes[0] == tp.PAPER_ALERT_MANAGER


# ── TELEGRAM-DUP-CLOSED (operator 2026-12-05 ~13:00Z): one event, one channel ──────────────────────────────

_RECON = ("🎯 Stop-loss exit detected by reconciler\nAccount: bybit_2\nSymbol: BTCUSDT | Side: long\n"
          "DB trade id: 10432\nPackage: pkg-916a0b1c2d3e4f50\nReason: reconciler\nClassification: sl")


def test_a_reconciler_sl_exit_is_ledger_only_when_its_trade_closed_ping_was_sent(tmp_path, monkeypatch, pairs):
    monkeypatch.setenv("TELEGRAM_POLICY_CLAIMS_DIR", str(tmp_path))
    # nothing announced this close yet: the reconciler message is the only one, it pages
    assert _lo("orphan_reconciliation", _RECON) is None
    # the trades channel SENT the close ping for this package (claims pkg|<id>|close)
    assert tp.claim("pkg|pkg-916a0b1c2d3e4f50|close")
    assert _lo("orphan_reconciliation", _RECON) == "ledger_only:reconciler_exit_covered_by_trade_closed"
    assert _lo("orphan_reconciliation", _RECON.replace("Stop-loss", "Take-profit")) \
        == "ledger_only:reconciler_exit_covered_by_trade_closed"


def test_a_reconciler_exit_for_another_package_or_without_a_package_still_pages(tmp_path, monkeypatch, pairs):
    monkeypatch.setenv("TELEGRAM_POLICY_CLAIMS_DIR", str(tmp_path))
    assert tp.claim("pkg|pkg-aaaaaaaaaaaaaaaa|close")
    assert _lo("orphan_reconciliation", _RECON) is None
    assert _lo("orphan_reconciliation", _RECON.replace("Package: pkg-916a0b1c2d3e4f50", "Package: (unlinked)")) is None
    # an unlinked orphan / platform-reset close is a different message and never matches
    assert _lo("orphan_reconciliation", "🧹 Orphaned trade — no package link\nAccount: bybit_2\nPackage: pkg-aaaaaaaaaaaaaaaa") is None


def test_an_unreadable_claim_store_pages_never_silences(tmp_path, monkeypatch, pairs):
    monkeypatch.setenv("TELEGRAM_POLICY_CLAIMS_DIR", str(tmp_path / "does" / "not" / "exist"))
    assert _lo("orphan_reconciliation", _RECON) is None


def test_the_close_ping_claim_key_is_the_one_should_send_trade_takes(tmp_path, monkeypatch, pairs):
    monkeypatch.setenv("TELEGRAM_POLICY_CLAIMS_DIR", str(tmp_path))
    d = tp.should_send_trade("trade_closed", "CLOSE BTCUSDT LONG [live] PnL -1.9971 · sl", account="rm", strategy="leg_r",
                             symbol="BTCUSDT", package_id="pkg-916a0b1c2d3e4f50", policy=_pol(), accounts=ACCTS)
    assert d.send is True
    assert _lo("orphan_reconciliation", _RECON) == "ledger_only:reconciler_exit_covered_by_trade_closed"


def test_live_review_closed_before_confirm_is_ledger_only_but_other_flags_still_page(pairs):
    done = "live-review LR-20261205T1258Z-pkg-e2784b velotrade_1 tighten_sl: venue closed_before_confirm -- fill row 461 closed at 2026-12-05T13:03Z"
    assert tp.ledger_only_reason("alert", done, "system", policy=_pol()) == "ledger_only:live_review_closed_before_confirm"
    failed = "live-review LR-1 velotrade_1 tighten_sl: venue apply_failed -- amend refused"
    assert tp.ledger_only_reason("alert", failed, "system", policy=_pol()) is None
