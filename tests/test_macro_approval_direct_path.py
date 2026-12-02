"""MACRO-APPROVAL-DIRECT-PATH: macro-brief real-money approvals travel the trade-approval path, never a commit.

Operator 2026-11-29 ~21:41Z, verbatim: "Those decisions can't be going through the repo in that way. We cannot be
merging a PR for every one of those trade decisions. We need to use the other sanction paths that we already
designed, and that's what needs to be hooked up here."

Pins: one ``macro_entry`` ask per (brief, trade) with the trade's numbers and accounts; expiry = the entry window capped
at the hold's expiry (never the 15-min default); decide() records VM-locally with source + words and is decide-once;
desk_intake offers an ask per hold, releases from a VM decision, never holds an off-list symbol, keeps reading the
merged approvals.jsonl answers; the manager's relay (ops ``macro-approval``) reaches decide(source="manager"); the
rows watcher re-runs the intake when an answer arrives.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402
from src.runtime import ops_actions as ops  # noqa: E402
from src.runtime import trade_approvals as ta  # noqa: E402

JUDGED = datetime(2026, 11, 29, 21, 0, tzinfo=timezone.utc)
NOW = JUDGED + timedelta(minutes=13)


def _trade(sym="BTCUSDT", vc="perp", side="long", gt=3):
    return {"proposal": {"symbol": sym, "venue_class": vc, "side": side, "timeframe": "1d", "horizon_bars": 5,
                         "entry": {"type": "limit", "level": 58800, "good_till_bars": gt},
                         "stop": {"level": 56800}, "tp": {"level": 62300, "p_hit": 0.31}, "expected_r_net": 0.12},
            "judge_prior": 0.31, "catalyst": "crypto washout", "invalidation": "close below 56,800",
            "management": {"design": "d"}}


def _brief(bid="DMB-20261129T2100Z", trades=None):
    return {"schema": "desk_macro_brief/1", "brief_id": bid, "judged_at": JUDGED.isoformat(), "supersedes": None,
            "packet_path": "p", "packet_sha": "s", "trades": trades or [_trade()]}


def _offer(root, brief=None, i=0, **kw):
    sent = []
    res = ta.offer_macro(brief or _brief(), i, accounts=["bybit_2", "bybit_portfolio"],
                         send=lambda text, kb: sent.append((text, kb)) or True, fallback=lambda t: False,
                         now=kw.pop("now", NOW), root=root, **kw)
    return res, sent


# ─────────────────────────────────────────────── trade_approvals: the macro_entry kind

def test_offer_creates_one_ask_with_the_trade_and_buttons(tmp_path):
    res, sent = _offer(tmp_path)
    assert res["state"] == "offered" and res["sent"] is True
    ask = ta.read_pending(tmp_path)["asks"][res["token"]]
    assert ask["kind"] == ta.MACRO_KIND and ask["review_id"] == "macro:DMB-20261129T2100Z/T1"
    assert (ask["symbol"], ask["side"], ask["entry"], ask["stop"], ask["tp"]) == ("BTCUSDT", "long", 58800, 56800, 62300)
    assert ask["judge_prior"] == 0.31 and ask["expected_r_net"] == 0.12 and ask["accounts"] == ["bybit_2", "bybit_portfolio"]
    text, kb = sent[0]
    assert "REAL MONEY LONG BTCUSDT" in text and "bybit_2" in text and "judge_prior 0.31" in text
    assert kb["inline_keyboard"][0][0]["callback_data"] == f"tapv:a:{res['token']}"
    again, sent2 = _offer(tmp_path)
    assert again["state"] == "already_offered" and again["token"] == res["token"] and sent2 == []


def test_expiry_is_the_entry_window_capped_at_the_hold_never_15_minutes(tmp_path):
    # a perp's daily bars are calendar days: 3 bars = 3 days after judged_at
    res, _ = _offer(tmp_path)
    assert res["expires_at"] == "2026-12-02T21:00:00Z"
    # an ETF's 3 daily bars are trading days -> ceil(3 * 7 / 5) = 5 calendar days
    assert ta.macro_expiry(_brief(), _trade("GLD", "etf")) == JUDGED + timedelta(minutes=-(-3 * 1440 * 7 // 5))
    # capped at the hold's own expiry
    cap = JUDGED + timedelta(days=1)
    res2, _ = _offer(tmp_path / "b", expires_at=cap)
    assert res2["expires_at"] == "2026-11-30T21:00:00Z"


def test_decide_records_vm_locally_once_with_source_and_words(tmp_path):
    res, _ = _offer(tmp_path)
    out = ta.decide(res["token"], "approve", authorised=True, source="manager", quote="[email] T2 yes",
                    now=NOW + timedelta(hours=1), root=tmp_path)
    assert out["outcome"] == "approved" and "desk intake" in out["reply"]
    recs = ta.macro_decisions(tmp_path)
    r = recs[("DMB-20261129T2100Z", "T1")]
    assert r["decision"] == "approve" and r["source"] == "manager" and r["quote"] == "[email] T2 yes"
    assert r["quote_kind"] == "operator_words" and r["by"] == "operator"
    # decide-once: the Telegram tap afterwards reads already_approved and records nothing more
    again = ta.handle_callback(f"tapv:r:{res['token']}", authorised=True, now=NOW + timedelta(hours=2), root=tmp_path)
    assert again["outcome"] == "already_approved"
    assert len((tmp_path / ta.MACRO_DECISIONS).read_text().splitlines()) == 1
    # no directed record is ever written for a macro ask
    assert not (ta.spool_root(tmp_path)).exists()


def test_a_button_reject_is_recorded_with_a_button_quote(tmp_path):
    res, _ = _offer(tmp_path)
    out = ta.handle_callback(f"tapv:r:{res['token']}", authorised=True, now=NOW, root=tmp_path)
    assert out["outcome"] == "rejected"
    r = ta.macro_decisions(tmp_path)[("DMB-20261129T2100Z", "T1")]
    assert r["decision"] == "reject" and r["source"] == "telegram" and r["quote_kind"] == "button"


def test_a_late_answer_is_expired_and_records_nothing(tmp_path):
    res, _ = _offer(tmp_path)
    out = ta.decide(res["token"], "approve", authorised=True, source="spa", now=NOW + timedelta(days=4), root=tmp_path)
    assert out["outcome"] == "expired" and ta.macro_decisions(tmp_path) == {}


def test_unauthorised_never_decides(tmp_path):
    res, _ = _offer(tmp_path)
    assert ta.handle_callback(f"tapv:a:{res['token']}", authorised=False, now=NOW, root=tmp_path)["outcome"] == "unauthorized"
    assert ta.macro_decisions(tmp_path) == {}


def test_find_token_by_trade_id(tmp_path):
    res, _ = _offer(tmp_path)
    assert ta.find_token("DMB-20261129T2100Z/T1", tmp_path) == res["token"]
    assert ta.find_token(res["token"], tmp_path) == res["token"]
    assert ta.find_token("DMB-20261129T2100Z/T9", tmp_path) is None


# ─────────────────────────────────────────────── desk_intake: hold -> ask -> VM decision -> release

def _write(dirp: Path, b):
    dirp.mkdir(exist_ok=True)
    (dirp / f"{b['brief_id']}.json").write_text(json.dumps(b))


ACCOUNTS = {"accounts": {"bybit_2": {"exchange": "bybit", "strategies": ["claude_desk_macro"]},
                         "alpaca_live": {"exchange": "alpaca", "strategies": ["claude_desk_macro"]},
                         "bybit_1": {"exchange": "bybit", "strategies": ["claude_desk"]}}}


def _run(briefs, logs, ta_root, **kw):
    offers = kw.pop("offers", [])

    def offer_fn(b, i, **k):
        offers.append((b["brief_id"], i, k["accounts"]))
        return ta.offer_macro(b, i, accounts=k["accounts"], expires_at=k["expires_at"], now=k["now"],
                              send=lambda *_: True, fallback=lambda _t: False, root=ta_root)

    base = dict(apply=True, root=briefs, logs=logs, now_fn=lambda: NOW,
                mandates_fn=lambda: {"mandates": [{"id": "MD-TRADE-DESK", "functions": {"entry_generation": {}}}]},
                leg_fn=lambda: True, accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: ["BTCUSDT", "ETHUSDT", "USO", "GLD"],
                approvals_fn=lambda: di.merged_approvals({}, ta.macro_decisions(ta_root)),
                rm_symbols_fn=lambda: ["BTCUSDT", "ETHUSDT", "GLD"], offer_fn=offer_fn)
    base.update(kw)
    return di.run_macro_pass(**base)


def _rm(logs):
    p = logs / "accepted_proposals.jsonl"
    return [r for r in (json.loads(x) for x in p.read_text().splitlines()) if r.get("book") == "real_money"] if p.exists() else []


def _log(logs):
    return [json.loads(x) for x in (logs / "intake.jsonl").read_text().splitlines()]


def test_intake_asks_per_trade_skips_off_list_and_releases_on_a_vm_approval(tmp_path):
    briefs, logs, tar = tmp_path / "b", tmp_path / "l", tmp_path / "ta"
    logs.mkdir()
    briefs.mkdir()
    _run(briefs, logs, tar)                                     # seed (empty)
    _write(briefs, _brief(trades=[_trade("USO", "etf"), _trade("BTCUSDT"), _trade("ETHUSDT", side="short")]))
    offers = []
    st = _run(briefs, logs, tar, offers=offers)
    # USO is off the claude_desk_macro roster: paper only, NO real-money hold and NO ask
    assert st["verdicts"]["held_for_operator"] == 2 and st["verdicts"]["asked_operator"] == 2 and st["held"] == 2
    assert [(o[1], o[2]) for o in offers] == [(1, ["bybit_2"]), (2, ["bybit_2"])]   # each group trade asked on its own
    assert not any(r["decision_id"].startswith("DMB-20261129T2100Z/T1#") for r in _log(logs))
    pend = ta.read_pending(tar)["asks"]
    assert sorted(a["trade"] for a in pend.values()) == ["T2", "T3"]
    # a second pass offers nothing new (idempotent per brief/trade)
    offers2 = []
    _run(briefs, logs, tar, offers=offers2)
    assert offers2 == [] and _rm(logs) == []
    # the operator taps Approve on T2 (Telegram): VM-local, no repo file; the next pass releases it
    t2 = ta.find_token("DMB-20261129T2100Z/T2", tar)
    assert ta.handle_callback(f"tapv:a:{t2}", authorised=True, now=NOW + timedelta(minutes=5), root=tar)["outcome"] == "approved"
    st = _run(briefs, logs, tar, now_fn=lambda: NOW + timedelta(minutes=6))
    rows = _rm(logs)
    assert st["verdicts"] == {"accepted_real_money": 1} and st["held"] == 1
    assert rows[0]["decision_id"] == "DMB-20261129T2100Z/T2#real_money" and rows[0]["approval"]["source"] == "telegram"
    assert rows[0]["approval"]["token"] == t2
    # T3 rejected from the SPA -> dropped
    t3 = ta.find_token("DMB-20261129T2100Z/T3", tar)
    ta.decide(t3, "reject", authorised=True, source="spa", now=NOW + timedelta(minutes=7), root=tar)
    st = _run(briefs, logs, tar, now_fn=lambda: NOW + timedelta(minutes=8))
    assert st["verdicts"] == {"declined_by_operator": 1} and st["held"] == 0 and len(_rm(logs)) == 1


def test_an_unanswered_hold_expires_at_the_ask_window(tmp_path):
    briefs, logs, tar = tmp_path / "b", tmp_path / "l", tmp_path / "ta"
    logs.mkdir()
    briefs.mkdir()
    _run(briefs, logs, tar)
    _write(briefs, _brief())
    _run(briefs, logs, tar)
    # the ask's window (3 days) ends before the hold's own (ceil(3*7/5)+1 = 6 days)
    st = _run(briefs, logs, tar, now_fn=lambda: JUDGED + timedelta(days=3, minutes=1))
    assert st["verdicts"] == {"expired_awaiting_operator": 1} and st["held"] == 0


def test_back_compat_a_merged_approvals_jsonl_answer_still_releases(tmp_path):
    """Tonight's #30362 answers (comms/desk/macro/approvals.jsonl) keep working: the repo file is a second source."""
    briefs, logs, tar = tmp_path / "b", tmp_path / "l", tmp_path / "ta"
    logs.mkdir()
    briefs.mkdir()
    _run(briefs, logs, tar)
    _write(briefs, _brief(trades=[_trade("USO", "etf"), _trade("BTCUSDT")]))
    _run(briefs, logs, tar)
    ap = tmp_path / "approvals.jsonl"
    ap.write_text(json.dumps({"schema": "desk_macro_approval/1", "at": "2026-11-29T21:13:19Z",
                              "brief_id": "DMB-20261129T2100Z", "trade": "T2", "symbol": "BTCUSDT",
                              "decision": "approve", "by": "operator", "channel": "popup",
                              "quote": "Both, equal risk"}) + "\n")
    st = _run(briefs, logs, tar, approvals_fn=lambda: di.merged_approvals(di.macro_approvals(ap), ta.macro_decisions(tar)))
    assert st["verdicts"] == {"accepted_real_money": 1}
    assert _rm(logs)[0]["approval"]["quote"] == "Both, equal risk"


