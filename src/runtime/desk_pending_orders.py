"""Approved desk / macro limit orders that have not filled yet (UI backend item 3, 2026-12-04; row UI-MACRO-PENDING-ORDERS).

Read-only. Source: the accepted-proposals queue (``runtime_logs/desk/accepted_proposals.jsonl``, the same file the ``claude_desk`` and
``claude_desk_macro`` legs trade from) joined to the journal's order packages by ``decision_id`` (the leg stamps it into the package's meta).

Row state, never inferred from a missing read:

* ``accepted`` the entry window is open (acceptance + ``good_till_bars`` x timeframe) and NO package carries the decision yet
  (queued for the leg, waiting for its limit to touch; the UI lane's contract word for it),
* ``filled``   a package carries it (``package_status`` and ``linked_trade_id`` say how far it got),
* ``expired``  the window passed with no package,
* ``unknown``  the window could not be read, or the journal could not be read (``packages_read_state`` says which): a row is
  NEVER called accepted when we could not look for its package.

``held`` (waiting on the operator) and ``working`` / ``withdrawn`` are not derivable from the queue and are not emitted. Keys follow the
UI contract of 2026-12-04 (snake_case); ``qty`` / ``notional`` are null (the RiskManager sizes at entry).

Fields a row does not carry are ``null`` (render a dash), never 0. ``accounts`` are the accounts that roster the leg the row
trades through (config), i.e. where an entry would be placed. Nothing here changes a queue, an order or a gate.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

DESK_LEG = "claude_desk"
REAL_MONEY_LEG = "claude_desk_macro"
REAL_MONEY_BOOK = "real_money"
RESOLVED_KEEP_H = 24


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _level(block: Any) -> Optional[float]:
    return _num(block.get("level")) if isinstance(block, dict) else None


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


def _approved_at(row: Dict[str, Any]) -> Optional[str]:
    ap = row.get("approval") if isinstance(row.get("approval"), dict) else {}
    return ap.get("decided_at") or ap.get("approved_at") or ap.get("at") or row.get("released_at") or row.get("at")


def _approval_quote(row: Dict[str, Any]) -> Optional[str]:
    ap = row.get("approval") if isinstance(row.get("approval"), dict) else {}
    q = ap.get("quote") or ap.get("operator_quote") or ap.get("how") or ap.get("kind")
    return str(q)[:200] if q else None


def build_row(row: Dict[str, Any], *, packages: Optional[Dict[str, List[Dict[str, Any]]]], now: datetime,
              accounts_by_leg: Dict[str, List[str]]) -> Dict[str, Any]:
    from src.units.strategies import claude_desk as cd

    p = row.get("proposal") if isinstance(row.get("proposal"), dict) else {}
    entry = p.get("entry") if isinstance(p.get("entry"), dict) else {}
    real = row.get("book") == REAL_MONEY_BOOK
    leg = REAL_MONEY_LEG if real else DESK_LEG
    did = str(row.get("decision_id"))
    exp = cd.expires_at(row)
    pkgs = None if packages is None else packages.get(did, [])
    if pkgs:
        state = "filled"
    elif packages is None or exp is None:
        state = "unknown"
    else:
        state = "expired" if now >= exp else "accepted"
    top = pkgs[0] if pkgs else {}
    return {
        "id": did, "decision_id": did, "state": state, "leg": leg, "book": "real_money" if real else "desk",
        "source": "macro_desk" if (row.get("source") == "desk_macro" or (real and row.get("source") != "desk_scan")) else "scan_desk",
        "packet_id": row.get("packet_id"), "brief_id": row.get("brief_id"), "intent_id": row.get("intent_id"),
        "symbol": cd.norm_symbol(p.get("symbol")) or None, "side": p.get("side"),
        "order_type": entry.get("type"), "limit_price": _level(entry),
        "stop_loss": _level(p.get("stop")), "take_profit": _level(p.get("tp")),
        "qty": None, "notional": None,
        "accounts": accounts_by_leg.get(leg) if accounts_by_leg else None,
        "approved_at": _approved_at(row), "approval_quote": _approval_quote(row),
        "good_till": exp.isoformat() if exp else None, "good_till_bars": entry.get("good_till_bars"), "timeframe": p.get("timeframe"),
        "mechanics_probe": bool(row.get("mechanics_probe")),
        "order_package_id": (top.get("order_package_id") or top.get("id")) if pkgs else None,
        "package_status": top.get("status") if pkgs else None,
        "linked_trade_id": top.get("linked_trade_id") if pkgs else None,
        "package_count": len(pkgs) if pkgs is not None else None,
    }


def read_pending(*, include_resolved: bool = False, now: Optional[datetime] = None, queue_path: Optional[Path] = None,
                 packages_fn: Callable[[], Optional[Dict[str, List[Dict[str, Any]]]]] = _journal_packages,
                 accounts_fn: Callable[[], Dict[str, List[str]]] = _leg_accounts) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    out: Dict[str, Any] = {
        "as_of": now.isoformat(), "read_state": "could_not_look", "packages_read_state": None, "rows": None, "counts": None,
        "population": ("every row of the accepted-proposals queue (desk and real-money macro legs) joined by decision_id to the "
                       "journal's order packages; default response = accepted + unknown only"),
    }
    queue = _read_queue(queue_path)
    if queue is None:
        out["why"] = "the accepted-proposals queue could not be read"
        return out
    packages = packages_fn()
    out["packages_read_state"] = "read" if packages is not None else "could_not_look"
    accounts = accounts_fn() or {}
    rows = [build_row(r, packages=packages, now=now, accounts_by_leg=accounts) for r in queue]
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    out["counts"] = counts
    cutoff = (now - timedelta(hours=RESOLVED_KEEP_H)).isoformat()
    if include_resolved:
        rows = [r for r in rows if r["state"] in ("accepted", "unknown") or (r.get("good_till") or r.get("approved_at") or "") >= cutoff]
    else:
        rows = [r for r in rows if r["state"] in ("accepted", "unknown")]
    rows.sort(key=lambda r: (r["state"] != "accepted", r.get("good_till") or "9999"))
    out["rows"] = rows
    out["read_state"] = "read" if rows else "empty"
    return out
