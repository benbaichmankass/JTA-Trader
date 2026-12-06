#!/usr/bin/env python3
# wiring: manual-only - the contract + validator of comms/desk/conditional_cells.json (row DESK-SCAN-EDGE-TABLES, EVIDENCE-WAKE); no runtime reads it yet.
"""DESK-CONDITIONAL-CELLS -- the contract of ``comms/desk/conditional_cells.json``: the ONLY setup-conditional evidence the desk may be shown or woken on.

A cell is released here only after a pre-registered, held-out test confirmed it (research unit RQ-20261206-5384-10 / QW1: SELECT-PASS on 2022-01..2024-10 and
CONFIRMED on 2024-11..2025-10 AND 2025-11..2026-09). An EMPTY ``cells`` list is valid and means 'no confirmed setup': every reader must then behave exactly as
it does today (no wake from this file, ``candidate_menu.confirmed_cells`` empty). Nothing in the runtime reads this file yet (the desk_auto_skip read is a
Tier 2 change after QW1's verdict); this module is the contract, the validator and an offline loader, so the format is fixed BEFORE a cell exists.

``python3 scripts/research/desk_conditional_cells.py [--file PATH] [--self-test]`` validates the file and prints a one-line summary. Tier 1, read-only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
DEFAULT_FILE = REPO / "comms/desk/conditional_cells.json"
SCHEMA = "desk_conditional_cells/1"
CELL_RE = re.compile(r"^(atr_burst|momentum_burst|level_break_break|level_break_sweep|breakout|burst|sweep|pullback):(continuation|fade):sl\d+(?:\.\d+)?:h\d+$")
MIN_CONFIRM_WINDOWS = 2


MIN_N = 30   # operator 2026-12-06 (mandate A via manager 06b): was 100; the CI lower bound > 0, held-out windows and net-of-cost provenance are unchanged


def validate(doc: Any) -> List[str]:
    """Every reason the document is not a valid release. [] = valid (an empty ``cells`` list is valid)."""
    if not isinstance(doc, dict):
        return ["document is not a JSON object"]
    out: List[str] = []
    if doc.get("schema") != SCHEMA:
        out.append(f"schema must be {SCHEMA!r}")
    cells = doc.get("cells")
    if not isinstance(cells, list):
        return out + ["cells must be a list (empty = no confirmed setup)"]
    if not cells:
        if doc.get("evidence") is not None:
            out.append("an empty release carries no evidence (evidence must be null)")
        return out
    ev = doc.get("evidence")
    if not isinstance(ev, dict) or not ev.get("unit") or not ev.get("verdict_path"):
        out.append("a non-empty release names its evidence: evidence.unit and evidence.verdict_path")
    if not doc.get("released_at") or not doc.get("released_by"):
        out.append("a non-empty release carries released_at and released_by")
    seen = set()
    for i, c in enumerate(cells):
        w = f"cells[{i}]"
        if not isinstance(c, dict):
            out.append(f"{w}: not an object")
            continue
        name = str(c.get("cell"))
        if not CELL_RE.match(name):
            out.append(f"{w}: cell {name!r} is not family:rule:slK:hH")
        if name in seen:
            out.append(f"{w}: duplicate cell {name}")
        seen.add(name)
        for k in ("expected_net_r",):
            if not isinstance(c.get(k), (int, float)) or isinstance(c.get(k), bool):
                out.append(f"{w}: {k} must be a number (net of the full cost stack, R per firing)")
        ci = c.get("ci95")
        if not (isinstance(ci, list) and len(ci) == 2 and all(isinstance(x, (int, float)) for x in ci) and ci[0] <= ci[1]):
            out.append(f"{w}: ci95 must be [lo, hi]")
        elif isinstance(c.get("expected_net_r"), (int, float)) and ci[0] <= 0:
            out.append(f"{w}: ci95 lower bound {ci[0]} is not above 0: not a released cell")
        if not isinstance(c.get("n"), int) or c["n"] < MIN_N:
            out.append(f"{w}: n must be an integer >= {MIN_N}")
        wc = c.get("windows_confirmed")
        if not (isinstance(wc, list) and len(wc) >= MIN_CONFIRM_WINDOWS):
            out.append(f"{w}: windows_confirmed must name >= {MIN_CONFIRM_WINDOWS} held-out windows")
        if c.get("provenance") != "MEASURED":
            out.append(f"{w}: provenance must be MEASURED (never ESTIMATED or UNVERIFIED)")
        if c.get("universe") is not None and c["universe"] not in ("crypto_5m", "futures_daily", "crypto_1d", "crypto_4h"):
            out.append(f"{w}: universe must be one of crypto_5m, futures_daily, crypto_1d, crypto_4h (the table the cell was confirmed on) or absent")
        syms = c.get("symbols")
        if syms is not None and not (isinstance(syms, list) and syms and all(isinstance(s, str) for s in syms)):
            out.append(f"{w}: symbols must be null (all six perps) or a non-empty list")
    return out


def load(path: Path = DEFAULT_FILE) -> List[Dict[str, Any]]:
    """The released cells ([] when the file is empty, missing or INVALID: a bad file releases nothing, it never half-loads)."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [] if validate(doc) else list(doc["cells"])


