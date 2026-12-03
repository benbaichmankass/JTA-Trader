#!/usr/bin/env python3
# wiring: research-queue unit RQ-20261203-c4a1-01 (programme node P3-PR1202-ict-scalp-trade-less); read-only reader, places no order.
"""gross_edge_read -- the GROSS edge (before any cost) of a committed trade corpus.

WHY. The ict_scalp "confirmed" entry sweeps all chose the tighter displacement filter and left the leg net-negative, a response that is
monotone in trade count (a tighter filter halves the trades and roughly halves the loss). That reads as "no gross edge at the entry the
leg can filter toward", but nobody has read the gross number on a population the leg was never tuned on. The twin corpus
RQ-20261128-7e69-04 (ADA, DOGE, BNB, LINK, LTC, DOT; 5m) committed per-trade rows carrying `gross_r` and `cost_total_r`.

WHAT. Reads those `arms/A__trades.jsonl` files and reports, per symbol and pooled: n, mean gross_r, mean cost_total_r, mean net_r, and a
month-block bootstrap CI95 on the pooled mean gross_r (months resampled across all symbols together, so cross-symbol clustering is kept).

RULE (registered before any run, unit RQ-20261203-c4a1-01; thresholds never changed after a result):
  PASS (a gross edge exists; the cost lever is the next family)  IF pooled n >= 1500 AND pooled mean gross_r CI95 lower bound > 0
        AND mean gross_r > 0 on >= 4 of the symbols that have n >= 150.
  FAIL (no gross edge on the disjoint population)                IF pooled n >= 1500 AND pooled mean gross_r CI95 upper bound <= 0.
  INDETERMINATE otherwise (CI spans 0, n below the floor, or the producer failed).
"""
from __future__ import annotations

import argparse
import glob
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

N_FLOOR = 1500
SYMBOL_N_FLOOR = 150
SYMBOLS_NEEDED = 4
DRAWS = 4000
SEED = 20261203


def load(paths: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in paths:
        for line in Path(p).read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            if d.get("gross_r") is None:
                continue
            rows.append({"symbol": d["symbol"], "month": str(d["entry_time"])[:7], "gross": float(d["gross_r"]),
                         "cost": float(d.get("cost_total_r") or 0.0), "net": float(d.get("net_r") or 0.0)})
    return rows


def mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def month_bootstrap(rows: list[dict[str, Any]], draws: int = DRAWS, seed: int = SEED) -> tuple[float, float] | None:
    by_month: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_month[r["month"]].append(r["gross"])
    months = sorted(by_month)
    if len(months) < 6:
        return None
    sums = {m: (sum(by_month[m]), len(by_month[m])) for m in months}
    rng = random.Random(seed)
    ms = []
    for _ in range(draws):
        pick = [months[rng.randrange(len(months))] for _ in months]
        s = sum(sums[m][0] for m in pick)
        n = sum(sums[m][1] for m in pick)
        ms.append(s / n)
    ms.sort()
    return ms[int(0.025 * draws)], ms[int(0.975 * draws) - 1]


def grade(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_sym: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_sym[r["symbol"]].append(r)
    per = {s: {"n": len(v), "mean_gross_r": mean([x["gross"] for x in v]), "mean_cost_r": mean([x["cost"] for x in v]),
               "mean_net_r": mean([x["net"] for x in v])} for s, v in sorted(by_sym.items())}
    n = len(rows)
    pooled = {"n": n, "mean_gross_r": mean([x["gross"] for x in rows]), "mean_cost_r": mean([x["cost"] for x in rows]),
              "mean_net_r": mean([x["net"] for x in rows])}
    ci = month_bootstrap(rows)
    pos = sum(1 for v in per.values() if v["n"] >= SYMBOL_N_FLOOR and (v["mean_gross_r"] or 0) > 0)
    out: dict[str, Any] = {"per_symbol": per, "pooled": pooled, "ci95_month_block_bootstrap": ci, "symbols_gross_positive": pos,
                           "rule": "RULE-RQ20261203-c4a1-01-ICT-SCALP-GROSS-EDGE", "read_state": "measured"}
    if n < N_FLOOR or ci is None:
        out["verdict"], out["why"] = "indeterminate", f"pooled n {n} < {N_FLOOR} or too few months for a block bootstrap"
    elif ci[0] > 0 and (pooled["mean_gross_r"] or 0) > 0 and pos >= SYMBOLS_NEEDED:
        out["verdict"], out["why"] = "pass", "gross edge present on the disjoint symbols; the cost lever is the next family"
    elif ci[1] <= 0:
        out["verdict"], out["why"] = "fail", "no gross edge on the disjoint symbols (CI95 upper bound <= 0); family-review record next"
    else:
        out["verdict"], out["why"] = "indeterminate", "CI95 spans 0 or fewer than 4 symbols gross-positive"
    return out


def _self_test() -> int:
    rng = random.Random(1)
    def mk(mu: float, n: int) -> list[dict[str, Any]]:
        return [{"symbol": f"S{i % 6}", "month": f"2022-{(i % 12) + 1:02d}", "gross": rng.gauss(mu, 1.0), "cost": 0.14, "net": mu - 0.14}
                for i in range(n)]

    assert grade(mk(0.15, 3000))["verdict"] == "pass"
    assert grade(mk(-0.15, 3000))["verdict"] == "fail"
    assert grade(mk(0.0, 3000))["verdict"] == "indeterminate"
    assert grade(mk(0.5, 100))["verdict"] == "indeterminate"
    print("gross_edge_read self-test OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--trades", nargs="*", default=[], help="trade jsonl paths or globs (each row has symbol, entry_time, gross_r)")
    ap.add_argument("--out", help="directory for verdict.json / measurement.json")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    paths = sorted({p for g in a.trades for p in glob.glob(g)})
    if not paths:
        print("no trade files matched")
        return 2
    res = grade(load(paths))
    res["files"] = paths
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "measurement.json").write_text(json.dumps(res, indent=1))
        (out / "verdict.json").write_text(json.dumps({"verdict": res["verdict"], "read_state": "measured", "why": res["why"],
                                                      "data_inputs": paths}, indent=1))
    print(json.dumps({k: res[k] for k in ("pooled", "ci95_month_block_bootstrap", "symbols_gross_positive", "verdict", "why")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
