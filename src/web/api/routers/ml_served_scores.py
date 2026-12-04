"""Tier-1 READ endpoint for the ml_entry family's latest served scores (row DESK-MERGED-SETUP-BUILD item 3b, 2026-12-04).

- ``GET /api/bot/ml/served_scores`` -- the LATEST decision per ``strategy x symbol``: ``p_long``, ``p_short``, ``tau``,
  ``pred_net_r``, ``n_ref``, the ``outcome`` (evaluated / no_signal / cost_gated), the ``side`` when one was taken, and when it
  was decided (``decided_at_utc``) with its age in minutes.

Source: the atomic snapshot ``runtime_logs/ml_served_scores.json`` kept by ``src/runtime/ml_served_scores.py`` (observation only,
written beside each ml_entry / ml_entry_v2 closed-bar decision). READ-ONLY: it never scores, changes nothing about how scores are
served or decisions made, and never 5xx-es.

Payload: ``{as_of, read_state, population, n, items}``. ``read_state`` is ``read`` (the file was read; ``items`` may be an empty
list = no decision recorded yet), ``could_not_look`` (file absent or unreadable: ``items`` is null, never an empty list). A value
the record does not carry is ``null``: render it as a dash, never 0 (a decision with no ``tau`` is not tau 0). A score is the
model's number AT THAT BAR: the decision bar is every 4th closed 1h bar, so ``age_min`` is normally up to ~240.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter

from src.runtime import ml_served_scores as _MS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/bot/ml", tags=["ml"])

_POPULATION = "latest recorded decision per strategy x symbol (ml_entry, ml_entry_v2) since the snapshot began; not-a-decision-bar calls are not recorded"


def _age_min(decided_at: Any, now: datetime) -> float | None:
    try:
        t = datetime.fromisoformat(str(decided_at))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return round((now - t).total_seconds() / 60.0, 1)
    except (TypeError, ValueError):
        return None


def build_payload(now: datetime | None = None, path=None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    base = {"as_of": now.isoformat(), "population": _POPULATION}
    p = path or _MS.snapshot_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        items = raw["items"]
        if not isinstance(items, dict):
            raise ValueError("items is not an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:  # absent / torn / wrong shape: a stated read state, never a 5xx
        reason = "no snapshot yet" if isinstance(exc, FileNotFoundError) else f"{type(exc).__name__}: {str(exc)[:120]}"
        return {**base, "read_state": "could_not_look", "reason": reason, "n": None, "items": None}
    rows = []
    for key in sorted(items):
        r = items[key] if isinstance(items[key], dict) else {}
        rows.append({
            "strategy": r.get("strategy"), "symbol": r.get("symbol"), "timeframe": r.get("timeframe"),
            "outcome": r.get("outcome"), "side": r.get("side"), "p_long": r.get("p_long"), "p_short": r.get("p_short"),
            "tau": r.get("tau"), "pred_net_r": r.get("pred_net_r"), "n_ref": r.get("n_ref"),
            "decided_at_utc": r.get("decided_at_utc"), "age_min": _age_min(r.get("decided_at_utc"), now)})
    return {**base, "read_state": "read", "n": len(rows), "items": rows}


@router.get("/served_scores")
def get_served_scores() -> dict[str, Any]:
    return build_payload()
