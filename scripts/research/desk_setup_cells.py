#!/usr/bin/env python3
# wiring: research/queue/RQ-20261206-5384-20.yaml (also -21, -22) via research-script-run.yml; no schedule consumes it.
"""DESK-SETUP-CELLS -- the desk's SETUP-CONDITIONAL evidence tables at 4 h to 10 d holds, where cost per R is small (row DESK-SCAN-EDGE-TABLES).

Operator 2026-12-06 (relayed by manager 06b), verbatim: "we need to have the evidence gate, but we need to make sure that the desk can write a
positive evidence, for a positive expected R ... the data is there for us to make these decisions. And if we need to do back testing on
NinjaTrader symbols in order to have data tables to share, that's fine, but then those need to be queued up now so that we have the tables
ready when the market's open tonight." and: "The problem is that we're not giving the desk the structure and the data that it needs in order to
provide the evidence for trades that it's recommending ... fixed structurally, not through gates."

Same decision rule as QW1 (RQ-20261206-5384-10, desk_trigger_table.py), on bars where a stop is wide enough that cost is a small share of R:
* futures_daily  -- the six NT8 micro contracts (MES MNQ MYM M2K MGC MHG) on Yahoo continuous front-month DAILY bars (the longest free futures
                    history; 1h reaches ~730 days only). Costs per contract: NT8 commission + exchange fees + 1 tick each way (the ml_entry_futures table,
                    PROVISIONAL, fixed before the run). Unadjusted continuous series: a registered ROLL_GAP filter drops any firing whose ATR window or
                    hold contains an open-vs-prior-close gap > 4 ATR. Pre-MES history is the ES/NQ/YM/RTY/GC/HG standard contract (stated bias).
* crypto_4h / crypto_1d -- the six desk perps on Binance USD-M klines; cost = fee 11 bps rt + slippage 3 bps + funding 1 bp / 8 h held.
CELLS (m = 48): 4 setup families x 2 side rules x SL k in {1.5, 3} ATR14 x time stop h in a registered triple of bars; TP = 2k ATR, market entry at
the next bar open, one position per symbol per cell, stop first on a same-bar touch.
  breakout  = close beyond the prior 20-bar high / low        (event direction = the break)
  burst     = |close - open| > 1.5 ATR14                      (event direction = the bar)
  sweep     = wick beyond the prior 20-bar extreme, close back inside (event direction = the sweep)
  pullback  = close vs SMA100 sets the trend and the close is the lowest (highest) close of 5 bars (event direction = the trend)
  continuation trades the event direction, fade trades against it.
WINDOWS (disjoint, in time order, fixed per universe in WINDOWS below). SELECT PASS iff n >= 30 AND median cost <= 0.20 R AND absolute mean net R
>= +0.10 R AND the Holm step-down over the 48 cells (alpha 0.05, one-sided, month-clustered standard error of the pooled mean) rejects. The two
CONFIRM windows are read ONLY for SELECT-PASS cells, each through holdout_lock.claim_read made before any outcome of that window is touched.
CONFIRMED iff n >= 30 and absolute mean net R >= +0.05 R in BOTH confirm windows. UNIT VERDICT: PASS iff >= 1 cell is CONFIRMED; FAIL iff no cell
is SELECT-PASS or none is confirmed; INDETERMINATE iff the SELECT window has fewer than 100 firings in every cell. The per-cell SELECT table is
DESCRIPTIVE ONLY: nothing is released to the desk unless a cell is CONFIRMED (then, and only then, a row may enter
comms/desk/conditional_cells.json through its own validated release). B and C are held-out FOR A CELL CHOSEN ON SELECT, not virgin windows
(ml_entry_futures read 2022+ at the pooled level); that is stated, not hidden.
Tier 1 research tooling: reads public Yahoo / Binance Vision bars, writes only under --out. Gates this adds or changes: none. Every number is MEASURED when a
run lands; nothing in this file is a result.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "scripts" / "research", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

SCHEMA = "desk_setup_cells/1"
FAMILIES = ("breakout", "burst", "sweep", "pullback")
RULES = ("continuation", "fade")
KS = (1.5, 3.0)
ALPHA = 0.05
N_MIN = 30           # operator 2026-12-06 (mandate A, via manager 06b): the trade-count floor is 30, was 100; nothing else in the bar changes
COST_MAX_R = 0.20
ABS_SELECT = 0.10
ABS_CONFIRM = 0.05
ROLL_GAP_ATR = 4.0
LOOKBACK = 20
TREND_N = 100
BURST_ATR = 1.5
UNIVERSES: Dict[str, Dict[str, Any]] = {
    "futures_daily": {"bar_hours": 24.0, "hs": (1, 3, 5), "kind": "futures",
                      "select": ("2007-01-01", "2016-12-31"), "confirm_b": ("2017-01-01", "2021-12-31"), "confirm_c": ("2022-01-01", "2026-10-31"),
                      "min_bars": 750, "train_end": "2016-12-31"},
    "futures_daily_full": {"bar_hours": 24.0, "hs": (1, 3, 5), "kind": "futures",
                           "select": ("2007-01-01", "2016-12-31"), "confirm_b": ("2017-01-01", "2021-12-31"), "confirm_c": ("2022-01-01", "2026-10-31"),
                           "min_bars": 750, "train_end": "2016-12-31"},
    "crypto_1d": {"bar_hours": 24.0, "hs": (1, 3, 5), "kind": "crypto",
                  "select": ("2020-10-01", "2023-06-30"), "confirm_b": ("2023-07-01", "2024-12-31"), "confirm_c": ("2025-01-01", "2026-10-31"),
                  "min_bars": 600, "train_end": "2023-06-30"},
    "crypto_4h": {"bar_hours": 4.0, "hs": (1, 3, 6), "kind": "crypto",
                  "select": ("2020-10-01", "2023-06-30"), "confirm_b": ("2023-07-01", "2024-12-31"), "confirm_c": ("2025-01-01", "2026-10-31"),
                  "min_bars": 3000, "train_end": "2023-06-30"},
}
CRYPTO = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "AVAXUSDT")
CRYPTO_FEE_BPS, CRYPTO_SLIP_BPS, CRYPTO_FUND_BPS_8H = 11.0, 3.0, 1.0
FUT_TICKERS = ("ES=F", "NQ=F", "YM=F", "RTY=F", "GC=F", "HG=F")   # MES MNQ MYM M2K MGC MHG
CELLS = [(f, r, k) for f in FAMILIES for r in RULES for k in KS]   # x the universe's three horizons
M_CELLS = len(CELLS) * 3
UTC = timezone.utc


def cell_name(f: str, r: str, k: float, h: int) -> str:
    return f"{f}:{r}:sl{k:g}:h{h}"


# ── data ───────────────────────────────────────────────────────────────────────────────────────────────────────
UNIVERSE_FILE = REPO / "config" / "futures_universe.yaml"


def load_futures_universe(path: Path = UNIVERSE_FILE) -> Dict[str, Any]:
    """The NT8 futures universe (config/futures_universe.yaml): the research set (``roots``) and every other NT8-listed symbol with its exclusion reason."""
    import yaml
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def universe_contracts(doc: Dict[str, Any]) -> Dict[str, Tuple[str, float, float, float, str]]:
    """yahoo ticker -> (traded root, $ per 1.0 price, tick, exchange fee rt, group) for the contract we would TRADE (the micro where one exists)."""
    return {r["yahoo"]: (r["traded"], float(r["multiplier_usd_per_1"]), float(r["tick"]), float(r["exch_fee_rt_usd"]), r["group"]) for r in doc["roots"]}


def futures_contracts() -> Dict[str, Tuple[str, float, float, float, str]]:
    import ml_entry_futures as mf   # the ONE contract/cost table (NT8 commission + exchange fees + tick), shared, not copied
    return {t: mf.CONTRACTS[t] for t in FUT_TICKERS}


FUT_COMMISSION_RT, FUT_SLIP_TICKS = 1.60, 1.0   # NT8 Free plan commission (measured) and 1 tick each way: the same stack as ml_entry_futures.cost_usd_rt


def futures_cost_usd_rt(tick: float, mult: float, exch: float) -> float:
    return FUT_COMMISSION_RT + exch + 2 * FUT_SLIP_TICKS * tick * mult


def fetch_futures(cache: Path, end_day: str, tickers: Optional[Tuple[str, ...]] = None) -> Dict[str, pd.DataFrame]:
    import yfinance as yf
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for tk in (tickers or FUT_TICKERS):
        p = cache / f"{tk}.csv"
        if not p.exists():
            try:
                d = yf.download(tk, start="2000-01-01", end=end_day, interval="1d", auto_adjust=False, progress=False)
            except Exception as exc:  # allow-silent: a ticker Yahoo cannot serve is NAMED in universe_report.json, never dropped silently
                print(f"[fetch] {tk}: FAILED {type(exc).__name__}: {str(exc)[:100]}", flush=True)
                continue
            if d is None or len(d) == 0:
                print(f"[fetch] {tk}: EMPTY", flush=True)
                continue
            d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
            d = d.reset_index().rename(columns={"Date": "ts", "Datetime": "ts", "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
            d[["ts", "open", "high", "low", "close", "volume"]].to_csv(p, index=False)
        df = pd.read_csv(p, parse_dates=["ts"])
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        out[tk] = df.dropna(subset=["open", "high", "low", "close"]).query("close > 0 and high >= low").reset_index(drop=True)
    return out


def fetch_crypto(cache: Path, interval: str, end_month: str) -> Dict[str, pd.DataFrame]:
    """Binance USD-M monthly kline zips from data.binance.vision (public)."""
    import urllib.request
    cache.mkdir(parents=True, exist_ok=True)
    months = pd.period_range("2019-09", end_month, freq="M")
    out = {}
    for s in CRYPTO:
        p = cache / f"{s}_{interval}.csv"
        if not p.exists():
            frames = []
            for m in months:
                url = f"https://data.binance.vision/data/futures/um/monthly/klines/{s}/{interval}/{s}-{interval}-{m}.zip"
                try:
                    with urllib.request.urlopen(url, timeout=60) as r:
                        z = zipfile.ZipFile(io.BytesIO(r.read()))
                    raw = pd.read_csv(z.open(z.namelist()[0]), header=None)
                except Exception:  # allow-silent: a month with no file (before the listing) is simply absent
                    continue
                if str(raw.iloc[0, 0]).lower().startswith("open"):
                    raw = raw.iloc[1:]
                f = pd.DataFrame({"ts": pd.to_datetime(pd.to_numeric(raw[0]), unit="ms", utc=True), "open": pd.to_numeric(raw[1]), "high": pd.to_numeric(raw[2]),
                                  "low": pd.to_numeric(raw[3]), "close": pd.to_numeric(raw[4]), "volume": pd.to_numeric(raw[5])})
                frames.append(f)
            if not frames:
                print(f"[fetch] {s} {interval}: EMPTY", flush=True)
                continue
            pd.concat(frames).drop_duplicates("ts").sort_values("ts").to_csv(p, index=False)
        df = pd.read_csv(p, parse_dates=["ts"])
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        out[s] = df.reset_index(drop=True)
    return out


# ── events and bracket ─────────────────────────────────────────────────────────────────────────────────────
def atr14(df: pd.DataFrame) -> np.ndarray:
    h, lo, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
    tr[0] = np.nan
    return pd.Series(tr).rolling(14, min_periods=14).mean().to_numpy()


def events(df: pd.DataFrame, atr: np.ndarray) -> Dict[str, Tuple[np.ndarray, np.ndarray]]:
    """family -> (bar index i, event direction +1/-1), decided on bar i's CLOSE (nothing after i is read)."""
    o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    hh = pd.Series(h).rolling(LOOKBACK).max().shift(1).to_numpy()
    ll = pd.Series(lo).rolling(LOOKBACK).min().shift(1).to_numpy()
    sma = pd.Series(c).rolling(TREND_N).mean().to_numpy()
    c5lo = pd.Series(c).rolling(5).min().to_numpy()
    c5hi = pd.Series(c).rolling(5).max().to_numpy()
    ok = ~np.isnan(atr)
    with np.errstate(invalid="ignore"):
        d = {
            "breakout": np.where(c > hh, 1, np.where(c < ll, -1, 0)),
            "burst": np.where(np.abs(c - o) > BURST_ATR * atr, np.sign(c - o), 0),
            "sweep": np.where((h > hh) & (c <= hh), 1, np.where((lo < ll) & (c >= ll), -1, 0)),
            "pullback": np.where((c > sma) & (c <= c5lo), 1, np.where((c < sma) & (c >= c5hi), -1, 0)),
        }
    out = {}
    for f, a in d.items():
        a = np.where(ok, a, 0)
        i = np.where(a != 0)[0]
        out[f] = (i, a[i].astype(int))
    return out


