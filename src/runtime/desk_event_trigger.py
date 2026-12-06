"""Desk EVENT TRIGGERS, VM side (row DESK-SHORT-HOLD-LANE item 2): cheap detectors on closed bars decide which
market situations wake a Claude desk session between the hourly scans.

Operator, 2026-10-27 ~07:05Z (manager relay, binding): the SYSTEM decides which situations wake Claude; Claude,
woken, decides "the next bar is going to be big green or big red, get in and get out quickly". No model watches
markets: this module runs on the live trader, every ``MIN_INTERVAL_S``, off-thread, from the tick loop.

One pass:

1. LOOK: closed ``timeframe`` bars for each ``config/desk_triggers.yaml`` symbol (the bot's public candle route,
   the one the scan builder reads), plus the newest HOURLY scan packet on ``desk/decisions`` (its system_book
   near-signals). An unreadable input is that detector's ``could_not_look``, never a quiet "nothing fired".
2. DETECT (pure, ``detect``): ``atr_burst`` · ``momentum_burst`` · ``level_break`` / ``liquidity_sweep`` ·
   ``near_signal`` · ``calendar``. Each firing has a dedupe key (symbol, kind, bar or event).
3. LIMIT (pure, ``plan``): dedupe on the key, a per-symbol cooldown after a wake, ``max_per_hour`` and
   ``max_per_day`` across symbols. At most ONE wake per pass (the strongest firing); the rest are logged.
4. WAKE: build a ``timeframe`` scan packet of THAT symbol (``desk_scan_packet.py --symbols SYM --trigger-json``,
   the hourly builder), stage it with ``desk_branch.py publish --pointer comms/desk/latest_trigger.json`` (the
   hourly pointer never moves), land it on ``desk/decisions`` with ``desk_packet_wake.commit_packet`` (one
   fast-forward commit, never forced) and post ONE ``desk-trigger-wake`` marker on the ops-flags PR. Its kind is
   NOT ``desk-wake``, so the hourly producer's one-wake-per-bar dedupe never swallows it, and vice versa.
5. LABEL: every firing, woken or limited, is one line in ``runtime_logs/desk/trigger_labels.jsonl``
   (``fired`` with ``disposition`` posted | deduped | cooldown | hour_cap | day_cap | not_strongest |
   could_not_build | could_not_commit | could_not_post, and the ``packet_id`` when one landed). Claude's answer and
   the outcome join on ``packet_id`` (``join_labels``: decisions.jsonl + outcomes.jsonl), so a student can learn
   which situations were worth a wake.
6. RECEIPT: ``runtime_logs/desk_trigger_receipt.json`` (``/api/diag/log_file?name=desk_trigger_receipt``) with the
   cost line: wakes today x MEASURED $/wake, against the ``max_per_day`` ceiling.

DESK AREAS (row DESK-EXPANSION-BUILD; operator 2026-12-02 decision doc Q2-Q5): after the crypto pass, in the same thread,
``run_areas`` runs each area of ``config/desk_areas.yaml`` (macro_followthrough, us_etf, commodities_energy) through the
same ``run_once`` with the area's cfg, its own state dir ``runtime_logs/desk/areas/<area>/`` and the shared label log
(each line names its ``area``). Areas add three area-level detectors: ``schedule`` (a local-time wake such as 30 min after
the US open, the EIA report, a dated OPEC meeting), ``calendar_class`` (an economic-calendar release of named classes,
``offset_min`` after it) and ``brief_condition`` (the macro brief's machine-checkable if-then conditions). An area firing
carries ``symbols`` (the packet is built on all of them) and the area's ``brief`` travels in ``meta.trigger.detail``; the
marker is the same ``desk-trigger-wake`` with ``area``. ``max_per_day: null`` = no daily cap (Q5: ~25/day is a measuring
stick, reported on ``runtime_logs/desk_area_trigger_receipt.json``). A firing whose every market is closed waits for the
open; a rate-limited area firing is retried, not dropped.

NO HALTING: every failure is a label disposition and a receipt state; the next pass retries.
Live VM only: ``kick()`` is a no-op unless this process is ``python -m src.main``.
"""
from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from src.runtime import desk_packet_wake as dpw
from src.runtime import live_review_wake_post as ltr_post
from src.runtime import wake_toggles

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "desk_triggers.yaml"
#: Desk AREAS (row DESK-EXPANSION-BUILD; operator 2026-12-02 decision doc Q2-Q4): one desk, several areas, each a symbol set +
#: a timeframe + detectors + rate limits + a short brief that travels inside the packet. Run after the crypto pass, same thread.
AREAS_CONFIG = ROOT / "config" / "desk_areas.yaml"
MACRO_BRIEFS = ROOT / "comms" / "desk" / "macro"
#: Area-level detectors (they fire for an AREA or a brief's symbol, not on one symbol's bar shape).
AREA_KINDS = ("brief_condition", "calendar_class", "schedule")
#: plan() reasons that only RATE-limit a firing (it is still worth a wake later); an area firing limited for one is retried.
RETRYABLE = ("not_strongest", "cooldown", "hour_cap", "day_cap")
TRIGGER_POINTER = "comms/desk/latest_trigger.json"
MARKER_KIND = "desk-trigger-wake"
MIN_INTERVAL_S = 120
TF_S = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600}
#: Strength order when several fire in one pass: the one woken is the first in this list.
KINDS = AREA_KINDS + ("atr_burst", "momentum_burst", "liquidity_sweep", "level_break", "near_signal", "calendar")

#: Per-stage wall time of the LAST build_packet call (one pass runs at a time under _LOCK). Measured so the
#: could_not_build receipt says WHICH stage was slow, not only that one timed out (DESK-TRIGGER-SCAN-TIMEOUT).
LAST_STAGES: List[Dict[str, Any]] = []
INFLIGHT = "inflight.json"
#: build_packet's `why` starts with this when the isolated build may STILL BE RUNNING (the `systemctl start` client was
#: killed with the trader, or never reported): not a failure, so no could_not_build label and the in-flight mark stays
#: for the next pass to adopt (DESK-BUILD-DETACHED, 2026-11-12: every -15 was the client dying with a trader restart).
DETACHED = "detached:"
#: "unit" (own cgroup) | "inproc" (fallback) for the last build; the in-flight mark path the running pass owns.
LAST_PATH: Optional[str] = None
CURRENT_INFLIGHT: Optional[Path] = None

_LOCK = threading.Lock()
_last_kick = float("-inf")


def log_dir() -> Path:
    return ROOT / "runtime_logs" / "desk"


def receipt_path() -> Path:
    return ROOT / "runtime_logs" / "desk_trigger_receipt.json"


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    import yaml
    return yaml.safe_load(path.read_text()) or {}


# --------------------------------------------------------------------------- pure: detectors

def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def closed_bars(bars: List[dict], tf: str, now: datetime) -> List[dict]:
    """Drop a still-forming last bar (open time + tf > now)."""
    sec = TF_S[tf]
    return [b for b in bars if _f(b.get("time")) is not None and b["time"] + sec <= now.timestamp()]


def atr14(bars: List[dict]) -> Optional[float]:
    """Wilder-free simple mean of the last 14 true ranges BEFORE the last bar (the last bar is what is judged)."""
    if len(bars) < 16:
        return None
    trs = []
    for prev, b in zip(bars[-16:-2], bars[-15:-1]):
        trs.append(max(b["high"] - b["low"], abs(b["high"] - prev["close"]), abs(b["low"] - prev["close"])))
    a = sum(trs) / len(trs)
    return a if a > 0 else None


