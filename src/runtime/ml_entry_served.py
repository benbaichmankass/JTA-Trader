"""The ONE served-ENTRY-model pointer (row ML-ENTRY-RETRAIN-CADENCE; Tier 2/3, held PR).

``ml/served/ENTRY_SERVED.json`` names the directory under ``ml/served/`` whose ``model.json`` the ``ml_entry`` leg serves
(``{"artifact_dir": "ml_decision_entry_v1", ...}``). A promoted candidate adds a NEW directory and repoints this file; the
old directory stays, so a revert is a one-line edit of the pointer. Absent or unusable pointer -> the original v1 directory,
with a WARNING (never a crash: the trader does not halt on a bad pointer, it serves what it served before).

Pure stdlib so the trader's strategy module, the live monitor and the research scripts can all import it.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SERVED_ROOT = Path(__file__).resolve().parents[2] / "ml" / "served"
POINTER = SERVED_ROOT / "ENTRY_SERVED.json"
DEFAULT_DIR = "ml_decision_entry_v1"
_DIR_RE = re.compile(r"^ml_decision_entry_v1(r[0-9]{8})?$")   # v1 or a dated revision of the v1 recipe; v2 is a different leg


def served_dir(pointer: Optional[Path] = None, root: Optional[Path] = None) -> str:
    pointer = pointer or POINTER
    root = root or SERVED_ROOT
    try:
        name = str(json.loads(pointer.read_text(encoding="utf-8"))["artifact_dir"])
        if not _DIR_RE.match(name):
            raise ValueError(f"artifact_dir {name!r} is not ml_decision_entry_v1[rYYYYMMDD]")
        if not (root / name / "model.json").is_file():
            raise FileNotFoundError(f"{name}/model.json missing")
        return name
    except FileNotFoundError as exc:
        if pointer.exists():
            logger.warning("ml_entry_served: pointer unusable (%s); serving %s", exc, DEFAULT_DIR)
        return DEFAULT_DIR
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged; falls back to the previously served directory
        logger.warning("ml_entry_served: pointer unusable (%s: %s); serving %s", type(exc).__name__, exc, DEFAULT_DIR)
        return DEFAULT_DIR


def served_artifact(pointer: Optional[Path] = None, root: Optional[Path] = None) -> Path:
    return (root or SERVED_ROOT) / served_dir(pointer, root) / "model.json"


def frozen_by_decision(pointer: Optional[Path] = None) -> Optional[dict]:
    """The operator decision that froze the served ENTRY artifact, or None.

    A structured ``frozen_by_decision`` mapping in ENTRY_SERVED.json (``date``, ``decision``, ``by``), written when the operator
    decides to keep a model served although it is old (field, not the prose ``note``). ``None`` = no decision on record
    (or the pointer is unreadable): callers treat that as "not frozen" and keep reporting as before."""
    try:
        d = json.loads((pointer or POINTER).read_text(encoding="utf-8")).get("frozen_by_decision")
    except Exception:  # noqa: BLE001  # allow-silent: a missing/unreadable pointer means no decision on record
        return None
    return dict(d) if isinstance(d, dict) and d.get("date") else None


def refit_clears_disjoint_bar(served_train_end: Any, root: Optional[Path] = None) -> Optional[str]:
    """The model_id of a NOT-served refit artifact that is newer than the served one AND carries
    ``promotion_bar.disjoint: true`` in its model.json (its promoting number is disjoint from the window that chose it;
    OPERATING-PLAN s2 'A number measured only over the grading window never promotes'), else None. The marker is written by
    the lane that promotes the refit; no artifact carries it today."""
    from datetime import datetime, timezone

    def _ts(v: Any):
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)

    try:
        served = _ts(served_train_end)
        for m in sorted((root or SERVED_ROOT).glob("ml_decision_entry_v1*/model.json")):
            if not _DIR_RE.match(m.parent.name):
                continue
            art = json.loads(m.read_text(encoding="utf-8"))
            if (art.get("promotion_bar") or {}).get("disjoint") is True and _ts(art["train_end_exclusive"]) > served:
                return str(art.get("model_id") or m.parent.name)
    except Exception:  # noqa: BLE001  # allow-silent: an unreadable artifact cannot re-arm anything
        return None
    return None
