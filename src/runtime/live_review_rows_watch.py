"""Live review ROWS WATCHER, VM side (LTR C1): a new rows-branch row -> the apply, no human hop.

Operator, 2026-10-26 ~11:40Z popup: "VM applies from rows branch". A reviewer
pushes its row to ``live-review/rows`` (skill Step 6.3 / REVIEWER-BRIEF.md);
this loop, inside the live trader, notices it and runs
``scripts/ops/live_review_dispatch.py --review-id <id> --ref <tip> --apply``
itself. That replaces the manager filing the ``live-review-apply``
system-action, which stays as the manual fallback.

NOTHING about the apply changes. The dispatcher still re-checks every mandate
clause on the row at the pinned commit, refuses a duplicate review_id through
``runtime_logs/live_review/dispatch_state.json``, and hands over to
``live_review_apply.py``, where each account decides through its own
``RiskManager.approve_amend`` and the venue is read back. This file only
decides WHEN to call it: once per new ``review_id`` whose recommendation is
(LTR-ALL-ACTIONS, mandate ``MD-TRADE-DESK``, 2026-10-26) one of the trade actions -- close, partial_close, move_tp, widen_sl, change_size,
add_entry -- on a dispatchable route, on ANY account class, paper included
(operator 2026-10-26: "All accounts now", "Real-money, prop and paper at once").
``hold``, ``operator_ask`` / ``none`` routes and ``flag_mechanics`` are logged
``not_dispatchable`` and never sent, so they cannot trip the dispatcher's
refusal ping. A class in ``rows_lib.ADVICE_ONLY_ACTIONS`` is ADVICE ONLY: on any route it is
logged ``advice_only`` and never sent (tighten_sl: operator 2026-10-28 ~20:35Z, "Advice-only
tightens (Recommended)"; every in-trade class: operator 2026-10-28 ~21:07Z, "Advice-only until
tested"). A class graduates by leaving that tuple, citing its passed test. ONE exception, per package:
an active ``kind: ltr_auto_apply`` entry in config/mandates.yaml that scopes the row's
order_package_id and action (``src/runtime/ltr_auto_mandate.py``; MD-LTR-ADA-AUTO, operator
2026-10-29 "VM applies it directly") makes that row a candidate; the receipt carries
``auto_mandate``, and the apply enforces that entry's bounds.

Cadence: ``ensure_started()`` (called from ``record_position_telemetry``,
which only runs while packages are open) starts ONE daemon thread, once, in
the live trader only. It fetches the rows branch into
``refs/live-review/live-review/rows`` (the dispatcher's own namespace; the
working tree, ``origin/*`` and ict-git-sync are untouched) every
``POLL_S`` seconds. It never touches the exit loop.

Rows (LTR-ROWS-SWAP-TRUNCATION, 2026-10-27): a reviewer creates ONE file,
``comms/live_review/rows/<review_id>.json``; the legacy ``reviews.jsonl`` is still read, so
nothing already written is lost (``src/runtime/live_review_rows.py``). A tip on which a
review_id this watcher already saw is gone, or on which the row count fell below the last
accepted tip's, is REFUSED: nothing is dispatched from it, ``fetch_state`` reads
``refused_shrunk``, ONE alert goes out per incident, and the next pass looks again (the fix
is to restore the file on the branch). No halting: the loop keeps polling.

First start: every review_id already on the branch is SEEDED as seen and never
dispatched, so a restart cannot replay old decisions. A dispatch that could not
look (exit 3) is retried on later passes for ``RETRY_WINDOW_S``; past that the
decision is stale and is logged ``expired``. A dispatch the VENUE deferred (exit 4,
``live_review_intent.EXIT_DEFERRED``: e.g. an Alpaca close while us_equity is closed) stays
pending and is re-dispatched every ``DEFERRED_RETRY_S`` until the venue answers, up to
``DEFERRED_MAX_S``; then it is ``expired`` with one alert. There is no halting.

Receipts (diag ``log_file`` names):
* ``live_review_rows_watch`` -> ``runtime_logs/live_review/rows_watch.jsonl``:
  one line per new row: review_id, ref, verdict, exit, the per-account
  ``>>>`` lines (APPLIED / refused, executor, ``venue_after``) and the
  latencies ``reviewed_at -> seen_at -> done_at``.
* ``live_review_rows_watch_status`` -> ``rows_watch_status.json``: the last
  pass (fetch state, tip, counts), so "no new rows" and "could not fetch" are
  readable apart.

DESK-4-INTAKE (2026-10-26): the same loop also fetches ``desk/decisions`` into
``refs/live-review/desk/decisions`` and, when its tip moved (or the last intake
could not look), runs ``scripts/ops/desk_intake.py --ref <tip> --apply`` as a
subprocess. That script validates each new desk decision row (schema v2) and
hands an in-trade action to ``live_review_apply.run()``; a ``propose_entry`` is
refused, named, while ``MD-TRADE-DESK``'s entry_generation is blocked. Its
receipts: ``desk_intake`` (``runtime_logs/desk/intake.jsonl``),
``desk_intake_status`` and ``desk_watch_status`` (this loop's fetch state).

TRADE-ACTION-FAST-PATH (2026-10-29): a SECOND daemon thread, ``directed-actions-watch``, fetches
``directed/actions`` into ``refs/live-review/directed/actions`` every ``directed_actions.POLL_S`` s (its own
thread, so a long rows dispatch never delays an operator-directed action) and, when the tip moved or the
last pass left a record pending, runs ``scripts/ops/directed_action.py vm-pass --ref <tip>`` as a
subprocess. That pass validates each operator/manager-directed record (refused without the operator's
verbatim quote) and hands it to ``live_review_apply.run()``. Receipts: ``directed_actions``
(``runtime_logs/directed_actions/receipts.jsonl``), ``directed_actions_status`` and
``directed_actions_watch_status`` (this thread's fetch state).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from src.runtime import directed_actions
from src.runtime import live_review_intent as lri
from src.runtime import live_review_rows as rows_lib
from src.runtime import ltr_auto_mandate

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
ROWS_BRANCH = "live-review/rows"
LOCAL_REF = f"refs/live-review/{ROWS_BRANCH}"
REVIEWS_PATH = rows_lib.REVIEWS_PATH
DISPATCH = ROOT / "scripts" / "ops" / "live_review_dispatch.py"
DISPATCHABLE_ROUTES = ("recommended", "auto_applied")
POLL_S = 45
RETRY_WINDOW_S = 3600
FETCH_TIMEOUT_S = 30
DISPATCH_TIMEOUT_S = 600
DESK_BRANCH = "desk/decisions"
DESK_LOCAL_REF = f"refs/live-review/{DESK_BRANCH}"
DESK_INTAKE = ROOT / "scripts" / "ops" / "desk_intake.py"
DIRECTED_BRANCH = directed_actions.BRANCH
DIRECTED_LOCAL_REF = f"refs/live-review/{DIRECTED_BRANCH}"
DIRECTED = ROOT / "scripts" / "ops" / "directed_action.py"

_started = False
_start_lock = threading.Lock()


def log_dir() -> Path:
    from src.utils.paths import repo_root
    return Path(repo_root()) / "runtime_logs" / "live_review"


def _is_live_trader() -> bool:
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    return getattr(spec, "name", None) == "src.main"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


Git = Callable[..., Tuple[int, str]]


def _git(*args: str, timeout: int = FETCH_TIMEOUT_S) -> Tuple[int, str]:
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, type(exc).__name__
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()


#: How many non-``>>>`` output lines of a dispatch are kept in the log line. LTR-APPLY-EXIT2 (2026-11-15): the
#: apply's refusal reason was a bare line, so the receipt kept only "no applied.jsonl entry" and nobody could see
#: why a real-money close exited 2. The full stdout/stderr tail is now logged with every dispatched row.
OUT_TAIL_LINES = 40


def output_tail(stdout: Optional[str], stderr: Optional[str] = None, n: int = OUT_TAIL_LINES) -> list:
    """The last ``n`` non-``>>>`` lines of a dispatch's stdout, then its stderr, each line capped at 500 chars."""
    out = [ln[:500] for ln in (stdout or "").splitlines() if ln.strip() and not ln.startswith(">>>")]
    err = [f"[stderr] {ln[:500]}" for ln in (stderr or "").splitlines() if ln.strip()]
    return (out + err)[-n:]


