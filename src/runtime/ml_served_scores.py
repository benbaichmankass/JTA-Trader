"""Served-score record for the ml_entry family (row DESK-MERGED-SETUP-BUILD item 3b) — OBSERVATION ONLY.

The ml_entry builders decide on every 4th closed 1h bar. The score behind each decision used to live only in the
``ml_entry_eval`` audit row's free-text ``reason`` (``below_tau:pred=..;p_long=..;p_short=..;tau=..;n_ref=..``) and in the
INFO log line; the audit tail the diag route serves is the last ~1000 lines (~10 minutes), so the 4-hourly score is almost never
in it. This module keeps the score where a read route can find it:

* :func:`record` is called BESIDE the existing decision log line. It (a) emits ONE structured ``ml_entry_score`` audit row (typed
  fields, nothing for a consumer to parse) and (b) updates a tiny atomic snapshot ``runtime_logs/ml_served_scores.json`` holding
  the LATEST decision per ``strategy|symbol``.
* It NEVER raises and returns nothing the caller uses: a failure here is logged and the decision is exactly what it was. It reads
  its arguments, changes none of them, and touches no config, threshold, model, order package or order path.
* ``not_a_decision_bar`` / pending / out-of-scope outcomes carry no score and are not recorded (that is most hourly calls).

The read side is ``src/web/api/routers/ml_served_scores.py`` (``GET /api/bot/ml/served_scores``).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from src.utils.paths import runtime_logs_dir

logger = logging.getLogger(__name__)

EVENT = "ml_entry_score"
SNAPSHOT_NAME = "ml_served_scores.json"
_LOCK = threading.Lock()
_NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"
_FIELDS = {"pred_net_r": "pred", "p_long": "p_long", "p_short": "p_short", "tau": "tau", "n_ref": "n_ref"}


def snapshot_path() -> Path:
    return runtime_logs_dir() / SNAPSHOT_NAME


def _num(text: str, key: str) -> Optional[float]:
    m = re.search(rf"(?:^|[:;\s]){re.escape(key)}={_NUM}", text)
    return float(m.group(1)) if m else None


def parse_reason(reason: Any) -> Dict[str, Any]:
    """Numbers in a ``below_tau:`` / ``cost_gate:`` reason string (``pred= p_long= p_short= tau= n_ref=``); {} when none."""
    text = str(reason or "")
    out: Dict[str, Any] = {}
    for field, key in _FIELDS.items():
        v = _num(text, key)
        if v is not None:
            out[field] = int(v) if field == "n_ref" else v
    return out


def _outcome(reason: Any, side: Any) -> Optional[str]:
    if reason is None:
        return "evaluated" if side else None
    r = str(reason)
    if r.startswith("below_tau"):
        return "no_signal"
    if r.startswith("cost_gate"):
        return "cost_gated"
    return None  # not_a_decision_bar, reference_symbols:..., session/market refusals: no score to keep


def build_record(strategy: str, symbol: str, timeframe: str, *, reason: Any = None, side: Any = None,
                 meta: Any = None, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The typed record for one decision, or None when the outcome carries no score. Pure."""
    outcome = _outcome(reason, side)
    if outcome is None:
        return None
    nums = parse_reason(reason) if reason is not None else {}
    if reason is None and isinstance(meta, dict):
        for field, mkey in (("p_long", "p_long"), ("p_short", "p_short"), ("tau", "tau"), ("n_ref", "n_reference")):
            if meta.get(mkey) is not None:
                nums[field] = meta[mkey]
    if not any(nums.get(k) is not None for k in ("p_long", "p_short")):
        return None
    t = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {"strategy": str(strategy), "symbol": str(symbol), "timeframe": str(timeframe), "outcome": outcome,
            "side": (str(side) if side else None), "p_long": nums.get("p_long"), "p_short": nums.get("p_short"),
            "tau": nums.get("tau"), "pred_net_r": nums.get("pred_net_r"), "n_ref": nums.get("n_ref"),
            "decided_at_utc": t.isoformat()}


def _write_snapshot(rec: Dict[str, Any], path: Path) -> None:
    key = f"{rec['strategy']}|{rec['symbol']}"
    with _LOCK:
        try:
            cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            items = cur.get("items") if isinstance(cur, dict) and isinstance(cur.get("items"), dict) else {}
        except (OSError, ValueError):
            items = {}  # a torn / unreadable file restarts from this decision; the audit rows keep the history
        items[key] = rec
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "items": items}, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)  # atomic: a reader never sees a half-written file


def record(strategy: str, symbol: str, timeframe: str, *, reason: Any = None, side: Any = None, meta: Any = None) -> None:
    """Emit the ``ml_entry_score`` audit row and update the latest-score snapshot. Never raises; returns None."""
    try:
        rec = build_record(strategy, symbol, timeframe, reason=reason, side=side, meta=meta)
        if rec is None:
            return
        try:
            from src.utils.signal_audit_logger import log_signal

            log_signal({"event": EVENT, **rec})
        except Exception:  # noqa: BLE001  # allow-silent: observation only; logged below via the outer handler pattern
            logger.exception("ml_served_scores: audit row failed for %s %s", strategy, symbol)
        _write_snapshot(rec, snapshot_path())
    except Exception:  # noqa: BLE001  # allow-silent: observation only, must never change a decision
        logger.exception("ml_served_scores: record failed for %s %s", strategy, symbol)
