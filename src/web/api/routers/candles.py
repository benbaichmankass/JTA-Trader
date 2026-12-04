"""Tier-1 read: GET /api/bot/candles — OHLCV from the SAME exchange the
strategies trade the symbol on.

Routes per instrument via ``src.runtime.market_data.connector_for_symbol``
(BTCUSDT → Bybit, MES → Interactive Brokers, per ``config/instruments.yaml``)
and fetches through the canonical ``fetch_candles`` the signal builders use —
so the dashboard's chart shows exactly the candles the bot sees, instead of a
separate (and from Streamlit Cloud, flaky) Yahoo Finance feed.

Best-effort: any connector/fetch failure (e.g. MES when the IB account has no
``ib_port``) returns an empty ``candles`` list so the dashboard falls back to
its yfinance source. Results are cached briefly so repeated dashboard polls
don't hammer the exchange. Tier 1 — no auth, no secrets in the response.

Env dependency: the Bybit path honours ``BYBIT_TESTNET`` (unset = MAINNET in the
market-data builder since PROP-CANDLE-FEED-FIX, 2026-11-12; only an explicit
``true`` reads testnet). The ``ict-web-api`` unit carries ``BYBIT_TESTNET=false``.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import APIRouter, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/bot", tags=["bot"])

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000

# Dedicated SINGLE-worker executor for the (blocking) market-data fetch.
#
# The route handler is ``async`` so it runs on uvicorn's event loop. The
# IBKR path (MES) drives ib_insync's SYNCHRONOUS API, which internally calls
# ``loop.run_until_complete(...)`` — illegal on an already-running loop
# ("Cannot run the event loop while another loop is running"). Bybit (BTCUSDT)
# is plain sync HTTP and is unaffected, which is why only MES returned
# ``no_data``. Offloading the fetch to a worker thread gives ib_insync a
# thread with no running loop so its sync calls resolve. **max_workers=1** is
# load-bearing: the cached IB connection's socket transport is bound to one
# loop/thread, so every IB request must run on that same thread — a multi-
# worker pool would reintroduce the "Future attached to a different loop"
# hang. Serialization is fine here: the 10 s cache keeps real fetches rare.
_FETCH_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="candles-fetch")
# Native exchange timeframes the chart offers. Kept in sync with the
# dashboard's interval selector.
_ALLOWED_INTERVALS = {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"}

# In-process cache so pollers don't issue a fresh exchange call every tick.
#
# DESK-PACKET-DEFECTS-1204 (2026-12-04): desk trigger/scan packets were built with every candle read FAILED (no last_close, ATR,
# swing, base rates; near-signal probe 39/53) because Bybit answered `retCode 10006 "Too many visits"` to the VM's IP during a wake
# burst (journal 12:00:45-12:01:17Z; 387 candle calls in 6 min, 73% from 127.0.0.1) and the route turned each rate-limited read into
# an empty 200. Three route weaknesses made the burst worse and the failure silent: (1) the key included `limit`, so the same series was
# fetched up to five times (1000/200/120/60/30); (2) a 10 s TTL on every interval, although a 1h/4h/1d bar cannot change that fast;
# (3) a failed read returned [] even with a good series cached seconds earlier. So now: ONE cached series per (symbol, interval) that
# serves any smaller `limit`; a TTL that scales with the bar (floor 10 s, cap 120 s); a failed fetch is never cached as a result and
# serves the last good series, marked `stale`, for up to _STALE_MAX_S; a just-failed key is not re-hit for _NEG_TTL_S.
_CACHE: Dict[tuple, tuple[float, List[dict], int]] = {}   # (symbol, interval) -> (fetched_at, candles, fetched_limit)
_CACHE_TTL_S = 10.0                                         # the floor (1m bars; the dashboard poll loop)
_INTERVAL_S = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
_STALE_MAX_S = 900.0
_NEG_TTL_S = 3.0
_NEG: Dict[tuple, float] = {}


def _ttl_s(interval: str) -> float:
    """Cache lifetime for *interval*: a tenth of the bar, floored at 10 s and capped at 120 s (5m -> 30 s, 1h and up -> 120 s)."""
    return max(_CACHE_TTL_S, min(120.0, _INTERVAL_S.get(interval, 60) / 10.0))

# Reuse one exchange connector per symbol instead of building a fresh ccxt
# client (which loads markets) on every uncached request. With multiple polling
# dashboards (production + preview) hitting several intervals, rebuilding the
# client each call was needless load on the bot. Evicted on an empty fetch so a
# dead connector self-heals on the next request.
_CONNECTOR_CACHE: Dict[str, Any] = {}


# ML-UNIVERSE-RULE (2026-11-26): the venue classification moved to src/config/venue_capability.py so the order path
# (src/config/symbol_sets.py::leg_symbols) and these read-only routes share ONE answer. Re-exported here for callers.
from src.config import venue_capability as _vc  # noqa: E402


def _profiles() -> Dict[str, Any]:
    return _vc._profiles()


def classify(symbol: str, profiles: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[str]]:
    """Which venue answers for *symbol* (src/config/venue_capability.py::classify, the one definition)."""
    return _vc.classify(symbol, _profiles() if profiles is None else profiles)


def _routed_settings(symbol: str, settings: Dict[str, Any]) -> Dict[str, Any]:
    c = classify(symbol)
    if c["basis"] == "equity_shape_unprofiled":
        return dict(settings, EXCHANGE="alpaca")
    return settings


def _connector(symbol: str, settings: Dict[str, Any]):
    client = _CONNECTOR_CACHE.get(symbol)
    if client is None:
        from src.runtime.market_data import connector_for_symbol
        client = connector_for_symbol(symbol, _routed_settings(symbol, settings))  # may raise (e.g. IB w/o ib_port)
        _CONNECTOR_CACHE[symbol] = client
    return client


def _settings() -> Dict[str, Any]:
    """Connector settings from the process env (same vars the trader uses).

    IB_MD_CLIENT_ID pins a DEDICATED IB clientId for the dashboard's
    read-only candle fetcher so it never collides with the live trader's IB
    sockets. The trader uses the exec client (ib_client_id, 497) + its
    market-data offset (exec+1 = 498); a logged-out web-api used to error
    before opening any IB socket, so nothing contended for 498. Once the
    fetch actually connects (the event-loop fix), the web-api would grab 498
    and the trader's MES market-data calls fail with IB error 326 ("client id
    already in use"), starving every MES strategy of candles. Reserving 600
    here (override via the IB_MD_CLIENT_ID env on the ict-web-api unit) keeps
    the dashboard's data socket disjoint from the trader's 497/498.

    ⚠️ **THE ``"600"`` LITERAL IS DEFENCE-IN-DEPTH. DO NOT "TIDY" IT AWAY AS
    DUPLICATION** (operator decision 2026-08-25, after it was proposed for
    removal and the proposal was withdrawn on this reasoning).

    The env IS now provisioned — ``IB_MD_CLIENT_ID=600`` in
    ``/etc/ict-trader/web-api.env``, scoped to this unit so it never reaches
    the trader (verified live: issues #10285 / #10286). It is read FIRST, so
    this default is inert in normal operation and looks redundant. It is not.

    It is the only thing standing between a DROPPED env var and a silent
    regression. ``market_data._ib_connection_identity`` resolves
    ``settings -> os.environ -> exec_client_id + 1``, so with both the settings
    key and the env gone this caller lands on **498 — the trader's own
    socket** — and every MES/MGC/MHG candle request dies with IB error 326.
    No exception here, no alarm: just the same silent starvation that made
    ``/api/bot/positions`` uPnL read ``unavailable`` for weeks (Lane 0 item
    0.5) while THIS route kept working, precisely because of this literal.

    THE REPO HAS ALREADY PAID FOR THIS EXACT CLASS. ``POSITION_NETTING_GUARD_ENABLED``
    was removed as a gate because the 2026-06-14 Ampere migration dropped the
    var from ``.env`` and silently reverted a correctness fix — paper netting
    artifacts reappeared and real-money ``bybit_2`` was exposed. A rebuilt env
    file, a VM migration, or a hand-edited ``web-api.env`` reproduces it here.

    So: the env is the OPERATIVE source and the literal is the floor. Keeping
    both is the point, not an oversight.
    """
    return {
        "EXCHANGE": os.environ.get("EXCHANGE", "bybit"),
        "BYBIT_API_KEY": os.environ.get("BYBIT_API_KEY"),
        "BYBIT_API_SECRET": os.environ.get("BYBIT_API_SECRET"),
        "IB_MD_CLIENT_ID": os.environ.get("IB_MD_CLIENT_ID", "600"),
    }


def _epoch_s(ts: Any) -> Optional[int]:
    """Normalise a candle timestamp (datetime / ISO str / epoch ms|s) → epoch seconds."""
    try:
        t = pd.Timestamp(ts)
    except (ValueError, TypeError):
        return None
    if pd.isna(t):
        return None
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return int(t.timestamp())


def _fetch_candles(symbol: str, interval: str, limit: int) -> List[dict]:
    """Fetch via the canonical market-data path; return Lightweight-Charts rows."""
    from src.runtime.market_data import fetch_candles
    settings = _settings()
    client = _connector(symbol, settings)  # cached per symbol; may raise (IB w/o ib_port)
    df = fetch_candles(symbol, interval, settings=settings, limit=limit,
                        exchange_client=client)
    if df is None or len(df) == 0:
        # Drop the cached connector so a stale/broken client rebuilds next call.
        _CONNECTOR_CACHE.pop(symbol, None)
        return []
    out: List[dict] = []
    for _, row in df.iterrows():
        t = _epoch_s(row.get("timestamp"))
        if t is None:
            continue
        try:
            out.append({
                "time": t,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume") or 0.0),
            })
        except (TypeError, ValueError, KeyError):
            continue
    out.sort(key=lambda c: c["time"])
    return out


@router.get("/candles")
async def get_candles(
    symbol: str = Query("BTCUSDT", max_length=20),
    interval: str = Query("5m", max_length=8),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
) -> Dict[str, Any]:
    """OHLCV for *symbol* / *interval* from the bot's own exchange feed.

    Wire shape: ``{symbol, interval, source, candles: [{time, open, high, low,
    close, volume}], count, error}``. ``time`` is epoch seconds (Lightweight
    Charts native). ``candles`` is empty (with ``error`` set) on any failure so
    the dashboard can fall back to its yfinance feed without a 5xx.
    """
    if interval not in _ALLOWED_INTERVALS:
        return {"symbol": symbol, "interval": interval, "source": "bot-exchange",
                "candles": [], "count": 0,
                "error": f"unsupported interval (allowed: {sorted(_ALLOWED_INTERVALS)})"}

    ckey = (symbol, interval)
    now = time.time()
    ent = _CACHE.get(ckey)
    stale_age: Optional[int] = None
    if ent is not None and (now - ent[0]) < _ttl_s(interval) and (ent[2] >= limit or len(ent[1]) < ent[2]):
        candles = ent[1]            # fresh, and wide enough (or the venue has no more history than it already returned)
    elif (now - _NEG.get(ckey, 0.0)) < _NEG_TTL_S:
        # just failed: do not hammer the exchange; serve the held series (stale) if there is one in range, else empty
        if ent is not None and (now - ent[0]) < _STALE_MAX_S:
            candles, stale_age = ent[1], int(now - ent[0])
        else:
            candles = []
    else:
        width = min(MAX_LIMIT, max(limit, ent[2] if ent is not None else DEFAULT_LIMIT))
        try:
            # Run the blocking fetch on the dedicated single-worker thread so
            # the IBKR (MES) path's synchronous ib_insync calls don't try to
            # drive uvicorn's already-running event loop. See _FETCH_EXECUTOR.
            loop = asyncio.get_running_loop()
            candles = await loop.run_in_executor(
                _FETCH_EXECUTOR, _fetch_candles, symbol, interval, width
            )
        except Exception as exc:  # allow-silent: best-effort market-data read; logs + empty so the dashboard falls back to yfinance
            logger.warning("candles: fetch failed for %s/%s: %s", symbol, interval, exc)
            candles = []
        if candles:
            _CACHE[ckey] = (now, candles, width)
            _NEG.pop(ckey, None)
        else:
            _NEG[ckey] = now
            if ent is not None and (now - ent[0]) < _STALE_MAX_S:
                candles, stale_age = ent[1], int(now - ent[0])   # a failed read never hides a good series we already hold
    candles = candles[-limit:] if candles else []

    return {
        "symbol": symbol,
        "interval": interval,
        "source": "bot-exchange",
        "candles": candles,
        "count": len(candles),
        "error": None if candles else "no_data",
        "stale": stale_age is not None,
        "stale_age_s": stale_age,
    }


# ---- GET /api/bot/tradable (DESK-MACRO-DAILY): is a symbol tradable on the venue that would fill it? Read-only. ------
_TRADABLE_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_TRADABLE_TTL_S = 6 * 3600.0
_BYBIT_INSTRUMENTS = "https://api.bybit.com/v5/market/instruments-info"


def parse_bybit_instrument(symbol: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    rows = ((payload or {}).get("result") or {}).get("list") or []
    row = next((r for r in rows if str(r.get("symbol")) == symbol), None)
    if payload.get("retCode") not in (0, None):
        return {"read_state": "could_not_look", "exchange": "bybit", "tradable": None, "reason": f"retCode {payload.get('retCode')}"}
    if row is None:
        return {"read_state": "measured", "exchange": "bybit", "tradable": False, "reason": "not listed (linear)"}
    return {"read_state": "measured", "exchange": "bybit", "tradable": row.get("status") == "Trading", "status": row.get("status")}


def parse_alpaca_asset(status_code: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    if status_code == 404:
        return {"read_state": "measured", "exchange": "alpaca", "tradable": False, "reason": "asset not found"}
    if status_code != 200:
        return {"read_state": "could_not_look", "exchange": "alpaca", "tradable": None, "reason": f"HTTP {status_code}"}
    return {"read_state": "measured", "exchange": "alpaca", "tradable": bool(payload.get("tradable")) and payload.get("status") == "active",
            "shortable": payload.get("shortable"), "fractionable": payload.get("fractionable"), "asset_class": payload.get("class")}


def _tradable_one(symbol: str) -> Dict[str, Any]:
    import requests
    c = classify(symbol)
    ex = c["exchange"]
    try:
        if ex == "bybit":
            r = requests.get(_BYBIT_INSTRUMENTS, params={"category": "linear", "symbol": symbol}, timeout=15)
            out = parse_bybit_instrument(symbol, r.json())
        elif ex == "alpaca":
            base = os.environ.get("ALPACA_TRADING_READ_URL", "https://paper-api.alpaca.markets").rstrip("/")
            r = requests.get(f"{base}/v2/assets/{symbol}", timeout=15, headers={
                "APCA-API-KEY-ID": os.environ.get("ALPACA_API_KEY_ID", ""),
                "APCA-API-SECRET-KEY": os.environ.get("ALPACA_API_SECRET_KEY", "")})
            out = parse_alpaca_asset(r.status_code, r.json() if r.content else {})
        elif ex in ("interactive_brokers", "ib"):
            out = {"read_state": "measured", "exchange": "interactive_brokers", "tradable": True,
                   "reason": "configured futures instrument profile (no contract lookup)"}
        else:
            out = {"read_state": "not_applicable", "exchange": ex, "tradable": None, "reason": f"no venue check for basis {c['basis']}"}
    except Exception as exc:  # allow-silent: per-symbol could_not_look with the reason; never a False
        logger.warning("tradable: %s check failed: %s", symbol, exc)
        out = {"read_state": "could_not_look", "exchange": ex, "tradable": None, "reason": f"{type(exc).__name__}"}
    out["basis"] = c["basis"]
    return out


def _tradable_many(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    now, out = time.time(), {}
    for s in symbols:
        hit = _TRADABLE_CACHE.get(s)
        if hit is not None and now - hit[0] < _TRADABLE_TTL_S:
            out[s] = dict(hit[1], cached=True)
            continue
        res = _tradable_one(s)
        if res["read_state"] == "measured":
            _TRADABLE_CACHE[s] = (now, res)
        out[s] = res
    return out


@router.get("/tradable")
async def get_tradable(symbols: str = Query(...)) -> Dict[str, Any]:
    """Per symbol: the venue that would fill it and whether it is tradable there now.

    Wire shape: ``{symbols: {SYM: {read_state, exchange, tradable, basis, ...}}, n, as_of}``. ``tradable`` is null
    (never false) when the venue could not be read. Tier 1: read-only, no secrets in the response, cached 6 h.
    """
    syms = list(dict.fromkeys(x.strip().upper() for x in symbols.split(",") if x.strip()))
    loop = asyncio.get_running_loop()
    res = await loop.run_in_executor(None, _tradable_many, syms)
    return {"symbols": res, "n": len(res), "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
