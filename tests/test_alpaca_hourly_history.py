"""alpaca_hourly_history: the self-test is the contract (alignment in ET across DST, RTH filter, half-hour close bar, parity, fetch loop)."""
import importlib.util
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "scripts" / "research" / "alpaca_hourly_history.py"
_spec = importlib.util.spec_from_file_location("alpaca_hourly_history", _P)
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)


def test_self_test():
    M._self_test()


def test_empty_aggregate():
    assert M.aggregate([]).empty


def test_main_requires_args(capsys):
    import pytest
    with pytest.raises(SystemExit):
        M.main([])


def test_history_verdict_is_the_registered_rule_and_never_grades_a_partial_history_as_built():
    """RQ-20261128-9d4b-01: BUILT only when the aggregation reproduces the committed bars AND the older history is long enough."""
    import copy
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
    import alpaca_hourly_history as H
    ok = {"symbols": {"GDX": {"read_state": "measured", "rows": 15800, "rows_before_committed": 15300,
                              "parity": {"read_state": "measured", "n_both": 520, "close_match_frac": 0.99}}}}
    assert H.grade_history(ok, "GDX", None)["verdict"] == "pass"
    bad = copy.deepcopy(ok); bad["symbols"]["GDX"]["parity"]["close_match_frac"] = 0.70
    assert H.grade_history(bad, "GDX", None)["verdict"] == "fail"                  # does not reproduce the committed bars: do not trust
    short = copy.deepcopy(ok); short["symbols"]["GDX"]["rows_before_committed"] = 9000
    assert H.grade_history(short, "GDX", None)["verdict"] == "indeterminate"        # partial history is never BUILT
    small = copy.deepcopy(ok); small["symbols"]["GDX"]["parity"]["n_both"] = 50
    assert H.grade_history(small, "GDX", None)["verdict"] == "indeterminate"
    assert H.grade_history({"symbols": {}}, "GDX", None)["read_state"] == "could_not_look"