def _dispatch(review_id: str, ref: str) -> Dict[str, Any]:
    """Run the dispatcher with --apply at the pinned ref. Never raises."""
    try:
        r = subprocess.run([sys.executable, str(DISPATCH), "--review-id", review_id, "--ref", ref, "--apply"],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "verdict": "could_not_look", "detail": f"dispatcher did not run: {type(exc).__name__}",
                "lines": []}
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith(">>>")]
    summary: Dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("{"):
            try:
                summary = json.loads(ln)
            except ValueError:
                pass
    return {"exit": r.returncode, "verdict": summary.get("verdict"), "detail": summary.get("detail"),
            "lines": lines[-20:], "out_tail": output_tail(r.stdout, r.stderr)}


#: tighten_sl plus the trade-desk actions (LTR-ALL-ACTIONS); every one is re-checked by the dispatcher.
#: rows_lib.ADVICE_ONLY_ACTIONS (every in-trade class until it graduates, operator 2026-10-28) is checked FIRST and is never sent.
DISPATCHABLE_ACTIONS = ("tighten_sl", "close", "partial_close", "move_tp", "widen_sl", "change_size", "add_entry")


def dispatchable(row: Dict[str, Any],
                 auto: Callable[[Dict[str, Any]], Optional[str]] = ltr_auto_mandate.exception_for) -> Optional[str]:
    """None when the row is an apply candidate; else why it is not (logged, never sent).
    An advice-only class returns rows_lib.ADVICE_ONLY_VERDICT on every route: recorded as advice, never executed,
    UNLESS an active per-package auto mandate (``ltr_auto_mandate``, read from config/mandates.yaml) scopes this
    row's order_package_id and action (MD-LTR-ADA-AUTO, operator 2026-10-29): then it is a candidate like any other."""
    rec = row.get("recommendation") or {}
    if rec.get("action") in rows_lib.ADVICE_ONLY_ACTIONS and not auto(row):
        return rows_lib.ADVICE_ONLY_VERDICT
    if rec.get("action") not in DISPATCHABLE_ACTIONS:
        return f"action_{rec.get('action')}"
    route = (row.get("disposition") or {}).get("route")
    if route not in DISPATCHABLE_ROUTES:
        return f"route_{route}"
    return None


