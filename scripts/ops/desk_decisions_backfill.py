#!/usr/bin/env python3
# wiring: manual-only - a ONE-SHOT, run once by an operator-side ops exec on the VM after the feed ships (DESK-DECISIONS-CONSOLE-DIGEST); idempotent, so a re-run adds nothing.
"""One-shot backfill of the console's desk-decision feed (DESK-DECISIONS-CONSOLE-DIGEST; Manager 12-03c: "backfill ... so the operator sees history on day one").

Loads every row of ``comms/desk/decisions.jsonl`` at a ``desk/decisions`` ref (scan and area decisions) and every macro brief on disk (each trade, and
a brief with no trade) into ``runtime_logs/desk/decisions_feed.jsonl`` with ``backfilled: true``. The intake verdict/detail is joined from the VM's own
``runtime_logs/desk/intake.jsonl`` when it has the decision (last line per decision_id); otherwise ``verdict`` is null (we did not record one), never invented.
``seen_at`` is the decision's ``judged_at`` (the intake did not see it live). Idempotent: a decision_id already on the feed is skipped.

    python3 scripts/ops/desk_decisions_backfill.py --ref refs/live-review/desk/decisions [--dry-run]
    python3 scripts/ops/desk_decisions_backfill.py --macro-only

Report only: reads git objects and the intake log, writes only the feed. Never touches an order, a gate or a roster.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desk_intake as di  # noqa: E402

from src.runtime import desk_decisions_feed as dfeed  # noqa: E402


def intake_verdicts(path: Path) -> Dict[str, Dict[str, Any]]:
    """Last intake line per decision_id (verdict, detail); {} when the log is absent or unreadable (we could not look)."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        for ln in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("decision_id") and "#" not in str(r["decision_id"]):
                out[str(r["decision_id"])] = {"verdict": r.get("verdict"), "detail": r.get("detail")}
    except OSError:
        pass
    return out


def existing_ids(feed: Path) -> set:
    ids: set = set()
    try:
        for ln in feed.read_text(encoding="utf-8").splitlines():
            try:
                did = json.loads(ln).get("decision_id")
            except (ValueError, AttributeError):
                continue
            if did:
                ids.add(did)
    except OSError:
        pass
    return ids


def build(ref: Optional[str], macro: bool, verdicts: Dict[str, Dict[str, Any]], have: set) -> List[Dict[str, Any]]:
    """The feed lines to add (backfilled:true), skipping decision_ids in ``have``. Pure given the git/FS reads."""
    out: List[Dict[str, Any]] = []
    if ref:
        rc, text = di._git("show", f"{ref}:{di.DECISIONS_PATH}")
        if rc != 0:
            raise RuntimeError(f"could not read {di.DECISIONS_PATH} at {ref}: {text[-160:]}")
        for row in di._rows(text):
            did = row.get("decision_id")
            if not did or did in have:
                continue
            have.add(did)
            pid = str(row.get("packet_id") or "")
            packet = None
            if pid:
                prc, ptext = di._git("show", f"{ref}:{di.PACKETS_PATH}/{pid}.json")
                if prc == 0:
                    try:
                        packet = json.loads(ptext)
                    except ValueError:
                        packet = None
            v = verdicts.get(str(did)) or {}
            e = dfeed.feed_row(row, packet, verdict=v.get("verdict"), detail=v.get("detail"), seen_at=str(row.get("judged_at") or ""))
            out.append(dict(e, backfilled=True))
    if macro:
        for b in di.macro_briefs():
            trades = b.get("trades") or []
            if not trades:
                nt = dfeed.macro_no_trade_row(b, seen_at=str(b.get("judged_at") or ""))
                if nt["decision_id"] not in have:
                    have.add(nt["decision_id"])
                    out.append(dict(nt, backfilled=True))
            for i, trade in enumerate(trades):
                did = di.macro_decision_id(str(b["brief_id"]), i)
                if did in have:
                    continue
                have.add(did)
                v = verdicts.get(did) or {}
                out.append(dict(dfeed.macro_feed_row(b, trade, i, decision_id=did, verdict=v.get("verdict"), detail=v.get("detail"),
                                                     seen_at=str(b.get("judged_at") or "")), backfilled=True))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--ref", help="a desk/decisions ref or commit holding comms/desk/decisions.jsonl")
    ap.add_argument("--macro-only", action="store_true", help="backfill only the macro briefs on disk")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not a.ref and not a.macro_only:
        ap.error("--ref (scan/area rows + macro briefs) or --macro-only")
    feed = dfeed.feed_path()
    lines = build(None if a.macro_only else a.ref, True, intake_verdicts(di.log_dir() / "intake.jsonl"), existing_ids(feed))
    written = 0
    if not a.dry_run:
        feed.parent.mkdir(parents=True, exist_ok=True)
        with feed.open("a", encoding="utf-8") as fh:
            for e in lines:
                fh.write(json.dumps(e, sort_keys=True) + "\n")
                written += 1
    print(json.dumps({"would_add" if a.dry_run else "added": len(lines) if a.dry_run else written, "feed": str(feed),
                      "macro": True, "ref": None if a.macro_only else a.ref}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
