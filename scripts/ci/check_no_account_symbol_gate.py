#!/usr/bin/env python3
"""no-account-symbol-gate — an account (or an executor) never carries a symbol allowlist.

**Gates this adds or changes: no-account-symbol-gate, blocking** (``run_guards.py`` entry of that name). It refuses a
PR, never an order. Permission (CLAUDE.md "No new gates"): the operator, 2026-12-04 ~06:25Z, popup relayed by Manager
Session 2026-12-04a, verbatim: *"Blocking (Recommended)"*. Requested by Manager Session 2026-12-04a for lane
SYMBOL-GATE-PURGE on the operator's words, 2026-12-04 ~05:40Z, verbatim: *"I really can't believe we still have allowed
symbols lists at the account level, that was supposed to be fixed weeks ago - accounts only configure strategies, not
symbols - we need to do an audit to make sure this gate is purged completely"*. The rule it enforces is canonical
§ "An account configures strategies, never symbols" (operator 2026-11-04, binding): an account's configuration is its
strategy roster; a strategy defines its own symbols; the only limit is what the venue can trade
(``src/config/venue_capability.py``), never a per-account list.

WHAT IT REFUSES
---------------
A symbol-ALLOWLIST NAME -- ``enabled_venue_symbols``, ``allowed_symbols``, ``symbol_allowlist``, ``tradable_instruments``,
``account_symbols``, ``PROP_EXECUTOR_SYMBOLS``, ``symbol_not_enabled`` and their spellings (:data:`PATTERN`) -- in:

* R1 config: any mapping KEY in any ``config/**/*.yaml`` (accounts, prop platforms, strategies, everything);
* R2 runtime code: any identifier, attribute, argument, def/class name or short non-docstring string constant in
  ``src/**/*.py``, ``scripts/prop/**/*.py`` and ``scripts/ops/**/*.py`` (an env var is read by a string constant, so
  ``os.getenv("ALLOWED_SYMBOLS")`` is caught here). Comments and docstrings are prose and are not read.

WHAT IT DOES NOT REFUSE (classified in the SYMBOL-GATE-PURGE audit, 2026-12-04)
------------------------------------------------------------------------------
* ``accounts.yaml::<acct>.symbols`` -- the additive DATA-PULL list (operator 2026-09-22); the tick fetches
  UNION(roster, pull list) (``src/main.py::_resolve_tick_symbols``), so it never decides what trades.
  ``symbol-resolver-guard`` and ``roster-symbol-reachability`` own its readers.
* Venue capability facts: ``venue_capability.VENUE_ASSET_CLASSES``, the ``ib:`` contract specs in
  ``config/instruments.yaml``, a prop executor's venue routing/lot map, the phone path's per-instrument steps.
  A venue that has no contract spec for a symbol cannot place it; that is a fact about the broker.
* A STRATEGY's own ``symbols:`` (rule 2) and an ML's passed population (rule 3).

RATCHET
-------
:data:`PENDING` lists hits that exist on ``main`` today and are being removed by a named owner. It may only SHRINK: an
entry that no longer matches its file fails the guard too ("stale: delete the entry"), so the list empties itself the
moment the owner's PR lands. :data:`EXEMPT` lists names that collide with the pattern but are not gates, each with its
reason; an exempt entry that stops matching is also stale. Adding to either list is a decision for the manager.

Exit 0 clean, 1 with findings. ``--self-test`` plants a positive and a negative per rule.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
import warnings
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

REPO = Path(__file__).resolve().parents[2]

PATTERN = re.compile(
    r"(?i)\b\w*(?:"
    r"(?:allow(?:ed)?|enabled|permitted|white_?list|allow_?list|trade?able)_(?:venue_)?(?:symbols?|instruments?|tickers?)"
    r"|(?:symbols?|instruments?|tickers?)_(?:allow(?:ed)?(?:_?list)?|white_?list|enabled|permitted)"
    r"|account_symbols|symbol_not_enabled|executor_symbols"
    r")\w*\b"
)

CONFIG_GLOB = "config/**/*.yaml"
CODE_ROOTS = ("src", "scripts/prop", "scripts/ops")
#: Longer string constants are messages/prose (a refusal text naming the old key), not keys or env names.
MAX_CONST_LEN = 80

#: (path, name) -> owner. Surviving NAMES after PROP-PARITY-FIX (#31463, 2026-12-04) stopped reading the per-account list:
#: the field is now DERIVED from executor.lots, the env name is dead. Rename + delete: row SYMBOL-GATE-RATCHET-PRUNE.
#: MUST SHRINK; a stale entry fails. (The config key itself was removed by #31463.)
PENDING: Dict[Tuple[str, str], str] = {
    ("src/prop/prop_executor.py", "enabled_venue_symbols"): "PROP-PARITY-FIX",
    ("src/prop/prop_executor.py", "PROP_EXECUTOR_SYMBOLS"): "PROP-PARITY-FIX",
    ("src/prop/prop_executor.py", "symbol_not_enabled"): "PROP-PARITY-FIX",
    ("src/prop/prop_trail.py", "enabled_venue_symbols"): "PROP-PARITY-FIX",
    ("scripts/prop/prop_executor_tick.py", "enabled_venue_symbols"): "PROP-PARITY-FIX",
}

#: (path, name) -> why it is not a gate. A stale entry fails.
EXEMPT: Dict[Tuple[str, str], str] = {
    ("src/config/symbol_sets.py", "ACCOUNT_SYMBOLS_KEY"):
        "tripwire constant: the retired key's name, kept so roster-symbol-reachability fails a stale config loudly",
    ("src/config/symbol_sets.py", "account_symbols"): "the value of ACCOUNT_SYMBOLS_KEY (same tripwire)",
    ("src/prop/positions_report.py", "account_symbols"):
        "read-side helper returning the executor's venue routing map for the positions report; filters no order",
    ("scripts/prop/breakout_login_check.py", "account_symbols"): "imports the read-side helper above",
}


def _yaml_keys(obj, path: Tuple[str, ...] = ()) -> Iterator[Tuple[str, str]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield ".".join(path + (str(k),)), str(k)
            yield from _yaml_keys(v, path + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _yaml_keys(v, path + ("[]",))


def config_hits(text: str) -> List[Tuple[str, str]]:
    """``[(dotted.key, matched name)]`` for every mapping key matching :data:`PATTERN`."""
    import yaml
    out = []
    for dotted, key in _yaml_keys(yaml.safe_load(text)):
        for m in PATTERN.findall(key):
            out.append((dotted, m))
    return out


def code_hits(text: str) -> List[Tuple[int, str]]:
    """``[(line, matched name)]`` over identifiers and short non-docstring string constants."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)   # a scanned file's own escape-sequence warnings are not ours
        tree = ast.parse(text)
    docs: Set[int] = set()
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if (isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)):
            docs.add(id(body[0].value))
    out = []
    for n in ast.walk(tree):
        s: Optional[str] = None
        if isinstance(n, ast.Name):
            s = n.id
        elif isinstance(n, ast.Attribute):
            s = n.attr
        elif isinstance(n, ast.arg):
            s = n.arg
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            s = n.name
        elif isinstance(n, ast.alias):
            s = n.asname or n.name
        elif (isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
              and len(n.value) <= MAX_CONST_LEN):
            s = n.value
        if s:
            for m in PATTERN.findall(s):
                out.append((getattr(n, "lineno", 0), m))
    return out


