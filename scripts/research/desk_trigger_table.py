#!/usr/bin/env python3
# wiring: manual-only - run by research unit RQ-20261206-5384-10 (research-script-run.yml); no schedule consumes it.
"""DESK-TRIGGER-TABLE -- QW1 of row DESK-SCAN-EDGE-TABLES: is ANY desk trigger cell positive in ABSOLUTE net R at a 4 h to 24 h hold,
selected on a window nobody has read and confirmed on two later ones?

Registered BEFORE this file existed: research/queue/RQ-20261206-5384-10.yaml (rule RULE-RQ20261206-5384-10-DESK-TRIGGER-TABLE,
lane ML-PRIMARY, 2026-12-06; scoping: records docs/research/desk-scan-edge-scoping-2026-12-06.md). This file is that rule made
executable; nothing here is tunable.

WHY. d7c3 (5m, SL 1.5 / TP 3 ATR, 12 bars) and d35c-02 (level_break only, SL 3-4 ATR, 48-96 bars) found every trigger family beats a
matched random entry by +0.00..+0.09 R and loses -0.13..-0.54 R in ABSOLUTE net R; net + cost shows the GROSS edge of level_break is about
zero (-0.04..-0.01 R) at 4-8 h. Still unread at long holds: atr_burst, momentum_burst, 24 h holds (288 bars), per-symbol cells, and any
window before 2024-11. This reads them with the d35c-02 machinery (``desk_trigger_geometry``: the live detectors vectorised in
``desk_trigger_replay``, the certified ``desk_gen_replay_driver`` engine at a 300 s bar, full cost stack) and the same holdout discipline.

CELLS (m = 48): 4 families (atr_burst, momentum_burst, level_break_break, level_break_sweep) x 2 side rules (continuation, fade) x
SL k in {3, 4} ATR14(5m) x time stop h in {48, 96, 288} bars; TP = 2k ATR (as d35c-02); market entry at the next bar open.
WINDOWS (disjoint, in time order): SELECT 2022-01-01..2024-10-31 (no earlier unit read it); CONFIRM-B 2024-11-01..2025-10-25 (d7c3's
HOLDOUT, read at the family level by d35c-02); CONFIRM-C 2025-11-01..2026-09-15 (d7c3's DEV, read at the family level by d7c3/f2a4); FORWARD
2026-09-16..2026-11-30 (informational, after every selection). B and C are therefore held-out FOR A CELL CHOSEN ON SELECT but are NOT
virgin windows; that is stated, not hidden.
SELECT PASS (a cell is released to the confirm windows) iff: n >= 100 firings AND median cost <= 0.20 R AND absolute mean net R >= +0.10 R
AND the Holm step-down over the 48 cells (alpha 0.05, one-sided, weekly-cluster bootstrap of the absolute mean, 10,000 draws) rejects.
B and C are read ONLY for SELECT-PASS cells, each through ``holdout_lock.claim_read`` made before any outcome of that window is touched.
CONFIRMED iff the cell has n >= 100 and absolute mean net R >= +0.05 R in BOTH B and C. UNIT VERDICT: PASS iff >= 1 cell is CONFIRMED;
FAIL iff no cell is SELECT-PASS, or none is confirmed; INDETERMINATE iff the no-lookahead check fails or the SELECT window has fewer than
100 firings in every cell. The per-cell table (n, absolute mean, S3-free, per-symbol, per-side, median cost, gross = abs + cost) for the
SELECT window is written for ALL 48 cells and is DESCRIPTIVE ONLY: nothing in it is released to the desk unless the cell is CONFIRMED.
Advice-only: a PASS feeds the desk packet as a ``conditional_base_rate`` source (QW2) only through a separate row; it places no order,
changes no config and adds no gate.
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

import desk_trigger_geometry as dtg  # noqa: E402  (set_geometry, median_cost: reused as-is)
import desk_trigger_replay as dtr  # noqa: E402
import desk_gen_replay_driver as gr  # noqa: E402

RULE_ID = "RULE-RQ20261206-5384-10-DESK-TRIGGER-TABLE"
UNIT = "RQ-20261206-5384-10"
FAMILIES = ("atr_burst", "momentum_burst", "level_break_break", "level_break_sweep")
RULES = ("continuation", "fade")
KS = (3.0, 4.0)
HS = (48, 96, 288)
CELLS: List[Tuple[str, str, float, int]] = [(f, r, k, h) for f in FAMILIES for r in RULES for k in KS for h in HS]
M_CELLS = len(CELLS)
ABS_SELECT, ABS_CONFIRM, COST_MAX, N_MIN, ALPHA = 0.10, 0.05, 0.20, 100, 0.05
UTC = timezone.utc
SELECT = (datetime(2022, 1, 1, tzinfo=UTC), datetime(2024, 10, 31, tzinfo=UTC))
CONFIRM_B = dtr.HOLDOUT                     # 2024-11-01..2025-10-25
CONFIRM_C = dtr.DEV                         # 2025-11-01..2026-09-15
FORWARD = (datetime(2026, 9, 16, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC))
FETCH_FROM = datetime(2021, 12, 1, tzinfo=UTC)
TRAIN_END = "2024-10-31"


def cell_name(c: Tuple[str, str, float, int]) -> str:
    f, r, k, h = c
    return f"{f}:{r}:sl{k:g}:h{h}"


def boot(vals: List[float], weeks: List[str], m: int = M_CELLS) -> Dict[str, Any]:
    bm = dtr.boot_means(vals, weeks)
    if bm is None:
        return {"n": 0, "mean": None, "p_one_sided": 1.0}
    return {"n": len(vals), "weeks": len(set(weeks)), "mean": float(np.mean(vals)), "se": float(np.std(bm, ddof=1)),
            "p_one_sided": float((np.sum(bm <= 0) + 1) / (len(bm) + 1)), "lb_97_5": float(np.percentile(bm, 2.5)),
            "lb_holm1": float(np.percentile(bm, 100 * ALPHA / m))}


_MKT: Dict[str, gr.Series] = {}
_FIRES: Dict[str, List[dict]] = {}


def _init(mkt: Dict[str, gr.Series], fires: Dict[str, List[dict]]) -> None:
    global _MKT, _FIRES
    _MKT, _FIRES = mkt, fires


def cell_rows(mkt: Dict[str, gr.Series], fires: List[dict], window: Tuple[datetime, datetime], rule: str) -> Tuple[List[dict], int]:
    """Per-firing absolute net R of one cell (geometry already set): market entry next bar, the engine's own bracket and cost stack."""
    lo, hi = gr._epoch(window[0]), gr._epoch(window[1])
    side_of = dtr.rule_fn(rule)
    rows, unresolved = [], 0
    for f in sorted(fires, key=lambda f: (f["sym"], f["cutoff"])):
        if not (lo <= f["cutoff"] < hi):
            continue
        ser = mkt[f["sym"]]
        side = float(side_of(f, ser, f["j"]))
        x = dtr.slot(ser, f["j"], side)
        if x is None:
            unresolved += 1
            continue
        rows.append({"sym": f["sym"], "week": dtr.week_of(f["cutoff"]), "side": side, "x": float(x)})
    return rows, unresolved


