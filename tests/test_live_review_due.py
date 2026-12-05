"""LTR-1: live_review_due -- the L0 due computation, route and gate client."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import yaml

from src.runtime import live_review_due as lrd

NOW = datetime(2026, 10, 25, 14, 4, tzinfo=timezone.utc)
CFG_LIVE = lrd.load_config()
# the pre-existing cases pin the trigger events; the judgement slot (DESK-AM-REFOCUS) has its own cases below
CFG = {**CFG_LIVE, "events": {k: v for k, v in CFG_LIVE["events"].items() if k != "judgement_cadence"}}


def row(**kw):
    base = {"order_package_id": "pkg-1", "strategy": "ada_pullback_2h",
            "account_id": "bybit_2", "symbol": "ADAUSDT", "direction": "short",
            "open_r": 0.2, "peak_r": 0.3, "giveback_r": 0.1, "r_to_target": 3.0, "peak_state": "measured",
            "updated_at": NOW.isoformat(), "lifecycle": "open"}
    base.update(kw)
    return base


def review(pkg="pkg-1", event="daily_floor", level="x", at=NOW - timedelta(hours=30), peak=None):
    return {"order_package_id": pkg, "reviewed_at": at.isoformat(),
            "trigger": {"event": event, "level": level}, "state": {"peak_r": peak}}


def events(res):
    return [[e["event"] for e in d["events"]] for d in res["due"]]


def test_config_floor_accounts_exist_in_accounts_yaml():
    accts = yaml.safe_load(open("config/accounts.yaml"))["accounts"]
    for a in CFG["events"]["daily_floor"]["accounts"]:
        assert a in accts


def test_quiet_reviewed_package_is_not_due():
    res = lrd.compute_due([row()], [review(at=NOW - timedelta(hours=3))], CFG, NOW)
    assert res["due_count"] == 0 and res["due"] == []


def test_never_reviewed_real_money_is_due_daily_floor():
    assert events(lrd.compute_due([row()], [], CFG, NOW)) == [["daily_floor"]]


def test_floor_applies_to_paper_and_soak_accounts():
    # Operator 2026-10-26 "All accounts now" (MD-TRADE-DESK): paper and soak books are
    # floored too. Before that this test pinned bybit_1 as NOT floored.
    assert events(lrd.compute_due([row(account_id="bybit_1")], [], CFG, NOW)) == [["daily_floor"]]


def test_floor_not_applied_to_an_account_off_the_list():
    assert lrd.compute_due([row(account_id="oanda_practice")], [], CFG, NOW)["due_count"] == 0


def test_r_milestone_fires_once_per_level():
    r = row(open_r=2.4, peak_r=2.5, giveback_r=0.1)
    seen = [review(at=NOW - timedelta(hours=3), event="r_milestone", level=2, peak=2.5)]
    assert lrd.compute_due([r], seen, CFG, NOW)["due_count"] == 0  # 2 == "2.0"
    seen = [review(at=NOW - timedelta(hours=5), event="r_milestone", level=2, peak=2.5)]
    r3 = row(open_r=3.1, peak_r=3.2, giveback_r=0.1)
    res = lrd.compute_due([r3], seen, CFG, NOW)
    assert res["due"][0]["events"][0]["level"] == 3.0


def test_cooldown_one_review_per_closed_bar_but_exempt_events_fire():
    bar = lrd.bar_start(NOW, 7200)
    # a REACTIVE review (any trigger but a scheduled slot) at bar open starts the cooldown
    just = review(at=bar + timedelta(minutes=1), event="swing", level="s", peak=2.0)
    r = row(open_r=1.4, peak_r=2.6, giveback_r=1.2)  # new_peak + giveback + milestone
    res = lrd.compute_due([r], [just], CFG, NOW)
    # LTR-PROFIT-TRIGGER-COOLDOWN: the profit triggers are exempt now, each still deduped per level
    assert sorted(events(res)[0]) == ["giveback", "new_peak", "r_milestone"]
    # the reactive review is what starts the cooldown; a scheduled one does not
    idx = lrd._review_index([just, review(at=bar + timedelta(minutes=2), event="judgement_cadence", level="x", peak=2.0)])
    pkg = just["order_package_id"]
    assert idx[pkg]["last_event"] == lrd._parse_ts(just["reviewed_at"])
    assert idx[pkg]["last"] > idx[pkg]["last_event"]
    only_sched = lrd._review_index([review(at=bar + timedelta(minutes=2), event="daily_floor", level="x", peak=2.0)])
    assert only_sched[pkg]["last_event"] is None


def test_a_scheduled_review_at_bar_open_does_not_start_the_cooldown():
    """pkg-e2784b 2026-12-05: the 12:03Z judgement slot review must not suppress r_milestone / new_peak."""
    bar = lrd.bar_start(NOW, 7200)
    for ev in ("judgement_cadence", "daily_floor"):
        slot = review(at=bar + timedelta(minutes=3), event=ev, level="slot", peak=0.7)
        r = row(open_r=1.8, peak_r=1.8, giveback_r=0.0)
        res = lrd.compute_due([r], [slot], CFG, NOW)
        assert sorted(events(res)[0]) == ["new_peak", "r_milestone"], ev


def test_each_profit_level_still_fires_once():
    bar = lrd.bar_start(NOW, 7200)
    slot = review(at=bar + timedelta(minutes=3), event="judgement_cadence", level="slot", peak=0.7)
    r = row(open_r=1.8, peak_r=1.8, giveback_r=0.0)
    first = lrd.compute_due([r], [slot], CFG, NOW)
    assert "r_milestone" in events(first)[0]
    answered = review(at=NOW - timedelta(minutes=2), event="r_milestone", level=1, peak=1.8)
    again = lrd.compute_due([r], [slot, answered], CFG, NOW)
    assert again["due_count"] == 0   # level 1 answered, the peak is not 0.5R past the last reviewed one
    higher = lrd.compute_due([row(open_r=2.1, peak_r=2.1, giveback_r=0.0)], [slot, answered], CFG, NOW)
    assert [e["level"] for e in higher["due"][0]["events"] if e["event"] == "r_milestone"] == [2.0]


def test_new_peak_needs_a_baseline_and_a_step():
    prior = [review(at=NOW - timedelta(hours=5), peak=1.0, level="z")]
    ok = lrd.compute_due([row(open_r=0.5, peak_r=1.6, giveback_r=0.1)], prior, CFG, NOW)
    assert "new_peak" in events(ok)[0]
    no = lrd.compute_due([row(open_r=0.5, peak_r=1.4, giveback_r=0.1)], prior, CFG, NOW)
    assert no["due_count"] == 0


def test_giveback_threshold_is_max_of_floor_and_fraction():
    prior = [review(at=NOW - timedelta(hours=5), peak=4.0, level="z")]
    # peak 4 -> need max(0.5, 1.2)=1.2 ; giveback 1.0 is not enough
    res = lrd.compute_due([row(open_r=3.0, peak_r=4.0, giveback_r=1.0, r_to_target=1.0)],
                          prior, CFG, NOW)
    assert all("giveback" not in e for e in events(res))
    res = lrd.compute_due([row(open_r=2.7, peak_r=4.0, giveback_r=1.3, r_to_target=1.0)],
                          prior, CFG, NOW)
    assert "giveback" in events(res)[0]


def test_near_target():
    prior = [review(at=NOW - timedelta(hours=5), level="z")]
    res = lrd.compute_due([row(r_to_target=0.3)], prior, CFG, NOW)
    assert events(res) == [["near_target"]]


def test_stale_telemetry_flagged():
    old = (NOW - timedelta(hours=2)).isoformat()
    res = lrd.compute_due([row(updated_at=old)], [], CFG, NOW)
    assert res["due"][0]["telemetry_stale"] is True


def test_timeframe_from_suffix():
    assert lrd.timeframe_seconds("trend_donchian_sol_4h", "2h") == 14400
    assert lrd.timeframe_seconds("x_1d", "2h") == 86400
    assert lrd.timeframe_seconds("weird", "2h") == 7200


# collapsed-state: measured -- fixture rows carry the measured peak state; since 2026-11-26 the production
# reader DOES branch on it: new_peak / giveback fire only on peak_state == measured.
def _db(path, rows):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, status TEXT)")
    c.execute("INSERT INTO trades VALUES (7, 'open')")
    cols = ("order_package_id,trade_id,strategy,symbol,account_id,direction,open_r,peak_r,"
            "peak_state,giveback_r,r_to_target,updated_at")
    c.execute(f"CREATE TABLE position_telemetry ({cols}, terminal_state, levers)")
    for r in rows:
        c.execute(f"INSERT INTO position_telemetry ({cols}) VALUES ({','.join('?' * 12)})", r)
    c.commit()
    c.close()


def test_payload_looked_zero_vs_could_not_look(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              0.2, 0.3, "measured", 0.1, 3.0, NOW.isoformat())])
    rv = tmp_path / "r.jsonl"
    rv.write_text(json.dumps(review(at=NOW - timedelta(hours=1))) + "\n")
    out = lrd.live_review_due(db_path=db, reviews_path=str(rv), now=NOW)
    assert out["read_state"] == "looked" and out["due_count"] == 0 and out["open_count"] == 1
    assert out["reviews_state"] == "read" and "mechanics_venue_tp" in out["events_not_evaluated"]
    bad = lrd.live_review_due(db_path=str(tmp_path / "missing.db"), reviews_path=str(rv), now=NOW)
    assert bad["read_state"] == "could_not_look"
    assert bad["due_count"] is None and bad["open_count"] is None and bad["reason"]


def test_absent_reviews_is_reported_not_hidden(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              0.2, 0.3, "measured", 0.1, 3.0, NOW.isoformat())])
    out = lrd.live_review_due(db_path=db, reviews_path=str(tmp_path / "none.jsonl"), now=NOW)
    assert out["reviews_state"] == "absent" and out["due_count"] == 1


def test_cli_exit_codes(tmp_path):
    def run(doc):
        p = tmp_path / "d.json"
        p.write_text(json.dumps(doc))
        return subprocess.run([sys.executable, "scripts/ops/live_review_due.py",
                               "--from-file", str(p)], capture_output=True, text=True)
    r = run({"read_state": "looked", "due_count": 0, "open_count": 3})
    assert r.returncode == 10 and r.stdout.count("\n") == 1
    r = run({"read_state": "could_not_look", "due_count": None, "reason": "boom"})
    assert r.returncode == 11 and "boom" in r.stderr
    r = run({"read_state": "looked", "due_count": 1, "due": [{"order_package_id": "p"}]})
    assert r.returncode == 0 and "order_package_id" in r.stdout


def test_route_requires_diag_token():
    from fastapi.testclient import TestClient
    from src.web.api.main import app
    r = TestClient(app).get("/api/diag/live_review_due")
    assert r.status_code in (401, 503)


# ---- LTR-DUE-TELEMETRY-LESS: open packages with no telemetry row are listed, never dropped ----
def _journal(path, packages, trades=()):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE order_packages (order_package_id, strategy_name, symbol, direction, status)")
    c.execute("DROP TABLE IF EXISTS trades")
    c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, status, order_package_id, strategy_name, "
              "symbol, direction, account_id)")
    for p in packages:
        c.execute("INSERT INTO order_packages VALUES (?,?,?,?,?)", p)
    for t in trades:
        c.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?)", t)
    c.commit()
    c.close()


def _telemetry_less_db(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              0.2, 0.3, "measured", 0.1, 3.0, NOW.isoformat())])
    _journal(db,
             [("pkg-1", "ada_pullback_2h", "ADAUSDT", "short", "open"),
              ("pkg-2", "xrp_squeeze_1h", "XRPUSDT", "long", "open"),
              ("pkg-3", "old_leg_1h", "BTCUSDT", "long", "closed")],
             [(7, "open", "pkg-1", "ada_pullback_2h", "ADAUSDT", "short", "bybit_2"),
              (9, "open", "pkg-4", "eth_fade_1h", "ETHUSDT", "short", "bybit_2")])
    return db


def test_open_count_includes_telemetry_less_packages(tmp_path):
    db = _telemetry_less_db(tmp_path)
    rv = tmp_path / "r.jsonl"
    rv.write_text(json.dumps(review(at=NOW - timedelta(hours=1))) + "\n")
    out = lrd.live_review_due(db_path=db, reviews_path=str(rv), now=NOW)
    assert out["read_state"] == "looked"
    # telemetry-open pkg-1 + journal-open pkg-2 (order_packages) + pkg-4 (trades only); pkg-3 closed
    assert out["open_count"] == 3 and out["open_count_complete"] is True
    less = {p["order_package_id"]: p for p in out["telemetry_less"]}
    assert set(less) == {"pkg-2", "pkg-4"}
    for p in less.values():
        assert p["telemetry_state"] == "telemetry_absent"
        assert {e["event"] for e in p["events_could_not_look"]} == set(lrd.TELEMETRY_EVENTS)
        assert all(e["reason"] == "telemetry_absent" for e in p["events_could_not_look"])


def test_telemetry_less_real_money_package_can_be_due_on_daily_floor(tmp_path):
    db = _telemetry_less_db(tmp_path)
    out = lrd.live_review_due(db_path=db, reviews_path=str(tmp_path / "none.jsonl"), now=NOW)
    due = {d["order_package_id"]: d for d in out["due"]}
    assert "pkg-4" in due  # bybit_2 trade row, never reviewed -> daily_floor needs no telemetry
    # + the DESK-AM-REFOCUS judgement slot, which also needs no telemetry
    # the judgement slot rides along only while the shipped config declares hours for the leg's timeframe
    shipped_slots = (lrd.load_config()["events"].get("judgement_cadence") or {}).get("hours_by_timeframe") or {}
    want = ["daily_floor"] + (["judgement_cadence"] if shipped_slots else [])
    assert [e["event"] for e in due["pkg-4"]["events"]] == want
    assert due["pkg-4"]["telemetry_state"] == "telemetry_absent"
    assert due["pkg-4"]["telemetry_stale"] is None
    assert "pkg-2" not in due  # no account known -> no floor; still listed, not dropped
    assert "pkg-2" in {p["order_package_id"] for p in out["telemetry_less"]}


def test_journal_unreadable_is_not_an_empty_open_set(tmp_path):
    db = str(tmp_path / "j.db")  # telemetry table only: no order_packages / trades
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              0.2, 0.3, "measured", 0.1, 3.0, NOW.isoformat())])
    out = lrd.live_review_due(db_path=db, reviews_path=str(tmp_path / "none.jsonl"), now=NOW)
    assert out["open_count"] == 1 and out["open_count_complete"] is False
    assert out["journal_open_state"] == "could_not_look" and out["journal_open_reason"]
    assert out["telemetry_less"] == []


# ---------------------------------------------------------------- mechanics dedupe (GLD wedge)
# Operator 2026-10-26: a wedged paper package must not be re-reviewed every bar. The review
# rows of that period carry a null trigger.level (the schema said number|null), so the
# dedupe is inferred from the row's evidence and re-surfaces only when the evidence moves.
def _gld_row():
    return row(order_package_id="pkg-gld", strategy="gld_pullback_1h", account_id="alpaca_paper",
               symbol="GLD", direction="long", telemetry_absent=True)


def _gld_ctx(venue_sl=416.09, pkg_sl=414.53875):
    return {"pkg-gld": {
        "venue": {"state": "read", "pkg_sl": pkg_sl, "pkg_tp": None, "meta_atr": 2.0925,
                  "snapshots": [{"account_id": "alpaca_paper", "read_state": "measured",
                                 "venue_sl": venue_sl, "ref_sl": pkg_sl,
                                 "read_at": NOW.isoformat()}]},
        "history": []}}


def _flag(event="manual", level=None, evidence="alpaca_paper: venue SL 416.09 != package SL 414.53875",
          sl=414.53875, at=NOW - timedelta(minutes=50), verdict="mismatch", action="flag_mechanics"):
    return {"order_package_id": "pkg-gld", "reviewed_at": at.isoformat(),
            "trigger": {"event": event, "level": level},
            "mechanics": {"verdict": verdict, "evidence": evidence},
            "recommendation": {"action": action}, "state": {"sl": sl, "tp": 461.32723, "peak_r": None}}


def _mech_due(reviews, ctx=None):
    res = lrd.compute_due([_gld_row()], reviews, CFG, NOW, market=ctx or _gld_ctx())
    return [(e["event"], e["level"]) for d in res["due"] for e in d["events"] if e["event"] == "mechanics"]


def test_gld_wedge_is_due_once_then_quiet_on_an_unchanged_repeat():
    assert _mech_due([]) == [("mechanics", "venue_sl_diverges")]
    for ev, lv in (("manual", None), ("mechanics", None), ("mechanics", "venue_sl_diverges")):
        assert _mech_due([_flag(ev, lv)]) == [], (ev, lv)  # null-level history rows too
    many = [_flag(at=NOW - timedelta(hours=h)) for h in range(1, 11)]
    assert _mech_due(many) == []


def test_gld_wedge_is_due_again_when_the_venue_stop_changes():
    assert _mech_due([_flag()], _gld_ctx(venue_sl=417.5)) == [("mechanics", "venue_sl_diverges")]
    assert _mech_due([_flag()], _gld_ctx(pkg_sl=413.9)) == [("mechanics", "venue_sl_diverges")]
    # ... and quiet again once that new state has been answered
    again = [_flag(), _flag("mechanics", "venue_sl_diverges", "alpaca_paper: venue SL 417.5 != package SL 414.53875")]
    assert _mech_due(again, _gld_ctx(venue_sl=417.5)) == []


def test_cleared_mismatch_forgets_the_answer():
    ok = _flag(verdict="match", action="hold", evidence="venue matches", at=NOW - timedelta(minutes=20))
    assert _mech_due([_flag(), ok]) == [("mechanics", "venue_sl_diverges")]


def test_a_later_review_that_is_not_a_mechanics_answer_does_not_reopen_it():
    mkt = review("pkg-gld", "giveback", 1.0, at=NOW - timedelta(minutes=10))
    mkt["mechanics"] = {"verdict": "mismatch", "evidence": "alpaca_paper: venue SL 416.09 != package SL 414.53875"}
    assert _mech_due([_flag(), mkt]) == []


def test_market_events_still_dedupe_on_event_and_level_and_ignore_the_mechanics_rule():
    at = NOW - timedelta(hours=3)
    r = row(open_r=1.2, peak_r=1.2)
    assert lrd.compute_due([r], [review(event="r_milestone", level=1.0, at=at)], CFG, NOW)["due_count"] == 0
    r = row(open_r=2.2, peak_r=2.2)
    res = lrd.compute_due([r], [review(event="r_milestone", level=1.0, at=at)], CFG, NOW)
    assert [e["level"] for d in res["due"] for e in d["events"]] == [2.0]


# --- LTR-DUE-MIRROR-LAG: rows on live-review/rows that main lacks ------------------------------

def _branch(rows):
    return lambda: {"state": "read", "rows": rows, "tip": "abc"}


def _branch_row(rid, at, peak, event="r_milestone", level=2.0):
    r = review(event=event, level=level, at=at, peak=peak)
    r["review_id"] = rid
    return r


def test_branch_only_review_suppresses_rewake_new_peak_and_cooldown(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              2.2, 2.3, "measured", 0.1, 3.0, NOW.isoformat())])
    main = tmp_path / "main.jsonl"
    main.write_text(json.dumps(dict(review(at=NOW - timedelta(hours=30), peak=1.8), review_id="old")) + "\n")
    # main alone: peak 2.3 vs last reviewed 1.8 (>= step_r 0.5) -> new_peak due, no cooldown
    alone = lrd.live_review_due(db_path=db, reviews_path=str(main), now=NOW)
    assert any(e["event"] == "new_peak" for d in alone["due"] for e in d["events"])
    # the 2.14R review exists only on the branch, one bar ago: new_peak is below step_r over it
    # and the package is inside the cooldown bar
    row = _branch_row("br1", NOW - timedelta(minutes=5), 2.14)
    out = lrd.live_review_due(db_path=db, reviews_path=str(main), now=NOW, branch=_branch([row]))
    assert out["branch_state"] == "read" and out["branch_rows_added"] == 1
    assert not any(e["event"] in ("new_peak", "r_milestone") for d in out["due"] for e in d["events"])


def test_branch_rows_dedupe_by_review_id_against_main():
    m = [{"review_id": "a", "order_package_id": "p"}]
    got = lrd.merge_branch_rows(m, [{"review_id": "a", "order_package_id": "p"}, {"review_id": "b"}])
    assert [r["review_id"] for r in got] == ["a", "b"]


def test_branch_read_failure_falls_back_to_main_only(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              0.2, 0.3, "measured", 0.1, 3.0, NOW.isoformat())])
    main = tmp_path / "main.jsonl"
    main.write_text(json.dumps(review(at=NOW - timedelta(hours=1))) + "\n")
    bad = lambda: {"state": "could_not_look", "rows": [], "reason": "branch_ref_absent: x"}  # noqa: E731
    out = lrd.live_review_due(db_path=db, reviews_path=str(main), now=NOW, branch=bad)
    assert out["read_state"] == "looked" and out["reviews_state"] == "read"
    assert out["branch_state"] == "could_not_look" and "branch_ref_absent" in out["branch_reason"]
    boom = lrd.read_branch_rows(git=lambda *a, **k: (1, "no ref"))
    assert boom["state"] == "could_not_look" and boom["rows"] == []
    raising = lrd.read_branch_rows(git=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert raising["state"] == "could_not_look"


# --- LTR-DIRECT-ROWS-INVISIBLE: rows POSTed directly to the VM (REVIEWER-BRIEF § 4a) ------------------

def _direct(rows):
    return lambda: {"state": "read", "rows": rows}


def test_direct_only_review_suppresses_rewake_like_a_branch_row(tmp_path):
    db = str(tmp_path / "j.db")
    _db(db, [("pkg-1", "7", "ada_pullback_2h", "ADAUSDT", "bybit_2", "short",
              2.2, 2.3, "measured", 0.1, 3.0, NOW.isoformat())])
    main = tmp_path / "main.jsonl"
    main.write_text(json.dumps(dict(review(at=NOW - timedelta(hours=30), peak=1.8), review_id="old")) + "\n")
    empty_branch = _branch([])
    alone = lrd.live_review_due(db_path=db, reviews_path=str(main), now=NOW, branch=empty_branch,
                                direct=_direct([]))
    assert any(e["event"] == "new_peak" for d in alone["due"] for e in d["events"])
    row = _branch_row("LR-direct-1", NOW - timedelta(minutes=5), 2.14)
    out = lrd.live_review_due(db_path=db, reviews_path=str(main), now=NOW, branch=empty_branch,
                              direct=_direct([row]))
    assert out["direct_state"] == "read" and out["direct_rows_added"] == 1
    assert not any(e["event"] in ("new_peak", "r_milestone") for d in out["due"] for e in d["events"])


def test_read_reviews_merged_counts_direct_rows_and_survives_a_failed_direct_read(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(json.dumps({"review_id": "a", "order_package_id": "p"}) + "\n")
    rv = lrd.read_reviews_merged(str(main), _branch([{"review_id": "b"}]),
                                 _direct([{"review_id": "b"}, {"review_id": "c", "order_package_id": "p"}]))
    assert [r["review_id"] for r in rv["rows"]] == ["a", "b", "c"]
    assert rv["branch_added"] == 1 and rv["direct_added"] == 1 and rv["direct_state"] == "read"
    bad = lambda: {"state": "could_not_look", "rows": [], "reason": "direct_error: x"}  # noqa: E731
    rv2 = lrd.read_reviews_merged(str(main), _branch([]), bad)
    assert [r["review_id"] for r in rv2["rows"]] == ["a"] and rv2["direct_state"] == "could_not_look"


def test_read_direct_rows_reads_the_vm_tree_skipping_bad_files(tmp_path):
    from src.runtime import live_review_rows as rows_lib
    assert lrd.read_direct_rows(str(tmp_path))["state"] == "absent"
    d = tmp_path / rows_lib.ROWS_DIR
    d.mkdir(parents=True)
    (d / "LR-1.json").write_text(json.dumps({"review_id": "LR-1", "order_package_id": "pkg-858c60dc674d418f"}))
    (d / "LR-2.json").write_text("{not json")
    (d / "LR-3.json").write_text(json.dumps({"no_review_id": True}))
    (d / "notes.txt").write_text("ignored")
    got = lrd.read_direct_rows(str(tmp_path))
    assert got["state"] == "read" and [r["review_id"] for r in got["rows"]] == ["LR-1"] and got["bad_files"] == 2


# ----------------------------------------------------------------------------- DESK-AM-REFOCUS judgement_cadence

# The slot mechanics are tested against an explicit cadence, not the shipped value: the shipped hours may be
# emptied temporarily (WEEKEND-TRIGGER-ONLY 2026-10-31 -> restore Mon 2026-11-02 13:30Z) and must stay editable.
CFG_CAD = {**CFG_LIVE, "events": {**CFG_LIVE["events"], "judgement_cadence": {
    **(CFG_LIVE["events"].get("judgement_cadence") or {}),       # keep the shipped min_move_atr etc.
    "hours_by_timeframe": {"30m": 4, "1h": 4, "2h": 4, "4h": 4, "1d": 4}}}}


def _prior(last=None):
    return {"fired": set(), "last": last, "peak": None, "mech": None}


def test_judgement_cadence_is_one_utc_slot_per_timeframe():
    now = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    ev = lrd.judgement_cadence_event(_prior(), CFG_CAD, now, 7200)                 # 2h leg: 4h slots
    assert ev[0] == "judgement_cadence" and ev[1] == "2026-10-31T08:00:00+00:00"
    # operator 2026-10-30: every timeframe every 4h
    assert lrd.judgement_cadence_event(_prior(), CFG_CAD, now, 14400)[1] == "2026-10-31T08:00:00+00:00"
    assert lrd.judgement_cadence_event(_prior(), CFG_CAD, now, 86400)[1] == "2026-10-31T08:00:00+00:00"


def test_a_review_inside_the_slot_satisfies_it_and_short_hold_timeframes_get_none():
    now = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    assert lrd.judgement_cadence_event(_prior(datetime(2026, 10, 31, 8, 5, tzinfo=timezone.utc)), CFG_CAD, now, 7200) is None
    assert lrd.judgement_cadence_event(_prior(datetime(2026, 10, 31, 7, 55, tzinfo=timezone.utc)), CFG_CAD, now, 7200) is not None
    assert lrd.judgement_cadence_event(_prior(), CFG_CAD, now, 900) is None          # 15m: the short-hold lane
    assert lrd.judgement_cadence_event(_prior(), {"events": {}}, now, 7200) is None   # block removed = reverted


def test_judgement_cadence_reaches_the_due_list_and_dedupes_on_its_slot():
    now = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    row = {"order_package_id": "pkg-jc", "strategy": "ada_pullback_2h", "account_id": "bybit_2", "lifecycle": "open",
           "open_r": 0.2, "peak_r": 0.3, "updated_at": now.isoformat()}
    due = lrd.compute_due([row], [], CFG_CAD, now=now)
    evs = [e for d in due["due"] for e in d["events"] if e["event"] == "judgement_cadence"]
    assert len(evs) == 1 and evs[0]["level"] == "2026-10-31T08:00:00+00:00"
    answered = {"order_package_id": "pkg-jc", "reviewed_at": "2026-10-31T09:31:00Z",
                "trigger": {"event": "judgement_cadence", "level": "2026-10-31T08:00:00+00:00"}}
    again = lrd.compute_due([row], [answered], CFG_CAD, now=now + timedelta(minutes=5))
    assert not [e for d in again["due"] for e in d["events"] if e["event"] == "judgement_cadence"]


def test_judgement_cadence_skips_unreviewed_accounts_and_mandate_scoped_packages():
    now = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    row = {"order_package_id": "pkg-jc", "strategy": "ada_pullback_2h", "lifecycle": "open",
           "open_r": 0.2, "peak_r": 0.3, "updated_at": now.isoformat()}
    jc = lambda res: [e for d in res["due"] for e in d["events"] if e["event"] == "judgement_cadence"]  # noqa: E731
    assert not jc(lrd.compute_due([dict(row, account_id="oanda_practice")], [], CFG_CAD, now=now))
    cad = {"pkg-jc": {"mandate": "MD-X", "minutes": 60}}
    assert not jc(lrd.compute_due([dict(row, account_id="bybit_2")], [], CFG_CAD, now=now, cadence=cad))


def test_shipped_cadence_hours_drive_the_event_not_a_pinned_value():
    """Reads the shipped config: empty hours -> no slot event for any timeframe; declared hours -> one."""
    now = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    hours = (CFG_LIVE["events"].get("judgement_cadence") or {}).get("hours_by_timeframe") or {}
    for label, tf in (("30m", 1800), ("1h", 3600), ("2h", 7200), ("4h", 14400), ("1d", 86400)):
        ev = lrd.judgement_cadence_event(_prior(), CFG_LIVE, now, tf)
        assert (ev is None) == (not hours.get(label)), label


# ----------------------------------------------------------------------------- TRIGGER-FIRST-REVIEWS (2026-10-31)

TF_NOW = datetime(2026, 11, 3, 15, 10, tzinfo=timezone.utc)      # Tuesday, US RTH and CME open; 2h bar began 14:00
TF_CLOSED = datetime(2026, 11, 1, 15, 10, tzinfo=timezone.utc)   # Sunday: US equity closed; CME not yet open (18:00 ET)


def _tf_cfg(min_move=0.5):
    cfg = {"events": {"judgement_cadence": {"hours_by_timeframe": {"2h": 2}}}}
    if min_move is not None:
        cfg["events"]["judgement_cadence"]["min_move_atr"] = min_move
    return cfg


def _hist(prices, now, tf=7200, atr=2.0):
    """One path-history bar per tf, newest last, ending at the current bar."""
    n = len(prices)
    return {"history": [{"bar_ts": (lrd.bar_start(now, tf) - timedelta(seconds=tf * (n - 1 - i))).isoformat(),
                         "last_price": p, "atr": atr} for i, p in enumerate(prices)]}


def _jc(symbol, prior, ctx, now=TF_NOW, cfg=None):
    skips = []
    ev = lrd.judgement_cadence_event(prior, cfg or _tf_cfg(), now, 7200,
                                     {"order_package_id": "pkg-tf", "symbol": symbol}, ctx, skips)
    return ev, skips


def test_trigger_first_closed_market_package_gets_no_slot():
    for sym in ("SPY", "MGC"):
        ev, skips = _jc(sym, _prior(), None, now=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc))  # Sunday midday
        assert ev is None and len(skips) == 1
        assert skips[0]["state"] == "skipped_closed_market" and skips[0]["order_package_id"] == "pkg-tf"
    ev, skips = _jc("BTCUSDT", _prior(), None, now=datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc))
    assert ev is not None and not skips                                              # crypto is always open


def test_trigger_first_open_market_no_new_bar_gets_no_slot():
    last = datetime(2026, 11, 3, 14, 5, tzinfo=timezone.utc)                          # inside the current 2h bar
    cfg = _tf_cfg()
    cfg["events"]["judgement_cadence"]["hours_by_timeframe"] = {"2h": 1}              # slot 15:00 > last, bar 14:00 <= last
    ev, skips = _jc("SPY", _prior(last), _hist([100, 101], TF_NOW), cfg=cfg)
    assert ev is None and skips[0]["state"] == "skipped_nothing_new" and "no closed 2h bar" in skips[0]["reason"]


def test_trigger_first_new_bar_but_small_move_gets_no_slot_and_big_move_fires():
    last = datetime(2026, 11, 3, 13, 55, tzinfo=timezone.utc)                         # a bar has closed since
    small = _jc("SPY", _prior(last), _hist([100.0, 100.0, 100.9], TF_NOW))            # 0.9 / ATR 2 = 0.45 < 0.5
    assert small[0] is None and small[1][0]["state"] == "skipped_nothing_new" and "0.45 ATR" in small[1][0]["reason"]
    at = _jc("SPY", _prior(last), _hist([100.0, 100.0, 101.0], TF_NOW))               # exactly 0.5 ATR
    assert at[0] is not None and at[0][0] == "judgement_cadence" and not at[1]
    down = _jc("MGC", _prior(last), _hist([100.0, 100.0, 98.0], TF_NOW))              # moves are absolute
    assert down[0] is not None and not down[1]


def test_trigger_first_unreadable_inputs_and_unknown_class_fire_with_a_reason():
    last = datetime(2026, 11, 3, 13, 55, tzinfo=timezone.utc)
    ev, skips = _jc("SPY", _prior(last), None)                                        # no history at all
    assert ev is not None and not skips and "unreadable" in lrd.package_novelty(_prior(last), None, 0.5, TF_NOW, 7200)[1]
    ev, _ = _jc("ZZZ-UNPROFILED", _prior(last), _hist([1, 1, 1], TF_NOW))             # unknown symbol -> crypto/open, moves 0
    assert ev is None                                                                  # open, but measured quiet
    ok, cls, why = lrd.package_market_state("SPY", TF_NOW)
    assert ok and cls == "us_equity"


def test_trigger_first_stale_history_is_unmeasured_not_zero_move():
    """LTR-PACKET-READ-REACH 2026-11-19: one history bar, from before the last review, read as a 0.00 ATR move."""
    last = datetime(2026, 11, 3, 13, 55, tzinfo=timezone.utc)
    stale = {"history": [{"bar_ts": datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc).isoformat(),
                          "last_price": 40.63, "atr": 0.41}]}
    new, why = lrd.package_novelty(_prior(last), stale, 0.5, TF_NOW, 7200)
    assert new and "no history bar after the last review" in why
    ev, skips = _jc("SPY", _prior(last), stale)
    assert ev is not None and not skips


def test_trigger_first_unknown_asset_class_reads_open_and_says_why(monkeypatch):
    import src.runtime.market_hours as mh
    # the seam is the memoized profile exchange -> market_hours.asset_class_for_exchange (RM-AM-DUE-COULDNOTLOOK)
    monkeypatch.setattr(mh, "asset_class_for_exchange", lambda e: "weird_class")
    ok, cls, why = lrd.package_market_state("X", TF_NOW)
    assert ok and cls == "weird_class" and "not modelled" in why
    monkeypatch.setattr(lrd, "profile_exchange", lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
    ok, cls, why = lrd.package_market_state("X", TF_NOW)
    assert ok and "market_hours_unreadable" in why


def test_trigger_first_without_min_move_atr_only_the_market_gate_applies():
    last = datetime(2026, 11, 3, 14, 5, tzinfo=timezone.utc)
    ev, skips = _jc("SPY", _prior(last), _hist([100, 100], TF_NOW), cfg=_tf_cfg(None))
    assert ev is None and not skips                                                    # the slot was already reviewed (legacy rule)
    ev, skips = _jc("SPY", _prior(datetime(2026, 11, 3, 11, 0, tzinfo=timezone.utc)), None, cfg=_tf_cfg(None))
    assert ev is not None and not skips


def test_trigger_first_compute_due_records_skips_and_daily_floor_skips_only_closed_markets():
    cfg = dict(CFG_CAD)   # explicit cadence hours: the shipped hours may be temporarily empty (WEEKEND-TRIGGER-ONLY)
    floor = (cfg["events"]["daily_floor"].get("accounts") or ["bybit_2"])[0]
    row = {"order_package_id": "pkg-spy", "strategy": "ada_pullback_2h", "symbol": "SPY", "account_id": floor,
           "lifecycle": "open", "open_r": 0.1, "peak_r": 0.1}
    sun = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    res = lrd.compute_due([dict(row, updated_at=sun.isoformat())], [], cfg, now=sun)
    names = {e["event"] for d in res["due"] for e in d["events"]}
    assert "daily_floor" not in names and "judgement_cadence" not in names
    assert {s["event"] for s in res["skipped_slots"]} == {"daily_floor", "judgement_cadence"}
    assert all(s["state"] == "skipped_closed_market" for s in res["skipped_slots"])
    assert res["skipped_slots_count"] == 2
    tue = datetime(2026, 11, 3, 15, 10, tzinfo=timezone.utc)                          # open, never reviewed
    res = lrd.compute_due([dict(row, updated_at=tue.isoformat())], [], cfg, now=tue)
    names = {e["event"] for d in res["due"] for e in d["events"]}
    assert {"daily_floor", "judgement_cadence"} <= names and not res["skipped_slots"]


# ----------------------------------------------------------------------------- LTR-PACKET-FIXES F (2026-11-01)
# Closed market: no new closed bar, no new EVENT. Measured case: pkg-92d1 (USO, alpaca_paper) was reviewed HOLD
# at 14:38Z Sunday on the Friday 19:00Z bar (trigger momentum_flip), then fell due again at 15:00Z with
# structure_break on that SAME bar: the per-bar cooldown keys on the wall-clock bar, which advances hourly.

FRI_LAST_BAR = datetime(2026, 10, 30, 19, 0, tzinfo=timezone.utc)
SUN = datetime(2026, 11, 1, 15, 10, tzinfo=timezone.utc)


def _fri_hist(n=4):
    return {"history": [{"bar_ts": (FRI_LAST_BAR - timedelta(hours=n - 1 - i)).isoformat(),
                         "last_price": 100.0 + i, "atr": 1.0} for i in range(n)]}


def test_closed_market_event_reviewed_after_the_last_bar_is_skipped():
    sk = lrd.closed_market_event_skip("structure_break", "USO", "pkg-uso",
                                      _prior(datetime(2026, 11, 1, 14, 38, tzinfo=timezone.utc)), _fri_hist(), SUN, 3600)
    assert sk is not None and sk["state"] == "skipped_closed_market" and "no closed bar since" in sk["reason"]


def test_closed_market_event_fires_when_never_reviewed_or_a_bar_closed_since():
    assert lrd.closed_market_event_skip("structure_break", "USO", "p", _prior(), _fri_hist(), SUN, 3600) is None
    before_final = datetime(2026, 10, 30, 19, 30, tzinfo=timezone.utc)        # reviewed inside the session's last bar
    assert lrd.closed_market_event_skip("structure_break", "USO", "p", _prior(before_final), _fri_hist(), SUN, 3600) is None


def test_open_market_crypto_and_mechanics_are_never_skipped():
    last = datetime(2026, 11, 1, 14, 38, tzinfo=timezone.utc)
    assert lrd.closed_market_event_skip("structure_break", "BTCUSDT", "p", _prior(last), _fri_hist(), SUN, 3600) is None
    assert lrd.closed_market_event_skip("mechanics", "USO", "p", _prior(last), _fri_hist(), SUN, 3600) is None
    tue = datetime(2026, 11, 3, 15, 10, tzinfo=timezone.utc)
    assert lrd.closed_market_event_skip("structure_break", "USO", "p", _prior(last), _fri_hist(), tue, 3600) is None


def test_closed_market_without_history_skips_only_a_reviewed_package():
    last = datetime(2026, 11, 1, 14, 38, tzinfo=timezone.utc)
    assert lrd.closed_market_event_skip("giveback", "SPY", "p", _prior(last), None, SUN, 3600)["state"] == "skipped_closed_market"
    assert lrd.closed_market_event_skip("giveback", "SPY", "p", _prior(), None, SUN, 3600) is None


def test_compute_due_records_the_closed_market_event_skip():
    r = {"order_package_id": "pkg-uso", "strategy": "uso_trend_1h", "symbol": "USO", "account_id": "oanda_practice",
         "lifecycle": "open", "open_r": 2.4, "peak_r": 2.5, "giveback_r": 0.1, "r_to_target": 3.0,
         "updated_at": SUN.isoformat()}
    reviewed = [review(pkg="pkg-uso", event="momentum_flip", level=FRI_LAST_BAR.isoformat(),
                       at=datetime(2026, 11, 1, 14, 38, tzinfo=timezone.utc), peak=1.0)]
    res = lrd.compute_due([r], reviewed, CFG, SUN, market={"pkg-uso": _fri_hist()})
    assert res["due_count"] == 0, res["due"]
    assert any(s["event"] == "r_milestone" and s["state"] == "skipped_closed_market" for s in res["skipped_slots"])
    tue = datetime(2026, 11, 3, 15, 10, tzinfo=timezone.utc)                   # same state, market open: due
    res = lrd.compute_due([dict(r, updated_at=tue.isoformat())], reviewed, CFG, tue, market={"pkg-uso": _fri_hist()})
    assert "r_milestone" in [e["event"] for d in res["due"] for e in d["events"]]


# --- MECH-FOLLOWUPS-1105: the gate grades the venue against the leg's applied floor, not only the package sl -------

def _floor_ctx(venue_sl, pkg_sl, leg_floor):
    c = _gld_ctx(venue_sl=venue_sl, pkg_sl=pkg_sl)
    c["pkg-gld"]["venue"]["snapshots"][0]["leg_floor"] = leg_floor
    return c


def test_a_venue_stop_at_the_legs_applied_floor_is_not_a_divergence_for_a_long():
    # package sl 414.54 never moved (account-scoped apply); the leg tightened to 416.09 and the venue rests there
    assert _mech_due([], _floor_ctx(416.09, 414.53875, 416.09)) == []


def test_a_venue_stop_that_is_not_the_floor_still_fires():
    assert _mech_due([], _floor_ctx(417.5, 414.53875, 416.09)) == [("mechanics", "venue_sl_diverges")]


def test_a_floor_looser_than_the_package_stop_is_ignored():
    # long: a floor BELOW the package sl is looser, so it cannot explain a venue stop above the package sl
    assert _mech_due([], _floor_ctx(416.09, 414.53875, 413.0)) == [("mechanics", "venue_sl_diverges")]


def test_no_floor_behaves_exactly_as_before():
    assert _mech_due([], _floor_ctx(416.09, 414.53875, None)) == [("mechanics", "venue_sl_diverges")]


def test_a_short_leg_uses_the_lower_stop_as_tighter():
    r = row(order_package_id="pkg-s", strategy="trend_donchian_sol_4h", account_id="bybit_1", symbol="SOLUSDT",
            direction="short", telemetry_absent=True)
    ctx = {"pkg-s": {"venue": {"state": "read", "pkg_sl": 97.9364, "pkg_tp": None, "meta_atr": 1.2,
                               "snapshots": [{"account_id": "bybit_1", "read_state": "measured", "venue_sl": 94.5,
                                              "ref_sl": 97.9364, "read_at": NOW.isoformat(), "leg_floor": 94.5}]},
                     "history": []}}
    def due(c):
        res = lrd.compute_due([r], [], CFG, NOW, market=c)
        return [(e["event"], e["level"]) for d in res["due"] for e in d["events"] if e["event"] == "mechanics"]
    assert due(ctx) == []
    ctx["pkg-s"]["venue"]["snapshots"][0]["leg_floor"] = 99.0       # a HIGHER stop is looser for a short: ignored
    assert due(ctx) == [("mechanics", "venue_sl_diverges")]


def test_read_venue_context_carries_the_snapshot_trades_applied_floor(tmp_path):
    import json
    import sqlite3
    db = tmp_path / "j.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE venue_protection_snapshot (order_package_id TEXT, trade_id TEXT, account_id TEXT, read_state TEXT)")
    c.execute("CREATE TABLE trades (id INTEGER, status TEXT, notes TEXT)")
    c.execute("CREATE TABLE order_packages (order_package_id TEXT, sl REAL, tp REAL, meta TEXT)")
    c.execute("INSERT INTO venue_protection_snapshot VALUES ('pkg-s','7','bybit_1','measured')")
    c.execute("INSERT INTO trades VALUES (7,'open',?)", (json.dumps({"sl_floor": {"level": 94.5}}),))
    c.execute("INSERT INTO order_packages VALUES ('pkg-s',97.9364,87.0,'{}')")
    c.commit()
    c.close()
    out = lrd.read_venue_context(["pkg-s"], db_path=str(db))
    sn = out["pkg-s"]["snapshots"][0]
    assert sn["trade_status"] == "open" and sn["leg_floor"] == 94.5


# ---- LTR-PROP-COVERAGE: open filled prop tickets are open packages (operator 2026-11-09) ----
def _prop_db(tmp_path, tickets):
    db = str(tmp_path / "p.db")
    _journal(db, [])
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE prop_tickets (ticket_id, account_id, strategy, symbol, direction, entry, sl, tp, "
              "qty, status, order_package_id, created_at)")
    for t in tickets:
        c.execute("INSERT INTO prop_tickets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", t)
    c.commit()
    c.close()
    return db


_ACC = {a: {"exchange": "breakout" if a == "breakout_2" else "tradeify", "mode": "live",
            "risk": {"max_dd_pct": 0.03, "daily_loss_pct": 0.02}} for a in ("breakout_2", "tradeify_1")}


def _tk(i, acct, status="filled", pkg="pkg-prop"):
    return (f"t{i}", acct, "trend_donchian_sol_4h", "SOLUSDT", "short", 150.0, 155.0, 140.0, 2.0, status,
            pkg, "2026-11-09T01:00:00+00:00")


def test_filled_prop_ticket_is_open_with_all_accounts_and_estimated_telemetry(tmp_path):
    db = _prop_db(tmp_path, [_tk(1, "breakout_2"), _tk(2, "tradeify_1")])
    out = lrd.read_prop_open(db, _ACC, mark_fn=lambda s: 148.0)
    assert out["state"] == "read" and len(out["packages"]) == 1
    p = out["packages"][0]
    assert p["order_package_id"] == "pkg-prop" and p["sl"] == 155.0 and p["tp"] == 140.0
    assert [a["account_id"] for a in p["accounts"]] == ["breakout_2", "tradeify_1"]
    tel = p["accounts"][0]["telemetry"]
    assert tel["unrealized_pnl"] == 4.0 and tel["provenance"] == "estimated" and tel["state"] == "mark_estimate"
    assert p["accounts"][0]["dd_context"]["risk"]["max_dd_pct"] == 0.03
    assert p["accounts"][0]["apply_paths_state"] in ("read", "could_not_look")


def test_closed_prop_ticket_is_not_open(tmp_path):
    db = _prop_db(tmp_path, [_tk(1, "breakout_2", status="closed")])
    assert lrd.read_prop_open(db, _ACC, mark_fn=lambda s: 148.0)["packages"] == []


def test_missing_mark_is_could_not_look_not_absence(tmp_path):
    db = _prop_db(tmp_path, [_tk(1, "breakout_2")])
    p = lrd.read_prop_open(db, _ACC, mark_fn=lambda s: None)["packages"][0]
    tel = p["accounts"][0]["telemetry"]
    assert tel["state"] == "could_not_look" and tel["reason"] == "mark_unavailable"
    assert tel["unrealized_pnl"] is None  # never 0


def test_prop_package_in_live_review_due_payload_and_due_with_accounts(tmp_path, monkeypatch):
    # Accounts are the two LIVE prop books: breakout_2 is on ice (2026-11-12, #25306) and off the daily_floor
    # list, and a prop package is reviewed only when its account is on that list.
    db = str(tmp_path / "j.db")
    _db(db, [])  # telemetry table, no rows
    _journal(db, [])
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE prop_tickets (ticket_id, account_id, strategy, symbol, direction, entry, sl, tp, "
              "qty, status, order_package_id, created_at)")
    for t in (_tk(1, "tradeify_1"), _tk(2, "velotrade_1")):
        c.execute("INSERT INTO prop_tickets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", t)
    c.commit()
    c.close()
    orig = lrd.read_prop_open
    monkeypatch.setattr(lrd, "read_prop_open", lambda p=None, mark_fn=None: orig(p, _ACC, mark_fn))
    out = lrd.live_review_due(db_path=db, reviews_path=str(tmp_path / "none.jsonl"), now=NOW, mark_fn=lambda s: 148.0)
    assert out["read_state"] == "looked" and out["open_count"] == 1
    assert out["prop_open"][0]["accounts"][0]["telemetry"]["provenance"] == "estimated"
    assert [p["order_package_id"] for p in out["prop_open"]] == ["pkg-prop"]
    less = out["telemetry_less"][0]
    assert less["prop"] is True and less["accounts"] == ["tradeify_1", "velotrade_1"]
    due = {d["order_package_id"]: d for d in out["due"]}
    assert due["pkg-prop"]["accounts"] == ["tradeify_1", "velotrade_1"]


def test_prop_action_paths_mirror_live_review_apply():
    from scripts.ops import live_review_apply as lra
    for cls in ("phone", "prop_vm"):
        want = sorted(set(lra.ACTION_PATHS[cls]) | {"tighten"})
        assert sorted(lrd._PROP_ACTION_PATHS[cls]) == want


def test_giveback_never_fires_on_an_unmeasured_peak():
    """LTR-PHANTOM-GIVEBACK-PRE-ENTRY-BARS (2026-11-26): thin_window / unanchored peaks are 'could not look'."""
    cfg = lrd.load_config()
    for st in ("thin_window", "unanchored", "no_risk", None):
        ev = lrd.candidate_events(row(open_r=0.0, peak_r=1.25, giveback_r=1.25, peak_state=st),
                                  {"fired": set(), "last": None, "peak": 0.0, "mech": None}, cfg, NOW, set())
        assert not [e for e in ev if e[0] in ("giveback", "new_peak")], st


def test_judgement_slot_skips_a_package_younger_than_one_bar():
    young = row(_trade_opened_at=(NOW - timedelta(minutes=2)).isoformat())
    assert lrd.package_younger_than_bar(young, NOW, 3600)
    assert lrd.package_younger_than_bar(row(_trade_opened_at=(NOW - timedelta(hours=2)).isoformat()), NOW, 3600) is None
    assert lrd.package_younger_than_bar(row(), NOW, 3600) is None          # unknown age: no skip
