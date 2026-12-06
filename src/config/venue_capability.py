"""What a venue can trade, by asset class: the one answer behind "an account configures strategies, never symbols".

ML-UNIVERSE-RULE (operator 2026-11-04, canonical § "An account configures strategies, never symbols"; operator 2026-11-26
chat, verbatim: "Those order paths should, in any case, be designed for all symbols. Even if whatever's trading on them
isn't trading all symbols, they should be able to accept any symbols on the broker that they're working on."):

* a strategy defines its own symbols (``config/strategies.yaml::<leg>.symbols``; an ML's set is its passed population
  record, ``src/config/ml_universe.py``);
* an account trades every symbol of each rostered leg that its VENUE can trade. That is a fact about the broker, not a
  configuration: a crypto perp venue trades crypto, Alpaca trades US equities/ETFs, IB trades futures and the US
  equities/ETFs our IB connector resolves to a STK contract (src/units/accounts/ib_instruments.py), NinjaTrader trades
  the futures our NT8 bridge resolves to a front contract (src/units/accounts/nt8/client.py);
* a prop account is no different (PROP-PARITY-FIX; operator 2026-12-04, verbatim: "We removed the prop gate, to be
  replaced with possible higher confidence thresholds for trades if backtesting supports it"). The former narrowing to
  ``comms/prop_survival/<leg>.json::symbols`` is retired; those records stay as history.

There is no per-account symbol map. Per-trade ``RiskManager`` refusals are unchanged.

``asset_class`` is the same classification the read-only ``/api/bot/tradable`` and candles routes use
(``src/web/api/routers/candles.py::classify`` imports :func:`classify` from here), so the dashboard, the macro brief and
the order path agree on which venue answers for a symbol.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

_CRYPTO_SUFFIXES = ("USDT", "USDC", "PERP")
_EQUITY_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")
_FUTURES_MONTH_RE = re.compile(r"^([A-Z]{2,})([FGHJKMNQUVXZ]\d{1,2})$")

#: Asset classes each venue (``accounts.yaml::<acct>.exchange``) can trade. A broker capability, not a per-account choice.
#: ``breakout`` is the crypto prop venue family (tradeify_1 / velotrade_1 route crypto perps).
VENUE_ASSET_CLASSES: Dict[str, frozenset] = {
    "bybit": frozenset({"crypto"}),
    "breakout": frozenset({"crypto"}),
    "alpaca": frozenset({"equity"}),
    "interactive_brokers": frozenset({"equity", "future"}),
    "oanda": frozenset({"fx"}),
    # NinjaTrader 8 (nt8_sim / nt8_live, NT8-VM-BALANCE-READER 2026-12-02): futures only. Before this entry the venue was
    # unmodelled, so leg_symbols kept every symbol and a desk ETF package (SMH, 18:32Z) reached nt8_sim and failed
    # sizing; the NT8 client refuses any non-FUT symbol anyway (nt8/client.py::nt8_contract_name).
    "ninjatrader": frozenset({"future"}),
}


def _profiles() -> Dict[str, Any]:
    try:
        from src.core.profile_loader import load_instrument_profiles
        return load_instrument_profiles() or {}
    except Exception:  # noqa: BLE001  # allow-silent: no profiles -> every symbol is classified by its shape alone
        return {}


def _profile(symbol: str, profiles: Mapping[str, Any]) -> Any:
    prof = profiles.get(symbol)
    if prof is None:
        m = _FUTURES_MONTH_RE.match(symbol)
        if m and m.group(1) in profiles:
            prof = profiles[m.group(1)]
    return prof


def classify(symbol: str, profiles: Optional[Mapping[str, Any]] = None) -> Dict[str, Optional[str]]:
    """Which venue answers for *symbol*: its instrument profile's exchange, else its shape (read-only routing)."""
    s = str(symbol or "").strip().upper()
    profiles = _profiles() if profiles is None else profiles
    prof = _profile(s, profiles)
    if prof is not None:
        return {"exchange": getattr(prof, "exchange", None), "basis": "instrument_profile"}
    if s.endswith(_CRYPTO_SUFFIXES):
        return {"exchange": "bybit", "basis": "crypto_suffix"}
    if _EQUITY_RE.match(s):
        return {"exchange": "alpaca", "basis": "equity_shape_unprofiled"}
    return {"exchange": None, "basis": "unrecognised"}


