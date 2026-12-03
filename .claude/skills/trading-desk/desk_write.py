#!/usr/bin/env python3
"""desk_write -- the ONLY way a desk wake writes its decision row (DESK-WAKE-WRITE).

A wake is a repo-less sparse checkout, so this file is stdlib-only and self-contained. It runs

    git fetch -q --depth 1 origin main && git show origin/main:.claude/skills/trading-desk/desk_write.py | python3 - DRAFT.json

and does, in order: read the pointer, the packet and decisions.jsonl from the tip of `desk/decisions`;
COMPILE the full v2 row from the wake's short draft (every boilerplate field, the novelty, the onboarding
and EVERY alternatives[] statistic are taken from the packet, so none can be mistyped); VALIDATE the row
against comms/schema/desk_decision.schema.json (read from origin/main) and the guard's rules; and write it with a compare-and-swap:
a commit on top of the tip pushed WITHOUT force, so a moved branch is a rejected push, never a lost line.
A refusal prints the reasons and writes nothing. There is no flag that skips validation.

LIVE vs SHADOW (the bybit_1 demo flip, operator popup 2026-10-27 "Yes, live on bybit_1 demo now (Recommended)"):
a `propose_entry` is written `label_source: live`, `route: submitted` with an `intent_id` exactly when, on
origin/main, the claude_desk leg in config/strategies.yaml is `enabled: true` + `execution: live` and the
proposal's symbol is in the leg's `symbols:`; it then needs a `market` entry (no max-hold cap since DESK-HANDOFF-PROTOCOL,
operator 2026-10-30: `max_hold_min` is an optional time stop the desk may set). Every
other row stays shadow (record-only). Which ACCOUNTS may trade it is not decided here: desk intake
(scripts/ops/desk_intake.py) admits it only while every account rostering the leg is a demo account in
MD-TRADE-DESK's entry_generation.demo_accounts, and each account's RiskManager sizes it.

Exit: 0 written (or `--check` clean) / 1 refused / 2 could_not_look|could_not_write / 3 nothing_due.
The rules mirror scripts/ci/check_desk_records.py; tests/test_desk_wake_write.py asserts they agree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

BRANCH = "desk/decisions"
DECISIONS = "comms/desk/decisions.jsonl"
POINTER = "comms/desk/latest_scan.json"
BRIEF = ".claude/skills/trading-desk/DESK-BRIEF.md"
SCHEMA = "comms/schema/desk_decision.schema.json"
SENTINEL_R_FLOOR = 50.0  # src/runtime/target_expectation.py
VENUE_CAP_FRACTION = 0.099  # copy of src/runtime/tp_venue_cap.py (this file is stdlib-only); tests/test_desk_wake_write.py pins equality
REACH_FLOOR = 0.10
# DESK-HANDOFF-PROTOCOL (operator popup 2026-10-30 ~22:30Z, verbatim "We can lift it completely if we have a protocol
# for trade desk hand-offs"): the live max_hold_min <= 60 cap is GONE. Every proposal instead carries its hand-off
# record -- a falsifiable `forecast` (the same object as the live review's) and an `exit_plan` -- so every later wake
# that touches the position can confirm, revise or exit it (src/runtime/desk_handoff.py).
HANDOFF_DRAFT_KEYS = {"invalidation_px", "exit_plan"}
DESK_LEG = "claude_desk"
TIMEFRAMES = {"5m", "15m", "30m", "1h", "2h", "4h", "1d"}
ETF_CLASSES = {"us_equity"}  # market_hours.asset_class_for_symbol: SPY/QQQ/... trade as us_equity
# Mechanics probe (operator 2026-10-27 popup "Mechanics probe (Recommended)", DESK-18E): at most PROBE_MAX labelled demo trades,
# no EV claim, excluded from every edge statistic via training.exclusion_reasons. A probe row is basis `mechanics` on a live
# entry_generation propose_entry; scripts/ci/check_desk_records.py and desk intake import these.
PROBE_BASIS = "mechanics"
PROBE_REASON = "mechanics_probe"
PROBE_MAX = 3  # 2 -> 3 2026-10-28 ~21:07Z: operator A2 popup, verbatim "Yes, one probe on bybit_1" (row DESK-V1-SOAK); both 10-27 probes were risk-rejected unfilled
PROBE_ACCOUNTS = ("bybit_1", "alpaca_paper", "ib_paper")  # intake refuses a probe while any other account rosters the leg


def count_probes(text: str) -> int:
    n = 0
    for ln in text.splitlines():
        try:
            n += is_probe(json.loads(ln))
        except (ValueError, AttributeError):
            continue
    return n


def is_probe(row: dict) -> bool:
    return (row.get("role") == "entry_generation" and row.get("action") == "propose_entry"
            and row.get("basis") == PROBE_BASIS)
STRATEGIES = "config/strategies.yaml"
STAT_TOL = 1e-3  # history rows are 6 d.p.; early wakes rounded to 3
STALE = timedelta(hours=3)
ACTIONS = ("no_trade", "propose_entry", "watch_note")
EC_DRAFT_KEYS = {"source", "query", "url", "retrieved_at", "content", "summary", "values", "why_packet_insufficient",
                 "gap_class", "feed_gap", "influence"}
SIZE_KEYS = {"size", "qty", "quantity", "notional", "contracts", "lots", "leverage", "position_size",
             "risk_pct", "risk_usd", "risk_amount", "risk_fraction"}


class Refused(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def packet_sha(packet: dict) -> str:
    return hashlib.sha256(json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ----------------------------------------------------------------------------- schema walk

def _type_ok(v, t: str) -> bool:
    return {"string": isinstance(v, str), "boolean": isinstance(v, bool), "null": v is None,
            "integer": isinstance(v, int) and not isinstance(v, bool),
            "number": isinstance(v, (int, float)) and not isinstance(v, bool),
            "object": isinstance(v, dict), "array": isinstance(v, list)}[t]


def walk(v, spec: dict, enums: dict, path: str, out: list) -> None:
    t = spec.get("type")
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_type_ok(v, x) for x in ts):
            out.append(f"{path}: expected {'|'.join(ts)}, got {type(v).__name__}")
            return
    if v is None:
        return
    allowed = spec.get("enum") or (enums[spec["enum_ref"]] if "enum_ref" in spec else None)
    if allowed is not None and v not in allowed:
        out.append(f"{path}: {v!r} not in {allowed}")
    if isinstance(v, str):
        if len(v) < spec.get("minLength", 0):
            out.append(f"{path}: empty string")
        if "pattern" in spec and not re.search(spec["pattern"], v):
            out.append(f"{path}: {v!r} does not match {spec['pattern']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in spec and v < spec["minimum"]:
            out.append(f"{path}: {v} < {spec['minimum']}")
        if "maximum" in spec and v > spec["maximum"]:
            out.append(f"{path}: {v} > {spec['maximum']}")
    if isinstance(v, dict):
        props = spec.get("properties", {})
        out += [f"{path}.{k}: missing" for k in spec.get("required", []) if k not in v]
        for k, x in v.items():
            if k in props:
                walk(x, props[k], enums, f"{path}.{k}", out)
            elif spec.get("additionalProperties") is False:
                out.append(f"{path}.{k}: unexpected field")
    if isinstance(v, list) and "items" in spec:
        for i, x in enumerate(v):
            walk(x, spec["items"], enums, f"{path}[{i}]", out)


def _size_keys(v, path="") -> list[str]:
    if isinstance(v, dict):
        return [f"{path}.{k}".lstrip(".") for k in v if k.lower() in SIZE_KEYS] + [
            x for k, w in v.items() for x in _size_keys(w, f"{path}.{k}")]
    if isinstance(v, list):
        return [x for i, w in enumerate(v) for x in _size_keys(w, f"{path}[{i}]")]
    return []


# ----------------------------------------------------------------------------- packet lookups

def history_row(packet: dict, symbol: str, side: str, horizon: int, timeframe: str | None = None) -> dict | None:
    """The base-rate row for (symbol, timeframe, side, horizon_bars). `timeframe` defaults to the universe row's
    (DESK-MULTI-TIMEFRAME-ROWS: the packet also carries 4h / 1d rows, so a horizon alone no longer names a row)."""
    if timeframe is None:
        timeframe = next((u.get("timeframe") for u in packet.get("universe") or [] if u.get("symbol") == symbol), None)
    for h in (packet.get("history") or {}).get("rows") or []:
        if (h.get("symbol") == symbol and h.get("side") == side and h.get("horizon_bars") == horizon
                and (timeframe is None or h.get("timeframe") == timeframe)):
            return h
    return None


def sessions_to_max_hold_min(cutoff: datetime, sessions: int) -> int:
    """An ETF time stop counted in SESSIONS (weekdays; exchange holidays are not modelled) -> the wall-clock
    `max_hold_min` the claude_desk leg enforces: minutes from the cutoff to the same clock time `sessions` weekdays on."""
    d, left = cutoff, int(sessions)
    while left > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return int((d - cutoff).total_seconds() // 60)


def novelty_for(packet: dict, symbol: str, side: str) -> str:
    sb = packet.get("system_book") or {}
    if sb.get("read_state") != "read":
        return "unverifiable"
    same = [i for i in sb.get("items") or [] if i.get("symbol") == symbol and i.get("side") == side]
    if any(i.get("status") != "near_signal" for i in same):
        return "duplicates_system_package"
    if same:
        return "duplicates_near_signal"
    return "new" if sb.get("near_signals_read_state") == "read" else "unverifiable"


def alt_stat_problems(row: dict, packet: dict) -> list[str]:
    """The stat-match rule: every priced alternative equals a history row of ITS OWN packet.

    Shared with scripts/ci/check_desk_records.py and the mirror. A (symbol, side) alternative must equal
    one history row (n, mean_r, sd_r); a base_rate `no_trade` states 0 R and the n of a row weighed."""
    rows = (packet.get("history") or {}).get("rows") or []
    out: list[str] = []
    priced_ns = []
    for i, a in enumerate(row.get("alternatives") or []):
        if a.get("source") != "base_rate":
            continue
        if a["action"] == "no_trade":
            if a["mean_r"] != 0 or a["sd_r"] != 0:
                out.append(f"alternatives[{i}]: a base_rate no_trade earns exactly 0 R (mean_r 0.0, sd_r 0.0)")
            continue
        hit = [h for h in rows if h.get("symbol") == a["symbol"] and h.get("side") == a["side"]
               and h.get("n") == a["n"] and abs(h["mean_r"] - a["mean_r"]) <= STAT_TOL
               and abs(h["sd_r"] - a["sd_r"]) <= STAT_TOL]
        if not hit:
            out.append(f"alternatives[{i}]: {a['symbol']} {a['side']} n={a['n']} mean_r={a['mean_r']} sd_r={a['sd_r']} "
                       "equals no history row of the cited packet (a statistic must be copied from one row)")
        else:
            priced_ns.append(a["n"])
    for i, a in enumerate(row.get("alternatives") or []):
        if a.get("source") == "base_rate" and a["action"] == "no_trade":
            allowed = priced_ns or [h.get("n") for h in rows]
            if a["n"] not in allowed:
                out.append(f"alternatives[{i}]: no_trade n={a['n']} is not the n of a history row weighed")
    return out


# ----------------------------------------------------------------------------- the desk leg's live scope

def leg_scope(strategies_yaml: str | None) -> dict | None:
    """The claude_desk block of config/strategies.yaml, read without a YAML library (this file is stdlib-only):
    {"enabled", "execution", "symbols"}. None when the block or a field cannot be read (=> every row is shadow).
    tests/test_desk_demo_flip.py pins this against yaml.safe_load of the real file."""
    if not strategies_yaml:
        return None
    lines = strategies_yaml.splitlines()
    try:
        i = next(n for n, ln in enumerate(lines) if re.match(rf"^  {DESK_LEG}:\s*(#.*)?$", ln))
    except StopIteration:
        return None
    block = []
    for ln in lines[i + 1:]:
        if ln.strip() and not ln.startswith("   ") and not ln.lstrip().startswith("#"):
            break
        block.append(ln)
    got: dict = {}
    for ln in block:
        m = re.match(r"^    (enabled|execution|symbols):\s*(.*?)\s*(#.*)?$", ln)
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        if k == "symbols":
            sm = re.match(r"^\[(.*)\]$", v)
            if not sm:
                return None
            got[k] = [s.strip().strip("'\"") for s in sm.group(1).split(",") if s.strip()]
        elif k == "enabled":
            got[k] = v.lower() == "true"
        else:
            got[k] = v.strip("'\"")
    if set(got) != {"enabled", "execution", "symbols"}:
        return None
    return got


def is_live(action: str, symbol: str | None, scope: dict | None) -> bool:
    return (action == "propose_entry" and scope is not None and scope["enabled"] and scope["execution"] == "live"
            and symbol in scope["symbols"])


def live_proposal_problems(row: dict) -> list[str]:
    """A live desk proposal (it trades on the demo/paper books) enters at market; any max_hold_min is >= 1. Shared
    with the guard."""
    if row.get("label_source") != "live" or row.get("action") != "propose_entry" or not isinstance(row.get("proposal"), dict):
        return []
    pr, out = row["proposal"], []
    mh = pr.get("max_hold_min")
    if mh is not None and (not isinstance(mh, int) or isinstance(mh, bool) or mh < 1):
        out.append(f"max_hold_min is an optional time stop in whole minutes >= 1 (got {mh!r}); there is no upper cap")
    if (pr.get("entry") or {}).get("type") != "market":
        out.append("a live proposal enters at `market` (the claude_desk leg refuses limit/stop as entry_type_unsupported)")
    return out


# ----------------------------------------------------------------------------- compile

def compile_row(draft: dict, pointer: dict, packet: dict, schema: dict, *, now: datetime,
                skill_sha: str | None, scope: dict | None = None, probe_rows: int = 0) -> dict:
    bad = _size_keys(draft)
    if bad:
        raise Refused([f"no-size rule: `{k}` -- size is each account's (RiskManager), never the desk's" for k in bad])
    allowed = {"action", "session", "confidence", "basis", "rationale", "judge_prior", "proposal", "weighed",
               "external_context", "mechanics_probe", "auto_skip"}
    extra = sorted(set(draft) - allowed)
    if extra:
        raise Refused([f"draft has fields the script derives or does not accept: {extra} (allowed: {sorted(allowed)})"])
    action = draft.get("action")
    if action not in ACTIONS:
        raise Refused([f"action {action!r} is not one of {list(ACTIONS)}"])
    auto = draft.get("auto_skip") is True      # DESK-WAKE-SKIP-ALL-NEGATIVE: written by the VM itself, no model judged it
    if "auto_skip" in draft and not auto:
        raise Refused(["`auto_skip` is `true` or absent"])
    if auto and (action != "no_trade" or "proposal" in draft or draft.get("mechanics_probe") is True):
        raise Refused(["an auto_skip row is a no_trade with no proposal and no probe"])
    probe = draft.get("mechanics_probe") is True
    if "mechanics_probe" in draft and not probe:
        raise Refused(["`mechanics_probe` is `true` or absent"])
    if probe:
        if action != "propose_entry":
            raise Refused(["a mechanics probe is a propose_entry"])
        if probe_rows >= PROBE_MAX:
            raise Refused([f"mechanics probe cap: {probe_rows} probe rows exist (max {PROBE_MAX}, unless the operator re-authorizes)"])
        d0 = draft.get("proposal") or {}
        if not is_live("propose_entry", d0.get("symbol"), scope):
            raise Refused(["a mechanics probe must be on a symbol the claude_desk leg trades (a live row on the demo)"])
        if d0.get("expected_r_net") is not None or draft.get("judge_prior") is not None:
            raise Refused(["a mechanics probe carries no EV claim: expected_r_net and judge_prior are null"])
        if draft.get("basis") != PROBE_BASIS or draft.get("confidence") != "anecdote":
            raise Refused([f"a mechanics probe is basis `{PROBE_BASIS}` and confidence `anecdote`"])
    meta = packet["meta"]
    pid = meta["packet_id"]
    universe = {u["symbol"]: u for u in packet.get("universe") or []}
    problems: list[str] = []

    proposal = None
    if action == "propose_entry":
        d = draft.get("proposal")
        if not isinstance(d, dict):
            raise Refused(["propose_entry needs a `proposal` object"])
        keys = {"symbol", "side", "horizon_bars", "entry", "stop", "tp", "expected_r_net", "thesis"} | HANDOFF_DRAFT_KEYS
        optional = {"max_hold_min", "timeframe", "max_hold_sessions"}
        if set(d) - optional != keys:
            raise Refused([f"proposal keys must be exactly {sorted(keys)} plus optional {sorted(optional)} (venue_class, "
                           f"novelty, onboarding and the forecast are derived; timeframe defaults to the universe row's); "
                           f"got {sorted(d)}"])
        u = universe.get(d["symbol"])
        if u is None:
            raise Refused([f"proposal symbol {d['symbol']} is not in the scan packet's universe"])
        mkt = u.get("market") if isinstance(u.get("market"), dict) else {}
        if mkt.get("open") is False:
            raise Refused([f"{d['symbol']}'s market ({mkt.get('asset_class')}) is CLOSED at the packet's cutoff: a desk "
                           "entry is a market order, so propose an open market or record no_trade"])
        tf = d.get("timeframe", u["timeframe"])
        if tf not in TIMEFRAMES:
            raise Refused([f"proposal timeframe {tf!r} is not one of {sorted(TIMEFRAMES)}"])
        if "max_hold_sessions" in d:
            ms = d["max_hold_sessions"]
            if "max_hold_min" in d:
                raise Refused(["set max_hold_min OR max_hold_sessions, not both"])
            if (mkt.get("asset_class") or "").lower() not in ETF_CLASSES:
                raise Refused(["max_hold_sessions is the ETF time stop; a crypto / futures proposal uses max_hold_min"])
            if not isinstance(ms, int) or isinstance(ms, bool) or ms < 1:
                raise Refused([f"max_hold_sessions is a whole number of sessions >= 1 (got {ms!r})"])
        proposal = {"symbol": d["symbol"], "venue_class": u["venue_class"], "side": d["side"], "timeframe": tf,
                    "horizon_bars": d["horizon_bars"], "entry": d["entry"], "stop": d["stop"], "tp": d["tp"],
                    "expected_r_net": d["expected_r_net"], "thesis": d["thesis"],
                    "novelty": novelty_for(packet, d["symbol"], d["side"]),
                    "onboarding": "onboarded" if u["tier"] == "full" else "pending"}
        if "max_hold_min" in d:
            proposal["max_hold_min"] = d["max_hold_min"]
        if "max_hold_sessions" in d:
            proposal["max_hold_sessions"] = d["max_hold_sessions"]
            proposal["max_hold_min"] = sessions_to_max_hold_min(_ts(meta["info_cutoff_at"]), d["max_hold_sessions"])
        # (a) the hand-off record: compiled, so the forecast cannot disagree with the bracket it describes.
        proposal["forecast"] = {"thesis": d["thesis"], "direction": "with_trade", "target_px": (d["tp"] or {}).get("level"),
                                "p_target": (d["tp"] or {}).get("p_hit"), "invalidation_px": d["invalidation_px"],
                                "horizon_bars": d["horizon_bars"], "timeframe": tf,
                                "evidence": [f"proposal {d['symbol']} {d['side']} on the {tf} rows of scan {pid}"]}
        proposal["exit_plan"] = d["exit_plan"]  # both checked by proposal_problems -> handoff_record_problems

    def priced(symbol, side, horizon, level, chosen, timeframe=None):
        h = history_row(packet, symbol, side, horizon, timeframe) if isinstance(horizon, int) else None
        if h is None:
            if proposal and chosen and (universe.get(symbol) or {}).get("tier") == "full":
                problems.append(f"no history row for {symbol} {side} horizon_bars={horizon}: price the proposal "
                                "against a horizon the packet carries")
            return {"action": "propose_entry", "chosen": chosen, "symbol": symbol, "side": side, "level": level,
                    "source": "not_priced", "n": None, "mean_r": None, "sd_r": None}
        return {"action": "propose_entry", "chosen": chosen, "symbol": symbol, "side": side, "level": level,
                "source": "base_rate", "n": h["n"], "mean_r": h["mean_r"], "sd_r": h["sd_r"]}

    alts = []
    if proposal:
        alts.append(priced(proposal["symbol"], proposal["side"], proposal["horizon_bars"], proposal["entry"]["level"], True,
                           proposal["timeframe"]))
    for w in (draft.get("weighed") or [])[:3]:
        if not isinstance(w, dict) or set(w) - {"symbol", "side", "horizon_bars", "level", "timeframe"}:
            raise Refused(["each `weighed` item is {symbol, side, horizon_bars, level?, timeframe?} -- statistics are read from the packet"])
        if proposal and (w.get("symbol"), w.get("side")) == (proposal["symbol"], proposal["side"]):
            continue
        alts.append(priced(w.get("symbol"), w.get("side"), w.get("horizon_bars"), w.get("level"), False, w.get("timeframe")))
    weighed_n = next((a["n"] for a in alts if a["source"] == "base_rate"), None)
    flat_chosen = action == "no_trade"
    nt = {"action": "no_trade", "chosen": flat_chosen, "symbol": None, "side": None, "level": None}
    nt.update({"source": "base_rate", "n": weighed_n, "mean_r": 0.0, "sd_r": 0.0} if weighed_n is not None
              else {"source": "not_priced", "n": None, "mean_r": None, "sd_r": None})
    alts.insert(0, nt)
    if action == "watch_note":
        alts.append({"action": "watch_note", "chosen": True, "symbol": None, "side": None, "level": None,
                     "source": "not_priced", "n": None, "mean_r": None, "sd_r": None})
    if problems:
        raise Refused(problems)

    ec_items = external_from_draft(draft.get("external_context"), now)
    ec_block, training = external_block(ec_items)
    if probe:  # never trains, never gates, never counted in an edge statistic
        training = {"train_eligible": False, "gate_eligible": False, "exclusion_reasons": [PROBE_REASON]}
    if auto:
        training = {"train_eligible": False, "gate_eligible": False, "exclusion_reasons": ["auto_skip"]}
    live = is_live(action, (proposal or {}).get("symbol"), scope) and not auto
    did = "DD-" + pid[3:] + "-1"
    rationale = str(draft.get("rationale") or "")
    built = _ts(meta["built_at"])
    if now - built > STALE and not rationale.startswith("stale_packet:"):
        rationale = f"stale_packet: built {meta['built_at']}. {rationale}"
    return {
        "schema_version": 2, "decision_id": did, "packet_id": pid, "packet_sha": pointer["packet_sha"],
        "packet_kind": "scan", "role": "entry_generation", "order_package_id": None,
        "judged_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "info_cutoff_at": meta["info_cutoff_at"],
        "trigger_event": str((meta.get("trigger") or {}).get("kind") or "bar_close"), "model": "auto" if auto else "sonnet-tier", "session": str(draft.get("session") or "desk-wake"),
        "prompt_sha": None, "skill_sha": skill_sha, "label_version": 1, "label_provenance": "judgment",
        "label_source": "auto" if auto else ("live" if live else "shadow"), "pre_cutoff": False, "action": action,
        "params": {"level": None, "level_atr": None, "frac": None, "bars": None}, "proposal": proposal,
        "alternatives": alts, "judge_prior": draft.get("judge_prior") if action == "propose_entry" else None,
        "confidence": draft.get("confidence"), "basis": draft.get("basis"), "rationale": rationale,
        "escalated_to": None, "intent_id": ("DI-" + did[3:]) if live else None,
        "disposition": {"route": "submitted" if live else "none", "per_account": []},
        "external_context": ec_block, "training": training,
    }


def external_from_draft(items, now: datetime) -> list[dict]:
    """DESK-14: the draft's external_context list -> schema items[]. Each entry is one outside source, logged
    POINT-IN-TIME-AT-DECISION (operator popup 2026-10-27 'Use judged_at'): retrieved_at <= judged_at (= now), NOT
    <= the packet's info_cutoff_at. `content` is the text read; only its sha256 is stored."""
    if items is None:
        return []
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise Refused(["external_context must be a list of entries"])
    out, problems = [], []
    for n, i in enumerate(items):
        if set(i) != EC_DRAFT_KEYS:
            raise Refused([f"external_context[{n}] keys must be exactly {sorted(EC_DRAFT_KEYS)}; got {sorted(i)}"])
        try:
            when = _ts(i["retrieved_at"])
        except (TypeError, ValueError, AttributeError):
            problems.append(f"external_context[{n}].retrieved_at is not a UTC time")
            continue
        if when > now:
            problems.append(f"external_context[{n}].retrieved_at {i['retrieved_at']} is after judged_at "
                            f"{now.strftime('%Y-%m-%dT%H:%M:%SZ')} (a retrieval cannot postdate the decision)")
        if not (i["query"] or i["url"]):
            problems.append(f"external_context[{n}] needs a query or a url")
            continue
        if not str(i["content"] or "").strip():
            problems.append(f"external_context[{n}].content is required (the text you read; only its sha256 is stored)")
        out.append({"source": i["source"], "query": i["query"], "url": i["url"], "retrieved_at": i["retrieved_at"],
                    "content_sha256": hashlib.sha256(str(i["content"]).encode()).hexdigest(),
                    "summary": i["summary"], "values": i["values"],
                    "why_packet_insufficient": i["why_packet_insufficient"], "gap_class": i["gap_class"],
                    "feed_gap": i["feed_gap"], "influence": i["influence"]})
    if problems:
        raise Refused(problems)
    return out


