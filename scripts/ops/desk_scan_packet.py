#!/usr/bin/env python3
# wiring: manual-only - a session-side builder run by the desk session (DESK-6) and the D-S0 replay
# (DESK-18), neither built yet; the VM read route that would schedule it is DESK-1.
"""DESK-16-SCAN-PACKETS -- build a desk SCAN packet (the entry-generation input).

Design: docs/plans/claude-trading-desk-DESIGN.md § 2.3 (the scan block table), § 3.9 (onboarding),
§ 4A (point-in-time, priced alternatives), § 4C (historical masked packets). Schema:
comms/schema/desk_packet.schema.json (kind `scan`, DESK-0B-SCHEMA-V2); every packet this builds is
validated by scripts/ci/check_desk_records.py's packet_problems() BEFORE it is returned or written,
and its `features_at_review` IS that guard's projection (one implementation, so the student trains on
exactly what the teacher saw).

READ-ONLY. No order path, no config write, no runtime change: it reads config/accounts.yaml and
config/strategies.yaml (the pull lists), candles, and the open-package book, and writes one JSON file
when asked (--out / --write). Tier 1.

WHAT EACH BLOCK IS, AND WHERE IT COMES FROM
* universe   -- the UNION pull list (src.config.symbol_sets.resolve_symbols mode UNION) over every
               account that trades; one full-tier row per symbol (venue = the first account in
               accounts.yaml order that pulls it; tradable_by = every account class that has a rostered
               strategy and whose VENUE can trade the symbol: src.config.venue_capability, NOT the accounts'
               `symbols:` pull lists, which are an additive data-pull list and decide nothing about what trades).
               Light-tier rows (venue-listed, not pulled) come from an injected listing; there is no
               reachable venue-listing source from a session today (Bybit's public API is geo-blocked
               here), so live packets name `universe.light_tier` in missing_inputs instead of
               pretending the venue lists nothing.
* system_book-- the strategies' open packages (scripts/ops/live_review_packet.collect, the same
               union of sources the live trade review uses) plus NEAR-SIGNALS from
               scripts/ops/desk_near_signals.py (DESK-16B; each rostered leg's own strategy unit run on
               its latest closed candles). `near_signals_read_state` is `read` only when EVERY rostered
               leg x symbol was looked at; otherwise it is could_not_look and the unlooked legs are
               named with the N-of-M denominator -- never an empty "none found".
* desk_book  -- the desk's own unresolved propose_entry rows (comms/desk/decisions.jsonl without an
               outcomes.jsonl row) inside their good_till window.
* history    -- per symbol x side x horizon: forward R = side * (close[t+h] - close[t]) / ATR14[t]
               minus the round-trip cost in R from execution_costs.roundtrip_cost_r with the
               venue-aware slippage/funding of execution_costs.resolve_cost_policy(symbol) and the
               venue fee of profile_loader.roundtrip_fee_bps_for (None -> DEFAULT_FEE_BPS_ROUNDTRIP).
               POINT IN TIME: only pairs whose forward close is itself before info_cutoff_at count,
               so the base rate never sees an outcome the desk could not have seen.
* ml         -- not read by this builder (no served-head read route for a scan yet): [] and
               `ml` named in missing_inputs.

HISTORICAL MODE (--as-of, always masked; design § 4C.2, distillation § 3.5.5). Every bar at or after
the cutoff is dropped before anything is computed. The packet is MASKED: symbols become aliases
(ASSET_01...), prices are rebased so each symbol's last close is 100, timestamps are anchored at
2000-01-01T00:00Z (the real cutoff is not in the packet), volume and calendar are withheld. The unmask
key (alias -> symbol, anchor -> real cutoff) is returned separately and written ONLY to
--mask-key-out: it must never sit beside the packet a desk session reads.

Usage:
  desk_scan_packet.py [--timeframe 1h] [--horizons 4,12,48] [--candles-dir DIR] [--out FILE | --write]
  desk_scan_packet.py --as-of 2026-03-02T12:00:00Z --candles-dir DIR --out FILE --mask-key-out KEY
  desk_scan_packet.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ci", REPO / "scripts" / "ops", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import check_desk_records as cdr  # noqa: E402  (the schema, the guard, the feature projection)

from src.runtime import execution_costs as xc  # noqa: E402

GENERATOR = "scripts/ops/desk_scan_packet.py"
PACKETS_DIR = REPO / "comms" / "desk" / "packets"
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
ATR_PERIOD = 14
SWING_BARS = 20
# 1 bar of 1h = 60 min = the claude_desk hold cap (DESK-1H-HORIZON-MISMATCH): without it no 1h row prices a live hold
DEFAULT_HORIZONS = (1, 4, 12, 48)
DEFAULT_LOOKBACK = 3000       # bars of history behind the base rates
# DESK-MULTI-TIMEFRAME-ROWS (merged-desk item 1): base-rate rows ALSO on 4h and 1d bars, so a hold of hours to ~5 days has
# a row it can be priced on (cost falls with the timeframe, MEASURED 2026-12-04 on live candles, mean cost per hold, 5 symbols: 1h 0.10-0.34 R, 4h 0.05-0.28 R, 1d 0.03-0.09 R). Horizons are in bars of THAT timeframe:
# 4h x 3/6/12/30 = 12 h / 1 d / 2 d / 5 d; 1d x 1/2/5 = 1 / 2 / 5 days. Context, not a signal (d35c-01).
EXTRA_TIMEFRAMES: Dict[str, Tuple[int, ...]] = {"4h": (3, 6, 12, 30), "1d": (1, 2, 5),
                                                # DESK-MULTI-TIMEFRAME-INTRADAY (operator 2026-12-06, via manager 06a: "anything between 5 minutes and
                                                # 1 day long bars ... so that it can structure trades at different time frames"): the 1h-12h gap between
                                                # the 5m/1h rows and the 4h rows. Horizons are in bars: 15m x 4/16/48 = 1/4/12 h, 30m x 4/12/24 = 2/6/12 h,
                                                # 2h x 3/6/12 = 6/12/24 h. Built ONLY for the six desk perps (EXTRA_TF_SYMBOLS) to hold the packet size.
                                                "15m": (4, 16, 48), "30m": (4, 12, 24), "2h": (3, 6, 12)}
DESK_PERPS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "AVAXUSDT")
EXTRA_TF_SYMBOLS: Dict[str, Tuple[str, ...]] = {"15m": DESK_PERPS, "30m": DESK_PERPS, "2h": DESK_PERPS}
MENU_HORIZONS: Dict[str, Tuple[int, ...]] = {"15m": (4, 16), "1h": (12, 48), "4h": (6, 30)}   # bars: 1/4 h, 12/48 h, 1/5 d
MENU_SL_ATR = (1.5, 3.0, 4.0)
MENU_TP_X = 2.0               # target = 2 x the stop distance, as the d35c-02 geometry grid
RECENT_BARS_N = 12            # last closed bars per timeframe shown for the desk perps (so a structure on that timeframe can be SEEN)
RECENT_BARS_TFS = ("5m", "15m", "1h", "4h")
N_FLOOR = 30                  # stated on the packet; below it a row is thin, not hidden. Operator 2026-12-06 (mandate A via manager 06b): 30, was 100
MASK_ANCHOR = datetime(2000, 1, 1, tzinfo=timezone.utc)
SIDES = (("long", 1.0), ("short", -1.0))

Bar = Dict[str, float]  # {"time": bar-open epoch seconds, "open", "high", "low", "close"}


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r6(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 6)


# ----------------------------------------------------------------------------- universe (the pull lists)

ACCOUNT_CLASSES = ("real_money", "prop", "paper", "soak")


def _tradable_by_venue(symbol: str, accounts_cfg: Dict[str, dict]) -> Dict[str, str]:
    """{account class: the exchange of the FIRST rostered account of that class whose venue can trade ``symbol``} in
    accounts.yaml order. The account ROSTERS a strategy (an explicit empty roster opts the account out, as in
    src/main.py::_resolve_tick_symbols; no roster key = every strategy) and its venue can trade the symbol's asset class
    (``src.config.venue_capability.venue_can_trade``). An account's ``symbols:`` list is a data-pull list and plays no
    part: an account configures strategies, never symbols (operator 2026-11-04)."""
    from src.config.venue_capability import venue_can_trade

    out: Dict[str, str] = {}
    for a in accounts_cfg.values():
        if not isinstance(a, dict) or a.get("configured") is False:
            continue
        roster = a.get("strategies")
        if roster is not None and len(roster) == 0:
            continue
        cls = a.get("account_class")
        if cls in ACCOUNT_CLASSES and cls not in out and venue_can_trade(symbol, a.get("exchange")):
            out[cls] = str(a.get("exchange") or "").lower()
    return out


def tradable_classes(symbol: str, accounts_cfg: Dict[str, dict]) -> List[str]:
    """Account classes (accounts.yaml order, no repeats) that could TRADE ``symbol`` (``_tradable_by_venue``).
    Operator 2026-12-04: nt8_live (real money, roster claude_desk_macro, no ``symbols:``) was missing, so every micro
    future read ['paper']."""
    return list(_tradable_by_venue(symbol, accounts_cfg))


def trading_venue(symbol: str, accounts_cfg: Dict[str, dict], fallback: str) -> str:
    """The venue the desk should read for ``symbol``: the exchange of the real-money account that can trade it
    (MES -> ninjatrader, not the instrument profile's interactive_brokers data venue), else ``fallback`` (the profile's
    exchange, or the first pulling account's) when no real-money account can trade it."""
    return _tradable_by_venue(symbol, accounts_cfg).get("real_money") or fallback


def effective_accounts(accounts_cfg: Dict[str, dict], fetch=None) -> Tuple[Dict[str, dict], str]:
    """(accounts, source): the in-tree rosters overlaid from the live ``/api/bot/config`` (``in_tree_fallback`` when that
    read fails, printed by ``main``). The builder runs on a GitHub runner whose checkout has the in-tree accounts.yaml
    (nt8_live ``strategies: []``) while the VM serves an overlay (claude_desk_macro): see
    ``src.config.accounts_loader.effective_accounts``."""
    from src.config.accounts_loader import effective_accounts as _eff

    return _eff(accounts_cfg, fetch)


def pulled_universe(accounts_cfg: Dict[str, dict], strategies_cfg: Dict[str, Any],
                    roster_cfg: Optional[Dict[str, dict]] = None) -> List[dict]:
    """[{symbol, venue, classes}] in accounts.yaml order: the UNION fetch set the tick uses. ``classes`` (-> the packet's
    ``tradable_by``) comes from venue capability over the rostered accounts (``tradable_classes``), not from which
    accounts pull the symbol; ``roster_cfg`` is the effective account config for that (default: ``accounts_cfg``)."""
    roster_cfg = accounts_cfg if roster_cfg is None else roster_cfg
    from src.config.symbol_sets import UNION, resolve_symbols, tick_strategies_cfg
    strategies_cfg = tick_strategies_cfg(strategies_cfg)   # the tick's STATIC set: pool_scored legs' populations are scored from their snapshot

    rows: Dict[str, dict] = {}
    try:
        from src.core.profile_loader import load_instrument_profiles
        profiled = {s: str(getattr(v, "exchange", "") or "").lower() for s, v in (load_instrument_profiles() or {}).items()}
    except Exception:  # allow-silent: no profile -> the first pulling account's exchange, as before
        profiled = {}
    for acct, a in accounts_cfg.items():
        if not isinstance(a, dict) or a.get("configured") is False:
            continue
        roster = a.get("strategies")
        if roster is not None and len(roster) == 0:
            continue  # explicit opt-out: the account trades nothing (src/main.py::_resolve_tick_symbols)
        for sym in resolve_symbols(declared=a.get("symbols"), roster=roster, mode=UNION,
                                   strategies_cfg=strategies_cfg, exchange=a.get("exchange"), account_id=acct):
            # The venue is where the symbol ROUTES (its instrument profile: SPY -> alpaca even though ib_paper pulls
            # it first in accounts.yaml order); an unprofiled symbol keeps the first pulling account's exchange.
            rows.setdefault(sym, {"symbol": sym, "venue": profiled.get(sym) or a.get("exchange") or "unknown",
                                  "classes": []})
    for r in rows.values():
        r["classes"] = tradable_classes(r["symbol"], roster_cfg)
        r["venue"] = trading_venue(r["symbol"], roster_cfg, r["venue"])
    return list(rows.values())


def requested_outside_pull_lists(universe: List[dict], requested: List[str],
                                 roster_cfg: Optional[Dict[str, dict]] = None) -> List[dict]:
    """Rows for symbols the caller NAMED (--symbols) that no account pulls: an area trigger on XLV/XLK/SMH/XLF/XLE (config/desk_areas.yaml
    us_etf) named a symbol outside every pull list, the universe came out empty and the guard refused the packet (DESK-AREA-COMMODITIES-BUILD-FAILING).
    A named symbol is part of the scan; its venue is its instrument profile's exchange (``unknown`` when unprofiled) and its
    account classes come from venue capability (``tradable_classes``) when ``roster_cfg`` is given, else none."""
    have = {u["symbol"] for u in universe}
    try:
        from src.core.profile_loader import load_instrument_profiles
        profiled = {s: str(getattr(v, "exchange", "") or "").lower() for s, v in (load_instrument_profiles() or {}).items()}
    except Exception:  # allow-silent: no profile -> venue 'unknown', the same fallback pulled_universe uses
        profiled = {}
    out: List[dict] = []
    for sym in requested:
        if sym not in have:
            have.add(sym)
            venue = profiled.get(sym) or "unknown"
            out.append({"symbol": sym, "venue": trading_venue(sym, roster_cfg, venue) if roster_cfg else venue,
                        "classes": tradable_classes(sym, roster_cfg) if roster_cfg else []})
    return out


def venue_class(symbol: str, venue: str) -> str:
    return f"{venue}:{'perp' if xc.is_perp(symbol) else 'non_perp'}"


# ----------------------------------------------------------------------------- candles -> features

def closed_before(bars: Sequence[Bar], tf: str, cutoff: datetime) -> List[Bar]:
    """Bars fully closed at or before the cutoff, sorted, de-duplicated. The forming bar is dropped."""
    sec, cut = TF_SECONDS[tf], cutoff.timestamp()
    seen, out = set(), []
    for b in sorted(bars, key=lambda b: b["time"]):
        if b["time"] + sec <= cut and b["time"] not in seen:
            seen.add(b["time"])
            out.append(b)
    return out


def atr_series(bars: Sequence[Bar], period: int = ATR_PERIOD) -> List[Optional[float]]:
    """ATR[t] = SMA of the true range over the `period` bars ending at t (the strategies' ATR, and
    live_review_packet.atr_sma's definition). None until `period` true ranges exist."""
    out: List[Optional[float]] = [None] * len(bars)
    trs: List[float] = []
    run = 0.0
    for i in range(1, len(bars)):
        c, p = bars[i], bars[i - 1]
        tr = max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"]))
        trs.append(tr)
        run += tr
        if len(trs) > period:
            run -= trs[-period - 1]
        if len(trs) >= period:
            out[i] = run / period
    return out


def _repo_first() -> None:
    """Put the repo root FIRST on sys.path. scripts/candle_io.py inserts `scripts/` at sys.path[0] when it is imported, and
    scripts/ml/__init__.py then shadows the top-level `ml` package: the first `src.runtime.regime` import raised inside
    live_review_packet.trend_now (which swallows it), so the first trend read in a process came back None and the next did
    not (found 2026-10-26 by the DESK-18 replay self-check: the same packet had two shas)."""
    root = str(REPO)
    if not sys.path or sys.path[0] != root:
        sys.path[:] = [root] + [p for p in sys.path if p != root]
    shadow = sys.modules.get("ml")
    if shadow is not None and not str(getattr(shadow, "__file__", None) or next(iter(getattr(shadow, "__path__", [])), "")).startswith(str(REPO / "ml")):
        for k in [k for k in sys.modules if k == "ml" or k.startswith("ml.")]:
            del sys.modules[k]


def htf_trend(bars: Sequence[Bar]) -> Optional[str]:
    """The live regime detector's trend label (src.runtime.regime.detector via live_review_packet)."""
    _repo_first()
    try:
        from live_review_packet import trend_now
    except Exception:  # allow-silent: the caller names the missing input
        return None
    return trend_now(list(bars))[0]


def session_of(t: datetime) -> str:
    h = t.astimezone(timezone.utc).hour
    return "asia" if h < 7 else "europe" if h < 13 else "us" if h < 21 else "late_us"


def _quantile(xs: List[float], q: float) -> float:
    """Nearest-rank quantile of a sorted list."""
    return xs[min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))]


