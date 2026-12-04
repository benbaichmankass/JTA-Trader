"""NT8-FUTURES-ROUTING (2026-12-04): a futures macro proposal can reach nt8_sim / nt8_live, end to end.

Operator 2026-12-04 ~04:45Z, verbatim: "it looks like we haven't made any trades on ninja trade yet - it's fine if there
were no good trades, but we need to verify that the desk and relevant models are looking at those symbols and making
decisions on them" and, on blockers: "needs to be fixed immediately".

Three blockers, each pinned here, plus coverage:
  B1 coordinator ``symbol_exchange_routing`` dropped every MES package on a ninjatrader account (instrument homed on
     interactive_brokers != account exchange ninjatrader).
  B2 desk_macro_packet's tradability roster read the bare repo accounts.yaml (nt8 accounts ``strategies: []``), so
     ``is_tradable(row, "futures_nt8")`` was always False; it now reads the live, overlay-merged /api/bot/config.
  B3 desk_intake.real_money_accounts mapped every non-perp to alpaca, so a futures trade never named the NT8 accounts.
  Coverage: MNQ / MYM / M2K were on claude_desk_macro's live list but in no packet and had no instrument profile.

The chain test drives MES and MNQ: desk proposal (packet tradability) -> intake account pick -> coordinator routing ->
the ninjatrader accounts (mock executor), and pins that ib_paper / alpaca / bybit routing is unchanged.
"""
from __future__ import annotations

import logging
import sys
import textwrap
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402
import desk_macro_packet as dmp  # noqa: E402
from src.core import coordinator as coord  # noqa: E402
from src.core.coordinator import Coordinator, OrderPackage  # noqa: E402

LEG = "claude_desk_macro"
DESK_SYMBOLS = ["BTCUSDT", "SPY", "QQQ", "MES", "MNQ", "MYM", "M2K", "MGC", "MHG"]
_RISK = "risk: {max_dd_pct: 0.05, daily_usd: 100, pos_size: 500, risk_pct: 0.01, min_balance_usd: 50}"
# Mirrors the LIVE roster (/api/bot/config 2026-12-04T04:49Z): nt8_sim + nt8_live roster only claude_desk_macro; ib_paper
# rosters an IB futures leg and not the desk leg; alpaca_live / bybit_2 roster the desk leg.
_ACCOUNTS_YAML = textwrap.dedent(f"""\
    accounts:
      nt8_sim:
        type: regular
        exchange: ninjatrader
        account_class: paper
        market_type: futures
        nt8_account: Sim101
        api_key_env: NT8ROUTE_KEY
        strategies: [{LEG}]
        {_RISK}
      nt8_live:
        type: regular
        exchange: ninjatrader
        account_class: real_money
        market_type: futures
        nt8_account: "1753042"
        api_key_env: NT8ROUTE_KEY
        strategies: [{LEG}]
        {_RISK}
      ib_paper:
        type: regular
        exchange: interactive_brokers
        account_class: paper
        api_key_env: NT8ROUTE_KEY
        strategies: [mes_trend_long_1d, spy_trend_long_1d]
        {_RISK}
      alpaca_live:
        type: regular
        exchange: alpaca
        account_class: real_money
        api_key_env: NT8ROUTE_KEY
        strategies: [{LEG}, spy_trend_long_1d, mes_trend_long_1d]
        {_RISK}
      bybit_2:
        type: regular
        exchange: bybit
        account_class: real_money
        api_key_env: NT8ROUTE_KEY
        strategies: [{LEG}]
        {_RISK}
""")
_STRATEGIES = {
    LEG: {"enabled": True, "execution": "live", "symbols": DESK_SYMBOLS, "tp_source": "desk_proposal"},
    "mes_trend_long_1d": {"enabled": True, "execution": "live", "symbols": ["MES"]},
    "spy_trend_long_1d": {"enabled": True, "execution": "live", "symbols": ["SPY"]},
}
#: the shape /api/bot/config answers (accounts list with `id`, strategies map), reduced to what the roster reads.
_LIVE_CONFIG = {
    "accounts": [
        {"id": "nt8_sim", "exchange": "ninjatrader", "yaml_mode": "live", "strategies": [LEG]},
        {"id": "nt8_live", "exchange": "ninjatrader", "yaml_mode": "live", "strategies": [LEG]},
        {"id": "ib_paper", "exchange": "interactive_brokers", "yaml_mode": "live", "strategies": ["mes_trend_long_1d"]},
        {"id": "alpaca_live", "exchange": "alpaca", "yaml_mode": "live", "strategies": [LEG]},
        {"id": "bybit_2", "exchange": "bybit", "yaml_mode": "live", "strategies": [LEG]},
    ],
    "strategies": _STRATEGIES,
}
#: the repo copy: the nt8 accounts ship with an empty roster (what B2 read).
_REPO_ACCOUNTS = {"nt8_sim": {"exchange": "ninjatrader", "strategies": []},
                  "nt8_live": {"exchange": "ninjatrader", "strategies": []}}
