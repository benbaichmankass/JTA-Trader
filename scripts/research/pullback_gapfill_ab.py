#!/usr/bin/env python3
# wiring: manual-only - runs only from research/queue units (HARNESS-PULLBACK-GAPFILL) through research-script-run.yml.
"""HARNESS-PULLBACK-GAPFILL: A/B the pullback harness's gapped-stop fill on the SAME forming-bar corpus, per leg.

Arm ``on``  = the harness default (a stop/target touched on a bar that opens beyond it fills at the OPEN, PR 31261).
Arm ``off`` = the old at-the-level fill (``JTA_PULLBACK_GAP_FILL=0``).
Both arms run ``scripts/research/forming_evidence_regen.py`` (same source, window, cost stack, folds), so the ONLY difference is the fill
rule; ``ab.json`` carries each leg's net_r_oos / n / folds_positive / RULE-D1 verdict per arm and the delta. Writes only under ``--out``.
Tier 1 research tooling: changes no config, roster or order.

    python3 scripts/research/pullback_gapfill_ab.py --out OUT --end 2026-11-13 --leg qqq_pullback_1h --leg spy_pullback_1h
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "research"))
KEYS = ("net_r_oos", "n_trades_oos", "folds_positive", "fidelity", "coverage_state")


def run_arm(arm: str, out: Path, legs: List[str], end: Optional[str], n_floor: int) -> dict:
    import forming_evidence_regen as fer
    if arm == "off":
        os.environ["JTA_PULLBACK_GAP_FILL"] = "0"
    else:
        os.environ.pop("JTA_PULLBACK_GAP_FILL", None)
    argv = ["--out", str(out / arm), "--n-floor", str(n_floor)] + (["--end", end] if end else [])
    for leg in legs:
        argv += ["--leg", leg]
    rc = fer.main(argv)
    res = {}
    for leg in legs:
        p = out / arm / "evidence" / f"{leg}.json"
        d = json.loads(p.read_text()) if p.exists() else None
        res[leg] = {"read_state": "read" if d else "could_not_look",
                    **{k: (d or {}).get(k) for k in KEYS},
                    "rule_verdict": ((d or {}).get("decision_rule") or {}).get("verdict")}
    return {"rc": rc, "legs": res}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--leg", action="append", default=[])
    ap.add_argument("--out", required=True)
    ap.add_argument("--end")
    ap.add_argument("--n-floor", type=int, default=10)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    arms = {arm: run_arm(arm, out, a.leg, a.end, a.n_floor) for arm in ("off", "on")}
    rows = []
    for leg in a.leg:
        off, on = arms["off"]["legs"][leg], arms["on"]["legs"][leg]
        delta = (on["net_r_oos"] - off["net_r_oos"]) if None not in (on["net_r_oos"], off["net_r_oos"]) else None
        rows.append({"leg": leg, "off_old_fill": off, "on_open_fill": on, "delta_net_r_oos": None if delta is None else round(delta, 4)})
    res = {"read_state": "read" if all(r["on_open_fill"]["read_state"] == "read" and r["off_old_fill"]["read_state"] == "read" for r in rows) else "partial",
           "rows": rows}
    (out / "ab.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
