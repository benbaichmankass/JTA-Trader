#!/usr/bin/env python3
# wiring: research/queue/RQ-20261017-ae17-2*.yaml (theme infra daily self-test units; research-script-run.yml)
"""Research-pipeline self-tests that run AS queue units (theme `infra`).

Each ``--check`` reads only the repo checkout on the runner, measures one property of the research
machinery against a threshold registered in the owning unit, and writes ``<out>/verdict.json`` in the
shape scripts/research/script_run.py derives an E5 record from. A check that cannot look says so
(``read_state: no_data``); it never reports a pass it did not measure. Measures nothing about markets.

  runner_deps         the Python modules a runner-side unit's command may import (yfinance's absence killed
                      RQ-20261016-c56e-16/-17/-18 with exit=1 on 2026-10-17)
  results_readable    every research/results/*/*.jsonl line parses to an object carrying read_state
  queue_integrity     every queued unit names a known theme, a priority 1-3 and a pre-registered rule
  disposition_census  result_disposition_check findings (ungraded + needs_review without an owner) <= 5
  programme_coverage  plan questions with a programme node or a reasoned discharge >= 75 %
  machinery_selftests the grader, replenisher, runner-plan and disposition-check self-tests all pass
  blocked_over_age    units in research/queue/blocked/ older than the SLO age (research_slo.yaml blocked_over_age)
  theme_supply        every theme weighted >= 2 holds at least 3 queued authored units (weights are honoured by supply)
  value_coverage      >= 90 % of queued authored units carry value.usd_at_stake_per_month (money-first dispatch input)
  command_resolvable  every queued unit's python run.command names a script that exists in the checkout
  duplicate_commands  no two queued authored units run the identical command (a re-test counted twice)
  power_declared      every queued authored inferential unit declares power.expected_n and a registered-before-run rule
  roadmap_ref_valid   every queued authored unit's `roadmap:` is a list of milestone ids that exist in docs/roadmap/milestones.yaml
  never_dispatched_age  at most 10 queued authored units, free of any requires_result gate, sit undispatched for > 7 days (id date)
  related_paths_exist every path-shaped `related:` entry of a queued authored unit exists in the checkout
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

RUNNER_MODULES = ("numpy", "pandas", "yaml", "requests", "dotenv", "yfinance")
DISPOSITION_MAX = 5          # == research_slo.yaml undispositioned_24h
COVERAGE_MIN_PCT = 75.0      # == research_slo.yaml programme_coverage_pct
VALUE_MIN_PCT = 90.0         # registered in RQ-20261024-0142-18
SELFTESTS = ("queue_grade.py", "queue_replenish.py", "script_run.py", "result_disposition_check.py")


def runner_deps() -> dict[str, Any]:
    present = {m: importlib.util.find_spec(m) is not None for m in RUNNER_MODULES}
    missing = sorted(m for m, ok in present.items() if not ok)
    return {"verdict": "fail" if missing else "pass", "read_state": "measured",
            "population": f"{len(RUNNER_MODULES)} modules a runner-side unit may import",
            "n": len(RUNNER_MODULES), "measurement": {"present": present, "missing": missing}}


def results_readable() -> dict[str, Any]:
    files = rows = 0
    bad = []
    for f in sorted((ROOT / "research" / "results").glob("*/*.jsonl")):
        files += 1
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            rows += 1
            try:
                r = json.loads(line)
                ok = isinstance(r, dict) and "read_state" in r
            except ValueError:
                ok = False
            if not ok:
                bad.append(f"{f.relative_to(ROOT).as_posix()}:{i}")
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if files else "no_data",
            "population": f"{rows} row(s) in {files} result file(s) under research/results/",
            "n": rows, "measurement": {"files": files, "rows": rows, "unreadable_rows": len(bad), "sample": bad[:10]}}


def queue_integrity() -> dict[str, Any]:
    import yaml
    themes = set((yaml.safe_load((ROOT / "research" / "THEMES.yaml").read_text())).get("themes") or {})
    queued = 0
    bad: dict[str, list] = {}
    for f in sorted((ROOT / "research" / "queue").glob("RQ-*.yaml")):
        try:
            u = yaml.safe_load(f.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError, UnicodeDecodeError) as e:   # an unparseable unit is the finding, recorded below
            bad[f.stem] = [f"unparseable: {type(e).__name__}"]
            continue
        if not isinstance(u, dict) or u.get("status") != "queued":
            continue
        queued += 1
        why = []
        if u.get("id") != f.stem:
            why.append("id != filename")
        if u.get("theme") not in themes:
            why.append(f"theme {u.get('theme')!r} not in THEMES.yaml")
        if u.get("priority") not in (1, 2, 3):
            why.append("priority not 1-3")
        dr = u.get("decision_rule")
        # e35-bracket-sweep.yml units carry the E35 gate (RULE-TPL-E35-BRACKET-*) inside the harness, graded by
        # queue_grade.grade_e35; every other unit must state its own rule here.
        if (not (isinstance(dr, dict) and dr.get("id") and dr.get("rule"))
                and (u.get("run") or {}).get("workflow") != "e35-bracket-sweep.yml"):
            why.append("no decision_rule.id/rule")
        if why:
            bad[f.stem] = why
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if queued else "no_data",
            "population": f"{queued} unit(s) with status queued in research/queue/",
            "n": queued, "measurement": {"queued": queued, "violations": len(bad),
                                         "sample": dict(list(bad.items())[:10])}}


def disposition_census() -> dict[str, Any]:
    from scripts.research.result_disposition_check import census
    c = census(ROOT)
    return {"verdict": "pass" if c["findings"] <= DISPOSITION_MAX else "fail", "read_state": "measured",
            "population": f"{c['with_results']} unit(s) with landed results (24 h grace)",
            "n": c["with_results"], "measurement": {"findings": c["findings"], "max": DISPOSITION_MAX,
                                                    "counts": c["counts"]}}


def programme_coverage() -> dict[str, Any]:
    from scripts.research.programme_coverage import coverage
    qs = cov = 0
    for p in coverage(ROOT)["programmes"]:
        qs += len(p["questions"])
        cov += len(p["covered"]) + len(p["carried"])
    pct = round(100.0 * cov / qs, 1) if qs else None
    return {"verdict": "pass" if pct is not None and pct >= COVERAGE_MIN_PCT else "fail",
            "read_state": "measured" if qs else "no_data",
            "population": f"{qs} plan question(s) across the programme plans",
            "n": qs, "measurement": {"covered": cov, "questions": qs, "pct": pct, "min_pct": COVERAGE_MIN_PCT}}


def machinery_selftests() -> dict[str, Any]:
    out = {}
    for s in SELFTESTS:
        r = subprocess.run([sys.executable, f"scripts/research/{s}", "--self-test"], cwd=ROOT,
                           capture_output=True, text=True, timeout=600, check=False)
        out[s] = {"rc": r.returncode, "tail": (r.stdout + r.stderr).strip().splitlines()[-1:] or []}
    failed = sorted(s for s, v in out.items() if v["rc"] != 0)
    return {"verdict": "fail" if failed else "pass", "read_state": "measured",
            "population": f"{len(SELFTESTS)} research machinery self-test(s)", "n": len(SELFTESTS),
            "measurement": {"results": out, "failed": failed}}


def blocked_over_age() -> dict[str, Any]:
    import re
    from datetime import date
    import yaml
    cfg = yaml.safe_load((ROOT / "scripts" / "research" / "research_slo.yaml").read_text()) or {}
    age = int(((cfg.get("slos") or cfg).get("blocked_over_age") or {}).get("blocked_age_days", 21))
    today = date.today()
    old, total, retired = [], 0, 0
    for f in sorted((ROOT / "research" / "queue" / "blocked").glob("RQ-*.yaml")):
        try:
            status = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("status")
        except (yaml.YAMLError, OSError, UnicodeDecodeError):
            status = None          # unparseable: still counted (queue_integrity names it)
        if status == "retired":    # a retired unit already has its disposition; it is not a stale block
            retired += 1
            continue
        total += 1
        m = re.match(r"RQ-(\d{4})(\d{2})(\d{2})", f.stem)
        if m and (today - date(*map(int, m.groups()))).days > age:
            old.append(f.stem)
    return {"verdict": "fail" if len(old) > 10 else "pass", "read_state": "measured" if total else "no_data",
            "population": f"{total} non-retired unit(s) in research/queue/blocked/ (age from the RQ id date; {retired} retired file(s) excluded)",
            "n": total, "measurement": {"over_age": len(old), "age_days": age, "max": 10, "retired_excluded": retired, "sample": old[:10]}}


def theme_supply() -> dict[str, Any]:
    import yaml
    themes = (yaml.safe_load((ROOT / "research" / "THEMES.yaml").read_text()) or {}).get("themes") or {}
    held: dict[str, int] = {t: 0 for t, c in themes.items() if (c or {}).get("weight", 0) >= 2}
    for f in sorted((ROOT / "research" / "queue").glob("RQ-*.yaml")):
        try:
            u = yaml.safe_load(f.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError, UnicodeDecodeError):   # unparseable units are queue_integrity's finding
            continue
        if isinstance(u, dict) and u.get("status") == "queued" and u.get("theme") in held and not u.get("generated"):
            held[u["theme"]] += 1
    empty = sorted(t for t, n in held.items() if n < 3)
    return {"verdict": "fail" if empty else "pass", "read_state": "measured",
            "population": f"{len(held)} theme(s) with weight >= 2, queued authored units counted",
            "n": len(held), "measurement": {"held": held, "empty": empty}}


def _queued_authored() -> list[tuple[str, dict[str, Any]]]:
    """Queued, non-generated units (unparseable files are queue_integrity's finding, not this helper's)."""
    import yaml
    out = []
    for f in sorted((ROOT / "research" / "queue").glob("RQ-*.yaml")):
        try:
            u = yaml.safe_load(f.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError, UnicodeDecodeError):
            continue
        if isinstance(u, dict) and u.get("status") == "queued" and not u.get("generated"):
            out.append((f.stem, u))
    return out


def value_coverage() -> dict[str, Any]:
    units = _queued_authored()
    missing = [i for i, u in units if not isinstance((u.get("value") or {}).get("usd_at_stake_per_month"), (int, float))]
    pct = round(100.0 * (len(units) - len(missing)) / len(units), 1) if units else None
    return {"verdict": "pass" if pct is not None and pct >= VALUE_MIN_PCT else "fail",
            "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored unit(s) in research/queue/", "n": len(units),
            "measurement": {"with_value": len(units) - len(missing), "pct": pct, "min_pct": VALUE_MIN_PCT, "sample": missing[:10]}}


def command_resolvable() -> dict[str, Any]:
    units = _queued_authored()
    checked, missing = 0, []
    for i, u in units:
        cmd = (u.get("run") or {}).get("command")
        if not isinstance(cmd, list) or len(cmd) < 2 or not str(cmd[0]).startswith("python") or not str(cmd[1]).endswith(".py"):
            continue
        checked += 1
        if not (ROOT / str(cmd[1])).is_file():
            missing.append({"unit": i, "script": str(cmd[1])})
    return {"verdict": "fail" if missing else "pass", "read_state": "measured" if checked else "no_data",
            "population": f"{checked} queued authored unit(s) with a python run.command (of {len(units)} queued authored)",
            "n": checked, "measurement": {"checked": checked, "missing": missing[:10], "n_missing": len(missing)}}


def duplicate_commands() -> dict[str, Any]:
    units = _queued_authored()
    seen: dict[str, str] = {}
    pairs = []
    for i, u in units:
        cmd = (u.get("run") or {}).get("command")
        if not isinstance(cmd, list):
            continue
        # a unit can be parameterised OUTSIDE its argv (head_to_head, run.inputs, ml_bakeoff): same argv != same question
        inputs = {k: v for k, v in ((u.get("run") or {}).get("inputs") or {}).items() if k != "research_unit"}
        key = json.dumps([[str(c).replace(i, "<id>") for c in cmd], inputs, u.get("head_to_head"), u.get("ml_bakeoff")], sort_keys=True, default=str)
        if key in seen:
            pairs.append([seen[key], i])
        else:
            seen[key] = i
    return {"verdict": "fail" if pairs else "pass", "read_state": "measured" if seen else "no_data",
            "population": f"{len(seen) + len(pairs)} queued authored unit(s) with a run.command",
            "n": len(seen) + len(pairs), "measurement": {"duplicate_pairs": len(pairs), "pairs": pairs[:10]}}


def power_declared() -> dict[str, Any]:
    units = [(i, u) for i, u in _queued_authored() if u.get("kind") != "deterministic"
             and (u.get("run") or {}).get("workflow") != "e35-bracket-sweep.yml"]
    bad = []
    for i, u in units:
        dr = u.get("decision_rule") or {}
        why = []
        if not isinstance((u.get("power") or {}).get("expected_n"), (int, float)):
            why.append("no power.expected_n")
        if dr.get("registered_before_run") is not True:
            why.append("rule not registered_before_run")
        if why:
            bad.append({"unit": i, "why": why})
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored non-deterministic unit(s)", "n": len(units),
            "measurement": {"violations": len(bad), "sample": bad[:10]}}


NEVER_DISPATCHED_DAYS = 7    # registered in RQ-THEME-AUTHOR-1025 infra unit never_dispatched_age
NEVER_DISPATCHED_MAX = 10
_PATH_SUFFIXES = (".py", ".md", ".yaml", ".yml", ".json", ".jsonl", ".sh", ".ts")


def roadmap_ref_valid() -> dict[str, Any]:
    import yaml
    ms = yaml.safe_load((ROOT / "docs" / "roadmap" / "milestones.yaml").read_text(encoding="utf-8")) or {}
    known = {m.get("id") for m in ms.get("milestones") or [] if isinstance(m, dict)}
    units, bad = _queued_authored(), {}
    for i, u in units:
        rm = u.get("roadmap")
        if rm is None:
            continue       # a missing roadmap ref is queue_integrity / roadmap_map's finding, not this check's
        if not isinstance(rm, list):
            bad[i] = f"roadmap is {type(rm).__name__}, not a list"
        elif [r for r in rm if r not in known]:
            bad[i] = "unknown milestone id(s): " + ",".join(str(r) for r in rm if r not in known)
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if units and known else "no_data",
            "population": f"{len(units)} queued authored unit(s) against {len(known)} milestone id(s)", "n": len(units),
            "measurement": {"violations": len(bad), "sample": dict(list(bad.items())[:10])}}


def never_dispatched_age() -> dict[str, Any]:
    import re
    from datetime import date, datetime, timezone
    today = datetime.now(timezone.utc).date()
    units, old = _queued_authored(), []
    for i, u in units:
        m = re.match(r"RQ-(\d{4})(\d{2})(\d{2})", i)
        if not m or u.get("last_dispatched_at") or u.get("requires_result"):
            continue
        if (today - date(int(m[1]), int(m[2]), int(m[3]))).days > NEVER_DISPATCHED_DAYS:
            old.append(i)
    return {"verdict": "fail" if len(old) > NEVER_DISPATCHED_MAX else "pass", "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored unit(s); undispatched, ungated and older than {NEVER_DISPATCHED_DAYS} d counted",
            "n": len(units), "measurement": {"over_age": len(old), "max": NEVER_DISPATCHED_MAX, "sample": old[:10]}}


def related_paths_exist() -> dict[str, Any]:
    units, missing = _queued_authored(), []
    for i, u in units:
        for r in u.get("related") or []:
            if isinstance(r, str) and "/" in r and r.endswith(_PATH_SUFFIXES) and not (ROOT / r).exists():
                missing.append({"unit": i, "path": r})
    return {"verdict": "fail" if missing else "pass", "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored unit(s); path-shaped related: entries checked", "n": len(units),
            "measurement": {"n_missing": len(missing), "missing": missing[:10]}}


def routed_targets_exist() -> dict[str, Any]:
    """Every pipeline item routed as ``checklist:<ID>`` names a checklist row file that exists (a route to a
    row that was never written, or was renamed, is a drop that reads as a disposition)."""
    import re
    sys.path.insert(0, str(ROOT / "scripts" / "ops"))
    import pipeline  # noqa: PLC0415
    res = pipeline.load()
    items = getattr(res, "items", None) or getattr(res, "folded", None)
    items = list(items.values()) if isinstance(items, dict) else list(items or [])
    rows = {f.stem for f in (ROOT / "docs" / "claude" / "work" / "checklist").glob("*.json")}
    checked, missing = 0, []
    for it in items:
        m = re.fullmatch(r"checklist:([A-Za-z0-9_.\-]+)", str(it.get("routed_to") or "").strip())
        if it.get("state") == "routed" and m:
            checked += 1
            if m.group(1) not in rows:
                missing.append({"item": it.get("id"), "row": m.group(1)})
    return {"verdict": "fail" if missing else "pass", "read_state": "measured" if checked else "no_data",
            "population": f"{checked} routed pipeline item(s) of {len(items)} whose routed_to is exactly checklist:<ID>",
            "n": checked, "measurement": {"n_missing": len(missing), "missing": missing[:10]}}


def run_inputs_unit_matches() -> dict[str, Any]:
    """A cloned unit keeps its parent's ``run.inputs.research_unit``: the dispatch then stamps and lands results
    under the PARENT's id. Every queued authored unit that declares it must name ITSELF."""
    units, bad = _queued_authored(), []
    for i, u in units:
        ru = ((u.get("run") or {}).get("inputs") or {}).get("research_unit")
        if ru is not None and str(ru) != str(i):
            bad.append({"unit": i, "research_unit": ru})
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored unit(s); run.inputs.research_unit compared with the unit id", "n": len(units),
            "measurement": {"n_mismatch": len(bad), "mismatch": bad[:10]}}


