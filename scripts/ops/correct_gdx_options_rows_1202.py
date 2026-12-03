#!/usr/bin/env python3
# wiring: manual-only - a row-specific one-shot (DB-INV2-PNL-NULL-8901) run once by DESK-OPS over the ops-channel exec after the manager's OK; dry-run by default.
"""Correct two alpaca_options_paper journal rows from 2026-12-02 from their VENUE fills (row-specific, one-shot). Row DB-INV2-PNL-NULL-8901.

Same method the manager approved on 2026-11-26 for the SLV pair (operator popup verbatim: "Backfill the P&L (Recommended)", Manager 26a;
scripts/ops/correct_slv_options_rows_1125.py). Run by DESK-OPS ONLY after the manager's OK (Tier 2: a data write).

What happened (alpaca_options_paper order history, read 2026-12-03 via /api/diag/alpaca_order_history):
  * 8852 gdx_pullback_1d (the PARENT row, entry 0.38 = the spread's net debit): a DAY mleg LIMIT entry (limit 0.44) was submitted
    14:53:29Z and FILLED at 16:44:05.42Z (buy GDX261224C00080000 @ 2.95, sell GDX261224C00080500 @ 2.57, net 0.38). The broker-leg
    sweep then read the parent's NESTED LEGS as bracket exit legs and closed 8852 as 'tp' at exit 2.57 (the short leg's ENTRY fill),
    pnl +2.19: a phantom win. The venue positions had no open row, so the reverse reconciler adopted the legs as orphans 8901 / 8902.
  * 8901 GDX261224C00080000 long 1: bought 2.95, sold 2.69 (order sell, filled 16:47:42.010645Z) -> (2.69 - 2.95) x 1 x 100 = -26.00 USD.
  * 8902 GDX261224C00080500 short 1: sold 2.57, bought back 2.92 (order buy, filled 16:46:43.058754Z) -> (2.57 - 2.92) x 1 x 100 = -35.00 USD.
  Spread total -61.00 USD. Both orphans were flattened at market by the exit-coverage resolver, which writes no exit price and no pnl.

What it writes (one transaction, only on --apply; dry-run prints the same plan), 8901 / 8902 only:
  exit_price = the venue exit fill, pnl = the venue figure above (100-share contract multiplier applied here, because
  contract_value_usd_for() returns 1.0 for OCC symbols), pnl_percent, pnl_basis 'venue_fills_net', notes: exit_price_source
  'exchange_fill', pnl_source 'venue_fills', exit_fill {order_id?, filled_at}, options_correction_1202 {at, row, decision}.
It does NOT touch the parent 8852 (its phantom +2.19 is a separate decision, flagged on the row).
Refuses (writes NOTHING) unless every row matches its expected account, symbol, direction, status 'closed', size 1 and entry price, and
pnl is still NULL. A row already carrying options_correction_1202 is skipped (idempotent). Never touches an order, a service, SL/TP or size.

Usage:
  python3 scripts/ops/correct_gdx_options_rows_1202.py --db PATH            # dry-run
  python3 scripts/ops/correct_gdx_options_rows_1202.py --db PATH --apply
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ACCOUNT = "alpaca_options_paper"
MARK = "options_correction_1202"
DECISION = ('Same venue-fill method as the 2026-11-26 operator decision "Backfill the P&L (Recommended)" (Manager 26a); '
            'applied to the 2026-12-02 GDX pair on Manager 12-03c approval (row DB-INV2-PNL-NULL-8901)')
CONTRACT = 100.0
LEGS = {
    8901: {"symbol": "GDX261224C00080000", "direction": "long", "entry": 2.95, "exit": 2.69,
           "filled_at": "2026-12-02T16:47:42.010645Z", "pnl": -26.00},
    8902: {"symbol": "GDX261224C00080500", "direction": "short", "entry": 2.57, "exit": 2.92,
           "filled_at": "2026-12-02T16:46:43.058754Z", "pnl": -35.00},
}


def _notes(raw: Any) -> dict:
    try:
        n = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {"_original_notes": raw}
    return n if isinstance(n, dict) else {"_original_notes": raw}


def leg_pnl(spec: dict, qty: float) -> float:
    sign = 1.0 if spec["direction"] == "long" else -1.0
    return round((spec["exit"] - spec["entry"]) * qty * CONTRACT * sign, 8)


def plan(conn: sqlite3.Connection) -> dict:
    conn.row_factory = sqlite3.Row
    ids = [*LEGS]
    rows = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT id, account_id, symbol, direction, status, entry_price, exit_price, position_size, pnl, exit_reason, notes "
        f"FROM trades WHERE id IN ({','.join('?' * len(ids))})", ids)}
    problems, writes, skipped = [], [], []
    for rid in ids:
        r = rows.get(rid)
        spec = LEGS[rid]
        if r is None:
            problems.append(f"{rid}: row not found")
            continue
        if MARK in _notes(r["notes"]):
            skipped.append(rid)
            continue
        want = {"account_id": ACCOUNT, "symbol": spec["symbol"], "direction": spec["direction"], "status": "closed"}
        bad = {k: r[k] for k, v in want.items() if r[k] != v}
        if bad:
            problems.append(f"{rid}: expected {want}, got {bad}")
        if abs(float(r["position_size"] or 0) - 1.0) > 1e-9:
            problems.append(f"{rid}: position_size {r['position_size']} != 1")
        if r["entry_price"] is None or abs(float(r["entry_price"]) - spec["entry"]) > 1e-9:
            problems.append(f"{rid}: entry_price {r['entry_price']} != {spec['entry']}")
        if r["pnl"] is not None:
            problems.append(f"{rid}: pnl already {r['pnl']} (not NULL)")
        if leg_pnl(spec, 1.0) != spec["pnl"]:
            problems.append(f"{rid}: arithmetic {leg_pnl(spec, 1.0)} != stated {spec['pnl']}")
        writes.append({"id": rid, "kind": "leg", "prior_exit": r["exit_price"], "exit": spec["exit"], "pnl": spec["pnl"],
                       "pnl_percent": round(spec["pnl"] / (spec["entry"] * CONTRACT) * 100.0, 6), "notes": r["notes"]})
    return {"problems": problems, "writes": writes, "skipped": skipped}


def apply(conn: sqlite3.Connection, p: dict, now_iso: str) -> int:
    if p["problems"]:
        raise SystemExit("refusing: " + "; ".join(p["problems"]))
    n = 0
    with conn:
        for w in p["writes"]:
            notes = _notes(w["notes"])
            notes[MARK] = {"at": now_iso, "rows": "DB-INV2-PNL-NULL-8901", "decision": DECISION}
            spec = LEGS[w["id"]]
            notes.update({"exit_price_source": "exchange_fill", "pnl_source": "venue_fills",
                          "exit_fill": {"filled_at": spec["filled_at"]}})
            conn.execute("UPDATE trades SET exit_price = ?, pnl = ?, pnl_percent = ?, pnl_basis = 'venue_fills_net', "
                         "notes = ? WHERE id = ? AND pnl IS NULL",
                         (spec["exit"], spec["pnl"], w["pnl_percent"], json.dumps(notes), w["id"]))
            n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    from src.utils.paths import trade_journal_db_path
    db = a.db or str(trade_journal_db_path())
    if not Path(db).exists():
        print(f"DB not found: {db}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(db)
    try:
        p = plan(conn)
        print(f"[{'APPLY' if a.apply else 'DRY-RUN (no write)'}] db={db}")
        for w in p["writes"]:
            print(f"  {w['id']}: exit_price {w['prior_exit']} -> {w['exit']}; pnl NULL -> {w['pnl']:+.2f} "
                  f"(x{CONTRACT:g} contract); pnl_basis -> venue_fills_net")
        print(f"  skipped (already corrected): {p['skipped']}")
        if p["problems"]:
            print("  REFUSED -- nothing will be written:")
            for x in p["problems"]:
                print(f"    {x}")
            return 1
        if a.apply:
            print(f"  APPLIED: {apply(conn, p, datetime.now(timezone.utc).isoformat())} row(s)")
        elif p["writes"]:
            print("  re-run with --apply to write.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