def test_back_compat_a_pre_existing_hold_gets_its_ask_and_an_off_list_hold_is_dropped(tmp_path):
    """Holds written before this change (no ask_token) get an ask on the next pass; the USO hold is dropped."""
    briefs, logs, tar = tmp_path / "b", tmp_path / "l", tmp_path / "ta"
    logs.mkdir()
    briefs.mkdir()
    _write(briefs, _brief(trades=[_trade("USO", "etf"), _trade("BTCUSDT")]))
    exp = (JUDGED + timedelta(days=6)).isoformat()
    (logs / "intake_macro_state.json").write_text(json.dumps({"seen": ["DMB-20261129T2100Z/T1", "DMB-20261129T2100Z/T2"],
        "held": {f"DMB-20261129T2100Z/T{n}": {"held_at": NOW.isoformat(), "brief_id": "DMB-20261129T2100Z",
                                              "expires_at": exp} for n in (1, 2)}}))
    st = _run(briefs, logs, tar)
    assert st["verdicts"] == {"dropped": 1, "asked_operator": 1} and st["held"] == 1
    assert [a["trade"] for a in ta.read_pending(tar)["asks"].values()] == ["T2"]


def test_merged_approvals_takes_the_later_answer():
    repo = {("B", "T1"): {"at": "2026-11-29T21:13:19Z", "decision": "approve", "by": "operator"}}
    vm = {("B", "T1"): {"at": "2026-11-29T22:00:00Z", "decision": "reject", "by": "operator", "source": "telegram"}}
    assert di.merged_approvals(repo, vm)[("B", "T1")]["decision"] == "reject"
    old_vm = {("B", "T1"): dict(vm[("B", "T1")], at="2026-11-29T20:00:00Z")}
    assert di.merged_approvals(repo, old_vm)[("B", "T1")]["decision"] == "approve"


