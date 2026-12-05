"""ONE Telegram delivery policy: which messages reach Telegram, and which are only RECORDED.

Checklist row ``TELEGRAM-TRIM`` (Tier 2, operator 2026-11-04; verbatim quote in
``config/telegram_policy.yaml``). Three decisions, all read from that one file:

A. **Recurring posts are off.** A kind in ``recurring_off`` (hourly health check,
   hourly trades snapshot, daily heartbeat, the hourly work digest) is recorded,
   not sent. Event-driven alerts are never recurring: :func:`load_policy`
   refuses any ``telegram_channels.UNMUTABLE`` kind in that list.
B. **One trades-channel ping per ORDER-PACKAGE event**, classed from
   ``config/accounts.yaml`` (``account_class`` + ``paper_role``, field beats
   name): real money and prop send (real money noted "real money + mirror" when
   its Stage-2 mirror carries the leg); a paper-PORTFOLIO account sends only for
   a leg real money does not trade; testing paper sends nothing. Two producer
   paths (journal observer + execute/order_monitor enqueue) and N accounts
   collapse to one ping by a cross-process ``(package, event)`` claim.
C. **Nothing is lost.** Every suppressed message is appended to
   THE alert ledger (``src/runtime/alerts_ledger``) with ``delivered:
   suppressed_by_policy`` (``GET /api/bot/alerts``, diag ``log_file?name=alerts_ledger``).

Fail-OPEN everywhere: an unreadable policy, accounts file or claim store SENDS.
On a notification path a broken filter must announce itself as a duplicate,
never as silence (the ``telegram_settings`` rule).
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = REPO_ROOT / "config" / "telegram_policy.yaml"
ACCOUNTS_PATH = REPO_ROOT / "config" / "accounts.yaml"

#: account classes (the four the trades policy names, plus unknown)
REAL_MONEY = "real_money"
PROP = "prop"
PAPER_PORTFOLIO = "paper_portfolio"
TESTING_PAPER = "testing_paper"
UNKNOWN = "unknown_account"

#: event classes — both producer kind families fold onto these
_EVENT_OF_KIND = {
    "trade_opened": "open", "trade-open": "open", "demotrade": "open",
    "trade_closed": "close", "trade-close": "close",
    "trade_updated": "update", "trade-update": "update",
}

SUPPRESSED = "suppressed_by_policy"

_cache_lock = threading.Lock()
_cache: Dict[str, tuple] = {}


def _load_yaml_cached(path: Path) -> Any:
    """YAML at *path*, re-read when its mtime changes. Raises on failure."""
    st = path.stat()
    key = str(path)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == st.st_mtime_ns:
            return hit[1]
    import yaml  # lazy: some VM units run under the system python

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    with _cache_lock:
        _cache[key] = (st.st_mtime_ns, data)
    return data


def load_policy(path: Optional[Path] = None) -> Dict[str, Any]:
    """The policy, validated. ``{}`` when unreadable (== send everything)."""
    try:
        raw = _load_yaml_cached(path or Path(os.environ.get("TELEGRAM_POLICY_PATH") or POLICY_PATH))
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: policy unreadable (%s) — sending everything",
                       type(exc).__name__)
        return {}
    if not isinstance(raw, dict):
        return {}
    from src.runtime.telegram_channels import UNMUTABLE

    off = [str(k) for k in (raw.get("recurring_off") or [])]
    bad = sorted(set(off) & set(UNMUTABLE))
    if bad:
        # An alert can never be "recurring". Refuse the whole list rather than
        # silence an alert because someone listed it.
        logger.error("telegram_policy: recurring_off names alert kinds %s — ignoring the list", bad)
        off = []
    return {**raw, "recurring_off": off}


# ── A. recurring ───────────────────────────────────────────────────────────

def recurring_off(kind: str, policy: Optional[Mapping] = None) -> bool:
    """Is *kind* a recurring post the operator turned off?"""
    pol = load_policy() if policy is None else policy
    return str(kind or "") in set(pol.get("recurring_off") or [])


def prop_fill_policy(policy: Optional[Mapping] = None) -> Optional[Dict[str, Any]]:
    """The ``prop:`` section's routine-fill rule, or ``None`` when fills should
    all be sent (no section / rule not ``ledger_only`` / unreadable: fail OPEN).

    ``{"fill_late_minutes": float}`` when a MACHINE account's routine fills and
    closes are recorded in the ledger and only anomalies are sent."""
    try:
        pol = load_policy() if policy is None else policy
        sec = pol.get("prop") or {}
        if str(sec.get("routine_fills") or "send") != "ledger_only":
            return None
        return {"fill_late_minutes": float(sec.get("fill_late_minutes", 10))}
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: prop section unreadable (%s) — sending", exc)
        return None


def digest_event_lines(msgs: list, policy: Optional[Mapping] = None,
                       accounts: Optional[Mapping] = None) -> list:
    """The attention messages of an hourly digest that are EVENTS (still sent).

    TELEGRAM-TRIM phase 3 (operator popup 2026-11-10 "Keep b, trim c"): a soak-state message (prefix in
    ``digest_paper_soak_prefixes``, default ``🧪``) is dropped unless it names an account that is NOT testing
    paper. Soaks run on the Stage-1 testing-paper floor only (OPERATING-PLAN § 2), so these lines are paper
    noise; they stay in the ledger / UI (the digest itself is recorded)."""
    pol = load_policy() if policy is None else policy
    drop = tuple(pol.get("digest_event_drop_prefixes") or ("📋", "🔎"))
    soak = tuple(pol.get("digest_paper_soak_prefixes") or ())
    out = []
    for m in (msgs or []):
        if not m or str(m).startswith(drop):
            continue
        if soak and str(m).startswith(soak):
            named = accounts_named(str(m), accounts)
            if not any(account_class(a, accounts) != TESTING_PAPER for a in named):
                continue
        out.append(m)
    return out


def accounts_named(text: str, accounts: Optional[Mapping] = None) -> List[str]:
    """The configured account ids that appear in *text* as whole tokens (``alpaca_paper`` never matches inside
    ``alpaca_paper_x``). Order-free; empty when none is named."""
    import re

    accs = _accounts() if accounts is None else accounts
    t = str(text or "")
    return sorted(a for a in accs if re.search(r"(?<![A-Za-z0-9_])" + re.escape(str(a)) + r"(?![A-Za-z0-9_])", t))


# ── C. paper-account alerts: the manager first, the operator only if unfixed ──
#
# Operator popup 2026-11-10 ~09:45Z "Only me; you if unfixed (Recommended)", after the operator's 09:40Z
# "You should still be getting all those pings, so that if there's an issue on a paper account you can fix it.
# I just want to cut down the noise so that if I see an alert I can be more sure that it's really worth my
# attention". An ALERT about testing-paper accounts only is recorded ``suppressed_by_policy`` with priority
# HIGH (so ``alerts_ledger.wakes_manager`` wakes the manager to fix it) instead of reaching Telegram; when the
# SAME alert is still firing ``escalate_after_minutes`` after its first sighting, the operator gets it ONCE as
# a red flag. Narrow by construction and fail-open (send): never the trades channel, never an operator ask
# (``_PAPER_ALERT_NEVER_KINDS``), only text that opens with an alert level marker, and only when EVERY account
# it names is testing paper (a mirror / real-money / prop account, or no account at all, sends as before).

PAPER_ALERT_MANAGER, PAPER_ALERT_ESCALATE, PAPER_ALERT_SEND = "manager", "escalate", "send"
_PAPER_ALERT_NEVER_KINDS = frozenset({"decision", "claude_ping", "system_action", "red_flag"})
_ALERT_MARKER = ("🔴", "🟡", "🟠", "⚠️", "⚠", "🚨", "❌", "‼️", "[WARN]", "[ERROR]", "[CRITICAL]", "[ALERT]",
                 "WARN", "ERROR", "CRITICAL")


#: A paper-only alert that is a real MECHANICAL failure always pages (operator 2026-12-04, "Default for paper: record-only unless it is
#: a real mechanical failure, e.g. a position without SL/TP at the venue, an orphan, or a broken connection"). Shapes of the senders in
#: execution_diagnostics / the watchdogs; extended (never narrowed) by ``paper_alerts.always_send_contains`` in the policy file.
_PAPER_MECHANICAL_MARKERS = ("NAKED POSITION", "RE-ARM REFUSED", "PROTECTION UNREADABLE", "ORPHAN TRADE CREATED", "MONITOR BLIND",
                             "Position CLOSE failing", "Position CLOSE wedged", "Close wedge CHANGED", "heartbeat stale",
                             "wedge detected", "UNPROTECTED", "unprotected")


def _alert_trade_ids(text: str) -> tuple:
    """Trade ids named anywhere in the alert ("trade 10055", "trade_id=10055", "Trade id: 10055"), sorted and unique."""
    import re

    plain = re.sub(r"<[^>]+>", "", str(text or ""))
    return tuple(sorted(set(re.findall(r"\btrade[ _-]?(?:id)?\W{0,3}#?(\d+)", plain, flags=re.I))))


def _alert_signature(kind: Optional[str], text: str) -> str:
    """Episode key: kind + the masked first line + the TRADE IDS the alert names. Masking every number made two trades on the
    same account/kind one episode (TELEGRAM-ESCALATION-KEY-TOO-COARSE: trade 10055's 2.5-min refusal inherited trade 9035's
    clock and paged "first seen ~120 min ago")."""
    import hashlib
    import re

    first = re.sub(r"<[^>]+>", "", str(text or "")).strip().splitlines()[0] if str(text or "").strip() else ""
    masked = re.sub(r"\d[\d.,]*", "#", first)[:160]   # a number of any size is one token
    ids = ",".join(_alert_trade_ids(text))
    return hashlib.sha256(f"{kind or 'unclassified'}|{masked}|{ids}".encode()).hexdigest()[:20]


def paper_alert_route(kind: Optional[str], text: str, channel: Optional[str], *,
                      now: Optional[float] = None, policy: Optional[Mapping] = None,
                      accounts: Optional[Mapping] = None, directory: Optional[Path] = None) -> str:
    """``send`` (not a paper-only alert, or the policy is off) | ``manager`` (record suppressed, priority high:
    the manager is woken to fix it) | ``escalate`` (still firing after the manager's window: send ONCE, flagged).
    Never raises: any failure answers ``send``."""
    import json as _json
    import re
    import time as _time

    try:
        pol = load_policy() if policy is None else policy
        cfg = pol.get("paper_alerts") or {}
        if str(cfg.get("route") or "") != "manager_then_escalate":
            return PAPER_ALERT_SEND
        if str(channel or "") == "trades" or str(kind or "") in _PAPER_ALERT_NEVER_KINDS:
            return PAPER_ALERT_SEND
        head = re.sub(r"<[^>]+>", "", str(text or "")).lstrip()
        if not head.startswith(_ALERT_MARKER):
            return PAPER_ALERT_SEND
        named = accounts_named(text, accounts)
        if not named or any(account_class(a, accounts) != TESTING_PAPER for a in named):
            return PAPER_ALERT_SEND
        markers = tuple(_PAPER_MECHANICAL_MARKERS) + tuple(str(x) for x in (cfg.get("always_send_contains") or []))
        if any(m and m in head for m in markers):
            return PAPER_ALERT_SEND   # a real mechanical failure on a paper account: never record-only
        t = float(now if now is not None else _time.time())
        after = float(cfg.get("escalate_after_minutes") or 120) * 60.0
        reset = float(cfg.get("reset_after_hours") or 24) * 3600.0
        if _alert_trade_ids(text):
            # a per-trade condition not seen for this long has CLEARED (closed / re-armed): the next sighting is a new
            # episode. Senders of these repeat at least hourly while broken.
            reset = min(reset, float(cfg.get("trade_quiet_reset_minutes") or 90) * 60.0)
        d = (directory or _claims_dir()) / "paper_alerts"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{_alert_signature(kind, text)}.json"
        st = _json.loads(f.read_text()) if f.exists() else {}
        if not st or st.get("last") is None or t - float(st["last"]) > reset:
            st = {"first": t, "last": t, "flagged": False, "n": 1}
            route = PAPER_ALERT_MANAGER
        else:
            st["last"], st["n"] = t, int(st.get("n") or 0) + 1
            first = float(st["first"]) if st.get("first") is not None else t
            if not st.get("flagged") and t - first >= after:
                st["flagged"], route = True, PAPER_ALERT_ESCALATE
            else:
                route = PAPER_ALERT_MANAGER
        tmp = f.with_suffix(".tmp")
        tmp.write_text(_json.dumps(st))
        tmp.replace(f)
        return route
    except Exception as exc:  # noqa: BLE001 -- a broken policy or store over-sends, never silences
        logger.warning("telegram_policy: paper-alert route failed (%s) — sending", exc)
        return PAPER_ALERT_SEND

# ── F. LEDGER-ONLY BY MESSAGE SHAPE (ALERT-ROUTING-TRIAGE, operator 2026-11-30 / 12-02, verbatim in
#    config/telegram_policy.yaml) ──────────────────────────────────────────────────────────────────────────
# Most of what reaches the operator's Telegram arrives with kind "unclassified" (a sender that never labelled
# it), so ``recurring_off`` (keyed on kind) cannot reach it. ``ledger_only`` rules match the message SHAPE
# instead; a match is RECORDED in the alert ledger (suppressed_by_policy, reason ledger_only:<name>) and not
# sent. Fail-open: an unreadable policy, a bad rule or any error answers "send". Alerts, decisions, manager
# asks to the operator and system actions are never matched unless a rule names that kind explicitly.

_LEDGER_ONLY_NEVER_KINDS = frozenset({"decision", "claude_ping", "red_flag", "system_action", "alert",
                                      "execution_alert", "prop_alert"})
_REAL_MONEY_CLASSES = frozenset({"real_money", "prop"})


def deploy_window_path() -> Path:
    """``runtime_logs/deploy_restart_window.json``, written by scripts/deploy_pull_restart.sh just before it restarts a unit."""
    if os.environ.get("DEPLOY_RESTART_WINDOW_FILE"):
        return Path(os.environ["DEPLOY_RESTART_WINDOW_FILE"])
    return Path(__file__).resolve().parents[2] / "runtime_logs" / "deploy_restart_window.json"


def in_deploy_window(window_s: float, *, now: Optional[float] = None, path: Optional[Path] = None) -> bool:
    """True when ict-git-sync's deploy script restarted a unit within the last ``window_s`` seconds. An unreadable or
    absent marker is False (outside a deploy: the alert pages). Never raises."""
    import json as _json
    import time as _time

    try:
        at = float(_json.loads((path or deploy_window_path()).read_text()).get("at"))
        age = float(now if now is not None else _time.time()) - at
        return 0.0 <= age <= float(window_s)
    except Exception:  # noqa: BLE001 -- no readable marker means no known deploy: the alert is sent
        return False


def _pair_marker(name: str, directory: Optional[Path] = None) -> Path:
    return (directory or _claims_dir()) / "pushed_failures" / f"{name}.json"


def _hold_signature(kind: Optional[str], text: str) -> str:
    """Like ``_alert_signature`` but a number that is part of an identifier (velotrade_1, ict-3) stays, so two accounts
    do not share one hold clock; only standalone numbers (counts, ages, timestamps) are masked."""
    import hashlib
    import re

    first = re.sub(r"<[^>]+>", "", str(text or "")).strip().splitlines()[0] if str(text or "").strip() else ""
    masked = re.sub(r"(?<![\w-])\d[\d.,:]*", "#", first)[:160]
    return hashlib.sha256(f"{kind or 'unclassified'}|{masked}".encode()).hexdigest()[:20]


def _hold_dir(directory: Optional[Path] = None) -> Path:
    return (directory or _claims_dir()) / "holds"


def _hold_then_escalate(rule: Mapping, kind: Optional[str], text: str, *, now: Optional[float] = None,
                        directory: Optional[Path] = None) -> bool:
    """HOLD THEN ESCALATE (operator 2026-12-04: "I only need the information if you aren't able to handle it yourself"). A
    rule with ``escalate_after_min`` records the failure (the manager sees it in the ledger) and stays silent while it clears
    on its own or the manager fixes it; the SAME failure (``_hold_signature``) still firing that many minutes after its first
    sighting returns True ONCE, and the caller sends it. A recovery (``recovery_pairs``) clears the clock, and a failure not
    seen for ``reset_after_hours`` (default 24) starts a new episode. Needs the failure to RECUR: use it only on a sender that
    repeats while it is broken. Never raises: any failure answers True (send)."""
    import json as _json
    import time as _time

    try:
        t = float(now if now is not None else _time.time())
        after = float(rule["escalate_after_min"]) * 60.0
        reset = float(rule.get("reset_after_hours") or 24) * 3600.0
        d = _hold_dir(directory)
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{rule['name']}__{_hold_signature(kind, text)}.json"
        st = _json.loads(f.read_text()) if f.exists() else {}
        if not st or st.get("last") is None or t - float(st["last"]) > reset:
            st = {"first": t, "last": t, "flagged": False, "n": 1}
            send = False
        else:
            st["last"], st["n"] = t, int(st.get("n") or 0) + 1
            first = float(st["first"]) if st.get("first") is not None else t
            send = bool(not st.get("flagged") and t - first >= after)
            if send:
                st["flagged"] = True
        tmp = f.with_suffix(".tmp")
        tmp.write_text(_json.dumps(st))
        tmp.replace(f)
        return send
    except Exception as exc:  # noqa: BLE001 -- a broken hold store over-sends, never silences
        logger.warning("telegram_policy: hold-then-escalate failed (%s) - sending", exc)
        return True


def _clear_holds(pair_name: str, pol: Mapping, directory: Optional[Path] = None) -> None:
    """A recovery of ``recovery_pairs`` entry ``pair_name``: drop the hold clock of every rule that names it in ``pair``.
    (Per pair, not per account: a recovery for one account restarts the clock for its sibling too, which only delays an escalation.)"""
    try:
        d = _hold_dir(directory)
        for r in pol.get("ledger_only") or []:
            if isinstance(r, Mapping) and r.get("pair") == pair_name and r.get("name"):
                for f in d.glob(f"{r['name']}__*.json"):
                    f.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 -- an uncleared clock only escalates earlier than needed
        logger.warning("telegram_policy: clearing holds failed (%s)", exc)


def ledger_only_reason(kind: Optional[str], text: str, channel: Optional[str] = None, *,
                       policy: Optional[Mapping] = None,
                       accounts: Optional[Mapping] = None,
                       directory: Optional[Path] = None) -> Optional[str]:
    """``None`` (send) or ``"ledger_only:<rule name>"``: the shape rules (``_ledger_only_rules``) plus recovery pairing
    (config ``recovery_pairs``). A failure that is going to be PUSHED leaves a marker and its recovery is pushed too
    (marker consumed); a recovery whose failure was only recorded (a deploy-window restart) is recorded only. Never raises."""
    import json as _json
    import re
    import time as _time

    rule = _match_ledger_rule(kind, text, channel, policy=policy, accounts=accounts)
    reason = f"ledger_only:{rule['name']}" if rule else None
    if rule is not None and rule.get("escalate_after_min") is not None:
        if _hold_then_escalate(rule, kind, text, directory=directory):
            reason = None   # still failing after the manager's window: this one is sent (the pairing below then marks it)
    try:
        pol = load_policy() if policy is None else policy
        pairs = pol.get("recovery_pairs") or []
        if not pairs:
            return reason
        head = re.sub(r"<[^>]+>", "", str(text or "")).strip()
        for pr in pairs:
            if not isinstance(pr, Mapping) or not pr.get("name"):
                continue
            m = _pair_marker(str(pr["name"]), directory)
            if pr.get("recovery_contains") and str(pr["recovery_contains"]) in head:
                _clear_holds(str(pr["name"]), pol, directory)   # it recovered on its own: the hold clock restarts at the next failure
                st = _json.loads(m.read_text()) if m.exists() else None
                max_age = float(pr.get("max_age_hours") or 24) * 3600.0
                if st and _time.time() - float(st.get("at") or 0) <= max_age:
                    m.unlink(missing_ok=True)
                    return None   # its failure reached Telegram: the operator is told it cleared
                return f"ledger_only:recovery_unpaired:{pr['name']}"
            if pr.get("failure_contains") and str(pr["failure_contains"]) in head and reason is None:
                m.parent.mkdir(parents=True, exist_ok=True)
                tmp = m.with_suffix(".tmp")
                tmp.write_text(_json.dumps({"at": _time.time()}))
                tmp.replace(m)
        return reason
    except Exception as exc:  # noqa: BLE001 -- a broken pairing over-sends, never silences
        logger.warning("telegram_policy: recovery pairing failed (%s) - sending", exc)
        return reason


def _close_ping_already_sent(head: str) -> bool:
    """True when the message's ``Package: <id>`` already has its trades-channel ``trade_closed`` ping CLAIMED (so SENT:
    ``should_send_trade`` claims ``pkg|<id>|close`` only for a ping it sends). An unreadable message / claim store reads
    False: the reconciler message pages (over-send, never silence). TELEGRAM-DUP-CLOSED, operator 2026-12-05 ~13:00Z:
    one stop-out gave a ``trade_closed`` ping and, 4 s later, a System Bot "Stop-loss exit detected by reconciler" ping."""
    import re

    try:
        m = re.search(r"Package:\s*(pkg-[A-Za-z0-9]+)", head)
        if not m:
            return False
        key = "|".join(["pkg", m.group(1), _EVENT_OF_KIND["trade_closed"]])
        name = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return (_claims_dir() / name).exists()
    except Exception:  # noqa: BLE001 -- could not look: do not silence
        return False


def _ledger_only_rules(kind: Optional[str], text: str, channel: Optional[str] = None, *,
                       policy: Optional[Mapping] = None,
                       accounts: Optional[Mapping] = None) -> Optional[str]:
    """``None`` (send) or ``"ledger_only:<rule name>"`` (record, do not send). Never raises (see ``_match_ledger_rule``)."""
    r = _match_ledger_rule(kind, text, channel, policy=policy, accounts=accounts)
    return f"ledger_only:{r['name']}" if r else None


def _match_ledger_rule(kind: Optional[str], text: str, channel: Optional[str] = None, *,
                       policy: Optional[Mapping] = None,
                       accounts: Optional[Mapping] = None) -> Optional[Mapping]:
    """The first ``ledger_only`` rule that matches (record, do not send), else ``None`` (send). Never raises.

    A rule is a mapping with ``name`` and one matcher: ``startswith`` | ``contains`` | ``regex`` (applied to the
    text with HTML tags stripped). Optional: ``unless_contains`` (a message holding it is sent), ``kinds`` (the
    rule applies only to these ledger kinds, and may name a kind in the never-list), ``real_money_only: true``
    (send when the message names a real-money or prop account, or names none; suppress when it names only
    testing-paper / portfolio-mirror accounts), ``escalate_after_min`` (HOLD THEN ESCALATE, see ``_hold_then_escalate``: the
    rule records the message, but the same failure still firing that many minutes after its first sighting is sent ONCE)."""
    import re

    try:
        pol = load_policy() if policy is None else policy
        rules = pol.get("ledger_only") or []
        if not rules:
            return None
        k = str(kind or "unclassified")
        head = re.sub(r"<[^>]+>", "", str(text or "")).strip()
        for r in rules:
            if not isinstance(r, Mapping) or not r.get("name"):
                continue
            kinds = r.get("kinds")
            if kinds is not None:
                if k not in [str(x) for x in kinds]:
                    continue
            elif k in _LEDGER_ONLY_NEVER_KINDS:
                continue
            if r.get("startswith") is not None:
                hit = head.startswith(str(r["startswith"]))
            elif r.get("contains") is not None:
                hit = str(r["contains"]) in head
            elif r.get("regex") is not None:
                hit = re.search(str(r["regex"]), head) is not None
            else:
                continue
            if not hit:
                continue
            unless = r.get("unless_contains")
            if unless is not None and str(unless) in head:
                continue
            if r.get("when_trade_close_announced") and not _close_ping_already_sent(head):
                continue   # nothing announced this close on the trades channel: this message is the only one, it pages
            if r.get("in_deploy_window_s") is not None and not in_deploy_window(float(r["in_deploy_window_s"])):
                continue   # outside a known git-sync deploy restart: this failure pages
            if r.get("real_money_only"):
                named = accounts_named(head, accounts)
                if not named or any(account_class(a, accounts) in _REAL_MONEY_CLASSES for a in named):
                    continue
            return r
        return None
    except Exception as exc:  # noqa: BLE001 -- a broken rule over-sends, never silences
        logger.warning("telegram_policy: ledger_only rule failed (%s) — sending", exc)
        return None


def escalation_text(text: str, minutes: float) -> str:
    return (f"🚩 STILL FAILING after the manager's attempt (testing-paper alert, first seen about "
            f"{int(minutes)} min ago; the manager was woken at the first one):\n{text}")


# ── B. account classification (config/accounts.yaml) ──────────────────────

def _accounts(path: Optional[Path] = None) -> Dict[str, dict]:
    try:
        raw = _load_yaml_cached(path or ACCOUNTS_PATH)
        accts = raw.get("accounts", raw) if isinstance(raw, dict) else {}
        return {str(k): v for k, v in accts.items() if isinstance(v, dict)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: accounts.yaml unreadable (%s)", type(exc).__name__)
        return {}


def account_class(account: Optional[str], accounts: Optional[Mapping] = None) -> str:
    """real_money · prop · paper_portfolio · testing_paper · unknown_account."""
    accts = _accounts() if accounts is None else accounts
    cfg = accts.get(str(account or ""))
    if not isinstance(cfg, dict):
        return UNKNOWN
    cls = str(cfg.get("account_class") or "").strip().lower()
    if cls == "real_money":
        return REAL_MONEY
    if cls == "prop":
        return PROP
    if cls == "paper":
        if str(cfg.get("paper_role") or "").strip().lower() == "portfolio":
            return PAPER_PORTFOLIO
        return TESTING_PAPER
    return UNKNOWN


def _roster(cfg: Mapping) -> set:
    s = cfg.get("strategies") if isinstance(cfg, Mapping) else None
    return {str(x) for x in s} if isinstance(s, list) else set()


def _mirror_pairs() -> Dict[str, str]:
    """mirror -> real-money primary (the one src-side pairing constant)."""
    try:
        from src.runtime.mirror_pairs import MIRROR_PAIRS

        return dict(MIRROR_PAIRS)
    except Exception:  # noqa: BLE001
        return {}


def _proxy_underlying() -> Dict[str, Dict[str, str]]:
    """mirror -> {real-money proxy leg: full-size leg it carries instead}."""
    try:
        from scripts.ops.strategy_status import MIRROR_PROXY_UNDERLYING

        return {k: dict(v) for k, v in MIRROR_PROXY_UNDERLYING.items()}
    except Exception:  # noqa: BLE001
        return {}


def mirror_note(account: str, strategy: Optional[str],
                accounts: Optional[Mapping] = None) -> Optional[str]:
    """For a real-money *account*: the mirror carrying the same leg, else None."""
    accts = _accounts() if accounts is None else accounts
    proxies = _proxy_underlying()
    for mirror, primary in _mirror_pairs().items():
        if primary != account or mirror not in accts:
            continue
        rm = _roster(accts[mirror])
        leg = str(strategy or "")
        if leg in rm or proxies.get(mirror, {}).get(leg) in rm:
            return mirror
    return None


def portfolio_leg_on_real_money(account: str, strategy: Optional[str],
                                accounts: Optional[Mapping] = None) -> bool:
    """For a paper-portfolio *account*: does its real-money primary trade this leg
    (directly, or as the affordability proxy this leg replaces)?"""
    accts = _accounts() if accounts is None else accounts
    primary = _mirror_pairs().get(account)
    if not primary or primary not in accts:
        return False
    rp = _roster(accts[primary])
    leg = str(strategy or "")
    if leg in rp:
        return True
    return any(under == leg and proxy in rp
               for proxy, under in _proxy_underlying().get(account, {}).items())


@dataclass(frozen=True)
class TradeDecision:
    send: bool
    reason: str
    account_class: str
    note: Optional[str] = None   # e.g. "real money + mirror (bybit_portfolio)"
    dedupe_key: Optional[str] = None


def trade_decision(kind: str, *, account: Optional[str], strategy: Optional[str],
                   symbol: Optional[str] = None, package_id: Optional[str] = None,
                   priority: Optional[str] = None, now: Optional[float] = None,
                   policy: Optional[Mapping] = None,
                   accounts: Optional[Mapping] = None) -> TradeDecision:
    """Class decision for one trades-channel event. Does NOT claim the dedupe
    key — :func:`should_send_trade` does both."""
    pol = load_policy() if policy is None else policy
    tp = pol.get("trades") or {}
    if not tp:
        return TradeDecision(True, "no_policy", UNKNOWN)
    cls = account_class(account, accounts)
    # High/urgent flags bypass the filter, EXCEPT for testing paper (operator 2026-11-10: no paper-testing
    # trade updates; a not-applied flag on a paper leg is recorded in the ledger, never pinged).
    if (str(priority or "").lower() in {str(p).lower() for p in tp.get("bypass_priorities") or []}
            and not (cls == TESTING_PAPER and str(tp.get(cls) or "send") == "suppress")):
        return TradeDecision(True, "priority_bypass", cls)
    rule = str(tp.get(cls) or "send")
    if rule == "suppress":
        return TradeDecision(False, f"{cls}_suppressed", cls)
    note = None
    if cls == PAPER_PORTFOLIO and rule == "send_if_not_on_real_money":
        if portfolio_leg_on_real_money(str(account), strategy, accounts):
            return TradeDecision(False, "covered_by_real_money_ping", cls)
        note = "paper portfolio only (not on real money yet)"
    elif cls == REAL_MONEY:
        m = mirror_note(str(account), strategy, accounts)
        if m:
            note = f"real money + mirror ({m})"
    return TradeDecision(True, f"{cls}_send", cls, note,
                         _dedupe_key(kind, package_id, strategy, symbol, now, tp))


def _dedupe_key(kind: str, package_id: Optional[str], strategy: Optional[str],
                symbol: Optional[str], now: Optional[float], tp: Mapping) -> str:
    ev = _EVENT_OF_KIND.get(str(kind or ""), str(kind or ""))
    t = time.time() if now is None else now
    if package_id:
        parts = ["pkg", str(package_id), ev]
        if ev == "update":
            parts.append(str(int(t // (60 * float(tp.get("update_bucket_minutes") or 10)))))
    else:
        parts = ["nopkg", str(strategy or "?"), str(symbol or "?"), ev,
                 str(int(t // (60 * float(tp.get("no_package_bucket_minutes") or 5))))]
    return "|".join(parts)


def _claims_dir() -> Path:
    if os.environ.get("TELEGRAM_POLICY_CLAIMS_DIR"):
        return Path(os.environ["TELEGRAM_POLICY_CLAIMS_DIR"])
    from src.utils.paths import runtime_state_dir

    return runtime_state_dir() / "telegram_policy_claims"


def claim(key: str, directory: Optional[Path] = None) -> bool:
    """First claimer of *key* wins, across processes (O_EXCL create). A store
    that cannot be written CLAIMS (over-send, never silence)."""
    try:
        d = directory or _claims_dir()
        d.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha1(key.encode("utf-8")).hexdigest()
        fd = os.open(str(d / name), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            os.write(fd, key.encode("utf-8"))
        finally:
            os.close(fd)
        _maybe_prune(d)
        return True
    except FileExistsError:
        return False
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: claim store failed (%s) — sending", type(exc).__name__)
        return True


def _maybe_prune(d: Path, keep_s: float = 7 * 86400) -> None:
    try:
        if hash(time.time()) % 50:   # ~1 in 50 claims
            return
        cut = time.time() - keep_s
        for p in d.iterdir():
            if p.stat().st_mtime < cut:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def should_send_trade(kind: str, text: str = "", **kw) -> TradeDecision:
    """Decide + claim + record. The one call a trades producer makes.

    Returns the decision; when it is not sent, the message is already recorded
    in the suppressed ledger. Never raises (fails open)."""
    try:
        source = kw.pop("source", None)   # the trade-update mechanism label: ledger field only
        d = trade_decision(kind, **kw)
        if d.send and d.dedupe_key and not claim(d.dedupe_key):
            d = TradeDecision(False, "duplicate_package_event", d.account_class,
                              d.note, d.dedupe_key)
        if not d.send:
            record_suppressed(kind, text, reason=d.reason, priority=kw.get("priority"),
                              account=kw.get("account"),
                              strategy=kw.get("strategy"), symbol=kw.get("symbol"),
                              package_id=kw.get("package_id"), account_class=d.account_class,
                              **({"source": source} if source else {}))
        return d
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: trade decision failed (%s) — sending", exc)
        return TradeDecision(True, "policy_error", UNKNOWN)


def rejection_ledger_only(account: Optional[str], *, accounts: Optional[Mapping] = None,
                          policy: Optional[Mapping] = None) -> bool:
    """Prime Directive rule 4 as amended 2026-11-04: a testing-paper rejection is
    recorded (operator_alerts ledger) but not pinged."""
    pol = load_policy() if policy is None else policy
    rule = (pol.get("rejections") or {}).get("testing_paper")
    return rule == "ledger_only" and account_class(account, accounts) == TESTING_PAPER


# ── C. the suppressed ledger = the alert ledger ────────────────────────────
# A suppressed message is recorded in THE alert ledger (src/runtime/alerts_ledger,
# ALERT-LEDGER-TO-MANAGER) with delivered="suppressed_by_policy" — one event log,
# served at GET /api/bot/alerts and diag log_file?name=alerts_ledger.

def suppressed_log_path() -> Path:
    from src.runtime import alerts_ledger

    return alerts_ledger.ledger_path()


def record_suppressed(kind: str, text: str, *, reason: str, path: Optional[Path] = None,
                      channel: Optional[str] = None, priority: Optional[str] = None,
                      **fields: Any) -> bool:
    """Append one ``delivered: suppressed_by_policy`` row to the alert ledger.
    Best-effort (the ledger's own contract): never raises."""
    try:
        from src.runtime import alerts_ledger
        from src.runtime.telegram_channels import channel_for

        ch = channel or channel_for(kind)
        return alerts_ledger.append(kind, ch, text, delivered=SUPPRESSED, path=path, priority=priority,
                                    extra={"reason": str(reason), **fields})
    except Exception as exc:  # noqa: BLE001
        logger.warning("telegram_policy: suppressed-ledger append failed: %s", exc)
        return False


__all__ = [
    "load_policy", "recurring_off", "prop_fill_policy", "digest_event_lines", "account_class",
    "mirror_note", "portfolio_leg_on_real_money", "trade_decision", "should_send_trade",
    "claim", "rejection_ledger_only", "record_suppressed", "suppressed_log_path",
    "accounts_named", "paper_alert_route", "ledger_only_reason", "escalation_text", "PAPER_ALERT_MANAGER", "PAPER_ALERT_ESCALATE",
    "PAPER_ALERT_SEND",
    "TradeDecision", "SUPPRESSED",
]
