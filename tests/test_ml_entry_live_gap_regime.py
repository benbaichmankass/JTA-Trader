"""live-gap-regime (ML-ENTRY-WIN-W49 root-cause test, rule registered 2026-12-03 before any run): verdict thresholds, week-clustered se, wiring."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import ml_decision_entry as E  # noqa: E402

C = lambda n, m, se: {"n": n, "mean": m, "se_wk": se}   # noqa: E731


def test_regime_gap_rule_constants_are_the_registered_ones():
    r = E.REGIME_GAP_RULE
    assert r["id"] == "RULE-RQ20261203-LIVEGAP-REGIME-V1" and r["min_cell_n"] == 1500 and r["pass_gap_r"] == 0.15
    assert r["pass_t"] == 2.0 and r["fail_gap_r"] == 0.05 and r["fail_k_se"] == 2.0


def test_verdict_pass_fail_indeterminate_and_n_floor():
    assert E.regime_gap_verdict(C(2000, -0.20, 0.05), C(3000, 0.02, 0.04))[0] == "pass"
    assert E.regime_gap_verdict(C(2000, -0.20, 0.05), C(3000, -0.01, 0.04))[0] == "pass"            # non-bear need not be positive
    assert E.regime_gap_verdict(C(2000, -0.02, 0.01), C(3000, -0.01, 0.01))[0] == "fail"            # gap 0.01 + 2*0.014 < 0.05
    assert E.regime_gap_verdict(C(2000, 0.01, 0.05), C(3000, 0.30, 0.05))[0] == "fail"              # bear long not negative: killed
    assert E.regime_gap_verdict(C(2000, -0.10, 0.08), C(3000, 0.0, 0.08))[0] == "indeterminate"     # underpowered
    assert E.regime_gap_verdict(C(1499, -0.5, 0.05), C(3000, 0.1, 0.04))[0] == "indeterminate"      # n floor
    assert E.regime_gap_verdict(C(2000, -0.2, None), C(3000, 0.1, 0.04))[0] == "indeterminate"      # unreadable se


def test_pass_needs_bear_long_significantly_negative():
    # gap 0.2, t high, but bear mean + 2 se >= 0 -> not a pass
    assert E.regime_gap_verdict(C(2000, -0.05, 0.04), C(3000, 0.15, 0.02))[0] != "pass"


def test_week_clustered_se_is_exact():
    r = np.array([1.0, 3.0, -2.0, 0.0])
    wk = np.array(["a", "a", "b", "b"])
    m = r.mean()                              # 0.5
    expect = np.sqrt(((1 - m + 3 - m) ** 2 + (-2 - m + 0 - m) ** 2)) / 4
    assert abs(E._wk_se(r, wk) - expect) < 1e-12 and E._wk_se(r[:1], wk[:1]) is None


def test_live_gap_regime_is_wired_and_never_reads_the_live_window():
    src = Path(E.__file__).read_text()
    assert 'return live_gap_regime_cmd(a)' in src and '"live-gap-regime"' in src
    body = src.split("def live_gap_regime_cmd", 1)[1].split("def main", 1)[0]
    assert "holdout_lock.claim_read" in body and "2026-11-09" in body and body.index("claim_read") < body.index("models[\"long\"].predict")


def test_uc_verdict_arm_b_can_be_report_only_and_force_c_is_wired():
    """RQ-20261203-9f3b-01 (population test): arm B (cost gate) is reported, not gating, and the population can be fixed with --force-c."""
    import holdout_lock as HL
    fwd = {"n": 900, "universe_size": 40, "n_symbols": 40, "mean_net_r": 0.05, "se_net_r": 0.02}
    bar = HL.bar_for(1)
    failed_gate = {"passed": False, "reason": "eval_not_cost_net"}
    assert E.uc_verdict(30.0, fwd, failed_gate, 0.0, [], bar)[0] == "fail"                      # default: the gate gates
    assert E.uc_verdict(30.0, fwd, failed_gate, 0.0, [], bar, gate_required=False)[0] == "pass"   # report-only
    assert E.uc_verdict(30.0, {**fwd, "mean_net_r": -0.05}, failed_gate, 0.0, [], bar, gate_required=False)[0] == "fail"
    src = Path(E.__file__).read_text()
    assert '"--force-c"' in src and "rule_c = c_star" in src and '"secondary_universe"' in src and 'gate_required=getattr(args, "arm_b_gating"' in src