def test_real_money_accounts_by_venue():
    assert di.real_money_accounts(ACCOUNTS, "perp") == ["bybit_2"]
    assert di.real_money_accounts(ACCOUNTS, "etf") == ["alpaca_live"]


# ─────────────────────────────────────────────── the manager's relay: ops macro-approval -> decide(source=manager)

def test_ops_macro_approval_is_tier2_and_validates():
    spec = ops.REGISTRY["macro-approval"]
    assert spec.tier == 2
    _, errs = spec.validate({"ask": "DMB-20261129T2100Z/T2", "choice": "approve", "channel": "email"})
    assert errs == []
    _, errs = spec.validate({"ask": "rm -rf /", "choice": "maybe", "extra": 1})
    assert len(errs) == 3


def test_ops_macro_approval_without_a_quote_waits_and_with_one_queues(tmp_path):
    body = {"action": "macro-approval", "params": {"ask": "DMB-20261129T2100Z/T2", "choice": "approve"},
            "session": "Manager Session 2026-11-29d", "reason": "relay"}
    assert ops.submit(body, root=tmp_path, now=NOW)["state"] == ops.AWAITING
    job = ops.submit(dict(body, operator_quote="T2 approve"), root=tmp_path, now=NOW)
    assert job["state"] == ops.QUEUED and job["authority"] == "operator_quote"


