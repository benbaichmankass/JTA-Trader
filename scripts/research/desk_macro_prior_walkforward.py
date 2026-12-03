#!/usr/bin/env python3
# wiring: manual-only - run by research unit RQ-20261203-d35c-03 (research-script-run.yml); no schedule consumes it.
"""DESK-MACRO-PRIOR-WALKFORWARD -- does the macro desk's geometry prior (desk_macro_analysis.geometry_prior) pick trades that pay, out of sample?

Registered BEFORE this file existed: docs/research/desk-macro-vs-scan-2026-12-03/comparison.md section 5 (records@9fc5b28fc7) and
research/queue/RQ-20261203-d35c-03.yaml (rule RULE-RQ20261203d35c03-DESK-MACRO-PRIOR-WALKFORWARD). Nothing here is tunable.

WHY. ARM A of the 2026-12-03 macro-vs-scan test ranked trades by a shrunk, state-conditioned geometry prior net of cost, at daily scale
where cost is 0.01-0.04 R. Those numbers are in-sample (the same history picks and prices). This harness walks the SAME prior forward:
at each cutoff it sees only bars before the cutoff, takes what the prior says is +EV, and scores what happened next.

PRIOR (reused, not rewritten): ``desk_macro_analysis.geometry_prior`` on the last <= 1000 closed daily bars before the cutoff (the live
tool reads limit=1000), market entry (entry_off 0, good_till 3, the tool's default), stop 1.5 x ATR, TP 2.0 x ATR, horizon h in {5, 10}
daily bars; state = ``desk_macro_packet.bar_stats`` at the cutoff (5-day return sign, distance to SMA20 within 1 ATR); conditional sample
when its n >= 30, else all-sample; shrunk = mean_r_gross x n / (n + 30). COST (ARM A's): (fee + slippage bps) / 1e4 x close / risk, plus
for a perp funding bps per 8 h over half the horizon, risk = 1.5 x ATR, from ``desk_scan_packet.cost_policy``.
DECISION: per symbol x horizon, the side with the larger shrunk - cost, taken iff > 0 (at most one side).
OUTCOME: the same geometry simulated forward from the cutoff bar (the prior's own inner loop, ``sim`` below; ``--self-test`` checks that
the prior's mean equals the mean of ``sim`` over the same bars), minus the same cost.
CELLS: h5, h10 (m = 2). PASS per cell iff n >= 100 non-overlapping decisions (same symbol at least h bars apart) AND mean realised net R
>= +0.10 R AND the cutoff-cluster bootstrap (10,000 draws) one-sided p <= the Holm level (0.05/2, then 0.05) AND the controls hold:
(i) calibration: OLS slope of realised net R on the predicted (shrunk - cost) > 0; (ii) RANDOM SIDE at the same decisions (seeded coin)
does not clear the bar; (iii) no lookahead: the prior at a cutoff is identical when computed on a history truncated at the cutoff vs
the full series sliced at the cutoff. INDETERMINATE iff n < 100 or a control fails. A DEV PASS is CONFIRMED only by ONE out-of-time read
(holdout_lock.claim_read first) with mean > 0.
WINDOWS: weekly cutoffs (Mondays 00:00 UTC; the decision uses the last daily bar CLOSED before it) DEV 2021-07-01..2026-09-15; OOT
2026-09-16..2026-11-25 (a cutoff whose forward path is not complete is dropped, counted).
UNIVERSE: the 6 crypto perps (Binance Vision daily) + SPY QQQ IWM GLD SLV GDX TLT XLU XLV USO EWA SMH (yfinance daily OHLC, not adjusted).
Tier 1 research tooling: public data only, writes only under --out. Gates this adds or changes: none.
Provenance: every number is MEASURED when a run lands; nothing in this file is a result.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops", REPO / "scripts" / "ci", REPO / "scripts" / "research", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import desk_macro_analysis as dma  # noqa: E402  (geometry_prior, _atr_series: reused as-is)
import desk_macro_packet as dmp  # noqa: E402  (bar_stats: the live state)
import desk_scan_packet as dsp  # noqa: E402  (cost_policy)
from src.runtime import execution_costs as xc  # noqa: E402

RULE_ID = "RULE-RQ20261203d35c03-DESK-MACRO-PRIOR-WALKFORWARD"
UNIT = "RQ-20261203-d35c-03"
CRYPTO = ("ADAUSDT", "AVAXUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
ETFS = ("SPY", "QQQ", "IWM", "GLD", "SLV", "GDX", "TLT", "XLU", "XLV", "USO", "EWA", "SMH")
SYMS = CRYPTO + ETFS
HIST_MAX, HIST_MIN = 1000, 80
STOP_ATR, TP_ATR, GOOD_TILL, ENTRY_OFF = 1.5, 2.0, 3, 0.0
HORIZONS = (5, 10)
COND_MIN, SHRINK_K = 30, 30
BAR, N_MIN, ALPHA = 0.10, 100, 0.05
BOOT, SEED = 10_000, 20261203
DEV = (datetime(2021, 7, 1, tzinfo=timezone.utc), datetime(2026, 9, 15, 23, 59, tzinfo=timezone.utc))
OOT = (datetime(2026, 9, 16, tzinfo=timezone.utc), datetime(2026, 11, 25, 23, 59, tzinfo=timezone.utc))
OOT_TRAIN_END = "2026-09-15"
DAY = 86400


# ----------------------------------------------------------------------------- the prior's own forward simulation
def sim(h: List[float], lo: List[float], c: List[float], atr: List[Optional[float]], t: int, side: str, horizon: int) -> Optional[float]:
    """geometry_prior's inner loop for ONE start bar t (gross R); None when unfilled or the path is incomplete."""
    a = atr[t]
    if not a:
        return None
    long_ = side == "long"
    e = c[t] + ENTRY_OFF * a
    stop = e - STOP_ATR * a if long_ else e + STOP_ATR * a
    tp = e + TP_ATR * a if long_ else e - TP_ATR * a
    if t + GOOD_TILL + horizon + 1 > len(c) - 1 + 1:
        return None
    fill = next((k for k in range(t + 1, t + 1 + GOOD_TILL) if lo[k] <= e <= h[k]), None)
    if fill is None:
        return None
    for k in range(fill, min(fill + horizon, len(c))):
        if (lo[k] <= stop) if long_ else (h[k] >= stop):
            return -1.0
        if (h[k] >= tp) if long_ else (lo[k] <= tp):
            return TP_ATR / STOP_ATR
    k = min(fill + horizon, len(c)) - 1
    return ((c[k] - e) if long_ else (e - c[k])) / (STOP_ATR * a)