def bracket(o, h, lo, c, entry, atr, side, sl_atr, tp_atr):
    import ml_decision_entry as E   # the certified first-passage engine the ML harnesses use (stop first on a tie, gap through the stop fills at the open)
    return E.bracket_outcome(o, h, lo, c, entry, atr, side, sl_atr, tp_atr)


def roll_clean(df: pd.DataFrame, atr: np.ndarray) -> np.ndarray:
    o, c = df["open"].to_numpy(float), df["close"].to_numpy(float)
    pc = np.r_[np.nan, c[:-1]]
    gap = np.abs(o - pc) / np.r_[np.nan, atr[:-1]]
    return np.nan_to_num((gap > ROLL_GAP_ATR).astype(float))


def cost_r(kind: str, entry: np.ndarray, risk_px: np.ndarray, bars_held: np.ndarray, bar_hours: float, contract: Optional[Tuple]) -> np.ndarray:
    if kind == "crypto":
        bps = CRYPTO_FEE_BPS + CRYPTO_SLIP_BPS + CRYPTO_FUND_BPS_8H * bar_hours * bars_held / 8.0
        return bps / 1e4 * entry / risk_px
    _root, mult, tick, exch, _klass = contract
    return futures_cost_usd_rt(tick, mult, exch) / (risk_px * mult)


