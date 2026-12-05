"""``lastLtrReview`` on every open position: when the live trade review last looked at its order package.

Source: the same merged review rows the trade chart marks (``trade_decision_sources.load_reviews``: main's
``comms/live_review/reviews.jsonl`` + the ``live-review/rows`` branch ref + direct per-row files), keyed by
``order_package_id``; the latest ``reviewed_at`` per package wins.

Wire shape (always an object, never absent)::

    {"at": ISO-8601 | None, "action": str | None, "reviewId": str | None, "readState": <state>}

``readState``: ``read`` (a review exists), ``none`` (the reviews were read and this package has none),
``no_package`` (the row carries no ``orderPackageId`` to match on), ``could_not_look`` (the reviews could not be
read: ``at`` is null, which means "unknown", NOT "never reviewed"). The SPA renders a null ``at`` as an em dash.

The parse is memoised for ``_TTL_S`` so the positions build never pays it per request.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

_TTL_S = 30.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": None, "index": None}


def _blank(state: str) -> dict[str, Any]:
    return {"at": None, "action": None, "reviewId": None, "readState": state}


def build_index(loaded: dict[str, Any]) -> dict[str, Any]:
    """``{"state": ..., "by_pkg": {package_id: lastLtrReview}}`` from a ``load_reviews()`` result."""
    if loaded.get("state") != "read":
        return {"state": "could_not_look", "by_pkg": {}}
    by_pkg: dict[str, dict[str, Any]] = {}
    for r in loaded.get("rows") or []:
        pkg, at = r.get("order_package_id"), r.get("reviewed_at")
        if not pkg or not at:
            continue
        cur = by_pkg.get(pkg)
        if cur is None or str(at) > cur["at"]:  # ISO-8601 UTC strings sort chronologically
            rec = r.get("recommendation")
            action = rec.get("action") if isinstance(rec, dict) else None
            by_pkg[pkg] = {"at": str(at), "action": action, "reviewId": r.get("review_id"), "readState": "read"}
    return {"state": "read", "by_pkg": by_pkg}


def _index(loader: Callable[[], dict[str, Any]] | None = None, now: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    with _lock:
        t = _cache["at"]
        if t is not None and now() - t < _TTL_S and _cache["index"] is not None:
            return _cache["index"]
    if loader is None:
        from src.web.api.trade_decision_sources import load_reviews as loader  # lazy: keeps import light
    try:
        idx = build_index(loader())
    except Exception:  # noqa: BLE001  # allow-silent: surfaced as readState could_not_look on every row, never a value
        logger.warning("positions: live-review rows unreadable", exc_info=True)
        idx = {"state": "could_not_look", "by_pkg": {}}
    with _lock:
        _cache["at"], _cache["index"] = now(), idx
    return idx


def attach(rows: list[dict[str, Any]], loader: Callable[[], dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Set ``lastLtrReview`` on each position row in place (blocking: call from a worker thread)."""
    idx = _index(loader)
    for row in rows:
        pkg = row.get("orderPackageId")
        if not pkg:
            row["lastLtrReview"] = _blank("no_package")
        elif idx["state"] != "read":
            row["lastLtrReview"] = _blank("could_not_look")
        else:
            row["lastLtrReview"] = dict(idx["by_pkg"].get(pkg) or _blank("none"))
    return rows


def reset_cache() -> None:
    with _lock:
        _cache["at"] = _cache["index"] = None
