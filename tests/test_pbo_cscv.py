"""pbo_cscv.py: noise -> PBO ~1/2, a planted edge -> PBO ~0; series files merge on the week key; a shared config must agree."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import pbo_cscv  # noqa: E402


def test_self_test():
    pbo_cscv.self_test()


def test_load_series_merges_and_refuses_a_disagreeing_shared_column(tmp_path):
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    a.write_text(json.dumps({"weeks": ["2025-W01", "2025-W02"], "matrix": {"base": [1.0, 2.0], "arm1": [0.5, 0.0]}}))
    b.write_text(json.dumps({"weeks": ["2025-W01", "2025-W02"], "matrix": {"base": [1.0, 2.0], "arm2": [0.0, 3.0]}}))
    weeks, m = pbo_cscv.load_series([str(a), str(b)])
    assert weeks == ["2025-W01", "2025-W02"] and sorted(m) == ["arm1", "arm2", "base"]
    b.write_text(json.dumps({"weeks": ["2025-W01"], "matrix": {"base": [9.0]}}))
    with pytest.raises(ValueError):
        pbo_cscv.load_series([str(a), str(b)])


def test_arm_columns_names_each_files_arm_by_its_id_and_takes_one_base(tmp_path):
    """b0f1-01 (2026-11-29): 12 --arm runs each name their configuration 'arm'; without the flag they collide."""
    def f(name, arm_vals, base_vals):
        p = tmp_path / name / "series.json"
        p.parent.mkdir()
        p.write_text(json.dumps({"arm": name, "weeks": ["2025-W01", "2025-W02"],
                                 "matrix": {"arm": arm_vals, "base": base_vals}}))
        return str(p)
    a, b = f("long_mute", [1.0, 0.0], [5.0, 5.0]), f("sl_wide", [0.0, 2.0], [7.0, 7.0])   # bases differ: different trade sets
    with pytest.raises(ValueError):
        pbo_cscv.load_series([a, b])                                                      # the old failure, still refused by default
    weeks, m = pbo_cscv.load_series([a, b], arm_columns=True, base_from=b)
    assert sorted(m) == ["base", "long_mute", "sl_wide"]
    assert m["base"] == [7.0, 7.0] and m["long_mute"] == [1.0, 0.0] and m["sl_wide"] == [0.0, 2.0]
