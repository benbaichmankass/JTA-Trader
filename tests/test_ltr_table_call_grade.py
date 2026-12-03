"""ltr_table_call_grade: the registered rule's verdict paths (unit RQ-20261203-f3a2-01)."""
import importlib.util
from pathlib import Path

_s = importlib.util.spec_from_file_location("ltr_table_call_grade", Path(__file__).resolve().parents[1] / "scripts/research/ltr_table_call_grade.py")
g = importlib.util.module_from_spec(_s)
_s.loader.exec_module(g)


def test_self_test_runs():
    assert g._self_test() == 0


def test_cutoff_and_basis_filter():
    rv = [{"review_id": "r1", "recommendation": {"action": "close", "basis": "ev_positive", "ev_delta_r": 0.3}},
          {"review_id": "r2", "recommendation": {"action": "hold", "basis": "ev_positive"}}]
    oc = [{"review_id": "r1", "order_package_id": "p1", "closed_at": "2026-12-05T00:00:00Z", "delta_r": 0.1},
          {"review_id": "r1", "order_package_id": "p1", "closed_at": "2026-11-01T00:00:00Z", "delta_r": 0.1},
          {"review_id": "r2", "order_package_id": "p2", "closed_at": "2026-12-05T00:00:00Z", "delta_r": 0.0}]
    assert len(g.armA(rv, oc, "2026-12-04T00:00:00Z")) == 1