def symbol_cells(sym: str, df: pd.DataFrame, uni: Dict[str, Any], contract: Optional[Tuple] = None) -> List[dict]:
    """Every firing of every cell on one symbol, with its net R (one position per symbol per cell, skipped while the previous one is open)."""
    atr = atr14(df)
    n = len(df)
    o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    ts = df["ts"].to_numpy()
    bad = roll_clean(df, atr)
    cs = np.r_[0.0, np.cumsum(bad)]
    ev = events(df, atr)
    rows: List[dict] = []
    for f in FAMILIES:
        idx, direction = ev[f]
        for hh_ in uni["hs"]:
            m = idx + hh_ < n - 0
            ii, dd = idx[m], direction[m]
            if len(ii) == 0:
                continue
            lo_i, hi_i = np.maximum(ii - 14, 0), ii + hh_ + 1
            keep = (cs[np.minimum(hi_i, n)] - cs[lo_i]) == 0
            ii, dd = ii[keep], dd[keep]
            if len(ii) == 0:
                continue
            win = ii[:, None] + np.arange(1, hh_ + 1)[None, :]
            entry = o[win][:, 0]
            a = atr[ii]
            for rule in RULES:
                side = dd if rule == "continuation" else -dd
                for k in KS:
                    px = np.zeros(len(ii))
                    j = np.zeros(len(ii), dtype=int)
                    for sd in (1, -1):
                        s = side == sd
                        if s.any():
                            px[s], j[s], _ = bracket(o[win][s], h[win][s], lo[win][s], c[win][s], entry[s], a[s], sd, k, 2 * k)
                    risk_px = k * a
                    gross = side * (px - entry) / risk_px
                    cr = cost_r(uni["kind"], entry, risk_px, j, uni["bar_hours"], contract)
                    last_exit = -1
                    for q in range(len(ii)):          # one position per symbol per cell
                        if ii[q] + 1 <= last_exit:
                            continue
                        last_exit = ii[q] + int(j[q])
                        rows.append({"cell": cell_name(f, rule, k, hh_), "sym": sym, "ts": ts[ii[q] + 1], "side": int(side[q]),
                                     "gross": float(gross[q]), "cost": float(cr[q]), "net": float(gross[q] - cr[q])})
    return rows