# /api/bot/tradable answers MES etc. from the instrument profile: exchange interactive_brokers, tradable.
_VENUE = {s: {"read_state": "measured", "exchange": "interactive_brokers", "tradable": True}
          for s in ("MES", "MNQ", "MYM", "M2K", "MGC", "MHG")}


@pytest.fixture()
def route(tmp_path, monkeypatch, caplog):
    """Run one package through Coordinator.multi_account_execute with a mock executor; return (drops, sized, pkg)."""
    monkeypatch.setenv("NT8ROUTE_KEY", "x")
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(tmp_path / "trade_journal.db"))
    p = tmp_path / "accounts.yaml"
    p.write_text(_ACCOUNTS_YAML)
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(p))      # the leg-scope reader resolves the default accounts path
    monkeypatch.setattr(coord, "_LEG_SCOPE_CACHE", None)
    monkeypatch.setattr("src.units.strategies.load_strategy_config", lambda *a, **k: dict(_STRATEGIES))

    def _run(strategy: str, symbol: str, price: float):
        caplog.clear()
        pkg = OrderPackage(strategy=strategy, symbol=symbol, direction="long", entry=price, sl=price * 0.99,
                           tp=price * 1.02, confidence=0.5,
                           meta={"strategy_name": strategy, "is_test": True, "test_qty": 1})
        sent = []
        with patch("src.units.accounts.execute.execute_pkg",
                   side_effect=lambda pkg, account_cfg, **kw: sent.append(account_cfg.get("name") or account_cfg.get("id"))
                   or "dry"), \
                caplog.at_level(logging.DEBUG, logger="src.core.coordinator"):
            Coordinator().multi_account_execute(pkg, accounts_path=str(p), dry_run=True,
                                                balance_fetcher=lambda _a: 10_000.0)
        drops = {}
        for r in caplog.records:
            m = r.getMessage()
            if m.startswith("dispatch_drop:"):
                drops[m.split("account=", 1)[1].split()[0]] = m
        return drops, set((pkg.meta or {}).get("sized_qty_by_account") or {}), pkg
    return _run


def _packet_row(symbol: str, live: bool = True) -> dict:
    """The packet's tradability row for *symbol*, built by part_tradability over the live (or repo) roster."""
    if live:
        roster = lambda: dmp.rostered_on(config_fn=lambda: _LIVE_CONFIG)  # noqa: E731
    else:
        roster = lambda: dmp.rostered_on(config_fn=lambda: (_ for _ in ()).throw(OSError("down")))  # noqa: E731
    part = dmp.part_tradability([symbol], api=lambda syms: {s: _VENUE[s] for s in syms if s in _VENUE}, roster=roster)
    return part, part["symbols"][symbol]


# ───────────────────────────────────────────── the chain: proposal -> intake pick -> coordinator -> NT8

@pytest.mark.parametrize("symbol,price", [("MES", 7390.0), ("MNQ", 27480.0)])
def test_futures_proposal_reaches_the_ninjatrader_accounts_end_to_end(route, symbol, price):
    # 1. desk proposal: the packet says futures_nt8 can fill it, and the NT8 answer is executable
    part, row = _packet_row(symbol)
    assert part["roster"] == "measured", part
    ok, basis = dmp.is_tradable(row, "futures_nt8")
    assert ok, basis
    assert row["nt8"]["listed"] and row["nt8"]["executable"], row["nt8"]
    # 2. intake account pick: the real-money ask names the NT8 accounts, never alpaca
    picked = di.real_money_accounts({"accounts": {a["id"]: a for a in _LIVE_CONFIG["accounts"]}}, "futures_nt8")
    assert picked == ["nt8_live", "nt8_sim"]
    # 3 + 4. coordinator routing: the claude_desk_macro package sizes on both NT8 accounts and on nothing else
    drops, sized, pkg = route(LEG, symbol, price)
    assert {"nt8_sim", "nt8_live"} <= sized, (sized, drops)
    assert not any("symbol_exchange_routing" in drops.get(a, "") for a in ("nt8_sim", "nt8_live")), drops
    assert "alpaca_live" not in sized and "bybit_2" not in sized, sized
    assert "ib_paper" not in sized          # ib_paper does not roster the desk leg


def test_b1_mes_on_alpaca_is_still_a_routing_drop(route):
    drops, sized, pkg = route("mes_trend_long_1d", "MES", 7390.0)
    assert "ib_paper" in sized, (sized, drops)                     # IB futures routing unchanged
    assert "alpaca_live" not in sized
    assert "symbol_exchange_routing" in drops.get("alpaca_live", ""), drops