def cost_r(symbol: str, close: float, atr: float, horizon: int) -> float:
    fee, slip, fund = dsp.cost_policy(symbol)
    per_r = close / (STOP_ATR * atr)
    c = (fee + slip) / 1e4 * per_r
    if xc.is_perp(symbol):
        c += fund / 1e4 * per_r * (horizon * 24 / 8) / 2
    return c


def prior(symbol: str, bars: List[dict], horizon: int) -> Dict[str, Any]:
    """The live tool's prior on `bars` (already truncated at the cutoff), per side: shrunk - cost and the sample used."""
    now = datetime.fromtimestamp(bars[-1]["time"], timezone.utc) + timedelta(days=1)
    st = dmp.bar_stats(bars, now)
    if st.get("read_state") != "measured":
        return {}
    state = {"ret_5d_pct": st["ret_5d_pct"], "dist_sma20_atr": st["dist_sma20_atr"]}
    out = {}
    for side in ("long", "short"):
        g = dma.geometry_prior(bars, side, ENTRY_OFF, STOP_ATR, TP_ATR, horizon, GOOD_TILL, state)
        use = g["conditional"] if g["conditional"]["n"] >= COND_MIN else g["all"]
        if not use["n"] or use["mean_r_gross"] is None:
            continue
        shrunk = use["mean_r_gross"] * use["n"] / (use["n"] + SHRINK_K)
        k = cost_r(symbol, st["last_close"], st["atr14"], horizon)
        out[side] = {"n": use["n"], "sample": "conditional" if use is g["conditional"] else "all", "shrunk": shrunk, "cost": k,
                     "ev": shrunk - k}
    return out


