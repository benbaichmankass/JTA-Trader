"""``GET /api/bot/desk/decisions`` -- every desk decision for the console (DESK-DECISIONS-CONSOLE-DIGEST).

Operator, 2026-12-03 ~18:10Z, verbatim: *"let's do a console page and a daily digest"*. Serves ``runtime_logs/desk/decisions_feed.jsonl`` (written by
``scripts/ops/desk_intake.py`` through ``src/runtime/desk_decisions_feed.py``): one line per desk decision (scan, areas, macro; trade or no_trade) with the
symbol/side, the best alternative's net R, the reason and the packet link. Newest first.

Query: ``limit`` (1..1000, default 200), ``since`` (ISO timestamp, judged_at >=), ``outcomes`` (default true: adds the per-row order outcome, see
:mod:`src.runtime.desk_decision_outcomes`). Response ``{read_state, rows, total, population, counts}`` where
``read_state`` is ``read`` / ``empty`` / ``could_not_look`` (never a collapsed 0) and ``counts`` is by action and by area over the returned rows.

Open read (no session; the same tier as the other ``/api/bot`` reads): it carries analysis text and symbols, no balances, keys or account ids.
Gates this adds or changes: none. Read-only.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any, Dict, Optional

from fastapi import APIRouter, Query

from src.runtime import desk_decision_outcomes as outcomes
from src.runtime import desk_decisions_feed as feed

router = APIRouter(prefix="/api/bot", tags=["desk-decisions"])


@router.get("/desk/decisions")
async def desk_decisions(limit: int = Query(200, ge=1, le=1000), since: Optional[str] = Query(None),
                         outcomes_on: bool = Query(True, alias="outcomes")) -> Dict[str, Any]:
    out = await asyncio.to_thread(feed.read_feed, since=since, limit=limit)
    rows = out.get("rows") or []
    if outcomes_on and rows:
        # UI backend item 4 (2026-12-04): per row ``implemented`` / ``order_status`` / ``refusal_reason`` / ``order_package_id`` / ``fill`` /
        # ``accounts`` (null = unknown). ``outcomes_read_state`` says whether the queue + journal joins could be made.
        out["outcomes_read_state"] = await asyncio.to_thread(outcomes.enrich, rows)
    out["counts"] = {"by_action": dict(Counter(str(r.get("action") or "?") for r in rows)),
                     "by_area": dict(Counter(str(r.get("area") or r.get("packet_kind") or "?") for r in rows))}
    return out
