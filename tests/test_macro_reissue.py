"""MACRO-APPROVED-ROUTED-TO-DEMO: a released real-money macro trade refused before placement on EVERY account is
re-issued for the operator's approval, instead of the approval being silently burned.

MEASURED 2026-11-30: both operator-approved BTC longs (DMB-20261129T2100Z/T2#real_money, DMB-20261130T1322Z/T3#real_money)
were refused slice_budget_exhausted on bybit_2 (mirror skipped), and the leg then treated the ids as consumed. Operator via
Manager 30d, verbatim: "Re-approve both".

Pins: the refused release is held again as attempt 2 with its OWN ask (``T<n>#r2``); the old answer does not release it;
a new approval releases a fresh id (``...#real_money#r2``) carrying the ORIGINAL acceptance time, so the entry window is
the original one; a release that placed on any account, an unreadable journal, a closed entry window or the attempt cap
never re-issue; the manager's relay accepts a re-issue id; the rows watcher keeps re-running while an approved trade is
in its window.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
sys.path.insert(0, str(ROOT / "tests"))

import desk_intake as di  # noqa: E402
from src.runtime import ops_actions as ops  # noqa: E402
from src.runtime import trade_approvals as ta  # noqa: E402
from src.units.strategies import claude_desk as cd  # noqa: E402
from test_macro_approval_direct_path import NOW, _brief, _rm, _write  # noqa: E402
from test_macro_approval_direct_path import _run as _base_run  # noqa: E402

DID = "DMB-20261129T2100Z/T1"
ACCEPTED_AT = (NOW + timedelta(minutes=6)).isoformat()


def _run(briefs, logs, ta_root, **kw):
    """The direct-path harness, with an offer that forwards ``attempt`` exactly as desk_intake._offer_macro does."""
    def offer_fn(b, i, **k):
        return ta.offer_macro(b, i, accounts=k["accounts"], expires_at=k["expires_at"], now=k["now"],
                              send=lambda *_: True, fallback=lambda _t: False, root=ta_root,
                              attempt=k.get("attempt", 1))
    return _base_run(briefs, logs, ta_root, offer_fn=offer_fn, **kw)


def _refused(*_a):
    return [{"status": "rejected", "linked_trade_id": None, "close_reason": "all_accounts_noop",
             "accepted_at": ACCEPTED_AT}]


def _released(tmp_path):
    """One brief trade, approved and released as attempt 1 (as in the incident)."""
    briefs, logs, tar = tmp_path / "b", tmp_path / "l", tmp_path / "ta"
    logs.mkdir()
    briefs.mkdir()
    _run(briefs, logs, tar, packages_fn=lambda: {})                      # seed
    _write(briefs, _brief())
    _run(briefs, logs, tar, packages_fn=lambda: {})                      # hold + ask T1
    tok = ta.find_token(DID, tar)
    ta.decide(tok, "approve", authorised=True, source="telegram", now=NOW + timedelta(minutes=5), root=tar)
    st = _run(briefs, logs, tar, now_fn=lambda: NOW + timedelta(minutes=6), packages_fn=lambda: {})
    assert st["verdicts"] == {"accepted_real_money": 1}
    assert [r["decision_id"] for r in _rm(logs)] == [f"{DID}#real_money"]
    return briefs, logs, tar


def test_a_release_refused_everywhere_is_reissued_and_released_on_a_new_approval(tmp_path):
    briefs, logs, tar = _released(tmp_path)
    pk = {f"{DID}#real_money": _refused()}
    t1 = NOW + timedelta(hours=2)
    st = _run(briefs, logs, tar, now_fn=lambda: t1, packages_fn=lambda: pk)
    assert st["verdicts"]["held_for_operator"] == 1 and st["verdicts"]["asked_operator"] == 1 and st["held"] == 1
    ask = ta.read_pending(tar)["asks"][ta.find_token(f"{DID}#r2", tar)]
    assert ask["trade"] == "T1#r2" and ask["attempt"] == 2 and ask["state"] == "pending"
    assert "RE-ISSUE r2" in ta.render_macro(ask)
    # the OLD answer (T1 approve) does NOT release attempt 2, and a second pass does not re-issue again
    st = _run(briefs, logs, tar, now_fn=lambda: t1 + timedelta(minutes=1), packages_fn=lambda: pk)
    assert "accepted_real_money" not in (st["verdicts"] or {}) and "held_for_operator" not in (st["verdicts"] or {})
    assert len(_rm(logs)) == 1
    # the manager relays the operator's "Re-approve both" through the EXISTING macro-approval action
    clean, errs = ops.REGISTRY["macro-approval"].validate({"ask": f"{DID}#r2", "choice": "approve", "channel": "popup"})
    assert not errs
    res = ops.run_macro_approval({"params": clean, "operator_quote": "Re-approve both"}, ta_root=tar,
                                  now=t1 + timedelta(minutes=1, seconds=30))  # the test clock, not the wall clock
    assert res["outcome"] == "approved" and res["trade"] == "DMB-20261129T2100Z/T1#r2"
    st = _run(briefs, logs, tar, now_fn=lambda: t1 + timedelta(minutes=2), packages_fn=lambda: pk)
    assert st["verdicts"] == {"accepted_real_money": 1} and st["held"] == 0
    row = _rm(logs)[-1]
    assert row["decision_id"] == f"{DID}#real_money#r2" and row["intent_id"].endswith("-RM2")
    assert row["approval"]["source"] == "manager" and "Re-approve both" in row["approval"]["quote"]
    assert row["reissue_of"] == f"{DID}#real_money"
    # the ORIGINAL entry window: the leg reads the row's `at`, which is the first acceptance time
    assert row["at"] == ACCEPTED_AT
    assert cd.expires_at(row) == cd.expires_at(dict(row, at=ACCEPTED_AT))
    # the leg's consumed-check is intact: the old id stays consumed, the new id is a different decision
    consumed = cd.consumed_decision_ids([{"meta": json.dumps({"decision_id": f"{DID}#real_money"})}])
    assert row["decision_id"] not in consumed


@pytest.mark.parametrize("pk, why", [
    ({f"{DID}#real_money": [{"status": "open", "linked_trade_id": 8760}]}, "placed on an account"),
    ({f"{DID}#real_money": _refused() + [{"status": "open", "linked_trade_id": 1}]}, "one package placed"),
    ({}, "not yet packaged (waiting for the touch)"),
    (None, "journal unreadable: could not look"),
])
def test_no_reissue_unless_every_package_was_refused_before_placement(tmp_path, pk, why):
    briefs, logs, tar = _released(tmp_path)
    st = _run(briefs, logs, tar, now_fn=lambda: NOW + timedelta(hours=2), packages_fn=lambda: pk)
    assert "held_for_operator" not in (st["verdicts"] or {}), why
    assert ta.find_token(f"{DID}#r2", tar) is None


def test_no_reissue_after_the_entry_window(tmp_path):
    briefs, logs, tar = _released(tmp_path)
    late = NOW + timedelta(days=3, minutes=1)            # 3 x 1d bars from judged_at (perp) have passed
    st = _run(briefs, logs, tar, now_fn=lambda: late, packages_fn=lambda: {f"{DID}#real_money": _refused()})
    assert "held_for_operator" not in (st["verdicts"] or {})


def test_reissue_is_capped(tmp_path):
    briefs, logs, tar = _released(tmp_path)
    pk = {f"{DID}#real_money": _refused()}
    t = NOW + timedelta(hours=1)
    for k in range(2, di.MAX_ATTEMPTS + 1):
        _run(briefs, logs, tar, now_fn=lambda: t, packages_fn=lambda: pk)
        tok = ta.find_token(f"{DID}#r{k}", tar)
        assert tok, k
        ta.decide(tok, "approve", authorised=True, source="manager", quote="Re-approve", now=t, root=tar)
        _run(briefs, logs, tar, now_fn=lambda: t + timedelta(seconds=1), packages_fn=lambda: pk)
        pk = dict(pk, **{f"{DID}#real_money#r{k}": _refused()})
        t += timedelta(minutes=5)
    st = _run(briefs, logs, tar, now_fn=lambda: t, packages_fn=lambda: pk)
    assert "held_for_operator" not in (st["verdicts"] or {})
    assert ta.find_token(f"{DID}#r{di.MAX_ATTEMPTS + 1}", tar) is None


def test_hold_key_round_trip():
    assert di.split_hold_key(DID) == (DID, 1)
    assert di.split_hold_key(f"{DID}#r2") == (DID, 2)
    assert di.hold_key(DID, 1) == DID and di.hold_key(DID, 3) == f"{DID}#r3"
    assert di.rm_decision_id(DID, 1) == f"{DID}#real_money" and di.rm_decision_id(DID, 2) == f"{DID}#real_money#r2"
    assert di.refused_before_placement(_refused()) and not di.refused_before_placement([])


def test_watch_keeps_the_rows_watcher_rerunning_while_an_approved_trade_is_in_its_window(tmp_path, monkeypatch):
    briefs, logs, tar = _released(tmp_path)
    st = json.loads((logs / "intake_macro_state.json").read_text())
    assert st["watch"] == [DID]
    from src.runtime import live_review_rows_watch as rw
    monkeypatch.setattr(rw, "ROOT", tmp_path / "root")
    d = tmp_path / "root" / "runtime_logs" / "desk"
    d.mkdir(parents=True)
    (d / "intake_macro_state.json").write_text(json.dumps(st))
    assert rw._macro_held() == 1
    (d / "intake_macro_state.json").write_text(json.dumps({"seen": [], "held": {}}))   # pre-reissue state
    assert rw._macro_held() == 1                                                         # first pass after deploy runs
    (d / "intake_macro_state.json").write_text(json.dumps({"seen": [], "held": {}, "watch": []}))
    assert rw._macro_held() == 0


def test_the_production_offer_forwards_the_attempt(monkeypatch):
    seen = {}
    monkeypatch.setattr(ta, "offer_macro", lambda b, i, **k: seen.update(k) or {"state": "offered", "token": "t"})
    di._offer_macro(_brief(), 0, accounts=["bybit_2"], expires_at=NOW, now=NOW, attempt=2)
    assert seen["attempt"] == 2 and seen["leg"] == "claude_desk_macro"
