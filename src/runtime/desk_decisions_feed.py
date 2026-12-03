"""DESK-DECISIONS-CONSOLE-DIGEST -- every desk decision on the console, and one daily Telegram digest line.

Operator, 2026-12-03 ~18:10Z, verbatim: *"let's do a console page and a daily digest"*. Every desk decision (scan, areas, macro; trade or
no_trade) is one line in ``runtime_logs/desk/decisions_feed.jsonl`` with the symbol/side, the best ALTERNATIVE's net R, the reason and the
packet link; ``GET /api/bot/desk/decisions`` serves it to the console; ``daily_digest_line`` builds the ONE line a day the rows watcher sends.
Real trades and approvals still ping at once through their own paths: nothing here touches them.

Report only: this reads the decision row the intake already validated, writes one VM-local line per decision_id and sends nothing else.
It adds no gate, no order path and no halting; every function that writes or sends never raises into the caller.

``best_alt`` is the best NON-CHOSEN alternative by ``mean_r`` -- the desk's own base-rate net-of-cost reading (the alternatives block of
the decision row), so for a ``no_trade`` it is the best entry that was passed over, and for a proposal it is the best thing it did not do.
A row with no alternatives has ``best_alt: null`` ("could not look"), never 0.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src.utils.paths import runtime_logs_dir

logger = logging.getLogger(__name__)

FEED_NAME = "decisions_feed.jsonl"
DIGEST_STATE_NAME = "decisions_digest_state.json"
DIGEST_KIND = "desk_daily_digest"
DIGEST_HOUR_UTC = 21          # the day's line goes out once, at or after this UTC hour
REASON_MAX = 360
PACKET_PATH = "comms/desk/packets"
PACKET_BRANCH = "desk/decisions"
_DID_SYMBOL = re.compile(r"^D[DP]-\d{8}T\d{4}Z-(?:scan|area|macro)?-?(?:[A-Za-z0-9]+-)?(?P<sym>[A-Z0-9]{2,12})-")


def feed_path() -> Path:
    return runtime_logs_dir() / "desk" / FEED_NAME


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if v == v and abs(v) != float("inf") else None


def _trigger(packet: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    meta = (packet or {}).get("meta") if isinstance(packet, Mapping) else None
    trig = (meta or {}).get("trigger") if isinstance(meta, Mapping) else None
    return trig if isinstance(trig, Mapping) else {}


def best_alternative(row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The best non-chosen alternative by mean_r, or None when the row carries no readable alternative (never a 0)."""
    best: Optional[Dict[str, Any]] = None
    for a in row.get("alternatives") or []:
        if not isinstance(a, Mapping) or a.get("chosen"):
            continue
        r = _num(a.get("mean_r"))
        if r is None:
            continue
        if best is None or r > best["mean_r"]:
            best = {"action": a.get("action"), "symbol": a.get("symbol"), "side": a.get("side"), "mean_r": round(r, 4),
                    "n": a.get("n"), "source": a.get("source")}
    return best


def feed_row(row: Mapping[str, Any], packet: Optional[Mapping[str, Any]], *, verdict: Optional[str], detail: Optional[str],
             seen_at: str) -> Dict[str, Any]:
    """One console line for one decision row. Pure. ``packet`` is the packet the row cites (may be None: could not look)."""
    did = str(row.get("decision_id") or "")
    prop = row.get("proposal") if isinstance(row.get("proposal"), Mapping) else {}
    trig = _trigger(packet)
    detail_t = trig.get("detail") if isinstance(trig.get("detail"), Mapping) else {}
    symbol = prop.get("symbol") or trig.get("symbol")
    if not symbol:
        m = _DID_SYMBOL.match(did)
        symbol = m.group("sym") if m else None
    side = prop.get("side")
    chosen = next((a for a in row.get("alternatives") or [] if isinstance(a, Mapping) and a.get("chosen")), None)
    pid = row.get("packet_id")
    rationale = str(row.get("rationale") or "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY")
    return {
        "decision_id": did, "judged_at": row.get("judged_at"), "seen_at": seen_at,
        "packet_kind": row.get("packet_kind"), "role": row.get("role"),
        "area": detail_t.get("area") or (row.get("area") if isinstance(row.get("area"), str) else None),
        "trigger_event": row.get("trigger_event"),
        "action": row.get("action"), "symbol": symbol, "side": side,
        "chosen_mean_r": _num((chosen or {}).get("mean_r")),
        "best_alt": best_alternative(row),
        "confidence": row.get("confidence"), "basis": row.get("basis"),
        "reason": rationale[:REASON_MAX] + ("…" if len(rationale) > REASON_MAX else "") if rationale else None,
        "packet_id": pid, "packet_path": f"{PACKET_PATH}/{pid}.json" if pid else None, "packet_branch": PACKET_BRANCH,
        "packet_url": f"https://github.com/{repo}/blob/{PACKET_BRANCH}/{PACKET_PATH}/{pid}.json" if (repo and pid) else None,
        "verdict": verdict, "verdict_detail": detail,
    }


