"""NinjaTrader bridge routes: the laptop pulls order requests and posts results (NT8-VM-BRIDGE-AND-GOLIVE-LIST).

NinjaTrader 8 runs on the operator's Windows laptop, which takes no inbound connection. Its poller calls:

* ``GET  /api/bot/nt8/requests?account=Sim101&host=<name>`` -> ``{"server_time", "requests": [REQUEST, ...]}``
  (at-least-once; also the laptop's heartbeat)
* ``POST /api/bot/nt8/results`` body ``{"host": "...", "results": [RESULT, ...]}`` -> ``{"accepted","duplicate",
  "invalid"}``
* ``GET  /api/bot/nt8/status`` -> heartbeats, request counts, needs-attention list (read with the same token)

Every route checks ``X-NT8-Bridge-Token`` against the VM env ``NT8_BRIDGE_TOKEN`` (the operator originates the value;
``sync-vm-secrets`` mirrors it) and fails CLOSED: 503 when the token is unset on the VM, 401 when it is missing or
wrong. Its own header, never ``Authorization``, so a cloud proxy's injected bearer can never collide with it (the
WSD-S1-PROXY-AUTH-COLLISION lesson). The queue logic lives in ``src/units/accounts/nt8/bridge_store.py``.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException, Query, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/bot/nt8", tags=["nt8-bridge"])

NT8_TOKEN_HEADER = "X-NT8-Bridge-Token"
_MAX_RESULTS_PER_POST = 500


def _require_nt8_token(presented: str | None) -> None:
    expected = os.environ.get("NT8_BRIDGE_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="nt8 bridge is not configured (NT8_BRIDGE_TOKEN unset)")
    p = (presented or "").strip()
    if not p:
        raise HTTPException(status_code=401, detail=f"missing {NT8_TOKEN_HEADER}")
    if not hmac.compare_digest(p, expected):
        raise HTTPException(status_code=401, detail="bad token")


def _store():
    from src.units.accounts.nt8.bridge_store import BridgeStore
    return BridgeStore()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/requests")
def get_requests(account: str = Query(..., min_length=1, max_length=64),
                 host: str = Query("", max_length=64),
                 x_nt8_bridge_token: str | None = Header(default=None, alias=NT8_TOKEN_HEADER)) -> dict:
    _require_nt8_token(x_nt8_bridge_token)
    try:
        reqs = _store().pending_requests(account, host)
    except Exception as exc:  # allow-silent: logged with stack and surfaced to the laptop as 4xx/5xx (it retries)
        logger.exception("nt8 bridge: pending_requests failed")
        raise HTTPException(status_code=500, detail=f"queue read failed: {type(exc).__name__}") from exc
    return {"server_time": _now(), "account": account, "requests": reqs}


@router.post("/results")
async def post_results(request: Request,
                       x_nt8_bridge_token: str | None = Header(default=None, alias=NT8_TOKEN_HEADER)) -> dict:
    _require_nt8_token(x_nt8_bridge_token)
    try:
        body = await request.json()
    except Exception as exc:  # allow-silent: logged with stack and surfaced to the laptop as 4xx/5xx (it retries)
        raise HTTPException(status_code=400, detail="body must be JSON") from exc
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise HTTPException(status_code=400, detail='body must be {"host": "...", "results": [...]}')
    results = body["results"]
    if len(results) > _MAX_RESULTS_PER_POST:
        raise HTTPException(status_code=413, detail=f"at most {_MAX_RESULTS_PER_POST} results per post")
    host = str(body.get("host") or "")[:64]
    try:
        out = await asyncio.to_thread(lambda: _store().record_results(results, host=host))
    except Exception as exc:  # allow-silent: logged with stack and surfaced to the laptop as 4xx/5xx (it retries)
        logger.exception("nt8 bridge: record_results failed")
        raise HTTPException(status_code=500, detail=f"result write failed: {type(exc).__name__}") from exc
    return {"server_time": _now(), **out}


@router.get("/status")
def get_status(x_nt8_bridge_token: str | None = Header(default=None, alias=NT8_TOKEN_HEADER)) -> dict:
    _require_nt8_token(x_nt8_bridge_token)
    return _store().status()
