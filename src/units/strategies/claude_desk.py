"""claude_desk — the Claude trading desk's own leg (DESK-17, design § 3.7).

The desk does not have an order path. It proposes; this leg turns each ACCEPTED proposal into ONE
order package that flows through the same ``intent multiplexer -> Coordinator.multi_account_execute``
path as every other leg, so the account's ``mode:``, the leg's ``execution:``, roster membership and
each account's own ``RiskManager`` decide what happens, exactly as for any leg.

Where proposals come from
-------------------------
``scripts/ops/desk_intake.py`` (DESK-4) validates every desk decision row and appends one line per
accepted ``propose_entry`` to ``runtime_logs/desk/accepted_proposals.jsonl``:
``{at, decision_id, intent_id, packet_id, packet_sha, ref, proposal}``. It only does so once
``MD-TRADE-DESK.functions.entry_generation.blocked_until`` is cleared AND this leg is in
``config/strategies.yaml`` — today the mandate field blocks, so the queue is empty and this leg
emits nothing.

What this module decides (pure; the builder in ``strategy_signal_builders`` does the I/O)
---------------------------------------------------------------------------------------
* **Both brackets, always.** A proposal without a finite stop level AND a finite TP level is
  refused ``both_brackets_required`` (operator 2026-10-26). The geometry must be coherent
  (long: stop < entry < tp; short: tp < entry < stop) or it is refused ``bracket_geometry``.
* **The bracket is the proposal's.** entry / sl / tp are the proposal's levels, never re-derived
  from a class default, so the TP is the desk's own prediction (``tp.basis`` + ``tp.p_hit``).
* **No size.** The proposal carries none and the package carries none; each account's
  ``RiskManager`` sizes it. ``confidence`` is the leg's declared ``confidence`` (default 0.5); the
  RiskManager's confidence scalar can only size DOWN from the account basis.
* **One package per proposal.** A proposal whose ``decision_id`` already sits on a ``claude_desk``
  order package is consumed. Consumption is read from the journal, not from a side file, so a
  proposal debounced, regime-dropped or out-voted before a package was minted is retried on later
  bars until it expires.
* **Expiry.** A proposal not consumed within ``entry.good_till_bars`` bars of its timeframe from
  acceptance is ``expired_unfilled`` — an outcome, not an error.
* **Entry type.** Only ``market`` today. A ``limit`` / ``stop`` entry is refused
  ``entry_type_unsupported`` and recorded (the multiplexer path places at the signal price; a
  resting-entry adapter is follow-up work, filed on row DESK-17).

* **Max hold.** A proposal's OPTIONAL ``max_hold_min`` (no upper cap since DESK-HANDOFF-PROTOCOL, operator
  2026-10-30: the cap lifts because every later wake owns the position through the hand-off record; it was
  required and <= 60 on a live row 2026-10-27..10-31) rides in the package meta; ``monitor()`` closes the
  trade at market once that many minutes have passed since the package opened (reason ``max_hold``).

Otherwise ``monitor()`` returns ``None``: the venue bracket is the plan, and the desk's in-trade decisions
(``tp_revise`` / ``tighten_sl`` / ``close`` / ``partial_close``) reach a desk trade through the
per-account amend path (``scripts/ops/live_review_apply.py``, dispatched by desk intake), not
through this module.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)
_WAIT_WARNED = False   # note_limit_wait logs a failure once per process, not once per tick

NAME = "claude_desk"
SIGNAL_LOGIC = "desk"
ROOT = Path(__file__).resolve().parents[3]

PROBE_CONFIDENCE = 0.05  # DESK-18E mechanics probe: asks for the lowest confidence scalar. NOT a minimum size: RiskManager._confidence_scalar returns 1.0 when
                         # `confidence_sizing` is off (bybit_1 today) and never goes below `confidence_floor` (0.5) otherwise. Measured 2026-10-27.
R_BRACKETS = "both_brackets_required"
R_GEOMETRY = "bracket_geometry"
R_SIDE = "side_invalid"
R_ENTRY_TYPE = "entry_type_unsupported"
R_SYMBOL = "symbol_missing"
R_EXPIRED = "expired_unfilled"
#: DESK-MACRO v2 (b1, manager 26a 2026-11-26): a ``limit`` entry is HELD BY THE LEG -- the proposal waits in the queue until a
#: tick's price reaches the limit (long: price <= level; short: price >= level) while still inside the bracket, then the
#: package goes out as today's market bracket with the proposal's own stop and TP. Not touched by ``good_till_bars`` ->
#: ``expired_unfilled`` (the existing outcome). The venue sees a market order, so every venue path is unchanged; the fill vs
#: the limit level is recorded on the package (``limit_level`` / ``touch_price``).
ENTRY_TYPES = ("market", "limit")
R_LIMIT_WAIT = "limit_waiting"

_TF = re.compile(r"^\s*(\d+)\s*([mhdw])\s*$", re.I)
_TF_S = {"m": 60, "h": 3600, "d": 86400, "w": 604800}


def queue_path() -> Path:
    """Where desk intake appends accepted proposals (``desk_intake.log_dir()``)."""
    return ROOT / "runtime_logs" / "desk" / "accepted_proposals.jsonl"


def ledger_path() -> Path:
    """This leg's own outcome record: one line per (decision_id, outcome)."""
    return ROOT / "runtime_logs" / "desk" / "desk_leg.jsonl"


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def norm_symbol(s: Any) -> str:
    return str(s or "").upper().replace("/", "").strip()