def macro_feed_row(brief: Mapping[str, Any], trade: Mapping[str, Any], idx: int, *, decision_id: str, verdict: Optional[str],
                   detail: Optional[str], seen_at: str) -> Dict[str, Any]:
    """One console line for one macro-brief TRADE (the macro desk's decision). Pure."""
    prop = trade.get("proposal") if isinstance(trade.get("proposal"), Mapping) else {}
    pk = brief.get("packet_path")
    thesis = str(prop.get("thesis") or trade.get("thesis") or "").strip()
    return {
        "decision_id": decision_id, "judged_at": brief.get("judged_at"), "seen_at": seen_at, "packet_kind": "macro", "role": "entry_generation",
        "area": "macro", "trigger_event": None, "action": "propose_entry", "symbol": prop.get("symbol"), "side": prop.get("side"),
        "chosen_mean_r": _num(prop.get("expected_r_net")), "best_alt": best_alternative(trade), "confidence": trade.get("confidence"),
        "basis": "macro_brief", "reason": (thesis[:REASON_MAX] + ("…" if len(thesis) > REASON_MAX else "")) if thesis else None,
        "packet_id": brief.get("brief_id"), "packet_path": pk, "packet_branch": None, "packet_url": None, "verdict": verdict,
        "verdict_detail": detail, "brief_trade_index": idx,
    }


def macro_no_trade_row(brief: Mapping[str, Any], *, seen_at: str) -> Dict[str, Any]:
    """One console line for a macro brief that proposed NO trade (its ``no_trade_reason``). Pure."""
    why = str(brief.get("no_trade_reason") or "").strip()
    return {
        "decision_id": f"{brief.get('brief_id')}#no_trade", "judged_at": brief.get("judged_at"), "seen_at": seen_at, "packet_kind": "macro",
        "role": "entry_generation", "area": "macro", "trigger_event": None, "action": "no_trade", "symbol": None, "side": None,
        "chosen_mean_r": None, "best_alt": None, "confidence": None, "basis": "macro_brief",
        "reason": (why[:REASON_MAX] + ("…" if len(why) > REASON_MAX else "")) if why else None,
        "packet_id": brief.get("brief_id"), "packet_path": brief.get("packet_path"), "packet_branch": None, "packet_url": None,
        "verdict": "no_trade", "verdict_detail": None,
    }


def append_feed(entry: Mapping[str, Any], path: Optional[Path] = None) -> bool:
    """Append one line (once per decision_id). Never raises; False when nothing was written."""
    try:
        p = path or feed_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        did = entry.get("decision_id")
        if p.exists() and did:
            tail = p.read_text(encoding="utf-8")[-200_000:]
            if f'"decision_id": "{did}"' in tail:
                return False
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001  # allow-silent: a console feed must never break the intake
        logger.warning("desk_decisions_feed: append failed: %s: %s", type(exc).__name__, str(exc)[:120])
        return False


