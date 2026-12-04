#!/usr/bin/env python3
"""JC-CA-04 (docs/audits/code-audit-2026-09-27.md §6, `A09-hold-merge-unenforced`,
operator decision 2026-09-28: "Post-merge alarm", option B only).

**The finding.** Nothing mechanical stops a session merging a Tier-2/3 PR
declared ``landing: "hold"`` in its ``.github/pr-landing/<slug>.json``: it can
be green on every required check, and merge tools are pre-allowed. `hold`
means "a human decides" — it is not itself enforced.

**This is the detector, not the gate.** Option A (a branch-protection /
CODEOWNERS block on TIER3_PATHS) would enforce it; the operator chose option B
only: catch it AFTER THE FACT and page loudly, cheap and non-disruptive,
rather than add merge friction to every legitimate human-approved Tier-2/3
PR. `.github/workflows/pr-landing-hold-merge-alarm.yml` runs this on every
push to `main`, finds the PR(s) associated with the pushed commit(s) via the
GitHub API, reads each one's `.github/pr-landing/<slug>.json` declaration
(read from the pushed tree — the file is committed by the branch, same as
`check_pr_landing.py` reads it pre-merge) and its GitHub PR reviews, and pages
the operator via the `send-ping` system-action (docs/claude/system-actions.md)
when a tier 2/3 `hold` PR merged with no human `APPROVED` review recorded.

**Recorded decisions are accepted (operator 2026-10-09, "Accept recorded
decisions"; pipeline item PI-20261004-GCFA5DOR-0005).** A human APPROVED review
was never how the manager merges: it merges Tier-2/3 PRs under a recorded
operator decision, or under the 2026-09-27 data-backed standing authorization
(CLAUDE.md § "Permission tiers"), and the alarm paged for every one (84 holds
in one week). A landing declaration may therefore carry::

    "recorded_decision": {
        "kind": "operator_decision" | "standing_authorization",
        "ref": "<checklist row id | pipeline id | repo path> ...",
        "evidence": "<repo path of the evidence record>"   # required for standing_authorization
    }

**A recorded approval on the PR itself is accepted too (manager 2026-11-12, option (b) of
PI-20261112-BOTPING-0001).** Until 2026-11-12 the ping this alarm opens never ran (the issue was
opened with GITHUB_TOKEN, which starts no workflow), so nobody noticed that it would page on every
legitimate manager merge: the operator's approvals are recorded in decision docs and popups, quoted
in the PR body, never as a GitHub review. Two machine-checkable forms are accepted, never free text:

  * a PR-body citation: a line ``Operator decision[s], <YYYY-MM-DD> <source> ...`` (bold allowed)
    whose line or next six lines say ``verbatim`` and quote the operator's words in quotes, or a line
    ``decision: <YYYY-MM-DD> <source> "<verbatim words>"``. Date, source and a quoted verbatim
    choice are all required; a line missing any one of them is not a citation;
  * the PR label ``operator-approved`` (applying a label needs repo write access, as merging does).

  * the PR label ``manager-merged`` (operator decision 2026-12-04 via Manager Session 2026-12-04a: "New
    'manager-merged' label ... only the manager applies it at merge time"). It records that the manager merged a
    held PR under its standing merge authority, so that expected merge does not page. It claims NO operator approval.
    Only the manager applies it, at merge time; a lane never applies it to its own PR.

A held PR merged with none of these, no resolving ``recorded_decision`` and no human APPROVED review
still pages.

It is accepted only if it RESOLVES -- a presence-only field would be cheaper
to lie to than to satisfy (docs/CLAUDE-RULES-CANONICAL.md § "WHAT ENFORCES THIS
RULE"). ``ref`` must contain at least one token naming a checklist row, a
pipeline item or an existing repo file; a ``standing_authorization`` must cite
2026-09-27 in ``ref`` and an ``evidence`` path that exists in the tree. A
citation that does not resolve is an ALARM like no citation at all. Anything
uncited still pages.

**Pure decision logic only — no network calls in this module.** The workflow
does every GitHub API call (finding the PR for a pushed commit, fetching the
declaration blob, fetching the reviews list) and hands the results to this
script as JSON, exactly the split `pr_mergeability.py` already uses ("the
policy is pure precisely so it is arguable HERE rather than against a live
queue").

**Three states, never collapsed** (docs/CLAUDE-RULES-CANONICAL.md §
"Collapsed states"): ``clean`` (no alarm — either out of scope, or a human
APPROVED review is on record), ``alarm`` (a real finding — page the
operator), ``unreadable`` (we could not establish one of the two facts this
needs — e.g. the declaration or the reviews list could not be fetched/parsed).
``unreadable`` must NEVER be read as `clean`: a post-merge page that silently
stays quiet because ITS OWN reads failed is the exact "desensitised alarm" bug
class docs/CLAUDE-RULES-CANONICAL.md's § "Green is not evidence" names.

Self-test:  python3 scripts/ops/pr_landing_hold_alarm.py --self-test
Real use:   python3 scripts/ops/pr_landing_hold_alarm.py \\
              --decl-json <path|MISSING|UNREADABLE> \\
              --reviews-json <path|UNREADABLE> \\
              --pr-number 13500 --pr-title "..."
Exit codes: 0 clean, 2 alarm (message on stdout), 3 unreadable, 1 self-test
failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

CLEAN = "clean"
ALARM = "alarm"
UNREADABLE = "unreadable"
STATES = (CLEAN, ALARM, UNREADABLE)

# Only these two landings are ever in scope. `landing: "self"` (R15,
# credential-backed self-land) and `landing: "mandate"` (R16, operator-armed
# mandate autoland) both already carry their own separation properties,
# checked pre-merge by check_pr_landing.py / check_mandate_autoland.py — this
# alarm is specifically for the THIRD case those checks do not enforce:
# `landing: "hold"`, which means "wait for a human" and is not itself wired
# to anything that waits.
_ALARM_LANDING = "hold"
_ALARM_TIERS = (2, 3)


@dataclass(frozen=True)
class Verdict:
    state: str
    reason: str
    pr_number: Optional[int] = None
    pr_title: Optional[str] = None

    def __post_init__(self) -> None:
        if self.state not in STATES:
            raise ValueError(f"state must be one of {STATES}, got {self.state!r}")

    def ping_message(self) -> str:
        if self.state != ALARM:
            raise ValueError("ping_message() is only defined for an ALARM verdict")
        title = f" ({self.pr_title})" if self.pr_title else ""
        pr = f"#{self.pr_number}" if self.pr_number is not None else "an unknown PR"
        return f"{pr}{title} merged with no recorded approval: {self.reason}"


def _is_human_approval(review: Dict[str, Any]) -> bool:
    if review.get("state") != "APPROVED":
        return False
    user = review.get("user") or {}
    if user.get("type") == "Bot":
        return False
    login = str(user.get("login") or "")
    return not login.endswith("[bot]")


_DECISION_KINDS = ("operator_decision", "standing_authorization")
_STANDING_AUTH_DATE = "2026-09-27"
_EVIDENCE_ROOTS = ("comms/", "docs/", "research/", "runtime_logs/")


def make_resolver(root: str = ".") -> Callable[[str], bool]:
    """Default resolver: does a token name a checklist row, a pipeline item
    or an existing repo file? Reads the tree under ``root`` only."""
    pipeline_ids: Optional[set] = None

    def _pipeline_ids() -> set:
        nonlocal pipeline_ids
        if pipeline_ids is None:
            pipeline_ids = set()
            d = os.path.join(root, "docs/claude/work/pipeline")
            try:
                for name in os.listdir(d):
                    with open(os.path.join(d, name), encoding="utf-8") as fh:
                        m = re.search(r'"id":\s*"([^"]+)"', fh.read())
                    if m:
                        pipeline_ids.add(m.group(1))
            except OSError:
                pass
        return pipeline_ids

    def _in_head_tree(path: str) -> bool:
        """Is ``path`` a FILE in the commit checked out under ``root``? Reads git TREE objects only
        (``git ls-tree``: no blob is read, so a blobless partial clone needs no network). The alarm
        workflow's checkout is SPARSE (the script, .github/pr-landing/, docs/claude/work/checklist|pipeline/),
        so a real research/ or comms/ path is absent from the working tree while present in the commit:
        #25799 paged on exactly that (run 43476136968). Operator decision 2026-11-13 "fix_a"
        (PR-ALARM-RESOLVER-FIX). Strict: blob entries only, the exact path, False on any git error."""
        import subprocess
        try:
            out = subprocess.run(["git", "-C", root, "ls-tree", "-z", "HEAD", "--", path],
                                 capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        if out.returncode != 0:
            return False
        for entry in out.stdout.split("\0"):
            meta, _, name = entry.partition("\t")
            if name == path and meta.split(" ")[1:2] == ["blob"]:
                return True
        return False

    def resolve(token: str) -> bool:
        token = token.strip().strip(".,;:()[]\"'`")
        if not token or ".." in token or token.startswith("/"):
            return False
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", token) and os.path.isfile(
                os.path.join(root, "docs/claude/work/checklist", token + ".json")):
            return True
        if re.fullmatch(r"(PI|BL|OI)-[A-Za-z0-9-]+", token) and token in _pipeline_ids():
            return True
        return "/" in token and (os.path.isfile(os.path.join(root, token)) or _in_head_tree(token))

    return resolve


def _recorded_decision(decl: Dict[str, Any],
                       resolve: Callable[[str], bool]) -> "tuple[bool, str]":
    """(accepted, why). ``why`` explains a rejection, or names the accepted citation."""
    rd = decl.get("recorded_decision")
    if rd is None:
        return False, ""
    if not isinstance(rd, dict) or rd.get("kind") not in _DECISION_KINDS:
        return False, f"recorded_decision.kind must be one of {_DECISION_KINDS}"
    ref = rd.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        return False, "recorded_decision.ref is empty"
    if not any(resolve(t) for t in re.split(r"[\s,;]+", ref)):
        return False, (f"recorded_decision.ref {ref!r} names no checklist row, "
                       "pipeline item or repo file that exists")
    if rd["kind"] == "standing_authorization":
        if _STANDING_AUTH_DATE not in ref:
            return False, (f"a standing_authorization must cite the {_STANDING_AUTH_DATE} "
                           "data-backed authorization in ref")
        ev = rd.get("evidence")
        if not (isinstance(ev, str) and ev.startswith(_EVIDENCE_ROOTS) and resolve(ev)):
            return False, ("a standing_authorization needs recorded_decision.evidence "
                           "= an existing evidence record path under comms/ docs/ research/ runtime_logs/")
    return True, f"{rd['kind']} {ref.strip()!r}"


APPROVED_LABEL = "operator-approved"
MANAGER_MERGED_LABEL = "manager-merged"   # applied ONLY by the manager at merge time; claims no operator approval
_DATE = r"\d{4}-\d{2}-\d{2}"
# The quoted operator choice is taken verbatim, however short. It was {3,} until 2026-11-26, when the operator's
# whole approval of #29091/#29165 was "Ok" (2 characters) and a correct citation read as no decision at all. The
# date, the source and the word "verbatim" (or a "decision:" line) still have to be there.
_QUOTE = r"[\"\u201c]([^\"\u201d\n]{2,})[\"\u201d]"
_BODY_HEADER = re.compile(r"(?im)^[ \t>*_-]*operator decisions?[*_]*\s*[,:]?\s*(" + _DATE + r")\s+([^\n,]{3,120})")
_BODY_DECISION_LINE = re.compile(r"(?im)^[ \t>*_-]*decision:\s*(" + _DATE + r")\s+(\S[^\n\"\u201c]{2,120}?)\s*" + _QUOTE)


def body_decision(body: Optional[str]) -> "tuple[bool, str]":
    """(accepted, citation). A PR-body operator-decision citation: date + source + quoted verbatim choice."""
    if not body:
        return False, ""
    m = _BODY_DECISION_LINE.search(body)
    if m:
        return True, f"decision: {m.group(1)} {m.group(2).strip()} \"{m.group(3)[:60]}\""
    for h in _BODY_HEADER.finditer(body):
        window = "\n".join(body[h.start():].splitlines()[:7])
        q = re.search(_QUOTE, window)
        if "verbatim" in window.lower() and q:
            return True, f"operator decision {h.group(1)} {h.group(2).strip()[:60]} \"{q.group(1)[:60]}\""
    return False, ""


def grade(
    decl: Optional[Dict[str, Any]],
    *,
    decl_unreadable: bool,
    reviews: Optional[List[Dict[str, Any]]],
    reviews_unreadable: bool,
    pr_number: Optional[int] = None,
    pr_title: Optional[str] = None,
    resolve: Optional[Callable[[str], bool]] = None,
    pr_body: Optional[str] = None,
    pr_labels: Optional[List[str]] = None,
    pr_meta_unreadable: bool = False,
) -> Verdict:
    """The whole policy. Pure — every input is already fetched.

    ``decl`` is the parsed `.github/pr-landing/<slug>.json` for the merged
    PR's branch (``None`` with ``decl_unreadable=False`` means the file
    genuinely does not exist — itself worth an alarm, since a merged PR with
    no declaration means the pre-merge guard was bypassed, not that nothing
    is wrong). ``decl_unreadable=True`` means the fetch/parse itself failed —
    graded ``unreadable``, never folded into either other state.
    """
    if decl_unreadable:
        return Verdict(UNREADABLE, "could not read the merged PR's "
                        ".github/pr-landing declaration",
                        pr_number, pr_title)
    if decl is None:
        return Verdict(
            ALARM,
            "no .github/pr-landing declaration exists for this branch — "
            "check_pr_landing.py should have refused this merge; the guard "
            "itself may have been bypassed",
            pr_number, pr_title,
        )
    tier = decl.get("tier")
    landing = decl.get("landing")
    if tier not in _ALARM_TIERS or landing != _ALARM_LANDING:
        return Verdict(
            CLEAN,
            f"tier={tier!r} landing={landing!r} — out of this alarm's scope "
            "(only tier 2/3 + landing: \"hold\" is checked; \"self\" and "
            "\"mandate\" carry their own pre-merge separation checks)",
            pr_number, pr_title,
        )
    # A resolving recorded decision needs no review, so check it BEFORE the
    # reviews list: an unreadable reviews fetch must not hide a valid citation.
    accepted, why = _recorded_decision(decl, resolve or make_resolver())
    if accepted:
        return Verdict(CLEAN, f"tier {tier} landing=hold, merged under a recorded {why}",
                       pr_number, pr_title)
    reject = why  # "" when no recorded_decision was supplied
    if APPROVED_LABEL in (pr_labels or []):
        return Verdict(CLEAN, f"tier {tier} landing=hold, merged with the {APPROVED_LABEL!r} label",
                       pr_number, pr_title)
    if MANAGER_MERGED_LABEL in (pr_labels or []):
        return Verdict(CLEAN, f"tier {tier} landing=hold, merged by the manager ({MANAGER_MERGED_LABEL!r} label)",
                       pr_number, pr_title)
    ok_body, cite = body_decision(pr_body)
    if ok_body:
        return Verdict(CLEAN, f"tier {tier} landing=hold, merged under a PR-body {cite}",
                       pr_number, pr_title)
    if reviews_unreadable or pr_meta_unreadable:
        return Verdict(UNREADABLE, "could not read the merged PR's "
                        + ("reviews list" if reviews_unreadable else "body/labels"),
                        pr_number, pr_title)
    if reviews is None:
        return Verdict(UNREADABLE, "no reviews payload supplied", pr_number, pr_title)
    if any(_is_human_approval(r) for r in reviews):
        return Verdict(
            CLEAN,
            f"tier {tier} landing=hold, but a human APPROVED review is on record",
            pr_number, pr_title,
        )
    return Verdict(
        ALARM,
        f"tier {tier} PR declared landing: \"hold\" merged with no human "
        "APPROVED review recorded"
        + (f" and its recorded_decision was rejected: {reject}" if reject else
           " and no resolving recorded_decision")
        + " (nor an operator-decision citation in the PR body or an 'operator-approved' label)",
        pr_number, pr_title,
    )


# ---------------------------------------------------------------------------
# SELF-TEST — same shape as pr_mergeability.py::_self_test: every case that
# has a direction asserts BOTH ways (the planted condition fires AND a clean
# input beside it stays quiet), because one direction alone only proves the
# check runs, never that it discriminates.
# ---------------------------------------------------------------------------
def _self_test(quiet: bool = False) -> "tuple[bool, List[str]]":
    fails: List[str] = []

    def check(label: str, cond: bool) -> None:
        if not cond:
            fails.append(label)
        elif not quiet:
            print(f"  ok   {label}")

    human_approval = [{"state": "APPROVED", "user": {"login": "benbaichmankass", "type": "User"}}]
    no_reviews: List[Dict[str, Any]] = []
    bot_approval = [{"state": "APPROVED", "user": {"login": "github-actions[bot]", "type": "Bot"}}]
    changes_requested = [{"state": "CHANGES_REQUESTED", "user": {"login": "benbaichmankass", "type": "User"}}]

    # --- the exact bug this exists to catch: tier 2/3 hold, no approval ----
    v = grade({"tier": 3, "landing": "hold"}, decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False)
    check("tier 3 + hold + zero reviews -> ALARM", v.state == ALARM)

    v = grade({"tier": 2, "landing": "hold"}, decl_unreadable=False,
              reviews=changes_requested, reviews_unreadable=False)
    check("tier 2 + hold + CHANGES_REQUESTED only -> ALARM (no APPROVED)", v.state == ALARM)

    # --- planted defect: a BOT's own approval must not count ----------------
    v = grade({"tier": 3, "landing": "hold"}, decl_unreadable=False,
              reviews=bot_approval, reviews_unreadable=False)
    check("tier 3 + hold + only a [bot] APPROVED review -> STILL ALARM "
          "(a bot approving itself is the self-land failure this exists to catch)",
          v.state == ALARM)

    # --- the clean case beside it, so the check above proves discrimination -
    v = grade({"tier": 3, "landing": "hold"}, decl_unreadable=False,
              reviews=human_approval, reviews_unreadable=False)
    check("tier 3 + hold + a human APPROVED review -> CLEAN", v.state == CLEAN)

    # --- out of scope: tier 1 never needs this gate --------------------------
    v = grade({"tier": 1, "landing": "hold"}, decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False)
    check("tier 1 + hold -> CLEAN (tier 1 self-lands under R5, no record needed)",
          v.state == CLEAN)

    # --- out of scope: landing self/mandate carry their own pre-merge checks -
    v = grade({"tier": 2, "landing": "self", "approved_by": "x"}, decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False)
    check("tier 2 + landing:self -> CLEAN (R15 already checked this pre-merge)",
          v.state == CLEAN)

    v = grade({"tier": 3, "landing": "mandate", "mandate": "MD-X"}, decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False)
    check("tier 3 + landing:mandate -> CLEAN (R16 already checked this pre-merge)",
          v.state == CLEAN)

    # --- missing declaration is itself an ALARM, never silently clean -------
    v = grade(None, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False)
    check("no declaration at all -> ALARM (the pre-merge guard should have refused this)",
          v.state == ALARM)

    # --- unreadable is its own state, never folded into clean OR alarm ------
    v = grade(None, decl_unreadable=True, reviews=None, reviews_unreadable=True)
    check("declaration fetch failed -> UNREADABLE, not CLEAN", v.state == UNREADABLE)
    check("declaration fetch failed -> UNREADABLE, not ALARM", v.state != ALARM)

    v = grade({"tier": 3, "landing": "hold"}, decl_unreadable=False,
              reviews=None, reviews_unreadable=True)
    check("declaration read OK but reviews fetch failed -> UNREADABLE (never "
          "silently CLEAN just because no APPROVED review was SEEN)",
          v.state == UNREADABLE)

    # --- recorded decisions (operator 2026-10-09): accepted ONLY if they resolve
    known = {"BREAKOUT1-RETIRE", "PI-20261004-GCFA5DOR-0005",
             "comms/strategy_evidence/x.json"}
    rs = lambda t: t.strip(".,;:()") in known  # noqa: E731
    hold3 = {"tier": 3, "landing": "hold"}

    def rd(**kw: Any) -> Dict[str, Any]:
        return dict(hold3, recorded_decision=kw)

    v = grade(rd(kind="operator_decision", ref="BREAKOUT1-RETIRE popup 2026-10-07"),
              decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("operator_decision citing a real checklist row, zero reviews -> CLEAN", v.state == CLEAN)

    v = grade(rd(kind="operator_decision", ref="BREAKOUT1-RETIRE"), decl_unreadable=False,
              reviews=None, reviews_unreadable=True, resolve=rs)
    check("valid recorded decision + unreadable reviews -> still CLEAN (citation needs no review)",
          v.state == CLEAN)

    v = grade(rd(kind="operator_decision", ref="NO-SUCH-ROW"), decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("operator_decision citing nothing that exists -> ALARM (presence-only is not enough)",
          v.state == ALARM and "rejected" in v.reason)

    v = grade(rd(kind="operator_decision", ref="   "), decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("empty ref -> ALARM", v.state == ALARM)

    v = grade(rd(kind="standing_authorization", ref="2026-09-27 PI-20261004-GCFA5DOR-0005",
                 evidence="comms/strategy_evidence/x.json"),
              decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("standing_authorization + 2026-09-27 + existing evidence record -> CLEAN", v.state == CLEAN)

    v = grade(rd(kind="standing_authorization", ref="PI-20261004-GCFA5DOR-0005"),
              decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("standing_authorization without the 2026-09-27 date or evidence -> ALARM", v.state == ALARM)

    v = grade(rd(kind="standing_authorization", ref="2026-09-27 PI-20261004-GCFA5DOR-0005",
                 evidence="comms/missing.json"),
              decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("standing_authorization whose evidence path does not exist -> ALARM", v.state == ALARM)

    v = grade(rd(kind="vibes", ref="BREAKOUT1-RETIRE"), decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("unknown recorded_decision.kind -> ALARM", v.state == ALARM)

    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False, resolve=rs)
    check("uncited hold + zero reviews still ALARMS (the detector is intact)", v.state == ALARM)

    # --- recorded approval on the PR (2026-11-12): body citation or label ----
    cite = ('**Operator decision**, 2026-11-11 Thursday-planning doc, question b3, verbatim choice: '
            '*"Retire it"*.')
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_body=cite)
    check("body citation (date + source + verbatim quote) -> CLEAN", v.state == CLEAN)
    multi = ('**Operator decisions**, 2026-11-11 Thursday-planning doc, verbatim:\n'
             '- **a1:** *"Retire the 28 now"*.\n')
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_body=multi)
    check("body citation with the quote on the next line -> CLEAN", v.state == CLEAN)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_body='decision: 2026-11-11 popup "Approve with a cap (Recommended)"')
    check("decision: line with date + source + quote -> CLEAN", v.state == CLEAN)
    for label, body in (
            ("no date", '**Operator decision**, Thursday doc, verbatim: "Retire it"'),
            ("no quote", "**Operator decision**, 2026-11-11 Thursday-planning doc, verbatim: retire it"),
            ("no verbatim", '**Operator decision**, 2026-11-11 Thursday-planning doc: "Retire it"'),
            ("free text", "The operator approved this in chat."),
            ("decision: no quote", "decision: 2026-11-11 popup approve")):
        v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
                  resolve=rs, pr_body=body)
        check(f"body citation missing a part ({label}) -> still ALARM", v.state == ALARM)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_labels=["tier-3", APPROVED_LABEL])
    check("operator-approved label -> CLEAN", v.state == CLEAN)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_labels=["tier-2", MANAGER_MERGED_LABEL])
    check("manager-merged label -> CLEAN", v.state == CLEAN)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_labels=["manager-merge"])
    check("a near-miss label (manager-merge) -> still ALARM", v.state == ALARM)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_labels=["approved"])
    check("some other label -> still ALARM", v.state == ALARM)
    v = grade(hold3, decl_unreadable=False, reviews=no_reviews, reviews_unreadable=False,
              resolve=rs, pr_meta_unreadable=True)
    check("body/labels unreadable and nothing else clears it -> UNREADABLE, never CLEAN",
          v.state == UNREADABLE)

    # --- the ping message names the PR and the reason -----------------------
    v = grade({"tier": 3, "landing": "hold"}, decl_unreadable=False,
              reviews=no_reviews, reviews_unreadable=False,
              pr_number=13500, pr_title="flip account mode")
    msg = v.ping_message()
    check("ping message names the PR number", "#13500" in msg)
    check("ping message names the PR title", "flip account mode" in msg)

    if not quiet:
        print(f"\n{'FAIL' if fails else 'PASS'}: {len(fails)} failure(s) in "
              "the pr-landing-hold-merge-alarm policy")
        for f in fails:
            print(f"  FAIL {f}")
    return (not fails), fails


def _load_decl(raw: str) -> "tuple[Optional[Dict[str, Any]], bool]":
    """Returns (decl, unreadable). ``raw`` is a path, or the literal
    ``MISSING`` (file confirmed absent) or ``UNREADABLE`` (fetch/parse
    failed — the workflow could not tell)."""
    if raw == "MISSING":
        return None, False
    if raw == "UNREADABLE":
        return None, True
    try:
        with open(raw, "r", encoding="utf-8") as fh:
            return json.load(fh), False
    except (OSError, json.JSONDecodeError):
        return None, True


def _load_reviews(raw: str) -> "tuple[Optional[List[Dict[str, Any]]], bool]":
    if raw == "UNREADABLE":
        return None, True
    try:
        with open(raw, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None, True
    if not isinstance(data, list):
        return None, True
    return data, False


def _load_pr(raw: Optional[str]) -> "tuple[Optional[str], List[str], bool]":
    """(body, label names, unreadable) from a fetched PR object."""
    if raw is None:
        return None, [], False
    if raw == "UNREADABLE":
        return None, [], True
    try:
        with open(raw, "r", encoding="utf-8") as fh:
            pr = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None, [], True
    if not isinstance(pr, dict):
        return None, [], True
    labels = [str(lab.get("name")) for lab in pr.get("labels") or [] if isinstance(lab, dict)]
    return pr.get("body") or "", labels, False


# ---------------------------------------------------------------------------
# SELECTION — which merged PRs this run grades (ACTIONS-QUEUE-BACKLOG alarm dedupe, manager-approved
# design 2026-11-19: a 6 h window, a per-PR dedupe marker, one concurrency group without cancel).
#
# The workflow used to grade only the PRs of the push that triggered it, in a concurrency group PER SHA:
# one queued run per push to main (a large share of the Actions queue). With ONE group and no cancel,
# GitHub keeps a single PENDING run and drops the older pending one, so a run can no longer assume it
# saw its own push. Instead every run grades every PR merged in the last WINDOW_HOURS that is in this
# alarm's scope and does not yet carry the MARKER label: a dropped push's PR is graded by the next run,
# and a PR that was already graded (clean or alarm) is never graded, or paged, twice.
# ---------------------------------------------------------------------------
WINDOW_HOURS = 6
MARKER_LABEL = "hold-merge-graded"


def branch_slug(head_ref: str) -> str:
    """The .github/pr-landing/<slug>.json name for a head branch (same rule check_pr_landing uses)."""
    ref = head_ref[len("claude/"):] if head_ref.startswith("claude/") else head_ref
    return ref.replace("/", "-")


def _in_scope(decl_dir: str, head_ref: str) -> bool:
    """True when grading could alarm: the declaration is MISSING or UNREADABLE (both alarm/unreadable),
    or declares tier 2/3 + landing hold. Every other declaration grades CLEAN without any API read."""
    p = os.path.join(decl_dir, f"{branch_slug(head_ref)}.json")
    if not os.path.isfile(p):
        return True
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return True
    return not isinstance(d, dict) or (d.get("tier") in _ALARM_TIERS and d.get("landing") == _ALARM_LANDING)


def select_prs(prs: List[Dict[str, Any]], now: datetime, decl_dir: str,
               window_hours: float = WINDOW_HOURS) -> List[Dict[str, Any]]:
    """Merged PRs from a ``GET /pulls?state=closed`` page that this run must grade."""
    out = []
    for pr in prs:
        merged = pr.get("merged_at")
        if not merged:
            continue
        at = datetime.fromisoformat(str(merged).replace("Z", "+00:00"))
        if (now - at).total_seconds() > window_hours * 3600:
            continue
        if MARKER_LABEL in [lb.get("name") for lb in pr.get("labels") or [] if isinstance(lb, dict)]:
            continue
        ref = (pr.get("head") or {}).get("ref") or ""
        if not _in_scope(decl_dir, ref):
            continue
        out.append(pr)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--decl-json", help="path to the fetched .github/pr-landing "
                     "declaration JSON, or the literal MISSING / UNREADABLE")
    ap.add_argument("--reviews-json", help="path to the fetched PR reviews JSON "
                     "array, or the literal UNREADABLE")
    ap.add_argument("--repo-root", default=".", help="tree the recorded_decision "
                     "citation is resolved against (default: cwd)")
    ap.add_argument("--pr-json", default=None, help="path to the fetched PR object (GET /pulls/N) for its "
                     "body and labels, or the literal UNREADABLE; omitted = not supplied")
    ap.add_argument("--select-from", default=None, help="path to a GET /pulls?state=closed page: print the "
                     "PRs to grade (number<TAB>title<TAB>head_ref) and exit")
    ap.add_argument("--decl-dir", default=".github/pr-landing")
    ap.add_argument("--window-hours", type=float, default=WINDOW_HOURS)
    ap.add_argument("--pr-number", type=int, default=None)
    ap.add_argument("--pr-title", default=None)
    args = ap.parse_args(argv)

    if args.self_test:
        ok, _ = _self_test()
        return 0 if ok else 1

    if args.select_from:
        with open(args.select_from, encoding="utf-8") as fh:
            prs = json.load(fh)
        if not isinstance(prs, list):
            print("pr-landing-hold-merge-alarm: the closed-PR page is not a list (could not look)", file=sys.stderr)
            return 3
        for pr in select_prs(prs, datetime.now(timezone.utc), args.decl_dir, args.window_hours):
            title = str(pr.get("title") or "").replace("\t", " ").replace("\n", " ")
            print(f"{pr['number']}\t{title}\t{(pr.get('head') or {}).get('ref') or ''}")
        return 0

    if not args.decl_json or not args.reviews_json:
        ap.error("--decl-json and --reviews-json are required outside --self-test")

    decl, decl_unreadable = _load_decl(args.decl_json)
    reviews, reviews_unreadable = _load_reviews(args.reviews_json)
    pr_body, pr_labels, pr_meta_unreadable = _load_pr(args.pr_json)
    verdict = grade(
        decl, decl_unreadable=decl_unreadable,
        reviews=reviews, reviews_unreadable=reviews_unreadable,
        pr_number=args.pr_number, pr_title=args.pr_title,
        resolve=make_resolver(args.repo_root),
        pr_body=pr_body, pr_labels=pr_labels, pr_meta_unreadable=pr_meta_unreadable,
    )
    print(f"pr-landing-hold-merge-alarm: state={verdict.state} reason={verdict.reason}")
    if verdict.state == ALARM:
        print(verdict.ping_message())
        return 2
    if verdict.state == UNREADABLE:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
