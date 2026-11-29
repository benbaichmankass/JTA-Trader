"""One mapping table: journal ``exit_reason`` -> plain-English close label.

Operator 2026-11-29: a closed trade must say what closed it; "other" is not
an answer. ``closeReason`` (legacy bucket) stays on the wire for existing
switch statements; ``closeReasonRaw`` + ``closeReasonLabel`` carry the truth.
Population the table was built from: journal ``trades`` ids 7692-8691
(1000 rows, 253 with exit_reason) plus the writer sites in ``src/``.
Unknown future values are humanised, never "other". Null/empty -> None
(rendered "—" by the client, CLAUDE.md rule 3).
"""
from __future__ import annotations

from typing import Any, Optional

CLOSE_REASON_LABELS = {
    "sl": "Stop loss hit",
    "sl_cross": "Stop loss hit (monitor-detected)",
    "tp": "Take profit hit",
    "tp_cross": "Take profit hit (monitor-detected)",
    "stop_loss": "Stop loss hit",
    "take_profit": "Take profit hit",
    "manual": "Closed manually",
    "manual_closeall": "Closed manually (close all)",
    "operator_flatten_reconciled": "Operator flatten (reconciled)",
    "live_review_close": "Closed by live trade review",
    "max_hold": "Max hold time reached",
    "e4_time_stop_24h": "24h time stop",
    "time_decay": "Time-decay exit",
    "stale_stop": "Stale-stop exit",
    "strategy_close": "Strategy exit signal",
    "vwap_cross": "VWAP-cross exit",
    "exit_coverage_no_strategy": "Closed: no strategy owned the exit",
    "stuck_strategy_watchdog": "Closed by stuck-strategy watchdog",
    "entry_unfilled": "Entry never filled",
    "never_filled_phantom": "Never filled (phantom row)",
    "exchange_flat_reconciled": "Exchange flat (reconciled)",
    "exchange_reset_flat": "Flattened at exchange/account reset",
    "account_reset": "Account reset",
    "intent_reduce": "Reduced by intent",
    "intent_reduce_executed": "Reduced by intent",
    "options_expiry_assignment": "Options expiry / assignment",
    "netting_attributed": "Closed via netting (attributed)",
    "reconciler_filled": "Reconciler: fill confirmed",
    "reconciler_orphaned": "Reconciler: orphaned position",
    "reconciler_incomplete": "Reconciler: incomplete data",
    "timeout": "Timed out",
}


def raw_close_reason(exit_reason: Any) -> Optional[str]:
    if not isinstance(exit_reason, str) or not exit_reason.strip():
        return None
    return exit_reason.strip().lower()


def humanise(raw: str) -> str:
    s = raw.replace("_", " ").replace("-", " ").strip()
    return (s[:1].upper() + s[1:]) if s else raw


def close_reason_label(exit_reason: Any) -> Optional[str]:
    raw = raw_close_reason(exit_reason)
    if raw is None:
        return None
    if raw in CLOSE_REASON_LABELS:
        return CLOSE_REASON_LABELS[raw]
    if raw.startswith("reconciler"):
        return "Reconciler: " + humanise(raw[len("reconciler"):].strip("_") or "close")
    return humanise(raw)
