"""PROP-PARITY-FIX (2026-12-04): a prop account trades the same strategies on the same symbols as the regular crypto
real-money account, limited only by what its venue can trade.

Operator, verbatim (chat 2026-12-04):
  ~05:30Z "why aren't the trades on bybit 2 being placed on velotrade? We said prop accounts run the same strategies as
          the regular crypto accounts now"
  ~05:40Z "We removed the prop gate, to be replaced with possible higher confidence thresholds for trades if backtesting
          supports it"

Pins:
  1. an ml_entry BTCUSDT package (BTC is outside the retired comms/prop_survival/ml_entry.json population) reaches the
     velotrade_1 sizer exactly like bybit_2's;
  2. a symbol the prop venue cannot trade is still dropped, and the drop is VISIBLE on the package
     (``meta.dispatch_exclusions_by_account``), not a DEBUG-only log line.
"""
from __future__ import annotations

import textwrap
from unittest.mock import patch

import pytest

from src.config import symbol_sets as SS
from src.core import coordinator as C
from src.core.coordinator import Coordinator, OrderPackage

_ACCOUNTS_YAML = textwrap.dedent("""\
    accounts:
      bybit_2:
        type: regular
        exchange: bybit
        account_class: real_money
        api_key_env: PROP_PARITY_TEST_KEY
        strategies: [ml_entry, mixed_leg]
        risk: {max_dd_pct: 0.05, daily_usd: 100, pos_size: 500, risk_pct: 0.01, min_balance_usd: 50}
      velotrade_1:
        type: prop
        exchange: breakout
        account_class: prop
        api_key_env: PROP_PARITY_TEST_KEY
        strategies: [ml_entry, mixed_leg]
        risk: {max_dd_pct: 0.05, daily_usd: 100, pos_size: 500, risk_pct: 0.01, min_balance_usd: 50}
      alpaca_live:
        type: regular
        exchange: alpaca
        account_class: real_money
        api_key_env: PROP_PARITY_TEST_KEY
        strategies: [mixed_leg]
        risk: {max_dd_pct: 0.05, daily_usd: 100, pos_size: 500, risk_pct: 0.01, min_balance_usd: 50}
""")


@pytest.fixture()
def dispatch(tmp_path, monkeypatch):
    monkeypatch.setenv("PROP_PARITY_TEST_KEY", "x")
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(tmp_path / "trade_journal.db"))
    p = tmp_path / "accounts.yaml"
    p.write_text(_ACCOUNTS_YAML)
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(p))   # the scope map reads the same accounts file as the dispatch
    monkeypatch.setattr(SS, "_ACCOUNTS_CACHE", None)
    monkeypatch.setattr(C, "_LEG_SCOPE_CACHE", None)
    real = SS.load_strategies_cfg()
    cfg = {"ml_entry": real["ml_entry"], "mixed_leg": {"symbols": ["BTCUSDT", "SPY"]}}
    monkeypatch.setattr("src.units.strategies.load_strategy_config", lambda *a, **k: cfg)
    # prop accounts size off the operator-reported balance (no broker socket by design): a fresh one, for the test
    monkeypatch.setattr("src.prop.prop_balance.prop_sizing_balance", lambda name: ("ok", 5_000.0, {}))

    def run(strategy: str, symbol: str, price: float) -> dict:
        pkg = OrderPackage(strategy=strategy, symbol=symbol, direction="long", entry=price, sl=price * 0.99,
                           tp=price * 1.02, confidence=0.5,
                           meta={"strategy_name": strategy, "is_test": True, "test_qty": 1})
        with patch("src.units.accounts.execute.execute_pkg", side_effect=lambda pkg, account_cfg, **kw: "dry"):
            Coordinator().multi_account_execute(pkg, accounts_path=str(p), dry_run=True,
                                                balance_fetcher=lambda _a: 10_000.0)
        return pkg.meta or {}
    return run


def test_ml_entry_btc_package_reaches_velotrade_1_sizing(dispatch):
    meta = dispatch("ml_entry", "BTCUSDT", 80_000.0)
    sized = meta.get("sized_qty_by_account") or {}
    assert "bybit_2" in sized, meta
    assert "velotrade_1" in sized, meta
    assert "velotrade_1" not in (meta.get("dispatch_exclusions_by_account") or {}), meta


def test_a_symbol_the_prop_venue_cannot_trade_is_dropped_with_a_visible_reason(dispatch):
    meta = dispatch("mixed_leg", "SPY", 700.0)
    excl = meta.get("dispatch_exclusions_by_account") or {}
    assert str(excl.get("velotrade_1", "")).startswith("leg_account_scope"), meta
    assert str(excl.get("bybit_2", "")).startswith("leg_account_scope"), meta
    assert "velotrade_1" not in (meta.get("sized_qty_by_account") or {}), meta
