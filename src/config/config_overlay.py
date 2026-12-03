"""Field-level VM config overlay (row VM-OVERLAY-FIELD-LEVEL; operator 2026-12-01 "config goes direct on the VM").

WHAT IT REPLACES. ``scripts/deploy_pull_restart.sh`` used to ``cp`` every file under
``${OVERLAY_DIR}/config/`` over the repo copy after each ``git reset --hard`` (whole-file replace). A later change to
``main`` in ANY key of such a file was then silently overridden on the VM (measured 2026-12-02: strategies.yaml since
04:13Z, instruments.yaml since 04:21Z, prop_platforms.yaml since 12-01 12:44Z, accounts.yaml via ``ACCOUNTS_YAML_PATH``).

NOW. For ``*.yaml`` / ``*.yml`` the overlay file holds ONLY the overridden keys and is deep-merged over main's version of
the file (``git show HEAD:<path>``, so main stays the source of truth and the result is idempotent). Everything else
under ``overlay/config`` is still copied whole (non-YAML, or a file main does not have).

Merge rules (a small, closed set):

* mapping + mapping  -> merged key by key, recursively;
* anything else      -> the overlay value replaces main's (scalars, lists);
* ``"__delete__"``   -> removes that key from the merged result;
* list base + mapping carrying only ``__append__`` / ``__remove__`` / ``__set__`` -> a list patch (remove, then append the
  items not already present; ``__set__`` replaces). This is how a roster gains a strategy without freezing the rest of the
  list against later main edits.

Reports (``<overlay>/../config-overlay-report.json`` + the log): per file ``overlay_keys`` / ``overrides`` (differ from
main) / ``removable`` (identical to main: delete from the overlay) / ``new_keys`` (absent from main: either new on
purpose or main renamed/removed the key).

FAIL LOUD, FALL BACK TO MAIN, NEVER HALT. A malformed overlay (YAML error, not a mapping at the top, merged result that
does not re-parse, an exception of any kind) leaves main's file untouched on disk, logs at ERROR, writes the report with
``status: malformed`` and sends ONE alert per overlay content (``alerts_ledger`` + Telegram when configured). It never
produces an empty config, never raises into the deploy script, and exits 0.

Gates this adds or changes: **none** (no flag; the overlay is applied whenever the file exists, exactly as before).
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Dict, List, Sequence

logger = logging.getLogger("config_overlay")

DELETE = "__delete__"
LIST_OPS = ("__append__", "__remove__", "__set__")
YAML_SUFFIXES = (".yaml", ".yml")
REPORT_NAME = "config-overlay-report.json"
GENERATED_HEADER = (
    "# GENERATED on the VM by src/config/config_overlay.py: main's file deep-merged with overlay/config/{rel}.\n"
    "# Do not edit this copy (rewritten every deploy tick); edit the overlay file, which holds only the overridden keys.\n"
)
_MAX_LISTED = 200


class OverlayError(ValueError):
    """The overlay (or the merge result) is unusable. The caller falls back to main's file."""


# ----------------------------------------------------------------------------------------------------------------------
# merge
# ----------------------------------------------------------------------------------------------------------------------
def _is_list_patch(v: Any) -> bool:
    return isinstance(v, dict) and bool(v) and all(k in LIST_OPS for k in v)


def _patch_list(base: list[Any], patch: dict[str, Any], path: str) -> list[Any]:
    if "__set__" in patch:
        if len(patch) > 1 or not isinstance(patch["__set__"], list):
            raise OverlayError(f"{path}: __set__ must be the only op and a list")
        return copy.deepcopy(patch["__set__"])
    out = list(base)
    for op in ("__remove__", "__append__"):
        v = patch.get(op, [])
        if not isinstance(v, list):
            raise OverlayError(f"{path}: {op} must be a list")
    drop = patch.get("__remove__", [])
    out = [x for x in out if x not in drop]
    for x in patch.get("__append__", []):
        if x not in out:
            out.append(copy.deepcopy(x))
    return out


def merge(base: Any, ov: Any, path: str = "") -> Any:
    """Deep-merge ``ov`` over ``base`` (neither is mutated)."""
    if isinstance(base, dict) and isinstance(ov, dict):
        out = copy.deepcopy(base)
        for k, v in ov.items():
            p = f"{path}/{k}"
            if isinstance(v, str) and v == DELETE:
                out.pop(k, None)
            elif k in out:
                out[k] = merge(out[k], v, p)
            else:
                out[k] = _strip_ops(v)
        return out
    if isinstance(base, list) and _is_list_patch(ov):
        return _patch_list(base, ov, path or "/")
    return copy.deepcopy(_strip_ops(ov)) if isinstance(ov, dict) else copy.deepcopy(ov)


def _strip_ops(v: Any) -> Any:
    """A key new to main carries no base to patch: a ``__set__``/``__append__`` there is its list."""
    if _is_list_patch(v):
        return list(v.get("__set__", v.get("__append__", [])))
    return copy.deepcopy(v)


# ----------------------------------------------------------------------------------------------------------------------
# analysis (what is the overlay actually doing?)
# ----------------------------------------------------------------------------------------------------------------------
def _ident(x: Any) -> str:
    """An element's identity for the hidden-entry check: its ``id`` when a mapping carries one, else its canonical JSON."""
    if isinstance(x, dict) and x.get("id") is not None:
        return f"id={x['id']}"
    try:
        return json.dumps(x, sort_keys=True, default=str)[:80]  # json-cap-allow: display label only, never parsed or persisted as JSON
    except (TypeError, ValueError):
        return repr(x)[:80]


