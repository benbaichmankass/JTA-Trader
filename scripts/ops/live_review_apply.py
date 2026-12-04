#!/usr/bin/env python3
"""Per-account apply of a live-trade-review intent (LTR-6R-APPLY-PATH).

Why this exists
---------------
Operator structural directive, 2026-10-25 (row ``LTR-6R-APPLY-PATH``): the
live trade review acts at the ORDER-PACKAGE level and never does per-account
risk management. Every action is routed through EACH account's own risk
manager, so each account carrying the package (bybit_2, bybit_portfolio, each
prop account, ...) decides inside its own bounds and drawdown limits.

``scripts/ops/amend_position_sl.py`` (the operator's manual amend) moves the
SHARED ``order_packages.sl`` and every leg, and asks no RiskManager. This
script is the review's path instead:

1. Build one package-level :class:`LiveReviewIntent` (``src/runtime/live_review_intent.py``).
2. Find every account carrying the package: its open ``trades`` legs and its
   placed/filled ``prop_tickets``.
3. For each account: ``RiskManager.approve_amend(intent, view)`` →
   approve / clip / refuse / could_not_look, with a reason. ``could_not_look``
   (a venue stop, mark, ATR, position or leg read failed) applies nothing, is
   retried on the next cycle, and raises ONE flag after 3 consecutive cycles
   (no halting). A tripped daily-DD switch does NOT refuse a tighten.
4. ``apply_mode`` (``config/live_trade_review.yaml``, per account) decides
   what happens next — ``off``: nothing computed; ``recommend``: the verdict
   is recorded only; ``apply``: an approved/clipped level is handed to that
   account's EXISTING executor, and only when ``--mandate`` names a GRANTED
   mandate in ``config/mandates.yaml``:
     * Bybit — the monitor's own modify seam on THAT leg only
       (``order_monitor._send_modify_to_exchange``), read back from the venue,
       then ``trades.stop_loss`` + ``notes.sl_amends`` (provenance
       ``live_review_mandate``) + ``notes.sl_floor``. The order monitor never
       trails a floored leg looser (``held_by_floor``). The shared package stop
       moves ONLY when every trade leg applied the same level, which keeps
       live = mirror identical whenever every account agrees.
     * prop VM accounts — ``prop_tickets.meta.sl_floor``; the VM executor's
       trail (``prop_trail.plan_trail(sl_floor=...)``) tightens TO it through
       its own guards and never plans looser (LTR-8 minimal).
     * phone accounts — ``phone_trail.request_sl_tighten`` through the
       one-slot amend channel (+ ``meta.sl_floor`` so the trail re-emits it).
     * Alpaca — ``src/units/accounts/alpaca_amend.exec_trade_leg`` on THAT
       trade leg only (its own OCO legs, scoped by share count): tighten-only,
       PATCH, then the venue read-back; ``trades.stop_loss`` +
       ``notes.sl_amends`` + ``notes.sl_floor`` only after it matches
       (AMEND-PARITY-ALL-ACCOUNTS, closes LTR-9).
     * anything else — refused, ``no_amend_path``.
   Every apply is READ BACK (Bybit: the venue stop; prop VM: the ticket's
   ``meta.sl_floor``; phone: the emitted amend); a mismatch is
   ``apply_failed``. The first refuse / no-op / ``apply_failed`` on a
   real-money or prop account sends ONE ping per package+account+kind
   (PHONE-AMEND-REFUSED-1025: six silent refusals). Streaks and the once-only
   keys live in ``runtime_logs/live_review/apply_state.json``.
5. Every account's outcome is written back in the review row's
   ``account_reads`` / ``disposition`` shape (``comms/schema/live_review.schema.json``)
   to ``runtime_logs/live_review/applied.jsonl`` and printed; every applied
   leg sends the existing trade-update ping tagged with the mandate.

Never (for a tighten): a halt, a ``mode:`` write, an ``execution:`` write, a size change, a
close, a TP move, or a wider stop.

TRADE ACTIONS (LTR-ALL-ACTIONS, operator 2026-10-26, mandate ``MD-TRADE-DESK``)
--------------------------------------------------------------------------------------
``--action close|partial_close|move_tp|widen_sl|change_size|add_entry`` with its target
(``--new-tp`` / ``--new-sl`` / ``--size-fraction`` / ``--size-multiplier``). Each account decides
through its OWN ``RiskManager.approve_action``; an action that adds risk (``widen_sl``, an add) first
runs that account's own ``fresh_entry_check`` -- the check a fresh entry at the stop in force would
pass (mode, the daily-DD switch's block on new risk, the gross-exposure cap, and the size a fresh
entry there would be given). The account's existing executor then acts on THAT leg only, and every
apply is READ BACK from the venue (``apply_failed`` on a mismatch). The executor matrix
(:data:`ACTION_PATHS`) routes an APPROVED action to its executor; since 2026-11-12 (AM-PROP-VM-ACTION-MATRIX:
REMOVE) it is no longer a decision refusal -- every account decides every action, and an approved action with
no executor wired reports ``no_action_path:<action> (no executor wired for <class>)``, pinged once on a
real-money or prop account:

* bybit: close (reduce-only close of the leg), partial_close / change_size < 1 (reduce-only
  partial), move_tp and widen_sl (the monitor's own modify seam on this leg);
* alpaca: close, only when the leg is the account's ONLY open trade on the symbol (the venue
  flatten closes the whole symbol); move_tp (``alpaca_amend.tighten(new_tp=...)``: PATCH this
  trade's own target leg, read back, and refused unless this trade's stop leg still rests);
* phone: move_tp (``phone_trail.request_tp_amend``, the one-slot amend channel); widen_sl
  (``phone_trail.request_sl_widen``, declared so the app applies a looser stop); close / reduce
  (``phone_cancel.request_close``, the server-issued action channel, operator 2026-11-09);
* prop_vm: move_tp (PROP-BRACKET-APPLY: ``meta.tp_target`` on the ticket, applied by the account's own trail through
  its amend code; refused for an adapter that cannot amend a TP, e.g. browser dxtrade); close / reduce
  (CAP-PROP-VM-CLOSE, operator 2026-11-12: ``src.prop.vm_close.request_close`` writes ``meta.close_request``; the
  account's own executor tick closes through its watched close and reads the venue back; a reduce is refused for an
  adapter without a partial close, i.e. browser dxtrade / tradeify_1); other / IB: none;
* any account: add_entry / change_size > 1 -- none: no add-to-an-open-position executor exists yet
  (``no_action_path:add_size``); the account's decision is still computed and recorded.

Not built, and why (re-read 2026-11-12, CAP-PROP-VM-CLOSE): a ``widen_sl`` on a VM prop account
(tradeify_1, velotrade_1) has no executor: the DXtrade adapter's armed modify is tighten-only BY
CONSTRUCTION (``ModifyRollout``, ``rollout_tighten_mismatch``), deliberately kept. The PHONE account
does have one since 2026-11-09 (``phone_trail.request_sl_widen``, above), so "widen_sl: no executor"
is no longer true for prop as a whole. A prop add has no add-to-position ticket path.
Alpaca partial_close: the bracket legs reserve every share, so the
venue refuses a reduce (``insufficient qty``) unless the legs are cancelled first, which would leave
the leg unbracketed. Tracked on checklist row ``LTR-ACTION-EXECUTOR-GAPS``.

THE DESK'S OWN LEG (``claude_desk``, trading-desk design § 3.8, DESK-3): a close / partial_close of
a desk-leg trade is the leg's own exit, so it is journaled with the first-class close reason
``strategy_close`` (``trades.exit_reason``, and ``order_packages.close_reason`` when the last leg
closes), never ``live_review_close``. A ``widen_sl`` or a size add on a desk-leg trade is refused
before any read, ``desk_leg_never:<action>`` (design § 2.4: a wider stop and a size change are in
no desk enum).

Stated limit: a ``widen_sl`` on a TRAILING leg can be re-tightened by the leg's own trail on the
next monitor pass (the trail ratchets from the running extreme). The widened level is recorded as
the leg's ``notes.sl_floor`` so no older, tighter floor drags it back.

DIRECTED ACTIONS (TRADE-ACTION-FAST-PATH, operator 2026-10-29): an intent carrying ``directed_by`` comes
from ``scripts/ops/directed_action.py`` (an operator/manager-directed record, ``src/runtime/directed_actions.py``).
Its authority is the operator's verbatim quote, checked in place of the mandate (refused without one); every
account decision and executor below is unchanged. A ``target_account_id`` (+ ``target_trade_id``) limits it to
that account's (trade's) leg, and then the shared package stop never moves.

Exit codes: 0 ok · 1 an apply did not verify · 2 refused / bad input · 3 could not look.

Usage:
    # read-only evidence: what would each account do for every open package?
    python3 scripts/ops/live_review_apply.py --dry-run
    python3 scripts/ops/live_review_apply.py --dry-run --package pkg-… --new-sl 0.2053
    # apply (only with apply_mode: apply AND a granted mandate)
    python3 scripts/ops/live_review_apply.py --package pkg-… --new-sl 0.2053 \
        --review-id LR-… --evidence comms/live_review/tables/LR-….json \
        --mandate MD-LIVE-TIGHTEN-SL --mechanics match --basis judgement \
        --confidence 0.6 --reason "…" --apply
    # table basis instead: --basis table --expected-cost-r -0.1 --worst-case-delta-r 0.4

The mandate's package-level clauses (``lri.mandate_precondition``) are checked
before any execute: ``mechanics == match``, and either ``basis: table`` (EV cost
<= 0.25 R, worst case improved) or ``basis: judgement`` (a confidence in [0, 1]
and a reason; LTR-JUDGEMENT-APPLY, operator 2026-10-26 dropped the n >= 20
clause). A failed clause is ``refused`` on every account, nothing is sent.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.runtime import live_review_intent as lri  # noqa: E402
from src.runtime import ltr_auto_mandate  # noqa: E402

EXIT_OK, EXIT_FAILED, EXIT_REFUSED, EXIT_UNREADABLE = 0, 1, 2, 3
APPLIED_LOG = Path(_REPO_ROOT) / "runtime_logs" / "live_review" / "applied.jsonl"
#: could-not-look streaks + once-only alert keys, across cycles (VM-local).
STATE_FILE = Path(_REPO_ROOT) / "runtime_logs" / "live_review" / "apply_state.json"
_PROP_PARENT = ("placed", "filled")


# --------------------------------------------------------------------------
# Seams (monkeypatched in tests)
# --------------------------------------------------------------------------

def _open_db():
    from src.runtime.order_monitor import _resolve_db

    return _resolve_db(None)


def _load_yaml(rel: str) -> Dict[str, Any]:
    import yaml

    try:
        return yaml.safe_load((Path(_REPO_ROOT) / rel).read_text()) or {}
    except (OSError, ValueError):
        return {}


def _accounts() -> Dict[str, Dict[str, Any]]:
    return dict((_load_yaml("config/accounts.yaml").get("accounts") or {}))


def _strategies() -> Dict[str, Dict[str, Any]]:
    return dict((_load_yaml("config/strategies.yaml").get("strategies") or {}))


def _granted_mandates() -> set:
    return {m.get("id") for m in (_load_yaml("config/mandates.yaml").get("mandates") or [])
            if isinstance(m, dict)}


def _risk_manager(account_id: str, cfg: Dict[str, Any]):
    """The account's OWN risk manager, built exactly as ``load_accounts`` builds it."""
    from src.units.accounts import _resolve_mode
    from src.units.accounts.prop_risk import PropRiskManager
    from src.units.accounts.risk import RiskManager

    dry = _resolve_mode(cfg, account_id)
    if cfg.get("type", "regular") == "prop":
        return PropRiskManager(cfg, account_name=account_id, dry_run=dry)
    return RiskManager(cfg.get("risk") or {}, dry_run=dry, account_id=account_id)


def _is_phone(account_id: str) -> bool:
    try:
        from src.prop.phone_executor import is_phone_account

        return bool(is_phone_account(account_id))
    except Exception:  # noqa: BLE001
        return False


#: IB clientId for THIS process's read-only candle fetch. Unset, the connector
#: falls back to exec_client_id + 1, i.e. 498 -- the live trader's own
#: market-data socket -- and IB answers Error 326 "client id already in use"
#: (system-action #20165, 2026-10-25). 601 is disjoint from the accounts'
#: ib_client_id (496/497) and their +1 (497/498), from the web-api's 600 and
#: from the reconnect-rotation bands (base + 100k). Pinned by a test.
LIVE_REVIEW_IB_MD_CLIENT_ID = "601"


