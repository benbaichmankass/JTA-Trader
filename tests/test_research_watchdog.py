"""RESEARCH-WATCHDOG: every check, the could-not-look path of each, self-heal-once, dedupe, resolve."""
import json

import pytest
from datetime import datetime, timedelta, timezone

from scripts.research import research_watchdog as w

NOW = datetime(2026, 10, 13, 16, 0, tzinfo=timezone.utc)
CFG = w.load_config()
_REAL_QUEUE_FACTS = w.queue_facts
TH = CFG["thresholds"]


def ago(m):
    return (NOW - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(i, m, status="completed"):
    return {"id": i, "created_at": ago(m), "status": status}


def job(m, status="completed", concl="success", name="dispatch", started=True):
    return {"name": name, "status": status, "conclusion": concl, "created_at": ago(m), "started_at": ago(m) if started else None}


# ── dispatcher ──
def test_dispatcher_ok_when_dispatch_job_started_recently():
    v = w.check_dispatcher([run(1, 20)], lambda i: [job(20)], NOW, TH)
    assert v["state"] == w.OK and v["evidence"]["minutes_since_dispatch_job_started"] == 20


def test_dispatcher_bad_when_no_run_created_past_limit():
    v = w.check_dispatcher([run(1, 200)], lambda i: [job(200)], NOW, TH)
    assert v["state"] == w.BAD and v["heal"] == "dispatch" and "200" in v["detail"]


def test_dispatcher_bad_when_runs_exist_but_dispatch_job_was_skipped():
    # the dedupe job skipped it: a fresh RUN, no START -- the case a run-level or receipt check calls healthy
    v = w.check_dispatcher([run(1, 10), run(2, 70)], lambda i: [job(10, "completed", "skipped", started=False)], NOW, TH)
    assert v["state"] == w.BAD and "skipped/queued runs are not starts" in v["detail"]


def test_dispatcher_bad_when_job_stuck_running_or_pending():
    v = w.check_dispatcher([run(1, 50, "in_progress")], lambda i: [job(50, "in_progress", None)], NOW, TH)
    assert v["state"] == w.BAD and "running 50 min" in v["detail"]
    v = w.check_dispatcher([run(1, 60, "queued"), run(2, 5)], lambda i: [job(60, "queued", None, started=False)] if i == 1 else [job(5)], NOW, TH)
    assert v["state"] == w.BAD and "queued for 60 min" in v["detail"]


def test_dispatcher_could_not_look_is_never_ok():
    assert w.check_dispatcher(None, lambda i: None, NOW, TH)["state"] == w.CNL
    assert w.check_dispatcher([run(1, 5)], lambda i: None, NOW, TH)["state"] == w.CNL      # jobs unreadable
    assert w.check_dispatcher([], lambda i: [], NOW, TH)["state"] == w.BAD                  # zero runs is a finding, not a pass


# ── dispatcher_fires ──
def test_fires_bad_runnable_but_nothing_started_or_in_flight():
    v = w.check_fires(12, [run(1, 300)], NOW, TH)
    assert v["state"] == w.BAD and v["heal"] == "dispatch"


def test_fires_ok_paths_and_cnl():
    assert w.check_fires(12, [run(1, 300), run(2, 30, "in_progress")], NOW, TH)["state"] == w.OK
    assert w.check_fires(12, [run(1, 10)], NOW, TH)["state"] == w.OK
    assert w.check_fires(0, [], NOW, TH)["state"] == w.OK            # nothing owed
    assert w.check_fires(None, [], NOW, TH)["state"] == w.CNL
    assert w.check_fires(5, None, NOW, TH)["state"] == w.CNL


def test_fires_ignores_ancient_stuck_runs_as_load():
    assert w.check_fires(5, [run(1, 3000, "in_progress")], NOW, TH)["state"] == w.BAD


def test_fires_counts_every_workflow_a_runnable_unit_routes_to():
    # MEASURED 2026-10-16 09:36Z: the dispatcher fired 8 research-harness-dispatch.yml runs at 08:57Z (in flight),
    # but the watchdog listed only the four research-script-run* files and escalated "no research compute run
    # started for 160 min". Workflows named by queue_facts' compute_workflows must be listed and counted.
    harness = "research-harness-dispatch.yml"
    assert harness in w.compute_workflows({"compute_workflows": [harness]})
    assert set(w.RESEARCH_WORKFLOWS) <= set(w.compute_workflows(None))         # unreadable facts keep the floor
    fx = {"workflow_runs": {w.DISPATCH_WORKFLOW: [run(1, 20)], harness: [run(50, 40, "in_progress")],
                            **{wf: [run(10 + i, 160)] for i, wf in enumerate(w.RESEARCH_WORKFLOWS)}},
          "run_jobs": {"1": [job(20)]}}
    facts = dict(HEALTHY, compute_workflows=[harness])
    fires = next(v for v in w.evaluate(w.FixtureProbe(fx), CFG, NOW, facts) if v["check"] == "dispatcher_fires")
    assert fires["state"] == w.OK and harness in fires["evidence"]["workflows_counted"]
    without = next(v for v in w.evaluate(w.FixtureProbe(fx), CFG, NOW, dict(HEALTHY)) if v["check"] == "dispatcher_fires")
    assert without["state"] == w.BAD                                            # the 09:36Z false escalation, reproduced


def test_queue_facts_names_the_workflows_runnable_units_resolve_to():
    # reads the checked-in queue (the autouse fixture patches the module attribute, not this captured original)
    f = _REAL_QUEUE_FACTS(w._REPO, datetime.now(timezone.utc))
    assert f is not None and isinstance(f["compute_workflows"], list) and f["compute_workflows"]
    assert all((w._REPO / ".github" / "workflows" / wf).is_file() for wf in f["compute_workflows"])


# ── queue ──
def test_queue_floor_empty_and_unreadable():
    assert w.check_queue(25, TH)["state"] == w.OK
    v = w.check_queue(10, TH)
    assert v["state"] == w.BAD and v["immediate"] and "10 < floor 25" in v["detail"]
    assert "EMPTY" in w.check_queue(0, TH)["detail"]
    assert w.check_queue(None, TH)["state"] == w.CNL


# ── backends ──
def test_backend_idle_with_runnable_is_bad_but_not_without():
    assert w.check_backend("trainer", 0, [], NOW, TH)["state"] == w.OK
    v = w.check_backend("trainer", 5, [run(1, 400)], NOW, TH)
    assert v["state"] == w.BAD and "idle with 5 runnable" in v["detail"]
    assert w.check_backend("trainer", 5, [run(1, 400), run(2, 1, "queued")], NOW, TH)["state"] == w.OK
    assert w.check_backend("trainer", 5, [run(1, 30)], NOW, TH)["state"] == w.OK


def test_backend_could_not_look_variants():
    assert w.check_backend("trainer", None, [], NOW, TH)["state"] == w.CNL
    assert w.check_backend("trainer", 3, None, NOW, TH)["state"] == w.CNL


def test_kaggle_quota_distinguishes_idle_by_quota_from_idle_by_fault():
    assert w.check_backend("kaggle", 2, [], NOW, TH, quota=None)["state"] == w.CNL
    assert w.check_backend("kaggle", 2, [], NOW, TH, quota={"remaining": None})["state"] == w.CNL
    assert w.check_backend("kaggle", 2, [], NOW, TH, quota={"remaining": 1.0, "floor_hours": 3.0})["state"] == w.OK
    assert w.check_backend("kaggle", 2, [], NOW, TH, quota={"remaining": 20.0, "floor_hours": 3.0})["state"] == w.BAD


# ── collector ──
def test_collector_states():
    assert w.check_collector({"landed": [{"unit": "U", "run_id": 1, "age_minutes": 30}]}, TH)["state"] == w.OK
    v = w.check_collector({"landed": [{"unit": "U", "run_id": 1, "age_minutes": 500}]}, TH)
    assert v["state"] == w.BAD and v["heal"] == "dispatch"
    assert w.check_collector({"landed": [], "lost": [{"unit": "U", "run_id": 2, "why": "expired"}]}, TH)["state"] == w.BAD
    assert w.check_collector({"landed": [], "unreadable": [{"run_id": 3}]}, TH)["state"] == w.CNL
    assert w.check_collector({"read_error": "gh failed"}, TH)["state"] == w.CNL
    assert w.check_collector(None, TH)["state"] == w.CNL


# ── stamps ──
def test_stamps_states():
    def pr(n, m, ref="automation/research-queue-stamp-1"):
        return {"number": n, "created_at": ago(m), "head": {"ref": ref}}

    assert w.check_stamps([pr(1, 30)], NOW, TH)["state"] == w.OK
    v = w.check_stamps([pr(2, 400), pr(3, 400, "feature/x")], NOW, TH)
    assert v["state"] == w.BAD and v["evidence"]["stranded"] == [2]
    assert w.check_stamps(None, NOW, TH)["state"] == w.CNL


def test_conflicted_automation_pr_is_named_not_idle():
    def pr(n, m, ref):
        return {"number": n, "created_at": ago(m), "head": {"ref": ref}}

    prs = [pr(18004, 80, "automation/research-queue-stamp-38519778952-1"), pr(18014, 80, "automation/trainer-capture-watch-1"),
           pr(5, 80, "automation/x"), pr(6, 10, "automation/y"), pr(7, 80, "feature/z")]
    st = {18004: "dirty", 18014: "dirty", 5: "clean", 6: "dirty", 7: "dirty"}
    v = w.check_conflicted_automation(prs, st.get, NOW, TH)
    assert v["state"] == w.BAD and v["evidence"]["conflicting"] == [18004, 18014]
    assert "#18004" in v["detail"] and "stamp" in v["detail"]
    # young (6) and non-automation (7) conflicts are not named; clean is OK
    assert w.check_conflicted_automation(prs[2:], st.get, NOW, TH)["state"] == w.OK
    # could-not-look is never OK
    assert w.check_conflicted_automation(prs, lambda n: None, NOW, TH)["state"] == w.CNL
    assert w.check_conflicted_automation(None, st.get, NOW, TH)["state"] == w.CNL


# ── phone heartbeat ──
def test_phone_heartbeat_maps_the_shared_probe_and_never_passes_unknown():
    assert w.check_phone_heartbeat({"status": "ok", "detail": "fresh"}, TH)["state"] == w.OK
    v = w.check_phone_heartbeat({"status": "breached", "detail": "breakout_2: last phone heartbeat 31 min ago"}, TH)
    assert v["state"] == w.BAD and "31 min" in v["detail"] and v["heal"] is None
    assert w.check_phone_heartbeat({"status": "unknown", "detail": "mode unreadable"}, TH)["state"] == w.CNL
    assert w.check_phone_heartbeat(None, TH)["state"] == w.CNL
    assert w.check_phone_heartbeat({"status": "weird"}, TH)["state"] == w.CNL


def test_phone_limit_equals_the_probe_limit_and_probe_agrees_with_it():
    from datetime import timedelta as td

    from scripts.ops import prop_silence as ps
    assert TH["phone_heartbeat_max_minutes"] == ps.HEARTBEAT_MAX_MIN
    now = NOW
    def fetch(age):
        return lambda path: ("read", {"phone_heartbeat": {"at": (now - td(minutes=age)).isoformat()}})
    live = lambda acct: "live"            # noqa: E731
    assert ps.probe_phone_heartbeat(now, fetch(3), live, lambda a: ["s"])["status"] == ps.OK
    assert ps.probe_phone_heartbeat(now, fetch(25), live, lambda a: ["s"])["status"] == ps.BREACHED
    assert ps.probe_phone_heartbeat(now, fetch(25), lambda a: "dry_run")["status"] == ps.OK     # not live -> not required


def test_phone_breach_escalates_once_then_recovery_resolves(tmp_path):
    fx = fixture(dispatch_age=5)
    fx["phone_probe"] = {"status": "breached", "detail": "breakout_2: last phone heartbeat 40 min ago"}
    p, res = cycle(fx, tmp_path)
    ev = [e for e in res["events"] if e["check"] == "phone_heartbeat"]
    assert len(ev) == 1 and ev[0]["event"] == "escalated"
    assert sum(1 for e in p.effects if "ping" in e and "phone_heartbeat" in e["ping"]) == 1      # ONE telegram
    cm = [{"body": e["body"]} for e in p.effects if "post_comment" in e]
    again, res2 = cycle(dict(fixture(dispatch_age=5, comments=cm), phone_probe=fx["phone_probe"]), tmp_path / "z")
    assert not [e for e in res2["events"] if e["check"] == "phone_heartbeat"]                    # deduped
    ok_fx = dict(fixture(dispatch_age=5, comments=cm), phone_probe={"status": "ok", "detail": "fresh"})
    rec, res3 = cycle(ok_fx, tmp_path / "y")
    assert [e for e in res3["events"] if e["check"] == "phone_heartbeat" and e["event"] == "resolved"]
    assert any("resolved" in e.get("ping", "") for e in rec.effects)


# ── incident machine ──
class P(w.FixtureProbe):
    def __init__(self, fx):
        super().__init__(fx)
        self.state_ok = False


def fixture(*, dispatch_age=300, comments=None, pr=77):
    return {"workflow_runs": {w.DISPATCH_WORKFLOW: [run(1, dispatch_age)],
                              **{wf: [run(10 + i, 5)] for i, wf in enumerate(w.RESEARCH_WORKFLOWS)}},
            "run_jobs": {"1": [job(dispatch_age)]}, "open_prs": [], "collector": {"landed": []},
            "ops_flags_pr": pr, "pr_comments": comments if comments is not None else [],
            "phone_probe": {"status": "ok", "detail": "fresh"}}


HEALTHY = {"runnable": 30, "by_backend": {}, "unplaceable": 0, "units_total": 99, "unreadable_units": 0, "backends": [],
           "backend_workflows": {}, "router_style_due_not_counted_by_dispatchable": 0, "kaggle_floor_hours": 3.0}


FACTS = {"v": HEALTHY}


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    FACTS["v"] = HEALTHY
    monkeypatch.setattr(w, "queue_facts", lambda root, now: FACTS["v"])      # never read the live queue


def cycle(fx, tmp_path, live=True, sleeps=None):
    p = P(fx)
    res = w.run_cycle(p, CFG, now=NOW, ledger=tmp_path / "l.jsonl", live=live, sleep=lambda s: (sleeps or []).append(s))
    return p, res


def test_escalates_once_with_heal_then_dedupes(tmp_path):
    p, res = cycle(fixture(), tmp_path)
    disp = [e for e in res["events"] if e["check"] == "dispatcher"]
    assert disp and disp[0]["event"] == "escalated" and disp[0]["healed_by"] == "dispatch"
    assert [e for e in p.effects if "dispatch" in e] and sum(1 for e in p.effects if e.get("dispatch") == "dispatch") == 1   # ONE re-fire
    posted = [e for e in p.effects if "post_comment" in e]
    assert posted and "<!-- research-watchdog" in posted[0]["body"]
    assert any("ping" in e for e in p.effects)
    # next cycle reads its own comment back: same incident is NOT re-escalated, nor re-healed
    cm = [{"body": e["body"]} for e in p.effects if "post_comment" in e]
    p2, res2 = cycle(fixture(comments=cm), tmp_path / "x")
    assert not [e for e in res2["events"] if e["check"] == "dispatcher"]
    assert not [e for e in p2.effects if e.get("dispatch") == "dispatch"]


def test_resolves_once_when_healthy_again(tmp_path):
    p, res = cycle(fixture(), tmp_path)
    cm = [{"body": e["body"]} for e in p.effects if "post_comment" in e]
    p2, res2 = cycle(fixture(dispatch_age=10, comments=cm), tmp_path / "y")
    r = [e for e in res2["events"] if e["event"] == "resolved" and e["check"] == "dispatcher"]
    assert len(r) == 1
    assert any("resolved" in e.get("ping", "") for e in p2.effects)


def test_queue_below_floor_escalates_immediately_even_if_heal_fired(tmp_path, monkeypatch):
    facts = {"runnable": 3, "by_backend": {}, "unplaceable": 0, "units_total": 9, "unreadable_units": 0, "backends": [],
             "backend_workflows": {}, "router_style_due_not_counted_by_dispatchable": 0, "kaggle_floor_hours": 3.0}
    FACTS["v"] = facts
    p, res = cycle(fixture(dispatch_age=5), tmp_path)
    assert [e for e in res["events"] if e["check"] == "queue" and e["event"] == "escalated"]


def test_dry_run_has_no_effects_and_no_ledger(tmp_path):
    p, res = cycle(fixture(), tmp_path, live=False)
    assert not [e for e in p.effects if "ping" in e or "post_comment" in e]
    assert not (tmp_path / "l.jsonl").exists()


def test_ledger_rows_written_live(tmp_path):
    cycle(fixture(), tmp_path)
    rows = [json.loads(ln) for ln in (tmp_path / "l.jsonl").read_text().splitlines()]
    assert rows and all({"ts", "event", "check", "incident", "detail"} <= set(r) for r in rows)


def test_could_not_look_is_escalated_not_passed(tmp_path):
    fx = fixture(dispatch_age=5)
    fx["open_prs"] = None
    p, res = cycle(fx, tmp_path)
    ev = [e for e in res["events"] if e["check"] == "stamps"]
    assert ev and ev[0]["state"] == w.CNL


def test_ledger_alone_carries_open_state_when_pr_comments_unreadable(tmp_path):
    cycle(fixture(), tmp_path)           # writes the ledger
    fx = fixture(comments=None)
    fx["pr_comments"] = None
    p2, res2 = cycle(fx, tmp_path)       # same ledger path -> deduped
    assert not [e for e in res2["events"] if e["check"] == "dispatcher" and e["event"] == "escalated"]


def test_config_has_the_operator_thresholds():
    assert TH["dispatcher_no_start_minutes"] == 75 and TH["backend_idle_minutes"] == 60 and TH["runnable_floor"] == 25


def test_backend_underutilised_is_a_non_alerting_reading():
    v = w.check_backend("github_runner", 4, [run(1, 1, "in_progress")], NOW, TH, max_concurrent=3)
    assert v["state"] == w.OK and v["evidence"]["underutilised"] is True and v["heal"] is None
    full = [run(i, 1, "in_progress") for i in range(3)]
    assert "underutilised" not in w.check_backend("github_runner", 4, full, NOW, TH, max_concurrent=3)["evidence"]
    assert "underutilised" not in w.check_backend("github_runner", 4, full, NOW, TH)["evidence"]


# ── windowed backend (the trainer queue, ML-DATA-OFF-TRAINER) ──
WIN = ["03:00-05:00", "07:00-24:00"]
DAY = NOW.replace(hour=0, minute=0)


def _at(h, m=0):
    return DAY + timedelta(hours=h, minutes=m)


def _run(now, minutes_ago, status="completed", i=1):
    return {"id": i, "created_at": (now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), "status": status}


def test_trainer_idle_outside_its_window_is_waiting_not_an_incident():
    # 02:04Z 2026-10-14: 7 runnable, nothing started for 120+ min -> the real false alarm
    now = _at(2, 4)
    v = w.check_backend("trainer", 7, [_run(now, 400)], now, TH, windows=WIN)
    assert v["state"] == w.OK and "waiting for window (opens 03:00Z)" in v["detail"], v
    now = _at(6, 0)                                                      # the catch-up hour
    v = w.check_backend("trainer", 7, [_run(now, 400)], now, TH, windows=WIN)
    assert v["state"] == w.OK and "07:00Z" in v["detail"], v


def test_trainer_idle_inside_its_window_still_escalates_after_the_limit_from_open():
    lim = int(TH["backend_idle_minutes"])
    # positive control: window opened hours ago, nothing started -> BAD
    now = _at(12, 0)
    v = w.check_backend("trainer", 7, [_run(now, 4000)], now, TH, windows=WIN)
    assert v["state"] == w.BAD and v["heal"] == "dispatch" and "counted from window open" in v["detail"], v
    # inside the limit of the opening -> OK even though the last run is ancient
    now = _at(7, 0) + timedelta(minutes=lim - 1)
    assert w.check_backend("trainer", 7, [_run(now, 4000)], now, TH, windows=WIN)["state"] == w.OK
    # past the limit from the opening -> BAD
    now = _at(7, 0) + timedelta(minutes=lim + 1)
    assert w.check_backend("trainer", 7, [_run(now, 4000)], now, TH, windows=WIN)["state"] == w.BAD


def test_trainer_fit_rule_no_unit_fits_the_remaining_window_is_waiting():
    now = _at(23, 50)
    v = w.check_backend("trainer", 3, [_run(now, 4000)], now, TH, windows=WIN, min_need_minutes=22.5)
    assert v["state"] == w.OK and "fits" in v["detail"], v
    now = _at(23, 30)                                                    # positive control: it fits, nothing started
    assert w.check_backend("trainer", 3, [_run(now, 4000)], now, TH, windows=WIN, min_need_minutes=22.5)["state"] == w.BAD


def test_windows_do_not_hide_an_active_run_or_change_unwindowed_backends():
    now = _at(2, 0)
    assert w.check_backend("trainer", 5, [_run(now, 400), _run(now, 1, "queued", 2)], now, TH, windows=WIN)["state"] == w.OK
    assert w.check_backend("github_runner", 5, [_run(now, 400)], now, TH)["state"] == w.BAD     # no windows -> unchanged


def test_the_router_config_declares_the_trainer_windows_the_watchdog_reads():
    from scripts.research import compute_router as cr
    assert cr.load_config()["backends"]["trainer"]["queue"]["windows_utc"] == WIN


# ── due now vs due within the refill horizon (EXITS-OVERNIGHT-1021, 2026-10-22) ──
def test_backend_with_only_not_yet_due_units_is_ok_not_idle():
    # the 2026-10-21 23:20Z false escalation: the weekly census was due at 04:43Z, inside the 6 h refill horizon
    v = w.check_backend("trainer", 0, [run(1, 984)], NOW, TH, due_later=1)
    assert v["state"] == w.OK and "none is due yet" in v["detail"]
    assert v["evidence"]["due_within_refill_horizon"] == 1
    assert w.check_backend("trainer", 1, [run(1, 984)], NOW, TH, due_later=0)["state"] == w.BAD


def test_queue_facts_due_now_never_exceeds_the_horizon_count():
    f = _REAL_QUEUE_FACTS(w._REPO, datetime.now(timezone.utc))
    assert f is not None
    for be, n in f["by_backend_due_now"].items():
        assert n <= f["by_backend"].get(be, 0)


def test_pr_merge_state_rereads_github_lazy_unknown():
    """WSD-S6D (manager 2026-11-06 07:01Z): GitHub answers `unknown` on the first read while it computes
    mergeability; one read of it was reported as could_not_look. Re-read before giving up."""
    answers = iter([{"mergeable_state": "unknown"}, {"mergeable_state": "unknown"}, {"mergeable_state": "dirty"}])
    p = w.GhProbe("o/r")
    p._api = lambda path, key=None: next(answers)
    slept = []
    assert p.pr_merge_state(1, sleep=slept.append) == "dirty" and len(slept) == 2
    p._api = lambda path, key=None: {"mergeable_state": "unknown"}
    assert p.pr_merge_state(2, attempts=3, sleep=lambda s: None) is None  # still unknown -> could not look
    p._api = lambda path, key=None: None
    calls = []
    assert p.pr_merge_state(3, sleep=calls.append) is None and calls == []  # API failure -> None at once


# ── RESEARCH-WATCHDOG-FIX (2026-11-11, incident backend:github_runner@20261111T1059Z) ──
def _due_now(monkeypatch, due, pending):
    from scripts.research import dispatch_queue as dq
    monkeypatch.setattr(dq, "due_within", lambda entry, now, hours=0.0: due if not hours else True)
    return _REAL_QUEUE_FACTS(w._REPO, datetime.now(timezone.utc), pending_fn=lambda units, now: pending(units))


def test_not_yet_due_unit_raises_no_backend_alarm(monkeypatch):
    f = _due_now(monkeypatch, False, lambda u: set())
    assert f["by_backend"] and f["by_backend_due_now"] == {}
    be = next(iter(f["by_backend"]))
    v = w.check_backend(be, f["by_backend_due_now"].get(be, 0), [], NOW, TH, due_later=f["by_backend"][be])
    assert v["state"] == w.OK


def test_dispatcher_pending_unit_is_not_counted_as_stranded(monkeypatch):
    f = _due_now(monkeypatch, True, lambda u: set(u))        # due by cadence, but the dispatcher says "already dispatched"
    assert f["by_backend"] and f["by_backend_due_now"] == {}


def test_due_but_unstarted_unit_still_alarms(monkeypatch):
    f = _due_now(monkeypatch, True, lambda u: set())
    be = next(iter(f["by_backend"]))
    n = f["by_backend_due_now"][be]
    assert n == f["by_backend"][be] > 0
    assert w.check_backend(be, n, [], NOW, TH)["state"] == w.BAD


def test_dispatcher_pending_uses_open_stamp_prs_and_in_flight_runs():
    units = {"A": {"id": "A"}, "B": {"id": "B"}, "C": {"id": "C"}}
    got = w.dispatcher_pending(units, NOW, stamp_fn=lambda: {"A": "PR #1"}, runs_fn=lambda: {"B": NOW})
    assert "A" in got and "C" not in got
    assert w.dispatcher_pending(units, NOW, stamp_fn=lambda: None, runs_fn=lambda: None) == set()


# AM-ML 2026-11-12 (ML overnight item 2b): the idle clock starts when work became due, never before it.
def _util(tmp, run_id, minutes_ago, due, backend="trainer", read_state="measured"):
    (tmp / f"{run_id}.json").write_text(json.dumps({
        "generated_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        "backends": {backend: {"read_state": read_state, "due_waiting": due}}}))


def test_due_since_is_the_oldest_record_of_the_unbroken_due_run(tmp_path):
    for rid, ago, due in ((1, 400, 0), (2, 300, 0), (3, 230, 4), (4, 120, 4), (5, 20, 4)):
        _util(tmp_path, rid, ago, due)
    assert w.due_since(tmp_path, "trainer") == NOW - timedelta(minutes=230)
    _util(tmp_path, 6, 5, 0)                                  # newest says nothing due -> work became due AFTER it
    assert w.due_since(tmp_path, "trainer") == NOW - timedelta(minutes=5)
    assert w.due_since(tmp_path / "absent", "trainer") is None
    (tmp_path / "bad.json").write_text("{")
    assert w.due_since(tmp_path, "trainer") is None          # unreadable -> behave as before, never guess


def test_backend_idle_clock_is_capped_by_minutes_since_due():
    lim = float(TH["backend_idle_minutes"])
    old_start = [run(1, 462)]                                  # last start 462 min ago (the 2026-11-12 escalation shape)
    assert w.check_backend("trainer", 4, old_start, NOW, TH)["state"] == w.BAD          # unchanged without the clock
    recent = (NOW - timedelta(minutes=max(1.0, lim - 5))).isoformat()
    v = w.check_backend("trainer", 4, old_start, NOW, TH, due_since=recent)
    assert v["state"] == w.OK and "due here only since" in v["detail"]
    far = (NOW - timedelta(minutes=lim + 100)).isoformat()
    v = w.check_backend("trainer", 4, old_start, NOW, TH, due_since=far)
    assert v["state"] == w.BAD and f"{lim + 100:.0f} min" in v["detail"]                # reports time since due, not 462


def test_newly_due_work_is_not_idle_since_the_last_start(tmp_path):
    # 2026-11-28 false alarm: 7 units due now, newest dispatcher record due_waiting 0 (4 min old), last start 354 min ago.
    _util(tmp_path, 1, 4, 0, backend="github_runner")
    ds = w.due_since(tmp_path, "github_runner")
    v = w.check_backend("github_runner", 7, [run(1, 354)], NOW, TH, due_since=ds)
    assert v["state"] == w.OK and "due here only since" in v["detail"]
    # control: the same shape with the newest record 90 min old and still no start is a real fault
    d2 = tmp_path / "ctl"
    d2.mkdir()
    _util(d2, 1, 90, 0, backend="github_runner")
    v = w.check_backend("github_runner", 7, [run(1, 354)], NOW, TH, due_since=w.due_since(d2, "github_runner"))
    assert v["state"] == w.BAD


# ── the idle clock starts when the slot became FREE, not when the last run started (kaggle_cpu false alarm 2026-11-19) ──
def _ended(created_min_ago, ended_min_ago, i=1):
    r = run(i, created_min_ago)
    r["updated_at"] = ago(ended_min_ago)
    return r


def test_a_long_run_that_just_finished_is_not_an_idle_backend():
    """RQ-20261118-abab-37: created 83 min ago, held the one kaggle_cpu slot 73 min, ended 1 min ago. The dispatcher's
    next cycle has not run yet; counted from the START this read 'idle 83 min' and escalated."""
    lim = float(TH["backend_idle_minutes"])
    assert 83 > lim > 1
    v = w.check_backend("kaggle_cpu", 6, [_ended(83, 1)], NOW, TH)
    assert v["state"] == w.OK and "slot free for 1 min" in v["detail"], v
    assert v["evidence"]["minutes_since_slot_free"] == 1.0 and v["evidence"]["minutes_since_last_start"] == 83.0


def test_the_slot_free_for_longer_than_the_limit_with_runnable_units_is_still_bad():
    lim = float(TH["backend_idle_minutes"])
    v = w.check_backend("kaggle_cpu", 6, [_ended(200, lim + 10)], NOW, TH)
    assert v["state"] == w.BAD and "the slot has been free for" in v["detail"] and "idle with 6 runnable" in v["detail"], v


def test_a_run_with_no_updated_at_is_read_from_its_start_as_before():
    assert w.check_backend("kaggle_cpu", 6, [run(1, 400)], NOW, TH)["state"] == w.BAD
    assert w.check_backend("kaggle_cpu", 6, [run(1, 30)], NOW, TH)["state"] == w.OK


def test_a_running_run_is_always_busy_whatever_its_age():
    v = w.check_backend("kaggle_cpu", 6, [run(1, 120, "in_progress")], NOW, TH)
    assert v["state"] == w.OK and "queued/in progress" in v["detail"]


def test_fires_grades_due_now_not_the_refill_horizon():
    # WATCHDOG-FIRES-DUE-NOW, MEASURED 2026-11-27 18:13Z: "15 runnable, 0 started for 101 min" while the dispatcher fired
    # every cycle with due_total 0 -- runnable() looks 6 h ahead, so recurring units due later read as owed a fire.
    fx = {"workflow_runs": {w.DISPATCH_WORKFLOW: [run(1, 20)], **{wf: [run(10 + i, 160)] for i, wf in enumerate(w.RESEARCH_WORKFLOWS)}},
          "run_jobs": {"1": [job(20)]}}
    later_only = dict(HEALTHY, runnable=14, by_backend={"github_runner": 14}, by_backend_due_now={})
    v = next(x for x in w.evaluate(w.FixtureProbe(fx), CFG, NOW, later_only) if x["check"] == "dispatcher_fires")
    assert v["state"] == w.OK and v["evidence"]["due_within_refill_horizon"] == 14
    due_now = dict(HEALTHY, runnable=14, by_backend={"github_runner": 14}, by_backend_due_now={"github_runner": 3})
    v = next(x for x in w.evaluate(w.FixtureProbe(fx), CFG, NOW, due_now) if x["check"] == "dispatcher_fires")
    assert v["state"] == w.BAD and v["evidence"]["runnable"] == 3 and v["evidence"]["due_within_refill_horizon"] == 11
    # the queue floor still reads the horizon count (refill must top up before the dispatcher runs dry)
    q = next(x for x in w.evaluate(w.FixtureProbe(fx), CFG, NOW, later_only) if x["check"] == "queue")
    assert q["evidence"]["runnable"] == 14
    # direct: nothing due now but some due later is OK with the horizon named
    assert w.check_fires(0, [], NOW, TH, due_later=5)["evidence"]["due_within_refill_horizon"] == 5


# ── collector age counts from the run's COMPLETION, not its dispatch (false alarm 11-28 23:58Z, run 46183785857) ──
def test_collector_age_anchor_is_completion_time():
    run = {"databaseId": 1, "createdAt": "2026-11-28T19:56:51Z", "updatedAt": "2026-11-28T23:57:03Z"}
    assert w.run_done_at(run) == "2026-11-28T23:57:03Z"
    now = w._ts("2026-11-28T23:58:00Z")
    assert w._age_min(w.run_done_at(run), now) < 5          # one minute after it finished, not 241 min
    assert w._age_min(run["createdAt"], now) > 240          # what the old anchor would have said (the false alarm)


def test_collector_age_anchor_falls_back_to_created_at():
    assert w.run_done_at({"databaseId": 2, "createdAt": "2026-11-28T10:00:00Z"}) == "2026-11-28T10:00:00Z"


def test_fires_idle_clock_starts_when_work_became_due_not_when_the_last_run_started():
    """MEASURED 2026-12-04 16:11Z: 'no research compute run started for 272 min' for a weekly unit that only came due 32 min earlier
    (RQ-20261015-8bbc-01, last dispatched 11-27 15:39Z; fired 16:19Z, run 47374633143). Same fix class as check_backend's due_since."""
    from datetime import timedelta
    stale = [run(1, 272)]
    ok = w.check_fires(1, stale, NOW, TH, due_since_ts=NOW - timedelta(minutes=32))
    assert ok["state"] == w.OK and ok["evidence"]["minutes_since_work_became_due"] == 32.0
    bad = w.check_fires(1, stale, NOW, TH, due_since_ts=NOW - timedelta(minutes=120))        # due long ago and still not fired: a real stall
    assert bad["state"] == w.BAD and bad["heal"] == "dispatch"
    assert w.check_fires(1, stale, NOW, TH)["state"] == w.BAD                                 # no due-since read: the old behaviour
    # through evaluate(): facts carry backend_due_since and by_backend_due_now
    fx = {"workflow_runs": {w.DISPATCH_WORKFLOW: [run(1, 20)], **{wf: [run(10 + i, 272)] for i, wf in enumerate(w.RESEARCH_WORKFLOWS)}},
          "run_jobs": {"1": [job(20)]}}
    facts = dict(HEALTHY, runnable=8, by_backend={"github_runner": 8}, by_backend_due_now={"github_runner": 1},
                 backend_due_since={"github_runner": (NOW - timedelta(minutes=32)).isoformat()})
    v = next(x for x in w.evaluate(w.FixtureProbe(fx), CFG, NOW, facts) if x["check"] == "dispatcher_fires")
    assert v["state"] == w.OK
