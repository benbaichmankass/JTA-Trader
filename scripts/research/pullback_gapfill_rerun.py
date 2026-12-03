#!/usr/bin/env python3
# wiring: manual-only - runs only from a research/queue unit (RQ-20261203-b493-02) through research-script-run.yml, which executes scripts/research/ only.
"""HARNESS-PULLBACK-GAPFILL: re-run one leg's committed Stage-0 evidence on the pullback harness AFTER the gap-fill fix (a stop/target touched
on a bar that opens beyond it fills at the OPEN; PR 31261) over the committed record's own window, and write the new record next to the
committed one's numbers so the before/after is one read.

It wraps ``scripts/ops/build_strategy_evidence.py`` (the committed records' producer; research-script-run executes only scripts/research/ and
scripts/backtest*.py, hence this wrapper) with the committed record's ``reproduce`` window/folds. It runs TWO arms on the same data -- ``off`` (the
old at-the-level fill, env ``JTA_PULLBACK_GAP_FILL=0``) and ``on`` (fill at the bar open, the default) -- and prints the committed record's net_r_oos beside
both, so the delta is the fill rule only. For legs whose decision bar is CLOSED, which ``forming_evidence_regen.py`` refuses (xrp_pullback_2h, ada_pullback_2h).
Writes only under ``--out``.
Tier 1 research tooling: changes no config, roster or order.

    python3 scripts/research/pullback_gapfill_rerun.py --leg ada_pullback_2h --out OUT
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[2]


def committed(leg: str) -> dict:
    return json.loads((REPO / "comms" / "strategy_evidence" / f"{leg}.json").read_text())


def evidence_argv(rec: dict, leg: str, out: Path) -> List[str]:
    rp = rec["reproduce"]
    return [sys.executable, str(REPO / "scripts/ops/build_strategy_evidence.py"), "--strategy", leg,
            "--days", str(rp["window_days"]), "--folds", str(rp["folds"]),
            "--window-start", str(rp["data_start"]), "--window-end", str(rp["data_end"]),
            "--out", str(out / "evidence"), "--workdir", str(out / "evidence_runs")]


def run_arm(arm: str, rec: dict, leg: str, out: Path) -> dict:
    env = dict(os.environ)
    if arm == "off":
        env["JTA_PULLBACK_GAP_FILL"] = "0"
    else:
        env.pop("JTA_PULLBACK_GAP_FILL", None)
    d = out / arm
    r = subprocess.run(evidence_argv(rec, leg, d), cwd=str(REPO), capture_output=True, text=True, check=False, env=env)
    p = d / "evidence" / f"{leg}.json"
    after = json.loads(p.read_text()) if p.exists() else None
    return {"read_state": "read" if after else "could_not_look", "build_rc": r.returncode,
            **{k: (after or {}).get(k) for k in KEYS}, "rule_verdict": ((after or {}).get("decision_rule") or {}).get("verdict"),
            "stderr_tail": (r.stderr or "")[-300:] if not after else None}


KEYS = ("net_r_oos", "n_trades_oos", "folds_positive", "fidelity", "coverage_state")


def verdict_for(leg: str, row: dict) -> dict:
    """The runner's verdict.json for the A/B unit's registered rule (RULE-XRP2H-GAPFILL-AB-20261203 and its siblings): INDETERMINATE iff either
    arm is not measured/faithful or n_trades_oos < 10; else the delta (on - off) and each arm's RULE-D1 verdict (net_r_oos > 0); a pass -> fail
    flip is `fail` (flagged to the manager), anything else `no_action_warranted`. A script that graded nothing is `producer_failed`, never green."""
    off, on = row.get("off_old_fill") or {}, row.get("on_open_fill") or {}

    def usable(arm: dict) -> bool:
        n = arm.get("n_trades_oos")
        return arm.get("read_state") == "read" and arm.get("fidelity") == "faithful" and arm.get("coverage_state") == "measured" \
            and isinstance(n, int) and n >= 10 and arm.get("net_r_oos") is not None
    pop = f"{leg}: build_strategy_evidence over the committed record's window, old at-the-level fill vs fill at the bar open; n_trades_oos off {off.get('n_trades_oos')} / on {on.get('n_trades_oos')}"
    base = {"schema_version": 1, "research_unit": None, "population": pop, "measurement": row,
            "decision_rule": {"statistic": "delta = net_r_oos(on) - net_r_oos(off); RULE-D1 (net_r_oos > 0) per arm"}}
    if not usable(off) or not usable(on):
        return {**base, "read_state": "measured", "verdict": "indeterminate", "n": None,
                "note": "INDETERMINATE: an arm is not measured/faithful or n_trades_oos < 10"}
    d1 = lambda arm: arm["net_r_oos"] > 0  # noqa: E731
    flip = d1(off) and not d1(on)
    return {**base, "read_state": "measured", "verdict": "fail" if flip else "no_action_warranted", "n": min(off["n_trades_oos"], on["n_trades_oos"]),
            "note": (f"delta {row.get('delta_net_r_oos')}; RULE-D1 off {'pass' if d1(off) else 'fail'}, on {'pass' if d1(on) else 'fail'}"
                     + ("; pass -> fail FLIP, flagged to the manager" if flip else "; no flip"))}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--leg", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rec = committed(a.leg)
    arms = {arm: run_arm(arm, rec, a.leg, out) for arm in ("off", "on")}
    ok = all(v["read_state"] == "read" for v in arms.values())
    delta = (arms["on"]["net_r_oos"] - arms["off"]["net_r_oos"]) if ok and None not in (arms["on"]["net_r_oos"], arms["off"]["net_r_oos"]) else None
    row = {"leg": a.leg, "read_state": "read" if ok else "could_not_look", "committed": {k: rec.get(k) for k in KEYS},
           "off_old_fill": arms["off"], "on_open_fill": arms["on"], "delta_net_r_oos": None if delta is None else round(delta, 4)}
    (out / "result.json").write_text(json.dumps(row, indent=1))
    (out / "verdict.json").write_text(json.dumps(verdict_for(a.leg, row), indent=1) + "\n")   # the runner's result contract (script_run.py)
    print(json.dumps(row))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
