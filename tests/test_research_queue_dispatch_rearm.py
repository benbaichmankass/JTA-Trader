"""PI-20261118-JFWRQYOV-0001: the research dispatcher re-arms itself.

MEASURED 2026-11-18: the workflow_run REFILL never fires for runs the dispatcher starts (they are created by
github-actions[bot] through GITHUB_TOKEN), and schedule-keeper only runs on a push to main, so cycles were hours apart
and each fired ~5 short units. The `rearm` job is the heartbeat that depends on neither. These tests pin its shape.
"""
from __future__ import annotations

from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "research-queue-dispatch.yml"


def _wf():
    return yaml.safe_load(WF.read_text(encoding="utf-8"))


def test_rearm_job_follows_dispatch_and_has_no_shared_group():
    job = _wf()["jobs"]["rearm"]
    assert job["needs"] == ["dispatch"]
    # no `concurrency:` on purpose: it must not hold the dispatch group while it sleeps
    assert "concurrency" not in job
    assert job["permissions"]["actions"] == "write"
    assert job["runs-on"] == "ubuntu-latest"  # B13: research never lands on the ops pool


def test_rearm_runs_after_a_failed_cycle_but_not_after_a_skipped_or_cancelled_one():
    cond = _wf()["jobs"]["rearm"]["if"]
    assert "always()" in cond
    assert "needs.dispatch.result != 'skipped'" in cond
    assert "needs.dispatch.result != 'cancelled'" in cond


def test_rearm_redispatches_this_workflow_on_main_and_does_not_count_an_open_previous_cycle():
    text = "\n".join(s.get("run", "") for s in _wf()["jobs"]["rearm"]["steps"])
    assert "gh workflow run research-queue-dispatch.yml --ref main" in text
    # an in_progress run is the previous cycle's land job: counting it would end the chain after one hop
    jq = next(ln for ln in text.splitlines() if 'select(.status=="queued"' in ln)
    assert "in_progress" not in jq
    # short wait with work left, long heartbeat wait without
    assert "wait_s=150" in text and "wait_s=1800" in text


def test_dispatch_job_exports_the_summary_counts_the_rearm_reads():
    wf = _wf()
    outs = wf["jobs"]["dispatch"]["outputs"]
    assert "dispatched" in outs and "deferred" in outs
    flag = next(s for s in wf["jobs"]["dispatch"]["steps"] if s.get("id") == "flag")
    assert "dispatched=" in flag["run"] and "deferred=" in flag["run"]


def test_a_bot_dispatch_still_fires():
    """The re-armed run is a workflow_dispatch by the bot; the fire gate must keep treating that as FIRE."""
    env = _wf()["jobs"]["dispatch"]["env"]["FIRE"]
    assert "github.actor == 'github-actions[bot]'" in env


def test_dispatch_job_rearms_inline_when_work_is_left():
    """2026-11-18: the separate rearm job waited 6-13 min for a runner, so cycles ran 19-21 min apart."""
    wf = _wf()
    step = next(s for s in wf["jobs"]["dispatch"]["steps"] if s.get("id") == "rearm_inline")
    assert "always()" in step["if"] and "steps.flag.outputs.fire == 'true'" in step["if"]
    assert "gh workflow run research-queue-dispatch.yml --ref main" in step["run"]
    assert "rearmed=true" in step["run"]
    jq = next(ln for ln in step["run"].splitlines() if 'select(.status=="queued"' in ln)
    assert "in_progress" not in jq
    assert wf["jobs"]["dispatch"]["outputs"]["rearmed"] == "${{ steps.rearm_inline.outputs.rearmed }}"
    # the inline step must run before the steps that turn the job red, or a failed cycle would never re-arm inline
    names = [s.get("id") or s.get("name") for s in wf["jobs"]["dispatch"]["steps"]]
    assert names.index("rearm_inline") < names.index("Fail the job if the collector lost a run's rows")


def test_rearm_job_skips_when_inline_rearm_happened_and_outlives_its_longest_sleep():
    job = _wf()["jobs"]["rearm"]
    assert "needs.dispatch.outputs.rearmed != 'true'" in job["if"]
    # the idle heartbeat sleeps 1800 s; a 20-min timeout killed it before it could re-dispatch
    assert job["timeout-minutes"] * 60 > 1800 + 120


