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


def _rows(n, r):
    # n venue-NET closes each at net R = r (risk 20 USD = |100-98| * 10)
    return [{"id": i, "account_id": "acct", "strategy_name": "ml_entry", "setup_type": "ml_entry", "exit_reason": "sl", "entry_price": 100.0,
             "stop_loss": 98.0, "position_size": 10.0, "pnl": 20.0 * r, "pnl_basis": "venue_net", "fee_taker_usd": 1.0, "fee_maker_usd": 0.0,
             "funding_paid_usd": 0.0, "cost_source": "broker"} for i in range(n)]


def test_tick_records_current_every_time_and_restates_a_pre_fix_checkpoint_without_alerting(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(MON, "_state_path", lambda: tmp_path / "state.json")
    sent = []
    monkeypatch.setattr(MON, "_send_alert", lambda m: sent.append(m))
    old = {"acct": {"state": "evaluated", "n": 100, "evaluated": {"n": 100, "mean": -0.409, "sd": 1.1, "se": 0.11, "checkpoint": 100,
                                                                    "flags": ["ENTRY_LIVE_NEGATIVE"], "at": "2026-12-03T09:37:00+00:00"}}}
    (tmp_path / "state.json").write_text(json.dumps(old))
    out = MON.run_ml_entry_live_monitor(rows=_rows(100, -0.30), force=True)
    st = json.loads((tmp_path / "state.json").read_text())["acct"]
    assert out["checked"] and sent == []                                   # a restatement of an existing checkpoint is not a new alert
    assert abs(st["current"]["mean"] - (-0.30)) < 1e-9 and st["current"]["basis"] == MON.READ_BASIS
    ev = st["evaluated"]
    assert ev["basis"] == MON.READ_BASIS and abs(ev["mean"] - (-0.30)) < 1e-9 and ev["pre_fix"]["mean"] == -0.409 and ev["at"] == "2026-12-03T09:37:00+00:00"
    MON.run_ml_entry_live_monitor(rows=_rows(100, -0.30), force=True)       # idempotent: a restated checkpoint is not restated again
    assert "pre_fix" in json.loads((tmp_path / "state.json").read_text())["acct"]["evaluated"]