def read_feed(*, since: Optional[str] = None, limit: int = 200, path: Optional[Path] = None) -> Dict[str, Any]:
    """Newest-first lines with an explicit read_state: ``read`` / ``empty`` / ``could_not_look`` (never a collapsed 0)."""
    p = path or feed_path()
    out: Dict[str, Any] = {"read_state": "could_not_look", "rows": [], "population": "every desk decision row the intake has seen since the feed started",
                           "total": None}
    try:
        if not p.exists():
            out["read_state"] = "empty"
            out["total"] = 0
            return out
        rows: List[Dict[str, Any]] = []
        bad = 0
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                bad += 1
                continue
            if isinstance(r, dict):
                rows.append(r)
        out["total"], out["unparseable_lines"] = len(rows), bad
        rows.sort(key=lambda r: str(r.get("judged_at") or r.get("seen_at") or ""), reverse=True)
        if since:
            rows = [r for r in rows if str(r.get("judged_at") or r.get("seen_at") or "") >= since]
        out["rows"] = rows[: max(1, min(int(limit), 1000))]
        out["read_state"] = "read" if rows else "empty"
    except Exception as exc:  # noqa: BLE001  # allow-silent: reported as could_not_look with the reason
        out["why"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    return out


# ───────────────────────────── the one daily line ─────────────────────────────
def daily_digest_line(rows: Iterable[Mapping[str, Any]], day: str) -> str:
    """ONE line for UTC ``day`` (YYYY-MM-DD): counts by action and by area/kind, and the top near-miss (the passed-over entry whose best
    alternative net R was highest). Pure. 'no decisions' is said as such, never as a silent zero."""
    todays = [r for r in rows if str(r.get("judged_at") or r.get("seen_at") or "").startswith(day)]
    if not todays:
        return f"Desk {day}: no decisions recorded (feed read; nothing judged today)."
    by_action = Counter(str(r.get("action") or "?") for r in todays)
    by_area = Counter(str(r.get("area") or r.get("packet_kind") or "?") for r in todays)
    near = None
    for r in todays:
        alt = r.get("best_alt")
        if r.get("action") == "no_trade" and isinstance(alt, Mapping) and _num(alt.get("mean_r")) is not None:
            if near is None or alt["mean_r"] > near[1]["mean_r"]:
                near = (r, alt)
    acts = ", ".join(f"{n} {a}" for a, n in by_action.most_common())
    areas = ", ".join(f"{a} {n}" for a, n in by_area.most_common())
    line = f"Desk {day}: {len(todays)} decisions ({acts}); by area: {areas}."
    if near:
        r, alt = near
        line += (f" Top near-miss: {r.get('symbol') or '?'} {alt.get('side') or ''} {alt.get('mean_r'):+.2f}R net (n {alt.get('n')}) "
                 f"passed over, {str(r.get('reason') or 'no reason recorded')[:90]}")
    return line


def run_daily_digest(now: Optional[datetime] = None, *, feed: Optional[Path] = None, state_path: Optional[Path] = None,
                     send=None) -> Dict[str, Any]:
    """Send the previous-or-current UTC day's digest ONCE: at/after DIGEST_HOUR_UTC for today, or for yesterday if today's has not been
    sent and it is a new day before the hour (a restart or a late tick never drops a day, never sends two). Never raises."""
    now = now or datetime.now(timezone.utc)
    try:
        sp = state_path or (runtime_logs_dir() / "desk" / DIGEST_STATE_NAME)
        try:
            state = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        except ValueError:
            state = {}
        today = now.astimezone(timezone.utc).date().isoformat()
        yesterday = (now.astimezone(timezone.utc).date() - timedelta(days=1)).isoformat()
        last = state.get("last_sent_day")
        if now.astimezone(timezone.utc).hour >= DIGEST_HOUR_UTC:
            day = today
        elif last is not None and last < yesterday:
            day = yesterday                 # a missed day is sent once, late, never skipped
        else:
            return {"sent": False, "reason": "not_due"}
        if last and last >= day:
            return {"sent": False, "reason": "already_sent", "day": day}
        fd = read_feed(path=feed, limit=1000)
        if fd["read_state"] == "could_not_look":
            return {"sent": False, "reason": "feed_could_not_look", "why": fd.get("why")}
        line = daily_digest_line(fd["rows"], day)
        if send is None:
            from src.runtime.notify import send_telegram_direct

            def send(msg: str) -> bool:
                return bool(send_telegram_direct(msg, parse_mode=None, kind=DIGEST_KIND, channel="desk", priority="low",
                                                 dedup_key=f"{DIGEST_KIND}:{day}"))
        ok = send(line)
        if ok:
            state["last_sent_day"] = day
            state["last_sent_at"] = now.isoformat()
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        return {"sent": bool(ok), "day": day, "line": line}
    except Exception as exc:  # noqa: BLE001  # allow-silent: a digest must never break the watcher
        logger.warning("desk_decisions_feed: digest failed: %s: %s", type(exc).__name__, str(exc)[:120])
        return {"sent": False, "reason": "error", "why": f"{type(exc).__name__}: {str(exc)[:120]}"}


__all__ = ["feed_row", "macro_feed_row", "macro_no_trade_row", "append_feed", "read_feed", "best_alternative", "daily_digest_line", "run_daily_digest", "feed_path", "DIGEST_KIND"]