def _alert(text: str) -> bool:
    """ONE operator flag on the alert channel. Never raises."""
    try:
        from src.runtime import telegram_channels
        return bool(telegram_channels.send("alert", text))
    except Exception:  # noqa: BLE001
        logger.warning("rows-watch: alert send failed", exc_info=True)
        return False


def _load(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write_json(path: Path, doc: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, default=str) + "\n")
    os.replace(tmp, path)


def _append(path: Path, doc: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(doc, default=str, separators=(",", ":")) + "\n")


def _offer(row: Dict[str, Any], vm_verdict: Optional[str]) -> Dict[str, Any]:
    """TRADE-ACTION-DIRECT-PATH phase 1: a row that needs the operator -> ONE Telegram ask with Approve / Reject
    (``src/runtime/trade_approvals.py``). Never raises."""
    try:
        from src.runtime import trade_approvals
        return trade_approvals.offer(row, vm_verdict=vm_verdict)
    except Exception as exc:  # noqa: BLE001
        return {"state": "error", "detail": f"{type(exc).__name__}: {exc}"[:200]}


def process_row(row: Dict[str, Any], *, ref: str, seen_at: datetime, pending: Dict[str, Any],
                dispatch: Callable[[str], Dict[str, Any]],
                offer: Callable[[Dict[str, Any], Optional[str]], Dict[str, Any]],
                alert: Callable[[str], bool], now_fn: Callable[[], datetime], d: Path, log_path: Path,
                source: Optional[str] = None) -> bool:
    """ONE new row: classify -> offer (needs the operator) or dispatch (a mandate covers it), with the retry and
    venue-deferral bookkeeping in ``pending``. Returns True when the row is finished (log it seen), False while it
    is pending a retry. Shared by the rows-branch pass and the direct-submit pass (TRADE-ACTION-DIRECT-PATH)."""
    rid = row["review_id"]
    first = _ts((pending.get(rid) or {}).get("first_seen_at")) or seen_at
    if (pending.get(rid) or {}).get("deferred") and lri.deferred_step(pending[rid], first, seen_at) == "wait":
        return False                                    # a venue-deferred close: not due again yet
    rec: Dict[str, Any] = {"review_id": rid, "order_package_id": row.get("order_package_id"),
                           "ref": ref, "reviewed_at": row.get("reviewed_at"),
                           "seen_at": first.isoformat()}
    if source:
        rec["source"] = source
        rv0 = _ts(row.get("reviewed_at"))
        if rv0:
            rec["reviewed_to_seen_s"] = round((first - rv0).total_seconds(), 1)
    _proof(lambda fp: fp.record_row(row, at=first))
    why = dispatchable(row)
    auto_id = ltr_auto_mandate.exception_for(row) if why is None else None
    if auto_id:
        rec["auto_mandate"] = auto_id
    if why == rows_lib.ADVICE_ONLY_VERDICT:
        rec.update(verdict=why, detail=f"advice only: {(row.get('recommendation') or {}).get('action')} "
                                       f"level {(row.get('recommendation') or {}).get('level')} not executed")
    elif why:
        rec.update(verdict="not_dispatchable", detail=why)
    if why:
        # Not executed by the VM: if it needs the operator, ask with a one-tap Approve (phase 1).
        ap = offer(row, rec.get("verdict"))
        if ap.get("state") not in (None, "not_offered"):
            rec["approval"] = ap
    else:
        res = dispatch(rid)
        done = now_fn()
        rec.update(exit=res.get("exit"), verdict=res.get("verdict"), detail=res.get("detail"),
                   lines=res.get("lines"), out_tail=res.get("out_tail"), done_at=done.isoformat(),
                   seen_to_done_s=round((done - first).total_seconds(), 1))
        rv = _ts(row.get("reviewed_at"))
        if rv:
            rec["reviewed_to_done_s"] = round((done - rv).total_seconds(), 1)
        if res.get("exit") in (0, 1, 2) and res.get("verdict") == "dispatched":
            _proof(lambda fp: fp.record("S4_pickup", at=done, review_id=rid, leg=row.get("leg"),
                                        accounts=list(row.get("accounts") or [])))
            entry = _applied_entry(d / "applied.jsonl", rid)
            _proof(lambda fp: fp.record_writeback(row, entry, at=_ts((entry or {}).get("at")) or done))
        if res.get("exit") == lri.EXIT_DEFERRED:
            # The venue deferred (ALPACA-LIVE-MECHANICS 2026-11-06: us_equity closed). Keep the row and
            # re-dispatch it every DEFERRED_RETRY_S until the venue answers; never mark it seen on a deferral.
            if lri.deferred_step(pending.get(rid), first, done) != "expired":
                att = int((pending.get(rid) or {}).get("attempts") or 0) + 1
                pending[rid] = lri.deferred_pending(first, done, att, res.get("detail"))
                if att == 1 or att % 10 == 0:
                    _append(log_path, dict(rec, deferred=True, attempts=att))
                return False
            rec["verdict"] = "expired"
            alert(f"⚠️ live-review {rid} ({row.get('order_package_id')}): the venue deferred this action for "
                  f"{lri.DEFERRED_MAX_S // 3600} h; expired without applying ({res.get('detail')})")
        if res.get("exit") == 3:
            if (done - first).total_seconds() < RETRY_WINDOW_S:
                att = int((pending.get(rid) or {}).get("attempts") or 0) + 1
                pending[rid] = {"first_seen_at": first.isoformat(), "attempts": att}
                if att == 1 or att % 10 == 0:
                    _append(log_path, dict(rec, retrying=True, attempts=att))
                return False
            rec["verdict"] = "expired"
    pending.pop(rid, None)
    _append(log_path, rec)
    return True


