"""NT8-JOURNAL-RECONCILE: the laptop's read-backs become the trade journal's truth for NinjaTrader accounts.

``execute_pkg`` journals a NinjaTrader entry the moment the bracket is QUEUED (status ``open``, the planned entry,
``sl_order_id`` / ``tp_order_id`` = ``<base>-SL`` / ``<base>-TP``, ``broker_order_id`` = ``<base>``). Nothing else
ever looked at what NT8 then did, because the venue-order reconcilers (``clients.account_order_status`` /
``account_open_positions``) are not wired for ``ninjatrader``. This module is that missing reader: it walks the open
NinjaTrader journal rows and, from :meth:`BridgeStore.bracket_view`, writes back

* an entry FILLED  -> ``entry_price`` = the venue's average fill (the plan kept in ``notes.package_entry``);
* an entry REJECTED / CANCELLED / expired without a fill -> the row closes ``entry_unfilled`` (nothing was held);
* an exit leg FILLED -> the row closes ``sl`` / ``tp`` at that leg's fill; a flatten (``-MX``) FILLED -> closes at
  its fill; both exit legs gone and no flatten of ours -> the position was closed on the laptop side: the row closes
  ``nt8_flat_unattributed`` (no exit price invented) and an attention row ``closed_unattributed`` is raised.

PnL is left to ``order_monitor._sweep_local_pnl_for_unpriced`` (entry x exit x qty x contract multiplier), the same
as every other flat-finalise path. The linked order package is closed through the caller's cascade.

Two records come from here, each idempotent in ``BridgeStore.claim_notification``. Both are alert-ledger rows on the
manager's path (priority high, so ``alerts_ledger.wakes_manager`` fires); the first-fill record ALSO sends ONE Telegram
ping to the operator, for the first-ever real-money fill on the account only (a milestone):

* the FIRST-FILL record for a real-money NinjaTrader entry (symbol, side, qty, average price, and whether the SL and TP
  are at the venue, from the laptop's own read-back of those two orders);
* the red-flag poster (ledger rows) for money-risk ``nt8_attention`` rows (``entry_rejected`` first among them).

No halting: every row and every ping is contained; a failure is logged and retried on the next sweep.
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

#: Recorded attention kinds that mean money may be at risk or an order never opened: each posts ONE alert.
ALERT_KINDS = frozenset({
    "entry_rejected", "refused", "error", "exit_leg_rejected", "exit_leg_refused", "exit_leg_error",
    "close_rejected", "possible_reversed_position", "closed_unattributed",
})
#: A leg at the venue: NT8 accepted it and it is resting (or already done).
LEG_AT_VENUE = frozenset({"ACCEPTED", "WORKING", "FILLED"})
#: After an entry fill, wait this long for the SL/TP read-backs before pinging with what is known.
LEG_CONFIRM_WAIT_S = 90.0
ENTRY_UNFILLED = "entry_unfilled"
FLAT_UNATTRIBUTED = "nt8_flat_unattributed"
#: Flatten close label when the row itself carries none (the VM asked for this close).
FLATTEN_REASON = "nt8_flatten"
_LOOKBACK_DAYS = 14


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fill_iso(t: Any) -> str:
    """The laptop's ``t`` (UTC ``%Y-%m-%dT%H:%M:%SZ``) as the journal's ISO form; now when unreadable."""
    try:
        return datetime.strptime(str(t), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return _now_iso()


def _notes(raw: Any) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _filled(leg: dict | None) -> bool:
    return bool(leg) and leg.get("state") == "FILLED" and (leg.get("filled") or 0) > 0


def decide(view: dict) -> dict:
    """Pure: what the journal row should do given one bracket's read-backs.

    Returns ``{"action": ..., ...}`` with action one of ``skip`` (not ours / nothing read yet), ``wait``,
    ``entry_fill`` (entry filled, still open), ``close`` (``reason``, ``price``, ``t``) or ``unfilled``.
    """
    if not view.get("known"):
        return {"action": "skip", "why": "not_a_bridge_order"}
    L = view["legs"]
    e = L["entry"]
    if not _filled(e):
        gone = e.get("state") in ("REJECTED", "CANCELLED") or e.get("request_status") == "expired"
        if gone and not (e.get("filled") or 0) > 0:
            return {"action": "unfilled", "why": e.get("state") or "expired"}
        return {"action": "wait", "why": f"entry_{(e.get('state') or 'no_readback').lower()}"}
    out: dict[str, Any] = {"entry_avg": e.get("avg"), "entry_qty": e.get("filled"), "entry_t": e.get("t")}
    for name, reason in (("sl", "sl"), ("tp", "tp"), ("close", FLATTEN_REASON)):
        if _filled(L.get(name)):
            leg = L[name]
            return {**out, "action": "close", "reason": reason, "price": leg.get("avg"), "t": leg.get("t"),
                    "leg": leg["id"]}
    sl, tp, mx = L.get("sl"), L.get("tp"), L.get("close")
    exits_gone = all(x is not None and x.get("state") in ("CANCELLED", "REJECTED") for x in (sl, tp))
    if exits_gone and mx is None:
        return {**out, "action": "close", "reason": FLAT_UNATTRIBUTED, "price": None, "t": None, "leg": None,
                "unattributed": True}
    return {**out, "action": "entry_fill"}


def _legs_text(view: dict) -> tuple[str, str]:
    def one(name: str) -> str:
        leg = view["legs"].get(name)
        st = (leg or {}).get("state")
        return "YES (at venue)" if st in LEG_AT_VENUE else f"NOT CONFIRMED (laptop read-back: {st or 'none yet'})"
    return one("sl"), one("tp")


def _first_fill_text(row: dict, view: dict, d: dict) -> str:
    sl, tp = _legs_text(view)
    side = str(row.get("direction") or "?").upper()
    return (f"NT8 {row.get('account_id')}: entry FILLED {side} {d.get('entry_qty'):g} {row.get('symbol')} "
            f"@ avg {d.get('entry_avg')}. SL at venue: {sl}. TP at venue: {tp}. "
            f"(bracket {row.get('broker_order_id')}, NinjaTrader account {view.get('account')})")


def _default_notify(text: str, *, kind: str, channel: str, dedup_key: str) -> bool:
    """Record the row on the MANAGER's alert path (the alert ledger, priority high -> ``wakes_manager``): no new
    Telegram message. A real-money NT8 trade already pings the trades bot at placement (``insert_trade`` ->
    ``trade_opened``, class real_money -> ``should_send_trade`` sends), so the fill is a ledger row, not a second
    message (operator 2026-12-04 08:15Z: fill messages are redundant with the trades bot; a digest is coming)."""
    from src.runtime.telegram_policy import record_suppressed
    reason = "first_fill_manager_path" if kind == "nt8_fill" else "attention_manager_path"
    return bool(record_suppressed(kind, text, reason=reason, channel=channel, priority="high", key=dedup_key))


def _telegram_notify(text: str, *, kind: str, channel: str, dedup_key: str) -> bool:
    """The ONE operator Telegram message of this module: the first-ever real-money NT8 fill (operator 2026-12-04
    08:23Z). A labelled kind, so config/telegram_policy.yaml ledger_only shape rules do not swallow it."""
    from src.runtime import telegram_channels
    return bool(telegram_channels.send(kind, text, parse_mode=None))


def _ping_once(store: Any, key: str, text: str, *, kind: str, channel: str, notify: Callable[..., bool]) -> bool:
    """Send ``text`` once per ``key``. The claim is taken first (so a crash cannot double-send) and released when the
    send fails, so the next sweep retries. Never raises."""
    try:
        if not store.claim_notification(key):
            return False
        try:
            ok = notify(text, kind=kind, channel=channel, dedup_key=key)
        except Exception:  # allow-silent: logged with stack; the claim is released so the next sweep retries
            logger.exception("nt8 journal reconcile: ping %s raised", key)
            ok = False
        if not ok:
            store.release_notification(key)
        return bool(ok)
    except Exception:  # allow-silent: logged with stack; contained per ping (no halting)
        logger.exception("nt8 journal reconcile: ping %s failed", key)
        return False


def post_attention_alerts(store: Any, *, notify: Callable[..., bool] | None = None,
                          kinds: Iterable[str] = ALERT_KINDS) -> int:
    """ONE ledger row per open, money-risk ``nt8_attention`` row (red-flag poster for ``needs_attention()``)."""
    notify = notify or _default_notify
    sent = 0
    wanted = frozenset(kinds)
    for a in store.needs_attention():
        if a.get("source") != "recorded" or a.get("kind") not in wanted or a.get("seq") is None:
            continue
        text = (f"NT8 {a.get('account') or '?'}: {a['kind']} on {a.get('request_id')} at {a.get('at')}. "
                f"{str(a.get('detail') or '')[:300]}")
        if _ping_once(store, f"attn:{a['seq']}", text, kind="alert", channel="system", notify=notify):
            sent += 1
    return sent


def reconcile_nt8_journal(db: Any, *, cfgs: dict | None, store: Any = None,
                          cascade: Callable[..., Any] | None = None, notify: Callable[..., bool] | None = None,
                          telegram: Callable[..., bool] | None = None, limit: int = 100) -> dict:
    """One sweep. ``cfgs`` is ``{account_id: cfg}`` (only ``exchange == "ninjatrader"`` accounts are read).

    ``cascade(db, trade_id, close_reason=..., caller=...)`` closes the linked order package (order_monitor's
    ``_cascade_close_linked_package``). Best-effort, never raises; returns counts.
    """
    out = {"scanned": 0, "entry_filled": 0, "closed": 0, "unfilled": 0, "pinged": 0, "telegram_first_fill": 0, "alerts": 0, "waiting": 0,
           "errors": 0}
    nt8_accounts = sorted(a for a, c in (cfgs or {}).items()
                          if str((c or {}).get("exchange") or "").lower() == "ninjatrader")
    if not nt8_accounts:
        return out
    notify = notify or _default_notify
    telegram = telegram or _telegram_notify
    try:
        if store is None:
            from src.units.accounts.nt8.bridge_store import BridgeStore
            store = BridgeStore()
        out["alerts"] = post_attention_alerts(store, notify=notify)
    except Exception:  # allow-silent: logged with stack; the journal pass below still runs
        logger.exception("nt8 journal reconcile: attention poster failed")
        out["errors"] += 1
    if store is None:
        return out
    try:
        conn = db.connect()
        try:
            conn.row_factory = __import__("sqlite3").Row
            marks = ",".join("?" for _ in nt8_accounts)
            rows = [dict(r) for r in conn.execute(
                "SELECT id, account_id, symbol, direction, position_size, entry_price, notes, broker_order_id,"
                " account_class, order_package_id FROM trades WHERE status='open' AND COALESCE(is_backtest,0)=0"
                f" AND account_id IN ({marks}) AND COALESCE(broker_order_id,'') != ''"
                " AND datetime(created_at) >= datetime('now', ?) ORDER BY id DESC LIMIT ?",
                (*nt8_accounts, f"-{_LOOKBACK_DAYS} days", int(limit))).fetchall()]
        finally:
            conn.close()
    except Exception:  # allow-silent: logged with stack; next sweep retries
        logger.exception("nt8 journal reconcile: open-row scan failed")
        out["errors"] += 1
        return out
    from src.utils.json_notes import dump_capped
    for row in rows:
        out["scanned"] += 1
        try:
            base = str(row["broker_order_id"])
            view = store.bracket_view(base)
            d = decide(view)
            if d["action"] in ("skip", "wait"):
                out["waiting"] += 1
                continue
            notes = _notes(row.get("notes"))
            if d["action"] == "unfilled":
                notes.update({"closed_by": "nt8_journal_reconcile", "closed_at": _now_iso(),
                              "closed_reason": f"entry order {base}-E ended {d['why']} with no fill: no position "
                                               "was ever held. PnL left null, not priced."})
                db.update_trade(int(row["id"]), {"status": "closed", "exit_reason": ENTRY_UNFILLED,
                                                 "closed_at": notes["closed_at"], "notes": dump_capped(notes, 2000)})
                if cascade:
                    cascade(db, row["id"], close_reason=ENTRY_UNFILLED, caller="nt8_journal_reconcile")
                out["unfilled"] += 1
                continue
            # entry FILLED from here on
            if not notes.get("nt8_entry_fill"):
                avg = d.get("entry_avg")
                fields: dict[str, Any] = {}
                notes["nt8_entry_fill"] = {"avg": avg, "qty": d.get("entry_qty"), "t": d.get("entry_t")}
                if avg and avg > 0:
                    notes["package_entry"] = row.get("entry_price")
                    notes["entry_price_source"] = "nt8_fill"
                    notes.pop("entry_price_source_reason", None)
                    fields["entry_price"] = float(avg)
                fields["notes"] = dump_capped(notes, 2000)
                db.update_trade(int(row["id"]), fields)
                out["entry_filled"] += 1
            first_ever_key = f"first_ever_fill:{row.get('account_id')}"
            if str(row.get("account_class") or "").lower() == "real_money" and (
                    not store.was_notified(f"first_fill:{base}") or not store.was_notified(first_ever_key)):
                legs = view["legs"]
                legs_known = all((legs.get(n) or {}).get("state") for n in ("sl", "tp"))
                age = time.time() - float((legs["entry"] or {}).get("received_at") or 0)
                if legs_known or age >= LEG_CONFIRM_WAIT_S:
                    text = _first_fill_text(row, view, d)
                    # (a) the manager's ledger row, one per entry id
                    if not store.was_notified(f"first_fill:{base}") and _ping_once(
                            store, f"first_fill:{base}", text, kind="nt8_fill", channel="trades", notify=notify):
                        out["pinged"] += 1
                    # (b) ONE Telegram ping to the operator, for the first real-money fill ever on the account
                    # (a milestone; later fills reach the trades bot via insert_trade and the ledger row above)
                    if not store.was_notified(first_ever_key) and _ping_once(
                            store, first_ever_key, text, kind="nt8_fill", channel="trades", notify=telegram):
                        out["telegram_first_fill"] += 1
            if d["action"] == "close":
                notes = _notes(db.get_trades(filters={"id": int(row["id"])})[0].get("notes")) or notes
                closed_at = _fill_iso(d.get("t"))
                notes.update({"closed_by": "nt8_journal_reconcile", "closed_at": closed_at,
                              "exit_reason_source": "nt8_read_back", "nt8_exit_leg": d.get("leg")})
                upd: dict[str, Any] = {"status": "closed", "exit_reason": d["reason"], "closed_at": closed_at}
                if d.get("price"):
                    upd["exit_price"] = float(d["price"])
                    notes["exit_price_source"] = "nt8_fill"
                    notes["nt8_exit_fill"] = {"avg": float(d["price"]), "leg": d.get("leg"), "t": d.get("t")}
                else:
                    notes["exit_price_source"] = "unmeasured"
                upd["notes"] = dump_capped(notes, 2000)
                db.update_trade(int(row["id"]), upd)
                if cascade:
                    cascade(db, row["id"], close_reason=d["reason"], caller="nt8_journal_reconcile")
                if d.get("unattributed"):
                    # one attention row: the operator sees the close the VM never asked for
                    store.raise_attention(f"{base}-E", "closed_unattributed",
                                          f"{base}: both exit legs are gone and no flatten was queued by the VM: the "
                                          "position was closed on the laptop side; journal row closed without an "
                                          "exit price.")
                out["closed"] += 1
        except Exception:  # allow-silent: logged with stack; contained per row (no halting), retried next sweep
            logger.exception("nt8 journal reconcile: row %s failed", row.get("id"))
            out["errors"] += 1
    _settle_vm_requested_closes(db, store, nt8_accounts, out, limit)
    return out


def _settle_vm_requested_closes(db: Any, store: Any, accounts: list[str], out: dict, limit: int) -> None:
    """A close the VM asked for is journaled closed the moment the flatten is QUEUED (the monitor cannot wait for
    the laptop). Once the flatten's FILLED reads back, give the still-unpriced row the venue's fill as its exit
    price (``pnl IS NULL`` only: a row already priced is never rewritten). The local-PnL sweep then prices it."""
    from src.utils.json_notes import dump_capped
    try:
        conn = db.connect()
        try:
            conn.row_factory = __import__("sqlite3").Row
            marks = ",".join("?" for _ in accounts)
            rows = [dict(r) for r in conn.execute(
                "SELECT id, broker_order_id, notes FROM trades WHERE status='closed' AND pnl IS NULL"
                f" AND COALESCE(is_backtest,0)=0 AND account_id IN ({marks}) AND COALESCE(broker_order_id,'') != ''"
                " AND COALESCE(notes,'') NOT LIKE '%nt8_exit_fill%' AND COALESCE(exit_reason,'') != ?"
                " AND datetime(COALESCE(closed_at, created_at)) >= datetime('now', '-3 days')"
                " ORDER BY id DESC LIMIT ?", (*accounts, ENTRY_UNFILLED, int(limit))).fetchall()]
        finally:
            conn.close()
    except Exception:  # allow-silent: logged with stack; next sweep retries
        logger.exception("nt8 journal reconcile: closed-row scan failed")
        out["errors"] += 1
        return
    for row in rows:
        try:
            view = store.bracket_view(str(row["broker_order_id"]))
            mx = (view.get("legs") or {}).get("close") if view.get("known") else None
            if not _filled(mx) or not mx.get("avg"):
                continue
            notes = _notes(row.get("notes"))
            notes["nt8_exit_fill"] = {"avg": mx["avg"], "qty": mx.get("filled"), "t": mx.get("t")}
            notes["exit_price_source"] = "nt8_fill"
            db.update_trade(int(row["id"]), {"exit_price": float(mx["avg"]), "notes": dump_capped(notes, 2000)})
            out["closed"] += 1
        except Exception:  # allow-silent: logged with stack; contained per row (no halting)
            logger.exception("nt8 journal reconcile: closed row %s failed", row.get("id"))
            out["errors"] += 1
