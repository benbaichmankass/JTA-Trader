#!/usr/bin/env python3
# wiring: run by src/runtime/live_review_rows_watch.py (the live trader's rows watcher) as a
# subprocess, once per new desk/decisions tip; also runnable by hand with --dry-run.
"""DESK-4-INTAKE -- a validated desk decision row (schema v2) -> the apply path.

Why this exists
---------------
The desk writes ONE decision row per wake to ``comms/desk/decisions.jsonl`` on the append-only
``desk/decisions`` branch (``.claude/skills/trading-desk/SKILL.md`` § 1). Until this file nothing
read a desk row on the VM, so a desk ``tighten_sl`` could never reach an account and a desk
``propose_entry`` had nowhere to go once its gate clears. This is that intake. It adds NO order path
and NO gate:

* an in-trade action is handed to ``scripts/ops/live_review_apply.run()`` as a
  ``LiveReviewIntent`` under ``MD-TRADE-DESK`` -- every account carrying the package decides through
  its OWN ``RiskManager.approve_amend`` / ``approve_action`` (``PropRiskManager`` on a prop account,
  DESK-2), its own ``apply_mode`` (``config/live_trade_review.yaml``) and its own executor, and the
  venue is read back. All four verdicts (approve / clip / refuse / could_not_look) stay the apply's.
* a ``propose_entry`` is REFUSED, named, while ``MD-TRADE-DESK.functions.entry_generation.blocked_until``
  is in force for any account that rosters the ``claude_desk`` leg (read from ``config/mandates.yaml`` and
  ``config/accounts.yaml`` on every pass, never hard-coded). THE DEMO FLOOR (operator popup 2026-10-27,
  verbatim *"Yes, live on bybit_1 demo now (Recommended)"*): the gate is open when EVERY rostering account
  is in ``entry_generation.demo_accounts`` AND is a demo/paper account in ``config/accounts.yaml``; one
  real-money, mirror or prop account carrying the leg closes it for all. Once open, a live proposal on a
  symbol the leg trades (``strategies.yaml`` ``symbols:``) is queued for the ``claude_desk`` leg (DESK-17)
  in ``accepted_proposals.jsonl``; until that leg is rostered it is refused ``desk_leg_not_rostered``, and a
  symbol outside its ``symbols:`` is refused ``symbol_not_in_desk_leg``.
  BOTH brackets are required on every proposal (operator 2026-10-26: *"every trade always must have
  BOTH brackets"*); a missing one is refused ``both_brackets_required``.

Real money (DESK-SCAN-RM-ROUTE, operator 2026-12-04b, verbatim "Yes, scan desk to real money (Recommended)"): the paper route above is
unchanged (DESK-13: demo accounts only), and a ``propose_entry`` that passes the macro brief's release rule is ALSO written to the
``real_money`` book that ``claude_desk_macro`` trades (:func:`run_scan_real_money`); every such row gets one ``#real_money`` line in
``intake.jsonl`` (released / not released with the reason / paper only / held for the mandate / waiting on the journal).

Why the rows watcher and not a new endpoint (DESK-4 design choice): the watcher already fetches a
branch into a private ref namespace inside the live trader and hands rows to the apply with a
seed-on-first-start, dedupe and retry contract; desk rows already land on a protected append-only
branch by CAS. A new authenticated VM endpoint would add an inbound write surface for no latency
gain at the hourly cadence (the watcher polls every 45 s). It is the fallback only if the 5-min
cadence needs a push.

What is decided where
---------------------
1. **Validated.** Every new row is checked by ``desk-records-guard``'s own
   ``decision_problems`` against the packet it cites, both read at the PINNED tip (``git show``),
   never a working tree. A malformed row is ``refused`` with the first problems, recorded.
2. **Recorded, never dropped.** Every new decision_id gets exactly one line in ``intake.jsonl``:
   ``dispatched`` (with the apply's per-account ``>>>`` lines) · ``refused`` (named reason) ·
   ``not_dispatchable`` (a record-only row: shadow, hold, flag_mechanics, a recommendation on a
   strategy trade) · ``accepted`` (queued for the desk leg) · ``expired``.
3. **Once.** ``intake_state.json`` keeps every seen decision_id and every dispatched intent_id; a
   repeated decision_id is never re-handled and a second decision carrying a dispatched intent_id is
   refused ``duplicate_intent``. First start SEEDS every row already on the branch as seen.
4. **No halting.** A could-not-look (packet unreadable at the tip, apply exit 3) is retried on later
   passes for ``RETRY_WINDOW_S``; past that the row is ``expired`` and ONE flag is sent. A row
   first seen more than ``STALE_S`` after it was judged is ``refused: stale_decision``.

Exit: 0 ok · 3 could not look (the tip or a row could not be read; retried next pass).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import check_desk_records as cdr  # noqa: E402

from src.runtime import desk_decisions_feed as dfeed  # noqa: E402
from src.runtime import live_review_intent as lri  # noqa: E402
from src.runtime import live_review_rows as rows_lib  # noqa: E402
from src.units.strategies import claude_desk as cd_leg  # noqa: E402

DECISIONS_PATH = "comms/desk/decisions.jsonl"
PACKETS_PATH = "comms/desk/packets"
MANDATE_ID = "MD-TRADE-DESK"
DESK_LEG = cdr.DESK_LEG
STALE_S = 3600
RETRY_WINDOW_S = 3600
#: desk (role, action) -> the apply's action. Keys are exactly desk-records-guard's APPLICABLE set
#: (pinned by a test); the "desk"-only ones apply only on the claude_desk leg's own trades.
APPLY_ACTION = {("in_trade", "tighten_sl"): "tighten_sl", ("in_trade", "tp_revise"): "move_tp",
                ("exit", "close"): "close", ("exit", "partial_close"): "partial_close"}
R_BRACKETS = "both_brackets_required"
R_GATED = "entry_generation_blocked_until"
R_SYMBOL = "symbol_not_in_desk_leg"
#: An account the demo floor may admit: config/accounts.yaml marks it a demo (``demo: true``) or a paper/soak
#: account. Checked IN ADDITION to the mandate's demo_accounts list, so a mis-typed list cannot admit real money.
DEMO_CLASSES = {"paper", "soak"}

Git = Callable[..., Tuple[int, str]]


def log_dir() -> Path:
    return ROOT / "runtime_logs" / "desk"


def _git(*args: str, timeout: int = 30) -> Tuple[int, str]:
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, type(exc).__name__
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


# --------------------------------------------------------------------------- pure checks

def _accounts(accounts_doc: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(accounts_doc, dict):
        return None
    acc = accounts_doc.get("accounts", accounts_doc)
    return acc if isinstance(acc, dict) else None


def carrying_accounts(accounts_doc: Any) -> Optional[List[str]]:
    """Every account whose ``strategies:`` roster carries the desk leg; None when unreadable."""
    acc = _accounts(accounts_doc)
    if acc is None:
        return None
    return sorted(k for k, v in acc.items() if isinstance(v, dict) and DESK_LEG in (v.get("strategies") or []))


def entry_gate(mandates_doc: Optional[Dict[str, Any]], accounts_doc: Any = None) -> Optional[str]:
    """None when desk-generated entries may pass; else why not. Fail closed: an unreadable store, an
    ungranted MD-TRADE-DESK or a missing entry_generation function all refuse. With ``blocked_until`` set,
    the demo floor opens the gate only when every account rostering the leg is listed in
    ``demo_accounts`` AND is a demo/paper account in ``accounts_doc`` (unreadable accounts => closed)."""
    if not isinstance(mandates_doc, dict):
        return f"{R_GATED}:mandates_unreadable"
    m = next((x for x in mandates_doc.get("mandates") or [] if isinstance(x, dict) and x.get("id") == MANDATE_ID), None)
    if m is None:
        return f"{R_GATED}:{MANDATE_ID}_not_granted"
    fn = (m.get("functions") or {}).get("entry_generation")
    if not isinstance(fn, dict):
        return f"{R_GATED}:no_entry_generation_function"
    blocked = str(fn.get("blocked_until") or "").strip()
    if not blocked:
        return None
    gated = f"{R_GATED}: {' '.join(blocked.split())[:160]}"
    demo = set(fn.get("demo_accounts") or [])
    if not demo:
        return gated
    acc, carrying = _accounts(accounts_doc), carrying_accounts(accounts_doc)
    if acc is None or carrying is None:
        return f"{R_GATED}:accounts_unreadable"
    if not carrying:
        return f"{R_GATED}:no_account_rosters_{DESK_LEG}"
    bad = [a for a in carrying if a not in demo or not (acc[a].get("demo") is True
                                                        or acc[a].get("account_class") in DEMO_CLASSES)]
    if bad:
        return f"{R_GATED}:not_a_demo_account:{','.join(bad)} -- {gated[len(R_GATED) + 2:][:120]}"
    return None


def brackets_problem(proposal: Any) -> Optional[str]:
    """Both brackets, always: a proposal with no numeric stop level or no numeric tp level is refused."""
    p = proposal if isinstance(proposal, dict) else {}
    missing = [k for k in ("stop", "tp") if _num((p.get(k) or {}).get("level") if isinstance(p.get(k), dict) else None) is None]
    return f"{R_BRACKETS}:missing_{'+'.join(missing)}" if missing else None


def classify(row: Dict[str, Any], *, problems: List[str], packet: Optional[Dict[str, Any]],
             gate: Optional[str], leg_rostered: bool,
             leg_symbols: Optional[List[str]] = None,
             carrying: Optional[List[str]] = None) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    """(verdict, detail, plan). verdict in dispatch | accepted | refused | not_dispatchable. Pure."""
    role, action = row.get("role"), row.get("action")
    if action == "propose_entry":
        why = brackets_problem(row.get("proposal"))
        if why:
            return "refused", why, None
    if problems:
        return "refused", "invalid_row: " + "; ".join(problems[:3]), None
    disp = row.get("disposition") or {}
    if action == "propose_entry":
        if gate:
            return "refused", gate, None
        if row.get("label_source") != "live" or disp.get("route") != "submitted":
            return "not_dispatchable", f"record_only:{row.get('label_source')}/{disp.get('route')}", None
        if not leg_rostered:
            return "refused", f"desk_leg_not_rostered:{DESK_LEG}", None
        sym = str((row.get("proposal") or {}).get("symbol") or "")
        if leg_symbols is None or sym not in leg_symbols:
            return "refused", f"{R_SYMBOL}:{sym} (leg trades {leg_symbols})", None
        if cdr.desk_write.is_probe(row) and (carrying is None or set(carrying) - set(cdr.desk_write.PROBE_ACCOUNTS)):
            return "refused", f"probe_account_not_demo:{carrying}", None
        return "accepted", f"queued for {DESK_LEG}", None
    if row.get("label_source") != "live":
        return "not_dispatchable", f"label_source_{row.get('label_source')}", None
    apply_action = APPLY_ACTION.get((role, action))
    if apply_action is None:
        return "not_dispatchable", f"action_{role}/{action}", None
    if apply_action in rows_lib.ADVICE_ONLY_ACTIONS:    # operator 2026-10-28: advice only until the class's test passes
        return "not_dispatchable", rows_lib.ADVICE_ONLY_VERDICT, None
    if disp.get("route") != "recommended" or not row.get("intent_id"):
        return "not_dispatchable", f"route_{disp.get('route')}_intent_{bool(row.get('intent_id'))}", None
    leg = ((packet or {}).get("package") or {}).get("leg")
    if cdr.APPLICABLE.get((role, action)) == "desk" and leg != DESK_LEG:
        return "not_dispatchable", f"recommendation_only_on_strategy_trade:{action}", None
    conf = _num(row.get("judge_prior"))
    if conf is None or not 0.0 <= conf <= 1.0:
        return "refused", "judgement_confidence_missing (judge_prior)", None
    if not str(row.get("rationale") or "").strip():
        return "refused", "reason_missing (rationale)", None
    params = row.get("params") or {}
    plan = {"order_package_id": row["order_package_id"], "action": apply_action,
            "new_sl": _num(params.get("level")) if apply_action == "tighten_sl" else None,
            "new_tp": _num(params.get("level")) if apply_action == "move_tp" else None,
            "size_fraction": _num(params.get("frac")) if apply_action == "partial_close" else None,
            "review_id": row["decision_id"], "intent_id": row["intent_id"], "packet_sha": row.get("packet_sha"),
            "mandate": MANDATE_ID, "basis": "judgement", "confidence": conf,
            "reason": " ".join(str(row["rationale"]).split())[:300],
            "mechanics": ((packet or {}).get("mechanics") or {}).get("verdict")}
    return "dispatch", apply_action, plan


# --------------------------------------------------------------------------- seams

def _load_yaml(rel: str) -> Optional[Dict[str, Any]]:
    try:
        import yaml
        return yaml.safe_load((ROOT / rel).read_text()) or {}
    except Exception:  # noqa: BLE001 -- unreadable is its own state (fail closed for entries)
        return None


def _load_accounts() -> Optional[Dict[str, Any]]:
    """The accounts file the TRADER reads, through the canonical loader (``ACCOUNTS_YAML_PATH`` when set, else
    ``config/accounts.yaml``). DESK-SCAN-REAL-MONEY 2026-12-02: the VM's live accounts are at ``ACCOUNTS_YAML_PATH``
    (set 12-01), so reading the repo copy judged the gate on a roster the trader no longer uses. A missing, empty or
    unparseable file is None (fail closed for entries: the loader returns {} on any of them)."""
    try:
        from src.config.accounts_loader import load_accounts_dict
        errors: List[Dict[str, Any]] = []
        acc = load_accounts_dict(None, errors=errors)
    except Exception:  # noqa: BLE001 -- unreadable is its own state (fail closed for entries)
        return None
    return {"accounts": acc} if acc and not errors else None


def _leg_symbols() -> Optional[List[str]]:
    """The desk leg's ``symbols:`` (what its builder evaluates); None when unreadable."""
    cfg = ((_load_yaml("config/strategies.yaml") or {}).get("strategies") or {}).get(DESK_LEG)
    syms = cfg.get("symbols") if isinstance(cfg, dict) else None
    return [str(s) for s in syms] if isinstance(syms, list) else None


