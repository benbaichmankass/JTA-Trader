"""The ENTRY candidate grader must refit and score on the SAME table the retrain trains on (mask_dead=True).

Run 46264746335 (2026-11-29): the retrain built its table with mask_dead=True while the grader read the unmasked table, so the graded candidate
(and the served model's score) used dead-bar-contaminated cross-sectional features the live path never sees. The verdict flipped with the masking:
PASS unmasked (-0.355 vs served -0.523), FAIL masked (-0.761 vs -0.703). The planted defect below is the old read.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "research"))
sys.path.insert(0, str(REPO))

import ml_decision_entry as E  # noqa: E402
import ml_entry_candidate_grade as G  # noqa: E402
import ml_entry_retrain as R  # noqa: E402


def test_grader_reads_the_masked_table(monkeypatch):
    seen = {}

    def fake_build_table(cache, symbols, *a, **kw):
        seen["kw"] = kw
        return "TAB"

    monkeypatch.setattr(E, "build_table", fake_build_table)
    monkeypatch.setattr(E, "universe", lambda: ["BTCUSDT"])
    assert G._read_tab(Path("/nonexistent")) == "TAB"
    assert seen["kw"].get("mask_dead") is True, "the grader must build the table with mask_dead=True, as the retrain does (the old unmasked read fails this)"


def test_retrain_still_builds_the_masked_table():
    """If the retrain ever stops masking, the grader must follow: the two are one decision (G.MASK_DEAD)."""
    assert "mask_dead=True" in inspect.getsource(R.run) or "mask_dead=True" in inspect.getsource(R)
    assert G.MASK_DEAD is True


def test_evidence_records_the_table_choice():
    assert '"table_mask_dead": MASK_DEAD' in inspect.getsource(G.run)