def timeframe_seconds(tf: Any) -> Optional[int]:
    m = _TF.match(str(tf or ""))
    return int(m.group(1)) * _TF_S[m.group(2).lower()] if m else None


def proposal_problem(proposal: Any) -> Optional[str]:
    """None when the proposal can become a package; else the named refusal. Pure."""
    p = proposal if isinstance(proposal, dict) else {}
    stop = _num((p.get("stop") or {}).get("level")) if isinstance(p.get("stop"), dict) else None
    tp = _num((p.get("tp") or {}).get("level")) if isinstance(p.get("tp"), dict) else None
    missing = [k for k, v in (("stop", stop), ("tp", tp)) if v is None or v <= 0]
    if missing:
        return f"{R_BRACKETS}:missing_{'+'.join(missing)}"
    if not norm_symbol(p.get("symbol")):
        return R_SYMBOL
    side = p.get("side")
    if side not in ("long", "short"):
        return f"{R_SIDE}:{side}"
    entry = p.get("entry") if isinstance(p.get("entry"), dict) else {}
    etype = entry.get("type")
    if etype not in ENTRY_TYPES:
        return f"{R_ENTRY_TYPE}:{etype}"
    level = _num(entry.get("level"))
    if level is None or level <= 0:
        return f"{R_GEOMETRY}:entry_level_missing"
    ok = stop < level < tp if side == "long" else tp < level < stop
    if not ok:
        return f"{R_GEOMETRY}:{side} entry={level} stop={stop} tp={tp}"
    return None


def expires_at(row: Dict[str, Any]) -> Optional[datetime]:
    """Acceptance time + good_till_bars x timeframe. None when either is unreadable."""
    p = row.get("proposal") or {}
    at = _ts(row.get("at"))
    tf = timeframe_seconds(p.get("timeframe"))
    bars = (p.get("entry") or {}).get("good_till_bars") if isinstance(p.get("entry"), dict) else None
    if at is None or tf is None or not isinstance(bars, int) or isinstance(bars, bool) or bars < 1:
        return None
    return at + timedelta(seconds=tf * bars)


