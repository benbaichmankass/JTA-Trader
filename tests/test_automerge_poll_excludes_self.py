"""The fallback poll in claude-pr-automerge.yml must not count its own in_progress run as pending.

AUTOMERGE-POLL-COUNTS-ITSELF-PENDING (2026-11-29): enableAutoMerge failed ("unstable status") when checks were still
running at arm time, then the poll-then-merge fallback required `!pending.length` over a check list that included this
job's own `open-and-automerge` run (in_progress), so it logged "4 checks, 1 pending" for the whole window although
guards, pytest-collect and pytest-run had finished (#30110, #30193) and left the PR open.

The poll block is lifted out of the workflow text and run in node against fixture check lists, so this tests the code
that ships, not a copy of it. Run: ``python3 -m pytest tests/test_automerge_poll_excludes_self.py``
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "claude-pr-automerge.yml"
NODE = shutil.which("node")

_START = "const SELF_JOB = 'open-and-automerge';"
_END = "if (real.length && !pending.length) {"


def _block() -> str:
    text = WF.read_text()
    a = text.index(_START)
    b = text.index(_END, a)
    return text[a:b]


def _run(checks):
    js = ("const checks = %s;\nconst core = {notice(){}, setFailed(m){ out.failed = m; }};\nconst i = 0;\n"
          "const out = {failed: null, merge: false};\n(function(){\n%s\n"
          "if (real.length && !pending.length) out.merge = true;\n})();\nconsole.log(JSON.stringify(out));"
          % (json.dumps(checks), _block().replace("return;", "")))
    r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, check=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


SELF_RUN = {"name": "open-and-automerge", "status": "in_progress", "conclusion": None}
DONE = [{"name": n, "status": "completed", "conclusion": "success"} for n in ("guards", "pytest-collect", "pytest-run")]


def test_the_block_is_present_and_uses_the_self_job_rule():
    b = _block()
    assert "name !== SELF_JOB" in b and "real.length" in _END


@pytest.mark.skipif(NODE is None, reason="node not installed")
class TestPollDryRun:
    def test_all_real_checks_green_and_only_the_self_run_in_progress_merges(self):
        assert _run(DONE + [SELF_RUN]) == {"failed": None, "merge": True}

    def test_a_real_check_still_running_does_not_merge(self):
        run = DONE[:2] + [{"name": "pytest-run", "status": "in_progress", "conclusion": None}, SELF_RUN]
        assert _run(run)["merge"] is False

    def test_only_the_self_run_attached_never_merges(self):
        assert _run([SELF_RUN])["merge"] is False
        assert _run([])["merge"] is False

    def test_a_failed_real_check_still_refuses(self):
        bad = DONE[:2] + [{"name": "pytest-run", "status": "completed", "conclusion": "failure"}, SELF_RUN]
        out = _run(bad)
        assert out["merge"] is False or out["failed"]
        assert out["failed"] and "pytest-run" in out["failed"]


def test_the_old_behaviour_is_reproduced_when_the_self_run_is_counted(tmp_path):
    """Control: the pre-fix expression counts the self run as pending, so it never merges (the measured defect)."""
    if NODE is None:
        pytest.skip("node not installed")
    js = ("const checks=%s;const pending=checks.filter(c=>c.status!=='completed');"
          "console.log(JSON.stringify({merge: !!(checks.length && !pending.length)}));" % json.dumps(DONE + [SELF_RUN]))
    out = json.loads(subprocess.run([NODE, "-e", js], capture_output=True, text=True, check=True).stdout)
    assert out == {"merge": False}
