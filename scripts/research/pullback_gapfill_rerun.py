#!/usr/bin/env python3
# wiring: manual-only - runs only from a research/queue unit (RQ-20261203-b493-02) through research-script-run.yml, which executes scripts/research/ only.
"""HARNESS-PULLBACK-GAPFILL: re-run one leg's committed Stage-0 evidence on the pullback harness AFTER the gap-fill fix (a stop/target touched
on a bar that opens beyond it fills at the OPEN; PR 31261) over the committed record's own window, and write the new record next to the
committed one's numbers so the before/after is one read.

It wraps ``scripts/ops/build_strategy_evidence.py`` (the committed records' producer; research-script-run executes only scripts/research/ and
scripts/backtest*.py, hence this wrapper) with the committed record's ``reproduce`` window/folds, and prints ``before`` (the committed
``comms/strategy_evidence/<leg>.json`` net_r_oos / n_trades_oos) beside ``after`` (the regenerated record). Writes only under ``--out``.
Tier 1 research tooling: changes no config, roster or order.

    python3 scripts/research/pullback_gapfill_rerun.py --leg ada_pullback_2h --out OUT
"""
from __future__ import annotations

import argparse
import json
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


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--leg", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    before = committed(a.leg)
    r = subprocess.run(evidence_argv(before, a.leg, out), cwd=str(REPO), capture_output=True, text=True, check=False)
    new_path = out / "evidence" / f"{a.leg}.json"
    after = json.loads(new_path.read_text()) if new_path.exists() else None
    keys = ("net_r_oos", "n_trades_oos", "folds_positive", "fidelity", "coverage_state")
    row = {"leg": a.leg, "read_state": "read" if after else "could_not_look", "build_rc": r.returncode,
           "before": {k: before.get(k) for k in keys}, "after": {k: (after or {}).get(k) for k in keys},
           "rule_verdict_after": ((after or {}).get("decision_rule") or {}).get("verdict"),
           "stderr_tail": (r.stderr or "")[-300:] if not after else None}
    (out / "result.json").write_text(json.dumps(row, indent=1))
    print(json.dumps(row))
    return 0 if after else 1


if __name__ == "__main__":
    raise SystemExit(main())