def external_block(items: list[dict]) -> tuple[dict, dict]:
    """(external_context, training) for a row: items-based use trains, never gates, flagged source external."""
    if not items:
        return ({"used": False, "trigger": None, "sources": [], "summary": None, "reproducible": True},
                {"train_eligible": True, "gate_eligible": True, "exclusion_reasons": []})
    ec = {"used": True, "trigger": "judgement", "reproducible": False,
          "sources": [{"url_or_id": i["url"] or i["query"], "title": i["source"], "fetched_at": i["retrieved_at"]} for i in items],
          "summary": "; ".join(i["summary"] for i in items), "items": items}
    return ec, {"train_eligible": True, "gate_eligible": False, "exclusion_reasons": ["external_context"], "source": "external"}


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


# ----------------------------------------------------------------------------- validate

def row_problems(row: dict, packet: dict, schema: dict) -> list[str]:
    out: list[str] = [f"no-size rule: `{k}`" for k in _size_keys(row)]
    walk(row, schema["decisions"], schema["enums"], "decision", out)
    if out:
        return out
    action, meta = row["action"], packet["meta"]
    if row["role"] != "entry_generation" or row["packet_kind"] != "scan":
        out.append("this writer takes entry_generation rows on a scan packet only")
    if action not in schema["role_actions"]["entry_generation"]:
        out.append(f"action {action!r} not in the entry_generation enum")
    if (action == "propose_entry") != (row["proposal"] is not None):
        out.append("proposal is required on propose_entry and null on every other action")
    if (action == "propose_entry") != (row["judge_prior"] is not None) and not is_probe(row):
        out.append("judge_prior is required on propose_entry and null otherwise")
    if row["basis"] == "insufficient_n" and action == "propose_entry":
        out.append("basis insufficient_n is only for no_trade / watch_note")
    if any(v is not None for v in row["params"].values()):
        out.append("params are all null on an entry_generation row")
    if row["label_source"] == "live":
        if action != "propose_entry" or row["disposition"] != {"route": "submitted", "per_account": []} \
                or not row["intent_id"] or row["escalated_to"]:
            out.append("a live row is a propose_entry routed `submitted`, with an intent_id and no escalation")
        out += live_proposal_problems(row)
    elif row["disposition"] != {"route": "none", "per_account": []} or row["intent_id"] or row["escalated_to"]:
        out.append("a shadow row routes `none`, with no intent and no escalation")
    alts = row["alternatives"]
    chosen = [a for a in alts if a["chosen"]]
    if len(chosen) != 1 or chosen[0]["action"] != action:
        out.append("alternatives: exactly one is chosen, and it is the row's action")
    if "no_trade" not in {a["action"] for a in alts}:
        out.append("alternatives must list no_trade (the baseline)")
    for i, a in enumerate(alts):
        if a["action"] not in schema["role_actions"]["entry_generation"]:
            out.append(f"alternatives[{i}]: {a['action']!r} not in the entry_generation enum")
        if (a["source"] == "not_priced" or not a["n"]) and any(x is not None for x in (a["mean_r"], a["sd_r"])):
            out.append(f"alternatives[{i}]: unpriced but numbers present (must be null)")
        if a["source"] != "not_priced" and a["n"] is None:
            out.append(f"alternatives[{i}]: a priced alternative states its n")
    if row["packet_id"] != meta.get("packet_id") or row["packet_sha"] != packet_sha(packet):
        out.append("packet_id / packet_sha do not match the packet")
    if row["info_cutoff_at"] != meta.get("info_cutoff_at"):
        out.append("info_cutoff_at must be the packet's, exactly")
    if meta.get("packet_kind") != "scan" or meta.get("mode") != "live":
        out.append("the cited packet must be a live scan packet")
    want = ({"train_eligible": False, "gate_eligible": False, "exclusion_reasons": [PROBE_REASON]} if is_probe(row)
            else {"train_eligible": False, "gate_eligible": False, "exclusion_reasons": ["auto_skip"]} if row.get("label_source") == "auto"
            else external_block(row["external_context"].get("items") or [])[1])
    if row["training"] != want:
        out.append("training marker disagrees with its derivation")
    out += external_problems(row)
    out += alt_stat_problems(row, packet)
    if row["proposal"] is not None:
        out += proposal_problems(row, packet)
    return out


