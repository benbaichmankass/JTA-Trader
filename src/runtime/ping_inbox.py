"""Write a ping into the trader's inbox (``runtime_logs/pending_pings``) for the drainer to deliver (``src/bot/cloud_notifier``).

A dependency-free twin of ``execution_diagnostics._enqueue_html_ping``'s write, so the journal observer (``src/runtime/mobile_push/trade_events``,
imported by ``src.units.db.database``) can hand a trade line to the batcher without importing ``execution_diagnostics``, which pulls the broker
clients into the strategies layer (``.importlinter`` layer-guard). The inbox path is the same one ``execution_diagnostics`` uses.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from pathlib import Path
from typing import Optional

from src.utils.paths import runtime_logs_dir

logger = logging.getLogger(__name__)

PENDING_PINGS_DIR = runtime_logs_dir() / "pending_pings"


def enqueue(body: str, *, kind: str, priority: str = "normal", parse_mode: Optional[str] = "HTML",
            digest: Optional[str] = None, group: Optional[str] = None) -> Optional[Path]:
    """Atomically write one ping file; the path, or ``None`` when it could not be written (the caller then sends directly). The channel
    is the one routing table's (``telegram_channels.channel_for``). Never raises."""
    try:
        from src.runtime.telegram_channels import channel_for

        channel = channel_for(kind)
        payload = {"priority": priority, "body": body, "parse_mode": parse_mode, "kind": kind, "channel": channel}
        if digest:   # TELEGRAM-BATCH-DIGEST: the ONE line this event gets inside a batched digest (src/runtime/ping_batch.py)
            payload["digest"] = str(digest)[:300]
            if group:
                payload["group"] = str(group)[:80]
        PENDING_PINGS_DIR.mkdir(parents=True, exist_ok=True)
        path = PENDING_PINGS_DIR / f"{int(uuid.uuid4().int % 10**12):012d}-{kind}.json"
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
        return path
    except Exception as exc:  # noqa: BLE001 -- a failed write sends directly
        logger.warning("ping_inbox: %s ping enqueue failed: %s", kind, exc)
        return None
