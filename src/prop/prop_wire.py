"""Prop trades in the SPA's own open- and closed-trade shapes (UI backend item 1, operator priority 2026-12-04).

``GET /api/bot/positions`` and ``GET /api/bot/trades/closed`` read the main journal only; prop trades live in the prop
journal (``prop_fills``) and reached the Overview through ``/api/bot/prop/overview`` and ``/prop/fills`` alone. With
``?include_prop=true`` those routes append the rows built here, so the Overview needs no second client-side merge.

Contract, in short (every value is the venue's or the journal's own, never invented):

* ``accountClass`` is ``"prop"`` and ``source`` is ``"prop_journal"``; ids are ``prop-<fill id>`` so they cannot collide
  with a main-journal id.
* ``stopLoss`` / ``takeProfit`` are the levels in force at close (closed) or now (open): the opening row's, from
  :func:`src.prop.prop_overview.attach_trade_brackets`. ``entryStopLoss`` / ``entryTakeProfit`` are the levels before the
  first amendment. ``bracketReadState`` is that block's own ``measured`` / ``partial`` / ``no_record``.
* ``rMultiple`` (closed) is PRICE-based, ``(exit - entry) / (entry - entry_sl)`` signed by direction, so it needs no contract
  multiplier; provenance ``estimated`` because it is derived from the levels, not reported by the venue. ``null`` when a level
  is missing: never ``0``.
* P&L carries its own provenance: ``measured`` only when the closing report itself says the number came from venue fills,
  else ``unverified``. A missing number is ``null``.
* Open uPnL is ONE value with its source: ``unrealizedPnlSource`` is the overview's own state (``venue_snapshot`` /
  ``venue_position`` / ``mark_estimate`` / ``not_reported``), ``unrealizedPnlProvenance`` is measured / estimated / unverified.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# collapsed-state: unverified — "unverified" here is the P&L / uPnL provenance word (measured | unverified) of a PROP trade's own figure,
# carried beside a null number; it is not the R-basis state (r_provenance.r_state), which this module never reads. A figure with no venue
# basis is "unverified", a missing one is null: the two are not collapsed.

SOURCE = "prop_journal"
_SIDE = {"buy": "buy", "sell": "sell", "long": "buy", "short": "sell"}
_DIRECTION = {"buy": "long", "sell": "short"}
#: The Prop tab's own uPnL states -> the SPA's three-value source vocabulary (UI contract 2026-12-04); the detail rides in
#: ``unrealizedPnlState``.
_UPNL_SOURCE = {"venue_snapshot": "broker", "venue_position": "broker", "mark_estimate": "estimate", "not_reported": "unavailable"}


def _asset_class(symbol: Any) -> Optional[str]:
    try:
        from src.web.api._asset_class import asset_class_for_symbol

        return asset_class_for_symbol(symbol)
    except Exception:  # noqa: BLE001  # allow-silent: a missing bucket is null, the row still serves
        return None


def _close_label(reason: Optional[str]) -> Optional[str]:
    try:
        from src.web.api.close_reasons import close_reason_label

        return close_reason_label(reason) if reason else None
    except Exception:  # noqa: BLE001  # allow-silent: a missing label is null
        return None


def _side(direction: Any) -> str:
    return _SIDE.get(str(direction or "").strip().lower(), str(direction or "").strip().lower())


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _raw(fill: Dict[str, Any]) -> Dict[str, Any]:
    raw = fill.get("raw")
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def _pnl_provenance(fill: Dict[str, Any]) -> Optional[str]:
    """``measured`` only when the closing report says the figure came from venue fills; ``None`` with no number."""
    if _num(fill.get("pnl")) is None:
        return None
    basis = str(_raw(fill).get("pnl_basis") or "").lower()
    return "measured" if "venue fills" in basis else "unverified"


def closed_r_multiple(side: str, entry: Optional[float], exit_: Optional[float], sl: Optional[float]) -> Optional[float]:
    """Price-based R: the move in the trade's favour over the entry-to-stop distance. ``None`` unless all three exist."""
    if entry is None or exit_ is None or sl is None:
        return None
    risk = (entry - sl) if side == "buy" else (sl - entry)
    if risk <= 0:
        return None
    move = (exit_ - entry) if side == "buy" else (entry - exit_)
    return round(move / risk, 4)


