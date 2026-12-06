"""DESK-INTAKE-GATE-REVIEW (operator 2026-12-06, relayed by Manager Session 2026-12-06b): remove only the gates that are neither
evidence nor affordability; KEEP the EV > 0 evidence check, one position per symbol and best per symbol (operator: "Evidence
is important ... I want to make sure that we're not removing gates that are actually important").

Pinned here:
1. staleness is the decision's OWN entry window, not a fixed 6 h / 1 h;
2. the NinjaTrader universe is DERIVED from config/instruments.yaml contract specs (no hand list);
3. on a NinjaTrader account the sizing multipliers can neither send 0.x contract nor turn 1 contract into 0;
4. the kept gates still refuse (EV <= 0, a second position on a held symbol).
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402
from tests.test_desk_intake_macro import NOW, _auto, _brief, _log, _ranked, _rm_rows  # noqa: E402

T0 = datetime(2026, 12, 6, 23, 5, tzinfo=timezone.utc)


# ---------------------------------------------------------------- 1. staleness = the decision's own entry window

def _row(tf="1h", bars=2, action="propose_entry"):
    return {"action": action, "proposal": {"timeframe": tf, "entry": {"type": "market", "good_till_bars": bars}}}


def test_a_scan_entry_lives_for_its_own_window():
    assert not di.entry_stale(_row("1h", 2), T0, T0 + timedelta(minutes=90))       # inside 2 x 1h
    assert di.entry_stale(_row("1h", 2), T0, T0 + timedelta(hours=2))               # its window has ended
    assert not di.entry_stale(_row("4h", 1), T0, T0 + timedelta(hours=3))           # a 4h decision outlives STALE_S


def test_management_actions_and_unreadable_windows_keep_the_fixed_bound():
    assert di.entry_stale(_row(action="tighten_sl"), T0, T0 + timedelta(seconds=di.STALE_S + 1))
    assert not di.entry_stale(_row(action="tighten_sl"), T0, T0 + timedelta(seconds=di.STALE_S - 1))
    assert di.entry_stale({"action": "propose_entry", "proposal": {}}, T0, T0 + timedelta(seconds=di.STALE_S + 1))


def test_a_7h_old_macro_brief_inside_its_window_still_trades(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-7H", [_ranked("SPY", 0.4, 0.2)], judged=NOW - timedelta(hours=7))
    st = _auto(briefs, logs)
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-7H/T1#real_money"]
    assert st["verdicts"]["auto_released_real_money"] == 1


# ---------------------------------------------------------------- 4. the kept gates still refuse

def test_the_ev_floor_is_kept():
    assert di.ev_release_check({"trades": [_ranked("MES", 0.3, -0.05)]}, 0)[0] is False
    assert di.ev_release_check({"trades": [_ranked("MES", 0.3, 0.1)]}, 0)[0] is True


def test_one_position_per_symbol_is_kept(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-A", [_ranked("GLD", 0.4, 0.2)])
    st = _auto(briefs, logs, packages_fn=lambda: {"X": [{"status": "open", "symbol": "GLD", "linked_trade_id": 1}]})
    assert _rm_rows(logs) == [] and st["verdicts"]["not_released"] == 1
    assert any("one_position_per_symbol" in r["detail"] for r in _log(logs))


# ---------------------------------------------------------------- 2. the NT8 universe is derived

def test_the_nt8_universe_is_every_routable_contract_spec():
    from src.config.venue_capability import venue_can_trade, venue_universe
    u = venue_universe("ninjatrader")
    assert set(u) >= {"MES", "MNQ", "MYM", "M2K", "MGC", "MHG"}
    assert all(venue_can_trade(s, "ninjatrader") for s in u)
    assert "BTCUSDT" not in u and "SPY" not in u
    assert venue_universe("not_a_venue") == []


def test_the_packet_reads_the_derived_set(monkeypatch):
    from scripts.ops import desk_macro_packet as pk
    from src.config import venue_capability as vc
    assert set(pk.NT8_FUTURES) == set(vc.venue_universe("ninjatrader"))
    monkeypatch.setattr(vc, "venue_universe", lambda v, profiles=None: ["MES", "ZZZ"])
    assert set(pk.NT8_FUTURES) == {"MES", "ZZZ"} and "ZZZ" in pk.NT8_FUTURES   # adding a spec adds it here
    assert pk.nt8_futures()["ZZZ"] == "ZZZ" and pk.nt8_futures()["MES"].startswith("CME")


# ---------------------------------------------------------------- 3. NT8: the sizing multipliers never shrink a contract

_NT8_YAML = """\
accounts:
  nt8_live:
    type: regular
    exchange: ninjatrader
    account_class: real_money
    market_type: futures
    nt8_account: "1753042"
    strategies: [claude_desk_macro]
    risk:
      risk_pct: 0.03
"""


@pytest.mark.parametrize("factor", [0.5, 0.25, 0.0])
def test_nt8_reducers_are_passed_by_one_contract_stands(tmp_path, monkeypatch, factor):
    from unittest.mock import patch

    import src.runtime.news_sizing as ns
    from src.core.coordinator import Coordinator, OrderPackage
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(tmp_path / "tj.db"))
    p = tmp_path / "accounts.yaml"
    p.write_text(_NT8_YAML)
    monkeypatch.setattr(ns, "apply_news_downsize", lambda pkg, q, **k: q * factor)
    pkg = OrderPackage(strategy="claude_desk_macro", symbol="MES", direction="short", entry=7305.0, sl=7531.97,
                       tp=7002.37, confidence=1.0, meta={"strategy_name": "claude_desk_macro"})
    with patch("src.units.accounts.execute.execute_pkg", side_effect=lambda pkg, cfg, **kw: f"dry-{cfg['account_id']}"):
        Coordinator().multi_account_execute(pkg, accounts_path=str(p), dry_run=True, balance_fetcher=lambda _a: 190.61)
    assert pkg.meta["sized_qty_by_account"]["nt8_live"] == 1.0


def test_nt8_live_sizes_one_contract_at_190_with_zero_buying_power():
    from src.core.coordinator import OrderPackage
    from src.units.accounts.risk import RiskManager
    rm = RiskManager({"risk_pct": 0.03, "daily_dd_switch": {"armed": False, "limit_pct": 0.06}})
    pkg = OrderPackage(strategy="claude_desk_macro", symbol="MES", direction="short", entry=7305.0, sl=7531.97,
                       tp=7002.37, meta={"strategy_name": "claude_desk_macro"})
    for avail in (None, 0.0):
        assert rm.position_size(pkg, 190.61, market_type="futures", available_usd=avail) == 1.0