def run_pass(git: Git = _git, dispatch: Callable[[str, str], Dict[str, Any]] = _dispatch,
             now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None,
             alert: Callable[[str], bool] = _alert,
             offer: Callable[[Dict[str, Any], Optional[str]], Dict[str, Any]] = _offer) -> Dict[str, Any]:
    """One fetch -> zero or more dispatches. Returns the status it wrote."""
    d = logs or log_dir()
    state_path, status_path, log_path = d / "rows_watch_state.json", d / "rows_watch_status.json", d / "rows_watch.jsonl"
    seen_at = now_fn()
    status: Dict[str, Any] = {"pass_at": seen_at.isoformat()}
    rc, out = git("fetch", "--quiet", "--no-write-fetch-head", "origin", f"+refs/heads/{ROWS_BRANCH}:{LOCAL_REF}")
    if rc != 0:
        status.update(fetch_state="could_not_fetch", detail=out[-200:])
        _write_json(status_path, status)
        return status
    rc, tip = git("rev-parse", LOCAL_REF)
    read = rows_lib.read_at(tip, git) if rc == 0 else {"state": "could_not_read", "detail": tip}
    if read["state"] != "ok":
        status.update(fetch_state="could_not_read", detail=str(read.get("detail"))[-200:])
        _write_json(status_path, status)
        return status
    rows = read["rows"]
    state = _load(state_path)
    status.update(fetch_state="fetched", tip=tip, rows=len(rows), legacy_rows=read["legacy_rows"],
                  file_rows=read["file_rows"], bad_lines=read["bad_lines"], bad_files=len(read["bad_files"]))
    if state is None:
        state = {"seeded_at": seen_at.isoformat(), "seeded_tip": tip,
                 "seen": sorted(r["review_id"] for r in rows), "pending": {}, "tip_rows": len(rows)}
        _write_json(state_path, state)
        status.update(new=0, seeded=len(state["seen"]))
        _write_json(status_path, status)
        return status
    seen = set(state.get("seen") or [])
    lost = rows_lib.lost_ids(seen, rows)
    prev_rows = state.get("tip_rows")
    if lost or (isinstance(prev_rows, int) and len(rows) < prev_rows):
        # Never act on a shrunken file: refuse this tip, flag once, look again next pass (no halting).
        detail = (f"rows branch shrank at {tip[:12]}: {len(rows)} rows < {prev_rows} at the last accepted tip"
                  f"; {len(lost)} already-seen review_id(s) gone (first: {', '.join(lost[:3]) or '-'})"
                  f"; {read['bad_lines']} unparseable line(s)")
        status.update(fetch_state="refused_shrunk", detail=detail, lost=len(lost), new=0)
        flag = state.get("shrink_alerted") or {}
        if not flag:
            sent = alert(f"⚠️ live-review rows watcher REFUSED {ROWS_BRANCH} tip {tip[:12]}: {detail}. "
                         f"Nothing is applied from it. Restore {REVIEWS_PATH} on the branch "
                         f"(the 2026-10-27 truncation repair, fb2640ef8, is the pattern).")
            flag = {"at": seen_at.isoformat(), "sent": sent}
        if flag.get("tip") != tip:  # one receipt line per refused tip, not one per 45 s pass
            _append(log_path, {"verdict": "refused_shrunk", "ref": tip, "seen_at": seen_at.isoformat(),
                               "detail": detail, "lost": lost[:20]})
            state["shrink_alerted"] = dict(flag, tip=tip)
            _write_json(state_path, state)
        _write_json(status_path, status)
        return status
    if state.pop("shrink_alerted", None):
        status["shrink_cleared"] = True
    pending: Dict[str, Any] = state.get("pending") or {}
    direct_seen = set((_load(d / DIRECT_STATE) or {}).get("seen") or [])
    for r in rows:                                   # handled already via the direct submit (its git LOG copy)
        if r["review_id"] in direct_seen:
            seen.add(r["review_id"])
    new = [r for r in rows if r["review_id"] not in seen]
    status["new"] = len(new)
    for row in new:
        if process_row(row, ref=tip, seen_at=seen_at, pending=pending, dispatch=lambda rid: dispatch(rid, tip),
                       offer=offer, alert=alert, now_fn=now_fn, d=d, log_path=log_path):
            seen.add(row["review_id"])
    state.update(seen=sorted(seen), pending=pending, tip_rows=len(rows))
    _write_json(state_path, state)
    _write_json(status_path, status)
    return status