def closed_wire_row(fill: Dict[str, Any]) -> Dict[str, Any]:
    """One closed prop trade (a closing ``prop_fills`` row that has had ``attach_trade_brackets`` run) in the
    ClosedTrade shape. The bracket block is the opening row's levels, so a closing row's own NULL sl/tp is no gap."""
    br = fill.get("bracket") or {}
    side = _side(fill.get("direction"))
    entry, exit_ = _num(fill.get("entry_price")), _num(fill.get("exit_price"))
    final_sl, entry_sl = _num(br.get("final_sl")), _num(br.get("entry_sl"))
    # R is measured against the stop the trade was OPENED with (the first amendment's "before"), else the only stop known.
    r_stop = entry_sl if entry_sl is not None else final_sl
    r = closed_r_multiple(side, entry, exit_, r_stop)
    reason = str(fill.get("reason") or "").strip().lower() or None
    return {
        "id": f"prop-{fill.get('id')}",
        "source": SOURCE,
        "account": fill.get("account_id"),
        "accountClass": "prop",
        "isDemo": False,
        "symbol": fill.get("symbol"),
        "assetClass": _asset_class(fill.get("symbol")),
        "side": side,
        "direction": _DIRECTION.get(side),
        "pattern": None,
        "strategy": None,
        "orderPackageId": None,
        "qty": _num(fill.get("qty")),
        "entryPrice": entry,
        "exitPrice": exit_,
        "realizedPnl": _num(fill.get("pnl")),
        "pnlProvenance": _pnl_provenance(fill),
        "realizedPnlPct": _num(fill.get("pnl_percent")),
        "openedAt": fill.get("opened_at"),
        "closedAt": fill.get("closed_at") or fill.get("reported_at"),
        "closeReason": reason if reason in ("tp", "sl", "manual") else ("other" if reason else None),
        "closeReasonRaw": reason,
        "closeReasonLabel": _close_label(reason),
        "stopLoss": final_sl,
        "takeProfit": _num(br.get("final_tp")),
        "entryStopLoss": entry_sl,
        "entryTakeProfit": _num(br.get("entry_tp")),
        "bracketReadState": br.get("read_state") or "no_record",
        "bracketAmendments": br.get("n_amendments"),
        "rMultiple": r,
        "rProvenance": "estimated" if r is not None else None,
        "r": {"closedR": r, "rProvenance": "estimated"} if r is not None else None,
        "ticketId": fill.get("ticket_id"),
    }


