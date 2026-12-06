#!/usr/bin/env python3
# wiring: manual-only - run by hand by a live-review reviewer (skill live-trade-review § 1b); `--bundle` is also invoked by path from scripts/ops/live_review_wake.py::build_bundle (the ltr-wake poller and the VM poster, LTR C2).
"""Decision-packet generator for the live trade review (LTR-11-PACKET).

    python3 scripts/ops/live_review_packet.py pkg-b1e4fdf9b9d049a3          # one package
    python3 scripts/ops/live_review_packet.py --all-open                    # every open package
    python3 scripts/ops/live_review_packet.py --all-open --write            # + commit-ready files

WHY. Operator, 2026-10-25: the repo builds the context for every live-trade decision and Claude
spends its usage only on judgment. Claude and the ML models must see the SAME packet, so each
decision is joinable (``packet_sha``) to exactly what was seen. Contract:
``.claude/skills/live-trade-review/SKILL.md`` § 1b. The first nine packets were assembled by hand
(``comms/live_review/packets/``, ``assembled_by: hand``); roughly half of that lane's tokens went on
assembly. This is that assembly, as code.

PURE READS. Everything comes from the read-only diag relay (``scripts/ops/diag_fetch.sh``), the
public ``/api/bot/*`` reads, the repo's committed config and the committed Stage-0 evidence (via
``scripts/research/live_review_outcomes.py``). Nothing here writes to a venue, a DB or ``config/``.

SHAPE. ``collect()`` does all I/O and returns one ``Snapshot``; ``build_packet()`` is a pure function
of ``(package id, snapshot, now)``. Tests drive ``build_packet`` with fixtures reproducing the golden
packets' state.

COULD-NOT-LOOK != ZERO. A field the generator cannot reach is ``null`` and is named in
``missing_inputs`` with the reason. The gaps (2026-10-25) are listed on checklist row LTR-11-PACKET:
perp funding (no route), the live volatility bucket (edges live only in the VM model registry), and
the venue positions of prop accounts whose status carries no ``positions`` field.

``packet_sha`` is sha256 of the packet's canonical JSON (``sort_keys``, compact separators) --
exactly what ``scripts/ci/check_live_review_records.py::packet_problems`` recomputes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))  # `src.runtime.regime` (the live detector) must import when run as a script
PACKET_VERSION = 3  # v1 = the hand-built packets; v2 is a strict superset of their keys; v3 adds context_v3 (DESK-AM-REFOCUS)
GENERATOR = "scripts/ops/live_review_packet.py"
PUBLIC_BASE = "https://ict-bot.duckdns.org"
PACKETS_DIR = REPO / "comms" / "live_review" / "packets"
TABLES_DIR = REPO / "comms" / "live_review" / "tables"
#: full-history per-leg corpora (build: scripts/research/build_ltr_corpus.py); ``--corpus auto`` prefers them
LTR_CORPUS_DIR = "comms/strategy_evidence/ltr_corpus"
REVIEWS = REPO / "comms" / "live_review" / "reviews.jsonl"
PRICE_TOL = 5e-4  # relative: a venue trigger is rounded to the tick; 0.05% separates a tick from a real move
CLASS_ORDER = {"real_money": 0, "prop": 1, "paper": 2}
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}
_LEG_TF_RE = re.compile(r"_(\d+[mhd])$")  # leg-name timeframe suffix, as live_review_due.timeframe_seconds


# ----------------------------------------------------------------------------- reads

def _diag(path: str) -> Any:
    out = subprocess.run([str(REPO / "scripts/ops/diag_fetch.sh"), path], capture_output=True, text=True, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"diag {path}: exit {out.returncode} ({out.stderr.strip()[-200:]})")
    # diag_fetch.sh appends a "diag_fetch: served by ..." trailer after the JSON document
    doc, _ = json.JSONDecoder().raw_decode(out.stdout.lstrip())
    return doc


def _public(path: str) -> Any:
    base = os.environ.get("LIVE_REVIEW_PUBLIC_BASE", PUBLIC_BASE)
    with urllib.request.urlopen(f"{base}/{path}", timeout=60) as r:  # noqa: S310 (fixed https base)
        return json.loads(r.read().decode())


@dataclass
class Snapshot:
    """Every raw read, with the time it was taken. ``errors`` records reads that failed (never silently)."""
    reads: Dict[str, Any] = field(default_factory=dict)
    read_at: Dict[str, str] = field(default_factory=dict)
    errors: Dict[str, str] = field(default_factory=dict)
    candles: Dict[str, Any] = field(default_factory=dict)  # "SYM|tf" -> candles read or None
    trades: List[dict] = field(default_factory=list)
    packages: Dict[str, dict] = field(default_factory=dict)
    timings: Dict[str, float] = field(default_factory=dict)  # read name -> wall seconds (LTR-PACKET-BUILD-TIMEOUT)

    def get(self, name: str) -> Any:
        return self.reads.get(name)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


#: order_packages pages (x150 rows) to search for a wanted package; ~2026-08 at today's rate. Paging stops early.
PKG_MAX_PAGES = 30


def collect(wanted: Optional[List[str]] = None, *, max_pages: int = 3, diag: Callable[[str], Any] = _diag,
            public: Callable[[str], Any] = _public) -> Snapshot:
    """All I/O. ``wanted`` = package ids to locate in the paged journal reads (None = the open set).

    Paging stops as soon as every wanted package has been found: the costliest step by hand was paging
    ``journal?table=trades`` to offset 2000 to find August opens. The open set itself needs no paging
    (telemetry + positions + prop tickets); paging is only to fetch an open package's sl/tp/meta/trade rows.
    """
    s = Snapshot()
    s.reads["generator"] = generator_state()

    # LTR-PACKET-BUILD-TIMEOUT (2026-11-25): these ~15 reads are independent and I/O bound (each 1-10 s at the 4h
    # bar-close burst, ~48 s sequential), so they run concurrently, each timed. The names still in flight are
    # written to $LTR_STAGE_FILE (set by the wake's build_bundle) so a killed build names the stage it died in.
    pending: set = set()
    lock = threading.Lock()

    def stage() -> None:
        path = os.environ.get("LTR_STAGE_FILE")
        if path:
            try:
                Path(path).write_text(json.dumps(sorted(pending)))
            except OSError:
                pass

    def read(name: str, fn: Callable[[str], Any], path: str) -> None:
        with lock:
            pending.add(name)
            stage()
        t0 = time.monotonic()
        try:
            s.reads[name] = fn(path)
            s.read_at[name] = _now_iso()
        except Exception as exc:  # allow-silent: recorded in errors and surfaced as could_not_look
            s.errors[name] = str(exc)[:200]
        finally:
            s.timings[name] = round(time.monotonic() - t0, 2)
            with lock:
                pending.discard(name)
                stage()

    jobs: List[Tuple[str, Callable[[str], Any], str]] = [
        ("telemetry", diag, "position_telemetry?limit=300"),
        ("positions", public, "api/bot/positions"),
        ("prop_tickets", public, "api/bot/prop/tickets"),
        ("bybit_orders", diag, "bybit_open_orders"),
        ("alpaca_orders", diag, "alpaca_open_orders"),
        ("ib_orders", diag, "ib_open_orders"),
        ("news", public, "api/bot/news/recent?limit=60"),
        ("perf_recent", public, "api/bot/performance/recent?n=200"),  # context_v3.live_vs_backtest
    ] + [(f"prop_status:{acct}", public, f"api/bot/prop/status?account_id={acct}")
         for acct in ("breakout_2", "tradeify_1", "velotrade_1")]
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        list(ex.map(lambda j: read(*j), jobs))

    open_ids = set(wanted or open_package_ids(s))
    # order_packages: newest first BY ID, so an older open sits deeper. Paged until every wanted package is found or
    # history runs out, on its OWN cap (PKG_MAX_PAGES), not the trades' max_pages: the shared 3 x 150 cap stopped at
    # 450 rows, and the bybit_2 ADA package pkg-897d89b7edf34aa3 (open ~4 days) sat at row 484 on 2026-11-19, so its
    # meta (timeframe, atr, atr_stop_mult) was never read and the packet could not price a REAL-MONEY trade.
    for page in range(max(max_pages, PKG_MAX_PAGES)):
        try:
            rows = diag(f"journal?table=order_packages&limit=150&offset={page * 150}")
        except Exception as exc:  # allow-silent: recorded
            s.errors[f"order_packages@{page}"] = str(exc)[:200]
            break
        s.read_at[f"order_packages@{page}"] = _now_iso()
        for r in rows:
            s.packages[r["order_package_id"]] = r
        if open_ids <= set(s.packages) or len(rows) < 150:
            break
    for page in range(max_pages):
        try:
            rows = diag(f"journal?table=trades&limit=1000&offset={page * 1000}")
        except Exception as exc:  # allow-silent: recorded
            s.errors[f"trades@{page}"] = str(exc)[:200]
            break
        s.read_at[f"trades@{page}"] = _now_iso()
        s.trades.extend(rows)
        have = {t.get("order_package_id") for t in s.trades}
        if open_ids <= have or len(rows) < 1000:
            break
    _read_consumed_bybit_legs(s, open_ids, diag)
    return s


def _bybit_history_key(account: str, symbol: str) -> str:
    return f"bybit_history:{account}:{symbol}"


def _read_consumed_bybit_legs(s: Snapshot, open_ids: set, diag: Callable[[str], Any]) -> None:
    """Read the venue order history for every Bybit (account, symbol) where a wanted package's OWN leg id is not
    resting (LTR-MECH-PROP-MIRROR-BRACKET, 2026-11-05).

    A package whose own SL/TP leg ids are missing from the open-orders read is either a bracket that FIRED (the
    package closed at the venue and the journal close lags the read by seconds) or one that was CANCELLED while the
    position stayed open. Those are opposite findings; the open-orders read alone cannot tell them apart, so
    LR-20261105T1228Z-pkg-3245fc73e2f64536 called a stop that had filled 24 s before the read a lost bracket.
    One history read per (account, symbol), only when needed."""
    doc = s.get("bybit_orders") or {}
    resting: Dict[str, set] = {}
    for a in doc.get("accounts", []):
        resting[a.get("account_id")] = {str(o.get("order_id")) for o in (a.get("result") or {}).get("orders", [])
                                        if o.get("order_id")}
    windows: Dict[Tuple[str, str], int] = {}
    for t in s.trades:
        aid, sym = t.get("account_id"), t.get("symbol")
        if t.get("order_package_id") not in open_ids or aid not in resting or not sym:
            continue
        ids = [str(i) for i in (t.get("sl_order_id"), t.get("tp_order_id")) if i]
        if not ids or all(i in resting[aid] for i in ids):
            continue
        try:
            start = datetime.fromisoformat(str(t.get("created_at") or t.get("timestamp")).replace("Z", "+00:00"))
            start_ms = int(start.timestamp() * 1000) - 60_000
        except ValueError:
            start_ms = int((datetime.now(timezone.utc) - timedelta(days=7)).timestamp() * 1000)
        k = (aid, sym)
        windows[k] = min(windows.get(k, start_ms), start_ms)
    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000) + 60_000
    for (aid, sym), start_ms in windows.items():
        name = _bybit_history_key(aid, sym)
        try:
            s.reads[name] = diag(f"bybit_raw_order_history?account_id={aid}&symbol={sym}"
                                 f"&start_ms={start_ms}&end_ms={end_ms}")
            s.read_at[name] = _now_iso()
        except Exception as exc:  # allow-silent: recorded in errors; the mechanics evidence says it was not read
            s.errors[name] = str(exc)[:200]


def _own_leg_fates(s: Snapshot, account: str, symbol: str, leg_ids: Dict[str, Optional[str]]) -> Optional[Dict[str, dict]]:
    """``{"sl"|"tp": {order_id, status, cancel_type, avg_price, updated}}`` for this package's own Bybit legs from
    the venue order history, or None when the history was not read. A leg absent from the history is omitted."""
    doc = s.get(_bybit_history_key(account, symbol))
    if not isinstance(doc, dict) or doc.get("read_state") != "order_history_read":
        return None
    recs = {str(r.get("order_id")): r for r in ((doc.get("result") or {}).get("records") or [])}
    out: Dict[str, dict] = {}
    for kind, oid in leg_ids.items():
        r = recs.get(str(oid)) if oid else None
        if r is None:
            continue
        upd = r.get("updated_time")
        try:
            when = datetime.fromtimestamp(int(upd) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError):
            when = None
        out[kind] = {"order_id": str(oid), "status": r.get("order_status"), "cancel_type": r.get("cancel_type"),
                     "avg_price": _f(r.get("avg_price")), "trigger_price": _f(r.get("trigger_price")), "at": when}
    return out


def generator_state() -> dict:
    """Is THIS generator the one on ``origin/main``? (LTR-PACKET-FIXES C, 2026-11-01.)

    The 14:32Z lane built v2 packets (no context_v3, symbol-matched IB orders) because it ran the generator from a
    checkout of the ``live-review/rows`` data branch, whose ``scripts/`` froze at 2026-10-25. A packet now says
    which generator built it: ``current`` / ``stale_vs_origin_main`` / ``could_not_look`` (never a gate)."""
    here = Path(__file__).resolve()
    try:
        rel = here.relative_to(REPO).as_posix()
        main_txt = subprocess.run(["git", "-C", str(REPO), "show", f"origin/main:{rel}"], capture_output=True,
                                  text=True, timeout=30)
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short=10", "HEAD"], capture_output=True,
                              text=True, timeout=30).stdout.strip() or None
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"state": "could_not_look", "reason": type(exc).__name__}
    if main_txt.returncode != 0:
        return {"state": "could_not_look", "head": head, "reason": "origin/main not readable in this checkout"}
    same = main_txt.stdout == here.read_text()
    return {"state": "current" if same else "stale_vs_origin_main", "head": head}


def open_package_ids(s: Snapshot) -> List[str]:
    """Union of every source that can say a package is open. A package in one source and not another is
    itself a finding (skill § 1), so the union is taken here and reconciled in ``_mechanics``."""
    ids: List[str] = []
    for r in (s.get("telemetry") or {}).get("rows", []):
        if r.get("lifecycle") == "open":
            ids.append(r["order_package_id"])
    for t in (s.get("prop_tickets") or {}).get("tickets", []):
        if t.get("status") == "filled":  # a filled ticket with no close is open at the prop venue
            ids.append(t["order_package_id"])
    for r in s.packages.values():
        if r.get("status") == "open":
            ids.append(r["order_package_id"])
    for t in s.trades:
        if t.get("status") == "open" and t.get("order_package_id"):
            ids.append(t["order_package_id"])
    return sorted(set(i for i in ids if i))


# ----------------------------------------------------------------------------- helpers

def _f(v: Any) -> Optional[float]:
    try:
        return None if v in (None, "", "None") else float(v)
    except (TypeError, ValueError):
        return None


def _json(v: Any) -> dict:
    if isinstance(v, dict):
        return v
    try:
        out = json.loads(v) if isinstance(v, str) else {}
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


def packet_sha(packet: dict) -> str:
    return hashlib.sha256(json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _accounts_cfg() -> Dict[str, dict]:
    from src.config.accounts_loader import load_accounts_dict
    return load_accounts_dict()


def _close(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(a - b) <= PRICE_TOL * max(abs(b), 1e-12)


# ----------------------------------------------------------------------------- venue reads

def _own_or_ambiguous(own: List[dict], cands: List[dict], siblings: int) -> Tuple[List[dict], bool]:
    """This package's own venue orders, or (``[]``, True) when they cannot be told apart from a sibling's.

    ``own`` = the orders provably this package's (its order ids / OCA group). With none, the symbol's orders
    stand in ONLY when no other open package holds the symbol on this account (the pre-id venues, e.g. legacy
    IB group names). LTR-PACKET-FIXES A (2026-11-01): ib_paper held two MGC packages and symbol-level,
    last-order-wins matching read pkg-d76f's STP/LMT as pkg-011a's and filed a false mismatch."""
    if own:
        return own, False
    if siblings <= 0:
        return cands, False
    return [], bool(cands)


def _venue_exit_prices(s: Snapshot, account: str, exchange: str, symbol: str, direction: str,
                       sl_order_id: Optional[str] = None, tp_order_id: Optional[str] = None, *,
                       trade_id: Any = None, broker_order_id: Optional[str] = None, qty: Optional[float] = None,
                       siblings: int = 0) -> dict:
    """Resting SL/TP and position presence for ONE PACKAGE's leg on one account, or could-not-look.

    Orders are matched to the package by its own identifiers, never by symbol alone, because one account can
    hold several packages on one symbol:

    * bybit -- the trade's ``sl_order_id`` / ``tp_order_id`` (``position_model: slices`` accounts hold one
      qty-scoped Partial leg per package; PI-20261031-TD4QC5GP-0004);
    * interactive_brokers -- the keyed OCA group ``oca-protect-t<trade id>`` (``IBClient.place_protective``;
      the journal carries no IB sl/tp order ids);
    * alpaca -- the order or its ``parent_id`` equal to the trade's ``broker_order_id`` / sl / tp ids (a bracket
      stop leg's parent is the entry), else the one exit-side leg whose qty equals the trade's
      (``alpaca_amend.read_trade_legs`` scopes the same way).

    ``siblings`` = other open packages on this account + symbol. With siblings and no id match the level is
    ``None`` and ``ambiguous`` is set: a mismatch is never asserted from a leg that is not this package's."""
    exit_side = "buy" if direction == "short" else "sell"
    src = {"bybit": "bybit_orders", "alpaca": "alpaca_orders", "interactive_brokers": "ib_orders"}.get(exchange)
    if src is None:
        return {"state": "could_not_look", "why": f"no venue read for exchange {exchange}"}
    doc = s.get(src)
    if doc is None:
        return {"state": "could_not_look", "why": f"{src} read failed: {s.errors.get(src, 'not read')}"}
    acct = next((a for a in doc.get("accounts", []) if a.get("account_id") == account), None)
    if acct is None or acct.get("read_state") not in ("orders_read",):
        return {"state": "could_not_look", "why": f"{account} {src} read_state={acct and acct.get('read_state')}"}
    sl = tp = None
    pos = None
    amb_sl = amb_tp = False
    match = "symbol"
    levels: Dict[str, Optional[List[float]]] = {"sl": None, "tp": None}
    if exchange == "bybit":
        res = acct.get("result") or {}
        pos = next((p for p in res.get("positions", []) if p.get("symbol") == symbol and (p.get("size") or 0) > 0), None)
        sl_legs, tp_legs = [], []
        for o in res.get("orders", []):
            if o.get("symbol") != symbol:
                continue
            # a leg on the OTHER book of a hedge symbol (its side is this package's entry side) is not this
            # package's protection; legs with no side keep the pre-2026-11-04 behaviour (counted)
            if o.get("side") and str(o.get("side")).lower() != exit_side:
                continue
            kind = str(o.get("stop_order_type") or "")
            if "StopLoss" in kind:
                sl_legs.append(o)
            elif "TakeProfit" in kind:
                tp_legs.append(o)

        def _pick(legs, oid):
            hit = [o for o in legs if oid and o.get("order_id") == oid]
            if hit:
                return _f(hit[0].get("trigger_price")), False
            if len(legs) == 1 and not oid and siblings <= 0:
                return _f(legs[0].get("trigger_price")), False
            if not legs:
                return None, False
            # legs exist but none is provably this package's (id unknown or not resting): do not guess
            return None, True
        sl, amb_sl = _pick(sl_legs, sl_order_id)
        tp, amb_tp = _pick(tp_legs, tp_order_id)
        # SHARED-BRACKET-FIX (2026-11-04): every resting leg LEVEL on this book, so the mechanics check can
        # compare the package's levels when no leg is provably this package's (the 02:44Z packet read "match"
        # while comparing none).
        levels = {"sl": [x for x in (_f(o.get("trigger_price")) for o in sl_legs) if x is not None],
                  "tp": [x for x in (_f(o.get("trigger_price")) for o in tp_legs) if x is not None]}
        match = "order_id" if (sl_order_id or tp_order_id) else "symbol"
        if not sl_legs and sl is None and pos and siblings <= 0:
            sl = _f(pos.get("stop_loss"))
        if not tp_legs and tp is None and pos and siblings <= 0:
            tp = _f(pos.get("take_profit"))
        pos_present = pos is not None
    elif exchange == "alpaca":
        res = acct.get("result") or {}
        pos = next((p for p in res.get("positions", []) if p.get("symbol") == symbol), None)
        cands = [o for o in res.get("orders", []) if o.get("symbol") == symbol
                 and (str(o.get("side")) == exit_side or o.get("order_class") == "bracket")]
        ids = {str(i) for i in (broker_order_id, sl_order_id, tp_order_id) if i}
        own = [o for o in cands if ids and (str(o.get("order_id")) in ids or str(o.get("parent_id")) in ids)]
        # an OCO / bracket pair: the sibling leg of an own leg (one shares the other's id as parent) is own too
        own_ids = {str(o.get("order_id")) for o in own} | {str(o.get("parent_id")) for o in own if o.get("parent_id")}
        own += [o for o in cands if o not in own and (str(o.get("parent_id")) in own_ids or str(o.get("order_id")) in own_ids)]
        stops = [o for o in cands if _f(o.get("stop_price")) is not None and o.get("order_type") in ("stop", "stop_limit")]
        lims = [o for o in cands if o.get("order_type") == "limit" and _f(o.get("limit_price")) is not None]

        def _leg(legs):
            mine = [o for o in legs if o in own]
            if mine:
                return mine[-1], False, "order_id"
            if qty:
                q = [o for o in legs if _f(o.get("qty")) is not None and abs(_f(o.get("qty")) - float(qty)) < 1e-9]
                if len(q) == 1:
                    return q[0], False, "qty"
            got, amb = _own_or_ambiguous([], legs, siblings)
            return (got[-1] if got else None), amb, "symbol"
        so, amb_sl, m1 = _leg(stops)
        to, amb_tp, m2 = _leg(lims)
        sl = _f(so["stop_price"]) if so else None
        tp = _f(to["limit_price"]) if to else None
        match = m1 if m1 == m2 else f"sl:{m1},tp:{m2}"
        pos_present = pos is not None or sl is not None or tp is not None
    else:  # interactive_brokers
        cands = [o for o in acct.get("orders") or []
                 if o.get("symbol") == symbol and str(o.get("action", "")).lower() == exit_side]
        group = f"oca-protect-t{trade_id}" if trade_id not in (None, "") else None
        own = [o for o in cands if group and o.get("oca_group") == group]
        legs, amb = _own_or_ambiguous(own, cands, siblings)
        if not own and legs and len({o.get("oca_group") for o in legs if o.get("oca_group")}) > 1:
            legs, amb = [], True  # several protective groups and none is this trade's keyed group: do not guess
        match = "oca_group" if own else "symbol"
        stp = [o for o in legs if o.get("order_type") == "STP"]
        lmt = [o for o in legs if o.get("order_type") == "LMT"]
        sl = _f(stp[0].get("aux_price")) if len(stp) == 1 else None
        tp = _f(lmt[0].get("lmt_price")) if len(lmt) == 1 else None
        amb_sl = amb or len(stp) > 1
        amb_tp = amb or len(lmt) > 1
        pos_present = sl is not None or tp is not None or bool(cands)
    return {"state": "read", "position": pos_present, "sl": sl, "tp": tp, "src": src,
            "ambiguous": bool(amb_sl or amb_tp), "matched_by": match,
            "sl_levels": levels["sl"], "tp_levels": levels["tp"]}


