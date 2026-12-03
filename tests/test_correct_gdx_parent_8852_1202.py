"""DB-INV2-PNL-NULL-8901: declare row 8852's phantom +2.19 take-profit unmeasured (one-shot, paper)."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_s = importlib.util.spec_from_file_location("cp", ROOT / "scripts/ops/correct_gdx_parent_8852_1202.py")
cp = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cp)

NOTES = {"closed_by": "broker_leg_fill", "pre_label_exit_reason": "exchange_flat_reconciled", "exit_leg_id": "7dfb664c", "broker_leg_read": "filled_leg"}


def _db(tmp_path, **over):
    row = dict(account_id="alpaca_options_paper", symbol="GDX", status="closed", strategy_name="gdx_pullback_1d", entry_price=0.38,
               exit_price=2.57, pnl=2.19, pnl_percent=5.0, pnl_basis="computed_estimate", exit_reason="tp", notes=json.dumps(NOTES))
    row.update(over)
    c = sqlite3.connect(tmp_path / "j.db")
    c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, account_id TEXT, symbol TEXT, status TEXT, strategy_name TEXT, entry_price REAL, "
              "exit_price REAL, pnl REAL, pnl_percent REAL, pnl_basis TEXT, exit_reason TEXT, notes TEXT)")
    c.execute("INSERT INTO trades VALUES (8852,?,?,?,?,?,?,?,?,?,?,?)", tuple(row[k] for k in (
        "account_id", "symbol", "status", "strategy_name", "entry_price", "exit_price", "pnl", "pnl_percent", "pnl_basis", "exit_reason", "notes")))
    c.commit()
    return c


def test_the_marker_is_the_one_inv2_accepts():
    from src.runtime.provenance import UNMEASURED_MARKER
    assert cp.UNMEASURED == UNMEASURED_MARKER


def test_plan_apply_and_idempotence_keep_every_earlier_note_and_the_prior_values(tmp_path):
    c = _db(tmp_path)
    p = cp.plan(c)
    assert p["problems"] == [] and p["write"]["exit_reason"] == "exchange_flat_reconciled"
    assert c.execute("SELECT pnl FROM trades WHERE id=8852").fetchone()[0] == 2.19            # dry-run writes nothing
    assert cp.apply(c, p, "2026-12-03T22:00:00+00:00") == 1
    r = c.execute("SELECT exit_reason, exit_price, pnl, pnl_percent, pnl_basis, notes FROM trades WHERE id=8852").fetchone()
    assert r[:5] == ("exchange_flat_reconciled", None, None, None, None)
    n = json.loads(r[5])
    assert n["pnl_source"] == "unmeasured" and n["unmeasured_reason"] == cp.REASON and n["exit_leg_id"] == "7dfb664c"
    assert n[cp.MARK]["prior_pnl"] == 2.19 and n[cp.MARK]["prior_exit_price"] == 2.57 and n[cp.MARK]["pnl_carried_on"] == [8901, 8902]
    again = cp.plan(c)
    assert again["skipped"] is True and again["write"] is None and cp.apply(c, again, "x") == 0


def test_it_refuses_a_row_that_does_not_match_and_writes_nothing(tmp_path):
    for over in ({"account_id": "other"}, {"pnl": 9.0}, {"exit_reason": "sl"}, {"strategy_name": "x"}, {"exit_price": 2.0}):
        (tmp_path / "j.db").unlink(missing_ok=True)
        c = _db(tmp_path, **over)
        p = cp.plan(c)
        assert p["problems"], over
        try:
            cp.apply(c, p, "x")
        except SystemExit as e:
            assert "refusing" in str(e)
        else:
            raise AssertionError("applied over a mismatch")
        assert c.execute("SELECT exit_reason FROM trades WHERE id=8852").fetchone()[0] == over.get("exit_reason", "tp")
        c.close()
