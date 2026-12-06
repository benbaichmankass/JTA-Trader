#!/usr/bin/env python3
# wiring: row MACRO-BRIEF-TO-EXECUTION (design docs/research/macro-brief-to-execution-2026-11-29.md); run by the daily
# DESK-MACRO-DAILY lane after desk_macro_write.py (email + console doc), and by the manager when the operator answers.
"""Macro brief -> routes, the operator's email, the console decision doc, and recorded answers.

Tier 1. Nothing here places, sizes or amends an order, and nothing writes config/. It reads a written brief
(comms/desk/macro/<day>.json) and says, per trade, where it goes:

  paper       the demo floor. ALREADY automatic: scripts/ops/desk_intake.py --macro queues every head-brief trade for the
              claude_desk leg under MD-TRADE-DESK entry_generation (state live_demo). This file only reports that route.
  real_money  "auto" only when ALL of: the proposed mandate MD-MACRO-BRIEF-ENTRY is GRANTED in config/mandates.yaml (only
              the operator grants it); the desk's record is CALIBRATED (desk_macro_outcomes: n_replayed >= CAL_MIN_N and the
              judge_prior Brier beats the base-rate Brier by CAL_SKILL); the trade is HIGH CONFIDENCE (judge_prior >=
              HC_PRIOR and expected_r_net >= HC_ER); and it needs NO capital-allocation decision (it is alone in its
              competition group). Everything else is "operator". The real-money route IS deployed (MACRO-REAL-MONEY-ROUTE,
              #30307, operator 2026-11-29 ~15:54Z "Grant it, per-trade approval"): each held trade is ONE Approve / Reject ask on the trade-approval
              path (Telegram buttons, SPA approvals page, or the manager's ops-channel relay; MACRO-APPROVAL-DIRECT-PATH), the
              answer is recorded on the VM (never git; approvals.jsonl is read only for answers merged before 2026-11-30), and the
              VM's desk_intake then queues the trade for the real-money alias leg claude_desk_macro (bybit_2 / alpaca_live). Only
              symbols on that leg's config/strategies.yaml list are offered real money; any other trade is "paper_only" (no question).
              GRANTED 2026-12-03 (row MACRO-DESK-AUTO-RELEASE; operator, verbatim: "those don't need my approval anymore before
              being sent to the broker"): once MD-MACRO-BRIEF-ENTRY is under `mandates:` every real-money-eligible trade is
              "auto" -- no calibration or confidence precondition -- except a lower-ranked trade on a symbol another trade of
              the brief also proposes ("not_released"; desk_intake releases only the best by judge_prior, then
              expected_r_net). No question is asked; the operator gets one info ping per released trade.

Competition group (a capital-allocation decision): trades that share a forecast_id, share a catalyst, or sit in the same
asset group (every crypto perp is one group, whatever the side). Two or more trades in a group compete for one risk budget.

  python3 scripts/ops/desk_macro_decisions.py plan BRIEF.json
  python3 scripts/ops/desk_macro_decisions.py email BRIEF.json [--out comms/desk/macro/<day>.email.md] [--decisions-url URL]
  python3 scripts/ops/desk_macro_decisions.py console-doc BRIEF.json --url URL
  python3 scripts/ops/desk_macro_decisions.py answer BRIEF.json --trade T1 --decision approve|reject --channel email|console|popup|chat \\
      --quote "<the operator's words, verbatim>" [--group G1] [--print-only]
      (a group choice = one approve/reject per trade, each --group G1). RELAYS the answer to the VM through the ops
      channel's `macro-approval` action (POST /api/bot/ops/actions -> trade_approvals.decide(source=manager)); NO commit,
      no PR (MACRO-APPROVAL-DIRECT-PATH, operator 2026-11-29 ~21:41Z). The operator normally answers with the Telegram
      Approve / Reject buttons or the SPA approvals page; this is only for an answer that arrived by email/console/chat.
  python3 scripts/ops/desk_macro_decisions.py --self-test
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from scripts.ops.desk_macro_write import taxonomy  # noqa: E402

MACRO_DIR = REPO / "comms" / "desk" / "macro"
OUTCOMES = MACRO_DIR / "outcomes.jsonl"
APPROVALS = MACRO_DIR / "approvals.jsonl"
MANDATES = REPO / "config" / "mandates.yaml"
STRATEGIES = REPO / "config" / "strategies.yaml"
MANDATE_ID = "MD-MACRO-BRIEF-ENTRY"     # only the operator grants it (granted 2026-12-03, row MACRO-DESK-AUTO-RELEASE)
DESK_LEG = "claude_desk"
REAL_MONEY_LEG = "claude_desk_macro"   # its config/strategies.yaml symbols are the only symbols offered real money
CONSOLE_URL = "https://claude.ai/artifact/YU4ZwddDFB1AD2xWV2oE3g"
OPS_URL = "https://ict-bot.duckdns.org/api/bot/ops/actions"   # the env proxy injects X-Work-Store-Token
OPS_ACTION = "macro-approval"
HOW_TO_ANSWER = ("Answer with the Telegram Approve / Reject buttons (one message per trade) or on the SPA approvals page "
                 "(/api/bot/trade-approvals). An answer by email or on the console doc is relayed by the manager through "
                 "the ops channel's macro-approval action (desk_macro_decisions.py answer): no commit, no PR.")
# Numbers the design doc (section 3) states; change them there and here together.
CAL_MIN_N = 30          # replayed brief trades before judge_prior counts as calibrated
CAL_SKILL = 0.9         # judge_prior Brier must be <= 0.9 x the base-rate Brier (hit_rate * (1 - hit_rate))
HC_PRIOR = 0.55         # high confidence: P(TP before SL) at least this
HC_ER = 0.10            # ... and expected net R at least this
# futures_nt8 is a paper class: the paper queue (desk_intake.macro_classify) admits a trade by SYMBOL on the claude_desk leg's list and
# never reads venue_class, and the leg's builder places it on whichever rostering paper account (ib_paper for the micro futures) trades
# that symbol. It was missing here, so every micro-future trade showed paper "not_routable" in the email even when the symbol is on
# the leg's list and routes (DESK-INFRA 2026-12-04, brief DMB-20261204T1333Z: MES/MGC/MHG).
PAPER_CLASSES = ("perp", "etf", "equity", "future", "futures_nt8")
DECISIONS = ("approve", "reject")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def tid(i: int) -> str:
    return f"T{i + 1}"


def calibration(outcomes: Path = OUTCOMES) -> dict:
    """Is the desk's judge_prior calibrated on its own record? A missing record is 'not yet', never 'yes'."""
    try:
        import desk_macro_outcomes as dmo
        s = dmo.summary(outcomes)
    except Exception as exc:  # noqa: BLE001  # allow-silent: could_not_look, named; it only ever blocks auto
        return {"calibrated": False, "read_state": "could_not_look", "reason": f"{type(exc).__name__}: {exc}"[:200]}
    n, hr, br = s.get("n_replayed") or 0, s.get("hit_rate"), s.get("brier_judge_prior")
    base = hr * (1 - hr) if hr is not None else None
    ok = bool(n >= CAL_MIN_N and br is not None and base and br <= CAL_SKILL * base)
    why = (f"n_replayed {n} < {CAL_MIN_N}" if n < CAL_MIN_N else
           f"judge_prior Brier {br} vs base-rate {round(base, 4) if base else None} (needs <= {CAL_SKILL} x)")
    return {"calibrated": ok, "read_state": s.get("read_state"), "n_replayed": n, "hit_rate": hr,
            "brier_judge_prior": br, "brier_base_rate": round(base, 4) if base else None, "reason": "calibrated" if ok else why}