def asset_class(symbol: str, profiles: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """``crypto`` / ``equity`` / ``future`` / ``fx``, or None when the symbol is not recognised."""
    s = str(symbol or "").strip().upper()
    profiles = _profiles() if profiles is None else profiles
    prof = _profile(s, profiles)
    if prof is not None:
        if getattr(prof, "is_crypto", False):
            return "crypto"
        if getattr(prof, "is_futures", False):
            return "future"
        if str(getattr(prof, "exchange", "") or "").lower() == "oanda":
            return "fx"
        return "equity"
    if s.endswith(_CRYPTO_SUFFIXES):
        return "crypto"
    if _EQUITY_RE.match(s):
        return "equity"
    return None


def venue_can_trade(symbol: str, venue: Optional[str], profiles: Optional[Mapping[str, Any]] = None) -> bool:
    """True when *venue*'s broker can trade *symbol*'s asset class. An unknown venue or symbol is False (it cannot be
    routed there), never a silent pass."""
    v = str(venue or "").lower()
    caps = VENUE_ASSET_CLASSES.get(v)
    cls = asset_class(symbol, profiles)
    if not caps or cls not in caps:
        return False
    if v == "interactive_brokers" and cls == "equity":
        # IB trades US equities, but OUR IB connector places only what it resolves to an IBKR STK contract
        # (src/units/accounts/ib_instruments.py); anything else the coordinator drops as symbol_exchange_routing.
        try:
            from src.units.accounts.ib_instruments import is_ib_equity_symbol
            return bool(is_ib_equity_symbol(symbol))
        except Exception:  # noqa: BLE001  # allow-silent: unresolvable on IB -> not tradable there (never a silent pass)
            return False
    if v == "ninjatrader":
        # The NT8 bridge places only what nt8_contract_name resolves: an ib_instrument_spec with sec_type FUT.
        try:
            from src.units.accounts.ib_instruments import ib_instrument_spec
            return ib_instrument_spec(str(symbol).upper()).sec_type == "FUT"
        except Exception:  # noqa: BLE001  # allow-silent: no futures spec -> not tradable on NT8 (never a silent pass)
            return False
    return True


def venue_symbols(symbols: Iterable[str], venue: Optional[str], profiles: Optional[Mapping[str, Any]] = None) -> List[str]:
    """``symbols`` (order kept) that *venue* can trade."""
    profiles = _profiles() if profiles is None else profiles
    return [s for s in symbols if venue_can_trade(s, venue, profiles)]


def venue_universe(venue: Optional[str], profiles: Optional[Mapping[str, Any]] = None) -> list:
    """Every instrument the venue can route, DERIVED from config (DESK-INTAKE-GATE-REVIEW, operator 2026-12-06: "it also
    needs to be looking at everything that we can trade on NinjaTrader, not a specific list"): the symbols in
    config/instruments.yaml (instrument profiles and ``ib:`` contract specs) that :func:`venue_can_trade` accepts. Adding an
    instrument (with its contract spec) to config/instruments.yaml adds it here, and so to every consumer. Sorted; [] when the
    venue is unknown or the config cannot be read."""
    v = str(venue or "").lower()
    if v not in VENUE_ASSET_CLASSES:
        return []
    profiles = _profiles() if profiles is None else profiles
    syms = {str(k).upper() for k in (profiles or {})}
    try:
        from src.units.accounts.ib_instruments import _LEGACY_FUT_EXCHANGES, _load_specs
        syms |= {str(k).upper() for k in (_load_specs() or {})} | {str(k).upper() for k in _LEGACY_FUT_EXCHANGES}
    except Exception:  # noqa: BLE001  # allow-silent: no contract specs -> the profiles alone (never a widening)
        pass
    return sorted(s for s in syms if venue_can_trade(s, v, profiles))


class LegEligibleSymbols:
    """Set-like ("sym in x"): the symbols a desk leg may send to REAL MONEY (``claude_desk_macro``).

    ``derive=True`` (the live roster was read): every symbol that a ``classes`` account (default: real money) which ROSTERS
    ``leg`` can trade by VENUE capability (bybit_2 crypto, alpaca_live equities/ETFs, nt8_live futures), plus the leg's
    declared ``symbols:`` list. ``derive=False`` (the live read failed, so the roster is only the in-tree file): the declared
    list alone, as before. Operator 2026-12-02 (the desk universe is "everything we can trade") and 2026-11-04 (an account
    configures strategies, never symbols): a per-symbol real-money list on the leg is the unrequested gate. NinjaTrader's
    1753042 (``nt8_live``) has no ``symbols:`` list, so a list-only rule made every futures macro trade ``paper_only``.
    Capability only: the account's ``mode`` (the operator's execution gate) and the per-trade RiskManager decide whether an
    order goes out, not this set. ``extra_asset_classes`` restricts the derived half (None = every class).
    """

    def __init__(self, leg: str, leg_symbols: Iterable[str], accounts_cfg: Mapping[str, Any],
                 classes: Iterable[str] = ("real_money",), extra_asset_classes: Optional[Iterable[str]] = None,
                 derive: bool = True, profiles: Optional[Mapping[str, Any]] = None) -> None:
        self.leg = leg
        self.listed = frozenset(str(x) for x in leg_symbols)
        self.derive = bool(derive)
        self._classes = frozenset(classes)
        self._extra = None if extra_asset_classes is None else frozenset(extra_asset_classes)
        self._profiles = _profiles() if profiles is None else profiles
        self.venues = sorted({str(a.get("exchange") or "").lower() for a in (accounts_cfg or {}).values()
                              if isinstance(a, dict) and a.get("configured") is not False
                              and a.get("account_class") in self._classes
                              and leg in [str(x) for x in (a.get("strategies") or [])]} - {""})

    def __contains__(self, symbol: object) -> bool:
        s = str(symbol or "")
        if s in self.listed:
            return True
        if not self.derive:
            return False
        cls = asset_class(s, self._profiles)
        if cls is None or (self._extra is not None and cls not in self._extra):
            return False
        return any(venue_can_trade(s, v, self._profiles) for v in self.venues)

    def __bool__(self) -> bool:
        return bool(self.listed or (self.derive and self.venues))
