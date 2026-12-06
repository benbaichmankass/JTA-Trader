#!/usr/bin/env python3
# wiring: manual-only - read-only audit run by hand (row DESK-SCAN-EDGE-TABLES QW3); no schedule consumes it.
"""DESK-DECISION-COVERAGE -- QW3 of row DESK-SCAN-EDGE-TABLES: which of the desk's labelled decisions could a trigger-conditional table price?

Reads ``comms/desk/decisions.jsonl`` only. For each decision: the trigger kind (``trigger_event``), the symbol (the first non-null alternative
symbol, else the first ``<SYM>USDT`` token of the rationale), what the alternatives were priced from (``source``), and the rationale theme
(keyword match, a CLASSIFICATION of text, not a measurement of the reason). A decision is COVERABLE by a QW1 cell iff its trigger kind maps to a
QW1 family (liquidity_sweep -> level_break_sweep, level_break -> level_break_break, atr_burst, momentum_burst) AND its symbol is one of the six
USDT perps QW1 reads. bar_close / near_signal / calendar_class / brief_condition have no QW1 family (near_signal and calendar are not
reconstructable point-in-time). Population and denominators are printed. Tier 1, read-only; writes nothing unless --out is given.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
SYMS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "AVAXUSDT")
FAMILY = {"liquidity_sweep": "level_break_sweep", "level_break": "level_break_break", "atr_burst": "atr_burst", "momentum_burst": "momentum_burst"}
THEMES = (("negative_net_of_cost", r"negative net|net of cost|net-of-cost|costs? (?:eat|exceed)|after cost"),
          ("prior_not_counted", r"prior(?: is| not| does)|geometry prior|not counted|not EV"),
          ("symbol_already_held", r"already held|already hold|holds? the|management only|one position per symbol"))


def symbol_of(d: Dict[str, Any]) -> Optional[str]:
    for a in d.get("alternatives") or []:
        if a.get("symbol"):
            return str(a["symbol"])
    m = re.search(r"\b([A-Z0-9]{2,10}USDT)\b", str(d.get("rationale") or ""))
    return m.group(1) if m else None


def audit(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"population": f"{len(rows)} decisions in comms/desk/decisions.jsonl", "n": len(rows)}
    kinds = collections.Counter(str(r.get("trigger_event")) for r in rows)
    out["by_trigger_kind"] = dict(kinds.most_common())
    cov = collections.Counter()
    themes = collections.Counter()
    cov_themes = collections.Counter()
    srcs = collections.Counter()
    sym_missing = 0
    for r in rows:
        kind, sym = str(r.get("trigger_event")), symbol_of(r)
        if sym is None:
            sym_missing += 1
        fam = FAMILY.get(kind)
        coverable = bool(fam and sym in SYMS)
        cov["coverable" if coverable else ("no_qw1_family" if not fam else "symbol_not_in_six_or_unknown")] += 1
        for a in r.get("alternatives") or []:
            srcs[str(a.get("source"))] += 1
        text = str(r.get("rationale") or "")
        hit = [nm for nm, rx in THEMES if re.search(rx, text, re.I)]
        for nm in hit:
            themes[nm] += 1
            if coverable:
                cov_themes[nm] += 1
    out["coverage"] = dict(cov)
    out["coverable_share"] = round(cov["coverable"] / len(rows), 4) if rows else None
    out["alternatives_source"] = dict(srcs)
    out["themes_all"] = dict(themes)
    out["themes_among_coverable"] = dict(cov_themes)
    out["symbol_unresolved"] = sym_missing
    out["action_among_coverable"] = dict(collections.Counter(str(r.get("action")) for r in rows
                                                              if FAMILY.get(str(r.get("trigger_event"))) and symbol_of(r) in SYMS))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--decisions", default=str(REPO / "comms/desk/decisions.jsonl"))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    rows = [json.loads(ln) for ln in Path(a.decisions).read_text().splitlines() if ln.strip()]
    res = audit(rows)
    txt = json.dumps(res, indent=1)
    print(txt)
    if a.out:
        Path(a.out).write_text(txt + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
