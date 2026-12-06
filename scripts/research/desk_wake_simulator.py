#!/usr/bin/env python3
# wiring: manual-only - offline MEASUREMENT of how often a candidate cell set would wake the desk (row DESK-SCAN-EDGE-TABLES, EVIDENCE-WAKE); no schedule consumes it.
"""DESK-WAKE-SIMULATOR -- how many desk wakes per day would a set of CONFIRMED trigger cells produce, and what did those wakes realise?

The VM wake path (``desk_event_trigger`` -> ``desk_auto_skip``) wakes a desk session only when a candidate's expected net R is above ``theta_net_r`` (config
``wake_score``). Today the candidates are priced from UNCONDITIONAL base rates, so almost nothing clears theta. The plan (the operator's goal 2026-12-06) is to
score candidates against setup-conditional cells that cleared a held-out test (``comms/desk/conditional_cells.json``, contract in ``desk_conditional_cells.py``).
Before anyone wires that into the runtime this tool MEASURES it offline, on candles, with the same detectors and the same certified bracket engine as
``desk_trigger_replay`` / ``desk_trigger_geometry``:

  for each released cell (family:rule:slK:hH, expected_net_r) and each of its trigger firings in the window: it WAKES iff expected_net_r > theta; the realised net R of
  the firing is the engine's own net-of-cost bracket outcome; wakes of several cells on the same symbol and 5m bar count once.

Reported: days, wakes per day (mean, p50, p95, max), per cell the firings / wakes / mean realised net R / hit rate and ``calibration_gap_r`` = realised - expected, an
ESTIMATED desk cost per day (wakes x the measured $0.30-0.45 per working wake, SKILL section 6b), and ``read_state``. An EMPTY cell set reads ``no_cells`` with zero wakes
(never an error, never a guess). ``--preview-cells FILE`` takes cells from a QW1 ``trigger_table.json`` SELECT table (cells with absolute mean above ``--preview-min-abs``)
as a DRY RUN: those are NOT confirmed and the output says ``preview: true``. Tier 1, read-only, writes only --out.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops", REPO / "scripts" / "ci", REPO / "scripts" / "research", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import desk_conditional_cells as dcc  # noqa: E402
import desk_gen_replay_driver as gr  # noqa: E402
import desk_trigger_geometry as dtg  # noqa: E402
import desk_trigger_replay as dtr  # noqa: E402

COST_PER_WAKE_USD = (0.30, 0.45)          # MEASURED 2026-10-26 (SKILL section 6b, n = 4 working wakes, Sonnet); an ESTIMATE when applied to a rate
DAY = 86400


def parse_cell(name: str) -> Tuple[str, str, float, int]:
    fam, rule, sl, h = name.split(":")
    return fam, rule, float(sl[2:]), int(h[1:])


def simulate(mkt: Dict[str, gr.Series], cells: List[Dict[str, Any]], window: Tuple[datetime, datetime], theta: float = 0.0) -> Dict[str, Any]:
    """Pure: wakes and realised outcomes of ``cells`` over ``window`` on ``mkt``."""
    lo, hi = gr._epoch(window[0]), gr._epoch(window[1])
    days = max((hi - lo) / DAY, 1e-9)
    out: Dict[str, Any] = {"window": [w.isoformat() for w in window], "days": round(days, 2), "theta_net_r": theta, "n_cells": len(cells)}
    if not cells:
        return {**out, "read_state": "no_cells", "wakes": 0, "wakes_per_day": {"mean": 0.0, "p50": 0, "p95": 0, "max": 0}, "cells": {},
                "note": "an empty cell set wakes nothing: the runtime behaviour is unchanged"}
    with dtr.five_minute_engine():
        fires = {fam: [f for s in dtr.SYMS for f in dtr.detect(mkt[s])[fam]] for fam in {parse_cell(c["cell"])[0] for c in cells}}
        wake_keys: Dict[Tuple[str, int], float] = {}
        per_cell: Dict[str, Any] = {}
        for c in cells:
            fam, rule, k, h = parse_cell(c["cell"])
            dtg.set_geometry(k, h)
            side_of = dtr.rule_fn(rule)
            exp = float(c["expected_net_r"])
            xs: List[float] = []
            n_fire = 0
            for f in sorted(fires[fam], key=lambda f: (f["sym"], f["cutoff"])):
                if not (lo <= f["cutoff"] < hi) or (c.get("symbols") is not None and f["sym"] not in c["symbols"]):
                    continue
                n_fire += 1
                if not exp > theta:
                    continue
                ser = mkt[f["sym"]]
                x = dtr.slot(ser, f["j"], float(side_of(f, ser, f["j"])))
                if x is None:
                    continue
                xs.append(float(x))
                wake_keys.setdefault((f["sym"], f["cutoff"]), float(x))
            per_cell[c["cell"]] = {"expected_net_r": exp, "firings": n_fire, "wakes": len(xs),
                                   "mean_realised_net_r": round(float(np.mean(xs)), 4) if xs else None,
                                   "hit_rate": round(float(np.mean([x > 0 for x in xs])), 4) if xs else None,
                                   "calibration_gap_r": round(float(np.mean(xs)) - exp, 4) if xs else None}
    by_day = Counter(int((cut - lo) // DAY) for (_s, cut) in wake_keys)
    series = [by_day.get(d, 0) for d in range(int(days))]
    pc = lambda q: int(np.percentile(series, q)) if series else 0  # noqa: E731
    lo_c, hi_c = COST_PER_WAKE_USD
    mean = float(np.mean(series)) if series else 0.0
    return {**out, "read_state": "measured", "wakes": len(wake_keys), "deduped_across_cells": sum(v["wakes"] for v in per_cell.values()) - len(wake_keys),
            "wakes_per_day": {"mean": round(mean, 2), "p50": pc(50), "p95": pc(95), "max": max(series) if series else 0},
            "est_cost_usd_per_day": [round(mean * lo_c, 2), round(mean * hi_c, 2)],
            "mean_realised_net_r_per_wake": round(float(np.mean(list(wake_keys.values()))), 4) if wake_keys else None,
            "cells": per_cell, "cost_basis": "ESTIMATE: wakes/day x the measured $0.30-0.45 per working wake (SKILL section 6b, 2026-10-26, n=4)"}


def cells_from_table(path: Path, min_abs: float) -> List[Dict[str, Any]]:
    """PREVIEW ONLY: cells of a QW1 trigger_table.json SELECT table whose absolute mean is >= min_abs. NOT confirmed."""
    t = json.loads(Path(path).read_text())["select_table"]
    return [{"cell": k, "symbols": None, "expected_net_r": v["abs"]["mean"]} for k, v in t.items() if (v["abs"].get("mean") or -9) >= min_abs]


def _self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    syms = {s: dtr._synth(s, n=7000, seed=31 + k) for k, s in enumerate(dtr.SYMS)}
    t0 = int(syms[dtr.SYMS[0]].t[0])
    win = (datetime.fromtimestamp(t0 + 300 * 300, timezone.utc), datetime.fromtimestamp(t0 + 300 * 6500, timezone.utc))
    r0 = simulate(syms, [], win)
    expect("an empty cell set wakes nothing (no_cells, not an error)", r0["read_state"] == "no_cells" and r0["wakes"] == 0)
    cells = [{"cell": "level_break_break:fade:sl3:h48", "symbols": None, "expected_net_r": 0.1},
             {"cell": "level_break_break:continuation:sl3:h48", "symbols": None, "expected_net_r": 0.1}]
    r = simulate(syms, cells, win)
    expect(f"cells with expected > theta wake (wakes {r['wakes']})", r["read_state"] == "measured" and r["wakes"] > 0)
    expect("wakes of two cells on the same symbol and bar count once", r["deduped_across_cells"] > 0 and r["wakes"] <= sum(v["firings"] for v in r["cells"].values()))
    r_hi = simulate(syms, [{"cell": "level_break_break:fade:sl3:h48", "symbols": None, "expected_net_r": -0.2}], win)
    expect("a cell whose expected net R is not above theta wakes nothing but still counts its firings", r_hi["wakes"] == 0 and next(iter(r_hi["cells"].values()))["firings"] > 0)
    r_sym = simulate(syms, [{"cell": "level_break_break:fade:sl3:h48", "symbols": [dtr.SYMS[0]], "expected_net_r": 0.1}], win)
    expect("a cell restricted to one symbol fires on that symbol only", next(iter(r_sym["cells"].values()))["firings"] < next(iter(r["cells"].values()))["firings"])
    expect("calibration gap = realised - expected", all(abs(v["calibration_gap_r"] - (v["mean_realised_net_r"] - v["expected_net_r"])) < 1e-3 for v in r["cells"].values() if v["wakes"]))
    expect("the committed cell file loads as no cells", dcc.load() == [])
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 1 if fails else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="candle root as written by desk_trigger_geometry/desk_trigger_table fetch (<root>/candles/<SYM>_5m.csv)")
    ap.add_argument("--cells", default=str(dcc.DEFAULT_FILE))
    ap.add_argument("--preview-cells", help="a QW1 trigger_table.json: DRY RUN on its SELECT cells (NOT confirmed)")
    ap.add_argument("--preview-min-abs", type=float, default=0.10)
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--theta", type=float, default=0.0, help="config/desk_triggers.yaml wake_score.theta_net_r (default 0.0)")
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if not a.root:
        ap.error("--root (or --self-test) required")
    mkt = dtr.load(Path(a.root))
    t_lo = min(float(s.t[0]) for s in mkt.values())
    t_hi = max(float(s.t[-1]) for s in mkt.values())
    start = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc) if a.start else datetime.fromtimestamp(max(t_lo, t_hi - 90 * DAY), timezone.utc)
    end = datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc) if a.end else datetime.fromtimestamp(t_hi, timezone.utc)
    cells = cells_from_table(Path(a.preview_cells), a.preview_min_abs) if a.preview_cells else dcc.load(Path(a.cells))
    res = {**simulate(mkt, cells, (start, end), a.theta), "preview": bool(a.preview_cells)}
    txt = json.dumps(res, indent=1)
    print(txt)
    if a.out:
        Path(a.out).write_text(txt + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