# ----------------------------------------------------------------------------- candles: ATR and regime

def _closed_bars(candles: List[dict], tf: str, now: datetime) -> List[dict]:
    sec = TF_SECONDS.get(tf)
    if not candles or sec is None:
        return []
    cut = now.timestamp()
    return [c for c in candles if c["time"] + sec <= cut]  # drop the forming bar


def atr_sma(bars: List[dict], period: int) -> Optional[float]:
    """Mean true range of the last ``period`` closed bars (the strategies' ATR: SMA of TR)."""
    if len(bars) < period + 1:
        return None
    trs = []
    for prev, c in zip(bars[-period - 1:-1], bars[-period:]):
        trs.append(max(c["high"] - c["low"], abs(c["high"] - prev["close"]), abs(c["low"] - prev["close"])))
    return sum(trs) / period


def trend_now(bars: List[dict]) -> Tuple[Optional[str], Optional[float]]:
    """ADX-14 trend label, via the SAME functions the live detector uses (src.runtime.regime.detector)."""
    try:
        import pandas as pd

        from src.runtime.regime.detector import detect_regime
    except Exception:  # allow-silent: reported as a missing input by the caller
        return None, None
    if len(bars) < 30:
        return None, None
    r = detect_regime(pd.DataFrame(bars))
    return (r["regime"] if r["regime"] != "unknown" else None), r.get("adx")


# ----------------------------------------------------------------------------- context_v3 (DESK-AM-REFOCUS)
#
# The discretionary context a trader manages a position with (docs/research/desk-am-refocus-diagnosis-2026-10-30.md
# section 1.2: the v2 packet carried no candles, no higher timeframe and no book, so the reviewer could only restate the
# priced table). Pure functions of reads already taken; a block it cannot fill is null with a missing_inputs entry.

HTF_OF = {"5m": "1h", "15m": "1h", "30m": "4h", "1h": "4h", "2h": "1d", "4h": "1d", "1d": "1w"}  # 1w: built from 1d bars (the candles route has no 1w)
CHART_BARS = 16   # leg-timeframe bars shown (16h of 1h, ~5 days of 4h); swings + since_entry cover further back
HTF_BARS = 8
#: LTF-CHART (operator 2026-12-05 ~13:45Z, verbatim: "maybe the LTR needs to also see smaller time frame charts, even if the strategy that it's
#: looking at is on bigger bars. Like if we're looking at a 4-hour bar strategy, then let's also give it the 1-hour bar so it can use that as
#: context."): the next-smaller timeframe the candles route serves. 5m has none (no 1m on the route): named missing, never silent.
LTF_OF = {"15m": "5m", "30m": "5m", "1h": "15m", "2h": "30m", "4h": "1h", "1d": "4h"}
LTF_BARS = 24   # lower-timeframe closed bars shown (24h of 1h under a 4h leg)
SWING_LOOKBACK = 60
SWING_K = 2       # a pivot is the extreme of the K bars either side


def _sig(v: Any, n: int = 6) -> Optional[float]:
    f = _f(v)
    return None if f is None else float(f"{f:.{n}g}")


