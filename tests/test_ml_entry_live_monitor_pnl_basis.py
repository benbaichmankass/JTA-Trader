"""ml_entry live monitor must read ``pnl_basis`` (and ``setup_type``): a venue-NET pnl must not have its costs subtracted twice (2026-12-03)."""
from __future__ import annotations

import sqlite3

from src.runtime import ml_entry_live_monitor as MON
from src.runtime.net_r_label import net_r_for_trade


def _db(tmp_path, with_basis: bool = True):
    p = tmp_path / "j.db"
    c = sqlite3.connect(p)
    extra = ", pnl_basis TEXT, setup_type TEXT" if with_basis else ""
    c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, account_id TEXT, strategy_name TEXT, exit_reason TEXT, entry_price REAL, "
              "stop_loss REAL, position_size REAL, pnl REAL, fee_taker_usd REAL, fee_maker_usd REAL, funding_paid_usd REAL, cost_source TEXT, "
              f"is_backtest INTEGER, status TEXT{extra})")
    rows = [
        # venue-NET pnl: costs already inside it. risk = |100-98| * 10 = 20 USD; pnl -20 -> net R -1.0 exactly
        (1, "acct", "ml_entry", "sl", 100.0, 98.0, 10.0, -20.0, 1.0, 0.0, 0.0, "broker", 0, "closed", "venue_net", "ml_entry"),
        # a partial-close child row of the same decision: must not be counted as a second R
        (2, "acct", "ml_entry", "tp", 100.0, 98.0, 10.0, 10.0, 0.0, 0.0, 0.0, "broker", 0, "closed", "venue_net", "partial_close"),
    ]
    for r in rows:
        if with_basis:
            c.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
        else:
            c.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r[:14])
    c.commit()
    c.close()
    return str(p)


def test_monitor_reads_pnl_basis_so_venue_net_costs_are_not_double_counted(tmp_path):
    rows = MON._read_rows(_db(tmp_path))
    assert {"pnl_basis", "setup_type"} <= set(rows[0])
    out = MON.assess(rows)["acct"]
    assert out["closed_rows"] == 1 and out["n"] == 1          # the partial_close child is dropped by _is_entry
    assert abs(out["mean"] - (-1.0)) < 1e-9                    # NOT -1.05 (the fee of 1.0 USD counted a second time)
    assert abs(net_r_for_trade(rows[0])["net_R"] - (-1.0)) < 1e-9


def test_monitor_still_reads_a_journal_without_the_migrated_columns(tmp_path):
    rows = MON._read_rows(_db(tmp_path, with_basis=False))
    assert len(rows) == 2 and "pnl_basis" not in rows[0]       # no crash; falls back to gross-minus-costs as before