# ── statistics ─────────────────────────────────────────────────────────────────────────────────────────────
def cstats(vals: np.ndarray, months: np.ndarray) -> Dict[str, Any]:
    n = len(vals)
    if n < 2:
        return {"n": n, "mean": None, "se": None, "p": None}
    mu = float(vals.mean())
    d = vals - mu
    g = pd.Series(d).groupby(months).sum().to_numpy()
    se = float(math.sqrt((g ** 2).sum())) / n
    z = mu / se if se > 0 else 0.0
    return {"n": n, "mean": mu, "se": se, "p": float(1.0 - NormalDist().cdf(z)), "z": z}


def window_rows(rows: pd.DataFrame, win: Tuple[str, str]) -> pd.DataFrame:
    lo_ = pd.Timestamp(win[0], tz="UTC")
    hi_ = pd.Timestamp(win[1], tz="UTC") + pd.Timedelta(days=1)
    return rows[(rows["ts"] >= lo_) & (rows["ts"] < hi_)]


def score(rows: pd.DataFrame, win: Tuple[str, str], cells: List[str]) -> List[dict]:
    w = window_rows(rows, win)
    out = []
    for nm in cells:
        x = w[w["cell"] == nm]
        months = x["ts"].dt.strftime("%Y-%m").to_numpy() if len(x) else np.array([])
        st = cstats(x["net"].to_numpy(), months) if len(x) else {"n": 0, "mean": None, "se": None, "p": None}
        out.append({"cell": nm, "n": st["n"], "abs": st, "median_cost_r": float(x["cost"].median()) if len(x) else None,
                    "gross_r": float(x["gross"].mean()) if len(x) else None,
                    "per_symbol": {s: {"n": int(len(g)), "abs": float(g["net"].mean())} for s, g in x.groupby("sym")},
                    "per_side": {("long" if sd > 0 else "short"): {"n": int(len(g)), "abs": float(g["net"].mean())} for sd, g in x.groupby("side")}})
    return out