def rule_registered_before_run() -> dict[str, Any]:
    """Every queued authored unit with a decision_rule states ``registered_before_run: true`` and an id
    (the rule is fixed before the run; an unregistered rule is the post-hoc-rule failure class)."""
    units, bad = _queued_authored(), []
    for i, u in units:
        dr = u.get("decision_rule")
        if isinstance(dr, dict) and (dr.get("registered_before_run") is not True or not dr.get("id")):
            bad.append(i)
    return {"verdict": "fail" if bad else "pass", "read_state": "measured" if units else "no_data",
            "population": f"{len(units)} queued authored unit(s); those with a decision_rule block checked", "n": len(units),
            "measurement": {"n_unregistered": len(bad), "sample": bad[:10]}}


CHECKS = {"runner_deps": runner_deps, "results_readable": results_readable, "queue_integrity": queue_integrity,
          "disposition_census": disposition_census, "programme_coverage": programme_coverage,
          "machinery_selftests": machinery_selftests,
          "blocked_over_age": blocked_over_age, "theme_supply": theme_supply,
          "value_coverage": value_coverage, "command_resolvable": command_resolvable,
          "duplicate_commands": duplicate_commands, "power_declared": power_declared,
          "roadmap_ref_valid": roadmap_ref_valid, "never_dispatched_age": never_dispatched_age,
          "related_paths_exist": related_paths_exist,
          "routed_targets_exist": routed_targets_exist,
          "run_inputs_unit_matches": run_inputs_unit_matches,
          "rule_registered_before_run": rule_registered_before_run}


