"""NT8 sizing with a stale/missing laptop equity report (operator 2026-12-04 via Manager 12-04b): a futures entry sizes to one
contract whatever the balance and the venue arbitrates, so the read's age must not refuse it; the manager is told once an hour."""
from __future__ import annotations

import pytest

from src.units.accounts.nt8 import sizing_fallback as fb
from src.units.accounts.nt8.bridge_store import BridgeStore

ACC = {"account_id": "nt8_live", "exchange": "ninjatrader", "nt8_account": "1753042", "mode": "live"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = str(tmp_path / "nt8.db")
    monkeypatch.setenv("NT8_BRIDGE_DB", path)
    return BridgeStore(path)


def test_last_known_equity_is_returned_at_any_age(store):
    store.record_equity("SHAY", "1753042", cash="190.61", net_liq="190.61", buying_power="0")
    lk = fb.last_known_equity("nt8_live", ACC)
    assert lk and lk["value"] == pytest.approx(190.61) and lk["basis"] == "net_liq"


def test_a_laptop_that_never_reported_still_refuses(store):
    assert fb.last_known_equity("nt8_live", ACC) is None
    assert fb.last_known_equity("nt8_live", {"exchange": "ninjatrader"}) is None     # no nt8_account
    store.record_equity("SHAY", "1753042", buying_power="400000")                     # buying power is not equity
    assert fb.last_known_equity("nt8_live", ACC) is None


def test_a_zero_or_missing_value_is_not_a_basis(store):
    store.record_equity("SHAY", "1753042", cash="0", net_liq=None)
    assert fb.last_known_equity("nt8_live", ACC) is None


def test_the_note_is_one_ledger_row_per_account_per_hour_never_telegram(tmp_path, monkeypatch):
    rows = []
    from src.runtime import telegram_policy as tp
    monkeypatch.setattr(tp, "record_suppressed", lambda kind, text, **kw: rows.append((kind, text, kw)))
    info = {"value": 190.61, "age_s": 4000.0, "basis": "net_liq", "reported_at": "2026-12-04T07:00:00Z"}
    d = tmp_path / "claims"
    assert fb.note_stale_sizing("nt8_live", info, error="stale", now=1_800_000_000.0, directory=d) is True
    assert fb.note_stale_sizing("nt8_live", info, error="stale", now=1_800_000_900.0, directory=d) is False   # same hour
    assert fb.note_stale_sizing("nt8_live", info, error="stale", now=1_800_000_000.0 + 3700, directory=d) is True  # next hour
    assert fb.note_stale_sizing("nt8_sim", info, now=1_800_000_000.0, directory=d) is True                   # other account
    assert len(rows) == 3
    kind, text, kw = rows[0]
    assert kind == "alert" and kw["reason"] == "nt8_stale_balance_manager_path" and kw["priority"] == "high"
    assert "nt8_live" in text and "one contract" in text


def test_note_never_raises(monkeypatch):
    from src.runtime import telegram_policy as tp
    monkeypatch.setattr(tp, "claim", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert fb.note_stale_sizing("nt8_live", {"value": 1.0, "basis": "cash"}) is False


def test_the_one_contract_size_does_not_depend_on_the_balance_value():
    # the premise of the fallback: any positive balance sizes a futures entry to exactly one contract
    from src.core.coordinator import OrderPackage
    from src.units.accounts.risk import RiskManager, requires_whole_unit_qty
    rm = RiskManager({"risk_pct": 0.03}, dry_run=False, account_id="nt8_live", exchange="ninjatrader")
    p = OrderPackage(strategy="claude_desk_macro", symbol="MES", direction="long", entry=6100.0, sl=6050.0, tp=6200.0)
    for bal in (0.5, 190.61, 5000.0):
        assert rm.position_size(p, bal, market_type="futures", whole_units=requires_whole_unit_qty("ninjatrader")) == 1.0