def list_hides(base: Any, ov: Any, path: str = "") -> list[dict[str, Any]]:
    """Every place a plain overlay LIST replaces a main list that holds elements the overlay list lacks (MANDATES-OVERLAY-FROZEN-LIST:
    a whole ``mandates:`` list in the VM overlay hid every mandate granted on main afterwards, because overlay lists REPLACE).
    ``[{path, hidden[ids or JSON], base_n, overlay_n}]``; a list patch (``__append__`` / ``__remove__`` / ``__set__``) is explicit and not flagged."""
    out: list[dict[str, Any]] = []
    if isinstance(base, dict) and isinstance(ov, dict):
        for k, v in ov.items():
            if k in base:
                out += list_hides(base[k], v, f"{path}/{k}")
    elif isinstance(base, list) and isinstance(ov, list):
        have = {_ident(x) for x in ov}
        hidden = [i for i in (_ident(x) for x in base) if i not in have]
        if hidden:
            out.append({"path": path or "/", "hidden": hidden, "base_n": len(base), "overlay_n": len(ov)})
    return out


def analyse(base: Any, ov: Any, path: str = "") -> dict[str, list[str]]:
    """``{overrides, removable, new_keys}`` as lists of ``/key/path`` strings, leaf-level."""
    res: dict[str, list[str]] = {"overrides": [], "removable": [], "new_keys": []}
    _analyse(base, ov, path, res)
    return res


def _analyse(base: Any, ov: Any, path: str, res: dict[str, list[str]]) -> None:
    here = path or "/"
    if isinstance(ov, str) and ov == DELETE:
        (res["overrides"] if base is not _MISSING else res["removable"]).append(here)
        return
    if base is _MISSING:
        res["new_keys"].append(here)
        return
    if isinstance(base, dict) and isinstance(ov, dict):
        for k, v in ov.items():
            _analyse(base.get(k, _MISSING), v, f"{path}/{k}", res)
        return
    if isinstance(base, list) and _is_list_patch(ov):
        same = merge(base, ov, path) == base
        (res["removable"] if same else res["overrides"]).append(here)
        return
    (res["removable"] if merge(base, ov) == base else res["overrides"]).append(here)


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover
        return "<missing>"


_MISSING = _Missing()


def reduce_overlay(base: Any, full: Any) -> Any:
    """The minimal overlay that, merged over ``base``, gives ``full`` (migration of a whole-file overlay).

    Returns ``None`` when ``full == base`` (nothing to override). A key in ``base`` that ``full`` lacks becomes
    ``__delete__`` so the old whole-file behaviour is preserved exactly.
    """
    r = _reduce(base, full)
    return None if r is _SAME else r


class _Same:
    pass


_SAME = _Same()


def _reduce(base: Any, full: Any) -> Any:
    if full == base:
        return _SAME
    if isinstance(base, dict) and isinstance(full, dict):
        out: dict[str, Any] = {}
        for k, v in full.items():
            if k in base:
                r = _reduce(base[k], v)
                if r is not _SAME:
                    out[k] = r
            else:
                out[k] = copy.deepcopy(v)
        for k in base:
            if k not in full:
                out[k] = DELETE
        return out
    if isinstance(base, list) and isinstance(full, list):
        removed = [x for x in base if x not in full]
        extras = [x for x in full if x not in base]
        kept = [x for x in base if x in full]
        if full == kept + extras and (removed or extras):
            patch: dict[str, Any] = {}
            if removed:
                patch["__remove__"] = removed
            if extras:
                patch["__append__"] = extras
            return patch
    return copy.deepcopy(full)


# ----------------------------------------------------------------------------------------------------------------------
# file level
# ----------------------------------------------------------------------------------------------------------------------
def _yaml():
    import yaml  # PyYAML is a hard dependency of the trader; imported lazily so a missing one is a loud fallback
    return yaml


def _dump(data: Any) -> str:
    y = _yaml()

    class _NoAlias(y.SafeDumper):
        def ignore_aliases(self, data):
            return True

    return y.dump(data, Dumper=_NoAlias, sort_keys=False, default_flow_style=False, allow_unicode=True, width=10_000)


def merge_texts(main_text: str, overlay_text: str, rel: str = "config/file.yaml") -> tuple[str, dict[str, Any]]:
    """``(merged_text, report)``. Raises :class:`OverlayError` for anything unusable."""
    y = _yaml()
    try:
        main = y.safe_load(main_text)
    except Exception as exc:
        raise OverlayError(f"main's {rel} does not parse: {exc}") from exc
    try:
        ov = y.safe_load(overlay_text)
    except Exception as exc:
        raise OverlayError(f"overlay {rel} does not parse: {exc}") from exc
    if ov is None:
        raise OverlayError(f"overlay {rel} is empty (an empty overlay file is almost certainly a mistake: delete it to use main)")
    if not isinstance(ov, dict) or not isinstance(main, dict):
        raise OverlayError(f"overlay {rel} / main must both be YAML mappings at the top level")
    rep = {**analyse(main, ov), "hides": list_hides(main, ov)}
    merged = merge(main, ov)
    if merged == main:
        return main_text, {**rep, "effective": False}
    text = GENERATED_HEADER.format(rel=rel) + _dump(merged)
    try:
        round_trip = y.safe_load(text)
    except Exception as exc:
        raise OverlayError(f"merged {rel} does not re-parse: {exc}") from exc
    if round_trip != merged:
        raise OverlayError(f"merged {rel} does not round-trip to the same data")
    return text, {**rep, "effective": True}


