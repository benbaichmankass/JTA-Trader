"""Re-entry test for BYBIT2-MARGIN-PREFLIGHT-SAME-TICK.

The live class (bybit_2, isolated margin, 3x): ml_entry fans out several
entries in one tick. Each order RE-READS the venue wallet (no cache; measured
in the 2026-12-03 00:02Z journal: 62.70 -> 7.53 -> 7.55 -> 7.44 USD across the
ETH/SOL/XRP/ADA orders), yet the XRP and ADA orders, each sized at exactly
0.9 x 3 x the derived available, were refused by Bybit with 110007.

The derived figure used ``equity`` (= wallet + unrealised P&L). Bybit's own
isolated-margin available is ``walletBalance - totalPositionIM - totalOrderIM``
(V5 get-wallet-balance, ``availableToWithdraw`` isolated formula): unrealised
profit is not spendable. With open profit the old figure overstated the venue's
by that profit, and the 10% buffer did not cover it.

This test drives a 4-order fan-out against a small isolated-margin fake venue
that (a) consumes initial margin as each order fills and (b) carries open
profit, and asserts every order the RiskManager sizes is one the venue accepts:
later orders size DOWN or are REFUSED (qty 0) in RiskManager, never at the venue.
"""
from __future__ import annotations

import pytest

from src.units.accounts.execute import (
    AVAILABLE_STATE_COIN_DERIVED,
    read_linear_available_balance,
)
from src.units.accounts.risk import RiskManager

LEV = 3
TAKER = 0.00055  # Bybit non-VIP USDT-perp taker


class _IsolatedVenue:
    """Bybit UTA in isolated margin: account-level aggregates are '' and the
    USDT coin block carries the figures. Accepts an order only if Bybit's order
    cost (IM + fee to open + fee to close at the bankruptcy price) fits in
    ``walletBalance - totalPositionIM - totalOrderIM``."""

    def __init__(self, wallet: float, pos_im: float, upnl: float):
        self.wallet, self.pos_im, self.upnl = wallet, pos_im, upnl
        self.refused: list[str] = []
        self.placed: list[tuple[str, float]] = []

    def get_wallet_balance(self, accountType):
        return {"retCode": 0, "result": {"list": [{
            "accountType": "UNIFIED",
            "totalEquity": str(self.wallet + self.upnl),
            "totalWalletBalance": str(self.wallet),
            "totalMarginBalance": "", "totalAvailableBalance": "",
            "totalInitialMargin": "", "totalMaintenanceMargin": "",
            "coin": [{
                "coin": "USDT",
                "walletBalance": str(self.wallet),
                "equity": str(self.wallet + self.upnl),
                "unrealisedPnl": str(self.upnl),
                "totalPositionIM": str(self.pos_im),
                "totalOrderIM": "0",
                "locked": "0", "bonus": "0",
            }],
        }]}}

    def venue_available(self) -> float:
        return self.wallet - self.pos_im

    def submit(self, symbol: str, qty: float, price: float, short: bool) -> bool:
        notional = qty * price
        im = notional / LEV
        bankrupt = price * (1 + 1 / LEV) if short else price * (1 - 1 / LEV)
        fee_open, fee_close = notional * TAKER, qty * bankrupt * TAKER
        if im + fee_open + fee_close > self.venue_available():
            self.refused.append(symbol)  # ErrCode 110007 "ab not enough"
            return False
        self.wallet -= fee_open
        self.pos_im += im + fee_close
        self.placed.append((symbol, qty))
        return True


class _Pkg:
    def __init__(self, symbol, entry, sl):
        self.symbol, self.entry, self.sl = symbol, entry, sl
        self.direction, self.confidence = "short", 1.0
        self.tp, self.meta, self.strategy = entry * 0.97, {}, "ml_entry"


# The 2026-12-03 00:02Z fan-out, prices/stops verbatim from the journal.
FANOUT = [
    _Pkg("ETHUSDT", 1646.15, 1674.997142857143),
    _Pkg("BTCUSDT", 58901.4, 59755.4),
    _Pkg("XRPUSDT", 0.9266, 0.9408571428571428),
    _Pkg("ADAUSDT", 0.1436, 0.14665714285714287),
]


def _rm() -> RiskManager:
    return RiskManager({"risk_pct": 0.015, "leverage": LEV, "qty_precision": 3,
                        "min_qty": 0.001, "max_dd_pct": 0.05, "daily_loss_pct": 0.05})


def _run(venue: _IsolatedVenue, *, basis_from_equity: bool) -> list[float]:
    rm, sized = _rm(), []
    for pkg in FANOUT:
        avail, state, _ = read_linear_available_balance(venue)
        # collapsed-state: coin_derived — the isolated-margin fixture can only produce this state; asserted, not branched
        assert state == AVAILABLE_STATE_COIN_DERIVED
        if basis_from_equity:  # the pre-fix derivation, for the regression proof
            avail = (venue.wallet + venue.upnl) - venue.pos_im
        equity = venue.wallet + venue.upnl
        qty = rm.position_size(pkg, equity, market_type="linear",
                               available_usd=avail, total_account_usd=equity,
                               available_basis_kind=state)
        sized.append(qty)
        if qty > 0:
            venue.submit(pkg.symbol, qty, pkg.entry, short=True)
    return sized


def _small_book() -> _IsolatedVenue:
    # ~$145 wallet, ~$82 already pledged by open legs, +$3 open profit on them.
    return _IsolatedVenue(wallet=145.06, pos_im=82.36, upnl=3.0)


def test_same_tick_fanout_never_reaches_the_venue_unaffordable():
    venue = _small_book()
    sized = _run(venue, basis_from_equity=False)
    assert venue.refused == [], f"venue refused {venue.refused} (110007) — must be a RiskManager size-down/refusal"
    # Each order saw the margin the earlier ones consumed: later orders are
    # sized down (smaller notional) or refused (0) in RiskManager.
    notionals = [q * p.entry for q, p in zip(sized, FANOUT)]
    assert notionals[0] > 0
    assert all(n < notionals[0] for n in notionals[1:])
    assert any(q == 0.0 for q in sized[1:]) or venue.venue_available() < venue.wallet * 0.05


def test_pre_fix_equity_basis_reproduces_the_110007():
    """The same fan-out sized off ``equity`` (wallet + open profit) sends an
    order the venue cannot afford — the live failure."""
    venue = _small_book()
    _run(venue, basis_from_equity=True)
    assert venue.refused, "the regression proof must reproduce the venue refusal"


@pytest.mark.parametrize("upnl", [-5.0, -0.2, 0.0])
def test_in_loss_or_flat_the_basis_is_unchanged(upnl):
    """min(wallet, equity) equals equity whenever open P&L <= 0, so the fix is
    never more permissive than the pre-change figure."""
    venue = _IsolatedVenue(wallet=145.06, pos_im=82.36, upnl=upnl)
    avail, _, _ = read_linear_available_balance(venue)
    assert avail == pytest.approx(145.06 + upnl - 82.36)