# ── GH-API-RATE-LIMIT-1126: a failed lookup of the waiting runs must re-arm, never read as "pending" ─────────────────────

import subprocess  # noqa: E402

import pytest  # noqa: E402


def _rearm_snippet(job: str, step_id: str | None) -> str:
    steps = _wf()["jobs"][job]["steps"]
    step = next(s for s in steps if (step_id is None or s.get("id") == step_id) and "other=$(gh api" in s.get("run", ""))
    lines = step["run"].splitlines()
    start = next(i for i, ln in enumerate(lines) if "other=$(gh api" in ln)
    # from the lookup (its --jq continuation line is part of the same command) to the end of the step
    return "\n".join(lines[start:])


def _run_snippet(snippet: str, tmp_path, *, gh_out: str, gh_rc: int) -> list[str]:
    calls = tmp_path / "calls"
    calls.write_text("")
    script = (
        'GH_REPO=o/r; THIS_RUN=1; GITHUB_OUTPUT="$TMP_OUT"; : > "$GITHUB_OUTPUT"\n'
        'gh() { if [ "$1" = api ]; then printf "%s" "$STUB_OUT"; return "$STUB_RC"; fi; echo "gh $*" >> "$CALLS"; return 0; }\n'
        + snippet + "\n"
    )
    subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True, timeout=30,
                   env={"PATH": "/usr/bin:/bin", "STUB_OUT": gh_out, "STUB_RC": str(gh_rc), "CALLS": str(calls),
                        "TMP_OUT": str(tmp_path / "out")})
    return [ln for ln in calls.read_text().splitlines() if ln]


@pytest.mark.parametrize("job,step_id", [("dispatch", "rearm_inline"), ("rearm", None)])
@pytest.mark.parametrize("gh_out,gh_rc,rearms", [
    ('{"message":"API rate limit exceeded for installation","status":"403"}', 1, True),   # the 2026-11-26 failure: JSON on stdout, exit 1
    ("", 1, True),                                                                      # no output at all
    ("0", 0, True),                                                                     # nothing waiting: re-arm (unchanged)
    ("2", 0, False),                                                                    # another cycle really is waiting: do not re-arm (unchanged)
])
def test_a_failed_or_unreadable_lookup_rearms_and_a_real_pending_cycle_does_not(tmp_path, job, step_id, gh_out, gh_rc, rearms):
    snippet = _rearm_snippet(job, step_id).replace("sleep 60", "true")
    calls = _run_snippet(snippet, tmp_path, gh_out=gh_out, gh_rc=gh_rc)
    fired = any(c.startswith("gh workflow run research-queue-dispatch.yml") for c in calls)
    assert fired is rearms, (gh_out, gh_rc, calls)


def test_rearm_guards_count_only_runs_newer_than_this_one():
    """RQ-DISPATCH-CHAIN-STALL-1129: run #2311 counted an OLDER run as 'pending' and skipped its re-arm; no successor existed."""
    wf = _wf()
    inline = next(s for s in wf["jobs"]["dispatch"]["steps"] if s.get("id") == "rearm_inline")["run"]
    job = "\n".join(s.get("run", "") for s in wf["jobs"]["rearm"]["steps"])
    for text in (inline, job):
        jq = next(ln for ln in text.splitlines() if 'select(.status=="queued"' in ln)
        assert "select(.id > (env.THIS_RUN|tonumber))" in jq
        assert "!= env.THIS_RUN" not in jq


def test_backstop_dispatches_when_work_is_left_and_no_newer_run_is_open():
    job = _wf()["jobs"]["backstop"]
    assert job["needs"] == ["dispatch", "land"]
    assert "always()" in job["if"] and "needs.dispatch.outputs.deferred != '0'" in job["if"]
    assert "needs.dispatch.result != 'skipped'" in job["if"] and "needs.dispatch.result != 'cancelled'" in job["if"]
    assert "concurrency" not in job and job["permissions"]["actions"] == "write"
    text = "\n".join(s.get("run", "") for s in job["steps"])
    jq = next(ln for ln in text.splitlines() if "select(.id > (env.THIS_RUN|tonumber))" in ln)
    assert 'select(.status!="completed")' in jq  # a newer run in ANY open state is the successor
    assert "gh workflow run research-queue-dispatch.yml --ref main" in text
    assert "newer=0" in text  # unknown is not 'pending': an unreadable API answer dispatches
