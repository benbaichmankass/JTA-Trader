"""TELEGRAM-BATCH-DIGEST -- coalesce a batch of trade pings into ONE Telegram message, in the drainer.

Operator, 2026-12-03 ~21:40Z, verbatim: "If a review session does a big batch of changes, then send them all in one ping instead of all the
separate ones. In the same way that I think also, like, if we open or close lots of trades at the same time, then those also come in batches
instead of as separate pings." Manager 12-03d approved the design the same evening.

MEASURED (live-review apply OPS-20261203T212940Z-exec-aa7422, tighten_sl on ETH + ADA): 5 trade-update events, 2 delivered to TRADES 17 s apart.

Rules (all pure here; ``src/bot/cloud_notifier._drain_one_ping_dir`` applies them to the trader's own inbox only):
* Only kinds in :data:`BATCH_KINDS` whose payload carries a ``digest`` line (one short line the emitter wrote) are batchable. Anything else is sent
  exactly as before: other kinds, a ping with no digest line (an older queued file), an unreadable payload.
* NEVER HELD: ``priority`` high / critical / urgent, and every kind not in BATCH_KINDS (errors, rejections, exchange_rejected, execution_alert,
  manager / system pings, red flags). A never-held ping neither waits nor makes its group mates leave early.
* Group = (kind, payload ``group`` if the emitter stamped one, else the kind alone). The window is :data:`WINDOW_S` from the OLDEST ping of the
  group (the file's mtime is its enqueue time), so no batchable ping waits longer than the window plus one drain tick (5 s).
* A group that reached the window is sent: ONE digest when it has two or more pings, the ORIGINAL ping unchanged when it has one.
Every original stays visible: the drainer ledgers each member as ``batched`` with the digest's key; only the Telegram send is grouped.
"""
from __future__ import annotations

import hashlib
import html
from typing import Any, Dict, List, Optional

WINDOW_S = 30.0
#: TELEGRAM-OPERATOR-PINGS-FIX (operator 2026-12-04 ~08:15Z: "I'm still getting individual trade pings for, like, when the macro desk just opened now,
#: like 3 or 4 trades ... Those are supposed to come in as a digest"): the journal observer's live OPEN / CLOSE lines (kinds ``trade_opened`` /
#: ``trade_closed``, one per real-money / prop trade) now ride the same batcher, with a longer window because a desk release or a review opens its trades
#: tens of seconds apart (08:02:51, 08:03:13, 08:03:51 today). A kind not listed here uses ``WINDOW_S``.
WINDOW_BY_KIND = {"trade_opened": 120.0, "trade_closed": 120.0}
BATCH_KINDS = ("trade-update", "trade-open", "trade-close", "trade_opened", "trade_closed")
NEVER_HELD_PRIORITIES = ("high", "critical", "urgent")
_HEADERS = {
    "trade-update": "✏️ TRADE UPDATED — {n} changes",
    "trade-open": "🟢 TRADES OPENED — {n}",
    "trade-close": "🔴 TRADES CLOSED — {n}",
    "trade_opened": "🟩 TRADES OPENED — {n}",
    "trade_closed": "🔴 TRADES CLOSED — {n}",
}


def never_held(payload: Any) -> bool:
    """True for a ping that must go out at once: not a batchable kind, no digest line, or an urgent priority. Pure; garbage is never held."""
    if not isinstance(payload, dict):
        return True
    if str(payload.get("kind") or "") not in BATCH_KINDS:
        return True
    if not str(payload.get("digest") or "").strip():
        return True
    return str(payload.get("priority") or "normal").strip().lower() in NEVER_HELD_PRIORITIES


def _group_key(payload: Dict[str, Any]) -> str:
    return f"{payload['kind']}|{str(payload.get('group') or payload['kind'])}"


def digest_payload(kind: str, members: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The ONE ping that replaces ``members`` (their payloads, oldest first). The header keeps the phrase the policy rule
    ``paper_trade_updated`` matches ("TRADE UPDATED"), so a batch of paper-only updates is judged by the same rule as the singles."""
    lines = [html.escape(str(m["payload"]["digest"]).strip()) for m in members]
    head = _HEADERS[kind].format(n=len(members))
    body = f"<b>{head}</b>\n" + "\n".join(f"• {ln}" for ln in lines)
    return {"priority": "normal", "body": body, "parse_mode": "HTML", "kind": kind, "channel": "trades"}


def window_for(kind: str, window_s: Optional[float] = None) -> float:
    """The hold window of ``kind``: an explicit ``window_s`` wins (tests), else its ``WINDOW_BY_KIND`` entry, else ``WINDOW_S``."""
    return float(window_s) if window_s is not None else float(WINDOW_BY_KIND.get(kind, WINDOW_S))


def plan(entries: List[Dict[str, Any]], now: float, window_s: Optional[float] = None) -> Dict[str, Any]:
    """``entries`` = [{name, payload, mtime}] (oldest first). Returns
    ``{"send_now": [names], "hold": [names], "batches": [{"key", "names", "payload"}]}``. ``send_now`` keeps the entries' order. Pure; never raises."""
    send_now: List[str] = []
    hold: List[str] = []
    batches: List[Dict[str, Any]] = []
    groups: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for e in entries:
        try:
            payload, mtime = e.get("payload"), e.get("mtime")
            if never_held(payload) or not isinstance(mtime, (int, float)):
                send_now.append(e["name"])
                continue
            k = _group_key(payload)
            if k not in groups:
                groups[k] = []
                order.append(k)
            groups[k].append(e)
        except Exception:  # noqa: BLE001  # allow-silent: an entry the planner cannot read is sent as before, never held, never lost
            send_now.append(e.get("name"))
    for k in order:
        mem = groups[k]
        oldest = min(m["mtime"] for m in mem)
        if now - oldest < window_for(mem[0]["payload"]["kind"], window_s):
            hold += [m["name"] for m in mem]
        elif len(mem) == 1:
            send_now.append(mem[0]["name"])
        else:
            mem = sorted(mem, key=lambda m: (m["mtime"], m["name"]))
            kind = mem[0]["payload"]["kind"]
            key = hashlib.sha1("|".join(m["name"] for m in mem).encode()).hexdigest()[:12]
            batches.append({"key": f"batch:{kind}:{key}", "names": [m["name"] for m in mem], "payload": digest_payload(kind, mem)})
    # keep the original order of the pass-through names (the planner appended garbage / urgent entries as it met them)
    pos = {e["name"]: i for i, e in enumerate(entries)}
    send_now.sort(key=lambda n: pos.get(n, 0))
    hold.sort(key=lambda n: pos.get(n, 0))
    return {"send_now": send_now, "hold": hold, "batches": batches}


__all__ = ["WINDOW_S", "WINDOW_BY_KIND", "BATCH_KINDS", "plan", "never_held", "digest_payload", "window_for"]