def mandate_granted(path: Path = MANDATES) -> bool:
    try:
        doc = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):  # allow-silent: an unreadable file grants nothing
        return False
    return any(isinstance(m, dict) and m.get("id") == MANDATE_ID and m.get("granted_by") and m.get("granted_at")
               and not m.get("expired_at") for m in doc.get("mandates") or [])


def desk_symbols(path: Path = STRATEGIES) -> set:
    try:
        s = yaml.safe_load(path.read_text()) or {}
        return set(((s.get("strategies") or s).get(DESK_LEG) or {}).get("symbols") or [])
    except (OSError, yaml.YAMLError, AttributeError):  # allow-silent: an unreadable roster routes nothing
        return set()


def real_money_symbols(path: Path = STRATEGIES, accounts: dict | None = None, derive: bool | None = None):
    """The symbols the real-money alias leg may trade, read from config (never hard-coded): every symbol a real-money account
    rostering the leg can trade by venue capability (``src.config.venue_capability.LegEligibleSymbols``: crypto on bybit_2,
    equities/ETFs on alpaca_live, futures on nt8_live) plus the leg's declared ``symbols:`` list; with only the declared
    list when the live roster could not be read. Operator 2026-12-02 ("everything we can trade") and 2026-11-04 (an account
    configures strategies, never symbols). Unreadable strategies file => empty => every trade paper_only. Set-like:
    ``sym in real_money_symbols()``."""
    try:
        s = yaml.safe_load(path.read_text()) or {}
        listed = ((s.get("strategies") or s).get(REAL_MONEY_LEG) or {}).get("symbols") or []
    except (OSError, yaml.YAMLError, AttributeError):  # allow-silent: an unreadable roster offers no real money (paper only)
        return set()
    try:
        from src.config.venue_capability import LegEligibleSymbols
        if accounts is None:
            accounts, source = _effective_accounts()
            derive = source == "live_config" if derive is None else derive
        return LegEligibleSymbols(REAL_MONEY_LEG, listed, accounts, derive=True if derive is None else derive)
    except Exception:  # allow-silent: no readable accounts => the declared symbols only, exactly the old behaviour
        return set(listed)


