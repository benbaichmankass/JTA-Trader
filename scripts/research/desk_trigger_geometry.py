#!/usr/bin/env python3
# wiring: manual-only - run by research unit RQ-20261203-d35c-02 (research-script-run.yml); no schedule consumes it.
"""DESK-TRIGGER-GEOMETRY -- with a hold-scaled bracket, are the level-break trigger cells positive in ABSOLUTE net R?

Registered BEFORE this file existed: research/queue/RQ-20261203-d35c-02.yaml (rule RULE-RQ20261203d35c02-DESK-TRIGGER-COST-AWARE-GEOMETRY,
lane DESK-SCAN-ZERO-PROPOSALS-DIAG, 2026-12-03). This file is that rule made executable; nothing here is tunable.

WHY. RQ-20261119-d7c3-03/-04 found three level-break cells that beat a matched random entry by +0.057..+0.088 R (Holm-significant) but
lost about -0.45 R in ABSOLUTE net R at SL 1.5 ATR / 12 bars, where the round trip costs about 0.5-0.6 R. A wider stop and a longer hold
cut cost per R; this asks whether the timing edge survives as absolute profit (diagnosis records@376405c0fa section 2 C3).

REUSES, does not rewrite, ``desk_trigger_replay`` (the live detectors, vectorised and self-tested there) and through it the certified
``desk_gen_replay_driver`` engine at a 300 s bar: market entry at the NEXT bar open, stop before target inside a bar, gap rules, refusal =
no-trade = 0 R, ``execution_costs.roundtrip_cost_r`` (fee + slippage + funding). Per cell this module sets the engine geometry, the
oracle horizon (the baseline exclusion stays at d7c3's 12 bars) to the cell's (k, h) and calls ``desk_trigger_replay.score_family``.
CELLS (m = 12): {level_break_break fade, level_break_break continuation, level_break_sweep fade} x SL k in {3, 4} x ATR14(5m),
TP 2k x ATR14, time stop h in {48, 96} bars.
BAR per cell: n >= 100 firings AND median cost <= 0.20 R AND absolute mean net R >= +0.10 R AND S3 (vs B3: same symbol, same ATR%-decile,
> 12 bars from any firing (as d7c3), own side and geometry, 200 draws) >= +0.05 R AND, at the Holm step-down over the 12 cells (alpha 0.05, one-sided,
weekly-cluster bootstrap 10,000 draws), BOTH the absolute and the S3 test reject (the cell's p = the larger of the two) AND the planted
controls hold (oracle S3 clears, anti-oracle S3 < 0, random-side does not clear; d7c3's detectors are re-checked for no lookahead).
INDETERMINATE iff n < 100, the S3 cluster MDE exceeds +0.05 R, or a control fails. Median cost is computed per firing as
roundtrip_cost_r(entry = exit = the cutoff close, risk = k x ATR, hold = h bars) -- the cost at a flat exit, the engine's own formula.
WINDOWS: DEV 2024-11-01..2025-10-25 (d7c3's HOLDOUT, never read: every d7c3 family failed DEV, so no claim exists); OOT 2026-09-16..
2026-11-30, read ONLY for a DEV-PASS cell through holdout_lock.claim_read before any outcome (confirmed iff absolute OOT mean > 0).
Tier 1 research tooling: reads public Binance Vision candles, writes only under --out. Gates this adds or changes: none.
Provenance: every number is MEASURED when a run lands; nothing in this file is a result.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops", REPO / "scripts" / "ci", REPO / "scripts" / "research", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import desk_trigger_replay as dtr  # noqa: E402  (detectors, score_family, five_minute_engine: reused as-is)
import desk_gen_replay_driver as gr  # noqa: E402
from src.runtime import execution_costs as xc  # noqa: E402

RULE_ID = "RULE-RQ20261203d35c02-DESK-TRIGGER-COST-AWARE-GEOMETRY"
UNIT = "RQ-20261203-d35c-02"
# ----------------------------------------------------------------------------- registered numbers (not tunable)
FAMILY_RULES = (("level_break_break", "fade"), ("level_break_break", "continuation"), ("level_break_sweep", "fade"))
KS = (3.0, 4.0)
HS = (48, 96)
TP_MULT = 2.0
ABS_BAR, S3_BAR, COST_MAX, N_MIN = 0.10, 0.05, 0.20, 100
B3_EXCL_BARS = 12                  # as d7c3 (registration correction, see the unit header): "> h bars" empties the pool
ALPHA = 0.05
CELLS = [(f, r, k, h) for f, r in FAMILY_RULES for k in KS for h in HS]
M_CELLS = len(CELLS)
DEV = (datetime(2024, 11, 1, tzinfo=timezone.utc), datetime(2025, 10, 25, tzinfo=timezone.utc))
OOT = (datetime(2026, 9, 16, tzinfo=timezone.utc), datetime(2026, 11, 30, tzinfo=timezone.utc))
OOT_TRAIN_END = "2026-09-15"       # the cells were CHOSEN on d7c3 DEV 2025-11-01..2026-09-15; the OOT starts after it
FETCH_FROM = datetime(2024, 10, 1, tzinfo=timezone.utc)


def cell_name(c: Tuple[str, str, float, int]) -> str:
    f, r, k, h = c
    return f"{f}:{r}:sl{k:g}:h{h}"


def set_geometry(k: float, h: int) -> None:
    """Point the reused engine at one cell's geometry (module globals of desk_trigger_replay; one process per cell)."""
    dtr.SL_ATR, dtr.TP_ATR, dtr.HORIZON, dtr.EXCL_BARS = k, TP_MULT * k, h, B3_EXCL_BARS
    dtr.GEOM = {"etype": "market", "offset_atr": 0.0, "sl_atr": k, "tp_atr": TP_MULT * k, "good_till": 0, "horizon": h}