def external_problems(row: dict) -> list[str]:
    """Mirror of check_desk_records.ext_items_problems (tests/test_desk_wake_write.py asserts they agree)."""
    out: list[str] = []
    ec = row["external_context"]
    items = ec.get("items") or []
    judged = _ts(row["judged_at"])
    for i, it in enumerate(items):
        if _ts(it["retrieved_at"]) > judged:
            out.append(f"external_context.items[{i}].retrieved_at {it['retrieved_at']} is after judged_at {row['judged_at']}")
        if not (it.get("query") or it.get("url")):
            out.append(f"external_context.items[{i}] needs a query or a url")
        if not it["values"]:
            out.append(f"external_context.items[{i}].values must hold the field/value pairs actually used")
        if not all(str(it[k]).strip() for k in ("summary", "why_packet_insufficient", "feed_gap")):
            out.append(f"external_context.items[{i}]: summary, why_packet_insufficient and feed_gap are required")
    if items:
        if not ec["used"]:
            out.append("external_context.items[] with used=false")
        if ec["trigger"] != "judgement":
            out.append("external_context.items[] requires trigger 'judgement'")
        if row["training"].get("source") != "external":
            out.append("a row with external_context.items[] is flagged training.source 'external'")
    else:
        if ec["used"] or ec["trigger"] is not None:
            out.append("this writer records an outside source only through items[]")
        if row["training"].get("source") is not None:
            out.append("training.source 'external' needs external_context.items[]")
    return out