def _candles(s: "Snapshot", symbol: str, tf: str, limit: int = 200) -> Any:
    key = f"{symbol}|{tf}"
    if key not in s.candles:
        try:
            s.candles[key] = _public(f"api/bot/candles?symbol={symbol}&interval={tf}&limit={limit}")
        except Exception as exc:  # allow-silent: becomes a missing input
            s.candles[key] = {"candles": [], "error": str(exc)[:120]}
    return s.candles[key]


def weekly(daily: List[dict]) -> List[dict]:
    """ISO-week bars from closed daily bars; the current, unfinished week is dropped."""
    weeks: Dict[Tuple[int, int], List[dict]] = {}
    for c in daily:
        weeks.setdefault(datetime.fromtimestamp(c["time"], timezone.utc).isocalendar()[:2], []).append(c)
    keys = sorted(weeks)[:-1]
    return [{"time": weeks[k][0]["time"], "open": weeks[k][0]["open"], "high": max(c["high"] for c in weeks[k]),
             "low": min(c["low"] for c in weeks[k]), "close": weeks[k][-1]["close"]} for k in keys]


def swings(bars: List[dict], k: int = SWING_K, lookback: int = SWING_LOOKBACK) -> Dict[str, List[dict]]:
    """Pivot highs / lows over the last ``lookback`` closed bars, newest first (bars_ago 0 = the last closed bar)."""
    w = bars[-lookback:]
    highs, lows = [], []
    for i in range(k, len(w) - k):
        hi, lo = w[i]["high"], w[i]["low"]
        if all(hi >= w[j]["high"] for j in range(i - k, i + k + 1)):
            highs.append({"px": _sig(hi), "bars_ago": len(w) - 1 - i})
        if all(lo <= w[j]["low"] for j in range(i - k, i + k + 1)):
            lows.append({"px": _sig(lo), "bars_ago": len(w) - 1 - i})
    return {"highs": highs[::-1][:3], "lows": lows[::-1][:3]}


def _with_dist(levels: List[dict], last: float, atr: Optional[float]) -> List[dict]:
    return [dict(x, dist_atr=None if not atr else round((x["px"] - last) / atr, 2)) for x in levels]


def chart_block(bars: List[dict], atr: Optional[float], n: int = CHART_BARS) -> Optional[dict]:
    if not bars:
        return None
    last = bars[-1]["close"]
    sw = swings(bars)
    return {"bars_ohlc": [[c["time"], _sig(c["open"]), _sig(c["high"]), _sig(c["low"]), _sig(c["close"])] for c in bars[-n:]],
            "bars_note": "[epoch_s, open, high, low, close], closed bars only, oldest first",
            "last_close": _sig(last), "atr": _sig(atr),
            "swings": {"highs": _with_dist(sw["highs"], last, atr), "lows": _with_dist(sw["lows"], last, atr)}}


def since_entry(bars: List[dict], opened_ts: Optional[float], atr: Optional[float]) -> Optional[dict]:
    if not bars or opened_ts is None:
        return None
    w = [c for c in bars if c["time"] >= opened_ts - 1]
    if not w:
        return None
    last = bars[-1]["close"]
    hi, lo = max(c["high"] for c in w), min(c["low"] for c in w)
    return {"bars": len(w), "high": _sig(hi), "low": _sig(lo),
            "high_dist_atr": None if not atr else round((hi - last) / atr, 2),
            "low_dist_atr": None if not atr else round((lo - last) / atr, 2)}


def _ts(v: Any) -> Optional[float]:
    """Epoch seconds of a journal timestamp ('2026-10-30 12:00:00', ISO with or without Z); naive reads as UTC."""
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _opened_ts(p: Optional[dict], trades: List[dict]) -> Optional[float]:
    cands = [(p or {}).get(k) for k in ("created_at", "opened_at")]
    cands += [t.get(k) for t in trades for k in ("entry_time", "opened_at", "created_at")]
    for v in cands:
        if v and _ts(v) is not None:
            return _ts(v)
    return None


def book_block(s: "Snapshot", pkg: str) -> List[dict]:
    """Every OTHER open package, either side: the book this trade sits in (the v2 field kept same-direction ids only)."""
    tel = {r.get("order_package_id"): r for r in (s.get("telemetry") or {}).get("rows", []) if r.get("lifecycle") == "open"}
    out = []
    for o in open_package_ids(s):
        if o == pkg:
            continue
        p = s.packages.get(o) or {}
        t = tel.get(o) or {}
        d = p.get("direction") or t.get("direction")
        out.append([p.get("symbol") or t.get("symbol"), d, p.get("strategy_name") or t.get("strategy"),
                    _sig(t.get("open_r"), 3)])
    return out


BOOK_NOTE = "[symbol, direction, leg, open_r (null = not measured)] per OTHER open package, either side"


EXIT_META_KEYS = ("atr", "atr_period", "atr_stop_mult", "trail_mult", "trail_atr_mult", "trail_activation_r", "tp_r",
                  "tp_intent", "max_hold_bars", "time_stop_bars", "breakeven_r", "timeframe")


def exit_plan_block(p: Optional[dict], meta: dict, entry: Optional[float], sl: Optional[float], tp: Optional[float]) -> dict:
    """What HOLD actually does: the strategy's own brackets and declared exit levers (copied, never inferred)."""
    eps = {k: v for k, v in _json((p or {}).get("exit_plan_state")).items()
           if k in ("stop", "targets", "trailing_stop", "final_trailing", "time_decay_minutes", "residual_qty")}
    # DESK-PACKET-DEFECTS-1204 (b): the journaled `stop` is the ENTRY stop (47700 on pkg-532c4f1006794ae0 while the live stop was
    # 49500), and a reader took it for the current one. It is relabelled `stop_at_entry`; `stop_now` is the live level.
    if "stop" in eps:
        eps["stop_at_entry"] = eps.pop("stop")
    return {"entry": _sig(entry), "sl_now": _sig(sl), "stop_now": _sig(sl), "tp_now": _sig(tp),
            "sl_initial": _sig(meta.get("sl_initial") or meta.get("initial_sl")),
            "declared": {k: meta[k] for k in EXIT_META_KEYS if k in meta},
            "exit_plan_state": eps or None,
            # exit_plan_state is journaled ONCE at entry (coordinator) and nothing updates it: after a BE ratchet,
            # trail or live-review tighten its stop is the ENTRY stop (ict_scalp_sol_5m pkg-1114b329: stop 90.3367 vs
            # package sl 89.2959, MECH-FOLLOWUPS-1105). sl_now / the account reads are the live levels.
            "exit_plan_state_note": "entry-time snapshot (its stop is stop_at_entry), not updated when the stop moves; the live stop is stop_now / sl_now"}


def live_vs_backtest_block(s: "Snapshot", leg: str) -> Optional[dict]:
    recent = s.get("perf_recent")
    if not recent:
        return None
    try:
        sys.path.insert(0, str(REPO / "scripts" / "research"))
        import live_vs_backtest as lvb
        rows = lvb.run(recent, [(None, leg)])
    except Exception as exc:  # allow-silent: becomes a missing input
        return {"read_state": "could_not_look", "reason": str(exc)[:160]}
    keep = ("book", "verdict", "closed", "r_trades", "live_r", "p5", "p50", "p95", "live_percentile",
            "backtest_n", "backtest_expectancy_r", "why")
    return {"read_state": "read", "rows": [{k: r.get(k) for k in keep if k in r} for r in rows]}


def context_v3(s: "Snapshot", pkg: str, view: dict, meta: dict, symbol: Optional[str],
               tf: Optional[str], bars: List[dict], atr_now: Optional[float], entry: Optional[float],
               sl: Optional[float], tp: Optional[float], leg: str, now: datetime,
               miss: Callable[[str, str], None]) -> dict:
    chart = chart_block(bars, atr_now)
    if chart is None:
        miss("context_v3.chart", "no closed candles on the leg timeframe (route unreachable or timeframe unrecorded)")
    else:
        chart["timeframe"] = tf
        chart["since_entry"] = since_entry(bars, _opened_ts(view["package"], view["trades"]), atr_now)
        if chart["since_entry"] is None:
            _ot = _opened_ts(view["package"], view["trades"])
            miss("context_v3.chart.since_entry", "package open time not in the journal reads" if _ot is None else
                 "no bar has opened since the fill yet: no in-trade excursion is measurable (REVIEWER-BRIEF step 0)")
    htf = None
    htf_tf = HTF_OF.get(tf or "")
    if chart is not None and htf_tf and symbol:
        if htf_tf == "1w":
            hb = weekly(bars)
        else:
            hb = _closed_bars((_candles(s, symbol, htf_tf, 120) or {}).get("candles") or [], htf_tf, now)
        if hb:
            h_atr = atr_sma(hb, 14)
            t_now, adx = trend_now(hb)
            hc = chart_block(hb, h_atr, HTF_BARS)
            htf = dict(hc, timeframe=htf_tf, trend_now=t_now, adx_now=_sig(adx, 4))
    if htf is None:
        miss("context_v3.htf", f"no closed candles on the higher timeframe {htf_tf!r}" if htf_tf else f"no higher timeframe mapped for {tf!r}")
    ltf = None
    ltf_tf = LTF_OF.get(tf or "")
    if chart is not None and ltf_tf and symbol:
        lb = _closed_bars((_candles(s, symbol, ltf_tf, 160) or {}).get("candles") or [], ltf_tf, now)
        if lb:
            l_atr = atr_sma(lb, 14)
            lc = chart_block(lb, l_atr, LTF_BARS)
            ltf = dict(lc, timeframe=ltf_tf, source="api/bot/candles", closed_only=True,
                       since_entry=since_entry(lb, _opened_ts(view["package"], view["trades"]), l_atr))
    if ltf is None:
        miss("context_v3.chart_ltf", f"no closed candles on the lower timeframe {ltf_tf!r}" if ltf_tf else f"no lower timeframe mapped for {tf!r}")
    lvb_ = live_vs_backtest_block(s, leg)
    if lvb_ is None:
        miss("context_v3.live_vs_backtest", "api/bot/performance/recent not read")
    return {"chart": chart, "htf": htf, "chart_ltf": ltf, "book": book_block(s, pkg), "book_note": BOOK_NOTE,
            "exit_plan": exit_plan_block(view["package"], meta, entry, sl, tp), "live_vs_backtest": lvb_}


# ----------------------------------------------------------------------------- the packet

def _package_view(s: Snapshot, pkg: str) -> dict:
    p = s.packages.get(pkg)
    trade_rows = [t for t in s.trades if t.get("order_package_id") == pkg]
    tel = [r for r in (s.get("telemetry") or {}).get("rows", []) if r.get("order_package_id") == pkg]
    # /api/bot/prop/tickets also returns SYNTHETIC rows (source "order_package", ticket_id and account_id null) for
    # packages that have no prop ticket: 8 of the 100 rows in the 2026-11-06 read. Counting one as a ticket made an
    # account entry keyed None with a blank exchange, graded "could not read" on every non-prop package
    # (pkg-f76bb92289d143e5: venue_read_unreachable 1/2; row LTR-PACKET-READ-REACH, MECH-FOLLOWUPS-1105).
    # The synthetic rows are told apart by their NULL ticket_id/account_id, never by ``source``: the route stamps
    # ``source: "order_package"`` on REAL tickets too (2026-11-15 read: 90 of 100 rows had a ticket_id AND an account_id
    # AND source order_package). Filtering on source dropped every real ticket, so every prop-only packet had no account
    # rows (mechanics could_not_look) and the prop open-R derivation (#26164) never ran (LR-20261115T0401Z, pkg-48c5cfab).
    own = [t for t in (s.get("prop_tickets") or {}).get("tickets", [])
           if t.get("order_package_id") == pkg and t.get("account_id") and t.get("ticket_id")]
    # LTR-PACKET-PROP-SUPPRESSED-LEGS (2026-11-25): a ticket the executor SUPPRESSED at entry (e.g.
    # opposite_direction_blocked) never opened, so its account carries no exposure from this package. Listing it in
    # accounts/account_bounds implied prop exposure that did not exist (pkg-858c60dc674d418f held a real-money close
    # ~2h on a prop-leg risk that did not apply). It is kept apart and shown as ``suppressed_accounts``.
    tickets = [t for t in own if str(t.get("status") or "").lower() != "suppressed"]
    suppressed = [t for t in own if str(t.get("status") or "").lower() == "suppressed"]
    # DESK-PACKET-DEFECTS-1204 (a): a prop leg that already CLOSED (ticket status `closed`) while the package is still open carries no
    # exposure any more, so listing it in accounts/account_bounds made the mechanics read try (and fail) to reach a venue that
    # holds nothing (pkg-532c4f1006794ae0: velotrade_1 closed 14:48Z, packet read venue_read_unreachable 1/3). It is kept apart and
    # shown as ``closed_accounts``. Only while the package is open: a closed package's closed legs are its story and stay.
    closed_legs: List[dict] = []
    if (p or {}).get("status") == "open":
        closed_legs = [t for t in tickets if str(t.get("status") or "").lower() == "closed"]
        tickets = [t for t in tickets if str(t.get("status") or "").lower() != "closed"]
    return {"package": p, "trades": trade_rows, "telemetry": tel, "tickets": tickets, "suppressed_tickets": suppressed,
            "closed_tickets": closed_legs}


