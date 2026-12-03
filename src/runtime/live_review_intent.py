"""Package-level live-trade-review intent, and the per-account amend decision.

LTR-6R-APPLY-PATH (operator structural directive 2026-10-25, recorded on
checklist row ``LTR-6R-APPLY-PATH``): the live trade review acts at the
strategy-ticket / ORDER-PACKAGE level and never does per-account risk
management. Every action it proposes is routed through EACH account's own
risk manager (``RiskManager.approve_amend``), so each account carrying the
package decides inside its own bounds and drawdown limits.

This module holds the parts that are pure functions, so the policy is arguable
in tests rather than against a live position:

* :class:`LiveReviewIntent` — what the review asks for, once per package.
* :class:`AmendAccountView` — what ONE account's leg looks like right now.
* :class:`AmendVerdict` — ``approve`` / ``clip`` / ``refuse`` with a reason.
* :func:`decide_amend` — the decision, given the account-owned facts the
  RiskManager supplies (mode, daily-DD switch state, the account's own
  ``min_buffer_atr``).
* :func:`apply_mode_for` — reads ``config/live_trade_review.yaml``.
* :func:`floor_blocks` — the per-leg ``sl_floor`` the order monitor and the
  prop trail respect, so an amended leg is never loosened by the next trail.

Nothing here writes ``mode:``, sets ``execution: shadow``, halts anything,
closes a position or adds risk. A refusal is per account and per intent.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

ACTIONS = ("tighten_sl", "flag", "no_action")
#: LTR-ALL-ACTIONS (operator 2026-10-26, mandate ``MD-TRADE-DESK``, verbatim "we also need to
#: expand the desks mandate so include all trade actions, as long as they have reasoning and confidence
#: attached"): the trade actions beyond a tighten. Each is decided per account by :func:`decide_action`.
TRADE_ACTIONS = ("close", "partial_close", "move_tp", "widen_sl", "change_size", "add_entry")
#: The trade actions that ADD risk: they pass the same check a fresh entry would.
ADDS_RISK = ("widen_sl", "add_entry")
#: ONE mandate for the whole trade desk (operator 2026-10-26, verbatim: "the desk is just a more advanced
#: version of the ltr, they should both rely on the same mandate - ltr is just one funciton of the trade
#: desk"). ``MANDATE_ID`` (MD-LIVE-TIGHTEN-SL) is its superseded alias, still accepted for a tighten.
TRADE_MANDATE_ID = "MD-TRADE-DESK"
TIGHTEN_MANDATE_IDS = ("MD-LIVE-TIGHTEN-SL", TRADE_MANDATE_ID)
#: A TP this many R from entry is the doctrine's sentinel, not a real take-profit (TP doctrine).
TP_SENTINEL_R = 50.0
#: The verdict set (registered with collapsed-state-guard). ``could_not_look``
#: is NEITHER approve nor refuse: a venue stop, mark, ATR, leg stop or position
#: read failed, so nothing is applied, the next cycle retries, and ONE flag is
#: raised after :data:`COULD_NOT_LOOK_FLAG_AFTER` consecutive cycles (Prime
#: Directive rule 7: no halting, a red flag that keeps trying).
V_APPROVE = "approve"
V_CLIP = "clip"
V_REFUSE = "refuse"
V_COULD_NOT_LOOK = "could_not_look"
VERDICTS = (V_APPROVE, V_CLIP, V_REFUSE, V_COULD_NOT_LOOK)
COULD_NOT_LOOK_FLAG_AFTER = 3
APPLY_MODES = ("off", "recommend", "apply")
DEFAULT_APPLY_MODE = "recommend"
DEFAULT_MIN_BUFFER_ATR = 1.0

#: Provenance stamped on every leg the apply path moves (design § 4).
PROVENANCE = "live_review_mandate"
#: The mandate the operator may grant (design § 4; NOT written by this module).
MANDATE_ID = "MD-LIVE-TIGHTEN-SL"

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "live_trade_review.yaml"

# ── DEFERRED, NOT REFUSED (ALPACA-LIVE-MECHANICS, 2026-11-06) ────────────────────────────────────────────
# A venue that cannot act NOW but will at its next session (Alpaca: us_equity closed -> AlpacaClient.close
# returns retCode 2 "exit deferred to next session (protective bracket left armed)") is DEFERRED. Before
# this, the apply mapped it to `refused` (exit 2) and every intake marked the item seen after one try, so a
# night-time close recommendation was silently dropped: pkg-58b6ef451e684836 (ml_entry SPY, alpaca_paper),
# dispatched 03:27Z under MD-LTR-PAPER-AUTO, exit 2, never retried, row left `recommended` with no applier.
# Now: executor result `deferred`, apply exit EXIT_DEFERRED, and each intake keeps the item pending and
# re-dispatches it every DEFERRED_RETRY_S until the venue answers (applied, or refused because the trade is
# already gone), up to DEFERRED_MAX_S (a long weekend + a holiday) after it was first seen. Not a gate.
X_DEFERRED = "deferred"
EXIT_DEFERRED = 4
DEFERRED_RETRY_S = 900
DEFERRED_MAX_S = 4 * 86400


def deferred_step(pending_entry: Optional[Mapping[str, Any]], first_seen: Any, now: Any) -> str:
    """What an intake does with an item whose last apply exited EXIT_DEFERRED: ``wait`` (not due yet),
    ``retry`` (due) or ``expired`` (deferred longer than DEFERRED_MAX_S since first seen). Pure."""
    if (now - first_seen).total_seconds() >= DEFERRED_MAX_S:
        return "expired"
    nxt = (pending_entry or {}).get("next_try_at")
    if nxt:
        from datetime import datetime
        try:
            if now < datetime.fromisoformat(str(nxt)):
                return "wait"
        except ValueError:
            pass
    return "retry"


def deferred_pending(first_seen: Any, now: Any, attempts: int, detail: Any = None) -> Dict[str, Any]:
    """The pending entry an intake stores for a deferred item (next try DEFERRED_RETRY_S from now)."""
    from datetime import timedelta
    return {"first_seen_at": first_seen.isoformat(), "attempts": int(attempts), "deferred": True,
            "next_try_at": (now + timedelta(seconds=DEFERRED_RETRY_S)).isoformat(), "detail": detail}

# Refusal reasons. Stable strings: tests, the dry-run CLI and the review row's
# ``account_reads.evidence`` all carry them.
R_NOT_TIGHTEN = "intent_not_tighten_sl"
R_BAD_INPUT = "bad_input"
R_COULD_NOT_LOOK = "could_not_look"
R_WRONG_SIDE = "wrong_side_of_mark"
R_LOOSENS = "would_loosen"
R_ALREADY = "already_at_or_tighter"
R_NOISE_FLOOR = "inside_noise_floor"
#: Idempotency, the ONLY duplicate guard (operator 2026-10-29, row REMOVE-PER-BAR-CAP, verbatim "What's the
#: point of having active management and then specifically limiting how active that management can be?"):
#: THIS review_id / directed record id already acted on THIS leg, so an identical recommendation never applies
#: twice. There is no per-bar or time-window cap on how many DIFFERENT actions a package may take.
R_DUPLICATE = "duplicate_review_id"
R_DRY = "account_mode_dry_run"
R_SHADOW = "strategy_execution_shadow"
R_NO_PATH = "no_amend_path"
R_APPLY_OFF = "apply_mode_off"
R_MANDATE = "mandate_precondition"
R_NO_ACTION_PATH = "no_action_path"          # + ":<action>" -- the account has no executor for it
R_NOT_TRADE_ACTION = "intent_not_a_trade_action"
R_TP_DOCTRINE = "tp_doctrine"                # + ":<why>" -- a leg would be left without a REAL TP
R_NOT_WIDER = "widen_sl_not_wider"
R_FRESH_ENTRY = "fresh_entry_check"          # + ":<the account's own reason>"
R_SIZE_CAP = "exceeds_fresh_entry_size"
#: Operator 2026-10-26, verbatim: "every trade always must have BOTH brackets ... Claude can move the
#: brackets, but nothing is supposed to remove brackets". + ":sl" | ":tp" -- the result would leave the
#: leg without that bracket. A close removes the POSITION, not its brackets, so it is exempt.
R_BRACKETS = "both_brackets_required"

#: What a tighten rests on (LTR-JUDGEMENT-APPLY, operator 2026-10-26, popup
#: verbatim "Claude's judgement applies (Recommended)": "Drop the n>=20 clause.
#: When the table is thin, Claude's call applies, logged as 'judgement' with a
#: confidence; the table is used when it's there."). ``table``: the LTR-0 cell
#: is ``measured`` and its EV bounds hold. ``judgement``: the cell is
#: ``insufficient_n`` and the reviewer's call applies, with a confidence in
#: [0, 1] and a reason, graded later against the realised outcome (LTR-5).
BASIS_TABLE = "table"
BASIS_JUDGEMENT = "judgement"
BASES = (BASIS_TABLE, BASIS_JUDGEMENT)
#: Operator Q1 apply bound: a table-backed tighten may cost at most 0.25 R of EV.
TABLE_EV_BOUND_R = -0.25


@dataclass(frozen=True)
class LiveReviewIntent:
    """One review's ask for one order package. Package-level by construction:
    it names no account, no size and no risk budget."""

    order_package_id: str
    action: str                      # tighten_sl | flag | no_action
    direction: str                   # long | short (the package's)
    review_id: str
    new_sl: Optional[float] = None
    packet_sha: Optional[str] = None
    evidence_path: Optional[str] = None
    expected_cost_r: Optional[float] = None   # ev_delta_r from the priced table (negative = a cost)
    mark: Optional[float] = None              # the price the noise floor is measured from
    atr: Optional[float] = None               # the leg's ATR (price units)
    bar_ts: Optional[str] = None              # the closed bar this intent was made on
    min_buffer_atr: float = DEFAULT_MIN_BUFFER_ATR
    mandate: Optional[str] = None
    basis: Optional[str] = None               # table | judgement (BASES); None = not stated
    confidence: Optional[float] = None        # judgement basis: the reviewer's confidence in [0, 1]
    reason: Optional[str] = None              # judgement basis: why, in one line
    mechanics_verdict: Optional[str] = None   # the review row's mechanics.verdict
    worst_case_delta_r: Optional[float] = None  # table basis: tighten worst - hold worst
    # -- LTR-ALL-ACTIONS: the trade action's own target (package-level; never an account's size) --
    new_tp: Optional[float] = None            # move_tp: the new take-profit price
    size_fraction: Optional[float] = None     # partial_close: fraction to close; add_entry: fraction to add
    size_multiplier: Optional[float] = None   # change_size: new size / open size
    # -- TRADE-ACTION-FAST-PATH: an operator/manager-DIRECTED action (src/runtime/directed_actions.py) --
    directed_by: Optional[str] = None         # set = directed: authority is operator_quote, not a mandate
    operator_quote: Optional[str] = None      # the operator's words, verbatim (refused without them)
    target_account_id: Optional[str] = None   # scope: only this account's legs (None = every account)
    target_trade_id: Optional[str] = None     # scope: only this trade / prop ticket (needs target_account_id)
    # -- LTR-MECHANICS-ROW-BLOCKS-DECISION (operator 2026-11-16): the accounts whose mechanics MATCH. None = every
    #    account carrying the package. Set = only those accounts' legs are acted on; the others are skipped and flagged
    #    by the caller, and the SHARED package stop is never moved by a scoped apply.
    account_scope: Optional[Tuple[str, ...]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AmendAccountView:
    """One account's leg of the package, as read now. ``None`` = we could not
    look (never a fabricated 0)."""

    account_id: str
    account_class: Optional[str] = None   # bybit | prop_vm | phone | alpaca | other
    strategy_execution: str = "live"      # config/strategies.yaml::execution for this leg
    leg_sl: Optional[float] = None        # the leg's current stop (journal / ticket)
    venue_sl: Optional[float] = None      # the resting stop at the venue, when read
    #: every review_id / directed record id that already acted on THIS leg (idempotency; never a count cap)
    applied_review_ids: Tuple[str, ...] = ()
    extra: Dict[str, Any] = field(default_factory=dict)
    # -- LTR-ALL-ACTIONS: account-owned facts for decide_action. None = could not look, never 0. --
    entry: Optional[float] = None         # the leg's entry price
    leg_tp: Optional[float] = None        # the leg's current take-profit
    position_size: Optional[float] = None  # the leg's open size
    #: The account's OWN fresh-entry check at the stop the action would leave in force (RiskManager
    #: .fresh_entry_check): True = it would open, False = it refuses (``fresh_reason``), None = we
    #: could not look. ``max_qty`` = the size a fresh entry there would be given (None = could not look).
    fresh_ok: Optional[bool] = None
    fresh_reason: Optional[str] = None
    max_qty: Optional[float] = None


@dataclass(frozen=True)
class AmendVerdict:
    account_id: str
    verdict: str                 # approve | clip | refuse | could_not_look
    level: Optional[float]       # the level this account may apply (None unless approve/clip)
    reason: str
    qty: Optional[float] = None  # LTR-ALL-ACTIONS: size to close (close/reduce) or to add (add) on THIS leg

    @property
    def ok(self) -> bool:
        return self.verdict in (V_APPROVE, V_CLIP)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def is_looser(direction: str, new_sl: float, current: float, tol: float = 1e-9) -> bool:
    """True when ``new_sl`` moves the stop AWAY from price relative to ``current``."""
    return new_sl > current + tol if direction == "short" else new_sl < current - tol


def is_tighter(direction: str, new_sl: float, current: float, tol: float = 1e-9) -> bool:
    return new_sl < current - tol if direction == "short" else new_sl > current + tol


def is_duplicate(intent: "LiveReviewIntent", view: AmendAccountView) -> bool:
    """True when THIS intent's review_id (or directed record id) already acted on THIS leg. Pure. The one
    duplicate guard: two DIFFERENT reviews in one bar both pass (row REMOVE-PER-BAR-CAP)."""
    rid = str(intent.review_id or "").strip()
    return bool(rid) and rid in {str(x) for x in (view.applied_review_ids or ())}


def floor_level(direction: str, mark: float, atr: float, buffer_atr: float) -> float:
    """The tightest stop the noise floor allows: ``buffer_atr`` x ATR beyond the mark."""
    d = buffer_atr * atr
    return mark + d if direction == "short" else mark - d


def decide_amend(intent: LiveReviewIntent, view: AmendAccountView, *,
                 dry_run: bool,
                 account_min_buffer_atr: Optional[float] = None) -> AmendVerdict:
    """The per-account decision. Pure. The noise floor is the LARGER of the
    intent's and the account's own ``min_buffer_atr`` (an account may only be
    stricter).

    The daily-DD switch does NOT refuse a tighten (manager decision
    2026-10-25, desk design § 3.0): a tighten only reduces risk, and the
    operator's switch refuses NEW ENTRIES while keeping open positions
    protected -- ``RiskManager.evaluate(..., opening=False)`` semantics."""
    aid = view.account_id

    def refuse(reason: str) -> AmendVerdict:
        return AmendVerdict(aid, V_REFUSE, None, reason)

    def could_not_look(reason: str) -> AmendVerdict:
        return AmendVerdict(aid, V_COULD_NOT_LOOK, None, reason)

    if intent.action != "tighten_sl":
        return refuse(R_NOT_TIGHTEN)
    direction = str(intent.direction or "").lower()
    new_sl = _f(intent.new_sl)
    if direction not in ("long", "short"):
        return refuse(R_BAD_INPUT)
    if new_sl is None:
        # A probe carries no level; it is derived from mark + ATR. When those
        # reads failed there is no level BECAUSE we could not look -- that is
        # could_not_look (retried), not bad_input. An explicit level that did
        # not parse is genuinely malformed.
        missing = [n for n, v in (("mark", _f(intent.mark)), ("atr", _f(intent.atr))) if v is None]
        if intent.new_sl is None and missing:
            return could_not_look(f"{R_COULD_NOT_LOOK}:{','.join(missing)}")
        return refuse(R_BAD_INPUT)
    # The strategy's own execution gate: a shadow leg sends no live order, so
    # the review takes no action on it either.
    if str(view.strategy_execution or "live").lower() == "shadow":
        return refuse(R_SHADOW)
    if dry_run:
        return refuse(R_DRY)
    mark, atr, cur = _f(intent.mark), _f(intent.atr), _f(view.leg_sl)
    if mark is None or atr is None or cur is None:
        missing = [n for n, v in (("mark", mark), ("atr", atr), ("leg_sl", cur)) if v is None]
        return could_not_look(f"{R_COULD_NOT_LOOK}:{','.join(missing)}")
    if is_duplicate(intent, view):
        return refuse(R_DUPLICATE)
    # A short's stop at/below the mark (a long's at/above) fires at once.
    if (direction == "short" and new_sl <= mark) or (direction == "long" and new_sl >= mark):
        return refuse(R_WRONG_SIDE)
    # Tighten only, against the leg's journal stop AND the resting venue stop.
    refs = [cur] + ([_f(view.venue_sl)] if _f(view.venue_sl) is not None else [])
    for ref in refs:
        if is_looser(direction, new_sl, ref):
            return refuse(R_LOOSENS)
    if not all(is_tighter(direction, new_sl, ref) for ref in refs):
        return refuse(R_ALREADY)
    buf = max(float(intent.min_buffer_atr or 0.0), float(account_min_buffer_atr or 0.0))
    floor = floor_level(direction, mark, atr, buf)
    inside = new_sl < floor if direction == "short" else new_sl > floor
    if not inside:
        return AmendVerdict(aid, V_APPROVE, new_sl, "within_bounds")
    # Clip back to the noise floor when that is still a real tighten for THIS
    # account; otherwise there is nothing this account may do.
    if all(is_tighter(direction, floor, ref) for ref in refs):
        return AmendVerdict(aid, V_CLIP, floor,
                            f"clipped_to_noise_floor:{buf:g}xATR")
    return refuse(R_NOISE_FLOOR)


def size_delta(intent: LiveReviewIntent) -> Optional[float]:
    """The package-level size change as a fraction of the open size: < 0 reduces, > 0 adds. Pure.
    None = the intent carries no valid size target."""
    a = intent.action
    if a == "close":
        return -1.0
    if a == "partial_close":
        f = _f(intent.size_fraction)
        return -f if f is not None and f < 1.0 else None
    if a == "add_entry":
        f = _f(intent.size_fraction)
        return f
    if a == "change_size":
        m = _f(intent.size_multiplier)
        return (m - 1.0) if m is not None and abs(m - 1.0) > 1e-12 else None
    return 0.0


def decide_action(intent: LiveReviewIntent, view: AmendAccountView, *, dry_run: bool) -> AmendVerdict:
    """The per-account decision for a TRADE ACTION (LTR-ALL-ACTIONS). Pure.

    Common: the strategy's ``execution: shadow`` and the account mode refuse; a review_id that already
    acted on this leg refuses (idempotency; no per-bar cap). Per action:

    * ``close`` / a reduce (``partial_close``, ``change_size`` < 1): reduces risk, so the daily-DD
      switch never refuses it (``evaluate(..., opening=False)`` semantics). ``qty`` = the size to close;
      a reduce needs the leg's open size (else could_not_look).
    * ``move_tp``: a REAL take-profit stays (TP doctrine): beyond the mark, on the profit side of the
      entry, and not the sentinel (``TP_SENTINEL_R`` R from entry). Either direction.
    * ``widen_sl`` / an add (``add_entry``, ``change_size`` > 1): ADDS risk, so it passes the SAME check a
      fresh entry would -- the account's own ``fresh_entry_check`` (account live, daily-DD switch, gross
      exposure cap) at the stop that will be in force, and the total size may not exceed the size that
      fresh entry would be given (``max_qty``). The leg must also already carry a real TP.

    Never writes anything; a refusal is for this action on this account only."""
    aid = view.account_id

    def refuse(reason: str) -> AmendVerdict:
        return AmendVerdict(aid, V_REFUSE, None, reason)

    def cnl(*names: str) -> AmendVerdict:
        return AmendVerdict(aid, V_COULD_NOT_LOOK, None, f"{R_COULD_NOT_LOOK}:{','.join(names)}")

    a = intent.action
    if a not in TRADE_ACTIONS:
        return refuse(R_NOT_TRADE_ACTION)
    direction = str(intent.direction or "").lower()
    if direction not in ("long", "short"):
        return refuse(R_BAD_INPUT)
    if str(view.strategy_execution or "live").lower() == "shadow":
        return refuse(R_SHADOW)
    if dry_run:
        return refuse(R_DRY)
    if is_duplicate(intent, view):
        return refuse(R_DUPLICATE)
    long_ = direction == "long"
    mark, entry, leg_sl, leg_tp = _f(intent.mark), _f(view.entry), _f(view.leg_sl), _f(view.leg_tp)
    pos = _f(view.position_size)

    if a == "move_tp":
        tp = _f(intent.new_tp)
        if tp is None:
            return refuse(R_BAD_INPUT)
        if leg_sl is None:
            return refuse(f"{R_BRACKETS}:sl")
        missing = [n for n, v in (("mark", mark), ("entry", entry)) if v is None]
        if missing:
            return cnl(*missing)
        if (tp <= mark) if long_ else (tp >= mark):
            return refuse(f"{R_TP_DOCTRINE}:tp_through_mark")
        if (tp <= entry) if long_ else (tp >= entry):
            return refuse(f"{R_TP_DOCTRINE}:tp_not_beyond_entry")
        risk = abs(entry - leg_sl)
        if risk > 0 and abs(tp - entry) / risk >= TP_SENTINEL_R:
            return refuse(f"{R_TP_DOCTRINE}:sentinel")
        if leg_tp is not None and abs(tp - leg_tp) <= max(abs(tp) * 1e-9, 1e-12):
            return refuse(R_ALREADY)
        return AmendVerdict(aid, V_APPROVE, tp, "within_bounds")

    delta = size_delta(intent)
    if a != "close":
        # both brackets must survive the action (operator 2026-10-26): the stop and the TP in force after it
        after_sl = _f(intent.new_sl) if a == "widen_sl" else leg_sl
        if after_sl is None and a != "widen_sl":
            return refuse(f"{R_BRACKETS}:sl")
        if leg_tp is None:
            return refuse(f"{R_BRACKETS}:tp")
    if a == "widen_sl":
        new_sl = _f(intent.new_sl)
        if new_sl is None:
            return refuse(R_BAD_INPUT)
        if mark is None or leg_sl is None:
            return cnl(*[n for n, v in (("mark", mark), ("leg_sl", leg_sl)) if v is None])
        if (new_sl >= mark) if long_ else (new_sl <= mark):
            return refuse(R_WRONG_SIDE)
        if not is_looser(direction, new_sl, leg_sl):
            return refuse(R_NOT_WIDER)
    elif delta is None:
        return refuse(R_BAD_INPUT)
    elif delta < 0:                                   # close / reduce: never refused for risk
        if a == "close":
            return AmendVerdict(aid, V_APPROVE, None, "within_bounds", qty=pos)
        if pos is None:
            return cnl("position_size")
        return AmendVerdict(aid, V_APPROVE, None, "within_bounds", qty=pos * -delta)

    # -- adds risk: widen_sl, add_entry, change_size > 1 -----------------------------------------
    if view.fresh_ok is None:
        return cnl(f"fresh_entry_check:{view.fresh_reason or 'unread'}")
    if view.fresh_ok is False:
        return refuse(f"{R_FRESH_ENTRY}:{view.fresh_reason or 'refused'}")
    cap = _f(view.max_qty)
    if pos is None or cap is None:
        return cnl(*[n for n, v in (("position_size", pos), ("max_qty", cap)) if v is None])
    add = 0.0 if a == "widen_sl" else pos * delta
    if pos + add > cap * (1 + 1e-9):
        return refuse(f"{R_SIZE_CAP}:{pos + add:g}>{cap:g}")
    if a == "widen_sl":
        return AmendVerdict(aid, V_APPROVE, _f(intent.new_sl), "within_bounds")
    return AmendVerdict(aid, V_APPROVE, None, "within_bounds", qty=add)


def trade_action_precondition(intent: LiveReviewIntent) -> Optional[str]:
    """``MD-TRADE-DESK``' package-level clauses. Pure. None when they hold.

    mechanics ``match``; a stated reason; ``basis: judgement`` with a confidence in [0, 1] or ``basis:
    table`` with an EV (``expected_cost_r``); and the action's own target."""
    def bad(clause: str) -> str:
        return f"{R_MANDATE}:{clause}"

    a = intent.action
    if a not in TRADE_ACTIONS:
        return bad("action_not_a_trade_action")
    if str(intent.mechanics_verdict or "").lower() != "match":
        return bad(f"mechanics_{intent.mechanics_verdict or 'unstated'}")
    if not str(intent.reason or "").strip():
        return bad("reason_missing")
    basis = str(intent.basis or "").lower()
    if basis == BASIS_JUDGEMENT:
        c = intent.confidence
        if not isinstance(c, (int, float)) or isinstance(c, bool) or not math.isfinite(c) or not 0.0 <= c <= 1.0:
            return bad("judgement_confidence_missing")
    elif basis == BASIS_TABLE:
        ev = intent.expected_cost_r
        if not isinstance(ev, (int, float)) or isinstance(ev, bool) or not math.isfinite(ev):
            return bad("table_ev_missing")
    else:
        return bad("basis_unstated")
    if a == "move_tp" and _f(intent.new_tp) is None:
        return bad("target_missing:new_tp")
    if a == "widen_sl" and _f(intent.new_sl) is None:
        return bad("target_missing:new_sl")
    if a in ("partial_close", "change_size", "add_entry") and size_delta(intent) is None:
        return bad("target_missing:size")
    return None


