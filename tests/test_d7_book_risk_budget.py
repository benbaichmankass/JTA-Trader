"""Self-test of scripts/research/d7_book_risk_budget.py (unit RQ-20261202-e7b2-01): every budget arm and decide()."""
import importlib.util
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "scripts" / "research" / "d7_book_risk_budget.py"


def _mod():
    spec = importlib.util.spec_from_file_location("d7_book_risk_budget", _P)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_self_test():
    _mod()._self_test()


def test_arms_cover_registered_rule():
    names = [a[0] for a in _mod().arms()]
    assert names == ["A0", "CAP_T3.0", "CAP_T4.5", "CAP_T6.0", "CAP_D3.0", "CAP_D4.5", "SCALE_T4.5"]


def test_unit_id_resolves_to_queue_file():
    m = _mod()
    p = m.resolve_unit("RQ-20261202-e7b2-01")
    assert p.name == "RQ-20261202-e7b2-01.yaml" and p.exists()
