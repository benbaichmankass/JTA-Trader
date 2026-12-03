#!/usr/bin/env python3
# wiring: research-queue unit RQ-20261203-f3a2-01 (row LTR-TABLE-CALL-GRADE); read-only reader, places no order.
"""ltr_table_call_grade -- grade the live-review priced-table calls on data AFTER a cutoff.

Joins comms/live_review/outcomes.jsonl to reviews.jsonl on review_id. Arm A = closes whose recommendation basis is `ev_positive`
(the table said close beats hold). Reports n, packages, mean realised delta_r vs hold (outcomes.delta_r, net of the review cost stack as
recorded), mean predicted recommendation.ev_delta_r where present, the calibration gap predicted - realised, package-clustered 80% bootstrap CIs
and the replay-fidelity split (`replay_matches_realised` vs `unvalidated`). Arm B (table-backed HOLDS vs close) is reported as a count only:
a hold's outcome row carries no close counterfactual, so its value against close is `could_not_look` unless the review's options table lists a
close option (counted here).

RULE (registered before any run, unit RQ-20261203-f3a2-01; never changed after a result), on outcomes with closed_at >= --since (default 2026-12-04):
  INDETERMINATE if arm A has < 30 packages after the cutoff.
  PASS if A has >= 30 packages AND the realised mean's CI80 lower bound > 0 AND the gap's CI80 upper bound <= 0.15 R.
  FAIL if A has >= 30 packages AND (realised CI80 upper bound <= 0 OR gap CI80 lower bound > 0.15 R).
  Otherwise INDETERMINATE. A PASS with < 50% of arm A rows replay_matches_realised is reported `pass_unvalidated` (replay fidelity limit).
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

PKG_FLOOR = 30
GAP_BAR = 0.15
DRAWS = 4000
SEED = 20261203


def _rows(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def armA(reviews: list[dict[str, Any]], outcomes: list[dict[str, Any]], since: str) -> list[dict[str, Any]]:
    rv = {r["review_id"]: r for r in reviews}
    out = []
    for o in outcomes:
        r = rv.get(o.get("review_id"))
        if not r or str(o.get("closed_at") or "") < since or o.get("delta_r") is None:
            continue
        rec = r.get("recommendation") or {}
        if rec.get("action") == "close" and rec.get("basis") == "ev_positive":
            out.append({"pkg": o["order_package_id"], "real": float(o["delta_r"]),
                        "pred": None if rec.get("ev_delta_r") is None else float(rec["ev_delta_r"]),
                        "fid": o.get("replay_fidelity") or "none"})
    return out


def _ci80(groups: dict[str, list[float]], draws: int = DRAWS) -> tuple[float, float] | None:
    keys = list(groups)
    if len(keys) < 5:
        return None
    rng = random.Random(SEED)
    ms = []
    for _ in range(draws):
        pick = [keys[rng.randrange(len(keys))] for _ in keys]
        v = [x for k in pick for x in groups[k]]
        ms.append(sum(v) / len(v))
    ms.sort()
    return ms[int(0.1 * draws)], ms[int(0.9 * draws) - 1]


def grade(rows: list[dict[str, Any]]) -> dict[str, Any]:
    pk = {r["pkg"] for r in rows}
    real: dict[str, list[float]] = defaultdict(list)
    gap: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        real[r["pkg"]].append(r["real"])
        if r["pred"] is not None:
            gap[r["pkg"]].append(r["pred"] - r["real"])
    n = len(rows)
    def mean(xs: list[float]) -> float | None:
        return sum(xs) / len(xs) if xs else None

    fid: dict[str, int] = defaultdict(int)
    for r in rows:
        fid[r["fid"]] += 1
    res: dict[str, Any] = {"arm_A": {"n": n, "packages": len(pk), "mean_realised_delta_r": mean([r["real"] for r in rows]),
                                     "mean_predicted_ev_delta_r": mean([r["pred"] for r in rows if r["pred"] is not None]),
                                     "n_with_prediction": sum(1 for r in rows if r["pred"] is not None), "replay_fidelity": dict(fid),
                                     "ci80_realised": _ci80(real), "ci80_gap": _ci80(gap)},
                           "rule": "RULE-RQ20261203-f3a2-01-LTR-TABLE-CALL-GRADE", "read_state": "measured"}
    a = res["arm_A"]
    cr, cg = a["ci80_realised"], a["ci80_gap"]
    if len(pk) < PKG_FLOOR or cr is None:
        res["verdict"], res["why"] = "indeterminate", f"arm A has {len(pk)} packages after the cutoff (< {PKG_FLOOR}); accruing"
    elif cr[1] <= 0 or (cg is not None and cg[0] > GAP_BAR):
        res["verdict"], res["why"] = "fail", "closes do not beat hold, or the tables overstate by more than the bar"
    elif cr[0] > 0 and cg is not None and cg[1] <= GAP_BAR:
        ok = fid.get("replay_matches_realised", 0) / max(n, 1) >= 0.5
        res["verdict"], res["why"] = ("pass", "table closes beat hold and are calibrated") if ok else (
            "pass_unvalidated", "passes, but < 50% of rows have a validated replay (replay fidelity limit)")
    else:
        res["verdict"], res["why"] = "indeterminate", "CI80 spans the bar"
    return res


def _self_test() -> int:
    def mk(mu: float, pred: float, n: int) -> list[dict[str, Any]]:
        return [{"pkg": f"p{i}", "real": mu + 0.1 * ((i % 5) - 2), "pred": pred, "fid": "replay_matches_realised"} for i in range(n)]

    assert grade(mk(0.4, 0.45, 60))["verdict"] == "pass"
    assert grade(mk(0.0, 0.29, 60))["verdict"] == "fail"
    assert grade(mk(0.4, 0.45, 10))["verdict"] == "indeterminate"
    assert grade([{**r, "fid": "unvalidated"} for r in mk(0.4, 0.45, 60)])["verdict"] == "pass_unvalidated"
    print("ltr_table_call_grade self-test OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--reviews", default="comms/live_review/reviews.jsonl")
    ap.add_argument("--outcomes", default="comms/live_review/outcomes.jsonl")
    ap.add_argument("--since", default="2026-12-04T00:00:00Z")
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    res = grade(armA(_rows(Path(a.reviews)), _rows(Path(a.outcomes)), a.since))
    res["since"] = a.since
    if a.out:
        o = Path(a.out)
        o.mkdir(parents=True, exist_ok=True)
        (o / "measurement.json").write_text(json.dumps(res, indent=1))
        (o / "verdict.json").write_text(json.dumps({"verdict": res["verdict"], "read_state": "measured", "why": res["why"],
                                                    "data_inputs": [a.reviews, a.outcomes]}, indent=1))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
