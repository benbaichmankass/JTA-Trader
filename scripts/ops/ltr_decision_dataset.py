#!/usr/bin/env python3
"""ltr_decision_v1: the materialised join of every live-trade review with what was decided, what it was priced at and what happened
(row LTR-DECISION-DATASET, build (iv); manager 2026-12-05: "a materialised join, not a new writer").

ONE ROW PER review_id in comms/live_review/reviews.jsonl, LEFT-joined to
  outcomes.jsonl (latest computed_at per review_id), option_pricing.jsonl (one entry per option_class),
  comms/research/am_close_now_labels/labels.jsonl (close-now label per review_id).
Nothing is written to those stores; the output is a derived view under --out, rebuilt in full each run (idempotent, back-filled over every
review). A missing part is an explicit null PLUS a per-part ``read_state`` (present | absent | never_populated), never 0 and never dropped.
``validate()`` checks the join (one row per review, no orphan keys, coverage counts) and the summary reports every part's coverage so a
gap (e.g. reviews.applied true on 0 rows, replay_mismatch on option pricing) is a number, not a surprise.

Read-only toward config and orders. Gates this adds or changes: none.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path("/home/ubuntu/ict-runtime-config/ltr_option_grid")
SCHEMA = "ltr_decision_v1"
FEATURES = ("open_r", "peak_r", "giveback_r", "bars_held", "bars_since_peak", "r_to_stop", "r_to_target", "atr_now_over_entry")


def _rows(p: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
    except OSError:
        pass
    return out


def build(repo: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    reviews = _rows(repo / "comms" / "live_review" / "reviews.jsonl")
    outcomes = _rows(repo / "comms" / "live_review" / "outcomes.jsonl")
    pricing = _rows(repo / "comms" / "live_review" / "option_pricing.jsonl")
    labels = _rows(repo / "comms" / "research" / "am_close_now_labels" / "labels.jsonl")

    out_by: dict[str, dict[str, Any]] = {}
    for o in outcomes:  # latest computed_at wins
        rid = o.get("review_id")
        if rid and str(o.get("computed_at") or "") >= str(out_by.get(rid, {}).get("computed_at") or ""):
            out_by[rid] = o
    price_by: dict[str, dict[str, dict[str, Any]]] = {}
    for p in pricing:
        rid, cls = p.get("review_id"), p.get("option_class")
        if rid and cls:
            price_by.setdefault(rid, {})[cls] = p  # last row per class wins (file is append-ordered)
    label_by = {str(x.get("review_id")): x for x in labels if x.get("review_id")}

    rows: list[dict[str, Any]] = []
    for r in reviews:
        rid = r.get("review_id")
        feats = r.get("features_at_review") or r.get("state") or {}
        rec = r.get("recommendation") or {}
        disp = r.get("disposition") or {}
        o = out_by.get(rid)
        prices = price_by.get(rid, {})
        lab = label_by.get(str(rid))
        opts = r.get("options") or []
        applied = r.get("applied")
        row: dict[str, Any] = {
            "schema": SCHEMA, "review_id": rid, "order_package_id": r.get("order_package_id"), "trade_id": r.get("trade_id"),
            "leg": r.get("leg"), "reviewed_at": r.get("reviewed_at"), "accounts": r.get("accounts"),
            "trigger_event": (r.get("trigger") or {}).get("event"),
            "features": {k: feats.get(k) for k in FEATURES},
            "menu_n": len(opts) if opts else None,
            "menu_actions": sorted({str(x.get("action")) for x in opts if isinstance(x, dict)}) or None,
            "rec_action": rec.get("action"), "rec_level": rec.get("level"), "rec_basis": rec.get("basis"),
            "rec_confidence": rec.get("confidence"), "rec_ev_delta_r": rec.get("ev_delta_r"),
            "route": disp.get("route"), "applied": applied,
            "outcome": None if o is None else {k: o.get(k) for k in ("action", "applied", "net_r", "cf_r", "delta_r", "rec_r", "exit_reason",
                                                                  "pnl_provenance", "cf_method", "replay_fidelity", "closed_at", "computed_at")},
            "pricing": {cls: {k: p.get(k) for k in ("option_state", "reason", "delta_r", "cf_r", "cf_method")} for cls, p in sorted(prices.items())} or None,
            "pricing_priced": sum(1 for p in prices.values() if p.get("option_state") == "priced") if prices else None,
            "pricing_could_not": sum(1 for p in prices.values() if p.get("option_state") == "could_not_price") if prices else None,
            "close_now_label": None if lab is None else {k: lab.get(k) for k in ("price_state", "price_reason", "hold_r", "close_r", "d_close", "d_close_vs_realised")},
        }
        row["read_state"] = {
            "menu": "present" if opts else "absent",
            "peak_r": "present" if feats.get("peak_r") is not None else "absent",
            "applied": "never_populated" if applied in (None, False) else "present",  # see LTR-APPLIED-FIELD-ZERO
            "outcome": "absent" if o is None else ("present" if o.get("pnl_provenance") == "measured" else "estimated"),
            "pricing": "absent" if not prices else ("present" if row["pricing_priced"] else "all_could_not_price"),
            "close_now_label": "absent" if lab is None else ("present" if lab.get("price_state") == "priced" else "could_not_price"),
        }
        rows.append(row)
    return rows, {"reviews": len(reviews), "outcome_rows": len(outcomes), "pricing_rows": len(pricing), "label_rows": len(labels),
                  "outcome_review_ids": len(out_by), "pricing_review_ids": len(price_by), "label_review_ids": len(label_by),
                  "review_ids": {r.get("review_id") for r in reviews}}


def validate(rows: list[dict[str, Any]], src: dict[str, Any]) -> dict[str, Any]:
    ids = [r["review_id"] for r in rows]
    dup = [k for k, v in Counter(ids).items() if v > 1]
    n = len(rows)
    cov = {part: Counter(r["read_state"][part] for r in rows) for part in rows[0]["read_state"]} if rows else {}
    return {"ok": not dup and len(ids) == src["reviews"], "rows": n, "reviews_in_store": src["reviews"], "duplicate_review_ids": dup[:10],
            "unjoined_note": "distinct review_ids in outcomes/pricing/labels with no row in reviews.jsonl; they are dropped, counted here",
            "unjoined": {"outcomes": src["outcome_review_ids"] - sum(1 for r in rows if r["outcome"]),
                         "pricing": src["pricing_review_ids"] - sum(1 for r in rows if r["pricing"]),
                         "labels": src["label_review_ids"] - sum(1 for r in rows if r["close_now_label"])},
            "coverage": {p: dict(c) for p, c in cov.items()},
            "population": f"{n} reviews, comms/live_review/reviews.jsonl (all accounts, all triggers)"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-dir", type=Path, default=REPO)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    rows, src = build(a.repo_dir)
    v = validate(rows, src)
    a.out.mkdir(parents=True, exist_ok=True)
    tmp = a.out / "ltr_decision_v1.jsonl.tmp"
    tmp.write_text("".join(json.dumps(r, default=str, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(a.out / "ltr_decision_v1.jsonl")
    summ = {"schema": SCHEMA, "as_of": datetime.now(timezone.utc).isoformat(), **v}
    (a.out / "ltr_decision_v1.summary.json").write_text(json.dumps(summ, indent=1, default=str))
    for f in ("ltr_decision_v1.jsonl", "ltr_decision_v1.summary.json"):
        try:
            (a.out / f).chmod(0o644)
        except OSError:
            pass
    print(json.dumps({"rows": v["rows"], "ok": v["ok"], "coverage": v["coverage"]}))
    return 0  # never a halt: a failed validation is in the summary and the exit line


if __name__ == "__main__":
    sys.exit(main())