def cells_for(cells: List[Dict[str, Any]], family: str, symbol: str) -> List[Dict[str, Any]]:
    """The released cells of one trigger family that apply to a symbol."""
    return [c for c in cells if str(c["cell"]).split(":")[0] == family and (c.get("symbols") is None or symbol in c["symbols"])]


def _self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    good = {"schema": SCHEMA, "released_at": "2026-12-20T00:00:00Z", "released_by": "manager", "evidence": {"unit": "RQ-20261206-5384-10", "verdict_path": "research/results/x.jsonl"},
            "cells": [{"cell": "level_break_break:fade:sl4:h96", "symbols": None, "expected_net_r": 0.12, "n": 400, "ci95": [0.03, 0.2],
                       "windows_confirmed": ["2024-11-01..2025-10-25", "2025-11-01..2026-09-15"], "provenance": "MEASURED"}]}
    expect("the committed file is a valid EMPTY release", validate(json.loads(DEFAULT_FILE.read_text())) == [] and load() == [])
    expect("a fully evidenced release is valid", validate(good) == [])
    for label, mut in (("a cell with a CI that includes 0", lambda d: d["cells"][0].update(ci95=[-0.01, 0.2])),
                       ("a cell confirmed on one window", lambda d: d["cells"][0].update(windows_confirmed=["a"])),
                       ("an ESTIMATED cell", lambda d: d["cells"][0].update(provenance="ESTIMATED")),
                       ("a cell with n < 30", lambda d: d["cells"][0].update(n=20)),
                       ("a release with no evidence unit", lambda d: d.update(evidence=None)),
                       ("a bad cell name", lambda d: d["cells"][0].update(cell="whatever"))):
        d = json.loads(json.dumps(good))
        mut(d)
        expect(f"refused: {label}", bool(validate(d)))
    setup = json.loads(json.dumps(good))
    setup["cells"][0].update(cell="breakout:continuation:sl1.5:h3", universe="futures_daily", symbols=["MES", "MNQ"], n=45)
    expect("a setup-family cell on the futures daily table (n 45 >= the floor of 30) is a valid release", validate(setup) == [])
    setup["cells"][0]["universe"] = "elsewhere"
    expect("refused: a cell naming an unknown universe", bool(validate(setup)))
    expect("an empty release that claims evidence is refused", bool(validate({"schema": SCHEMA, "cells": [], "evidence": {"unit": "x"}})))
    expect("cells_for filters by family and symbol", len(cells_for(good["cells"], "level_break_break", "ETHUSDT")) == 1 and not cells_for(good["cells"], "atr_burst", "ETHUSDT"))
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 1 if fails else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", default=str(DEFAULT_FILE))
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    doc = json.loads(Path(a.file).read_text())
    problems = validate(doc)
    print(f"{a.file}: {'INVALID' if problems else 'valid'}; {len(doc.get('cells') or [])} released cell(s)")
    for p in problems:
        print("  -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