def _effective_accounts() -> tuple[dict, str]:
    """(accounts, source): accounts.yaml with the rosters overlaid from the live /api/bot/config (the runner's checkout has the
    in-tree file; the VM serves an overlay), source ``live_config`` or ``in_tree_fallback``:
    ``src.config.accounts_loader.effective_accounts``."""
    from src.config.accounts_loader import effective_accounts, load_accounts_dict
    return effective_accounts(load_accounts_dict())


def asset_group(p: dict) -> str:
    return "crypto" if p.get("venue_class") == "perp" else str(p.get("symbol"))


def competition_groups(trades: list[dict]) -> list[list[int]]:
    """Union-find over trades sharing a forecast_id, a catalyst or an asset group. Returns groups of size >= 2."""
    parent = list(range(len(trades)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    keys: dict = {}
    for i, t in enumerate(trades):
        ks = [("f", f) for f in t.get("forecast_ids") or []] + [("c", str(t.get("catalyst") or "").strip().lower()),
                                                                ("a", asset_group(t.get("proposal") or {}))]
        for k in ks:
            if k[1] == "":
                continue
            if k in keys:
                parent[find(i)] = find(keys[k])
            else:
                keys[k] = i
    groups: dict = {}
    for i in range(len(trades)):
        groups.setdefault(find(i), []).append(i)
    return sorted([g for g in groups.values() if len(g) >= 2])


def ev_exempt_symbols(accounts: dict | None = None) -> set | None:
    """NT8-LIVE-RELEASE-NOW: a predicate-backed set of symbols whose release has NO EV floor (only exempt venues, e.g.
    NinjaTrader, trade them for claude_desk_macro): scripts/ops/desk_intake.py::ev_floor_exempt, the release's own rule.
    None (no exemption) when the accounts cannot be read."""
    try:
        from scripts.ops.desk_intake import ev_floor_exempt
        if accounts is None:
            accounts, _src = _effective_accounts()
        doc = {"accounts": accounts}

        class _Exempt(set):
            def __contains__(self, sym: object) -> bool:  # type: ignore[override]
                return ev_floor_exempt(sym, doc)
        return _Exempt()
    except Exception:  # noqa: BLE001  # allow-silent: unreadable => the floor stands (the old report)
        return None


def _ev_ok(t: dict, exempt: set | None = None) -> bool:
    """The release's EV threshold (MACRO-RELEASE-EV-THRESHOLD, operator 2026-12-03): expected_r_net must be a finite number > 0,
    except a symbol in ``exempt`` (NT8-LIVE-RELEASE-NOW, operator 2026-12-06: the desk decides, the account's risk manager sizes)."""
    if exempt is not None and isinstance(t, dict) and (t.get("proposal") or {}).get("symbol") in exempt:
        return True
    er = (t.get("proposal") or {}).get("expected_r_net") if isinstance(t, dict) else None
    return isinstance(er, (int, float)) and not isinstance(er, bool) and er == er and er not in (float("inf"), float("-inf")) and er > 0


def plan(b: dict, cal: dict | None = None, granted: bool | None = None, symbols: set | None = None,
         rm_symbols: set | None = None, ev_exempt: set | None = None) -> dict:
    cal = cal if cal is not None else calibration()
    ev_exempt = ev_exempt_symbols() if ev_exempt is None else ev_exempt
    granted = mandate_granted() if granted is None else granted
    symbols = desk_symbols() if symbols is None else symbols
    rm_symbols = real_money_symbols() if rm_symbols is None else rm_symbols
    trades = b.get("trades") or []
    # Only real-money-eligible trades compete for real-money capital: a paper-only trade never enters a group or a question.
    elig = [i for i, t in enumerate(trades) if (t.get("proposal") or {}).get("symbol") in rm_symbols]
    groups = [[elig[j] for j in g] for g in competition_groups([trades[i] for i in elig])]
    gid = {i: f"G{n + 1}" for n, g in enumerate(groups) for i in g}
    # Under the grant, desk_intake releases only the best-ranked trade per symbol (judge_prior, then expected_r_net).
    best_on: dict = {}
    for i in elig:
        t = trades[i]
        if not _ev_ok(t, ev_exempt):
            continue                      # an EV <= 0 / missing trade is not_released and never competes (MACRO-RELEASE-EV-THRESHOLD)
        r = (t.get("judge_prior") if t.get("judge_prior") is not None else float("-inf"),
             (t.get("proposal") or {}).get("expected_r_net") if (t.get("proposal") or {}).get("expected_r_net") is not None
             else float("-inf"))
        sym = (t.get("proposal") or {}).get("symbol")
        if sym not in best_on or r > best_on[sym][0]:
            best_on[sym] = (r, i)
    rows = []
    for i, t in enumerate(trades):
        p = t.get("proposal") or {}
        vc, sym = p.get("venue_class"), p.get("symbol")
        if vc not in PAPER_CLASSES:
            paper = {"route": "not_routable", "why": f"venue_class {vc} is read-only (no executor yet)"}
        elif sym not in symbols:
            paper = {"route": "not_routable", "why": f"{sym} is not on the {DESK_LEG} leg's symbols"}
        else:
            paper = {"route": "auto", "why": "demo floor: desk_intake --macro -> claude_desk (MD-TRADE-DESK entry_generation live_demo)"}
        jp, er = t.get("judge_prior"), p.get("expected_r_net")
        hc = bool(cal.get("calibrated") and jp is not None and er is not None and jp >= HC_PRIOR and er >= HC_ER)
        reasons = []
        if sym not in rm_symbols:
            reasons.append(f"{sym} is not on the {REAL_MONEY_LEG} real-money symbols")
        if not granted:
            reasons.append(f"{MANDATE_ID} not granted")
        if not cal.get("calibrated"):
            reasons.append(f"record not calibrated ({cal.get('reason')})")
        elif not hc:
            reasons.append(f"not high confidence (judge_prior {jp} < {HC_PRIOR} or expected_r_net {er} < {HC_ER})")
        if i in gid:
            reasons.append(f"competes for capital in {gid[i]}")
        if sym not in rm_symbols:
            rm = {"decision": "paper_only", "why": reasons,
                  "execution": "on the operator's approve: desk_intake queues it for claude_desk_macro"}
        elif granted and not _ev_ok(t, ev_exempt):
            rm = {"decision": "not_released",
                  "why": [f"ev_threshold: expected_r_net {er} is missing, not a number or <= 0 net of costs: recorded for grading, never placed"],
                  "execution": "none: desk_intake logs it not_released (an operator Approve would still release it)"}
        elif granted:
            lost = best_on.get(sym, (None, i))[1] != i
            rm = {"decision": "not_released" if lost else "auto",
                  "why": [f"a better-ranked trade on {sym} ({tid(best_on[sym][1])}) is released instead"] if lost
                  else [f"{MANDATE_ID} granted 2026-12-03: released without a per-trade approval (expected_r_net {er}"
                        + (", recorded; no EV floor on this venue: NT8-LIVE-RELEASE-NOW)" if (er is None or er <= 0) else " > 0)")],
                  "execution": "automatic: desk_intake releases it to claude_desk_macro (one info ping); one position per "
                               "symbol and each account's RiskManager still apply"}
        else:
            rm = {"decision": "operator" if reasons else "auto", "why": reasons or ["all auto conditions met"],
                  "execution": "on the operator's approve: desk_intake queues it for claude_desk_macro"}
        rows.append({"trade": tid(i), "symbol": sym, "side": p.get("side"), "venue_class": vc, "judge_prior": jp,
                     "expected_r_net": er, "taxonomy": taxonomy(t), "group": gid.get(i), "high_confidence": hc,
                     "paper": paper, "real_money": rm})
    return {"schema": "desk_macro_decisions/1", "brief_id": b.get("brief_id"), "judged_at": b.get("judged_at"),
            "calibration": cal, "mandate": {"id": MANDATE_ID, "granted": granted},
            "groups": [{"group": f"G{n + 1}", "trades": [tid(i) for i in g]} for n, g in enumerate(groups)], "trades": rows}


def questions(pl: dict) -> list[dict]:
    """The operator's decisions: one per competition group (choose), one per lone operator trade (approve/reject)."""
    out, grouped = [], set()
    for g in pl["groups"]:
        ts = [r for r in pl["trades"] if r["trade"] in g["trades"]]
        grouped |= set(g["trades"])
        if not any(r["real_money"]["decision"] == "operator" for r in ts):
            continue                                  # under the grant nothing in the group waits on the operator
        out.append({"id": g["group"], "kind": "choose",
                    "ask": f"These trades compete for the same risk budget: {', '.join(r['trade'] + ' ' + r['symbol'] + ' ' + r['side'] for r in ts)}. "
                           "Which should get real-money capital? (the route is live; your answer executes)",
                    "options": ["all, equal risk", "highest expected R only"] + [f"{r['trade']} only" for r in ts][:2] + ["none"]})
    for r in pl["trades"]:
        if r["real_money"]["decision"] == "operator" and r["trade"] not in grouped:
            out.append({"id": r["trade"], "kind": "approve", "ask": f"Approve {r['trade']} {r['symbol']} {r['side']} for real money "
                        "(the route is live; approving queues it on claude_desk_macro)?", "options": ["approve", "reject"]})
    return out


def repo_slug() -> str:
    try:
        u = subprocess.run(["git", "remote", "get-url", "origin"], cwd=REPO, capture_output=True, text=True, timeout=10, check=False).stdout
        return u.strip().rstrip("/").removesuffix(".git").split("github.com/")[-1] or "JTA-Trader"
    except (OSError, subprocess.SubprocessError):  # allow-silent: the link falls back to a plain path
        return ""


def email(b: dict, pl: dict, brief_path: str, decisions_url: str | None = None) -> dict:
    day = str(b.get("judged_at", ""))[:10]
    qs = questions(pl)
    n_t = len(pl["trades"])
    subj = f"Macro brief {day}: {n_t} trade{'s' * (n_t != 1)}, {len(qs)} decision{'s' * (len(qs) != 1)} for you"
    slug = repo_slug()
    link = f"https://github.com/{slug}/blob/main/{brief_path}" if slug else brief_path
    rg = b.get("regime") or {}
    L = [f"Regime: {rg.get('call')} (confidence {rg.get('confidence')}).", "", str(rg.get("basis") or ""), "",
         "TRADES", "", "| # | symbol | side | entry | stop | target (P hit) | exp. net R | class | expected hold | review on | paper | real money |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r, t in zip(pl["trades"], b.get("trades") or []):
        p, tx = t["proposal"], r["taxonomy"]
        L.append(f"| {r['trade']} | {p['symbol']} | {p['side']} | {p['entry']['type']} {p['entry']['level']} | {p['stop']['level']} | "
                 f"{p['tp']['level']} ({p['tp']['p_hit']}) | {p.get('expected_r_net')} | {tx['horizon_class']} | "
                 f"{tx['expected_bars']['lo']}-{tx['expected_bars']['hi']} {tx['timeframe']} bars | {tx['review_baseline']} | "
                 f"{r['paper']['route']} | {r['real_money']['decision']} |")
    for r, t in zip(pl["trades"], b.get("trades") or []):
        m = t.get("management") or {}
        L += ["", f"{r['trade']} {t['proposal']['symbol']} {t['proposal']['side']}: " + str(t["proposal"].get("thesis", "")),
              f"  invalidated by: {t.get('invalidation')}", f"  expected path: {m.get('expected_path')}"]
    L += ["", "DECISIONS FOR YOU", ""]
    if not qs:
        L.append("None today.")
    for q in qs:
        L.append(f"- [{q['id']}] {q['ask']} Options: {' / '.join(q['options'])}.")
    if qs:
        L += ["", "HOW TO ANSWER: each real-money trade has its own Approve / Reject message on Telegram and its own row on "
              "the SPA approvals page; tap there and it executes (a group = approve the trades you want, reject the rest). "
              "Or answer on the console decision doc" + (f": {decisions_url}" if decisions_url else f" (console: {CONSOLE_URL})")
              + " or reply to this email with e.g. \"G1: highest expected R only; T1 approve\": the manager relays it to the VM "
              "through the ops channel (no commit, no PR)."]
    cal = pl["calibration"]
    L += ["", "WHY THESE ROUTES", "",
          "- Paper (demo floor): every routable trade goes automatically through the existing desk path. No answer needed.",
          (f"- Real money: the route is live ({REAL_MONEY_LEG} on bybit_2 / alpaca_live). "
           + ((f"Auto-release ({MANDATE_ID}) is granted: no per-trade approval is asked. Every idea the brief scores is listed; a trade is "
               "released to real money only if its expected R net of costs (expected_r_net) is above 0, and the best one per symbol; "
               "the rest are recorded as not_released with the reason and kept for grading. ")
              if pl['mandate']['granted'] else
              (f"Auto-release ({MANDATE_ID}) is not granted, so every eligible trade waits for your answer: approving a trade queues it "
               "for execution; rejecting drops it. ")) +
           "Trades marked paper_only are not on the real-money symbol list and get no question. For information, not a blocker: the desk's record is "
           f"{'calibrated' if cal.get('calibrated') else 'not calibrated yet: ' + str(cal.get('reason'))}."), "",
          f"Full brief: {link}", "Data gaps and notes are in the brief's notes field."]
    return {"subject": subj, "body": "\n".join(L) + "\n", "questions": qs}


def console_doc(b: dict, pl: dict, url: str) -> dict:
    qs = questions(pl)
    day = str(b.get("judged_at", ""))[:10]
    return {"collection": "decisions", "doc_id": "macro-" + str(b.get("brief_id") or day).removeprefix("DMB-"),
            "data": {"title": f"Macro brief {day}: {len(qs)} trade decision(s)", "url": url, "questions": len(qs), "answered": 0,
                     "counted_at": _iso(_now()), "created_at": _iso(_now()), "status": "open" if qs else "closed",
                     "row": "MACRO-BRIEF-TO-EXECUTION", "brief_id": b.get("brief_id")}}


def answer(b: dict, pl: dict, trade: str, decision: str, channel: str, quote: str, group: str | None = None,
           now: datetime | None = None, session: str | None = None) -> dict:
    """Build the ops-channel call that relays ONE operator answer to the VM (MACRO-APPROVAL-DIRECT-PATH). The VM's
    ``macro-approval`` action runs trade_approvals.decide(source="manager") on the trade's macro_entry ask (the SAME
    state machine as the Telegram button and the SPA page), which records it VM-locally; desk_intake then releases
    or drops the real-money hold. Nothing is written to the repo. Raises ValueError on an answer it must refuse."""
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}")
    if not quote.strip():
        raise ValueError("the operator's words are required verbatim (--quote)")
    row = next((r for r in pl["trades"] if r["trade"] == trade), None)
    if row is None:
        raise ValueError(f"{trade} is not a trade of {b.get('brief_id')}")
    if decision == "approve" and row["real_money"]["decision"] == "paper_only":
        raise ValueError(f"{trade} {row['symbol']} is paper_only (not on the {REAL_MONEY_LEG} real-money symbols): nothing to approve")
    now = now or _now()
    words = " ".join(quote.split())
    return {"action": OPS_ACTION,
            "params": {"ask": f"{b.get('brief_id')}/{trade}", "choice": decision, "channel": channel},
            "session": session or os.environ.get("CLAUDE_SESSION_NAME") or "manager",
            "reason": (f"relay the operator's {channel} answer: {decision} {b.get('brief_id')} {trade} {row['symbol']}"
                       + (f" (group {group})" if group else "") + f", at {_iso(now)}"),
            "operator_quote": words}


def relay(body: dict, url: str = OPS_URL, timeout: int = 30) -> dict:
    """POST the call to the VM's ops channel and return its JSON (the job). The session's env proxy authenticates."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"http": r.status, **json.loads(r.read().decode() or "{}")}
    except urllib.error.HTTPError as e:
        return {"http": e.code, "detail": e.read().decode(errors="replace")[:500]}


def curl_line(body: dict, url: str = OPS_URL) -> str:
    return f"curl -sS -X POST {url} -H 'Content-Type: application/json' --data '{json.dumps(body)}'"


# ---- self-test ------------------------------------------------------------------------------------------------------------
def _brief() -> dict:
    def tr(sym, vc, side, fid, cat, jp=0.6, er=0.2):
        return {"proposal": {"symbol": sym, "venue_class": vc, "side": side, "timeframe": "1d", "horizon_bars": 5,
                             "entry": {"type": "limit", "level": 100, "good_till_bars": 3}, "stop": {"level": 95, "basis": "x"},
                             "tp": {"level": 110, "basis": "x", "p_hit": 0.4}, "expected_r_net": er, "thesis": "t"},
                "judge_prior": jp, "catalyst": cat, "invalidation": "i", "forecast_ids": [fid],
                "management": {"expected_path": "p"}}
    return {"brief_id": "DMB-20261129T1320Z", "judged_at": "2026-11-29T13:20:00Z", "regime": {"call": "risk_off", "confidence": 0.5},
            "trades": [tr("USO", "etf", "long", "F1", "oil"), tr("BTCUSDT", "perp", "long", "F2", "crypto a"),
                       tr("ETHUSDT", "perp", "short", "F3", "crypto b"), tr("MES", "futures_nt8", "long", "F4", "fed")]}


def self_test() -> int:
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name)

    b = _brief()
    syms = {"USO", "BTCUSDT", "ETHUSDT", "MES"}
    rm = {"BTCUSDT", "ETHUSDT", "MES"}     # stand-in for the claude_desk_macro list; USO is NOT on it
    cal_yes = {"calibrated": True, "reason": "calibrated"}
    pl0 = plan(b, cal={"calibrated": False, "reason": "n_replayed 0 < 30"}, granted=False, symbols=syms, rm_symbols=rm)
    check("crypto perps form one competition group, whatever the side", pl0["groups"] == [{"group": "G1", "trades": ["T2", "T3"]}])
    check("with no calibration and no mandate, every real-money-eligible trade goes to the operator",
          [r["real_money"]["decision"] for r in pl0["trades"]] == ["paper_only", "operator", "operator", "operator"])
    check("a symbol off the real-money list is paper_only and still routes on paper",
          pl0["trades"][0]["real_money"]["decision"] == "paper_only" and pl0["trades"][0]["paper"]["route"] == "auto")
    check("paper is auto for a routable symbol", pl0["trades"][0]["paper"]["route"] == "auto")
    check("futures_nt8 on a leg symbol routes on paper like any class (intake keys on the symbol)", pl0["trades"][3]["paper"]["route"] == "auto")
    pl_off = plan(b, cal={"calibrated": False, "reason": "n"}, granted=False, symbols={"USO", "BTCUSDT", "ETHUSDT"}, rm_symbols=rm)
    check("futures_nt8 off the leg's symbols is not routable on paper", pl_off["trades"][3]["paper"]["route"] == "not_routable")
    pl1 = plan(b, cal=cal_yes, granted=True, symbols=syms, rm_symbols=rm)
    check("granted => every real-money-eligible trade is auto", [r["real_money"]["decision"] for r in pl1["trades"]][1:] == ["auto"] * 3)
    check("paper_only stays paper_only even when granted", pl1["trades"][0]["real_money"]["decision"] == "paper_only")
    check("granted => no questions for the operator", questions(pl1) == [])
    check("granted, uncalibrated => still auto (the 2026-12-03 grant has no calibration precondition)",
          plan(b, cal={"calibrated": False, "reason": "n 0"}, granted=True, symbols=syms, rm_symbols=rm)["trades"][1]["real_money"]["decision"] == "auto")
    b2 = _brief()
    b2["trades"][0]["judge_prior"] = 0.4
    b2["trades"][3]["judge_prior"] = 0.4
    check("not granted, low judge_prior => operator", plan(b2, cal=cal_yes, granted=False, symbols=syms, rm_symbols=rm)["trades"][3]["real_money"]["decision"] == "operator")
    b4 = _brief()
    b4["trades"][2]["proposal"]["symbol"] = "BTCUSDT"
    b4["trades"][1]["judge_prior"], b4["trades"][2]["judge_prior"] = 0.3, 0.5
    pl4 = plan(b4, cal=cal_yes, granted=True, symbols=syms, rm_symbols=rm)
    check("granted, two trades on one symbol => only the best is released",
          [pl4["trades"][1]["real_money"]["decision"], pl4["trades"][2]["real_money"]["decision"]] == ["not_released", "auto"])
    b3 = _brief()
    b3["trades"][3]["forecast_ids"] = ["F2"]
    check("a shared forecast_id joins a group", any(g["trades"] == ["T2", "T3", "T4"] for g in plan(b3, cal=cal_yes, granted=True, symbols=syms, rm_symbols=rm)["groups"]))
    qs = questions(pl0)
    check("one choose question per group plus one approve per lone operator trade; none for a paper_only trade",
          [q["id"] for q in qs] == ["G1", "T4"] and all("T1" not in q["id"] for q in qs))
    e = email(b, pl0, "comms/desk/macro/2026-11-29.json", decisions_url="https://example.invalid/doc")
    check("the email subject counts trades and decisions", e["subject"] == "Macro brief 2026-11-29: 4 trades, 2 decisions for you")
    check("the email names every trade and the answer channel", all(s in e["body"] for s in ("USO", "MES", "[G1]", "example.invalid")))
    check("the email says the route is live and a paper_only trade has no question",
          "the route is live" in e["body"] and "paper_only" in e["body"] and "no route exists" not in e["body"] and "once the route exists" not in e["body"])
    check("the email carries no address", "@" not in e["body"])
    cd = console_doc(b, pl0, "https://example.invalid/doc")
    check("console doc is open with its question count", cd["data"]["status"] == "open" and cd["data"]["questions"] == 2)
    check("console doc_id is brief-specific", cd["doc_id"] == "macro-20261129T1320Z")
    before = APPROVALS.read_text() if APPROVALS.exists() else None
    call = answer(b, pl0, "T4", "approve", "chat", "  T4   approve ")
    check("an answer is an ops-channel macro-approval call carrying the operator's words",
          call["action"] == "macro-approval" and call["params"] == {"ask": "DMB-20261129T1320Z/T4", "choice": "approve",
                                                                     "channel": "chat"}
          and call["operator_quote"] == "T4 approve")
    check("an answer writes nothing to the repo (approvals.jsonl unchanged)",
          (APPROVALS.read_text() if APPROVALS.exists() else None) == before)
    from src.runtime import ops_actions as _ops
    _clean, _errs = _ops.REGISTRY["macro-approval"].validate(call["params"])
    check("the VM's macro-approval validator accepts the call", not _errs and _ops.REGISTRY["macro-approval"].tier == 2)
    check("the relay line names the ops channel, never a git path", "api/bot/ops/actions" in curl_line(call))
    check("the email tells the operator to answer with the buttons / SPA, and that email replies are relayed",
          "Telegram" in e["body"] and "no commit, no PR" in e["body"])
    try:
        answer(b, pl0, "T1", "approve", "chat", "T1 approve")
        check("approving a paper_only trade is refused", False)
    except ValueError:
        check("approving a paper_only trade is refused", True)
    for bad_kw in ({"decision": "maybe", "quote": "x"}, {"decision": "approve", "quote": " "}):
        try:
            answer(b, pl0, "T4", bad_kw["decision"], "chat", bad_kw["quote"])
            check(f"refused: {bad_kw}", False)
        except ValueError:
            check(f"refused: {bad_kw}", True)
    check("the real calibration reads without raising", "calibrated" in calibration())
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        mp = Path(td) / "m.yaml"
        mp.write_text(yaml.safe_dump({"mandates": [{"id": MANDATE_ID, "granted_by": "operator", "granted_at": "2026-12-03"}],
                                      "proposed": []}))
        g1 = mandate_granted(mp)
        mp.write_text(yaml.safe_dump({"mandates": [], "proposed": [{"id": MANDATE_ID, "granted_by": "operator"}]}))
        g2 = mandate_granted(mp)
    check("a granted entry under mandates: grants; one under proposed: never does", g1 is True and g2 is False)
    check("the real mandates file reads without raising", mandate_granted() in (True, False))
    rms = real_money_symbols()
    check("the real-money set is read from config: the leg's declared list is always in it (GLD, BTCUSDT)", "GLD" in rms and "BTCUSDT" in rms)
    check("...and with only the declared list (no live roster) a symbol outside it is not", "MES" not in real_money_symbols(derive=False))
    print("SELF-TEST " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", choices=("plan", "email", "console-doc", "answer"))
    ap.add_argument("brief", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--decisions-url")
    ap.add_argument("--url")
    ap.add_argument("--trade")
    ap.add_argument("--group")
    ap.add_argument("--decision", choices=DECISIONS)
    ap.add_argument("--channel", choices=("email", "console", "popup", "chat"))
    ap.add_argument("--quote", default="")
    ap.add_argument("--session", help="who is relaying (the manager session name); default $CLAUDE_SESSION_NAME or 'manager'")
    ap.add_argument("--print-only", action="store_true", help="print the ops-channel call instead of sending it")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not (a.cmd and a.brief):
        ap.error("plan|email|console-doc|answer BRIEF.json, or --self-test")
    bp = Path(a.brief)
    b = json.loads(bp.read_text())
    pl = plan(b)
    rel = str(bp.resolve().relative_to(REPO)) if bp.resolve().is_relative_to(REPO) else str(bp)
    if a.cmd == "plan":
        print(json.dumps(pl, indent=1))
    elif a.cmd == "email":
        e = email(b, pl, rel, a.decisions_url)
        text = f"Subject: {e['subject']}\n\n{e['body']}"
        if a.out:
            Path(a.out).write_text(text)
        print(text)
    elif a.cmd == "console-doc":
        if not a.url:
            ap.error("--url (the decision doc artifact) is required")
        print(json.dumps(console_doc(b, pl, a.url), indent=1))
    else:
        if not (a.trade and a.decision and a.channel):
            ap.error("answer needs --trade, --decision and --channel")
        try:
            call = answer(b, pl, a.trade, a.decision, a.channel, a.quote, a.group, session=a.session)
        except ValueError as e:
            print(f"refused: {e}")
            return 1
        if a.print_only:
            print(curl_line(call))
            return 0
        res = relay(call)
        print(json.dumps(res))
        if res.get("http") not in (200, 202):
            print("not relayed; send it by hand: " + curl_line(call), file=sys.stderr)
            return 1
        print(f"relayed as {res.get('job_id')}: read GET {OPS_URL.rsplit('/', 1)[0]}/jobs/{res.get('job_id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