# ─────────────────────────── TRADE-ACTION-DIRECT-PATH phase 2: rows submitted DIRECTLY to the VM (no git)
#: ``POST /api/bot/live-review/rows`` writes ``<DIRECT_ROOT>/comms/live_review/rows/<review_id>.json`` (create-only).
DIRECT_STATE = "direct_rows_state.json"
DIRECT_TICK_S = 2


def direct_root() -> Path:
    from src.utils.paths import repo_root
    return Path(repo_root()) / "runtime_logs" / "live_review" / "direct"


def _direct_files(root: Optional[Path] = None) -> Tuple[str, ...]:
    d = (root or direct_root()) / rows_lib.ROWS_DIR
    try:
        return tuple(sorted(p.name for p in d.glob("*.json"))) if d.is_dir() else ()
    except OSError:
        return ()


def _dispatch_direct(review_id: str) -> Dict[str, Any]:
    """The dispatcher with --apply, reading the row from the direct tree and its evidence from the wake poster's
    local copy (git only as the fallback for evidence). Never raises."""
    from src.runtime.live_review_wake_post import local_evidence_root
    try:
        r = subprocess.run([sys.executable, str(DISPATCH), "--review-id", review_id, "--apply",
                            "--local-root", str(direct_root()), "--local-root", str(local_evidence_root())],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "verdict": "could_not_look", "detail": f"dispatcher did not run: {type(exc).__name__}",
                "lines": []}
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith(">>>")]
    summary: Dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("{"):
            try:
                summary = json.loads(ln)
            except ValueError:
                pass
    return {"exit": r.returncode, "verdict": summary.get("verdict"), "detail": summary.get("detail"),
            "lines": lines[-20:], "out_tail": output_tail(r.stdout, r.stderr)}


def run_direct_pass(dispatch: Callable[[str], Dict[str, Any]] = _dispatch_direct,
                    now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None,
                    root: Optional[Path] = None, alert: Callable[[str], bool] = _alert,
                    offer: Callable[[Dict[str, Any], Optional[str]], Dict[str, Any]] = _offer) -> Dict[str, Any]:
    """Every new direct row -> :func:`process_row` (the SAME classification, offer, dispatch and retries as a
    rows-branch row). A review_id the branch pass already handled is skipped (and vice versa in run_pass), so a
    row submitted both ways, or exported to the branch later, is acted on once. Receipts go to the same
    ``rows_watch.jsonl`` with ``source: direct``."""
    d, base = logs or log_dir(), root or direct_root()
    state_path, log_path = d / DIRECT_STATE, d / "rows_watch.jsonl"
    seen_at = now_fn()
    state = _load(state_path) or {"seen": [], "pending": {}}
    seen = set(state.get("seen") or [])
    branch_seen = set((_load(d / "rows_watch_state.json") or {}).get("seen") or [])
    pending: Dict[str, Any] = state.get("pending") or {}
    handled, bad = 0, []
    for name in _direct_files(base):
        rid = name[:-5]
        if rid in seen:
            continue
        if rid in branch_seen:
            seen.add(rid)
            continue
        rel = f"{rows_lib.ROWS_DIR}/{name}"
        try:
            text = (base / rel).read_text()
        except OSError:
            continue
        row, why = rows_lib.parse_row_file(rel, text)
        if row is None:
            bad.append(name)
            seen.add(rid)
            _append(log_path, {"review_id": rid, "source": "direct", "verdict": "refused", "detail": why,
                               "seen_at": seen_at.isoformat()})
            continue
        if process_row(row, ref="direct", seen_at=seen_at, pending=pending, dispatch=dispatch, offer=offer,
                       alert=alert, now_fn=now_fn, d=d, log_path=log_path, source="direct"):
            seen.add(rid)
            handled += 1
    state.update(seen=sorted(seen), pending=pending)
    _write_json(state_path, state)
    return {"pass_at": seen_at.isoformat(), "handled": handled, "pending": sorted(pending), "bad": bad}


def _direct_loop() -> None:
    """Every DIRECT_TICK_S: a cheap listing; a pass when a new direct row landed, or rows are pending a retry and
    a full POLL_S has passed. Its own thread, so a 45-s rows-branch fetch never delays a direct row."""
    last_pass, last_files = 0.0, ()
    last_macro = (macro_decisions_mtime(), macro_direct_files())
    while True:
        # MACRO-APPROVAL-DIRECT-PATH: a macro answer (Telegram / SPA / manager) releases or drops its real-money hold
        # within ~DIRECT_TICK_S, not at the next 45-s loop pass; no git tip has to move. DESK-DIRECT-DISPATCH: so does a
        # brief dispatched straight to the VM.
        m = (macro_decisions_mtime(), macro_direct_files())
        if m != last_macro:
            try:
                run_macro_pass()
            except Exception:  # noqa: BLE001 — contained (no halting); the 45-s loop retries
                logger.warning("rows-watch: run_macro_pass (answer) failed", exc_info=True)
            last_macro = m
        files = _direct_files()
        pending = bool((_load(log_dir() / DIRECT_STATE) or {}).get("pending"))
        if files != last_files or (pending and time.monotonic() - last_pass >= POLL_S):
            try:
                run_direct_pass()
            except Exception:  # noqa: BLE001 — contained (no halting)
                logger.warning("rows-watch: run_direct_pass failed", exc_info=True)
            last_pass, last_files = time.monotonic(), files
        time.sleep(DIRECT_TICK_S)


