"""DESK-WAKE-SKIP-ALL-NEGATIVE -- do not spend a desk wake on a packet whose evidence can only produce no_trade.

Operator, 2026-12-03, verbatim: *"if we know that the evidence is going to produce no trade, then there's no point in wasting the capacity. But we
do need to make sure that the packets are being filed correctly"* (Manager 12-03c, Tier 2). When EVERY candidate history row of a packet is negative net of
the full cost stack, the VM still builds and LANDS the packet, writes an automatic ``no_trade`` decision row (``label_source: auto``, ``model: auto``,
reason :data:`REASON`, so it shows in the decisions feed) in the SAME commit, and does NOT post the wake marker. The skip is counted in the receipt.

The skip must never hide a packet defect: a packet with ANY could-not-look part still wakes. ``defects`` is that test -- the builder's own
``meta.missing_inputs`` (every entry that is not one of the standing, by-design gaps below), a history block that was not read, or a history row that is
unpriced or below the packet's own n floor. When in doubt, WAKE.

Report only / cost saver: no order path, no gate, nothing halts. Every function here is pure; the callers contain failures and fall back to waking.
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
REASON = "all rows negative net of cost"
SESSION = "auto-skip"
#: Gaps every packet carries by design (the builder says "not computed yet" / "no read" for them); they are NOT defects.
STANDING_SUFFIXES = (".regime_cell", ".spread", ".calendar", ".volume_24h", ".funding")
STANDING_KEYS = ("universe.light_tier",)
#: The ml[] block is not read by the scan builder (ml[] has no symbol/as_of, so no producer exists; row DESK-PACKET-ML-SCHEMA). Manager 12-03c,
#: 2026-12-03: this ONE named line is a standing gap, so the skip is not inert, but the auto row's reason SAYS the ML was not read. Any other
#: `ml` message (e.g. "ml: empty") is still a defect.
ML_GAP_KEY, ML_GAP_TEXT, ML_GAP_ROW = "ml", "served heads are not read", "DESK-PACKET-ML-SCHEMA"
ML_NOTE = f"ml not read (standing gap, row {ML_GAP_ROW})"


def ml_gap(packet: Mapping[str, Any]) -> bool:
    """True when the packet carries the standing 'served heads are not read' line (the skip then names it in its reason)."""
    meta = packet.get("meta") if isinstance(packet.get("meta"), Mapping) else {}
    return any(str(m).split(":", 1)[0].strip() == ML_GAP_KEY and ML_GAP_TEXT in str(m) for m in meta.get("missing_inputs") or [])


def desk_write():
    """.claude/skills/trading-desk/desk_write.py, loaded by file (the wake's one writer; compile + validate rules live there)."""
    name = "desk_write"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / ".claude" / "skills" / "trading-desk" / "desk_write.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def defects(packet: Mapping[str, Any]) -> List[str]:
    """Every reason this packet cannot be trusted to be 'all negative': a could-not-look part, an unread/unpriced/thin history. [] = none."""
    out: List[str] = []
    meta = packet.get("meta") if isinstance(packet.get("meta"), Mapping) else {}
    for m in meta.get("missing_inputs") or []:
        key = str(m).split(":", 1)[0].strip()
        if key in STANDING_KEYS or key.endswith(STANDING_SUFFIXES) or (key == ML_GAP_KEY and ML_GAP_TEXT in str(m)):
            continue
        out.append(f"missing_input {key}")
    hist = packet.get("history")
    if not isinstance(hist, Mapping) or hist.get("read_state") != "read":
        out.append(f"history not read (read_state={hist.get('read_state') if isinstance(hist, Mapping) else None})")
        return out
    if hist.get("net_of_full_cost_stack") is not True:
        out.append("history is not net of the full cost stack")
    rows = hist.get("rows") or []
    if not rows:
        out.append("history has no rows")
    floor = _num(hist.get("n_floor")) or 0
    for r in rows:
        if _num(r.get("mean_r")) is None or _num(r.get("n")) is None:
            out.append(f"history row unpriced ({r.get('symbol')} {r.get('side')} {r.get('horizon_bars')})")
        elif r["n"] < floor:
            out.append(f"history row below the n floor ({r.get('symbol')} {r.get('side')} {r.get('horizon_bars')}: n {r['n']} < {floor:g})")
    for blk in ("system_book", "desk_book"):
        b = packet.get(blk)
        if isinstance(b, Mapping) and b.get("read_state") == "could_not_look":
            out.append(f"{blk} could_not_look")
    return out


def assess(packet: Mapping[str, Any]) -> Dict[str, Any]:
    """{skip, reason, defects, rows, best_mean_r}. ``skip`` only when there is no defect AND every history row is negative net of cost."""
    d = defects(packet)
    rows = [r for r in ((packet.get("history") or {}).get("rows") or []) if isinstance(r, Mapping)] if isinstance(packet.get("history"), Mapping) else []
    means = [_num(r.get("mean_r")) for r in rows]
    best = max((m for m in means if m is not None), default=None)
    skip = not d and bool(means) and all(m is not None and m < 0 for m in means)
    return {"skip": skip, "reason": REASON if skip else None, "defects": d, "rows": len(rows), "best_mean_r": best,
            "ml_not_read": ml_gap(packet)}


def compile_row(packet: Mapping[str, Any], pointer: Mapping[str, Any], schema: Mapping[str, Any], *, now: datetime,
                skill_sha: Optional[str] = None) -> Dict[str, Any]:
    """The automatic no_trade row for ``packet``, compiled and validated by the desk's own writer (so it equals what the guard accepts).
    Raises ``ValueError`` with the reasons when the writer refuses it."""
    dw = desk_write()
    a = assess(packet)
    best = a["best_mean_r"]
    ml = f"; {ML_NOTE}" if a["ml_not_read"] else ""
    rationale = f"{REASON}: {a['rows']} history rows, best mean net R {best:+.3f}{ml}. Written by the VM; no model judged this packet."
    draft = {"action": "no_trade", "session": SESSION, "confidence": "measured", "basis": "record_only", "rationale": rationale,
             "auto_skip": True}
    try:
        row = dw.compile_row(draft, dict(pointer), dict(packet), dict(schema), now=now, skill_sha=skill_sha)
    except dw.Refused as exc:
        raise ValueError("; ".join(map(str, getattr(exc, "args", [exc])[0] if getattr(exc, "args", None) else [exc]))) from exc
    problems = dw.row_problems(row, dict(packet), dict(schema))
    if problems:
        raise ValueError("; ".join(problems))
    return row


SCHEMA_REL = "comms/schema/desk_decision.schema.json"


def prepare(stage: Path, pointer: Mapping[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    """For a freshly built packet in ``stage``: ``{"row", "assessment"}`` when it is an all-negative packet with no defect and its automatic
    no_trade row compiled AND validated; otherwise None (the caller wakes as before). Never raises: any failure here means 'wake' -- the
    skip may never hide a packet, so doubt always wakes."""
    import json
    import logging
    try:
        packet = json.loads((stage / str(pointer["path"])).read_text())
        a = assess(packet)
        if not a["skip"]:
            return None
        schema = json.loads((ROOT / SCHEMA_REL).read_text())
        return {"row": compile_row(packet, pointer, schema, now=now), "assessment": a}
    except Exception as exc:  # noqa: BLE001  # allow-silent: doubt wakes; logged once per call
        logging.getLogger(__name__).warning("desk_auto_skip: not skipping (%s: %s)", type(exc).__name__, str(exc)[:160])
        return None


__all__ = ["assess", "defects", "compile_row", "prepare", "ml_gap", "REASON", "SESSION", "ML_NOTE"]
