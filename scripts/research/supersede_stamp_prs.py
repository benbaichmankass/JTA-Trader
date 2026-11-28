#!/usr/bin/env python3
"""A new research-queue stamp PR SUPERSEDES the older open stamp PRs (RQ-STAMP-CONFLICT-FIXPATH, 2026-11-28).

MEASURED 2026-11-28 (am:OPS, 4 open stamp PRs #29877/#29869/#29880/#29882): a dispatcher run is ~26 min wall and re-arms
every ~7 min, so ~4 stamp PRs rewrite ``last_dispatched_at`` on overlapping units at once; one squash-merge makes the
rest DIRTY and the watchdog escalates ``conflicted_automation`` (14:45Z and 17:26Z). Dirty / unmerged stamps also read as
"undispatched" to anything that skips them (cadence-once a837-01 was stamped by 3 PRs).

Two steps around the dispatcher's stamp landing (``commit-to-main``, branch prefix ``automation/research-queue-stamp``):

* ``carry``  -- BEFORE the landing: for every open stamp PR, write the MAX stamp per unit (main + this run's stamps +
  every open stamp PR) into the working tree, so the new PR carries everything the older ones did. Only runs when this
  run already has stamp changes (a PR will be opened anyway; no churn PR when idle). A re-armed / deliberately cleared
  unit is never overwritten with an old stamp (same rule as ``dispatch_queue`` stranded adoption).
* ``close``  -- AFTER the landing, given the new PR url: close every OLDER open stamp PR whose units are all queue-only,
  readable, and already carried at the same or a later stamp by the new PR, with a comment naming the new one.

No halting: any failure (gh could not list, one PR unreadable, close refused) is printed and skipped; the old PR stays
open and the stamp lands regardless. Exit code is always 0.

Usage: supersede_stamp_prs.py carry|close [--queue-dir research/queue] [--new-pr URL] [--dry-run]
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "research"))
import dispatch_queue as dq  # noqa: E402

PREFIX = dq.STAMP_BRANCH_PREFIX
_QUEUE_FILE_RE = dq._QUEUE_FILE_RE
_STAMP_PATCH_RE = dq._STAMP_PATCH_RE
#: A stamp PR's own per-branch landing declarations (written by .github/actions/commit-to-main).
_OWN_LANDING_RE = re.compile(
    r"^\.github/(?:merge-slots/[^/]+\.json|pr-landing/[^/]+\.json|pr-automerge-requests/[^/]+\.txt)$")


def list_open_stamp_prs(api: Callable[[str], Any] = dq._gh_api_json) -> Optional[List[Dict[str, Any]]]:
    """[{number, ref, stamps: {uid: datetime|None}, queue_only: bool, readable: bool}] for every open stamp PR, or None
    when GitHub could not be asked. ``stamps[uid]`` is None when the patch carries no readable ``+last_dispatched_at``."""
    pulls = api("repos/{owner}/{repo}/pulls?state=open&per_page=100")
    if not isinstance(pulls, list):
        return None
    out: List[Dict[str, Any]] = []
    for pr in pulls:
        if not isinstance(pr, dict):
            continue
        ref = str(((pr.get("head") or {}).get("ref")) or "")
        num = pr.get("number")
        if not ref.startswith(PREFIX) or not isinstance(num, int):
            continue
        files = api(f"repos/{{owner}}/{{repo}}/pulls/{num}/files?per_page=100")
        if not isinstance(files, list):
            return None
        stamps: Dict[str, Optional[datetime]] = {}
        queue_only = True
        for f in files:
            if not isinstance(f, dict):
                continue
            m = _QUEUE_FILE_RE.match(str(f.get("filename") or ""))
            if not m:
                # commit-to-main adds three per-branch landing declarations to EVERY stamp PR (merge slot, landing
                # declaration, automerge request). MEASURED on #29907: 3 of 28 files. Counting them as "not queue-only"
                # kept every older PR open, so the first version closed nothing (run 46175246292, 2026-11-28).
                if not _OWN_LANDING_RE.match(str(f.get("filename") or "")):
                    queue_only = False
                continue
            sm = _STAMP_PATCH_RE.search(str(f.get("patch") or ""))
            stamps[m.group(1)] = dq._parse_ts(sm.group(1)) if sm else None
        out.append({"number": num, "ref": ref, "stamps": stamps, "queue_only": queue_only,
                    "readable": bool(stamps) and all(v is not None for v in stamps.values())})
    return out


def max_stamps(prs: List[Dict[str, Any]]) -> Dict[str, Tuple[datetime, int]]:
    """{uid -> (newest readable stamp, PR number)} across the open stamp PRs."""
    best: Dict[str, Tuple[datetime, int]] = {}
    for pr in prs:
        for uid, when in pr["stamps"].items():
            if when is not None and (uid not in best or when > best[uid][0]):
                best[uid] = (when, pr["number"])
    return best


def carry(queue_dir: Path, prs: List[Dict[str, Any]], *, dry_run: bool = False) -> Dict[str, str]:
    """Write the max open-PR stamp into the tree for every unit whose tree stamp is older. {uid: stamp written}."""
    import yaml
    written: Dict[str, str] = {}
    for uid, (when, num) in sorted(max_stamps(prs).items()):
        path = queue_dir / f"{uid}.yaml"
        try:
            raw = yaml.safe_load(path.read_text())
        except (OSError, yaml.YAMLError):
            print(f"supersede-stamp-prs: {uid}: unit file unreadable on this tree; not carried (PR #{num} stays open)")
            continue
        if not isinstance(raw, dict):
            continue
        cur = dq._parse_ts(raw.get("last_dispatched_at"))
        if cur is not None and cur >= when:
            continue
        if cur is None and (dq.rearm_marked(path) or dq.cleared_on_purpose(raw)):
            print(f"supersede-stamp-prs: {uid}: stamp is null by re-arm; not carrying PR #{num}'s old stamp")
            continue
        if dry_run:
            written[uid] = when.replace(microsecond=0).isoformat()
            continue
        err = dq._stamp(path, when)
        if err:
            print(f"supersede-stamp-prs: {uid}: could not carry stamp from PR #{num} ({err})")
            continue
        written[uid] = when.replace(microsecond=0).isoformat()
    return written


def superseded(queue_dir: Path, prs: List[Dict[str, Any]], new_number: int) -> List[Dict[str, Any]]:
    """The OLDER open stamp PRs the new one fully covers: queue-only, every unit's stamp readable, and the tree
    (which the new PR carries) holds the same or a later stamp for each."""
    import yaml
    out = []
    for pr in prs:
        if pr["number"] >= new_number or not pr["queue_only"] or not pr["readable"]:
            continue
        covered = True
        for uid, when in pr["stamps"].items():
            try:
                raw = yaml.safe_load((queue_dir / f"{uid}.yaml").read_text())
            except (OSError, yaml.YAMLError):
                covered = False
                break
            cur = dq._parse_ts(raw.get("last_dispatched_at")) if isinstance(raw, dict) else None
            if cur is None or when is None or cur < when:
                covered = False
                break
        if covered:
            out.append(pr)
    return out


def _tree_has_stamp_changes(queue_dir: Path) -> bool:
    p = subprocess.run(["git", "status", "--porcelain", "--", str(queue_dir)], capture_output=True, text=True)
    return p.returncode == 0 and bool(p.stdout.strip())


def _pr_number(url: str) -> Optional[int]:
    m = re.search(r"/pull/(\d+)", url or "")
    return int(m.group(1)) if m else None


def _close(num: int, new_number: int, repo: str) -> bool:
    cmd = ["gh", "pr", "close", str(num), "--comment",
           f"Closed by the research dispatcher (RQ-STAMP-CONFLICT-FIXPATH): superseded by #{new_number}. That PR carries the "
           "newest stamp per unit across main and every open stamp PR, including this one's. Nothing is lost."]
    if repo:
        cmd += ["--repo", repo]
    return subprocess.run(cmd, capture_output=True, text=True).returncode == 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Supersede older open research-queue stamp PRs.")
    ap.add_argument("mode", choices=["carry", "close"])
    ap.add_argument("--queue-dir", default=str(ROOT / "research" / "queue"))
    ap.add_argument("--new-pr", default="", help="close: url (or number) of the stamp PR just opened")
    ap.add_argument("--repo", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    qdir = Path(a.queue_dir)
    try:
        if a.mode == "carry" and not _tree_has_stamp_changes(qdir):
            print("supersede-stamp-prs: carry: this run has no stamp changes; nothing to consolidate")
            return 0
        prs = list_open_stamp_prs()
        if prs is None:
            print("supersede-stamp-prs: could not list open stamp PRs (could not look); nothing changed")
            return 0
        if a.mode == "carry":
            w = carry(qdir, prs, dry_run=a.dry_run)
            print(f"supersede-stamp-prs: carried {len(w)} newer stamp(s) from {len(prs)} open stamp PR(s): "
                  + ", ".join(f"{u}={s}" for u, s in sorted(w.items())))
            return 0
        new_number = _pr_number(a.new_pr) or (int(a.new_pr) if a.new_pr.isdigit() else None)
        if new_number is None:
            print("supersede-stamp-prs: close: no new stamp PR was opened; older PRs left as they are")
            return 0
        todo = superseded(qdir, prs, new_number)
        for pr in todo:
            if a.dry_run:
                print(f"supersede-stamp-prs: would close #{pr['number']} ({pr['ref']}) for #{new_number}")
            else:
                ok = _close(pr["number"], new_number, a.repo)
                print(f"supersede-stamp-prs: {'closed' if ok else 'could not close'} #{pr['number']} ({pr['ref']}) "
                      f"superseded by #{new_number}")
        for p in prs:
            if p["number"] < new_number and p not in todo:
                why = ("not queue-only" if not p["queue_only"] else "a stamp patch is unreadable" if not p["readable"]
                       else "the new PR does not carry a stamp it holds")
                print(f"supersede-stamp-prs: left open #{p['number']}: {why}")
    except Exception as exc:  # noqa: BLE001  # allow-silent: printed with the error, never blocks a stamp (nothing halts); old PRs stay open
        print(f"supersede-stamp-prs: error, nothing further changed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