def _proof(fn: Callable[[Any], Any]) -> None:
    """LTR first-proof pings (best-effort; src/runtime/ltr_first_proof.py)."""
    try:
        from src.runtime import ltr_first_proof
        fn(ltr_first_proof)
    except Exception:  # noqa: BLE001
        logger.debug("rows-watch: first-proof ping failed", exc_info=True)


def _applied_entry(path: Path, review_id: str) -> Optional[Dict[str, Any]]:
    """The apply's newest applied.jsonl writeback for ``review_id``."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    for ln in reversed(lines[-500:]):
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("review_id") == review_id:
            return e
    return None


def _desk_intake(tip: str) -> Dict[str, Any]:
    """Run the desk intake at the pinned tip with --apply. Never raises."""
    try:
        r = subprocess.run([sys.executable, str(DESK_INTAKE), "--ref", tip, "--apply"],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "detail": f"desk intake did not run: {type(exc).__name__}"}
    summary: Dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("{"):
            try:
                summary = json.loads(ln)
            except ValueError:
                pass
    return {"exit": r.returncode, "new": summary.get("new"), "detail": summary.get("detail")
            or (r.stderr or "").strip()[-200:] or None}


def run_desk_pass(git: Git = _git, intake: Callable[[str], Dict[str, Any]] = _desk_intake,
                  now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None) -> Dict[str, Any]:
    """One fetch of desk/decisions -> the desk intake, only when the tip moved or the last intake
    could not look (exit 3: a row is pending a retry). Dedupe and retries live in the intake."""
    d = logs or log_dir()
    status_path = d / "desk_watch_status.json"
    prev = _load(status_path) or {}
    status: Dict[str, Any] = {"pass_at": now_fn().isoformat()}
    rc, out = git("fetch", "--quiet", "--no-write-fetch-head", "origin", f"+refs/heads/{DESK_BRANCH}:{DESK_LOCAL_REF}")
    if rc != 0:
        status.update(fetch_state="could_not_fetch", detail=out[-200:], tip=prev.get("tip"),
                      intake_exit=prev.get("intake_exit"))
        _write_json(status_path, status)
        return status
    rc, tip = git("rev-parse", DESK_LOCAL_REF)
    if rc != 0:
        status.update(fetch_state="could_not_read", detail=tip[-200:])
        _write_json(status_path, status)
        return status
    status.update(fetch_state="fetched", tip=tip)
    if tip == prev.get("tip") and prev.get("intake_exit") in (0, 1, 2):
        status.update(intake="unchanged", intake_exit=prev.get("intake_exit"))
    else:
        res = intake(tip)
        status.update(intake="ran", intake_exit=res.get("exit"), new=res.get("new"), detail=res.get("detail"))
    _write_json(status_path, status)
    return status


def macro_direct_files() -> Tuple[Tuple[str, float], ...]:
    """DESK-DIRECT-DISPATCH: (name, mtime) of every brief dispatched straight to the VM (src/runtime/desk_direct.py). A stat."""
    try:
        from src.runtime.desk_direct import direct_dir
        d = direct_dir()
        return tuple(sorted((p.name, p.stat().st_mtime) for p in d.glob("DMB-*.json"))) if d.is_dir() else ()
    except Exception:  # noqa: BLE001  # allow-silent: an unreadable dir lists nothing; the repo briefs still run
        return ()


def macro_files() -> Tuple[Tuple[str, float], ...]:
    """(name, mtime) of every macro brief on the VM tree (ict-git-sync pulls main), plus the two answer sources the
    intake's real-money holds read: ``approvals.jsonl`` (repo, back-compat) and the VM-local
    ``runtime_logs/trade_approvals/macro_decisions.jsonl`` (a Telegram / SPA / manager answer;
    MACRO-APPROVAL-DIRECT-PATH). Without them an answer changed no brief file, so the intake never re-ran to release
    the hold. A cheap stat, no git."""
    out = []
    try:
        d = ROOT / "comms" / "desk" / "macro"
        out = [(p.name, p.stat().st_mtime) for p in d.glob("*.json")]
        for extra in (d / "approvals.jsonl", ROOT / "runtime_logs" / "trade_approvals" / "macro_decisions.jsonl"):
            if extra.exists():
                out.append((extra.name, extra.stat().st_mtime))
        out += [(f"direct/{n}", m) for n, m in macro_direct_files()]
    except OSError:
        pass
    return tuple(sorted(out))


#: While a real-money hold is open the intake re-runs at least this often, so an ask that failed to send is retried
#: and an unanswered hold expires on time even when no file changed.
MACRO_HELD_RERUN_S = 600


def _macro_held() -> int:
    """Open real-money holds + approved trades still inside their entry window (``watch``: a refusal there is
    re-issued by the intake, MACRO-APPROVED-ROUTED-TO-DEMO, so it must keep re-running). A state written before the
    re-issue existed (no ``watch`` key) counts as 1 so the first pass after the deploy runs."""
    try:
        st = json.loads((ROOT / "runtime_logs" / "desk" / "intake_macro_state.json").read_text())
        return len(st.get("held") or {}) + (len(st.get("watch") or []) if "watch" in st else 1)
    except (OSError, ValueError, AttributeError):
        return 0


def _macro_intake() -> Dict[str, Any]:
    """Run the desk intake's macro-brief source with --apply. Never raises."""
    try:
        r = subprocess.run([sys.executable, str(DESK_INTAKE), "--macro", "--apply"],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "detail": f"macro intake did not run: {type(exc).__name__}"}
    summary: Dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("{"):
            try:
                summary = json.loads(ln)
            except ValueError:
                pass
    return {"exit": r.returncode, "new": summary.get("new"), "verdicts": summary.get("verdicts")}


