"""The D9 fill-model harness's own self-test (grading rule, outcome arithmetic, print store, fast parser parity) runs in CI."""
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "research" / "ml_entry_limit_fillmodel.py"


def test_self_test_passes():
    r = subprocess.run([sys.executable, str(SCRIPT), "--self-test"], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "self-test ok" in r.stdout, r.stdout + r.stderr
