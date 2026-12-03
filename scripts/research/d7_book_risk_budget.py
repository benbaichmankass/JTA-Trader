#!/usr/bin/env python3
# wiring: research/queue/RQ-20261202-e7b2-01.yaml (run.command, via research-script-run.yml); --self-test in CI-free use
"""Book-level risk budget on bybit_2: OFFLINE test of open-risk caps (operator decision D7, 2026-12-02; Tier-1 research).

WHY. The operator saw bybit_2 carry stacked risk (about 4.7% p90 and 7.4% peak open risk, all one direction) and chose
"Offline test first (Recommended)": no live change, a portfolio risk-budget test in an ML lane. Today's book has no
book-level cap. Each package is sized at ``accounts.yaml::bybit_2.risk.risk_pct`` of equity, and the per-(account, symbol)
slices only split one symbol's budget. Nothing limits how much risk the BOOK holds at once, or how much of it points one
way.

WHAT. Every leg on the bybit_2 roster that has a Stage-0 stream is replayed ALONE over the same two windows used by the D5
census. The streams are reused from ``d5_concurrency_census``: rule legs come from ``backtest_system`` at the full cost
stack; ml_entry comes from its served-policy replay at the fixed 2/3 ATR bracket, on its own cost stack. The streams are
then merged into one book and each budget arm is applied in entry-time order:

  A0           no book cap (today's rule, before slices and election)
  CAP_T<k>     skip a new entry when total open risk plus the new trade's risk would exceed k% of equity
  CAP_D<k>     the same, counting only open risk on the new trade's side
  SCALE_T<k>   size the new trade down to the room left under k% (skip if less than 0.25% is left)

Each trade is charged its initial risk only: the declared stop, ``risk_pct`` of equity, never a trailed stop. Its P&L
contribution is ``risk * net_r``, simple and not compounded. A cap arm earns credit only if it also beats MATCHED RANDOM:
200 draws that skip the same number of A0 trades, chosen uniformly, which separates "a cap helps" from "fewer trades
helps".

PER ARM AND WINDOW: return % of equity, max drawdown % (cumulative by exit time), MAR = return / maxDD, the time-weighted
p90 and peak open risk on an hourly grid (total and same-direction), n taken, n skipped. The verdict is ``decide()``,
which follows the unit's rule registered before the run.

Read-only: no order path, no VM, no config write. ``claude_desk_macro`` has no Stage-0 stream and is reported as not
covered, never counted as zero.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]

WINDOWS = {"prior_year": ("2024-10-01", "2025-10-01"), "record_year": ("2025-10-01", "2026-10-01")}
FETCH_START = "2024-06-01"
CAPS_TOTAL = (3.0, 4.5, 6.0)
CAPS_DIR = (3.0, 4.5)
SCALE_TOTAL = (4.5,)
MIN_SCALED = 0.25
N_RANDOM = 200
RANDOM_PCTL = 80
RETURN_KEEP = 0.80
MIN_TRADES = 100


def apply_arm(trades: list[dict[str, Any]], risk: float, kind: str, cap: float | None) -> list[dict[str, Any]]:
    """Walk trades in entry order; return the taken ones, each with its charged ``risk``. Pure."""
    taken: list[dict[str, Any]] = []
    open_: list[dict[str, Any]] = []
    for t in sorted(trades, key=lambda x: (x["entry_ts"], x["exit_ts"])):
        open_ = [o for o in open_ if o["exit_ts"] > t["entry_ts"]]
        r = risk
        if kind != "A0":
            pool = open_ if kind in ("CAP_T", "SCALE_T") else [o for o in open_ if o["side"] == t["side"]]
            used = sum(o["risk"] for o in pool)
            room = cap - used
            if kind == "SCALE_T":
                r = min(risk, room)
                if r < MIN_SCALED:
                    continue
            elif used + risk > cap + 1e-9:
                continue
        x = dict(t, risk=r)
        taken.append(x)
        open_.append(x)
    return taken


def book_stats(taken: list[dict[str, Any]], lo, hi) -> dict[str, Any]:
    """Return / max DD / MAR by exit time; time-weighted open-risk p90 and peak on an hourly grid (total and per side)."""
    import numpy as np
    import pandas as pd
    if not taken:
        return {"n": 0, "return_pct": 0.0, "max_dd_pct": 0.0, "mar": None}
    pnl = sorted(((t["exit_ts"], t["risk"] * t["net_r"]) for t in taken), key=lambda x: x[0])
    eq = np.cumsum([p for _, p in pnl])
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    dd = float(np.max(peak - eq)) if len(eq) else 0.0
    ret = float(eq[-1])
    grid = pd.date_range(lo, hi, freq="1h", inclusive="left")
    g = grid.as_unit("ns").asi8
    tot = np.zeros(len(g))
    side = {1: np.zeros(len(g)), -1: np.zeros(len(g))}
    for t in taken:
        a = np.searchsorted(g, pd.Timestamp(t["entry_ts"]).as_unit("ns").value)
        b = np.searchsorted(g, pd.Timestamp(t["exit_ts"]).as_unit("ns").value)
        tot[a:b] += t["risk"]
        side[t["side"]][a:b] += t["risk"]
    one_dir = np.maximum(side[1], side[-1])
    return {"n": len(taken), "return_pct": round(ret, 4), "max_dd_pct": round(dd, 4),
            "mar": round(ret / dd, 4) if dd > 0 else None,
            "open_risk_p90": round(float(np.percentile(tot, 90)), 3), "open_risk_peak": round(float(tot.max()), 3),
            "one_dir_p90": round(float(np.percentile(one_dir, 90)), 3), "one_dir_peak": round(float(one_dir.max()), 3)}


def matched_random(a0: list[dict[str, Any]], n_keep: int, lo, hi, seed: int) -> list[float | None]:
    rng = random.Random(seed)
    out = []
    for _ in range(N_RANDOM):
        keep = rng.sample(a0, n_keep) if n_keep <= len(a0) else list(a0)
        out.append(book_stats(keep, lo, hi)["mar"])
    return out


def arms() -> list[tuple]:
    return ([("A0", "A0", None)] + [(f"CAP_T{k}", "CAP_T", k) for k in CAPS_TOTAL]
            + [(f"CAP_D{k}", "CAP_D", k) for k in CAPS_DIR] + [(f"SCALE_T{k}", "SCALE_T", k) for k in SCALE_TOTAL])


def decide(cells: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """RULE-RQ20261202-e7b2-01-BOOK-RISK-BUDGET (registered in the unit before any run). Pure."""
    if any("could_not_look" in c for c in cells.values()) or len(cells) < len(WINDOWS):
        return {"verdict": "indeterminate", "reason": "a window could not be measured", "winner": None}
    if any(c["A0"]["n"] < MIN_TRADES for c in cells.values()):
        return {"verdict": "indeterminate", "reason": f"A0 below {MIN_TRADES} trades in a window", "winner": None}
    passers = []
    for name, _k, _c in arms()[1:]:
        ok = True
        for c in cells.values():
            a0, x = c["A0"], c[name]
            no_mar = x["mar"] is None or a0["mar"] is None
            worse = no_mar or x["mar"] <= a0["mar"] or x["max_dd_pct"] > a0["max_dd_pct"]
            gave_up = a0["return_pct"] > 0 and x["return_pct"] < RETURN_KEEP * a0["return_pct"]
            random_ok = x.get("random_mar_p80") is None or (not no_mar and x["mar"] > x["random_mar_p80"])
            if worse or gave_up or not random_ok:
                ok = False
                break
        if ok:
            passers.append((min(cells[w][name]["mar"] for w in cells), name))
    if passers:
        best = max(passers)[1]
        return {"verdict": "pass", "reason": f"{len(passers)} arm(s) pass in both windows; best by min-window MAR: {best}",
                "winner": best, "passers": [p[1] for p in passers]}
    return {"verdict": "fail", "reason": "no cap arm beats A0 and its matched-random control in both windows", "winner": None}


def run(unit_path: Path, out: Path, cache: Path) -> int:
    import pandas as pd
    import yaml
    out.mkdir(parents=True, exist_ok=True)
    unit = yaml.safe_load(unit_path.read_text())
    book = unit["book"]
    try:
        import d5_concurrency_census as D5
        from same_symbol_head_to_head import _load_bs, fetch_5m

        from src.research.run_costs import resolve_run_costs
        bs = _load_bs()
        risk = float(book["risk_pct_per_trade"])
        streams: dict[str, list[dict[str, Any]]] = {}
        not_covered = list(book.get("not_covered", []))
        candles: dict[str, Any] = {}
        for leg, syms in book["legs"].items():
            if leg == "ml_entry":
                ml = D5._ml_entry_trades(cache)
                for s in syms:
                    streams[f"ml_entry:{s}"] = ml.get(s, [])
                continue
            if leg not in bs.ROSTER:
                not_covered.append(f"{leg} (not in backtest_system ROSTER)")
                continue
            for s in syms:
                if s not in candles:
                    p = fetch_5m(s, out / "candles", FETCH_START)
                    candles[s] = bs._load_candles(str(p)) if p else None
                if candles[s] is None:
                    not_covered.append(f"{leg}:{s} (no 5m candles)")
                    continue
                streams[f"{leg}:{s}"] = D5._rule_leg_trades(bs, leg, s, candles[s], resolve_run_costs(s), risk)
        cells: dict[str, dict[str, Any]] = {}
        for wi, (wn, (lo, hi)) in enumerate(WINDOWS.items()):
            a, b = pd.Timestamp(lo, tz="UTC"), pd.Timestamp(hi, tz="UTC")
            merged = [dict(t, leg=k) for k, ts in streams.items() for t in ts if a <= t["entry_ts"] < b]
            cell: dict[str, Any] = {"per_leg_n": {k: sum(1 for t in ts if a <= t["entry_ts"] < b) for k, ts in streams.items()}}
            a0 = apply_arm(merged, risk, "A0", None)
            for name, kind, cap in arms():
                taken = a0 if kind == "A0" else apply_arm(merged, risk, kind, cap)
                st = book_stats(taken, a, b)
                st["skipped"] = len(a0) - len(taken) if kind != "SCALE_T" else None
                if kind in ("CAP_T", "CAP_D") and st["skipped"]:
                    rm = [m for m in matched_random(a0, len(taken), a, b, seed=1000 * wi + len(taken)) if m is not None]
                    st["random_mar_p80"] = round(float(pd.Series(rm).quantile(RANDOM_PCTL / 100)), 4) if rm else None
                cell[name] = st
            cells[wn] = cell
            print(wn, json.dumps({k: v for k, v in cell.items() if k != "per_leg_n"}), flush=True)
        v = decide(cells)
        rec = {"unit": unit["id"], "cells": cells, "windows": WINDOWS, "risk_pct_per_trade": risk,
               "not_covered": not_covered, **v}
        (out / "book_risk.json").write_text(json.dumps(rec, indent=1, default=str))
        n = sum(c["A0"]["n"] for c in cells.values())
        (out / "verdict.json").write_text(json.dumps({"verdict": v["verdict"], "read_state": "measured",
                                                      "population": "bybit_2 roster legs with a Stage-0 stream, merged book, 2 windows",
                                                      "n": n, "measurement": rec, "note": v["reason"]}, default=str))
        print("VERDICT", v, flush=True)
        return 0
    except Exception as exc:  # allow-silent: landed as read_state=producer_failed with the reason in verdict.json
        (out / "verdict.json").write_text(json.dumps({"verdict": "not_applicable", "read_state": "producer_failed",
                                                      "population": "bybit_2 book", "n": None,
                                                      "note": f"{type(exc).__name__}: {exc}"}))
        raise


def _self_test() -> None:
    import pandas as pd
    def T(h0, h1, s, r):
        base = pd.Timestamp("2025-01-01", tz="UTC")
        return {"entry_ts": base + pd.Timedelta(hours=h0), "exit_ts": base + pd.Timedelta(hours=h1), "side": s, "net_r": r}
    tr = [T(0, 10, 1, -1.0), T(1, 11, 1, -1.0), T(2, 12, 1, -1.0), T(3, 4, -1, 2.0), T(20, 22, 1, 1.0)]
    assert len(apply_arm(tr, 1.5, "A0", None)) == 5
    assert len(apply_arm(tr, 1.5, "CAP_T", 3.0)) == 3          # third long and the short (open 3.0) refused, last taken
    assert len(apply_arm(tr, 1.5, "CAP_D", 3.0)) == 4          # only the third long refused
    sc = apply_arm(tr, 1.5, "SCALE_T", 4.0)
    assert [round(t["risk"], 2) for t in sc] == [1.5, 1.5, 1.0, 1.5], sc
    st = book_stats(apply_arm(tr, 1.5, "A0", None), pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp("2025-01-02", tz="UTC"))
    assert st["open_risk_peak"] == 6.0 and st["one_dir_peak"] == 4.5, st
    assert st["return_pct"] == round(-4.5 + 3.0 + 1.5, 4) and st["max_dd_pct"] > 0
    base = {"n": 500, "return_pct": 10.0, "max_dd_pct": 10.0, "mar": 1.0}
    good = {"n": 400, "return_pct": 9.0, "max_dd_pct": 6.0, "mar": 1.5, "random_mar_p80": 1.1}
    cells = {w: {"A0": base, **{n: dict(base) for n, _k, _c in arms()[1:]}} for w in WINDOWS}
    assert decide(cells)["verdict"] == "fail"
    for w in WINDOWS:
        cells[w]["CAP_T4.5"] = good
    d = decide(cells)
    assert d["verdict"] == "pass" and d["winner"] == "CAP_T4.5", d
    cells["record_year"]["CAP_T4.5"] = dict(good, random_mar_p80=1.6)
    assert decide(cells)["verdict"] == "fail"
    assert decide({"prior_year": {"could_not_look": "x"}})["verdict"] == "indeterminate"
    print("self-test ok")


def resolve_unit(unit: str) -> Path:
    """research-script-run passes the unit ID for {unit}; accept that or a path (as d5_concurrency_census does)."""
    p = Path(unit)
    if p.exists():
        return p
    for d in ("", "blocked/"):
        q = REPO / "research" / "queue" / f"{d}{unit}.yaml"
        if q.exists():
            return q
    return p


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--unit")
    ap.add_argument("--out")
    ap.add_argument("--cache", default="/tmp/ml_decision_klines")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not (a.unit and a.out):
        ap.error("--unit and --out are required (or --self-test)")
    return run(resolve_unit(a.unit), Path(a.out), Path(a.cache))


if __name__ == "__main__":
    raise SystemExit(main())
