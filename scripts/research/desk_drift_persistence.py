#!/usr/bin/env python3
# wiring: manual-only - run by research unit RQ-20261203-d35c-01 (research-script-run.yml); no schedule consumes it.
"""DESK-DRIFT-PERSISTENCE -- does the scan packet's own positive base-rate row predict the next h 1h bars, net of cost?

Registered BEFORE this file existed: research/queue/RQ-20261203-d35c-01.yaml (rule RULE-RQ20261203d35c01-DESK-DRIFT-PERSISTENCE,
lane DESK-SCAN-ZERO-PROPOSALS-DIAG, 2026-12-03). This file is that rule made executable; nothing here is tunable.

WHY. Every non-probe desk proposal (29/29) traded WITH a positive base-rate row; from 2026-11-20 every scan wake (0/25) declined the
same kind of row as "drift, not timing". The packet carries nothing that settles the call (diagnosis records@376405c0fa
docs/research/desk-scan-zero-proposals-2026-12-03.md, section 2 C1). This harness settles it on disjoint data.

THE ROW (identical to the live packet): ``desk_scan_packet.base_rates`` over the WINDOW = 999 closed 1h bars before the cutoff (the live
builder reads ``/api/bot/candles?limit=1000``; MEASURED live n = 984 / 973 / 937 at h = 1 / 12 / 48 on packets 2026-11-19..12-03),
R = 1 x ATR14 (SMA of true range) at entry, net of ``execution_costs.roundtrip_cost_r`` (venue fee + resolve_cost_policy slippage + funding
over the hold). Computed here with prefix sums; ``--self-test`` and every run check it against ``base_rates`` itself on spot cutoffs.
CUTOFFS: every 4 h (00/04/08/12/16/20Z) in the window; the decision is at the last closed bar's close.
ARMS: A1 = the side whose h-bar row has mean_r > 0 and n >= 100 (both positive: larger; neither: no decision).
      A2 = A1 AND the close is within 0.6 ATR of the swing extreme on the entry side (short: 20-bar high; long: 20-bar low; the packet's
      swing block) AND >= 1.5 ATR from the opposite extreme.
OUTCOME: realised forward h-bar close-to-close net R in the row's own unit: sgn x (close[i+h] - close[i]) / ATR[i] - cost[i, h].
CELLS: A1-h12, A1-h48, A2-h12, A2-h48 (m = 4). BAR: mean >= +0.10 R (h 12) / +0.20 R (h 48). B0 = no trade = 0 R (decisive);
companion = random side (mean of long and short net R).
STATISTIC: weekly-cluster bootstrap of the mean (ISO week of the cutoff, all symbols together), 10,000 draws. One-sided p = share of
bootstrap means <= 0. PASS per cell iff non-overlapping n >= 100 AND mean >= bar AND the Holm step-down at alpha 0.05 over the 4 cells
rejects (step 1 = level 0.05/4: the cell's 1.25% bootstrap quantile > 0) AND the controls hold AND the cluster MDE (z(1-0.0125)+z(0.8)) x se
<= bar. INDETERMINATE iff non-overlapping n < 100, MDE > bar, or a control fails.
CONTROLS: (i) ORACLE (side = sign of the realised move) clears the bar; (ii) ANTI-ORACLE mean < 0; (iii) TIME-SHUFFLED: each decision takes
the side chosen at a random OTHER decision cutoff of the same symbol (200 draws) -- holds iff < 5% of draws reach the cell's bar (if it fails,
the effect is unconditional drift of the sample, not persistence of the row); (iv) the prefix-sum rows equal ``base_rates`` on 3 spot
cutoffs per symbol, and a decision recomputed on a history truncated at the cutoff is identical (no lookahead).
WINDOWS: DEV cutoffs 2021-07-01..2026-09-15; OOT 2026-09-16..2026-10-25, read ONLY for a DEV-PASS cell, through holdout_lock.claim_read
before any outcome (confirmed iff OOT mean > 0). 2026-10-26..2026-12-03 (the desk window that suggested the hypothesis) is never read.
Tier 1 research tooling: reads public Binance Vision candles, writes only under --out. Gates this adds or changes: none.
Provenance: every number is MEASURED when a run lands; nothing in this file is a result.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "ops", REPO / "scripts" / "ci", REPO / "scripts" / "research", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import desk_gen_replay_driver as gr  # noqa: E402  (Series, load_market: the certified 1h loader)
import desk_scan_packet as dsp  # noqa: E402  (base_rates, atr_series, cost_policy: the live packet's own code)
from src.runtime import execution_costs as xc  # noqa: E402

RULE_ID = "RULE-RQ20261203d35c01-DESK-DRIFT-PERSISTENCE"
UNIT = "RQ-20261203-d35c-01"
# ----------------------------------------------------------------------------- registered numbers (not tunable)
SYMS = ("ADAUSDT", "AVAXUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
WINDOW_BARS = 999
ATR_WARM = dsp.ATR_PERIOD                    # first window-local index with an ATR
HORIZONS = (12, 48)
BAR = {12: 0.10, 48: 0.20}
N_FLOOR_ROW = 100
N_MIN = 100
SWING_BARS = dsp.SWING_BARS
NEAR_ATR, ROOM_ATR = 0.6, 1.5
CUTOFF_EVERY_H = 4
DEV = (datetime(2021, 7, 1, tzinfo=timezone.utc), datetime(2026, 9, 15, 23, 59, tzinfo=timezone.utc))
OOT = (datetime(2026, 9, 16, tzinfo=timezone.utc), datetime(2026, 10, 25, 23, 59, tzinfo=timezone.utc))
EXCLUDED = (datetime(2026, 10, 26, tzinfo=timezone.utc), datetime(2026, 12, 3, 23, 59, tzinfo=timezone.utc))
FETCH_FROM = datetime(2021, 3, 1, tzinfo=timezone.utc)
ALPHA, M_CELLS, POWER = 0.05, 4, 0.8
BOOT_DRAWS, SHUFFLE_DRAWS, SHUFFLE_MAX_SHARE = 10_000, 200, 0.05
SEED = 20261203
SEC = 3600
CELLS = [(arm, h) for arm in ("A1", "A2") for h in HORIZONS]


def cell_name(arm: str, h: int) -> str:
    return f"{arm}-h{h}"


# ----------------------------------------------------------------------------- per-symbol arrays
class Sym:
    """Prefix sums of g = (c[t+h]-c[t])/atr[t] and cost[t,h] over bar index t, so a trailing base-rate row is O(1)."""

    def __init__(self, s: gr.Series):
        self.s = s
        n = len(s.c)
        self.g: Dict[int, np.ndarray] = {}
        self.cost: Dict[int, np.ndarray] = {}
        self.cg: Dict[int, np.ndarray] = {}
        self.cc: Dict[int, np.ndarray] = {}
        for h in HORIZONS:
            g = np.full(n, np.nan)
            cost = np.full(n, np.nan)
            for t in range(n - h):
                a = s.atr[t]
                if not (a > 0):
                    continue
                c0, c1 = float(s.c[t]), float(s.c[t + h])
                g[t] = (c1 - c0) / a
                cost[t] = xc.roundtrip_cost_r(entry=c0, exit_price=c1, risk=float(a), hold_hours=float(h),
                                              fee_bps_roundtrip=s.fee_bps, slippage_bps_roundtrip=s.slip_bps,
                                              funding_bps_per_window=s.fund_bps)["total_cost_r"]
            self.g[h], self.cost[h] = g, cost
            self.cg[h] = np.concatenate([[0.0], np.cumsum(np.nan_to_num(g))])
            self.cc[h] = np.concatenate([[0.0], np.cumsum(np.nan_to_num(cost))])

    def row(self, i: int, h: int) -> Optional[Dict[str, float]]:
        """The live row at last-closed index i: samples t in [i-W+1+ATR_WARM, i-h] (window-local ATR is the same SMA)."""
        lo, hi = i - WINDOW_BARS + 1 + ATR_WARM, i - h
        if i - WINDOW_BARS + 1 < 0 or hi < lo:
            return None
        n = hi - lo + 1
        if np.isnan(self.g[h][lo:hi + 1]).any():
            return None
        mg = (self.cg[h][hi + 1] - self.cg[h][lo]) / n
        mc = (self.cc[h][hi + 1] - self.cc[h][lo]) / n
        return {"n": n, "long": mg - mc, "short": -mg - mc}

    def outcome(self, i: int, h: int, sgn: float) -> Optional[float]:
        if i + h >= len(self.s.c) or np.isnan(self.g[h][i]):
            return None
        return sgn * float(self.g[h][i]) - float(self.cost[h][i])

    def location_ok(self, i: int, side: str) -> bool:
        w = slice(max(0, i - SWING_BARS + 1), i + 1)
        hi, lo, last, a = float(self.s.h[w].max()), float(self.s.l[w].min()), float(self.s.c[i]), float(self.s.atr[i])
        if not (a > 0):
            return False
        d_hi, d_lo = (hi - last) / a, (last - lo) / a
        return (d_hi <= NEAR_ATR and d_lo >= ROOM_ATR) if side == "short" else (d_lo <= NEAR_ATR and d_hi >= ROOM_ATR)


def choose(row: Optional[Dict[str, float]]) -> Optional[str]:
    if not row or row["n"] < N_FLOOR_ROW:
        return None
    pos = [(row[s], s) for s in ("long", "short") if row[s] > 0]
    return max(pos)[1] if pos else None


def cutoffs(window: Sequence[datetime]) -> List[int]:
    lo = int(window[0].timestamp()) // (CUTOFF_EVERY_H * SEC) * (CUTOFF_EVERY_H * SEC)
    if lo < int(window[0].timestamp()):
        lo += CUTOFF_EVERY_H * SEC
    return list(range(lo, int(window[1].timestamp()) + 1, CUTOFF_EVERY_H * SEC))


def iso_week(epoch: int) -> str:
    y, w, _ = datetime.fromtimestamp(epoch, timezone.utc).isocalendar()
    return f"{y}-W{w:02d}"


def decisions(syms: Dict[str, Sym], window: Sequence[datetime]) -> Dict[str, List[dict]]:
    out: Dict[str, List[dict]] = {cell_name(a, h): [] for a, h in CELLS}
    ex0, ex1 = int(EXCLUDED[0].timestamp()), int(EXCLUDED[1].timestamp())
    for sym, S in syms.items():
        for e in cutoffs(window):
            if ex0 <= e <= ex1:
                continue
            i = S.s.last_closed(e)
            if i < 0:
                continue
            for h in HORIZONS:
                row = S.row(i, h)
                side = choose(row)
                if side is None:
                    continue
                sgn = 1.0 if side == "long" else -1.0
                r = S.outcome(i, h, sgn)
                if r is None or i + h >= len(S.s.c) or S.s.t[i + h] + SEC > int(window[1].timestamp()) + 10 * 86400:
                    continue
                rec = {"symbol": sym, "cutoff": e, "i": i, "side": side, "r": r, "week": iso_week(e),
                       "row_mean_r": row[side], "rand_r": (S.outcome(i, h, 1.0) + S.outcome(i, h, -1.0)) / 2.0,
                       "oracle_r": S.outcome(i, h, 1.0 if S.g[h][i] > 0 else -1.0),
                       "anti_r": S.outcome(i, h, -1.0 if S.g[h][i] > 0 else 1.0)}
                out[cell_name("A1", h)].append(rec)
                if S.location_ok(i, side):
                    out[cell_name("A2", h)].append(rec)
    return out


# ----------------------------------------------------------------------------- statistics
def non_overlapping(recs: List[dict], h: int) -> int:
    n, last = 0, {}
    for r in sorted(recs, key=lambda x: (x["symbol"], x["i"])):
        if r["symbol"] not in last or r["i"] - last[r["symbol"]] >= h:
            n += 1
            last[r["symbol"]] = r["i"]
    return n


def cluster_boot(recs: List[dict], key: str = "r", draws: int = BOOT_DRAWS, seed: int = SEED) -> Dict[str, Any]:
    if not recs:
        return {"n": 0, "mean": None}
    weeks: Dict[str, List[float]] = {}
    for r in recs:
        weeks.setdefault(r["week"], []).append(r[key])
    s = np.array([sum(v) for v in weeks.values()])
    c = np.array([len(v) for v in weeks.values()], dtype=float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(s), size=(draws, len(s)))
    means = s[idx].sum(1) / c[idx].sum(1)
    mean = float(s.sum() / c.sum())
    se = float(means.std(ddof=1))
    return {"n": len(recs), "weeks": len(s), "mean": mean, "se": se, "p_one_sided": float((means <= 0).mean()),
            "q": {str(q): float(np.quantile(means, q)) for q in (0.0125, 0.025, 0.05, 0.2)}}


def shuffled_share(recs: List[dict], syms: Dict[str, Sym], h: int, bar: float, seed: int = SEED) -> Dict[str, Any]:
    """Control (iii): each decision takes the side chosen at a random OTHER decision cutoff of the same symbol."""
    rng = np.random.default_rng(seed + h)
    by: Dict[str, List[dict]] = {}
    for r in recs:
        by.setdefault(r["symbol"], []).append(r)
    means = []
    for _ in range(SHUFFLE_DRAWS):
        tot, n = 0.0, 0
        for sym, rs in by.items():
            if len(rs) < 2:
                continue
            sides = [x["side"] for x in rs]
            for k, r in enumerate(rs):
                j = int(rng.integers(0, len(rs) - 1))
                j = j + 1 if j >= k else j
                sgn = 1.0 if sides[j] == "long" else -1.0
                tot += syms[sym].outcome(r["i"], h, sgn)
                n += 1
        means.append(tot / n if n else float("nan"))
    arr = np.array(means)
    share = float((arr >= bar).mean())
    return {"draws": SHUFFLE_DRAWS, "mean_of_means": float(np.nanmean(arr)), "share_reaching_bar": share,
            "holds": share < SHUFFLE_MAX_SHARE}


def holm(cells: Dict[str, Dict[str, Any]], alpha: float = ALPHA) -> None:
    """Holm step-down on the one-sided bootstrap p-values; writes cells[c]['holm_reject']."""
    order = sorted(cells, key=lambda c: cells[c]["boot"].get("p_one_sided", 1.0) if cells[c]["boot"].get("mean") is not None else 1.0)
    m, stop = len(order), False
    for k, c in enumerate(order):
        p = cells[c]["boot"].get("p_one_sided", 1.0) if cells[c]["boot"].get("mean") is not None else 1.0
        rej = (not stop) and p <= alpha / (m - k)
        cells[c]["holm_level"] = alpha / (m - k)
        cells[c]["holm_reject"] = bool(rej)
        if not rej:
            stop = True


def score(syms: Dict[str, Sym], window: Sequence[datetime], spot: Dict[str, Any]) -> Dict[str, Any]:
    dec = decisions(syms, window)
    z = NormalDist().inv_cdf(1 - ALPHA / M_CELLS) + NormalDist().inv_cdf(POWER)
    cells: Dict[str, Dict[str, Any]] = {}
    for arm, h in CELLS:
        name = cell_name(arm, h)
        recs = dec[name]
        b = cluster_boot(recs)
        bar = BAR[h]
        orc = cluster_boot(recs, "oracle_r")
        anti = cluster_boot(recs, "anti_r")
        rnd = cluster_boot(recs, "rand_r")
        shuf = shuffled_share(recs, syms, h, bar) if recs else {"holds": False, "reason": "no decisions"}
        controls = {
            "oracle_clears": bool(orc.get("mean") is not None and orc["mean"] >= bar and orc["q"]["0.0125"] > 0),
            "anti_oracle_negative": bool(anti.get("mean") is not None and anti["mean"] < 0),
            "time_shuffled_does_not_clear": bool(shuf.get("holds")),
            "rows_match_base_rates": bool(spot.get("ok")),
            "no_lookahead_truncated_identical": bool(spot.get("truncated_ok")),
        }
        mde = z * b["se"] if b.get("se") else None
        cells[name] = {"arm": arm, "horizon": h, "bar": bar, "boot": b, "n_non_overlapping": non_overlapping(recs, h),
                       "n_long": sum(r["side"] == "long" for r in recs), "n_short": sum(r["side"] == "short" for r in recs),
                       "mde": mde, "random_side": rnd, "oracle": orc, "anti_oracle": anti, "time_shuffled": shuf,
                       "controls": controls}
    holm(cells)
    for name, c in cells.items():
        b = c["boot"]
        if c["n_non_overlapping"] < N_MIN:
            c["verdict"], c["why"] = "INDETERMINATE", f"non-overlapping n {c['n_non_overlapping']} < {N_MIN}"
        elif not all(c["controls"].values()):
            c["verdict"], c["why"] = "INDETERMINATE", "control failed: " + ", ".join(k for k, v in c["controls"].items() if not v)
        elif c["mde"] is None or c["mde"] > c["bar"]:
            c["verdict"], c["why"] = "INDETERMINATE", f"cluster MDE {c['mde']} > bar {c['bar']}"
        elif b["mean"] >= c["bar"] and c["holm_reject"]:
            c["verdict"], c["why"] = "PASS", f"mean {b['mean']:+.4f} >= {c['bar']} and Holm rejects (p {b['p_one_sided']:.4f} <= {c['holm_level']:.4f})"
        else:
            c["verdict"], c["why"] = "NOT_CLEARED", f"mean {b['mean']:+.4f} vs bar {c['bar']}; p {b['p_one_sided']:.4f} vs Holm level {c['holm_level']:.4f}"
    verdicts = [c["verdict"] for c in cells.values()]
    overall = "PASS" if "PASS" in verdicts else ("NOT_CLEARED" if "NOT_CLEARED" in verdicts else "INDETERMINATE")
    return {"rule_id": RULE_ID, "unit": UNIT, "window": [window[0].isoformat(), window[1].isoformat()],
            "cells": cells, "verdict": overall, "spot_checks": spot}


# ----------------------------------------------------------------------------- spot checks (control iv)
def spot_checks(syms: Dict[str, Sym], window: Sequence[datetime], k: int = 3) -> Dict[str, Any]:
    probs: List[str] = []
    rows_checked = 0
    trunc_ok = True
    for sym, S in syms.items():
        cs = [e for e in cutoffs(window) if S.s.last_closed(e) >= WINDOW_BARS]
        if not cs:
            probs.append(f"{sym}: no cutoff with a full window")
            continue
        for e in (cs[len(cs) // 7], cs[len(cs) // 2], cs[-1 - len(cs) // 9])[:k]:
            i = S.s.last_closed(e)
            bars = S.s.bars(i - WINDOW_BARS + 1, i)
            ref = {(r["side"], r["horizon_bars"]): r for r in dsp.base_rates(sym, "1h", bars, HORIZONS)}
            for h in HORIZONS:
                mine = S.row(i, h)
                for side in ("long", "short"):
                    rr = ref[(side, h)]
                    rows_checked += 1
                    if mine is None or rr["n"] != mine["n"] or abs((rr["mean_r"] or 0) - mine[side]) > 2e-6:
                        probs.append(f"{sym} {e} h{h} {side}: base_rates n={rr['n']} mean={rr['mean_r']} vs prefix {mine}")
            # no lookahead: a series truncated at the cutoff gives the same row
            T = Sym(gr.Series.from_bars(sym, S.s.bars(0, i)))
            for h in HORIZONS:
                a, b = S.row(i, h), T.row(i, h)
                if a is None or b is None or a["n"] != b["n"] or abs(a["long"] - b["long"]) > 1e-9:
                    trunc_ok = False
                    probs.append(f"{sym} {e} h{h}: truncated row differs")
    return {"ok": not probs, "truncated_ok": trunc_ok, "rows_checked": rows_checked, "problems": probs[:20]}


# ----------------------------------------------------------------------------- data
def fetch(root: Path) -> None:
    from scripts.research import desk_replay_driver as d7   # the one Binance Vision route
    days = int((datetime.now(timezone.utc) - FETCH_FROM).days) + 2
    for s in SYMS:
        d7.fetch_candles(s, "1h", days, root / "candles" / f"{s}_1h.csv")


def load(root: Path) -> Dict[str, Sym]:
    mkt, missing = gr.load_market(root / "candles", SYMS)
    if missing:
        raise SystemExit(f"could_not_look: no candles for {missing}")
    return {s: Sym(v) for s, v in mkt.items()}


def run_oot(syms_root: Path, dev: Dict[str, Any], reader: str, ledger: Path) -> Dict[str, Any]:
    passing = [c for c, v in dev["cells"].items() if v["verdict"] == "PASS"]
    if not passing:
        return {"read": False, "why": "no DEV-PASS cell; OOT not read"}
    import holdout_lock
    claim = holdout_lock.claim_read("DESK-DRIFT-PERSISTENCE", OOT[0].date().isoformat(), OOT[1].date().isoformat(), UNIT, reader,
                                    ledger, symbols=list(SYMS), train_end=DEV[1].date().isoformat(), family="DESK-DRIFT-PERSISTENCE")
    syms = load(syms_root)                                   # outcomes touched only after the claim is on disk
    dec = decisions(syms, OOT)
    out = {"read": True, "claim": claim, "cells": {}}
    for c in passing:
        b = cluster_boot(dec[c])
        out["cells"][c] = {"boot": b, "confirmed": bool(b.get("mean") is not None and b["mean"] > 0)}
    return out


# ----------------------------------------------------------------------------- self-test
def _synth(sym: str, n: int, drift: float, seed: int) -> gr.Series:
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.006, n)
    c = 100 * np.exp(np.cumsum(r))
    o = np.concatenate([[100.0], c[:-1]])
    hh = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.002, n)))
    ll = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.002, n)))
    t0 = int(datetime(2021, 3, 1, tzinfo=timezone.utc).timestamp())
    bars = [{"time": t0 + SEC * k, "open": float(o[k]), "high": float(hh[k]), "low": float(ll[k]), "close": float(c[k])} for k in range(n)]
    return gr.Series.from_bars(sym, bars)


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)

    win = (datetime(2021, 5, 1, tzinfo=timezone.utc), datetime(2021, 9, 1, tzinfo=timezone.utc))
    S = {"BTCUSDT": Sym(_synth("BTCUSDT", 5200, -0.0004, 3))}           # a persistent down drift
    sp = spot_checks(S, win)
    expect(f"prefix rows equal desk_scan_packet.base_rates ({sp['rows_checked']} rows) {sp['problems'][:2]}", sp["ok"])
    expect("truncated history gives identical rows (no lookahead)", sp["truncated_ok"])
    d = decisions(S, win)
    a1 = d["A1-h12"]
    expect(f"persistent down drift: A1 decisions exist and are mostly short ({len(a1)})",
           len(a1) > 50 and sum(r["side"] == "short" for r in a1) > 0.8 * len(a1))
    b = cluster_boot(a1)
    expect(f"persistent drift: A1-h12 mean > 0 ({b['mean']:+.3f})", b["mean"] > 0)
    expect("oracle >= anti-oracle", cluster_boot(a1, "oracle_r")["mean"] > cluster_boot(a1, "anti_r")["mean"])
    Z = {"ETHUSDT": Sym(_synth("ETHUSDT", 5200, 0.0, 11))}                # no drift: the row has no information
    bz = cluster_boot(decisions(Z, win)["A1-h12"])
    expect(f"zero drift: A1-h12 mean <= 0 (cost) ({bz['mean']:+.3f})", bz["mean"] is not None and bz["mean"] <= 0.05)
    expect("Holm orders and rejects only small p",
           (lambda c: (holm(c), c["x"]["holm_reject"] and not c["y"]["holm_reject"])[1])(
               {"x": {"boot": {"mean": 1, "p_one_sided": 0.001}}, "y": {"boot": {"mean": 1, "p_one_sided": 0.5}}}))
    expect("excluded desk window is never a cutoff",
           not any(int(EXCLUDED[0].timestamp()) <= e <= int(EXCLUDED[1].timestamp()) for e in cutoffs(DEV))
           and int(OOT[1].timestamp()) < int(EXCLUDED[0].timestamp()))
    expect("cutoffs land on 4-hourly UTC boundaries", all(e % (4 * SEC) == 0 for e in cutoffs(win)))
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


# ----------------------------------------------------------------------------- main
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("fetch", "run"))
    ap.add_argument("--root", help="cache dir (candles/<SYMBOL>_1h.csv)")
    ap.add_argument("--out")
    ap.add_argument("--fetch", action="store_true", help="run: fetch the 1h candles first (a runner starts with an empty cache)")
    ap.add_argument("--reader", default="desk_drift_persistence")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.mode:
        ap.error("mode or --self-test required")
    root = Path(a.root)
    out = Path(a.out or root / "out")
    if a.mode == "fetch" or a.fetch:
        fetch(root)
        if a.mode == "fetch":
            return 0
    syms = load(root)
    spot = spot_checks(syms, DEV)
    res = score(syms, DEV, spot)
    res["oot"] = run_oot(root, res, a.reader, out / "holdout_reads.jsonl")
    final = res["verdict"]
    if final == "PASS":
        confirmed = [c for c, v in res["oot"].get("cells", {}).items() if v["confirmed"]]
        final = "PASS" if confirmed else "FAIL_OOT"
        res["confirmed_cells"] = confirmed
    res["final"] = final
    out.mkdir(parents=True, exist_ok=True)
    (out / "drift_persistence.json").write_text(json.dumps(res, indent=1, default=str))
    best = max(res["cells"].values(), key=lambda c: (c["boot"].get("mean") or -9))
    vmap = {"PASS": "pass", "NOT_CLEARED": "fail", "FAIL_OOT": "fail", "INDETERMINATE": "indeterminate"}
    (out / "verdict.json").write_text(json.dumps({
        "verdict": vmap[final], "read_state": "measured",
        "population": f"4-hourly cutoffs {DEV[0].date()}..{DEV[1].date()}, six USDT perps, closed 1h bars; decisions where the "
                      f"packet's own {WINDOW_BARS}-bar base-rate row was positive; cells A1/A2 x h12/h48",
        "n": best["boot"].get("n"), "measurement": res,
        "note": "; ".join(f"{k}: {v['verdict']} ({v['why']})" for k, v in res["cells"].items()),
        "data_inputs": ["binance_vision 1h klines"]}, indent=2, default=str) + "\n")
    for k, v in res["cells"].items():
        b = v["boot"]
        print(k, v["verdict"], json.dumps({"n": b.get("n"), "n_nonoverlap": v["n_non_overlapping"], "mean": b.get("mean"),
                                           "se": b.get("se"), "p": b.get("p_one_sided"), "rand": v["random_side"].get("mean"),
                                           "shuffled": v["time_shuffled"].get("mean_of_means"), "controls": v["controls"]}, default=str))
    print("final", final, "spot", spot["ok"], spot["truncated_ok"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