def _candles(symbol: str, timeframe: str):
    from src.runtime.market_data import connector_for_symbol, fetch_candles

    return fetch_candles(
        symbol, timeframe, limit=100, bypass_cache=True,
        exchange_client=connector_for_symbol(
            symbol, {"IB_MD_CLIENT_ID": LIVE_REVIEW_IB_MD_CLIENT_ID}))


def _prop_tickets(pkg_id: str) -> List[Dict[str, Any]]:
    from src.prop import prop_journal

    conn = prop_journal._connect(read_only=True)
    try:
        rows = conn.execute("SELECT * FROM prop_tickets WHERE order_package_id = ? AND status IN (?, ?)",
                            (pkg_id, *_PROP_PARENT)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


#: A prop-only package is stamped ``emitted`` (``prop_ticket_emitted``) the moment its ticket goes out
#: (``src/units/accounts/execute.py``: prop writes no ``trades`` row, so ``open`` would be mis-swept as an
#: orphan) and KEEPS that status while the position is live on the venue. Until PHONE-LIVE-ACCOUNT-FEED
#: (2026-11-11) every apply refused such a package as "not open" before any account was asked: the SOL
#: short pkg-50f5eed272f64197 on tradeify_1 + velotrade_1 refused three directed tightens
#: (2026-11-09 20:15Z, 2026-11-10 15:51Z / 15:52Z) and its stop stayed at the entry stop 89.105.
# Gate decision: operator 2026-11-12 decisions page, Gates tab — AM-PACKAGE-LIVE-STATE: KEEP. Record: comms/gates/gate_decisions_2026-11-12.json (branch gate-decisions a040d7aa0d).
PKG_LIVE, PKG_NOT_LIVE, PKG_COULD_NOT_LOOK = "live", "not_live", "could_not_look"


def package_live_state(pkg: Optional[Dict[str, Any]]) -> str:
    """``live`` when the package can carry an apply: ``open``, or ``emitted`` with at least one
    placed/filled prop ticket. ``could_not_look`` when an ``emitted`` package's tickets are unreadable
    (never read as "not live")."""
    if not pkg:
        return PKG_NOT_LIVE
    st = str(pkg.get("status") or "")
    if st == "open":
        return PKG_LIVE
    if st != "emitted":
        return PKG_NOT_LIVE
    try:
        return PKG_LIVE if _prop_tickets(str(pkg.get("order_package_id"))) else PKG_NOT_LIVE
    except Exception:  # noqa: BLE001 -- an unread prop journal is could-not-look, never "closed"
        try:
            from src.prop import prop_journal

            if not prop_journal.tables_present():     # no prop journal at all: no ticket can be live
                return PKG_NOT_LIVE
        except Exception:  # noqa: BLE001
            pass
        return PKG_COULD_NOT_LOOK


#: The VM executor posts ``account_status`` every ~5 min; an older venue read is not a leg's stop.
VENUE_STOP_MAX_AGE_S = 30 * 60


def venue_prop_stop(account_id: str, symbol: str, direction: str,
                    now: Optional[datetime] = None) -> Optional[float]:
    """The stop RESTING on the venue for this account's position (PHONE-LIVE-ACCOUNT-FEED): the latest
    ``prop_account_status`` positions read (``positions_state: read``, provenance ``MEASURED``, at most
    :data:`VENUE_STOP_MAX_AGE_S` old). This is what makes a HAND-MOVED stop visible to the apply: the
    ticket's ``sl`` is only what the bot instructed. ``None`` (fall back to the ticket) when the read is
    stale, unmeasured, or ambiguous: more than one venue position, or more than one live ticket, on this
    account + symbol + side (a netted venue position cannot be attributed to one ticket)."""
    from src.prop import prop_journal

    try:
        st = prop_journal.latest_account_status(account_id)
        if not st:
            return None
        raw = json.loads(st.get("raw") or "{}")
        at = datetime.fromisoformat(str(st.get("reported_at")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if ((now or datetime.now(timezone.utc)) - at).total_seconds() > VENUE_STOP_MAX_AGE_S:
            return None
        if raw.get("positions_state") != "read" or str(raw.get("positions_provenance") or "").upper() != "MEASURED":
            return None
        sym, d = str(symbol or "").upper(), str(direction or "").lower()
        hits = [q for q in (raw.get("positions") or [])
                if str(q.get("symbol") or "").upper() == sym and str(q.get("direction") or "").lower() == d]
        if len(hits) != 1:
            return None
        conn = prop_journal._connect(read_only=True)
        try:
            n = conn.execute("SELECT COUNT(*) FROM prop_tickets WHERE account_id = ? AND UPPER(symbol) = ? "
                             "AND LOWER(direction) = ? AND status IN (?, ?)",
                             (account_id, sym, d, *_PROP_PARENT)).fetchone()[0]
        finally:
            conn.close()
        return _f(hits[0].get("sl")) if n == 1 else None
    except Exception:  # noqa: BLE001 -- an unread status falls back to the ticket's stop, never 0
        return None


def _open_packages(db) -> List[Dict[str, Any]]:
    import sqlite3

    conn = db.connect()
    try:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM order_packages WHERE status IN ('open', 'emitted') ORDER BY created_at")]
    finally:
        conn.close()
    return [r for r in rows if package_live_state(r) == PKG_LIVE]


def _get_package(db, pkg_id: str) -> Optional[Dict[str, Any]]:
    from scripts.ops.amend_position_sl import _get_package as g

    return g(db, pkg_id)


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def atr_from_candles(candles: Any, n: int = 14) -> Optional[float]:
    """Wilder-free simple ATR(n) over CLOSED bars (the last row may be forming)."""
    try:
        df = candles.iloc[:-1] if len(candles) > n + 1 else candles
        h, lo, c = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
        prev = c.shift(1)
        tr = (h - lo).combine((h - prev).abs(), max).combine((lo - prev).abs(), max)
        v = float(tr.tail(n).mean())
        return v if math.isfinite(v) and v > 0 else None
    except Exception:  # noqa: BLE001
        return None


def account_class(account_id: str, cfg: Dict[str, Any]) -> str:
    from src.prop.prop_identity import is_prop_account

    ex = str(cfg.get("exchange") or "").lower()
    if is_prop_account(cfg):
        return "phone" if _is_phone(account_id) else "prop_vm"
    if ex == "bybit":
        return "bybit"
    if ex == "alpaca":
        return "alpaca"
    return "other"


def _notes(raw: Any) -> Dict[str, Any]:
    from src.utils.json_notes import load_notes

    try:
        n = load_notes(raw)
        return n if isinstance(n, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def applied_review_ids(notes: Dict[str, Any]) -> Tuple[str, ...]:
    """Every review_id / directed record id that already acted on this leg: a tighten (``sl_amends``), a
    trade action (``live_review_actions``) or the recorded floor (``sl_floor``; a prop ticket's ``meta``).
    The idempotency guard (``lri.R_DUPLICATE``): an identical recommendation never applies twice. It is
    NOT a count cap -- two different reviews on one bar both act (row REMOVE-PER-BAR-CAP, operator
    2026-10-29)."""
    ids = {str(a["review_id"]) for key in ("sl_amends", "live_review_actions")
           for a in (notes.get(key) or []) if isinstance(a, dict) and a.get("source") == lri.PROVENANCE
           and a.get("review_id")}
    fl = notes.get("sl_floor")
    if isinstance(fl, dict) and fl.get("source") == lri.PROVENANCE and fl.get("review_id"):
        ids.add(str(fl["review_id"]))
    return tuple(sorted(ids))


def tightest(direction: str, *levels: Optional[float]) -> Optional[float]:
    xs = [x for x in (_f(v) for v in levels) if x is not None]
    if not xs:
        return None
    return min(xs) if direction == "short" else max(xs)


# --------------------------------------------------------------------------
# Gather: every account carrying the package
# --------------------------------------------------------------------------

def gather_legs(db, pkg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One entry per (account, leg). Trade legs and prop tickets, never collapsed."""
    pkg_id = pkg["order_package_id"]
    direction = str(pkg.get("direction") or "").lower()
    out: List[Dict[str, Any]] = []
    for t in db.get_trades(filters={"order_package_id": pkg_id, "status": "open"}):
        if t.get("is_backtest"):
            continue
        notes = _notes(t.get("notes"))
        out.append({"kind": "trade", "account_id": t.get("account_id"), "row": t,
                    "leg_sl": tightest(direction, t.get("stop_loss"), lri.sl_floor_from(notes)),
                    "review_ids": applied_review_ids(notes)})
    try:
        tickets = _prop_tickets(pkg_id)
    except Exception as exc:  # noqa: BLE001 — could not look is its own entry
        out.append({"kind": "prop_unreadable", "account_id": "?prop", "error": str(exc)})
        tickets = []
    for tk in tickets:
        meta = _notes(tk.get("meta"))
        trail = meta.get("phone_trail") if isinstance(meta.get("phone_trail"), dict) else {}
        venue_sl = None if trail.get("resting_sl") else venue_prop_stop(
            str(tk.get("account_id")), str(tk.get("symbol") or ""), direction)
        out.append({"kind": "ticket", "account_id": tk.get("account_id"), "row": tk,
                    "leg_sl": tightest(direction, trail.get("resting_sl") or venue_sl or tk.get("sl"),
                                       lri.sl_floor_from(meta)),
                    "venue_sl": venue_sl,
                    "review_ids": applied_review_ids(meta)})
    return out


def leg_extra(leg: Dict[str, Any], pkg: Dict[str, Any]) -> Dict[str, Any]:
    """Account-owned facts the prop layer of the gate reads (``src.prop.prop_amend_gate``): the
    package symbol (the firm's per-symbol leverage cap) and, on a prop ticket, the phone trail's
    ``human_hold`` (a human's stop is never fought). The executor re-checks the hold under CAS."""
    out: Dict[str, Any] = {"symbol": pkg.get("symbol")}
    if leg.get("kind") == "ticket":
        trail = _notes(leg["row"].get("meta")).get("phone_trail")
        out["human_hold"] = (trail or {}).get("human_hold") if isinstance(trail, dict) else None
    return out


def market_state(pkg: Dict[str, Any], strategies: Dict[str, Any]) -> Dict[str, Any]:
    """Mark (last price), ATR(14) of the leg's timeframe and the last CLOSED bar ts."""
    leg = strategies.get(pkg.get("strategy_name")) or {}
    tf = str(leg.get("timeframe") or "1h")
    try:
        c = _candles(str(pkg.get("symbol")), tf)
    except Exception:  # noqa: BLE001
        c = None
    if c is None or len(c) < 3:
        return {"mark": None, "atr": None, "bar_ts": None, "timeframe": tf}
    bar = c["timestamp"].iloc[-2] if "timestamp" in c else None
    return {"mark": _f(c["close"].iloc[-1]), "atr": atr_from_candles(c), "timeframe": tf,
            "bar_ts": str(bar) if bar is not None else None}


# --------------------------------------------------------------------------
# Executors (each account's EXISTING path)
# --------------------------------------------------------------------------

#: Executor results. ``applied`` = the venue (or the account's own executor
#: channel) reads the level back; ``apply_failed`` = we sent it and the
#: read-back does not show it; ``could_not_look`` = a read failed, nothing was
#: sent, retried next cycle; ``refused`` = the executor declined (no change).
X_APPLIED, X_APPLY_FAILED, X_COULD_NOT_LOOK, X_REFUSED = (
    "applied", "apply_failed", "could_not_look", "refused")
#: ``deferred`` = the venue will act at its next session, nothing was sent or journaled; the intake retries
#: (ALPACA-LIVE-MECHANICS 2026-11-06, live_review_intent.X_DEFERRED). Exit EXIT_DEFERRED when nothing was sent.
X_DEFERRED = lri.X_DEFERRED


def _venue_pending(confirmed_by: str) -> Dict[str, Any]:
    """LTR-PROP-CLOSE-FALSE-APPLIED (2026-11-26): the prop-VM and phone executors only RECORD a request on the ticket
    (read back from the ticket); the account's own executor / phone carries it out on a later tick and its own report is
    the venue confirmation. Such a result is X_APPLIED for the control flow (the request was placed: idempotency, pings,
    the executor's retry and alerts are unchanged) but it is NOT a venue read-back, so it never counts toward
    ``disposition.verified_readback`` and the receipt line reads QUEUED. Measured: LR-20261115T1141Z tradeify_1 reported
    verified while the terminal still held the position for 204 min."""
    return {"venue_confirmed": False, "venue_confirmed_by": confirmed_by}


def _venue_verified(ex: Dict[str, Any]) -> bool:
    """True only for an executor result that is X_APPLIED AND carries a venue read-back (not a queued ticket request)."""
    return ex.get("result") == X_APPLIED and ex.get("venue_confirmed") is not False
EXIT_DEFERRED = lri.EXIT_DEFERRED


def _exec_bybit(db, leg: Dict[str, Any], pkg: Dict[str, Any], level: float,
                intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Amend ONLY this account's leg (never a sibling's), then re-read the
    venue stop. Journal fields are written only after the read-back matches."""
    from scripts.ops import amend_position_sl as aps
    from src.utils.json_notes import dump_capped

    t = leg["row"]
    aid, sym, direction = t["account_id"], str(t.get("symbol") or "").upper(), intent.direction
    client, cfg = aps._build_client(aid)
    if client is None or not cfg:
        return {"result": X_COULD_NOT_LOOK, "detail": f"no exchange client for {aid}"}
    before = aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id"))
    if before["read_state"] != "resolved" or before["position"] is None or before["venue_sl"] is None:
        return {"result": X_COULD_NOT_LOOK, "detail": f"venue read {before.get('read_state')}"
                f" position={before.get('position') is not None} venue_sl={before.get('venue_sl')}"}
    if not lri.is_tighter(direction, level, before["venue_sl"]):
        return {"result": X_REFUSED, "detail": f"resting venue stop {before['venue_sl']} is already at or "
                                               f"inside {level}"}
    # BOTH brackets (TP doctrine clause 3): the TP must rest before the send and still rest after it.
    if _venue_tp(client, cfg, sym, direction, t.get("tp_order_id")).get("venue_tp") is None:
        return {"result": X_COULD_NOT_LOOK, "detail": f"{lri.R_BRACKETS}:tp not read at the venue before the tighten"}
    sent = aps._send_modify(t, sl=level, side=direction, qty=_f(t.get("position_size")),
                            cur_sl=_f(t.get("stop_loss")) or _f(pkg.get("sl")), cur_tp=_f(pkg.get("tp")))
    after = aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id"))
    tick = aps._tick_size(client, cfg, sym)
    tol = (tick / 2.0) if tick else max(level * 1e-6, 1e-9)
    if after["read_state"] != "resolved":
        return {"result": X_APPLY_FAILED, "detail": "sent, but the venue read-back failed", "send": sent}
    if not aps.same_level(after.get("venue_sl"), level, tol):
        return {"result": X_APPLY_FAILED, "detail": f"venue reads {after.get('venue_sl')!r} after the amend",
                "send": sent}
    tp_after = _venue_tp(client, cfg, sym, direction, t.get("tp_order_id")).get("venue_tp")
    now = datetime.now(timezone.utc).isoformat()
    notes = _notes(t.get("notes"))
    amends = notes.get("sl_amends") if isinstance(notes.get("sl_amends"), list) else []
    amends.append({"source": lri.PROVENANCE, "mandate": intent.mandate, "review_id": intent.review_id,
                   "evidence": intent.evidence_path, "at": now, "bar": intent.bar_ts,
                   "from": _f(t.get("stop_loss")), "to": level,
                   "venue_before": before.get("venue_sl"), "venue_after": after.get("venue_sl")})
    notes["sl_amends"] = amends[-10:]
    # THIS account's applied level: the order monitor never trails this leg
    # looser than it (order_monitor._apply_update -> held_by_floor).
    notes["sl_floor"] = {"level": level, "source": lri.PROVENANCE, "review_id": intent.review_id, "at": now}
    db.update_trade(int(t["id"]), {"stop_loss": level, "notes": dump_capped(notes, 2000)})
    if tp_after is None:   # the stop moved and is journaled; the missing TP is a failure, never a success
        return {"result": X_APPLY_FAILED, "detail": f"{lri.R_BRACKETS}:tp not read at the venue after the tighten",
                "send": sent, "venue_after": after.get("venue_sl")}
    return {"result": X_APPLIED, "venue_after": after.get("venue_sl"), "venue_tp_after": tp_after}


def _exec_alpaca(db, leg: Dict[str, Any], level: float,
                 intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Amend ONLY this account's Alpaca trade leg through
    ``alpaca_amend.exec_trade_leg``: tighten-only, scoped to the trade's own
    OCO legs, read back from the venue; the journal is written only after the
    read-back matches. Same result vocabulary as :func:`_exec_bybit`."""
    from src.units.accounts import alpaca_amend

    return alpaca_amend.exec_trade_leg(
        db, leg["row"], level, source=lri.PROVENANCE, mandate=intent.mandate,
        review_id=intent.review_id, evidence=intent.evidence_path, bar=intent.bar_ts)


def _ticket_meta(ticket_id: str) -> Optional[Dict[str, Any]]:
    from src.prop import prop_journal
    from src.prop.phone_trail import _meta

    conn = prop_journal._connect(read_only=True)
    try:
        r = conn.execute("SELECT meta FROM prop_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return _meta(r["meta"]) if r is not None else None
    finally:
        conn.close()


def _exec_prop_vm(leg: Dict[str, Any], level: float, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Record THIS ticket's floor; the VM executor's trail tightens to it
    through its own guards. Read-back: the ticket's ``meta.sl_floor``."""
    from src.prop import prop_journal
    from src.prop.phone_trail import _cas, _meta

    tk = leg["row"]
    conn = prop_journal._connect()
    try:
        r = conn.execute("SELECT meta, status FROM prop_tickets WHERE ticket_id = ?",
                         (tk["ticket_id"],)).fetchone()
        if r is None:
            return {"result": X_COULD_NOT_LOOK, "detail": "ticket not readable"}
        if r["status"] not in _PROP_PARENT:
            return {"result": X_REFUSED, "detail": f"ticket is {r['status']}, not placed/filled"}
        m = _meta(r["meta"])
        m["sl_floor"] = {"level": level, "source": lri.PROVENANCE, "review_id": intent.review_id,
                         "bar": intent.bar_ts, "mandate": intent.mandate,
                         "at": datetime.now(timezone.utc).isoformat()}
        _cas(conn, tk["ticket_id"], r["meta"], m)
    finally:
        conn.close()
    back = lri.sl_floor_from(_ticket_meta(tk["ticket_id"]))
    if back is None or abs(back - level) > max(level * 1e-9, 1e-12):
        return {"result": X_APPLY_FAILED, "detail": f"ticket floor reads {back!r} after the write"}
    # The terminal's own confirmation arrives as the executor's `amend` report.
    return {"result": X_APPLIED, "detail": "meta.sl_floor recorded; the VM trail steps the terminal stop to it",
            **_venue_pending("the executor's `amend` report (terminal stop at the floor)")}


def _exec_phone(leg: Dict[str, Any], level: float, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Publish through the one-slot amend channel. Read-back: the ticket's
    emitted amend carries this level. The phone's own verified result comes
    back through ``record_amend_result`` (its failures ping there)."""
    from src.prop.phone_trail import KEY, request_sl_tighten

    tk = leg["row"]
    r = request_sl_tighten(tk["account_id"], tk["ticket_id"], level,
                           reason=f"mandate {intent.mandate}", review_id=intent.review_id)
    if not r.get("ok"):
        return {"result": X_REFUSED, "detail": r.get("why"), "floor_recorded": r.get("floor_recorded")}
    am = ((_ticket_meta(tk["ticket_id"]) or {}).get(KEY) or {}).get("amend") or {}
    if am.get("id") != r.get("amend_id") or _f(am.get("sl")) != _f(r.get("sl")):
        return {"result": X_APPLY_FAILED, "detail": f"emitted amend reads {am!r}"}
    return {"result": X_APPLIED, "amend_id": r.get("amend_id"), "sl": r.get("sl"),
            "detail": "amend emitted; the phone verifies it against the venue before any click",
            **_venue_pending("the phone's record_amend_result for this amend id")}


def _ping(pkg: Dict[str, Any], account_id: str, level: Optional[float], intent: lri.LiveReviewIntent,
          pending: bool = False) -> None:
    """The SL-moved ping the monitor sends on a trail move. Kind
    ``trade-update``: ``execution_diagnostics`` routes it to the TRADES channel
    through ``src.runtime.telegram_channels``. A DIRECTED action pings ONCE per record instead
    (``scripts/ops/directed_action.py``), so it is not pinged per account here."""
    if intent.directed_by is not None:
        return
    try:
        from src.runtime.execution_diagnostics import enqueue_trade_update

        what = (f"SL → {level:g}" if intent.action in ("tighten_sl", "widen_sl") and level is not None
                else f"TP → {level:g}" if intent.action == "move_tp" and level is not None
                else f"{intent.action}")
        if pending:   # PROP-BRACKET-MOVE-VELOTRADE: a request recorded at the ticket (prop VM / phone) is not a venue move yet
            what = f"{what} — recorded, venue pending"
        enqueue_trade_update(symbol=pkg.get("symbol") or "?", account=account_id,
                             strategy=pkg.get("strategy_name"),
                             changes=[f"{what} ({lri.PROVENANCE})",
                                      f"mandate {intent.mandate} · review {intent.review_id}"],
                             source=f"Claude live review ({intent.review_id or '?'})",
                             # TELEGRAM-FORMAT-CLARITY: Close / SL tighten|loosen / TP move, with before → after.
                             side=pkg.get("direction"),
                             sl_before=pkg.get("sl") if intent.action in ("tighten_sl", "widen_sl") else None,
                             sl_after=level if intent.action in ("tighten_sl", "widen_sl") else None,
                             tp_before=pkg.get("tp") if intent.action == "move_tp" else None,
                             tp_after=level if intent.action == "move_tp" else None,
                             action="Close" if intent.action == "close" else None)
    except Exception as exc:  # noqa: BLE001 — the amend already landed
        print(f">>> live-review-apply: trade-update ping failed (amend stands): {exc}")


R_AUTO_BOUND = "auto_mandate_bound"   # + ":<bound>:<why>" -- a per-package auto mandate's bound refused it


def auto_bound_refusal(intent: lri.LiveReviewIntent, pkg: Dict[str, Any],
                       st: Dict[str, Any]) -> Optional[tuple]:
    """The package-level bounds of a per-package auto mandate (``ltr_auto_mandate.BOUNDS``), checked once
    for the package before any account. Pure over ``st``. None = they hold; else (exit, detail).
    ``both_brackets`` / ``venue_readback`` bind in the executors (a missing bracket or a mismatched read
    is apply_failed) and ``tp_live_target`` for a move_tp in ``lri.decide_action``; this adds the rest."""
    pid = intent.order_package_id
    if str(intent.review_id or "") in ((st.get("auto_review_ids") or {}).get(pid) or []):
        return EXIT_REFUSED, f"{R_AUTO_BOUND}:idempotent_per_review_id:{intent.review_id} already acted on {pid}"
    direction = intent.direction
    if intent.action != "close":
        tp, mark = _f(pkg.get("tp")), _f(intent.mark)
        if tp is None:
            return EXIT_REFUSED, f"{R_AUTO_BOUND}:both_brackets:package has no take-profit"
        if mark is not None and intent.action != "move_tp" and ((tp >= mark) if direction == "short" else (tp <= mark)):
            return EXIT_REFUSED, f"{R_AUTO_BOUND}:tp_live_target:tp {tp:g} is not beyond the mark {mark:g}"
    if intent.action == "widen_sl":
        from src.runtime.r_provenance import declared_initial_risk

        entry, risk, new_sl = _f(pkg.get("entry")), declared_initial_risk(pkg.get("meta")), _f(intent.new_sl)
        if entry is None or risk is None or new_sl is None:
            return EXIT_REFUSED, (f"{R_AUTO_BOUND}:widen_within_1r:entry/risk_per_unit unread "
                                  f"(entry={entry}, risk={risk}); a widen is never applied blind")
        limit = entry + risk if direction == "short" else entry - risk
        if lri.is_looser(direction, new_sl, limit, tol=max(abs(limit) * 1e-9, 1e-12)):
            return EXIT_REFUSED, f"{R_AUTO_BOUND}:widen_within_1r:{new_sl:g} is beyond -1R ({limit:g})"
    return None


def _ping_action(pkg: Dict[str, Any], applied: List[tuple], intent: lri.LiveReviewIntent) -> None:
    """ONE trade-update ping for an action applied under a per-package auto mandate: every account it
    landed on, the symbol, the action, the level and the review_id (bound one_ping_per_action)."""
    levels = {lvl for _, lvl in applied}
    accounts = ",".join(aid for aid, _ in applied)
    _ping(pkg, accounts, levels.pop() if len(levels) == 1 else None, intent)


def _alert(pkg: Dict[str, Any], account_id: str, line: str) -> None:
    """ONE ping for a refuse / no-op / mismatch / repeated could-not-look on a
    real-money or prop account (PHONE-AMEND-REFUSED-1025: six silent refusals)."""
    try:
        from src.runtime.execution_diagnostics import enqueue_trade_update

        enqueue_trade_update(symbol=pkg.get("symbol") or "?", account=account_id,
                             strategy=pkg.get("strategy_name"), priority="high",
                             changes=[f"⚠️ live-review amend NOT applied: {line}"],
                             source="Claude live review (amend refused)")
    except Exception as exc:  # noqa: BLE001
        print(f">>> live-review-apply: alert ping failed: {exc}")


def _load_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(st: Dict[str, Any]) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, default=str))
        tmp.replace(STATE_FILE)
    except OSError as exc:
        print(f">>> live-review-apply: state write failed: {exc}")


# --------------------------------------------------------------------------
# Trade actions (LTR-ALL-ACTIONS, MD-TRADE-DESK)
# --------------------------------------------------------------------------

# Gate decision: operator 2026-11-12 decisions page, Gates tab — AM-PROP-VM-ACTION-MATRIX: REMOVE. Record: comms/gates/gate_decisions_2026-11-12.json (branch gate-decisions a040d7aa0d).
#: The executor matrix: which account class has an EXISTING executor for which
#: trade action. ``reduce`` = partial_close and change_size < 1. ``add_size`` (add_entry,
#: change_size > 1) is in no row: no add-to-an-open-position executor exists.
#: Since 2026-11-12 this table is NOT a decision gate: every account's own ``approve_action`` decides
#: every action. It is read only at EXECUTION time (:func:`_exec_trade_action`) to route an approved
#: action to the executor that can carry it; an approved action with no executor wired is reported
#: ``no_action_path:<action> (no executor wired for <class>)`` and pinged, never a policy refusal.
#: Routing through this table is also what stops an approved add from reaching the Bybit reduce branch.
ACTION_PATHS: Dict[str, frozenset] = {
    "bybit": frozenset({"close", "reduce", "move_tp", "widen_sl"}),
    "alpaca": frozenset({"close", "move_tp"}),
    "phone": frozenset({"move_tp", "close", "reduce", "widen_sl"}),
    "prop_vm": frozenset({"move_tp", "close", "reduce"}),
    "other": frozenset(),
}
LIVE_REVIEW_CLOSE = "live_review_close"
#: The desk's own leg (design § 3.8): its exits are the strategy's own, closed ``strategy_close``.
DESK_LEG = "claude_desk"
STRATEGY_CLOSE = "strategy_close"
#: + ":<action key>" -- a wider stop or a size add is never applied to a desk-leg trade (design § 2.4).
R_DESK_LEG_NEVER = "desk_leg_never"


def close_reason_for(pkg: Dict[str, Any]) -> str:
    """The close reason a live-review / desk close writes: ``strategy_close`` on the desk's own leg."""
    return STRATEGY_CLOSE if str(pkg.get("strategy_name") or "") == DESK_LEG else LIVE_REVIEW_CLOSE


def action_path_key(intent: lri.LiveReviewIntent) -> str:
    """The executor-matrix key for an intent: close / reduce / add_size / move_tp / widen_sl."""
    if intent.action in ("move_tp", "widen_sl", "close"):
        return intent.action
    d = lri.size_delta(intent)
    return "reduce" if (d is not None and d < 0) else "add_size"


def _fresh_entry(aid: str, cfg: Dict[str, Any], pkg: Dict[str, Any], intent: lri.LiveReviewIntent,
                 stop: Optional[float], tp: Optional[float]) -> tuple:
    """THIS account's own fresh-entry check at the stop that will be in force (RiskManager.fresh_entry_check)."""
    from scripts.ops import amend_position_sl as aps
    from src.core.coordinator import OrderPackage
    from src.units.accounts.execute import _fetch_balance

    if not (intent.mark and stop and tp):
        return None, "mark_stop_or_tp_unread", None
    order = OrderPackage(strategy=str(pkg.get("strategy_name") or "live_review"), symbol=str(pkg.get("symbol")),
                         direction=intent.direction, entry=float(intent.mark), sl=float(stop), tp=float(tp),
                         meta={"origin": "live_review_action", "review_id": intent.review_id})
    try:
        client, ccfg = aps._build_client(aid)
        bal = _fetch_balance(client, ccfg or cfg, direction=intent.direction,
                             symbol=str(pkg.get("symbol"))) if client is not None else None
    except Exception:  # noqa: BLE001 -- an unread balance is could-not-look, never a size
        bal = None
    return _risk_manager(aid, cfg).fresh_entry_check(order, bal, market_type=str(cfg.get("market_type") or "linear"))


def _decide_trade_action(intent: lri.LiveReviewIntent, leg: Dict[str, Any], pkg: Dict[str, Any],
                         cfg: Dict[str, Any], cls: str, execution: str) -> lri.AmendVerdict:
    """This account's ``approve_action`` on a view of THIS leg, with its fresh-entry check when the action
    adds risk. Since 2026-11-12 (AM-PROP-VM-ACTION-MATRIX: REMOVE) there is no executor-matrix refusal
    here: every account decides every action; whether an executor is wired is answered (and reported) at
    execution time by :func:`_exec_trade_action`."""
    aid = leg["account_id"]
    key = action_path_key(intent)
    if str(pkg.get("strategy_name") or "") == DESK_LEG and key in ("widen_sl", "add_size"):
        return lri.AmendVerdict(aid, lri.V_REFUSE, None, f"{R_DESK_LEG_NEVER}:{key}")
    # Gate decision: operator 2026-11-12 decisions page, Gates tab — AM-PROP-VM-ACTION-MATRIX: REMOVE. Record: comms/gates/gate_decisions_2026-11-12.json (branch gate-decisions a040d7aa0d).
    if not _executor_wired(cls, key, leg):
        print(f">>> live-review-apply: {aid} ({cls}) has no executor wired for {key}; deciding it anyway "
              "(reported at execution, AM-PROP-VM-ACTION-MATRIX removed)")
    row = leg["row"]
    if leg["kind"] == "trade":
        entry, size = _f(row.get("entry_price")), _f(row.get("position_size"))
        tp = _f(row.get("take_profit_1")) or _f(pkg.get("tp"))
    else:
        entry, size, tp = _f(row.get("entry")), _f(row.get("qty")), _f(row.get("tp")) or _f(pkg.get("tp"))
    fresh = (None, None, None)
    if intent.action in lri.ADDS_RISK or key == "add_size":
        stop = _f(intent.new_sl) if intent.action == "widen_sl" else leg["leg_sl"]
        fresh = _fresh_entry(aid, cfg, pkg, intent, stop, tp)
    view = lri.AmendAccountView(account_id=aid, account_class=cls, strategy_execution=execution,
                                leg_sl=leg["leg_sl"], applied_review_ids=leg.get("review_ids") or (), entry=entry,
                                leg_tp=tp, position_size=size, fresh_ok=fresh[0], fresh_reason=fresh[1],
                                max_qty=fresh[2], extra=leg_extra(leg, pkg))
    return _risk_manager(aid, cfg).approve_action(intent, view)


def _venue_tp(client, cfg: Dict[str, Any], symbol: str, direction: str, tp_order_id: Optional[str]) -> Dict[str, Any]:
    """The venue's resting take-profit for this leg (Bybit). ``read_state`` resolved / read_failed."""
    out: Dict[str, Any] = {"read_state": "read_failed", "venue_tp": None}
    try:
        from src.units.accounts.execute import _bybit_category

        cat = _bybit_category(cfg)
        want = "Buy" if direction == "long" else "Sell"
        rows = (((client.get_positions(category=cat, symbol=symbol) or {}).get("result") or {}).get("list"))
        orders = (((client.get_open_orders(category=cat, symbol=symbol, orderFilter="StopOrder") or {})
                   .get("result") or {}).get("list"))
        if rows is None or orders is None:
            return out
        out["read_state"] = "resolved"
        if tp_order_id:
            # THIS leg's tracked TP, or None. Never fall back to the position-level / sole TP leg: on a
            # slices account that is a SIBLING package's bracket, and reading it as this leg's would pass
            # the both-brackets check for a leg whose own TP is gone (LTR-PACKET-FIXES, 2026-11-01; the
            # same fail-closed rule amend_position_sl._venue_state applies to the SL).
            hit = [o for o in orders if str(o.get("orderId")) == str(tp_order_id)]
            if hit:
                out["venue_tp"] = _f(hit[0].get("triggerPrice"))
            return out
        pos = next((r for r in rows if str(r.get("side")) == want and (_f(r.get("size")) or 0) > 0), None)
        if pos is not None and _f(pos.get("takeProfit")):
            out["venue_tp"] = _f(pos.get("takeProfit"))
        else:
            tps = [o for o in orders if "takeprofit" in str(o.get("stopOrderType", "")).lower()]
            if len(tps) == 1:
                out["venue_tp"] = _f(tps[0].get("triggerPrice"))
        return out
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out


def _venue_leg_qtys(client, cfg: Dict[str, Any], symbol: str, order_ids: List[str]) -> Optional[Dict[str, Optional[float]]]:
    """The resting qty of each named Bybit Partial-tpsl leg (``None`` = not resting); ``None`` overall = could not read."""
    try:
        from src.units.accounts.execute import _bybit_category

        orders = (((client.get_open_orders(category=_bybit_category(cfg), symbol=symbol, orderFilter="StopOrder")
                    or {}).get("result") or {}).get("list"))
        if orders is None:
            return None
        by = {str(o.get("orderId")): _f(o.get("qty")) for o in orders}
        return {str(i): by.get(str(i)) for i in order_ids}
    except Exception:  # noqa: BLE001 -- an unread book is could-not-look, never "resized"
        return None


def resize_legs_after_reduce(client, cfg: Dict[str, Any], t: Dict[str, Any], remaining: float) -> Dict[str, Any]:
    """TRADE-ACTION-FAST-PATH follow-up (operator 2026-11-09: "we just need to fix the partial close mechanism"):
    after a partial close, amend THIS row's own tracked Partial-tpsl legs (``sl_order_id`` / ``tp_order_id``) IN PLACE
    to the remaining size, through the existing per-row seam (``execute.resize_tracked_protective_legs``, never a
    cancel), then read each leg's qty back from the venue. Case: the 2026-11-09 XRP 50% partial close left a 107.6 SL
    leg on bybit_2's 53.8 position (and 32478.5 on bybit_portfolio's 16239.3); bybit_over_cover then fired hourly.
    Returns ``{"legs": <seam result>, "readback": {id: qty}, "ok": bool, "detail": str}``. Never raises."""
    from src.units.accounts.execute import resize_tracked_protective_legs

    sym = str(t.get("symbol") or "").upper()
    try:
        legs = resize_tracked_protective_legs(client, cfg, symbol=sym, new_qty=remaining,
                                              sl_order_id=t.get("sl_order_id"), tp_order_id=t.get("tp_order_id"),
                                              trade_id=t.get("id"))
    except Exception as exc:  # noqa: BLE001
        return {"legs": None, "readback": None, "ok": False, "detail": f"resize raised {type(exc).__name__}: {exc}"}
    sent = {str(v.get("order_id")): _f(v.get("qty_sent")) for v in legs.values()
            if v.get("state") == "resized" and v.get("order_id")}
    bad = [f"{k}:{v.get('state')}" + (f"({v.get('error')})" if v.get("error") else "")
           for k, v in legs.items() if v.get("state") in ("failed", "no_tracked_id", "not_attempted")
           and (v.get("order_id") or v.get("state") != "no_tracked_id")]
    back = _venue_leg_qtys(client, cfg, sym, list(sent)) if sent else {}
    if sent and back is None:
        bad.append("readback:could_not_read")
    for oid, q in sent.items():
        got = (back or {}).get(oid)
        if back is not None and (got is None or q is None or abs(got - q) > max(abs(q) * 1e-6, 1e-9)):
            bad.append(f"readback:{oid} reads {got!r}, sent {q!r}")
    return {"legs": legs, "readback": back, "ok": not bad, "detail": "; ".join(bad) or "resized and read back"}


def _journal_action(db, t: Dict[str, Any], intent: lri.LiveReviewIntent, fields: Dict[str, Any],
                    entry: Dict[str, Any]) -> None:
    """Write THIS leg's journal fields after a verified read-back, with the action in ``notes.live_review_actions``."""
    from src.utils.json_notes import dump_capped

    notes = _notes(t.get("notes"))
    acts = notes.get("live_review_actions") if isinstance(notes.get("live_review_actions"), list) else []
    acts.append({"source": lri.PROVENANCE, "mandate": intent.mandate, "review_id": intent.review_id,
                 "action": intent.action, "bar": intent.bar_ts, "at": datetime.now(timezone.utc).isoformat(),
                 **entry})
    notes["live_review_actions"] = acts[-10:]
    if "sl_floor" in fields:
        notes["sl_floor"] = fields.pop("sl_floor")
    db.update_trade(int(t["id"]), {**fields, "notes": dump_capped(notes, 2000)})


def _book_reduce_child(db, t: Dict[str, Any], intent: lri.LiveReviewIntent, *, qty: Any, sent: Any,
                       reason: str) -> Dict[str, Any]:
    """Book THIS reduce as a closed child row (``src.runtime.partial_close_journal``). The exit price is the
    reduce order's own venue fill, read back by its order id; when that read fails the child is written
    ``pending_fill`` and the monitor settles it from the fills store. The review's mark is never used as the
    child's price (it is a quote, not a fill). Never raises."""
    try:
        from src.runtime import order_monitor as om
        from src.runtime.partial_close_journal import book_partial_close

        oid = str((sent or {}).get("exchange_order_id") or "").strip() or None
        fill = om._capture_fill_details(t, oid) if oid else None
        return book_partial_close(
            db, parent_trade_id=int(t["id"]), qty=qty,
            fill_price=(fill or {}).get("avg_price"),
            filled_at=datetime.now(timezone.utc).isoformat(),
            close_order_id=oid, source="live_review_apply", reason=reason,
            shrink_parent=False, review_id=intent.review_id,
        )
    except Exception as exc:  # noqa: BLE001 — the reduce is already applied at the venue
        return {"state": "error", "child_id": None, "detail": f"{type(exc).__name__}: {exc}"}


def _exec_bybit_action(db, leg: Dict[str, Any], pkg: Dict[str, Any], v: lri.AmendVerdict,
                       intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Act on ONLY this account's Bybit leg through the monitor's own seams, then read the venue back."""
    from scripts.ops import amend_position_sl as aps
    from src.runtime import order_monitor as om

    t = leg["row"]
    aid, sym, direction = t["account_id"], str(t.get("symbol") or "").upper(), intent.direction
    client, cfg = aps._build_client(aid)
    if client is None or not cfg:
        return {"result": X_COULD_NOT_LOOK, "detail": f"no exchange client for {aid}"}
    before = aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id"))
    if before["read_state"] != "resolved" or before["position"] is None:
        return {"result": X_COULD_NOT_LOOK, "detail": f"venue read {before.get('read_state')}"
                f" position={before.get('position') is not None}"}
    size0 = _f((before["position"] or {}).get("size"))
    a = intent.action
    if a in ("move_tp", "widen_sl"):
        kw = ({"tp": v.level} if a == "move_tp" else {"sl": v.level})
        sent = aps._send_modify(t, side=direction, qty=_f(t.get("position_size")),
                                cur_sl=_f(t.get("stop_loss")) or _f(pkg.get("sl")), cur_tp=_f(pkg.get("tp")), **kw)
        tick = aps._tick_size(client, cfg, sym)
        tol = (tick / 2.0) if tick else max(v.level * 1e-6, 1e-9)
        if a == "move_tp":
            after = _venue_tp(client, cfg, sym, direction, t.get("tp_order_id"))
            got = after.get("venue_tp")
        else:
            after = aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id"))
            got = after.get("venue_sl")
        if after.get("read_state") != "resolved":
            return {"result": X_APPLY_FAILED, "detail": "sent, but the venue read-back failed", "send": sent}
        if not aps.same_level(got, v.level, tol):
            return {"result": X_APPLY_FAILED, "detail": f"venue reads {got!r} after the {a}", "send": sent}
        # both brackets must still rest at the venue after the move (operator 2026-10-26)
        other = (aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id")).get("venue_sl") if a == "move_tp"
                 else _venue_tp(client, cfg, sym, direction, t.get("tp_order_id")).get("venue_tp"))
        if other is None:
            return {"result": X_APPLY_FAILED, "detail": f"{lri.R_BRACKETS}:{'sl' if a == 'move_tp' else 'tp'} "
                                                        f"not read at the venue after the {a}", "send": sent}
        if a == "move_tp":
            _journal_action(db, t, intent, {"take_profit_1": v.level},
                            {"from": _f(t.get("take_profit_1")) or _f(pkg.get("tp")), "to": v.level, "venue_after": got})
        else:
            _journal_action(db, t, intent, {"stop_loss": v.level, "sl_floor": {
                "level": v.level, "source": lri.PROVENANCE, "review_id": intent.review_id,
                "at": datetime.now(timezone.utc).isoformat(), "action": "widen_sl"}},
                {"from": _f(t.get("stop_loss")), "to": v.level, "venue_after": got})
        return {"result": X_APPLIED, "venue_after": got}
    # close / reduce: reduce-only market order on this leg's size
    if a == "close":
        qty = _f(t.get("position_size"))
        sent = om._send_close_to_exchange(t)
    else:
        qty = _f(v.qty)
        if qty is None:
            return {"result": X_REFUSED, "detail": "no size to reduce"}
        # A fractional reduce lands between the venue's lot steps: 0.5 x 32478.5 XRP sent "16239.25" to
        # bybit_portfolio on 2026-11-09 and Bybit refused it ("Qty invalid", ErrCode 10001) while bybit_2's
        # 53.8 went through. Floor it to the step through the one lot-rule seam: closing a hair less than
        # the fraction is the safe side of the intent, and the remainder stays on this leg's journal row.
        from src.units.accounts.qty_legalize import legalize_qty

        lq = legalize_qty(qty, account_cfg=cfg, symbol=sym, client=client)
        if not lq.ok:
            return {"result": X_REFUSED, "detail": f"reduce qty {qty:g} is not legal at the venue: {lq.reason}"}
        qty = lq.qty
        sent = om._send_partial_close_to_exchange(t, qty)
    if not (sent or {}).get("ok"):
        return {"result": X_REFUSED, "detail": f"venue refused: {(sent or {}).get('error')}", "send": sent}
    after = aps._venue_state(client, cfg, sym, direction, t.get("sl_order_id"))
    if after["read_state"] != "resolved":
        return {"result": X_APPLY_FAILED, "detail": "sent, but the venue read-back failed", "send": sent}
    size1 = _f((after.get("position") or {}).get("size")) or 0.0
    filled = (size0 or 0.0) - size1
    if qty is None or filled + max(qty * 0.01, 1e-9) < qty:
        return {"result": X_APPLY_FAILED, "detail": f"venue size {size0}->{size1}, expected -{qty}", "send": sent}
    now = datetime.now(timezone.utc).isoformat()
    mark = before.get("mark") or intent.mark
    remaining = (_f(t.get("position_size")) or 0.0) - qty
    if a != "close" and size1 > 0:
        # the remaining position keeps BOTH brackets (operator 2026-10-26); a reduce that leaves either
        # unread at the venue is a failure, never a success. (Leg qty vs the new size is not read here.)
        tp_after = _venue_tp(client, cfg, sym, direction, t.get("tp_order_id")).get("venue_tp")
        if after.get("venue_sl") is None or tp_after is None:
            missing = "sl" if after.get("venue_sl") is None else "tp"
            return {"result": X_APPLY_FAILED, "send": sent,
                    "detail": f"{lri.R_BRACKETS}:{missing} not read at the venue after the reduce"}
    reason = close_reason_for(pkg)
    if a == "close" or remaining <= 0:
        _journal_action(db, t, intent, {"status": "closed", "exit_reason": reason, "closed_at": now,
                                        "exit_price": mark},
                        {"qty": qty, "exit_price_source": "venue_mark_at_apply (ESTIMATED)", "venue_size_after": size1,
                         "close_reason": reason})
        open_left = [x for x in db.get_trades(filters={"order_package_id": pkg["order_package_id"], "status": "open"})
                     if not x.get("is_backtest")]
        if not open_left:
            db.update_order_package(pkg["order_package_id"], {"status": "closed", "close_reason": reason})
    else:
        # The reduce is DONE at the venue: whatever the leg resize says, this action is applied (a retry would reduce
        # twice). A resize that fails or does not read back is ONE alert; the legs are reduce-only, so an oversized
        # one can close at most what is held.
        rz = resize_legs_after_reduce(client, cfg, t, remaining)
        # PARTIAL-CLOSE-PNL-NOT-JOURNALED: the closed part is its own closed journal row, priced from the
        # reduce order's own venue fill (read back by order id) or settled later from the fills store. Before
        # this, only notes.live_review_actions recorded it (shed by later 500-char rewrites) and its realised
        # P&L landed on no row. A child-write failure never undoes the applied reduce.
        child = _book_reduce_child(db, t, intent, qty=qty, sent=sent, reason=reason)
        _journal_action(db, t, intent, {"position_size": remaining},
                        {"qty": qty, "exit_price": mark, "exit_price_source": "venue_mark_at_apply (ESTIMATED)",
                         "venue_size_after": size1, "close_reason": reason,
                         "partial_close_child": {"state": child.get("state"), "child_id": child.get("child_id")},
                         "leg_resize": {"ok": rz["ok"], "detail": rz["detail"], "readback": rz["readback"],
                                        "states": {k: v.get("state") for k, v in (rz["legs"] or {}).items()}}})
        if not rz["ok"]:
            _alert(pkg, aid, f"partial close {sym}: reduce applied ({size0}->{size1}) but the protective legs were not "
                             f"resized to {remaining:g}: {rz['detail']}")
        return {"result": X_APPLIED, "venue_size_after": size1, "qty": qty, "leg_resize": rz["detail"]}
    return {"result": X_APPLIED, "venue_size_after": size1, "qty": qty}


def _exec_alpaca_close(db, leg: Dict[str, Any], pkg: Dict[str, Any], intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Close THIS Alpaca leg through the venue flatten, only when it is the account's ONLY open trade
    on the symbol (the flatten closes the whole symbol). Read back: the venue position is gone."""
    from src.runtime import order_monitor as om
    from src.units.accounts.clients import account_open_positions

    t = leg["row"]
    aid, sym = t["account_id"], str(t.get("symbol") or "").upper()
    # Gate decision: operator 2026-11-12 decisions page, Gates tab — AM-ALPACA-CLOSE-SIBLING-REFUSE: KEEP. Record: comms/gates/gate_decisions_2026-11-12.json (branch gate-decisions a040d7aa0d).
    siblings = [x for x in db.get_trades(filters={"account_id": aid, "symbol": t.get("symbol"), "status": "open"})
                if not x.get("is_backtest") and x.get("id") != t.get("id")]
    if siblings:
        return {"result": X_REFUSED, "detail": f"{len(siblings)} other open trade(s) on {sym}: the flatten would close them too"}
    cfg = _accounts().get(aid) or {}
    sent = om._send_close_to_exchange(t)
    if not (sent or {}).get("ok"):
        if str(((sent or {}).get("exchange_response") or {}).get("retCode")) == "2":
            # The venue DEFERRED (us_equity closed / extended-hours limit still working): the protective
            # bracket stays armed and nothing is journaled, so the intake re-dispatches this same review_id
            # next session (live_review_intent.X_DEFERRED). Never `refused`: that dropped the close for good.
            return {"result": X_DEFERRED, "detail": f"venue deferred: {(sent or {}).get('error')}", "send": sent}
        return {"result": X_REFUSED, "detail": f"venue refused: {(sent or {}).get('error')}", "send": sent}
    pos = account_open_positions({**cfg, "account_id": aid})
    if pos is None:
        return {"result": X_APPLY_FAILED, "detail": "sent, but the venue read-back failed", "send": sent}
    if any(str(p.get("symbol") or "").upper() == sym and (_f(p.get("size")) or 0) > 0 for p in pos):
        return {"result": X_APPLY_FAILED, "detail": f"venue still holds {sym} after the close", "send": sent}
    now = datetime.now(timezone.utc).isoformat()
    reason = close_reason_for(pkg)
    _journal_action(db, t, intent, {"status": "closed", "exit_reason": reason, "closed_at": now,
                                    "exit_price": intent.mark},
                    {"exit_price_source": "mark_at_apply (ESTIMATED)", "close_reason": reason})
    if not [x for x in db.get_trades(filters={"order_package_id": pkg["order_package_id"], "status": "open"})
            if not x.get("is_backtest")]:
        db.update_order_package(pkg["order_package_id"], {"status": "closed", "close_reason": reason})
    return {"result": X_APPLIED, "detail": "venue position gone"}


def _alpaca_client(aid: str):
    """THIS account's Alpaca client, or None (could not look)."""
    from src.runtime.order_monitor import _build_account_client

    client, cfg = _build_account_client(aid)
    if client is None or not cfg or str(cfg.get("exchange") or "").lower() != "alpaca":
        return None
    return client


def _exec_alpaca_tp(db, leg: Dict[str, Any], pkg: Dict[str, Any], v: lri.AmendVerdict,
                    intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Move THIS Alpaca trade's own target leg (scoped by share count) through ``alpaca_amend.tighten``,
    read back from the venue. Refused before any PATCH when this trade's stop leg is not resting (both
    brackets, operator 2026-10-26), and ``apply_failed`` when the read-back after it shows no stop leg.
    The journal is written only after both read back."""
    from src.units.accounts import alpaca_amend

    t = leg["row"]
    client = _alpaca_client(t["account_id"])
    if client is None:
        return {"result": X_COULD_NOT_LOOK, "detail": f"no alpaca client for {t['account_id']}"}
    kw = dict(symbol=str(t.get("symbol") or ""), direction=intent.direction,
              qty=_f(t.get("position_size")) or 0.0, new_tp=v.level)
    plan = alpaca_amend.tighten(client, apply=False, **kw)
    if plan.get("result") != alpaca_amend.X_PLANNED:
        return {"result": plan.get("result"), "detail": plan.get("detail")}
    if (plan.get("before") or {}).get("stop_leg") is None:
        return {"result": X_REFUSED, "detail": f"{lri.R_BRACKETS}:sl not resting at the venue before the move_tp"}
    res = alpaca_amend.tighten(client, apply=True, **kw)
    if res.get("result") != X_APPLIED:
        return {"result": res.get("result"), "detail": res.get("detail"), "send": res.get("sent")}
    if (res.get("after") or {}).get("stop_leg") is None:
        return {"result": X_APPLY_FAILED, "detail": f"{lri.R_BRACKETS}:sl not read at the venue after the move_tp",
                "send": res.get("sent")}
    got = res.get("venue_tp_after")
    _journal_action(db, t, intent, {"take_profit_1": got},
                    {"from": _f(t.get("take_profit_1")) or _f(pkg.get("tp")), "to": got, "venue_after": got,
                     "oco_leg_ids": res.get("oco_leg_ids_after")})
    return {"result": X_APPLIED, "venue_after": got}


def _exec_prop_vm_tp(leg: Dict[str, Any], v: lri.AmendVerdict, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Record a TP request on THIS prop ticket (``meta.tp_target``); the account's trail applies it through its own
    amend code and the executor's ``amend`` report is the venue confirmation (PROP-BRACKET-APPLY)."""
    from src.prop.bracket_request import R_QUEUED, R_REFUSED, request_bracket

    tk = leg["row"]
    r = request_bracket(tk["ticket_id"], account_id=tk["account_id"], tp=v.level, apply=True,
                        source=lri.PROVENANCE, reason=f"mandate {intent.mandate} review {intent.review_id}")
    if r["result"] == R_QUEUED:
        return {"result": X_APPLIED, "tp": v.level, "detail": r["detail"],
                **_venue_pending("the executor's `amend` report (terminal TP at the target)")}
    return {"result": X_REFUSED if r["result"] == R_REFUSED else X_APPLY_FAILED, "detail": r["detail"]}


def _exec_prop_vm_close(leg: Dict[str, Any], key: str, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """CAP-PROP-VM-CLOSE: record a close / reduce request on THIS prop ticket (``meta.close_request``) and read it back.
    The account's own executor tick carries it out through its watched close (venue re-read; a partial also checks
    both brackets still rest) and alerts the outcome. Applied here = the request is recorded and read back, exactly
    as ``_exec_prop_vm_tp``; the venue's confirmation is the executor's ``vm_close`` line."""
    from src.prop import vm_close

    tk = leg["row"]
    frac = None
    if key == "reduce":
        d = lri.size_delta(intent)
        frac = -d if d is not None else None   # size_delta is already a fraction of the open size
        if frac is None or not 0 < frac < 1:
            return {"result": X_REFUSED, "detail": f"reduce fraction unreadable (size delta {d!r})"}
    r = vm_close.request_close(tk["ticket_id"], account_id=tk["account_id"], fraction=frac, apply=True,
                               source=lri.PROVENANCE, review_id=intent.review_id,
                               reason=f"mandate {intent.mandate} review {intent.review_id}")
    if r["result"] == vm_close.R_QUEUED:
        return {"result": X_APPLIED, "close_id": r.get("close_id"), "fraction": frac, "detail": r["detail"],
                **_venue_pending("vm_close_done.json outcome for this close_id (closed / reduced = venue flat / reduced)")}
    return {"result": X_REFUSED if r["result"] == vm_close.R_REFUSED else X_APPLY_FAILED, "detail": r["detail"]}


def _exec_phone_tp(leg: Dict[str, Any], v: lri.AmendVerdict, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Publish a TP revision through the phone's one-slot amend channel; read back the emitted amend."""
    from src.prop.phone_trail import KEY, request_tp_amend

    tk = leg["row"]
    r = request_tp_amend(tk["account_id"], tk["ticket_id"], v.level,
                         reason=f"mandate {intent.mandate} review {intent.review_id}")
    if not r.get("ok"):
        return {"result": X_REFUSED, "detail": r.get("why")}
    am = ((_ticket_meta(tk["ticket_id"]) or {}).get(KEY) or {}).get("amend") or {}
    if am.get("id") != r.get("amend_id") or am.get("kind") != "tp":
        return {"result": X_APPLY_FAILED, "detail": f"emitted amend reads {am!r}"}
    return {"result": X_APPLIED, "amend_id": r.get("amend_id"), "tp": am.get("tp"),
            "detail": "TP amend emitted; the phone verifies it against the venue before any click",
            **_venue_pending("the phone's record_amend_result for this amend id")}


def _exec_phone_sl_widen(leg: Dict[str, Any], v: lri.AmendVerdict, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Publish a reviewed stop WIDEN through the phone's amend channel, declared ``widen_sl`` so the app applies it
    (operator 2026-11-09); the account RiskManager's bound already approved ``v.level``. Read back the emitted amend."""
    from src.prop.phone_trail import KEY, request_sl_widen

    tk = leg["row"]
    r = request_sl_widen(tk["account_id"], tk["ticket_id"], v.level,
                         reason=f"mandate {intent.mandate}", review_id=intent.review_id)
    if not r.get("ok"):
        return {"result": X_REFUSED, "detail": r.get("why")}
    am = ((_ticket_meta(tk["ticket_id"]) or {}).get(KEY) or {}).get("amend") or {}
    if am.get("id") != r.get("amend_id") or am.get("kind") != "sl" or not am.get("widen"):
        return {"result": X_APPLY_FAILED, "detail": f"emitted amend reads {am!r}"}
    return {"result": X_APPLIED, "amend_id": r.get("amend_id"), "sl": am.get("sl"),
            "detail": "widen_sl amend emitted; the phone verifies it against the venue before any click",
            **_venue_pending("the phone's record_amend_result for this amend id")}


def _exec_phone_close(leg: Dict[str, Any], key: str, intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    """Issue a close / reduce through the phone's server-issued action channel (PHONE-ENTRY-CANCEL, operator
    2026-11-09); read back the emitted request. The phone executes it on the terminal and reports done / not_found /
    failed; it is NOT applied until that report (the request id is the handle)."""
    from src.prop.phone_cancel import CLOSE_KEY, request_close

    tk = leg["row"]
    d = lri.size_delta(intent) if key == "reduce" else None
    frac = None
    if key == "reduce":
        frac = -d if d is not None else None   # size_delta is already a fraction of the open size
        if frac is None or not 0 < frac < 1:
            return {"result": X_REFUSED, "detail": f"reduce fraction unreadable (size delta {d!r})"}
    r = request_close(tk["account_id"], tk["ticket_id"], fraction=frac,
                      reason=f"mandate {intent.mandate} review {intent.review_id}")
    if not r.get("ok"):
        return {"result": X_REFUSED, "detail": r.get("why")}
    c = ((_ticket_meta(tk["ticket_id"]) or {}).get(CLOSE_KEY) or {})
    if c.get("id") != r.get("close_id"):
        return {"result": X_APPLY_FAILED, "detail": f"emitted request reads {c!r}"}
    return {"result": X_APPLIED, "close_id": r.get("close_id"), "action": r.get("action"),
            "detail": f"{r.get('action')} request emitted; the phone verifies it on the terminal and reports",
            **_venue_pending("the phone's done / not_found / failed report for this close_id")}


def _executor_wired(cls: str, key: str, leg: Dict[str, Any]) -> bool:
    """True when an executor exists that can carry ``key`` on this leg (class row + leg kind)."""
    if key not in ACTION_PATHS.get(cls, frozenset()):
        return False
    if cls in ("bybit", "alpaca") and leg.get("kind") != "trade":
        return False
    if cls in ("phone", "prop_vm") and leg.get("kind") != "ticket":
        return False
    return True


def _exec_trade_action(db, leg: Dict[str, Any], pkg: Dict[str, Any], cls: str, v: lri.AmendVerdict,
                       intent: lri.LiveReviewIntent) -> Dict[str, Any]:
    key = action_path_key(intent)
    if not _executor_wired(cls, key, leg):
        # Physical, not policy (AM-PROP-VM-ACTION-MATRIX removed 2026-11-12): the account approved, and no executor
        # exists that can carry this action on this leg. Reported (and pinged once on a money account by run()).
        return {"result": X_REFUSED, "detail": f"{lri.R_NO_ACTION_PATH}:{key} (no executor wired for {cls})"}
    if cls == "bybit":
        return _exec_bybit_action(db, leg, pkg, v, intent)
    if cls == "alpaca" and key == "close":
        return _exec_alpaca_close(db, leg, pkg, intent)
    if cls == "alpaca" and key == "move_tp":
        return _exec_alpaca_tp(db, leg, pkg, v, intent)
    if cls == "phone" and key == "move_tp":
        return _exec_phone_tp(leg, v, intent)
    if cls == "prop_vm" and key == "move_tp":
        return _exec_prop_vm_tp(leg, v, intent)
    if cls == "prop_vm" and key in ("close", "reduce"):
        return _exec_prop_vm_close(leg, key, intent)
    if cls == "phone" and key == "widen_sl":
        return _exec_phone_sl_widen(leg, v, intent)
    if cls == "phone" and key in ("close", "reduce"):
        return _exec_phone_close(leg, key, intent)
    return {"result": X_REFUSED, "detail": f"{lri.R_NO_ACTION_PATH}:{key}"}


# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------

def run(intent: lri.LiveReviewIntent, *, apply: bool = False, db=None,
        accounts: Optional[Dict[str, Any]] = None, strategies: Optional[Dict[str, Any]] = None,
        review_cfg: Optional[Dict[str, Any]] = None, granted: Optional[set] = None,
        write_log: bool = True, state: Optional[Dict[str, Any]] = None,
        mandates_doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One apply cycle for one intent. ``state`` (per package+account
    could-not-look streaks and the once-only alert keys) is loaded from and
    saved to :data:`STATE_FILE` on an ``apply`` run when not passed in; a
    dry run never writes it.

    ``--mandate`` may name a per-package AUTO mandate (``kind: ltr_auto_apply``, MD-LTR-ADA-AUTO): it is
    granted only while ``ltr_auto_mandate.scoping`` finds it active in ``config/mandates.yaml``
    (``mandates_doc`` in tests) for THIS package and action, and its bounds (:func:`auto_bound_refusal`,
    the executors' bracket read-backs) bind; every applied action then pings ONCE, not per account.
    An ACCOUNT-scoped auto mandate (``account_scope``, MD-LTR-PAPER-AUTO) acts only on the legs its accounts
    hold; the other legs are listed in ``scope_excluded`` and never touched, and the shared package stop
    is never moved by it."""
    db = db or _open_db()
    accounts = accounts if accounts is not None else _accounts()
    strategies = strategies if strategies is not None else _strategies()
    review_cfg = review_cfg if review_cfg is not None else lri.load_config()
    persist = apply and state is None
    st = state if state is not None else (_load_state() if apply else {})
    out: Dict[str, Any] = {"intent": intent.to_dict(), "apply": apply, "accounts": [],
                           "exit": EXIT_OK, "package_sl_moved": False, "flags": []}
    pkg = _get_package(db, intent.order_package_id)
    live_state = package_live_state(pkg)
    if live_state == PKG_COULD_NOT_LOOK:
        out.update(exit=EXIT_UNREADABLE, detail=f"package {intent.order_package_id}: prop tickets unreadable")
        return out
    if live_state != PKG_LIVE:
        out.update(exit=EXIT_REFUSED, detail=f"package {intent.order_package_id} not open")
        return out
    mandate_ok = bool(intent.mandate) and intent.mandate in (granted if granted is not None else _granted_mandates())
    trade_action = intent.action in lri.TRADE_ACTIONS
    # ONE trade-desk mandate (MD-TRADE-DESK); a tighten may still name its superseded alias.
    if trade_action and intent.mandate != lri.TRADE_MANDATE_ID:
        mandate_ok = False
    if not trade_action and intent.mandate not in lri.TIGHTEN_MANDATE_IDS:
        mandate_ok = False
    # A per-package auto mandate: granted only while the FILE scopes this package and action.
    auto_doc = mandates_doc if mandates_doc is not None else ltr_auto_mandate.load()
    auto = None
    if intent.mandate and ltr_auto_mandate.is_auto_mandate(intent.mandate, auto_doc):
        auto = ltr_auto_mandate.named_scoping(intent.mandate, intent.order_package_id, intent.action, auto_doc)
        mandate_ok = auto is not None
        out["auto_mandate"] = intent.mandate if auto else None
        if auto is None:
            out.update(exit=EXIT_REFUSED, detail=f"mandate {intent.mandate} does not scope "
                                                 f"{intent.order_package_id} / {intent.action}")
            return out
        auto_accounts = ltr_auto_mandate.account_scope(auto)
        if auto_accounts is not None:
            out["auto_account_scope"] = sorted(auto_accounts)
        bound = auto_bound_refusal(intent, pkg, st)
        if bound:
            out.update(exit=bound[0], detail=bound[1])
            key = f"{intent.order_package_id}|auto_bound|{intent.review_id}"
            if apply and bound[0] == EXIT_REFUSED and not (st.setdefault("alerted", {})).get(key):
                st["alerted"][key] = datetime.now(timezone.utc).isoformat()
                _alert(pkg, ",".join(sorted({str(lg.get("account_id")) for lg in gather_legs(db, pkg)
                                             if auto_accounts is None or lg.get("account_id") in auto_accounts}))
                       or "?",
                       f"{intent.action} not applied under {intent.mandate}: {bound[1]}")
                if persist:
                    _save_state(st)
            return out
    auto_applied: List[tuple] = []
    auto_accounts = ltr_auto_mandate.account_scope(auto) if auto is not None else None
    # The mandate's package-level clauses (mechanics match; table EV bounds OR a
    # judgement confidence + reason -- LTR-JUDGEMENT-APPLY; for a trade action
    # also a reason and its target -- LTR-ALL-ACTIONS). None = they hold.
    precondition = (lri.trade_action_precondition(intent) if trade_action
                    else lri.mandate_precondition(intent))
    if intent.directed_by is not None:
        # An operator/manager-DIRECTED action (TRADE-ACTION-FAST-PATH): the authority is the operator's
        # verbatim quote, not a mandate, and is refused without one. Each account still decides below.
        from src.runtime import directed_actions

        precondition = directed_actions.precondition(intent)
        mandate_ok = precondition is None
    out["mandate_precondition"] = precondition
    execution = str((strategies.get(pkg.get("strategy_name")) or {}).get("execution") or "live")
    streaks = st.setdefault("could_not_look", {})
    alerted = st.setdefault("alerted", {})
    trade_applied: Dict[str, float] = {}
    n_trade_legs = 0

    def alert_once(aid: str, cls_money: bool, kind: str, line: str) -> None:
        key = f"{intent.order_package_id}|{aid}|{kind}"
        if not (apply and cls_money) or alerted.get(key):
            return
        alerted[key] = datetime.now(timezone.utc).isoformat()
        out["flags"].append({"account_id": aid, "kind": kind, "line": line})
        _alert(pkg, aid, line)

    legs = gather_legs(db, pkg)
    if intent.target_account_id:   # a directed record scoped to one account / trade: the others are untouched
        from src.runtime import directed_actions

        legs = [lg for lg in legs if directed_actions.leg_in_scope(lg, intent)]
        if not legs:
            out.update(exit=EXIT_REFUSED, detail=f"{directed_actions.R_SCOPE_EMPTY}:{intent.target_account_id}"
                                                 f"/{intent.target_trade_id or '*'}")
            return out
    if auto_accounts is not None:
        # An ACCOUNT-scoped auto mandate (MD-LTR-PAPER-AUTO): act ONLY on the scoped accounts' legs. Every
        # other account carrying the package (real money, mirror, prop) is not touched, computed or pinged
        # here: it stays advice-only, exactly as without the mandate.
        out["scope_excluded"] = sorted({str(lg.get("account_id")) for lg in legs
                                        if lg.get("account_id") not in auto_accounts})
        legs = [lg for lg in legs if lg.get("account_id") in auto_accounts]
        if not legs:
            out.update(exit=EXIT_REFUSED, detail=f"mandate {intent.mandate} scopes no open leg of "
                                                 f"{intent.order_package_id} (accounts {sorted(auto_accounts)})")
            return out
    if intent.account_scope is not None:
        # LTR-MECHANICS-ROW-BLOCKS-DECISION: the decision applies on every account whose mechanics MATCH; an account
        # whose mechanics differ is skipped here (the dispatcher already recorded why) and never touched.
        scope = set(intent.account_scope)
        out["mechanics_scope"] = sorted(scope)
        out["mechanics_skipped"] = sorted({str(lg.get("account_id")) for lg in legs if lg.get("account_id") not in scope})
        legs = [lg for lg in legs if lg.get("account_id") in scope]
        if not legs:
            out.update(exit=EXIT_REFUSED, detail=f"mechanics_scope_empty: no open leg of {intent.order_package_id} "
                                                 f"on a matching account ({sorted(scope)})")
            return out
    for leg in legs:
        aid = leg["account_id"]
        rec: Dict[str, Any] = {"account_id": aid, "leg_kind": leg["kind"]}
        if leg["kind"] == "prop_unreadable":
            v = lri.AmendVerdict(aid, lri.V_COULD_NOT_LOOK, None, f"{lri.R_COULD_NOT_LOOK}:prop_tickets")
            rec.update(account_class="prop", verdict=v.verdict, level=None, reason=v.reason,
                       read="unknown", evidence=leg.get("error"))
            out["accounts"].append(rec)
            out["exit"] = max(out["exit"], EXIT_UNREADABLE)
            continue
        if leg["kind"] == "trade" and not trade_action:
            n_trade_legs += 1
        cfg = accounts.get(aid) or {}
        cls = account_class(aid, cfg) if cfg else "other"
        money = str(cfg.get("account_class") or "").lower() in ("real_money", "prop") or cls in ("prop_vm", "phone")
        mode = lri.apply_mode_for(aid, review_cfg)
        rec.update(account_class=cls, apply_mode=mode,
                   trade_id=(leg["row"].get("id") if leg["kind"] == "trade" else None),
                   ticket_id=(leg["row"].get("ticket_id") if leg["kind"] == "ticket" else None))
        if mode == "off":
            v = lri.AmendVerdict(aid, lri.V_REFUSE, None, lri.R_APPLY_OFF)
        elif not cfg:
            v = lri.AmendVerdict(aid, lri.V_COULD_NOT_LOOK, None,
                                 f"{lri.R_COULD_NOT_LOOK}:account_not_in_accounts_yaml")
        elif trade_action:
            v = _decide_trade_action(intent, leg, pkg, cfg, cls, execution)
        else:
            view = lri.AmendAccountView(account_id=aid, account_class=cls, strategy_execution=execution,
                                        leg_sl=leg["leg_sl"], applied_review_ids=leg.get("review_ids") or (),
                                        extra=leg_extra(leg, pkg))
            v = _risk_manager(aid, cfg).approve_amend(intent, view)
            if v.ok and (cls == "other" or (cls == "alpaca" and leg["kind"] != "trade")):
                v = lri.AmendVerdict(aid, lri.V_REFUSE, None, lri.R_NO_PATH)
        result: Optional[str] = None
        if v.ok and mode == "apply" and apply:
            if not mandate_ok:
                res = {"result": X_REFUSED, "detail": f"mandate {intent.mandate!r} not granted"}
            elif precondition:
                res = {"result": X_REFUSED, "detail": precondition}
            elif trade_action:
                res = _exec_trade_action(db, leg, pkg, cls, v, intent)
            elif cls == "bybit":
                res = _exec_bybit(db, leg, pkg, v.level, intent)
            elif cls == "alpaca":
                res = _exec_alpaca(db, leg, v.level, intent)
            elif cls == "prop_vm":
                res = _exec_prop_vm(leg, v.level, intent)
            else:  # phone
                res = _exec_phone(leg, v.level, intent)
            result = res.get("result")
            rec["executor"] = res
            rec["executed"] = result == X_APPLIED
            if result == X_COULD_NOT_LOOK:
                # A read failed at the venue: the verdict becomes could_not_look.
                v = lri.AmendVerdict(aid, lri.V_COULD_NOT_LOOK, None, f"{lri.R_COULD_NOT_LOOK}:{res.get('detail')}")
        rec.update(verdict=v.verdict, level=v.level, qty=v.qty, reason=v.reason, read=lri.account_read(v),
                   evidence=f"{('approve_action:' + intent.action) if trade_action else 'approve_amend'}"
                            f":{v.verdict}:{v.reason}")

        # -- the four verdicts, never collapsed --------------------------------
        skey = f"{intent.order_package_id}|{aid}"
        if v.verdict == lri.V_COULD_NOT_LOOK:
            n = int(streaks.get(skey) or 0) + (1 if apply else 0)
            if apply:
                streaks[skey] = n
            rec["could_not_look_streak"] = n
            if apply and n >= lri.COULD_NOT_LOOK_FLAG_AFTER:
                # ONE red flag; the next cycle still retries (no halting).
                alert_once(aid, True, "could_not_look",
                           f"could not look {n} cycles in a row ({v.reason}); still retrying")
            out["exit"] = max(out["exit"], EXIT_UNREADABLE)
        else:
            if apply:
                streaks.pop(skey, None)
            if v.verdict == lri.V_REFUSE:
                if apply and mode == "apply" and (rec["read"] != "no_action"
                                                  or str(v.reason).startswith(lri.R_NO_ACTION_PATH)):
                    alert_once(aid, money, "refuse", f"refused by {aid}'s risk manager: {v.reason}")
            elif v.verdict in (lri.V_APPROVE, lri.V_CLIP):
                if result == X_APPLIED:
                    rec["read"] = "applied"
                    if leg["kind"] == "trade" and not trade_action:
                        trade_applied[str(leg["row"].get("id"))] = v.level
                    if auto is not None:
                        auto_applied.append((aid, v.level))
                    else:
                        if _venue_verified(res):
                            _ping(pkg, aid, v.level, intent)
                        else:   # recorded at the ticket only (prop VM / phone): say the venue has not confirmed it
                            _ping(pkg, aid, v.level, intent, pending=True)
                elif result == X_APPLY_FAILED:
                    alert_once(aid, money, "apply_failed", f"apply_failed: {rec['executor'].get('detail')}")
                    out["exit"] = max(out["exit"], EXIT_FAILED)
                elif result == X_REFUSED:
                    alert_once(aid, money, "noop", f"not applied: {rec['executor'].get('detail')}")
                    out["exit"] = max(out["exit"], EXIT_REFUSED)
                elif result == X_DEFERRED:
                    rec["read"] = "deferred"
                    out["deferred"] = True
        out["accounts"].append(rec)

    # The shared package stop: moved only when EVERY trade leg applied the SAME
    # level (live = mirror identical whenever every account agrees). Otherwise
    # each applied leg is held at ITS OWN applied level (notes.sl_floor) and the
    # trail keeps working for the untouched legs -- account-scoped execution.
    levels = set(trade_applied.values())
    # An account-scoped apply never moves the SHARED package stop: the legs outside its scope keep theirs.
    if (n_trade_legs and len(trade_applied) == n_trade_legs and len(levels) == 1 and not intent.target_account_id
            and auto_accounts is None and intent.account_scope is None):
        lvl = levels.pop()
        if lri.is_tighter(intent.direction, lvl, _f(pkg.get("sl")) or lvl):
            pkg_write: Dict[str, Any] = {"sl": lvl}
            try:  # LTR-MECH-PROP-MIRROR-BRACKET: a package stop never moves without naming its mover
                from src.runtime import sl_mover
                pkg_write["meta"] = sl_mover.stamp_sl_move(
                    pkg.get("meta"), pkg.get("sl"), lvl, sl_mover.SRC_LIVE_REVIEW,
                    f"{intent.review_id}:{intent.action}")
            except Exception:  # noqa: BLE001 -- attribution never blocks the applied stop
                pass
            db.update_order_package(pkg["order_package_id"], pkg_write)
            out["package_sl_moved"] = True

    # LTR-STALE-RECORD-BLOCKS-APPLY (a): a trade action that MOVES a bracket (move_tp / widen_sl) writes the package
    # record back, so order_packages.sl / tp track the venue. MEASURED 2026-12-01: DA-20261201T040932Z-move_tp-d9b8e1
    # moved pkg-dde2de36851040d4's TP 1764.85 -> 1741.0 on all three accounts and left the package TP at 1764.85; the
    # next live review scored every account a mechanics mismatch, routed its CLOSE operator_ask, and the close never
    # auto-applied. Same rule as the stop above: only when EVERY leg acted on applied the SAME level and the apply was
    # package-wide (no target account, no auto/mechanics scope), else the legs keep their own records.
    out["package_record_moved"] = None
    bracket_key = {"move_tp": "tp", "widen_sl": "sl"}.get(intent.action) if trade_action else None
    moved_levels = {a.get("level") for a in out["accounts"] if a.get("executed")}
    if (bracket_key and apply and out["accounts"] and all(a.get("executed") for a in out["accounts"])
            and len(moved_levels) == 1 and None not in moved_levels and not intent.target_account_id
            and auto_accounts is None and intent.account_scope is None):
        lvl = float(moved_levels.pop())
        old = _f(pkg.get(bracket_key))
        if old is None or abs(old - lvl) > max(abs(lvl) * 1e-9, 1e-12):
            mover = f"{intent.review_id or intent.directed_by or '?'}:{intent.action}"
            rec_write: Dict[str, Any] = {bracket_key: lvl}
            try:
                if bracket_key == "sl":
                    from src.runtime import sl_mover
                    rec_write["meta"] = sl_mover.stamp_sl_move(pkg.get("meta"), pkg.get("sl"), lvl,
                                                               sl_mover.SRC_LIVE_REVIEW, mover)
                else:
                    meta = pkg.get("meta")
                    if isinstance(meta, str):
                        try:
                            meta = json.loads(meta)
                        except ValueError:
                            meta = {}
                    meta = dict(meta) if isinstance(meta, dict) else {}
                    meta["last_tp_move"] = {"ts": datetime.now(timezone.utc).isoformat(), "from": old, "to": lvl,
                                            "source": lri.PROVENANCE, "detail": mover}
                    rec_write["meta"] = meta
            except Exception:  # noqa: BLE001 -- attribution never blocks the record write-back
                rec_write.pop("meta", None)
            try:
                db.update_order_package(pkg["order_package_id"], rec_write)
                out["package_record_moved"] = {"field": bracket_key, "from": old, "to": lvl}
            except Exception as exc:  # noqa: BLE001 -- the venue already moved; flag the stale record, never raise
                out["flags"].append({"account_id": None, "kind": "package_record_write_failed",
                                     "line": f"package {bracket_key} {old} not written back to {lvl}: {exc}"})

    applied_any = any(a.get("executed") for a in out["accounts"])
    deferred_any = any((a.get("executor") or {}).get("result") == X_DEFERRED for a in out["accounts"])
    if deferred_any and out["exit"] in (EXIT_OK, EXIT_REFUSED):
        # Nothing was sent anywhere (no apply_failed), and at least one account will act next session: the
        # caller must keep this item and re-dispatch it. could_not_look (3) already retries on its own.
        out["exit"] = EXIT_DEFERRED
    if auto is not None and apply:
        if auto_applied:
            _ping_action(pkg, auto_applied, intent)
        if any((a.get("executor") or {}).get("result") in (X_APPLIED, X_APPLY_FAILED) for a in out["accounts"]):
            # idempotency per review_id (never a per-bar cap): THIS row never applies twice
            done = st.setdefault("auto_review_ids", {}).setdefault(intent.order_package_id, [])
            if intent.review_id not in done:
                done.append(intent.review_id)
                del done[:-200]
    out["writeback"] = {
        "review_id": intent.review_id, "order_package_id": intent.order_package_id,
        "packet_sha": intent.packet_sha, "evidence": intent.evidence_path,
        "basis": intent.basis, "confidence": intent.confidence, "reason": intent.reason,
        "applied": applied_any,
        "account_reads": [{"account_id": a["account_id"], "account_class": a.get("account_class"),
                           "read": a["read"] if a["read"] != "applied" else "would_apply",
                           "evidence": a.get("evidence")} for a in out["accounts"]],
        "action": intent.action,
        "accounts_applied": [{"account_id": a["account_id"], "level": a.get("level"), "qty": a.get("qty"),
                              "executor": a.get("executor")} for a in out["accounts"] if a.get("executed")],
        "disposition": {"route": "auto_applied" if applied_any else ("deferred" if deferred_any else "recommended"),
                        "deferred_reason": (next(((a.get("executor") or {}).get("detail") for a in out["accounts"]
                                                  if (a.get("executor") or {}).get("result") == X_DEFERRED), None)
                                            if deferred_any else None),
                        "mandate": intent.mandate if applied_any else None, "action_issue": None,
                        "applied_at": datetime.now(timezone.utc).isoformat() if applied_any else None,
                        "verified_readback": (all(_venue_verified(a.get("executor") or {})
                                                  for a in out["accounts"] if a.get("executor"))
                                              if applied_any else None),
                        # LTR-PROP-CLOSE-FALSE-APPLIED: accounts whose request is queued at the ticket, awaiting the
                        # executor's / phone's own venue confirmation (named per account in executor.venue_confirmed_by).
                        "venue_unconfirmed": sorted(a["account_id"] for a in out["accounts"]
                                                    if (a.get("executor") or {}).get("result") == X_APPLIED
                                                    and not _venue_verified(a.get("executor") or {}))},
    }
    if persist:
        _save_state(st)
    if write_log and apply:
        try:
            APPLIED_LOG.parent.mkdir(parents=True, exist_ok=True)
            with APPLIED_LOG.open("a") as fh:
                fh.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), **out["writeback"],
                                     "flags": out["flags"]}, default=str) + "\n")
        except OSError as exc:
            out["writeback_error"] = str(exc)
    return out


def build_intent(pkg: Dict[str, Any], *, new_sl: Optional[float], review_id: str,
                 market: Dict[str, Any], min_buffer_atr: float, mandate: Optional[str] = None,
                 evidence: Optional[str] = None, packet_sha: Optional[str] = None,
                 expected_cost_r: Optional[float] = None, basis: Optional[str] = None,
                 confidence: Optional[float] = None, reason: Optional[str] = None,
                 mechanics_verdict: Optional[str] = None,
                 worst_case_delta_r: Optional[float] = None, action: str = "tighten_sl",
                 new_tp: Optional[float] = None, size_fraction: Optional[float] = None,
                 size_multiplier: Optional[float] = None,
                 account_scope: Optional[Tuple[str, ...]] = None) -> lri.LiveReviewIntent:
    """An intent for ``pkg``. With no ``new_sl`` it is a PROBE at the noise
    floor (the tightest stop the floor allows), used only by ``--dry-run`` to
    show what each account's own bounds would do."""
    direction = str(pkg.get("direction") or "").lower()
    if action == "tighten_sl" and new_sl is None and market.get("mark") and market.get("atr"):
        new_sl = lri.floor_level(direction, market["mark"], market["atr"], min_buffer_atr)
    return lri.LiveReviewIntent(
        order_package_id=pkg["order_package_id"], action=action, direction=direction,
        review_id=review_id, new_sl=new_sl, packet_sha=packet_sha, evidence_path=evidence,
        expected_cost_r=expected_cost_r, mark=market.get("mark"), atr=market.get("atr"),
        bar_ts=market.get("bar_ts"), min_buffer_atr=min_buffer_atr, mandate=mandate,
        basis=basis, confidence=confidence, reason=reason, mechanics_verdict=mechanics_verdict,
        worst_case_delta_r=worst_case_delta_r, new_tp=new_tp, size_fraction=size_fraction,
        size_multiplier=size_multiplier, account_scope=account_scope)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--package", help="order_package_id (default with --dry-run: every open package)")
    ap.add_argument("--new-sl", type=float, help="the review's level (omit with --dry-run for a noise-floor probe)")
    ap.add_argument("--review-id", default=None)
    ap.add_argument("--evidence", default=None, help="the committed evidence path (outcome table)")
    ap.add_argument("--packet-sha", default=None)
    ap.add_argument("--expected-cost-r", type=float, default=None)
    ap.add_argument("--mandate", default=None)
    ap.add_argument("--basis", choices=lri.BASES, default=None,
                    help="table (measured LTR-0 cell) | judgement (insufficient_n cell: the reviewer's call)")
    ap.add_argument("--confidence", type=float, default=None, help="judgement basis: confidence in [0, 1]")
    ap.add_argument("--reason", default=None, help="judgement basis: the one-line reason")
    ap.add_argument("--mechanics", default=None, help="the review row's mechanics.verdict (must be match to apply)")
    ap.add_argument("--worst-case-delta-r", type=float, default=None, help="table basis: tighten worst - hold worst")
    ap.add_argument("--action", default="tighten_sl", choices=("tighten_sl",) + lri.TRADE_ACTIONS,
                    help="tighten_sl (MD-LIVE-TIGHTEN-SL) or a trade action (MD-TRADE-DESK)")
    ap.add_argument("--new-tp", type=float, default=None, help="move_tp: the new take-profit")
    ap.add_argument("--size-fraction", type=float, default=None, help="partial_close / add_entry")
    ap.add_argument("--size-multiplier", type=float, default=None, help="change_size")
    ap.add_argument("--accounts", default=None,
                    help="comma list: act ONLY on these accounts' legs (the accounts whose mechanics match); the "
                         "others are skipped and the shared package stop is not moved (LTR-MECHANICS-ROW-BLOCKS-DECISION)")
    ap.add_argument("--dry-run", action="store_true", help="read-only: print what each account WOULD do")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if a.apply and a.dry_run:
        print("--apply and --dry-run are exclusive")
        return EXIT_REFUSED
    needs_sl = a.action in ("tighten_sl", "widen_sl")
    if a.apply and not (a.package and (a.new_sl or not needs_sl) and a.review_id and a.evidence and a.mandate
                        and a.basis and a.mechanics):
        print("--apply needs --package --review-id --evidence --mandate --basis --mechanics"
              " (+ --new-sl for tighten_sl / widen_sl)")
        return EXIT_REFUSED
    if a.apply and not Path(_REPO_ROOT, a.evidence).is_file():
        print(f"evidence {a.evidence!r} is not a file in the checkout (it must be on main)")
        return EXIT_REFUSED
    cfg = lri.load_config()
    buf = lri.min_buffer_atr_from(cfg)
    db = _open_db()
    strategies, accounts = _strategies(), _accounts()
    pkgs = [p for p in [_get_package(db, a.package)] if p] if a.package else _open_packages(db)
    if not pkgs:
        print(json.dumps({"packages": 0, "detail": "no open package matched"}))
        return EXIT_OK if a.dry_run else EXIT_REFUSED
    worst = EXIT_OK
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    for pkg in pkgs:
        market = market_state(pkg, strategies)
        intent = build_intent(pkg, new_sl=a.new_sl, review_id=a.review_id or f"LR-{stamp}-dryrun",
                              market=market, min_buffer_atr=buf, mandate=a.mandate,
                              evidence=a.evidence, packet_sha=a.packet_sha,
                              expected_cost_r=a.expected_cost_r, basis=a.basis,
                              confidence=a.confidence, reason=a.reason, mechanics_verdict=a.mechanics,
                              worst_case_delta_r=a.worst_case_delta_r, action=a.action, new_tp=a.new_tp,
                              size_fraction=a.size_fraction, size_multiplier=a.size_multiplier,
                              account_scope=(tuple(x.strip() for x in a.accounts.split(",") if x.strip())
                                             if a.accounts else None))
        res = run(intent, apply=bool(a.apply), db=db, accounts=accounts, strategies=strategies,
                  review_cfg=cfg)
        res["probe"] = a.new_sl is None
        res["market"] = market
        print(json.dumps(res, indent=2, default=str))
        for r in res["accounts"]:
            print(f">>> {pkg['order_package_id']} {pkg.get('strategy_name')} {r['account_id']}"
                  f" [{r.get('account_class')}/{r.get('apply_mode')}]: {r['verdict']}"
                  f" {r.get('level')} — {r['reason']}")
        worst = max(worst, int(res["exit"]))
    return worst


if __name__ == "__main__":
    sys.exit(main())
