#!/usr/bin/env python3
"""LTR option-data COVERAGE + POLICY cache (row LTR-DATA-AT-OPEN, build (ii), reduced scope approved by the manager 2026-12-05 ~15:14Z).

WHY THIS IS NOT A PRECOMPUTED PER-STATE GRID. The original design precomputed every leg's option table at open "for speed". Measured
2026-12-05: ``live_review_outcomes.py --condition state`` takes 0.4 s (trend_donchian_eth_4h) to 1.5 s (ml_entry) per leg and state, so the
packet queries live and a daily 63-leg x 15-cell grid would burn ~15-25 min of VM CPU for nothing. What the LTR actually lacked was
COVERAGE (13 of 25 priceable packets could not price: a bug, fixed in #31863; 8 of 63 rostered legs have no Stage-0 evidence record; 47
have no full-history corpus) and a PRICE FOR TP EXTENSION (the corpus replay cannot continue a trade past its recorded exit, so only the
harness can price it). This job does exactly those two things and nothing heavy:

(a) COVERAGE, every run. For every rostered leg (non-retired accounts' ``strategies:``): does ``comms/strategy_evidence/<leg>.json`` exist
    (n_trades_oos), does ``comms/strategy_evidence/ltr_corpus/<leg>__corpus.json`` exist (n_trades)? Writes ``coverage.json`` and files ONE
    idempotent work row per leg with NO evidence record (``LTR-EVID-<LEG>``; the 47 corpus-less legs stay ONE row, LTR-CORPUS-COVERAGE,
    updated by a note when the count changes), never a row per leg for the corpus gap.
(b) POLICY CACHE, every run (cheap: it reads files). The heavy arms (partial bank / SL lock / trail / TP extension / combined, harness,
    full cost stack) run as research queue units on a GitHub runner (``exit_lever_ablation.py``), never on the live VM. A unit that names
    ``LTR-BANK-R-POLICY`` in ``related`` and carries a ``grading`` verdict is collated per leg (``iteration.subject``) into
    ``<out>/policy/<leg>.json`` {unit, verdict, graded_at, rule id, evidence paths, reason}: the packet cites it as the POLICY-LEVEL read of
    the leg's extension / bank options (not state-conditioned). A leg with no graded unit reads ``no_policy_unit``.

Read-only toward config and orders; writes only ``--out`` (+ work rows with ``--emit-rows``). Gates this adds or changes: none.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path("/home/ubuntu/ict-runtime-config/ltr_option_grid")
POLICY_MARK = "LTR-BANK-R-POLICY"


def _yaml():
    import yaml
    return yaml


def rostered_legs(repo: Path) -> dict[str, list[str]]:
    """{leg: [accounts]} over every non-retired account's ``strategies:`` roster (config/accounts.yaml)."""
    doc = _yaml().safe_load((repo / "config" / "accounts.yaml").read_text(encoding="utf-8")) or {}
    accounts = doc.get("accounts", doc)
    out: dict[str, list[str]] = {}
    for aid, cfg in (accounts or {}).items():
        if not isinstance(cfg, dict) or cfg.get("retired"):
            continue
        for leg in cfg.get("strategies") or []:
            out.setdefault(str(leg), []).append(str(aid))
    return out


def _json(p: Path) -> dict[str, Any] | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def coverage(repo: Path) -> dict[str, Any]:
    legs: dict[str, Any] = {}
    for leg, accts in sorted(rostered_legs(repo).items()):
        ev = _json(repo / "comms" / "strategy_evidence" / f"{leg}.json")
        co = _json(repo / "comms" / "strategy_evidence" / "ltr_corpus" / f"{leg}__corpus.json")
        legs[leg] = {"accounts": sorted(accts),
                     "evidence": "present" if ev is not None else "missing",
                     "evidence_n_trades_oos": (ev or {}).get("n_trades_oos"),
                     "corpus": "present" if co is not None else "missing",
                     "corpus_n_trades": (co or {}).get("n_trades"),
                     "prices_from": "ltr_full_history" if co is not None else ("evidence_source_run" if ev is not None else "nothing: evidence_missing")}
    miss_ev = sorted(k for k, v in legs.items() if v["evidence"] == "missing")
    miss_co = sorted(k for k, v in legs.items() if v["evidence"] == "present" and v["corpus"] == "missing")
    return {"schema": "ltr_option_coverage/v1", "as_of": datetime.now(timezone.utc).isoformat(),
            "population": f"{len(legs)} rostered legs (non-retired accounts, config/accounts.yaml)",
            "counts": {"legs": len(legs), "no_evidence": len(miss_ev), "evidence_no_corpus": len(miss_co),
                       "full_history": len(legs) - len(miss_ev) - len(miss_co)},
            "no_evidence": miss_ev, "evidence_no_corpus": miss_co, "legs": legs}


