"""MIN-ONE-UNIT-WHOLE-UNIT-SIZING (operator 2026-12-02, Tier 3).

On a whole-unit instrument that cannot be bought fractionally (a futures
contract; a share on a whole-unit leg with no fractional fallback), a
risk-based size below one unit is sized to ONE unit with no per-trade risk cap.
Verbatim: "The only things that should not be trading on real money are things
that we really cannot afford even one share of"; "applies only to situations
where we cannot get a fractional share"; nt8_live popup "No cap: any affordable
1 lot". Affordability (the margin / buying-power clamp, the exposure-headroom
clamp) is the only cap. Fractional-capable instruments keep normal risk sizing.
"""
from __future__ import annotations

import pytest

from src.core.coordinator import OrderPackage
from src.units.accounts.risk import RiskManager, size_order_from_cfg

_RISK = {"risk_pct": 0.01, "daily_usd": 100_000}


def _pkg(symbol, entry, sl, tp, direction="long"):
    return OrderPackage(strategy="s", symbol=symbol, direction=direction,
                        entry=entry, sl=sl, tp=tp, meta={"strategy_name": "s"})


# ── crypto / fractional unchanged ─────────────────────────────────────────
def test_crypto_fractional_size_unchanged():
    rm = RiskManager(dict(_RISK, qty_precision=3, min_qty=0.001))
    # $10k * 1% = $100 budget / $500 risk per BTC = 0.2 BTC -- never bumped.
    q = rm.position_size(_pkg("BTCUSDT", 60_000, 59_500, 61_000), 10_000,
                         market_type="linear", available_usd=1_000_000.0)
    assert q == pytest.approx(0.2)


def test_crypto_sub_lot_is_not_bumped_to_one_unit():
    rm = RiskManager(dict(_RISK, qty_precision=3, min_qty=0.001))
    # $10 budget / $500 risk = 0.02 BTC: stays fractional (never 1.0).
    q = rm.position_size(_pkg("BTCUSDT", 60_000, 59_500, 61_000), 1_000,
                         market_type="linear")
    assert 0 < q < 1.0


def test_fractional_capable_alpaca_long_keeps_risk_sizing():
    # $10 budget, $16.48 risk/share -> 0.6 share on the risk budget. A
    # fractional-capable long is sized FRACTIONALLY, never forced to 1 share.
    rm = RiskManager(dict(_RISK))
    q = rm.position_size(_pkg("IWM", 298.50, 282.02, 328.05), 1_000,
                         whole_units=True, fractional_fallback=True)
    assert 0.5 < q < 1.0
    assert q * 16.48 <= 10.0 + 1e-6


# ── whole-unit qty >= 1 unchanged ─────────────────────────────────────────
def test_futures_qty_at_or_above_one_unchanged():
    rm = RiskManager(dict(_RISK))
    # MES: $250 risk/contract; 1% of $100k = $1000 -> 4 contracts.
    meta: dict = {}
    q = rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 100_000,
                         market_type="futures", margin_basis_out=meta)
    assert q == pytest.approx(4.0)
    assert "min_one_unit" not in meta


def test_whole_share_qty_at_or_above_one_unchanged():
    rm = RiskManager(dict(_RISK))
    q = rm.position_size(_pkg("IWM", 298.50, 282.02, 328.05), 100_000,
                         whole_units=True)
    assert q == pytest.approx(60.0)  # $1000 / $16.48 floored


# ── qty 0 resolved per the rule ───────────────────────────────────────────
def test_futures_sub_one_contract_trades_one():
    rm = RiskManager(dict(_RISK))
    # $100 budget / $250 per contract = 0.4 -> ONE contract (was a refusal).
    meta: dict = {}
    q = rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 10_000,
                         market_type="futures", margin_basis_out=meta)
    assert q == 1.0
    assert meta.get("min_one_unit") is True


def test_futures_no_risk_cap_on_the_one_lot():
    # nt8_live: "No cap: any affordable 1 lot". One contract risks 25x the
    # per-trade budget here ($250 vs $10) and is still sized to 1.
    rm = RiskManager(dict(_RISK))
    q = rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 1_000,
                         market_type="futures")
    assert q == 1.0


def test_non_fractional_short_share_trades_one_beyond_the_old_1_5x_cap():
    # A short cannot be fractional on Alpaca. One share risks $16.48 against a
    # $5 budget (3.3x, past the old 1.5x round-up cap) and is affordable.
    rm = RiskManager(dict(_RISK))
    q = rm.position_size(_pkg("IWM", 298.50, 314.98, 268.95, direction="short"),
                         500, whole_units=True, available_usd=10_000.0)
    assert q == 1.0


def test_size_order_from_cfg_alpaca_short_trades_one():
    cfg = {"exchange": "alpaca", "risk": dict(_RISK)}
    cfg.update(_RISK)
    assert size_order_from_cfg(
        _pkg("IWM", 298.50, 314.98, 268.95, direction="short"), cfg, 1_000) == 1.0
    # the long on the same account still sizes fractionally
    assert 0 < size_order_from_cfg(_pkg("IWM", 298.50, 282.02, 328.05), cfg, 1_000) < 1


# ── refusal when one unit is unaffordable ─────────────────────────────────
def test_refused_when_one_share_exceeds_buying_power():
    rm = RiskManager(dict(_RISK))
    meta: dict = {}
    q = rm.position_size(_pkg("IWM", 298.50, 314.98, 268.95, direction="short"),
                         1_000, whole_units=True, available_usd=100.0,
                         margin_basis_out=meta)
    assert q == 0.0
    assert "min_one_unit" not in meta


def test_refused_when_one_contract_exceeds_exposure_headroom(monkeypatch):
    rm = RiskManager(dict(_RISK))
    # One MES contract = 5800 * $5 = $29k notional; only $1k headroom left.
    monkeypatch.setattr(rm, "exposure_headroom_usd", lambda: 1_000.0)
    q = rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 10_000,
                         market_type="futures")
    assert q == 0.0


def test_zero_balance_still_refuses():
    rm = RiskManager(dict(_RISK))
    assert rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 0.0,
                            market_type="futures") == 0.0


# ── prop legs opt out ─────────────────────────────────────────────────────
def test_prop_risk_manager_keeps_the_futures_refusal():
    from src.units.accounts.prop_risk import PropRiskManager
    assert PropRiskManager.MIN_ONE_UNIT is False
    rm = RiskManager(dict(_RISK))
    rm.MIN_ONE_UNIT = False  # the same switch PropRiskManager sets
    assert rm.position_size(_pkg("MES", 5800.0, 5750.0, 5900.0), 10_000,
                            market_type="futures") == 0.0
