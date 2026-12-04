"""desk_build_job keeps each stage's stderr on disk, also when the stage exits 0 (#31670's candle-read causes)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import desk_build_job


def test_successful_stage_stderr_is_saved(tmp_path):
    (tmp_path / "job.json").write_text(json.dumps({"stages": [
        {"name": "builder", "argv": [sys.executable, "-c", "import sys; print('x', file=sys.stderr)"], "timeout_s": 30}]}))
    res = desk_build_job.run(tmp_path)
    assert res["state"] == "ok"
    assert (tmp_path / "builder.stderr").read_text().strip() == "x"