def _bar_iso(b: dict) -> str:
    return datetime.fromtimestamp(b["time"], timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def detect(symbol: str, bars: List[dict], cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Price detectors on CLOSED bars. Each firing: {kind, symbol, bar, key, detail}. Pure."""
    det = cfg.get("detectors") or {}
    a = atr14(bars)
    if a is None:
        return []
    last = bars[-1]
    bar = _bar_iso(last)
    out: List[Dict[str, Any]] = []

    def fire(kind: str, **detail: Any) -> None:
        detail = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in detail.items()}
        out.append({"kind": kind, "symbol": symbol, "bar": bar, "key": f"{symbol}|{kind}|{bar}",
                    "detail": dict(detail, atr14=round(a, 6), close=last["close"])})

    if "atr_burst" in det:
        rng = (last["high"] - last["low"]) / a
        if rng >= float(det["atr_burst"].get("range_atr", 2.0)):
            fire("atr_burst", range_atr=rng, direction="up" if last["close"] >= last["open"] else "down")
    if "momentum_burst" in det:
        n = int(det["momentum_burst"].get("bars", 3))
        if len(bars) > n:
            mv = (last["close"] - bars[-1 - n]["close"]) / a
            if abs(mv) >= float(det["momentum_burst"].get("move_atr", 2.5)):
                fire("momentum_burst", move_atr=mv, bars=n)
    if "level_break" in det:
        lb = int(det["level_break"].get("lookback", 48))
        if len(bars) > lb:
            prior = bars[-1 - lb:-1]
            hi, lo = max(b["high"] for b in prior), min(b["low"] for b in prior)
            if last["close"] > hi:
                fire("level_break", side="up", level=hi, lookback=lb)
            elif last["close"] < lo:
                fire("level_break", side="down", level=lo, lookback=lb)
            elif last["high"] > hi:
                fire("liquidity_sweep", side="up", level=hi, lookback=lb)
            elif last["low"] < lo:
                fire("liquidity_sweep", side="down", level=lo, lookback=lb)
    return out


def detect_book(symbol: str, hourly_packet: Optional[dict], cfg: Dict[str, Any], now: datetime,
                calendar_fn: Optional[Callable[[str, datetime], Tuple[float, dict]]] = None) -> List[Dict[str, Any]]:
    """Near-signal and calendar detectors. Pure given ``calendar_fn``."""
    det = cfg.get("detectors") or {}
    out: List[Dict[str, Any]] = []
    if "near_signal" in det and isinstance(hourly_packet, dict):
        sb = hourly_packet.get("system_book") or {}
        if sb.get("read_state") == "read" and sb.get("near_signals_read_state") == "read":
            for i in sb.get("items") or []:
                if i.get("symbol") == symbol and i.get("status") == "near_signal" and i.get("bars_to_signal") in (0, 1):
                    pid = (hourly_packet.get("meta") or {}).get("packet_id")
                    out.append({"kind": "near_signal", "symbol": symbol, "bar": pid,
                                "key": f"{symbol}|near_signal|{i.get('leg')}|{i.get('side')}|{pid}",
                                "detail": {"leg": i.get("leg"), "side": i.get("side"),
                                           "bars_to_signal": i.get("bars_to_signal"), "hourly_packet": pid}})
    if "calendar" in det and calendar_fn is not None:
        try:
            risk, meta = calendar_fn(symbol, now)
        except Exception:  # noqa: BLE001 -- the calendar is one detector; it never stops the pass
            risk, meta = 0.0, {}
        at = None
        try:
            at = datetime.fromisoformat(str((meta or {}).get("time")).replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            at = None
        lead = float(det["calendar"].get("minutes_before", 15))
        if risk and risk > 0 and at is not None and timedelta(0) <= at - now <= timedelta(minutes=lead):
            ev = f"{meta.get('class')}@{meta.get('time')}"
            out.append({"kind": "calendar", "symbol": symbol, "bar": ev, "key": f"{symbol}|calendar|{ev}",
                        "detail": {"event": meta.get("class"), "time": meta.get("time"), "risk": round(float(risk), 4)}})
    return out


# --------------------------------------------------------------------------- pure: desk AREA detectors (DESK-EXPANSION-BUILD)

def _utc_iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def area_label(area: str) -> str:
    """The trigger's ``symbol`` for an AREA-wide firing (a session open, a release): the area name upper-cased, safe in a
    packet id / file name. The packet itself carries every symbol of the area (``symbols``)."""
    return str(area).upper()


def _area_fire(area: str, cfg: Dict[str, Any], kind: str, ev: str, detail: Dict[str, Any],
               symbols: Optional[List[str]] = None) -> Dict[str, Any]:
    syms = [str(s) for s in (symbols if symbols is not None else cfg.get("symbols") or [])]
    return {"kind": kind, "symbol": area_label(area), "symbols": syms, "bar": ev, "key": f"{area}|{kind}|{ev}",
            "detail": dict(detail)}


def _events_on_local_day(events: List[dict], loc: datetime, before: datetime) -> List[dict]:
    """Calendar events on the same LOCAL day as ``loc`` that are already out at ``before`` (for a session-open wake:
    what printed before the bell)."""
    out = []
    for ev in events or []:
        at = _parse(ev.get("time"))
        if at is None or at > before or at.astimezone(loc.tzinfo).date() != loc.date():
            continue
        out.append({"class": ev.get("class"), "time": ev.get("time"), "impact": ev.get("impact")})
    return out


def detect_schedule(area: str, cfg: Dict[str, Any], now: datetime, events: List[dict]) -> List[Dict[str, Any]]:
    """``schedule`` detector. ``entries``: recurring local-time wakes {name, at "HH:MM", tz, weekdays [0=Mon..6],
    window_min, note, list_today_events}; ``dated``: one-off wakes {name, time (UTC ISO), offset_min, window_min, note}
    (an OPEC meeting, a scheduled speech). Fires once per occurrence (the key carries the UTC time), inside
    [at, at + window_min]. Pure given ``events`` (the economic calendar's ``events`` list)."""
    blk = (cfg.get("detectors") or {}).get("schedule")
    if not isinstance(blk, dict):
        return []
    out: List[Dict[str, Any]] = []
    for ent in blk.get("entries") or []:
        try:
            tz = ZoneInfo(str(ent.get("tz") or "America/New_York"))
            hh, mm = (int(x) for x in str(ent["at"]).split(":"))
        except Exception:  # noqa: BLE001 -- a malformed entry is skipped, never a stop of the pass
            continue
        loc = now.astimezone(tz)
        if loc.weekday() not in [int(d) for d in (ent.get("weekdays") or [0, 1, 2, 3, 4])]:
            continue
        at = loc.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if not timedelta(0) <= loc - at <= timedelta(minutes=float(ent.get("window_min", 20))):
            continue
        detail: Dict[str, Any] = {"event": ent.get("name"), "at": _utc_iso(at)}
        if ent.get("note"):
            detail["note"] = ent["note"]
        if ent.get("list_today_events"):
            detail["today_events"] = _events_on_local_day(events, loc, now)
        out.append(_area_fire(area, cfg, "schedule", f"{ent.get('name')}@{_utc_iso(at)}", detail))
    for ent in blk.get("dated") or []:
        t0 = _parse(ent.get("time"))
        if t0 is None:
            continue
        at = t0 + timedelta(minutes=float(ent.get("offset_min", 0)))
        if not timedelta(0) <= now - at <= timedelta(minutes=float(ent.get("window_min", 20))):
            continue
        detail = {"event": ent.get("name"), "event_time": _utc_iso(t0), "at": _utc_iso(at)}
        if ent.get("note"):
            detail["note"] = ent["note"]
        out.append(_area_fire(area, cfg, "schedule", f"{ent.get('name')}@{_utc_iso(t0)}", detail))
    return out


def detect_calendar_class(area: str, cfg: Dict[str, Any], now: datetime, events: List[dict]) -> List[Dict[str, Any]]:
    """``calendar_class`` detector: an economic-calendar release of one of ``classes`` (config/economic_calendar.yaml
    ``events``, refreshed daily by econ-calendar-produce) fires the area ``offset_min`` after it (negative = before),
    inside ``window_min``. Unlike the per-symbol ``calendar`` detector it does not need ``symbol_event_classes``. Pure."""
    blk = (cfg.get("detectors") or {}).get("calendar_class")
    if not isinstance(blk, dict):
        return []
    classes = {str(c).lower() for c in blk.get("classes") or []}
    off, win = float(blk.get("offset_min", 5)), float(blk.get("window_min", 20))
    min_impact = float(blk.get("min_impact", 0.0))
    out: List[Dict[str, Any]] = []
    for ev in events or []:
        cls, t0 = str(ev.get("class", "")).lower(), _parse(ev.get("time"))
        if cls not in classes or t0 is None or (_f(ev.get("impact")) or 0.0) < min_impact:
            continue
        at = t0 + timedelta(minutes=off)
        if timedelta(0) <= now - at <= timedelta(minutes=win):
            out.append(_area_fire(area, cfg, "calendar_class", f"{cls}@{_utc_iso(t0)}",
                                  {"event": cls, "event_time": _utc_iso(t0), "impact": ev.get("impact"),
                                   "offset_min": off}))
    return out


def load_briefs(d: Path = MACRO_BRIEFS) -> List[dict]:
    """The macro desk's daily briefs (``desk_macro_brief/1``) on the VM's tree (git-sync pulls main every ~5 min); a brief
    another brief supersedes is dropped (same rule as scripts/ops/desk_macro_outcomes.py::_briefs)."""
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            b = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(b, dict) and b.get("schema") == "desk_macro_brief/1":
            out.append(b)
    sup = {b.get("supersedes") for b in out if b.get("supersedes")}
    return [b for b in out if b.get("brief_id") not in sup]


#: brief check kind -> (bar field, above?, which bars: "daily" closes / "intraday" extremes)
CHECK_KINDS = {"close_above": ("close", True, "daily"), "close_below": ("close", False, "daily"),
               "high_above": ("high", True, "intraday"), "low_below": ("low", False, "intraday")}
MANAGEMENT_GROUPS = ("watch_for", "tighten_if", "exit_early_if")
#: management groups that instruct an OPEN position (vs watch_for, which may be an entry cue)
POSITION_GROUPS = ("tighten_if", "exit_early_if")


def open_symbols_of(hourly_packet: Optional[dict]) -> Optional[set]:
    """Symbols with an open package in the newest hourly scan packet's ``system_book`` (every leg, the macro desk's
    included). None when the book was not read (could not look)."""
    sb = (hourly_packet or {}).get("system_book") if isinstance(hourly_packet, dict) else None
    if not isinstance(sb, dict) or sb.get("read_state") != "read":
        return None
    return {str(i.get("symbol")) for i in sb.get("items") or [] if i.get("status") == "open" and i.get("symbol")}


#: The legs whose open package a macro brief trade's tighten_if / exit_early_if instruction can act on: the desk's own (demo +
#: real-money alias). A strategy leg (gld_pullback_1d ...) holding the same symbol is a DIFFERENT position.
DESK_LEGS = ("claude_desk", "claude_desk_macro")


def open_desk_positions_of(hourly_packet: Optional[dict]) -> Optional[set]:
    """``{(symbol, side)}`` of the desk's OWN open packages in the newest hourly scan packet's ``system_book``. An item with no
    ``leg`` counts (never silence a wake on doubt); an item on a strategy leg does not. None when the book was not read.
    DESK-INFRA 2026-12-04: the symbol-only ``open_symbols_of`` let gld_pullback_1d SHORT keep a brief's closed claude_desk_macro
    GLD LONG 'open', so a tighten_if wake posted at 15:09Z for a position closed at 13:12Z."""
    sb = (hourly_packet or {}).get("system_book") if isinstance(hourly_packet, dict) else None
    if not isinstance(sb, dict) or sb.get("read_state") != "read":
        return None
    return {(str(i.get("symbol")), str(i.get("side") or "").lower()) for i in sb.get("items") or []
            if i.get("status") == "open" and i.get("symbol") and (not i.get("leg") or i.get("leg") in DESK_LEGS)}


def daily_close_ts(symbol: str, bar_time: float) -> float:
    """When a DAILY bar's close is final. Crypto / CME bars are stamped 00:00Z and close 24 h later; a US-equity daily bar
    is stamped at local midnight and its close is the cash-session close (src.runtime.market_hours's table) + 15 min."""
    try:
        from src.runtime.market_hours import _FULL_DST_MONTHS, asset_class_for_symbol
        cls = asset_class_for_symbol(symbol)
    except Exception:  # noqa: BLE001
        cls, _FULL_DST_MONTHS = "crypto", set()
    if cls != "us_equity":
        return float(bar_time) + 86400.0
    d = datetime.fromtimestamp(float(bar_time) + 12 * 3600, timezone.utc)
    close_h = 20 if d.month in _FULL_DST_MONTHS else 21
    return d.replace(hour=close_h, minute=15, second=0, microsecond=0).timestamp()


def detect_brief_conditions(area: str, cfg: Dict[str, Any], now: datetime, briefs: List[dict],
                            daily: Dict[str, Optional[List[dict]]], intraday: Dict[str, Optional[List[dict]]],
                            tf: str, open_symbols: Optional[set] = None,
                            open_positions: Optional[set] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """MACRO FOLLOW-THROUGH (operator 2026-12-02 Q2(a)): every machine-checkable ``check`` in a live brief's trade
    ``management`` (watch_for / tighten_if / exit_early_if) is evaluated on bars AFTER the brief's ``info_cutoff_at``:
    ``close_*`` on daily bars whose close is final, ``high_above`` / ``low_below`` on closed ``tf`` bars. A condition fires
    once (key = symbol + kind + level, so the same level restated by a later brief does not wake twice) and only while it
    is FRESH (its bar closed within ``max_fire_age_h``): a condition met before this watcher looked is not news.
    ``skip_bracket_levels`` drops an item whose level IS the trade's own stop or TP: the venue bracket acts on those.
    A POSITION item (``tighten_if`` / ``exit_early_if``) fires only when ``open_symbols`` (the open book) holds the symbol;
    ``open_symbols`` None = the book could not be read, and then it fires (never silence a wake on doubt).
    ``open_positions`` ({(symbol, side)} of the DESK's own open packages, ``open_desk_positions_of``) is the stricter form and
    wins when given: the instruction is about the brief trade's own position, so it needs an open desk-leg package on the symbol
    on the trade's side; a strategy leg on the same symbol does not count.
    Returns (firings, unread). Pure given its inputs."""
    blk = (cfg.get("detectors") or {}).get("brief_condition")
    if not isinstance(blk, dict):
        return [], []
    max_age = timedelta(days=float(blk.get("max_brief_age_days", 10)))
    fresh = {"daily": timedelta(hours=float(blk.get("max_fire_age_h", 26))),
             "intraday": timedelta(hours=float(blk.get("max_fire_age_h_intraday", 2)))}
    groups = [g for g in (blk.get("groups") or MANAGEMENT_GROUPS) if g in MANAGEMENT_GROUPS]
    skip_bracket = blk.get("skip_bracket_levels", True) is not False
    sec = TF_S.get(tf, 3600)
    out: List[Dict[str, Any]] = []
    unread: List[str] = []
    for b in briefs:
        cut = _parse(b.get("info_cutoff_at"))
        if cut is None or now - cut > max_age or cut > now:
            continue
        for ti, t in enumerate(b.get("trades") or []):
            p = (t or {}).get("proposal") or {}
            m = (t or {}).get("management")
            sym = p.get("symbol")
            if not sym or not isinstance(m, dict):
                continue
            bracket = {_f((p.get("stop") or {}).get("level")), _f((p.get("tp") or {}).get("level"))} - {None}
            for g in groups:
                for j, it in enumerate(m.get(g) or []):
                    ck = it.get("check") if isinstance(it, dict) else None
                    if not isinstance(ck, dict) or ck.get("kind") not in CHECK_KINDS or _f(ck.get("level")) is None:
                        continue
                    lvl = float(ck["level"])
                    if skip_bracket and lvl in bracket:
                        continue
                    field, above, which = CHECK_KINDS[ck["kind"]]
                    src = (daily if which == "daily" else intraday).get(sym)
                    if src is None:
                        tag = f"{sym}:{'1d' if which == 'daily' else tf}"
                        if tag not in unread:
                            unread.append(tag)
                        continue
                    if which == "daily":
                        win = [(x, daily_close_ts(sym, x["time"])) for x in src]
                        win = [(x, c) for x, c in win if cut.timestamp() < c <= now.timestamp()]
                    else:
                        win = [(x, x["time"] + sec) for x in src if x["time"] >= cut.timestamp() and x["time"] + sec <= now.timestamp()]
                    hit = next(((x, c) for x, c in sorted(win, key=lambda y: y[1])
                                if (_f(x.get(field)) or 0.0) and (float(x[field]) > lvl if above else float(x[field]) < lvl)), None)
                    if hit is None:
                        continue
                    closed_at = datetime.fromtimestamp(hit[1], timezone.utc)
                    if now - closed_at > fresh[which]:
                        continue
                    key = f"{sym}|brief_condition|{ck['kind']}|{lvl:g}"
                    if any(o["key"] == key for o in out):
                        continue  # the same condition restated by another brief or group: one firing
                    if g in POSITION_GROUPS:
                        if open_positions is not None:
                            if (str(sym), str(p.get("side") or "").lower()) not in open_positions:
                                continue  # the desk holds nothing on this side of the symbol: nothing for the instruction to act on
                        elif open_symbols is not None and sym not in open_symbols:
                            continue  # nothing open on the symbol: a trail/exit instruction has nothing to act on
                    out.append({"kind": "brief_condition", "symbol": sym, "bar": _utc_iso(closed_at), "key": key,
                                "detail": {"brief_id": b.get("brief_id"), "trade_index": ti, "group": g, "item_index": j,
                                           "signal": it.get("signal"), "check": {"kind": ck["kind"], "level": lvl},
                                           "observed": {field: float(hit[0][field]),
                                                        "bar_time": _utc_iso(datetime.fromtimestamp(hit[0]["time"], timezone.utc)),
                                                        "closed_at": _utc_iso(closed_at),
                                                        "timeframe": "1d" if which == "daily" else tf},
                                           "trade": {"side": p.get("side"), "timeframe": p.get("timeframe"),
                                                     "entry": p.get("entry"), "stop": (p.get("stop") or {}).get("level"),
                                                     "tp": (p.get("tp") or {}).get("level"), "horizon_bars": p.get("horizon_bars")},
                                           "expected_path": m.get("expected_path"),
                                           "thesis_invalidated_by": m.get("thesis_invalidated_by"),
                                           "brief_info_cutoff_at": b.get("info_cutoff_at")}})
    return out, unread


def market_closed(f: Dict[str, Any], now: datetime) -> bool:
    """True when EVERY symbol the firing would put in the packet has its market closed at ``now`` (the desk cannot enter
    any of them: desk_write refuses a closed-market proposal). Unknown asset classes read open (market_hours)."""
    try:
        from src.runtime.market_hours import asset_class_for_symbol, is_market_open
    except Exception:  # noqa: BLE001 -- could not look: never withhold a wake on doubt
        return False
    syms = f.get("symbols") or [f.get("symbol")]
    try:
        return all(not is_market_open(asset_class_for_symbol(str(s)), now) for s in syms if s)
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- pure: limits

def plan(firings: List[Dict[str, Any]], state: Dict[str, Any], cfg: Dict[str, Any],
         now: datetime) -> Tuple[Optional[Dict[str, Any]], List[Tuple[Dict[str, Any], str]]]:
    """(the ONE firing to wake on or None, [(firing, why it does not wake)]). Pure."""
    seen = set(state.get("seen_keys") or [])
    wakes = [w for w in state.get("wakes") or [] if isinstance(w, dict)]
    stamps = [(_parse(w.get("at")), w.get("symbol")) for w in wakes]
    stamps = [(t, s) for t, s in stamps if t is not None]
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    n_day = sum(1 for t, _ in stamps if t >= day0)
    n_hour = sum(1 for t, _ in stamps if now - t < timedelta(hours=1))
    cool = timedelta(minutes=float(cfg.get("cooldown_min", 30)))
    order = {k: i for i, k in enumerate(KINDS)}
    chosen: Optional[Dict[str, Any]] = None
    limited: List[Tuple[Dict[str, Any], str]] = []
    for f in sorted(firings, key=lambda x: order.get(x["kind"], len(KINDS))):
        if not _wakes(f["kind"], cfg):
            limited.append((f, "label_only"))
        elif f["key"] in seen:
            limited.append((f, "deduped"))
        elif any(s == f["symbol"] and now - t < cool for t, s in stamps):
            limited.append((f, "cooldown"))
        elif _cap(cfg, "max_per_day", 12) is not None and n_day >= _cap(cfg, "max_per_day", 12):
            limited.append((f, "day_cap"))
        elif _cap(cfg, "max_per_hour", 2) is not None and n_hour >= _cap(cfg, "max_per_hour", 2):
            limited.append((f, "hour_cap"))
        elif chosen is not None:
            limited.append((f, "not_strongest"))
        else:
            chosen = f
    return chosen, limited


def _cap(cfg: Dict[str, Any], key: str, default: int) -> Optional[int]:
    """A rate limit from the config; an explicit ``null`` means NO limit of that kind (desk areas: operator 2026-12-02 Q5,
    "This limit shouldn't cap event-induced desk wakes, just a measuring stick"). A missing key keeps the default."""
    if key in cfg and cfg[key] is None:
        return None
    return int(cfg.get(key, default))


def _wakes(kind: str, cfg: Dict[str, Any]) -> bool:
    """False when the detector is LABEL-ONLY (``wake: false`` in its config block): it still detects and every firing
    is logged as a label (the data path the trigger-replay units read), but it never wakes a desk session. Operator D8,
    2026-11-18 ("Adopt it (Recommended)", docs/design/desk-entry-review-redesign-2026-11-11.md § 6 Q4): the detectors
    that produced 0 entries in 72 wakes stop spending wakes; they are re-admitted only on a passing replay unit.
    ``liquidity_sweep`` is emitted by the ``level_break`` block, so it follows that block's flag."""
    block = (cfg.get("detectors") or {}).get("level_break" if kind == "liquidity_sweep" else kind)
    return not (isinstance(block, dict) and block.get("wake") is False)


def _parse(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def cost_line(state: Dict[str, Any], cfg: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    n = sum(1 for w in state.get("wakes") or [] if (_parse(w.get("at")) or day0 - timedelta(1)) >= day0)
    per = float(cfg.get("cost_per_wake_usd", 0.43))
    return {"wakes_today": n, "usd_per_wake_measured": per, "usd_today_inferred": round(n * per, 2),
            "usd_ceiling_per_day": (None if _cap(cfg, "max_per_day", 12) is None
                                    else round(_cap(cfg, "max_per_day", 12) * per, 2))}


def join_labels(labels: List[dict], decisions: List[dict], outcomes: List[dict]) -> List[dict]:
    """fired -> Claude's answer -> outcome, joined on packet_id / decision_id. Pure. A label with no packet (limited)
    keeps answer/outcome None; a packet with no row yet reads answer None (not 'no_trade')."""
    by_pkt = {d.get("packet_id"): d for d in decisions if isinstance(d, dict)}
    by_dec: Dict[str, List[dict]] = {}
    for o in outcomes:
        if isinstance(o, dict) and o.get("decision_id"):
            by_dec.setdefault(o["decision_id"], []).append(o)
    out = []
    for lab in labels:
        d = by_pkt.get(lab.get("packet_id")) if lab.get("packet_id") else None
        os_ = by_dec.get((d or {}).get("decision_id"), [])
        out.append(dict(lab, answer=(d or {}).get("action"), decision_id=(d or {}).get("decision_id"),
                        label_source=(d or {}).get("label_source"),
                        outcome=[{"kind": o.get("kind"), "r_net": o.get("r_net")} for o in os_] or None))
    return out


# --------------------------------------------------------------------------- I/O

def _read_json(p: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _append(p: Path, doc: Dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        fh.write(json.dumps(doc, default=str, separators=(",", ":")) + "\n")


def fetch_bars(symbols: List[str], tf: str, limit: int) -> Dict[str, Optional[List[dict]]]:
    """The bot's public candle route through the scan builder's own reader."""
    sys.path.insert(0, str(ROOT / "scripts" / "ops"))
    os.environ.setdefault("LIVE_REVIEW_PUBLIC_BASE", dpw.LOCAL_API)
    import desk_scan_packet
    return desk_scan_packet.candles_from_api(symbols, tf, limit=limit)


def fetch_hourly_packet(auth: Optional[str], fetch: dpw.Fetch = dpw._get) -> Optional[dict]:
    code, ptr = fetch(dpw._contents_url(dpw.POINTER_PATH), auth)
    if code != 200 or not isinstance(ptr, dict) or not ptr.get("path"):
        return None
    code, pk = fetch(dpw._contents_url(ptr["path"]), auth)
    return pk if code == 200 and isinstance(pk, dict) else None


def _calendar(symbol: str, now: datetime) -> Tuple[float, dict]:
    from src.news.news_events import event_risk_for_symbol
    return event_risk_for_symbol(symbol, now)


def _jobs_dir() -> Path:
    return ROOT / "runtime_logs" / "desk" / "jobs"


def _prune_jobs(max_age_s: float = 3600.0) -> None:
    try:
        now = time.time()
        for j in _jobs_dir().iterdir():
            if j.is_dir() and now - j.stat().st_mtime > max_age_s:
                shutil.rmtree(j, ignore_errors=True)
    except OSError:
        pass


def _run_isolated(job_id: str, job_dir: Path, stages: List[Tuple[str, List[str]]], env_overlay: Dict[str, str],
                  stage_dir: Path) -> Optional[Tuple[Optional[Path], Optional[str]]]:
    """Run the stages in ``ict-desk-build@<job>.service`` (its own cgroup: a trader restart cannot kill it).
    (stage, None) | (None, why) | None when isolation is unavailable here (unit not installed / no sudo) -> the caller
    falls back to the in-process run, which is what happened before. Per-stage timeout semantics are unchanged
    (dpw.BUILD_TIMEOUT_S, enforced by scripts/ops/desk_build_job.py); the unit's RuntimeMaxSec is only the backstop."""
    (job_dir / "job.json").write_text(json.dumps({"env": env_overlay, "stages": [
        {"name": n, "argv": argv, "timeout_s": dpw.BUILD_TIMEOUT_S} for n, argv in stages]}))
    if CURRENT_INFLIGHT is not None:
        mark = _read_json(CURRENT_INFLIGHT)
        if mark is not None:
            _write_state(CURRENT_INFLIGHT, dict(mark, job=job_id))
    try:
        r = subprocess.run(["sudo", "-n", "systemctl", "start", f"ict-desk-build@{job_id}.service"],
                           capture_output=True, text=True, timeout=2 * dpw.BUILD_TIMEOUT_S + 60)
    except subprocess.TimeoutExpired:
        return None, DETACHED + "systemctl start exceeded 2 stages + 60 s (the unit's RuntimeMaxSec bounds it)"
    res = _read_json(job_dir / "result.json")
    if res is None:
        err = (r.stderr or r.stdout or "").strip()
        if r.returncode != 0 and any(k in err.lower() for k in ("not found", "password", "not allowed", "no tty", "sudo:")):
            return None  # isolation unavailable here: the caller falls back to the in-process run
        # The client was killed by a signal (a deploy restart SIGTERMs the trader's cgroup, `systemctl start` with it)
        # or reported nothing. The unit is a separate cgroup and may still be running: DETACHED, not failed.
        return None, DETACHED + f"no result.json yet (systemctl exit {r.returncode}: {err[-120:]})"
    LAST_STAGES.clear()
    LAST_STAGES.extend({k: v for k, v in st.items() if k != "tail"} for st in res.get("stages") or [])
    bad = next((st for st in res.get("stages") or [] if st.get("outcome") != "exit 0"), None)
    if res.get("state") == "ok" and bad is None:
        return stage_dir, None
    if bad and bad.get("outcome") == "timeout":
        return None, f"TimeoutExpired: {bad['stage']} exceeded {dpw.BUILD_TIMEOUT_S}s (isolated unit, {bad.get('wall_s')}s)"
    if bad:
        return None, f"{bad['stage']} {bad.get('outcome')}: {bad.get('tail', '')}"
    return None, f"desk-build unit: {res.get('error') or res.get('state')}"


def trigger_record(f: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The packet's ``meta.trigger`` (schema: kind, symbol, bar, detail). For a desk AREA the detail also carries the area
    name, the symbols in the packet and the area's brief (what this area looks for), so the woken desk reads its brief
    from the packet it judges (Q3: an area is a packet/prompt variant of the one desk)."""
    detail = dict(f.get("detail") or {})
    if cfg.get("area"):
        detail["area"] = cfg["area"]
        if f.get("symbols"):
            detail["symbols"] = list(f["symbols"])
        if cfg.get("brief"):
            detail["area_brief"] = " ".join(str(cfg["brief"]).split())
    return {"kind": f["kind"], "symbol": f["symbol"], "bar": f["bar"], "detail": detail}


def spread_area_symbols(firings: List[Dict[str, Any]], symbols: List[str]) -> None:
    """A symbol-level firing inside a desk AREA (a level_break / momentum_burst on MES) carried no ``symbols``, so the packet was
    built on that ONE symbol while the area brief names the whole set (commodities_energy: MGC MHG MES USO SLV, 'is one
    instrument mispriced against the others'). Give it the area's symbols, the trigger symbol first. Area-level firings that
    already name their symbols are untouched; an area with no ``symbols`` (macro_followthrough) keeps the single symbol.
    DESK-INFRA 2026-12-04, DP-20261204T1516Z-scan-15m-MES-level_break."""
    if not symbols:
        return
    for f in firings:
        if not f.get("symbols") and f.get("symbol"):
            f["symbols"] = [str(f["symbol"])] + [s for s in symbols if s != str(f["symbol"])]


def build_packet(f: Dict[str, Any], cfg: Dict[str, Any], decisions_text: str) -> Tuple[Optional[Path], Optional[str]]:
    """The hourly builder + publisher, on ONE symbol at the trigger timeframe. (stage, None) | (None, why).
    Runs in its own systemd unit when it can (survives a trader restart), else in-process (DESK-TRIGGER-SCAN-TIMEOUT)."""
    global LAST_PATH
    try:
        _prune_jobs()
        job_id = f"{int(time.time())}-{os.getpid()}" + (f"-{cfg['area']}" if cfg.get("area") else "")
        tmp = _jobs_dir() / job_id
        tmp.mkdir(parents=True, exist_ok=True)
        dec = tmp / "decisions.jsonl"
        dec.write_text(decisions_text)
        base = os.environ.get("LIVE_REVIEW_PUBLIC_BASE", dpw.LOCAL_API)
        env = dict(os.environ, LIVE_REVIEW_PUBLIC_BASE=base)
        scan, stage = tmp / "scan.json", tmp / "stage"
        trig = json.dumps(trigger_record(f, cfg), separators=(",", ":"))
        tf, hz = str(cfg.get("timeframe", "5m")), ",".join(str(h) for h in cfg.get("horizons") or [3, 6, 12])
        syms = ",".join(f.get("symbols") or [f["symbol"]])
        stages = [("builder", [sys.executable, str(dpw.BUILDER), "--timeframe", tf, "--horizons", hz, "--symbols", syms,
                               "--decisions", str(dec), "--trigger-json", trig, "--out", str(scan)]),
                  ("publisher", [sys.executable, str(dpw.PUBLISHER), "publish", "--packet", str(scan), "--stage", str(stage),
                                 "--pointer", TRIGGER_POINTER])]
        LAST_STAGES.clear()
        iso = _run_isolated(job_id, tmp, stages, {"LIVE_REVIEW_PUBLIC_BASE": base}, stage)
        if iso is not None:
            LAST_PATH = "unit"
            return iso
        LAST_PATH = "inproc"
        for name, cmd in stages:
            t0 = time.monotonic()
            try:
                r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=dpw.BUILD_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                LAST_STAGES.append({"stage": name, "outcome": "timeout", "wall_s": round(time.monotonic() - t0, 1)})
                raise
            LAST_STAGES.append({"stage": name, "outcome": f"exit {r.returncode}", "wall_s": round(time.monotonic() - t0, 1)})
            if r.returncode != 0:
                return None, f"{Path(cmd[1]).name} exit {r.returncode}: {(r.stderr or r.stdout).strip()[-160:]}"
        return stage, None
    except Exception as exc:  # noqa: BLE001 -- a build failure is a label disposition
        return None, f"{type(exc).__name__}: {str(exc)[:120]}"


def render_marker(entry: Dict[str, Any], now: datetime) -> str:
    marker = dict(entry, kind=MARKER_KIND, posted_at=now.isoformat())
    t = entry["trigger"]
    area = f" · area `{entry['area']}`" if entry.get("area") else ""
    return "\n".join([
        f"**desk-trigger-wake{area}: `{t['kind']}` on {t['symbol']}** (bar {t['bar']}) -- packet `{entry['packet_id']}` "
        f"(sha `{str(entry['packet_sha'])[:12]}`, commit `{str(entry['commit'])[:10]}`) landed on `desk/decisions`. "
        "Manager: `create_session` the desk wake as `.claude/skills/manager/SKILL.md` § \"Desk trigger wake\" "
        "specifies (the trading-desk WAKE PROMPT plus this packet id).",
        "", *([f"Brief condition group `{t['detail'].get('group')}`: "
               + ("an OPEN macro position's management instruction (an in-trade / live-trade-review action, not an entry)."
                  if t['detail'].get('group') in POSITION_GROUPS else "an entry cue from the macro brief."), ""]
              if t.get("kind") == "brief_condition" else []),
        f"Detail (information only): `{json.dumps(t['detail'], separators=(',', ':'))}`", "",
        f"<!-- {dpw.marker_module().MARKER} {json.dumps(marker, separators=(',', ':'), default=str)} -->",
        "", "---", "_Generated by [Claude Code](https://claude.ai/code)_"])


def run_once(*, cfg: Optional[Dict[str, Any]] = None, now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
             bars_fn: Callable[[List[str], str, int], Dict[str, Optional[List[dict]]]] = fetch_bars,
             auth_fn: Callable[[], Optional[str]] = ltr_post.read_auth_header,
             fetch: dpw.Fetch = dpw._get, http: ltr_post.Http = ltr_post._http,
             pr_fn: Optional[Callable[[], int]] = None,
             build_fn: Callable[..., Tuple[Optional[Path], Optional[str]]] = build_packet,
             commit_fn: Optional[Callable[..., Tuple[Optional[str], Optional[int]]]] = None,
             calendar_fn: Optional[Callable[[str, datetime], Tuple[float, dict]]] = _calendar,
             logs: Optional[Path] = None, receipt: Optional[Path] = None,
             labels: Optional[Path] = None,
             extra_fn: Optional[Callable[..., Tuple[List[Dict[str, Any]], List[str]]]] = None) -> Dict[str, Any]:
    """One pass: look, detect, limit, wake at most once, label every firing, write the receipt.
    A desk AREA pass (``run_areas``) passes the area's ``cfg`` (with ``area``), its own state dir ``logs``, the shared
    ``labels`` file and ``extra_fn`` = its area-level detectors: (cfg, now, bars, bars_fn) -> (firings, unread)."""
    now = now_fn()
    d = logs or log_dir()
    state_path, labels_path = d / "trigger_state.json", (labels or d / "trigger_labels.jsonl")
    tag: Dict[str, Any] = {}  # {"area": name} on an area pass: every label line names its area
    rec: Dict[str, Any] = {"computed_at": now.isoformat(), "watcher": "vm"}
    state = _read_json(state_path) or {"seen_keys": [], "wakes": []}
    adopt: Optional[Tuple[Dict[str, Any], Path, str]] = None

    def done(st: str, **kw: Any) -> Dict[str, Any]:
        rec.update(state=st, **kw)
        today = now.date().isoformat()
        rec["auto_skips_today"] = sum(1 for w in state.get("auto_skips") or [] if str(w.get("at") or "").startswith(today))
        rec["cost"] = cost_line(state, cfg or {}, now)
        ltr_post.write_receipt(rec, receipt or receipt_path())
        return rec

    chosen: Optional[Dict[str, Any]] = None

    def label(disp: str, **kw: Any) -> None:
        # Every label written AFTER a build carries that build's wall time, per-stage outcome and isolation path, so
        # the successful-build distribution accrues (before this only could_not_build did; the receipt is overwritten
        # each pass). Labels written before a build (no credential) carry none.
        timing = {k: rec[k] for k in ("build_wall_s", "stages", "isolation") if k in rec}
        _append(labels_path, {**{"at": now.isoformat(), "fired": chosen, "disposition": disp}, **tag, **timing, **kw})
        state["seen_keys"] = (state["seen_keys"] + [chosen["key"]])[-500:]
        _write_state(state_path, state)

    def land(stage: Path, adopted_job: Optional[str] = None) -> Dict[str, Any]:
        extra = {"adopted_job": adopted_job} if adopted_job else {}
        ptr = json.loads((stage / TRIGGER_POINTER).read_text())
        # DESK-WAKE-SKIP-ALL-NEGATIVE: an all-negative packet with no could-not-look part is landed with an automatic no_trade row in the SAME
        # commit and does NOT wake the desk; doubt (any defect, any failure) wakes as before.
        from src.runtime import desk_auto_skip as _skip
        ws = cfg.get("wake_score") if isinstance(cfg.get("wake_score"), dict) else {}
        # DESK-WAKE-THRESHOLD (default OFF; values via the VM overlay): a crypto trigger packet whose own symbol has no net-positive row at the
        # trigger timeframe is landed with its auto row and does not wake, except a deterministic 1-in-`canary_every` sample that wakes to keep
        # the miss rate measured. near_signal firings and desk AREAS keep the plain all-rows rule.
        scored = bool(ws.get("enabled")) and not tag.get("area") and chosen["kind"] != "near_signal"
        canary_wake = scored and _skip.canary(chosen["key"], int(ws.get("canary_every", 20)))
        auto = _skip.prepare(stage, ptr, now, theta=(float(ws.get("theta_net_r", 0.0)) if scored and not canary_wake else None),
                             min_t=(float(ws["min_t_eff"]) if ws.get("min_t_eff") is not None else None))
        if auto is not None:
            sha, ccode = (commit_fn or dpw.commit_packet)(stage, ptr["packet_id"], auth, http, pointer_path=TRIGGER_POINTER,
                                                          decision_row=auto["row"])
        else:
            sha, ccode = (commit_fn or dpw.commit_packet)(stage, ptr["packet_id"], auth, http, pointer_path=TRIGGER_POINTER)
        if sha is not None and auto is not None:
            a = auto["assessment"]
            state["auto_skips"] = ([w for w in state.get("auto_skips") or [] if (_parse(w.get("at")) or now) > now - timedelta(days=2)]
                                   + [{"at": now.isoformat(), "symbol": chosen["symbol"], "packet_id": ptr["packet_id"]}])
            label("auto_skipped", packet_id=ptr["packet_id"], commit=sha, reason=a.get("reason") or _skip.REASON, rows=a["rows"], ml_not_read=a["ml_not_read"],
                  best_mean_r=a["best_mean_r"], decision_id=auto["row"]["decision_id"], **extra)
            return done("auto_skipped", fired=chosen["key"], packet_id=ptr["packet_id"], commit=sha, decision_id=auto["row"]["decision_id"])
        if sha is None:
            label("could_not_commit", packet_id=ptr["packet_id"], http_code=ccode, **extra)
            return done("could_not_commit", fired=chosen["key"], http_code=ccode)
        try:
            pr = pr_fn() if pr_fn else ltr_post.wake_module().ops_flags_pr()
        except Exception as exc:  # noqa: BLE001
            label("could_not_post", packet_id=ptr["packet_id"], reason=type(exc).__name__, **extra)
            return done("could_not_post", fired=chosen["key"], packet_id=ptr["packet_id"])
        if not wake_toggles.is_on("desk_trigger_wake"):  # packet is landed above (data path untouched); only the comment is withheld
            wake_toggles.log_suppressed("desk_trigger_wake", ptr["packet_id"], commit=sha)
            label("suppressed_by_wake_toggle", packet_id=ptr["packet_id"], commit=sha, **extra)
            return done("suppressed_by_wake_toggle", fired=chosen["key"], packet_id=ptr["packet_id"], commit=sha)
        entry = {"packet_id": ptr["packet_id"], "packet_sha": ptr["packet_sha"], "path": ptr["path"],
                 "built_at": ptr["built_at"], "commit": sha, "poster": "vm",
                 "trigger": {k: chosen[k] for k in ("kind", "symbol", "bar", "detail")}}
        if tag.get("area"):  # the manager forwards area markers to DESK-OPS (Q4); the brief itself stays in the packet
            entry.update(area=tag["area"], symbols=chosen.get("symbols") or [chosen["symbol"]])
        pcode, _ = http("POST", f"{dpw.API}/repos/{dpw.REPO}/issues/{pr}/comments",
                        json.dumps({"body": render_marker(entry, now)}).encode(), auth)
        if pcode != 201:
            label("could_not_post", packet_id=ptr["packet_id"], http_code=pcode, **extra)
            return done("could_not_post", fired=chosen["key"], packet_id=ptr["packet_id"], http_code=pcode)
        state["wakes"] = ([w for w in state.get("wakes") or [] if (_parse(w.get("at")) or now) > now - timedelta(days=2)]
                          + [{"at": now.isoformat(), "symbol": chosen["symbol"], "packet_id": ptr["packet_id"]}])
        if canary_wake:
            extra = {**extra, "wake_score_canary": True}
        label("posted", packet_id=ptr["packet_id"], commit=sha, **extra)
        return done("posted", fired=chosen["key"], packet_id=ptr["packet_id"], commit=sha,
                    latency_s=round((now_fn() - now).total_seconds(), 1), **extra)

    try:
        cfg = cfg if cfg is not None else load_config()
    except Exception as exc:  # noqa: BLE001
        cfg = {}
        return done("could_not_look", reason=f"config/desk_triggers.yaml unreadable: {type(exc).__name__}")
    if cfg.get("area"):
        tag["area"] = str(cfg["area"])
    symbols = [str(s) for s in cfg.get("symbols") or []]
    if not symbols and extra_fn is None:
        return done("no_symbols")
    tf = str(cfg.get("timeframe", "5m"))
    auth = auth_fn()
    adopt = _reconcile_inflight(d, labels_path, now, cfg, list(state.get("seen_keys") or []))
    if adopt is not None and adopt[0] == "pending":
        # A detached build is still running in its own unit. One build at a time is the existing invariant (the _LOCK):
        # do not start a second one on top of it, and do not wait on it past its own lifetime (_reconcile_inflight).
        return done("build_pending", job=adopt[1], age_s=adopt[2])
    if adopt is not None:  # a finished survivor build: land it instead of detecting afresh this pass
        chosen, adopt_stage, adopt_job = adopt[1], adopt[2], adopt[3]
        rec["adopted_job"] = adopt_job
        if not auth:
            label("could_not_commit", packet_id=None, reason="no_credential_in_git_extraheader", adopted_job=adopt_job)
            return done("could_not_commit", fired=chosen["key"])
        return land(adopt_stage, adopted_job=adopt_job)
    bars = bars_fn(symbols, tf, int(cfg.get("candles", 120))) if symbols else {}
    book = (cfg.get("detectors") or {})
    hourly = fetch_hourly_packet(auth, fetch) if ("near_signal" in book or "brief_condition" in book or not tag) else None
    firings: List[Dict[str, Any]] = []
    unread: List[str] = []
    for s in symbols:
        b = bars.get(s)
        if not b:
            unread.append(f"{s}:candles")
        else:
            firings += detect(s, closed_bars(b, tf, now), cfg)
        firings += detect_book(s, hourly, cfg, now, calendar_fn)
    if hourly is None and "near_signal" in book:
        unread.append("hourly_packet (near_signal)")
    if extra_fn is not None:
        try:
            ef, eu = extra_fn(cfg, now, bars, bars_fn, hourly=hourly)
        except Exception as exc:  # noqa: BLE001 -- an area detector failure is could-not-look, never a quiet pass
            ef, eu = [], [f"area_detectors: {type(exc).__name__}: {str(exc)[:80]}"]
        firings += ef
        unread += eu
    if tag:
        for f in firings:
            f["detail"] = dict(f.get("detail") or {}, area=tag["area"])
        spread_area_symbols(firings, symbols)
    rec.update(firings=len(firings), unread=unread)
    # A desk AREA does not spend a wake the desk cannot act on: a firing whose every symbol's market is closed is held
    # (label `market_closed` once, NOT marked handled), so a still-true condition (a brief's daily close) wakes at the open.
    deferred = set(state.get("deferred_keys") or [])
    held: List[Dict[str, Any]] = []
    if tag and cfg.get("defer_when_market_closed", True) is not False:
        held = [f for f in firings if f["key"] not in set(state.get("seen_keys") or []) and market_closed(f, now)]
        firings = [f for f in firings if f not in held]
        for f in held:
            if f["key"] not in deferred:
                _append(labels_path, {"at": now.isoformat(), "fired": f, "disposition": "market_closed",
                                      "packet_id": None, **tag})
        state["deferred_keys"] = sorted({f["key"] for f in held})[-500:]
        rec["held_market_closed"] = len(held)
    chosen, limited = plan(firings, state, cfg, now)
    # An AREA-level firing (a brief condition, a release, a session open) has a key that does not move with the bar, so a
    # firing only RATE-limited this pass (not_strongest / cooldown / hour_cap / day_cap) is retried on the next pass, not
    # marked handled (crypto bar firings keep the old rule: the next bar is a new key). Labelled once while it waits.
    retry_prev = set(state.get("retry_keys") or [])
    retry = {f["key"] for f, why in limited if f["kind"] in AREA_KINDS and why in RETRYABLE}
    for f, why in limited:
        if why == "deduped" or (f["key"] in retry and f["key"] in retry_prev):
            continue  # a deduped / still-waiting firing was labelled on the pass that first saw it
        _append(labels_path, {"at": now.isoformat(), "fired": f, "disposition": why, "packet_id": None, **tag})
    seen = list(state.get("seen_keys") or []) + [f["key"] for f, why in limited if why != "deduped" and f["key"] not in retry]
    state["seen_keys"] = seen[-500:]
    if retry or retry_prev:
        state["retry_keys"] = sorted(retry)[-500:]
    if chosen is None:
        _write_state(state_path, state)
        return done("quiet" if not firings else "limited", limited=[w for _, w in limited])

    if not auth:
        label("could_not_commit", packet_id=None, reason="no_credential_in_git_extraheader")
        return done("could_not_commit", fired=chosen["key"])
    code, text = fetch(dpw._contents_url(dpw.DECISIONS_PATH), auth)
    _write_state(d / INFLIGHT, {"started_at": now.isoformat(), "fired": chosen})
    global CURRENT_INFLIGHT, LAST_PATH
    CURRENT_INFLIGHT, LAST_PATH = d / INFLIGHT, None
    t_build = time.monotonic()
    stage, why = build_fn(chosen, cfg, text if code == 200 and isinstance(text, str) else "")
    rec["build_wall_s"], rec["stages"], rec["isolation"] = round(time.monotonic() - t_build, 1), list(LAST_STAGES), LAST_PATH
    if stage is None and why and why.startswith(DETACHED):
        # The build may still be running in its own unit: keep the in-flight mark (job id inside) so the NEXT pass adopts
        # a finished survivor, and write no could_not_build label and do not mark the firing handled.
        return done("build_detached", fired=chosen["key"], reason=why)
    try:
        (d / INFLIGHT).unlink()
    except OSError:
        pass
    if stage is None:
        label("could_not_build", packet_id=None, reason=why, build_wall_s=rec["build_wall_s"], stages=rec["stages"])
        return done("could_not_build", fired=chosen["key"], reason=why)
    return land(stage)


# --------------------------------------------------------------------------- desk AREAS (DESK-EXPANSION-BUILD)

#: Q5 (operator 2026-12-02): "Up to about 25 desk wakes a day across all areas" + "This limit shouldn't cap event-induced desk
#: wakes, just a measuring stick". Reported on the area receipt beside the day's count, never enforced.
WAKES_PER_DAY_MEASURING_STICK = 25


def area_receipt_path() -> Path:
    return ROOT / "runtime_logs" / "desk_area_trigger_receipt.json"


def load_areas(path: Path = AREAS_CONFIG) -> Dict[str, Dict[str, Any]]:
    import yaml
    doc = yaml.safe_load(path.read_text()) or {}
    areas = doc.get("areas") or {}
    return {str(k): (v if isinstance(v, dict) else {}) for k, v in areas.items()}


def _calendar_events() -> List[dict]:
    from src.news.news_events import load_calendar
    return list(load_calendar().get("events") or [])


def area_firings(cfg: Dict[str, Any], now: datetime, bars: Dict[str, Any], bars_fn: Callable[..., Dict[str, Any]], *,
                 hourly: Optional[dict] = None, events_fn: Callable[[], List[dict]] = _calendar_events,
                 briefs_fn: Callable[[], List[dict]] = load_briefs) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The area-level detectors of one area: schedule, calendar_class, brief_condition. (firings, unread)."""
    area, det = str(cfg["area"]), (cfg.get("detectors") or {})
    out: List[Dict[str, Any]] = []
    unread: List[str] = []
    if "schedule" in det or "calendar_class" in det:
        try:
            events = events_fn()
        except Exception as exc:  # noqa: BLE001
            events, _ = [], unread.append(f"economic_calendar: {type(exc).__name__}")
        out += detect_schedule(area, cfg, now, events) + detect_calendar_class(area, cfg, now, events)
    if "brief_condition" in det:
        try:
            briefs = briefs_fn()
        except Exception as exc:  # noqa: BLE001
            return out, unread + [f"macro_briefs: {type(exc).__name__}"]
        tf = str(cfg.get("timeframe", "1h"))
        max_age = timedelta(days=float((det.get("brief_condition") or {}).get("max_brief_age_days", 10)))
        syms = sorted({str(((t or {}).get("proposal") or {}).get("symbol")) for b in briefs
                       if (_parse(b.get("info_cutoff_at")) or now - max_age - timedelta(1)) >= now - max_age
                       for t in b.get("trades") or [] if ((t or {}).get("proposal") or {}).get("symbol")})
        daily = bars_fn(syms, "1d", 30) if syms else {}
        intra = bars_fn(syms, tf, int(cfg.get("candles", 120))) if syms else {}
        book = open_symbols_of(hourly)
        f, u = detect_brief_conditions(area, cfg, now, briefs, daily, intra, tf, book,
                                       open_positions=open_desk_positions_of(hourly))
        if book is None:
            u.append("hourly_packet system_book (open positions)")
        out += f
        unread += u
    return out, unread


def run_areas(*, areas: Optional[Dict[str, Dict[str, Any]]] = None,
              now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
              logs: Optional[Path] = None, receipt: Optional[Path] = None,
              events_fn: Callable[[], List[dict]] = _calendar_events,
              briefs_fn: Callable[[], List[dict]] = load_briefs, **run_kw: Any) -> Dict[str, Any]:
    """Every enabled desk AREA in ``config/desk_areas.yaml``, one after another in the trigger thread (one build at a
    time, the existing invariant): each is a ``run_once`` with the area's cfg, its own state dir
    ``runtime_logs/desk/areas/<area>/`` and the shared label log. Writes ``runtime_logs/desk_area_trigger_receipt.json``
    (``/api/diag/log_file?name=desk_area_trigger_receipt``): each area's state and the day's wake count across the areas
    and the crypto triggers, beside the Q5 measuring stick (25/day; NOT a cap). No area config -> state ``no_areas``."""
    now = now_fn()
    root = logs or log_dir()
    out: Dict[str, Any] = {"computed_at": now.isoformat(), "watcher": "vm", "areas": {},
                           "measuring_stick_wakes_per_day": WAKES_PER_DAY_MEASURING_STICK}
    try:
        areas = areas if areas is not None else load_areas()
    except Exception as exc:  # noqa: BLE001
        out.update(state="could_not_look", reason=f"config/desk_areas.yaml unreadable: {type(exc).__name__}")
        ltr_post.write_receipt(out, receipt or area_receipt_path())
        return out
    total = 0
    for name, acfg in areas.items():
        if acfg.get("enabled") is False:
            out["areas"][name] = {"state": "disabled"}
            continue
        cfg = dict(acfg, area=name)
        d = root / "areas" / name
        try:
            r = run_once(cfg=cfg, now_fn=now_fn, logs=d, receipt=d / "receipt.json",
                         labels=root / "trigger_labels.jsonl",
                         extra_fn=lambda c, n, b, bf, hourly=None: area_firings(c, n, b, bf, hourly=hourly, events_fn=events_fn,
                                                                                 briefs_fn=briefs_fn),
                         **run_kw)
        except Exception as exc:  # noqa: BLE001 -- one area never stops the next
            logger.warning("desk-area-trigger: area %s failed", name, exc_info=True)
            r = {"state": "could_not_look", "reason": f"exception: {type(exc).__name__}"}
        out["areas"][name] = {k: r.get(k) for k in ("state", "fired", "packet_id", "reason", "firings", "unread",
                                                     "limited", "held_market_closed", "cost") if r.get(k) is not None}
        total += int(((r.get("cost") or {}).get("wakes_today")) or 0)
    # DESK-AREA-BUILD-INTERRUPTED-ALERT: ONE flag when an area's builds keep failing; the area keeps building (report only).
    try:
        from src.runtime import desk_build_alert
        out["build_failure_alert"] = desk_build_alert.check_areas(
            [n for n, a in areas.items() if a.get("enabled") is not False], root / "trigger_labels.jsonl", root / "areas")
    except Exception as exc:  # noqa: BLE001  # allow-silent: an alert pass never breaks the trigger loop
        logger.warning("desk-area-trigger: build-failure alert pass failed (%s)", type(exc).__name__)
    crypto = _read_json(receipt_path()) or {}
    out["wakes_today"] = {"areas": total, "crypto_triggers": (crypto.get("cost") or {}).get("wakes_today")}
    out["state"] = "ok" if areas else "no_areas"
    ltr_post.write_receipt(out, receipt or area_receipt_path())
    return out


#: A survivor's packet is adopted only while its bar is still current: at most this many bars after the bar closed.
ADOPT_MAX_BARS = 3
#: A detached build's unit lives at most its RuntimeMaxSec (2 stages x BUILD_TIMEOUT_S + slack); past that with no result
#: it is gone, and the pass is labelled `interrupted`.
DETACHED_WAIT_S = 2 * dpw.BUILD_TIMEOUT_S + 60


def _adoptable(mark: Dict[str, Any], surv: Optional[Dict[str, Any]], now: datetime, cfg: Dict[str, Any],
               seen: List[str]) -> Optional[Path]:
    """The survivor's stage dir when its build FINISHED (state ok), is COMPLETE (pointer + the packet it names),
    is for a bar not yet handled and still current. None otherwise (then it is labelled `interrupted`)."""
    try:
        if not mark.get("job") or not surv or surv.get("state") != "ok":
            return None
        fired = mark.get("fired") or {}
        if fired.get("key") in seen:
            return None
        bar_start = _parse(str(fired.get("bar", "")).replace("Z", "+00:00"))
        tf_s = TF_S.get(str(cfg.get("timeframe", "5m")))
        if bar_start is None or tf_s is None or now > bar_start + timedelta(seconds=tf_s * (1 + ADOPT_MAX_BARS)):
            return None
        stage = _jobs_dir() / str(mark["job"]) / "stage"
        ptr = json.loads((stage / TRIGGER_POINTER).read_text())
        if not (stage / str(ptr["path"])).is_file() or not ptr.get("packet_id") or not ptr.get("packet_sha"):
            return None
        return stage
    except Exception:  # noqa: BLE001 -- anything unreadable is "not adoptable", and gets the interrupted label
        return None


def _reconcile_inflight(d: Path, labels_path: Path, now: datetime, cfg: Optional[Dict[str, Any]] = None,
                        seen: Optional[List[str]] = None) -> Optional[Tuple]:
    """A pass that started a build and did not reach its label was cut off, or its build is DETACHED (running in its own
    unit). Returns ("adopt", fired, stage, job) when the survivor FINISHED a complete packet for a still-current bar, so
    the caller commits + posts it (DESK-BUILD-SURVIVOR-ADOPT); ("pending", job, age_s) when the unit has not finished yet
    and is still within its own lifetime (the mark STAYS; the caller starts no second build); None otherwise, after
    labelling the pass `interrupted` once, with the survivor's result when there is one."""
    p = d / INFLIGHT
    mark = _read_json(p)
    if not mark:
        return None
    started = _parse(mark.get("started_at"))
    age = (now - started).total_seconds() if started else None
    surv = _read_json(_jobs_dir() / str(mark["job"]) / "result.json") if mark.get("job") else None
    if mark.get("job") and surv is None and age is not None and age < DETACHED_WAIT_S:
        return ("pending", str(mark["job"]), round(age, 1))  # not finished, not yet past its RuntimeMaxSec: leave the mark
    try:
        p.unlink()
    except OSError:
        pass
    stage = _adoptable(mark, surv, now, cfg or {}, list(seen or []))
    if stage is not None:
        return ("adopt", mark["fired"], stage, str(mark["job"]))
    why = ("build outlived the trader and finished (" + str(surv.get("state")) + "), but its packet could not be adopted "
           "(unfinished, incomplete, already handled, or its bar is no longer current)"
           if surv else "build never finished: process ended mid-build (restart/kill), or its unit passed its lifetime")
    _append(labels_path, {"at": mark.get("started_at"), "fired": mark.get("fired"), "disposition": "interrupted",
                          "packet_id": None, "reason": why, "survivor": surv,
                          "noticed_at": now.isoformat(),
                          "after_s": round(age, 1) if age is not None else None})
    return None


def _write_state(p: Path, state: Dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, default=str) + "\n")
    os.replace(tmp, p)


def _run_locked() -> None:
    try:
        try:
            run_once()
        except Exception:  # noqa: BLE001 -- contained: never reaches the tick loop
            logger.warning("desk-event-trigger: pass failed", exc_info=True)
            ltr_post.write_receipt({"computed_at": datetime.now(timezone.utc).isoformat(), "watcher": "vm",
                                    "state": "could_not_look", "reason": "exception (see bot log)"}, receipt_path())
        try:  # the desk AREAS, after the crypto pass, in this same thread: one build at a time
            run_areas()
        except Exception:  # noqa: BLE001
            logger.warning("desk-area-trigger: pass failed", exc_info=True)
            ltr_post.write_receipt({"computed_at": datetime.now(timezone.utc).isoformat(), "watcher": "vm",
                                    "state": "could_not_look", "reason": "exception (see bot log)"}, area_receipt_path())
    finally:
        _LOCK.release()


def kick(force: bool = False) -> bool:
    """Start one background pass if due. Never blocks, never raises."""
    global _last_kick
    try:
        if not (force or ltr_post._is_live_trader()):
            return False
        t = time.monotonic()
        if t - _last_kick < MIN_INTERVAL_S or not _LOCK.acquire(blocking=False):
            return False
        _last_kick = t
        try:
            threading.Thread(target=_run_locked, name="desk-event-trigger", daemon=True).start()
        except Exception:  # noqa: BLE001
            _LOCK.release()
            return False
        return True
    except Exception:  # noqa: BLE001
        return False