def order_package(cfg: dict, row: Dict[str, Any]) -> Dict[str, Any]:
    """One accepted-proposal row -> the ``{symbol, direction, entry, sl, tp, confidence, meta}``
    dict every unit returns. Raises ``ValueError`` (named) for a proposal that cannot trade."""
    p = row.get("proposal") if isinstance(row, dict) else None
    why = proposal_problem(p)
    if why:
        raise ValueError(why)
    conf = _num((cfg or {}).get("confidence"))
    conf = 0.5 if conf is None else max(0.0, min(1.0, conf))
    probe = bool(row.get("mechanics_probe"))
    if probe:  # DESK-18E: lowest confidence; sizing is the RiskManager's alone (see PROBE_CONFIDENCE: this does not reduce size on bybit_1)
        conf = min(conf, PROBE_CONFIDENCE)
    return {
        "symbol": norm_symbol(p["symbol"]),
        "direction": p["side"],
        "entry": float(p["entry"]["level"]),
        "sl": float(p["stop"]["level"]),
        "tp": float(p["tp"]["level"]),
        "confidence": conf,
        "meta": {
            "signal_logic": SIGNAL_LOGIC,
            "decision_id": row.get("decision_id"),
            "intent_id": row.get("intent_id"),
            "packet_id": row.get("packet_id"),
            "packet_sha": row.get("packet_sha"),
            "desk_ref": row.get("ref"),
            "accepted_at": row.get("at"),
            "timeframe": p.get("timeframe"),
            "horizon_bars": p.get("horizon_bars"),
            "good_till_bars": p["entry"].get("good_till_bars"),
            "stop_basis": p["stop"].get("basis"),
            "tp_basis": p["tp"].get("basis"),
            "tp_p_hit": p["tp"].get("p_hit"),
            "expected_r_net": p.get("expected_r_net"),
            "novelty": p.get("novelty"),
            "venue_class": p.get("venue_class"),
            "max_hold_min": p.get("max_hold_min"),
            "entry_type": p["entry"].get("type"),
            "limit_level": float(p["entry"]["level"]) if p["entry"].get("type") == "limit" else None,
            "source": row.get("source") or "desk",
            "mechanics_probe": probe,
            # peak-R / open-R telemetry reads these (position_telemetry.build_record); without them peak_state=no_risk
            "risk_per_unit": abs(float(p["entry"]["level"]) - float(p["stop"]["level"])),
            "entry_time": datetime.now(timezone.utc).isoformat(),
        },
    }


def tick_symbols(rows: Optional[List[Dict[str, Any]]] = None, now: Optional[datetime] = None) -> List[str]:
    """DESK-MACRO v2 (queue_scored): the symbols the tick must fetch for this leg -- every queued proposal still inside its
    good_till window, or inside good_till + max_hold_min (the leg's own max-hold close needs the symbol ticked). A row whose
    expiry cannot be read is kept for a day from acceptance (never silently dropped). Order kept, de-duplicated."""
    now = now or datetime.now(timezone.utc)
    out: List[str] = []
    for r in (read_queue() if rows is None else rows):
        sym = norm_symbol((r.get("proposal") or {}).get("symbol")) if isinstance(r, dict) else None
        if not sym or sym in out:
            continue
        exp = expires_at(r)
        if exp is None:
            at = _ts(r.get("at"))
            exp = at + timedelta(days=1) if at else None
        mh = (r.get("proposal") or {}).get("max_hold_min")
        if exp is not None and isinstance(mh, int) and not isinstance(mh, bool) and mh > 0:
            exp = exp + timedelta(minutes=mh)
        if exp is not None and now < exp:
            out.append(sym)
    return out


def limit_touch(pkg: Dict[str, Any], price: Optional[float], now: Optional[datetime] = None) -> Tuple[Optional[Dict[str, Any]], str]:
    """(package ready to send, "touched") or (None, why it still waits). Pure.

    A ``limit`` package goes out only when ``price`` has reached its limit AND is still strictly inside the proposal's
    bracket (stop < price < tp for a long; tp < price < stop for a short) -- a price through the stop or past the TP waits
    (it never enters a trade the bracket would close at once); ``good_till_bars`` ends it as ``expired_unfilled``. The sent
    package enters at ``price`` (a market order) with the proposal's own stop and TP; risk is re-measured from that price."""
    meta = pkg.get("meta") or {}
    if meta.get("entry_type") != "limit":
        return pkg, "market"
    px = _num(price)
    if px is None or px <= 0:
        return None, f"{R_LIMIT_WAIT}:price_could_not_look"
    lvl, sl, tp, d = _num(meta.get("limit_level")), float(pkg["sl"]), float(pkg["tp"]), pkg.get("direction")
    if lvl is None:
        return None, f"{R_LIMIT_WAIT}:limit_level_missing"
    reached = px <= lvl if d == "long" else px >= lvl
    if not reached:
        return None, f"{R_LIMIT_WAIT}:{d} limit {lvl} not reached (price {px})"
    inside = sl < px < tp if d == "long" else tp < px < sl
    if not inside:
        return None, f"{R_LIMIT_WAIT}:price {px} outside bracket stop={sl} tp={tp}"
    out = dict(pkg, entry=px, meta=dict(meta, touch_price=px, risk_per_unit=abs(px - sl),
                                        touched_at=(now or datetime.now(timezone.utc)).isoformat()))
    return out, "touched"


def waiting_path() -> Path:
    """MACRO-LIMIT-WAIT-VISIBILITY: the status file of limits waiting for their touch (served as diag log_file ``desk_limit_waiting``)."""
    return ROOT / "runtime_logs" / "desk" / "limit_waiting.json"


