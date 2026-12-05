"""Last-known mark for every open position, with its age and a market state (UI-POSITION-MARK).

Why: while a venue is closed (US equities at the weekend) the broker returns no live P&L, so a row showed a null
P&L and no price at all. The bot's own candle feed (the one ``/api/bot/candles`` serves) still holds the last
session's bars, so the last bar's close is the best price we have, and its time says how old it is.

Per row (all null when no bar could be read; never 0, never invented):

* ``markPrice``   close of the latest 5m bar.
* ``markSource``  ``"bot-exchange 5m bar close"``.
* ``markAsOf``    UTC ISO time that bar CLOSED (bar open + 5m).
* ``marketState`` ``"open"`` when that bar closed within ``OPEN_MAX_AGE_S``, else ``"closed"``. It is INFERRED from
  bar freshness, not from an exchange calendar, and ``"extended"`` is never claimed: the feed carries regular-session
  bars only (no extended-hours or overnight quote), so there is no "at reopen" projection either.

Derived values are ESTIMATES, never folded into MEASURED: ``apply`` fills ``unrealizedPnl`` (source
``markprice_local``, which ``src.runtime.provenance`` classifies ESTIMATED) only where the broker gave none, and
``estimatedOpenR`` = (mark - entry) x side / |entry - stop| only where a stop is on the row.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)

INTERVAL = "5m"
INTERVAL_S = 300
OPEN_MAX_AGE_S = 15 * 60       # a bar that closed within 15 min => the venue is trading
OK_TTL_S = 60.0
FAIL_TTL_S = 15.0
MARK_SOURCE = "bot-exchange 5m bar close"

_lock = threading.Lock()
_memo: dict[str, tuple[float, dict[str, Any] | None]] = {}


def _default_fetch(symbol: str) -> list[dict[str, Any]]:
    from src.web.api.routers.candles import _fetch_candles

    return _fetch_candles(symbol, INTERVAL, 3)


def mark_for(symbol: str, fetch: Callable[[str], list[dict[str, Any]]] | None = None,
             clock: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic) -> dict[str, Any] | None:
    """``{price, asof_epoch}`` of the latest bar, or None. Blocking; memoised per symbol (failures briefly too)."""
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None
    now = mono()
    with _lock:
        hit = _memo.get(sym)
        if hit is not None and now - hit[0] < (OK_TTL_S if hit[1] else FAIL_TTL_S):
            return hit[1]
    out: dict[str, Any] | None = None
    try:
        bars = (fetch or _default_fetch)(sym) or []
        last = max(bars, key=lambda c: c.get("time") or 0) if bars else None
        px, t = (last or {}).get("close"), (last or {}).get("time")
        if last is not None and px is not None and t and float(px) > 0:
            out = {"price": float(px), "asof_epoch": int(t) + INTERVAL_S}
    except Exception:  # noqa: BLE001  # allow-silent: a failed read leaves the row's mark null (the honest "could not look")
        logger.warning("position mark: candle read failed for %s", sym, exc_info=True)
        out = None
    with _lock:
        _memo[sym] = (now, out)
    return out


def reset_cache() -> None:
    with _lock:
        _memo.clear()


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def blank_fields() -> dict[str, Any]:
    return {"markPrice": None, "markSource": None, "markAsOf": None, "marketState": None, "estimatedOpenR": None}


def apply(rows: list[dict[str, Any]], marks: dict[str, dict[str, Any] | None], now_epoch: float | None = None) -> None:
    """Set the mark fields on each row in place and fill P&L / R estimates only where the broker gave none."""
    now_epoch = time.time() if now_epoch is None else now_epoch
    from src.runtime.local_pnl import compute_unrealized_pnl, contract_value_usd_for
    from src.runtime.provenance import classify

    for row in rows:
        row.update(blank_fields())
        m = marks.get(str(row.get("symbol") or "").strip().upper())
        if not m:
            continue
        price, asof = m["price"], m["asof_epoch"]
        row["markPrice"] = price
        row["markSource"] = MARK_SOURCE
        row["markAsOf"] = _iso(asof)
        row["marketState"] = "open" if now_epoch - asof <= OPEN_MAX_AGE_S else "closed"
        side = 1 if str(row.get("side") or "").lower() in ("buy", "long") else -1
        if row.get("unrealizedPnl") is None:
            pnl = compute_unrealized_pnl(entry_price=row.get("entryPrice"), mark_price=price, qty=row.get("qty"),
                                         direction="long" if side > 0 else "short",
                                         contract_value_usd=contract_value_usd_for(row.get("symbol")))
            if pnl is not None:
                row["unrealizedPnl"] = round(float(pnl), 2)
                row["unrealizedPnlSource"] = "markprice_local"
                row["unrealizedPnlProvenance"] = classify("markprice_local", "unrealizedPnlSource")
        entry, stop = _num(row.get("entryPrice")), _num(row.get("stopLoss"))
        if entry is not None and stop is not None and abs(entry - stop) > 0:
            row["estimatedOpenR"] = round((price - entry) * side / abs(entry - stop), 4)
