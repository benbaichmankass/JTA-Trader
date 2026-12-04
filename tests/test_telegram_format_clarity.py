"""TELEGRAM-FORMAT-CLARITY (operator 2026-12-04): the TRADE UPDATED Action line, VM-action titles, needs-you marker."""
from __future__ import annotations

import pytest

from src.runtime import execution_diagnostics as ed
from src.runtime import ops_actions as ops
from src.runtime import trade_approvals as ta


@pytest.mark.parametrize("side,kind,before,after,want", [
    ("long", "sl", 47700, 50950, "SL tighten 47,700 → 50,950"),
    ("long", "sl", 50950, 47700, "SL loosen 50,950 → 47,700"),
    ("short", "sl", 50950, 47700, "SL tighten 50,950 → 47,700"),
    ("short", "sl", 47700, 50950, "SL loosen 47,700 → 50,950"),
    ("long", "tp", 55200, 53000, "TP tighten 55,200 → 53,000"),
    ("long", "tp", 53000, 55200, "TP loosen 53,000 → 55,200"),
    ("short", "tp", 50000, 52000, "TP tighten 50,000 → 52,000"),
    ("buy", "sl", 100, 101, "SL tighten 100 → 101"),
])
def test_a_level_move_names_tighten_or_loosen_with_before_and_after(side, kind, before, after, want):
    kw = {f"{kind}_before": before, f"{kind}_after": after}
    assert ed.trade_update_action([f"{kind.upper()} → {after:g}"], side=side, **kw) == want


def test_unknown_side_or_before_is_a_move_never_a_guess():
    assert ed.trade_update_action(["SL → 50950 (x)"]) == "SL move → 50,950"
    assert ed.trade_update_action(["SL → 50950"], sl_before=47700) == "SL move 47,700 → 50,950"
    assert ed.trade_update_action(["SL → 5"], side="long", sl_before=5) == "SL move → 5"


def test_close_partial_close_and_non_moves():
    assert ed.trade_update_action(["close (live_review_mandate)", "mandate x"]) == "Close"
    assert ed.trade_update_action(["Partial close 50% (filled 1)", "New size 1"]) == "Partial close"
    assert ed.trade_update_action(["⚠️ live-review amend NOT applied: refused"]) is None
    assert ed.trade_update_action(["whatever"], action="Close") == "Close"
    assert ed.trade_update_action(["SL → 9", "TP → 11"], side="long", sl_before=8, tp_before=12) == \
        "SL tighten 8 → 9 · TP tighten 12 → 11"


def test_trade_update_body_puts_the_action_line_directly_above_source(tmp_path, monkeypatch):
    sent = {}
    monkeypatch.setattr(ed, "_enqueue_html_ping", lambda body, **kw: sent.update(body=body, kw=kw))
    ed.enqueue_trade_update(symbol="SLV", account="bybit_2", strategy="ml_entry", changes=["SL → 50950"],
                            source="rule: strategy monitor (ml_entry)", side="long", sl_before=47700, sl_after=50950)
    import re
    lines = [ln for ln in re.sub(r"<[^>]+>", "", sent["body"]).splitlines() if ln.startswith(("Account", "Strategy", "Action", "Source"))]
    assert lines == ["Account: bybit_2", "Strategy: ml_entry", "Action: SL tighten 47,700 → 50,950",
                     "Source: rule: strategy monitor (ml_entry)"]
    assert "SL tighten 47,700 → 50,950" in sent["kw"]["digest"]


def test_no_action_line_when_the_change_is_not_a_move(monkeypatch):
    sent = {}
    monkeypatch.setattr(ed, "_enqueue_html_ping", lambda body, **kw: sent.update(body=body))
    ed.enqueue_trade_update(symbol="X", changes=["⚠️ something"], source="s")
    assert "Action:" not in sent["body"]


def test_ops_headline_says_what_the_action_is():
    h = ta.ops_headline("exec", {"cmd": "set -e\nrm -rf x"}, "VM-OVERLAY-FIELD-LEVEL migration job A (PRE/PLAN/APPLY). Reduces overlays.")
    assert h.startswith("exec: VM-OVERLAY-FIELD-LEVEL migration job A") and "Reduces" not in h and len(h) <= 90
    assert ta.ops_headline("set-env", {"key": "RISK", "env_file": ".env"}, "x") == "set-env RISK on .env"
    assert ta.ops_headline("exec", {"cmd": "systemctl restart x\nmore"}, "") == "exec: systemctl restart x"
    assert ta.ops_headline(None, None, None) == "ops job"


def test_vm_write_and_ops_ask_first_lines_state_the_action_and_who_needs_whom():
    job = {"action": "exec", "job_id": "OPS-1", "session": "s1", "params": {"cmd": "echo hi"},
           "reason": "Apply the risk table to accounts.yaml. Atomic with backup.", "tier": 2}
    done = ops._ping_text(job, "heuristic")
    assert done.splitlines()[0] == "✅🛠 VM action taken: exec: Apply the risk table to accounts.yaml"
    ask = ta.render_ops({**job, "ops_action": "exec", "expires_at": "2026-12-04T14:00:00Z"})
    assert ask.splitlines()[0] == f"{ta.NEEDS_YOU}🛠 Ops action needs your OK (Tier 2): exec: Apply the risk table to accounts.yaml"
    assert ask[0] != done[0]
