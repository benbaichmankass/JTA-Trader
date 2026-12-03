"""ML-ENTRY-DESK-REVIEW-GRADE: the grader's self-test pins the pre-registered PASS / FAIL / INDETERMINATE rule."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_self_test_passes():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/research/ml_entry_desk_review_grade.py"), "--self-test"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_rule_constants_are_the_registered_ones():
    src = (ROOT / "scripts/research/ml_entry_desk_review_grade.py").read_text()
    for needle in ("N_FLOOR = 20", "DIFF_PASS = 0.30", "T_PASS = 2.0", "DIFF_FAIL_BOUND = 0.10", "DELAY_MIN = 5"):
        assert needle in src
