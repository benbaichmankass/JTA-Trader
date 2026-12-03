#!/usr/bin/env python3
# wiring: manual-only - called by scripts/ops/desk_scan_packet.py (the desk session's scan-packet builder); no schedule of its own.
"""DESK-16B-NEAR-SIGNALS -- which rostered legs are within one bar of a signal.

Design: docs/plans/claude-trading-desk-DESIGN.md (scan packet / system_book / novelty). Consumer:
scripts/ops/desk_scan_packet.py (`build_scan_packet(near_signals=...)`), whose guard
(scripts/ci/check_desk_records.py) refuses a near-signal item that is not 0|1 bars from a signal.

READ-ONLY, OFF THE ORDER PATH. It imports the strategy units' own ``order_package(cfg, candles_df)``
(pure functions of a candle frame) and the live builders' own side-filter resolver; it writes
nothing and calls no builder (the builders fetch candles and append to the signal audit log).

HOW "WITHIN ONE BAR" IS DECIDED -- by the unit's own signal logic, not a re-implementation:
  bars_to_signal 0  the unit returns a package on the latest CLOSED bar.
  bars_to_signal 1  it does not, but it WOULD if the next bar closed up to NEAR_ATR_MAX x ATR(14)
                    above/below the last close. The probe appends one synthetic bar (open = last
                    close, close = last close +/- m x ATR, no wicks, median recent volume, stamped
                    one timeframe later) for m in PROBE_ATR and re-runs the same unit.
  The probe size is a stated constant, not a forecast: it is "a next bar of that size would fire it".

COULD-NOT-LOOK IS NEVER "NOT NEAR". A leg is reported in ``unlooked`` BY NAME, with a reason, when its
unit is unknown, its candles are missing/short, its signal needs an input the probe cannot supply (an
HTF bias frame, a local regime off-cell gate), or the unit raised something other than a
"non-actionable" ValueError. ``near_signals_read_state`` is ``read`` only when EVERY PROBEABLE leg x
symbol was looked at (the schema has no partial state); the denominator is always stated.
NOT PROBEABLE (2026-12-03, DESK-PACKET-NEARSIGNALS-ML-MISSING): a leg whose signal is not a pure function of a candle frame (served-model
ML legs, OI-driven e4, the entry-session index_capitulation, an HTF-filtered or off-cell-gated leg) is a permanent fact, not a failed
read: it is left out of the denominator and published, by leg and reason, in ``scope`` (-> packet system_book.near_signals_scope).

NOT reproduced (the builders apply them AFTER the unit): the regime router, market-hours gates, the
decision-bar ledger, and the ACCOUNT-level side_filter (accounts.yaml). A near-signal here is "the leg's signal logic fires", the pre-router fact.

Usage:
  desk_near_signals.py [--legs a,b] [--candles-dir DIR] [--json]      # live: public candle route
  desk_near_signals.py --self-test
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pandas as pd  # noqa: E402

import desk_scan_packet as dsp  # noqa: E402  (bars, closed_before, atr_series, candles readers)

NEAR_ATR_MAX = 1.5                    # a next bar this many ATR from the last close counts as "within one bar"
PROBE_ATR = (0.5, 1.0, 1.5)           # probed in order; the first that fires is the one reported
MIN_BARS = 120                        # fewer closed bars than this and the leg is unlooked, not "quiet"
UNIT_ORDER = (("ict_scalp", "ict_scalp"), ("pullback", "htf_pullback_trend_2h"), ("trend", "trend_donchian"),
              ("fade_breakout", "fade_breakout_4h"), ("fvg_range", "fvg_range_15m"), ("squeeze_breakout", "squeeze_breakout_4h"),
              ("turtle_soup", "turtle_soup"))
#: DESK-PACKET-NEARSIGNALS-ML-MISSING (2026-12-03): legs whose signal is NOT a pure function of a candle frame, so no candle probe can
#: find it near or far. This is a permanent fact about the leg (named, counted, published), not a failed read: a leg listed here is
#: ``not_probeable`` and does not make the read could_not_look. Anything else the probe cannot look at stays ``unlooked``.
NOT_PROBEABLE = (("ml_entry", "its signal is a served-model score, carried in the packet's ml[] block, not a candle pattern"),
                 ("e4_oi_shock", "its signal needs open-interest rows the probe does not read"),
                 ("index_capitulation", "its signal is an entry-session forming-bar event the probe cannot reproduce"))


def not_probeable_reason(leg: str) -> Optional[str]:
    for key, why in NOT_PROBEABLE:
        if leg.startswith(key):
            return why
    return None
# `need at least N candles` / `candles_df is required` are ValueErrors that mean "could not evaluate",
# not "no signal": they must not read as a quiet leg.
_CANNOT_EVALUATE = ("need at least", "candles_df is required", "undefined on the latest bar")
#: the desk's own leg (DESK-17). Its signal IS a desk proposal -- the thing a scan packet exists to
#: elicit -- so no candle probe can find it near or far; it is left out of the system book, by name.
DESK_LEG = json.loads((REPO / "comms" / "schema" / "desk_decision.schema.json").read_text())["desk_leg"]

Bar = Dict[str, float]


def unit_for(leg: str) -> Optional[str]:
    """The strategy unit (src/units/strategies/<unit>.py) a leg runs on, by the builders' own families:
    trend_donchian (every *trend* leg), htf_pullback_trend_2h (every *pullback* leg), ict_scalp."""
    for key, unit in UNIT_ORDER:
        if leg.startswith(key) if key == "ict_scalp" else key in leg:
            return unit
    return None


def rostered_legs(accounts_cfg: Dict[str, dict], strategies_cfg: Dict[str, Any]) -> List[dict]:
    """[{leg, symbol, timeframe, cfg}] -- one row per (leg, symbol) over every account that trades, in
    accounts.yaml order. A leg disabled in strategies.yaml (`enabled: false`) cannot fire and is left out;
    `execution: shadow` legs stay in (they run and log). Opted-out accounts contribute nothing. The desk's
    own leg (``DESK_LEG``) is left out: it has no candle signal to probe."""
    seen, out = set(), []
    for _, a in accounts_cfg.items():
        if not isinstance(a, dict) or a.get("configured") is False:
            continue
        for leg in a.get("strategies") or []:
            c = strategies_cfg.get(leg)
            if not isinstance(c, dict) or c.get("enabled") is False or leg in (DESK_LEG, f"{DESK_LEG}_macro"):  # + the real-money alias
                continue
            for sym in c.get("symbols") or []:
                if (leg, sym) not in seen:
                    seen.add((leg, sym))
                    out.append({"leg": leg, "symbol": sym, "timeframe": str(c.get("timeframe") or "1h"), "cfg": c})
    return out


def _frame(bars: Sequence[Bar]) -> pd.DataFrame:
    df = pd.DataFrame({
        "timestamp": [datetime.fromtimestamp(b["time"], tz=timezone.utc) for b in bars],
        "open": [b["open"] for b in bars], "high": [b["high"] for b in bars],
        "low": [b["low"] for b in bars], "close": [b["close"] for b in bars],
        "volume": [float(b.get("volume") or 0.0) for b in bars]})
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df


def _synthetic_next(df: pd.DataFrame, tf_sec: int, move: float) -> pd.DataFrame:
    last = df.iloc[-1]
    c = float(last["close"]) + move
    nxt = {"timestamp": pd.Timestamp(last["timestamp"]) + pd.Timedelta(seconds=tf_sec), "open": float(last["close"]),
           "high": max(float(last["close"]), c), "low": min(float(last["close"]), c), "close": c,
           "volume": float(df["volume"].tail(20).median())}
    return pd.concat([df, pd.DataFrame([nxt])], ignore_index=True)


def _eval(order_package: Callable, cfg: dict, df: pd.DataFrame) -> Tuple[Optional[dict], Optional[str]]:
    """(package, None) = fires; (None, None) = non-actionable; (None, reason) = could not evaluate."""
    try:
        return order_package(cfg, candles_df=df), None
    except ValueError as exc:
        msg = str(exc)
        return (None, msg[:160]) if any(k in msg for k in _CANNOT_EVALUATE) else (None, None)
    except Exception as exc:  # allow-silent: becomes an unlooked leg with this reason, never a quiet one
        return None, f"{type(exc).__name__}: {str(exc)[:140]}"


def look_at_leg(row: dict, bars: Optional[Sequence[Bar]], cutoff: datetime,
                resolve_unit: Callable[[str], Any] = None, side_filter: Callable[[dict], str] = None) -> dict:
    """{"items": [near_signal item...], "unlooked": reason|None, "probe": {...}} for one (leg, symbol)."""
    leg, sym, tf, ycfg = row["leg"], row["symbol"], row["timeframe"], row["cfg"]

    def unlooked(why: str) -> dict:
        return {"items": [], "unlooked": why, "probe": None}

    np_why = not_probeable_reason(leg)
    if np_why:
        return {"items": [], "unlooked": None, "not_probeable": np_why, "probe": None}
    unit = unit_for(leg)
    if unit is None:
        return unlooked(f"no strategy unit known for leg {leg!r}")
    if ycfg.get("htf_trend_filter_enabled"):
        return {"items": [], "unlooked": None, "not_probeable": "its signal needs an HTF bias frame the probe does not fetch", "probe": None}
    if ycfg.get("off_cells") and ycfg.get("vol_spec"):
        return {"items": [], "unlooked": None, "not_probeable": "a local regime off-cell gate applies after the unit; not reproduced", "probe": None}
    if tf not in dsp.TF_SECONDS:
        return unlooked(f"timeframe {tf!r} unsupported")
    closed = dsp.closed_before(bars, tf, cutoff) if bars else []
    if len(closed) < MIN_BARS:
        return unlooked(f"{len(closed)} closed {tf} candles (< {MIN_BARS})" if bars else f"no {tf} candles for {sym}")
    atr = dsp.atr_series(closed)[-1]
    if not atr or atr <= 0:
        return unlooked("ATR(14) undefined on the latest bar")
    order_package = (resolve_unit or (lambda u: importlib.import_module(f"src.units.strategies.{u}").order_package))(unit)
    if side_filter is None:
        from src.runtime.strategy_signal_builders import _resolve_side_filter as side_filter
    gate = side_filter(ycfg)                      # the builders' own directional gate: long | short | both
    allowed = {"long": ("long",), "short": ("short",)}.get(gate, ("long", "short"))
    cfg = {"symbol": sym, "timeframe": tf, **ycfg, "strategy_label": leg}
    df = _frame(closed)
    item = lambda side, n, pkg=None: {  # noqa: E731
        "order_package_id": None, "leg": leg, "symbol": sym, "side": side, "timeframe": tf, "status": "near_signal",
        "bars_to_signal": n, "entry": dsp._r6(pkg.get("entry")) if pkg else None,
        "sl": dsp._r6(pkg.get("sl")) if pkg else None, "tp": dsp._r6(pkg.get("tp")) if pkg else None}

    pkg, bad = _eval(order_package, cfg, df)
    if bad:
        return unlooked(bad)
    probe = {"unit": unit, "side_filter": gate, "atr": dsp._r6(atr), "near_atr_max": NEAR_ATR_MAX}
    if pkg and pkg.get("direction") in allowed:
        return {"items": [item(pkg["direction"], 0, pkg)], "unlooked": None, "probe": probe}
    sec, found = dsp.TF_SECONDS[tf], {}
    for m in PROBE_ATR:
        for sgn in (1.0, -1.0):
            nxt, bad = _eval(order_package, cfg, _synthetic_next(df, sec, sgn * m * atr))
            if bad:
                return unlooked(f"next-bar probe: {bad}")
            if nxt and nxt.get("direction") in allowed and nxt["direction"] not in found:
                found[nxt["direction"]] = m
    probe["trigger_move_atr"] = found
    return {"items": [item(side, 1) for side in sorted(found) if found[side] <= NEAR_ATR_MAX], "unlooked": None, "probe": probe}


def near_signals_scope(looked: int, not_probeable: Sequence[dict]) -> dict:
    """The published scope of a ``read``: how many pairs were looked at and which legs are not probeable, by leg and reason, so a
    `read` is never read as 'every rostered leg x symbol'."""
    by_leg: Dict[str, dict] = {}
    for u in not_probeable:
        e = by_leg.setdefault(u["leg"], {"leg": u["leg"], "reason": u["reason"], "n_symbols": 0})
        e["n_symbols"] += 1
    return {"n_looked": looked, "n_not_probeable": len(not_probeable), "not_probeable_legs": sorted(by_leg.values(), key=lambda e: e["leg"])}


def near_signals(rows: Sequence[dict], candles: Dict[Tuple[str, str], Optional[Sequence[Bar]]], cutoff: datetime,
                 **kw: Any) -> dict:
    """{"items": [...], "unlooked": [{leg, symbol, reason}], "n_looked", "n_rostered", "read_state", "missing"}.
    `candles[(symbol, timeframe)]`. read_state is `read` only when every (leg, symbol) was looked at."""
    items, unlooked, looked, not_probeable = [], [], 0, []
    for r in rows:
        res = look_at_leg(r, candles.get((r["symbol"], r["timeframe"])), cutoff, **kw)
        if res.get("not_probeable"):
            not_probeable.append({"leg": r["leg"], "symbol": r["symbol"], "reason": res["not_probeable"]})
        elif res["unlooked"]:
            unlooked.append({"leg": r["leg"], "symbol": r["symbol"], "reason": res["unlooked"]})
        else:
            looked += 1
            items += res["items"]
    n = len(rows) - len(not_probeable)
    # DESK-MERGED-SETUP-BUILD item 3: a probe that looked at SOME legs carries what it FOUND (state `partial`, unlooked named);
    # before, one unlooked pair withheld every found item and the desk saw `unverifiable` where the system was already firing.
    state = "read" if n and not unlooked else ("partial" if looked and unlooked else "could_not_look")
    why = (f"{looked} of {n} probeable leg x symbol looked ({len(not_probeable)} more are not probeable by design); not looked: "
           + "; ".join(f"{u['leg']}/{u['symbol']} ({u['reason']})" for u in unlooked)) if unlooked else (
        "no rostered legs" if not n else None)
    return {"items": items if state != "could_not_look" else [],
            "found_but_withheld": 0 if state != "could_not_look" else len(items),
            "unlooked": unlooked, "n_looked": looked, "n_rostered": n, "read_state": state,
            "not_probeable": not_probeable, "n_not_probeable": len(not_probeable),
            "scope": near_signals_scope(looked, not_probeable),
            "missing": None if state == "read" else why,
            "denominator": f"{looked} of {n} probeable leg x symbol looked, {len(not_probeable)} not probeable by design (near = unit fires on the last closed bar, "
                           f"or on a next bar closing <= {NEAR_ATR_MAX} ATR away)"}


# ----------------------------------------------------------------------------- IO (CLI)

#: DESK-AREA-COMMODITIES-BUILD-FAILING (2026-12-03): the candle reads below ran ONE AT A TIME, one per (symbol, timeframe) of the whole
#: roster, with a 60 s socket timeout each. In a trigger/area build (no local candle dir) that took > 280 s (MEASURED locally:
#: 2 s CPU, the rest network wait; stack in urllib recv_into), so every commodities-area build outlived its 900 s unit and was
#: killed (41 of 41 futures builds 2026-12-02 23:31Z .. 2026-12-03 13:24Z). Now the reads run in parallel (daemon threads) under ONE
#: wall-clock budget; a pair not read in time is ``None`` and the leg is named ``unlooked`` (could_not_look, never "not near").
READ_WORKERS = 8
READ_BUDGET_S = 90.0


def _read_pair(s: str, tf: str) -> Optional[list]:
    got = dsp.candles_from_api([s], tf, limit=1000).get(s)
    if not got:  # the route serves some futures daily series only at a smaller limit (MGC 1d: 200 yes, 300 and 1000 no_data)
        got = dsp.candles_from_api([s], tf, limit=200).get(s)
    return got


def collect(rows: Sequence[dict], candles_dir: Optional[Path] = None, *, budget_s: float = READ_BUDGET_S,
            workers: int = READ_WORKERS, reader: Optional[Callable[[str, str], Optional[list]]] = None,
            log: Callable[[str], None] = lambda m: print(m, file=sys.stderr)) -> Dict[Tuple[str, str], Optional[list]]:
    """One candle read per (symbol, timeframe) the rostered legs need. From the API the reads are parallel and share ONE wall-clock
    ``budget_s``: a read that has not finished by then is None (the leg is reported unlooked, by name)."""
    need: Dict[str, List[str]] = {}
    for r in rows:
        if not_probeable_reason(r["leg"]):
            continue                      # no candle read for a leg that is not probeable by design
        need.setdefault(r["timeframe"], [])
        if r["symbol"] not in need[r["timeframe"]]:
            need[r["timeframe"]].append(r["symbol"])
    out: Dict[Tuple[str, str], Optional[list]] = {}
    if candles_dir:
        for tf, syms in need.items():
            got = dsp.candles_from_dir(candles_dir, syms, tf)
            out.update({(s, tf): got.get(s) for s in syms})
        # the local dir holds the pull list's own series only (1h crypto): a pair it does not hold is read from the API like the
        # no-dir path, never reported "no candles" while the route serves them (DESK-PACKET-NEARSIGNALS-ML-MISSING: 22 pairs).
        pairs = [(s, tf) for tf, syms in need.items() for s in syms if not out.get((s, tf))]
        if not pairs:
            return out
    else:
        pairs = [(s, tf) for tf, syms in need.items() for s in syms]
    read = reader or _read_pair
    results: Dict[Tuple[str, str], Optional[list]] = {}
    lock = threading.Lock()
    todo = list(pairs)

    def work() -> None:
        while True:
            with lock:
                if not todo:
                    return
                pair = todo.pop(0)
            try:
                got = read(pair[0], pair[1])
            except Exception as exc:  # noqa: BLE001  # allow-silent: the pair stays unread and the leg is named unlooked
                log(f"desk_near_signals: candle read {pair[0]} {pair[1]} failed: {type(exc).__name__}: {str(exc)[:80]}")
                got = None
            with lock:
                results[pair] = got

    threads = [threading.Thread(target=work, daemon=True) for _ in range(max(1, min(workers, len(pairs) or 1)))]
    deadline = time.monotonic() + budget_s
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    with lock:
        done = dict(results)
    missing = [p for p in pairs if p not in done]
    if missing:
        log(f"desk_near_signals: candle read budget {budget_s:.0f} s exceeded; {len(missing)} of {len(pairs)} (symbol, timeframe) "
            f"reads not finished, those legs are reported unlooked: {missing[:6]}")
    return {**out, **{p: done.get(p) for p in pairs}}


def live_near_signals(cutoff: datetime, candles_dir: Optional[Path] = None, legs: Optional[Sequence[str]] = None) -> dict:
    acc, strat = dsp._load_cfg()
    rows = rostered_legs(acc, strat)
    if legs:
        rows = [r for r in rows if r["leg"] in set(legs)]
    return near_signals(rows, collect(rows, candles_dir), cutoff)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--legs", help="comma list: restrict to these legs")
    ap.add_argument("--candles-dir", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    res = live_near_signals(datetime.now(timezone.utc).replace(second=0, microsecond=0), a.candles_dir,
                            a.legs.split(",") if a.legs else None)
    if a.json:
        print(json.dumps(res, indent=1, sort_keys=True))
    else:
        print(f"desk_near_signals: {res['denominator']}; read_state={res['read_state']}")
        for i in res["items"]:
            print(f"  near  {i['leg']:28s} {i['symbol']:9s} {i['timeframe']:3s} {i['side']:5s} bars_to_signal={i['bars_to_signal']}")
        for u in res["unlooked"]:
            print(f"  UNLOOKED  {u['leg']}/{u['symbol']}: {u['reason']}")
    return 0


# ----------------------------------------------------------------------------- self-test

def _self_test() -> int:
    ok = True

    def expect(label: str, cond: bool) -> None:
        nonlocal ok
        print(f"  {'PASS' if cond else 'FAIL'}  {label}")
        ok &= bool(cond)

    sec = dsp.TF_SECONDS["1d"]
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    flat = [{"time": t0 + i * sec, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0} for i in range(200)]
    # a spike 10 points above (and a dip below) the tape, older than the ATR window but inside the 20-bar channel,, puts both breakout levels far (5 ATR)
    # from the last close; the tape is otherwise flat
    for i in range(181, 184):
        flat[i] = dict(flat[i], high=110.0)
    for i in range(184, 186):
        flat[i] = dict(flat[i], low=90.0)
    cutoff = datetime.fromtimestamp(t0 + 200 * sec, tz=timezone.utc)
    ycfg = {"enabled": True, "timeframe": "1d", "symbols": ["SYN"], "donchian": 20, "atr_period": 14, "atr_stop_mult": 2.0,
            "trail_mult": 4.0, "tp_r": 2.0, "min_confidence": 0.0}
    row = {"leg": "syn_trend_1d", "symbol": "SYN", "timeframe": "1d", "cfg": ycfg}

    res = look_at_leg(row, flat, cutoff)
    expect("a flat tape is looked at and quiet (no near-signal, not unlooked)", res["unlooked"] is None and res["items"] == [])
    # a close just under the channel high: a next bar within the probe breaks it -> within one bar, long
    px = flat[:-1] + [dict(flat[-1], close=108.0, high=108.5)]
    res = look_at_leg(row, px, cutoff)
    expect("a close just under the channel is a long near-signal, bars_to_signal 1, unit-derived",
           [(i["side"], i["bars_to_signal"]) for i in res["items"]] == [("long", 1)] and res["unlooked"] is None)
    # a bar that already broke out: the unit fires on the last closed bar
    brk = flat[:-1] + [dict(flat[-1], close=112.0, high=112.0)]
    res = look_at_leg(row, brk, cutoff)
    expect("a bar that already broke the channel is bars_to_signal 0 with the unit's levels",
           [(i["side"], i["bars_to_signal"]) for i in res["items"]] == [("long", 0)] and res["items"][0]["sl"] is not None)
    # the builders' own directional gate: a long-only leg never reports a short
    dn = flat[:-1] + [dict(flat[-1], close=88.0, low=88.0)]
    both = look_at_leg(row, dn, cutoff)
    lo = look_at_leg(dict(row, cfg=dict(ycfg, long_only=True)), dn, cutoff)
    expect("long_only suppresses the short side exactly as the builders' resolver does",
           [i["side"] for i in both["items"]] == ["short"] and lo["items"] == [])
    # could-not-look is named, never a quiet leg
    expect("too few candles is UNLOOKED with a reason, not quiet", look_at_leg(row, flat[:50], cutoff)["unlooked"] is not None)
    expect("missing candles is UNLOOKED", look_at_leg(row, None, cutoff)["unlooked"] is not None)
    expect("an unknown unit is UNLOOKED by name", "no strategy unit" in look_at_leg(dict(row, leg="mystery_leg"), flat, cutoff)["unlooked"])
    htf = look_at_leg({"leg": "ict_scalp_x", "symbol": "SYN", "timeframe": "1d", "cfg": dict(ycfg, htf_trend_filter_enabled=True)}, flat, cutoff)
    expect("an HTF-filtered ict_scalp leg is NOT PROBEABLE (named, not a failed read)", htf["unlooked"] is None and "HTF" in htf["not_probeable"])
    ml = near_signals([{"leg": "ml_entry_v2", "symbol": "SYN", "timeframe": "1d", "cfg": ycfg}, row], {("SYN", "1d"): flat}, cutoff)
    expect("a not-probeable leg is excluded from the denominator and published in the scope; the read is still `read`",
           ml["read_state"] == "read" and ml["n_looked"] == 1 and ml["scope"]["n_not_probeable"] == 1
           and ml["scope"]["not_probeable_legs"][0]["leg"] == "ml_entry_v2" and "1 more are not probeable" not in str(ml["missing"]))
    mix = near_signals([{"leg": "ml_entry_v2", "symbol": "SYN", "timeframe": "1d", "cfg": ycfg}, row], {}, cutoff)
    expect("a not-probeable leg never hides a real gap: a probeable leg with no candles still makes it could_not_look",
           mix["read_state"] == "could_not_look" and mix["n_not_probeable"] == 1)
    only = near_signals([{"leg": "ml_entry_v2", "symbol": "SYN", "timeframe": "1d", "cfg": ycfg}], {}, cutoff)
    expect("a roster of only not-probeable legs is could_not_look (nothing was looked at)", only["read_state"] == "could_not_look")
    got = collect([{"leg": "x_trend_1d", "symbol": "SYN", "timeframe": "1d", "cfg": ycfg}], REPO / "does-not-exist", reader=lambda s, tf: flat)
    expect("a pair the local candle dir lacks is read from the API reader, not reported missing", got.get(("SYN", "1d")) == flat)
    # the forming bar never counts: a bar that has not closed by the cutoff is dropped
    forming = flat + [{"time": t0 + 200 * sec - 10, "open": 100, "high": 110, "low": 100, "close": 110, "volume": 1}]
    expect("the forming bar is dropped before the unit sees it", look_at_leg(row, forming, cutoff)["items"] == [])
    # the aggregate: read only when every leg x symbol was looked at; denominator stated
    r2 = near_signals([row, dict(row, leg="syn2_trend_1d", symbol="NONE")], {("SYN", "1d"): px}, cutoff)
    expect("a partial look is `partial`, CARRIES the found items, names the gap and the denominator",
           r2["read_state"] == "partial" and len(r2["items"]) == 1 and r2["found_but_withheld"] == 0
           and r2["n_looked"] == 1 and r2["n_rostered"] == 2 and "syn2_trend_1d/NONE" in r2["missing"])
    r3 = near_signals([row], {("SYN", "1d"): px}, cutoff)
    expect("a complete look is read with the items and 'N of N'", r3["read_state"] == "read" and len(r3["items"]) == 1
           and r3["denominator"].startswith("1 of 1"))
    expect("an empty roster is could_not_look, not read-and-empty", near_signals([], {}, cutoff)["read_state"] == "could_not_look")
    expect("unit families follow the builders", [unit_for(x) for x in ("spy_trend_long_1d", "gld_pullback_1d", "ict_scalp_mgc_15m", "xyz")]
           == ["trend_donchian", "htf_pullback_trend_2h", "ict_scalp", None])
    # every item passes the desk guard's near-signal rules
    import check_desk_records as cdr

    expect("items satisfy the guard (status near_signal, no package id, bars_to_signal 0|1)",
           all(i["status"] == "near_signal" and i["order_package_id"] is None and i["bars_to_signal"] in (0, 1) for i in r3["items"] + res["items"]))
    del cdr
    print("desk_near_signals self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