def _accounts_for(view: dict, cfg: Dict[str, dict]) -> List[dict]:
    seen: Dict[str, dict] = {}
    pkg_open = (view["package"] or {}).get("status") == "open"
    for t in view["trades"]:
        # a rejected/skipped row never carried the package; a closed row carries it only while the package
        # itself is no longer open (its leftovers are the story), never beside a still-open package
        if t.get("account_id") and (t.get("status") == "open" or (not pkg_open and t.get("status") == "closed")):
            seen.setdefault(t["account_id"], {})["trade"] = t
    for r in view["telemetry"]:
        if r.get("account_id"):
            seen.setdefault(r["account_id"], {})["telemetry"] = r
    for t in view["tickets"]:
        seen.setdefault(t["account_id"], {})["ticket"] = t
    out = []
    for aid, d in seen.items():
        c = cfg.get(aid, {})
        out.append({"account_id": aid, "account_class": c.get("account_class") or (d.get("trade") or {}).get("account_class"),
                    "exchange": c.get("exchange"), **d})
    out.sort(key=lambda a: (CLASS_ORDER.get(a["account_class"], 9), a["account_id"]))
    return out


def _phone_refusal(s: Snapshot, account: str, ticket: dict) -> dict:
    pt = (ticket or {}).get("phone_trail") or {}
    if not pt.get("amend_id"):
        return {}
    key = pt["amend_id"].replace("#", "")
    reason = None
    for e in (s.get(f"prop_status:{account}") or {}).get("phone_events", []):
        txt = str(e.get("reason") or "")
        if key in txt and "REFUSED" in txt.upper():
            reason = txt
    return {"amend_id": pt["amend_id"], "amend_status": pt.get("amend_status"), "fails": pt.get("fails"),
            "last_plan_action": pt.get("last_plan_action"), "last_plan_why": pt.get("last_plan_why"),
            "refusal_reason": reason,
            "refusal_reason_state": "read" if reason else "not_in_phone_events"}


def _siblings(s: Snapshot, pkg: Optional[str], account: str, symbol: str) -> List[str]:
    """OTHER open packages on this account + symbol (journal trade rows and filled prop tickets)."""
    out = {t.get("order_package_id") for t in s.trades
           if t.get("status") == "open" and t.get("account_id") == account and t.get("symbol") == symbol}
    out |= {t.get("order_package_id") for t in (s.get("prop_tickets") or {}).get("tickets", [])
            if t.get("status") == "filled" and t.get("account_id") == account and t.get("symbol") == symbol}
    return sorted(o for o in out if o and o != pkg)


#: The live-review executor matrix (scripts/ops/live_review_apply.py): ACTION_PATHS holds the trade actions;
#: the SL tighten dispatches separately (``run()``: bybit / alpaca / prop_vm / phone; ``other`` -- IB -- has none).
TIGHTEN_CLASSES = ("bybit", "alpaca", "prop_vm", "phone")


def apply_paths(exchange: Optional[str]) -> Optional[List[str]]:
    """The actions live_review_apply.py can execute on a NON-prop account of this exchange (None = could not look)."""
    try:
        sys.path.insert(0, str(REPO))
        from scripts.ops.live_review_apply import ACTION_PATHS
    except Exception:  # allow-silent: the caller records could_not_look
        return None
    cls = {"bybit": "bybit", "alpaca": "alpaca"}.get(str(exchange or "").lower(), "other")
    return sorted(set(ACTION_PATHS.get(cls, ())) | ({"tighten"} if cls in TIGHTEN_CLASSES else set()))


def prop_apply_paths(account_id: str) -> Optional[List[str]]:
    """The actions live_review_apply.py can execute on a prop account (phone / prop_vm), None = could not look."""
    try:
        sys.path.insert(0, str(REPO))
        from scripts.ops import live_review_apply as lra
        cls = lra.account_class(account_id, _accounts_cfg().get(account_id) or {})
    except Exception:  # allow-silent: the caller records could_not_look
        return None
    return sorted(set(lra.ACTION_PATHS.get(cls, ())) | ({"tighten"} if cls in TIGHTEN_CLASSES else set()))


def _leg_applied_sl(tr: Optional[dict], direction: str, pkg_sl: Optional[float]) -> Tuple[Optional[float], Optional[str]]:
    """The SL this account's OWN leg legitimately rests at when a live-review apply tightened only this leg.

    An account-scoped apply (MD-LTR-PAPER-AUTO) never moves the shared ``order_packages.sl`` (the mandate's
    ``never:`` list), so after one the package SL is stale BY DESIGN and the leg's ``notes.sl_floor`` is the record
    of the level the venue should hold. Comparing the venue to the package SL alone flagged
    LR-20261105T1801Z-pkg-bf12adaa61b043f7 a mismatch (venue 1.2466 = the applied floor, package 1.2711) and routed
    it ``operator_ask`` (MECH-FOLLOWUPS-1105 a). Returns ``(level, note)``; ``(pkg_sl, None)`` when the leg carries
    no tighter applied floor."""
    from src.runtime import live_review_intent as lri

    floor = lri.sl_floor_from((tr or {}).get("notes"))
    if floor is None or pkg_sl is None or direction not in ("long", "short"):
        return pkg_sl, None
    if not lri.is_tighter(direction, floor, pkg_sl):
        return pkg_sl, None
    return floor, f"leg applied floor {floor:g} (live-review apply; package SL {pkg_sl:g} not moved by design)"


def _compare_levels(aid: str, symbol: str, exchange: str, sl: Optional[float], tp: Optional[float],
                    v: dict) -> Tuple[int, List[str], int]:
    """Compare THIS package's SL/TP levels with the venue read for one account with an open trade.

    Returns ``(mismatches, evidence, levels_compared)``. SHARED-BRACKET-FIX (2026-11-04): the packet used to
    write "levels not compared" for an ambiguous read and still return ``match``. Now:

    * a leg matched to this package (by id) is compared to the package level, as before;
    * an ambiguous Bybit read (legs rest, none carries this package's id) compares the package level with
      EVERY resting leg level on the book: present -> evidence only (the level exists, the id differs);
      absent -> a mismatch (nothing at the venue protects this package's level);
    * a Bybit position with no resting leg of that kind at all -> a mismatch (TP doctrine: a real TP rests).
    ``levels_compared`` = 0 tells the caller nothing was compared, so it can never read as ``match``.
    """
    bad, ev, compared, _level = _compare_levels_detail(aid, symbol, exchange, sl, tp, v)
    return bad, ev, compared


def _compare_levels_detail(aid: str, symbol: str, exchange: str, sl: Optional[float], tp: Optional[float],
                           v: dict, direction: Optional[str] = None) -> Tuple[int, List[str], int, int]:
    """:func:`_compare_levels` plus ``level_mismatches``: how many of the mismatches are ONLY a level -- this
    package's own leg (matched by id) rests at the venue at a different price (LTR-STALE-RECORD-BLOCKS-APPLY (b)).
    An absent leg (no resting leg at the package level, or no leg of that kind at all) is NOT a level difference:
    the protective order is missing, and that stays a mismatch for every action. Nor is an INVERTED venue bracket
    (with ``direction``: a long's venue SL at or above its venue TP, a short's at or below): a wrong-side order."""
    bad, ev, compared, level = 0, [], 0, 0
    vsl, vtp, d = _f(v.get("sl")), _f(v.get("tp")), str(direction or "").lower()
    inverted = (vsl is not None and vtp is not None
                and ((d == "long" and vsl >= vtp) or (d == "short" and vsl <= vtp)))
    for name, key, pkg in (("SL", "sl", sl), ("TP", "tp", tp)):
        if pkg is None:
            continue
        got = v.get(key)
        if got is not None:
            compared += 1
            if not _close(got, pkg):
                bad += 1
                level += 0 if inverted else 1
                ev.append(f"{aid}: venue {name} {got} != package {name} {pkg}"
                          + (f" (venue SL {vsl} / TP {vtp} inverted for a {d}: a wrong-side order)" if inverted else ""))
            continue
        lv = v.get(f"{key}_levels")
        if exchange != "bybit" or lv is None:
            if name == "TP":
                ev.append(f"{aid}: no resting TP found at the venue read")
            continue
        if lv:
            compared += 1
            if any(_close(x, pkg) for x in lv):
                ev.append(f"{aid}: this package's own {name} leg id is not resting, but a {symbol} {name} leg rests "
                          f"at the package level {pkg}")
            else:
                bad += 1
                ev.append(f"{aid}: no resting {symbol} {name} leg at the package level {pkg} (resting {name} "
                          f"levels: {', '.join(str(x) for x in lv)}); this package's own {name} leg is not resting")
        elif v.get("position"):
            compared += 1
            bad += 1
            ev.append(f"{aid}: {symbol} position at the venue with NO resting {name} leg (package {name} {pkg})")
    return bad, ev, compared, level


def _sl_only_leg(strategy: Optional[str]) -> bool:
    """True when the leg's declared structure exit moves ONLY the stop (``structure_exit: "...;sl_only"``, #26220):
    its TP has ONE owner (the tp_revision rule), so a prop leg's TP that did not follow a package TP revision is
    by design, not a mechanics mismatch."""
    try:
        import yaml
        from src.runtime.structure_exit_live import declared
        doc = yaml.safe_load((REPO / "config" / "strategies.yaml").read_text()) or {}
        leg = (doc.get("strategies", doc) or {}).get(str(strategy or ""))
        params = declared(leg) if isinstance(leg, dict) else None
        return bool(params and params.get("sl_only"))
    except Exception:  # allow-silent: an unreadable config means "not by design"; the strict compare then stands
        return False


def _compare_prop_levels(aid: str, symbol: str, direction: str, sl: Optional[float], tp: Optional[float],
                         pos: List[dict], *, ticket_tp: Optional[float] = None,
                         tp_by_design: bool = False) -> Tuple[int, List[str], int]:
    """Compare the package's SL/TP with the prop venue's position row (phone Positions read).

    Returns ``(mismatches, evidence, levels_compared)``. Only ONE venue position on this symbol + side can be
    attributed; a netted or missing row, or a row whose SL/TP cells were not read, compares nothing -- and
    ``levels_compared == 0`` makes the caller count the account as not looked at, never as ``match``.
    """
    d = str(direction or "").lower()
    rows = [p for p in pos if not d or str(p.get("direction") or "").lower() == d]
    if len(rows) != 1:
        return 0, [f"{aid}: {len(rows)} venue {symbol} {d or ''} position row(s); levels not attributable "
                   f"(levels not compared)"], 0
    row, bad, ev, compared = rows[0], 0, [], 0
    for name, key, pkg in (("SL", "sl", sl), ("TP", "tp", tp)):
        if pkg is None:
            continue
        got = _f(row.get(key))
        if got is None:
            ev.append(f"{aid}: venue {name} not in the Positions read (not compared)")
            continue
        if name == "TP" and tp_by_design and ticket_tp is not None and _close(got, ticket_tp) and not _close(got, pkg):
            # LTR-MECHANICS-ROW-BLOCKS-DECISION (c): an sl_only leg's prop TP rests at the TICKET's entry TP while the
            # package TP follows the tp_revision rule (#26220). Same level as the ticket = by design, not a mismatch.
            compared += 1
            ev.append(f"{aid}: venue TP {got} = the ticket's entry TP; package TP {pkg} follows the tp_revision rule "
                      f"(sl_only leg, by design #26220: not a mismatch)")
            continue
        compared += 1
        if not _close(got, pkg):
            bad += 1
            ev.append(f"{aid}: venue {name} {got} != package {name} {pkg}")
    return bad, ev, compared


def _match_basis(a: dict, item: dict) -> str:
    """A per-account verdict must carry the evidence it rests on (LTR-PACKET-TELEMETRY-CROSS-PKG): never a bare null."""
    tk, tr = a.get("ticket"), a.get("trade")
    if tk:
        what = f"prop ticket {tk.get('ticket_id')} status {tk.get('status')}"
    elif tr:
        what = f"journal trade {tr.get('id')} status {tr.get('status')}"
    else:
        what = "no ticket or trade row on this account"
    return f"{a['account_id']}: no mismatch found; basis: {what}; {item.get('evidence') or 'no venue read recorded'}"