def cost_policy(symbol: str) -> Tuple[float, float, float]:
    """(fee_bps_roundtrip, slippage_bps_roundtrip, funding_bps_per_window) -- the canonical policy."""
    try:
        from src.core.profile_loader import roundtrip_fee_bps_for
        fee = roundtrip_fee_bps_for(symbol)
    except Exception:  # allow-silent: an unknown venue keeps the conservative default, never zero
        fee = None
    slip, fund = xc.resolve_cost_policy(symbol)
    return (xc.DEFAULT_FEE_BPS_ROUNDTRIP if fee is None else float(fee)), slip, fund


def nw_stats(xs: Sequence[float], lag: int) -> Tuple[Optional[float], Optional[float]]:
    """(effective n, t) of the mean of ``xs`` (in TIME order) under Newey-West with a Bartlett kernel at ``lag`` (DESK-SCAN-ROWS-OVERLAP-EFFECTIVE-N, 2026-12-06).
    Every bar is a start, so the starts of a horizon-h row OVERLAP in h-1 bars and are serially correlated: the naive t = mean / (sd / sqrt(n)) overstates the evidence by
    about sqrt(h). ``lag`` = h - 1. n_eff = n x gamma0 / var_NW (clipped to [1, n]); t = mean / sqrt(var_NW / n). (None, None) when it cannot be computed."""
    import numpy as np
    n = len(xs)
    if n < 3:
        return None, None
    x = np.asarray(xs, float)
    mu = float(x.mean())
    d = x - mu
    g0 = float(d @ d) / n
    if g0 <= 0:
        return None, None
    var = g0
    for l_ in range(1, min(lag, n - 1) + 1):
        var += 2.0 * (1.0 - l_ / (lag + 1.0)) * float(d[l_:] @ d[:-l_]) / n
    var = max(var, g0 / n)                      # a Bartlett estimate is >= 0; floor it at one independent observation
    return max(1.0, min(float(n), n * g0 / var)), mu / math.sqrt(var / n)


def base_rates(symbol: str, tf: str, bars: Sequence[Bar], horizons: Iterable[int],
               lookback: int = DEFAULT_LOOKBACK) -> List[dict]:
    """Forward-R distribution per side x horizon, NET of the full cost stack, point in time:
    `bars` are already closed before the cutoff, so close[t+h] is a close the desk could have seen."""
    bars = list(bars)[-(lookback + max(horizons, default=0) + ATR_PERIOD + 1):]
    atr = atr_series(bars)
    fee, slip, fund = cost_policy(symbol)
    hours = TF_SECONDS[tf] / 3600.0
    rows = []
    for h in horizons:
        samples: Dict[str, List[float]] = {"long": [], "short": []}
        costs: List[float] = []
        for t in range(len(bars) - h):
            a = atr[t]
            if not a or a <= 0:
                continue
            c0, c1 = bars[t]["close"], bars[t + h]["close"]
            cost = xc.roundtrip_cost_r(entry=c0, exit_price=c1, risk=a, hold_hours=h * hours,
                                       fee_bps_roundtrip=fee, slippage_bps_roundtrip=slip,
                                       funding_bps_per_window=fund)["total_cost_r"]
            costs.append(cost)
            for side, sgn in SIDES:
                samples[side].append(sgn * (c1 - c0) / a - cost)
        for side, _ in SIDES:
            n_eff, t_eff = nw_stats(samples[side], max(0, int(h) - 1))
            xs = sorted(samples[side])
            n = len(xs)
            if n == 0:
                stats = dict(mean_r=None, sd_r=None, p10_r=None, p50_r=None, p90_r=None, mean_cost_r=None)
            else:
                mu = sum(xs) / n
                sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
                stats = dict(mean_r=_r6(mu), sd_r=_r6(sd), p10_r=_r6(_quantile(xs, 0.10)),
                             p50_r=_r6(_quantile(xs, 0.50)), p90_r=_r6(_quantile(xs, 0.90)),
                             mean_cost_r=_r6(sum(costs) / len(costs)))
            rows.append({"symbol": symbol, "timeframe": tf, "side": side, "horizon_bars": int(h), "n": n, **stats,
                         "n_eff": None if n_eff is None else int(round(n_eff)), "t_eff": None if t_eff is None else _r6(t_eff)})
    return rows


# ----------------------------------------------------------------------------- geometry prior (CONTEXT ONLY)

GEO_STOP_ATR, GEO_TP_ATR, GEO_HORIZON_D, GEO_GOOD_TILL, GEO_MIN_COND, GEO_SHRINK_K = 1.5, 2.0, 5, 1, 30, 30
GEO_WALK_FORWARD = {
    "unit": "RQ-20261203-d35c-03", "run": 47207099985, "verdict": "INDETERMINATE",
    "finding": ("walked forward (daily, 18 symbols, weekly cutoffs 2021-07..2026-09-15) the prior's +EV picks realised "
                "-0.036 R (h5) / -0.056 R (h10) per decision, below the random side, and the calibration slope of realised "
                "on predicted EV is NEGATIVE (-0.28 / -0.17): anti-calibrated"),
}


