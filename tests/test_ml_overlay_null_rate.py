import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import ml_overlay_null_rate as N  # noqa: E402


def test_null_rate_smoke():
    r = N.run(2)
    assert r["k"] == 2 and 0 <= r["n_pass"] <= 2 and r["alpha"] == 0.05
    assert r["verdict"] in ("pass", "fail") and 0.0 <= r["ub95"] <= 1.0
