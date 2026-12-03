#!/usr/bin/env python3
"""ops-flags rollover: warn at ~2,000 comments, switch to a successor PR at ~2,300 (never block anything).

Gates this adds or changes: none. This only ALERTS and SWITCHES; it blocks no merge, no trade and no pipeline.

WHY: the standing "ops-flags (do not merge)" PR is the wake channel every poster comments on (VM wake posters, the Actions
poller, alert-watch, research-watchdog, research-slo, reset-protocol-backup) and the manager subscribes to. GitHub refuses new
comments on an issue/PR with more than 2,500 comments ("Commenting is disabled on issues with more than 2500 comments").
#17895 hit that on 2026-12-03 (51 days after it was opened) and every wake went silent. Manager 12-02c asked for an automatic
rollover so it cannot silently kill the wakes again.

THE ONE SOURCE: ``scripts/research/research_watchdog.yaml`` ``ops_flags.pr_number`` (+ ``title``). The rollover edits that one line.

STEPS (each failure is a printed receipt line and a non-zero exit for the step that failed, never silent; the OLD PR keeps
working until the yaml change lands, so the worst case is the alert without the switch):
  count < WARN_AT                 -> nothing
  WARN_AT <= count < SWITCH_AT    -> one WARN comment on the current PR (deduped by marker)
  count >= SWITCH_AT              -> find or create the successor (draft PR, exact title, branch ops/flags-<date>), comment on
                                     the old PR naming it, retitle the old PR so the title lookup cannot return it, and rewrite
                                     ``ops_flags.pr_number`` in the working tree (the workflow then lands that one-line change).
  count unreadable                -> "could_not_look", exit 3: never read as 0.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
CFG = ROOT / "scripts" / "research" / "research_watchdog.yaml"
CAP = 2500
WARN_AT = 2000
SWITCH_AT = 2300
WARN_MARKER = "ops-flags-capacity-warn"
SWITCH_MARKER = "ops-flags-rollover"
RETIRED_TITLE = "ops-flags (retired, {cap}-comment cap; replaced by #{new})"

#: (method, path, body-or-None) -> (http-ok, parsed json). Injected by the tests.
Api = Callable[[str, str, Optional[dict]], Tuple[bool, Any]]


def decide(count: Optional[int]) -> str:
    """none | warn | switch | could_not_look. An unreadable count is never 0."""
    if count is None:
        return "could_not_look"
    if count >= SWITCH_AT:
        return "switch"
    if count >= WARN_AT:
        return "warn"
    return "none"


def read_cfg(path: Path = CFG) -> Dict[str, Any]:
    import yaml
    return (yaml.safe_load(path.read_text()) or {})["ops_flags"]


def write_pr_number(new: int, path: Path = CFG) -> bool:
    """Rewrite ONLY the ``pr_number:`` value (keeps the file's comments and layout). True if it changed."""
    text = path.read_text()
    out, n = re.subn(r"(?m)^(\s*pr_number:\s*)\d+", lambda m: f"{m.group(1)}{new}", text, count=1)
    if n != 1:
        raise RuntimeError("could not find exactly one ops_flags pr_number line")
    if out == text:
        return False
    path.write_text(out)
    return True


def gh_api(method: str, path: str, body: Optional[dict] = None) -> Tuple[bool, Any]:
    cmd = ["gh", "api", "-X", method, path]
    for k, v in (body or {}).items():
        cmd += ["-F" if isinstance(v, bool) else "-f", f"{k}={str(v).lower() if isinstance(v, bool) else v}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return False, r.stderr.strip()[:300]
    try:
        return True, json.loads(r.stdout or "null")
    except ValueError:
        return True, None


def _marker_present(api: Api, repo: str, pr: int, count: int, marker: str) -> Optional[bool]:
    """Is ``marker`` in the last 100 comments? None = could not look (then we do not post twice by guessing: caller posts)."""
    page = max(1, -(-count // 100))
    ok, rows = api("GET", f"repos/{repo}/issues/{pr}/comments?per_page=100&page={page}", None)
    if not ok or not isinstance(rows, list):
        return None
    return any(marker in str(r.get("body", "")) for r in rows)


def find_successor(api: Api, repo: str, title: str, current: int) -> Optional[int]:
    ok, rows = api("GET", f"repos/{repo}/pulls?state=open&per_page=100", None)
    if not ok or not isinstance(rows, list):
        return None
    cands = [int(p["number"]) for p in rows if p.get("title") == title and int(p["number"]) > current]
    return max(cands) if cands else 0


def create_successor(api: Api, sh: Callable[[List[str]], Tuple[int, str]], repo: str, title: str, current: int,
                     date: str, root: Path = ROOT) -> Optional[int]:
    """Branch ops/flags-<date> from origin/main with the two standing files, push, open a DRAFT PR with the exact title."""
    branch = f"ops/flags-{date}"
    slug = branch.replace("/", "-")
    landing = root / ".github" / "pr-landing" / f"{slug}.json"
    note = root / "comms" / "research" / "ops" / f"OPS-FLAGS-{date}.md"
    landing.parent.mkdir(parents=True, exist_ok=True)
    note.parent.mkdir(parents=True, exist_ok=True)
    landing.write_text(json.dumps({
        "tier": 1, "landing": "hold", "hold_reason": "operator_asked_to_hold",
        "hold_text": f"standing open draft PR titled '{title}' - replaces #{current} (2500-comment cap); the manager subscribes",
        "why": "standing wake-channel PR, docs only; never merged"}, indent=2) + "\n")
    note.write_text(f"# {title}\n\nStanding draft PR created by scripts/research/ops_flags_rollover.py; replaces #{current}, which neared "
                    "GitHub's 2500-comment limit. Never merge it. The PR number lives in "
                    "`scripts/research/research_watchdog.yaml` `ops_flags.pr_number`.\n")
    for cmd in (["git", "switch", "-c", branch, "origin/main"],
                ["git", "add", str(landing), str(note)],
                ["git", "-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                 "commit", "-q", "-m", f"ops-flags: standing PR replacing #{current} (never merge)"],
                ["git", "push", "-q", "-u", "origin", branch],
                ["git", "switch", "-"]):  # back to the branch the yaml edit + commit-to-main land from
        rc, out = sh(cmd)
        if rc != 0:
            print(f"::error::rollover: `{' '.join(cmd[:3])}` failed: {out[:200]}")
            return None
    ok, pr = api("POST", f"repos/{repo}/pulls", {"title": title, "head": branch, "base": "main", "draft": True,
                 "body": f"Standing wake-channel PR (never merge). Replaces #{current} (GitHub's 2500-comment cap). "
                         "Created by scripts/research/ops_flags_rollover.py.\n\n## Gates this adds or changes\nNone."})
    if not ok or not isinstance(pr, dict):
        print(f"::error::rollover: PR create failed: {pr}")
        return None
    return int(pr["number"])


def run(api: Api, sh: Callable[[List[str]], Tuple[int, str]], repo: str, date: str, cfg_path: Path = CFG,
        root: Path = ROOT) -> Dict[str, Any]:
    cfg = read_cfg(cfg_path)
    cur, title = int(cfg["pr_number"]), str(cfg["title"])
    ok, issue = api("GET", f"repos/{repo}/issues/{cur}", None)
    count = int(issue["comments"]) if ok and isinstance(issue, dict) and issue.get("comments") is not None else None
    action = decide(count)
    rec: Dict[str, Any] = {"pr": cur, "comments": count, "action": action, "changed": False}
    if action == "none" or action == "could_not_look":
        return rec
    if action == "warn":
        seen = _marker_present(api, repo, cur, count or 0, WARN_MARKER)
        if not seen:
            ok, _ = api("POST", f"repos/{repo}/issues/{cur}/comments", {"body": (
                f"ops-flags PR #{cur} has {count} comments; GitHub disables commenting at {CAP}. The rollover to a successor PR "
                f"happens automatically at {SWITCH_AT}.\n\n<!-- {WARN_MARKER} -->")})
            rec["warn_posted"] = bool(ok)
        return rec
    # switch
    succ = find_successor(api, repo, title, cur)
    if succ is None:
        rec["action"] = "could_not_look"
        return rec
    if succ == 0:
        succ = create_successor(api, sh, repo, title, cur, date, root)
        rec["created"] = succ is not None
        if succ is None:
            rec["action"] = "switch_failed"
            return rec
    rec["successor"] = succ
    ok, _ = api("POST", f"repos/{repo}/issues/{cur}/comments", {"body": (
        f"ops-flags rollover: #{cur} reached {count} comments (cap {CAP}). The standing PR is now #{succ}; subscribe to it. "
        f"The pr_number change lands via commit-to-main.\n\n<!-- {SWITCH_MARKER}:{succ} -->")})
    rec["comment_posted"] = bool(ok)
    ok, _ = api("PATCH", f"repos/{repo}/pulls/{cur}", {"title": RETIRED_TITLE.format(cap=CAP, new=succ)})
    rec["retitled_old"] = bool(ok)
    rec["changed"] = write_pr_number(succ, cfg_path)
    return rec


def _sh(cmd: List[str]) -> Tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    return r.returncode, (r.stdout + r.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--date", required=True, help="YYYYMMDD, names the successor branch")
    a = ap.parse_args(argv)
    rec = run(gh_api, _sh, a.repo, a.date)
    print(json.dumps(rec))
    if rec["action"] in ("could_not_look", "switch_failed"):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