def scan(repo: Path) -> Tuple[List[str], Dict[Tuple[str, str], List[str]]]:
    """``(findings, matched)``: findings not covered by PENDING/EXEMPT, and every (path, name) seen with locations."""
    matched: Dict[Tuple[str, str], List[str]] = {}
    errors: List[str] = []
    for f in sorted(repo.glob(CONFIG_GLOB)):
        rel = f.relative_to(repo).as_posix()
        try:
            hits = config_hits(f.read_text())
        except Exception as exc:  # noqa: BLE001
            errors.append(f"[unreadable] {rel}: {exc}")
            continue
        for dotted, name in hits:
            matched.setdefault((rel, name), []).append(dotted)
    for root in CODE_ROOTS:
        for f in sorted((repo / root).rglob("*.py")):
            rel = f.relative_to(repo).as_posix()
            try:
                hits = code_hits(f.read_text())
            except SyntaxError as exc:
                errors.append(f"[unparseable] {rel}: {exc}")
                continue
            for line, name in hits:
                matched.setdefault((rel, name), []).append(f"L{line}")
    findings = list(errors)
    for (rel, name), where in sorted(matched.items()):
        if (rel, name) in PENDING or (rel, name) in EXEMPT:
            continue
        findings.append(f"[account-symbol-gate] {rel}: `{name}` at {', '.join(where[:6])} -- an account/executor "
                        "symbol allowlist. Accounts configure strategies, never symbols (canonical § \"An account "
                        "configures strategies, never symbols\"); limit by venue capability "
                        "(src/config/venue_capability.py) instead.")
    for table, label in ((PENDING, "PENDING"), (EXEMPT, "EXEMPT")):
        for key in sorted(table):
            if key not in matched:
                findings.append(f"[stale-{label.lower()}] {key[0]}: `{key[1]}` no longer appears -- delete it from "
                                f"{label} in scripts/ci/check_no_account_symbol_gate.py")
    return findings, matched


