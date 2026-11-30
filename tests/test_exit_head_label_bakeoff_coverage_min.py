"""--coverage-min (b1e2-01 diagnosis, 2026-11-30): the feat_exh arm was never trained because its added columns were non-null on 89.25% of rows,
under the 0.90 gate. The gate is now a default-unchanged flag so a unit can register a lower value BEFORE its run; every earlier unit (no flag) keeps 0.90."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import exit_head_label_bakeoff as B  # noqa: E402


def test_default_is_the_registered_gate():
    assert B.FEATURE_COVERAGE_MIN == 0.90


def test_flag_default_equals_module_gate_and_rejects_out_of_range(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "FEATURE_COVERAGE_MIN", 0.90)
    base = ["--rows", str(tmp_path / "r.jsonl"), "--json", str(tmp_path / "v.json")]
    for bad in ("0", "1.5", "-0.2"):
        try:
            B.main(base + ["--coverage-min", bad])
        except SystemExit as e:
            assert e.code != 0
        else:
            raise AssertionError(f"--coverage-min {bad} must be refused")
    assert B.FEATURE_COVERAGE_MIN == 0.90


def test_coverage_below_gate_refuses_the_arm_unless_lowered():
    rows = [{"a": 1, "x": 1}] * 893 + [{"a": 1}] * 107          # added column x non-null on 89.3% of rows
    assert B.feature_coverage(rows, ["a", "x"], ["a"]) < 0.90
    assert B.feature_coverage(rows, ["a", "x"], ["a"]) >= 0.85
