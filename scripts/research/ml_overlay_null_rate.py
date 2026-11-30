#!/usr/bin/env python3
"""ML-LINE-S3-GATE station metric: the false-pass rate of the overlay gate (RULE-ML-OVERLAY-NONINFERIOR-V1 via
ml_overlay_noninferior.run_family) on a NULL corpus (trade outcomes independent of every feature). The gate's own random
arm is 2000 same-rate draws; this script measures what the whole gate does on K independent noise corpora and reports
the rate at which it returns PASS, against alpha = ml_overlay_noninferior.ALPHA.

  python3 scripts/research/ml_overlay_null_rate.py --k 40 --out DIR
"""
# wiring: manual-only - a measurement instrument run on demand to re-measure the overlay gate null false-pass rate
# (ML-LINE-S3-GATE station metric); it grades no unit and gates nothing, so there is no scheduler to wire it to.
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ml_overlay_noninferior as M  # noqa: E402


def _null_corpus(d: Path, seed: int) -> None:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2020-01-01", periods=6000, freq="4h", tz="UTC")
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(ts))))
    pd.DataFrame({"timestamp": ts, "open": close, "high": close * 1.004, "low": close * 0.996,
                  "close": close, "volume": 1.0}).to_csv(d / "noise__data.csv", index=False)
    rows = []
    for i in range(300, len(ts) - 10, 9):
        direction = "long" if rng.random() < 0.5 else "short"
        win = rng.random() < 1 / (1 + math.exp(0.5))
        r = (2.0 if win else -1.0) - 0.05
        rows.append({"entry_time": str(ts[i]), "exit_time": str(ts[i + 3]), "direction": direction,
                     "net_r": r, "entry": float(close[i])})
    with open(d / "noise__trades.jsonl", "w") as fh:
        fh.write("\n".join(json.dumps(x) for x in rows) + "\n")


def run(k: int, sidak: bool = True) -> dict:
    M.SIDAK_C = sidak
    verdicts: list[str] = []
    for s in range(k):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _null_corpus(d, 7000 + s)
            fam = M.run_family("NOISE", ["noise"], ["noise"], d, {}, None, None)
        verdicts.append(str(fam["verdict"]))
    n_pass = sum(v == "PASS" for v in verdicts)
    rate = n_pass / k
    # exact one-sided binomial upper bound on the false-pass rate (Clopper-Pearson, ~95%) without scipy
    ub = 1.0
    if n_pass < k:
        lo, hi = rate, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            cdf = sum(math.comb(k, j) * mid ** j * (1 - mid) ** (k - j) for j in range(n_pass + 1))
            lo, hi = (mid, hi) if cdf > 0.05 else (lo, mid)
        ub = hi
    return {"rule": "RULE-ML-OVERLAY-NONINFERIOR-V1" + ("-SIDAK" if sidak else ""), "population": f"{k} independent null corpora (outcomes independent of features), "
            f"1 leg each, gate = run_family default grid", "k": k, "n_pass": n_pass, "false_pass_rate": round(rate, 4),
            "ub95": round(ub, 4), "alpha": M.ALPHA, "verdicts": {v: verdicts.count(v) for v in sorted(set(verdicts))},
            "verdict": "pass" if ub <= 2 * M.ALPHA and rate <= M.ALPHA else "fail"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=40)
    ap.add_argument("--out", default=None)
    ap.add_argument("--legacy-v1", action="store_true", help="measure V1 (p90) instead of the default SIDAK")
    a = ap.parse_args(argv)
    res = run(a.k, not a.legacy_v1)
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "verdict.json").write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