def boot(vals: List[float], weeks: List[str]) -> Dict[str, Any]:
    bm = dtr.boot_means(vals, weeks)
    if bm is None:
        return {"n": 0, "mean": None, "p_one_sided": 1.0}
    return {"n": len(vals), "weeks": len(set(weeks)), "mean": float(np.mean(vals)), "se": float(np.std(bm, ddof=1)),
            "p_one_sided": float((np.sum(bm <= 0) + 1) / (len(bm) + 1)),
            "lb_holm1": float(np.percentile(bm, 100 * ALPHA / M_CELLS)), "lb_97_5": float(np.percentile(bm, 2.5))}


def median_cost(mkt: Dict[str, gr.Series], fires: List[dict], k: float, h: int) -> Optional[float]:
    costs = []
    for f in fires:
        s = mkt[f["sym"]]
        i = f["j"]
        a = float(s.atr[i]) if s.atr[i] == s.atr[i] else None
        if not a or a <= 0:
            continue
        c = float(s.c[i])
        costs.append(xc.roundtrip_cost_r(entry=c, exit_price=c, risk=k * a, hold_hours=h * dtr.BAR_SEC / 3600.0,
                                         fee_bps_roundtrip=s.fee_bps, slippage_bps_roundtrip=s.slip_bps,
                                         funding_bps_per_window=s.fund_bps)["total_cost_r"])
    return float(np.median(costs)) if costs else None


_MKT: Dict[str, gr.Series] = {}
_FIRES: Dict[str, List[dict]] = {}


