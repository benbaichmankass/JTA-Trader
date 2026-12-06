"""DESK-MACRO v2 paper routing (a): the macro brief is a second source for the desk intake's queue, judged by the SAME
rules as a desk propose_entry (both brackets, demo-floor gate, leg rostered, symbol on the leg). Seeded on first start."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402

NOW = datetime(2026, 11, 27, 13, 30, tzinfo=timezone.utc)


def _trade(sym="SPY", stop=650.0, tp=720.0):
    return {"proposal": {"symbol": sym, "side": "long", "timeframe": "1d", "entry": {"type": "limit", "level": 690.0,
                         "good_till_bars": 3}, "stop": {"level": stop}, "tp": {"level": tp, "p_hit": 0.4}},
            "management": {"design": "d"}}


def _brief(tmp: Path, bid: str, trades, judged=NOW - timedelta(minutes=20), supersedes=None, name=None):
    b = {"schema": "desk_macro_brief/1", "brief_id": bid, "judged_at": judged.isoformat(), "supersedes": supersedes,
         "packet_path": "comms/desk/macro/packets/x.json", "packet_sha": "abc", "trades": trades}
    (tmp / f"{name or bid}.json").write_text(json.dumps(b))


def _run(tmp, logs, **kw):
    base = dict(apply=True, root=tmp, logs=logs, now_fn=lambda: NOW, mandates_fn=lambda: {"mandates": [
        {"id": "MD-TRADE-DESK", "functions": {"entry_generation": {}}}]}, leg_fn=lambda: True,
        accounts_fn=lambda: {"accounts": {}}, symbols_fn=lambda: ["SPY", "GLD"], approvals_fn=lambda: {},
        rm_symbols_fn=lambda: ["SPY", "GLD"],
        offer_fn=lambda b, i, **k: {"state": "offered", "token": f"tok{i}", "sent": True,
                                    "expires_at": k["expires_at"].isoformat()})
    base.update(kw)
    return di.run_macro_pass(**base)


def _log(logs):
    p = logs / "intake.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_first_start_seeds_and_never_trades_an_old_brief(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _brief(briefs, "DMB-1", [_trade()])
    st = _run(briefs, logs)
    assert st["seeded"] == 1 and not (logs / "accepted_proposals.jsonl").exists()


def test_new_trades_are_judged_by_the_desk_rules_and_queued(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)                                         # seed (empty)
    _brief(briefs, "DMB-2", [_trade("SPY"), _trade("SLV"), _trade("GLD", tp=None)])
    st = _run(briefs, logs)
    v = {r["decision_id"]: (r["verdict"], r["detail"]) for r in _log(logs)}
    assert v["DMB-2/T1"][0] == "accepted"
    assert v["DMB-2/T2"] == ("refused", "symbol_not_in_desk_leg:SLV (leg trades ['SPY', 'GLD'])")
    assert v["DMB-2/T3"][1].startswith("both_brackets_required")
    q = [json.loads(x) for x in (logs / "accepted_proposals.jsonl").read_text().splitlines()]
    assert len(q) == 1 and q[0]["source"] == "desk_macro" and q[0]["proposal"]["symbol"] == "SPY"
    assert q[0]["intent_id"] == "MI-DMB-2-T1" and q[0]["management"] == {"design": "d"}
    # MACRO-APPROVAL-DIRECT-PATH: only T1 (SPY, on the real-money list) is held and asked; SLV is off-list (no hold)
    assert st["verdicts"] == {"accepted": 1, "refused": 2, "held_for_operator": 1, "asked_operator": 1}
    assert _run(briefs, logs)["new"] == 0                      # once


def test_a_superseded_brief_never_trades_and_the_gate_still_applies(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-3", [_trade()])
    _brief(briefs, "DMB-4", [_trade("GLD")], supersedes="DMB-3", name="day_DMB-4")
    _run(briefs, logs, mandates_fn=lambda: None)
    v = {r["decision_id"]: r for r in _log(logs)}
    assert "DMB-3/T1" not in v                                 # superseded: never judged
    assert v["DMB-4/T1"]["verdict"] == "refused" and v["DMB-4/T1"]["detail"].startswith(di.R_GATED)


def test_a_stale_brief_is_refused_named(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    # DESK-INTAKE-GATE-REVIEW (operator 2026-12-06): stale = the trade's OWN entry window has ended (3 daily bars ->
    # judged + ceil(3*7/5)+1 = 6 days), not a fixed 6 h. A 7 h-old brief inside its window is judged normally.
    _brief(briefs, "DMB-5", [_trade()], judged=NOW - timedelta(days=7))
    _brief(briefs, "DMB-6", [_trade()], judged=NOW - timedelta(hours=7))
    _run(briefs, logs)
    v = {r["decision_id"]: r["detail"] for r in _log(logs)}
    assert v["DMB-5/T1"].startswith("stale_decision") and "entry window ended" in v["DMB-5/T1"]
    assert not v["DMB-6/T1"].startswith("stale_decision")


def test_dry_run_writes_no_state(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _brief(briefs, "DMB-6", [_trade()])
    st = _run(briefs, logs, apply=False)
    assert st["verdicts"] == {"would_accept": 1} and not (logs / "intake_macro_state.json").exists()


def test_the_rows_watcher_runs_the_macro_source_only_when_briefs_change(tmp_path):
    from src.runtime import live_review_rows_watch as w
    calls = []
    files = [(("a.json", 1.0),)]
    st = w.run_macro_pass(files_fn=lambda: files[0], intake=lambda: calls.append(1) or {"exit": 0, "new": 1},
                          logs=tmp_path)
    assert st["intake"] == "ran" and calls == [1]
    st = w.run_macro_pass(files_fn=lambda: files[0], intake=lambda: calls.append(1) or {"exit": 0}, logs=tmp_path)
    assert st["intake"] == "unchanged" and calls == [1]
    files[0] = (("a.json", 1.0), ("b.json", 2.0))
    assert w.run_macro_pass(files_fn=lambda: files[0], intake=lambda: calls.append(1) or {"exit": 0},
                            logs=tmp_path)["intake"] == "ran"


# ----------------------------------------------------------------------------- (c) queue_scored: fetch on demand
def test_queue_scored_leg_ticks_only_live_queued_symbols():
    from src.units.strategies import claude_desk as cd
    at = "2026-11-27T13:00:00+00:00"
    rows = [{"at": at, "proposal": {"symbol": "SLV", "timeframe": "1d", "entry": {"good_till_bars": 3}}},
            {"at": at, "proposal": {"symbol": "FXI", "timeframe": "1h", "entry": {"good_till_bars": 1}}},
            {"at": at, "proposal": {"symbol": "XLE", "timeframe": "1h", "entry": {"good_till_bars": 1}, "max_hold_min": 600}},
            {"at": at, "proposal": {"symbol": "EEM"}},                       # expiry unreadable: kept a day, never dropped
            {"at": at, "proposal": {"symbol": "SLV", "timeframe": "1d", "entry": {"good_till_bars": 3}}}]
    t = datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc)
    assert cd.tick_symbols(rows, t) == ["SLV", "XLE", "EEM"]              # FXI expired at 14:00; XLE alive via max_hold
    assert cd.tick_symbols(rows, t + timedelta(days=4)) == []


def test_tick_exempt_legs_leave_the_static_fetch_set():
    from src.config.symbol_sets import is_tick_exempt, tick_strategies_cfg
    cfg = {"a": {"symbols": ["X"]}, "q": {"symbols": ["Y"], "queue_scored": True}, "p": {"symbols": ["Z"], "pool_scored": True}}
    t = tick_strategies_cfg(cfg)
    assert t["a"]["symbols"] == ["X"] and t["q"]["symbols"] == [] and t["p"]["symbols"] == []
    assert is_tick_exempt(cfg["q"]) and not is_tick_exempt(cfg["a"])


def test_a_macro_trade_carries_its_time_exit_from_horizon_bars(tmp_path):
    """MACRO-BRIEF-TO-EXECUTION: the brief's horizon_bars becomes the leg's max_hold_min (else no time exit at all)."""
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)                                         # seed (empty)
    etf = _trade("SPY")
    etf["proposal"].update(horizon_bars=5, venue_class="etf")
    keep = _trade("GLD")
    keep["proposal"].update(horizon_bars=5, venue_class="etf", max_hold_min=90)
    _brief(briefs, "DMB-3", [etf, keep])
    _run(briefs, logs)
    q = [json.loads(x) for x in (logs / "accepted_proposals.jsonl").read_text().splitlines()]
    assert [r["proposal"]["max_hold_min"] for r in q] == [7 * 1440, 90]


def test_macro_max_hold_conversion():
    assert di.macro_max_hold_min({"timeframe": "1d", "horizon_bars": 5, "venue_class": "perp"}) == 5 * 1440
    assert di.macro_max_hold_min({"timeframe": "1d", "horizon_bars": 3, "venue_class": "etf"}) == 7 * 1440
    assert di.macro_max_hold_min({"timeframe": "1d", "horizon_bars": 6, "venue_class": "future"}) == 14 * 1440
    assert di.macro_max_hold_min({"timeframe": "1d", "horizon_bars": 0}) is None
    assert di.macro_max_hold_min({"timeframe": "4h", "horizon_bars": 5}) is None
    assert di.macro_proposal({"timeframe": "1d"}) == {"timeframe": "1d"}


# ---- MACRO-REAL-MONEY-ROUTE: the real-money book is released ONLY by the operator's per-trade approval ----------------
def _ans(decision, trade="T1", bid="DMB-4", quote="yes, T1"):
    return {("DMB-4", trade): {"brief_id": bid, "trade": trade, "decision": decision, "by": "operator", "quote": quote,
                               "channel": "console", "at": NOW.isoformat()}}


def _rm_rows(logs):
    p = logs / "accepted_proposals.jsonl"
    return [r for r in (json.loads(x) for x in p.read_text().splitlines()) if r.get("book") == "real_money"] if p.exists() else []


def test_no_answer_never_reaches_real_money(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_trade("SPY")])
    st = _run(briefs, logs)
    assert st["held"] == 1 and _rm_rows(logs) == []
    assert any(r["verdict"] == "held_for_operator" and r["decision_id"] == "DMB-4/T1#real_money" for r in _log(logs))


def test_an_operator_approval_releases_a_real_money_row(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    t = _trade("SPY")
    t["proposal"].update(horizon_bars=5, venue_class="etf")
    _brief(briefs, "DMB-4", [t])
    _run(briefs, logs)
    st = _run(briefs, logs, approvals_fn=lambda: _ans("approve"))
    rows = _rm_rows(logs)
    assert len(rows) == 1 and rows[0]["decision_id"] == "DMB-4/T1#real_money" and rows[0]["intent_id"] == "MI-DMB-4-T1-RM"
    assert rows[0]["approval"]["quote"] == "yes, T1" and rows[0]["proposal"]["max_hold_min"] == 7 * 1440
    assert st["held"] == 0 and _run(briefs, logs, approvals_fn=lambda: _ans("approve"))["verdicts"] == {}   # once


def test_a_reject_drops_and_an_unquoted_or_non_operator_answer_is_ignored(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_trade("SPY")])
    _run(briefs, logs)
    ap = tmp_path / "approvals.jsonl"
    ap.write_text("\n".join(json.dumps(r) for r in (
        {"brief_id": "DMB-4", "trade": "T1", "decision": "approve", "by": "manager", "quote": "x"},
        {"brief_id": "DMB-4", "trade": "T1", "decision": "approve", "by": "operator", "quote": " "})) + "\n")
    assert di.macro_approvals(ap) == {}
    st = _run(briefs, logs, approvals_fn=lambda: _ans("reject", quote="no"))
    assert st["verdicts"] == {"declined_by_operator": 1} and st["held"] == 0 and _rm_rows(logs) == []


def test_an_unanswered_hold_expires_after_the_entry_window(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_trade("SPY")])            # good_till_bars 3 -> ceil(4.2)+1 = 6 days
    _run(briefs, logs)
    st = _run(briefs, logs, now_fn=lambda: NOW + timedelta(days=7), approvals_fn=lambda: _ans("approve"))
    assert st["verdicts"] == {"expired_awaiting_operator": 1} and _rm_rows(logs) == []


def test_the_books_split_the_queue_between_the_two_legs():
    from src.units.strategies import claude_desk as cd
    assert cd.queue_book({"book": "real_money"}) == "real_money"
    assert cd.queue_book({}) == "paper" and cd.queue_book({"book": "bogus"}) == "paper"


# --------------------------------------------------------------------------- DESK-SCAN-REAL-MONEY (2026-12-02)
_REAL = {"accounts": {"bybit_2": {"account_class": "real_money", "strategies": ["claude_desk", "claude_desk_macro"]},
                      "bybit_portfolio": {"account_class": "paper", "demo": True, "strategies": ["claude_desk"]},
                      "bybit_1": {"account_class": "paper", "demo": True, "strategies": ["x"]}}}


def test_off_floor_accounts_names_only_non_demo_carriers():
    from src.units.strategies import claude_desk as cd
    assert cd.off_floor_accounts(_REAL) == ["bybit_2"]
    assert cd.off_floor_accounts(_REAL["accounts"]) == ["bybit_2"]               # bare mapping too
    assert cd.off_floor_accounts({"accounts": {"bybit_1": {"account_class": "paper", "strategies": ["claude_desk"]}}}) == []
    assert cd.off_floor_accounts(None) is None and cd.off_floor_accounts("x") is None   # unreadable => None
    assert cd.is_macro_paper_row({"decision_id": "d", "source": "desk_macro"})
    assert not cd.is_macro_paper_row({"decision_id": "d", "source": "desk_macro", "book": "real_money"})
    assert not cd.is_macro_paper_row({"decision_id": "d"})                       # a scan-desk row


def test_macro_paper_route_never_reaches_a_real_money_desk_leg_but_the_hold_still_asks(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs, accounts_fn=lambda: _REAL)
    _brief(briefs, "DMB-RM", [_trade("SPY")])
    st = _run(briefs, logs, accounts_fn=lambda: _REAL)
    v = {r["decision_id"]: r for r in _log(logs)}
    assert v["DMB-RM/T1"]["verdict"] == "refused"
    assert v["DMB-RM/T1"]["detail"] == "macro_paper_row_off_demo_floor:bybit_2"
    assert not (logs / "accepted_proposals.jsonl").exists()                     # nothing queued for claude_desk
    rm = [r["verdict"] for r in _log(logs) if r["decision_id"] == "DMB-RM/T1#real_money"]
    assert rm[0] == "held_for_operator"                                        # per-trade approval path unchanged
    assert st["verdicts"].get("asked_operator") == 1


def test_macro_paper_route_fails_closed_on_unreadable_accounts(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-UR", [_trade("SPY")])
    _run(briefs, logs, accounts_fn=lambda: None)
    v = {r["decision_id"]: r for r in _log(logs)}
    assert v["DMB-UR/T1"]["verdict"] == "refused" and "accounts_unreadable" in v["DMB-UR/T1"]["detail"] \
        or v["DMB-UR/T1"]["detail"].startswith("entry_generation_blocked_until")
    assert not (logs / "accepted_proposals.jsonl").exists()


def test_intake_reads_the_accounts_file_the_trader_reads(tmp_path, monkeypatch):
    f = tmp_path / "accounts.yaml"
    f.write_text("accounts:\n  bybit_2: {account_class: real_money, strategies: [claude_desk]}\n")
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(f))
    assert di._load_accounts() == {"accounts": {"bybit_2": {"account_class": "real_money", "strategies": ["claude_desk"]}}}
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(tmp_path / "missing.yaml"))
    assert di._load_accounts() is None


# --------------------------------------------------------------------------- MACRO-DESK-AUTO-RELEASE (2026-12-03)
_GRANT = {"id": "MD-MACRO-BRIEF-ENTRY", "granted_by": "operator (Ben)", "granted_at": "2026-12-03",
          "source": "operator 2026-12-03 ~06:10Z: \"those don't need my approval anymore before being sent to the broker\""}
_MANDATES_AUTO = {"mandates": [{"id": "MD-TRADE-DESK", "functions": {"entry_generation": {}}}, _GRANT]}


def _auto(tmp, logs, pings=None, **kw):
    pings = [] if pings is None else pings
    asks = []
    base = dict(mandates_fn=lambda: _MANDATES_AUTO, packages_fn=lambda: {},
                ping_fn=lambda b, i, accts: pings.append((b["brief_id"], i)),
                offer_fn=lambda b, i, **k: asks.append(i) or {"state": "offered", "token": "t"})
    base.update(kw)
    st = _run(tmp, logs, **base)
    st["_asks"] = asks
    return st


def _ranked(sym, jp, er, stop=650.0, tp=720.0):
    t = _trade(sym, stop, tp)
    t["judge_prior"] = jp
    t["proposal"]["expected_r_net"] = er
    return t


def test_the_grant_is_read_only_from_a_granted_entry():
    assert di.auto_release_mandate(_MANDATES_AUTO) is _GRANT
    assert di.auto_release_mandate({"mandates": [dict(_GRANT, granted_by=None)]}) is None
    assert di.auto_release_mandate({"mandates": [dict(_GRANT, expired_at="2026-12-04")]}) is None
    assert di.auto_release_mandate({"proposed": [_GRANT]}) is None                     # proposed never grants
    assert di.auto_release_mandate(None) is None and di.auto_release_mandate("x") is None


def test_mandate_granted_releases_with_no_hold_and_no_ask(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    pings = []
    _auto(briefs, logs, pings)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    st = _auto(briefs, logs, pings)
    rows = _rm_rows(logs)
    assert len(rows) == 1 and rows[0]["decision_id"] == "DMB-4/T1#real_money" and rows[0]["intent_id"] == "MI-DMB-4-T1-RM"
    assert rows[0]["approval"]["by"] == "mandate" and rows[0]["approval"]["mandate"] == "MD-MACRO-BRIEF-ENTRY"
    assert st["held"] == 0 and st["_asks"] == [] and "asked_operator" not in st["verdicts"]
    assert st["verdicts"]["auto_released_real_money"] == 1 and st["auto_release"] == "MD-MACRO-BRIEF-ENTRY"
    assert pings == [("DMB-4", 0)]
    assert not any(r["verdict"] == "held_for_operator" for r in _log(logs))
    st2 = _auto(briefs, logs, pings)                                                  # once
    assert len(_rm_rows(logs)) == 1 and pings == [("DMB-4", 0)] and st2["verdicts"] == {}


def test_mandate_absent_is_unchanged(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    pings = []
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    st = _run(briefs, logs, ping_fn=lambda *a: pings.append(a))
    assert st["held"] == 1 and _rm_rows(logs) == [] and pings == [] and "auto_release" not in st
    assert st["verdicts"] == {"accepted": 1, "held_for_operator": 1, "asked_operator": 1}


def test_missing_brackets_stale_and_off_list_are_still_refused(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-B", [_ranked("SPY", 0.6, 0.3, stop=None), _ranked("USO", 0.6, 0.3)])
    _brief(briefs, "DMB-S", [_ranked("GLD", 0.6, 0.3)], judged=NOW - timedelta(days=7))   # past its own entry window
    st = _auto(briefs, logs)
    assert _rm_rows(logs) == [] and st["held"] == 0 and "auto_released_real_money" not in st["verdicts"]
    v = {r["decision_id"]: r for r in _log(logs)}
    assert v["DMB-B/T1"]["detail"].startswith("both_brackets_required")
    assert v["DMB-S/T1"]["detail"].startswith("stale_decision")


def test_competing_trades_on_one_symbol_release_only_the_best(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    pings = []
    _auto(briefs, logs, pings)
    _brief(briefs, "DMB-C", [_ranked("SPY", 0.30, 0.5), _ranked("SPY", 0.45, 0.1), _ranked("GLD", 0.2, 0.1)])
    st = _auto(briefs, logs, pings)
    rel = sorted(r["decision_id"] for r in _rm_rows(logs))
    assert rel == ["DMB-C/T2#real_money", "DMB-C/T3#real_money"]                       # best SPY + the lone GLD
    nr = [r for r in _log(logs) if r["verdict"] == "not_released"]
    assert [r["decision_id"] for r in nr] == ["DMB-C/T1#real_money"]
    assert nr[0]["detail"].startswith("competing_trade_ranked_lower: DMB-C/T2")
    assert st["verdicts"]["not_released"] == 1 and st["verdicts"]["auto_released_real_money"] == 2 and len(pings) == 2


def test_one_position_per_symbol_blocks_a_second_release(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-1", [_ranked("SPY", 0.4, 0.2)])
    _auto(briefs, logs)                                                                # released, pending its touch
    _brief(briefs, "DMB-2", [_ranked("SPY", 0.9, 0.9)])
    st = _auto(briefs, logs)
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-1/T1#real_money"]
    assert st["verdicts"]["not_released"] == 1
    assert any(r["verdict"] == "not_released" and "pending its entry" in r["detail"] for r in _log(logs))
    # an OPEN package on the symbol blocks too; an unreadable journal waits (never read as flat)
    _brief(briefs, "DMB-3", [_ranked("GLD", 0.4, 0.2)])
    st = _auto(briefs, logs, packages_fn=lambda: {"X": [{"status": "open", "symbol": "GLD", "linked_trade_id": 1}]})
    assert st["verdicts"]["not_released"] == 1
    _brief(briefs, "DMB-5", [_ranked("QQQ", 0.4, 0.2)])
    st = _auto(briefs, logs, rm_symbols_fn=lambda: ["SPY", "GLD", "QQQ"], symbols_fn=lambda: ["SPY", "GLD", "QQQ"],
               packages_fn=lambda: None)
    assert st["verdicts"]["auto_release_waiting"] == 1 and st["held"] == 1 and st["_asks"] == []
    st = _auto(briefs, logs, rm_symbols_fn=lambda: ["SPY", "GLD", "QQQ"], symbols_fn=lambda: ["SPY", "GLD", "QQQ"])
    assert st["verdicts"] == {"auto_released_real_money": 1} and st["held"] == 0


def test_an_operator_answer_still_wins_under_the_mandate(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    st = _auto(briefs, logs, approvals_fn=lambda: _ans("reject", quote="no"))
    assert st["verdicts"].get("declined_by_operator") == 1 and _rm_rows(logs) == []


def test_reissue_is_unaffected_and_re_releases_under_the_mandate(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    pings = []
    _auto(briefs, logs, pings)
    t = _ranked("SPY", 0.4, 0.2)
    t["proposal"]["entry"]["good_till_bars"] = 5
    t["proposal"]["venue_class"] = "etf"
    _brief(briefs, "DMB-4", [t])
    _auto(briefs, logs, pings)
    refused = {"DMB-4/T1#real_money": [{"status": "rejected", "linked_trade_id": None, "symbol": "SPY",
                                         "close_reason": "slice_budget_exhausted", "accepted_at": NOW.isoformat()}]}
    st = _auto(briefs, logs, pings, packages_fn=lambda: refused)
    ids = [r["decision_id"] for r in _rm_rows(logs)]
    assert ids == ["DMB-4/T1#real_money", "DMB-4/T1#real_money#r2"]
    assert st["verdicts"]["held_for_auto_release"] == 1 and st["verdicts"]["auto_released_real_money"] == 1
    assert _rm_rows(logs)[1]["at"] == NOW.isoformat() and len(pings) == 2               # original entry window kept


def test_an_unreadable_journal_retries_every_pass_and_alerts_never_silently(tmp_path, monkeypatch):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    flags = []
    monkeypatch.setattr(di, "RM_PACKAGES_ERROR", "trade journal read raised OperationalError: database is locked")
    kw = dict(packages_fn=lambda: None, flag_fn=flags.append)
    _auto(briefs, logs, **kw)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    sts = [_auto(briefs, logs, **kw) for _ in range(3)]
    assert all(s["verdicts"].get("auto_release_waiting") == 1 and s["held"] == 1 for s in sts)   # retried each pass
    assert all("database is locked" in s["alert"] for s in sts)                                 # named, every pass
    waits = [r for r in _log(logs) if r["verdict"] == "auto_release_waiting"]
    assert len(waits) == 1 and "database is locked" in waits[0]["detail"]                       # logged once per streak
    assert len(flags) == 1 and "pass 3 in a row" in flags[0] and sts[2].get("flagged")          # Telegram on repeat
    st = _auto(briefs, logs, flag_fn=flags.append)                                              # journal back
    assert st["verdicts"] == {"auto_released_real_money": 1} and "alert" not in st and len(flags) == 1
    assert json.loads((logs / "intake_macro_state.json").read_text())["auto_wait_streak"] == 0


# ---- MACRO-APPROVE-RELEASE-MEMORY (2026-12-03, DESK-OPS: BTC T1 of DMB-20261203T1258Z) --------------------------------
def _state(logs):
    return json.loads((logs / "intake_macro_state.json").read_text())


def test_an_operator_approved_release_is_remembered_even_when_the_mandate_is_not_in_force(tmp_path):
    """Measured 2026-12-03: T1 was held and asked (13:47Z, no mandate pass), approved 13:59:45Z; the release was written to the queue but
    only remembered `if auto`, so a later brief re-listing the symbol under the mandate saw no pending release."""
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    _run(briefs, logs)                                                   # no mandate: held + asked
    _run(briefs, logs, approvals_fn=lambda: _ans("approve"))             # operator approves, still no mandate
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-4/T1#real_money"]
    assert "DMB-4/T1#real_money" in (_state(logs).get("released") or {})
    _brief(briefs, "DMB-5", [_ranked("SPY", 0.9, 0.9)])                  # a superseding brief re-lists the symbol; the mandate is now granted
    st = _auto(briefs, logs)
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-4/T1#real_money"]          # NO second release
    assert st["verdicts"]["not_released"] == 1
    assert any(r["verdict"] == "not_released" and "one_position_per_symbol" in r["detail"] and "pending its entry" in r["detail"]
               for r in _log(logs))


def test_a_pending_release_missing_from_the_state_is_rebuilt_from_the_queue_rows(tmp_path):
    """Self-healing: the queue file is the record. A real_money row still inside its entry window with no package holds its symbol even
    when the intake state never recorded it (an approval made before this fix)."""
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    _run(briefs, logs)
    _run(briefs, logs, approvals_fn=lambda: _ans("approve"))
    stp = logs / "intake_macro_state.json"
    s = json.loads(stp.read_text())
    s.pop("released", None)                                              # the state lost / never had the memory
    stp.write_text(json.dumps(s))
    _brief(briefs, "DMB-5", [_ranked("SPY", 0.9, 0.9)])
    st = _auto(briefs, logs)
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-4/T1#real_money"] and st["verdicts"]["not_released"] == 1
    # a row whose window has passed (or that already has a package) frees the symbol
    old = di.rows_pending_release(logs / "accepted_proposals.jsonl", NOW + timedelta(days=30))
    assert old == {}
    assert di.rows_pending_release(logs / "missing.jsonl", NOW) == {}


def test_the_macro_status_publishes_the_released_symbol_memory(tmp_path):
    """MACRO-APPROVE-RELEASE-MEMORY observation: the memory is readable on the diag route desk_intake_macro_status (ids, symbols, windows only)."""
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _run(briefs, logs)
    _brief(briefs, "DMB-4", [_ranked("SPY", 0.4, 0.2)])
    _run(briefs, logs)
    st = _run(briefs, logs, approvals_fn=lambda: _ans("approve"))
    assert set(st["released"]) == {"DMB-4/T1#real_money"} and set(st["released"]["DMB-4/T1#real_money"]) == {"symbol", "expires_at"}
    assert json.loads((logs / "intake_macro_status.json").read_text())["released"] == st["released"]