def _main_text(repo_dir: Path, rel: str, ref: str = "HEAD") -> str | None:
    """main's version: ``git show <ref>:<rel>`` (HEAD after the hard reset; ``origin/main`` before it), else the on-disk
    file, else None."""
    try:
        out = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=str(repo_dir), capture_output=True, text=True, timeout=60, check=False)
        if out.returncode == 0:
            return out.stdout
    except Exception as exc:  # noqa: BLE001  # falls through to the on-disk read below
        logger.warning("[overlay] git show %s:%s failed (%s); reading the on-disk file", ref, rel, exc)
    p = repo_dir / rel
    return p.read_text(encoding="utf-8") if p.exists() else None


def _atomic_write(dst: Path, text: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dst.name + ".", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _atomic_copy(src: Path, dst: Path) -> None:
    """Copy via a temp file in the destination directory + ``os.replace``: a reader sees the old or the new file, never a
    truncated one (the 2026-12-02 torn read of strategies.yaml was a non-atomic in-place rewrite)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dst.name + ".", suffix=".tmp", dir=str(dst.parent))
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _cap(report: dict[str, Any]) -> dict[str, Any]:
    out = dict(report)
    for k in ("overrides", "removable", "new_keys"):
        if k in out:
            out[f"{k}_count"] = len(out[k])
            out[k] = out[k][:_MAX_LISTED]
    if out.get("hides"):
        out["hides_count"] = len(out["hides"])
        out["hides"] = [{**h, "hidden_count": len(h["hidden"]), "hidden": h["hidden"][:_MAX_LISTED]} for h in out["hides"][:_MAX_LISTED]]
    return out


def apply_overlay_dir(
    overlay_dir: Path,
    repo_dir: Path,
    *,
    main_text_fn: Callable[[Path, str], str | None] | None = None,
    alert_fn: Callable[[str, str, str], None] | None = None,
    report_path: Path | None = None,
    prepared: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply every file under ``<overlay_dir>/config``. Never raises. Returns the report (also written to disk).

    ``prepared`` (from :func:`prepare_overlay_dir`, computed BEFORE the hard reset) lets the post-reset step be a bare
    atomic rename: an entry is used only when its key (overlay sha + main text sha) matches what is on hand now."""
    main_text_fn = main_text_fn or _main_text
    report_path = report_path or (overlay_dir.parent / REPORT_NAME)
    prev = _read_json(report_path)
    files: dict[str, Any] = {}
    root = overlay_dir / "config"
    sources = sorted(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
    for src in sources:
        rel = src.relative_to(overlay_dir).as_posix()
        entry: dict[str, Any] = {"sha256": _sha(src)}
        try:
            entry.update(_apply_one(src, repo_dir, rel, main_text_fn, (prepared or {}).get(rel)))
        except OverlayError as exc:
            entry.update({"status": "malformed", "error": str(exc)})
            logger.error("[overlay] %s MALFORMED, main's file stays: %s", rel, exc)
        except Exception as exc:  # the deploy tick must never fail on an overlay; fall back to main
            entry.update({"status": "malformed", "error": f"{type(exc).__name__}: {exc}"})
            logger.exception("[overlay] %s failed, main's file stays", rel)
        files[rel] = entry
        _maybe_alert(rel, entry, (prev.get("files") or {}).get(rel), alert_fn)
    report = {"schema": "config-overlay-report/v1", "applied_at": _now(), "overlay_dir": str(overlay_dir),
              "population": f"{len(files)} file(s) under {root}", "files": files}
    try:
        _atomic_write(report_path, json.dumps(report, indent=1, sort_keys=True, default=str))
    except Exception as exc:  # noqa: BLE001
        logger.error("[overlay] could not write report %s: %s", report_path, exc)
    return report


def _prep_key(overlay_text: str, main_text: str) -> str:
    return hashlib.sha256(overlay_text.encode()).hexdigest() + ":" + hashlib.sha256(main_text.encode()).hexdigest()


def prepare_overlay_dir(overlay_dir: Path, repo_dir: Path, *, ref: str = "origin/main") -> dict[str, Any]:
    """Compute every YAML merge against ``ref`` WITHOUT touching the working tree (run before ``git reset --hard``).
    Never raises; an entry that cannot be prepared is simply absent and is computed at apply time."""
    out: dict[str, Any] = {}
    root = overlay_dir / "config"
    for src in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in YAML_SUFFIXES) if root.is_dir() else []:
        rel = src.relative_to(overlay_dir).as_posix()
        try:
            main_text = _main_text(repo_dir, rel, ref)
            if main_text is None:
                continue
            ov_text = src.read_text(encoding="utf-8")
            text, rep = merge_texts(main_text, ov_text, rel)
            out[rel] = {"key": _prep_key(ov_text, main_text), "text": text, "rep": rep}
        except Exception as exc:  # noqa: BLE001  # apply recomputes (and reports/alerts) this file itself
            logger.warning("[overlay] could not prepare %s (%s); apply will compute it", rel, exc)
    return out


def _apply_one(src: Path, repo_dir: Path, rel: str, main_text_fn, prep: dict[str, Any] | None = None) -> dict[str, Any]:
    dst = repo_dir / rel
    overlay_text = src.read_text(encoding="utf-8")
    main_text = main_text_fn(repo_dir, rel) if rel.endswith(YAML_SUFFIXES) else None
    if not rel.endswith(YAML_SUFFIXES) or main_text is None:
        # non-YAML, or a file main does not have: whole-file copy (the pre-2026-12-02 behaviour), validated if YAML.
        if rel.endswith(YAML_SUFFIXES):
            try:
                _yaml().safe_load(overlay_text)
            except Exception as exc:
                raise OverlayError(f"overlay {rel} does not parse: {exc}") from exc
        _atomic_copy(src, dst)
        logger.info("[overlay] copied whole %s (%s)", rel, "new file" if rel.endswith(YAML_SUFFIXES) else "not YAML")
        return {"status": "whole_file_copy"}
    if prep and prep.get("key") == _prep_key(overlay_text, main_text):
        merged, rep = prep["text"], prep["rep"]
    else:
        merged, rep = merge_texts(main_text, overlay_text, rel)
    cur = dst.read_text(encoding="utf-8") if dst.exists() else None
    if cur != merged:
        _atomic_write(dst, merged)
    status = "merged" if rep["effective"] else "noop"
    logger.info("[overlay] %s %s: %d override(s), %d removable, %d new key(s)", status, rel,
                len(rep["overrides"]), len(rep["removable"]), len(rep["new_keys"]))
    return {"status": status, **_cap(rep)}


# ----------------------------------------------------------------------------------------------------------------------
# VM-OVERLAY-RESET-WINDOW: keep `git reset --hard` from ever touching an overlaid file.
#   skip-worktree cannot do it: with core.sparseCheckout on (the VM's shape) git clears the bit on present files and the reset
#   rewrites them (tested 2026-12-03). So instead the reset runs against a SYNTHETIC commit whose tree is origin/main minus the
#   overlaid paths, after those paths are dropped from the INDEX only (`git rm --cached`): they are then untracked files in
#   the work tree, which `reset --hard` leaves alone. Afterwards `git reset --mixed origin/main` puts HEAD and the index at
#   main (index only; the work tree keeps the overlay copy, as after any apply).
#   protect (before the reset): write each prepared merge (overlay over the NEW main) atomically, drop the index entries, build
#   the synthetic commit; prints/returns its sha. verify+release (after the apply): check every protected file equals what it
#   should and remove the state. Every step is best effort: when protect returns no commit the caller does the plain reset.
# ----------------------------------------------------------------------------------------------------------------------
def _git(repo_dir: Path, *args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(repo_dir), input=stdin, capture_output=True, text=True, timeout=40,
                          check=False, env={**os.environ, **env} if env else None)


def _tree_without(repo_dir: Path, treeish: str, rels: Sequence[str]) -> str:
    """The sha of ``treeish`` with every path in ``rels`` removed, rebuilt with ls-tree + mktree on ONLY the directories along those
    paths (no index, no sparse evaluation, no work-tree read). Raises RuntimeError on any git failure."""
    def build(tree: str, paths: List[List[str]]) -> str:
        ls = _git(repo_dir, "ls-tree", tree)
        if ls.returncode != 0:
            raise RuntimeError(f"ls-tree {tree}: {ls.stderr.strip()[:100]}")
        drop = {p[0] for p in paths if len(p) == 1}
        deeper: Dict[str, List[List[str]]] = {}
        for p in paths:
            if len(p) > 1:
                deeper.setdefault(p[0], []).append(p[1:])
        lines = []
        for ln in ls.stdout.splitlines():
            meta, _, name = ln.partition("\t")
            mode, typ, sha = meta.split()
            if name in drop:
                continue
            if name in deeper and typ == "tree":
                sha = build(sha, deeper[name])
            lines.append(f"{mode} {typ} {sha}\t{name}")
        mk = _git(repo_dir, "mktree", stdin="\n".join(lines) + "\n" if lines else "")
        if mk.returncode != 0 or not mk.stdout.strip():
            raise RuntimeError(f"mktree: {mk.stderr.strip()[:100]}")
        return mk.stdout.strip()

    return build(treeish, [r.split("/") for r in rels])


def protect_overlaid_paths(overlay_dir: Path, repo_dir: Path, state_path: Path, *, ref: str = "origin/main",
                           prepared: dict[str, Any] | None = None) -> dict[str, Any]:
    """Never raises. Returns {"protected": [rel...], "skipped": {rel: why}, "commit": sha | None, "expected": {rel: sha256}}.
    ``commit`` is None (and nothing is left changed in the index) when it could not be made: the caller then resets plainly."""
    out: dict[str, Any] = {"protected": [], "skipped": {}, "commit": None, "expected": {}}
    root = overlay_dir / "config"
    sources = sorted(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
    candidates: list[str] = []
    expected: dict[str, str] = {}
    for src in sources:
        rel = src.relative_to(overlay_dir).as_posix()
        try:
            if not _git(repo_dir, "ls-tree", ref, "--", rel).stdout.strip():
                out["skipped"][rel] = f"not in {ref}"          # untracked on main: the reset does not touch it
                continue
            dst = repo_dir / rel
            if not dst.exists():
                out["skipped"][rel] = "not in the work tree"
                continue
            prep = (prepared or {}).get(rel)
            if prep and rel.endswith(YAML_SUFFIXES):
                main_text = _main_text(repo_dir, rel, ref)
                if main_text is not None and prep.get("key") == _prep_key(src.read_text(encoding="utf-8"), main_text):
                    if dst.read_text(encoding="utf-8") != prep["text"]:
                        _atomic_write(dst, prep["text"])       # overlay over the NEW main, before the reset runs
            expected[rel] = _sha(dst)
            candidates.append(rel)
        except Exception as exc:  # noqa: BLE001
            out["skipped"][rel] = f"{type(exc).__name__}: {exc}"
    if not candidates:
        return out
    try:
        # The synthetic tree is built with tree plumbing (ls-tree + mktree) on ONLY the directories that hold the overlaid paths.
        # `git read-tree <ref>` into a temp index evaluated the whole tree against the sparse patterns and timed out at 120 s on the
        # VM (12:39Z and 12:44Z ticks, 2026-12-03), costing every tick two minutes and the protection.
        tree_sha = _tree_without(repo_dir, f"{ref}^{{tree}}", candidates)
        commit = _git(repo_dir, "commit-tree", tree_sha, "-p", ref, "-m", "overlay-protect: origin/main minus overlaid paths",
                      env={"GIT_AUTHOR_NAME": "overlay-protect", "GIT_AUTHOR_EMAIL": "overlay-protect@localhost",
                           "GIT_COMMITTER_NAME": "overlay-protect", "GIT_COMMITTER_EMAIL": "overlay-protect@localhost"})
        if commit.returncode != 0 or not commit.stdout.strip():
            for rel in candidates:
                out["skipped"][rel] = f"synthetic commit failed: {commit.stderr.strip()[:100]}"
            return out
        rm = _git(repo_dir, "rm", "--cached", "-q", "--ignore-unmatch", "--", *candidates)
        if rm.returncode != 0:
            for rel in candidates:
                out["skipped"][rel] = f"git rm --cached failed: {rm.stderr.strip()[:100]}"
            return out
        out.update({"protected": candidates, "commit": commit.stdout.strip(), "expected": expected})
    except Exception as exc:  # noqa: BLE001
        for rel in candidates:
            out["skipped"][rel] = f"{type(exc).__name__}: {exc}"
    try:
        _atomic_write(state_path, json.dumps({"protected": out["protected"], "expected": out["expected"], "commit": out["commit"]}))
    except Exception as exc:  # noqa: BLE001
        logger.error("[overlay] could not write protect state %s: %s", state_path, exc)
    return out


def release_overlaid_paths(repo_dir: Path, state_path: Path) -> dict[str, Any]:
    """After the overlay apply: say whether every protected file still equals the merged value it had before the reset (so the
    exposure window was 0), then remove the state. Also safe on a stale state from a crashed tick (it just clears it)."""
    st = _read_json(state_path)
    expected = st.get("expected") or {}
    differs = []
    for rel, sha in expected.items():
        try:
            if _sha(repo_dir / rel) != sha:
                differs.append(rel)
        except Exception:  # noqa: BLE001
            differs.append(rel)
    try:
        state_path.unlink()
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning("[overlay] could not remove %s: %s", state_path, exc)
    return {"checked": len(expected), "differs": differs, "window": "0" if expected and not differs else ("n/a" if not expected else "differs")}


def _hides_fingerprint(entry: dict[str, Any] | None) -> str | None:
    h = (entry or {}).get("hides")
    return json.dumps(h, sort_keys=True, default=str) if h else None


def _maybe_alert(rel: str, entry: dict[str, Any], prev: dict[str, Any] | None, alert_fn) -> None:
    """ONE alert per (file, overlay content) for a malformed overlay; none while unchanged and still malformed.
    ONE alert per (file, hidden set) when an overlay list hides entries that main has (the overlay still applies: a warning, no gate)."""
    fp = _hides_fingerprint(entry)
    if fp and fp != _hides_fingerprint(prev):
        parts = "; ".join(f"{h['path']}: hides {h['hidden_count'] if 'hidden_count' in h else len(h['hidden'])} of main's {h['base_n']} "
                          f"({', '.join(h['hidden'][:6])}{'...' if len(h['hidden']) > 6 else ''})" for h in entry["hides"])
        logger.warning("[overlay] %s: an overlay list REPLACES main's and hides entries main has: %s", rel, parts)
        try:
            (alert_fn or _default_alert)("config_overlay_hides_main_entries", rel,
                                         f"VM config overlay {rel} has a LIST that replaces main's and hides entries main has "
                                         f"(overlay lists replace; use __append__/__remove__ or delete the overlay list): {parts}")
        except Exception:  # allow-silent: best-effort alert; the warning log + report carry it
            logger.exception("[overlay] hides alert failed")
    if entry.get("status") != "malformed":
        return
    if prev and prev.get("status") == "malformed" and prev.get("sha256") == entry.get("sha256"):
        return
    msg = (f"VM config overlay {rel} is MALFORMED; the repo (main) copy is in effect, nothing was emptied: "
           f"{entry.get('error')}")
    try:
        (alert_fn or _default_alert)("config_overlay_malformed", rel, msg)
    except Exception:  # allow-silent: the alert is best-effort; the ERROR log + report already carry it
        logger.exception("[overlay] alert failed")


def _default_alert(kind: str, rel: str, msg: str) -> None:
    from src.runtime import alerts_ledger
    alerts_ledger.append(kind, "deploy", msg, priority="high", dedup_key=f"{kind}:{rel}", delivered="unknown")
    try:
        from src.runtime.notify import send_telegram_direct
        send_telegram_direct(msg, parse_mode=None, kind=kind, channel="deploy", priority="high", dedup_key=f"{kind}:{rel}")
    except Exception:  # noqa: BLE001  # allow-silent: no credentials / no network on this host; the ledger row stands
        logger.warning("[overlay] telegram alert not sent")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(p: Path) -> dict[str, Any]:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  # allow-silent: no prior report is the normal first run
        return {}


def migrate_whole_file_overlays(overlay_dir: Path, repo_dir: Path, *, accounts_whole: Path | None = None,
                                apply: bool = False, main_text_fn: Callable[[Path, str], str | None] | None = None,
                                stamp: str | None = None) -> dict[str, Any]:
    """Plan (``apply=False``, the default; writes nothing) or perform the rewrite of each whole-file overlay as its
    field-level reduction. Every reduction is verified: ``merge(main, reduced) == whole`` or the file is skipped.
    ``apply`` backs the original up under ``<overlay_dir>/../overlay-backup/<stamp>/`` first. The caller (the ops job)
    owns ``.env`` / restarts; this only rewrites overlay files."""
    y = _yaml()
    main_text_fn = main_text_fn or _main_text
    stamp = stamp or _now().replace(":", "")
    jobs: list[tuple[str, Path, Path]] = []   # (rel, whole file, overlay destination)
    root = overlay_dir / "config"
    for src in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix in YAML_SUFFIXES) if root.is_dir() else []:
        jobs.append((src.relative_to(overlay_dir).as_posix(), src, src))
    if accounts_whole is not None:
        jobs.append(("config/accounts.yaml", accounts_whole, overlay_dir / "config" / "accounts.yaml"))
    plan: dict[str, Any] = {}
    for rel, whole, dest in jobs:
        try:
            main_text = main_text_fn(repo_dir, rel)
            if main_text is None:
                plan[rel] = {"status": "skipped", "why": "main has no such file (stays a whole-file copy)"}
                continue
            main_obj, whole_obj = y.safe_load(main_text), y.safe_load(whole.read_text(encoding="utf-8"))
            red = reduce_overlay(main_obj, whole_obj)
            if red is None:
                plan[rel] = {"status": "identical_to_main", "action": "delete the overlay file", "overlay_keys": 0}
                new_text = None
            else:
                if merge(main_obj, red) != whole_obj:
                    raise OverlayError("reduction does not reproduce the whole-file overlay")
                new_text = _dump(red)
                rep = analyse(main_obj, red)
                plan[rel] = {"status": "reducible", "bytes_before": whole.stat().st_size, "bytes_after": len(new_text),
                             **_cap({k: rep[k] for k in ("overrides", "new_keys")})}
            if apply:
                bdir = overlay_dir.parent / "overlay-backup" / stamp
                bdir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(whole, bdir / rel.replace("/", "__"))
                if new_text is None:
                    if dest.exists():
                        dest.unlink()
                else:
                    _atomic_write(dest, new_text)
                plan[rel]["applied"] = True
        except Exception as exc:  # noqa: BLE001  # one file failing never blocks the others; it stays as it is
            plan[rel] = {"status": "skipped", "why": f"{type(exc).__name__}: {exc}"}
    return {"schema": "config-overlay-migration/v1", "apply": apply, "population": f"{len(jobs)} whole-file overlay(s)", "files": plan}


# ----------------------------------------------------------------------------------------------------------------------
# CLI:  python3 -m src.config.config_overlay apply|report|reduce ...
# ----------------------------------------------------------------------------------------------------------------------

# ----------------------------------------------------------------------------------------------------------------------
# VM-OVERLAY-RESET-WINDOW (2026-12-03): ALERT when the roster the TRADING PROCESS holds diverges from main + overlay.
#   MEASURED 2026-12-03: 19:50:06Z-20:04Z the trader held main's accounts.yaml roster (tlt_pullback_1h on alpaca_live and
#   alpaca_portfolio, real money, after a 17:44Z overlay demotion) for ~14 min, and nothing said so; earlier the same day a
#   checkout window put main's roster in the process for ~5 s every 15 min. This compares the process's own stamp
#   (runtime_status.json -> process.accounts_yaml.resolved, written by src/units/accounts::_stamp_accounts) with
#   main (HEAD) deep-merged with overlay/config/accounts.yaml, every ict-git-sync tick. A divergence seen on TWO consecutive
#   checks (> 1 tick: the first can be the normal one-tick reload lag) raises ONE alert per divergence; an overlay file
#   that existed at the last check and is gone now raises one too (removal may be on purpose: it is a notice, not a gate).
#   READ-ONLY and alert-only: it never changes a file, a mode or an order (no new gate; Prime Directive: no halting).
# ----------------------------------------------------------------------------------------------------------------------
LOADED_CHECK_NAME = "config-overlay-loaded-check.json"
ACCOUNTS_REL = "config/accounts.yaml"
_STATUS_MAX_AGE_S = 900


def _expected_rosters(merged: dict[str, Any]) -> dict[str, list[str] | None]:
    """Per account, the routed strategies ``load_accounts`` would build from ``merged`` (``enabled: false`` accounts are
    skipped there, so here too; a missing ``strategies`` key is ``None``, as in TradingAccount)."""
    out: dict[str, list[str] | None] = {}
    for name, cfg in ((merged or {}).get("accounts") or {}).items():
        if not isinstance(cfg, dict) or cfg.get("enabled") is False:
            continue
        out[str(name)] = None if "strategies" not in cfg else [str(x) for x in (cfg.get("strategies") or [])]
    return out


def _parse_utc(ts: Any) -> float | None:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        return None


def check_loaded_roster(overlay_dir: Path, repo_dir: Path, status_path: Path, state_path: Path, *,
                        main_text_fn: Callable[[Path, str], str | None] | None = None,
                        alert_fn: Callable[[str, str, str], None] | None = None,
                        now: float | None = None) -> dict[str, Any]:
    """Compare the trader's loaded accounts roster with main + overlay. Never raises. Returns
    ``{"state": "ok"|"diverged"|"unknown", ...}``; ``unknown`` (we could not look) is never folded into ``ok``."""
    import time as _time
    now = _time.time() if now is None else now
    main_text_fn = main_text_fn or _main_text
    prev = _read_json(state_path)
    res: dict[str, Any] = {"checked_at": _now(), "state": "unknown"}
    # 1) overlay files that vanished since the last check (any file under overlay/config).
    root = overlay_dir / "config"
    files_now = sorted(p.relative_to(overlay_dir).as_posix() for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
    gone = [f for f in (prev.get("overlay_files") or []) if f not in files_now]
    res["overlay_files"] = files_now
    if gone:
        res["overlay_files_gone"] = gone
        msg = (f"VM config overlay file(s) REMOVED since the last check: {', '.join(gone)}. main's values for those keys are "
               f"now in effect (e.g. a demoted leg is back on its main roster). If this was not deliberate, restore from "
               f"overlay-retired/ or the ops ledger's revert.")
        logger.warning("[overlay] %s", msg)
        try:
            (alert_fn or _default_alert)("config_overlay_file_removed", ",".join(gone), msg)
        except Exception:  # allow-silent: best-effort alert; the WARNING log + state file carry it
            logger.exception("[overlay] removal alert failed")
    try:
        # 2) expected: main (HEAD) + overlay (main alone when there is no overlay or it is malformed: what apply leaves).
        y = _yaml()
        main_text = main_text_fn(repo_dir, ACCOUNTS_REL)
        if main_text is None:
            raise OverlayError(f"main has no {ACCOUNTS_REL}")
        ov = overlay_dir / ACCOUNTS_REL
        merged_text, basis = main_text, "main (no overlay)"
        if ov.is_file():
            try:
                merged_text, _rep = merge_texts(main_text, ov.read_text(encoding="utf-8"), ACCOUNTS_REL)
                basis = "main + overlay"
            except OverlayError as exc:
                basis = f"main (overlay malformed: {exc})"
        expected = _expected_rosters(y.safe_load(merged_text))
        res["expected_basis"] = basis
        # 3) loaded: what the process stamped.
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            res["why"] = f"{status_path} unreadable ({type(exc).__name__}: {exc}): could not look at the process"
            return _save_loaded_check(state_path, prev, res, None)
        blk = ((status or {}).get("process") or {}).get("accounts_yaml") or {}
        if blk.get("held_state") != "loaded" or not isinstance(blk.get("resolved"), dict):
            res["why"] = "the process has not published an accounts stamp (not ticked since boot, or an older build)"
            return _save_loaded_check(state_path, prev, res, None)
        snap = _parse_utc(((status or {}).get("process") or {}).get("snapshot_utc"))
        if snap is None or now - snap > _STATUS_MAX_AGE_S:
            res["why"] = f"the process snapshot is stale or undated ({(status.get('process') or {}).get('snapshot_utc')})"
            return _save_loaded_check(state_path, prev, res, None)
        loaded = {k: (None if (v or {}).get("strategies") is None else list(v["strategies"])) for k, v in blk["resolved"].items()}
        res["loaded_at_utc"] = blk.get("loaded_at_utc")
        diff = {a: {"expected": expected.get(a, "absent"), "loaded": loaded.get(a, "absent")}
                for a in sorted(set(expected) | set(loaded)) if expected.get(a, "absent") != loaded.get(a, "absent")}
        if not diff:
            res["state"] = "ok"
            if prev.get("alerted_fp"):
                logger.info("[overlay] loaded roster matches main + overlay again (divergence cleared)")
            return _save_loaded_check(state_path, prev, res, None)
        res["state"] = "diverged"
        res["diff"] = diff
        fp = hashlib.sha256(json.dumps(diff, sort_keys=True).encode()).hexdigest()[:16]
        streak = (int(prev.get("streak") or 0) + 1) if prev.get("fp") == fp else 1
        res["streak"] = streak
        logger.warning("[overlay] loaded accounts roster DIVERGES from %s (check %d): %s", basis, streak, _capped(diff, 600))
        alerted = prev.get("alerted_fp")
        if streak >= 2 and alerted != fp:
            parts = "; ".join(f"{a}: loaded {d['loaded']} expected {d['expected']}" for a, d in list(diff.items())[:6])
            msg = (f"TRADER ROSTER DIVERGES from {basis} on 2 consecutive git-sync checks (since "
                   f"{prev.get('since') or res['checked_at']}): {parts}. The running trader is not trading the configured "
                   f"roster; check overlay/config/accounts.yaml, config-overlay-report.json and /api/bot/runtime-config.")
            try:
                (alert_fn or _default_alert)("config_overlay_roster_diverged", ACCOUNTS_REL, msg)
                alerted = fp
            except Exception:  # allow-silent: best-effort; the WARNING log + state file carry it, retried next check
                logger.exception("[overlay] divergence alert failed")
        res["alerted"] = alerted == fp
        return _save_loaded_check(state_path, prev, res, {"fp": fp, "streak": streak, "alerted_fp": alerted,
                                                          "since": prev.get("since") if prev.get("fp") == fp else res["checked_at"]})
    except Exception as exc:  # the check must never fail a deploy tick
        logger.exception("[overlay] loaded-roster check failed")
        res["why"] = f"{type(exc).__name__}: {exc}"
        return _save_loaded_check(state_path, prev, res, None)


def _capped(obj: Any, max_len: int) -> str:
    """Valid JSON within ``max_len`` (a char-slice of json.dumps cuts mid-token: json-notes-cap-guard)."""
    from src.utils.json_notes import dump_capped
    return dump_capped(json.loads(json.dumps(obj, default=str)), max_len)


def _save_loaded_check(state_path: Path, prev: dict[str, Any], res: dict[str, Any], div: dict[str, Any] | None) -> dict[str, Any]:
    state = {"schema": "config-overlay-loaded-check/v1", **res}
    if div is not None:
        state.update(div)
    elif res["state"] == "unknown":
        # we could not look: keep the running divergence streak as it was (neither confirmed nor cleared)
        state.update({k: prev[k] for k in ("fp", "streak", "alerted_fp", "since") if k in prev})
    state.setdefault("overlay_files", prev.get("overlay_files") or [])
    try:
        _atomic_write(state_path, json.dumps(state, indent=1, sort_keys=True, default=str))
    except Exception as exc:  # noqa: BLE001
        logger.error("[overlay] could not write %s: %s", state_path, exc)
    return state


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="config_overlay")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="deploy-tick step: merge every overlay/config file over main's (never fails the tick)")
    a.add_argument("--overlay-dir", required=True)
    a.add_argument("--repo-dir", required=True)
    a.add_argument("--prepared", help="the file `prepare` wrote (optional; used only where its keys still match)")
    pp = sub.add_parser("prepare", help="before git reset: precompute the merges (against origin/main) into --out; touches no config")
    pp.add_argument("--overlay-dir", required=True)
    pp.add_argument("--repo-dir", required=True)
    pp.add_argument("--ref", default="origin/main")
    pp.add_argument("--out", required=True)
    pr = sub.add_parser("protect", help="before git reset: drop overlaid paths from the index and print a synthetic commit (origin/main minus them) to reset to")
    pr.add_argument("--overlay-dir", required=True)
    pr.add_argument("--repo-dir", required=True)
    pr.add_argument("--ref", default="origin/main")
    pr.add_argument("--prepared")
    pr.add_argument("--state", required=True)
    rl = sub.add_parser("release", help="after the overlay apply: verify the protected files and remove the state")
    rl.add_argument("--repo-dir", required=True)
    rl.add_argument("--state", required=True)
    r = sub.add_parser("report", help="read-only: what each overlay file overrides / could drop (does not write)")
    r.add_argument("--overlay-dir", required=True)
    r.add_argument("--repo-dir", required=True)
    d = sub.add_parser("reduce", help="migration: print the field-level overlay equivalent to a whole-file overlay file")
    d.add_argument("--rel", required=True, help="path under the repo, e.g. config/strategies.yaml")
    d.add_argument("--whole", required=True, help="the whole-file overlay (or ACCOUNTS_YAML_PATH) file to reduce")
    d.add_argument("--repo-dir", required=True)
    d.add_argument("--out", help="write here instead of stdout")
    ck = sub.add_parser("check-loaded", help="every tick: alert when the trader's loaded accounts roster != main + overlay (alert only)")
    ck.add_argument("--overlay-dir", required=True)
    ck.add_argument("--repo-dir", required=True)
    ck.add_argument("--status", help="default: runtime_logs_dir()/runtime_status.json (the writer's own path)")
    ck.add_argument("--state", help="default: <overlay-dir>/../" + LOADED_CHECK_NAME)
    m = sub.add_parser("migrate", help="migration: reduce every whole-file overlay to its field-level form (dry-run unless --apply)")
    m.add_argument("--overlay-dir", required=True)
    m.add_argument("--repo-dir", required=True)
    m.add_argument("--accounts-whole", help="the ACCOUNTS_YAML_PATH file, to fold into overlay/config/accounts.yaml")
    m.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stderr)
    try:
        if args.cmd == "apply":
            prep = _read_json(Path(args.prepared)) if args.prepared else None
            rep = apply_overlay_dir(Path(args.overlay_dir), Path(args.repo_dir), prepared=prep)
            print(json.dumps({k: {"status": v.get("status")} for k, v in rep["files"].items()}))
        elif args.cmd == "prepare":
            _atomic_write(Path(args.out), json.dumps(prepare_overlay_dir(Path(args.overlay_dir), Path(args.repo_dir), ref=args.ref)))
        elif args.cmd == "protect":
            prep = _read_json(Path(args.prepared)) if args.prepared else None
            res = protect_overlaid_paths(Path(args.overlay_dir), Path(args.repo_dir), Path(args.state), ref=args.ref, prepared=prep)
            print(json.dumps({"protected": len(res["protected"]), "skipped": len(res["skipped"]), "commit": res["commit"],
                              "why_skipped": {k: str(v)[:100] for k, v in list(res["skipped"].items())[:5]}}))
        elif args.cmd == "release":
            print(json.dumps(release_overlaid_paths(Path(args.repo_dir), Path(args.state))))
        elif args.cmd == "report":
            with tempfile.TemporaryDirectory() as td:
                shadow = Path(td) / "repo"
                shadow.mkdir()
                rep = apply_overlay_dir(Path(args.overlay_dir), shadow, main_text_fn=lambda _r, rel: _main_text(Path(args.repo_dir), rel),
                                        alert_fn=lambda *_a: None, report_path=Path(td) / REPORT_NAME)
            print(json.dumps(rep, indent=1, sort_keys=True, default=str))
        elif args.cmd == "check-loaded":
            ov = Path(args.overlay_dir)
            if args.status:
                status_path = Path(args.status)
            else:
                from src.utils.paths import runtime_logs_dir
                status_path = runtime_logs_dir() / "runtime_status.json"
            st = check_loaded_roster(ov, Path(args.repo_dir), status_path,
                                     Path(args.state) if args.state else ov.parent / LOADED_CHECK_NAME)
            print(_capped({k: st.get(k) for k in ("state", "streak", "alerted", "expected_basis", "why", "overlay_files_gone", "diff")
                           if st.get(k) is not None}, 1500))
        elif args.cmd == "migrate":
            print(json.dumps(migrate_whole_file_overlays(
                Path(args.overlay_dir), Path(args.repo_dir),
                accounts_whole=Path(args.accounts_whole) if args.accounts_whole else None, apply=args.apply),
                indent=1, sort_keys=True, default=str))
        else:
            y = _yaml()
            main_text = _main_text(Path(args.repo_dir), args.rel)
            if main_text is None:
                raise OverlayError(f"main has no {args.rel}")
            red = reduce_overlay(y.safe_load(main_text), y.safe_load(Path(args.whole).read_text(encoding="utf-8")))
            text = _dump(red) if red is not None else "{}\n"
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
    except Exception:  # the CLI must never fail a deploy tick; apply already contains its own faults
        logger.exception("config_overlay %s failed", args.cmd)
        return 0 if args.cmd in ("apply", "prepare", "protect", "release", "check-loaded") else 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
