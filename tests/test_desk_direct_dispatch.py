"""DESK-DIRECT-DISPATCH (operator 2026-12-06: "no trade from the desk ops should be pushed through the repo in order to get
there"): a desk macro brief goes ops channel -> VM-local dir -> the live trader's rows-watch -> desk_intake, with the SAME
validator and the SAME intake rules; the repo copy is a log and never trades twice."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402

from src.runtime import desk_direct, ops_actions  # noqa: E402

BRIEF_PATH = ROOT / "comms" / "desk" / "macro" / "2026-12-06.json"


def _real():
    b = json.loads(BRIEF_PATH.read_text())
    refs = [b["packet_path"], *(b.get("fetch_paths") or []), *(b.get("analysis_paths") or [])]
    return b, {r: json.loads((ROOT / r).read_text()) for r in refs}


def _ok(*a, **k):
    return []


def test_the_real_2026_12_06_brief_passes_the_repo_validator_on_carried_files(tmp_path):
    """Probe that the full validator runs on the files the POST carries (not the repo copies): the committed brief passes."""
    b, files = _real()
    res = desk_direct.dispatch_macro(b, files, root=tmp_path)
    assert res["exit"] == 0, res
    assert (tmp_path / f"{b['brief_id']}.json").exists()
    log = [json.loads(x) for x in (tmp_path / "dispatch.jsonl").read_text().splitlines()]
    assert log[0]["brief_id"] == b["brief_id"] and log[0]["mirrored_to_repo"] is False
    # idempotent: the same brief again writes nothing new and is not a failure
    again = desk_direct.dispatch_macro(b, files, root=tmp_path)
    assert again["exit"] == 0 and again["idempotent"] is True
    assert len((tmp_path / "dispatch.jsonl").read_text().splitlines()) == 1


def test_a_brief_the_validator_refuses_is_never_written(tmp_path):
    b, files = _real()
    bad = copy.deepcopy(b)
    bad["trades"][0]["proposal"]["stop"]["level"] = None          # a broken bracket
    res = desk_direct.dispatch_macro(bad, files, root=tmp_path)
    assert res["exit"] == 1 and "refused by desk_macro_write.problems" in res["detail"]
    assert not list(tmp_path.glob("DMB-*.json"))


def test_a_changed_body_under_the_same_id_is_refused(tmp_path):
    b, files = _real()
    assert desk_direct.dispatch_macro(b, files, root=tmp_path, problems_fn=_ok)["exit"] == 0
    b2 = dict(b, notes="edited")
    res = desk_direct.dispatch_macro(b2, files, root=tmp_path, problems_fn=_ok)
    assert res["exit"] == 1 and "different body" in res["detail"]


def test_cited_files_must_travel_with_the_post(tmp_path):
    b, files = _real()
    res = desk_direct.dispatch_macro(b, {}, root=tmp_path, problems_fn=_ok)
    assert res["exit"] == 1 and "did not carry" in res["detail"]


@pytest.mark.parametrize("params,needle", [
    ({"kind": "scan_row", "brief": {"brief_id": "DMB-20261206T2305Z"}}, "kind"),
    ({"kind": "macro_brief", "brief": {"brief_id": "x"}}, "brief"),
    ({"kind": "macro_brief", "brief": {"brief_id": "DMB-20261206T2305Z"}, "files": {"/etc/passwd": {}}}, "files["),
    ({"kind": "macro_brief", "brief": {"brief_id": "DMB-20261206T2305Z"}, "extra": 1}, "unknown param"),
])
def test_the_web_api_shape_check(params, needle):
    assert any(needle in e for e in desk_direct.structural_problems(params))


def test_ops_channel_submit_then_run_writes_the_brief(tmp_path, monkeypatch):
    """End to end on the ops channel: Tier 1 autoruns (no Approve card), the runner writes the brief VM-locally."""
    monkeypatch.setenv("OPS_CHANNEL_DIR", str(tmp_path / "ops"))
    b, files = _real()
    assert ops_actions.REGISTRY["desk-dispatch"].tier == 1
    job = ops_actions.submit({"action": "desk-dispatch", "session": "test", "reason": "r",
                              "params": {"kind": "macro_brief", "brief": b, "files": files}}, root=tmp_path / "ops")
    assert job["state"] == "queued" and job["authority"] == "tier1_autorun"
    direct = tmp_path / "direct"
    runners = dict(ops_actions.RUNNERS, run_desk_dispatch=lambda j: ops_actions.run_desk_dispatch(j, direct_root=direct))
    done = ops_actions.run_job(job["job_id"], root=tmp_path / "ops", runners=runners, notify=lambda *_: True)
    assert done["state"] == "done", done
    assert (direct / f"{b['brief_id']}.json").exists()


def test_intake_reads_the_direct_dir_and_keeps_one_copy_per_brief_id(tmp_path):
    repo, direct = tmp_path / "repo", tmp_path / "direct"
    repo.mkdir(), direct.mkdir()
    brief = {"schema": "desk_macro_brief/1", "brief_id": "DMB-20261206T2305Z", "judged_at": "2026-12-06T23:05:00Z",
             "trades": []}
    (direct / "DMB-20261206T2305Z.json").write_text(json.dumps(brief))
    (repo / "2026-12-06_DMB-20261206T2305Z.json").write_text(json.dumps(brief))      # the later repo LOG copy
    (repo / "2026-12-05.json").write_text(json.dumps(dict(brief, brief_id="DMB-20261205T1307Z")))
    got = di.macro_briefs(repo, direct_root=direct)
    assert sorted(b["brief_id"] for b in got) == ["DMB-20261205T1307Z", "DMB-20261206T2305Z"]
    assert next(b for b in got if b["brief_id"] == "DMB-20261206T2305Z")["_path"].endswith("direct/DMB-20261206T2305Z.json")
    # a test that passes only the repo dir reads the repo dir only (the old behaviour)
    assert len(di.macro_briefs(repo)) == 2


def test_the_trader_watch_lists_the_direct_dir(tmp_path, monkeypatch):
    from src.runtime import live_review_rows_watch as w
    d = tmp_path / "macro_direct"
    d.mkdir()
    (d / "DMB-20261206T2305Z.json").write_text("{}")
    monkeypatch.setattr(desk_direct, "direct_dir", lambda root=None: d)
    assert [n for n, _ in w.macro_direct_files()] == ["DMB-20261206T2305Z.json"]
    assert any(n == "direct/DMB-20261206T2305Z.json" for n, _ in w.macro_files())


def test_the_writer_builds_the_ops_call_with_every_cited_file():
    import desk_macro_write as dmw
    b, files = _real()
    body = dmw.direct_body(b, "desk-ops")
    assert body["action"] == "desk-dispatch" and body["params"]["kind"] == "macro_brief"
    assert set(body["params"]["files"]) == set(files) and body["params"]["brief"]["brief_id"] == b["brief_id"]
    assert desk_direct.structural_problems(body["params"]) == []
    assert dmw.OPS_URL.endswith("/api/bot/ops/actions")
