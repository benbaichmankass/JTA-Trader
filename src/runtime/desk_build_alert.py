"""DESK-AREA-BUILD-INTERRUPTED-ALERT -- one flag when a desk area's builds keep failing, while the pipeline keeps trying.

MEASURED 2026-12-03: every commodities_energy area build was killed for 14 h (41 of 41 from 2026-12-02 23:31Z to 12-03 13:24Z); the trigger labels
said ``interrupted`` / ``could_not_build`` each time and nothing paged anyone. Prime Directive rule 7: a pipeline that keeps failing sends ONE red flag
to the operator and keeps trying. This module reads the shared label log (``runtime_logs/desk/trigger_labels.jsonl``, each line names its ``area``),
counts each area's TRAILING run of failed builds, and flags once when the run reaches ``FLAG_AT`` consecutive failures, then again every
``REFLAG_EVERY`` more while it lasts. A build that lands (any label with a packet) ends the run. It adds no gate and halts nothing: the area
keeps building on every pass; this only reports. Every function that reads or sends never raises into the caller.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

#: Label dispositions that mean the area's build did not produce a landed packet.
FAILED = ("interrupted", "could_not_build", "could_not_commit", "could_not_post")
FLAG_AT = 2           # consecutive failed builds of one area before ONE flag
REFLAG_EVERY = 12     # while it keeps failing, one more flag per this many further failures
TAIL_LINES = 4000     # labels are an append-only log: only the tail matters for a trailing run
STATE_NAME = "build_failure_flag.json"


def trailing_failures(labels: List[Dict[str, Any]], area: str) -> int:
    """The area's trailing run of failed builds in ``labels`` (oldest first). A label with a landed ``packet_id`` ends it; a label that is neither
    a failure nor a landed packet (deduped, cooldown, caps: no build was attempted) is skipped. Pure."""
    n = 0
    for r in reversed(labels):
        if not isinstance(r, dict) or r.get("area") != area:
            continue
        if r.get("disposition") in FAILED:
            n += 1
        elif r.get("packet_id"):
            break
    return n


def should_flag(streak: int, flagged_at: int) -> bool:
    """True when the run just reached FLAG_AT (first flag) or is another REFLAG_EVERY failures past the last flag. ``flagged_at`` is the run length
    at the last flag of THIS run (0 = none). Pure."""
    if streak < FLAG_AT:
        return False
    return flagged_at == 0 or streak >= flagged_at + REFLAG_EVERY


def flag_text(area: str, streak: int, last: Optional[Dict[str, Any]]) -> str:
    why = str((last or {}).get("reason") or (last or {}).get("disposition") or "unknown")[:160]
    return (f"⚠️ desk area {area}: {streak} builds in a row did not land a packet (last: {(last or {}).get('disposition')}: {why}). "
            "The area keeps trying on every pass; nothing is halted.")


def read_labels(path: Path, tail: int = TAIL_LINES) -> Optional[List[Dict[str, Any]]]:
    """The last ``tail`` parseable label lines, or None when the file cannot be read (could not look, never 'no failures')."""
    try:
        lines = path.read_text().splitlines()[-tail:]
    except OSError:
        return None
    out: List[Dict[str, Any]] = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _send(text: str) -> bool:
    from src.runtime import telegram_channels
    return bool(telegram_channels.send("red_flag", text, parse_mode=None))


def check_areas(areas: List[str], labels_path: Path, state_dir: Path, *, send: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """Flag each area whose trailing failure run calls for it. ``state_dir/<area>/build_failure_flag.json`` remembers the run length at the last
    flag so one run flags once (a failed send is retried next pass). Returns {area: {streak, flagged}} plus ``read_state``. Never raises."""
    out: Dict[str, Any] = {"read_state": "read", "areas": {}}
    try:
        labels = read_labels(labels_path)
        if labels is None:
            out["read_state"] = "could_not_look"
            return out
        send = send or _send
        for area in areas:
            streak = trailing_failures(labels, area)
            sp = state_dir / area / STATE_NAME
            try:
                flagged_at = int(json.loads(sp.read_text()).get("flagged_at") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                flagged_at = 0
            if streak < FLAG_AT and flagged_at:
                flagged_at = 0                      # the run ended: the next one flags afresh
                _write(sp, 0)
            flagged = False
            if should_flag(streak, flagged_at):
                last = next((r for r in reversed(labels) if r.get("area") == area and r.get("disposition") in FAILED), None)
                try:
                    flagged = bool(send(flag_text(area, streak, last)))
                except Exception as exc:  # noqa: BLE001  # allow-silent: a failed send is retried on the next pass
                    logger.warning("desk-build-alert: flag for %s failed (%s: %s)", area, type(exc).__name__, str(exc)[:100])
                if flagged:
                    _write(sp, streak)
            out["areas"][area] = {"streak": streak, "flagged": flagged}
    except Exception as exc:  # noqa: BLE001  # allow-silent: an alert pass never breaks the trigger loop
        logger.warning("desk-build-alert: pass failed (%s: %s)", type(exc).__name__, str(exc)[:100])
        out["read_state"] = "could_not_look"
    return out


def _write(p: Path, flagged_at: int) -> None:
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"flagged_at": flagged_at}))
    except OSError as exc:
        logger.warning("desk-build-alert: state not written (%s)", exc)