def macro_decisions_mtime() -> Optional[float]:
    """mtime of the VM-local macro answer file (a Telegram / SPA / manager decision), None when absent. A stat."""
    try:
        return (ROOT / "runtime_logs" / "trade_approvals" / "macro_decisions.jsonl").stat().st_mtime
    except OSError:
        return None


#: The 45-s loop and the 2-s direct tick may both start a macro pass; the intake's state file is not locked, so the
#: passes are serialised here (one process: the live trader).
_MACRO_LOCK = threading.Lock()


def run_macro_pass(files_fn: Callable[[], Tuple[Tuple[str, float], ...]] = macro_files,
                   intake: Callable[[], Dict[str, Any]] = _macro_intake,
                   now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None,
                   held_fn: Callable[[], int] = _macro_held) -> Dict[str, Any]:
    """DESK-MACRO v2: when the macro briefs on disk changed (or the last run could not finish), hand them to the desk
    intake's macro source. Dedupe and the seed live in the intake, exactly as for the desk/decisions pass."""
    with _MACRO_LOCK:
        return _run_macro_pass(files_fn, intake, now_fn, logs, held_fn)


def _run_macro_pass(files_fn, intake, now_fn, logs, held_fn) -> Dict[str, Any]:
    d = logs or log_dir()
    status_path = d / "desk_macro_watch_status.json"
    prev = _load(status_path) or {}
    files = files_fn()
    key = [list(f) for f in files]
    now = now_fn()
    status: Dict[str, Any] = {"pass_at": now.isoformat(), "files": len(files)}
    last_ran = _ts(prev.get("ran_at"))
    held_due = bool(held_fn()) and (last_ran is None or (now - last_ran).total_seconds() >= MACRO_HELD_RERUN_S)
    if key == prev.get("files_key") and prev.get("intake_exit") in (0, 1, 2) and not held_due:
        status.update(intake="unchanged", intake_exit=prev.get("intake_exit"), files_key=key, ran_at=prev.get("ran_at"))
    else:
        res = intake()
        status.update(intake="ran", intake_exit=res.get("exit"), new=res.get("new"), verdicts=res.get("verdicts"),
                      files_key=key, ran_at=now.isoformat(), reason="held_rerun" if key == prev.get("files_key")
                      and prev.get("intake_exit") in (0, 1, 2) else "files_changed")
    _write_json(status_path, status)
    return status


def _directed_vm_pass(tip: str) -> Dict[str, Any]:
    """Run the directed-action pass at the pinned tip. Never raises."""
    try:
        r = subprocess.run([sys.executable, str(DIRECTED), "vm-pass", "--ref", tip],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "detail": f"directed pass did not run: {type(exc).__name__}"}
    summary: Dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines():
        if ln.startswith("{"):
            try:
                summary = json.loads(ln)
            except ValueError:
                pass
    return {"exit": r.returncode, "handled": summary.get("handled"), "pending": summary.get("pending"),
            "detail": summary.get("detail") or (r.stderr or "").strip()[-200:] or None}


def directed_log_dir() -> Path:
    from src.utils.paths import repo_root
    return Path(repo_root()) / "runtime_logs" / "directed_actions"


