#!/usr/bin/env python3
# wiring: called by .github/workflows/desk-decisions-mirror.yml after each mirror onto main.
"""DESK-6-SHADOW-PILOT -- the outcome join: every desk decision becomes a graded training row.

Design docs/plans/claude-trading-desk-DESIGN.md § 4.1 / § 4A: a label is (packet, decision, realised
outcome). A shadow ``propose_entry`` is replayed on the REAL price path from its ``info_cutoff_at``,
whether or not anything traded, net of the full cost stack, and the result is appended to
``comms/desk/outcomes.jsonl`` (schema ``desk_decision.schema.json`` ``outcomes``; validated by
desk-records-guard). This is the minimal replay DESK-6 needs; DESK-20 owns the full joiner (realised
fills per account, the in-trade / exit roles, the no_trade baseline bracket).

THE REPLAY (computed, never measured; conservative where a bar cannot say what came first)
* forward bars = bars that OPEN at or after ``info_cutoff_at`` (nothing the packet could not see);
* entry: ``market`` fills at the first forward bar's open; ``limit`` (long: low <= level) and
  ``stop`` (long: high >= level) fill at the level, or at the open when the bar gaps through it,
  within ``good_till_bars`` -- else ``expired_unfilled`` (every number null);
* from the fill bar on, up to ``horizon_bars`` bars: a bar touching the stop exits at the stop, one
  touching the target exits at the target, a bar touching BOTH is taken as the stop (the pessimistic
  order, so a replay never flatters the desk); neither by the horizon exits at that bar's close;
* R = the proposal's own planned risk |entry.level - stop|; ``net_r`` = side * (exit - fill) / R minus
  the round-trip cost in R from ``execution_costs.roundtrip_cost_r`` with the venue-aware policy the
  scan builder uses (``desk_scan_packet.cost_policy``: fee + slippage + funding over the hold);
* ``mae_r`` / ``mfe_r`` from bar extremes after the fill (gross), ``giveback_r`` = mfe - gross exit R.

``no_trade`` / ``watch_note`` rows get ONE ``not_computable`` row naming why: their label is the best
baseline bracket from the same packet (design § 8.1), priced by DESK-20 on the DESK-7 harness. A
decision whose horizon has not elapsed, or whose candles could not be read, gets NO row this run
(could-not-look is retried, never written as zero).

Exit: 0 ok (``written=N``) · 2 could not look (decisions unreadable).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "scripts" / "ci", ROOT / "scripts" / "ops"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import check_desk_records as cdr  # noqa: E402
import desk_scan_packet as dsp  # noqa: E402

from src.runtime import execution_costs as xc  # noqa: E402

NO_TRADE_REASON = ("no_trade/watch_note label is the best baseline bracket from the same packet (design § 8.1); "
                   "priced by DESK-20 on the DESK-7 harness, not built yet")
Bar = dict[str, float]


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _r4(x: float | None) -> float | None:
    return None if x is None else round(float(x), 4)


def replay(pr: dict, cutoff: datetime, bars: Sequence[Bar], cost: Callable[..., float]) -> dict | None:
    """Replay one proposal. None = not decidable yet (horizon or good-till window not elapsed)."""
    sec = dsp.TF_SECONDS[pr["timeframe"]]
    fwd = [b for b in bars if b["time"] >= cutoff.timestamp()]
    long_ = pr["side"] == "long"
    e, sl, tp = pr["entry"]["level"], pr["stop"]["level"], pr["tp"]["level"]
    risk = abs(e - sl)
    if risk <= 0:
        return {"kind": "not_computable", "reason": "proposal risk |entry - stop| is zero"}
    fill_i, fill = None, None
    for i, b in enumerate(fwd[: pr["entry"]["good_till_bars"]]):
        t = pr["entry"]["type"]
        if t == "market":
            fill_i, fill = i, b["open"]
        elif t == "limit" and (b["low"] <= e if long_ else b["high"] >= e):
            fill_i, fill = i, (min(b["open"], e) if long_ else max(b["open"], e))
        elif t == "stop" and (b["high"] >= e if long_ else b["low"] <= e):
            fill_i, fill = i, (max(b["open"], e) if long_ else min(b["open"], e))
        if fill_i is not None:
            break
    if fill_i is None:
        if len(fwd) < pr["entry"]["good_till_bars"]:
            return None
        return {"kind": "expired_unfilled"}
    path = fwd[fill_i: fill_i + pr["horizon_bars"]]
    sgn = 1.0 if long_ else -1.0
    exit_px, reason, held = None, None, 0
    mae = mfe = 0.0
    for b in path:
        held += 1
        hi, lo = sgn * (b["high"] - fill) / risk, sgn * (b["low"] - fill) / risk
        mfe, mae = max(mfe, hi, lo), min(mae, hi, lo)
        hit_sl = b["low"] <= sl if long_ else b["high"] >= sl
        hit_tp = b["high"] >= tp if long_ else b["low"] <= tp
        if hit_sl:  # both in one bar -> the stop: the pessimistic order
            exit_px, reason = sl, "sl_hit"
            break
        if hit_tp:
            exit_px, reason = tp, "tp_hit"
            break
    if exit_px is None:
        if len(path) < pr["horizon_bars"]:
            return None
        exit_px, reason = path[-1]["close"], "horizon"
    gross = sgn * (exit_px - fill) / risk
    c = cost(entry=fill, exit_price=exit_px, risk=risk, hold_hours=held * sec / 3600.0)
    return {"kind": "replayed", "net_r": gross - c, "mae_r": mae, "mfe_r": mfe,
            "giveback_r": max(0.0, mfe - gross), "bars_held": held, "close_reason": reason}


def _cost_fn(symbol: str) -> Callable[..., float]:
    fee, slip, fund = dsp.cost_policy(symbol)

    def f(**kw) -> float:
        return xc.roundtrip_cost_r(fee_bps_roundtrip=fee, slippage_bps_roundtrip=slip,
                                   funding_bps_per_window=fund, **kw)["total_cost_r"]
    return f


def outcome_row(d: dict, res: dict, now: datetime, policy: str | None) -> dict:
    oid = "DO-" + d["decision_id"][3:]
    nums = {k: _r4(res.get(k)) for k in ("net_r", "mae_r", "mfe_r", "giveback_r")}
    return {"schema_version": 2, "outcome_id": oid, "decision_id": d["decision_id"], "kind": res["kind"],
            "account_id": None, "order_package_id": None, "trade_id": None, "computed_at": _iso(now),
            **nums, "bars_held": res.get("bars_held"), "close_reason": res.get("close_reason"),
            "provenance": "computed", "net_of_full_cost_stack": res["kind"] == "replayed",
            "cost_policy": policy if res["kind"] == "replayed" else None, "reason": res.get("reason")}


BASELINE_MIN_N = 100  # the packet's own n_floor: an alternative priced on fewer pairs is not a baseline pick


def baseline_pick(d: dict, packet: dict) -> dict | None:
    """The bracket a baseline would have taken from this packet (design § 8.1): the packet's own highest-EV
    ``propose_entry`` alternative by its BASE-RATE net mean R, taken only if that EV is > 0 on n >= BASELINE_MIN_N pairs
    (point in time: chosen from information the desk had, never by hindsight). None = the baseline stays flat.
    Raises ValueError when the pick cannot be tied to a (timeframe, horizon) history row (so it is NOT written as 0)."""
    cands = [a for a in d.get("alternatives") or []
             if a.get("action") == "propose_entry" and a.get("mean_r") is not None and a.get("symbol") and a.get("side")]
    cands = [a for a in cands if (a.get("n") or 0) >= BASELINE_MIN_N]
    if not cands:
        return None
    best = max(cands, key=lambda a: a["mean_r"])
    if best["mean_r"] <= 0:
        return None
    rows = [r for r in (packet.get("history") or {}).get("rows") or []
            if r.get("symbol") == best["symbol"] and r.get("side") == best["side"]
            and r.get("mean_r") is not None and abs(r["mean_r"] - best["mean_r"]) < 1e-5]
    if len(rows) != 1:
        raise ValueError(f"alternative {best['symbol']} {best['side']} mean_r {best['mean_r']} matches {len(rows)} history rows")
    return {"symbol": best["symbol"], "side": best["side"], "timeframe": rows[0]["timeframe"],
            "horizon_bars": int(rows[0]["horizon_bars"]), "base_rate_mean_r": best["mean_r"]}


def baseline_replay(pick: dict, cutoff: datetime, bars: Sequence[Bar], now: datetime) -> dict | None:
    """Realised value of the base-rate quantity itself: R = side * (close[t+h] - close[t]) / ATR14[t] - round-trip cost,
    with t the last bar closed at or before the cutoff (exactly ``desk_scan_packet.base_rates``). None = close[t+h]
    is not closed yet (retried, never written)."""
    tf, h = pick["timeframe"], pick["horizon_bars"]
    sec = dsp.TF_SECONDS[tf]
    bs = sorted({b["time"]: b for b in bars}.values(), key=lambda b: b["time"])
    t = max((i for i, b in enumerate(bs) if b["time"] + sec <= cutoff.timestamp()), default=None)
    if t is None:
        return {"kind": "not_computable", "reason": "baseline: no closed bar before the cutoff in the candle read"}
    atr = dsp.atr_series(bs)[t]
    if not atr or atr <= 0:
        return {"kind": "not_computable", "reason": "baseline: ATR14 at the cutoff bar is unavailable"}
    if t + h >= len(bs) or bs[t + h]["time"] + sec > now.timestamp():
        return None
    c0, c1 = bs[t]["close"], bs[t + h]["close"]
    sgn = 1.0 if pick["side"] == "long" else -1.0
    cost = _cost_fn(pick["symbol"])(entry=c0, exit_price=c1, risk=atr, hold_hours=h * sec / 3600.0)
    gross = sgn * (c1 - c0) / atr
    path = bs[t + 1: t + h + 1]
    exc = [sgn * (b["close"] - c0) / atr for b in path]
    mfe, mae = max([0.0, *exc]), min([0.0, *exc])
    return {"kind": "replayed", "net_r": gross - cost, "mae_r": mae, "mfe_r": mfe, "giveback_r": max(0.0, mfe - gross),
            "bars_held": h, "close_reason": f"baseline_h{h}"}


def run_baseline(decisions: Path, outcomes: Path, packets: Path, candles: Callable[[str, str], list[Bar] | None],
                 now: datetime | None = None) -> dict[str, object]:
    """DESK-20: price every ``no_trade`` / ``watch_note`` decision whose only outcome is the unpriced not_computable row.
    The label is the baseline's realised R (``baseline_pick`` + ``baseline_replay``) or an explicit flat 0.0 when the
    baseline would not have traded. It is APPENDED as a new ``replayed`` row (``DO-<id>-bl``, close_reason baseline_*);
    the original not_computable row is never edited (append-only)."""
    if not decisions.exists() or not outcomes.exists():
        return {"state": "could_not_look", "reason": "decisions or outcomes missing"}
    now = now or datetime.now(timezone.utc)
    _memo: dict[tuple[str, str], list[Bar] | None] = {}

    def _candles(sym: str, tf: str) -> list[Bar] | None:  # one candle read per (symbol, timeframe) per run: the live VM serves it
        if (sym, tf) not in _memo:
            _memo[(sym, tf)] = candles(sym, tf)
        return _memo[(sym, tf)]

    prior: dict[str, list[dict]] = {}
    for _, r, err in cdr._rows(outcomes):
        if not err and isinstance(r, dict):
            prior.setdefault(r["decision_id"], []).append(r)
    new, waiting, skipped = [], [], {}
    for _, d, err in cdr._rows(decisions):
        if err or not isinstance(d, dict) or d.get("role") != "entry_generation" or d.get("action") == "propose_entry":
            continue
        ocs = prior.get(d["decision_id"]) or []
        if not ocs or any(o["kind"] == "replayed" for o in ocs) or any(o.get("reason") != NO_TRADE_REASON for o in ocs):
            continue  # only the unpriced no_trade/watch_note rows (mechanics probes etc. keep their own reason)
        cutoff = cdr._ts(d["info_cutoff_at"])
        pf = packets / f"{d['packet_id']}.json"
        if not pf.exists():
            skipped["packet_missing"] = skipped.get("packet_missing", 0) + 1
            continue
        try:
            pick = baseline_pick(d, json.loads(pf.read_text()))
        except ValueError as e:
            new.append(outcome_row(d, {"kind": "not_computable", "reason": f"baseline: {e}"[:200]}, now, None))
            new[-1]["outcome_id"] += "-bl"
            continue
        if pick is None:
            res, policy = {"kind": "replayed", "net_r": 0.0, "mae_r": 0.0, "mfe_r": 0.0, "giveback_r": 0.0, "bars_held": 0,
                           "close_reason": "baseline_flat"}, "baseline stays flat: no alternative with positive base-rate EV on n >= %d; R = 0 by definition, no cost" % BASELINE_MIN_N
        else:
            bars = _candles(pick["symbol"], pick["timeframe"])
            if not bars:
                waiting.append(d["decision_id"])
                continue
            res = baseline_replay(pick, cutoff, bars, now)
            if res is None:
                waiting.append(d["decision_id"])
                continue
            fee, slip, fund = dsp.cost_policy(pick["symbol"])
            policy = ("baseline %s %s h%d forward R (desk_scan_packet.base_rates definition); execution_costs.roundtrip_cost_r "
                      "fee %.2f + slippage %.2f bps rt, funding %.2f bps/window" % (pick["symbol"], pick["side"], pick["horizon_bars"], fee, slip, fund))
        row = outcome_row(d, res, now, policy)
        row["outcome_id"] += "-bl"
        if res["kind"] == "replayed":
            row["net_of_full_cost_stack"], row["cost_policy"] = True, policy
        new.append(row)
    if new:
        text = outcomes.read_text()
        sep = "" if text.endswith("\n") else "\n"
        outcomes.write_text(text + sep + "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in new))
    return {"state": "ok", "written": len(new), "waiting": waiting, "skipped": skipped,
            "by_kind": {k: sum(1 for r in new if r["kind"] == k) for k in {r["kind"] for r in new}}}


def run(decisions: Path, outcomes: Path, candles: Callable[[str, str], list[Bar] | None],
        now: datetime | None = None) -> dict[str, object]:
    if not decisions.exists():
        return {"state": "could_not_look", "reason": f"{decisions} missing"}
    now = now or datetime.now(timezone.utc)
    done = {r.get("decision_id") for _, r, err in cdr._rows(outcomes) if not err and isinstance(r, dict)} \
        if outcomes.exists() else set()
    new, waiting = [], []
    for _, d, err in cdr._rows(decisions):
        if err or not isinstance(d, dict) or d.get("role") != "entry_generation" or d["decision_id"] in done:
            continue
        cutoff = cdr._ts(d["info_cutoff_at"])
        if now <= cutoff:
            continue
        if d["action"] != "propose_entry":
            new.append(outcome_row(d, {"kind": "not_computable", "reason": NO_TRADE_REASON}, now, None))
            continue
        if d.get("basis") == "mechanics":  # DESK-18E probe: a mechanics test, not an edge sample -- never replayed into a scorer
            new.append(outcome_row(d, {"kind": "not_computable", "reason": "mechanics probe: excluded from edge replay"}, now, None))
            continue
        pr = d["proposal"]
        if pr["onboarding"] != "onboarded":
            new.append(outcome_row(d, {"kind": "not_computable", "reason": "onboarding pending: no priced candles"}, now, None))
            continue
        if pr["timeframe"] not in dsp.TF_SECONDS:
            new.append(outcome_row(d, {"kind": "not_computable", "reason": f"unknown timeframe {pr['timeframe']}"}, now, None))
            continue
        span = timedelta(seconds=dsp.TF_SECONDS[pr["timeframe"]] * (pr["entry"]["good_till_bars"] + pr["horizon_bars"]))
        if now < cutoff + timedelta(seconds=dsp.TF_SECONDS[pr["timeframe"]]):
            waiting.append(d["decision_id"])
            continue
        bars = candles(pr["symbol"], pr["timeframe"])
        if not bars:
            waiting.append(d["decision_id"])  # could not look: retried next run, never written
            continue
        closed = [b for b in bars if b["time"] + dsp.TF_SECONDS[pr["timeframe"]] <= now.timestamp()]
        res = replay(pr, cutoff, closed, _cost_fn(pr["symbol"]))
        if res is None:
            if now > cutoff + span + timedelta(days=2):
                res = {"kind": "not_computable", "reason": "forward candles missing past the horizon + 2 days"}
            else:
                waiting.append(d["decision_id"])
                continue
        policy = "execution_costs.roundtrip_cost_r with desk_scan_packet.cost_policy(%s): fee %.2f + slippage %.2f bps rt, funding %.2f bps/window" % (
            (pr["symbol"],) + tuple(dsp.cost_policy(pr["symbol"])))
        new.append(outcome_row(d, res, now, policy))
    if new:
        text = outcomes.read_text() if outcomes.exists() else ""
        sep = "" if (not text or text.endswith("\n")) else "\n"
        outcomes.write_text(text + sep + "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in new))
    return {"state": "ok", "written": len(new), "outcome_ids": [r["outcome_id"] for r in new], "waiting": waiting}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--decisions", type=Path, default=cdr.DECISIONS)
    ap.add_argument("--outcomes", type=Path, default=cdr.OUTCOMES)
    ap.add_argument("--price-baseline", action="store_true",
                    help="DESK-20: price the unpriced no_trade/watch_note decisions (baseline bracket, design 8.1)")
    ap.add_argument("--packets", type=Path, default=cdr.PACKETS)
    a = ap.parse_args(argv)
    if a.price_baseline:
        res = run_baseline(a.decisions, a.outcomes, a.packets, lambda s, tf: dsp.candles_from_api([s], tf).get(s))
        print(json.dumps(res, indent=2))
        return 0 if res["state"] == "ok" else 2
    res = run(a.decisions, a.outcomes, lambda s, tf: dsp.candles_from_api([s], tf).get(s))
    print(json.dumps(res, indent=2))
    return 0 if res["state"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
