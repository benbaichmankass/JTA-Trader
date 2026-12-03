"""DESK-AREA-COMMODITIES-BUILD-FAILING: every area build job id contains "_" (commodities_energy, us_etf,
macro_followthrough); desk_build_job.py refused them all (exit 2, no result.json)."""
import json
from pathlib import Path

from scripts.ops import desk_build_job as j


def test_area_style_ids_are_valid_and_path_tricks_are_not():
    for ok in ("1796310303-3629019-commodities_energy", "1796311305-3629019-us_etf", "1796309263-3629019-macro_followthrough",
               "1796310303-3629019-ADAUSDT", "abc-123"):
        assert j.valid_job_id(ok), ok
    for bad in ("", "../x", "a/b", "a b", "a.b", "a\\b", "a\n", "a;b"):
        assert not j.valid_job_id(bad), repr(bad)


def test_main_runs_an_underscore_job_and_writes_its_result(tmp_path, monkeypatch):
    monkeypatch.setattr(j, "JOBS", tmp_path)
    d = tmp_path / "1-2-commodities_energy"
    d.mkdir()
    (d / "job.json").write_text(json.dumps({"env": {}, "stages": [{"name": "s", "argv": ["true"], "timeout_s": 5}]}))
    assert j.main(["desk_build_job.py", "1-2-commodities_energy"]) == 0
    assert json.loads(Path(d / "result.json").read_text())["state"] == "ok"
    assert j.main(["desk_build_job.py", "../x"]) == 2
