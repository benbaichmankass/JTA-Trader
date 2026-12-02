#!/usr/bin/env python3
# wiring: research/queue/RQ-20261202-5a1d-01.yaml (run.command, via research-script-run.yml); --self-test in CI-free use
"""Active-management student v0 (MLP-D7-AM-STUDENT): learn close-vs-hold from the close-now label set, graded on OUTCOME.

Input: comms/research/am_close_now_labels/labels.jsonl (scripts/research/am_close_now_labels.py), TIER-B label
``d_close_vs_realised`` = net R of closing at the review bar's open minus the realised net R, after the full cost stack.
Positive = closing then beat what the trade went on to do.

MODEL (fixed now): ridge regression (lambda 10, standardized, missing -> train median) of the label on seven numeric
as-of-review features (open_r, peak_r, giveback_r, bars_held, bars_since_peak, r_to_stop, r_to_target). POLICY (fixed
now): close at a review row iff the prediction is > 0. No threshold, lambda or feature is tuned on any window.

SPLIT: packages ordered by their first review time; the earliest 60% train, the latest 40% are the TEST window (a
package is wholly on one side, so no trade straddles). The test window chooses nothing.

GRADE (RULE-RQ20261202-5a1d-01-AM-STUDENT-V0): the unit is the PACKAGE. A test package's gain is the mean, over its
test rows, of (label if the policy closes there else 0): hold is 0 by construction, the average is the per-decision
value of following the policy. Compared with (B1) the reviewer's own call (close/partial_close = label, else 0),
(B2) a matched-random close at the same row rate (2,000 draws), (B3) close at every row.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO = Path(__file__).resolve().parents[2]
LABELS = REPO / "comms" / "research" / "am_close_now_labels" / "labels.jsonl"
FEATS = ("open_r", "peak_r", "giveback_r", "bars_held", "bars_since_peak", "r_to_stop", "r_to_target")
LABEL = "d_close_vs_realised"
LAMBDA = 10.0
TRAIN_FRAC = 0.6
MIN_TEST_PACKAGES = 50
DRAWS = 2000
SEED = 20261202
BOOT = 5000
LOWER_Q = 0.10            # ~80% two-sided / 90% one-sided lower bound: the project's live-bar convention (~80% lower bound)
REVIEWER_CLOSES = ("close", "partial_close")


def load(path: Path = LABELS) -> list[dict[str, Any]]:
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return [r for r in rows if isinstance(r.get(LABEL), (int, float))]


def matrix(rows: list[dict], med: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    x = np.array([[(r["features"].get(k) if isinstance(r["features"].get(k), (int, float)) else np.nan) for k in FEATS]
                  for r in rows], dtype=float)
    if med is None:
        med = np.array([np.median(c[np.isfinite(c)]) if np.isfinite(c).any() else 0.0 for c in x.T])
    return np.where(np.isfinite(x), x, med), med


def fit(rows: list[dict]) -> dict[str, Any]:
    x, med = matrix(rows)
    mu, sd = x.mean(0), x.std(0)
    sd = np.where(sd > 1e-9, sd, 1.0)
    z = (x - mu) / sd
    y = np.array([r[LABEL] for r in rows], dtype=float)
    ym = y.mean()
    w = np.linalg.solve(z.T @ z + LAMBDA * np.eye(z.shape[1]), z.T @ (y - ym))
    return {"med": med, "mu": mu, "sd": sd, "w": w, "b": ym}


def predict(m: dict[str, Any], rows: list[dict]) -> np.ndarray:
    x, _ = matrix(rows, m["med"])
    return ((x - m["mu"]) / m["sd"]) @ m["w"] + m["b"]


def split(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    first: dict[str, str] = {}
    for r in rows:
        first[r["order_package_id"]] = min(first.get(r["order_package_id"], r["reviewed_at"]), r["reviewed_at"])
    order = sorted(first, key=lambda p: (first[p], p))
    cut = int(round(TRAIN_FRAC * len(order)))
    tr = set(order[:cut])
    return [r for r in rows if r["order_package_id"] in tr], [r for r in rows if r["order_package_id"] not in tr]


def pkg_means(rows: list[dict], act: list[bool]) -> dict[str, float]:
    g: dict[str, list[float]] = {}
    for r, a in zip(rows, act):
        g.setdefault(r["order_package_id"], []).append(r[LABEL] if a else 0.0)
    return {k: sum(v) / len(v) for k, v in g.items()}


def boot_lower(xs: list[float], q: float = LOWER_Q) -> float:
    rng = np.random.default_rng(SEED)
    a = np.array(xs)
    ms = rng.choice(a, size=(BOOT, len(a)), replace=True).mean(1)
    return float(np.quantile(ms, q))


def decide(stats: dict[str, Any]) -> dict[str, Any]:
    """The registered rule. ``stats`` carries n_test_packages, student, reviewer, always, lower, random_p80."""
    n = stats["n_test_packages"]
    if n < MIN_TEST_PACKAGES:
        return {"verdict": "accruing", "reason": f"{n} test packages < {MIN_TEST_PACKAGES}"}
    s = stats["student"]
    passed = (s > 0 and stats["lower"] > 0 and s > stats["random_p80"] and s > stats["reviewer"])
    return {"verdict": "pass" if passed else "fail", "reason": "rule evaluated at the registered power"}


def evaluate(rows: list[dict]) -> dict[str, Any]:
    tr, te = split(rows)
    m = fit(tr)
    pred = predict(m, te)
    act = [bool(p > 0) for p in pred]
    stu = pkg_means(te, act)
    rev = pkg_means(te, [r["reviewer_action"] in REVIEWER_CLOSES for r in te])
    alw = pkg_means(te, [True] * len(te))
    rate = sum(act) / len(act) if act else 0.0
    rng = random.Random(SEED)
    k = sum(act)
    draws = []
    for _ in range(DRAWS):
        idx = set(rng.sample(range(len(te)), k))
        pm = pkg_means(te, [i in idx for i in range(len(te))])
        draws.append(sum(pm.values()) / len(pm))
    draws.sort()
    mean = lambda d: sum(d.values()) / len(d) if d else None  # noqa: E731
    st = {"n_test_packages": len(stu), "student": mean(stu), "reviewer": mean(rev), "always": mean(alw),
          "lower": boot_lower(list(stu.values())) if stu else None,
          "random_p80": draws[int(0.8 * DRAWS)], "random_mean": sum(draws) / DRAWS}
    dec = decide(st) if stu else {"verdict": "accruing", "reason": "no test packages"}
    return {**dec, "stats": st, "n_train_rows": len(tr), "n_train_packages": len({r["order_package_id"] for r in tr}),
            "n_test_rows": len(te), "close_rate_test": round(rate, 4),
            "label_mean_train": float(np.mean([r[LABEL] for r in tr])),
            "weights": dict(zip(FEATS, [round(float(w), 4) for w in m["w"]])),
            "population": "tier-B labelled review rows of comms/live_review/reviews.jsonl, closed trades only"}


def run(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    try:
        rows = load()
        res = evaluate(rows)
        verdict = {"verdict": res["verdict"], "read_state": "measured", "n": res["stats"]["n_test_packages"],
                   "population": res["population"], "note": res["reason"], "detail": res}
        (out / "verdict.json").write_text(json.dumps(verdict, indent=1, default=float))
        (out / "results.jsonl").write_text(json.dumps({"read_state": "measured", **verdict}, default=float) + "\n")
        print("VERDICT", res["verdict"], res["stats"])
        return 0
    except Exception as exc:  # allow-silent: landed as read_state=producer_failed with the reason in verdict.json
        (out / "verdict.json").write_text(json.dumps({"verdict": "not_applicable", "read_state": "producer_failed",
                                                      "population": "am labels", "n": None,
                                                      "note": f"{type(exc).__name__}: {exc}"}))
        raise


def _self_test() -> None:
    rng = random.Random(1)
    rows = []
    for p in range(150):
        for j in range(4):
            g = rng.uniform(0, 2)
            rows.append({"order_package_id": f"p{p}", "reviewed_at": f"2026-11-{1 + p // 4:02d}T{j:02d}:00:00Z",
                         "reviewer_action": "hold", LABEL: (g - 1.0) + rng.gauss(0, 0.1),
                         "features": {"giveback_r": g, "open_r": rng.gauss(0, 1)}})
    r = evaluate(rows)
    assert r["verdict"] == "pass" and r["stats"]["student"] > r["stats"]["always"], r
    for x in rows:
        x[LABEL] = rng.gauss(0, 1)                     # no signal: the rule must not pass
    assert evaluate(rows)["verdict"] == "fail"
    assert evaluate(rows[:200])["verdict"] == "accruing"
    tr, te = split(rows)
    assert not ({x["order_package_id"] for x in tr} & {x["order_package_id"] for x in te})
    print("self-test ok")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--unit")
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not a.out:
        ap.error("--out is required (or --self-test)")
    return run(Path(a.out))


if __name__ == "__main__":
    sys.exit(main())