def run_directed_pass(git: Git = _git, vm_pass: Callable[[str], Dict[str, Any]] = _directed_vm_pass,
                      now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None) -> Dict[str, Any]:
    """One fetch of directed/actions -> the directed pass, only when the tip moved or the last pass could
    not finish (exit 3: a record is pending a retry). Idempotency per record id lives in the pass."""
    d = logs or directed_log_dir()
    status_path = d / "watch_status.json"
    prev = _load(status_path) or {}
    status: Dict[str, Any] = {"pass_at": now_fn().isoformat()}
    rc, out = git("fetch", "--quiet", "--no-write-fetch-head", "origin",
                  f"+refs/heads/{DIRECTED_BRANCH}:{DIRECTED_LOCAL_REF}")
    if rc != 0:
        absent = "couldn't find remote ref" in out
        status.update(fetch_state="branch_absent" if absent else "could_not_fetch", detail=out[-200:],
                      tip=prev.get("tip"), pass_exit=prev.get("pass_exit"))
        _write_json(status_path, status)
        return status
    rc, tip = git("rev-parse", DIRECTED_LOCAL_REF)
    if rc != 0:
        status.update(fetch_state="could_not_read", detail=tip[-200:])
        _write_json(status_path, status)
        return status
    status.update(fetch_state="fetched", tip=tip)
    if tip == prev.get("tip") and prev.get("pass_exit") in (0, 1, 2):
        status.update(directed_pass="unchanged", pass_exit=prev.get("pass_exit"))
    else:
        res = vm_pass(tip)
        status.update(directed_pass="ran", pass_exit=res.get("exit"), handled=res.get("handled"),
                      pending=res.get("pending"), detail=res.get("detail"))
    _write_json(status_path, status)
    return status


SPOOL_TICK_S = 2


def _spool_files() -> Tuple[str, ...]:
    try:
        from src.runtime import trade_approvals
        d = trade_approvals.spool_root() / directed_actions.RECORDS_DIR
        return tuple(sorted(p.name for p in d.glob("*.json"))) if d.is_dir() else ()
    except Exception:  # noqa: BLE001
        return ()


def _spool_pass() -> Dict[str, Any]:
    """Run the operator-approval spool pass (directed_action.py spool-pass) as a subprocess. Never raises."""
    try:
        r = subprocess.run([sys.executable, str(DIRECTED), "spool-pass"],
                           cwd=ROOT, capture_output=True, text=True, timeout=DISPATCH_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit": 3, "detail": f"spool pass did not run: {type(exc).__name__}"}
    return {"exit": r.returncode}


def spool_due(files: Tuple[str, ...], last_files: Tuple[str, ...], since_last_s: float) -> bool:
    """A spool pass is due when a NEW approval landed, or records are still waiting (a retry / venue deferral)
    and a full directed poll interval has passed (so a pending record does not respawn a pass every tick)."""
    if not files:
        return False
    return files != last_files or since_last_s >= directed_actions.POLL_S


def _directed_loop() -> None:
    """Every SPOOL_TICK_S: the local operator-approval spool (TRADE-ACTION-DIRECT-PATH phase 1, cheap stat);
    every directed_actions.POLL_S: the directed/actions git fetch. Sequential in ONE thread, so the two never
    write the directed state file at the same time."""
    last_git = 0.0
    last_spool, last_files = 0.0, ()
    while True:
        now = time.monotonic()
        files = _spool_files()
        if spool_due(files, last_files, now - last_spool):
            try:
                _spool_pass()
            except Exception:  # noqa: BLE001 — contained (no halting)
                logger.warning("rows-watch: spool pass failed", exc_info=True)
            last_spool, last_files = time.monotonic(), _spool_files()
        if now - last_git >= directed_actions.POLL_S:
            try:
                run_directed_pass()
            except Exception:  # noqa: BLE001 — contained; the next pass tries again (no halting)
                logger.warning("rows-watch: run_directed_pass failed", exc_info=True)
            last_git = time.monotonic()
        time.sleep(SPOOL_TICK_S)


def run_confirm_pass() -> Dict[str, Any]:
    """LTR-PROP-RECEIPT-CONFIRM-WRITEBACK: resolve every venue_unconfirmed receipt from its executor's write-back."""
    from src.runtime.live_review_confirm import run_confirm_pass as run
    return run()


def run_desk_digest_pass() -> Dict[str, Any]:
    """DESK-DECISIONS-CONSOLE-DIGEST: the ONE daily Telegram line over the console's decision feed (sent once per UTC day, report only)."""
    from src.runtime.desk_decisions_feed import run_daily_digest
    return run_daily_digest()


def _loop() -> None:
    _proof(lambda fp: fp.ensure_seeded())
    while True:
        for one in (run_pass, run_desk_pass, run_macro_pass, run_confirm_pass, run_desk_digest_pass):
            try:
                one()
            except Exception:  # noqa: BLE001 — contained; the next pass tries again (no halting)
                logger.warning("rows-watch: %s failed", one.__name__, exc_info=True)
        time.sleep(POLL_S)


def ensure_started(force: bool = False) -> bool:
    """Start the watcher thread once per process. Never blocks, never raises."""
    global _started
    try:
        if _started or not (force or _is_live_trader()):
            return False
        if not _start_lock.acquire(blocking=False):
            return False
        try:
            if _started:
                return False
            threading.Thread(target=_loop, name="ltr-rows-watch", daemon=True).start()
            threading.Thread(target=_directed_loop, name="directed-actions-watch", daemon=True).start()
            threading.Thread(target=_direct_loop, name="ltr-direct-rows", daemon=True).start()
            _started = True
            return True
        finally:
            _start_lock.release()
    except Exception:  # noqa: BLE001
        return False