def _mechanics(s: Snapshot, view: dict, accts: List[dict], sl: Optional[float], tp: Optional[float],
               direction: str, symbol: str) -> Tuple[dict, List[dict]]:
    """Venue vs journal vs package for every account; one verdict plus the evidence, and the per-account reads."""
    ev: List[str] = []
    bad = looked_fail = 0
    bounds: List[dict] = []
    p = view["package"]
    pkg_status = p.get("status") if p else None
    pkg_id = (p or {}).get("order_package_id") or next(
        (x.get("order_package_id") for x in view["trades"] + view["telemetry"] + view["tickets"] if x.get("order_package_id")), None)
    per_account: Dict[str, dict] = {}
    for a in accts:
        aid, cls, ex = a["account_id"], a["account_class"], a.get("exchange")
        bad0, fail0, ev0 = bad, looked_fail, len(ev)
        level_bad = 0   # mismatches that are ONLY a venue bracket LEVEL differing while the position rests there
        sl_axis_ok = False  # the venue SL was compared on its own and equals the package SL (tighten_sl, PROP-VELOTRADE-TP-MISMATCH)
        item = {"account_id": aid, "account_class": cls, "read": None,
                "read_basis": "depends on the recommendation: no_action for hold/no_recommendation, else see read_if_amend",
                "read_if_amend": "unknown", "evidence": None}
        if cls == "prop":
            tk, st = a.get("ticket"), s.get(f"prop_status:{aid}")
            pos = None
            if st is not None:
                try:
                    raw = json.loads((st.get("status") or {}).get("raw") or "{}")
                except ValueError:
                    raw = {}
                if "positions" in raw:
                    pos = [x for x in raw["positions"] if x.get("symbol") == symbol]
            ref = _phone_refusal(s, aid, tk) if tk else {}
            if tk and tk.get("status") == "filled":
                if pos is None:
                    looked_fail += 1
                    ev.append(f"{aid}: ticket filled, positions field absent in status")
                elif pkg_status != "closed":
                    # LTR-PACKET-READ-REACH (2026-11-11): the prop venue's own SL/TP, from the phone's Positions read,
                    # compared with the package -- TP as well as SL. Before this a prop account was never compared, so
                    # velotrade_1 SOL TP 76.535 vs package 78.964 read "match".
                    bad_i, ev_i, compared = _compare_prop_levels(
                        aid, symbol, direction, sl, tp, pos, ticket_tp=_f(tk.get("tp")),
                        tp_by_design=_sl_only_leg((p or {}).get("strategy_name") or tk.get("strategy")))
                    bad += bad_i
                    # LTR-STALE-RECORD-BLOCKS-APPLY (b): every mismatch _compare_prop_levels counts is a bracket LEVEL
                    # on the ONE attributed venue position row (a missing / netted row compares nothing), so a close
                    # or reduce still reaches this account (velotrade_1 read level_only false on the 12-01 ETH close).
                    level_bad += bad_i
                    ev.extend(ev_i)
                    sl_bad_i, _sl_ev, sl_cmp = _compare_prop_levels(aid, symbol, direction, sl, None, pos)
                    sl_axis_ok = sl_cmp > 0 and sl_bad_i == 0
                    if not compared:
                        looked_fail += 1
                elif pos and pkg_status == "closed" and _siblings(s, pkg_id, aid, symbol):
                    ev.append(f"{aid}: package {pkg_status}; the open {symbol} position belongs to sibling package(s) "
                              f"{', '.join(_siblings(s, pkg_id, aid, symbol))}, not read as an orphan")
                elif pos and pkg_status == "closed":
                    bad += 1
                    ev.append(f"{aid}: ticket {tk['status']}/{tk.get('close_reason')} and package {pkg_status}, but status still reports {len(pos)} open {symbol} {direction}")
            elif tk and pos is None:
                looked_fail += 1
            else:
                # no filled ticket: nothing of this package was compared on this prop account, which is NOT a match
                # (tradeify_1 read 'match', evidence null, with 0 venue positions; LTR-PACKET-TELEMETRY-CROSS-PKG)
                looked_fail += 1
                ev.append(f"{aid}: no filled prop ticket for this package"
                          f" (ticket {tk.get('status') if tk else 'absent'}); venue positions "
                          f"{'unreadable' if pos is None else f'{len(pos)} {symbol}'}: nothing compared")
            if ref.get("amend_status") == "refused":
                item["read_if_amend"] = "refused_by_account_risk"
                item["evidence"] = (f"amend {ref['amend_id']} refused, fails {ref.get('fails')}; reason: "
                                    f"{ref.get('refusal_reason') or 'not readable from a session (phone events do not carry it)'}")
            else:
                paths = prop_apply_paths(aid)
                item["apply_paths"] = paths
                item["evidence"] = ((f"apply paths {', '.join(paths)}" if paths else
                                     "apply paths could_not_look" if paths is None else "no apply path")
                                    + " (live_review_apply.py); positions "
                                    + ("unreadable (status carries no positions field)" if pos is None else f"read: {len(pos)} open"))
            if ref:
                item["phone_amend"] = ref
        else:
            tr = a.get("trade") or {}
            sibs = _siblings(s, pkg_id, aid, symbol)
            v = _venue_exit_prices(s, aid, ex or "", symbol, direction, tr.get("sl_order_id"), tr.get("tp_order_id"),
                                   trade_id=tr.get("id"), broker_order_id=tr.get("broker_order_id"),
                                   qty=_f(tr.get("position_size")), siblings=len(sibs))
            tr = a.get("trade")
            trade_open = (tr or {}).get("status") == "open" or (a.get("telemetry") or {}).get("lifecycle") == "open"
            # the journal is the record of whether THIS account's trade is open; position_telemetry lags a close
            # (LR-20261105T1228Z: telemetry still "open" 7 s after the journal closed the row)
            jrows = [t for t in view["trades"] if t.get("account_id") == aid]
            if trade_open and (tr or {}).get("status") != "open" and jrows \
                    and not any(t.get("status") == "open" for t in jrows):
                closed = jrows[0]
                ev.append(f"{aid}: journal trade {closed.get('id')} is {closed.get('status')} "
                          f"({closed.get('exit_reason')} at {closed.get('closed_at')}); position_telemetry still "
                          f"reads open (lags the close), not read as an open trade")
                tr = closed
                trade_open = False
            if ex == "bybit" and sibs:
                ev.append(f"{aid}: {symbol} is NETTED across {len(sibs) + 1} open packages on this account (per side) "
                          f"(this one + {', '.join(sibs)}); each package's own qty-scoped Partial SL/TP legs are "
                          f"matched by order id, never by level alone")
            fates = (_own_leg_fates(s, aid, symbol, {"sl": (tr or {}).get("sl_order_id"),
                                                    "tp": (tr or {}).get("tp_order_id")})
                     if ex == "bybit" and v.get("state") == "read" else None)
            fired = {k: f for k, f in (fates or {}).items() if f.get("status") == "Filled"}
            if trade_open and fired:
                # the package's own bracket FIRED at the venue: protected throughout, closed at its own level; the
                # journal close lags the read. Not a lost bracket and not an open position to review.
                k, f = next(iter(fired.items()))
                other = (fates or {}).get("tp" if k == "sl" else "sl") or {}
                ev.append(f"{aid}: this package's own {k.upper()} leg {f['order_id']} FILLED at the venue at "
                          f"{f['at']} (trigger {f['trigger_price']}, avg {f['avg_price']})"
                          + (f"; its {('tp' if k == 'sl' else 'sl').upper()} leg {other.get('status')} "
                             f"({other.get('cancel_type')})" if other else "")
                          + "; the bracket closed the package at the venue, the journal close lags this read")
                trade_open = False
                v = dict(v, position=bool(sibs) and v.get("position"))
            elif trade_open and fates:
                for k, f in fates.items():
                    if f.get("status") not in ("New", "Untriggered", "Active"):
                        ev.append(f"{aid}: this package's own {k.upper()} leg {f['order_id']} is {f.get('status')} "
                                  f"({f.get('cancel_type')}) at {f['at']} while its trade is open: the package's "
                                  f"bracket was removed at the venue, not consumed")
            elif trade_open and ex == "bybit" and v.get("state") == "read" and v.get("ambiguous"):
                hist_err = s.errors.get(_bybit_history_key(aid, symbol))
                if hist_err:
                    ev.append(f"{aid}: venue order history not read ({hist_err}); a missing own leg cannot be told "
                              f"apart from a fired one")
            if v["state"] != "read":
                looked_fail += 1
                item["evidence"] = v["why"]
            else:
                if trade_open and not v["position"]:
                    bad += 1
                    ev.append(f"{aid}: journal open but no {symbol} position/protection at the venue")
                elif trade_open:
                    acct_sl, floor_note = _leg_applied_sl(tr, direction, sl)
                    if floor_note:
                        ev.append(f"{aid}: {floor_note}")
                    bad_i, ev_i, compared, lvl_i = _compare_levels_detail(aid, symbol, ex or "", acct_sl, tp, v,
                                                                           direction)
                    bad += bad_i
                    level_bad += lvl_i   # a missing protective leg is never "level only" (LTR-STALE-RECORD (b))
                    sl_bad_i, _sl_ev, sl_cmp, _sl_lvl = _compare_levels_detail(aid, symbol, ex or "", acct_sl, None, v, direction)
                    sl_axis_ok = sl_cmp > 0 and sl_bad_i == 0
                    ev.extend(ev_i)
                    if not compared:
                        # no level of this package was compared on this account: that is NOT a match
                        looked_fail += 1
                        ev.append(f"{aid}: no package level could be compared with a venue leg (levels not compared)")
                elif v["position"] and sibs:
                    ev.append(f"{aid}: venue holds {symbol} for sibling package(s) {', '.join(sibs)}; this package's trade row is not open")
                elif v["position"]:
                    bad += 1
                    ev.append(f"{aid}: venue still holds {symbol} but its trade row is not open (orphan or missed close)")
                # THIS package's own position: the venue read is per symbol, so with this package's trade row
                # closed and a sibling holding the symbol, the position the venue shows is the SIBLING's
                # (2026-11-02: closed pkg-4fd943 read "position True, SL/TP None" while pkg-7bb5b257 held XRPUSDT).
                own_pos = bool(v["position"]) if (trade_open or not sibs) else False
                item["own_position"] = own_pos
                item["evidence"] = (f"{v['src']}: SL {v['sl']} / TP {v['tp']}, position {own_pos}, "
                                    f"matched by {v.get('matched_by')}"
                                    + (f", {len(sibs)} sibling package(s) on {symbol}" if sibs else "")
                                    + (f"; this package is closed, the venue {symbol} position belongs to "
                                       f"{', '.join(sibs)}" if v["position"] and not own_pos else ""))
                paths = apply_paths(ex)
                item["apply_paths"] = paths
                item["read_if_amend"] = ("would_apply" if paths and own_pos and not v.get("ambiguous") else "unknown")
                if paths is None:
                    item["evidence"] += "; apply paths could_not_look (live_review_apply.py did not import)"
                elif not paths:
                    item["evidence"] += f"; no apply path for {ex} (live_review_apply.py ACTION_PATHS / tighten dispatch: none)"
                else:
                    item["evidence"] += (f"; apply paths {', '.join(paths)}; would_apply = an executor reaches this leg, "
                                         "NOT that its RiskManager approved (LTR-6 gap)")
        # LTR-MECHANICS-ROW-BLOCKS-DECISION: this account's OWN verdict, from the same checks as the package one
        per_account[aid] = {
            "verdict": "mismatch" if bad > bad0 else "could_not_look" if looked_fail > fail0 else "match",
            "evidence": "; ".join(ev[ev0:]) or _match_basis(a, item),
            "by_design": next((e.split(": ", 1)[1] for e in ev[ev0:] if "by design" in e), None),
            # PI-20261124-RORTRAIL-0001: every mismatch on this account is a bracket-LEVEL difference with the
            # position resting at the venue. A close / reduce does not depend on a bracket level, so the
            # dispatcher does not skip such an account for those actions (mechanics_scope).
            "level_only": bool(bad > bad0 and level_bad == bad - bad0),
        }
        per_account[aid]["close_verdict"] = close_verdict(per_account[aid])
        # PROP-VELOTRADE-TP-MISMATCH (operator 2026-12-05 ~12:25Z, "Both fixes (Recommended)"): the SL axis graded alone.
        # A tighten_sl moves only the stop, so a venue TP that differs (a cap-clamped TP) must not block it. ``match``
        # needs every mismatch on the account to be a bracket LEVEL (level_only: position rests, no missing leg) AND the
        # venue SL to equal the package SL; anything else keeps the account's strict verdict.
        per_account[aid]["sl_verdict"] = ("match" if per_account[aid]["verdict"] == "match" or (
            per_account[aid]["level_only"] and sl_axis_ok) else per_account[aid]["verdict"])
        item["mechanics"] = per_account[aid]
        bounds.append(item)
    verdict = "mismatch" if bad else "match"
    if not bad and looked_fail:
        verdict = "match" if looked_fail < len(accts) else "could_not_look"
        ev.append(f"{looked_fail} account(s) could not be read")
    if not accts:
        # nothing was compared: "agree with every readable account" over zero accounts is not a match
        verdict = "could_not_look"
        ev.append("no account carries this package in the reads (no trade / ticket row): nothing compared")
    if not ev:
        ev.append(f"package sl {sl} / tp {tp} agree with every readable account")
    return {"verdict": verdict, "evidence": "; ".join(ev), "per_account": per_account,
            "close_verdict": package_close_verdict(per_account) if accts else "could_not_look"}, bounds


def close_verdict(acct: dict) -> str:
    """The mechanics verdict of ONE account for a close / partial_close (LTR-STALE-RECORD-BLOCKS-APPLY (b)).

    A close does not depend on a bracket LEVEL: an account whose only mismatches are a venue SL/TP level differing
    from the package record while the position rests at the venue (``level_only``) is ``match`` for a close. A missing
    position, a missing protective leg or an orphan stays ``mismatch``; ``could_not_look`` stays itself. The strict
    ``verdict`` is unchanged and still governs every level-dependent action (tighten, move_tp, widen)."""
    v = acct.get("verdict")
    if v == "mismatch" and acct.get("level_only") is True:
        return "match"
    return v if v in ("match", "mismatch", "could_not_look") else "could_not_look"


def package_close_verdict(per_account: Dict[str, dict]) -> str:
    """``match`` when at least one account can take a close (the dispatcher applies on those and skips the rest),
    ``mismatch`` when one was compared and none can, else ``could_not_look``."""
    vs = [a.get("close_verdict") or close_verdict(a) for a in (per_account or {}).values() if isinstance(a, dict)]
    if "match" in vs:
        return "match"
    return "mismatch" if "mismatch" in vs else "could_not_look"