def open_wire_row(row: Dict[str, Any], bracket: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One open prop trade (a ``build_overview`` ``open_trades`` entry) in the position shape."""
    side = _side(row.get("side"))
    entry, mark = _num(row.get("entry_price")), _num(row.get("unrealized_mark"))
    sl = _num((bracket or {}).get("final_sl")) if bracket and _num(bracket.get("final_sl")) is not None else _num(row.get("sl"))
    tp = _num((bracket or {}).get("final_tp")) if bracket and _num(bracket.get("final_tp")) is not None else _num(row.get("tp"))
    upnl = _num(row.get("unrealized_pnl"))
    r_block: Optional[Dict[str, Any]] = None
    if entry is not None and sl is not None:
        risk = (entry - sl) if side == "buy" else (sl - entry)
        if risk > 0:
            r_block = {"rProvenance": "estimated", "riskDistance": round(risk, 6)}
            if mark is not None:
                move = (mark - entry) if side == "buy" else (entry - mark)
                r_block["openR"] = round(move / risk, 4)
                r_block["rToStop"] = round((mark - sl) / risk, 4) if side == "buy" else round((sl - mark) / risk, 4)
                if tp is not None:
                    r_block["rToTarget"] = (round((tp - mark) / risk, 4) if side == "buy" else round((mark - tp) / risk, 4))
    return {
        "id": f"prop-{row.get('id')}",
        "source": SOURCE,
        "account": row.get("account_id"),
        "symbol": row.get("symbol"),
        "assetClass": _asset_class(row.get("symbol")),
        "side": side,
        "direction": _DIRECTION.get(side),
        "qty": _num(row.get("qty")),
        "entryPrice": entry,
        "orderPackageId": None,
        "strategy": None,
        "unrealizedPnl": upnl,
        # broker | estimate | unavailable: what the SPA labels. The Prop tab's own state keeps its detail beside it.
        "unrealizedPnlSource": _UPNL_SOURCE.get(row.get("unrealized_state") or "not_reported", "unavailable"),
        "unrealizedPnlState": row.get("unrealized_state") or "not_reported",
        "unrealizedPnlReadState": "read" if upnl is not None else "not_reported",
        "unrealizedPnlProvenance": row.get("unrealized_provenance") or "unverified",
        "openedAt": row.get("opened_at"),
        "stopLoss": sl,
        "takeProfit": tp,
        "pattern": None,
        "isDemo": False,
        "accountClass": "prop",
        "bracketReadState": (bracket or {}).get("read_state") or ("measured" if sl is not None and tp is not None
                                                                   else "partial" if sl is not None or tp is not None
                                                                   else "no_record"),
        "r": r_block,
        "ticketId": row.get("ticket_id"),
    }


def read_prop_fills(limit_per_account: int = 500) -> List[Dict[str, Any]]:
    """Every prop account's recent fill events, trade-state annotated and bracket-joined. Raises on a read fault: the
    route turns that into a header, never into an empty list that reads as "no prop trades"."""
    from src.config.accounts_loader import load_accounts_dict
    from src.prop import prop_journal
    from src.prop.prop_overview import (
        annotate_trade_state,
        attach_trade_brackets,
        prop_account_ids,
    )

    fills: List[Dict[str, Any]] = []
    for aid in prop_account_ids(load_accounts_dict()):
        fills.extend(prop_journal.list_fills(account_id=aid, limit=limit_per_account))
    annotate_trade_state(fills)
    attach_trade_brackets(fills, opener_lookup=lambda a, t, e: prop_journal.get_opening_fill(a, t, e))
    return fills


def closed_rows(fills: List[Dict[str, Any]], since_iso: Optional[str] = None) -> List[Dict[str, Any]]:
    """Closed prop trades newest first, test trades excluded (MD-EXEC-DEV-TEST-TRADES), optionally ``closedAt >= since``."""
    from src.prop.exec_test_trades import exclude_exec_test

    closing = [f for f in fills if str(f.get("status", "")).lower() == "closed"]
    rows = [closed_wire_row(f) for f in exclude_exec_test(closing, fills=True)]  # the copies keep their bracket block
    if since_iso:
        rows = [r for r in rows if (r.get("closedAt") or "") >= since_iso]
    rows.sort(key=lambda r: r.get("closedAt") or "", reverse=True)
    return rows


#: Open prop trades are cached briefly: the SPA polls /positions every few seconds and the journal + snapshot reads below are
#: per-account. (MEASURED 2026-12-04: the first version reused ``build_overview``, which takes 15-30 s on the live API, so the
#: positions route's 6 s budget always expired and every call said ``unreadable``.)
OPEN_CACHE_S = 15.0
_OPEN_CACHE: Dict[str, Any] = {"at": 0.0, "rows": None}
_OPEN_LOCK = threading.Lock()


def _build_open_rows() -> List[Dict[str, Any]]:
    """Open prop trades, built LEAN: the fills journal + each account's latest status snapshot only (no rule-distance, no equity
    roll-up, no closed-trade statistics). The uPnL source order is the Prop tab's own (``prop_overview._trade_unrealized``)."""
    from src.config.accounts_loader import load_accounts_dict
    from src.prop import prop_journal
    from src.prop import prop_overview as po
    from src.prop.prop_reconcile import _status_freshness

    fills: List[Dict[str, Any]] = []
    acct_rows: List[Dict[str, Any]] = []
    for aid in po.prop_account_ids(load_accounts_dict()):
        snap = prop_journal.latest_account_status(aid) or {}
        _age, fresh = _status_freshness(snap)
        ur = snap.get("unrealized")
        acct_rows.append({"account_id": aid, "_unrealized_raw": float(ur) if isinstance(ur, (int, float)) and not isinstance(ur, bool) else None,
                          "status_freshness": fresh, "_venue_positions": po._venue_positions(snap, fresh),
                          "reported_at": snap.get("reported_at")})
        fills.extend(prop_journal.list_fills(account_id=aid, limit=200))
    po.annotate_trade_state(fills)
    po.attach_trade_brackets(fills, opener_lookup=lambda a, t, e: prop_journal.get_opening_fill(a, t, e))
    open_fills, _closed = po.split_fills(fills)
    brackets = {f.get("id"): f["bracket"] for f in fills if f.get("trade_state") == "open" and f.get("bracket")}
    out: List[Dict[str, Any]] = []
    for f in open_fills:
        u = po._trade_unrealized(f, acct_rows, open_fills)
        row = {"id": f.get("id"), "account_id": f.get("account_id"), "symbol": f.get("symbol"), "side": f.get("direction"),
               "qty": f.get("qty"), "entry_price": f.get("entry_price"), "sl": f.get("sl"), "tp": f.get("tp"),
               "ticket_id": f.get("ticket_id"), "opened_at": f.get("opened_at") or f.get("reported_at"), "status": f.get("status"), **u}
        out.append(open_wire_row(row, brackets.get(f.get("id"))))
    return out