def policy_cache(repo: Path) -> dict[str, dict[str, Any]]:
    """{leg: collated verdict} from graded research units that name LTR-BANK-R-POLICY; newest graded unit per leg wins."""
    yaml = _yaml()
    out: dict[str, dict[str, Any]] = {}
    for p in sorted((repo / "research" / "queue").glob("RQ-*.yaml")):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        if POLICY_MARK not in text:
            continue
        try:
            u = yaml.safe_load(text) or {}
        except Exception:  # noqa: BLE001 -- one malformed unit must not stop the collation
            continue
        if POLICY_MARK not in [str(x) for x in (u.get("related") or [])]:
            continue
        leg = str(((u.get("iteration") or {}).get("subject")) or "")
        g = u.get("grading") or {}
        if not leg or not g.get("verdict"):
            continue
        rec = {"leg": leg, "unit": u.get("id"), "verdict": g.get("verdict"), "graded_at": g.get("graded_at"),
               "decision_rule_id": g.get("decision_rule_id") or (u.get("decision_rule") or {}).get("id"),
               "evidence": g.get("evidence"), "reason": str(g.get("reason") or "")[:300],
               "scope": "POLICY-LEVEL (the whole leg, not conditioned on a trade's current state)"}
        if leg not in out or str(rec["graded_at"] or "") >= str(out[leg].get("graded_at") or ""):
            out[leg] = rec
    return out


def _row_exists(row_id: str) -> bool:
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "ops" / "work.py"), "--via", "direct", "get", row_id],
                       capture_output=True, text=True, timeout=120, check=False)
    return p.returncode == 0 and '"error"' not in p.stdout[:200]


def plan_rows(cov: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for leg in cov["no_evidence"]:
        rid = "LTR-EVID-" + re.sub(r"[^A-Za-z0-9]+", "-", leg).strip("-").upper()
        v = cov["legs"][leg]
        rows.append({"id": rid, "kind": "evidence_missing",
                     "title": f"LTR data: no committed Stage-0 evidence record for rostered leg {leg}",
                     "summary": f"Rostered on {', '.join(v['accounts'])}; comms/strategy_evidence/{leg}.json is absent, so every LTR packet for it reads "
                                "evidence_missing. Build scripts/ops/build_strategy_evidence.py --strategy " + leg + " (trainer VM if heavy). Parent LTR-DATA-AT-OPEN."})
    rows.append({"id": "LTR-CORPUS-COVERAGE", "kind": "corpus_gap",
                 "title": f"LTR data: {len(cov['evidence_no_corpus'])} rostered legs priced from the evidence source_run, no full-history ltr_corpus",
                 "summary": f"{len(cov['evidence_no_corpus'])} of {cov['counts']['legs']} rostered legs have a record but no ltr_corpus: "
                            + ", ".join(cov["evidence_no_corpus"])})
    return rows


def emit(rows: list[dict[str, str]], state_path: Path, by: str, dry_run: bool) -> list[dict[str, str]]:
    state: dict[str, str] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text())
        except ValueError:
            state = {}
    res: list[dict[str, str]] = []
    work = str(REPO / "scripts" / "ops" / "work.py")
    for r in rows:
        fp = hashlib.sha1((r["title"] + r["summary"]).encode()).hexdigest()[:12]
        if state.get(r["id"]) == fp:
            res.append({"id": r["id"], "action": "unchanged"})
            continue
        exists = r["id"] in state or (not dry_run and _row_exists(r["id"]))
        action = "note" if exists else "add"
        if not dry_run:
            if action == "add":
                cmd = [sys.executable, work, "--via", "direct", "add", r["id"], "--kind", "build", "--title", r["title"], "--field", "state=queued",
                       "--field", "tier=1", "--field", "priority_rank=195", "--field", 'roadmap=["unmapped"]',
                       "--field", 'roadmap_unmapped_reason="live-trade-review (LTR) data coverage; operator directive 2026-12-05"',
                       "--field", 'parent_id="LTR-DATA-AT-OPEN"', "--field", "summary=" + json.dumps(r["summary"]), "--by", by]
            else:
                cmd = [sys.executable, work, "--via", "direct", "note", r["id"], f"[ltr_option_grid] {r['summary']}", "--by", by]
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
            if p.returncode != 0:
                res.append({"id": r["id"], "action": "failed", "error": (p.stderr or p.stdout)[-160:]})
                continue
            state[r["id"]] = fp
        res.append({"id": r["id"], "action": action + ("(dry-run)" if dry_run else "")})
    if not dry_run:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=1))
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-dir", type=Path, default=REPO)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--emit-rows", action="store_true", help="write work-store rows (default: print the plan only)")
    ap.add_argument("--by", default="ltr_option_grid")
    a = ap.parse_args(argv)
    cov = coverage(a.repo_dir)
    pol = policy_cache(a.repo_dir)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "policy").mkdir(exist_ok=True)
    for leg, rec in pol.items():
        (a.out / "policy" / f"{leg}.json").write_text(json.dumps(rec, indent=1, default=str))
    rows = emit(plan_rows(cov), a.out / "row_state.json", a.by, dry_run=not a.emit_rows)
    cov["policy_legs"] = sorted(pol)
    cov["rows"] = rows
    (a.out / "coverage.json").write_text(json.dumps(cov, indent=1, default=str))
    (a.out / "last_tick.json").write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "counts": cov["counts"],
                                                       "policy_legs": len(pol)}))
    for f in (a.out / "coverage.json", a.out / "last_tick.json", *(a.out / "policy").glob("*.json")):
        try:
            f.chmod(0o644)
        except OSError:
            pass
    print(json.dumps({"counts": cov["counts"], "policy_legs": len(pol), "rows": len(rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
