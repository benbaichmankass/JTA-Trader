"""``GET /api/bot/desk/pending-orders`` -- approved desk / macro limit orders not yet filled (UI backend item 3, 2026-12-04; row
UI-MACRO-PENDING-ORDERS). Tier-1 read, no session. Logic and the state vocabulary: :mod:`src.runtime.desk_pending_orders`.

Query: ``include_resolved`` (default false: accepted + unknown only; true adds filled / expired rows from the last 24 h).
Payload ``{as_of, read_state, why?, packages_read_state, counts, rows, population}``. ``read_state`` is ``read`` / ``empty`` (no rows) /
``could_not_look`` (``rows`` null, never an empty list); ``packages_read_state`` says whether the journal join could be made, and a row is
never reported ``accepted`` without it (``unknown``). Keys are the UI contract's (snake_case: ``limit_price``, ``stop_loss``, ``take_profit``,
``approved_at``, ``approval_quote``, ``good_till``, ``order_package_id``). A field a row does not carry is null: render a dash, never 0.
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
