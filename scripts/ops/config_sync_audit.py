#!/usr/bin/env python3
"""CONFIG-SOURCE-OF-TRUTH audit: which VM overlay keys drift from ``main``, and which side is newer by RECORDED provenance.

Operator 2026-12-05 (the rule, refined ~13:55Z): "if there's doubt, then settings that were configured on the live VM should take
priority and create like a automatic backlog item to fix the repo to match it" -- NOT a blanket VM-wins: for each drifted key the
most recent RECORDED, authorised change wins. If the repo change is newer than the overlay the REPO wins and the overlay is the
defect. If either side's provenance is missing, assume nothing: ``needs_decision`` with both values and both histories. Approved
design ("go ahead and build the config sync design"): effective diff -> per-key provenance -> verdict -> one idempotent work row per
drifted key -> an overlay snapshot each run (``overlay_history.jsonl``) with an unlogged-writer detector -> the overdue ledger
``pending`` entries turned into rows through the same path.

READ-ONLY by default. It reads the overlay directory, ``git`` on the repo, and the VM change ledger; it writes only ``--out`` (a
JSON report), the snapshot history, and -- with ``--emit-rows`` -- work-store rows through ``scripts/ops/work.py``. It never
edits config, the overlay, a roster or a mode (Tier 1). Run it as the ``ubuntu`` user on the live VM (the overlay files are mode
600; the read-only ops sandbox cannot read them).

Verdicts (per drifted overlay key; ``/accounts/x/risk/y`` paths come from ``src.config.config_overlay.analyse``):

* ``repo_newer``    a recorded repo change to that key is NEWER than the overlay's last recorded VM change: the REPO wins, the
                    overlay key is the defect (row: remove the overlay key).
* ``vm_newer``      the VM change is newer (or the key exists only in the overlay and the VM change is recorded): the VM wins
                    (row: back-port the value to the repo; a PR with landing hold).
* ``needs_decision`` either side has no key-level recorded change (the ledger names only the file, or names nothing; or git has
                    no commit touching the key while main still holds a different value): both values and both histories are
                    put on the row. Nothing is assumed.
* ``redundant``     the overlay value equals main's: reported, no row (``config_overlay`` already lists it as removable).

Gates this adds or changes: none.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.config import config_overlay as co  # noqa: E402

DEFAULT_OVERLAY_DIR = Path("/home/ubuntu/ict-runtime-config/overlay")
DEFAULT_REPO_DIR = Path("/home/ubuntu/ict-trading-bot")
_T0 = time.monotonic()
VERDICTS = ("repo_newer", "vm_newer", "needs_decision", "redundant")
MISSING = object()


# ---------------------------------------------------------------------------------------------- overlay vs main

def _yaml():
    import yaml
    return yaml


def _get(doc: Any, path: str) -> Any:
    """Value at ``/a/b/c`` or MISSING."""
    cur = doc
    for seg in [s for s in path.split("/") if s]:
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        else:
            return MISSING
    return cur


def drift_items(overlay_dir: Path, repo_dir: Path, ref: str = "origin/main") -> list[dict[str, Any]]:
    """One item per overlay leaf: ``{file, key, dotted, kind (override|new_key|redundant), overlay_value, main_value}``."""
    yaml = _yaml()
    items: list[dict[str, Any]] = []
    cfg = overlay_dir / "config"
    if not cfg.is_dir():
        return items
    for p in sorted(cfg.rglob("*")):
        if not p.is_file() or p.suffix not in (".yaml", ".yml"):
            continue
        rel = "config/" + p.relative_to(cfg).as_posix()
        try:
            ov = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001 -- a malformed overlay is reported, never raised into the audit
            items.append({"file": rel, "key": "/", "dotted": "", "kind": "malformed", "overlay_value": str(exc)[:200],
                          "main_value": None})
            continue
        _t = time.monotonic()
        main_text = co._main_text(repo_dir, rel, ref)
        _log(f"git show {ref}:{rel}: {len(main_text or '')} chars in {time.monotonic() - _t:.1f}s")
        base = yaml.safe_load(main_text) if main_text else {}
        base = base if base is not None else {}
        res = co.analyse(base, ov)
        for kind, keys in (("override", res["overrides"]), ("new_key", res["new_keys"]), ("redundant", res["removable"])):
            for k in keys:
                mv = _get(base, k)
                ovv = _get(ov, k)
                items.append({"file": rel, "key": k, "dotted": ".".join(s for s in k.split("/") if s), "kind": kind,
                              "overlay_value": None if ovv is MISSING else ovv,
                              "main_value": None if mv is MISSING else mv})
    return items


# ---------------------------------------------------------------------------------------------- provenance

def _ts(v: Any) -> float | None:
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _entry_text(e: dict[str, Any]) -> str:
    t = e.get("touched")
    parts = [" ".join(str(x) for x in t) if isinstance(t, list) else str(t or ""), str(e.get("summary") or "")]
    return "\n".join(parts)


def vm_provenance(item: dict[str, Any], ledger: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """The newest ledger change that names this KEY (``strong``), else the file-level ones (``weak``: the ledger names the file
    but not the key; the key's own change time is unknown), else nothing."""
    base = item["file"].rsplit("/", 1)[-1]
    dotted = item["dotted"]
    strong: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    for e in ledger:
        if e.get("event") not in (None, "change"):
            continue
        text = _entry_text(e)
        if base not in text:
            continue
        rec = {"job_id": e.get("job_id"), "ts": e.get("ts"), "authority": e.get("authority"), "reason": e.get("reason"),
               "before": e.get("before"), "after": e.get("after"), "summary": str(e.get("summary") or "")[:200]}
        (strong if dotted and dotted in text else weak).append(rec)
    def key(r: dict[str, Any]) -> float:
        return _ts(r.get("ts")) or 0.0

    strong.sort(key=key, reverse=True)
    weak.sort(key=key, reverse=True)
    if strong:
        return {"quality": "strong", "newest": strong[0], "n_entries": len(strong)}
    if weak:
        return {"quality": "weak", "newest": weak[0], "n_entries": len(weak),
                "note": "the ledger names the file but not this key: the key's own change time is unknown"}
    return {"quality": "none", "newest": None, "n_entries": 0}


_LEAF_RE = re.compile(r"(?:^|[ \t-])([A-Za-z0-9_.@/\-]+)[ \t]*:")
_HIST: dict[tuple[str, str, str], list[dict[str, Any]] | str] = {}


def _line_keys(line: str) -> set[str]:
    """Every YAML key name that starts a ``name:`` on this diff line (the same lines ``git log -G`` matches), incl. the parts of a dashed name."""
    out: set[str] = set()
    for m in _LEAF_RE.finditer(line):
        tok = m.group(1)
        out.add(tok)
        if "-" in tok:
            out.update(t for t in tok.split("-") if t)
    return out


def file_history(repo_dir: Path, ref: str, file: str) -> list[dict[str, Any]] | str:
    """ONE ``git log -p`` per file (cached for the run): newest-first ``[{sha, ts, subject, leaves}]`` where ``leaves`` is the set of key names on
    the commit's added/removed lines. Replaces one ``git log -G`` pickaxe per drifted key (each walked the whole history). A string is the error."""
    ck = (str(repo_dir), ref, file)
    if ck in _HIST:
        return _HIST[ck]
    _log(f"git log -p {file} (once per file, timeout 120 s)")
    try:
        p = subprocess.run(["git", "log", "-p", "-U0", "--no-color", "--format=\x1e%H\x1f%cI\x1f%s", ref, "--", file],
                           cwd=str(repo_dir), capture_output=True, text=True, timeout=120, check=False)
    except Exception as exc:  # noqa: BLE001
        _HIST[ck] = "git log -p failed: " + str(exc)[:120]
        return _HIST[ck]
    if p.returncode != 0:
        _HIST[ck] = p.stderr.strip()[-160:] or "git log -p returned non-zero"
        return _HIST[ck]
    _log(f"git log -p {file}: {len(p.stdout)} bytes")
    commits: list[dict[str, Any]] = []
    for chunk in p.stdout.split("\x1e")[1:]:
        head, _, body = chunk.partition("\n")
        sha, ts, subj = (head.split("\x1f") + ["", "", ""])[:3]
        leaves: set[str] = set()
        for ln in body.splitlines():
            if ln[:1] in ("+", "-") and not ln.startswith(("+++", "---")):
                leaves |= _line_keys(ln[1:])
        commits.append({"sha": sha, "ts": ts, "subject": subj[:200], "leaves": leaves})
    _HIST[ck] = commits
    return commits


_GRAFTS: dict[tuple[str, str], list[str]] = {}


GRAFT_CHECK_TIMEOUT_S = 120


def truncating_grafts(repo_dir: Path, ref: str) -> list[str]:
    """Shallow-graft commits (the lines of ``.git/shallow``) that truncate ``ref``'s history: those REACHABLE from ``ref``. A graft elsewhere
    (e.g. another process's ``git fetch --depth 1`` of a side branch, which makes ``rev-parse --is-shallow-repository`` read true) does not.
    ONE walk, however many grafts: ``git rev-list --max-parents=0 <ref>`` lists the parentless commits reachable from ref (the real root plus
    any reachable graft, whose parents are cut), and a graft truncates iff it is in that set. (One ``merge-base --is-ancestor`` per graft cost
    77 s EACH on the 2-core VM with 7 grafts.) Read-only; never fetches or deepens. If the walk fails or times out, every graft counts as
    truncating and the failure is NAMED in the log."""
    k = (str(repo_dir), ref)
    if k in _GRAFTS:
        return _GRAFTS[k]
    try:
        gp = subprocess.run(["git", "rev-parse", "--git-path", "shallow"], cwd=str(repo_dir), capture_output=True, text=True, timeout=30, check=False)
        sf = Path(gp.stdout.strip())
        sf = sf if sf.is_absolute() else Path(repo_dir) / sf
        shas = [ln.strip() for ln in sf.read_text().splitlines() if ln.strip()] if sf.exists() else []
    except Exception as exc:  # noqa: BLE001
        _log(f"shallow file unreadable: {str(exc)[:100]}")
        _GRAFTS[k] = ["unreadable"]
        return _GRAFTS[k]
    if not shas:
        _GRAFTS[k] = []
        return []
    t0 = time.monotonic()
    try:
        r = subprocess.run(["git", "rev-list", "--max-parents=0", ref], cwd=str(repo_dir), capture_output=True, text=True,
                           timeout=GRAFT_CHECK_TIMEOUT_S, check=False)
    except Exception as exc:  # noqa: BLE001 -- includes TimeoutExpired
        _log(f"graft walk failed: {type(exc).__name__} after {time.monotonic() - t0:.1f}s; all {len(shas)} grafts counted as truncating")
        _GRAFTS[k] = list(shas)
        return _GRAFTS[k]
    if r.returncode != 0:
        _log(f"graft walk error rc={r.returncode}: {r.stderr.strip()[-100:]}; all {len(shas)} grafts counted as truncating")
        _GRAFTS[k] = list(shas)
        return _GRAFTS[k]
    parentless = set(r.stdout.split())
    out = [sha for sha in shas if sha in parentless]
    _log(f"graft walk on {ref}: {len(shas)} grafts in .git/shallow, {len(out)} reachable from {ref} ({len(parentless)} parentless commits) in {time.monotonic() - t0:.1f}s")
    _GRAFTS[k] = out
    return out


def _log(msg: str) -> None:
    """Per-phase progress to stderr (the journal / an exec job's stderr), so a slow or hung run shows where it is."""
    print(f"[config_sync_audit +{time.monotonic() - _T0:6.1f}s] {msg}", file=sys.stderr, flush=True)


def repo_provenance(item: dict[str, Any], repo_dir: Path, ref: str = "origin/main") -> dict[str, Any]:
    """The newest commit on ``ref`` that changed a line defining this key; None when no commit did."""
    leaf = item["dotted"].rsplit(".", 1)[-1] if item["dotted"] else ""
    if not leaf:
        return {"quality": "none", "newest": None}
    hist = file_history(repo_dir, ref, item["file"])
    if isinstance(hist, str):
        return {"quality": "could_not_look", "newest": None, "error": hist}
    grafts = set(truncating_grafts(repo_dir, ref))
    for c in hist:
        if c["sha"] in grafts:
            break          # the boundary commit reads every line as just added: nothing at or below it can be judged
        if leaf in c["leaves"]:
            return {"quality": "strong", "newest": {"sha": c["sha"], "ts": c["ts"], "subject": c["subject"]}}
    if grafts:
        # not found above the cut: an older commit may have changed it. Unknown, not absent.
        return {"quality": "unknown_shallow", "newest": None,
                "note": "the history of this ref is truncated at a shallow graft below every commit that touched this file; this is not 'no commit changed the key'"}
    return {"quality": "none", "newest": None}


def verdict(item: dict[str, Any], vm: dict[str, Any], repo: dict[str, Any]) -> tuple[str, str]:
    """``(verdict, why)`` -- the pure rule; nothing is assumed when provenance is missing."""
    if item["kind"] == "redundant":
        return "redundant", "the overlay value equals main's: the key can be removed from the overlay (config_overlay lists it as removable)"
    if item["kind"] == "malformed":
        return "needs_decision", "the overlay file is malformed YAML: config_overlay falls back to main; fix or remove it"
    if vm["quality"] != "strong":
        return "needs_decision", ("no recorded VM change names this key (ledger: " + vm["quality"] + "); both values and both histories are on the row")
    vm_ts = _ts((vm["newest"] or {}).get("ts"))
    if item["kind"] == "new_key":
        return "vm_newer", "the key exists only in the VM overlay and its creation is recorded in the ledger: back-port it to the repo"
    if repo["quality"] == "unknown_shallow":
        return "needs_decision", "the repo checkout is shallow: repo-side provenance is unknown, not absent (both values and the VM history are on the row)"
    if repo["quality"] == "could_not_look":
        return "needs_decision", "the repo history could not be read (" + str(repo.get("error")) + ")"
    if repo["quality"] == "none" or not repo.get("newest"):
        return "needs_decision", "main holds a different value but no commit on main changed this key: the repo's own provenance is missing"
    repo_ts = _ts(repo["newest"].get("ts"))
    if vm_ts is None or repo_ts is None:
        return "needs_decision", "a timestamp could not be parsed"
    if repo_ts > vm_ts:
        return "repo_newer", "the repo changed this key after the overlay's last recorded change: the repo wins, the overlay key is the defect"
    return "vm_newer", "the overlay's last recorded change is newer than the repo's: the VM wins, back-port the value"


def audit(overlay_dir: Path, repo_dir: Path, ledger: list[dict[str, Any]], ref: str = "origin/main") -> dict[str, Any]:
    t0 = time.monotonic()
    _HIST.clear()
    out: list[dict[str, Any]] = []
    _log(f"drift_items: reading overlay {overlay_dir} against {ref}")
    drift = drift_items(overlay_dir, repo_dir, ref)
    _log(f"drift_items: {len(drift)} leaves; truncating grafts on {ref}={len(truncating_grafts(repo_dir, ref))}")
    for it in drift:
        vm = vm_provenance(it, ledger)
        rp = repo_provenance(it, repo_dir, ref) if it["kind"] in ("override", "new_key") else {"quality": "skipped", "newest": None}
        v, why = verdict(it, vm, rp)
        out.append({**it, "vm": vm, "repo": rp, "verdict": v, "why": why})
    counts = {v: sum(1 for x in out if x["verdict"] == v) for v in VERDICTS}
    _log(f"verdicts done: {counts}")
    return {"schema": "config_sync_audit/v1", "as_of": datetime.now(timezone.utc).isoformat(), "ref": ref, "counts": counts,
            "population": f"every leaf of every *.yaml under {overlay_dir}/config ({len(out)})",
            "timing": {"total_s": round(time.monotonic() - t0, 2), "files_walked": len(_HIST),
                       "commits_parsed": sum(len(v) for v in _HIST.values() if isinstance(v, list)), "items": len(out)},
            "items": out}


# ---------------------------------------------------------------------------------------------- snapshot + unlogged writers

def snapshot(overlay_dir: Path) -> dict[str, Any]:
    """Per overlay file: sha256 and a per-leaf value hash, so a later run can see exactly which leaves changed."""
    yaml = _yaml()
    files: dict[str, Any] = {}
    cfg = overlay_dir / "config"
    for p in sorted(cfg.rglob("*")) if cfg.is_dir() else []:
        if not p.is_file():
            continue
        rel = "config/" + p.relative_to(cfg).as_posix()
        raw = p.read_bytes()
        leaves: dict[str, str] = {}
        if p.suffix in (".yaml", ".yml"):
            try:
                doc = yaml.safe_load(raw.decode("utf-8")) or {}
                _leaves(doc, "", leaves)
            except Exception:  # noqa: BLE001
                leaves = {}
        files[rel] = {"sha256": hashlib.sha256(raw).hexdigest(), "leaves": leaves}
    return {"ts": datetime.now(timezone.utc).isoformat(), "files": files}


def _leaves(node: Any, path: str, out: dict[str, str]) -> None:
    if isinstance(node, dict) and node and not any(k in node for k in co.LIST_OPS):
        for k, v in node.items():
            _leaves(v, f"{path}/{k}", out)
    else:
        out[path or "/"] = hashlib.sha256(json.dumps(node, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _file_hashes(snap: dict[str, Any]) -> dict[str, Any]:
    return {k: v.get("sha256") for k, v in (snap.get("files") or {}).items()}


def _same_files(prev: dict[str, Any], cur: dict[str, Any]) -> bool:
    """Same overlay files with the same content hashes (an added, removed or edited file is a change)."""
    return _file_hashes(prev) == _file_hashes(cur)


def unlogged_writers(prev: dict[str, Any] | None, cur: dict[str, Any], ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Overlay leaves that changed between two snapshots with NO ledger change between the two times that names their file:
    a hand edit (or any writer the ledger does not see). Daily granularity: the change time is only known to lie in the interval."""
    if not prev:
        return []
    lo, hi = _ts(prev.get("ts")), _ts(cur.get("ts"))
    found: list[dict[str, Any]] = []
    for rel, f in cur["files"].items():
        pf = (prev.get("files") or {}).get(rel) or {"leaves": {}}
        changed = sorted(k for k, h in f["leaves"].items() if pf["leaves"].get(k) != h) + \
            sorted(k for k in pf["leaves"] if k not in f["leaves"])
        if not changed and f["sha256"] == pf.get("sha256"):
            continue
        base = rel.rsplit("/", 1)[-1]
        logged = [e for e in ledger if base in _entry_text(e) and lo is not None and hi is not None
                  and lo <= (_ts(e.get("ts")) or 0.0) <= hi]
        if not logged:
            found.append({"file": rel, "changed_keys": changed[:20], "between": [prev.get("ts"), cur.get("ts")],
                          "action": "ledger-backfill the change (who/why) or revert it; no ledger job names this file in the interval"})
    return found


# ---------------------------------------------------------------------------------------------- ledger + rows

def load_ledger(path: Path | None) -> list[dict[str, Any]]:
    if path is None or not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            rows.append(r)
    return rows


def overdue_pending(ledger: list[dict[str, Any]], now: datetime | None = None, after_h: float = 24.0) -> list[dict[str, Any]]:
    """Ledger ``change`` records still ``durable_in_repo: pending`` after ``after_h`` hours that touched something, newest first.
    A later ``ledger-fold`` record for the same job id closes it."""
    now = now or datetime.now(timezone.utc)
    folded = {e.get("job_id") for e in ledger if e.get("event") == "fold" or e.get("durable_in_repo") in ("folded", "not_needed")
              and e.get("event") != "change"}
    out = []
    for e in ledger:
        if e.get("event") not in (None, "change") or e.get("durable_in_repo") != "pending" or e.get("job_id") in folded:
            continue
        t = _ts(e.get("ts"))
        if t is None or (now.timestamp() - t) / 3600.0 < after_h or not e.get("touched"):
            continue
        out.append(e)
    out.sort(key=lambda r: _ts(r.get("ts")) or 0.0, reverse=True)
    return out


def row_id(prefix: str, *parts: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", "-".join(parts)).strip("-").upper()[:48]
    return f"{prefix}-{slug}-{hashlib.sha1('|'.join(parts).encode()).hexdigest()[:6].upper()}"


def row_for(item: dict[str, Any]) -> dict[str, Any]:
    v = item["verdict"]
    title = {"repo_newer": "REPO WINS: remove overlay key", "vm_newer": "VM WINS: back-port overlay value to the repo",
             "needs_decision": "NEEDS DECISION: overlay differs from main, provenance incomplete"}[v] + f" {item['file']} {item['key']}"
    summary = (f"{item['why']}. overlay={json.dumps(item['overlay_value'], default=str)[:200]} | main={json.dumps(item['main_value'], default=str)[:200]}"
               f" | VM history: {json.dumps(item['vm'].get('newest'), default=str)[:300]} ({item['vm']['quality']})"
               f" | repo history: {json.dumps(item['repo'].get('newest'), default=str)[:300]} ({item['repo']['quality']})."
               " Rule (operator 2026-12-05): the most recent recorded, authorised change wins; missing provenance on either side = needs-decision.")
    return {"id": row_id("CFGSYNC", item["file"], item["key"]), "title": title[:200], "summary": summary[:1800], "verdict": v}


def fingerprint(item: dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps([item["verdict"], item["overlay_value"], item["main_value"],
                                    (item["vm"].get("newest") or {}).get("job_id"), (item["repo"].get("newest") or {}).get("sha")],
                                   sort_keys=True, default=str).encode()).hexdigest()[:12]


def emit_rows(rows: list[dict[str, Any]], state_path: Path, by: str, dry_run: bool = True) -> list[dict[str, Any]]:
    """Idempotent: a row id already seen with the same fingerprint is skipped; a changed fingerprint adds a note; a new id is added."""
    state: dict[str, str] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text())
        except ValueError:
            state = {}
    done: list[dict[str, Any]] = []
    work = str(REPO / "scripts" / "ops" / "work.py")
    for r in rows:
        fp = r["fingerprint"]
        if state.get(r["id"]) == fp:
            done.append({"id": r["id"], "action": "unchanged"})
            continue
        action = "note" if r["id"] in state else "add"
        if not dry_run:
            if action == "add":
                cmd = [sys.executable, work, "--via", "direct", "add", r["id"], "--kind", "build", "--title", r["title"],
                       "--field", "state=queued", "--field", "tier=1", "--field", "priority_rank=240",
                       "--field", 'roadmap=["unmapped"]',
                       "--field", 'roadmap_unmapped_reason="config source-of-truth audit (operator 2026-12-05)"',
                       "--field", "summary=" + json.dumps(r["summary"]),
                       "--by", by]
            else:
                cmd = [sys.executable, work, "--via", "direct", "note", r["id"], f"[config_sync_audit] {r['summary']}", "--by", by]
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
            if p.returncode != 0:
                done.append({"id": r["id"], "action": "failed", "error": (p.stderr or p.stdout)[-200:]})
                continue
            state[r["id"]] = fp
        done.append({"id": r["id"], "action": action + ("(dry-run)" if dry_run else "")})
    if not dry_run:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=1))
    return done


PER_KEY_CAP = 20      # per-key rows (vm_newer / repo_newer / real needs_decision); the rest go in ONE overflow row
LEDGER_CAP = 10       # per-entry CFGLEDGER rows; the rest go in the same overflow row


def _summary_row(rid: str, title: str, lines: list[str], head: str) -> dict[str, Any]:
    body, n = head, 0
    for ln in lines:
        if len(body) + len(ln) + 3 > 1700:
            break
        body += "\n- " + ln
        n += 1
    if n < len(lines):
        body += f"\n... +{len(lines) - n} more (full list: config_sync_audit.json on the VM)"
    return {"id": rid, "title": title[:200], "summary": body[:1800], "verdict": "summary",
            "fingerprint": hashlib.sha1("\n".join(sorted(lines)).encode()).hexdigest()[:12]}


def build_rows(report: dict[str, Any], ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-key rows only where a decision is real, capped; the bulk classes become ONE summary row each (operator/manager 2026-12-05: no row spam):
    needs_decision whose repo side is ``unknown_shallow`` -> CFGSYNC-UNKNOWN-SHALLOW; redundant (overlay == main) -> CFGSYNC-REDUNDANT-CLEANUP;
    per-key rows beyond PER_KEY_CAP and ledger rows beyond LEDGER_CAP -> CFGSYNC-OVERFLOW."""
    rows: list[dict[str, Any]] = []
    shallow: list[str] = []
    redundant: list[str] = []
    real: list[dict[str, Any]] = []
    for it in report["items"]:
        tag = f"{it['file']} {it['key']}"
        if it["verdict"] == "redundant":
            redundant.append(tag)
        elif it["verdict"] == "needs_decision" and (it.get("repo") or {}).get("quality") == "unknown_shallow":
            shallow.append(f"{tag} (overlay={json.dumps(it['overlay_value'], default=str)[:60]} | main={json.dumps(it['main_value'], default=str)[:60]})")
        elif it["verdict"] in ("repo_newer", "vm_newer", "needs_decision"):
            real.append(it)
    overflow: list[str] = []
    for it in real:
        if len([r for r in rows if r["verdict"] != "summary"]) >= PER_KEY_CAP:
            overflow.append(f"{it['verdict']}: {it['file']} {it['key']} -- {it['why'][:120]}")
            continue
        r = row_for(it)
        r["fingerprint"] = fingerprint(it)
        rows.append(r)
    covered = {(it["vm"].get("newest") or {}).get("job_id") for it in report["items"]}
    n_led = 0
    for e in overdue_pending(ledger):
        if e.get("job_id") in covered:
            continue
        if n_led >= LEDGER_CAP:
            overflow.append(f"ledger {e.get('job_id')} at {e.get('ts')}: {str(e.get('summary'))[:120]}")
            continue
        n_led += 1
        rid = row_id("CFGLEDGER", str(e.get("job_id")))
        summ = (f"ledger change {e.get('job_id')} at {e.get('ts')} is durable_in_repo=pending >24 h: {str(e.get('summary'))[:300]} | touched: "
                f"{json.dumps(e.get('touched'), default=str)[:300]} | authority: {json.dumps(e.get('authority'), default=str)[:200]}. "
                "Decide: back-port to the repo (PR, landing hold), or ledger-fold it as not_needed with a reason.")
        rows.append({"id": rid, "title": f"LEDGER FOLD DUE: {str(e.get('summary'))[:90]}", "summary": summ[:1800], "verdict": "ledger_pending",
                     "fingerprint": hashlib.sha1(summ.encode()).hexdigest()[:12]})
    if shallow:
        rows.append(_summary_row("CFGSYNC-UNKNOWN-SHALLOW", f"CONFIG SYNC: {len(shallow)} overlay keys differ from main, repo-side provenance UNKNOWN (shallow checkout)", shallow,
                                 "These overlay keys differ from main, but the history of the audited ref is truncated at a shallow graft below every commit that touched the file: not 'no commit changed it', unknown. "
                                 "Fix the cause (git fetch --unshallow on the VM, Tier 2); the next audit re-judges every key. Not one row per key."))
    if redundant:
        rows.append(_summary_row("CFGSYNC-REDUNDANT-CLEANUP", f"CONFIG SYNC: {len(redundant)} overlay keys equal main's value and can be removed from the overlay", redundant,
                                 "Overlay value == main value for these keys (config_overlay lists them as removable). One cleanup, not one row per key."))
    if overflow:
        rows.append(_summary_row("CFGSYNC-OVERFLOW", f"CONFIG SYNC: {len(overflow)} further items beyond the per-row caps", overflow,
                                 f"Per-key rows are capped at {PER_KEY_CAP} and ledger rows at {LEDGER_CAP} per run; the rest are listed here."))
    return rows


# ---------------------------------------------------------------------------------------------- main

def _tick(out: Path, action: str, detail: dict[str, Any]) -> None:
    """The unit's HEARTBEAT: written on EVERY tick (audited or skipped), so a timer that stopped firing is visible by this file's age
    (cadence-liveness / diag log_file), never inferred from the absence of drift."""
    try:
        out.mkdir(parents=True, exist_ok=True)
        f = out / "config_sync_last_tick.json"
        f.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "action": action, **detail}, default=str))
        f.chmod(0o644)
    except OSError:
        pass   # a heartbeat that cannot be written must not stop the audit


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--overlay-dir", type=Path, default=DEFAULT_OVERLAY_DIR)
    ap.add_argument("--repo-dir", type=Path, default=DEFAULT_REPO_DIR)
    ap.add_argument("--ref", default="origin/main")
    ap.add_argument("--ledger", type=Path, default=None, help="ops ledger.jsonl (default: the ops dir's)")
    ap.add_argument("--out", type=Path, required=True, help="directory for config_sync_audit.json, overlay_history.jsonl and state")
    ap.add_argument("--emit-rows", action="store_true", help="write work-store rows (default: print the plan only)")
    ap.add_argument("--by", default="config_sync_audit")
    ap.add_argument("--only-if-changed", action="store_true",
                    help="run the audit only when an overlay file changed since the last run, or the last run is older than "
                         "--force-after-h (the post-overlay-apply trigger: the timer polls cheaply, a change audits at once)")
    ap.add_argument("--force-after-h", type=float, default=24.0, help="with --only-if-changed: audit anyway when the last run is older than this")
    a = ap.parse_args(argv)
    global _T0
    _T0 = time.monotonic()
    # The audit NEVER fetches: on a blob-filtered clone a missing blob would otherwise be lazy-fetched by every git child (config_overlay._main_text
    # included, 60 s timeout per overlay file; 4 files = the 245 s seen on the VM 2026-12-05). With this a missing blob fails fast and
    # _main_text falls back to the on-disk file. Needs git >= 2.44; older git ignores it (then the per-call timeouts bound the damage).
    os.environ["GIT_NO_LAZY_FETCH"] = "1"
    _log("start")
    ledger_path = a.ledger
    if ledger_path is None:
        try:
            from src.runtime.ops_actions import ledger_path as _lp
            ledger_path = _lp()
        except Exception:  # noqa: BLE001 -- no ledger: provenance reads as none, never a crash
            ledger_path = None
    ledger = load_ledger(ledger_path)
    _log(f"ledger: {len(ledger)} entries")
    a.out.mkdir(parents=True, exist_ok=True)
    hist = a.out / "overlay_history.jsonl"
    prev = None
    if hist.exists():
        lines = [ln for ln in hist.read_text().splitlines() if ln.strip()]
        prev = json.loads(lines[-1]) if lines else None
    cur = snapshot(a.overlay_dir)
    if a.only_if_changed and prev and _same_files(prev, cur) and \
            ((_ts(cur["ts"]) or 0.0) - (_ts(prev.get("ts")) or 0.0)) / 3600.0 < a.force_after_h:
        _tick(a.out, "skipped_unchanged", {"last_audit": prev.get("ts")})
        print(json.dumps({"skipped": "overlay unchanged since the last audit", "last_audit": prev.get("ts")}))
        return 0
    report = audit(a.overlay_dir, a.repo_dir, ledger, a.ref)
    report["ledger"] = {"path": str(ledger_path) if ledger_path else None, "entries": len(ledger), "read_state": "read" if ledger else "empty_or_absent"}
    report["unlogged_writers"] = unlogged_writers(prev, cur, ledger)
    with hist.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(cur) + "\n")
    _log("snapshot + unlogged-writer check done")
    rows = build_rows(report, ledger)
    report["rows"] = emit_rows(rows, a.out / "config_sync_state.json", a.by, dry_run=not a.emit_rows)
    (a.out / "config_sync_audit.json").write_text(json.dumps(report, indent=1, default=str))
    for f in (a.out / "config_sync_audit.json", hist):   # world-readable so the read-only ops sandbox can read the verdicts (no secrets live in config yaml)
        try:
            f.chmod(0o644)
        except OSError:
            pass
    _log("report written")
    _tick(a.out, "audited", {"counts": report["counts"], "rows": len(rows), "unlogged_writers": len(report["unlogged_writers"])})
    print(json.dumps({"counts": report["counts"], "rows": len(rows), "unlogged_writers": len(report["unlogged_writers"]), "timing": report["timing"],
                      "ledger": report["ledger"]}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