def _score_cell(args: Tuple[Tuple[str, str, float, int], Tuple[datetime, datetime]]) -> Dict[str, Any]:
    cell, window = args
    fam, rule, k, h = cell
    dtg.set_geometry(k, h)
    lo, hi = gr._epoch(window[0]), gr._epoch(window[1])
    inwin = [f for f in _FIRES[fam] if lo <= f["cutoff"] < hi]
    with dtr.five_minute_engine():
        rows, unres = cell_rows(_MKT, _FIRES[fam], window, rule)
        cost = dtg.median_cost(_MKT, inwin, k, h)
    xs = [r["x"] for r in rows]
    out: Dict[str, Any] = {"cell": cell_name(cell), "family": fam, "rule": rule, "sl_atr": k, "tp_atr": dtg.TP_MULT * k, "horizon": h,
                           "firings_in_window": len(inwin), "unresolved": unres, "n": len(rows),
                           "abs": boot(xs, [r["week"] for r in rows]), "median_cost_r": cost,
                           "gross_r": (float(np.mean(xs)) + cost) if xs and cost is not None else None}
    out["per_symbol"] = {s: {"n": sum(1 for r in rows if r["sym"] == s),
                             "abs": float(np.mean([r["x"] for r in rows if r["sym"] == s])) if any(r["sym"] == s for r in rows) else None}
                         for s in dtr.SYMS}
    out["per_side"] = {nm: {"n": sum(1 for r in rows if (r["side"] > 0) == (nm == "long")),
                            "abs": float(np.mean([r["x"] for r in rows if (r["side"] > 0) == (nm == "long")])) if any((r["side"] > 0) == (nm == "long") for r in rows) else None}
                       for nm in ("long", "short")}
    return out


