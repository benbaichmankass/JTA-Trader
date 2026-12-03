"""ML-ENTRY-DESK-REVIEW-SHADOW: the wake's own self-test (pure planning, packets cut at the creation time, dedupe, flags)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_self_test_passes():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/ops/ml_entry_review_wake.py"), "--self-test"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout


def test_workflow_is_shadow_only_and_has_no_order_path():
    y = (ROOT / ".github/workflows/ml-entry-review-wake.yml").read_text()
    assert "ml_entry_review_wake.py" in y and "SHADOW" in y
    for banned in ("system-action", "set-account-mode", "execution:", "accounts.yaml"):
        assert banned not in y
