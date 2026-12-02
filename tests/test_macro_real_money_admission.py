"""MACRO-APPROVED-ROUTED-TO-DEMO (2026-11-30): an operator-approved real-money macro row reaches the real-money book.

MEASURED incident: both approved BTC longs (DMB-20261129T2100Z/T2#real_money, DMB-20261130T1322Z/T3#real_money) touched
and went out as claude_desk_macro to bybit_2 + bybit_portfolio. bybit_2 then refused them ``slice_budget_exhausted``
because an ml_entry BTC short slice held $2.24 of stop risk, more than the pooled one-trade budget ($2.22 at the
0.001 min lot). The paper twins (same id with no ``#real_money``) went out as claude_desk on the demo floor, as designed.

This pins the whole chain on the real config:
1. the real_money queue row is emitted by claude_desk_macro (not claude_desk), and the paper row by claude_desk;
2. claude_desk_macro is rostered on exactly the real-money accounts + their mirrors, and claude_desk is not on any;
3. on bybit_2 (and its mirror) the approved trade is admitted at its full RiskManager size, whatever another leg's open
   slice holds (the incident's numbers).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from src.runtime import allocator_ev as ae
from src.runtime.positions import admit_slice
from src.units.strategies import claude_desk as cd

REPO = Path(__file__).resolve().parents[1]
REAL_MONEY_BOOKS = ["alpaca_live", "alpaca_portfolio", "bybit_2", "bybit_portfolio"]


def _row(did, book=None):
    now = datetime.now(timezone.utc)
    r = {"at": (now - timedelta(minutes=5)).isoformat(), "decision_id": did, "intent_id": f"i-{did}",
         "packet_id": "pk", "packet_sha": "abc", "ref": "deadbeef", "source": "desk_macro",
         "proposal": {"symbol": "BTCUSDT", "venue_class": "crypto_perp", "side": "long", "timeframe": "1d",
                      "horizon_bars": 5, "entry": {"type": "market", "level": 59300.0, "good_till_bars": 3},
                      "stop": {"level": 56900.0, "basis": "swing_level"},
                      "tp": {"level": 63000.0, "basis": "measured_move", "p_hit": 0.27},
                      "expected_r_net": 0.1, "thesis": "t", "novelty": "new", "onboarding": "in_universe"}}
    if book:
        r["book"] = book
    return r


@pytest.fixture
def builders(monkeypatch, tmp_path):
    from src.runtime import strategy_signal_builders as ssb
    import src.units.strategies as units
    import src.units.db.database as dbm

    q = tmp_path / "accepted_proposals.jsonl"
    q.write_text("".join(json.dumps(r) + "\n" for r in [
        _row("DMB-X/T3"), _row("DMB-X/T3#real_money", book="real_money")]))
    monkeypatch.setattr(cd, "queue_path", lambda: q)
    monkeypatch.setattr(cd, "ledger_path", lambda: tmp_path / "desk_leg.jsonl")
    monkeypatch.setattr(units, "load_strategy_config", lambda *a, **k: {
        "claude_desk": {"enabled": True}, "claude_desk_macro": {"enabled": True}})

    class _DB:
        def __init__(self, *a, **k):
            pass

        def get_order_packages_by_strategy(self, name, **k):
            return []

    monkeypatch.setattr(dbm, "Database", _DB)
    return ssb


def test_real_money_row_is_emitted_by_the_macro_leg_and_the_paper_twin_by_the_desk_leg(builders):
    rm = builders.claude_desk_macro_signal_builder({"SYMBOL": "BTCUSDT"})
    assert rm["side"] == "buy"
    assert rm["meta"]["decision_id"] == "DMB-X/T3#real_money"
    assert rm["meta"]["strategy_name"] == "claude_desk_macro"
    paper = builders.claude_desk_signal_builder({"SYMBOL": "BTCUSDT"})
    assert paper["meta"]["decision_id"] == "DMB-X/T3" and paper["meta"]["strategy_name"] == "claude_desk"


def test_macro_leg_is_rostered_on_exactly_the_real_money_books():
    acc = yaml.safe_load((REPO / "config/accounts.yaml").read_text())["accounts"]
    macro = sorted(a for a, c in acc.items() if "claude_desk_macro" in (c.get("strategies") or []))
    assert macro == REAL_MONEY_BOOKS
    assert not {a for a, c in acc.items() if "claude_desk" in (c.get("strategies") or [])} & set(REAL_MONEY_BOOKS)


@pytest.mark.parametrize("account", ["bybit_2", "bybit_portfolio"])
def test_approved_trade_is_admitted_at_full_size_beside_another_legs_open_slice(account):
    """The incident's numbers: an ml_entry short 0.002 @ 59333.5, stop 60452.97 ($2.239 risk) on the book; the
    approved long 0.001 @ 59124.8, stop 56900 ($2.2248 risk). It was refused slice_budget_exhausted; now it is placed."""
    ae.load_allocation_config(force=True)
    acfg = yaml.safe_load((REPO / "config/accounts.yaml").read_text())["accounts"][account]
    assert acfg.get("position_model") == "slices"
    book = [{"strategy_name": "ml_entry", "direction": "short", "position_size": 0.002,
             "entry_price": 59333.5, "stop_loss": 60452.97142857143}]
    kw = dict(account_id=account, account_cfg={**acfg, "account_id": account}, symbol="BTCUSDT",
              direction="long", entry=59124.8, sl=56900.0, meta={}, sized_qty=0.001, dry=True,
              slices_reader=lambda a, s: book, tpsl_mode_fn=lambda: "partial", hedge_fn=lambda a, s: True)
    pooled = admit_slice(strategy="trend_donchian_eth_4h", **kw)   # any pooled leg: still budget-limited
    assert not pooled["ok"] and pooled["reason"] == "slice_budget_exhausted"
    out = admit_slice(strategy="claude_desk_macro", **kw)
    assert out["ok"], out
    assert out["qty"] == pytest.approx(0.001)
    assert out["detail"]["declared_slice"] is True


def test_paper_twin_is_skipped_once_the_desk_leg_is_on_real_money(builders, monkeypatch, tmp_path):
    # DESK-SCAN-REAL-MONEY (2026-12-02): claude_desk on a real-money account must not trade a macro paper row (macro real
    # money is per-trade approval via claude_desk_macro); the approved real-money row still trades.
    f = tmp_path / "accounts.yaml"
    f.write_text("accounts:\n  bybit_2: {account_class: real_money, strategies: [claude_desk, claude_desk_macro]}\n")
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(f))
    paper = builders.claude_desk_signal_builder({"SYMBOL": "BTCUSDT"})
    assert paper["side"] == "none" and paper["meta"]["reason"] == "no_accepted_proposals"
    led = [json.loads(x) for x in (tmp_path / "desk_leg.jsonl").read_text().splitlines()]
    assert [(r["decision_id"], r["outcome"]) for r in led] == [("DMB-X/T3", "macro_paper_row_off_demo_floor:bybit_2")]
    assert builders.claude_desk_macro_signal_builder({"SYMBOL": "BTCUSDT"})["side"] == "buy"
    # unreadable accounts: fail closed
    monkeypatch.setenv("ACCOUNTS_YAML_PATH", str(tmp_path / "missing.yaml"))
    assert builders.claude_desk_signal_builder({"SYMBOL": "BTCUSDT"})["side"] == "none"