def open_rows(*, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Open prop trades in the position shape (cached ``OPEN_CACHE_S``). Raises on a read fault: the route turns that into
    ``unreadable``, never into an empty list that reads as "no prop trades"."""
    t = time.monotonic() if now is None else now
    with _OPEN_LOCK:
        if _OPEN_CACHE["rows"] is not None and t - float(_OPEN_CACHE["at"]) < OPEN_CACHE_S:
            return list(_OPEN_CACHE["rows"])
    rows = _build_open_rows()
    with _OPEN_LOCK:
        _OPEN_CACHE.update(at=time.monotonic() if now is None else now, rows=rows)
    return list(rows)


def merge_into_closed_page(rows: List[Dict[str, Any]], total: int, *, limit: int, offset: int, since: Optional[str], wanted: bool):
    """``(rows, total, prop_state)`` for ``GET /api/bot/trades/closed?include_prop=``.

    ``prop_state``: ``not_requested`` (``wanted`` false) · ``first_page_only`` (offset > 0: a merged sort cannot be paged by the main
    journal's offset, so prop rows ride on page one only) · ``read`` (merged; ``total`` counts them) · ``unreadable`` (the prop journal
    could not be read: the main rows serve unchanged, and this is never an empty list). Never raises."""
    if not wanted:
        return rows, total, "not_requested"
    if offset > 0:
        return rows, total, "first_page_only"
    try:
        prop_rows = closed_rows(read_prop_fills(), since)
    except Exception:  # noqa: BLE001  # allow-silent: NOT silent: the state says unreadable and the main rows still serve
        logger.warning("prop_wire: prop journal read failed", exc_info=True)
        return rows, total, "unreadable"
    if not prop_rows:
        return rows, total, "read"
    merged = sorted(rows + prop_rows, key=lambda r: r.get("closedAt") or "", reverse=True)[:limit]
    return merged, total + len(prop_rows), "read"