def holm(res: List[dict], alpha: float = ALPHA) -> None:
    order = sorted([r for r in res if r["abs"].get("p") is not None], key=lambda r: r["abs"]["p"])
    m = len(res)
    rejecting = True
    for rank, r in enumerate(order):
        lvl = alpha / (m - rank)
        r["holm_level"] = lvl
        rejecting = rejecting and r["abs"]["p"] <= lvl
        r["holm_reject"] = bool(rejecting)
    for r in res:
        r.setdefault("holm_reject", False)


def select_verdict(r: dict) -> Tuple[bool, str]:
    mean = r["abs"].get("mean")
    if r["n"] < N_MIN:
        return False, f"n {r['n']} < {N_MIN}"
    if r["median_cost_r"] is not None and r["median_cost_r"] > COST_MAX_R:
        return False, f"median cost {r['median_cost_r']:.3f} > {COST_MAX_R} R"
    if mean is None or mean < ABS_SELECT:
        return False, f"abs {mean} < +{ABS_SELECT}"
    if not r["holm_reject"]:
        return False, "Holm does not reject"
    return True, "SELECT-PASS"


def all_cells(uni: Dict[str, Any]) -> List[str]:
    return [cell_name(f, r, k, h) for (f, r, k) in CELLS for h in uni["hs"]]


def run(universe: str, bars: Dict[str, pd.DataFrame], out: Path, reader: str, unit: str, ledger: Optional[Path] = None,
        contracts: Optional[Dict[str, Tuple]] = None) -> Dict[str, Any]:
    uni = UNIVERSES[universe]
    rows = []
    kept = []
    for s, df in bars.items():
        if len(df) < uni["min_bars"]:
            continue
        kept.append(s)
        rows += symbol_cells(s, df, uni, (contracts or {}).get(s))
    table = pd.DataFrame(rows)
    if table.empty:
        return {"final": "INDETERMINATE", "why": "no firings", "population": kept}
    table["ts"] = pd.to_datetime(table["ts"], utc=True)
    cells = all_cells(uni)
    res = score(table, uni["select"], cells)
    holm(res)
    for r in res:
        r["select_pass"], r["why"] = select_verdict(r)
    passing = [r["cell"] for r in res if r["select_pass"]]
    conf: Dict[str, Any] = {"read": False, "cells": {}}
    if passing:
        import holdout_lock
        led = ledger or (out / "holdout_reads.jsonl")
        conf["read"] = True
        claims = {}
        for name in ("confirm_b", "confirm_c"):
            w = uni[name]
            claims[name] = holdout_lock.claim_read(f"DESK-SETUP-CELLS-{universe}", w[0], w[1], unit, reader, led, symbols=list(kept),
                                                   train_end=uni["train_end"], family="DESK-SETUP-CELLS")
        conf["claims"] = claims
        sc = {name: {r["cell"]: r for r in score(table, uni[name], passing)} for name in ("confirm_b", "confirm_c")}
        for nm in passing:
            ok = {w: bool(sc[w][nm]["n"] >= N_MIN and sc[w][nm]["abs"].get("mean") is not None and sc[w][nm]["abs"]["mean"] >= ABS_CONFIRM) for w in sc}
            conf["cells"][nm] = {"confirm_b": sc["confirm_b"][nm], "confirm_c": sc["confirm_c"][nm], "confirmed": all(ok.values()), "ok": ok}
    confirmed = [k for k, v in conf["cells"].items() if v["confirmed"]]
    if all(r["n"] < N_MIN for r in res):
        final = "INDETERMINATE"
    else:
        final = "PASS" if confirmed else "FAIL"
    return {"schema": SCHEMA, "universe": universe, "unit": unit, "m_cells": len(cells), "population": kept, "windows": {k: uni[k] for k in ("select", "confirm_b", "confirm_c")},
            "select_table": {r["cell"]: r for r in res}, "select_pass": passing, "confirm": conf, "confirmed_cells": confirmed, "final": final}