def _calendar(symbol: str, cutoff: datetime) -> dict:
    import yaml
    cal = yaml.safe_load((REPO / "config" / "economic_calendar.yaml").read_text()) or {}
    base = re.sub(r"(USDT|USD|PERP)$", "", symbol)
    classes = (cal.get("symbol_event_classes") or {}).get(base)
    if not classes:
        return {"state": "no_event_classes_for_symbol", "events_next_24h": []}
    evs = []
    latest = None
    for e in cal.get("events") or []:
        t = datetime.fromisoformat(str(e["time"]).replace("Z", "+00:00"))
        latest = max(latest, t) if latest else t
        if e.get("class") in classes and cutoff <= t <= cutoff + timedelta(hours=24):
            evs.append({"class": e["class"], "time": e["time"], "impact": e.get("impact")})
    if latest is None or latest < cutoff:
        return {"state": "stale", "events_next_24h": [],
                "reason": f"config/economic_calendar.yaml newest event is {latest and latest.date()}; it is not being refreshed, so 'no events' is NOT known"}
    return {"state": "read", "events_next_24h": evs}


def _condition_used(table: dict) -> dict:
    """LTR-GRADER-COVERAGE (Manager 2026-11-30a, check 3 of LTR-FUNCTION-CORRECTNESS-AUDIT): which population priced each
    option. The table carries the resolved conditioning in ``state`` but the packet used to drop it, so 'is the hold/close
    population matched to the trade state' could not be MEASURED from a packet. ``used`` is peak (trade AT its peak) or
    pullback (reached ``mfe_floor_r``, now back at ``open_r``); ``n_per_cell`` is the comparable n behind every priced option
    (the same n each option row carries), ``n_comparable`` the population that survived the conditioning. Read-only metadata."""
    st = table.get("state") or {}
    pop = table.get("population") or {}
    return {"asked": st.get("condition_asked"), "used": st.get("condition"), "mfe_floor_r": st.get("peak_r"),
            "open_r": st.get("open_r"), "bars_held": st.get("bars_held"), "n_comparable": pop.get("comparable"),
            "age_matched": st.get("age_matched"), "bars_slack": st.get("bars_slack"),
            "n_beyond_bars_slack": pop.get("beyond_bars_slack"),
            "n_per_cell": {str(o.get("action")) + (":" + str(o["label"]) if o.get("label") else ""): o.get("n")
                           for o in table.get("options") or []}}


def _price(leg: str, side: str, tel: dict, atr_mult: Optional[float], review_id: str, write: bool,
           tables_out: Optional[Dict[str, dict]] = None) -> Tuple[Optional[dict], Optional[str]]:
    if not (REPO / "comms" / "strategy_evidence" / f"{leg}.json").exists():
        # LTR-PACKET-FIXES B (2026-11-01): trend_donchian_1h traded on bybit_1 with no record and the packet carried
        # a bare FileNotFoundError traceback. A missing record is a named state, and a ladder finding.
        return None, (f"{EVIDENCE_MISSING}: no committed Stage-0 evidence record comms/strategy_evidence/{leg}.json "
                      "(build: scripts/ops/build_strategy_evidence.py --strategy <leg>)")
    # LTR-PEAK-THIN-WINDOW (row LTR-DATA-AT-OPEN, 2026-12-05): 13 of the 25 priceable packets of the day read could_not_price with
    # open_r known and peak_r None. All 13 had bars_held 0-1 (the telemetry thin window: fewer than 2 closed bars since entry, the
    # LTR-PHANTOM-GIVEBACK rule that no EXCURSION TRIGGER fires on an unmeasured peak). That rule is about triggering; the options
    # table is conditioned on peak_r "as given" and live peak_r is documented as a LOWER bound on MFE (live_review_outcomes.py), so
    # for a package younger than two closed bars the lower bound max(open_r, 0) (a trade starts at 0R) prices it, labelled.
    peak_basis = "measured"
    if tel.get("peak_r") is None and tel.get("open_r") is not None and tel.get("bars_held") is not None \
            and int(tel["bars_held"]) <= 1:
        tel = dict(tel, peak_r=max(float(tel["open_r"]), 0.0))
        peak_basis = "lower_bound_thin_window"
    if tel.get("open_r") is None or tel.get("peak_r") is None or atr_mult is None:
        return None, "open_r/peak_r/atr_stop_mult not available for this package"
    cmd = [sys.executable, str(REPO / "scripts/research/live_review_outcomes.py"), "--leg", leg, "--side", side,
           "--open-r", str(tel["open_r"]), "--peak-r", str(tel["peak_r"]), "--atr-stop-mult", str(atr_mult), "--json",
           # the leg's committed full-history corpus (comms/strategy_evidence/ltr_corpus/) when it has one, else
           # the evidence record's source_run; the packet records which one priced it (corpus_source)
           "--corpus", "auto",
           # price from the trade's CURRENT state (reached peak_r, now at open_r), not the near-unconditional entry
           # population (LTR-GRADER-COVERAGE adverse-state gap, 2026-11-15)
           "--condition", "state",
           # CLOSE NOW priced beside hold / tighten (row ML-ENTRY-LTR-OUTCOME-TABLE: "prices hold/tighten/close")
           "--close",
           # LTR-DATA-AT-OPEN (i), 2026-12-05: bank a third / a half of the trade at the CURRENT open_r and let the rest ride its
           # recorded exit (live_review_outcomes.partial_net_r). move_tp (TP extension) is deliberately NOT requested yet: its replay
           # returns the RECORDED net_r when the new TP is never reached, which is wrong when the recorded exit was the original
           # TP below it (the stored path stops at that exit), so it would bias every extension option toward hold. It needs a
           # forward replay past the recorded exit (row LTR-DATA-AT-OPEN note 2026-12-05 14:10Z; LTR-BANK-R-POLICY).
           "--partial", "0.33", "--partial", "0.5"]
    if tel.get("bars_held") is not None:
        cmd += ["--bars-held", str(int(tel["bars_held"]))]
        # LTR-THIN-WINDOW-AGE-MISMATCH (2026-12-06): a young package (bars_held 0-1) is priced only from comparables that were in the
        # SAME state at the SAME age (review bar within 2 bars). eth_pullback_2h pkg-48907822a54f4682 (bars_held 0, red at entry) was
        # priced from 26 trades that first went red at a LATER bar (age-matched n = 0) and the review closed it on that. When the
        # age-matched n is below the floor the options read insufficient_n, never a cell from the wrong population.
        if int(tel["bars_held"]) <= 1:
            cmd += ["--bars-slack", "1.0"]
    if tel.get("stop_r") is not None:       # the CURRENT stop in R: r-levels are generated relative to it
        cmd += ["--stop-r", str(tel["stop_r"])]
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, timeout=300)
    if out.returncode != 0:
        return None, f"live_review_outcomes failed: {out.stderr.strip()[-200:]}"
    try:
        table = json.loads(out.stdout)
    except ValueError as exc:
        # An exit-0 outcomes run whose stdout is not JSON used to raise out of the whole builder, so one leg's
        # price table killed the packet (LR wake 2026-11-06T01:56Z, pkg-011a7bf85ee54a6f, "Expecting value: line 1
        # column 2 (char 1)", could_not_build). It is a named could-not-price state now, carrying the offending text.
        return None, (f"live_review_outcomes output is not JSON ({type(exc).__name__}: {exc}); "
                      f"stdout starts {out.stdout[:120]!r}, stderr ends {out.stderr.strip()[-120:]!r}")
    rel = f"comms/live_review/tables/{review_id}.json"
    if write:
        TABLES_DIR.mkdir(parents=True, exist_ok=True)
        (REPO / rel).write_text(json.dumps(table, indent=2) + "\n")
    if tables_out is not None:
        tables_out[rel] = table
    full = str(table["corpus"]).startswith(LTR_CORPUS_DIR)
    return {"biases": table["biases"], "corpus": table["corpus"],
            "corpus_source": "ltr_full_history" if full else "evidence_source_run",
            "corpus_trades": (table.get("population") or {}).get("corpus_trades"),
            "candles": table.get("candles"), "n_floor": table["n_floor"], "options": table["options"],
            "population": table["population"], "read_state": table["read_state"], "source": rel,
            # LTR-TABLE-CF-ENRICH (a): P(new peak) and further-MFE quantiles from the review bar, read-only, no apply path
            "continuation": table.get("continuation"),
            "condition_used": _condition_used(table), "peak_r_basis": peak_basis,
            **({"peak_r_used": tel["peak_r"]} if peak_basis != "measured" else {})}, None


EVIDENCE_MISSING = "evidence_missing"


def atr_stop_mult_of(meta: dict) -> Optional[float]:
    """1R in entry-ATR units: the declared ``atr_stop_mult``, else ``risk_per_unit / atr14`` (ml_entry packages carry
    those two and no atr_stop_mult; its SL is 2 x ATR14, row ML-ENTRY-LTR-OUTCOME-TABLE). None when neither is there."""
    m = _f(meta.get("atr_stop_mult"))
    if m is not None and m > 0:
        return m
    rpu, atr = _f(meta.get("risk_per_unit")), _f(meta.get("atr14") or meta.get("atr"))
    return round(rpu / atr, 6) if rpu and atr and rpu > 0 and atr > 0 else None


def priced_state(priced: Optional[dict], why: Optional[str], asked: bool) -> str:
    """The read state beside the nullable ``priced_options``: priced / evidence_missing / could_not_price / not_priced."""
    if priced is not None:
        return "priced"
    if not asked:
        return "not_priced"
    return EVIDENCE_MISSING if (why or "").startswith(EVIDENCE_MISSING) else "could_not_price"


#: LTR-DATA-AT-OPEN (ii) (operator 2026-12-05, approved F2 design): EVERY packet carries the full action MENU, and every menu entry carries a
#: NAMED read_state, so a review never reads an absent or silently-null option. ``move_tp_extend`` (extend the take-profit when the trade
#: is running) is on the menu from day one: it is "not_priced: replay_bias" until the forward replay exists (row LTR-DATA-AT-OPEN-EXTEND)
#: because the corpus replay would read an extension as equal to hold whenever the recorded exit was the ORIGINAL TP below the new level.
MENU_ACTIONS = ("hold", "tighten_sl", "partial_close", "move_tp_extend", "close")
EXTEND_NOT_PRICED = "not_priced: replay_bias"


def menu_status(priced: Optional[dict], why: Optional[str], asked: bool) -> Dict[str, str]:
    """``{action: read_state}`` for every menu action. ``priced`` / ``not_priced: <why>`` / ``could_not_price: <why>`` / ``evidence_missing``."""
    out: Dict[str, str] = {}
    if priced is None:
        state = priced_state(priced, why, asked)
        reason = (why or ("no price/direction for this package" if not asked else "unknown"))[:160]
        for a in MENU_ACTIONS:
            out[a] = f"{state}: {reason}"
        out["move_tp_extend"] = f"{EXTEND_NOT_PRICED}; {state}: {reason}"
        return out
    by_action: Dict[str, List[dict]] = {}
    for o in priced.get("options") or []:
        by_action.setdefault(str(o.get("action")), []).append(o)
    for a, key in (("hold", "hold"), ("tighten_sl", "tighten"), ("partial_close", "partial_close"), ("close", "close")):
        rows = by_action.get(key) or []
        states = [str(o.get("state")) for o in rows]
        if not rows:
            out[a] = "not_priced: the outcomes table returned no " + key + " row"
        elif any(st == "measured" for st in states):
            out[a] = "priced"
        elif any(st == "insufficient_n" for st in states):
            r0 = next(o for o in rows if o.get("state") == "insufficient_n")
            out[a] = f"not_priced: insufficient_n (n={r0.get('n')} < floor {r0.get('n_floor')})"
        elif all(st == "invalid_level" for st in states):
            out[a] = "not_priced: invalid_level (no valid level at this state)"
        else:
            out[a] = "could_not_price: " + ", ".join(sorted(set(states)))[:100]
    out["move_tp_extend"] = EXTEND_NOT_PRICED
    return out


DESK_LEG = "claude_desk"
DESK_DECISIONS = "comms/desk/decisions.jsonl"


#: whether the last _desk_rows() call read the desk/decisions BRANCH tip (not only main's lagging mirror).
DESK_BRANCH_READ: Optional[bool] = None


def _desk_rows() -> Optional[List[dict]]:
    """Every desk decision row: main's mirror plus the ``desk/decisions`` branch tip (newer). None = could not look.

    DESK-HANDOFF-BRANCH-FETCH (2026-11-19): the branch tip is FETCHED first. A fresh session clone has no
    ``origin/desk/decisions`` ref, so ``git show`` failed silently and only main's mirror was read; main trails the
    branch by up to an hour (DD-20261119T0802Z-scan-1h-1 hit the branch 08:08Z, main 09:21Z), and the 09:20Z review
    of the desk ADA short read "opening desk row not found" instead of its thesis. ``DESK_BRANCH_READ`` records
    whether the tip was read so the miss names the real cause."""
    global DESK_BRANCH_READ
    texts = []
    try:
        texts.append((REPO / DESK_DECISIONS).read_text())
    except OSError:
        pass
    DESK_BRANCH_READ = False
    try:
        subprocess.run(["git", "-C", str(REPO), "fetch", "-q", "--depth", "1", "origin",
                        "+refs/heads/desk/decisions:refs/remotes/origin/desk/decisions"],
                       capture_output=True, text=True, timeout=60)
        out = subprocess.run(["git", "-C", str(REPO), "show", f"origin/desk/decisions:{DESK_DECISIONS}"],
                             capture_output=True, text=True, timeout=30)
        if out.returncode == 0:
            texts.append(out.stdout)
            DESK_BRANCH_READ = True
    except (OSError, subprocess.SubprocessError):
        pass
    if not texts:
        return None
    rows: Dict[str, dict] = {}
    for t in texts:
        for ln in t.splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("decision_id"):
                rows[r["decision_id"]] = r
    return list(rows.values())


