from datetime import datetime, timedelta, timezone

from src.runtime import research_catalog as rc

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _u(i, status, prio=2, result_hours_ago=None, backend="runner", wf="e35-bracket-sweep.yml"):
    at = None if result_hours_ago is None else (NOW - timedelta(hours=result_hours_ago)).isoformat()
    return {"id": i, "status": status, "priority": prio, "theme": "t", "latestResultAt": at, "backend": backend,
            "dataUsed": {"workflow": wf}, "rule": {"id": "R", "text": "x"}, "power": {"expectedN": 50},
            "verdict": "pass" if at else None}


def test_recent_window_and_queue_paging():
    units = [_u("RQ-A", "result", result_hours_ago=2), _u("RQ-B", "result", result_hours_ago=30)]
    units += [_u(f"RQ-Q{i:02d}", "queued", prio=1 + i % 3) for i in range(15)]
    units.append(_u("RQ-D", "due", prio=3))
    out = rc.build_pipeline(units, now=NOW, limit=10)
    assert [r["id"] for r in out["recent"]] == ["RQ-A"]
    assert out["queueTotal"] == 16 and len(out["queue"]) == 10 and out["hasMore"]
    assert out["queue"][0]["id"] == "RQ-D"  # due before queued
    nxt = rc.build_pipeline(units, now=NOW, offset=10, limit=10)
    assert len(nxt["queue"]) == 6 and not nxt["hasMore"] and nxt["queue"][0]["position"] == 11


def test_backend_label():
    assert rc._backend_label(_u("x", "queued", backend="trainer")) == "trainer VM"
    assert rc._backend_label(_u("x", "queued", wf="kaggle-run.yml")) == "kaggle"


def test_pins_come_first_and_move():
    units = [_u(f"RQ-Q{i}", "queued") for i in range(4)]
    out = rc.build_pipeline(units, now=NOW, order=["RQ-Q3", "RQ-Q1"])
    assert [r["id"] for r in out["queue"]][:3] == ["RQ-Q3", "RQ-Q1", "RQ-Q0"]
    ids = ["a", "b", "c"]
    assert rc.move_in_order(ids, "c", "up") == ["a", "c", "b"]
    assert rc.move_in_order(ids, "a", "down", over="c") == ["b", "c", "a"]
    for args, msg in ((("a", "up"), "at_top"), (("c", "down"), "at_bottom"), (("z", "up"), "unknown_id")):
        try:
            rc.move_in_order(ids, *args)
        except ValueError as e:
            assert str(e) == msg
        else:
            raise AssertionError(msg)


def test_dispatcher_applies_pins_and_falls_back():
    import types
    from scripts.research import dispatch_queue as dq
    jobs = [types.SimpleNamespace(id=i) for i in "ABCD"]
    assert [j.id for j in dq.apply_operator_order(jobs, ["C", "A"])] == ["C", "A", "B", "D"]
    assert dq.apply_operator_order(jobs, None) is jobs
    assert dq.operator_order("t", fetch=lambda: {"read_state": "read", "order": ["C"]}) == ["C"]
    def boom():
        raise OSError("down")
    assert dq.operator_order("t", fetch=boom) is None
    assert dq.operator_order("t", fetch=lambda: {"read_state": "could_not_look", "order": None}) is None