def handoff_record_problems(pr: dict) -> list[str]:
    """(a) The opening hand-off record: a forecast whose target is the TP, whose p is p_hit and whose invalidation
    sits between the entry and the stop (inclusive of the stop: the thesis is wrong no later than the stop), plus a
    non-empty exit plan. Required on every new proposal (compile_row); checked on any row that carries one."""
    fc, out = pr.get("forecast"), []
    if not isinstance(fc, dict):
        return ["a proposal carries its hand-off forecast (DESK-HANDOFF-PROTOCOL)"]
    try:
        e, sl, tp, inv = (float(x) for x in (pr["entry"]["level"], pr["stop"]["level"], pr["tp"]["level"],
                                              fc.get("invalidation_px")))
    except (TypeError, ValueError, KeyError):
        return ["invalidation_px is a price (a number)"]
    long_ = pr.get("side") == "long"
    if not ((sl <= inv < e) if long_ else (e < inv <= sl)):
        out.append(f"invalidation_px {inv} must sit between the entry and the stop "
                   f"({'stop <= invalidation < entry' if long_ else 'entry < invalidation <= stop'})")
    if fc.get("target_px") != tp or fc.get("p_target") != pr["tp"].get("p_hit") or fc.get("direction") != "with_trade":
        out.append("forecast target_px / p_target / direction must be the proposal's tp level / p_hit / with_trade")
    if not str(pr.get("exit_plan") or "").strip():
        out.append("exit_plan is required: how the trade is exited (brackets, any time stop, what would make you "
                   "exit early) -- the next wake owns the position from it")
    return out