#: A waiting entry not refreshed for this long is dropped (its builder tick stopped: expired, consumed or the leg is off).
WAITING_STALE_S = 900


def note_limit_wait(pkg: Dict[str, Any], price: Optional[float], why: str, now: datetime, *, touched: bool = False,
                    path: Optional[Path] = None) -> bool:
    """Record one limit's waiting state (or clear it on touch). The status file maps decision_id -> {intent_id, symbol,
    direction, level, last_price (null = could not look), why, expires_at, checked_at}; stale entries drop. Atomic
    write; never raises, never changes a decision. Returns True when the file was written."""
    try:
        meta = pkg.get("meta") or {}
        did = meta.get("decision_id")
        if not did:
            return False
        wp = path or waiting_path()
        try:
            cur = json.loads(wp.read_text())
            ent = dict(cur.get("waiting") or {}) if isinstance(cur, dict) else {}
        except (FileNotFoundError, ValueError):
            ent = {}
        ent = {k: v for k, v in ent.items() if isinstance(v, dict) and _ts(v.get("checked_at"))
               and (now - _ts(v["checked_at"])).total_seconds() < WAITING_STALE_S}
        if touched:
            ent.pop(did, None)
        else:
            exp = expires_at({"at": meta.get("accepted_at"), "proposal": {
                "timeframe": meta.get("timeframe"), "entry": {"good_till_bars": meta.get("good_till_bars")}}})
            ent[did] = {"intent_id": meta.get("intent_id"), "symbol": pkg.get("symbol"), "direction": pkg.get("direction"),
                        "level": meta.get("limit_level"), "last_price": _num(price), "why": why,
                        "expires_at": exp.isoformat() if exp else None, "checked_at": now.isoformat()}
        wp.parent.mkdir(parents=True, exist_ok=True)
        tmp = wp.with_name(wp.name + ".tmp")
        tmp.write_text(json.dumps({"as_of": now.isoformat(), "waiting": ent}, separators=(",", ":"), sort_keys=True))
        tmp.replace(wp)
        return True
    except Exception as exc:  # noqa: BLE001  # allow-silent: status only; it must never raise into the order path (a naive checked_at, a garbage entry, an odd meta value)
        global _WAIT_WARNED
        if not _WAIT_WARNED:
            _WAIT_WARNED = True
            logger.warning("[claude_desk] limit-wait status not written (logged once): %s: %s", type(exc).__name__, str(exc)[:120])
        return False


#: The queue's two books (MACRO-REAL-MONEY-ROUTE): `paper` rows feed this leg (the demo floor); `real_money` rows feed
#: the alias leg claude_desk_macro and exist only for an operator-approved macro-brief trade. A row with no book is paper.
BOOKS = ("paper", "real_money")


def queue_book(row: Dict[str, Any]) -> str:
    b = row.get("book") if isinstance(row, dict) else None
    return b if b in BOOKS else "paper"


#: DESK-SCAN-REAL-MONEY (operator 2026-12-02 ~20:23Z, verbatim "Okay, so I'm gonna get the scan desk running live on real
#: money now"): this leg may now be rostered on real-money accounts. The macro brief's AUTOMATIC paper rows (source
#: ``desk_macro``, book ``paper``) feed this same leg, but macro real money goes only through the ``real_money`` book that
#: ``claude_desk_macro`` trades (operator approval, or since 2026-12-03 the MD-MACRO-BRIEF-ENTRY auto-release in
#: desk_intake, which keeps one position per symbol; row MACRO-DESK-AUTO-RELEASE). So a
#: macro paper row trades here only while EVERY account rostering this leg is a demo/paper account; otherwise it is
#: skipped, named, and still routed to the real-money book by desk_intake. Fail closed: unreadable => off.
MACRO_SOURCE = "desk_macro"
DEMO_CLASSES = ("paper", "soak")
R_MACRO_PAPER_OFF_FLOOR = "macro_paper_row_off_demo_floor"