def _normalise_no_data(v: dict[str, Any], check: str) -> dict[str, Any]:
    """research_result.validate: ``read_state != measured`` needs ``verdict: not_applicable`` AND ``n: null`` (never 0).

    Every check above reads ``"measured" if <population> else "no_data"`` and also carries ``n = len(<population>)``, so an
    empty population shipped ``n: 0`` with a pass/fail verdict and the collector refused the row (RQ-20261025-005,
    kaggle-cpu run 46217634077, 2026-11-29: dispatcher run 46222864033 went red, the result was dropped). A run with no repo
    checkout (a Kaggle kernel has no ``research/queue``) is the likeliest way to get an empty population here, so say
    that when it is the case rather than leave a bare ``no_data``."""
    if v.get("read_state") != "no_data":
        return v
    queue_present = (ROOT / "research" / "queue").is_dir()
    why = (f"{check}: its population was empty" if queue_present else
           f"{check}: no research/queue under {ROOT} -- this ran without the repo checkout (a Kaggle kernel has none), so nothing was read")
    return {**v, "verdict": "not_applicable", "n": None, "no_data_why": why}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", choices=sorted(CHECKS), required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    v = CHECKS[a.check]()
    v = _normalise_no_data(v, a.check)
    v["note"] = f"infra self-test {a.check}: pipeline plumbing only; says nothing about any strategy or model"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "verdict.json").write_text(json.dumps(v, indent=2) + "\n")
    print(json.dumps({k: v[k] for k in ("verdict", "read_state", "population", "n")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