def _score_cell(args: Tuple[Tuple[str, str, float, int], Tuple[datetime, datetime], bool]) -> Dict[str, Any]:
    cell, window, controls = args
    fam, rule, k, h = cell
    set_geometry(k, h)
    fires = _FIRES[fam]
    lo, hi = gr._epoch(window[0]), gr._epoch(window[1])
    inwin = [f for f in fires if lo <= f["cutoff"] < hi]
    with dtr.five_minute_engine():
        x = dtr.score_family(_MKT, fires, window, side_of=dtr.rule_fn(rule), m=M_CELLS)
        rows = x.pop("_rows", [])
        out: Dict[str, Any] = {"cell": cell_name(cell), "family": fam, "rule": rule, "sl_atr": k, "tp_atr": TP_MULT * k, "horizon": h,
                               "firings_in_window": len(inwin), "n": x.get("n"), "excluded": x.get("excluded"),
                               "abs": boot([r["x"] for r in rows], [r["week"] for r in rows]),
                               "s3": x.get("S3") or {"n": 0, "mean": None}, "mean_b3": x.get("mean_b3"),
                               "median_cost_r": median_cost(_MKT, inwin, k, h)}
        if controls:
            ctl = {"oracle": dtr.score_family(_MKT, fires, window, side_of=lambda f, s, i: dtr.fwd_sign(s, i), draws=40, m=M_CELLS),
                   "anti_oracle": dtr.score_family(_MKT, fires, window, side_of=lambda f, s, i: -dtr.fwd_sign(s, i), draws=40, m=M_CELLS),
                   "random_side": dtr.score_family(_MKT, fires, window,
                                                   side_of=lambda f, s, i: 1.0 if (f["cutoff"] // dtr.BAR_SEC) % 2 else -1.0,
                                                   draws=40, m=M_CELLS)}
            for v in ctl.values():
                v.pop("_rows", None)
            out["controls"] = {kk: {"n": v.get("n"), "S3": (v.get("S3") or {}).get("mean"), "clears": v.get("clears")} for kk, v in ctl.items()}
            out["controls_ok"] = bool((ctl["oracle"].get("S3") or {}).get("mean", -1) >= S3_BAR
                                      and (ctl["oracle"].get("S3") or {}).get("lb_holm1", -1) > 0
                                      and ((ctl["anti_oracle"].get("S3") or {}).get("mean") or 0) < 0
                                      and not ctl["random_side"].get("clears"))
    return out


def _init(mkt: Dict[str, gr.Series], fires: Dict[str, List[dict]]) -> None:
    global _MKT, _FIRES
    _MKT, _FIRES = mkt, fires


def score(mkt: Dict[str, gr.Series], window: Tuple[datetime, datetime], cells=CELLS, controls: bool = True,
          procs: Optional[int] = None) -> Dict[str, Any]:
    with dtr.five_minute_engine():
        fires = {fam: [f for s in dtr.SYMS for f in dtr.detect(mkt[s])[fam]] for fam in {c[0] for c in cells}}
        cut = {fam: int(np.median([f["cutoff"] for f in v])) if v else 0 for fam, v in fires.items()}
        no_look = all([f for f in fires[fam] if f["sym"] == s and f["cutoff"] <= cut[fam]] == dtr.detect(mkt[s], upto=cut[fam])[fam]
                      for fam in fires for s in dtr.SYMS)
    _init(mkt, fires)
    args = [(c, window, controls) for c in cells]
    if procs == 1:
        res = [_score_cell(a) for a in args]
    else:
        with mp.get_context("fork").Pool(procs or min(len(args), mp.cpu_count()), initializer=_init, initargs=(mkt, fires)) as pool:
            res = pool.map(_score_cell, args)
    cellsd = {r["cell"]: r for r in res}
    za = NormalDist().inv_cdf(1 - ALPHA / M_CELLS) + NormalDist().inv_cdf(0.8)
    for r in cellsd.values():
        r["p_cell"] = max(r["abs"].get("p_one_sided", 1.0), (r["s3"] or {}).get("p_one_sided", 1.0))
        r["s3_mde"] = za * r["abs"]["se"] if r["abs"].get("se") else None   # se of the absolute mean: the S3 se is no larger (B3 is a matched mean)
    order = sorted(cellsd, key=lambda c: cellsd[c]["p_cell"])
    stop = False
    for i, c in enumerate(order):
        lvl = ALPHA / (M_CELLS - i)
        rej = (not stop) and cellsd[c]["p_cell"] <= lvl
        cellsd[c]["holm_level"], cellsd[c]["holm_reject"] = lvl, bool(rej)
        stop = stop or not rej
    for r in cellsd.values():
        a, s3 = r["abs"], r["s3"] or {}
        if (r["n"] or 0) < N_MIN:
            r["verdict"], r["why"] = "INDETERMINATE", f"n {r['n']} < {N_MIN}"
        elif controls and not r.get("controls_ok"):
            r["verdict"], r["why"] = "INDETERMINATE", f"control failed: {r.get('controls')}"
        elif r["s3_mde"] is None or r["s3_mde"] > S3_BAR:
            r["verdict"], r["why"] = "INDETERMINATE", f"cluster MDE {r['s3_mde']} > S3 bar {S3_BAR}"
        elif r["median_cost_r"] is None or r["median_cost_r"] > COST_MAX:
            r["verdict"], r["why"] = "NOT_CLEARED", f"median cost {r['median_cost_r']} > {COST_MAX} R"
        elif a["mean"] >= ABS_BAR and s3.get("mean", -9) >= S3_BAR and r["holm_reject"]:
            r["verdict"], r["why"] = "PASS", f"abs {a['mean']:+.4f}, S3 {s3['mean']:+.4f}, Holm rejects at {r['holm_level']:.5f}"
        else:
            r["verdict"], r["why"] = "NOT_CLEARED", (f"abs {a['mean']:+.4f} (bar {ABS_BAR}), S3 {s3.get('mean')} (bar {S3_BAR}), "
                                                     f"p {r['p_cell']:.4f} vs Holm {r['holm_level']:.5f}")
    vs = [r["verdict"] for r in cellsd.values()]
    overall = "PASS" if "PASS" in vs else ("NOT_CLEARED" if "NOT_CLEARED" in vs else "INDETERMINATE")
    return {"rule_id": RULE_ID, "unit": UNIT, "window": [w.isoformat() for w in window], "m_cells": M_CELLS,
            "firings_in_window": {fam: sum(1 for f in v if gr._epoch(window[0]) <= f["cutoff"] < gr._epoch(window[1])) for fam, v in fires.items()},
            "no_lookahead_prefix_identical": no_look, "cells": cellsd, "verdict": overall if no_look else "INDETERMINATE"}


def fetch(root: Path) -> None:
    from scripts.research import desk_replay_driver as d7
    days = int((datetime.now(timezone.utc) - FETCH_FROM).days) + 2
    for s in dtr.SYMS:
        d7.fetch_candles(s, "5m", days, root / "candles" / f"{s}_5m.csv")


def run_oot(root: Path, dev: Dict[str, Any], reader: str, ledger: Path) -> Dict[str, Any]:
    passing = [c for c, v in dev["cells"].items() if v["verdict"] == "PASS"]
    if not passing:
        return {"read": False, "why": "no DEV-PASS cell; OOT not read"}
    import holdout_lock
    claim = holdout_lock.claim_read("DESK-TRIGGER-GEOMETRY", OOT[0].date().isoformat(), OOT[1].date().isoformat(), UNIT, reader, ledger,
                                    symbols=list(dtr.SYMS), train_end=OOT_TRAIN_END, family="DESK-TRIGGER-GEOMETRY")
    mkt = dtr.load(root)                                       # outcomes touched only after the claim is on disk
    cells = [c for c in CELLS if cell_name(c) in passing]
    res = score(mkt, OOT, cells=cells, controls=False)
    return {"read": True, "claim": claim,
            "cells": {k: {"abs": v["abs"], "confirmed": bool(v["abs"].get("mean") is not None and v["abs"]["mean"] > 0)}
                      for k, v in res["cells"].items()}}


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)

    expect("12 registered cells", M_CELLS == 12 and len({cell_name(c) for c in CELLS}) == 12)
    set_geometry(4.0, 96)
    expect("geometry pushed into the reused engine", dtr.GEOM["sl_atr"] == 4.0 and dtr.GEOM["tp_atr"] == 8.0 and dtr.GEOM["horizon"] == 96
           and dtr.HORIZON == 96 and dtr.EXCL_BARS == B3_EXCL_BARS)
    expect("DEV is d7c3's holdout and disjoint from d7c3 DEV and from OOT",
           DEV == dtr.HOLDOUT and DEV[1] < dtr.DEV[0] and OOT[0] > dtr.DEV[1])
    syms = {s: dtr._synth(s, n=7000, seed=11 + k) for k, s in enumerate(dtr.SYMS)}
    t0 = int(syms[dtr.SYMS[0]].t[0])
    win = (datetime.fromtimestamp(t0 + 300 * 300, timezone.utc), datetime.fromtimestamp(t0 + 300 * 6500, timezone.utc))
    res = score(syms, win, cells=[("level_break_break", "fade", 3.0, 48)], controls=True, procs=1)
    c = next(iter(res["cells"].values()))
    expect(f"synthetic walk scores a cell (n={c['n']}, abs {c['abs'].get('mean')}, cost {c['median_cost_r']})",
           (c["n"] or 0) > 0 and c["median_cost_r"] is not None)
    expect("no-lookahead prefix identical on the synthetic walk", res["no_lookahead_prefix_identical"])
    expect(f"oracle S3 > anti-oracle S3 ({c['controls']})",
           (c["controls"]["oracle"]["S3"] or -9) > (c["controls"]["anti_oracle"]["S3"] or 9))
    expect("wider stop lowers cost in R", median_cost(syms, [f for s in dtr.SYMS for f in dtr.detect(syms[s])["level_break_break"]][:200], 4.0, 48)
           < median_cost(syms, [f for s in dtr.SYMS for f in dtr.detect(syms[s])["level_break_break"]][:200], 1.5, 48))
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("fetch", "run"))
    ap.add_argument("--root")
    ap.add_argument("--out")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--procs", type=int, default=None)
    ap.add_argument("--reader", default="desk_trigger_geometry")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.mode:
        ap.error("mode or --self-test required")
    root = Path(a.root)
    out = Path(a.out or root / "out")
    if a.mode == "fetch" or a.fetch:
        fetch(root)
        if a.mode == "fetch":
            return 0
    res = score(dtr.load(root), DEV, procs=a.procs)
    res["oot"] = run_oot(root, res, a.reader, out / "holdout_reads.jsonl")
    final = res["verdict"]
    if final == "PASS":
        conf = [c for c, v in res["oot"].get("cells", {}).items() if v["confirmed"]]
        final = "PASS" if conf else "FAIL_OOT"
        res["confirmed_cells"] = conf
    res["final"] = final
    out.mkdir(parents=True, exist_ok=True)
    (out / "trigger_geometry.json").write_text(json.dumps(res, indent=1, default=str))
    best = max(res["cells"].values(), key=lambda c: (c["abs"].get("mean") if c["abs"].get("mean") is not None else -9))
    vmap = {"PASS": "pass", "NOT_CLEARED": "fail", "FAIL_OOT": "fail", "INDETERMINATE": "indeterminate"}
    (out / "verdict.json").write_text(json.dumps({
        "verdict": vmap[final], "read_state": "measured",
        "population": f"level_break firings (live detector) on closed 5m bars, six USDT perps, {DEV[0].date()}..{DEV[1].date()}; "
                      f"12 cells (3 family-rules x SL 3|4 ATR x 48|96 bars); best cell {best['cell']} n={best['n']}",
        "n": best["n"], "measurement": res,
        "note": "; ".join(f"{k}: {v['verdict']} ({v['why']})" for k, v in res["cells"].items()),
        "data_inputs": ["binance_vision 5m klines"]}, indent=2, default=str) + "\n")
    for k, v in res["cells"].items():
        print(k, v["verdict"], json.dumps({"n": v["n"], "abs": v["abs"].get("mean"), "s3": (v["s3"] or {}).get("mean"),
                                           "cost": v["median_cost_r"], "p": v["p_cell"], "controls_ok": v.get("controls_ok")}, default=str))
    print("final", final, "no_lookahead", res["no_lookahead_prefix_identical"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
