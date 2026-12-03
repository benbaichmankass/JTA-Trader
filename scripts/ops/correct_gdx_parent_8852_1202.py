#!/usr/bin/env python3
# wiring: manual-only - a row-specific one-shot (DB-INV2-PNL-NULL-8901) run once by DESK-OPS over the ops-channel exec after the manager's OK; dry-run by default.
"""Declare the phantom +2.19 take-profit on alpaca_options_paper row 8852 UNMEASURED (row-specific, one-shot). Row DB-INV2-PNL-NULL-8901.

Manager 12-03d approved this on 2026-12-03 (Tier 2, paper, data-backed), following the 2026-11-26 precedent for the SLV parent 8569
(scripts/ops/correct_slv_options_rows_1125.py): the parent's own P&L is declared unmeasured and carried on its legs.

What happened: 8852 (gdx_pullback_1d, entry 0.38 = the debit spread's net price) was closed 'tp' at exit 2.57 with pnl +2.19 because
_sweep_alpaca_close_from_broker_leg read the short leg of ITS OWN mleg entry fill as a take-profit fill (closed_by 'broker_leg_fill',
exit_leg_id = that entry leg). No take-profit ever filled. The real P&L of the position is on the flattened legs 8901 / 8902 (-26.00 and
-35.00 USD, scripts/ops/correct_gdx_options_rows_1202.py), so +2.19 double-counts a fiction.

What it writes (one transaction, only on --apply; dry-run prints the same plan), row 8852 only:
  exit_reason  'tp' -> the detector's own label kept in notes.pre_label_exit_reason ('exchange_flat_reconciled')
  exit_price / pnl / pnl_percent / pnl_basis -> NULL
  notes: pnl_source 'unmeasured' (src/runtime/provenance.UNMEASURED_MARKER, the declaration INV-2 accepts), unmeasured_reason
         'phantom_tp_from_mleg_entry_leg_fill', options_correction_1202_parent {at, prior_exit_reason, prior_exit_price, prior_pnl,
         pnl_carried_on [8901, 8902]}; every earlier note key is kept, so it is reversible.
Refuses (writes NOTHING) unless the row matches account alpaca_options_paper, symbol GDX, status closed, strategy gdx_pullback_1d,
entry 0.38, exit_reason 'tp', exit_price 2.57 and pnl 2.19. A row already carrying the marker is skipped (idempotent). Never touches an
order, a service, SL/TP or size.

Usage:
  python3 scripts/ops/correct_gdx_parent_8852_1202.py --db PATH            # dry-run
  python3 scripts/ops/correct_gdx_parent_8852_1202.py --db PATH --apply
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

ROW = 8852
ACCOUNT = "alpaca_options_paper"
MARK = "options_correction_1202_parent"
UNMEASURED = "unmeasured"           # == src.runtime.provenance.UNMEASURED_MARKER (asserted in the test)
REASON = "phantom_tp_from_mleg_entry_leg_fill"
CARRIED_ON = [8901, 8902]
EXPECT = {"account_id": ACCOUNT, "symbol": "GDX", "status": "closed", "strategy_name": "gdx_pullback_1d", "exit_reason": "tp"}


def _notes(raw: Any) -> dict:
    try:
        n = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {"_original_notes": raw}
    return n if isinstance(n, dict) else {"_original_notes": raw}


def plan(conn: sqlite3.Connection) -> dict:
    conn.row_factory = sqlite3.Row
    r = conn.execute("SELECT id, account_id, symbol, status, strategy_name, entry_price, exit_price, pnl, exit_reason, notes "
                     "FROM trades WHERE id = ?", (ROW,)).fetchone()
    if r is None:
        return {"problems": [f"{ROW}: row not found"], "write": None, "skipped": False}
    r = dict(r)
    n = _notes(r["notes"])
    if MARK in n:
        return {"problems": [], "write": None, "skipped": True}
    problems = [f"{ROW}: {k} {r[k]!r} != {v!r}" for k, v in EXPECT.items() if r[k] != v]
    for k, v in (("entry_price", 0.38), ("exit_price", 2.57), ("pnl", 2.19)):
        if r[k] is None or abs(float(r[k]) - v) > 1e-9:
            problems.append(f"{ROW}: {k} {r[k]!r} != {v}")
    restored = n.get("pre_label_exit_reason") or "exchange_flat_reconciled"
    return {"problems": problems, "skipped": False,
            "write": {"prior_exit_reason": r["exit_reason"], "prior_exit_price": r["exit_price"], "prior_pnl": r["pnl"],
                      "exit_reason": restored, "notes": r["notes"]}}


def apply(conn: sqlite3.Connection, p: dict, now_iso: str) -> int:
    if p["problems"]:
        raise SystemExit("refusing: " + "; ".join(p["problems"]))
    w = p["write"]
    if w is None:
        return 0
    notes = _notes(w["notes"])
    notes.update({"pnl_source": UNMEASURED, "unmeasured_reason": REASON,
                  MARK: {"at": now_iso, "row": "DB-INV2-PNL-NULL-8901", "prior_exit_reason": w["prior_exit_reason"],
                         "prior_exit_price": w["prior_exit_price"], "prior_pnl": w["prior_pnl"], "pnl_carried_on": CARRIED_ON}})
    with conn:
        cur = conn.execute("UPDATE trades SET exit_reason = ?, exit_price = NULL, pnl = NULL, pnl_percent = NULL, pnl_basis = NULL, "
                           "notes = ? WHERE id = ? AND exit_reason = 'tp' AND pnl IS NOT NULL",
                           (w["exit_reason"], json.dumps(notes), ROW))
    return cur.rowcount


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
        if p["skipped"]:
            print(f"  {ROW}: already corrected (skipped)")
        elif p["write"]:
            w = p["write"]
            print(f"  {ROW}: exit_reason {w['prior_exit_reason']} -> {w['exit_reason']}; exit_price {w['prior_exit_price']} -> NULL; "
                  f"pnl {w['prior_pnl']} -> NULL; notes.pnl_source -> unmeasured (P&L carried on {CARRIED_ON})")
        if p["problems"]:
            print("  REFUSED -- nothing will be written:")
            for x in p["problems"]:
                print(f"    {x}")
            return 1
        if a.apply:
            print(f"  APPLIED: {apply(conn, p, datetime.now(timezone.utc).isoformat())} row(s)")
        elif p["write"]:
            print("  re-run with --apply to write.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
