"""``GET /api/bot/desk/decisions`` -- every desk decision for the console (DESK-DECISIONS-CONSOLE-DIGEST).

Operator, 2026-12-03 ~18:10Z, verbatim: *"let's do a console page and a daily digest"*. Serves ``runtime_logs/desk/decisions_feed.jsonl`` (written by
``scripts/ops/desk_intake.py`` through ``src/runtime/desk_decisions_feed.py``): one line per desk decision (scan, areas, macro; trade or no_trade) with the
symbol/side, the best alternative's net R, the reason and the packet link. Newest first.

Query: ``limit`` (1..1000, default 200), ``since`` (ISO timestamp, judged_at >=). Response ``{read_state, rows, total, population, counts}`` where
``read_state`` is ``read`` / ``empty`` / ``could_not_look`` (never a collapsed 0) and ``counts`` is by action and by area over the returned rows.

Open read (no session; the same tier as the other ``/api/bot`` reads): it carries analysis text and symbols, no balances, keys or account ids.
Gates this adds or changes: none. Read-only.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Optional

from fastapi import APIRouter, Query

from src.runtime import desk_decisions_feed as feed

router = APIRouter(prefix="/api/bot", tags=["desk-decisions"])


@router.get("/desk/decisions")
def desk_decisions(limit: int = Query(200, ge=1, le=1000), since: Optional[str] = Query(None)) -> Dict[str, Any]:
    out = feed.read_feed(since=since, limit=limit)
    rows = out.get("rows") or []
    out["counts"] = {"by_action": dict(Counter(str(r.get("action") or "?") for r in rows)),
                     "by_area": dict(Counter(str(r.get("area") or r.get("packet_kind") or "?") for r in rows))}
    return out