def geometry_prior_block(universe: List[dict], daily: Optional[Dict[str, Optional[List[Bar]]]], cutoff: datetime) -> dict:
    """The state-conditioned geometry prior per symbol x side (desk_macro_analysis.geometry_prior; stop 1.5 / TP 2.0 ATR,
    5-day horizon, market entry), net of an estimated round-trip cost, shrunk n/(n+30). CONTEXT ONLY and labelled so:
    d35c-03 walked it forward INDETERMINATE and anti-calibrated, so `use` is context_only and `trade_gate` closed -- no
    consumer may read `shrunk_net_r` as an EV that prices a hold. Per-symbol failures are named, never dropped."""
    label = {"use": "context_only", "trade_gate": "closed", "walk_forward": GEO_WALK_FORWARD, "provenance": "ESTIMATED",
             "geometry": {"stop_atr": GEO_STOP_ATR, "tp_atr": GEO_TP_ATR, "horizon_days": GEO_HORIZON_D, "entry": "market",
                          "state": "sign(ret_5d) and |dist_sma20_atr diff| <= 1 (conditional when n >= 30, else all-sample)",
                          "shrink": f"n/(n+{GEO_SHRINK_K})", "cost": "one estimated round trip at the last close over the horizon"}}
    if daily is None:
        return {"read_state": "could_not_look", "rows": [], **label}
    import desk_macro_analysis as dma

    rows, unread = [], []
    for u in universe:
        sym = u["symbol"]
        bars = closed_before(daily.get(sym), "1d", cutoff) if daily.get(sym) else None
        if not bars or len(bars) < 80:
            unread.append(sym)
            continue
        try:
            atr = atr_series(bars)[-1]
            c = [b["close"] for b in bars]
            state = {"ret_5d_pct": c[-1] / c[-6] - 1, "dist_sma20_atr": (c[-1] - sum(c[-20:]) / 20) / atr}
            fee, slip, fund = cost_policy(sym)
            cost_r = xc.roundtrip_cost_r(entry=c[-1], exit_price=c[-1], risk=GEO_STOP_ATR * atr,
                                         hold_hours=GEO_HORIZON_D * 24.0, fee_bps_roundtrip=fee,
                                         slippage_bps_roundtrip=slip, funding_bps_per_window=fund)["total_cost_r"]
            for side, _ in SIDES:
                g = dma.geometry_prior(bars, side, 0.0, GEO_STOP_ATR, GEO_TP_ATR, GEO_HORIZON_D, GEO_GOOD_TILL, state)
                use = g["conditional"] if g["conditional"]["n"] >= GEO_MIN_COND else g["all"]
                if not use["n"]:
                    unread.append(f"{sym}.{side}")
                    continue
                rows.append({"symbol": sym, "side": side,
                             "state_used": "conditional" if use is g["conditional"] else "all_sample",
                             "n_all": g["all"]["n"], "n_cond": g["conditional"]["n"], "n_used": use["n"],
                             "p_tp": use["p_tp"], "mean_r_gross": use["mean_r_gross"], "mean_cost_r": _r6(cost_r),
                             "shrunk_net_r": _r6(use["n"] / (use["n"] + GEO_SHRINK_K) * (use["mean_r_gross"] - cost_r))})
        except Exception as exc:  # allow-silent: named in `unread`, the block stays partial
            unread.append(f"{sym} ({type(exc).__name__})")
    rs = "could_not_look" if not rows else ("partial" if unread else "read")
    return {"read_state": rs, "rows": rows, "unread": unread, **label}


# ----------------------------------------------------------------------------- today so far

def today_so_far_block(universe: List[dict], primary: Dict[str, Optional[List[Bar]]], daily: Optional[Dict[str, Optional[List[Bar]]]],
                       tf: str, cutoff: datetime) -> dict:
    """DESK-MERGED-SETUP-BUILD item 4: how far each symbol has moved since the prior daily close, so a daily-bar read sees
    the day's move (the macro arm had to read it by hand). move_atr = (last closed `tf` close - prior closed 1d close) /
    ATR14 of the 1d series, both point in time before the cutoff. A symbol without either read is named in `unread`;
    its numbers are null, never 0."""
    rows, unread = [], []
    for sym in (u["symbol"] for u in universe):
        p_bars = closed_before(primary.get(sym), tf, cutoff) if primary.get(sym) else None
        d_bars = closed_before((daily or {}).get(sym), "1d", cutoff) if (daily or {}).get(sym) else None
        if not p_bars or not d_bars:
            unread.append(sym)
            continue
        atr = atr_series(d_bars)[-1]
        if not atr:
            unread.append(sym)
            continue
        last, prior = p_bars[-1]["close"], d_bars[-1]["close"]
        rows.append({"symbol": sym, "last_close": last, "prior_daily_close": prior,
                     "prior_daily_bar_open_utc": _iso(datetime.fromtimestamp(d_bars[-1]["time"], tz=timezone.utc)),
                     "move_pct": _r6((last / prior - 1.0) * 100.0), "daily_atr": _r6(atr), "move_atr": _r6((last - prior) / atr)})
    rs = "could_not_look" if not rows else ("partial" if unread else "read")
    return {"read_state": rs, "rows": rows, "unread": unread,
            "definition": f"last closed {tf} close vs the prior closed 1d close, in 1d ATR14 (point in time before info_cutoff_at)"}


# ----------------------------------------------------------------------------- books

def system_book_from_snapshot(s: Any) -> List[dict]:
    """Open strategy packages from a live_review_packet.Snapshot (its union of open sources)."""
    from live_review_packet import _f, _json, _package_view, open_package_ids

    items = []
    for pkg in open_package_ids(s):
        v = _package_view(s, pkg)
        p, tel = v["package"] or {}, (v["telemetry"] or [{}])[0]
        tr0 = (v["trades"] or [{}])[0]
        side = p.get("direction") or tel.get("direction") or tr0.get("direction")
        items.append({"order_package_id": pkg,
                      "leg": p.get("strategy_name") or tel.get("strategy") or tr0.get("strategy_name") or "unknown",
                      "symbol": p.get("symbol") or tel.get("symbol") or tr0.get("symbol") or "unknown",
                      "side": side if side in ("long", "short") else None,
                      "timeframe": _json(p.get("meta")).get("timeframe") or tel.get("timeframe"),
                      "status": "open", "bars_to_signal": None,
                      "entry": _f(p.get("entry")) or _f(tel.get("entry")), "sl": _f(p.get("sl")), "tp": _f(p.get("tp"))})
    return items


#: The open-set sources live_review_packet.open_package_ids unions. If ANY failed, the union may be short, so the
#: system book is "could not look", never an empty or partial book read as complete (2026-11-19: scan packet
#: DP-20261119T2011Z-scan-1h rendered 0 open packages as read_state=read while live_review_due counted 23 open).
SYSTEM_BOOK_SOURCES = ("telemetry", "prop_tickets", "order_packages@0", "trades@0")


def system_book_read_errors(s: Any) -> List[str]:
    """``source: error`` for every failed open-set read on a Snapshot (empty list = the book was looked at)."""
    errs = getattr(s, "errors", None) or {}
    return [f"{k}: {str(errs[k])[:120]}" for k in SYSTEM_BOOK_SOURCES if k in errs]


def desk_book_from_records(decisions: Path, outcomes: Path, now: datetime) -> List[dict]:
    """Unresolved propose_entry rows (no outcome yet) still inside good_till_bars."""
    resolved = set()
    for _, r, err in cdr._rows(outcomes) if outcomes.exists() else []:
        if not err and isinstance(r, dict):
            resolved.add(r.get("decision_id"))
    items = []
    for _, r, err in cdr._rows(decisions) if decisions.exists() else []:
        if err or not isinstance(r, dict) or r.get("action") != "propose_entry" or r["decision_id"] in resolved:
            continue
        if r.get("label_source") not in ("live", "shadow"):
            continue
        pr = r["proposal"]
        until = cdr._ts(r["info_cutoff_at"]) + timedelta(seconds=TF_SECONDS.get(pr["timeframe"], 0) * pr["entry"]["good_till_bars"])
        if until > now:
            items.append({"decision_id": r["decision_id"], "order_package_id": None, "symbol": pr["symbol"],
                          "side": pr["side"], "status": "pending_proposal", "leg": "claude_desk"})
    return items


def calendar_extras(symbols: Iterable[str], cutoff: datetime, tf: str, cal: Optional[dict] = None) -> Dict[str, dict]:
    """``extras`` rows carrying ``calendar`` for every symbol the economic calendar maps to event classes: the events dated in
    (cutoff, cutoff + one ``tf`` bar]. DESK-INFRA 2026-12-04: no caller ever passed ``calendar``, so every universe row of every
    live packet read could_not_look ('no point-in-time calendar read'), the area packets included. A symbol with NO class mapping
    in the calendar (an ETF, say) gets no row, so it stays could_not_look: an empty list there would claim 'no event' for a
    symbol the calendar cannot speak about. Never raises (a calendar that cannot be read leaves every row could_not_look).
    Forward window only: the field is 'events in the next bar'; an event that already printed is not in it."""
    try:
        if cal is None:
            from src.news.news_events import _base_of, load_calendar
            cal = load_calendar()
        else:
            from src.news.news_events import _base_of
        by_base = {str(k).upper(): {str(c).lower() for c in v} for k, v in (cal.get("symbol_event_classes") or {}).items() if v}
        end = cutoff + timedelta(seconds=TF_SECONDS.get(tf, 3600))
        evs = []
        for e in cal.get("events") or []:
            try:
                t = datetime.fromisoformat(str(e["time"]).replace("Z", "+00:00"))
            except (KeyError, ValueError, TypeError):
                continue
            if cutoff < t <= end:
                evs.append((str(e.get("class", "")).lower(), t, e.get("impact")))
        out = {}
        for sym in symbols:
            classes = by_base.get(_base_of(sym))
            if classes is None:
                continue
            out[sym] = {"calendar": [f"{c} {_iso(t)} impact {i}" for c, t, i in sorted(evs, key=lambda x: x[1]) if c in classes]}
        return out
    except Exception as exc:  # allow-silent: a calendar read failure leaves the rows could_not_look, named in missing_inputs
        print(f"desk_scan_packet: calendar read failed: {exc}", file=sys.stderr)
        return {}


#: The legs whose open packages ARE the desk's own positions (the demo leg and the real-money alias). Same set as
#: src.runtime.desk_event_trigger.DESK_LEGS (kept literal here: this module does not import the runtime).
DESK_LEGS = ("claude_desk", "claude_desk_macro")