def _leg_rostered() -> bool:
    """The leg is configured in ``config/strategies.yaml``'s ``strategies:`` section (the file's
    only top-level key -- a top-level membership test can never be true)."""
    return DESK_LEG in ((_load_yaml("config/strategies.yaml") or {}).get("strategies") or {})


def _apply(plan: Dict[str, Any], evidence_rel: str) -> Dict[str, Any]:
    """Build the LiveReviewIntent and run the per-account apply. Never raises."""
    try:
        from scripts.ops import live_review_apply as lra
        from src.runtime import live_review_intent as lri

        db = lra._open_db()
        pkg = lra._get_package(db, plan["order_package_id"])
        if not pkg or pkg.get("status") != "open":
            return {"exit": 2, "detail": f"package {plan['order_package_id']} not open", "lines": []}
        strategies, accounts, cfg = lra._strategies(), lra._accounts(), lri.load_config()
        intent = lra.build_intent(
            pkg, new_sl=plan["new_sl"], review_id=plan["review_id"], market=lra.market_state(pkg, strategies),
            min_buffer_atr=lri.min_buffer_atr_from(cfg), mandate=plan["mandate"], evidence=evidence_rel,
            packet_sha=plan["packet_sha"], basis=plan["basis"], confidence=plan["confidence"],
            reason=plan["reason"], mechanics_verdict=plan["mechanics"], action=plan["action"],
            new_tp=plan["new_tp"], size_fraction=plan["size_fraction"])
        res = lra.run(intent, apply=True, db=db, accounts=accounts, strategies=strategies, review_cfg=cfg)
    except Exception as exc:  # noqa: BLE001 -- contained per row; retried (no halting)
        return {"exit": 3, "detail": f"apply did not run: {type(exc).__name__}: {exc}"[:300], "lines": []}
    lines = [f">>> {a['account_id']} [{a.get('account_class')}/{a.get('apply_mode')}]: {a.get('verdict')}"
             f" {a.get('level')} executed={bool(a.get('executed'))} -- {a.get('reason')}" for a in res.get("accounts", [])]
    return {"exit": int(res.get("exit", 0)), "detail": res.get("detail") or res.get("mandate_precondition"),
            "lines": lines[-20:], "applied": bool((res.get("writeback") or {}).get("applied"))}


def _flag(line: str) -> None:
    """ONE high-priority ping for a row that kept failing (Prime Directive rule 7: flag, keep trying).
    ``enqueue_trade_update`` routes it to the TRADES channel through ``src.runtime.telegram_channels``."""
    try:
        from src.runtime.execution_diagnostics import enqueue_trade_update
        enqueue_trade_update(symbol="desk", account="desk-intake", strategy=DESK_LEG, priority="high",
                             changes=[f"⚠️ desk intake: {line}"], source="desk")
    except Exception as exc:  # noqa: BLE001
        print(f">>> desk-intake: flag ping failed: {exc}")


# --------------------------------------------------------------------------- the pass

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


def _rows(text: str) -> List[Dict[str, Any]]:
    out = []
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and "_meta" not in r:
            out.append(r)
    return out


def _rel(p: Path) -> str:
    """The evidence path as the apply records it: repo-relative when under the checkout."""
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def run_pass(ref: str, *, apply: bool = True, git: Git = _git,
             apply_fn: Callable[[Dict[str, Any], str], Dict[str, Any]] = _apply,
             now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None,
             mandates_fn: Callable[[], Optional[Dict[str, Any]]] = lambda: _load_yaml("config/mandates.yaml"),
             leg_fn: Callable[[], bool] = _leg_rostered, flag_fn: Callable[[str], None] = _flag,
             accounts_fn: Callable[[], Any] = _load_accounts,
             symbols_fn: Callable[[], Optional[List[str]]] = _leg_symbols,
             rm_symbols_fn: Callable[[], Any] = lambda: _real_money_symbols(),
             packages_fn: Callable[[], Optional[Dict[str, List[Dict[str, Any]]]]] = lambda: rm_packages(),
             ping_fn: Optional[Callable[..., None]] = None) -> Dict[str, Any]:
    """Every new decision row at ``ref`` -> one recorded disposition. Returns the status written. A new scan
    ``propose_entry`` also gets ONE real-money disposition (DESK-SCAN-RM-ROUTE, :func:`run_scan_real_money`); the paper
    disposition above it is unchanged."""
    d = logs or log_dir()
    state_path, status_path, log_path = d / "intake_state.json", d / "intake_status.json", d / "intake.jsonl"
    accepted_path, pk_dir = d / "accepted_proposals.jsonl", d / "packets"
    seen_at = now_fn()
    status: Dict[str, Any] = {"pass_at": seen_at.isoformat(), "ref": ref, "apply": apply}
    rc, text = git("show", f"{ref}:{DECISIONS_PATH}")
    if rc != 0:
        status.update(state="could_not_read", detail=text[-200:], exit=3)
        _write_json(status_path, status)
        return status
    rows = [r for r in _rows(text) if r.get("decision_id")]
    status.update(state="read", rows=len(rows))
    state = _load(state_path)
    if state is None and not apply:
        state = {"seen": [], "intents": [], "pending": {}}  # a dry run classifies every row, writes no state
    if state is None:
        state = {"seeded_at": seen_at.isoformat(), "seeded_ref": ref,
                 "seen": sorted({r["decision_id"] for r in rows}), "intents": [], "pending": {}}
        _write_json(state_path, state)
        status.update(new=0, seeded=len(state["seen"]), exit=0)
        _write_json(status_path, status)
        return status
    seen, intents = set(state.get("seen") or []), set(state.get("intents") or [])
    pending: Dict[str, Any] = state.get("pending") or {}
    new = [r for r in rows if r["decision_id"] not in seen]
    status["new"] = len(new)
    schema = json.loads(cdr.DECISION_SCHEMA.read_text())
    accounts_doc = accounts_fn()
    gate, leg, leg_syms = entry_gate(mandates_fn(), accounts_doc), None, None
    carrying = carrying_accounts(accounts_doc)
    worst, handled = 0, set()
    rm_cands: List[Dict[str, Any]] = []
    for row in new:
        did = row["decision_id"]
        if did in handled:  # the same decision_id twice on the branch: handled once
            continue
        handled.add(did)
        first = _ts((pending.get(did) or {}).get("first_seen_at")) or seen_at
        if apply and (pending.get(did) or {}).get("deferred") and lri.deferred_step(pending[did], first, seen_at) == "wait":
            worst = max(worst, 3)                       # a venue-deferred action, not due again yet
            continue
        rec: Dict[str, Any] = {"decision_id": did, "role": row.get("role"), "action": row.get("action"),
                               "order_package_id": row.get("order_package_id"), "intent_id": row.get("intent_id"),
                               "ref": ref, "judged_at": row.get("judged_at"), "seen_at": first.isoformat()}
        pid = str(row.get("packet_id") or "")
        prc, ptext = git("show", f"{ref}:{PACKETS_PATH}/{pid}.json") if pid else (1, "no packet_id")
        packet: Optional[Dict[str, Any]] = None
        if prc == 0:
            try:
                packet = json.loads(ptext)
                pk_dir.mkdir(parents=True, exist_ok=True)
                (pk_dir / f"{pid}.json").write_text(ptext if ptext.endswith("\n") else ptext + "\n")
            except (ValueError, OSError):
                packet = None
        judged = _ts(row.get("judged_at"))
        problems: List[str] = []
        if packet is None and pid:
            verdict, detail, plan = "could_not_look", f"packet {pid} unreadable at {ref[:12]}", None
        elif judged and (first - judged).total_seconds() > STALE_S:
            verdict, detail, plan = "refused", f"stale_decision: judged {row.get('judged_at')}, first seen {first.isoformat()}", None
        else:
            problems = cdr.decision_problems(row, schema, pk_dir) if packet is not None else ["packet_id missing"]
            if leg is None:
                leg, leg_syms = leg_fn(), symbols_fn()
            verdict, detail, plan = classify(row, problems=problems, packet=packet, gate=gate, leg_rostered=leg,
                                             leg_symbols=leg_syms, carrying=carrying)
        if verdict == "dispatch" and row.get("intent_id") in intents:
            verdict, detail, plan = "refused", f"duplicate_intent:{row.get('intent_id')}", None
        if row.get("action") == "propose_entry" and verdict != "could_not_look":
            # DESK-SCAN-RM-ROUTE: whatever the paper verdict, a scan proposal is judged ONCE for the real-money book.
            rm_cands.append({"row": row, "first_seen_at": first.isoformat(),
                             "problems": problems,
                             "stale": detail if str(detail).startswith("stale_decision") else None})
        rec.update(verdict=verdict, detail=detail)
        if verdict == "dispatch" and plan is not None:
            if not apply:
                rec.update(verdict="would_dispatch", plan=plan)
            else:
                res = apply_fn(plan, _rel(pk_dir / f"{pid}.json"))
                done = now_fn()
                rec.update(verdict="dispatched" if res.get("exit") != 3 else "could_not_look", exit=res.get("exit"),
                           detail=res.get("detail"), lines=res.get("lines"), applied=res.get("applied"),
                           done_at=done.isoformat(), seen_to_done_s=round((done - first).total_seconds(), 1))
                if judged:
                    rec["judged_to_done_s"] = round((done - judged).total_seconds(), 1)
                if res.get("exit") == lri.EXIT_DEFERRED:
                    # The venue deferred (ALPACA-LIVE-MECHANICS 2026-11-06: us_equity closed): keep the decision
                    # pending and re-dispatch every DEFERRED_RETRY_S; never mark a deferral seen.
                    if lri.deferred_step(pending.get(did), first, done) != "expired":
                        att = int((pending.get(did) or {}).get("attempts") or 0) + 1
                        pending[did] = lri.deferred_pending(first, done, att, res.get("detail"))
                        worst = max(worst, 3)
                        if att == 1 or att % 10 == 0:
                            _append(log_path, dict(rec, verdict="deferred", attempts=att))
                        continue
                    rec["verdict"] = "expired"
                    flag_fn(f"{did} was deferred by the venue for {lri.DEFERRED_MAX_S // 3600} h "
                            f"({rec.get('detail')}); expired")
        if verdict == "accepted":
            if apply:
                _append(accepted_path, {"at": seen_at.isoformat(), "decision_id": did, "intent_id": row.get("intent_id"),
                                        "packet_id": pid, "packet_sha": row.get("packet_sha"), "ref": ref,
                                        "proposal": row.get("proposal"),
                                        **({"mechanics_probe": True} if cdr.desk_write.is_probe(row) else {})})
            else:
                rec["verdict"] = "would_accept"
        if rec["verdict"] == "could_not_look":
            worst = 3
            if (now_fn() - first).total_seconds() < RETRY_WINDOW_S:
                att = int((pending.get(did) or {}).get("attempts") or 0) + 1
                pending[did] = {"first_seen_at": first.isoformat(), "attempts": att}
                if att == 1 or att % 10 == 0:
                    _append(log_path, dict(rec, retrying=True, attempts=att))
                continue
            rec["verdict"] = "expired"
            if apply:
                flag_fn(f"{did} could not be handled for {RETRY_WINDOW_S // 60} min ({rec.get('detail')}); expired")
        if not apply:
            _append(log_path, dict(rec, dry_run=True))
            continue
        if rec["verdict"] == "dispatched" and row.get("intent_id"):
            intents.add(row["intent_id"])
        pending.pop(did, None)
        seen.add(did)
        _append(log_path, rec)
        dfeed.append_feed(dfeed.feed_row(row, packet, verdict=rec.get("verdict"), detail=rec.get("detail"), seen_at=first.isoformat()))
    rm_counts: Dict[str, int] = {}
    if rm_cands or state.get("rm_scan_pending"):
        try:
            rm_counts = run_scan_real_money(
                rm_cands, now=seen_at, apply=apply, log_path=log_path, accepted_path=accepted_path,
                auto=auto_release_mandate(mandates_fn()), rm_symbols_fn=rm_symbols_fn, packages_fn=packages_fn,
                accounts_doc=accounts_doc, state=state, ping_fn=ping_fn)
        except Exception as exc:  # noqa: BLE001 -- contained: the paper path above never depends on the real-money one
            rm_counts = {"scan_real_money_error": 1}
            print(f">>> desk-intake: scan real-money pass failed: {type(exc).__name__}: {exc}")
        if rm_counts.get("scan_release_waiting"):
            worst = max(worst, 3)
    if apply:
        state.update(seen=sorted(seen), intents=sorted(intents), pending=pending)
        _write_json(state_path, state)
    status.update(pending=len(pending), exit=worst, entry_gate=gate, scan_real_money=rm_counts)
    _write_json(status_path, status)
    return status