PREV_REASON_MAX = 400  # chars of the prior row's recommendation.reason carried into previous_review (packet size)


def previous_review_block(r: dict) -> dict:
    """The packet's ``context.previous_review`` for the newest prior review row on a package.

    The first four keys are the original shape. ``forecast`` is the prior row's ``forecast`` object verbatim (its
    ``thesis`` is inside it), or an explicit None when that row carries none (mechanics / record_only / pre-rule
    rows): never a fabricated value. ``reason`` is the prior recommendation's reason, cut to PREV_REASON_MAX."""
    rec = r.get("recommendation") or {}
    fc = r.get("forecast")
    reason = rec.get("reason")
    if isinstance(reason, str) and len(reason) > PREV_REASON_MAX:
        reason = reason[:PREV_REASON_MAX - 1] + "\u2026"
    return {"review_id": r.get("review_id"), "reviewed_at": r.get("reviewed_at"),
            "action": rec.get("action"), "route": rec.get("route"),
            "forecast": fc if isinstance(fc, dict) and fc else None, "reason": reason}


PROP_STATE_PROVENANCE = "prop_ticket_mark"


def prop_ticket_state(view: dict, meta: dict, direction: Optional[str], bars: List[dict],
                      sl: Optional[float], tp: Optional[float], mark_bars: Optional[List[dict]] = None,
                      mark_tf: Optional[str] = None, now: Optional[datetime] = None,
                      bars_tf: Optional[str] = None) -> Tuple[Optional[dict], Optional[str]]:
    """State for a package open ONLY through prop tickets (row LTR-PROP-PACKET-OPEN-R).

    The prop executor, not the trader's exit loop, runs these positions, so there is no position_telemetry row and no
    /api/bot/positions r-block, and every prop packet read ``state.open_r: null`` (priced_options could_not_price). The
    inputs exist: the FILLED prop ticket (entry, side, open time), the declared signal-time risk
    (``r_provenance.declared_initial_risk``, the same 1R ``conflicting_exposure.open_r`` uses, else |ticket entry -
    ticket stop|), and the closed bars this packet already fetched. The mark is the LAST CLOSED bar's close, so the state
    is ESTIMATED (provenance ``prop_ticket_mark``), never MEASURED. Returns ``(state, None)`` or ``(None, why)``.

    DESK-PACKET-DEFECTS-1204 (a): the mark used to be the last closed bar of the PACKAGE's own timeframe, so a 1d/4h macro
    package was marked against a close up to a day old (BTC macro packet: 52,825.6 vs a ~50.7k market). ``mark_bars`` are the
    freshest closed bars the caller fetched (5m); when present the mark is THEIR last close and the state names its source and
    age (``mark_bar_tf``, ``mark_age_s``); otherwise it falls back to ``bars`` and says so, with the age when it can be computed."""
    tickets = [t for t in view.get("tickets") or [] if str(t.get("status") or "").lower() == "filled"]
    if not tickets:
        return None, "no filled prop ticket for this package"
    t = sorted(tickets, key=lambda x: str(x.get("created_at") or ""))[0]
    side = str(direction or t.get("direction") or "").lower()
    sign = 1.0 if side in ("long", "buy") else -1.0 if side in ("short", "sell") else None
    entry = _f(t.get("fill_price")) or _f(t.get("entry"))
    t_sl = _f(t.get("sl"))
    try:
        from src.runtime.r_provenance import declared_initial_risk
        risk = declared_initial_risk(meta)
    except Exception:  # noqa: BLE001  # allow-silent: falls back to the ticket's own entry-to-stop distance, labelled below
        risk = None
    risk_basis = "declared_initial_risk"
    if risk is None and entry is not None and t_sl is not None and abs(entry - t_sl) > 0:
        risk, risk_basis = abs(entry - t_sl), "ticket_entry_to_stop"
    if sign is None or entry is None or not risk:
        return None, "prop ticket lacks side/entry/stop, or no declared initial risk"
    opened = _ts(t.get("created_at"))
    if not bars or opened is None:
        return None, "no closed candles (or no ticket open time) to mark the prop position against"
    held = [c for c in bars if c["time"] >= opened - 1]
    if mark_bars:
        mark, mark_src_tf, mark_close = mark_bars[-1]["close"], (mark_tf or "5m"), mark_bars[-1]["time"] + TF_SECONDS.get(mark_tf or "5m", 300)
    else:
        mark, mark_src_tf = bars[-1]["close"], (bars_tf or "package_tf")
        mark_close = bars[-1]["time"] + TF_SECONDS.get(bars_tf or "", 0) if bars_tf in TF_SECONDS else None
    mark_age_s = None if (now is None or mark_close is None) else max(0, int(now.timestamp() - mark_close))
    open_r = round((mark - entry) * sign / risk, 3)
    if held:
        best = max(c["high"] for c in held) if sign > 0 else min(c["low"] for c in held)
        peak_r = round(max((best - entry) * sign / risk, open_r), 3)
    else:
        peak_r = open_r
    cur_sl = sl if sl is not None else t_sl
    cur_tp = tp if tp is not None else _f(t.get("tp"))
    return {
        "open_r": open_r, "peak_r": peak_r, "giveback_r": round(peak_r - open_r, 3), "bars_held": len(held),
        "r_to_stop": None if cur_sl is None else round((mark - cur_sl) * sign / risk, 3),
        "r_to_target": None if cur_tp is None else round((cur_tp - mark) * sign / risk, 3),
        "mark": mark, "mark_bar_tf": mark_src_tf, "mark_age_s": mark_age_s,
        "entry": entry, "risk_per_unit": risk, "risk_basis": risk_basis,
        "ticket_id": t.get("ticket_id"), "account_id": t.get("account_id"),
        "provenance": PROP_STATE_PROVENANCE, "measurement": "estimated",
    }, None


def build_packet(pkg: str, s: Snapshot, now: datetime, *, write_tables: bool = False,
                 cfg: Optional[Dict[str, dict]] = None, price: bool = True,
                 tables_out: Optional[Dict[str, dict]] = None) -> dict:
    cfg = cfg if cfg is not None else _accounts_cfg()
    view = _package_view(s, pkg)
    p, tel = view["package"], (view["telemetry"] or [{}])[0]
    missing: List[dict] = []

    def miss(field_: str, why: str) -> None:
        missing.append({"field": field_, "reason": why})

    meta = _json((p or {}).get("meta"))
    tr0 = (view["trades"] or [{}])[0]
    leg = (p or {}).get("strategy_name") or tel.get("strategy") or tr0.get("strategy_name") or "unknown"
    symbol = (p or {}).get("symbol") or tel.get("symbol") or tr0.get("symbol")
    direction = (p or {}).get("direction") or tel.get("direction") or tr0.get("direction")
    entry = _f((p or {}).get("entry")) or _f(tel.get("entry"))
    sl = _f((p or {}).get("sl")) if p else None
    tp = _f((p or {}).get("tp")) if p else None
    if p is None:
        miss("state.sl/tp", "order_packages row not in the paged journal read; falling back to the trade row")
        sl, tp = _f(tr0.get("stop_loss")), _f(tr0.get("take_profit_1"))
        if sl is None and tel.get("risk_per_unit") and entry:
            sl = entry + (tel["risk_per_unit"] if direction == "short" else -tel["risk_per_unit"])
            miss("state.sl", "derived from telemetry entry +/- risk_per_unit (initial stop), not the live stop")
    accts = _accounts_for(view, cfg)
    for e in s.errors:
        miss(f"read:{e}", s.errors[e])
    if (s.get("generator") or {}).get("state") == "stale_vs_origin_main":
        miss("generator", "this generator differs from origin/main's; rebuild the packet from a main checkout")

    # --- state / features (telemetry first; the public positions r-block for a real-money row it lacks)
    # LTR-PACKET-TELEMETRY-CROSS-PKG (2026-11-29): the /api/bot/positions r-block is joined by the package's OWN
    # id (``orderPackageId``), never by leg + symbol. The old leg+symbol key took the LAST matching row, so a
    # velotrade_1 SOL short with no telemetry of its own read the bybit_2 sibling package's open_r/peak_r/bars
    # (pkg-3e6d06db95714ff2 got pkg-33a38efe57894c11's numbers; live_review_outcomes then priced the wrong trade).
    # No own-package row -> pos_r stays empty and the state fields read null with a stated reason below.
    pos_r = {}
    sibling_pos_ids = set()
    for x in s.get("positions") or []:
        if x.get("symbol") == symbol and x.get("pattern") == leg and x.get("r"):
            if x.get("orderPackageId") and x.get("orderPackageId") == pkg:
                pos_r = pos_r or x["r"]
            else:
                sibling_pos_ids.add(x.get("orderPackageId") or "no_package_id")
    def tv(k_tel: str, k_pos: str) -> Optional[float]:
        return _f(tel.get(k_tel)) if tel.get(k_tel) is not None else _f(pos_r.get(k_pos))
    open_r, peak_r, giveback = tv("open_r", "openR"), tv("peak_r", "peakR"), tv("giveback_r", "givebackR")
    bars_held = tel.get("bars_held") if tel.get("bars_held") is not None else pos_r.get("barsHeld")
    provenance = tel.get("peak_provenance") or pos_r.get("peakProvenance") or "unverified"

    # --- candles: ATR now / trend now
    # The leg timeframe: the package's own meta first; else the leg-name suffix (`trend_donchian_avax_4h` -> 4h),
    # the rule live_review_due.timeframe_seconds already uses. Without the fallback a package whose meta carries
    # no timeframe got no chart, no htf and no ATR/trend-now (21:20Z 2026-11-19: the avax_4h and ada_4h packets).
    tf = meta.get("timeframe")
    tf_source = "meta" if tf else None
    if tf not in TF_SECONDS:
        m = _LEG_TF_RE.search(str(leg or ""))
        if m and m.group(1) in TF_SECONDS:
            tf, tf_source = m.group(1), "leg_suffix"
    atr_ratio = trend = adx = a_now = None
    bars: List[dict] = []
    if symbol and tf in TF_SECONDS:
        cd = _candles(s, symbol, tf)
        bars = _closed_bars((cd or {}).get("candles") or [], tf, now)
        a_now = atr_sma(bars, int(meta.get("atr_period") or 14))
        a_entry = _f(meta.get("atr"))
        if a_now and a_entry:
            atr_ratio = round(a_now / a_entry, 4)
        else:
            miss("regime.atr_now_over_entry", "candles unavailable or meta.atr (ATR at entry) not recorded")
        trend, adx = trend_now(bars)
        if trend is None:
            miss("regime.trend_now", "fewer than 30 closed bars, or the detector could not be imported")
    else:
        miss("regime.atr_now_over_entry", "package timeframe not recorded in meta")
        miss("regime.trend_now", "package timeframe not recorded in meta")
    # --- prop-only packages: no telemetry row exists, so derive the state from the filled ticket + a closed-bar mark
    prop_st: Optional[dict] = None
    r_to_stop_v, r_to_target_v = tv("r_to_stop", "rToStop"), tv("r_to_target", "rToTarget")
    if open_r is None and view.get("tickets"):
        mark_bars: List[dict] = []
        if symbol:
            try:
                mark_bars = _closed_bars((_candles(s, symbol, "5m", limit=12) or {}).get("candles") or [], "5m", now)
            except Exception:  # noqa: BLE001  # allow-silent: falls back to the package-timeframe mark, which the state labels
                mark_bars = []
        prop_st, prop_why = prop_ticket_state(view, meta, direction, bars, sl, tp, mark_bars=mark_bars, mark_tf="5m",
                                              now=now, bars_tf=tf)
        if prop_st is not None:
            open_r, peak_r, giveback = prop_st["open_r"], prop_st["peak_r"], prop_st["giveback_r"]
            # state.peak_provenance is the schema enum measured|estimated|fabricated|unverified; the prop-ticket detail stays
            # on prop_ticket_state.provenance (it used to be written here and failed live-review-records-guard)
            bars_held, provenance = prop_st["bars_held"], "estimated"
            r_to_stop_v, r_to_target_v = prop_st["r_to_stop"], prop_st["r_to_target"]
            miss("state.open_r", f"ESTIMATED from prop ticket {prop_st['ticket_id']} + last closed {prop_st['mark_bar_tf']} bar close "
                                 f"(age {prop_st['mark_age_s']} s; risk basis {prop_st['risk_basis']}); not a venue mark")
        else:
            miss("state.open_r", f"no position_telemetry/positions row, and the prop-ticket derivation failed: {prop_why}")
    elif open_r is None:
        miss("state.open_r", "no position_telemetry row for this package (telemetry covers the donchian/pullback family) and no /api/bot/positions row"
                             + (f" carrying this order_package_id; same leg+symbol rows of OTHER packages "
                                f"({', '.join(sorted(sibling_pos_ids))}) were deliberately not used" if sibling_pos_ids else ""))
    miss("regime.vol_now", "calm/volatile buckets use frozen edges held only in the VM model registry; not reachable read-only from a session")
    ent_t, ent_v = meta.get("regime"), meta.get("vol_regime")
    cell_entry = f"{ent_t}/{ent_v}" if ent_t in ("trending", "transitional", "chop") and ent_v in ("calm", "volatile") else None
    if cell_entry is None:
        miss("regime.cell_entry", f"entry meta regime={ent_t!r} vol_regime={ent_v!r}: not both known")

    mech, bounds = _mechanics(s, view, accts, sl, tp, direction or "", symbol or "")
    if p is not None and p.get("status") != "open":
        mech["evidence"] = f"order_packages status={p.get('status')} close_reason={p.get('close_reason')}; " + mech["evidence"]

    review_id = f"LR-{now.strftime('%Y%m%dT%H%MZ')}-{pkg}"
    priced = why = None
    if price and direction:
        r_to_stop = r_to_stop_v
        stop_r = (open_r - r_to_stop) if (open_r is not None and r_to_stop is not None) else None
        priced, why = _price(leg, direction, {"open_r": open_r, "peak_r": peak_r, "bars_held": bars_held, "stop_r": stop_r},
                             atr_stop_mult_of(meta), review_id, write_tables, tables_out)
        if why:
            miss("priced_options", why)
    cost = {"basis": "evidence-record net_r per trade (fee + slippage + funding, execution_costs.resolve_cost_policy)"} if priced else {"basis": None}

    perp = bool(symbol and symbol.endswith("USDT"))
    if perp:
        miss("context.funding", "Bybit public funding API is geo-blocked from session networks and no read-only diag route carries funding_now; needs a diag route")
    news = None
    for r in (s.get("news") or {}).get("records", []):
        if r.get("symbol") == symbol:
            news = {"ts": r.get("ts"), "decision": r.get("decision"), "adjustment": r.get("adjustment"), "veto": r.get("veto")}
            break
    if news is None:
        miss("context.news", "no news decision for this symbol in the last 60 records (or news read failed)")
    cal = _calendar(symbol or "", now)
    if cal["state"] == "stale":
        miss("context.calendar", cal["reason"])
    corr = [{"order_package_id": o, "symbol": (s.packages.get(o) or {}).get("symbol"), "direction": (s.packages.get(o) or {}).get("direction")}
            for o in open_package_ids(s) if o != pkg and (s.packages.get(o) or {}).get("direction") == direction]
    prev = None
    all_reviews: Optional[List[dict]] = None
    try:
        from src.runtime import live_review_due as _lrd
        all_reviews = _lrd.read_reviews_merged(str(REVIEWS))["rows"]
        mine = [r for r in all_reviews if r.get("order_package_id") == pkg]
        mine.sort(key=lambda r: str(r.get("reviewed_at") or ""))
    except Exception:  # noqa: BLE001  # allow-silent: no previous_review beats a failed packet
        mine = []
    for r in mine[-1:]:
        prev = previous_review_block(r)
    ctx3 = context_v3(s, pkg, view, meta, symbol, tf, bars, a_now, entry, sl, tp, leg, now, miss)
    if ctx3["live_vs_backtest"] is None:
        miss("context.live_vs_backtest", "per-leg live-vs-backtest read failed (api/bot/performance/recent); see context_v3")

    handoff = None
    if leg == DESK_LEG:  # DESK-HANDOFF-PROTOCOL (b): the opening desk record + the chain, for every wake
        from src.runtime import desk_handoff as _dh
        handoff = _dh.handoff_block(pkg, meta, _desk_rows(), all_reviews)
        if handoff["read_state"] != "read":
            why = "; ".join(handoff["missing"]) or "could not look"
            if DESK_BRANCH_READ is False:
                why += " (desk/decisions branch tip NOT read: only main's lagging mirror was searched)"
            miss("desk_handoff", why)

    reads = [t for k, t in s.read_at.items()]
    cutoff = max(reads) if reads else now.strftime("%Y-%m-%dT%H:%M:%SZ")
    packet = {
        "account_bounds": bounds,
        "assembled_by": f"generator {GENERATOR}",
        "context": {"calendar": cal, "correlated_open_packages": corr,
                    "funding": None if perp else {"state": "not_applicable"}, "news": news,
                    "previous_review": prev, "symbol": symbol, "direction": direction},
        "context_v3": ctx3,
        "cost": cost,
        **({"suppressed_accounts": [{"account_id": t.get("account_id"), "status": t.get("status"),
                                     "reason": str(t.get("close_reason") or t.get("message") or "suppressed at entry")[:120]}
                                    for t in view["suppressed_tickets"]]} if view.get("suppressed_tickets") else {}),
        **({"closed_accounts": [{"account_id": t.get("account_id"), "status": t.get("status"),
                                 "reason": "prop leg closed while the package is still open: no exposure, not read"}
                                for t in view["closed_tickets"]]} if view.get("closed_tickets") else {}),
        **({"desk_handoff": handoff} if handoff is not None else {}),
        "features_at_review": {"atr_now_over_entry": atr_ratio, "bars_since_peak": tel.get("bars_since_peak") if tel else pos_r.get("barsSincePeak"),
                               "giveback_r": giveback, "open_r": open_r, "peak_r": peak_r,
                               "r_to_stop": r_to_stop_v, "r_to_target": r_to_target_v},
        # features_at_review is {name: number|null} by schema; the prop-ticket estimate detail is its own packet key
        **({"prop_ticket_state": prop_st} if prop_st is not None else {}),
        "generator": s.get("generator") or {"state": "not_checked"},
        "info_cutoff_at": cutoff,
        "leg": leg,
        "mechanics": mech,
        "missing_inputs": missing,
        "order_package_id": pkg,
        "packet_version": PACKET_VERSION,
        "priced_options": priced,
        "priced_options_state": priced_state(priced, why, bool(price and direction)),
        "priced_menu": menu_status(priced, why, bool(price and direction)),
        "regime": {"adx_now": adx, "atr_now_over_entry": atr_ratio, "cell_entry": cell_entry, "cell_now": None, "trend_now": trend,
                   "timeframe": tf, "timeframe_source": tf_source},
        "review_id": review_id,
        # LTR-PACKET-READ-REACH (2026-11-19): the 20:10Z lane matched journal trade 8031 to pkg-d0743cad43c9449b by
        # inference. Every journal row of the package is named here: one per account the package reached.
        "trades": sorted(({"account_id": t.get("account_id"), "trade_id": t.get("id"), "status": t.get("status")}
                          for t in (view["trades"] or []) if t.get("id") is not None),
                         key=lambda r: (str(r["account_id"]), str(r["trade_id"]))),
        "state": {"atr_now_over_entry": atr_ratio, "bars_held": bars_held, "giveback_r": giveback, "open_r": open_r,
                  "peak_provenance": provenance, "peak_r": peak_r, "regime_cell_entry": cell_entry, "regime_cell_now": None,
                  "sl": sl, "tp": tp},
    }
    packet["packet_health"] = packet_health(packet)  # computed last, from the finished packet
    return packet


