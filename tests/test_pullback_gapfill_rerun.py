"""HARNESS-PULLBACK-GAPFILL: the closed-decision-bar A/B wrapper runs the evidence builder twice (env arm), and forming_evidence_regen names a retired leg."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import forming_evidence_regen as fer  # noqa: E402
import pullback_gapfill_rerun as W  # noqa: E402

REC = {"net_r_oos": 6.5558, "n_trades_oos": 53, "folds_positive": 3, "fidelity": "faithful", "coverage_state": "measured",
       "reproduce": {"window_days": 365, "folds": 4, "data_start": "2025-11-05 00:00:00+00:00", "data_end": "2026-11-03 22:00:00+00:00"}}


def test_two_arms_one_env_difference_and_the_delta(tmp_path, monkeypatch):
    seen = []

    def fake_run(argv, cwd=None, capture_output=None, text=None, check=None, env=None):
        arm_dir = Path(argv[argv.index("--out") + 1])
        off = (env or {}).get("JTA_PULLBACK_GAP_FILL") == "0"
        seen.append(off)
        arm_dir.mkdir(parents=True, exist_ok=True)
        (arm_dir / "xrp_pullback_2h.json").write_text(json.dumps({"net_r_oos": 6.0 if off else 4.5, "n_trades_oos": 53, "folds_positive": 3,
                                                                  "fidelity": "faithful", "coverage_state": "measured",
                                                                  "decision_rule": {"verdict": "pass"}}))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(W.subprocess, "run", fake_run)
    monkeypatch.setattr(W, "committed", lambda leg: REC)
    assert W.main(["--leg", "xrp_pullback_2h", "--out", str(tmp_path)]) == 0
    assert seen == [True, False]                                                       # off arm first (env=0), then the default
    res = json.loads((tmp_path / "result.json").read_text())
    assert res["committed"]["net_r_oos"] == 6.5558 and res["off_old_fill"]["net_r_oos"] == 6.0 and res["on_open_fill"]["net_r_oos"] == 4.5
    assert res["delta_net_r_oos"] == -1.5 and res["read_state"] == "read"


def test_a_failed_arm_is_could_not_look_not_a_delta(tmp_path, monkeypatch):
    monkeypatch.setattr(W.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 2, "", "unknown or disabled leg(s)"))
    monkeypatch.setattr(W, "committed", lambda leg: REC)
    assert W.main(["--leg", "x", "--out", str(tmp_path)]) == 1
    res = json.loads((tmp_path / "result.json").read_text())
    assert res["read_state"] == "could_not_look" and res["delta_net_r_oos"] is None and "unknown or disabled" in res["off_old_fill"]["stderr_tail"]


def test_a_disabled_leg_is_a_named_retirement_not_a_producer_failure():
    assert fer.retired_skip({"enabled": False}).startswith("retired by record")
    assert fer.retired_skip({"enabled": True}) is None and fer.retired_skip({}) is None and fer.retired_skip(None) is None
    row = {"leg": "gld_pullback_1h", "skip": fer.retired_skip({"enabled": False}), "committed": None}
    rec = fer.leg_record(row, None, None)
    assert rec["read_state"] == "not_attempted" and "retired by record" in rec["note"]


def _row(off_n=52, on_n=52, off_r=7.0774, on_r=7.0774, fid="faithful"):
    arm = lambda n, r: {"read_state": "read", "build_rc": 0, "net_r_oos": r, "n_trades_oos": n, "fidelity": fid, "coverage_state": "measured"}  # noqa: E731
    return {"leg": "x", "read_state": "read", "off_old_fill": arm(off_n, off_r), "on_open_fill": arm(on_n, on_r), "delta_net_r_oos": round(on_r - off_r, 4)}


def test_the_ab_writes_the_runners_verdict_file_with_the_registered_rule():
    """Runs 47182732094 / 47184195856 measured the A/B but landed producer_failed because no verdict.json was written."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("pgr", Path(__file__).resolve().parents[1] / "scripts/research/pullback_gapfill_rerun.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    v = m.verdict_for("x", _row())
    assert (v["verdict"], v["read_state"], v["n"]) == ("no_action_warranted", "measured", 52) and "no flip" in v["note"] and v["population"]
    assert m.verdict_for("x", _row(on_n=5))["verdict"] == "indeterminate"                       # n < 10
    assert m.verdict_for("x", _row(fid="approximate"))["verdict"] == "indeterminate"            # not faithful
    assert m.verdict_for("x", _row(on_r=-0.2))["verdict"] == "fail" and "FLIP" in m.verdict_for("x", _row(on_r=-0.2))["note"]   # pass -> fail
    assert m.verdict_for("x", _row(off_r=-1.0, on_r=-0.5))["verdict"] == "no_action_warranted"  # fail -> fail is not a flip