# --------------------------------------------------------------------------- the macro brief source (DESK-MACRO v2)
#: DESK-MACRO-DAILY v2 paper routing (operator 2026-11-26: "we know how to turn the trade recommendation from the macro
#: briefing into an order on a broker"; manager 26a: "(a) and (b) now"). The daily macro brief (comms/desk/macro/<day>.json
#: on main, written by desk_macro_write.py, which already refused a rule-breaking brief) is a SECOND source for the same
#: queue: each trade of a HEAD brief (one no later brief supersedes) is checked by THIS file's own rules -- both brackets,
#: the demo-floor entry_gate, the leg rostered, the symbol on the leg -- and an accepted one is queued for the claude_desk
#: leg exactly like a desk propose_entry. No new order path and no new gate: the leg, the coordinator and each account's
#: RiskManager decide everything after this, as for a desk proposal.
MACRO_DIR = ROOT / "comms" / "desk" / "macro"
#: The VM pulls main every ~5 min, so a brief is normally picked up minutes after it lands; a trade first seen more than
#: this long after its brief was judged is refused stale (the brief's prices are a day's close, its entries rest for days).
MACRO_STALE_S = 6 * 3600
MACRO_SOURCE = "desk_macro"


def macro_briefs(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Every readable desk_macro_brief on disk, minus any another brief supersedes (only the head of a day trades)."""
    out: List[Dict[str, Any]] = []
    for f in sorted((root or MACRO_DIR).glob("*.json")):
        try:
            b = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(b, dict) and str(b.get("schema") or "").startswith("desk_macro_brief") and b.get("brief_id"):
            out.append(dict(b, _path=_rel(f)))
    superseded = {str(b.get("supersedes")) for b in out if b.get("supersedes")}
    return [b for b in out if str(b["brief_id"]) not in superseded]


#: The brief's time exit (row MACRO-BRIEF-TO-EXECUTION, design docs/research/macro-brief-to-execution-2026-11-29.md s2.2:
#: "if neither bracket is hit, the trade closes at the end of bar horizon_bars after the fill"). The claude_desk leg closes a
#: package once its proposal's ``max_hold_min`` has passed since it opened (claude_desk.max_hold_verdict), but a brief
#: proposal carries ``horizon_bars`` (daily bars), not ``max_hold_min`` -- so until this the macro trades had NO time exit
#: (MEASURED 2026-11-29: pkg-e9983a4846504cb6, DMB-20261127T1350Z/T2, open on bybit_1 with max_hold_min None). A crypto
#: perp's daily bars are calendar days. An exchange-traded symbol's daily bars are trading days, rounded UP to whole weeks
#: so the close lands on the same weekday and time: the leg refuses an entry whose max-hold end falls while that market
#: is closed (strategy_signal_builders, market_closes_before_max_hold), so a fractional-week hold would refuse Friday-
#: to-Saturday spans. A proposal that already states max_hold_min keeps it.
MACRO_PERP_CLASSES = ("perp",)


def macro_max_hold_min(prop: Optional[Dict[str, Any]]) -> Optional[int]:
    """Minutes the claude_desk leg holds a macro trade before its time exit, from ``horizon_bars``. Pure; None = unknown."""
    if not isinstance(prop, dict) or prop.get("timeframe") != "1d":
        return None
    h = prop.get("horizon_bars")
    if not isinstance(h, int) or isinstance(h, bool) or h < 1:
        return None
    days = h if prop.get("venue_class") in MACRO_PERP_CLASSES else math.ceil(h / 5) * 7
    return int(days * 1440)


def macro_proposal(prop: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The proposal as queued for the leg: the brief's own, plus ``max_hold_min`` from its horizon when it has none."""
    if not isinstance(prop, dict):
        return prop
    if prop.get("max_hold_min") is not None:
        return prop
    mh = macro_max_hold_min(prop)
    return dict(prop, max_hold_min=mh) if mh is not None else prop


def macro_decision_id(brief_id: str, i: int) -> str:
    return f"{brief_id}/T{i + 1}"


def macro_classify(trade: Dict[str, Any], *, gate: Optional[str], leg_rostered: bool,
                   leg_symbols: Optional[List[str]]) -> Tuple[str, str]:
    """(verdict, detail) for one brief trade, by the same rules as a desk propose_entry. Pure."""
    prop = trade.get("proposal") if isinstance(trade, dict) else None
    why = brackets_problem(prop)
    if why:
        return "refused", why
    if gate:
        return "refused", gate
    if not leg_rostered:
        return "refused", f"desk_leg_not_rostered:{DESK_LEG}"
    sym = str((prop or {}).get("symbol") or "")
    if leg_symbols is None or sym not in leg_symbols:
        return "refused", f"{R_SYMBOL}:{sym} (leg trades {leg_symbols})"
    return "accepted", f"queued for {DESK_LEG} ({MACRO_SOURCE})"


# --------------------------------------------------------------------------- the real-money book (MACRO-REAL-MONEY-ROUTE)
#: Operator 2026-11-29 popup ~15:54Z (relayed by Manager Session 2026-11-29c), verbatim: "Grant it, per-trade approval
#: (Recommended)". Every new macro-brief trade is ALSO held for the operator's per-trade answer for the real-money book;
#: an APPROVE (comms/desk/macro/approvals.jsonl, written by scripts/ops/desk_macro_decisions.py answer with the operator's
#: verbatim quote) releases it into the SAME queue as a `real_money` row, which only the alias leg claude_desk_macro trades
#: (rostered on the real-money accounts + mirrors); a REJECT drops it; no answer before the entry window ends expires it.
#: The paper row is unchanged (operator Q1: "Keep paper fully automatic").
#: AUTO-RELEASE (row MACRO-DESK-AUTO-RELEASE; operator 2026-12-03 ~06:10Z, chat to Manager Session 2026-12-02c, verbatim:
#: "I want to set all of the desk decisions to automate it ... I should get pinged like for all other trading decisions,
#: but we're ready to let that go fully live, and those don't need my approval anymore before being sent to the broker").
#: While mandate MD-MACRO-BRIEF-ENTRY is GRANTED in config/mandates.yaml (``mandates:``, granted_by + granted_at, no
#: expired_at), a hold with no operator answer is RELEASED on the same pass into the same ``real_money`` row an approval
#: writes, with NO Approve / Reject ask; ONE info ping per release ("MACRO DESK -- auto-released to real money: ...").
#: Every other rule is unchanged: both brackets, not stale, symbol on the claude_desk_macro list, each account's
#: RiskManager. Two rules are added for the release: ONE POSITION PER SYMBOL (row MACRO-ONE-POSITION-PER-SYMBOL, operator
#: popup 2026-11-30 "Same trade, manage it (Recommended)": no release while the leg holds an open package on the symbol or
#: an earlier release on it is still pending in its entry window; an unreadable journal releases nothing that pass) and
#: BEST OF COMPETING (several holds on one symbol at once: only the best by the brief's own ranking, judge_prior then
#: expected_r_net, is released; the others are logged ``not_released`` with the reason). An operator answer that exists
#: still wins (approve releases, reject drops). With the mandate absent every line below behaves exactly as before.
#: MACRO-APPROVAL-DIRECT-PATH (operator 2026-11-29 ~21:41Z, verbatim: "We cannot be merging a PR for every one of those
#: trade decisions. We need to use the other sanction paths that we already designed"): each new hold gets ONE
#: Approve / Reject ask on the existing trade-approval path (src/runtime/trade_approvals.py ``macro_entry``: Telegram
#: buttons, the SPA approvals page, and the manager's relay through the ops channel's ``macro-approval`` action). The
#: answer is recorded VM-locally (runtime_logs/trade_approvals/macro_decisions.jsonl) and read here; approvals.jsonl
#: stays a backward-compatible SECOND source (answers already merged to main still release). A symbol off the
#: claude_desk_macro roster gets NO hold and no ask (release would refuse it anyway).
REAL_MONEY_LEG = "claude_desk_macro"
REAL_MONEY_BOOK = "real_money"
APPROVALS_PATH = MACRO_DIR / "approvals.jsonl"

#: RE-ISSUE (row MACRO-APPROVED-ROUTED-TO-DEMO, 2026-11-30; Manager 30d relaying the operator, verbatim "Re-approve both").
#: A released real-money row's package that EVERY account refused before placement (journal: status `rejected`, no
#: linked trade) burned the operator's approval: the leg treats the decision id as consumed, so the approval could
#: never execute. MEASURED 2026-11-30 14:54Z / 14:55Z: both approved BTC longs were refused slice_budget_exhausted on
#: bybit_2. Such a trade, still inside its entry window, is HELD AGAIN as attempt k (hold key ``<did>#r<k>``) with its
#: OWN operator ask (``<brief>/T<n>#r<k>``); only a new approval releases it, as row ``<did>#real_money#r<k>`` with the
#: original row's acceptance time, so the leg's entry window is the original one. A fresh id keeps the leg's
#: consumed-check intact. Re-issued at most MAX_ATTEMPTS - 1 times. A release that placed on ANY account is never
#: re-issued.
REISSUE_SEP = "#r"
MAX_ATTEMPTS = 3
AUTO_MANDATE_ID = "MD-MACRO-BRIEF-ENTRY"


def auto_release_mandate(mandates_doc: Any) -> Optional[Dict[str, Any]]:
    """The GRANTED MD-MACRO-BRIEF-ENTRY entry (under ``mandates:``, with granted_by and granted_at, no expired_at), else
    None. Anything unreadable grants nothing. Pure."""
    if not isinstance(mandates_doc, dict):
        return None
    for m in mandates_doc.get("mandates") or []:
        if (isinstance(m, dict) and m.get("id") == AUTO_MANDATE_ID and m.get("granted_by") and m.get("granted_at")
                and not m.get("expired_at")):
            return m
    return None


def _rank(brief: Dict[str, Any], i: int) -> Tuple[float, float]:
    """The brief's own ranking of trade ``i``: (judge_prior, expected_r_net); a missing number ranks last. Pure."""
    t = (brief.get("trades") or [])[i] if isinstance(brief, dict) else {}
    t = t if isinstance(t, dict) else {}
    jp, er = _num(t.get("judge_prior")), _num((t.get("proposal") or {}).get("expected_r_net"))
    return (jp if jp is not None else -math.inf, er if er is not None else -math.inf)


def rows_pending_release(accepted_path: Path, now: datetime) -> Dict[str, Dict[str, Any]]:
    """MACRO-APPROVE-RELEASE-MEMORY: rid -> {symbol, expires_at} for every ``real_money`` row in the queue file still inside the leg's entry
    window. The queue is the record of what was released (an operator approval, the mandate, a re-issue), so the one-position rule reads it
    directly and no release can be forgotten by the state file. A row the leg can no longer trade (window passed / unreadable) is left out. Pure."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        lines = accepted_path.read_text().splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("book") != REAL_MONEY_BOOK or not r.get("decision_id"):
            continue
        exp = cd_leg.expires_at(r)
        sym = (r.get("proposal") or {}).get("symbol")
        if exp is None or now >= exp or not sym:
            continue
        out[str(r["decision_id"])] = {"symbol": sym, "expires_at": exp.isoformat()}
    return out


def symbol_occupancy(packages: Optional[Dict[str, List[Dict[str, Any]]]], released: Dict[str, Any],
                     now: datetime) -> Optional[Dict[str, str]]:
    """symbol -> why the claude_desk_macro leg already holds it (MACRO-ONE-POSITION-PER-SYMBOL): an OPEN package, or an
    earlier auto-release still inside its entry window with no package yet (waiting for its entry to touch). A release
    whose packages were all refused or have closed frees the symbol. None when the journal could not be read. Pure."""
    if packages is None:
        return None
    occ: Dict[str, str] = {}
    for did, pkgs in packages.items():
        for p in pkgs:
            if str(p.get("status") or "") == "open" and p.get("symbol"):
                occ.setdefault(cd_leg.norm_symbol(p["symbol"]), f"open package for {did}")
    for rid, r in (released or {}).items():
        exp = _ts((r or {}).get("expires_at"))
        if exp is None or now >= exp or packages.get(rid):
            continue
        occ.setdefault(cd_leg.norm_symbol((r or {}).get("symbol")),
                       f"release {rid} pending its entry until {r.get('expires_at')}")
    return occ


#: MACRO-RELEASE-EV-THRESHOLD (operator 2026-12-03 ~13:23Z, popups, verbatim: "Okay, so I should change the structure here that it's not a
#: limited number? It's just a confidence score threshold that the macro desk gives us", threshold answer "Positive EV net of costs
#: (Recommended)"). The brief lists EVERY idea it scores (no fixed count); the auto-release sends to real money ONLY a trade whose
#: ``proposal.expected_r_net`` (the expected R after the full cost stack the brief already computes) is > 0. A value that is
#: missing, not a finite number or <= 0 is ``not_released`` with the reason, kept for grading and never placed; a missing value
#: never releases. An operator's own Approve still wins (their answer, not the mandate's). One bad entry never stops the others.
EV_RELEASE_FLOOR = 0.0

#: NT8-LIVE-RELEASE-NOW (Tier 3; operator 2026-12-06 ~14:15Z, verbatim: "Get NinjaTrader trading on live money now. No more
#: questions, no more options. ... I want NinjaTrader to be trading real money at whatever risk is necessary in order for
#: trades to be placed, and the desk ... It is not the risk manager. It is only deciding the trades for the accounts risk
#: manager to make decisions on. And the accounts risk manager should be allowing trades as long as we have enough cash in
#: the account to buy at least one"). For a symbol whose ONLY non-paper venues rostering claude_desk_macro are listed here,
#: ``expected_r_net`` is RECORDED but is NOT a release gate: the desk decides the trade, the account's RiskManager decides
#: whether it fits (NT8 futures size to one contract; the venue arbitrates margin). Every other check stays: both brackets,
#: not stale, entry window, one position per symbol, best-ranked per symbol. A symbol any other non-paper venue can trade
#: (bybit_2, alpaca_live, a prop leg) keeps the > 0 floor. VALUE: ``config/strategies.yaml`` ->
#: ``strategies.claude_desk_macro.ev_release_floor_exempt_venues``; this default applies when the key is absent, so main and
#: the VM agree. ``[]`` restores the floor for every venue (the rollback).
EV_RELEASE_FLOOR_EXEMPT_VENUES_DEFAULT: Tuple[str, ...] = ("ninjatrader",)
EV_EXEMPT_KEY = "ev_release_floor_exempt_venues"


def ev_release_floor_exempt_venues(strategies_doc: Any = None) -> Tuple[str, ...]:
    """The exempt venue list: the leg's ``ev_release_floor_exempt_venues`` when it is a list, else the code default. Pure
    given ``strategies_doc`` (read from config/strategies.yaml when None)."""
    doc = _load_yaml("config/strategies.yaml") if strategies_doc is None else strategies_doc
    cfg = ((doc or {}).get("strategies") or {}).get(REAL_MONEY_LEG) if isinstance(doc, dict) else None
    v = cfg.get(EV_EXEMPT_KEY) if isinstance(cfg, dict) else None
    if isinstance(v, list):
        return tuple(str(x).strip().lower() for x in v if str(x).strip())
    return EV_RELEASE_FLOOR_EXEMPT_VENUES_DEFAULT


def ev_floor_exempt(symbol: Any, accounts_doc: Any, venues: Optional[Tuple[str, ...]] = None) -> bool:
    """True when ``symbol``'s release is exempt from the EV floor (NT8-LIVE-RELEASE-NOW): at least one non-paper account
    rostering claude_desk_macro can trade it by venue capability, and EVERY such account's exchange is in ``venues``
    (default: :func:`ev_release_floor_exempt_venues`). Paper mirrors do not count. Unreadable accounts => False (the floor
    stands). Pure given its arguments."""
    acc = _accounts(accounts_doc)
    sym = str(symbol or "").strip()
    if not acc or not sym:
        return False
    vs = tuple(venues) if venues is not None else ev_release_floor_exempt_venues()
    if not vs:
        return False
    try:
        from src.config.venue_capability import venue_can_trade
    except Exception:  # noqa: BLE001  # allow-silent: no capability map => no exemption (the floor stands)
        return False
    exs = set()
    for v in acc.values():
        if not isinstance(v, dict) or REAL_MONEY_LEG not in (v.get("strategies") or []):
            continue
        if str(v.get("account_class") or "").lower() == "paper":
            continue
        ex = str(v.get("exchange") or "").lower()
        if venue_can_trade(sym, ex):
            exs.add(ex)
    return bool(exs) and exs <= set(vs)


def ev_release_check(brief: Dict[str, Any], i: int, accounts_doc: Any = None) -> Tuple[bool, str]:
    """(releasable, reason) for trade ``i`` of ``brief`` under the EV threshold. Pure; unreadable = not releasable."""
    try:
        t = (brief.get("trades") or [])[i]
        prop = t.get("proposal") if isinstance(t, dict) else None
    except (AttributeError, IndexError, TypeError):
        prop = None
    return proposal_ev_check(prop, accounts_doc)


def proposal_ev_check(prop: Any, accounts_doc: Any = None) -> Tuple[bool, str]:
    """(releasable, reason) for ONE proposal under the EV threshold (a macro brief trade and a scan decision share it:
    DESK-SCAN-RM-ROUTE reuses it unchanged, so the scan release is never looser than the macro one). A symbol only
    exempt venues trade (:func:`ev_floor_exempt`, NT8-LIVE-RELEASE-NOW) releases whatever its ``expected_r_net``. Pure."""
    if accounts_doc is not None and ev_floor_exempt((prop if isinstance(prop, dict) else {}).get("symbol"), accounts_doc):
        return True, ""
    er = _num((prop if isinstance(prop, dict) else {}).get("expected_r_net"))
    if er is None:
        return False, "ev_threshold: expected_r_net missing or not a finite number (a missing value never releases)"
    if er <= EV_RELEASE_FLOOR:
        return False, f"ev_threshold: expected_r_net {er} <= {EV_RELEASE_FLOOR} net of the full cost stack"
    return True, ""


def auto_release_plan(held: Dict[str, Any], by_id: Dict[str, Tuple[Dict[str, Any], int]],
                      approvals: Dict[Tuple[str, str], Dict[str, Any]], symbols: Optional[List[str]], now: datetime,
                      occupancy: Optional[Dict[str, str]], accounts_doc: Any = None) -> Dict[str, Tuple[str, str]]:
    """hold key -> (``release`` | ``not_released`` | ``wait``, detail) for every hold the mandate may release: no
    operator answer, brief still on disk, symbol on the leg list, both brackets, entry window open, and
    ``expected_r_net`` > 0 (ev_release_check; any other is ``not_released``). Per symbol only the best-ranked hold may release; a held symbol releases nothing; an unreadable journal waits. Pure."""
    cands: Dict[str, List[Tuple[Tuple[float, float], str]]] = {}
    out_ev: Dict[str, Tuple[str, str]] = {}
    for key in sorted(held):
        did, attempt = split_hold_key(key)
        bt = by_id.get(did)
        if bt is None:
            continue
        b, i = bt
        if approvals.get((str(b["brief_id"]), answer_trade(i, attempt))):
            continue                                  # an operator answer wins: the normal path resolves it
        trade = (b.get("trades") or [])[i]
        prop = trade.get("proposal") if isinstance(trade, dict) else None
        sym = str((prop or {}).get("symbol") or "")
        exp = _ts(held[key].get("expires_at"))
        if symbols is None or sym not in symbols or brackets_problem(prop) or (exp is not None and now >= exp):
            continue                                  # the normal path drops / expires it
        ev_ok, ev_why = ev_release_check(b, i, accounts_doc)
        if not ev_ok:
            out_ev[key] = ("not_released", ev_why)    # recorded and kept for grading; never placed, never competes
            continue
        cands.setdefault(cd_leg.norm_symbol(sym), []).append((_rank(b, i), key))
    out: Dict[str, Tuple[str, str]] = dict(out_ev)
    for sym, lst in cands.items():
        lst.sort(key=lambda x: (-x[0][0], -x[0][1], x[1]))
        best_rank, best = lst[0]
        if occupancy is None:
            for _, k in lst:
                out[k] = ("wait", "journal unreadable: could not look at the leg's open packages; retried next pass")
            continue
        held_by = occupancy.get(sym)
        for r, k in lst:
            if held_by:
                out[k] = ("not_released", f"one_position_per_symbol: {sym} already held ({held_by}); a repeat idea is "
                                          "managed on the open trade, never a second entry")
            elif k == best:
                out[k] = ("release", f"{AUTO_MANDATE_ID}: auto-released to {REAL_MONEY_LEG} (judge_prior {r[0]}, "
                                     f"expected_r_net {r[1]})")
            else:
                out[k] = ("not_released", f"competing_trade_ranked_lower: {best} released on {sym} (judge_prior "
                                          f"{best_rank[0]} / expected_r_net {best_rank[1]} vs {r[0]} / {r[1]})")
    return out


def _ping_auto_release(brief: Dict[str, Any], i: int, accounts: List[str]) -> None:
    """ONE info ping per auto-released real-money trade (TRADES channel, like every other trade update). Never raises."""
    try:
        from src.runtime.execution_diagnostics import enqueue_trade_update
        trade = (brief.get("trades") or [])[i]
        p = trade.get("proposal") or {}
        e = p.get("entry") or {}
        line = (f"MACRO DESK — auto-released to real money: {p.get('symbol')} {p.get('side')} entry "
                f"{e.get('type')} {e.get('level')} / SL {(p.get('stop') or {}).get('level')} / TP "
                f"{(p.get('tp') or {}).get('level')}, brief {brief.get('brief_id')} T{i + 1} ({AUTO_MANDATE_ID})")
        enqueue_trade_update(symbol=str(p.get("symbol") or "?"), account=", ".join(accounts) or None,
                             strategy=REAL_MONEY_LEG, changes=[line], source="desk")
    except Exception as exc:  # noqa: BLE001 -- observability never blocks the release
        print(f">>> desk-intake: auto-release ping failed: {exc}")


def hold_key(did: str, attempt: int) -> str:
    return did if attempt <= 1 else f"{did}{REISSUE_SEP}{attempt}"


def split_hold_key(key: str) -> Tuple[str, int]:
    """``<did>`` -> (did, 1); ``<did>#r<k>`` -> (did, k). Pure."""
    base, sep, k = str(key).rpartition(REISSUE_SEP)
    if sep and base and k.isdigit() and int(k) >= 2:
        return base, int(k)
    return str(key), 1


def rm_decision_id(did: str, attempt: int) -> str:
    """The queue / package decision id of attempt ``attempt`` of a real-money trade."""
    return f"{did}#{REAL_MONEY_BOOK}" + (f"{REISSUE_SEP}{attempt}" if attempt > 1 else "")


def answer_trade(i: int, attempt: int) -> str:
    """The trade-approval answer key's trade part: ``T<n>`` or ``T<n>#r<k>``."""
    return f"T{i + 1}" + (f"{REISSUE_SEP}{attempt}" if attempt > 1 else "")


#: Why the last rm_packages() returned None (named in the auto-release wait alert); None after a good read.
RM_PACKAGES_ERROR: Optional[str] = None
#: Consecutive passes an auto-release waited on an unreadable journal before ONE Telegram flag; then every Nth.
AUTO_WAIT_FLAG_AT = 3
AUTO_WAIT_FLAG_EVERY = 20


def rm_packages() -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """decision_id -> the claude_desk_macro order packages carrying it ({status, linked_trade_id, close_reason,
    accepted_at, symbol}). None when the journal cannot be read (then nothing is re-issued: could not look); the
    cause is kept in RM_PACKAGES_ERROR."""
    global RM_PACKAGES_ERROR
    try:
        from src.units.db.database import Database
        from src.utils.paths import trade_journal_db_path
        path = Path(trade_journal_db_path())
        if not path.exists():           # never create a journal (Database() would): could not look
            RM_PACKAGES_ERROR = f"trade journal not found at {path}"
            return None
        pkgs = Database(db_path=str(path)).get_order_packages_by_strategy(REAL_MONEY_LEG)
    except Exception as exc:  # noqa: BLE001 -- could not look: no re-issue this pass
        RM_PACKAGES_ERROR = f"trade journal read raised {type(exc).__name__}: {exc}"[:240]
        return None
    RM_PACKAGES_ERROR = None
    out: Dict[str, List[Dict[str, Any]]] = {}
    for p in pkgs or []:
        meta = p.get("meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = None
        if not isinstance(meta, dict) or not meta.get("decision_id"):
            continue
        out.setdefault(str(meta["decision_id"]), []).append({
            "status": p.get("status"), "linked_trade_id": p.get("linked_trade_id"), "symbol": p.get("symbol"),
            "close_reason": p.get("close_reason"), "accepted_at": meta.get("accepted_at")})
    return out


def refused_before_placement(pkgs: Optional[List[Dict[str, Any]]]) -> bool:
    """True when there is at least one package and EVERY one was refused before placement on every account. Pure."""
    return bool(pkgs) and all(str(p.get("status") or "") == "rejected" and not p.get("linked_trade_id") for p in pkgs)


def _entry_window_end(brief: Dict[str, Any], trade: Dict[str, Any]) -> Optional[datetime]:
    try:
        from src.runtime import trade_approvals
        return trade_approvals.macro_expiry(brief, trade)
    except Exception:  # noqa: BLE001
        return None


def run_reissues(briefs: List[Dict[str, Any]], state: Dict[str, Any], *, now: datetime, apply: bool, log_path: Path,
                 packages: Optional[Dict[str, List[Dict[str, Any]]]], symbols: Optional[List[str]],
                 approvals: Dict[Tuple[str, str], Dict[str, Any]], auto: bool = False) -> Dict[str, int]:
    """Hold again every released real-money trade whose latest release every account refused before placement (see
    REISSUE_SEP). Also writes state["watch"]: the trades approved and still inside their entry window, so the VM's
    rows-watch keeps re-running the intake while a refusal could still arrive. Mutates state["held"]/["reissued"]."""
    counts: Dict[str, int] = {}
    held: Dict[str, Any] = state.setdefault("held", {})
    reissued: Dict[str, int] = state.setdefault("reissued", {})
    watch: List[str] = []
    for b in briefs:
        for i, trade in enumerate(b.get("trades") or []):
            did = macro_decision_id(str(b["brief_id"]), i)
            end = _entry_window_end(b, trade)
            if end is None or now >= end:
                continue
            k = max([1] + [a for a in range(2, MAX_ATTEMPTS + 1) if rm_decision_id(did, a) in (packages or {})
                           or hold_key(did, a) in held or reissued.get(did, 1) >= a])
            ans = approvals.get((str(b["brief_id"]), answer_trade(i, k)))
            if ans and ans.get("decision") == "approve":
                watch.append(hold_key(did, k))
            if packages is None or hold_key(did, k + 1) in held or k >= MAX_ATTEMPTS:
                continue
            last = packages.get(rm_decision_id(did, k))
            if not refused_before_placement(last):
                continue
            sym = str(((trade.get("proposal") or {}) if isinstance(trade, dict) else {}).get("symbol") or "")
            if symbols is None or sym not in symbols:
                continue
            nk = k + 1
            reasons = sorted({str(p.get("close_reason") or "?")[:60] for p in last})
            hv = "held_for_auto_release" if auto else "held_for_operator"
            counts[hv] = counts.get(hv, 0) + 1
            if apply:
                accepted_at = next((p.get("accepted_at") for p in last if p.get("accepted_at")), None)
                held[hold_key(did, nk)] = {"held_at": now.isoformat(), "brief_id": b.get("brief_id"),
                                           "expires_at": end.isoformat(), "attempt": nk,
                                           "window_at": accepted_at, "reissue_of": rm_decision_id(did, k)}
                reissued[did] = nk
                _append(log_path, {"decision_id": rm_decision_id(did, nk), "source": MACRO_SOURCE,
                                   "book": REAL_MONEY_BOOK, "role": "entry_generation", "action": "propose_entry",
                                   "seen_at": now.isoformat(), "verdict": hv,
                                   "detail": f"re-issue r{nk}: every account refused {rm_decision_id(did, k)} before "
                                             f"placement ({', '.join(reasons)}); "
                                             + (f"{AUTO_MANDATE_ID} releases it again" if auto
                                                else "needs the operator's approval again")
                                             + f" (entry window ends {end.isoformat()})"})
    state["watch"] = sorted(watch)
    return counts


def macro_approvals(path: Optional[Path] = None) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """(brief_id, "T<n>") -> the LATEST operator answer. Only rows by the operator, with a decision in approve|reject and
    a non-empty verbatim quote count; anything else is ignored (never an approval)."""
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    try:
        text = (path or APPROVALS_PATH).read_text()
    except OSError:
        return out
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if (isinstance(r, dict) and r.get("by") == "operator" and r.get("decision") in ("approve", "reject")
                and str(r.get("quote") or "").strip() and r.get("brief_id") and r.get("trade")):
            out[(str(r["brief_id"]), str(r["trade"]))] = r
    return out


def vm_macro_decisions() -> Dict[Tuple[str, str], Dict[str, Any]]:
    """The VM-local answers from the trade-approval path (Telegram / SPA / manager relay). Never raises."""
    try:
        from src.runtime import trade_approvals
        return trade_approvals.macro_decisions()
    except Exception:  # noqa: BLE001 -- could not look: the repo source still answers
        return {}


def merged_approvals(repo: Dict[Tuple[str, str], Dict[str, Any]],
                     vm: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """One answer per trade: the later of the repo answer (approvals.jsonl) and the VM-local one (by ``at``). Pure."""
    out = dict(repo)
    for k, v in vm.items():
        cur = out.get(k)
        if cur is None or str(v.get("at") or "") >= str(cur.get("at") or ""):
            out[k] = dict(v, channel=v.get("channel") or v.get("source"))
    return out


def _all_approvals() -> Dict[Tuple[str, str], Dict[str, Any]]:
    return merged_approvals(macro_approvals(), vm_macro_decisions())


#: venue_class -> the exchanges whose claude_desk_macro accounts carry it. NT8-FUTURES-ROUTING (2026-12-04): every non-perp used to
#: map to alpaca, so a futures trade named the alpaca accounts (which cannot trade it) and never nt8_live / nt8_sim (its paper twin).
#: Futures go to NinjaTrader (the only futures venue rostering the leg); IB stays listed for `future` so an IB account that rosters
#: the leg later is named too. Anything else (etf / equity) stays alpaca, unchanged.
REAL_MONEY_VENUE_EXCHANGES = {"perp": ("bybit",), "future": ("ninjatrader", "interactive_brokers"),
                              "futures_nt8": ("ninjatrader",)}


def real_money_accounts(accounts_doc: Any, venue_class: Optional[str]) -> List[str]:
    """Accounts rostering claude_desk_macro on the venue that trades this class (REAL_MONEY_VENUE_EXCHANGES; alpaca otherwise)."""
    acc = _accounts(accounts_doc) or {}
    exs = REAL_MONEY_VENUE_EXCHANGES.get(str(venue_class or ""), ("alpaca",))
    return sorted(k for k, v in acc.items() if isinstance(v, dict) and REAL_MONEY_LEG in (v.get("strategies") or [])
                  and str(v.get("exchange") or "").lower() in exs)


def _offer_macro(brief: Dict[str, Any], index: int, *, accounts: List[str], expires_at: datetime,
                 now: datetime, attempt: int = 1) -> Dict[str, Any]:
    try:
        from src.runtime import trade_approvals
        return trade_approvals.offer_macro(brief, index, accounts=accounts, expires_at=expires_at, leg=REAL_MONEY_LEG,
                                           now=now, attempt=attempt)
    except Exception as exc:  # noqa: BLE001 -- the hold stands; the next pass offers again
        return {"state": "error", "detail": f"{type(exc).__name__}: {exc}"[:200]}


def macro_entry_expires(brief: Dict[str, Any], trade: Dict[str, Any]) -> Optional[datetime]:
    """When an unanswered real-money hold lapses: the entry window (good_till_bars daily bars, trading days rounded to
    calendar days) plus one day, from the brief's judged_at. None when unreadable (then MACRO_STALE_S applies)."""
    judged = _ts(brief.get("judged_at"))
    gt = ((trade.get("proposal") or {}).get("entry") or {}).get("good_till_bars") if isinstance(trade, dict) else None
    if judged is None or not isinstance(gt, int) or isinstance(gt, bool) or gt < 1:
        return None
    from datetime import timedelta
    return judged + timedelta(days=math.ceil(gt * 7 / 5) + 1)


def _real_money_symbols():
    """What ``claude_desk_macro`` may send to real money: every symbol a real-money account rostering it can trade by venue
    capability (``LegEligibleSymbols``: crypto on bybit_2, equities/ETFs on alpaca_live, futures on nt8_live) plus the leg's
    declared ``symbols:``; only the declared list when the live roster could not be read (operator 2026-12-02 "everything we
    can trade"; 2026-11-04 an account configures strategies, never symbols). Set-like (``sym in x``); None when the leg's list
    is unreadable (fail closed)."""
    cfg = ((_load_yaml("config/strategies.yaml") or {}).get("strategies") or {}).get(REAL_MONEY_LEG)
    syms = cfg.get("symbols") if isinstance(cfg, dict) else None
    if not isinstance(syms, list):
        return None
    try:
        from src.config.accounts_loader import effective_accounts, load_accounts_dict
        from src.config.venue_capability import LegEligibleSymbols
        accounts, source = effective_accounts(load_accounts_dict())
        return LegEligibleSymbols(REAL_MONEY_LEG, [str(x) for x in syms], accounts, derive=source == "live_config")
    except Exception:  # noqa: BLE001  # allow-silent: no readable accounts => the declared symbols only (the old behaviour)
        return [str(x) for x in syms]


def run_real_money_holds(briefs: List[Dict[str, Any]], state: Dict[str, Any], *, now: datetime, apply: bool,
                         log_path: Path, accepted_path: Path, approvals: Dict[Tuple[str, str], Dict[str, Any]],
                         symbols: Optional[List[str]], offer_fn: Optional[Callable[..., Dict[str, Any]]] = None,
                         accounts_doc: Any = None, auto: Optional[Dict[str, Any]] = None,
                         packages: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                         ping_fn: Optional[Callable[..., None]] = None) -> Dict[str, int]:
    """Resolve every held real-money macro trade against the operator's answers, then make sure every hold still
    standing has its ONE trade-approval ask (``offer_fn``; idempotent per brief/trade). Mutates state["held"].
    ``auto`` (the granted MD-MACRO-BRIEF-ENTRY entry): an unanswered hold is released by :func:`auto_release_plan`
    instead, with one ``ping_fn`` info ping per release and NO ask; releases are remembered in state["released"]."""
    by_id = {macro_decision_id(str(b["brief_id"]), i): (b, i) for b in briefs for i, _ in enumerate(b.get("trades") or [])}
    held: Dict[str, Any] = dict(state.get("held") or {})
    counts: Dict[str, int] = {}
    auto_pick: Dict[str, Tuple[str, str]] = {}
    # MACRO-APPROVE-RELEASE-MEMORY: every release is remembered (an operator approval too, mandate in force or not), and the queue rows
    # still in their entry window are merged in, so a release the state never recorded still holds its symbol.
    released: Dict[str, Any] = {k: v for k, v in (state.get("released") or {}).items()
                                if (_ts((v or {}).get("expires_at")) or now) > now}
    for rid, v in rows_pending_release(accepted_path, now).items():
        released.setdefault(rid, v)
    if auto:
        auto_pick = auto_release_plan(held, by_id, approvals, symbols, now, symbol_occupancy(packages, released, now),
                                      accounts_doc=accounts_doc)
    for key in sorted(held):
        h = held[key]
        did, attempt = split_hold_key(key)
        bt = by_id.get(did)
        verdict, detail = None, ""
        if bt is None:
            verdict, detail = "dropped", "brief superseded or gone"
        else:
            b, i = bt
            trade = (b.get("trades") or [])[i]
            ans = approvals.get((str(b["brief_id"]), answer_trade(i, attempt)))
            exp = _ts(h.get("expires_at"))
            ask_exp = _ts(h.get("ask_expires_at"))
            if ask_exp is not None and (exp is None or ask_exp < exp):
                exp = ask_exp                         # the ask's entry window ends the hold too
            prop = trade.get("proposal") if isinstance(trade, dict) else None
            sym = str((prop or {}).get("symbol") or "")
            if symbols is not None and sym not in symbols and not (ans and ans["decision"] == "reject"):
                verdict, detail = "dropped", f"symbol_not_in_real_money_leg:{sym} (no real-money hold for an off-list symbol)"
            elif ans and ans["decision"] == "reject":
                verdict, detail = "declined_by_operator", f"quote: {str(ans.get('quote'))[:120]}"
            elif ans and ans["decision"] == "approve":
                if exp is not None and now >= exp:
                    verdict, detail = "expired_awaiting_operator", f"approved after the entry window ({h.get('expires_at')})"
                elif symbols is None or sym not in symbols:
                    verdict, detail = "refused", f"symbol_not_in_real_money_leg:{sym}"
                else:
                    verdict, detail = "accepted_real_money", f"queued for {REAL_MONEY_LEG} on operator approval"
                    if apply:
                        _append(accepted_path, _release_row(b, i, trade, prop, h, did, attempt, now, {
                            k: ans.get(k) for k in ("at", "by", "channel", "source", "quote", "decision", "token")}))
                        released[rm_decision_id(did, attempt)] = {"symbol": sym, "expires_at": h.get("expires_at")}
            elif exp is not None and now >= exp:
                verdict, detail = "expired_awaiting_operator", f"no answer before {h.get('expires_at')}"
            elif key in auto_pick:
                act, detail = auto_pick[key]
                if act == "wait":
                    counts["auto_release_waiting"] = counts.get("auto_release_waiting", 0) + 1
                    continue
                verdict = "auto_released_real_money" if act == "release" else "not_released"
                if apply and act == "release":
                    _append(accepted_path, _release_row(b, i, trade, prop, h, did, attempt, now, {
                        "at": now.isoformat(), "by": "mandate", "source": "mandate", "mandate": AUTO_MANDATE_ID,
                        "decision": "approve", "quote": str(auto.get("source") or "")[:400] if auto else ""}))
                    released[rm_decision_id(did, attempt)] = {"symbol": sym, "expires_at": h.get("expires_at"),
                                                              "released_at": now.isoformat()}
                    (ping_fn or _ping_auto_release)(b, i, real_money_accounts(accounts_doc, (prop or {}).get("venue_class")))
        if verdict is None:
            continue
        counts[verdict] = counts.get(verdict, 0) + 1
        if apply:
            _append(log_path, {"decision_id": rm_decision_id(did, attempt), "source": MACRO_SOURCE,
                               "book": REAL_MONEY_BOOK,
                               "role": "entry_generation", "action": "propose_entry", "seen_at": now.isoformat(),
                               "verdict": verdict, "detail": detail})
            held.pop(key, None)
    if apply:
        state["released"] = released
    if apply and offer_fn is not None and not auto:      # under the mandate nothing is asked
        for key in sorted(held):
            did, attempt = split_hold_key(key)
            h, bt = held[key], by_id.get(did)
            if bt is None or h.get("ask_token"):
                continue
            b, i = bt
            prop = ((b.get("trades") or [])[i] or {}).get("proposal") or {}
            exp = _ts(h.get("expires_at")) or now
            kw = {"attempt": attempt} if attempt > 1 else {}
            res = offer_fn(b, i, accounts=real_money_accounts(accounts_doc, prop.get("venue_class")), expires_at=exp,
                           now=now, **kw) or {}
            if res.get("token"):
                h.update(ask_token=res["token"], ask_expires_at=res.get("expires_at"))
                counts["asked_operator"] = counts.get("asked_operator", 0) + (res.get("state") == "offered")
            _append(log_path, {"decision_id": rm_decision_id(did, attempt), "source": MACRO_SOURCE,
                               "book": REAL_MONEY_BOOK,
                               "role": "entry_generation", "action": "propose_entry", "seen_at": now.isoformat(),
                               "verdict": "asked_operator" if res.get("token") else "ask_failed",
                               "detail": (f"trade_approvals {res.get('state')} token {res.get('token')} sent "
                                          f"{res.get('sent')} expires {res.get('expires_at')}") if res.get("token")
                               else f"ask not created ({res.get('detail')}); retried next pass"})
    state["held"] = held
    return counts


def _release_row(b: Dict[str, Any], i: int, trade: Dict[str, Any], prop: Optional[Dict[str, Any]], h: Dict[str, Any],
                 did: str, attempt: int, now: datetime, approval: Dict[str, Any]) -> Dict[str, Any]:
    """The ``real_money`` queue row of a released hold (operator approval or the mandate). Pure."""
    return {
        # a re-issue keeps the ORIGINAL acceptance time, so the leg's entry window is the original
        "at": (h.get("window_at") if attempt > 1 and h.get("window_at") else now.isoformat()),
        "decision_id": rm_decision_id(did, attempt),
        "intent_id": f"MI-{b['brief_id']}-T{i + 1}-RM" + (str(attempt) if attempt > 1 else ""),
        "book": REAL_MONEY_BOOK,
        **({"reissue_of": h.get("reissue_of"), "released_at": now.isoformat()}
           if attempt > 1 else {}),
        "packet_id": b.get("packet_path"), "packet_sha": b.get("packet_sha"), "ref": b.get("_path"),
        "source": MACRO_SOURCE, "brief_id": b.get("brief_id"), "proposal": macro_proposal(prop),
        "management": trade.get("management"),
        "approval": approval}


# --------------------------------------------------------------------------- scan desk -> real money (DESK-SCAN-RM-ROUTE)
#: Operator popup answer relayed verbatim by Manager Session 2026-12-04b (~08:31Z): "Yes, scan desk to real money
#: (Recommended)" (NinjaTrader account 1753042, nt8_live, must trade everything the desk can tell it to trade). A scan
#: proposal (hourly scan, event-trigger wake or area wake: all one intake) that passes the SAME release rule as a macro
#: brief trade is ALSO written to the ``real_money`` book, the row claude_desk_macro already trades on every real-money
#: account that rosters it (by VENUE capability: the leg's ``_real_money_symbols``) and on their mirrors. The paper row is
#: unchanged and DESK-13 (demo accounts only) still governs the paper leg claude_desk. The rule, mirrored from the macro path
#: and never looser: both brackets (brackets_problem), a row that validates against its packet, not stale, the symbol
#: tradable by a real-money venue (else paper only), ``expected_r_net`` finite and > 0 (proposal_ev_check, the macro
#: brief's own EV rule), one position per symbol on the real-money leg (symbol_occupancy) and, among several proposals on
#: one symbol in a pass, only the best by judge_prior then expected_r_net. The macro path has no evidence-provenance check
#: (only the EV rule), so none is invented here; the judge is told in DESK-BRIEF that the geometry prior is context only.
#: AUTHORIZATION: MD-MACRO-BRIEF-ENTRY is granted for macro-brief trades. A scan release needs that entry GRANTED and carrying
#: ``sources: [..., desk_scan]`` (the operator's popup above, transcribed into the entry by the manager's held PR; a lane never
#: writes it). Without it the scan proposal is recorded ``scan_held_mandate_scope`` and nothing reaches real money.
SCAN_SOURCE = "desk_scan"
V_SCAN_RELEASED = "scan_auto_released_real_money"
V_SCAN_NOT_RELEASED = "scan_not_released"
V_SCAN_PAPER_ONLY = "scan_paper_only"
V_SCAN_HELD = "scan_held_mandate_scope"
V_SCAN_WAIT = "scan_release_waiting"


def auto_release_covers_scan(mandate: Optional[Dict[str, Any]]) -> bool:
    """True when the GRANTED MD-MACRO-BRIEF-ENTRY entry lists ``desk_scan`` under ``sources``. Pure."""
    return isinstance(mandate, dict) and SCAN_SOURCE in [str(x) for x in (mandate.get("sources") or [])]


def scan_rank(row: Dict[str, Any]) -> Tuple[float, float]:
    """(judge_prior, expected_r_net) of a scan row; a missing number ranks last (the macro brief's own ranking). Pure."""
    jp = _num(row.get("judge_prior"))
    er = _num((row.get("proposal") or {}).get("expected_r_net")) if isinstance(row.get("proposal"), dict) else None
    return (jp if jp is not None else -math.inf, er if er is not None else -math.inf)


def scan_rm_classify(row: Dict[str, Any], *, problems: List[str], stale: Optional[str], rm_symbols: Any,
                     auto: Optional[Dict[str, Any]], accounts_doc: Any = None) -> Optional[Tuple[str, str]]:
    """(verdict, detail) for a scan ``propose_entry`` row's real-money release BEFORE the one-position check, or None when it
    passes every static rule (the caller then checks occupancy). verdict in scan_not_released | scan_paper_only |
    scan_held_mandate_scope. Pure. Order: probe, stale, validity, brackets, venue, EV, authorization."""
    prop = row.get("proposal")
    if cdr.desk_write.is_probe(row):
        return V_SCAN_NOT_RELEASED, "mechanics_probe: a probe never reaches real money"
    if stale:
        return V_SCAN_NOT_RELEASED, stale
    if problems:
        return V_SCAN_NOT_RELEASED, "invalid_row: " + "; ".join(problems[:3])
    why = brackets_problem(prop)
    if why:
        return V_SCAN_NOT_RELEASED, why
    sym = str((prop or {}).get("symbol") or "")
    if rm_symbols is None or sym not in rm_symbols:
        return V_SCAN_PAPER_ONLY, f"no_real_money_venue_for:{sym} (paper only)"
    ok, ev_why = proposal_ev_check(prop, accounts_doc)
    if not ok:
        return V_SCAN_NOT_RELEASED, ev_why
    if auto is None:
        return V_SCAN_HELD, f"{AUTO_MANDATE_ID} not granted: held, never released without it"
    if not auto_release_covers_scan(auto):
        return V_SCAN_HELD, (f"{AUTO_MANDATE_ID} is granted for macro-brief trades only (no `sources: [desk_scan]`): "
                             "held, not released")
    return None


def scan_real_money_accounts(accounts_doc: Any, symbol: str) -> List[str]:
    """Accounts rostering claude_desk_macro whose venue can trade ``symbol`` (the ping's account list). Pure given the doc."""
    try:
        from src.config.venue_capability import venue_can_trade
    except Exception:  # noqa: BLE001  # allow-silent: naming only
        return []
    acc = _accounts(accounts_doc) or {}
    return sorted(k for k, v in acc.items() if isinstance(v, dict) and REAL_MONEY_LEG in (v.get("strategies") or [])
                  and venue_can_trade(symbol, str(v.get("exchange") or "").lower()))


def _ping_scan_release(row: Dict[str, Any], accounts: List[str]) -> None:
    """ONE info ping per auto-released scan trade (TRADES channel). Never raises."""
    try:
        from src.runtime.execution_diagnostics import enqueue_trade_update
        p = row.get("proposal") or {}
        line = (f"SCAN DESK — auto-released to real money: {p.get('symbol')} {p.get('side')} entry "
                f"{(p.get('entry') or {}).get('type')} {(p.get('entry') or {}).get('level')} / SL "
                f"{(p.get('stop') or {}).get('level')} / TP {(p.get('tp') or {}).get('level')}, decision "
                f"{row.get('decision_id')} ({AUTO_MANDATE_ID})")
        enqueue_trade_update(symbol=str(p.get("symbol") or "?"), account=", ".join(accounts) or None,
                             strategy=REAL_MONEY_LEG, changes=[line], source="desk")
    except Exception as exc:  # noqa: BLE001 -- observability never blocks the release
        print(f">>> desk-intake: scan auto-release ping failed: {exc}")


def scan_release_row(row: Dict[str, Any], now: datetime, auto: Dict[str, Any]) -> Dict[str, Any]:
    """The ``real_money`` queue row of a released scan proposal: the SAME shape the macro release writes, so claude_desk_macro
    trades it unchanged. The entry window runs from the release. Pure."""
    did = str(row["decision_id"])
    return {"at": now.isoformat(), "decision_id": f"{did}#{REAL_MONEY_BOOK}",
            "intent_id": f"{row.get('intent_id') or did}-RM", "book": REAL_MONEY_BOOK, "source": SCAN_SOURCE,
            "packet_id": row.get("packet_id"), "packet_sha": row.get("packet_sha"), "scan_decision_id": did,
            "proposal": row.get("proposal"),
            "approval": {"at": now.isoformat(), "by": "mandate", "source": "mandate", "mandate": AUTO_MANDATE_ID,
                         "decision": "approve", "quote": str(auto.get("source") or "")[:400]}}


def run_scan_real_money(cands: List[Dict[str, Any]], *, now: datetime, apply: bool, log_path: Path, accepted_path: Path,
                        auto: Optional[Dict[str, Any]], rm_symbols_fn: Callable[[], Any],
                        packages_fn: Callable[[], Optional[Dict[str, List[Dict[str, Any]]]]], accounts_doc: Any,
                        state: Dict[str, Any], ping_fn: Optional[Callable[..., None]] = None) -> Dict[str, int]:
    """One recorded real-money disposition per scan ``propose_entry`` candidate (``{"row", "problems", "stale",
    "first_seen_at"}``), in the SAME intake.jsonl as the paper one (book real_money, source desk_scan). Releases the best per
    symbol; an unreadable journal waits and is retried (state["rm_scan_pending"]) until RETRY_WINDOW_S, never silently.
    Mutates ``state`` (rm_scan_pending, rm_scan_done, released). Idempotent per decision id."""
    counts: Dict[str, int] = {}
    done: List[str] = list(state.get("rm_scan_done") or [])
    pending: Dict[str, Any] = state.setdefault("rm_scan_pending", {})

    def log(did: str, verdict: str, detail: str, row: Dict[str, Any]) -> None:
        counts[verdict] = counts.get(verdict, 0) + 1
        if apply:
            _append(log_path, {"decision_id": f"{did}#{REAL_MONEY_BOOK}", "source": SCAN_SOURCE, "book": REAL_MONEY_BOOK,
                               "role": "entry_generation", "action": "propose_entry", "intent_id": row.get("intent_id"),
                               "seen_at": now.isoformat(), "verdict": verdict, "detail": detail})

    try:
        rm_symbols = rm_symbols_fn()
    except Exception:  # noqa: BLE001 -- unreadable = no real-money venue known (fail closed, named)
        rm_symbols = None
    queued_ids = set()
    try:
        for ln in accepted_path.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("book") == REAL_MONEY_BOOK:
                queued_ids.add(str(r.get("decision_id")))
    except OSError:
        pass
    work = list(cands) + [dict(p, retry=True) for p in pending.values() if isinstance(p, dict) and p.get("row")]
    ready: List[Dict[str, Any]] = []
    seen_ids = set(done)
    for c in work:
        row = c["row"]
        did = str(row.get("decision_id") or "")
        if not did or did in seen_ids:
            continue
        seen_ids.add(did)
        if f"{did}#{REAL_MONEY_BOOK}" in queued_ids:   # idempotent: a release already in the queue is never written twice
            pending.pop(did, None)
            done.append(did)
            continue
        first = _ts(c.get("first_seen_at")) or now
        if c.get("retry") and (now - first).total_seconds() >= RETRY_WINDOW_S:
            pending.pop(did, None)
            done.append(did)
            log(did, V_SCAN_NOT_RELEASED, f"expired: the real-money journal stayed unreadable for {RETRY_WINDOW_S // 60} min", row)
            continue
        early = scan_rm_classify(row, problems=c.get("problems") or [], stale=c.get("stale"), rm_symbols=rm_symbols, auto=auto,
                                 accounts_doc=accounts_doc)
        if early is not None:
            pending.pop(did, None)
            done.append(did)
            log(did, early[0], early[1], row)
        else:
            ready.append(dict(c, first_seen_at=first.isoformat()))
    ready.sort(key=lambda c: (tuple(-x for x in scan_rank(c["row"])), str(c["row"].get("decision_id"))))
    packages = packages_fn() if ready else None
    released = {**(state.get("released") or {}), **rows_pending_release(accepted_path, now)}
    occ = symbol_occupancy(packages, released, now) if ready else None
    taken: Dict[str, str] = {}
    for c in ready:
        row = c["row"]
        did = str(row["decision_id"])
        prop = row.get("proposal") or {}
        sym = cd_leg.norm_symbol(prop.get("symbol"))
        if occ is None:
            if apply:
                pending[did] = {"row": row, "problems": [], "stale": None, "first_seen_at": c["first_seen_at"]}
            log(did, V_SCAN_WAIT, f"journal unreadable ({RM_PACKAGES_ERROR or 'could not look'}): could not check one position "
                                  "per symbol; retried every pass", row)
            continue
        pending.pop(did, None)
        done.append(did)
        if sym in taken:
            log(did, V_SCAN_NOT_RELEASED, f"competing_trade_ranked_lower: {taken[sym]} released on {sym}", row)
        elif occ.get(sym):
            log(did, V_SCAN_NOT_RELEASED, f"one_position_per_symbol: {sym} already held ({occ[sym]}); a repeat idea is managed "
                                          "on the open trade, never a second entry", row)
        else:
            taken[sym] = did
            if apply and auto is not None:
                _append(accepted_path, scan_release_row(row, now, auto))
                exp = cd_leg.expires_at({"at": now.isoformat(), "proposal": prop}) or now
                state.setdefault("released", {})[f"{did}#{REAL_MONEY_BOOK}"] = {
                    "symbol": prop.get("symbol"), "released_at": now.isoformat(), "expires_at": exp.isoformat()}
                (ping_fn or _ping_scan_release)(row, scan_real_money_accounts(accounts_doc, str(prop.get("symbol") or "")))
            log(did, V_SCAN_RELEASED, f"{AUTO_MANDATE_ID}: released to {REAL_MONEY_LEG} (judge_prior {scan_rank(row)[0]}, "
                                      f"expected_r_net {scan_rank(row)[1]})", row)
    if apply:
        state["rm_scan_done"] = done[-2000:]
    return counts


def run_macro_pass(*, apply: bool = True, root: Optional[Path] = None,
                   now_fn: Callable[[], datetime] = _now, logs: Optional[Path] = None,
                   mandates_fn: Callable[[], Optional[Dict[str, Any]]] = lambda: _load_yaml("config/mandates.yaml"),
                   leg_fn: Callable[[], bool] = _leg_rostered,
                   accounts_fn: Callable[[], Any] = _load_accounts,
                   symbols_fn: Callable[[], Optional[List[str]]] = _leg_symbols,
                   approvals_fn: Callable[[], Dict[Tuple[str, str], Dict[str, Any]]] = _all_approvals,
                   rm_symbols_fn: Callable[[], Optional[List[str]]] = _real_money_symbols,
                   offer_fn: Optional[Callable[..., Dict[str, Any]]] = _offer_macro,
                   packages_fn: Callable[[], Optional[Dict[str, List[Dict[str, Any]]]]] = rm_packages,
                   ping_fn: Optional[Callable[..., None]] = None,
                   flag_fn: Callable[[str], None] = _flag) -> Dict[str, Any]:
    """Every new trade of every head macro brief -> one recorded disposition in intake.jsonl (source desk_macro).
    First start SEEDS every trade already on disk as seen, so no old brief ever trades. Returns the status written."""
    d = logs or log_dir()
    state_path, status_path = d / "intake_macro_state.json", d / "intake_macro_status.json"
    log_path, accepted_path = d / "intake.jsonl", d / "accepted_proposals.jsonl"
    seen_at = now_fn()
    briefs = macro_briefs(root)
    ids = [(b, i, macro_decision_id(str(b["brief_id"]), i)) for b in briefs for i, _ in enumerate(b.get("trades") or [])]
    status: Dict[str, Any] = {"pass_at": seen_at.isoformat(), "source": MACRO_SOURCE, "apply": apply,
                              "briefs": len(briefs), "trades": len(ids)}
    state = _load(state_path)
    if state is None and not apply:
        state = {"seen": []}
    if state is None:
        _write_json(state_path, {"seeded_at": seen_at.isoformat(), "seen": sorted(t[2] for t in ids)})
        status.update(new=0, seeded=len(ids), exit=0)
        _write_json(status_path, status)
        return status
    seen = set(state.get("seen") or [])
    new = [t for t in ids if t[2] not in seen]
    status["new"] = len(new)
    accounts_doc = accounts_fn()
    mandates_doc = mandates_fn()
    gate = entry_gate(mandates_doc, accounts_doc)
    auto = auto_release_mandate(mandates_doc)        # MACRO-DESK-AUTO-RELEASE: None = per-trade approval (unchanged)
    off_floor = cd_leg.off_floor_accounts(accounts_doc)
    leg, leg_syms = (leg_fn(), symbols_fn()) if new else (None, None)
    rm_syms = rm_symbols_fn()
    counts: Dict[str, int] = {}
    for b, i, did in new:
        trade = (b.get("trades") or [])[i]
        judged = _ts(b.get("judged_at"))
        if judged and (seen_at - judged).total_seconds() > MACRO_STALE_S:
            verdict, detail = "refused", f"stale_decision: judged {b.get('judged_at')}, first seen {seen_at.isoformat()}"
        else:
            verdict, detail = macro_classify(trade, gate=gate, leg_rostered=bool(leg), leg_symbols=leg_syms)
            if verdict == "accepted" and (off_floor is None or off_floor):
                # DESK-SCAN-REAL-MONEY: the paper route is automatic, so it may feed the claude_desk leg only while every
                # account rostering that leg is demo/paper; real money stays the per-trade approval below (unchanged).
                verdict, detail = "refused", f"{cd_leg.R_MACRO_PAPER_OFF_FLOOR}:{','.join(off_floor or ['accounts_unreadable'])}"
        intent = f"MI-{b['brief_id']}-T{i + 1}"
        rec = {"decision_id": did, "source": MACRO_SOURCE, "role": "entry_generation", "action": "propose_entry",
               "order_package_id": None, "intent_id": intent, "ref": b.get("_path"), "judged_at": b.get("judged_at"),
               "seen_at": seen_at.isoformat(), "verdict": verdict, "detail": detail}
        if verdict == "accepted":
            if apply:
                _append(accepted_path, {"at": seen_at.isoformat(), "decision_id": did, "intent_id": intent,
                                        "packet_id": b.get("packet_path"), "packet_sha": b.get("packet_sha"),
                                        "ref": b.get("_path"), "source": MACRO_SOURCE, "brief_id": b.get("brief_id"),
                                        "proposal": macro_proposal(trade.get("proposal")), "management": trade.get("management")})
            else:
                rec["verdict"] = "would_accept"
        counts[rec["verdict"]] = counts.get(rec["verdict"], 0) + 1
        if apply:
            _append(log_path, rec)
            dfeed.append_feed(dfeed.macro_feed_row(b, trade, i, decision_id=did, verdict=rec["verdict"], detail=detail, seen_at=seen_at.isoformat()))
            seen.add(did)
            # MACRO-REAL-MONEY-ROUTE: every new trade with both brackets is ALSO held for the operator's real-money answer.
            rm_sym = str((trade.get("proposal") or {}).get("symbol") or "")
            if (not brackets_problem(trade.get("proposal")) and not str(detail).startswith("stale_decision")
                    and rm_syms is not None and rm_sym in rm_syms):
                from datetime import timedelta as _td
                exp = macro_entry_expires(b, trade) or (seen_at + _td(days=1))   # unreadable window: one day
                held_now = state.setdefault("held", {})
                held_now[did] = {"held_at": seen_at.isoformat(), "brief_id": b.get("brief_id"),
                                 "expires_at": exp.isoformat()}
                hv = "held_for_auto_release" if auto else "held_for_operator"
                _append(log_path, {"decision_id": f"{did}#{REAL_MONEY_BOOK}", "source": MACRO_SOURCE,
                                   "book": REAL_MONEY_BOOK, "role": "entry_generation", "action": "propose_entry",
                                   "seen_at": seen_at.isoformat(), "verdict": hv,
                                   "detail": (f"{AUTO_MANDATE_ID} granted: released below unless one position per symbol "
                                              f"or a better-ranked trade on the symbol stops it (expires "
                                              f"{held_now[did]['expires_at']})") if auto else
                                   f"real money needs the operator's per-trade approval (expires {held_now[did]['expires_at']})"})
                counts[hv] = counts.get(hv, 0) + 1
    if apply:       # DESK-DECISIONS-CONSOLE-DIGEST: a head brief that proposed NO trade is a decision too (once per brief on the feed)
        for b in briefs:
            if not (b.get("trades") or []):
                dfeed.append_feed(dfeed.macro_no_trade_row(b, seen_at=seen_at.isoformat()))
    approvals = approvals_fn()
    packages = packages_fn()
    reiss = run_reissues(briefs, state, now=seen_at, apply=apply, log_path=log_path, packages=packages,
                         symbols=rm_syms, approvals=approvals, auto=bool(auto))
    rm = run_real_money_holds(briefs, state, now=seen_at, apply=apply, log_path=log_path, accepted_path=accepted_path,
                              approvals=approvals if state.get("held") else {},
                              symbols=rm_syms,
                              offer_fn=offer_fn, accounts_doc=accounts_doc, auto=auto, packages=packages,
                              ping_fn=ping_fn)
    for k, v in list(reiss.items()) + list(rm.items()):
        counts[k] = counts.get(k, 0) + v
    # No silent block (operator 2026-12-03 ~06:22Z: a bug gets a retry plus an alert): an auto-release that cannot see
    # the journal is retried on EVERY pass, named in intake.jsonl + the status file at once, and flagged on Telegram
    # (TRADES channel, high priority) once it repeats AUTO_WAIT_FLAG_AT passes, then every AUTO_WAIT_FLAG_EVERY.
    waiting = counts.get("auto_release_waiting", 0)
    streak = (int(state.get("auto_wait_streak") or 0) + 1) if waiting else 0
    alert = None
    if waiting:
        cause = RM_PACKAGES_ERROR if packages is None and RM_PACKAGES_ERROR else "trade journal unreadable"
        alert = (f"macro auto-release WAITING ({waiting} trade(s), pass {streak} in a row): could not read the "
                 f"{REAL_MONEY_LEG} packages to check one position per symbol -- {cause}; retried every pass")
        status["alert"] = alert
        print(f">>> desk-intake: {alert}")
        if apply and streak == 1:
            _append(log_path, {"decision_id": "macro-auto-release", "source": MACRO_SOURCE, "book": REAL_MONEY_BOOK,
                               "role": "entry_generation", "action": "propose_entry", "seen_at": seen_at.isoformat(),
                               "verdict": "auto_release_waiting", "detail": alert})
        if apply and (streak == AUTO_WAIT_FLAG_AT or (streak > AUTO_WAIT_FLAG_AT
                                                      and (streak - AUTO_WAIT_FLAG_AT) % AUTO_WAIT_FLAG_EVERY == 0)):
            flag_fn(alert)
            status["flagged"] = True
    if apply:
        state["auto_wait_streak"] = streak
    if apply:
        _write_json(state_path, dict(state, seen=sorted(seen)))
    status.update(verdicts=counts, held=len(state.get("held") or {}), watch=len(state.get("watch") or []), exit=0)
    # MACRO-APPROVE-RELEASE-MEMORY: the one-position-per-symbol memory is published (ids, symbols, windows; no prices, no sizes) so it can be
    # observed on the diag route desk_intake_macro_status instead of read off the VM disk.
    status["released"] = {k: {"symbol": (v or {}).get("symbol"), "expires_at": (v or {}).get("expires_at")}
                          for k, v in sorted((state.get("released") or {}).items())}
    if auto:
        status["auto_release"] = AUTO_MANDATE_ID
    _write_json(status_path, status)
    return status


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--ref", help="the pinned desk/decisions commit to read")
    ap.add_argument("--macro", action="store_true", help="read the macro briefs on disk instead of a desk/decisions ref")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--dry-run", action="store_true", help="classify only: no apply, no state change")
    a = ap.parse_args(argv)
    if a.macro == bool(a.ref):
        ap.error("exactly one of --ref or --macro")
    st = run_macro_pass(apply=bool(a.apply)) if a.macro else run_pass(a.ref, apply=bool(a.apply))
    print(json.dumps(st, default=str))
    return int(st.get("exit") or 0)


if __name__ == "__main__":
    sys.exit(main())