def mandate_precondition(intent: LiveReviewIntent) -> Optional[str]:
    """The package-level clauses of ``MD-LIVE-TIGHTEN-SL`` that no account's
    risk manager can see. Pure. Returns None when they hold, else a refusal
    reason ``mandate_precondition:<clause>``. Checked only before an EXECUTE;
    the per-account guardrails (tighten-only, noise floor, idempotency per
    review_id, could_not_look) stay in :func:`decide_amend`, unchanged.

    * ``mechanics_verdict`` must be ``match`` -- no exit judgment on a broken trade;
    * ``basis: table`` -- ``expected_cost_r`` >= -0.25 R and ``worst_case_delta_r`` > 0;
    * ``basis: judgement`` -- a confidence in [0, 1] and a stated reason
      (the n >= 20 clause was dropped by the operator on 2026-10-26)."""
    def bad(clause: str) -> str:
        return f"{R_MANDATE}:{clause}"

    if intent.action != "tighten_sl":
        return bad("action_not_tighten_sl")
    if str(intent.mechanics_verdict or "").lower() != "match":
        return bad(f"mechanics_{intent.mechanics_verdict or 'unstated'}")
    basis = str(intent.basis or "").lower()
    if basis == BASIS_TABLE:
        ev, worst = intent.expected_cost_r, intent.worst_case_delta_r
        if not isinstance(ev, (int, float)) or not math.isfinite(ev) or ev < TABLE_EV_BOUND_R:
            return bad("table_ev_outside_bound")
        if not isinstance(worst, (int, float)) or not math.isfinite(worst) or worst <= 0:
            return bad("table_worst_case_not_improved")
        return None
    if basis == BASIS_JUDGEMENT:
        c = intent.confidence
        if not isinstance(c, (int, float)) or isinstance(c, bool) or not math.isfinite(c) or not 0.0 <= c <= 1.0:
            return bad("judgement_confidence_missing")
        if not str(intent.reason or "").strip():
            return bad("judgement_reason_missing")
        return None
    return bad("basis_unstated")


