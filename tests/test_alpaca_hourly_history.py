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
