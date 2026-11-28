"""KAGGLE-KERNEL-QUEUED-TIMEOUT (2026-11-28): a Kaggle kernel that never left QUEUED lands as an existing closed read_state
(producer_failed) marked KERNEL NEVER STARTED; the dispatcher does not count such a row toward the retry cap."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("dq_nsk", REPO / "scripts" / "research" / "dispatch_queue.py")
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

NEVER = "producer_failed: KERNEL NEVER STARTED (kernel stayed QUEUED past the start deadline)"
REAL = "producer_failed: cmd 0 exit=1"


def _rows(root, uid, notes):
    d = root / uid
    d.mkdir(parents=True)
    for i, n in enumerate(notes):
        (d / f"{i}.jsonl").write_text(json.dumps({"read_state": "producer_failed", "note": n}) + "\n")
    return root


def test_mark_literal_matches_script_run():
    from scripts.research import script_run
    assert dq.KERNEL_NEVER_STARTED_MARK == script_run.KERNEL_NEVER_STARTED_MARK


def test_never_started_rows_do_not_count_toward_cap(tmp_path):
    root = _rows(tmp_path, "U", [NEVER, NEVER, NEVER, NEVER])
    assert dq.nonverdict_attempts("U", root) == 1          # still re-armable, and never past the cap
    assert dq.MAX_NONVERDICT_RETRIES >= 1


def test_real_failures_still_count(tmp_path):
    root = _rows(tmp_path, "U", [NEVER, REAL, REAL])
    assert dq.nonverdict_attempts("U", root) == 2


def test_a_verdict_row_still_ends_it(tmp_path):
    root = _rows(tmp_path, "U", [NEVER])
    (root / "U" / "v.jsonl").write_text(json.dumps({"read_state": "measured"}) + "\n")
    assert dq.nonverdict_attempts("U", root) == 0


def test_derive_record_marks_never_started(tmp_path):
    from scripts.research import script_run
    out = tmp_path / "out"
    out.mkdir()
    (out / "kaggle-session.log").write_text("x\nKERNEL NEVER STARTED (QUEUED > 25 min)\n")
    assert script_run._kernel_never_started(out)
    (out / "kaggle-session.log").write_text("kernel final status: ERROR\n")
    assert not script_run._kernel_never_started(out)
    assert not script_run._kernel_never_started(tmp_path / "nope")