def test_ib_paper_and_alpaca_etf_routing_unchanged(route):
    drops, sized, _ = route("spy_trend_long_1d", "SPY", 680.0)
    assert {"ib_paper", "alpaca_live"} <= sized, (sized, drops)
    drops, sized, _ = route(LEG, "SPY", 680.0)
    assert "alpaca_live" in sized and not (sized & {"nt8_sim", "nt8_live", "bybit_2"}), (sized, drops)


def test_crypto_desk_package_never_reaches_ninjatrader(route):
    drops, sized, _ = route(LEG, "BTCUSDT", 92_000.0)
    assert "bybit_2" in sized and not (sized & {"nt8_sim", "nt8_live", "alpaca_live"}), (sized, drops)


def test_nt8_gate_relaxation_needs_a_resolvable_futures_spec():
    assert coord._nt8_can_trade("MES") and coord._nt8_can_trade("MNQ")
    assert not coord._nt8_can_trade("SPY") and not coord._nt8_can_trade("BTCUSDT") and not coord._nt8_can_trade("")


# ───────────────────────────────────────────── B2: the packet reads the live roster, the repo copy is only a named fallback

def test_b2_live_roster_makes_futures_nt8_tradable_and_repo_fallback_is_named(monkeypatch):
    part, row = _packet_row("MES", live=True)
    assert "ninjatrader" in row["rostered_on"] and dmp.is_tradable(row, "futures_nt8")[0]
    monkeypatch.setattr("src.config.accounts_loader.load_accounts_dict", lambda *a, **k: _REPO_ACCOUNTS)
    part, row = _packet_row("MES", live=False)
    assert part["roster"].startswith("partial:") and "unreadable" in part["roster"], part["roster"]
    assert not dmp.is_tradable(row, "futures_nt8")[0]          # the empty repo roster still cannot fill it, and says why


def test_roster_from_config_cuts_each_leg_to_the_account_venue():
    ro = dmp.roster_from_config(_LIVE_CONFIG)
    assert ro["MES"] == ["interactive_brokers", "ninjatrader"] and ro["MNQ"] == ["ninjatrader"]
    assert ro["SPY"] == ["alpaca"] and ro["BTCUSDT"] == ["bybit"]


# ───────────────────────────────────────────── B3 + coverage

def test_b3_intake_pick_by_venue_class():
    acc = {"accounts": {a["id"]: a for a in _LIVE_CONFIG["accounts"]}}
    assert di.real_money_accounts(acc, "futures_nt8") == ["nt8_live", "nt8_sim"]
    assert di.real_money_accounts(acc, "future") == ["nt8_live", "nt8_sim"]   # ib_paper does not roster the leg
    assert di.real_money_accounts(acc, "perp") == ["bybit_2"]
    assert di.real_money_accounts(acc, "etf") == ["alpaca_live"] == di.real_money_accounts(acc, "equity")


def test_coverage_every_live_nt8_symbol_is_in_the_packet_and_resolves_on_the_bridge():
    from src.units.accounts.nt8.client import nt8_contract_name
    for s in ("MES", "MNQ", "MYM", "M2K", "MGC", "MHG"):
        assert s in dmp.NT8_FUTURES and s in dmp.universe()
        assert nt8_contract_name(s).startswith(f"{s} ")


# ───────────────────────────────────────────── observed live (manager / DESK-OPS, /api/bot/order-packages 11-13..12-04)
# 12-02 08:01Z pkg-4bc37d9836154d4d (slv_pullback_1d MES) and pkg-9a65298a80144576 (mgc_pullback_1d MES) were dropped on
# nt8_sim + nt8_live with "symbol_exchange_routing: MES routes to interactive_brokers, account is ninjatrader"; 12-02
# 14:12-15:13Z 62x mgc_trend_1h MGC elected nt8_sim and was excluded the same way (e.g. pkg-e3663c318c0f45fd ->
# empty_sizing_map). After B1 the ROSTER decides: a leg nt8 does not roster is strategy_not_assigned there, never sized.

@pytest.mark.parametrize("pkg_id,strategy,symbol,price", [
    ("pkg-4bc37d9836154d4d", "slv_pullback_1d", "MES", 7390.0),
    ("pkg-9a65298a80144576", "mgc_pullback_1d", "MES", 7390.0),
    ("pkg-e3663c318c0f45fd", "mgc_trend_1h", "MGC", 4200.0),
])
def test_observed_drops_now_fall_to_the_roster_not_the_routing_gate(route, pkg_id, strategy, symbol, price):
    drops, sized, _ = route(strategy, symbol, price)
    for acct in ("nt8_sim", "nt8_live"):
        assert acct not in sized, (pkg_id, sized)
        assert "symbol_exchange_routing" not in drops.get(acct, ""), (pkg_id, drops)
        assert drops.get(acct, "").find("strategy_not_assigned") >= 0, (pkg_id, drops)