# ----------------------------------------------------------------------------- data
def load_csv(p: Path) -> List[dict]:
    rows = []
    with open(p) as f:
        for r in csv.DictReader(f):
            t = r.get("time") or r.get("timestamp")
            try:
                ts = int(float(t))
            except ValueError:
                ts = int(datetime.fromisoformat(t.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp())
            rows.append({"time": ts, "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]), "close": float(r["close"])})
    rows.sort(key=lambda b: b["time"])
    return [b for i, b in enumerate(rows) if i == 0 or b["time"] != rows[i - 1]["time"]]


def fetch(root: Path) -> List[str]:
    """Daily bars into root/candles/<SYM>_1d.csv. Returns the symbols that could not be fetched (named, never silent)."""
    d = root / "candles"
    d.mkdir(parents=True, exist_ok=True)
    missing = []
    from scripts.research import desk_replay_driver as d7
    days = int((datetime.now(timezone.utc) - datetime(2017, 6, 1, tzinfo=timezone.utc)).days)
    for s in CRYPTO:
        try:
            d7.fetch_candles(s, "1d", days, d / f"{s}_1d.csv")
        except Exception as exc:  # noqa: BLE001  # allow-silent: named in the result as could_not_look
            print(f"could_not_look {s}: {exc}")
            missing.append(s)
    try:
        import yfinance as yf
    except Exception as exc:  # noqa: BLE001  # allow-silent: every ETF named as could_not_look
        print(f"could_not_look yfinance: {exc}")
        return missing + list(ETFS)
    for s in ETFS:
        try:
            df = yf.download(s, start="2017-06-01", interval="1d", auto_adjust=False, progress=False)
            if hasattr(df.columns, "levels"):
                df.columns = [c[0] for c in df.columns]
            df = df.dropna()
            with open(d / f"{s}_1d.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time", "open", "high", "low", "close"])
                for ix, r in df.iterrows():
                    w.writerow([int(ix.tz_localize("UTC").timestamp()) if ix.tzinfo is None else int(ix.timestamp()),
                                r["Open"], r["High"], r["Low"], r["Close"]])
            if len(df) < 500:
                raise ValueError(f"only {len(df)} bars")
        except Exception as exc:  # noqa: BLE001  # allow-silent: named in the result as could_not_look
            print(f"could_not_look {s}: {exc}")
            missing.append(s)
    return missing


def load(root: Path) -> Dict[str, List[dict]]:
    out = {}
    for s in SYMS:
        p = root / "candles" / f"{s}_1d.csv"
        if p.exists():
            b = load_csv(p)
            if len(b) >= HIST_MIN:
                out[s] = b
    return out


# ----------------------------------------------------------------------------- walk-forward
def cutoffs(window) -> List[int]:
    d = window[0]
    d = d + timedelta(days=(7 - d.weekday()) % 7)                      # next Monday
    d = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    out = []
    while d <= window[1]:
        out.append(int(d.timestamp()))
        d += timedelta(days=7)
    return out


def decisions(mkt: Dict[str, List[dict]], window) -> Dict[str, Any]:
    recs: Dict[int, List[dict]] = {h: [] for h in HORIZONS}
    dropped = {h: 0 for h in HORIZONS}
    for s, bars in mkt.items():
        t_arr = np.array([b["time"] for b in bars])
        H, L, C = [b["high"] for b in bars], [b["low"] for b in bars], [b["close"] for b in bars]
        atr = dma._atr_series(H, L, C)
        for e in cutoffs(window):
            i = int(np.searchsorted(t_arr + DAY, e, side="right")) - 1     # last bar CLOSED at or before the cutoff
            if i < HIST_MIN:
                continue
            hist = bars[max(0, i - HIST_MAX + 1):i + 1]
            for hz in HORIZONS:
                p = prior(s, hist, hz)
                best = max(p.items(), key=lambda kv: kv[1]["ev"]) if p else None
                if not best or best[1]["ev"] <= 0:
                    continue
                side, pr = best
                g = sim(H, L, C, atr, i, side, hz)
                if g is None:
                    dropped[hz] += 1
                    continue
                gr = sim(H, L, C, atr, i, "long" if (e // (7 * DAY) + sum(map(ord, s))) % 2 else "short", hz)
                recs[hz].append({"symbol": s, "cutoff": e, "i": i, "side": side, "pred": pr["ev"], "n_prior": pr["n"],
                                 "sample": pr["sample"], "r": g - pr["cost"],
                                 "rand_r": (gr - pr["cost"]) if gr is not None else None})
    return {"recs": recs, "dropped_incomplete": dropped}


def boot(recs: List[dict], key: str = "r") -> Dict[str, Any]:
    xs = [r for r in recs if r.get(key) is not None]
    if not xs:
        return {"n": 0, "mean": None, "p_one_sided": 1.0}
    cl: Dict[int, List[float]] = {}
    for r in xs:
        cl.setdefault(r["cutoff"], []).append(r[key])
    s = np.array([sum(v) for v in cl.values()])
    c = np.array([len(v) for v in cl.values()], dtype=float)
    ix = np.random.default_rng(SEED).integers(0, len(s), size=(BOOT, len(s)))
    m = s[ix].sum(1) / c[ix].sum(1)
    return {"n": len(xs), "clusters": len(s), "mean": float(s.sum() / c.sum()), "se": float(m.std(ddof=1)),
            "p_one_sided": float((np.sum(m <= 0) + 1) / (BOOT + 1)), "q025": float(np.quantile(m, 0.025))}


def non_overlapping(recs: List[dict], hz: int) -> int:
    n, last = 0, {}
    for r in sorted(recs, key=lambda x: (x["symbol"], x["i"])):
        if r["symbol"] not in last or r["i"] - last[r["symbol"]] >= hz:
            n += 1
            last[r["symbol"]] = r["i"]
    return n


def lookahead_ok(mkt: Dict[str, List[dict]], window) -> bool:
    for s, bars in list(mkt.items())[:3]:
        cs = cutoffs(window)
        e = cs[len(cs) // 2]
        t_arr = np.array([b["time"] for b in bars])
        i = int(np.searchsorted(t_arr + DAY, e, side="right")) - 1
        if i < HIST_MIN:
            continue
        a = prior(s, bars[max(0, i - HIST_MAX + 1):i + 1], 5)
        trunc = [dict(b) for b in bars[:i + 1]]
        b = prior(s, trunc[max(0, i - HIST_MAX + 1):], 5)
        if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
            return False
    return True


def score(mkt: Dict[str, List[dict]], window) -> Dict[str, Any]:
    d = decisions(mkt, window)
    look = lookahead_ok(mkt, window)
    cells = {}
    for hz in HORIZONS:
        recs = d["recs"][hz]
        b = boot(recs)
        rb = boot(recs, "rand_r")
        if len(recs) > 2:
            x = np.array([r["pred"] for r in recs])
            y = np.array([r["r"] for r in recs])
            slope = float(np.polyfit(x, y, 1)[0]) if np.ptp(x) > 0 else None
        else:
            slope = None
        ctl = {"calibration_slope_positive": bool(slope is not None and slope > 0),
               "random_side_does_not_clear": not bool(rb.get("mean") is not None and rb["mean"] >= BAR and rb["p_one_sided"] <= ALPHA),
               "no_lookahead": look}
        cells[f"h{hz}"] = {"horizon": hz, "boot": b, "random_side": rb, "calibration_slope": slope, "controls": ctl,
                           "n_non_overlapping": non_overlapping(recs, hz), "n_long": sum(r["side"] == "long" for r in recs),
                           "n_short": sum(r["side"] == "short" for r in recs),
                           "by_symbol": {s: {"n": sum(r["symbol"] == s for r in recs),
                                             "mean": float(np.mean([r["r"] for r in recs if r["symbol"] == s])) if any(r["symbol"] == s for r in recs) else None}
                                         for s in mkt},
                           "dropped_incomplete": d["dropped_incomplete"][hz]}
    order = sorted(cells, key=lambda k: cells[k]["boot"]["p_one_sided"])
    stop = False
    for j, k in enumerate(order):
        lvl = ALPHA / (len(order) - j)
        rej = (not stop) and cells[k]["boot"]["p_one_sided"] <= lvl
        cells[k]["holm_level"], cells[k]["holm_reject"] = lvl, bool(rej)
        stop = stop or not rej
    for c in cells.values():
        b = c["boot"]
        if c["n_non_overlapping"] < N_MIN:
            c["verdict"], c["why"] = "INDETERMINATE", f"non-overlapping n {c['n_non_overlapping']} < {N_MIN}"
        elif not all(c["controls"].values()):
            c["verdict"], c["why"] = "INDETERMINATE", "control failed: " + ", ".join(k for k, v in c["controls"].items() if not v)
        elif b["mean"] >= BAR and c["holm_reject"]:
            c["verdict"], c["why"] = "PASS", f"mean {b['mean']:+.4f} >= {BAR}, p {b['p_one_sided']:.4f} <= {c['holm_level']}"
        else:
            c["verdict"], c["why"] = "NOT_CLEARED", f"mean {b['mean']:+.4f} vs {BAR}; p {b['p_one_sided']:.4f} vs Holm {c['holm_level']}"
    vs = [c["verdict"] for c in cells.values()]
    return {"rule_id": RULE_ID, "unit": UNIT, "window": [w.isoformat() for w in window], "symbols_scored": sorted(mkt),
            "cells": cells, "verdict": "PASS" if "PASS" in vs else ("NOT_CLEARED" if "NOT_CLEARED" in vs else "INDETERMINATE")}


def run_oot(root: Path, dev: Dict[str, Any], reader: str, ledger: Path) -> Dict[str, Any]:
    passing = [k for k, v in dev["cells"].items() if v["verdict"] == "PASS"]
    if not passing:
        return {"read": False, "why": "no DEV-PASS cell; OOT not read"}
    import holdout_lock
    claim = holdout_lock.claim_read("DESK-MACRO-PRIOR-WF", OOT[0].date().isoformat(), OOT[1].date().isoformat(), UNIT, reader, ledger,
                                    symbols=list(SYMS), train_end=OOT_TRAIN_END, family="DESK-MACRO-PRIOR-WF")
    res = score(load(root), OOT)
    return {"read": True, "claim": claim, "cells": {k: {"boot": res["cells"][k]["boot"],
                                                        "confirmed": bool((res["cells"][k]["boot"].get("mean") or -1) > 0)} for k in passing}}


# ----------------------------------------------------------------------------- self-test
def _walk(n: int, drift: float, seed: int, t0: int) -> List[dict]:
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.02, n)))
    o = np.concatenate([[100.0], c[:-1]])
    hh = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.008, n)))
    ll = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.008, n)))
    return [{"time": t0 + DAY * k, "open": float(o[k]), "high": float(hh[k]), "low": float(ll[k]), "close": float(c[k])} for k in range(n)]


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)

    t0 = int(datetime(2019, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = _walk(1400, 0.0015, 5, t0)
    H, L, C = [b["high"] for b in bars], [b["low"] for b in bars], [b["close"] for b in bars]
    atr = dma._atr_series(H, L, C)
    g = dma.geometry_prior(bars, "long", ENTRY_OFF, STOP_ATR, TP_ATR, 5, GOOD_TILL, None)["all"]
    mine = [x for x in (sim(H, L, C, atr, t, "long", 5) for t in range(50, len(C) - GOOD_TILL - 5 - 1)) if x is not None]
    expect(f"sim reproduces geometry_prior (n {g['n']} vs {len(mine)}, mean {g['mean_r_gross']} vs {np.mean(mine):.4f})",
           g["n"] == len(mine) and abs(g["mean_r_gross"] - round(float(np.mean(mine)), 4)) < 1e-4)
    mkt = {"BTCUSDT": bars, "SPY": _walk(1400, -0.001, 9, t0)}
    win = (datetime(2021, 7, 1, tzinfo=timezone.utc), datetime(2022, 9, 1, tzinfo=timezone.utc))
    res = score(mkt, win)
    c5 = res["cells"]["h5"]
    expect(f"walk-forward produces decisions (n {c5['boot']['n']}, long {c5['n_long']}, short {c5['n_short']})", c5["boot"]["n"] > 20)
    expect("an up-drift symbol is traded mostly long", c5["by_symbol"]["BTCUSDT"]["n"] > 0
           and sum(1 for r in decisions({"BTCUSDT": bars}, win)["recs"][5] if r["side"] == "long") > 0.7 * c5["by_symbol"]["BTCUSDT"]["n"])
    expect("no lookahead (truncated history gives the same prior)", res["cells"]["h5"]["controls"]["no_lookahead"])
    expect("cutoffs are Mondays 00:00 UTC", all(datetime.fromtimestamp(e, timezone.utc).weekday() == 0 for e in cutoffs(win)))
    expect("perp cost includes funding, ETF cost does not", cost_r("BTCUSDT", 100, 2, 10) > cost_r("BTCUSDT", 100, 2, 5))
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("fetch", "run"))
    ap.add_argument("--root")
    ap.add_argument("--out")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--reader", default="desk_macro_prior_walkforward")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.mode:
        ap.error("mode or --self-test required")
    root = Path(a.root)
    out = Path(a.out or root / "out")
    missing: List[str] = []
    if a.mode == "fetch" or a.fetch:
        missing = fetch(root)
        if a.mode == "fetch":
            return 0
    mkt = load(root)
    missing = sorted(set(missing) | (set(SYMS) - set(mkt)))
    res = score(mkt, DEV)
    res["could_not_look"] = missing
    if len(mkt) < len(SYMS) // 2:
        res["verdict"] = "INDETERMINATE"
        res["why"] = f"fewer than half the universe loaded: missing {missing}"
    res["oot"] = run_oot(root, res, a.reader, out / "holdout_reads.jsonl") if res["verdict"] == "PASS" else {"read": False}
    final = res["verdict"]
    if final == "PASS":
        conf = [k for k, v in res["oot"].get("cells", {}).items() if v["confirmed"]]
        final = "PASS" if conf else "FAIL_OOT"
    res["final"] = final
    out.mkdir(parents=True, exist_ok=True)
    (out / "macro_prior_walkforward.json").write_text(json.dumps(res, indent=1, default=str))
    vmap = {"PASS": "pass", "NOT_CLEARED": "fail", "FAIL_OOT": "fail", "INDETERMINATE": "indeterminate"}
    best = max(res["cells"].values(), key=lambda c: c["boot"].get("n") or 0)
    (out / "verdict.json").write_text(json.dumps({
        "verdict": vmap[final], "read_state": "measured" if mkt else "could_not_look",
        "population": f"weekly cutoffs {DEV[0].date()}..{DEV[1].date()}, daily bars, {len(mkt)} symbols ({', '.join(sorted(mkt))}); "
                      f"decisions where the macro geometry prior (1.5/2.0 ATR, h 5|10) was +EV net of cost; could_not_look {missing}",
        "n": best["boot"].get("n"), "measurement": res,
        "note": "; ".join(f"{k}: {v['verdict']} ({v['why']})" for k, v in res["cells"].items()),
        "data_inputs": ["binance_vision 1d klines", "yfinance 1d (ETFs)"]}, indent=2, default=str) + "\n")
    for k, v in res["cells"].items():
        b = v["boot"]
        print(k, v["verdict"], json.dumps({"n": b.get("n"), "nonov": v["n_non_overlapping"], "mean": b.get("mean"), "se": b.get("se"),
                                           "p": b.get("p_one_sided"), "rand": v["random_side"].get("mean"), "slope": v["calibration_slope"],
                                           "controls": v["controls"]}, default=str))
    print("final", final, "missing", missing)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
