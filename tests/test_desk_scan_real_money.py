"""DESK-SCAN-RM-ROUTE: a scan desk proposal that passes the macro brief's release rule is ALSO written to the real_money
book (the row claude_desk_macro trades), in addition to the paper row. Operator 2026-12-04b: "Yes, scan desk to real money
(Recommended)". The paper path (DESK-13 demo floor) is unchanged; the mandate must cover scan proposals or nothing releases."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts.ops import desk_intake as di
from src.runtime import desk_pending_orders as dpo
from src.units.strategies import claude_desk as cd
from tests.test_desk_intake import CLEARED, TIP, FakeApply, FakeGit, entry_row

T0 = datetime(2026, 10, 26, 9, 5, tzinfo=timezone.utc)
SYM = "ETHUSDT"
AUTO_SCAN = {"id": "MD-MACRO-BRIEF-ENTRY", "granted_by": "operator (Ben)", "granted_at": "2026-12-03",
             "sources": ["desk_macro", "desk_scan"], "source": "operator popup verbatim"}
AUTO_MACRO_ONLY = {k: v for k, v in AUTO_SCAN.items() if k != "sources"}
ACCOUNTS = {"accounts": {
    "bybit_1": {"account_class": "paper", "demo": True, "strategies": ["claude_desk"], "exchange": "bybit"},
    "bybit_2": {"account_class": "real_money", "strategies": ["claude_desk_macro"], "exchange": "bybit"}}}


def mandates(*extra):
    return {"mandates": [CLEARED["mandates"][0], *extra]}


def run(tmp_path, rows, *, auto=AUTO_SCAN, now=T0, rm_symbols=(SYM,), packages=None, pings=None, git=None):
    return di.run_pass(
        TIP, git=git or FakeGit(rows), apply_fn=FakeApply(), now_fn=lambda: now, logs=tmp_path,
        mandates_fn=lambda: mandates(*([auto] if auto else [])), leg_fn=lambda: True, flag_fn=lambda line: None,
        accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: [SYM],
        rm_symbols_fn=lambda: list(rm_symbols) if rm_symbols is not None else None,
        packages_fn=lambda: {} if packages is None else packages,
        ping_fn=(lambda row, accts: pings.append((row["decision_id"], accts))) if pings is not None else (lambda *a: None))


def seeded(tmp_path):
    run(tmp_path, [])


def log(tmp_path):
    p = tmp_path / "intake.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def queue(tmp_path):
    p = tmp_path / "accepted_proposals.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def rm_log(tmp_path):
    return [r for r in log(tmp_path) if r.get("book") == "real_money"]


def row_with(**prop):
    r = entry_row()
    r["proposal"] = copy.deepcopy(r["proposal"])
    for k, v in prop.items():
        if v is None:
            r["proposal"].pop(k, None)
        else:
            r["proposal"][k] = v
    return r


def test_a_passing_scan_proposal_writes_a_real_money_row_and_still_the_paper_row(tmp_path):
    seeded(tmp_path)
    pings = []
    run(tmp_path, [entry_row()], pings=pings)
    q = queue(tmp_path)
    paper = [r for r in q if cd.queue_book(r) == "paper"]
    rm = [r for r in q if cd.queue_book(r) == "real_money"]
    assert len(paper) == 1 and len(rm) == 1
    r = rm[0]
    assert r["decision_id"] == f"{entry_row()['decision_id']}#real_money" and r["source"] == "desk_scan"
    assert r["proposal"] == entry_row()["proposal"] and r["approval"]["mandate"] == "MD-MACRO-BRIEF-ENTRY"
    assert cd.expires_at(r) is not None and cd.proposal_problem(r["proposal"]) is None   # the leg can trade it unchanged
    assert [x["verdict"] for x in rm_log(tmp_path)] == ["scan_auto_released_real_money"]
    assert pings == [(entry_row()["decision_id"], ["bybit_2"])]


def test_the_real_money_row_is_a_claude_desk_macro_row_and_never_a_paper_one(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()])
    (rm,) = [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    assert cd.queue_book(rm) == "real_money" and not cd.is_macro_paper_row(rm)
    pk = dpo.build_row(rm, packages={}, now=T0, accounts_by_leg={})
    assert pk["leg"] == "claude_desk_macro" and pk["source"] == "scan_desk"


@pytest.mark.parametrize("er", [0, -0.1, None, float("nan"), True])
def test_ev_not_above_zero_or_missing_is_not_released(tmp_path, er):
    seeded(tmp_path)
    run(tmp_path, [row_with(expected_r_net=er)])
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] in ("scan_not_released",) and ("ev_threshold" in rec["detail"] or "invalid_row" in rec["detail"])


def test_a_missing_bracket_is_not_released(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [row_with(tp=None)])
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_not_released" and ("both_brackets_required" in rec["detail"] or "tp" in rec["detail"])
    r = entry_row()
    r["proposal"]["tp"] = {"level": None, "basis": "measured_move", "p_hit": 0.4}
    out = di.scan_rm_classify(r, problems=[], stale=None, rm_symbols=[SYM], auto=AUTO_SCAN)
    assert out == ("scan_not_released", "both_brackets_required:missing_tp")


def test_a_stale_decision_is_not_released(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], now=T0 + timedelta(hours=3))
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_not_released" and rec["detail"].startswith("stale_decision")


def test_a_symbol_with_no_real_money_venue_stays_paper_only(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], rm_symbols=("BTCUSDT",))
    q = queue(tmp_path)
    assert [cd.queue_book(r) for r in q] == ["paper"]            # the paper row is unchanged
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_paper_only" and "paper only" in rec["detail"]


def test_unreadable_real_money_symbols_fail_closed(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], rm_symbols=None)
    assert [cd.queue_book(r) for r in queue(tmp_path)] == ["paper"]
    assert rm_log(tmp_path)[0]["verdict"] == "scan_paper_only"


def test_a_duplicate_decision_id_is_idempotent(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()])
    run(tmp_path, [entry_row(), entry_row()])                    # the same decision again, twice on the branch
    assert len([r for r in queue(tmp_path) if r.get("book") == "real_money"]) == 1
    assert len(rm_log(tmp_path)) == 1
    # even if the seen state were lost, the queue row stops a second release
    (tmp_path / "intake_state.json").unlink()
    seeded2 = run(tmp_path, [entry_row()])
    assert seeded2.get("seeded") == 1 and len([r for r in queue(tmp_path) if r.get("book") == "real_money"]) == 1


def test_mandate_not_granted_is_held_not_auto(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], auto=None)
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_held_mandate_scope" and "not granted" in rec["detail"]
    assert [cd.queue_book(r) for r in queue(tmp_path)] == ["paper"]


def test_a_mandate_granted_for_macro_trades_only_does_not_cover_scan(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], auto=AUTO_MACRO_ONLY)
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_held_mandate_scope" and "desk_scan" in rec["detail"]
    assert not di.auto_release_covers_scan(AUTO_MACRO_ONLY) and di.auto_release_covers_scan(AUTO_SCAN)


def test_one_position_per_symbol_blocks_a_release_while_the_leg_holds_it(tmp_path):
    seeded(tmp_path)
    run(tmp_path, [entry_row()], packages={"X": [{"status": "open", "symbol": SYM}]})
    assert not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    (rec,) = rm_log(tmp_path)
    assert rec["verdict"] == "scan_not_released" and "one_position_per_symbol" in rec["detail"]


def test_best_of_competing_proposals_on_one_symbol_releases_one(tmp_path):
    seeded(tmp_path)
    lo = entry_row(decision_id="DD-20261026T0900Z-scan-15m-2", intent_id="INT-E2", judge_prior=0.3)
    hi = entry_row(decision_id="DD-20261026T0900Z-scan-15m-3", intent_id="INT-E3", judge_prior=0.5)
    run(tmp_path, [lo, hi])
    rel = [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    assert [r["decision_id"] for r in rel] == ["DD-20261026T0900Z-scan-15m-3#real_money"]
    v = {r["decision_id"]: r["verdict"] for r in rm_log(tmp_path)}
    assert v["DD-20261026T0900Z-scan-15m-2#real_money"] == "scan_not_released"


def test_an_unreadable_journal_waits_retries_then_releases(tmp_path):
    seeded(tmp_path)
    calls = {"n": 0}

    def pk():
        calls["n"] += 1
        return None if calls["n"] == 1 else {}

    def go(now):
        return di.run_pass(TIP, git=FakeGit([entry_row()]), apply_fn=FakeApply(), now_fn=lambda: now, logs=tmp_path,
                           mandates_fn=lambda: mandates(AUTO_SCAN), leg_fn=lambda: True, flag_fn=lambda line: None,
                           accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: [SYM], rm_symbols_fn=lambda: [SYM],
                           packages_fn=pk, ping_fn=lambda *a: None)

    st = go(T0)
    assert st["exit"] == 3 and not [r for r in queue(tmp_path) if r.get("book") == "real_money"]
    assert rm_log(tmp_path)[0]["verdict"] == "scan_release_waiting"
    st = go(T0 + timedelta(minutes=1))
    assert st["exit"] == 0 and len([r for r in queue(tmp_path) if r.get("book") == "real_money"]) == 1
    assert [r["verdict"] for r in rm_log(tmp_path)] == ["scan_release_waiting", "scan_auto_released_real_money"]
    assert len([r for r in queue(tmp_path) if cd.queue_book(r) == "paper"]) == 1       # the paper row was written once


def test_a_mechanics_probe_never_reaches_real_money(tmp_path):
    seeded(tmp_path)
    r = entry_row()
    r["basis"] = di.cdr.desk_write.PROBE_BASIS
    assert di.cdr.desk_write.is_probe(r)
    out = di.scan_rm_classify(r, problems=[], stale=None, rm_symbols=[SYM], auto=AUTO_SCAN)
    assert out and out[0] == "scan_not_released" and "mechanics_probe" in out[1]


def test_the_paper_path_is_unchanged_when_the_real_money_step_raises(tmp_path):
    seeded(tmp_path)

    def boom():
        raise RuntimeError("accounts exploded")

    st = di.run_pass(TIP, git=FakeGit([entry_row()]), apply_fn=FakeApply(), now_fn=lambda: T0, logs=tmp_path,
                     mandates_fn=lambda: mandates(AUTO_SCAN), leg_fn=lambda: True, flag_fn=lambda line: None,
                     accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: [SYM], rm_symbols_fn=boom,
                     packages_fn=lambda: {}, ping_fn=lambda *a: None)
    assert [cd.queue_book(r) for r in queue(tmp_path)] == ["paper"] and st["exit"] == 0


def test_the_ev_rule_is_the_macro_briefs_own():
    for er, ok in ((0.2, True), (0.0, False), (-1, False), (None, False), (float("inf"), False), ("0.3", False)):
        trade = {"proposal": {"expected_r_net": er}}
        assert di.proposal_ev_check(trade["proposal"])[0] is ok
        assert di.ev_release_check({"trades": [trade]}, 0)[0] is ok
        from scripts.ops import desk_macro_decisions as dmd
        assert dmd._ev_ok(trade) is ok
