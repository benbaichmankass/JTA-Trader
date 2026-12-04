"""``GET /api/bot/desk/pending-orders`` -- approved desk / macro limit orders not yet filled (UI backend item 3, 2026-12-04; row
UI-MACRO-PENDING-ORDERS). Tier-1 read, no session. Logic and the state vocabulary: :mod:`src.runtime.desk_pending_orders`.

Query: ``include_resolved`` (default false: pending + unknown only; true adds filled / expired rows from the last 24 h).
Payload ``{as_of, read_state, packages_read_state, counts, rows, population}``. ``read_state`` is ``read`` or ``could_not_look``
(``rows`` is then null, never an empty list); ``packages_read_state`` says whether the journal join could be made, and a row is
never reported ``pending`` without it (``unknown``). A field a row does not carry is null: render a dash, never 0.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, Query

from src.runtime import desk_pending_orders as dpo

router = APIRouter(prefix="/api/bot", tags=["desk-pending-orders"])


@router.get("/desk/pending-orders")
async def desk_pending_orders(include_resolved: bool = Query(False)) -> Dict[str, Any]:
    # file + sqlite reads: off the event loop (RISK-3 convention for the read routes)
    return await asyncio.to_thread(dpo.read_pending, include_resolved=include_resolved)