def off_floor_accounts(accounts: Any, leg: str = NAME) -> Optional[List[str]]:
    """Accounts rostering ``leg`` that are NOT demo/paper (``demo: true`` or account_class paper/soak); None when the
    accounts mapping is unreadable. Accepts ``{account_id: cfg}`` or the file's ``{"accounts": {...}}``. Pure."""
    acc = accounts.get("accounts", accounts) if isinstance(accounts, dict) else None
    if not isinstance(acc, dict):
        return None
    return sorted(k for k, v in acc.items() if isinstance(v, dict) and leg in (v.get("strategies") or [])
                  and not (v.get("demo") is True or v.get("account_class") in DEMO_CLASSES))


def is_macro_paper_row(row: Dict[str, Any]) -> bool:
    return isinstance(row, dict) and row.get("source") == MACRO_SOURCE and queue_book(row) == "paper"


def read_queue(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Every parseable row of the accepted-proposals queue; a missing file is an empty queue."""
    q = path or queue_path()
    try:
        text = q.read_text()
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("decision_id"):
            out.append(r)
    return out


def consumed_decision_ids(packages: Iterable[Dict[str, Any]]) -> set:
    """decision_ids already carried by a claude_desk order package (journal ``meta`` JSON)."""
    out = set()
    for pkg in packages or []:
        meta = pkg.get("meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = None
        if isinstance(meta, dict) and meta.get("decision_id"):
            out.add(str(meta["decision_id"]))
    return out


def select(rows: List[Dict[str, Any]], *, symbol: str, consumed: set, now: datetime,
           cfg: Optional[dict] = None) -> Tuple[Optional[Dict[str, Any]], List[Tuple[Dict[str, Any], str]]]:
    """(package for this tick's symbol or None, [(row, terminal outcome)]). Pure.

    Oldest unconsumed, unexpired, valid proposal on ``symbol`` wins; the multiplexer debounce and the
    one-open-package-per-strategy-per-symbol gate keep a second one waiting for a later bar. Rows on
    other symbols are left for their own tick. A refused or expired row is reported once per call;
    the builder records it once (the ledger dedupes)."""
    sym = norm_symbol(symbol)
    chosen: Optional[Dict[str, Any]] = None
    terminal: List[Tuple[Dict[str, Any], str]] = []
    seen = set()
    for row in rows:
        did = str(row.get("decision_id"))
        if did in consumed or did in seen:
            continue
        seen.add(did)
        p = row.get("proposal") if isinstance(row.get("proposal"), dict) else {}
        if norm_symbol(p.get("symbol")) != sym:
            continue
        why = proposal_problem(p)
        if why:
            terminal.append((row, why))
            continue
        exp = expires_at(row)
        if exp is None or now >= exp:
            terminal.append((row, R_EXPIRED if exp is not None else f"{R_EXPIRED}:expiry_unreadable"))
            continue
        if chosen is None:
            chosen = order_package(cfg or {}, row)
    return chosen, terminal


def _ping_outcome(row: Dict[str, Any], outcome: str) -> None:
    """ONE operator ping for a proposal that ended without a package (refused or expired). Best-effort, never
    raises; called only for a ledger line that is new, so each (decision_id, outcome) pings once."""
    try:
        from src.runtime.execution_diagnostics import enqueue_execution_failure
        p = row.get("proposal") if isinstance(row.get("proposal"), dict) else {}
        enqueue_execution_failure(
            account="claude_desk leg", strategy=NAME, symbol=norm_symbol(p.get("symbol")) or "?",
            side={"long": "buy", "short": "sell"}.get(p.get("side"), "?"), qty=None,
            reason=f"desk proposal {row.get('decision_id')}: {outcome}")
    except Exception:  # noqa: BLE001 -- observability never blocks the leg
        pass


def record(outcomes: List[Tuple[Dict[str, Any], str]], *, now: datetime,
           path: Optional[Path] = None) -> int:
    """Append each (decision_id, outcome) to the leg ledger once, with one ping per new line. Returns lines
    written. Never raises."""
    if not outcomes:
        return 0
    lp = path or ledger_path()
    try:
        done = {(r.get("decision_id"), r.get("outcome")) for r in read_queue(lp)}
        lp.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with lp.open("a") as fh:
            for row, outcome in outcomes:
                key = (row.get("decision_id"), outcome)
                if key in done:
                    continue
                done.add(key)
                fh.write(json.dumps({"at": now.isoformat(), "decision_id": row.get("decision_id"),
                                     "intent_id": row.get("intent_id"), "outcome": outcome},
                                    separators=(",", ":")) + "\n")
                n += 1
                _ping_outcome(row, outcome)
        return n
    except OSError:
        return 0


R_MAX_HOLD = "max_hold"

#: On an account WITHOUT slice support (``alpaca_paper``, ``ib_paper``: the venue nets one position per symbol and a
#: desk max-hold ``close`` flattens the WHOLE symbol), the desk and a strategy leg never share a symbol's position: the
#: second to arrive is refused, per package, journalled with one of these reasons (DESK-PAPER-ACCOUNTS item 4).
R_DESK_HELD = "desk_symbol_held"
R_HELD_BY_DESK = "symbol_held_by_desk_leg"


#: Legs that never SHARE a symbol's net position on an account without slice support (enforced per package by
#: ``Coordinator.multi_account_execute``). ``ml_entry`` joined 2026-11-01 (row ALPACA-LIVE-ACTIVITY-ML, operator
#: "Paper now, v2 for live (Rec.)"): on alpaca_paper it enters only a flat symbol and other legs wait while it holds,
#: so a pooled-model entry never nets into a strategy leg's position (or its time-stop close flattens one).
#: Mirrored by scripts/ci/check_same_symbol_allocation.py::EXCLUSIVE_HOLD_LEGS (asserted equal there).
EXCLUSIVE_HOLD_LEGS = (NAME, "claude_desk_macro", "ml_entry")


def exclusive_hold_refusal(strategy: Any, current_signed_qty: Any, desk_holds_open: Any,
                           exclusive: str = NAME) -> Optional[str]:
    """The refusal reason for a package on a non-slice account rostering the exclusive leg ``exclusive``, else None.

    * an ``exclusive`` package while the account holds ANY position on the symbol (another leg's, a manual one, or
      its own) -> ``desk_symbol_held`` (``<leg>_symbol_held`` for a leg other than the desk): it enters only a flat
      symbol, so it never nets into a strategy's position and its max-hold close can never flatten one;
    * another leg's package while ``exclusive`` holds an open trade on the symbol -> ``symbol_held_by_desk_leg``
      (``symbol_held_by_<leg>_leg``): the strategy's next signal is evaluated fresh once that trade closes;
    * ``desk_holds_open is None`` (the journal could not be read) -> ``...:unreadable`` (fail closed: "could not
      look" is never read as flat). Pure."""
    held = R_DESK_HELD if exclusive == NAME else f"{exclusive}_symbol_held"
    held_by = R_HELD_BY_DESK if exclusive == NAME else f"symbol_held_by_{exclusive}_leg"
    if str(strategy or "") == exclusive:
        q = _num(current_signed_qty)
        return f"{held}:net_qty={q}" if q is None or q != 0 else None
    if desk_holds_open is None:
        return f"{held_by}:unreadable"
    return held_by if desk_holds_open else None


def max_hold_verdict(open_pkg: Any, now: datetime) -> Optional[Dict[str, Any]]:
    """``{"action": "close", "reason": "max_hold"}`` once ``meta.max_hold_min`` minutes have passed since the
    package opened; None otherwise (no max hold, or an unreadable open time -- the bracket still holds). Pure."""
    pkg = open_pkg if isinstance(open_pkg, dict) else {}
    meta = pkg.get("meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = None
    meta = meta if isinstance(meta, dict) else {}
    mh = meta.get("max_hold_min")
    if not isinstance(mh, int) or isinstance(mh, bool) or mh < 1:
        return None
    # LTR-FUNCTION-CORRECTNESS-AUDIT (2026-11-26): the LATEST of entry_time and created_at. ml_entry (which reuses this
    # verdict) stamps entry_time = the decision bar's OPEN, so its 24h time stop fired ~1 bar before the horizon the
    # model was scored on (from the bar close / fill). For the desk entry_time is ~created_at: unchanged.
    _cands = [t for t in (_ts(meta.get("entry_time")), _ts(pkg.get("created_at"))) if t is not None]
    opened = max(_cands) if _cands else None
    if opened is None or now - opened < timedelta(minutes=mh):
        return None
    return {"action": "close", "reason": R_MAX_HOLD}


def monitor(cfg, candles_df, open_pkg):  # noqa: ARG001 -- canonical signature
    """Only the max-hold time stop: the proposal's venue bracket is the plan, and the desk's own
    in-trade/exit decisions reach the trade through the per-account amend path (desk intake ->
    live_review_apply), never through a monitor verdict."""
    return max_hold_verdict(open_pkg, datetime.now(timezone.utc))
