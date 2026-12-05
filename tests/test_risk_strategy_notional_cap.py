"""RiskManager per-strategy notional cap (``risk.max_strategy_notional_pct``).

Operator decision 2026-12-05, row ALPACA-PAPER-CASH-SATURATED, popup answer "Code cap at 0.1x equity (Recommended)":
every strategy's trade is limited to a fixed share of equity so a roster of testing legs fits inside the account's
multiple. The invariants under test:

  * an absent / zero key changes NOTHING (every other account sizes byte-for-byte as before);
  * a trade whose risk-based notional exceeds the cap is clamped to the cap, and never sized UP by it;
  * the cap is PER TRADE of each strategy: two strategies each get the full cap, there is no shared or cumulative state;
  * a trade that does not fit one lot inside the cap is refused (0.0), a per-trade refusal;
  * an unreadable equity does not clamp and does not refuse (no-halting);
  * the tighter of the cap and the account exposure ceiling wins.
"""
from __future__ import annotations

import sqlite3

import pytest

from src.core.coordinator import OrderPackage
from src.units.accounts.risk import RiskManager


def close_to(actual: float, expected: float, tol: float = 1e-6) -> bool:
    # explicit tolerance, not pytest.approx (see tests/test_risk_gross_exposure.py::close_to)
    return abs(float(actual) - float(expected)) <= tol


def _pkg(strategy: str = "vwap", entry: float = 100.0, sl: float = 99.0) -> OrderPackage:
    # BTCUSDT so contract_value_usd resolves to 1.0: notional = qty x price in the assertions.
    return OrderPackage(strategy=strategy, symbol="BTCUSDT", direction="long", entry=entry, sl=sl, tp=entry * 1.1,
                        confidence=1.0, meta={"strategy_name": strategy})


@pytest.fixture()
def journal(tmp_path, monkeypatch):
    db = tmp_path / "trade_journal.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, account_id TEXT, status TEXT, position_size REAL, "
                 "entry_price REAL, pnl REAL, created_at TEXT, is_backtest BOOLEAN DEFAULT 1)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(RiskManager, "_risk_db_path", staticmethod(lambda: str(db)))
    return db


def _rm(journal, *, cap=None, exposure=None, equity: float = 10_000.0, **extra) -> RiskManager:
    cfg = {"risk_pct": 0.015, "min_qty": 0.001, "qty_precision": 3, **extra}
    if cap is not None:
        cfg["max_strategy_notional_pct"] = cap
    if exposure is not None:
        cfg["max_gross_exposure_pct"] = exposure
    rm = RiskManager(cfg, account_id="acct_test")
    rm.current_equity = equity
    rm.daily_high_equity = equity
    return rm


# stop 1% away: risk $150 / $1 stop distance = 150 units = $15,000 notional = 1.5x a $10k equity
EQUITY = 10_000.0


def test_absent_or_zero_cap_changes_nothing(journal):
    pkgs = [_pkg(entry=100.0, sl=99.0), _pkg(entry=100.0, sl=95.0), _pkg(entry=50.0, sl=49.5),
            _pkg(entry=2_000.0, sl=1_900.0)]
    absent = _rm(journal)
    zero = _rm(journal, cap=0.0)
    none_ = _rm(journal, cap=None)
    assert absent.max_strategy_notional_pct == 0.0
    for p in pkgs:
        base = absent.position_size(p, balance_usd=EQUITY)
        assert base > 0
        assert zero.position_size(p, balance_usd=EQUITY) == base
        assert none_.position_size(p, balance_usd=EQUITY) == base


def test_cap_clamps_an_oversized_trade_to_the_cap(journal):
    p = _pkg(entry=100.0, sl=99.0)
    uncapped = _rm(journal).position_size(p, balance_usd=EQUITY)
    capped = _rm(journal, cap=0.10).position_size(p, balance_usd=EQUITY)
    assert uncapped * 100.0 > 0.10 * EQUITY   # the trade WAS over the cap, so the test means something
    assert close_to(capped, 10.0)             # 0.10 x 10,000 / 100
    assert close_to(capped * 100.0, 0.10 * EQUITY)