def test_run_macro_approval_reaches_decide_as_manager(tmp_path, monkeypatch):
    # run_macro_approval -> decide() reads the wall clock; pin it to NOW so the fixture ask (expires 2026-12-02T21:00Z)
    # does not go stale with the calendar (red on main from 2026-12-02 21:00Z).
    monkeypatch.setattr(ta, "_now", lambda: NOW)
    res, _ = _offer(tmp_path, brief=_brief(trades=[_trade("USO", "etf"), _trade("BTCUSDT")]), i=1)
    job = {"job_id": "OPS-x", "params": {"ask": "DMB-20261129T2100Z/T2", "choice": "approve", "channel": "email"},
           "operator_quote": "Approve T2 please"}
    out = ops.run_macro_approval(job, ta_root=tmp_path)
    assert out["exit"] == 0 and out["outcome"] == "approved" and out["token"] == res["token"]
    r = ta.macro_decisions(tmp_path)[("DMB-20261129T2100Z", "T2")]
    assert r["source"] == "manager" and r["quote"] == "[email] Approve T2 please"
    assert ops.run_macro_approval(job, ta_root=tmp_path)["outcome"] == "already_approved"
    missing = dict(job, params=dict(job["params"], ask="DMB-20261129T2100Z/T7"))
    assert ops.run_macro_approval(missing, ta_root=tmp_path)["exit"] == 2


