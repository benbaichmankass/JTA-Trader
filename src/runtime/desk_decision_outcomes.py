"""What became of each desk decision: implemented or not, and the order / fill result (UI backend item 4, 2026-12-04).

``GET /api/bot/desk/decisions`` serves the decisions feed (what the desk decided, and the intake's verdict). The Overview's "desk sessions
last 24 h" also needs what happened next. This adds, per row (all read-only; ``null`` is "unknown", never ``false`` or 0):

* ``implemented``  ``true`` the intake took it (dispatched to a live apply, or queued for a desk leg) · ``false`` it was a record-only
  action (hold / shadow / flag / no trade) or the intake refused it · ``null`` the verdict or the journal could not be read.
* ``order_status`` ``none`` (record-only) · ``refused`` (+ ``refusal_reason``) · ``placed`` (applied to a live position) · ``working``
  (queued limit inside its window, or a package not yet linked to a trade) · ``filled`` (a package is linked to a trade) ·
  ``cancelled`` (queued, the window passed with no package) · ``null`` unknown.
* ``order_package_id``, ``fill`` ``{price, qty, filled_at}`` (the linked trade's entry), ``accounts`` (the linked trade's account, else
  the accounts rostering the desk leg), ``packet_id`` is already on the row and is the session grouping key.

Joins the feed rows to the accepted-proposals queue and the journal's order packages by ``decision_id``. Nothing is written.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

DESK_LEG = "claude_desk"
REAL_MONEY_LEG = "claude_desk_macro"
REAL_MONEY_BOOK = "real_money"
RECORD_ONLY_ACTIONS = frozenset({"hold", "shadow", "flag_mechanics", "no_trade", "no_action"})
OUTCOME_KEYS = ("implemented", "order_status", "refusal_reason", "order_package_id", "fill", "accounts")


def _read_queue(path: Optional[Path]) -> Optional[List[Dict[str, Any]]]:
    """Queue rows, ``[]`` for a missing file (an empty queue), ``None`` when it could not be read."""
    from src.units.strategies import claude_desk as cd

    try:
        return cd.read_queue(path)
    except Exception:  # noqa: BLE001  # allow-silent: reported as could_not_look by the caller
        logger.warning("desk_pending_orders: queue unreadable", exc_info=True)
        return None


def _journal_packages() -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """decision_id -> packages of BOTH desk legs. ``None`` when the journal could not be read (never created here)."""
    try:
        from src.units.db.database import Database
        from src.utils.paths import trade_journal_db_path

        path = Path(trade_journal_db_path())
        if not path.exists():
            return None
        db = Database(db_path=str(path))
        pkgs = list(db.get_order_packages_by_strategy(DESK_LEG) or []) + list(db.get_order_packages_by_strategy(REAL_MONEY_LEG) or [])
    except Exception:  # noqa: BLE001  # allow-silent: reported as packages_read_state could_not_look
        logger.warning("desk_pending_orders: journal unreadable", exc_info=True)
        return None
    out: Dict[str, List[Dict[str, Any]]] = {}
    for p in pkgs:
        meta = p.get("meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = None
        if isinstance(meta, dict) and meta.get("decision_id"):
            out.setdefault(str(meta["decision_id"]), []).append(p)
    return out


def _leg_accounts() -> Dict[str, List[str]]:
    """leg -> accounts that roster it (config). Empty on any failure: ``accounts`` then reads null, never a guess."""
    try:
        from src.config.accounts_loader import load_accounts_dict

        out: Dict[str, List[str]] = {DESK_LEG: [], REAL_MONEY_LEG: []}
        for aid, cfg in (load_accounts_dict() or {}).items():
            strategies = [str(s) for s in ((cfg or {}).get("strategies") or [])]
            for leg in out:
                if leg in strategies:
                    out[leg].append(str(aid))
        return out
    except Exception:  # noqa: BLE001  # allow-silent: accounts null, the row's own fields still serve
        logger.warning("desk_pending_orders: account roster unreadable", exc_info=True)
        return {}


def _trades_by_id(ids: List[Any]) -> Optional[Dict[str, Dict[str, Any]]]:
    """``{trade id: {account_id, entry_price, position_size, timestamp}}`` read-only; ``None`` when the journal cannot be read."""
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    try:
        from src.utils.paths import trade_journal_db_path

        path = Path(trade_journal_db_path())
        if not path.exists():
            return None
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            marks = ",".join("?" for _ in ids)
            cur = conn.execute(f"SELECT id, account_id, entry_price, position_size, timestamp FROM trades WHERE id IN ({marks})", ids)
            return {str(r[0]): {"account_id": r[1], "entry_price": r[2], "position_size": r[3], "timestamp": r[4]} for r in cur.fetchall()}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001  # allow-silent: the fill reads null (unknown), the package status still serves
        logger.warning("desk_decision_outcomes: trades unreadable", exc_info=True)
        return None


def outcome_for(row: Dict[str, Any], *, queue: Dict[str, Dict[str, Any]], packages: Optional[Dict[str, List[Dict[str, Any]]]],
                trades: Optional[Dict[str, Dict[str, Any]]], accounts_by_leg: Dict[str, List[str]], now: datetime) -> Dict[str, Any]:
    out: Dict[str, Any] = {k: None for k in OUTCOME_KEYS}
    did = str(row.get("decision_id") or "")
    action = str(row.get("action") or "").lower()
    verdict = str(row.get("verdict") or "").lower()
    if verdict in ("", "none", "could_not_look", "retrying", "deferred"):
        if action in RECORD_ONLY_ACTIONS:
            out.update(implemented=False, order_status="none")
        return out
    if verdict == "refused":
        out.update(implemented=False, order_status="refused", refusal_reason=row.get("verdict_detail"))
        return out
    if verdict == "not_dispatchable" or action in RECORD_ONLY_ACTIONS:
        out.update(implemented=False, order_status="none")
        return out
    if verdict == "dispatched":
        out.update(implemented=True, order_status="placed")
        return out
    if verdict in ("accepted", "accepted_real_money", "would_accept", "expired"):
        qrow = queue.get(did)
        pkgs = None if packages is None else packages.get(did, [])
        if pkgs:
            top = pkgs[0]
            tid = top.get("linked_trade_id")
            trade = (trades or {}).get(str(tid)) if tid is not None else None
            out.update(implemented=True, order_package_id=top.get("order_package_id") or top.get("id"),
                       order_status="filled" if tid is not None else "working")
            if trade:
                out["fill"] = {"price": trade.get("entry_price"), "qty": trade.get("position_size"), "filled_at": trade.get("timestamp")}
                out["accounts"] = [trade["account_id"]] if trade.get("account_id") else None
            if tid is not None and trades is None:
                out["fill"] = None      # could not look at the trade: unknown, not "no fill"
            return out
        if packages is None:
            out.update(implemented=True if verdict != "would_accept" else None)   # accepted by the intake; the join could not be made
            return out
        leg = REAL_MONEY_LEG if (qrow or {}).get("book") == REAL_MONEY_BOOK else DESK_LEG
        out["accounts"] = accounts_by_leg.get(leg) or None
        out["implemented"] = True
        if verdict == "expired":
            out.update(order_status="cancelled", refusal_reason="entry_window_expired")
            return out
        from src.units.strategies import claude_desk as cd

        exp = cd.expires_at(qrow) if qrow else None
        if exp is None:
            out["order_status"] = None
        elif now >= exp:
            out.update(order_status="cancelled", refusal_reason="entry_window_expired")
        else:
            out["order_status"] = "working"
        return out
    return out


def enrich(rows: List[Dict[str, Any]], *, now: Optional[datetime] = None,
           queue_fn: Optional[Callable[[], Optional[List[Dict[str, Any]]]]] = None,
           packages_fn: Callable[[], Optional[Dict[str, List[Dict[str, Any]]]]] = _journal_packages,
           trades_fn: Callable[[List[Any]], Optional[Dict[str, Dict[str, Any]]]] = _trades_by_id,
           accounts_fn: Callable[[], Dict[str, List[str]]] = _leg_accounts) -> str:
    """Add the outcome keys to every row IN PLACE; return ``outcomes_read_state`` (``read`` | ``could_not_look``)."""
    now = now or datetime.now(timezone.utc)
    queue_rows = (queue_fn or (lambda: _read_queue(None)))()
    packages = packages_fn()
    queue = {str(q.get("decision_id")): q for q in (queue_rows or [])}
    linked = [p.get("linked_trade_id") for ps in (packages or {}).values() for p in ps]
    trades = trades_fn(linked) if packages is not None else None
    accounts = accounts_fn() or {}
    for r in rows:
        try:
            r.update(outcome_for(r, queue=queue, packages=packages, trades=trades, accounts_by_leg=accounts, now=now))
        except Exception:  # noqa: BLE001  # allow-silent: one bad row reads unknown, never breaks the page
            logger.warning("desk_decision_outcomes: row %s", r.get("decision_id"), exc_info=True)
            for k in OUTCOME_KEYS:
                r.setdefault(k, None)
    return "read" if (queue_rows is not None and packages is not None) else "could_not_look"