def desk_open_from_system_book(system_book: Optional[List[dict]], decisions: Optional[Path] = None) -> List[dict]:
    """The desk's OPEN positions, taken from the strategies' open-package read: every system_book item on a desk leg (status not
    near_signal). DESK-INFRA 2026-12-04: ``desk_book`` held only pending proposals, so a macro-brief release (claude_desk_macro,
    no propose_entry row) was absent from it and a fresh wake could not see the desk already held the BTC long; DESK-BRIEF.md's
    'skip a symbol+side the desk_book already holds' rule never saw it. ``decision_id`` is the propose_entry row that carries the
    package when one exists, else null (a brief release has no DD- id)."""
    by_pkg: Dict[str, str] = {}
    if decisions is not None and decisions.exists():
        for _, r, err in cdr._rows(decisions):
            if not err and isinstance(r, dict) and r.get("action") == "propose_entry" and r.get("order_package_id"):
                by_pkg[str(r["order_package_id"])] = str(r.get("decision_id"))
    out = []
    for i in system_book or []:
        if i.get("leg") in DESK_LEGS and i.get("status") not in (None, "near_signal") and i.get("symbol") and i.get("side"):
            pkg = i.get("order_package_id")
            out.append({"decision_id": by_pkg.get(str(pkg)) if pkg else None, "order_package_id": pkg,
                        "symbol": i["symbol"], "side": i["side"], "status": "open", "leg": i.get("leg"),
                        # the live bracket (system_book carries it): without sl a wake could not see the desk's own stop (BTC 49,500)
                        "entry": i.get("entry"), "sl": i.get("sl"), "tp": i.get("tp")})
    return out


# ----------------------------------------------------------------------------- the packet

def _missing_block(missing: List[str], key: str, why: str) -> None:
    missing.append(f"{key}: {why}")


def universe_row(sym: str, venue: str, classes: List[str], tf: str, bars: Optional[List[Bar]],
                 cutoff: datetime, missing: List[str], *, funding: Optional[float] = None,
                 spread_bps: Optional[float] = None, volume_24h: Optional[float] = None,
                 calendar: Optional[List[str]] = None) -> dict:
    tag = f"universe.{sym}"
    last = atr = None
    last_close_at = last_close_age_s = None
    trend = None
    swing = {"read_state": "could_not_look", "high": None, "low": None, "dist_high_atr": None, "dist_low_atr": None}
    if not bars:
        _missing_block(missing, f"{tag}.last_close", f"no closed {tf} candles before the cutoff")
        _missing_block(missing, f"{tag}.atr", "no candles")
        _missing_block(missing, f"{tag}.swing", "no candles")
    else:
        last = bars[-1]["close"]
        # DESK-PACKET-DEFECTS-1204 (b): an off-hours ETF's last_close is the PRIOR SESSION's close and used to carry no as-of, so a
        # desk could read a stale price as live. When that bar closed, and how old it was at the cutoff, now ride on the row.
        closed_at = datetime.fromtimestamp(bars[-1]["time"] + TF_SECONDS[tf], tz=timezone.utc)
        last_close_at, last_close_age_s = _iso(closed_at), max(0, int((cutoff - closed_at).total_seconds()))
        atr = atr_series(bars)[-1]
        if atr is None:
            _missing_block(missing, f"{tag}.atr", f"fewer than {ATR_PERIOD + 1} closed bars")
        trend = htf_trend(bars)
        if trend is None:
            _missing_block(missing, f"{tag}.htf_trend", "regime detector unavailable or < 30 bars")
        w = bars[-SWING_BARS:]
        hi, lo = max(b["high"] for b in w), min(b["low"] for b in w)
        swing = {"read_state": "read", "high": hi, "low": lo,
                 "dist_high_atr": _r6((hi - last) / atr) if atr else None,
                 "dist_low_atr": _r6((last - lo) / atr) if atr else None}
    _missing_block(missing, f"{tag}.regime_cell", "the trend x vol cell is not computed by the scan builder yet")
    perp = xc.is_perp(sym)
    if not perp:
        fund = {"read_state": "not_applicable", "rate": None}
    elif funding is None:
        fund = {"read_state": "could_not_look", "rate": None}
        _missing_block(missing, f"{tag}.funding", "no point-in-time funding read")
    else:
        fund = {"read_state": "read", "rate": funding}
    if spread_bps is None:
        spread = {"read_state": "could_not_look", "bps": None}
        _missing_block(missing, f"{tag}.spread", "no order-book read")
    else:
        spread = {"read_state": "read", "bps": spread_bps}
    if calendar is None:
        cal = {"read_state": "could_not_look", "events_next_bar": None}
        _missing_block(missing, f"{tag}.calendar", "no point-in-time calendar read")
    else:
        cal = {"read_state": "read", "events_next_bar": calendar}
    return {"symbol": sym, "venue": venue, "venue_class": venue_class(sym, venue), "tier": "full",
            "tradable_by": classes, "timeframe": tf, "last_close": last, "last_close_at": last_close_at,
            "last_close_age_s": last_close_age_s, "atr": _r6(atr), "htf_trend": trend,
            "regime_cell": None, "funding": fund, "swing": swing, "session": session_of(cutoff),
            "calendar": cal, "spread": spread, "volume_24h": volume_24h, "market": market_state(sym, cutoff)}


def market_state(sym: str, at: datetime) -> dict:
    """{asset_class, open} at the cutoff (src.runtime.market_hours; DESK-PAPER-ACCOUNTS): an ETF or a CME micro is
    not proposable while its market is closed (desk_write refuses it; the claude_desk leg would not send it)."""
    try:
        from src.runtime.market_hours import asset_class_for_symbol, is_market_open
        cls = asset_class_for_symbol(sym)
        return {"asset_class": cls, "open": bool(is_market_open(cls, at))}
    except Exception:  # allow-silent: `open: null` IS the could-not-look state
        return {"asset_class": "unknown", "open": None}


def light_row(item: dict) -> dict:
    """A venue-listed symbol nobody pulls: ticker, 24h volume, spread only (design 2.3)."""
    na = {"read_state": "not_applicable"}
    bps = item.get("spread_bps")
    return {"symbol": item["symbol"], "venue": item["venue"], "venue_class": venue_class(item["symbol"], item["venue"]),
            "tier": "light", "tradable_by": [], "timeframe": None, "last_close": None, "atr": None,
            "htf_trend": None, "regime_cell": None, "funding": dict(na, rate=None),
            "swing": dict(na, high=None, low=None, dist_high_atr=None, dist_low_atr=None), "session": None,
            "calendar": dict(na, events_next_bar=None),
            "spread": {"read_state": "read" if bps is not None else "could_not_look", "bps": bps},
            "volume_24h": item.get("volume_24h")}


