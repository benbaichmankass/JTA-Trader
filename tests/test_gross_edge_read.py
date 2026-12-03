"""gross_edge_read: the registered rule's four verdict paths (unit RQ-20261203-c4a1-01)."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("gross_edge_read", Path(__file__).resolve().parents[1] / "scripts/research/gross_edge_read.py")
g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g)


def test_self_test_runs():
    assert g._self_test() == 0


def test_load_skips_rows_without_gross(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text('{"symbol":"A","entry_time":"2022-01-03 00:00","gross_r":1.0,"net_r":0.8,"cost_total_r":0.2}\n{"symbol":"A","entry_time":"2022-01-04"}\n')
    assert len(g.load([str(p)])) == 1