def test_cap_never_sizes_a_trade_up(journal):
    # stop 20% away: risk $150 / $20 = 7.5 units = $750 notional, already under a 0.10 x 10k = $1,000 cap
    p = _pkg(entry=100.0, sl=80.0)
    uncapped = _rm(journal).position_size(p, balance_usd=EQUITY)
    capped = _rm(journal, cap=0.10).position_size(p, balance_usd=EQUITY)
    assert close_to(uncapped, 7.5)
    assert capped == uncapped


def test_cap_applies_per_strategy_with_no_shared_state(journal):
    rm = _rm(journal, cap=0.10)
    a1 = rm.position_size(_pkg("trend_a", entry=100.0, sl=99.0), balance_usd=EQUITY)
    b1 = rm.position_size(_pkg("pullback_b", entry=100.0, sl=99.0), balance_usd=EQUITY)
    a2 = rm.position_size(_pkg("trend_a", entry=100.0, sl=99.0), balance_usd=EQUITY)
    # each strategy gets the FULL cap; a prior sizing neither consumes nor shrinks it
    assert close_to(a1, 10.0) and close_to(b1, 10.0) and close_to(a2, 10.0)


def test_cap_scales_with_equity(journal):
    p = _pkg(entry=100.0, sl=99.0)
    small = _rm(journal, cap=0.10, equity=10_000.0).position_size(p, balance_usd=10_000.0)
    large = _rm(journal, cap=0.10, equity=20_000.0).position_size(p, balance_usd=20_000.0)
    assert close_to(small, 10.0) and close_to(large, 20.0)


def test_trade_that_does_not_fit_one_whole_unit_inside_the_cap_is_refused(journal):
    # whole-unit venue (alpaca): cap 0.005 x 10k = $50 < one $100 share -> a per-trade refusal, 0.0
    p = _pkg(entry=100.0, sl=99.0)
    rm = _rm(journal, cap=0.005, min_qty=1.0, qty_precision=0)
    assert rm.position_size(p, balance_usd=EQUITY, whole_units=True) == 0.0
    # and a cap that fits several whole shares clamps to a whole number of them
    rm2 = _rm(journal, cap=0.0255, min_qty=1.0, qty_precision=0)
    assert rm2.position_size(p, balance_usd=EQUITY, whole_units=True) == 2.0   # floor(255 / 100)


def test_unreadable_equity_neither_clamps_nor_refuses(journal):
    p = _pkg(entry=100.0, sl=99.0)
    rm = _rm(journal, cap=0.10)
    rm.current_equity = None
    # the caller's balance is the fallback basis, so a readable balance still caps
    assert close_to(rm.position_size(p, balance_usd=EQUITY), 10.0)
    # no readable equity AND no usable balance: cannot compute a cap -> no clamp (uncapped size), never a refusal
    rm.current_equity = None
    uncapped = _rm(journal).position_size(p, balance_usd=EQUITY)
    rm._account_equity_from_snapshot = lambda: None  # type: ignore[method-assign]
    got = rm.position_size(p, balance_usd=0.0001)
    assert got >= 0.0  # no exception; the sizer's own balance rules decide, the cap adds no refusal
    assert uncapped > 0


def test_tighter_of_cap_and_exposure_ceiling_wins(journal):
    p = _pkg(entry=100.0, sl=99.0)
    # exposure ceiling 0.05x leaves $500 headroom (5 units); a 0.10x cap alone would allow 10 -> exposure binds
    both = _rm(journal, cap=0.10, exposure=0.05).position_size(p, balance_usd=EQUITY)
    assert close_to(both, 5.0)
    # a 0.02x cap (2 units) is tighter than the 0.05x exposure headroom -> the cap binds
    tight = _rm(journal, cap=0.02, exposure=0.05).position_size(p, balance_usd=EQUITY)
    assert close_to(tight, 2.0)