# ----------------------------------------------------------------------------- packet health
# PACKET-HEALTH (operator 2026-11-05 ~08:25Z, "we need to make sure the lanes know how to report when something is wrong
# with the review packet, like missing live data"). Precedent failure: LR-20261105T0700Z-pkg-b76b0655d305485e priced every
# tighten option as unpriced (atr levels no_candles, r levels invalid_level) and the lane never said so. The block is
# COMPUTED from the finished packet, never typed by a reviewer; a count that reads 0 may mean "we could not look", so every
# defect carries its numerator AND its denominator.

#: Chart blocks whose absence means the discretionary read has no market data to look at.
HEALTH_CONTEXT_BLOCKS = ("chart", "htf", "live_vs_backtest")
_COULD_NOT_READ = re.compile(r"(\d+) account\(s\) could not be read")


def _defect(field_: str, reason: str, count: Optional[int], denominator: Optional[int]) -> dict:
    return {"field": field_, "reason": reason, "count": count, "denominator": denominator}


def packet_health(packet: dict) -> dict:
    """``{"status": ok | degraded | could_not_look, "defects": [{field, reason, count, denominator}]}``.

    ``degraded`` = at least one defect; ``could_not_look`` = the packet carries no usable read of the trade itself
    (every account's venue read failed, or neither open_r nor a chart could be read). Never a gate: the call is still made."""
    defects: List[dict] = []
    inapplicable: List[dict] = []
    all_opts: List[dict] = []
    po = packet.get("priced_options")
    state = packet.get("priced_options_state")
    if po is None:
        if state != "not_priced":
            defects.append(_defect("priced_options", str(state or "could_not_price"), 1, 1))
    else:
        all_opts = [o for o in po.get("options") or [] if o.get("action") != "hold"]
        # A tighten rung at/above the price on a position that is UNDER WATER is no stop (live_review_outcomes marks it
        # invalid_level / stop_level_not_below_price). That is the menu not applying to a losing trade, not missing
        # data, so it is counted as `inapplicable_options` beside the verdict and kept out of the defect arithmetic
        # (2026-11-13, LTR-GRADER-COVERAGE: TLT x2, ETH 1h, BTC 1h, SOL 5m read 'degraded' for this alone).
        inapplicable = [o for o in all_opts if o.get("reason") == "stop_level_not_below_price"]
        opts = [o for o in all_opts if o.get("reason") != "stop_level_not_below_price"]
        unpriced = [o for o in opts if o.get("mean_r") is None]
        reasons = sorted({str(o.get("reason") or o.get("state") or "unpriced") for o in unpriced})
        if opts and len(unpriced) == len(opts):
            defects.append(_defect("priced_options.options", "all_options_unpriced:" + "+".join(reasons),
                                   len(unpriced), len(opts)))
        no_candles = [o for o in opts if o.get("reason") == "no_candles"]
        if no_candles:
            defects.append(_defect("priced_options.candles", "candles_missing", len(no_candles), len(opts)))
    gen = (packet.get("generator") or {}).get("state")
    if gen in ("stale_vs_origin_main", "could_not_look"):
        defects.append(_defect("generator", "generator_stale" if gen == "stale_vs_origin_main" else "generator_unverified", 1, 1))
    bounds = packet.get("account_bounds") or []
    mech = packet.get("mechanics") or {}
    m = _COULD_NOT_READ.search(str(mech.get("evidence") or ""))
    unread = int(m.group(1)) if m else (len(bounds) if mech.get("verdict") == "could_not_look" else 0)
    if unread:
        defects.append(_defect("mechanics", "venue_read_unreachable", unread, len(bounds) or unread))
    ctx = packet.get("context_v3") or {}
    for k in HEALTH_CONTEXT_BLOCKS:
        if ctx.get(k) is None:
            defects.append(_defect(f"context_v3.{k}", f"context_null:{k}", 1, 1))
    st = packet.get("state") or {}
    if st.get("open_r") is None:
        defects.append(_defect("state.open_r", "context_null:state.open_r", 1, 1))
    blind = (bool(unread) and unread >= (len(bounds) or unread)) or (st.get("open_r") is None and ctx.get("chart") is None)
    out = {"status": "could_not_look" if blind else ("degraded" if defects else "ok"), "defects": defects}
    if inapplicable:
        out["inapplicable_options"] = {"reason": "stop_level_not_below_price", "count": len(inapplicable),
                                       "denominator": len(all_opts)}
    return out


# ----------------------------------------------------------------------------- CLI

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", nargs="?", help="order_package_id")
    ap.add_argument("--all-open", action="store_true", help="every package open in ANY source (telemetry, journal, prop tickets)")
    ap.add_argument("--write", action="store_true", help="write comms/live_review/packets/<review_id>.json (+ the priced table)")
    ap.add_argument("--bundle", action="store_true",
                    help="print {packet, packet_sha, table_path, table} per package and write NOTHING "
                         "(the VM wake poster attaches this to the ltr-wake comment, LTR C2)")
    ap.add_argument("--max-pages", type=int, default=3, help="journal pages to walk, stopping once every wanted package is found")
    a = ap.parse_args(argv)
    if bool(a.package) == bool(a.all_open):
        ap.error("give exactly one of <order_package_id> or --all-open")
    if a.bundle and a.write:
        ap.error("--bundle writes nothing; drop --write")
    snap = collect([a.package] if a.package else None, max_pages=a.max_pages)
    ids = [a.package] if a.package else open_package_ids(snap)
    now = datetime.now(timezone.utc)
    out = []
    for pkg in ids:
        tables: Dict[str, dict] = {}
        pk = build_packet(pkg, snap, now, write_tables=a.write, tables_out=tables)
        sha = packet_sha(pk)
        if a.bundle:
            src = (pk.get("priced_options") or {}).get("source")
            out.append({"packet": pk, "packet_sha": sha, "table_path": src, "table": tables.get(src)})
            continue
        if a.write:
            PACKETS_DIR.mkdir(parents=True, exist_ok=True)
            (PACKETS_DIR / f"{pk['review_id']}.json").write_text(json.dumps(pk, indent=1, sort_keys=True) + "\n")
        out.append({"packet": pk, "packet_sha": sha})
    print(json.dumps(out if a.all_open else out[0], indent=1, sort_keys=True))
    print(f"# open set ({len(ids)}): {', '.join(ids)}; read errors: {snap.errors or 'none'}", file=sys.stderr)
    print(f"# read timings (s): {snap.timings}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