def proposal_problems(row: dict, packet: dict) -> list[str]:
    out: list[str] = []
    pr = row["proposal"]
    long_ = pr["side"] == "long"
    e, sl, tp = pr["entry"]["level"], pr["stop"]["level"], pr["tp"]["level"]
    if not ((sl < e < tp) if long_ else (tp < e < sl)):
        return [f"proposal geometry: a {pr['side']} needs {'stop < entry < tp' if long_ else 'tp < entry < stop'}"]
    tp_r = abs(tp - e) / abs(e - sl)
    if tp_r >= SENTINEL_R_FLOOR:
        out.append(f"TP doctrine: tp is {tp_r:.1f} R from entry (>= {SENTINEL_R_FLOOR:g} R is the sentinel, not a prediction)")
    if abs(tp - e) / e >= VENUE_CAP_FRACTION:
        out.append(f"TP doctrine: tp sits at or beyond the venue cap ({VENUE_CAP_FRACTION:.1%} from entry)")
    if pr["tp"]["p_hit"] < REACH_FLOOR or pr["tp"]["p_hit"] >= 1:
        out.append(f"TP doctrine: tp.p_hit must be in [{REACH_FLOOR}, 1)")
    if "forecast" in pr or "exit_plan" in pr:
        out += handoff_record_problems(pr)
    if is_probe(row):
        if pr["expected_r_net"] is not None:
            out.append("a mechanics probe carries no EV claim: expected_r_net is null")
    elif pr["expected_r_net"] is None or not pr["expected_r_net"] < tp_r:
        out.append("expected_r_net cannot reach the proposal's own gross best case (tp R)")
    u = {x["symbol"]: x for x in packet.get("universe") or []}.get(pr["symbol"])
    if u is None:
        out.append(f"proposal symbol {pr['symbol']} is not in the scan packet's universe")
    elif (pr["onboarding"] == "onboarded") != (u["tier"] == "full"):
        out.append("onboarding must be `onboarded` exactly when the symbol is full-tier")
    if pr["novelty"] != novelty_for(packet, pr["symbol"], pr["side"]):
        out.append(f"novelty {pr['novelty']!r} disagrees with the scan's system_book")
    return out


