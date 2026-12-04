"""SYMBOL-GATE-PURGE (operator 2026-12-04; canonical § "An account configures strategies, never symbols").

Operator, verbatim, 2026-12-04 ~05:40Z: *"accounts only configure strategies, not symbols - we need to do an audit to
make sure this gate is purged completely"*.

The contract these tests pin, on every non-prop account type the coordinator dispatches to (bybit, alpaca,
interactive_brokers, ninjatrader): a rostered strategy's symbol REACHES SIZING on an account whose venue can trade it,
whatever exchange the instrument profile "homes" it on and whatever the account's ``symbols:`` pull list says; a
symbol the venue cannot trade is dropped with a NAMED reason (never silently). The prop executor's per-account list
(``enabled_venue_symbols``) and the prop population narrowing are removed by lane PROP-PARITY-FIX in its own PR and
are pinned there.
"""
from __future__ import annotations

import logging
import textwrap
from unittest.mock import patch

import pytest

from src.core.coordinator import Coordinator, OrderPackage

_RISK = "risk: {max_dd_pct: 0.05, daily_usd: 100, pos_size: 500, risk_pct: 0.01, min_balance_usd: 50}"
# One leg (claude_desk declares crypto, equities and futures) on one account per venue type. Each account's
# ``symbols:`` pull list is deliberately EMPTY or unrelated: it must never decide what trades.
_YAML = textwrap.dedent(f"""\
    accounts:
      bybit_1:
        type: regular
        exchange: bybit
        api_key_env: SGP_KEY
        symbols: [DOGEUSDT]
        strategies: [claude_desk]
        {_RISK}
      alpaca_paper:
        type: regular
        exchange: alpaca
        api_key_env: SGP_KEY
        symbols: []
        strategies: [claude_desk]
        {_RISK}
      ib_paper:
        type: regular
        exchange: interactive_brokers
        api_key_env: SGP_KEY
        symbols: [MHG]
        strategies: [claude_desk]
        {_RISK}
      nt8_sim:
        type: regular
        exchange: ninjatrader
        api_key_env: SGP_KEY
        strategies: [claude_desk]
        {_RISK}
""")

ALL = {"bybit_1", "alpaca_paper", "ib_paper", "nt8_sim"}


@pytest.fixture()
def run(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SGP_KEY", "x")
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(tmp_path / "trade_journal.db"))
    p = tmp_path / "accounts.yaml"
    p.write_text(_YAML)
    # The per-account leg scope reads accounts.yaml by its default resolver (as production does); point it at the
    # same roster the dispatch uses, and drop the coordinator's mtime-keyed cache.
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(p))
    import src.config.symbol_sets as _ss
    import src.core.coordinator as _co
    monkeypatch.setattr(_co, "_LEG_SCOPE_CACHE", None)
    monkeypatch.setattr(_ss, "_ACCOUNTS_CACHE", None)

    def _run(symbol: str, price: float):
        caplog.clear()
        pkg = OrderPackage(strategy="claude_desk", symbol=symbol, direction="long", entry=price, sl=price * 0.99,
                           tp=price * 1.02, confidence=0.5,
                           meta={"strategy_name": "claude_desk", "is_test": True, "test_qty": 1})
        with patch("src.units.accounts.execute.execute_pkg", side_effect=lambda pkg, account_cfg, **kw: "dry"), \
                caplog.at_level(logging.DEBUG, logger="src.core.coordinator"):
            Coordinator().multi_account_execute(pkg, accounts_path=str(p), dry_run=True,
                                                balance_fetcher=lambda _a: 100_000.0)
        drops = {}
        for r in caplog.records:
            m = r.getMessage()
            if m.startswith("dispatch_drop:"):
                drops[m.split("account=", 1)[1].split()[0]] = m
        return drops, pkg
    return _run


def _reached(pkg) -> set:
    return set((pkg.meta or {}).get("sized_qty_by_account") or {})


def test_futures_reach_every_venue_that_trades_futures_including_ninjatrader(run):
    """MGC is homed on interactive_brokers by its instrument profile; NinjaTrader trades it too (IB FUT spec ->
    nt8_contract_name). Before SYMBOL-GATE-PURGE the home exchange dropped nt8_* as symbol_exchange_routing."""
    drops, pkg = run("MGC", 2600.0)
    assert {"ib_paper", "nt8_sim"} <= _reached(pkg), (drops, pkg.meta.get("sized_qty_by_account"))
    assert "ib_paper" not in drops and "nt8_sim" not in drops, drops


def test_futures_dropped_with_a_named_reason_where_the_venue_cannot_trade_them(run):
    drops, pkg = run("MGC", 2600.0)
    for acct in ("bybit_1", "alpaca_paper"):
        assert acct not in _reached(pkg)
        assert "symbol_exchange_routing" in drops.get(acct, ""), drops
    excl = pkg.meta["dispatch_exclusions_by_account"]
    assert excl["alpaca_paper"].startswith("symbol_exchange_routing") and excl["bybit_1"].startswith(
        "symbol_exchange_routing"), excl


def test_equity_reaches_alpaca_and_ib_but_not_crypto_or_futures_venues(run):
    drops, pkg = run("SPY", 680.0)
    assert {"alpaca_paper", "ib_paper"} <= _reached(pkg), (drops, pkg.meta.get("sized_qty_by_account"))
    assert "bybit_1" not in _reached(pkg) and "nt8_sim" not in _reached(pkg)
    for acct in ("bybit_1", "nt8_sim"):
        assert drops.get(acct), f"{acct} dropped without a named reason: {drops}"


def test_crypto_reaches_bybit_whatever_its_pull_list_says(run):
    """bybit_1's ``symbols:`` names only DOGEUSDT here: the pull list is data, never a filter."""
    drops, pkg = run("ETHUSDT", 3000.0)
    assert "bybit_1" in _reached(pkg), (drops, pkg.meta.get("sized_qty_by_account"))
    for acct in ("alpaca_paper", "ib_paper", "nt8_sim"):
        assert acct not in _reached(pkg) and drops.get(acct), drops


def test_every_account_type_is_exercised():
    """The population these tests cover: one account per non-prop venue the coordinator dispatches to."""
    import yaml
    from src.config.venue_capability import VENUE_ASSET_CLASSES
    venues = {c["exchange"] for c in yaml.safe_load(_YAML)["accounts"].values()}
    # oanda (fx; no rostered leg anywhere) and breakout (prop; PROP-PARITY-FIX) are the two not dispatched here.
    assert venues == set(VENUE_ASSET_CLASSES) - {"oanda", "breakout"}, venues
