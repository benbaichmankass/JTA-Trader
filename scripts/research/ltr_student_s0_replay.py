#!/usr/bin/env python3
"""LTR-LOCAL-STUDENT S0 offline replay: would the rule student (scripts/ops/ltr_student_rule.py) have lost money vs hold?

Operator bar (2026-11-15, binding for this line): non-inferior to hold, net of the full cost stack, out of sample, on a rule
registered before the run. This replays decide() over every committed packet and prices each non-hold decision with the SAME
review's counterfactual from comms/live_review/option_pricing.jsonl (delta_r vs hold; provenance ESTIMATED, never folded into measured).
Mapping: close -> option_class close; tighten spec r:0 -> tighten_be; other tighten specs have no exact priced twin, so they are
counted UNPRICED and excluded from the verdict (reported). hold decisions contribute delta 0 and are reported, not averaged in.
Verdict (decided = priced non-hold decisions, package-clustered percentile bootstrap, one-sided 95%): INDETERMINATE if decided packages < MIN_PACKAGES
(too thin to read either way); else FAIL if the lower bound of the mean delta_r <= -MARGIN, else PASS (non-inferior to hold).
"""
# wiring: manual-only - an offline measurement instrument for LTR-LOCAL-STUDENT S0 run on demand; it writes no review row and
# gates nothing. The live runner (a VM timer) is a separate Tier-2 build row.
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "ops"))
import ltr_student_rule as S  # noqa: E402

RULE_ID = "RULE-LTR-STUDENT-S0-NONINFERIOR-HOLD-20261130"
MARGIN_R = 0.05
MIN_PACKAGES = 20
DRAWS = 5000
SEED = 20261130


def load_pricing(path: Path) -> dict:
    out: dict = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("option_state") == "priced" and d.get("delta_r") is not None:
            out[(d["review_id"], d["option_class"])] = float(d["delta_r"])
    return out


def run(packets: str, pricing: Path) -> dict:
    pr = load_pricing(pricing)
    acts: dict = {}
    rows = []
    unpriced = 0
    for f in sorted(glob.glob(packets)):
        p = json.loads(Path(f).read_text())
        d = S.decide(p)
        acts[d["action"]] = acts.get(d["action"], 0) + 1
        if d["action"] not in ("close", "tighten"):
            continue
        cls = "close" if d["action"] == "close" else ("tighten_be" if str(d.get("spec")) == "r:0" else None)
        v = pr.get((p.get("review_id"), cls)) if cls else None
        if v is None:
            unpriced += 1
            continue
        rows.append((p.get("order_package_id"), v))
    n_pkg = len({r[0] for r in rows})
    res = {"rule": RULE_ID, "margin_r": MARGIN_R, "min_packages": MIN_PACKAGES, "actions": acts, "n_decided": len(rows),
           "n_decided_packages": n_pkg, "n_unpriced_nonhold": unpriced}
    if not rows:
        return {**res, "verdict": "INDETERMINATE", "mean_delta_r": None, "lb95": None}
    pk = sorted({r[0] for r in rows})
    by = {k: [r[1] for r in rows if r[0] == k] for k in pk}
    sums = np.array([sum(by[k]) for k in pk])
    cnts = np.array([len(by[k]) for k in pk])
    rng = np.random.default_rng(SEED)
    boots = np.empty(DRAWS)
    for i in range(DRAWS):
        pick = rng.integers(0, len(pk), len(pk))
        boots[i] = sums[pick].sum() / cnts[pick].sum()
    mean = float(sums.sum() / cnts.sum())
    lb = float(np.quantile(boots, 0.05))
    verdict = "INDETERMINATE" if n_pkg < MIN_PACKAGES else ("FAIL" if lb <= -MARGIN_R else "PASS")
    return {**res, "mean_delta_r": round(mean, 4), "lb95": round(lb, 4), "verdict": verdict,
            "population": f"S0 decisions over {sum(acts.values())} committed packets; priced non-hold decisions n={len(rows)} in {n_pkg} packages "
                          "(counterfactual, provenance ESTIMATED); window = committed comms/live_review packets, same window that informed the spec"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packets", default=str(REPO / "comms/live_review/packets/*.json"))
    ap.add_argument("--pricing", default=str(REPO / "comms/live_review/option_pricing.jsonl"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    r = run(a.packets, Path(a.pricing))
    print(json.dumps(r, indent=1))
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "verdict.json").write_text(json.dumps(r, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