# ----------------------------------------------------------------------------- git (CAS)

def git(*args: str, cwd: str | None = None, input: bytes | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, input=input, capture_output=True, env={**os.environ, **(env or {})}, check=False)


def show(cwd: str, ref: str, path: str) -> bytes | None:
    r = git("show", f"{ref}:{path}", cwd=cwd)
    return r.stdout if r.returncode == 0 else None


def fetch(cwd: str, branch: str) -> str | None:
    r = git("fetch", "-q", "--depth", "1", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=cwd)
    return f"origin/{branch}" if r.returncode == 0 else None


def commit_on(cwd: str, tip: str, blob_text: str, message: str) -> str | None:
    """A commit on `tip` whose decisions.jsonl is `blob_text`, built with plumbing (the sparse worktree is untouched)."""
    h = git("hash-object", "-w", "--stdin", cwd=cwd, input=blob_text.encode())
    if h.returncode:
        return None
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": os.path.join(td, "index"), "GIT_AUTHOR_NAME": "Claude", "GIT_COMMITTER_NAME": "Claude",
               "GIT_AUTHOR_EMAIL": "noreply@anthropic.com", "GIT_COMMITTER_EMAIL": "noreply@anthropic.com"}
        steps = [git("read-tree", tip, cwd=cwd, env=env),
                 git("update-index", "--add", "--cacheinfo", f"100644,{h.stdout.decode().strip()},{DECISIONS}", cwd=cwd, env=env)]
        tree = git("write-tree", cwd=cwd, env=env)
        if any(s.returncode for s in steps) or tree.returncode:
            return None
        c = git("commit-tree", tree.stdout.decode().strip(), "-p", tip, "-m", message, cwd=cwd, env=env)
    return c.stdout.decode().strip() if c.returncode == 0 else None