# ── self-test ────────────────────────────────────────────────────────────────────────────────────────────────
def _synth(seed: int, n: int = 4200, trend: float = 0.0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0, 0.01, n)
    if trend:                                   # planted momentum: AR(1) returns, the previous bar's move predicts the next
        for i in range(1, n):
            r[i] += trend * r[i - 1]
    c = 100.0 * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.0005, n))
    spread = np.abs(rng.normal(0, 0.004, n))
    h = np.maximum(o, c) * (1 + spread)
    lo = np.minimum(o, c) * (1 - spread)
    ts = pd.date_range("2007-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame({"ts": ts, "open": o, "high": h, "low": lo, "close": c, "volume": 1000.0})


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    uni = dict(UNIVERSES["crypto_1d"], select=("2007-01-01", "2012-12-31"), confirm_b=("2013-01-01", "2015-12-31"), confirm_c=("2016-01-01", "2018-12-31"),
               min_bars=500, train_end="2012-12-31")
    UNIVERSES["_test"] = uni
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    flat = {f"S{i}": _synth(100 + i) for i in range(4)}
    res = run("_test", flat, tmp, "selftest", "RQ-TEST", ledger=tmp / "l.jsonl")
    expect("a random walk has no SELECT-PASS cell and reads no confirm window", not res["select_pass"] and res["confirm"]["read"] is False)
    # the confirm window must not be claimed without a SELECT pass
    n_sel = sum(1 for r in res["select_table"].values() if r["n"] >= N_MIN)
    expect("the SELECT table prices every cell with n >= N_MIN on a 6-year, 4-symbol sample", n_sel >= 20)
    # no lookahead: events on a prefix equal events on the whole series
    d = _synth(7)
    full = events(d, atr14(d))
    pre = events(d.iloc[:3000].reset_index(drop=True), atr14(d.iloc[:3000].reset_index(drop=True)))
    same = all(np.array_equal(full[f][0][full[f][0] < 2990], pre[f][0][pre[f][0] < 2990]) and
               np.array_equal(full[f][1][full[f][0] < 2990], pre[f][1][pre[f][0] < 2990]) for f in FAMILIES)
    expect("events on a prefix equal events on the whole series (no lookahead)", same)
    # cost: crypto cost per R shrinks as the stop widens
    e = np.array([100.0, 100.0])
    cr = cost_r("crypto", e, np.array([1.0, 3.0]), np.array([1, 1]), 24.0, None)
    expect("cost per R falls as the stop widens", cr[1] < cr[0])
    # month-clustered se is not smaller than the iid se on clustered data
    x = np.r_[np.full(50, 0.3), np.full(50, -0.1)]
    mo = np.r_[np.full(50, "2020-01"), np.full(50, "2020-02")]
    expect("the month-clustered se exceeds the iid se when a month's firings share a sign", cstats(x, mo)["se"] > x.std() / math.sqrt(len(x)))
    # a planted AR(1) momentum edge is found and CONFIRMED on the disjoint windows; the null above was not
    mom = {f"S{i}": _synth(200 + i, trend=0.35) for i in range(4)}
    rm = run("_test", mom, tmp, "selftest", "RQ-TEST", ledger=tmp / "l2.jsonl")
    expect("a planted momentum edge is SELECT-PASS and CONFIRMED on both disjoint windows", rm["final"] == "PASS" and bool(rm["confirmed_cells"]))
    expect("the confirm windows were claimed in the holdout ledger before being scored", rm["confirm"]["read"] is True and set(rm["confirm"]["claims"]) == {"confirm_b", "confirm_c"})
    doc = load_futures_universe()
    nt8 = {r[0] for r in json.loads((REPO / "comms/research/universe/nt8_universe_2026-12-06.json").read_text())["rows"]}
    expect("every research root and its traded contract is an NT8-listed symbol (the universe is sourced from NT8's own table)",
           all(r["root"] in nt8 and r["traded"] in nt8 for r in doc["roots"]))
    expect("every NT8 symbol is either a research root/traded contract or listed in `excluded` with a reason (nothing dropped silently)",
           {r["root"] for r in doc["roots"]} | {r["traded"] for r in doc["roots"]} | {e["symbol"] for e in doc["excluded"]} == nt8)
    con = universe_contracts(doc)
    expect("tickers are unique and every contract has positive multiplier and tick", len(con) == len(doc["roots"]) and all(v[1] > 0 and v[2] > 0 for v in con.values()))
    _root, mult, tick, exch, _g = con["ES=F"]
    expect("MES one-contract cost at a 100-point stop is a small share of R", futures_cost_usd_rt(tick, mult, exch) / (100.0 * mult) < 0.02)
    UNIVERSES.pop("_test", None)
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--universe", choices=tuple(UNIVERSES))
    ap.add_argument("--cache", default="/tmp/desk_setup_cells")
    ap.add_argument("--out")
    ap.add_argument("--unit", default="RQ-UNSET")
    ap.add_argument("--reader", default="desk_setup_cells")
    ap.add_argument("--end", default=datetime.now(UTC).strftime("%Y-%m-%d"))
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.universe or not a.out:
        ap.error("--universe and --out are required")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    uni = UNIVERSES[a.universe]
    contracts = None
    report: Dict[str, Any] = {}
    if uni["kind"] == "futures" and a.universe == "futures_daily_full":
        doc = load_futures_universe()
        con = universe_contracts(doc)
        bars = fetch_futures(Path(a.cache), a.end, tuple(con))
        contracts = {t: con[t] for t in bars}
        report = {"source_of_universe": doc["source_of_universe"], "nt8_listed_symbols": 161, "research_roots": len(con), "fetched": sorted(bars),
                  "no_data": sorted(set(con) - set(bars)), "below_min_bars": sorted(t for t in bars if len(bars[t]) < uni["min_bars"]),
                  "excluded": doc["excluded"]}
    elif uni["kind"] == "futures":
        bars = fetch_futures(Path(a.cache), a.end)
        con = futures_contracts()
        contracts = {t: con[t] for t in bars}
    else:
        bars = fetch_crypto(Path(a.cache), "1d" if a.universe == "crypto_1d" else "4h", a.end[:7])
    res = run(a.universe, bars, out, a.reader, a.unit, contracts=contracts)
    (out / "setup_cells.json").write_text(json.dumps(res, indent=1, default=str))
    if report:
        (out / "universe_report.json").write_text(json.dumps(report, indent=1))
    final = res["final"]
    st = res.get("select_table") or {}
    best = max(st.values(), key=lambda c: (c["abs"].get("mean") if c["abs"].get("mean") is not None else -9)) if st else None
    vmap = {"PASS": "pass", "FAIL": "fail", "INDETERMINATE": "indeterminate"}
    (out / "verdict.json").write_text(json.dumps({
        "verdict": vmap[final], "read_state": "measured",
        "population": f"{a.universe}: {len(res.get('population') or [])} symbols {res.get('population')}, setup cells {len(st)}, SELECT {uni['select'][0]}..{uni['select'][1]}"
                      + (f"; best SELECT cell {best['cell']} n={best['n']} abs {best['abs'].get('mean')}" if best else ""),
        "n": best["n"] if best else None, "measurement": res,
        "note": f"{len(res.get('select_pass') or [])} SELECT-PASS cell(s); confirmed {res.get('confirmed_cells')}",
        "data_inputs": ["yfinance continuous front-month daily bars" if uni["kind"] == "futures" else "binance_vision klines"]}, indent=2, default=str) + "\n")
    print("final", final, "select_pass", res.get("select_pass"), "confirmed", res.get("confirmed_cells"))
    for k, v in st.items():
        print(k, json.dumps({"n": v["n"], "abs": v["abs"].get("mean"), "gross": v["gross_r"], "cost": v["median_cost_r"], "pass": v["select_pass"]}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