def _menu_rows(symbol: str, tf: str, bars: Sequence[Bar], lookback: int) -> List[list]:
    """Unconditional bracket outcomes for ONE symbol and timeframe: every bar is a start, entry at its close, stop k x ATR14, target 2k x ATR14,
    time stop at the horizon, STOP BEFORE TARGET inside a bar, net of the full cost stack (the same cost policy as ``base_rates``; the funding
    windows charged are those the actual hold crossed on average, from the bars held). Vectorised; pure."""
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view
    bars = list(bars)[-(lookback + 60):]
    if len(bars) < ATR_PERIOD + 10:
        return []
    c = np.array([b["close"] for b in bars], float)
    hi = np.array([b["high"] for b in bars], float)
    lo = np.array([b["low"] for b in bars], float)
    atr = np.array([a if a else np.nan for a in atr_series(bars)], float)
    fee, slip, fund = cost_policy(symbol)
    hours = TF_SECONDS[tf] / 3600.0
    win_h = float(getattr(xc, "FUNDING_WINDOW_HOURS", 8.0))
    fs = ((xc.DEFAULT_FEE_BPS_ROUNDTRIP if fee is None else float(fee)) + float(slip or 0.0)) / 1.0e4
    fnd = float(fund or 0.0) / 1.0e4
    out: List[list] = []
    for H in MENU_HORIZONS.get(tf, ()):
        n_st = len(bars) - H - 1
        if n_st < 30:
            continue
        hw = sliding_window_view(hi[1:], H)[:n_st]          # rows t -> bars t+1..t+H
        lw = sliding_window_view(lo[1:], H)[:n_st]
        e, a = c[:n_st], atr[:n_st]
        ok = np.isfinite(a) & (a > 0)
        held = np.arange(1, H + 1) * hours
        for side, sgn in SIDES:
            for k in MENU_SL_ATR:
                risk = k * a[:, None]
                stop = e[:, None] - sgn * risk
                tgt = e[:, None] + sgn * MENU_TP_X * risk
                hit_sl = (lw <= stop) if sgn > 0 else (hw >= stop)
                hit_tp = (hw >= tgt) if sgn > 0 else (lw <= tgt)
                big = H + 1
                j_sl = np.where(hit_sl.any(axis=1), hit_sl.argmax(axis=1), big)
                j_tp = np.where(hit_tp.any(axis=1), hit_tp.argmax(axis=1), big)
                sl_first = j_sl <= j_tp                      # stop before target inside the same bar
                j = np.minimum(j_sl, j_tp)
                timed = j == big
                gross = np.where(timed, sgn * (c[1 + H - 1: 1 + H - 1 + n_st] - e) / (k * a), np.where(sl_first, -1.0, MENU_TP_X))
                j_idx = np.where(timed, H - 1, j)
                per_r = e / (k * a)
                cost = (fs + fnd * (held[j_idx] / win_h)) * per_r
                net = (gross - cost)[ok]
                if net.size == 0:
                    continue
                out.append([symbol, tf, side, int(H), float(k), int(net.size), max(1, int(net.size) // int(H)), _r6(float(net.mean())),
                            _r6(float(np.mean((~timed & ~sl_first)[ok]))), _r6(float(np.mean((~timed & sl_first)[ok]))),
                            _r6(float(cost[ok].mean()))])
    return out


def candidate_menu_block(universe: List[dict], by_tf: Dict[str, Dict[str, Optional[List[Bar]]]], cutoff: datetime,
                         lookback: int = DEFAULT_LOOKBACK) -> Optional[dict]:
    """DESK-CANDIDATE-MENU (operator 2026-12-06 via manager 06a): the structures the desk may propose, each PRICED. For the six desk perps x
    timeframe (15m, 1h, 4h) x side x horizon x stop geometry (1.5 / 3 / 4 ATR, target 2x), the UNCONDITIONAL net R of the bracket (any bar is a
    start: a base rate for the STRUCTURE, not a setup signal). ``confirmed_cells`` is the slot for setup-conditional cells that cleared a
    pre-registered, held-out test (row DESK-SCAN-EDGE-TABLES QW1); it is empty until one does. Columnar: one header, short rows (packet size)."""
    rows: List[list] = []
    for u in universe:
        sym = u["symbol"]
        if sym not in DESK_PERPS:
            continue
        for tf in MENU_HORIZONS:
            raw = (by_tf.get(tf) or {}).get(sym)
            bars = closed_before(raw, tf, cutoff) if raw else None
            if bars:
                rows += _menu_rows(sym, tf, bars, lookback)
    if not rows:
        return None
    return {"source": GENERATOR, "read_state": "read", "kind": "unconditional_structure_base_rate",
            "bracket": f"entry at the signal bar close; stop k x ATR14; target {MENU_TP_X:g} x the stop distance; time stop at the horizon; stop before target inside a bar; net of the full cost stack",
            "columns": ["symbol", "timeframe", "side", "horizon_bars", "sl_atr", "n", "n_indep", "mean_r", "p_tp", "p_sl", "mean_cost_r"],
            "warning": ("TRAILING-WINDOW DRIFT, NOT A FORECAST: every bar of the last <= 1000 closed bars is a start, so starts overlap and `n` overstates the "
                        "evidence; `n_indep` = n // horizon is the number of NON-overlapping starts. A short that looks positive in a falling window is the window's "
                        "drift (d35c-01: the packet's own positive trailing base-rate did not predict the next 12 / 48 bars). Only `confirmed_cells` is evidence."),
            "n_floor": N_FLOOR, "rows": rows,
            "confirmed_cells": {"read_state": "none_confirmed",
                                "note": "setup-conditional cells that cleared a pre-registered, held-out test (DESK-SCAN-EDGE-TABLES QW1); none yet",
                                "rows": []}}


EVIDENCE_DIR = REPO / "comms" / "strategy_evidence"
EVIDENCE_MIN_N = 5          # a record with fewer OOS trades than this is not shown (it cannot support any statement)
EVIDENCE_N_FLOOR = N_FLOOR  # the same operator threshold: named evidence needs n >= 30


def evidence_block(symbols: Sequence[str], evidence_dir: Optional[Path] = None, cells: Optional[List[dict]] = None) -> Optional[dict]:
    """EVIDENCE THE DESK MAY NAME (row DESK-SCAN-EDGE-TABLES, operator 2026-12-06 via manager 06b: the desk must be GIVEN the structure and data
    it needs to cite evidence for a positive expected R; the evidence rules themselves do not change).

    ``records``: every committed Stage-0 / backtest record (comms/strategy_evidence/<leg>.json, the harness's out-of-sample time-fold read, net of the
    full cost stack) whose symbol is in this packet's universe: record path, strategy, timeframe, harness, n, mean net R per trade, sum, folds, fidelity,
    coverage, whether its parameters were chosen on a window DISJOINT from the one it was graded on (``held_out``; ``param_selection`` quotes the
    record), and whether n meets the packet's n floor. It is evidence about THAT STRATEGY's signal: cite it only when the setup you propose is that
    strategy's signal. ``confirmed_cells``: setup-conditional cells released through comms/desk/conditional_cells.json (validated; a bad file
    releases nothing). None when nothing is readable."""
    d = Path(evidence_dir) if evidence_dir is not None else EVIDENCE_DIR
    syms = set(symbols)
    recs: List[dict] = []
    try:
        files = sorted(d.glob("*.json"))
    except OSError:
        files = []
    for f in files:
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(r, dict) or r.get("symbol") not in syms or r.get("coverage_state") != "measured":
            continue
        n = r.get("n_trades_oos")
        if not isinstance(n, int) or n < EVIDENCE_MIN_N:
            continue
        prov = r.get("param_selection_provenance")
        held_out = bool(prov) and prov != "not_established" and not str(prov).startswith("not_")
        # evidence_grade (manager 06b 2026-12-06, the operator's "slightly lighter evidence" mandate): held_out = parameters chosen on a window disjoint from the
        # graded one; oos_folds = graded on out-of-sample time folds but the parameter selection is not established (lighter); in_sample = neither (not admissible)
        grade = "held_out" if held_out else ("oos_folds" if r.get("basis") == "harness_timefolds" else "in_sample")
        mean = r.get("expectancy_r_oos")
        recs.append({"record": f"comms/strategy_evidence/{f.name}", "strategy": r.get("strategy"), "symbol": r.get("symbol"), "timeframe": r.get("timeframe"),
                     "harness": r.get("basis"), "n": n, "mean_r_net": r.get("expectancy_r_oos"), "sum_r_net": r.get("net_r_oos"), "folds": r.get("folds"),
                     "fidelity": r.get("fidelity"), "held_out": held_out, "evidence_grade": grade,
                     "admissible": bool(grade in ("held_out", "oos_folds") and n >= EVIDENCE_N_FLOOR and isinstance(mean, (int, float)) and mean > 0),
                     "param_selection": (str(prov)[:160] if prov is not None else None), "meets_n_floor": n >= EVIDENCE_N_FLOOR})
    recs.sort(key=lambda x: (str(x["symbol"]), -x["n"]))
    if cells is None:
        try:
            import desk_conditional_cells as dcc
            cells = dcc.load()
        except Exception:  # allow-silent: an unreadable cells file releases nothing; the block still reports the records
            cells = []
    if not recs and not cells:
        return None
    return {"source": GENERATOR, "read_state": "read", "kind": "named_evidence",
            "use": ("Name a record here when your setup is that strategy's signal; say what is missing when it is not (n below the floor of 30, "
                    "held_out false = the record's parameters were not shown to be chosen on a disjoint window, a different horizon). "
                    "mean_r_net is the strategy's out-of-sample expectancy per trade net of cost, NOT a base rate and NOT your setup's."),
            "n_floor": EVIDENCE_N_FLOOR, "records": recs,
            "confirmed_cells": {"read_state": "released" if cells else "none_confirmed", "cells": cells}}


def recent_bars_block(universe: List[dict], by_tf: Dict[str, Dict[str, Optional[List[Bar]]]], cutoff: datetime,
                      n: int = RECENT_BARS_N, tfs: Sequence[str] = RECENT_BARS_TFS) -> Dict[str, Dict[str, List[List[float]]]]:
    """The last ``n`` CLOSED bars (before the cutoff) per timeframe in ``tfs`` for the six desk perps, as [open_time, o, h, l, c] rows, oldest
    first: the shape of a 15m / 1h / 4h structure the desk is asked to trade (DESK-MULTI-TIMEFRAME-INTRADAY). A symbol or timeframe without
    candles is simply absent (the missing_inputs list already names a failed candle read); nothing here is a signal."""
    out: Dict[str, Dict[str, List[List[float]]]] = {}
    for u in universe:
        sym = u["symbol"]
        if sym not in DESK_PERPS:
            continue
        for xtf in tfs:
            raw = (by_tf.get(xtf) or {}).get(sym)
            bars = closed_before(raw, xtf, cutoff) if raw else None
            if bars:
                out.setdefault(sym, {})[xtf] = [[b["time"], b["open"], b["high"], b["low"], b["close"]] for b in bars[-n:]]
    return out


def build_scan_packet(*, cutoff: datetime, tf: str, universe: List[dict], candles: Dict[str, Optional[List[Bar]]],
                      horizons: Sequence[int] = DEFAULT_HORIZONS, lookback: int = DEFAULT_LOOKBACK,
                      system_book: Optional[List[dict]] = None, near_signals: Optional[List[dict]] = None,
                      desk_book: Optional[List[dict]] = None, light: Optional[List[dict]] = None,
                      extras: Optional[Dict[str, dict]] = None, built_at: Optional[datetime] = None,
                      mode: str = "live", unread_why: Optional[Dict[str, str]] = None,
                      near_signals_why: Optional[str] = None, near_signals_scope: Optional[dict] = None,
                      near_signals_state: Optional[str] = None,
                      extra_candles: Optional[Dict[str, Dict[str, Optional[List[Bar]]]]] = None,
                      extra_horizons: Optional[Dict[str, Sequence[int]]] = None) -> dict:
    """Pure: everything is injected. `candles[symbol]` = bars of `tf` (any extent; bars at or after the
    cutoff are dropped here) or None when the read failed. `system_book` / `near_signals` /
    `desk_book` / `light` = None means could-not-look, [] means read-and-empty. `near_signals` comes from
    scripts/ops/desk_near_signals.py and is passed ONLY when every rostered leg x symbol was looked at (else None
    plus `near_signals_why`, which names the unlooked legs and the N-of-M denominator)."""
    if tf not in TF_SECONDS:
        raise ValueError(f"timeframe {tf!r} not in {sorted(TF_SECONDS)}")
    built_at = built_at or datetime.now(timezone.utc)
    missing: List[str] = []
    extras = extras or {}
    why = {"system_book": "open-package read failed", "desk_book": "desk records unreadable", **(unread_why or {})}
    rows, hist = [], []
    for u in universe:
        sym = u["symbol"]
        raw = candles.get(sym)
        bars = closed_before(raw, tf, cutoff) if raw else None
        if raw is None:
            _missing_block(missing, f"universe.{sym}.candles", "candle read failed")
        rows.append(universe_row(sym, u["venue"], u["classes"], tf, bars, cutoff, missing, **extras.get(sym, {})))
        if bars:
            hist += base_rates(sym, tf, bars, horizons, lookback)
    extra_tfs: List[str] = []
    for xtf, by_sym in (extra_candles or {}).items():
        if xtf == tf or xtf not in TF_SECONDS:
            continue
        xh = (extra_horizons or EXTRA_TIMEFRAMES).get(xtf, ())
        only = EXTRA_TF_SYMBOLS.get(xtf)
        got = 0
        for u in universe:
            if only is not None and u["symbol"] not in only:
                continue                      # a restricted timeframe is built for its named symbols only (size budget), not a defect
            xraw = (by_sym or {}).get(u["symbol"])
            xbars = closed_before(xraw, xtf, cutoff) if xraw else None
            if xbars:
                hist += base_rates(u["symbol"], xtf, xbars, xh, lookback)
                got += 1
            else:
                _missing_block(missing, f"history.{xtf}.{u['symbol']}", f"no {xtf} candles for base rates")
        if got:
            extra_tfs.append(xtf)
    if light is None:
        _missing_block(missing, "universe.light_tier", "no venue-listing read: venue-listed symbols outside the pull lists are not shown")
    else:
        pulled = {r["symbol"] for r in rows}
        rows += [light_row(x) for x in light if x["symbol"] not in pulled]
    if system_book is None:
        sb = {"read_state": "could_not_look", "near_signals_read_state": "could_not_look", "items": None}
        _missing_block(missing, "system_book", why["system_book"])
        _missing_block(missing, "system_book.near_signals", "no open-package read")
    else:
        items = list(system_book)
        if near_signals is None:
            ns = "could_not_look"
            _missing_block(missing, "system_book.near_signals", near_signals_why or "not computed (pass near_signals from scripts/ops/desk_near_signals.py)")
        else:
            ns = near_signals_state or "read"
            if ns == "partial":
                _missing_block(missing, "system_book.near_signals", near_signals_why or "partial: some legs were not looked at")
            items += near_signals
        sb = {"read_state": "read", "near_signals_read_state": ns, "items": items}
        if ns in ("read", "partial") and near_signals_scope:
            sb["near_signals_scope"] = near_signals_scope
    if desk_book is None:
        db = {"read_state": "could_not_look", "items": None}
        _missing_block(missing, "desk_book", why["desk_book"])
    else:
        db = {"read_state": "read", "items": desk_book}
    _missing_block(missing, "ml", "served heads are not read by the scan builder yet")
    hist_block = {"source": GENERATOR, "read_state": "read" if hist else "could_not_look",
                  "population": (f"per symbol: up to {lookback} closed {tf} bars before info_cutoff_at "
                                 f"(timeframes {[tf] + extra_tfs}, each row names its own; the candle read returns <= 1000); "
                                 f"pairs whose forward close is also before the cutoff") if hist else None,
                  "n_floor": N_FLOOR, "net_of_full_cost_stack": True if hist else None,
                  "cost_policy": ("execution_costs.resolve_cost_policy(symbol) slippage+funding, "
                                  "profile_loader.roundtrip_fee_bps_for fee (None -> DEFAULT_FEE_BPS_ROUNDTRIP)") if hist else None,
                  "r_unit": "atr_stop_1x", "rows": hist}
    cm = candidate_menu_block(universe, {tf: candles, **{k: v for k, v in (extra_candles or {}).items() if k != tf}}, cutoff, lookback)
    if cm:
        hist_block["candidate_menu"] = cm
    ev = evidence_block([u["symbol"] for u in universe])
    if ev:
        hist_block["evidence"] = ev
    rb = recent_bars_block(universe, {tf: candles, **{k: v for k, v in (extra_candles or {}).items() if k != tf}}, cutoff)
    if rb:
        hist_block["recent_bars"] = rb
    if "1d" in (extra_candles or {}) and tf != "1d":
        hist_block["geometry_prior"] = geometry_prior_block(universe, extra_candles["1d"], cutoff)
        hist_block["today_so_far"] = today_so_far_block(universe, candles, extra_candles["1d"], tf, cutoff)
    if not hist:
        _missing_block(missing, "history", "no symbol had candles for base rates")
    stamp = cutoff.strftime("%Y%m%dT%H%MZ")
    p = {"schema_version": 2,
         "meta": {"packet_id": f"DP-{stamp}-scan-{tf}", "packet_kind": "scan", "packet_version": 3, "mode": mode,
                  "built_at": _iso(max(built_at, cutoff)), "info_cutoff_at": _iso(cutoff),
                  "generator": GENERATOR, "missing_inputs": missing},
         "universe": rows, "system_book": sb, "desk_book": db, "history": hist_block, "ml": []}
    p["features_at_review"] = cdr.project_scan_features(p)
    return p


# ----------------------------------------------------------------------------- masking (historical mode)

def mask_packet(p: dict) -> Tuple[dict, dict]:
    """(masked packet, unmask key). Symbols -> ASSET_nn, prices rebased so each last close is 100,
    time anchored at MASK_ANCHOR, volume/calendar withheld. R-unit fields (ATR distances, base rates)
    are scale-free and kept. The key never travels with the packet."""
    m = json.loads(json.dumps(p))
    real_cut = m["meta"]["info_cutoff_at"]
    alias = {u["symbol"]: f"ASSET_{i + 1:02d}" for i, u in enumerate(m["universe"])}
    m["meta"]["mode"] = "historical_masked"
    m["meta"]["info_cutoff_at"] = m["meta"]["built_at"] = _iso(MASK_ANCHOR)
    digest = hashlib.sha256(f"{real_cut}|{m['universe'] and m['universe'][0]['symbol']}".encode()).hexdigest()[:10]
    m["meta"]["packet_id"] = f"DP-{MASK_ANCHOR.strftime('%Y%m%dT%H%MZ')}-scan-{digest}"
    miss = []
    for x in m["meta"]["missing_inputs"]:
        for s, a in alias.items():
            x = x.replace(f"universe.{s}.", f"universe.{a}.")
        miss.append(x)
    scale = {}
    for u in m["universe"]:
        s, a = u["symbol"], alias[u["symbol"]]
        f = 100.0 / u["last_close"] if u["last_close"] else None
        scale[s] = f
        u["symbol"] = a
        u["venue"] = "masked"
        u["venue_class"] = "masked:" + u["venue_class"].split(":")[-1]
        if f is not None:
            u["last_close"] = 100.0
            u["atr"] = _r6(u["atr"] * f) if u["atr"] is not None else None
            for k in ("high", "low"):
                if u["swing"][k] is not None:
                    u["swing"][k] = _r6(u["swing"][k] * f)
        u.pop("market", None)  # the asset class and open/closed state date and identify the masked asset
        u["last_close_at"] = u["last_close_age_s"] = None  # a real date, and an age that betrays a closed market: withheld like `market`
        if u["volume_24h"] is not None:
            u["volume_24h"] = None
            miss.append(f"universe.{a}.volume_24h: masked")
        if u["calendar"]["read_state"] == "read":
            u["calendar"] = {"read_state": "could_not_look", "events_next_bar": None}
            miss.append(f"universe.{a}.calendar: masked (event names date the packet)")
    for r in m["history"]["rows"]:
        r["symbol"] = alias.get(r["symbol"], r["symbol"])
    for book in ("system_book", "desk_book"):
        for it in m[book]["items"] or []:
            sym = it["symbol"]
            it["symbol"] = alias.get(sym, "ASSET_XX")
            if book == "system_book":
                it["order_package_id"] = None if it["status"] == "near_signal" else "masked"
            for k in ("entry", "sl", "tp"):          # desk_book open items carry the live bracket too: the same price scale
                if it.get(k) is not None and scale.get(sym):
                    it[k] = _r6(it[k] * scale[sym])
    m["meta"]["missing_inputs"] = miss
    if m["history"].pop("evidence", None) is not None:   # records are keyed by real symbols and strategy names
        m["meta"]["missing_inputs"].append("history.evidence: masked (real symbols)")
    if m["history"].pop("candidate_menu", None) is not None:   # symbols are keys of its rows: a masked packet carries none
        m["meta"]["missing_inputs"].append("history.candidate_menu: masked (real symbols)")
    if m["history"].pop("recent_bars", None) is not None:   # real bar times and prices: a masked packet carries none
        m["meta"]["missing_inputs"].append("history.recent_bars: masked (real times and prices)")
    m["history"]["population"] = "masked: up to the lookback of closed bars before the cutoff"
    m["features_at_review"] = cdr.project_scan_features(m)
    key = {"packet_id": m["meta"]["packet_id"], "real_info_cutoff_at": real_cut,
           "alias": {a: s for s, a in alias.items()}, "price_scale": {alias[s]: f for s, f in scale.items()}}
    return m, key


# ----------------------------------------------------------------------------- IO (CLI only)

def _bars_from_df(df) -> List[Bar]:
    out = []
    for _, r in df.iterrows():
        out.append({"time": int(r["timestamp"].timestamp()), "open": float(r["open"]), "high": float(r["high"]),
                    "low": float(r["low"]), "close": float(r["close"])})
    return out


def candles_from_dir(d: Path, symbols: Iterable[str], tf: str) -> Dict[str, Optional[List[Bar]]]:
    """<SYMBOL>_<tf>.{csv,jsonl,parquet} via the repo's ONE candle reader (scripts/candle_io.py)."""
    import candle_io

    out: Dict[str, Optional[List[Bar]]] = {}
    for s in symbols:
        f = next((d / f"{s}_{tf}.{ext}" for ext in ("csv", "jsonl", "parquet") if (d / f"{s}_{tf}.{ext}").exists()), None)
        try:
            out[s] = _bars_from_df(candle_io.load_candles(str(f))) if f else None
        except Exception:  # allow-silent: a failed read is None -> named in missing_inputs
            out[s] = None
    return out


def candles_from_api(symbols: Iterable[str], tf: str, limit: int = 1000) -> Dict[str, Optional[List[Bar]]]:
    """The bot's public candle route (the one live_review_packet reads)."""
    from live_review_packet import _public

    out: Dict[str, Optional[List[Bar]]] = {}
    for s in symbols:
        try:
            d = None
            for attempt in range(3):  # the public route answers 502 / stalls intermittently: bounded retry, then the pair stays unread
                try:
                    d = _public(f"api/bot/candles?symbol={s}&interval={tf}&limit={limit}")
                    break
                except Exception:  # allow-silent: retried; the final failure is raised below
                    if attempt == 2:
                        raise
                    time.sleep(2.0 * (attempt + 1))
            out[s] = d.get("candles") or None if not d.get("error") else None
            if out[s] is None:
                print(f"desk_scan_packet: candle read {s} {tf} limit={limit}: route answered with no candles "
                      f"(error={str(d.get('error'))[:100]!r} stale={d.get('stale')})", file=sys.stderr)
        except Exception as exc:  # the pair stays unread (named in missing_inputs); the cause is logged, never silent
            print(f"desk_scan_packet: candle read {s} {tf} limit={limit} FAILED: {type(exc).__name__}: {str(exc)[:120]}", file=sys.stderr)
            out[s] = None
    return out


def _load_cfg() -> Tuple[Dict[str, dict], Dict[str, Any]]:
    from src.config.accounts_loader import load_accounts_dict
    from src.config.symbol_sets import load_strategies_cfg

    return load_accounts_dict(), load_strategies_cfg()


def validate(p: dict) -> List[str]:
    return cdr.packet_problems(p, json.loads(cdr.PACKET_SCHEMA.read_text()))


BOOK_RETRY_DELAYS_S = (5, 15)   # DESK-PACKET-OPEN-POSITIONS-NULL: waits between the 3 attempts (the trader restarts in <75 s)


def read_system_book_with_retry(collect_fn, attempts: int = 3, delays: Sequence[float] = BOOK_RETRY_DELAYS_S,
                                sleep_fn=time.sleep, log=lambda m: print(m, file=sys.stderr),
                                from_snapshot=None):
    """Read the system book up to ``attempts`` times. Returns ``(items, None)`` or ``(None, why)``.

    DP-20261203T0602Z-scan-1h shipped open_positions=null after ONE failed positions read around a trader restart. A read
    that fails is retried (a restart window passes); if every attempt fails the packet is still built, with a
    ``BOOK UNREADABLE`` reason in missing_inputs (the wake then shows a warning). NO gate: the desk may still decide
    (operator 2026-12-03: "a bug that requires attention", not a gate)."""
    last = "no attempt made"
    for n in range(1, max(1, attempts) + 1):
        try:
            snap = collect_fn()
            errs = system_book_read_errors(snap)   # collect() records failed reads instead of raising
            if not errs:
                if n > 1:
                    log(f"desk_scan_packet: system book read succeeded on attempt {n}")
                return (from_snapshot or system_book_from_snapshot)(snap), None
            last = "; ".join(errs)
        except Exception as exc:  # allow-silent: retried, then named in missing_inputs
            last = f"{type(exc).__name__}: {str(exc)[:120]}"
        log(f"desk_scan_packet: system book read attempt {n}/{attempts} failed: {last}")
        if n < attempts:
            sleep_fn(delays[min(n - 1, len(delays) - 1)] if delays else 0)
    return None, f"BOOK UNREADABLE after {attempts} attempt(s): open-package read failed: {last}"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--timeframe", default="1h")
    ap.add_argument("--horizons", default=",".join(map(str, DEFAULT_HORIZONS)))
    ap.add_argument("--extra-timeframes", default=";".join(f"{k}:{','.join(map(str, v))}" for k, v in EXTRA_TIMEFRAMES.items()),
                    help="extra base-rate timeframes as tf:h1,h2;tf:h1 (default 4h and 1d); 'none' disables")
    ap.add_argument("--lookback", type=int, default=DEFAULT_LOOKBACK)
    ap.add_argument("--candles-dir", type=Path)
    ap.add_argument("--as-of", help="historical mode (always masked): ISO cutoff")
    ap.add_argument("--symbols", help="comma list: restrict the pulled universe (testing / a sampled offline run)")
    ap.add_argument("--decisions", type=Path, default=None,
                    help="decisions.jsonl to read the desk book from (default: comms/desk/decisions.jsonl); the VM passes the "
                         "desk/decisions branch copy so unresolved shadow proposals are seen")
    ap.add_argument("--book-attempts", type=int, default=3,
                    help="tries for the open-package (positions) read before the packet ships with the book unread (default 3)")
    ap.add_argument("--no-system-book", action="store_true", help="skip the open-package read (could_not_look)")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--write", action="store_true", help="live mode: write comms/desk/packets/<packet_id>.json")
    ap.add_argument("--mask-key-out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--trigger-json", help="an EVENT-TRIGGERED packet (src/runtime/desk_event_trigger.py): the JSON "
                    "{kind, symbol, bar, detail} recorded as meta.trigger; the packet id gains -<symbol>-<kind>")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    tf, horizons = a.timeframe, [int(x) for x in a.horizons.split(",") if x]
    historical = a.as_of is not None
    if historical and not a.mask_key_out:
        ap.error("--as-of requires --mask-key-out (the unmask key never travels with the packet)")
    if historical and a.write:
        ap.error("--write is for live packets; a historical packet goes to --out")
    cutoff = (datetime.fromisoformat(a.as_of.replace("Z", "+00:00")) if historical
              else datetime.now(timezone.utc).replace(second=0, microsecond=0))
    acc, strat = _load_cfg()
    eff, tradable_source = effective_accounts(acc)
    uni = pulled_universe(acc, strat, eff)
    print(f"tradable_by source: {tradable_source}", file=sys.stderr)
    if a.symbols:
        keep = set(a.symbols.split(","))
        uni = [u for u in uni if u["symbol"] in keep]
        uni += requested_outside_pull_lists(uni, [x for x in a.symbols.split(",") if x], eff)
    syms = [u["symbol"] for u in uni]
    candles = candles_from_dir(a.candles_dir, syms, tf) if a.candles_dir else candles_from_api(syms, tf)
    xh = {} if a.extra_timeframes == "none" else {
        k: tuple(int(x) for x in v.split(",") if x) for k, v in (it.split(":") for it in a.extra_timeframes.split(";") if it)}
    xh = {k: v for k, v in xh.items() if k != tf}
    xc_candles = {k: (candles_from_dir(a.candles_dir, [x for x in syms if k not in EXTRA_TF_SYMBOLS or x in EXTRA_TF_SYMBOLS[k]], k)
                      if a.candles_dir else candles_from_api([x for x in syms if k not in EXTRA_TF_SYMBOLS or x in EXTRA_TF_SYMBOLS[k]], k))
                  for k in xh}
    sb, ns, ns_why, sb_why, ns_scope, ns_state = None, None, None, None, None, None
    if not historical and not a.no_system_book:
        try:
            import desk_near_signals

            res = desk_near_signals.live_near_signals(cutoff, a.candles_dir)
            print(f"desk_scan_packet: near-signals: {res['denominator']}; read_state={res['read_state']}", file=sys.stderr)
            ns, ns_why = (res["items"], None if res["read_state"] == "read" else res["missing"]) if res["read_state"] != "could_not_look" else (None, res["missing"])
            ns_state = res["read_state"]
            ns_scope = res.get("scope")
        except Exception as exc:  # allow-silent: could_not_look, named in missing_inputs
            print(f"desk_scan_packet: near-signal read failed: {exc}", file=sys.stderr)
            ns_why = f"near-signal producer failed: {type(exc).__name__}: {str(exc)[:120]}"
        try:
            from live_review_packet import collect
            sb, sb_why = read_system_book_with_retry(lambda: collect(max_pages=1), attempts=a.book_attempts)
        except Exception as exc:  # allow-silent: could_not_look, named in missing_inputs
            print(f"desk_scan_packet: system book read failed: {exc}", file=sys.stderr)
            sb_why = f"BOOK UNREADABLE: could not import/run the positions read: {type(exc).__name__}: {str(exc)[:120]}"
    db = None if historical else desk_book_from_records(a.decisions or cdr.DECISIONS, cdr.OUTCOMES, cutoff)
    db_why = None
    if db is not None:
        if sb is None:  # the desk's open positions come from the open-package read: without it the desk book is half-known
            db, db_why = None, "desk open positions unreadable (the open-package read failed or was skipped)"
        else:
            db = db + desk_open_from_system_book(sb, a.decisions or cdr.DECISIONS)
    unread = ({"system_book": "not reconstructed point in time (historical mode)",
               "desk_book": "not reconstructed point in time (historical mode)"} if historical
              else {"system_book": "skipped (--no-system-book)"} if a.no_system_book
              else {"system_book": sb_why} if sb_why else None)
    if db_why:
        unread = {**(unread or {}), "desk_book": db_why}
    p = build_scan_packet(cutoff=cutoff, tf=tf, universe=uni, candles=candles, horizons=horizons,
                          lookback=a.lookback, system_book=sb, near_signals=ns, desk_book=db, unread_why=unread,
                          near_signals_why=ns_why, near_signals_scope=ns_scope, near_signals_state=ns_state,
                          extra_candles=xc_candles, extra_horizons=xh,
                          extras=None if historical else calendar_extras(syms, cutoff, tf))
    if a.trigger_json:
        trig = json.loads(a.trigger_json)
        p["meta"]["trigger"] = trig
        p["meta"]["packet_id"] += f"-{trig['symbol']}-{trig['kind']}"
    key = None
    if historical:
        p, key = mask_packet(p)
    problems = validate(p)
    if problems:
        print("desk_scan_packet: REFUSED -- the packet fails desk-records-guard:", file=sys.stderr)
        for x in problems:
            print(f"  ✗ {x}", file=sys.stderr)
        return 1
    text = json.dumps(p, indent=1, sort_keys=True) + "\n"
    dest = (PACKETS_DIR / f"{p['meta']['packet_id']}.json") if a.write else a.out
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
        print(f"desk_scan_packet: wrote {dest} (sha {cdr.packet_sha(p)[:12]}; {len(p['universe'])} symbols, "
              f"{len(p['history']['rows'])} base-rate rows, {len(p['meta']['missing_inputs'])} missing inputs)")
    else:
        sys.stdout.write(text)
    if key is not None:
        a.mask_key_out.parent.mkdir(parents=True, exist_ok=True)
        a.mask_key_out.write_text(json.dumps(key, indent=1, sort_keys=True) + "\n")
    return 0


# ----------------------------------------------------------------------------- self-test

def _walk(n: int, start: float, step: float, t0: int, sec: int, seed: int = 7) -> List[Bar]:
    """Deterministic synthetic bars (a test fixture only; never a packet input outside --self-test)."""
    import random

    rnd = random.Random(seed)
    out, px = [], start
    for i in range(n):
        o = px
        c = max(0.01, o + rnd.uniform(-1.0, 1.0) * step + step * 0.05)
        out.append({"time": t0 + i * sec, "open": o, "high": max(o, c) + step * 0.3,
                    "low": min(o, c) - step * 0.3, "close": c})
        px = c
    return out


def _self_test() -> int:
    ok = True

    def expect(label: str, cond: bool) -> None:
        nonlocal ok
        print(f"  {'PASS' if cond else 'FAIL'}  {label}")
        ok &= bool(cond)

    sec = TF_SECONDS["1h"]
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = _walk(600, 100.0, 1.0, t0, sec)
    cutoff = datetime.fromtimestamp(t0 + 500 * sec, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper", "real_money"]},
           {"symbol": "SPY", "venue": "alpaca", "classes": ["paper"]},
           {"symbol": "NODATA", "venue": "bybit", "classes": ["paper"]}]
    sb = [{"order_package_id": "pkg-1", "leg": "example", "symbol": "ETHUSDT", "side": "long", "timeframe": "4h",
           "status": "open", "bars_to_signal": None, "entry": 100.0, "sl": 95.0, "tp": 110.0}]
    p = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": bars, "SPY": bars, "NODATA": None},
                          horizons=(4, 12), lookback=300, system_book=sb, desk_book=[],
                          light=[{"symbol": "NEWUSDT", "venue": "bybit", "volume_24h": 1e6, "spread_bps": 8.0}],
                          built_at=cutoff + timedelta(seconds=30))
    expect("a live scan packet passes desk-records-guard", validate(p) == [])
    expect("features_at_review is the guard's projection", p["features_at_review"] == cdr.project_scan_features(p))
    eth = next(u for u in p["universe"] if u["symbol"] == "ETHUSDT")
    expect("last_close is the last bar CLOSED before the cutoff (bar 499), not one after",
           eth["last_close"] == bars[499]["close"])
    expect("last_close names when its bar closed and its age at the cutoff (DESK-PACKET-DEFECTS-1204 b)",
           eth["last_close_at"] == _iso(cutoff) and eth["last_close_age_s"] == 0)
    stale = universe_row("SPY", "alpaca", ["paper"], "1h", bars[:400], cutoff, [])
    expect("an off-hours ETF's stale prior-session close carries its as-of: bar 399 closed 100 h before the cutoff",
           stale["last_close"] == bars[399]["close"] and stale["last_close_age_s"] == 100 * 3600
           and stale["last_close_at"] == _iso(datetime.fromtimestamp(t0 + 400 * sec, tz=timezone.utc)))
    nodata = universe_row("NODATA", "bybit", ["paper"], "1h", None, cutoff, [])
    expect("no closed bar: the as-of is null, never zero", nodata["last_close_at"] is None and nodata["last_close_age_s"] is None)
    expect("a non-perp's funding is not_applicable", next(u for u in p["universe"] if u["symbol"] == "SPY")["funding"]["read_state"] == "not_applicable")
    expect("a failed candle read is null AND named, never zero",
           next(u for u in p["universe"] if u["symbol"] == "NODATA")["last_close"] is None
           and any(m.startswith("universe.NODATA.last_close") for m in p["meta"]["missing_inputs"]))
    expect("the light tier carries only ticker, volume and spread",
           next(u for u in p["universe"] if u["symbol"] == "NEWUSDT")["atr"] is None)
    expect("near-signals not passed are could_not_look and named, not an empty read",
           p["system_book"]["near_signals_read_state"] == "could_not_look"
           and any(m.startswith("system_book.near_signals") for m in p["meta"]["missing_inputs"]))
    ns_item = {"order_package_id": None, "leg": "example_trend_1d", "symbol": "ETHUSDT", "side": "long", "timeframe": "1d",
               "status": "near_signal", "bars_to_signal": 1, "entry": None, "sl": None, "tp": None}
    pn = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni[:1], candles={"ETHUSDT": bars}, horizons=(4,), lookback=300,
                           system_book=sb, near_signals=[ns_item], desk_book=[], built_at=cutoff)
    expect("injected near-signals read: items on the system book, guard-valid, counted in the features",
           pn["system_book"]["near_signals_read_state"] == "read" and validate(pn) == []
           and pn["features_at_review"]["n_near_signals"] == 1)
    pw = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni[:1], candles={"ETHUSDT": bars}, horizons=(4,), lookback=300,
                           system_book=sb, near_signals=None, desk_book=[], built_at=cutoff,
                           near_signals_why="25 of 27 rostered leg x symbol looked; not looked: a/B (no candles)")
    expect("a partial near-signal look names the denominator and the unlooked legs",
           validate(pw) == [] and any(m.startswith("system_book.near_signals") and "25 of 27" in m for m in pw["meta"]["missing_inputs"]))
    rows = {(r["symbol"], r["side"], r["horizon_bars"]): r for r in p["history"]["rows"]}
    expect("base rates per symbol x side x horizon", len(rows) == 2 * 2 * 2)
    r = rows[("ETHUSDT", "long", 4)]
    s = rows[("ETHUSDT", "short", 4)]
    expect("long and short pay the SAME cost (mean_long + mean_short = -2 x mean_cost)",
           abs((r["mean_r"] + s["mean_r"]) + 2 * r["mean_cost_r"]) < 1e-5)
    expect("costs are charged (mean_cost_r > 0, net of the full cost stack)", r["mean_cost_r"] > 0)
    expect("SPY's cost is not the perp policy (non-perp slippage, commission-free fee resolves)",
           rows[("SPY", "long", 4)]["mean_cost_r"] != r["mean_cost_r"])
    # point in time: bars after the cutoff must not move any number
    shocked = bars[:500] + [dict(b, close=b["close"] * 3, high=b["high"] * 3) for b in bars[500:]]
    p2 = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni, candles={"ETHUSDT": shocked, "SPY": bars, "NODATA": None},
                           horizons=(4, 12), lookback=300, system_book=sb, desk_book=[],
                           light=[{"symbol": "NEWUSDT", "venue": "bybit", "volume_24h": 1e6, "spread_bps": 8.0}],
                           built_at=cutoff + timedelta(seconds=30))
    expect("POINT IN TIME: rewriting every bar after the cutoff changes nothing", cdr.packet_sha(p) == cdr.packet_sha(p2))
    # a forward close on the cutoff boundary: n counts only pairs fully before the cutoff
    kept = min(500, 300 + 12 + ATR_PERIOD + 1)  # closed bars before the cutoff, trimmed to the lookback window
    expect("n counts only (t, t+h) pairs whose forward close is before the cutoff, with an ATR at t",
           r["n"] == kept - 4 - ATR_PERIOD and rows[("ETHUSDT", "long", 12)]["n"] == kept - 12 - ATR_PERIOD)
    # could-not-look books
    p3 = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni[:1], candles={"ETHUSDT": bars}, horizons=(4,),
                           lookback=300, system_book=None, desk_book=None, built_at=cutoff)
    expect("unread system/desk books are null, named and still guard-valid",
           p3["system_book"]["items"] is None and p3["desk_book"]["items"] is None and validate(p3) == [])
    # masking
    m, key = mask_packet(p)
    blob = json.dumps(m)
    expect("a masked packet passes desk-records-guard", validate(m) == [])
    expect("masked: no real symbol appears anywhere in the packet",
           not any(s in blob for s in ("ETHUSDT", "SPY", "NEWUSDT", "NODATA")))
    expect("masked: no real date appears (the cutoff is anchored)", "2026-" not in blob and m["meta"]["mode"] == "historical_masked")
    meth = next(u for u in m["universe"] if key["alias"][u["symbol"]] == "ETHUSDT")
    expect("masked: prices rebased (every last close 100 or null), R-unit distances unchanged",
           all(u["last_close"] in (100.0, None) for u in m["universe"])
           and meth["swing"]["dist_high_atr"] == eth["swing"]["dist_high_atr"])
    expect("masked: base rates are unchanged (scale-free R)",
           [x["mean_r"] for x in m["history"]["rows"]] == [x["mean_r"] for x in p["history"]["rows"]])
    expect("the unmask key maps every alias back and holds the real cutoff",
           set(key["alias"].values()) == {"ETHUSDT", "SPY", "NODATA", "NEWUSDT"} and key["real_info_cutoff_at"] == p["meta"]["info_cutoff_at"])
    # CLI refuses an unmasked historical packet path without a key file
    try:
        main(["--as-of", "2026-01-02T00:00:00Z", "--out", "/dev/null"])
        expect("--as-of without --mask-key-out is refused", False)
    except SystemExit as e:
        expect("--as-of without --mask-key-out is refused", e.code == 2)
    # the CLI's candle-dir reader goes through scripts/candle_io.py and yields bars
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "ETHUSDT_1h.csv"
        f.write_text("timestamp,open,high,low,close\n" + "".join(
            f"{datetime.fromtimestamp(b['time'], tz=timezone.utc).isoformat()},{b['open']},{b['high']},{b['low']},{b['close']}\n"
            for b in bars[:50]))
        got = candles_from_dir(Path(d), ["ETHUSDT", "MISSING"], "1h")
        expect("candles_from_dir reads a candle_io CSV into bars (and None for an absent file)",
               got["MISSING"] is None and got["ETHUSDT"] is not None and len(got["ETHUSDT"]) == 50
               and got["ETHUSDT"][0]["time"] == bars[0]["time"] and abs(got["ETHUSDT"][-1]["close"] - bars[49]["close"]) < 1e-9)
    # desk book from records
    with tempfile.TemporaryDirectory() as d:
        dec, oc = Path(d) / "decisions.jsonl", Path(d) / "outcomes.jsonl"
        e = cdr.GOOD_ENTRY_DECISION
        dec.write_text(json.dumps(e) + "\n")
        oc.write_text("")
        now = cdr._ts(e["info_cutoff_at"]) + timedelta(hours=1)
        expect("an unresolved shadow proposal inside good_till is on the desk book",
               [i["decision_id"] for i in desk_book_from_records(dec, oc, now)] == [e["decision_id"]])
        expect("...and off it once good_till_bars has passed", desk_book_from_records(dec, oc, now + timedelta(hours=5)) == [])
        oc.write_text(json.dumps(cdr.GOOD_OUTCOME) + "\n")
        expect("...and off it once an outcome row exists", desk_book_from_records(dec, oc, now) == [])
    # the pulled universe follows the UNION rule and skips opted-out accounts
    acc = {"a1": {"exchange": "bybit", "account_class": "paper", "symbols": ["BTCUSDT"], "strategies": ["leg_x"]},
           "a2": {"exchange": "alpaca", "account_class": "real_money", "symbols": ["SPY"], "strategies": []},
           "a3": {"exchange": "bybit", "account_class": "real_money", "symbols": ["BTCUSDT"], "strategies": None}}
    u = pulled_universe(acc, {"leg_x": {"symbols": ["SOLUSDT"]}})
    expect("universe = UNION(declared, roster-implied); an opted-out account contributes nothing",
           [x["symbol"] for x in u] == ["BTCUSDT", "SOLUSDT"] and u[0]["classes"] == ["paper", "real_money"])
    # DP-20261119T2011Z: collect() records failed reads instead of raising; a blind read is not an empty book.
    class _Snap:
        def __init__(self, errors):
            self.errors = errors
    expect("an open-set read error is named (system book could_not_look, never an empty book)",
           system_book_read_errors(_Snap({"trades@0": "HTTP 502", "news": "HTTP 502"})) == ["trades@0: HTTP 502"])
    expect("...an unrelated read error (news) does not blind the book",
           system_book_read_errors(_Snap({"news": "HTTP 502", "prop_status:breakout_2": "x"})) == [])
    expect("...and a clean snapshot reads", system_book_read_errors(_Snap({})) == [])
    pb = build_scan_packet(cutoff=cutoff, tf="1h", universe=uni, candles={u["symbol"]: bars for u in uni}, horizons=(4, 12),
                           lookback=300, system_book=None, desk_book=[], built_at=cutoff,
                           unread_why={"system_book": "open-package read failed: trades@0: HTTP 502"})
    expect("...and the packet then carries system_book.read_state=could_not_look with the failed read named",
           pb["system_book"]["read_state"] == "could_not_look" and pb["system_book"]["items"] is None
           and any("trades@0" in m for m in pb["meta"]["missing_inputs"]))
    # DESK-PACKET-OPEN-POSITIONS-NULL: the read is retried; if it never reads, the reason says BOOK UNREADABLE (no gate)
    calls: List[int] = []

    def _flaky():
        calls.append(1)
        return _Snap({"trades@0": "HTTP 502"}) if len(calls) < 3 else _Snap({})
    slept: List[float] = []
    items, why = read_system_book_with_retry(lambda: _Snap({"trades@0": "HTTP 502"}), attempts=3, sleep_fn=slept.append,
                                             log=lambda m: None)
    expect("a book that never reads is retried (3 attempts, 2 waits) and named BOOK UNREADABLE, never an empty book",
           items is None and why and why.startswith("BOOK UNREADABLE after 3 attempt(s)") and "trades@0" in why and slept == [5, 15])
    items2, why2 = read_system_book_with_retry(lambda: (_ for _ in ()).throw(RuntimeError("boom")), attempts=2,
                                               sleep_fn=lambda s: None, log=lambda m: None)
    items3, why3 = read_system_book_with_retry(_flaky, attempts=3, sleep_fn=lambda s: None, log=lambda m: None,
                                               from_snapshot=lambda snap: [{"status": "open"}])
    expect("...a read that recovers on the 3rd attempt returns the book with no warning",
           why3 is None and items3 is not None and len(calls) == 3)
    expect("...a raising read is retried and named too", items2 is None and "RuntimeError: boom" in (why2 or ""))
    print("desk_scan_packet self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