def self_test() -> int:
    fails: List[str] = []

    def check(cond: bool, what: str) -> None:
        if not cond:
            fails.append(what)

    # R1 config: positives (the known live one, plus spellings) and negatives (pull list, specs, strategy symbols).
    pos_cfg = ("accounts:\n  velotrade_1:\n    executor:\n      enabled_venue_symbols: [ETHUSD]\n"
               "  a2:\n    allowed_symbols: [X]\n  a3:\n    symbol_allowlist: [X]\n  a4:\n    tradable_instruments: [X]\n")
    names = {n for _, n in config_hits(pos_cfg)}
    check(names == {"enabled_venue_symbols", "allowed_symbols", "symbol_allowlist", "tradable_instruments"},
          f"R1 positives: {names}")
    check({n for _, n in config_hits("strategies:\n  leg:\n    account_symbols: {bybit_1: [BTCUSDT]}\n")}
          == {"account_symbols"}, "R1 account_symbols on a leg")
    neg_cfg = ("accounts:\n  bybit_1:\n    symbols: [BTCUSDT]\n    strategies: [leg]\n    side_filter: long\n"
               "instruments:\n  MGC:\n    ib: {sec_type: FUT}\nphone_accounts:\n  b2:\n    instruments:\n"
               "      ETHUSDT: {venue: ETHUSD}\nstrategies:\n  leg:\n    symbols: [ETHUSDT]\n"
               "    min_reference_symbols: 3\n")
    check(config_hits(neg_cfg) == [], f"R1 negatives: {config_hits(neg_cfg)}")
    # R2 code: identifiers, attributes, env-var string constants caught; prose, docstrings and comments not.
    pos_code = ('import os\nALLOWED_SYMBOLS = os.getenv("PROP_EXECUTOR_SYMBOLS")\n'
                'def f(cfg):\n    return cfg.enabled_venue_symbols\n'
                'def g(symbol_whitelist):\n    return {"reason": "symbol_not_enabled"}\n')
    names = {n for _, n in code_hits(pos_code)}
    check(names == {"ALLOWED_SYMBOLS", "PROP_EXECUTOR_SYMBOLS", "enabled_venue_symbols", "symbol_whitelist",
                    "symbol_not_enabled"}, f"R2 positives: {names}")
    neg_code = ('"""Module doc naming enabled_venue_symbols, the retired key."""\n'
                'def f():\n    """allowed_symbols in a docstring."""\n'
                '    x = 1  # allowed_symbols in a comment\n'
                '    msg = "' + "the retired per-account list enabled_venue_symbols is gone; " * 2 + '"\n'
                '    return venue_symbols(["BTCUSDT"], "bybit"), msg\n')
    check(code_hits(neg_code) == [], f"R2 negatives: {code_hits(neg_code)}")
    # The ratchet: a planted repo with one PENDING-style hit removed must report it stale; an unlisted hit must fail.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "config").mkdir()
        (root / "src").mkdir()
        (root / "config" / "accounts.yaml").write_text("accounts:\n  a:\n    symbols: [BTCUSDT]\n")
        (root / "src" / "x.py").write_text("enabled_symbols = []\n")
        findings, _ = scan(root)
        check(any("[account-symbol-gate] src/x.py: `enabled_symbols`" in f for f in findings),
              f"scan: unlisted code hit must fail: {findings}")
        check(any(f.startswith("[stale-pending]") for f in findings), "scan: absent PENDING entries must be stale")
        check(not any("config/accounts.yaml" in f for f in findings), "scan: the pull list must never be a finding")
    # Positive control over the REAL tree: every listed hit is SEEN (a scan that finds nothing proves nothing), and
    # at least one listed hit exists, so this control is never vacuous (EXEMPT always holds the tripwire constant).
    _, matched = scan(REPO)
    listed = list(PENDING) + list(EXEMPT)
    check(bool(listed) and all(k in matched for k in listed),
          f"real tree: listed hits not seen: {[k for k in listed if k not in matched]}")
    if fails:
        for f in fails:
            print(f"SELF-TEST FAIL: {f}")
        return 1
    print("no-account-symbol-gate self-test: all controls pass")
    return 0


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.self_test:
        return self_test()
    findings, matched = scan(REPO)
    n_cfg = len(list(REPO.glob(CONFIG_GLOB)))
    n_code = sum(len(list((REPO / r).rglob("*.py"))) for r in CODE_ROOTS)
    print(f"no-account-symbol-gate: scanned {n_cfg} config files + {n_code} runtime .py files; "
          f"{len(matched)} (path, name) hits, {len(PENDING)} pending removal, {len(EXEMPT)} exempt")
    for f in findings:
        print(f)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