def detect_all(mkt: Dict[str, gr.Series], families=FAMILIES) -> Tuple[Dict[str, List[dict]], bool]:
    with dtr.five_minute_engine():
        fires = {fam: [f for s in dtr.SYMS for f in dtr.detect(mkt[s])[fam]] for fam in families}
        cut = {fam: int(np.median([f["cutoff"] for f in v])) if v else 0 for fam, v in fires.items()}
        no_look = all([f for f in fires[fam] if f["sym"] == s and f["cutoff"] <= cut[fam]] == dtr.detect(mkt[s], upto=cut[fam])[fam]
                      for fam in fires for s in dtr.SYMS)
    return fires, bool(no_look)


def score_cells(mkt: Dict[str, gr.Series], fires: Dict[str, List[dict]], window: Tuple[datetime, datetime],
                cells: List[Tuple[str, str, float, int]], procs: Optional[int] = None) -> List[Dict[str, Any]]:
    _init(mkt, fires)
    args = [(c, window) for c in cells]
    if procs == 1 or len(args) == 1:
        return [_score_cell(a) for a in args]
    with mp.get_context("fork").Pool(procs or min(len(args), mp.cpu_count()), initializer=_init, initargs=(mkt, fires)) as pool:
        return pool.map(_score_cell, args)


def holm(res: List[Dict[str, Any]], alpha: float = ALPHA) -> None:
    order = sorted(res, key=lambda r: r["abs"].get("p_one_sided", 1.0))
    stop = False
    for i, r in enumerate(order):
        lvl = alpha / (len(res) - i)
        rej = (not stop) and r["abs"].get("p_one_sided", 1.0) <= lvl
        r["holm_level"], r["holm_reject"] = lvl, bool(rej)
        stop = stop or not rej


def select_verdict(r: Dict[str, Any]) -> Tuple[bool, str]:
    a = r["abs"]
    if r["n"] < N_MIN:
        return False, f"n {r['n']} < {N_MIN}"
    if r["median_cost_r"] is None or r["median_cost_r"] > COST_MAX:
        return False, f"median cost {r['median_cost_r']} > {COST_MAX} R"
    if a["mean"] < ABS_SELECT:
        return False, f"abs {a['mean']:+.4f} < +{ABS_SELECT}"
    if not r.get("holm_reject"):
        return False, f"abs {a['mean']:+.4f} but Holm does not reject (p {a['p_one_sided']:.4f} vs {r['holm_level']:.5f})"
    return True, f"abs {a['mean']:+.4f}, Holm rejects at {r['holm_level']:.5f}"


