"""NT8-VM-BALANCE-READER: NinjaTrader accounts size from the laptop's equity report, or refuse with the reason.

Before this, ``account_balance_with_diagnostic`` had no ``ninjatrader`` branch -> ``unsupported`` -> balance None, so
every NT8 trade was refused ``balance_unreadable`` (alert 2026-12-02 18:07Z, nt8_sim / mgc_pullback_1d) although the
bridge stores the laptop's equity in ``nt8_bridge.db::nt8_equity``.
"""
from __future__ import annotations

import pytest

from src.units.accounts.nt8.bridge_store import BridgeStore
from src.units.ui import data_loaders as dl


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db(tmp_path, monkeypatch, clock):
    path = str(tmp_path / "nt8.db")
    monkeypatch.setenv("NT8_BRIDGE_DB", path)
    # The reader opens its own store (default clock = time.time); pin it to the test clock.
    real_init = BridgeStore.__init__

    def _init(self, p=None, *, clock_=None, **kw):
        real_init(self, p or path, clock=clock)
    monkeypatch.setattr(BridgeStore, "__init__", _init)
    return BridgeStore(path)


SIM = {"account_id": "nt8_sim", "exchange": "ninjatrader", "nt8_account": "Sim101", "mode": "live"}


def test_fresh_net_liq_is_the_balance(db):
    db.record_equity("SHAY", "Sim101", cash="100000", net_liq="101,250.50", buying_power="400000", source="addon")
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "ok" and d["read_state"] == "read"
    assert d["total_usdt"] == pytest.approx(101250.50)
    assert d["raw"]["basis"] == "net_liq" and d["error"] is None


def test_cash_is_the_fallback_when_net_liq_unread(db):
    db.record_equity("SHAY", "Sim101", cash="50000", net_liq=None)
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "ok" and d["total_usdt"] == 50000.0 and d["raw"]["basis"] == "cash"


def test_buying_power_alone_is_not_equity(db):
    db.record_equity("SHAY", "Sim101", buying_power="400000")
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "api_error" and d["total_usdt"] is None and d["read_state"] == "could_not_look"
    assert "neither net_liq nor cash" in d["error"]


def test_never_reported_is_could_not_look_never_zero(db):
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "api_error" and d["total_usdt"] is None and d["read_state"] == "could_not_look"
    assert "no equity ever reported" in d["error"] and "Sim101" in d["error"]


def test_stale_report_refuses_with_its_age(db, clock):
    db.record_equity("SHAY", "Sim101", net_liq="100000")
    clock.t += dl.NT8_EQUITY_MAX_AGE_S + 5
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "api_error" and d["total_usdt"] is None and d["read_state"] == "could_not_look"
    assert "stale" in d["error"] and "605.0s ago" in d["error"]


def test_at_the_bound_is_still_fresh(db, clock):
    db.record_equity("SHAY", "Sim101", net_liq="100000")
    clock.t += dl.NT8_EQUITY_MAX_AGE_S
    assert dl.account_balance_with_diagnostic(SIM)["status"] == "ok"


def test_freshest_host_wins_and_accounts_do_not_cross(db, clock):
    db.record_equity("OLD", "Sim101", net_liq="1")
    clock.t += 30
    db.record_equity("SHAY", "Sim101", net_liq="2")
    db.record_equity("SHAY", "1753042", net_liq="200")
    assert dl.account_balance_with_diagnostic(SIM)["total_usdt"] == 2.0
    live = {"account_id": "nt8_live", "exchange": "ninjatrader", "nt8_account": "1753042"}
    assert dl.account_balance_with_diagnostic(live)["total_usdt"] == 200.0


def test_missing_nt8_account_is_could_not_look(db):
    d = dl.account_balance_with_diagnostic({"account_id": "nt8_x", "exchange": "ninjatrader"})
    assert d["status"] == "api_error" and d["total_usdt"] is None and "no nt8_account" in d["error"]


def test_store_failure_is_contained(monkeypatch):
    def boom(self, *a, **k):
        raise OSError("disk gone")
    monkeypatch.setattr(BridgeStore, "__init__", boom)
    d = dl.account_balance_with_diagnostic(SIM)
    assert d["status"] == "api_error" and d["total_usdt"] is None and "disk gone" in d["error"]


def test_list_accounts_carries_nt8_account(monkeypatch):
    """Without nt8_account on the list_accounts dict the branch has nothing to look up (the coordinator path)."""
    monkeypatch.setattr("src.config.accounts_loader.load_accounts_dict",
                        lambda *a, **k: {"nt8_sim": {"exchange": "ninjatrader", "nt8_account": "Sim101",
                                                     "strategies": ["x"]}})
    (acc,) = dl._load_yaml_accounts()
    assert acc["nt8_account"] == "Sim101"


def test_coordinator_refusal_carries_the_reader_reason():
    from src.core.coordinator import balance_none_refusal_message
    msg = balance_none_refusal_message("nt8_sim", "ninjatrader", "NT8 equity for Sim101 is stale: 900s ago")
    assert msg.startswith("balance() returned None for nt8_sim")
    assert msg.endswith("Balance reader said: NT8 equity for Sim101 is stale: 900s ago")
    assert "Balance reader said" not in balance_none_refusal_message("nt8_sim", "ninjatrader")


def test_ninjatrader_venue_trades_futures_only():
    """Manager 12-02 18:32Z: a claude_desk SMH package reached nt8_sim. NT8 is futures only (ML-UNIVERSE-RULE: an
    account trades what its venue can trade), so the existing leg-account scope drops ETFs / crypto there."""
    from src.config import venue_capability as vc
    assert "ninjatrader" in vc.VENUE_ASSET_CLASSES
    for s in ("MES", "MGC", "MHG"):
        assert vc.venue_can_trade(s, "ninjatrader"), s
    for s in ("SMH", "SPY", "BTCUSDT", "EURUSD"):
        assert not vc.venue_can_trade(s, "ninjatrader"), s
    assert vc.venue_symbols(["SMH", "MES", "SPY", "MGC"], "ninjatrader") == ["MES", "MGC"]


def test_order_monitor_and_dispatch_read_the_same_accounts_file(tmp_path, monkeypatch):
    """Manager 12-02 deploy-order constraint: dispatch honours ACCOUNTS_YAML_PATH (coordinator._default_accounts_path),
    but the no-argument load_accounts() used by order_monitor read config/accounts.yaml regardless. With an override
    saying nt8_live is live, the monitor would resolve it dry_run and short-circuit close / modify / SL-amend on the
    first NT8 fill. Both must resolve the same file and the same mode."""
    yml = tmp_path / "accounts.yaml"
    yml.write_text(
        "accounts:\n"
        "  nt8_live:\n"
        "    type: regular\n"
        "    exchange: ninjatrader\n"
        "    account_class: real_money\n"
        "    mode: live\n"
        "    market_type: futures\n"
        "    nt8_account: '1753042'\n"
        "    strategies: [claude_desk_macro]\n"
        "    risk: {risk_pct: 0.01}\n"
    )
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(yml))
    from src.core.coordinator import _default_accounts_path
    from src.runtime import order_monitor as om
    from src.units.accounts import load_accounts

    assert _default_accounts_path() == str(yml)
    (acc,) = [a for a in load_accounts() if a.name == "nt8_live"]          # the no-argument (monitor) call
    assert acc.dry_run is False and om._account_mode(acc) == "live"
    (disp,) = [a for a in load_accounts(_default_accounts_path()) if a.name == "nt8_live"]   # the dispatch call
    assert om._account_mode(disp) == om._account_mode(acc) == "live"
