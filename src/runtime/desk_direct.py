"""DESK-DIRECT-DISPATCH: a desk decision reaches the trader WITHOUT the repo.

Operator 2026-12-06 (relayed by Manager Session 2026-12-06b), verbatim: "the fact that the macro desk decision reaches the
trader through the [repo] is a big no-no. It's not a code change, so it should not be going through PR, and it's creating
lots of latency ... The desk ops should be dispatching trades directly to the VM, not going through the repo. They need to be
logged and will eventually make it into the repo in the logs ... But no trade from the desk ops should be pushed through the
repo in order to get there."

The path (no new channel, no new secret): the desk session POSTs the ops channel's ``desk-dispatch`` action
(``POST /api/bot/ops/actions``, the proxy-injected ``X-Work-Store-Token``; ``scripts/ops/desk_macro_write.py write --direct``
does it). The ops runner calls :func:`dispatch_macro` on the trader's tree, which

1. re-validates the brief with the SAME validator the repo path uses (``desk_macro_write.problems``), against the packet,
   fetch and analysis files the POST carried (the repo copies are not needed on the VM);
2. writes the brief create-only into :func:`direct_dir` (``runtime_logs/desk/macro_direct/``, VM-local, never git) plus the
   files it cites under ``files/``, and appends one line to ``dispatch.jsonl`` (the log the repo mirror reads later);
3. nothing else: the live trader's rows-watch thread sees the new file (``macro_files`` lists this dir) and runs
   ``desk_intake --macro --apply`` under its own lock within seconds, exactly as for a brief that arrived by git-sync. Every
   release rule in desk_intake (evidence/EV floor, one position per symbol, the mandate, brackets) applies unchanged.

A brief later committed to the repo as a log carries the same brief_id; ``desk_intake.macro_briefs`` keeps ONE copy per
brief_id, so it never trades twice. Gates this adds: none (the validator and the intake rules are the existing ones).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

BRIEF_ID_RE = re.compile(r"^DMB-[0-9]{8}T[0-9]{4}Z$")
#: The repo-relative paths a brief may cite (packet_path / fetch_paths / analysis_paths): the macro packets dir only.
FILE_REF_RE = re.compile(r"^comms/desk/macro/packets/[A-Za-z0-9._-]+\.json$")
MAX_FILES = 12
LOG_NAME = "dispatch.jsonl"


def direct_dir(root: Optional[Path] = None) -> Path:
    """``<trader tree>/runtime_logs/desk/macro_direct`` (VM-local; desk_intake and the rows-watch read it)."""
    if root is not None:
        return Path(root)
    from src.utils.paths import repo_root
    return Path(repo_root()) / "runtime_logs" / "desk" / "macro_direct"


def structural_problems(params: Any) -> List[str]:
    """Cheap shape check for the web API (the full validator runs in the runner). Pure."""
    if not isinstance(params, dict):
        return ["params must be an object"]
    errs = [f"unknown param {k}" for k in params if k not in ("kind", "brief", "files")]
    if params.get("kind") != "macro_brief":
        errs.append("kind: macro_brief (the scan desk's rows still go through desk/decisions)")
    b = params.get("brief")
    if not isinstance(b, dict) or not BRIEF_ID_RE.match(str(b.get("brief_id") or "")):
        errs.append("brief: a desk_macro_brief object with brief_id DMB-YYYYMMDDTHHMMZ")
    files = params.get("files") if params.get("files") is not None else {}
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        errs.append(f"files: an object of at most {MAX_FILES} repo-relative path -> JSON object")
    else:
        for k, v in files.items():
            if not FILE_REF_RE.match(str(k)) or not isinstance(v, dict):
                errs.append(f"files[{k!r}]: must be comms/desk/macro/packets/<name>.json -> a JSON object")
    return errs


def _cited(b: Dict[str, Any]) -> List[str]:
    refs = [b.get("packet_path")] + list(b.get("fetch_paths") or []) + list(b.get("analysis_paths") or [])
    return [str(r) for r in refs if r]


def dispatch_macro(brief: Dict[str, Any], files: Dict[str, Any], *, root: Optional[Path] = None,
                   now: Optional[datetime] = None, problems_fn=None) -> Dict[str, Any]:
    """Validate and write ONE macro brief for the trader. ``{"exit", "detail", "path"?}``: 0 written, 1 refused (every
    problem listed); a repeat with the same brief_id and body is 0 again (idempotent, nothing re-written). Never raises on
    bad input."""
    now = now or datetime.now(timezone.utc)
    d = direct_dir(root)
    errs = structural_problems({"kind": "macro_brief", "brief": brief, "files": files})
    if errs:
        return {"exit": 1, "detail": "refused: " + "; ".join(errs[:8])}
    missing = [r for r in _cited(brief) if r not in files]
    if missing:
        return {"exit": 1, "detail": f"refused: the brief cites files the POST did not carry: {missing[:6]}"}
    if problems_fn is None:
        from scripts.ops import desk_macro_write as dmw
        problems_fn = dmw.problems
    probs = problems_fn(brief, None, None, files.get(brief.get("packet_path")),
                        [files[r] for r in (brief.get("fetch_paths") or [])],
                        [files[r] for r in (brief.get("analysis_paths") or [])])
    if probs:
        return {"exit": 1, "detail": "refused by desk_macro_write.problems: " + "; ".join(str(p) for p in probs[:12])}
    bid = str(brief["brief_id"])
    out = d / f"{bid}.json"
    body = json.dumps(brief, indent=1) + "\n"
    d.mkdir(parents=True, exist_ok=True)
    if out.exists():
        same = out.read_text() == body
        return {"exit": 0 if same else 1, "path": str(out), "idempotent": same,
                "detail": f"already dispatched: {bid}" if same else
                f"refused: {bid} was already dispatched with a different body (a correction is a new brief with `supersedes`)"}
    fdir = d / "files"
    fdir.mkdir(parents=True, exist_ok=True)
    for ref, doc in files.items():
        p = fdir / Path(ref).name
        if not p.exists():
            p.write_text(json.dumps(doc) + "\n")
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(body)
    tmp.replace(out)                       # atomic: the watcher never reads a half-written brief
    with (d / LOG_NAME).open("a") as fh:
        fh.write(json.dumps({"at": now.isoformat(), "brief_id": bid, "judged_at": brief.get("judged_at"),
                             "trades": len(brief.get("trades") or []), "path": out.name,
                             "files": sorted(files), "mirrored_to_repo": False}) + "\n")
    return {"exit": 0, "path": str(out),
            "detail": f"dispatched {bid} ({len(brief.get('trades') or [])} trades): the live trader's rows-watch runs "
                      "desk_intake --macro on it within seconds; read log_file?name=desk_intake_macro_status"}
