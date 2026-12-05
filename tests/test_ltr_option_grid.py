"""ltr_option_grid: coverage counts, row plan, idempotent emit, policy collation."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from scripts.ops import ltr_option_grid as g


def _repo(tmp: Path) -> Path:
    (tmp / "config").mkdir()
    (tmp / "config" / "accounts.yaml").write_text(yaml.safe_dump({"accounts": {
        "a1": {"strategies": ["leg_full", "leg_noco", "leg_none"]},
        "a2": {"strategies": ["leg_full"]},
        "dead": {"retired": True, "strategies": ["leg_dead"]}}}))
    ev = tmp / "comms" / "strategy_evidence"
    (ev / "ltr_corpus").mkdir(parents=True)
    for leg in ("leg_full", "leg_noco"):
        (ev / f"{leg}.json").write_text(json.dumps({"n_trades_oos": 40}))
    (ev / "ltr_corpus" / "leg_full__corpus.json").write_text(json.dumps({"n_trades": 900}))
    return tmp


def test_coverage_counts(tmp_path):
    cov = g.coverage(_repo(tmp_path))
    assert cov["counts"] == {"legs": 3, "no_evidence": 1, "evidence_no_corpus": 1, "full_history": 1}
    assert "leg_dead" not in cov["legs"]
    assert cov["legs"]["leg_full"]["accounts"] == ["a1", "a2"]
    assert cov["legs"]["leg_none"]["prices_from"].startswith("nothing")


def test_plan_rows_one_per_missing_leg_and_one_corpus_row(tmp_path):
    rows = g.plan_rows(g.coverage(_repo(tmp_path)))
    ids = [r["id"] for r in rows]
    assert ids == ["LTR-EVID-LEG-NONE", "LTR-CORPUS-COVERAGE"]


def test_emit_dry_run_then_idempotent(tmp_path, monkeypatch):
    rows = g.plan_rows(g.coverage(_repo(tmp_path)))
    st = tmp_path / "st.json"
    assert {r["action"] for r in g.emit(rows, st, "t", dry_run=True)} == {"add(dry-run)"}
    calls = []

    class P:
        returncode = 0
        stdout = ""
        stderr = ""
    monkeypatch.setattr(g.subprocess, "run", lambda cmd, **k: (calls.append(cmd), P())[1])
    monkeypatch.setattr(g, "_row_exists", lambda rid: False)
    first = g.emit(rows, st, "t", dry_run=False)
    assert [r["action"] for r in first] == ["add", "add"]
    n = len(calls)
    second = g.emit(rows, st, "t", dry_run=False)
    assert [r["action"] for r in second] == ["unchanged", "unchanged"] and len(calls) == n


def test_policy_cache_collates_graded_unit(tmp_path):
    q = tmp_path / "research" / "queue"
    q.mkdir(parents=True)
    (q / "RQ-1.yaml").write_text(yaml.safe_dump({"id": "RQ-1", "related": ["LTR-BANK-R-POLICY"], "iteration": {"subject": "leg_full"},
                                                 "grading": {"verdict": "pass", "graded_at": "2026-12-05", "reason": "ok"}}))
    (q / "RQ-2.yaml").write_text(yaml.safe_dump({"id": "RQ-2", "related": ["OTHER"], "iteration": {"subject": "x"}, "grading": {"verdict": "pass"}}))
    (q / "RQ-3.yaml").write_text(yaml.safe_dump({"id": "RQ-3", "related": ["LTR-BANK-R-POLICY"], "iteration": {"subject": "ungraded"}}))
    out = g.policy_cache(tmp_path)
    assert list(out) == ["leg_full"] and out["leg_full"]["unit"] == "RQ-1" and out["leg_full"]["verdict"] == "pass"