def test_run_macro_approval_refuses_a_trade_ask(tmp_path):
    from tests.test_trade_approvals import _row
    r = ta.offer(_row(), send=lambda *_: True, fallback=lambda _t: False, now=NOW, root=tmp_path)
    job = {"job_id": "OPS-x", "params": {"ask": r["token"], "choice": "approve", "channel": "chat"}, "operator_quote": "q"}
    out = ops.run_macro_approval(job, ta_root=tmp_path)
    assert out["exit"] == 2 and "not a macro_entry ask" in out["detail"]


# ─────────────────────────────────────────────── the rows watcher re-runs the intake on an answer

def test_watcher_reruns_the_intake_when_an_answer_lands_or_a_hold_is_open(tmp_path):
    from src.runtime import live_review_rows_watch as w
    calls = []
    files = [(("a.json", 1.0),)]
    run = lambda **k: w.run_macro_pass(files_fn=lambda: files[0], intake=lambda: calls.append(1) or {"exit": 0},  # noqa: E731
                                       logs=tmp_path, **k)
    t0 = NOW
    run(now_fn=lambda: t0, held_fn=lambda: 0)
    assert run(now_fn=lambda: t0 + timedelta(minutes=1), held_fn=lambda: 0)["intake"] == "unchanged"
    files[0] = (("a.json", 1.0), ("macro_decisions.jsonl", 5.0))      # a Telegram / SPA / manager answer
    assert run(now_fn=lambda: t0 + timedelta(minutes=2), held_fn=lambda: 0)["intake"] == "ran"
    # an open hold re-runs every MACRO_HELD_RERUN_S even with no file change (expiry, ask retry)
    assert run(now_fn=lambda: t0 + timedelta(minutes=3), held_fn=lambda: 1)["intake"] == "unchanged"
    st = run(now_fn=lambda: t0 + timedelta(minutes=2, seconds=w.MACRO_HELD_RERUN_S), held_fn=lambda: 1)
    assert st["intake"] == "ran" and st["reason"] == "held_rerun" and len(calls) == 3


def test_macro_files_watches_the_answer_sources():
    import inspect
    from src.runtime import live_review_rows_watch as w
    src = inspect.getsource(w.macro_files)
    assert "approvals.jsonl" in src and "macro_decisions.jsonl" in src


def test_an_approve_with_no_new_brief_and_no_desk_tip_change_releases_end_to_end(tmp_path):
    """Manager requirement (c): the answer alone (no brief file change, no desk/decisions tip move) produces
    accepted_real_money, through the watcher's macro pass whose file key includes the VM-local answer file."""
    from src.runtime import live_review_rows_watch as w
    briefs, logs, tar, wl = tmp_path / "b", tmp_path / "l", tmp_path / "ta", tmp_path / "w"
    for d in (logs, briefs, wl):
        d.mkdir()
    _run(briefs, logs, tar)
    _write(briefs, _brief())
    clock = [NOW]

    def files():
        out = [(p.name, p.stat().st_mtime) for p in briefs.glob("*.json")]
        f = tar / ta.MACRO_DECISIONS
        if f.exists():
            out.append((f.name, f.stat().st_mtime_ns))
        return tuple(sorted(out))

    def intake():
        st = _run(briefs, logs, tar, now_fn=lambda: clock[0])
        return {"exit": 0, "new": st.get("new"), "verdicts": st.get("verdicts")}

    def wpass():
        return w.run_macro_pass(files_fn=files, intake=intake, now_fn=lambda: clock[0], logs=wl, held_fn=lambda: 0)

    assert wpass()["verdicts"]["asked_operator"] == 1                     # the brief lands: hold + ask
    clock[0] += timedelta(minutes=1)
    assert wpass()["intake"] == "unchanged"                              # nothing new: no pass
    tok = ta.find_token("DMB-20261129T2100Z/T1", tar)
    ta.handle_callback(f"tapv:a:{tok}", authorised=True, now=clock[0], root=tar)
    clock[0] += timedelta(seconds=2)
    st = wpass()                                                         # only the answer file changed
    assert st["intake"] == "ran" and st["verdicts"] == {"accepted_real_money": 1}
    assert _rm(logs)[0]["decision_id"] == "DMB-20261129T2100Z/T1#real_money"


def test_the_direct_tick_watches_the_answer_file():
    import inspect
    from src.runtime import live_review_rows_watch as w
    assert "macro_decisions_mtime()" in inspect.getsource(w._direct_loop)
