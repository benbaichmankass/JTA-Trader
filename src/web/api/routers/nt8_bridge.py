"""NinjaTrader bridge routes: the laptop pulls order requests and posts results (NT8-VM-BRIDGE-AND-GOLIVE-LIST).

NinjaTrader 8 runs on the operator's Windows laptop, which takes no inbound connection. Its poller calls:

* ``GET  /api/bot/nt8/requests?account=Sim101&host=<name>`` -> ``{"server_time", "requests": [REQUEST, ...]}``
  (at-least-once; also the laptop's heartbeat)
* ``POST /api/bot/nt8/results`` body ``{"host": "...", "results": [RESULT, ...]}`` -> ``{"accepted","duplicate",
  "invalid"}``
* ``GET  /api/bot/nt8/status`` -> heartbeats, per-host live state, per-account equity, request counts,
  needs-attention list (read with the same token)
* ``GET  /api/bot/nt8/code?host=<name>&live_state=needs_code`` -> ``{"code": "<one-time code>" | null}``: the laptop's
  login script collects a sign-in code the operator relayed. Returned ONCE, and only while that host's recorded live
  state is ``needs_code`` (NT8-LAPTOP-SCRIPTS).
* ``POST /api/bot/nt8/code`` body ``{"code": "...", "host": "*"}`` -> the OPERATOR relays an authenticator code
  (always-on device-session auth, ``require_device_session``; the Telegram ``/nt8code`` command writes the same
  store). Held 3 minutes, single use, never logged or echoed.

The laptop also sends, on every ``/requests`` poll, ``live_state`` (its NT8 Live connection: connected | signing_in |
not_connected | needs_human | needs_code | unknown | stale) and, for an account it could read, ``cash`` /
``net_liq`` / ``buying_power`` / ``equity_source``. Entering ``needs_human`` or ``needs_code`` sends ONE high-priority
operator alert (``notify.send_telegram_direct``, so the alert ledger records it and the manager is woken).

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
import threading
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from src.web.api.auth import require_device_session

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


#: Mirrors ``bridge_store.OPERATOR_LIVE_STATES`` / ``CODE_TTL_S`` (imported lazily there; literal here so the
#: router imports nothing heavy at module load). ``tests/test_nt8_bridge.py`` asserts they agree.
OPERATOR_STATES = frozenset({"needs_human", "needs_code"})
CODE_TTL_S = 180


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _alert_text(host: str, state: str, prev: str | None) -> str:
    if state == "needs_code":
        ask = ("NinjaTrader is asking for a sign-in code. Reply in THIS chat with /nt8code <code> "
               "(the System bot; the Claude bot accepts it too) within 3 minutes; the laptop types it in.")
    else:
        ask = ("NinjaTrader's live sign-in needs a person (a prompt the scripts cannot answer). The laptop leaves "
               "the window open; see nt8-needs-human.txt on the laptop.")
    return f"NT8 {host}: live connection {state} (was {prev or 'never reported'}). {ask} Account 1753042 cannot trade until it reconnects."


def _send_live_state_alert(host: str, state: str, prev: str | None) -> None:
    """ONE operator alert per transition into needs_human / needs_code. Off the request thread, best effort."""
    def _go() -> None:
        try:
            from src.runtime.notify import send_telegram_direct
            send_telegram_direct(_alert_text(host, state, prev), parse_mode=None, kind="alert", channel="system",
                                 priority="high", dedup_key=f"nt8_live_state:{host}:{state}")
        except Exception:  # allow-silent: logged with stack; the attention row in nt8_bridge.db still records it
            logger.exception("nt8 bridge: live-state alert failed (host=%s state=%s)", host, state)
    threading.Thread(target=_go, name="nt8-live-state-alert", daemon=True).start()


def _send_forced_release_alert(account: str, fr: dict) -> None:
    """ONE high-priority alert per force-released flatten (BridgeStore.release_stuck_closes). Off-thread, best effort."""
    text = (f"NT8 {account}: flatten {fr.get('close_id')} was stuck waiting for an exit-leg cancel read-back and was "
            f"RELEASED anyway (cancels re-sent: {fr.get('cancels_resent') or 'none open'}). Check the venue now: the "
            "position should be flat; an exit leg filling now would reverse it.")

    def _go() -> None:
        try:
            from src.runtime.notify import send_telegram_direct
            send_telegram_direct(text, parse_mode=None, kind="alert", channel="system", priority="high",
                                 dedup_key=f"nt8_forced_release:{fr.get('close_id')}")
        except Exception:  # allow-silent: logged with stack; the close_forced_release attention row still records it
            logger.exception("nt8 bridge: forced-release alert failed (%s)", fr.get("close_id"))
    threading.Thread(target=_go, name="nt8-forced-release-alert", daemon=True).start()


def _record_host_side(host: str, account: str, live_state: str | None, equity: dict) -> None:
    """Record the poll's live state + equity. Contained: a failure here never fails the order poll."""
    try:
        st = _store()
        r = st.record_host_state(host or "?", live_state)
        if r.get("alert"):
            _send_live_state_alert(host or "?", r["live_state"], r["previous"])
        if any(v not in (None, "") for k, v in equity.items() if k != "source"):
            st.record_equity(host or "?", account, cash=equity.get("cash"), net_liq=equity.get("net_liq"),
                             buying_power=equity.get("buying_power"), source=equity.get("source"))
    except Exception:  # allow-silent: logged with stack; the order queue is served regardless (no halting)
        logger.exception("nt8 bridge: host state / equity record failed (host=%s)", host)