def confirm_cells(root: Path, mkt: Dict[str, gr.Series], fires: Dict[str, List[dict]], passing: List[Tuple[str, str, float, int]],
                  reader: str, ledger: Path, procs: Optional[int] = None) -> Dict[str, Any]:
    """Read B and C for the SELECT-PASS cells only; each window's claim is on disk BEFORE its outcomes are touched."""
    import holdout_lock
    out: Dict[str, Any] = {"read": False, "cells": {}}
    if not passing:
        out["why"] = "no SELECT-PASS cell; the confirm windows were not read"
        return out
    out["read"] = True
    claims = {}
    for name, win in (("B", CONFIRM_B), ("C", CONFIRM_C)):
        claims[name] = holdout_lock.claim_read("DESK-TRIGGER-TABLE", win[0].date().isoformat(), win[1].date().isoformat(), UNIT, reader,
                                               ledger, symbols=list(dtr.SYMS), train_end=TRAIN_END, family="DESK-TRIGGER-TABLE")
    out["claims"] = claims
    res = {name: {r["cell"]: r for r in score_cells(mkt, fires, win, passing, procs)} for name, win in (("B", CONFIRM_B), ("C", CONFIRM_C))}
    for c in passing:
        nm = cell_name(c)
        ok = {w: bool(res[w][nm]["n"] >= N_MIN and res[w][nm]["abs"].get("mean") is not None and res[w][nm]["abs"]["mean"] >= ABS_CONFIRM) for w in res}
        out["cells"][nm] = {"B": res["B"][nm], "C": res["C"][nm], "confirmed": bool(all(ok.values())), "ok": ok}
    return out


def fetch(root: Path) -> None:
    from scripts.research import desk_replay_driver as d7
    days = int((datetime.now(UTC) - FETCH_FROM).days) + 2
    for s in dtr.SYMS:
        d7.fetch_candles(s, "5m", days, root / "candles" / f"{s}_5m.csv")


