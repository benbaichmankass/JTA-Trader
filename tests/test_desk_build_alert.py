"""DESK-AREA-BUILD-INTERRUPTED-ALERT: one flag per run of failed area builds; the area keeps trying."""
from __future__ import annotations

import json
from pathlib import Path

from src.runtime import desk_build_alert as A


def L(area, disp, pid=None, **kw):
    return {"area": area, "disposition": disp, "packet_id": pid, **kw}


def test_trailing_failures_counts_only_the_areas_own_run_and_a_landed_packet_ends_it():
    labels = [L("e", "posted", "P1"), L("e", "interrupted"), L("u", "could_not_build"), L("e", "deduped"), L("e", "could_not_build"),
              L("u", "posted", "P2")]
    assert A.trailing_failures(labels, "e") == 2          # the deduped label (no build attempted) is skipped, not a reset
    assert A.trailing_failures(labels, "u") == 0          # u's own latest landed
    assert A.trailing_failures([L("e", "interrupted")] * 41, "e") == 41
    assert A.trailing_failures([], "e") == 0 and A.trailing_failures([{"bad": 1}, "x"], "e") == 0


def test_should_flag_first_at_two_then_every_twelve_more():
    assert [A.should_flag(n, 0) for n in (0, 1, 2, 3)] == [False, False, True, True]
    assert A.should_flag(5, 2) is False and A.should_flag(13, 2) is False and A.should_flag(14, 2) is True


def test_one_flag_per_run_retry_on_a_failed_send_and_a_new_run_flags_again(tmp_path):
    lp, sd, sent = tmp_path / "labels.jsonl", tmp_path / "areas", []

    def put(*ls):
        lp.write_text("".join(json.dumps(x) + "\n" for x in ls))

    def run(ok=True):
        return A.check_areas(["e", "u"], lp, sd, send=lambda t: sent.append(t) or ok)
    put(L("e", "interrupted"))
    assert run()["areas"]["e"] == {"streak": 1, "flagged": False} and sent == []
    put(L("e", "interrupted"), L("e", "could_not_build", reason="unit killed"))
    assert run(ok=False)["areas"]["e"] == {"streak": 2, "flagged": False} and len(sent) == 1       # send failed: not remembered
    r = run()
    assert r["areas"]["e"] == {"streak": 2, "flagged": True} and len(sent) == 2                    # retried, now remembered
    assert "desk area e: 2 builds in a row" in sent[-1] and "unit killed" in sent[-1] and "nothing is halted" in sent[-1]
    run(), run()
    assert len(sent) == 2                                                                           # ONE flag per run
    put(L("e", "interrupted"), L("e", "could_not_build"), L("e", "posted", "P9"))
    run()
    assert json.loads((sd / "e" / A.STATE_NAME).read_text()) == {"flagged_at": 0} and len(sent) == 2   # the run ended
    put(L("e", "interrupted"), L("e", "interrupted"))
    run()
    assert len(sent) == 3                                                                           # a NEW run flags again


def test_an_unreadable_label_log_is_could_not_look_never_no_failures_and_nothing_raises(tmp_path):
    r = A.check_areas(["e"], tmp_path / "missing.jsonl", tmp_path / "s", send=lambda t: True)
    assert r["read_state"] == "could_not_look" and r["areas"] == {}
    lp = tmp_path / "l.jsonl"
    lp.write_text(json.dumps(L("e", "interrupted")) + "\n" + json.dumps(L("e", "interrupted")) + "\n")

    def boom(t):
        raise RuntimeError("telegram down")
    assert A.check_areas(["e"], lp, tmp_path / "s", send=boom)["areas"]["e"] == {"streak": 2, "flagged": False}


def test_run_areas_runs_the_alert_after_the_areas_and_a_broken_alert_never_stops_it(tmp_path, monkeypatch):
    from src.runtime import desk_event_trigger as det
    calls = []
    monkeypatch.setattr(A, "check_areas", lambda areas, lp, sd, **k: calls.append((list(areas), Path(lp).name)) or {"read_state": "read", "areas": {}})
    monkeypatch.setattr(det, "run_once", lambda **k: {"state": "quiet"})
    out = det.run_areas(areas={"x": {"enabled": True}, "off": {"enabled": False}}, logs=tmp_path, receipt=tmp_path / "r.json")
    assert calls == [(["x"], "trigger_labels.jsonl")] and out["build_failure_alert"]["read_state"] == "read"
    monkeypatch.setattr(A, "check_areas", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert det.run_areas(areas={"x": {"enabled": True}}, logs=tmp_path, receipt=tmp_path / "r.json")["state"] == "ok"