@router.get("/requests")
def get_requests(account: str = Query(..., min_length=1, max_length=64),
                 host: str = Query("", max_length=64),
                 live_state: str | None = Query(None, max_length=32),
                 cash: str | None = Query(None, max_length=32),
                 net_liq: str | None = Query(None, max_length=32),
                 buying_power: str | None = Query(None, max_length=32),
                 equity_source: str | None = Query(None, max_length=32),
                 x_nt8_bridge_token: str | None = Header(default=None, alias=NT8_TOKEN_HEADER)) -> dict:
    _require_nt8_token(x_nt8_bridge_token)
    try:
        st = _store()
        reqs = st.pending_requests(account, host)
    except Exception as exc:  # allow-silent: logged with stack and surfaced to the laptop as 4xx/5xx (it retries)
        logger.exception("nt8 bridge: pending_requests failed")
        raise HTTPException(status_code=500, detail=f"queue read failed: {type(exc).__name__}") from exc
    for fr in getattr(st, "forced_releases", None) or []:
        if fr.get("action") == "released":
            _send_forced_release_alert(account, fr)
    _record_host_side(host, account, live_state,
                      {"cash": cash, "net_liq": net_liq, "buying_power": buying_power, "source": equity_source})
    return {"server_time": _now(), "account": account, "requests": reqs}


@router.get("/code")
def get_code(host: str = Query(..., min_length=1, max_length=64),
             live_state: str | None = Query(None, max_length=32),
             x_nt8_bridge_token: str | None = Header(default=None, alias=NT8_TOKEN_HEADER)) -> dict:
    """The laptop login script collects a relayed sign-in code. ``null`` unless the host is in ``needs_code``."""
    _require_nt8_token(x_nt8_bridge_token)
    st = _store()
    if live_state is not None:
        r = st.record_host_state(host, live_state)
        if r.get("alert"):
            _send_live_state_alert(host, r["live_state"], r["previous"])
    code = st.take_code(host)
    if code is not None:
        logger.info("nt8 bridge: a relayed sign-in code was handed to host=%s", host)  # never the code itself
    return {"server_time": _now(), "host": host, "live_state": st.host_live_state(host), "code": code}


@router.post("/code")
async def post_code(request: Request, _session: Annotated[dict, Depends(require_device_session)]) -> dict:
    """The OPERATOR relays an authenticator code (signed-in device session). Never logged, never echoed."""
    try:
        body = await request.json()
    except Exception as exc:  # allow-silent: surfaced to the caller as 400
        raise HTTPException(status_code=400, detail="body must be JSON") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail='body must be {"code": "...", "host": "*"}')
    code = str(body.get("code") or "").strip()
    host = str(body.get("host") or "*").strip()[:64] or "*"
    st = _store()
    if not st.valid_code(code):
        raise HTTPException(status_code=400, detail="code must be 3-21 letters/digits (one dash allowed)")
    expires = st.put_code(code, host)
    logger.info("nt8 bridge: operator relayed a sign-in code for host=%s (ttl %ss)", host, CODE_TTL_S)
    return {"server_time": _now(), "stored": True, "host": host,
            "expires_at": datetime.fromtimestamp(expires, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "host_live_state": st.host_live_state(host) if host != "*" else None}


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