# -- config -------------------------------------------------------------------

def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """``config/live_trade_review.yaml``; an absent or unreadable file reads as
    the defaults (``recommend``), never as ``apply``."""
    import yaml

    p = Path(path) if path else CONFIG_PATH
    try:
        raw = yaml.safe_load(p.read_text()) or {}
    except (OSError, ValueError):
        raw = {}
    return raw if isinstance(raw, dict) else {}


def apply_mode_for(account_id: str, cfg: Optional[Mapping[str, Any]] = None) -> str:
    """The effective ``apply_mode`` for one account: the per-account override
    if declared, else the global one, else ``recommend``. An unknown spelling
    reads as ``recommend`` (the safe middle: compute, never apply)."""
    cfg = cfg if cfg is not None else load_config()
    over = ((cfg.get("accounts") or {}).get(account_id) or {}) if isinstance(cfg.get("accounts"), Mapping) else {}
    mode = over.get("apply_mode") if isinstance(over, Mapping) and over.get("apply_mode") else cfg.get("apply_mode")
    mode = str(mode or DEFAULT_APPLY_MODE).strip().lower()
    return mode if mode in APPLY_MODES else DEFAULT_APPLY_MODE


def _f_nonneg(v: Any) -> Optional[float]:
    """Like :func:`_f` but ZERO is a value (``min_buffer_atr: 0`` = no floor); negative, non-finite, a bool (``false`` must not
    read as 0 = no floor) or unparsable is None."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x >= 0 else None


def min_buffer_atr_from(cfg: Optional[Mapping[str, Any]] = None) -> float:
    """The noise floor in ATRs. ``0`` means NO floor (operator 2026-12-03: "there definitely shouldn't be any restrictions on how
    much tightening a review lane can do if it thinks that that's the right call"); an absent or invalid value is the default.
    Before LTR-MIN-BUFFER-ZERO-MEANS-NONE a 0 silently read as the 1.0 default (``_f`` rejects x <= 0)."""
    cfg = cfg if cfg is not None else load_config()
    v = _f_nonneg(cfg.get("min_buffer_atr"))
    return v if v is not None else DEFAULT_MIN_BUFFER_ATR


# -- per-leg floor (respected by the order monitor and the prop trail) --------

#: ``prop_tickets.meta`` key: a TP the system asked this VM-prop ticket to rest at (PROP-BRACKET-APPLY).
TP_TARGET_KEY = "tp_target"


def tp_target_from(meta: Any) -> Optional[float]:
    """The pinned TP level on a prop ticket's ``meta.tp_target``; None when absent or unreadable (never 0)."""
    import json

    m = meta
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except (TypeError, ValueError):
            return None
    if not isinstance(m, Mapping):
        return None
    t = m.get(TP_TARGET_KEY)
    return _f(t.get("level")) if isinstance(t, Mapping) else _f(t)


def sl_floor_from(notes_or_meta: Any) -> Optional[float]:
    """The ``sl_floor`` level a leg carries in ``trades.notes`` or a prop
    ticket's ``meta``; None when absent or unreadable."""
    import json

    m = notes_or_meta
    if isinstance(m, str):
        try:
            m = json.loads(m)
        except (TypeError, ValueError):
            return None
    if not isinstance(m, Mapping):
        return None
    fl = m.get("sl_floor")
    if isinstance(fl, Mapping):
        return _f(fl.get("level"))
    return _f(fl)


def floor_blocks(direction: Any, candidate_sl: Any, floor: Optional[float]) -> bool:
    """True when ``candidate_sl`` would LOOSEN a leg past its ``sl_floor``."""
    c, fl = _f(candidate_sl), _f(floor)
    d = str(direction or "").lower()
    if c is None or fl is None or d not in ("long", "short"):
        return False
    return is_looser(d, c, fl)


def account_read(verdict: AmendVerdict, *, applied: Optional[bool] = None) -> str:
    """Map a verdict onto the review row's ``account_reads.read`` vocabulary
    (``comms/schema/live_review.schema.json``)."""
    if verdict.verdict in (V_APPROVE, V_CLIP):
        return "would_apply"
    if verdict.verdict == V_COULD_NOT_LOOK:
        return "unknown"
    if verdict.reason in (R_SHADOW, R_ALREADY, R_NOT_TIGHTEN, R_NO_PATH, R_APPLY_OFF, R_NOT_TRADE_ACTION) \
            or str(verdict.reason).startswith(R_NO_ACTION_PATH):
        return "no_action"
    return "refused_by_account_risk"
