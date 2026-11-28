"""markout_adjust: report-only markout-adjusted net R (row COST-STACK-MARKOUT-TERM). The module's self-test is the contract; this pins the wiring."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_s = importlib.util.spec_from_file_location("markout_adjust", REPO / "scripts" / "research" / "markout_adjust.py")
M = importlib.util.module_from_spec(_s)
_s.loader.exec_module(M)


def test_self_test():
    M._self_test()


def test_adjustment_is_report_only_and_beside_net():
    gap = {"read_state": "measured", "gap_bps_per_fill": 4.0, "gap_bps_lo": 0.0, "gap_bps_hi": 8.0, "n_fills": 1, "n_trades": 1, "source": "s"}
    t = [{"entry": 100.0, "risk": 1.0, "net_r": 1.0}]
    r = M.adjust(t, gap)
    assert r["net_r_oos_markout_adjusted"] < sum(x["net_r"] for x in t) and r["markout_adjustment"]["report_only"] is True


def test_build_strategy_evidence_carries_the_default_none_fields():
    src = (REPO / "scripts" / "ops" / "build_strategy_evidence.py").read_text()
    assert '"net_r_oos_markout_adjusted": None' in src and "markout_adjust.adjust(trades)" in src
