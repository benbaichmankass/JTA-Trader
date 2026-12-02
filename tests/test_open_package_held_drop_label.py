"""DESK-MACRO-DISPATCH-SCOPE-DROP (2026-12-02): name the anti-stacking holder.

Measured on the live journal (last 300 order packages, 2026-11-28 12:25Z ->
2026-12-02): every claude_desk / claude_desk_macro package refused
``empty_sizing_map ... bybit_2=outside_account_scope`` coincided with an
``open_package_scoped`` audit row naming the account's own open package of the
same strategy+symbol (e.g. pkg-db03eeeefff04e8e / pkg-66556eebc8214543, BTC
longs, held by pkg-cc01fe587bed4bab on bybit_2 + bybit_portfolio). The per-
account anti-stacking gate worked as designed, but the coordinator could only
say ``outside_account_scope`` -- the same token an account outside the
elected round gets -- so the refusal read as "16 of 16 accounts dropped for no
reason" and was escalated as a live-money scope bug.

Contracts pinned here:
1. The pipeline's narrowing stamps ``open_package_held_by_account`` on the
   round's meta (a NEW dict; a shared meta is not mutated). Scope unchanged.
2. The coordinator names an account narrowed out that way
   ``open_package_held: <pkg>``; an account merely outside the round is still
   ``outside_account_scope``. Dispatch is unchanged either way.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

import src.runtime.pipeline as pl
from src.core.coordinator import Coordinator, OrderPackage
from src.units.db.database import Database

STRAT, SYM = "slv_pullback_1d", "SLV"


# ── 1. pipeline stamps the holder map ──────────────────────────────────────

@pytest.fixture
def journal(tmp_path, monkeypatch):
    db_path = tmp_path / "trade_journal.db"
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(db_path))
    monkeypatch.setattr(pl, "log_signal", lambda *_a, **_k: None)
    return Database(db_path=str(db_path))


def _open(db, pkg_id, account):
    db.insert_order_package({
        "order_package_id": pkg_id, "strategy_name": STRAT, "symbol": SYM,
        "direction": "long", "entry": 95.0, "sl": 93.0, "tp": 99.0,
        "confidence": 0.5, "status": "open", "linked_trade_id": None, "meta": {},
    })
    db.insert_trade({
        "order_package_id": pkg_id, "account_id": account, "status": "open",
        "symbol": SYM, "setup_type": STRAT, "direction": "long",
        "timestamp": "2026-11-30T19:50:00+00:00", "entry_price": 95.0,
        "position_size": 1.0, "account_class": "paper", "is_backtest": 0,
    })


def test_narrowing_stamps_the_holder_without_mutating_shared_meta(journal):
    _open(journal, "pkg-held", "bybit_1")
    shared = {"strategy_name": STRAT}
    sig = {"symbol": SYM, "side": "buy", "meta": shared}
    gate, scope = pl._open_package_round(
        sig, frozenset({"bybit_1", "bybit_2", "bybit_portfolio"}))
    assert gate is None and scope == frozenset({"bybit_2", "bybit_portfolio"})
    assert sig["meta"]["open_package_held_by_account"] == {"bybit_1": "pkg-held"}
    assert "open_package_held_by_account" not in shared


def test_nothing_open_stamps_nothing(journal):
    sig = {"symbol": SYM, "side": "buy", "meta": {"strategy_name": STRAT}}
    assert pl._open_package_round(sig, frozenset({"bybit_2"})) == (None, frozenset({"bybit_2"}))
    assert "open_package_held_by_account" not in sig["meta"]


# ── 2. coordinator names the drop ──────────────────────────────────────────

def _acct(name):
    return (
        f"  {name}:\n"
        "    type: regular\n"
        "    exchange: bybit\n"
        "    api_key_env: BYBIT_KEY_OK\n"
        f"    strategies: [{STRAT}]\n"
        "    risk:\n"
        "      max_dd_pct: 0.05\n"
        "      daily_usd: 100\n"
        "      pos_size: 500\n"
        "      risk_pct: 0.01\n"
        "      min_balance_usd: 50\n"
    )


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BYBIT_KEY_OK", "test-value")
    monkeypatch.setenv("TRADE_JOURNAL_DB", str(tmp_path / "trade_journal.db"))
    p = tmp_path / "accounts.yaml"
    p.write_text("accounts:\n" + _acct("held_acct") + _acct("other_round"))
    with patch("src.units.accounts.execute.execute_pkg",
               side_effect=lambda pkg, account_cfg, **kw: f"dry-{account_cfg['account_id']}") as m:
        yield Coordinator(), str(p), m


def _pkg(meta_extra):
    return OrderPackage(strategy=STRAT, symbol="BTCUSDT", direction="long",
                        entry=50_000.0, sl=49_500.0, tp=51_000.0, confidence=1.0,
                        meta={"strategy_name": STRAT, "is_test": True,
                              "test_qty": 0.001, **meta_extra})


def _refusal(pkg):
    return (pkg.meta or {}).get("empty_sizing_refusal") or {}


def test_every_account_narrowed_out_names_its_holder(env):
    coord, path, m = env
    pkg = _pkg({"open_package_held_by_account": {"held_acct": "pkg-cc01"}})
    coord.multi_account_execute(pkg, accounts_path=path, dry_run=True,
                                balance_fetcher=lambda _a: 10_000.0,
                                account_scope=frozenset({"elsewhere"}))
    assert m.call_count == 0                       # same decision: nothing dispatched
    excl = _refusal(pkg).get("excluded_by_account") or {}
    assert excl.get("held_acct") == "open_package_held: pkg-cc01"
    assert excl.get("other_round") == "outside_account_scope"
    assert "held_acct=open_package_held: pkg-cc01" in _refusal(pkg).get("cause", "")


def test_without_a_holder_map_the_label_is_unchanged(env):
    coord, path, _m = env
    pkg = _pkg({})
    coord.multi_account_execute(pkg, accounts_path=path, dry_run=True,
                                balance_fetcher=lambda _a: 10_000.0,
                                account_scope=frozenset({"elsewhere"}))
    excl = _refusal(pkg).get("excluded_by_account") or {}
    assert excl == {"held_acct": "outside_account_scope",
                    "other_round": "outside_account_scope"}


def test_scope_member_still_dispatches(env):
    coord, path, m = env
    pkg = _pkg({"open_package_held_by_account": {"held_acct": "pkg-cc01"}})
    coord.multi_account_execute(pkg, accounts_path=path, dry_run=True,
                                balance_fetcher=lambda _a: 10_000.0,
                                account_scope=frozenset({"other_round"}))
    assert sorted(c.args[1]["account_id"] for c in m.call_args_list) == ["other_round"]
