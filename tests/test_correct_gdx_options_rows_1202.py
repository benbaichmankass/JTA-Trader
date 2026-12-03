"""DB-INV2-PNL-NULL-8901: the one-shot venue-fill correction of the two 2026-12-02 GDX option orphans."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_s = importlib.util.spec_from_file_location("cg", ROOT / "scripts/ops/correct_gdx_options_rows_1202.py")
cg = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cg)


def _db(tmp_path, over=None):
    over = over or {}
    p = tmp_path / "j.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, account_id TEXT, symbol TEXT, direction TEXT, status TEXT, entry_price REAL, "
              "exit_price REAL, position_size REAL, pnl REAL, pnl_percent REAL, pnl_basis TEXT, exit_reason TEXT, notes TEXT)")
    for rid, spec in cg.LEGS.items():
        row = dict(account_id="alpaca_options_paper", symbol=spec["symbol"], direction=spec["direction"], status="closed",
                   entry_price=spec["entry"], position_size=1.0, pnl=None, exit_reason="exit_coverage_no_strategy", notes='{"a": 1}')
        row.update(over.get(rid, {}))
        c.execute("INSERT INTO trades (id, account_id, symbol, direction, status, entry_price, position_size, pnl, exit_reason, notes) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, row["account_id"], row["symbol"], row["direction"], row["status"],
                                                    row["entry_price"], row["position_size"], row["pnl"], row["exit_reason"], row["notes"]))
    c.commit()
    return c


def test_the_venue_arithmetic_matches_the_fills():
    assert {i: cg.leg_pnl(s, 1.0) for i, s in cg.LEGS.items()} == {8901: -26.0, 8902: -35.0}


def test_dry_run_plans_two_writes_and_apply_is_idempotent(tmp_path):
    c = _db(tmp_path)
    p = cg.plan(c)
    assert p["problems"] == [] and [w["id"] for w in p["writes"]] == [8901, 8902]
    assert c.execute("SELECT pnl FROM trades WHERE id=8901").fetchone()[0] is None            # plan writes nothing
    assert cg.apply(c, p, "2026-12-03T22:00:00+00:00") == 2
    r = {i: c.execute("SELECT exit_price, pnl, pnl_basis, notes FROM trades WHERE id=?", (i,)).fetchone() for i in (8901, 8902)}
    assert (r[8901][0], r[8901][1], r[8901][2]) == (2.69, -26.0, "venue_fills_net")
    assert (r[8902][0], r[8902][1]) == (2.92, -35.0)
    n = json.loads(r[8901][3])
    assert n["a"] == 1 and n["pnl_source"] == "venue_fills" and n["exit_price_source"] == "exchange_fill" and cg.MARK in n   # prior notes kept
    again = cg.plan(c)
    assert again["writes"] == [] and again["skipped"] == [8901, 8902]


def test_it_refuses_a_row_that_does_not_match_and_writes_nothing(tmp_path):
    for over in ({8901: {"account_id": "other"}}, {8902: {"pnl": 1.0}}, {8901: {"entry_price": 3.0}}, {8902: {"status": "open"}}):
        c = _db(tmp_path, over)
        p = cg.plan(c)
        assert p["problems"], over
        try:
            cg.apply(c, p, "x")
        except SystemExit as e:
            assert "refusing" in str(e)
        else:
            raise AssertionError("applied over a mismatch")
        assert c.execute("SELECT COUNT(*) FROM trades WHERE id = 8901 AND pnl IS NOT NULL").fetchone()[0] == 0
        c.close()
        (tmp_path / "j.db").unlink()