def run(draft: dict, cwd: str, *, brief_ref: str = "origin/main", check_only: bool = False, tries: int = 5,
        now: datetime | None = None, packet_id: str | None = None) -> tuple[int, dict]:
    now = now or datetime.now(timezone.utc)
    if fetch(cwd, brief_ref.split("/", 1)[1]) is None:
        return 2, {"state": "could_not_look", "reason": f"fetch {brief_ref}"}
    brief = show(cwd, brief_ref, BRIEF)
    sha = git("rev-parse", f"{brief_ref}:{BRIEF}", cwd=cwd).stdout.decode().strip() or None
    if brief is None:
        return 2, {"state": "could_not_look", "reason": f"{BRIEF} unreadable on {brief_ref}"}
    schema_raw = show(cwd, brief_ref, SCHEMA)
    if schema_raw is None:
        return 2, {"state": "could_not_look", "reason": f"{SCHEMA} unreadable on {brief_ref}"}
    schema = json.loads(schema_raw)
    scope = leg_scope((show(cwd, brief_ref, STRATEGIES) or b"").decode() or None)
    packet = pointer = None
    last = "no attempt"
    for attempt in range(1, tries + 1):
        if fetch(cwd, BRANCH) is None:
            return 2, {"state": "could_not_look", "reason": f"fetch {BRANCH}", "tries": attempt}
        tip = f"origin/{BRANCH}"
        raw = show(cwd, tip, DECISIONS)
        if raw is None:
            return 2, {"state": "could_not_look", "reason": f"{DECISIONS} unreadable", "tries": attempt}
        if packet is None:
            if packet_id:  # an event-triggered wake names its packet (the hourly pointer is never moved by one)
                pointer = {"packet_id": packet_id, "path": f"comms/desk/packets/{packet_id}.json"}
            else:
                ptr_raw = show(cwd, tip, POINTER)
                if ptr_raw is None:
                    return 2, {"state": "could_not_look", "reason": "latest_scan"}
                pointer = json.loads(ptr_raw)
            pk_raw = show(cwd, tip, pointer["path"])
            if pk_raw is None:
                return 2, {"state": "could_not_look", "reason": "packet unreadable"}
            packet = json.loads(pk_raw)
            pointer.setdefault("packet_sha", packet_sha(packet))
            if (packet.get("meta") or {}).get("packet_id") != pointer["packet_id"] or packet_sha(packet) != pointer["packet_sha"]:
                return 2, {"state": "could_not_look", "reason": "packet_mismatch"}
        text = raw.decode()
        for line in text.splitlines():
            try:
                if json.loads(line).get("packet_id") == pointer["packet_id"]:
                    return 3, {"state": "nothing_due", "packet_id": pointer["packet_id"]}
            except (ValueError, AttributeError):
                continue
        try:
            n_probe = count_probes(text)
            row = compile_row(draft, pointer, packet, schema, now=now, skill_sha=sha, scope=scope, probe_rows=n_probe)
            problems = row_problems(row, packet, schema)
        except Refused as exc:
            problems = exc.problems
        if problems:
            return 1, {"state": "refused", "problems": problems}
        if check_only:
            return 0, {"state": "valid", "row": row}
        sep = "" if not text or text.endswith("\n") else "\n"
        new = text + sep + json.dumps(row, separators=(",", ":")) + "\n"
        c = commit_on(cwd, tip, new, f"desk: {row['decision_id']} {row['action']} ({row['label_source']})")
        if c is None:
            return 2, {"state": "could_not_write", "reason": "commit build failed", "tries": attempt}
        p = git("push", "origin", f"{c}:refs/heads/{BRANCH}", cwd=cwd)  # no force: a moved branch rejects the push
        if p.returncode == 0:
            return 0, {"state": "written", "decision_id": row["decision_id"], "action": row["action"],
                       "label_source": row["label_source"], "intent_id": row["intent_id"], "commit": c, "tries": attempt}
        last = p.stderr.decode()[-300:]
    return 2, {"state": "could_not_write", "reason": last, "tries": tries}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("draft", help="path to the draft JSON")
    ap.add_argument("--check", action="store_true", help="validate and print the compiled row; write nothing")
    ap.add_argument("--cwd", default=".")
    ap.add_argument("--packet-id", help="an EVENT-TRIGGERED wake: the packet its desk-trigger-wake marker names "
                    "(default: the hourly pointer comms/desk/latest_scan.json)")
    a = ap.parse_args(argv)
    try:
        draft = json.load(open(a.draft))
    except (OSError, ValueError) as exc:
        print(json.dumps({"state": "refused", "problems": [f"draft unreadable: {exc}"]}))
        return 1
    rc, res = run(draft, a.cwd, check_only=a.check, packet_id=a.packet_id)
    print(json.dumps(res, indent=1))
    return rc


if __name__ == "__main__":
    sys.exit(main())
