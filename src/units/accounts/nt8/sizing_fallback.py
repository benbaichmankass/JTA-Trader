"""NinjaTrader sizing when the laptop's equity report is stale or missing (operator 2026-12-04, via Manager 12-04b).

Why this exists: ``src.units.ui.data_loaders._nt8_balance_diagnostic`` refuses a balance older than ``NT8_EQUITY_MAX_AGE_S`` (600 s)
and the coordinator then raises ``sizing_failed``, so every NT8 order is refused whenever the laptop or its NT8 sign-in drops. But
NT8 futures size to ONE contract with no per-trade risk cap (MIN-ONE-UNIT-WHOLE-UNIT-SIZING, operator 2026-12-02: "No cap: any
affordable 1 lot"; ``RiskManager.position_size`` returns 1.0 for any positive balance), the margin clamp is skipped for futures,
and the venue arbitrates affordability at submit. The balance cannot change the size, so refusing on its age only blocks a trade
the venue would accept (operator 2026-11-30: the trader runs even when signed out).

What it does: for a ``ninjatrader`` account whose live balance read failed, return the LAST balance the laptop ever reported
(any age), so the order sizes via MIN_ONE_UNIT and the venue decides; record ONE ledger row per hour on the manager's alert path
(``telegram_policy.record_suppressed``, priority high, never a Telegram message). A laptop that has NEVER reported (``None``)
still refuses: with no equity row ever there is no evidence the account exists on that bridge. Pure read + one ledger row; no new
gate, no halt.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: One manager-path ledger row per account per this many seconds while the report stays stale.
NOTE_EVERY_S = 3600


def last_known_equity(account_id: str, account_cfg: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """``{"value": float, "age_s": float | None, "basis": "net_liq" | "cash", "reported_at": str}`` for the account's NT8 name, or
    ``None`` when the account has no ``nt8_account``, the laptop never reported a usable value, or the store could not be read."""
    try:
        if account_cfg is None:
            from src.config.accounts_loader import load_accounts_dict
            account_cfg = (load_accounts_dict() or {}).get(account_id) or {}
        name = str(account_cfg.get("nt8_account") or "").strip()
        if not name:
            return None
        from src.units.accounts.nt8.bridge_store import BridgeStore
        row = BridgeStore().latest_equity(name)
        if not row:
            return None
        for basis in ("net_liq", "cash"):
            v = row.get(basis)
            if v is not None and float(v) > 0:
                return {"value": float(v), "age_s": row.get("age_s"), "basis": basis, "reported_at": row.get("reported_at")}
        return None
    except Exception as exc:  # noqa: BLE001  # allow-silent: an unreadable store keeps the old refusal, named by the caller
        logger.warning("nt8 sizing fallback: last-known equity read failed for %s: %s", account_id, exc)
        return None


def note_stale_sizing(account_id: str, info: Dict[str, Any], *, error: Optional[str] = None,
                      now: Optional[float] = None, directory=None) -> bool:
    """ONE alert-ledger row (manager path, no Telegram) per account per hour: the NT8 balance read failed and sizing used the
    last-known equity. Returns True when a row was written. Never raises."""
    try:
        from src.runtime import telegram_policy as tp

        t = float(now if now is not None else time.time())
        key = f"nt8_stale_balance_{account_id}_{int(t // NOTE_EVERY_S)}"
        if not tp.claim(key, directory):
            return False
        age = info.get("age_s")
        text = (f"NT8 balance read failed for {account_id} ({error or 'stale or unreadable laptop equity report'}); sizing with the "
                f"last-known {info.get('basis')} reported {info.get('reported_at')} "
                f"({'unknown age' if age is None else f'{age:.0f}s old'}). Futures size to one contract with no cap and the venue "
                f"arbitrates, so the order proceeds; check that the laptop bridge and NT8 sign-in are up.")
        tp.record_suppressed("alert", text, reason="nt8_stale_balance_manager_path", channel="system", priority="high")
        return True
    except Exception as exc:  # noqa: BLE001  # allow-silent: a note failure never blocks the order
        logger.warning("nt8 sizing fallback: ledger note failed for %s: %s", account_id, exc)
        return False