def run(root: Path, out: Path, reader: str, procs: Optional[int] = None, mkt=None, ledger: Optional[Path] = None) -> Dict[str, Any]:
    mkt = mkt or dtr.load(root)
    fires, no_look = detect_all(mkt)
    res = score_cells(mkt, fires, SELECT, CELLS, procs)
    holm(res)
    for r in res:
        r["select_pass"], r["why"] = select_verdict(r)
    passing = [c for c in CELLS if next(r for r in res if r["cell"] == cell_name(c))["select_pass"]]
    conf = confirm_cells(root, mkt, fires, passing, reader, ledger or (out / "holdout_reads.jsonl"), procs)
    confirmed = [k for k, v in conf["cells"].items() if v["confirmed"]]
    if not no_look or all(r["n"] < N_MIN for r in res):
        final = "INDETERMINATE"
    else:
        final = "PASS" if confirmed else "FAIL"
    za = NormalDist().inv_cdf(1 - ALPHA / M_CELLS) + NormalDist().inv_cdf(0.8)
    return {"rule_id": RULE_ID, "unit": UNIT, "m_cells": M_CELLS, "windows": {"select": [w.isoformat() for w in SELECT],
            "confirm_b": [w.isoformat() for w in CONFIRM_B], "confirm_c": [w.isoformat() for w in CONFIRM_C]},
            "no_lookahead_prefix_identical": no_look, "select_table": {r["cell"]: r for r in res}, "select_pass": [cell_name(c) for c in passing],
            "confirm": conf, "confirmed_cells": confirmed, "final": final, "mde_note_z": za}


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)

    expect("48 registered cells, unique", M_CELLS == 48 and len({cell_name(c) for c in CELLS}) == 48)
    expect("windows disjoint and in time order", SELECT[1] < CONFIRM_B[0] <= CONFIRM_B[1] < CONFIRM_C[0] <= CONFIRM_C[1] < FORWARD[0])
    syms = {s: dtr._synth(s, n=7000, seed=21 + k) for k, s in enumerate(dtr.SYMS)}
    t0 = int(syms[dtr.SYMS[0]].t[0])
    win = (datetime.fromtimestamp(t0 + 300 * 300, UTC), datetime.fromtimestamp(t0 + 300 * 6500, UTC))
    fires, no_look = detect_all(syms, families=("level_break_break",))
    expect("no-lookahead prefix identical on the synthetic walk", no_look)
    cells = [("level_break_break", "fade", 3.0, 48), ("level_break_break", "continuation", 4.0, 96)]
    res = score_cells(syms, fires, win, cells, procs=1)
    expect(f"synthetic walk scores cells (n {[r['n'] for r in res]})", all(r["n"] > 0 and r["median_cost_r"] is not None for r in res))
    expect("gross = abs + median cost", all(abs(r["gross_r"] - (r["abs"]["mean"] + r["median_cost_r"])) < 1e-9 for r in res))
    expect("per-symbol rows cover the six symbols", all(set(r["per_symbol"]) == set(dtr.SYMS) for r in res))
    holm(res, alpha=0.05)
    expect("holm sets level and reject on every cell", all("holm_level" in r and "holm_reject" in r for r in res))
    # a zero-edge synthetic walk must not SELECT-PASS (the bar is +0.10 R absolute AND a Holm rejection)
    for r in res:
        r["select_pass"], r["why"] = select_verdict(r)
    expect("a random walk does not pass SELECT", not any(r["select_pass"] for r in res))
    # the confirm windows are NOT read when nothing passes SELECT
    class _NoLock:                       # holdout_lock must never be touched
        def claim_read(self, *a, **k):
            raise AssertionError("confirm window claimed without a SELECT-PASS cell")
    sys.modules["holdout_lock"], saved = _NoLock(), sys.modules.get("holdout_lock")
    try:
        c = confirm_cells(Path("."), syms, fires, [], "selftest", Path("/dev/null"))
        expect("no confirm read without a SELECT-PASS cell", c["read"] is False and c["cells"] == {})
    finally:
        if saved is not None:
            sys.modules["holdout_lock"] = saved
        else:
            sys.modules.pop("holdout_lock", None)
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("fetch", "run"))
    ap.add_argument("--root")
    ap.add_argument("--out")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--procs", type=int, default=None)
    ap.add_argument("--reader", default="desk_trigger_table")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.mode:
        ap.error("mode or --self-test required")
    root = Path(a.root)
    out = Path(a.out or root / "out")
    out.mkdir(parents=True, exist_ok=True)
    if a.mode == "fetch" or a.fetch:
        fetch(root)
        if a.mode == "fetch":
            return 0
    res = run(root, out, a.reader, a.procs)
    (out / "trigger_table.json").write_text(json.dumps(res, indent=1, default=str))
    final = res["final"]
    best = max(res["select_table"].values(), key=lambda c: (c["abs"].get("mean") if c["abs"].get("mean") is not None else -9))
    vmap = {"PASS": "pass", "FAIL": "fail", "INDETERMINATE": "indeterminate"}
    (out / "verdict.json").write_text(json.dumps({
        "verdict": vmap[final], "read_state": "measured",
        "population": f"desk trigger firings (live detectors) on closed 5m bars, six USDT perps, SELECT {SELECT[0].date()}..{SELECT[1].date()}; "
                      f"{M_CELLS} cells (4 families x 2 rules x SL 3|4 ATR x 48|96|288 bars); best SELECT cell {best['cell']} n={best['n']} "
                      f"abs {best['abs'].get('mean')}",
        "n": best["n"], "measurement": res,
        "note": f"{len(res['select_pass'])} SELECT-PASS cell(s); confirmed {res['confirmed_cells']}; no_lookahead {res['no_lookahead_prefix_identical']}",
        "data_inputs": ["binance_vision 5m klines"]}, indent=2, default=str) + "\n")
    print("final", final, "select_pass", res["select_pass"], "confirmed", res["confirmed_cells"], "no_lookahead", res["no_lookahead_prefix_identical"])
    for k, v in res["select_table"].items():
        print(k, json.dumps({"n": v["n"], "abs": v["abs"].get("mean"), "gross": v["gross_r"], "cost": v["median_cost_r"], "pass": v["select_pass"]}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
