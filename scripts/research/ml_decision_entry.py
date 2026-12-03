#!/usr/bin/env python3
# wiring: research/queue/RQ-20261101-*-01.yaml (ENTRY decision model, lane ML-DECISION-MODELS); spec docs/research/ml-decision-models-2026-11-01/DESIGN.md section 2
"""ENTRY decision model: at a bar, go LONG / SHORT / NOTHING over a fixed horizon, pooled across symbols (Tier-1 research).

Spec: docs/research/ml-decision-models-2026-11-01/DESIGN.md section 2 (pre-registered). Not a strategy, not a grade of a
strategy's trades: the label is built from MARKET BARS alone, and one model is trained over every symbol of the frozen
60-perp universe (ML-DATA-BROAD-PATHS manifest bp2-f4271084b120) on a symbol-agnostic representation.

Pipeline (each stage deterministic given the inputs; the data is Binance Vision public klines, regenerable):

1. ``fetch``     1h USDT-M monthly klines for the 60 symbols, 2020-07..2026-09, cached under ``--cache``.
2. ``label``     decision bars every ``DECISION_EVERY_H`` hours; entry at the NEXT bar's open; reference bracket
                 SL = ``SL_ATR`` x ATR14, TP = ``TP_ATR`` x ATR14, time stop at ``HORIZON_H`` bars (exit at that bar's
                 close). First passage on bar high/low; a bar that touches both SL and TP is resolved as SL
                 (conservative); a bar that OPENS through the stop fills at its open (worse than the stop); a TP fills at
                 the TP price (no favourable gap credit). R = side x (exit - entry) / (SL distance). Net R subtracts the
                 full cost stack from ``src/runtime/execution_costs.roundtrip_cost_r``: fee ``FEE_BPS`` (the bybit:linear
                 measured round trip, applied to EVERY symbol), slippage ``resolve_cost_policy`` (3.0 bps perp),
                 funding 1.0 bps per 8h window crossed (directionless drag, the canonical model).
3. ``features``  point-in-time only (bar t's close is the last input): vol-normalised returns over 1..168 h, realised
                 vol and its ratio, ATR/price, position in the 24h / 168h range, volume z, hour / weekday, and
                 cross-sectional context at the same timestamp (the symbol's 24h-return rank across the universe,
                 BTC's 24h return and vol, universe breadth). No symbol id is a feature.
4. ``walk``      purged + embargoed expanding walk-forward on the DEVELOPMENT window only (< ``HOLDOUT_START``); two
                 LightGBM regressors (net R long, net R short) with fixed hyper-parameters; the policy takes the
                 better side when its prediction exceeds tau, one open position per symbol at a time; tau is chosen
                 from ``TAU_GRID`` on pooled dev OOS mean net R per decision subject to dev n >= ``TAU_MIN_DEV_N``.
5. ``holdout``   ONE final fit on all dev rows (purged + embargoed from the holdout) and ONE scoring of the sealed
                 held-out window with tau fixed, plus the registered baselines (no-trade, always-long, random at matched
                 rate and side mix, 200 draws).

    python3 scripts/research/ml_decision_entry.py run --cache /tmp/klines --out /tmp/out
    python3 scripts/research/ml_decision_entry.py --self-test
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import io
import itertools
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]

SCHEMA = "ml_decision_entry/1"
MANIFEST = REPO / "comms/research/broad_paths/bp2-f4271084b120/manifest.json"
START, END = "2020-07-01", "2026-09-30"
HOLDOUT_START = "2025-10-01"          # sealed: never read by the dev walk-forward
DECISION_EVERY_H = 4
HORIZON_H = 24
SL_ATR, TP_ATR = 2.0, 3.0
ATR_N = 14
FEE_BPS = 11.0                        # bybit:linear measured round trip (resolve_fee_bps_roundtrip('BTCUSDT'))
EMBARGO_DAYS = 7
DEV_FOLDS = ["2022-01-01", "2022-07-01", "2023-01-01", "2023-07-01", "2024-01-01", "2024-07-01", "2025-01-01",
             "2025-07-01"]           # each fold tests [start, next start) ; the last tests [2025-07-01, HOLDOUT_START)
TAU_GRID = [0.0, 0.05, 0.10, 0.15, 0.20, 0.30]
TAU_MIN_DEV_N = 1000
N_FLOOR = 300                         # held-out decisions needed for a verdict
SYMBOL_FLOOR = 10                     # distinct symbols traded in the held-out
RANDOM_DRAWS = 200
SEED = 20261101
LGB_PARAMS = {"n_estimators": 300, "learning_rate": 0.03, "num_leaves": 31, "min_child_samples": 500, "subsample": 0.8,
              "subsample_freq": 1, "colsample_bytree": 0.8, "reg_lambda": 5.0, "random_state": SEED, "verbose": -1,
              "n_jobs": 4}
_BASE = "https://data.binance.vision/data/futures/um/monthly/klines"


# ----------------------------------------------------------------------------------------------- fetch
def universe() -> list[str]:
    m = json.loads(MANIFEST.read_text())
    return [s["symbol"] for s in m["hash_inputs"]["symbols"]]


def _months(start: str, end: str) -> list[str]:
    return [p.strftime("%Y-%m") for p in pd.period_range(start[:7], end[:7], freq="M")]


def _fetch_month(sym: str, month: str) -> pd.DataFrame | None:
    import requests
    url = f"{_BASE}/{sym}/1h/{sym}-1h-{month}.zip"
    for wait in (0, 2, 4, 8):
        time.sleep(wait)
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            zf = zipfile.ZipFile(io.BytesIO(r.content))
            raw = zf.read(zf.namelist()[0]).decode()
            first = raw.split("\n", 1)[0]
            df = pd.read_csv(io.StringIO(raw), header=0 if first.startswith("open_time") else None)
            df = df.iloc[:, :6]
            df.columns = ["open_time", "open", "high", "low", "close", "volume"]
            return df
        except Exception:  # noqa: BLE001, S112  # allow-silent: retried with backoff; the final failure raises below
            continue
    raise RuntimeError(f"fetch failed {url}")


def fetch(cache: Path, symbols: list[str], end: str = END) -> dict:
    """``end`` other than END is used only by universe-costed, which passes its own cache directory."""
    cache.mkdir(parents=True, exist_ok=True)
    report = {}

    def one(sym: str) -> tuple[str, dict]:
        p = cache / f"{sym}.pkl"
        if p.exists():
            df = pd.read_pickle(p)
            return sym, {"rows": len(df), "cached": True}
        frames, missing = [], []
        for m in _months(START, end):
            d = _fetch_month(sym, m)
            if d is None:
                missing.append(m)
            else:
                frames.append(d)
        df = pd.concat(frames, ignore_index=True)
        df["open_time"] = pd.to_numeric(df["open_time"], errors="coerce")
        df = df.dropna().drop_duplicates("open_time").sort_values("open_time")
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = df[c].astype(float)
        df["ts"] = pd.to_datetime(df["open_time"].astype("int64"), unit="ms", utc=True)
        df = df[(df.ts >= pd.Timestamp(START, tz="UTC")) & (df.ts < pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1))]
        df = df[["ts", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
        df.to_pickle(p)
        return sym, {"rows": len(df), "missing_months": missing}

    with cf.ThreadPoolExecutor(8) as ex:
        for sym, rep in ex.map(one, symbols):
            report[sym] = rep
    return report


# ----------------------------------------------------------------------------------------------- labels
def bracket_outcome(o, h, lo, c, entry, atr, side, sl_atr=SL_ATR, tp_atr=TP_ATR):
    """Vectorised first passage. o/h/l/c are (N, H) arrays of the H bars AFTER the decision bar (bar t+1..t+H);
    entry (N,) is bar t+1's open; side is +1 long / -1 short. Returns (exit_px, exit_j [1..H], reason) where reason
    0 = time, 1 = SL, 2 = TP. Tie (SL and TP touched in one bar) -> SL. Gap through the stop -> fill at the open."""
    n, H = o.shape
    risk = sl_atr * atr
    sl = entry - side * risk
    tp = entry + side * tp_atr * atr
    if side > 0:
        hit_sl = lo <= sl[:, None]
        hit_tp = h >= tp[:, None]
        gap_sl = o <= sl[:, None]
    else:
        hit_sl = h >= sl[:, None]
        hit_tp = lo <= tp[:, None]
        gap_sl = o >= sl[:, None]
    big = H + 1
    j_sl = np.where(hit_sl.any(1), hit_sl.argmax(1), big)
    j_tp = np.where(hit_tp.any(1), hit_tp.argmax(1), big)
    reason = np.zeros(n, dtype=np.int8)
    exit_j = np.full(n, H - 1)
    exit_px = c[:, H - 1].copy()
    sl_first = (j_sl <= j_tp) & (j_sl < big)
    tp_first = (j_tp < j_sl) & (j_tp < big)
    idx = np.arange(n)
    exit_j = np.where(sl_first, j_sl, np.where(tp_first, j_tp, exit_j))
    gap = gap_sl[idx, np.minimum(j_sl, H - 1)] & sl_first
    sl_fill = np.where(gap, o[idx, np.minimum(j_sl, H - 1)], sl)
    exit_px = np.where(sl_first, sl_fill, np.where(tp_first, tp, exit_px))
    reason = np.where(sl_first, 1, np.where(tp_first, 2, 0)).astype(np.int8)
    return exit_px, exit_j + 1, reason


def _cost_r(entry, exit_px, risk, t_entry_s, t_exit_s):
    """The canonical cost stack, vectorised: identical arithmetic to execution_costs.roundtrip_cost_r."""
    from src.runtime.execution_costs import FUNDING_WINDOW_HOURS, resolve_cost_policy
    slip_bps, fund_bps = resolve_cost_policy("BTCUSDT")
    per_r = ((np.abs(entry) + np.abs(exit_px)) / 2.0) / risk
    w = FUNDING_WINDOW_HOURS * 3600.0
    n_win = np.floor(t_exit_s / w) - np.floor(t_entry_s / w)
    fee = FEE_BPS / 1e4 * per_r
    slip = slip_bps / 1e4 * per_r
    fund = fund_bps / 1e4 * n_win * per_r
    return fee, slip, fund


def mfe_before_sl(o, h, lo, entry, atr, side, sl_atr=SL_ATR):
    """Max favourable excursion in ATR units over the H bars, counted only on bars BEFORE the stop's first passage
    (same SL rule as ``bracket_outcome``: a bar that touches the stop is the stop's bar, and a TP touched on it loses
    the tie, so its high/low never counts). So ``mfe >= k`` iff a TP at k ATR fills under ``bracket_outcome``. >= 0."""
    H = o.shape[1]
    sl = entry - side * sl_atr * atr
    hit_sl = (lo <= sl[:, None]) if side > 0 else (h >= sl[:, None])
    j_sl = np.where(hit_sl.any(1), hit_sl.argmax(1), H)
    fav = (side * ((h if side > 0 else lo) - entry[:, None])) / atr[:, None]
    fav = np.where(np.arange(H)[None, :] < j_sl[:, None], fav, -np.inf)
    return np.maximum(fav.max(1), 0.0)


def label_symbol(df: pd.DataFrame, recost_inputs: bool = False, tp_rows=None, mfe: bool = False) -> pd.DataFrame:
    """Decision rows for one symbol: every DECISION_EVERY_H-th bar whose close is the decision time. ``recost_inputs``
    (universe-costed only) adds per_r_* / nwin_*; off by default so every other caller's frame is byte-identical.
    ``tp_rows`` (D6 quantile TP head, RQ-20261118-04a5-02): callable(ts_of_rows, side_name) -> (N,) TP in ATR per row,
    passed to ``bracket_outcome`` as an array; None (default) = the fixed TP, byte-identical. ``mfe`` adds mfe_long /
    mfe_short (``mfe_before_sl``); off by default."""
    o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
    atr = pd.Series(tr).rolling(ATR_N, min_periods=ATR_N).mean().to_numpy()
    ts = df["ts"]
    close_hour = (ts + pd.Timedelta(hours=1)).dt.hour.to_numpy()
    N = len(df)
    H = HORIZON_H
    cand = np.where((close_hour % DECISION_EVERY_H == 0) & ~np.isnan(atr))[0]
    cand = cand[cand + H < N]
    # require the H forward bars to be contiguous hourly bars (no data hole)
    t_ns = ts.to_numpy().astype("datetime64[ns]").astype("int64")   # explicit ns: pandas 3 parses to ms units
    contiguous = (t_ns[cand + H] - t_ns[cand]) == H * 3_600_000_000_000
    cand = cand[contiguous]
    win = cand[:, None] + np.arange(1, H + 1)[None, :]
    Ob, Hh, Lb, Cb = o[win], h[win], lo[win], c[win]
    entry = Ob[:, 0]
    a = atr[cand]
    risk = SL_ATR * a
    out = {"i": cand, "ts": ts.to_numpy()[cand], "atr": a, "entry": entry}
    t_entry_s = (t_ns[cand + 1] / 1e9)
    for name, side in (("long", 1), ("short", -1)):
        if tp_rows is None:
            px, j, reason = bracket_outcome(Ob, Hh, Lb, Cb, entry, a, side)
        else:
            px, j, reason = bracket_outcome(Ob, Hh, Lb, Cb, entry, a, side, tp_atr=np.asarray(tp_rows(out["ts"], name), float))
        if mfe:
            out[f"mfe_{name}"] = mfe_before_sl(Ob, Hh, Lb, entry, a, side)
        gross = side * (px - entry) / risk
        # exit time: SL/TP fill inside bar j (use that bar's open time + 1h as a conservative upper bound);
        # a time stop exits at bar H's close
        t_exit_s = t_ns[cand + j] / 1e9 + 3600.0
        fee, slip, fund = _cost_r(entry, px, risk, t_entry_s, t_exit_s)
        out[f"gross_{name}"] = gross
        out[f"net_{name}"] = gross - fee - slip - fund
        out[f"cost_{name}"] = fee + slip + fund
        out[f"reason_{name}"] = reason
        out[f"bars_{name}"] = j
        if not recost_inputs:
            continue
        # re-costing inputs for universe-costed (a24c-01): price-per-R and funding windows crossed
        out[f"per_r_{name}"] = ((np.abs(entry) + np.abs(px)) / 2.0) / risk
        from src.runtime.execution_costs import FUNDING_WINDOW_HOURS
        w = FUNDING_WINDOW_HOURS * 3600.0
        out[f"nwin_{name}"] = np.floor(t_exit_s / w) - np.floor(t_entry_s / w)
    return pd.DataFrame(out)


# ----------------------------------------------------------------------------------------------- features
def features_symbol(df: pd.DataFrame) -> pd.DataFrame:
    c, h, lo, v = (df[k].astype(float) for k in ("close", "high", "low", "volume"))
    lr = np.log(c).diff()
    vol24 = lr.rolling(24).std()
    vol168 = lr.rolling(168).std()
    f = pd.DataFrame({"ts": df["ts"]})
    for k in (1, 4, 12, 24, 72, 168):
        f[f"ret_{k}"] = (np.log(c) - np.log(c.shift(k))) / (vol24 * np.sqrt(k))
    f["vol24"] = vol24
    f["vol_ratio"] = vol24 / vol168
    pc = c.shift(1)
    tr = pd.concat([h - lo, (h - pc).abs(), (lo - pc).abs()], axis=1).max(axis=1)
    f["atr_pct"] = tr.rolling(ATR_N).mean() / c
    for k in (24, 168):
        hi, lw = h.rolling(k).max(), lo.rolling(k).min()
        f[f"range_pos_{k}"] = (c - lw) / (hi - lw).replace(0, np.nan)
    lv = np.log1p(v)
    f["vol_z"] = (lv - lv.rolling(168).mean()) / lv.rolling(168).std()
    up = lr.clip(lower=0).rolling(14).mean()
    dn = (-lr.clip(upper=0)).rolling(14).mean()
    f["rsi14"] = up / (up + dn).replace(0, np.nan)
    close_ts = df["ts"] + pd.Timedelta(hours=1)
    f["hour"] = close_ts.dt.hour
    f["dow"] = close_ts.dt.dayofweek
    f["ret24_raw"] = np.log(c) - np.log(c.shift(24))
    return f


FEATURES = ["ret_1", "ret_4", "ret_12", "ret_24", "ret_72", "ret_168", "vol24", "vol_ratio", "atr_pct",
            "range_pos_24", "range_pos_168", "vol_z", "rsi14", "hour", "dow",
            "xs_rank_ret24", "btc_ret24", "btc_vol24", "breadth_up24", "rel_vol"]


def regrid_hourly(df: pd.DataFrame) -> pd.DataFrame:
    """Reindex one symbol's bars onto a complete hourly grid so a data hole becomes NaN bars, not a seam. Without it the
    positional rolling features (ret_k, vol_ratio, vol_z, range_pos, atr) silently span the hole (ENTRY-GRADE-REPRO)."""
    full = pd.date_range(df["ts"].min(), df["ts"].max(), freq="1h", tz="UTC")
    return df.set_index("ts").reindex(full).rename_axis("ts").reset_index()


def mask_dead_bars(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Bars with ZERO volume -> NaN OHLCV (row ML-ENTRY-DEAD-REF-FLAT-BARS). Binance Vision keeps publishing flat,
    zero-volume bars for a perp after it is delisted (measured: BAL / BLZ / DEFI / FTM / OMG through 2026-10, quote
    volume 0, ret24 == 0 on every bar). Unmasked they enter the cross-sectional features as ret 0 / vol 0 members, while
    the live path (src/runtime/ml_decision_features._same_ts_row) cannot fetch a delisted perp and drops it. Masked, a
    dead symbol leaves the cross-section exactly as it does live; the NaN bars are handled like any data hole."""
    v = pd.to_numeric(df["volume"], errors="coerce")
    dead = (v == 0).to_numpy()
    if not dead.any():
        return df, 0
    df = df.copy()
    df.loc[dead, ["open", "high", "low", "close", "volume"]] = np.nan
    return df, int(dead.sum())


def build_table(cache: Path, symbols: list[str], xs_symbols: list[str] | None = None,
                recost_inputs: bool = False, hole_safe: bool = True, *, mask_dead: bool = False) -> pd.DataFrame:
    """``xs_symbols`` None: cross-sectional context over ``symbols`` (the c692-01 recipe, unchanged). Given: context is
    computed against that fixed REFERENCE set for every row, so a row's inputs do not depend on which other symbols are
    in the table (the c692-04 training-universe arms).
    ``hole_safe`` (default True since ML-ENTRY-HOLE-SAFE-ADOPT, 2026-11-12): bars are regridded hourly so a data hole is NaN
    bars, never a seam in the positional rolling features; rows touching it are dropped, not refused. ``False`` reproduces the
    legacy build. Hourly crypto only: equity sessions are legitimately non-contiguous, never pass it there.
    ``mask_dead`` (opt-in, ML-ENTRY-DEAD-REF-FLAT-BARS; the weekly retrain passes True): zero-volume bars become NaN before
    any feature, so a delisted perp's flat bars never count in the cross-section. Per-symbol masked counts land in
    ``tab.attrs["dead_bars_masked"]``. False reproduces every earlier table byte-for-byte."""
    rows, feats, masked = [], {}, {}
    for sym in symbols:
        df = pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True)
        if mask_dead:
            df, n_dead = mask_dead_bars(df)
            if n_dead:
                masked[sym] = n_dead
        if hole_safe:   # default ON (ML-ENTRY-HOLE-SAFE-ADOPT); hole_safe=False reproduces a pre-2026-11-12 table byte-for-byte
            df = regrid_hourly(df)
        f = features_symbol(df)
        feats[sym] = f
        lab = label_symbol(df, recost_inputs=recost_inputs)
        lab = lab.join(f.drop(columns=["ts"]), on="i")
        lab["symbol"] = sym
        rows.append(lab)
    tab = pd.concat(rows, ignore_index=True)
    # cross-sectional context at the same timestamp (point-in-time: every input is <= bar t's close)
    r24 = pd.DataFrame({s: feats[s].set_index("ts")["ret24_raw"] for s in symbols})
    v24 = pd.DataFrame({s: feats[s].set_index("ts")["vol24"] for s in symbols})
    rank = r24.rank(axis=1, pct=True)
    breadth = (r24 > 0).sum(axis=1) / r24.notna().sum(axis=1)
    med_vol = v24.median(axis=1)
    key = pd.MultiIndex.from_arrays([tab["ts"], tab["symbol"]])
    if xs_symbols is None:
        tab["xs_rank_ret24"] = rank.stack().reindex(key).to_numpy()
    else:
        missing = [x for x in xs_symbols if x not in r24.columns]
        if missing:
            raise RuntimeError(f"cross-sectional reference symbols not in the table: {missing[:5]} (+{max(0, len(missing)-5)})")
        ref = r24[list(xs_symbols)]
        v24 = v24[ref.columns]
        breadth = (ref > 0).sum(axis=1) / ref.notna().sum(axis=1)
        med_vol = v24.median(axis=1)
        own = r24.stack().reindex(key).to_numpy()
        refv = ref.reindex(tab["ts"]).to_numpy()
        valid = (~np.isnan(refv)).sum(axis=1)
        less = (refv < own[:, None]).sum(axis=1)
        eq = (refv == own[:, None]).sum(axis=1)
        tab["xs_rank_ret24"] = np.where(valid > 0, (less + 0.5 * eq) / np.maximum(valid, 1), np.nan)
    tab["btc_ret24"] = r24["BTCUSDT"].reindex(tab["ts"]).to_numpy()
    tab["btc_vol24"] = v24["BTCUSDT"].reindex(tab["ts"]).to_numpy()
    tab["breadth_up24"] = breadth.reindex(tab["ts"]).to_numpy()
    tab["rel_vol"] = tab["vol24"].to_numpy() / med_vol.reindex(tab["ts"]).to_numpy()
    tab = tab.replace([np.inf, -np.inf], np.nan)
    tab = tab.dropna(subset=["net_long", "net_short", "ret_168", "vol_ratio"]).reset_index(drop=True)
    tab["ts"] = pd.to_datetime(tab["ts"], utc=True)
    if tab.empty or tab.symbol.nunique() < max(1, len(symbols) // 2):
        raise RuntimeError(f"label table degenerate: rows={len(tab)} symbols={tab.symbol.nunique()} of {len(symbols)}")
    tab.attrs["dead_bars_masked"] = masked
    return tab


# ----------------------------------------------------------------------------------------------- model + policy
def fit_predict(train: pd.DataFrame, test: pd.DataFrame, features: list[str] | None = None,
                n_jobs: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    import lightgbm as lgb
    feats = FEATURES if features is None else features
    params = LGB_PARAMS if n_jobs is None else {**LGB_PARAMS, "n_jobs": n_jobs}
    preds = []
    for side in ("long", "short"):
        m = lgb.LGBMRegressor(**params)
        m.fit(train[feats], train[f"net_{side}"])
        # provenance: predict — LGBMRegressor.predict is the regressed net R of that side, not a probability
        preds.append(m.predict(test[feats]))
    return preds[0], preds[1]


def policy(test: pd.DataFrame, p_long: np.ndarray, p_short: np.ndarray, tau: float) -> pd.DataFrame:
    """Sequential per symbol: at each decision bar with no open position, take the better side iff its predicted net R
    > tau; the position blocks the symbol until its exit bar. Returns the taken decisions."""
    t = test.assign(p_long=p_long, p_short=p_short).sort_values(["symbol", "i"])
    out = []
    for sym, g in t.groupby("symbol", sort=False):
        busy_until = -1
        for row in g.itertuples(index=False):
            if row.i <= busy_until:
                continue
            side = "long" if row.p_long >= row.p_short else "short"
            p = row.p_long if side == "long" else row.p_short
            if p > tau:
                bars = getattr(row, f"bars_{side}")
                out.append((sym, row.ts, side, getattr(row, f"net_{side}"), getattr(row, f"gross_{side}"),
                            getattr(row, f"cost_{side}"), int(getattr(row, f"reason_{side}")), p))
                busy_until = row.i + bars
    return pd.DataFrame(out, columns=["symbol", "ts", "side", "net_r", "gross_r", "cost_r", "reason", "pred"])


def sequential_baseline(test: pd.DataFrame, choose, rng=None) -> pd.DataFrame:
    """A non-model policy under the same one-position-per-symbol mechanics. ``choose(rng)`` -> 'long'|'short'|None."""
    t = test.sort_values(["symbol", "i"])
    out = []
    for sym, g in t.groupby("symbol", sort=False):
        busy_until = -1
        for row in g.itertuples(index=False):
            if row.i <= busy_until:
                continue
            side = choose(rng)
            if side is None:
                continue
            out.append((sym, getattr(row, f"net_{side}")))
            busy_until = row.i + getattr(row, f"bars_{side}")
    return pd.DataFrame(out, columns=["symbol", "net_r"])


def summarize(taken: pd.DataFrame) -> dict:
    if taken.empty:
        return {"n": 0, "mean_net_r": None}
    s = {"n": len(taken), "mean_net_r": float(taken.net_r.mean()), "sum_net_r": float(taken.net_r.sum()),
         "se_net_r": float(taken.net_r.std(ddof=1) / np.sqrt(len(taken))) if len(taken) > 1 else None,
         "mean_gross_r": float(taken.gross_r.mean()) if "gross_r" in taken else None,
         "mean_cost_r": float(taken.cost_r.mean()) if "cost_r" in taken else None,
         "n_symbols": int(taken.symbol.nunique())}
    if "side" in taken:
        s["by_side"] = {k: {"n": len(g), "mean_net_r": float(g.net_r.mean())} for k, g in taken.groupby("side")}
        s["exit_reason_counts"] = {str({0: "time", 1: "sl", 2: "tp"}[k]): int(v)
                                   for k, v in taken.reason.value_counts().items()}
        by_sym = taken.groupby("symbol").net_r.sum()
        top = by_sym.abs().idxmax()
        ex = taken[taken.symbol != top]
        s["ex_max_symbol"] = {"symbol": top, "n": len(ex), "mean_net_r": float(ex.net_r.mean()) if len(ex) else None}
        m = taken.assign(month=pd.to_datetime(taken.ts, utc=True).dt.strftime("%Y-%m")).groupby("month").net_r
        s["by_month"] = {k: {"n": int(v.count()), "mean_net_r": round(float(v.mean()), 4)} for k, v in m}
        rng = np.random.default_rng(SEED)
        bs = [taken.net_r.sample(len(taken), replace=True, random_state=int(rng.integers(1 << 31))).mean()
              for _ in range(500)]
        s["bootstrap_ci95_mean_net_r_reported_not_gating"] = [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]
    return s


def purge_train(tab: pd.DataFrame, test_start: pd.Timestamp) -> pd.DataFrame:
    cut = test_start - pd.Timedelta(days=EMBARGO_DAYS) - pd.Timedelta(hours=HORIZON_H + 1)
    return tab[tab.ts < cut]


def walk_forward(tab: pd.DataFrame, features: list[str] | None = None, dev_folds: list[str] | None = None,
                 dev_end: str | None = None, n_jobs: int | None = None) -> dict:
    """Defaults reproduce c692-01 exactly (FEATURES, DEV_FOLDS, HOLDOUT_START); the optional arguments serve the v2 units."""
    end = dev_end or HOLDOUT_START
    dev = tab[tab.ts < pd.Timestamp(end, tz="UTC")]
    bounds = [pd.Timestamp(x, tz="UTC") for x in (dev_folds or DEV_FOLDS)] + [pd.Timestamp(end, tz="UTC")]
    folds, per_tau = [], {tau: [] for tau in TAU_GRID}
    for a, b in itertools.pairwise(bounds):
        test = dev[(dev.ts >= a) & (dev.ts < b)]
        # the fold's test rows must also stop H bars before b so no label reads past the fold
        test = test[test.ts < b - pd.Timedelta(hours=HORIZON_H + 1)]
        train = purge_train(dev, a)
        pl, ps = fit_predict(train, test, features, n_jobs)
        rec = {"test_start": str(a.date()), "test_end": str(b.date()), "n_train": len(train), "n_test_rows": len(test)}
        for tau in TAU_GRID:
            tk = policy(test, pl, ps, tau)
            per_tau[tau].append(tk)
            rec[f"tau_{tau}"] = {"n": len(tk), "mean_net_r": float(tk.net_r.mean()) if len(tk) else None,
                                 "sum_net_r": float(tk.net_r.sum()) if len(tk) else 0.0}
        folds.append(rec)
        print(json.dumps(rec), flush=True)
    pooled = {}
    for tau in TAU_GRID:
        allk = pd.concat(per_tau[tau]) if per_tau[tau] else pd.DataFrame(columns=["net_r"])
        pooled[str(tau)] = {"n": len(allk), "mean_net_r": float(allk.net_r.mean()) if len(allk) else None,
                            "folds_positive": int(sum(1 for f in folds if (f[f"tau_{tau}"]["mean_net_r"] or -1) > 0))}
    eligible = [t for t in TAU_GRID if pooled[str(t)]["n"] >= TAU_MIN_DEV_N and pooled[str(t)]["mean_net_r"] is not None]
    tau_star = max(eligible, key=lambda t: (pooled[str(t)]["mean_net_r"], t)) if eligible else None
    return {"folds": folds, "pooled_by_tau": pooled, "tau_star": tau_star,
            "tau_rule": f"argmax pooled dev mean net R per decision over TAU_GRID with dev n >= {TAU_MIN_DEV_N}; tie -> larger tau"}


def holdout(tab: pd.DataFrame, tau: float, features: list[str] | None = None, start: str | None = None,
            end: str | None = None, n_jobs: int | None = None) -> dict:
    """Defaults reproduce c692-01 (window = HOLDOUT_START..). v2 units pass their own sealed window; the CALLER must have
    claimed the read from scripts/research/holdout_lock.py first."""
    hs = pd.Timestamp(start or HOLDOUT_START, tz="UTC")
    train = purge_train(tab[tab.ts < hs], hs)
    test = tab[tab.ts >= hs]
    if end:
        test = test[test.ts < pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)]
    pl, ps = fit_predict(train, test, features, n_jobs)
    taken = policy(test, pl, ps, tau)
    res = {"n_train": len(train), "n_test_rows": len(test), "test_symbols": int(test.symbol.nunique()),
           "window": [str(test.ts.min()), str(test.ts.max())], "model": summarize(taken)}
    # baselines under identical mechanics
    res["baseline_no_trade"] = {"n": 0, "mean_net_r": 0.0}
    al = sequential_baseline(test, lambda r: "long")
    res["baseline_always_long"] = {"n": len(al), "mean_net_r": float(al.net_r.mean())}
    ash = sequential_baseline(test, lambda r: "short")
    res["baseline_always_short_reported"] = {"n": len(ash), "mean_net_r": float(ash.net_r.mean())}
    n_free = len(sequential_baseline(test, lambda r: "long"))  # free decision slots under always-take mechanics
    p_take = min(1.0, len(taken) / max(1, n_free))
    p_long = float((taken.side == "long").mean()) if len(taken) else 0.5
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(RANDOM_DRAWS):
        rd = sequential_baseline(test, lambda r: (("long" if r.random() < p_long else "short") if r.random() < p_take else None), rng)
        draws.append(float(rd.net_r.mean()) if len(rd) else 0.0)
    m = res["model"]["mean_net_r"]
    res["baseline_random_matched"] = {"draws": RANDOM_DRAWS, "p_take": p_take, "p_long": p_long,
                                      "mean_of_means": float(np.mean(draws)), "p95": float(np.percentile(draws, 95)),
                                      "model_percentile": float(np.mean([d < m for d in draws])) if m is not None else None}
    return res


def verdict(h: dict, bar: dict | None = None) -> tuple[str, str]:
    """``bar`` is the holdout ledger's deflated bar for this read (holdout_lock.claim_read(...)["bar"]). On the family's 1st read
    it is today's bar (mean >= 0); on the N-th read the mean must clear point_t_min standard errors (HOLDOUT-DEFLATED-REUSE)."""
    import holdout_lock as HL
    bar = bar or HL.bar_for(1)
    m = h["model"]
    n, mean, ns = m["n"], m["mean_net_r"], m.get("n_symbols", 0)
    if n < N_FLOOR or ns < SYMBOL_FLOOR:
        return "indeterminate", f"held-out n={n} (floor {N_FLOOR}) / symbols={ns} (floor {SYMBOL_FLOOR})"
    hurdle = f"{bar['point_t_min']:.2f} SE (read {bar['n_tries']} of the family on this window)"
    if HL.point_ok(mean, m.get("se_net_r"), bar):
        return "pass", f"held-out mean net R per decision {mean:+.4f} >= {hurdle} at n={n}, {ns} symbols"
    return "fail", f"held-out mean net R per decision {mean:+.4f} < {hurdle} at n={n}, {ns} symbols"


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    except Exception:  # noqa: BLE001  # allow-silent: provenance only; an empty sha is recorded, not hidden
        return ""


def run(args) -> int:
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    syms = universe()
    t0 = time.time()
    fetch_rep = fetch(cache, syms)
    tab = build_table(cache, syms)
    data_fp = hashlib.sha256(pd.util.hash_pandas_object(tab[["ts", "symbol", "net_long", "net_short"]], index=False)
                             .to_numpy().tobytes()).hexdigest()[:16]
    print(f"table rows={len(tab)} symbols={tab.symbol.nunique()} fp={data_fp} t={time.time()-t0:.0f}s", flush=True)
    label_stats = {"rows": len(tab), "dev_rows": int((tab.ts < pd.Timestamp(HOLDOUT_START, tz='UTC')).sum()),
                   "mean_net_long": float(tab.net_long.mean()), "mean_net_short": float(tab.net_short.mean()),
                   "mean_cost_r": float(tab.cost_long.mean()), "tie_rule": "SL", "entry": "next bar open"}
    wf = walk_forward(tab)
    if wf["tau_star"] is None:
        res = {"walk_forward": wf, "holdout": None}
        v, why = "indeterminate", f"no tau reached dev n >= {TAU_MIN_DEV_N}"
    else:
        import holdout_lock as HL  # record the read BEFORE any held-out outcome is touched; a re-read is graded on a deflated bar
        claim = HL.claim_read(args.model_id if args.model_id != "ENTRY-v1-universe-costed" else f"ENTRY-v1-{args.unit or 'run'}",
                              HOLDOUT_START, END, args.unit or "unregistered-run", args.reader,
                              Path(args.ledger) if args.ledger else HL.LEDGER,
                              train_end=str((pd.Timestamp(HOLDOUT_START) - pd.Timedelta(days=1)).date()))
        h = holdout(tab, wf["tau_star"])
        v, why = verdict(h, claim["bar"])
        res = {"walk_forward": wf, "holdout": h, "holdout_claim": claim}
    summary = {"schema": SCHEMA, "unit": args.unit, "verdict": v, "why": why, "git_sha": _git_sha(),
               "data_fingerprint": data_fp, "config": {k: globals()[k] for k in (
                   "START", "END", "HOLDOUT_START", "DECISION_EVERY_H", "HORIZON_H", "SL_ATR", "TP_ATR", "ATR_N",
                   "FEE_BPS", "EMBARGO_DAYS", "DEV_FOLDS", "TAU_GRID", "TAU_MIN_DEV_N", "N_FLOOR", "SYMBOL_FLOOR",
                   "RANDOM_DRAWS", "SEED", "LGB_PARAMS", "FEATURES")},
               "fetch": {"symbols": len(fetch_rep), "missing_months": {k: v.get("missing_months") for k, v in fetch_rep.items() if v.get("missing_months")}},
               "labels": label_stats, **res, "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    hm = (res.get("holdout") or {}).get("model") or {}
    meas = {"heldout_mean_net_r_per_decision": hm.get("mean_net_r"), "heldout_n": hm.get("n"),
            "heldout_n_symbols": hm.get("n_symbols"), "tau_star": wf["tau_star"],
            "dev_pooled_by_tau": wf["pooled_by_tau"], "data_fingerprint": data_fp, "git_sha": summary["git_sha"]}
    if res.get("holdout"):
        h = res["holdout"]
        meas.update({k: h[k] for k in ("baseline_no_trade", "baseline_always_long", "baseline_always_short_reported",
                                       "baseline_random_matched", "window")},
                    model_detail={k: hm.get(k) for k in ("mean_gross_r", "mean_cost_r", "by_side", "exit_reason_counts",
                                                         "ex_max_symbol", "bootstrap_ci95_mean_net_r_reported_not_gating")})
    vj = {"verdict": v, "read_state": "measured", "n": hm.get("n"),
          "population": (f"ENTRY decision model held-out decisions {HOLDOUT_START}..{END} on the 60-perp universe "
                         f"bp2-f4271084b120 (Binance Vision 1h), one position per symbol, reference bracket "
                         f"SL {SL_ATR} ATR / TP {TP_ATR} ATR / {HORIZON_H}h time stop, net of fee {FEE_BPS} + slip 3.0 bps + funding 1 bps/8h"),
          "measurement": meas, "note": why}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "why": why}), flush=True)
    return 0


# ----------------------------------------------------------------------------------------------- c692-04 universe arms
def traded_symbols() -> list[str]:
    """The bybit_2 data-pull list, re-parsed at run time (CLAUDE.md: never quote roster counts)."""
    from src.config.accounts_loader import load_accounts_dict
    return [str(x) for x in (load_accounts_dict()["bybit_2"].get("symbols") or [])]


def wide_universe() -> list[str]:
    """Every Binance Vision USDT-M perp passing the frozen-universe listing rule, with no cap (arm c)."""
    import broad_paths_corpus as bpc
    prefixes = bpc._s3_list(bpc._PREFIX)
    syms = [p.rstrip("/").split("/")[-1] for p in prefixes]
    syms = [x for x in syms if bpc._PERP.match(x)]
    spans = {}
    with cf.ThreadPoolExecutor(16) as ex:
        for sym, sp in zip(syms, ex.map(bpc._span, syms)):
            if sp:
                spans[sym] = sp
    return [r["symbol"] for r in bpc.select_universe(spans, n=10 ** 6)]


def arm_eval(tab: pd.DataFrame, train_syms: set, eval_syms: set) -> dict:
    hs = pd.Timestamp(HOLDOUT_START, tz="UTC")
    dev = tab[tab.ts < hs]
    bounds = [pd.Timestamp(x, tz="UTC") for x in DEV_FOLDS] + [hs]
    per_tau = {t: [] for t in TAU_GRID}
    for a, b in itertools.pairwise(bounds):
        test = dev[(dev.ts >= a) & (dev.ts < b - pd.Timedelta(hours=HORIZON_H + 1)) & dev.symbol.isin(eval_syms)]
        train = purge_train(dev[dev.symbol.isin(train_syms)], a)
        pl, ps = fit_predict(train, test)
        for t in TAU_GRID:
            per_tau[t].append(policy(test, pl, ps, t))
    pooled = {str(t): {"n": int(sum(len(x) for x in v)),
                       "mean_net_r": float(pd.concat(v).net_r.mean()) if sum(len(x) for x in v) else None}
              for t, v in per_tau.items()}
    elig = [t for t in TAU_GRID if pooled[str(t)]["n"] >= TAU_MIN_DEV_N]
    tau = max(elig, key=lambda t: (pooled[str(t)]["mean_net_r"], t)) if elig else None
    res = {"n_train_symbols": len(train_syms), "dev_pooled_by_tau": pooled, "tau_star": tau}
    if tau is None:
        res.update(verdict="indeterminate", why=f"no tau reaches dev n >= {TAU_MIN_DEV_N}")
        return res
    train = purge_train(dev[dev.symbol.isin(train_syms)], hs)
    test = tab[(tab.ts >= hs) & tab.symbol.isin(eval_syms)]
    pl, ps = fit_predict(train, test)
    tk = policy(test, pl, ps, tau)
    m = summarize(tk)
    res["heldout"] = m
    res["_taken"] = tk
    if m["n"] < N_FLOOR:
        res.update(verdict="indeterminate", why=f"held-out n={m['n']} < {N_FLOOR}")
    elif m["mean_net_r"] >= 0:
        res.update(verdict="pass", why=f"held-out mean net R {m['mean_net_r']:+.4f} >= 0 at n={m['n']}")
    else:
        res.update(verdict="fail", why=f"held-out mean net R {m['mean_net_r']:+.4f} < 0 at n={m['n']}")
    return res


def universe_arms(args) -> int:
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    traded, frozen = traded_symbols(), universe()
    wide = sorted(set(wide_universe()) | set(frozen) | set(traded))
    fetch(cache, wide)
    tab = build_table(cache, wide, xs_symbols=frozen)
    print(f"rows={len(tab)} symbols={tab.symbol.nunique()} t={time.time()-t0:.0f}s", flush=True)
    ev = set(traded)
    arms = {"a_traded": set(traded), "b_frozen60": set(frozen), "c_wide": set(tab.symbol.unique())}
    results = {}
    for name, ts in arms.items():
        results[name] = arm_eval(tab, ts, ev)
        print(name, results[name]["verdict"], results[name]["why"], f"t={time.time()-t0:.0f}s", flush=True)
    paired = {}
    for x in ("b_frozen60", "c_wide"):
        if "heldout" in results[x] and "heldout" in results["a_traded"]:
            paired[f"{x}_minus_a_mean_net_r"] = results[x]["heldout"]["mean_net_r"] - results["a_traded"]["heldout"]["mean_net_r"]
    for r in results.values():
        r.pop("_taken", None)
    passing = [k for k, r in results.items() if r["verdict"] == "pass"]
    if passing:
        adopt = max(passing, key=lambda k: results[k]["heldout"]["mean_net_r"])
        v = "pass"
    else:
        cand = {k: r["dev_pooled_by_tau"][str(r["tau_star"])]["mean_net_r"] for k, r in results.items() if r["tau_star"] is not None}
        adopt = max(cand, key=cand.get) if cand else None
        v = "fail" if any(r["verdict"] == "fail" for r in results.values()) else "indeterminate"
    meas = {"traded_symbols": traded, "n_wide_symbols": len(arms["c_wide"]), "arms": results, "paired_vs_a": paired,
            "adopted_arm": adopt, "git_sha": _git_sha(), "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(meas, indent=1, default=str) + "\n")
    records = [{"verdict": r["verdict"], "read_state": "measured", "n": (r.get("heldout") or {}).get("n"),
                "population": f"arm {k}: trained on {r['n_train_symbols']} symbols, scored on traded {traded} held-out {HOLDOUT_START}..{END}",
                "measurement": {kk: r[kk] for kk in r if kk not in ("dev_pooled_by_tau",)}, "note": r["why"]}
               for k, r in results.items()]
    vj = {"verdict": v, "read_state": "measured", "n": sum((r.get("heldout") or {}).get("n") or 0 for r in results.values()),
          "population": f"ENTRY training-universe arms a/b/c scored on the traded symbols {traded}, held-out {HOLDOUT_START}..{END}",
          "measurement": meas, "note": f"adopted arm: {adopt}", "records": records}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "adopted": adopt}), flush=True)
    return 0


# ----------------------------------------------------------------------------------------------- c692-06 traded subset
def fit_models(train: pd.DataFrame) -> dict:
    import lightgbm as lgb
    models = {}
    for side in ("long", "short"):
        m = lgb.LGBMRegressor(**LGB_PARAMS)
        m.fit(train[FEATURES], train[f"net_{side}"])
        models[side] = m
    return models


def traded_subset(args) -> int:
    """Precondition (b): the c692-01 final fit, unchanged, scored on the bybit_2 symbols. Also writes the frozen model
    artifact (LightGBM text dumps + feature list + tau + data fingerprint) that ML-ENTRY-LIVE-ADAPTER serves."""
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    tau = json.loads(Path(args.entry_summary).read_text())["walk_forward"]["tau_star"]
    syms, traded = universe(), traded_symbols()
    fetch(cache, syms)
    tab = build_table(cache, syms)
    hs = pd.Timestamp(HOLDOUT_START, tz="UTC")
    train = purge_train(tab[tab.ts < hs], hs)
    models = fit_models(train)
    test = tab[tab.ts >= hs]
    # provenance: predict — LGBMRegressor.predict is the regressed net R of that side, not a probability
    pl, ps = models["long"].predict(test[FEATURES]), models["short"].predict(test[FEATURES])
    taken_all = policy(test, pl, ps, tau)
    taken = taken_all[taken_all.symbol.isin(traded)]
    m = summarize(taken)
    per_sym = {k: {"n": len(g), "mean_net_r": float(g.net_r.mean())} for k, g in taken.groupby("symbol")}
    art = out / "model"
    art.mkdir(exist_ok=True)
    for side, mdl in models.items():
        mdl.booster_.save_model(str(art / f"entry_{side}.txt"))
    meta = {"schema": "ml_decision_entry_model/1", "features": FEATURES, "tau": tau, "train_rows": len(train),
            "train_end_exclusive": str(train.ts.max()), "lgb_params": LGB_PARAMS, "bracket": {"sl_atr": SL_ATR, "tp_atr": TP_ATR,
            "atr_n": ATR_N, "horizon_h": HORIZON_H, "decision_every_h": DECISION_EVERY_H}, "xs_reference": syms,
            "git_sha": _git_sha(), "pooled_heldout_mean_net_r": summarize(taken_all)["mean_net_r"]}
    (art / "meta.json").write_text(json.dumps(meta, indent=1, default=str) + "\n")
    if m["n"] < 30:
        v, why = "indeterminate", f"traded-symbol held-out n={m['n']} < 30"
    elif m["mean_net_r"] >= 0:
        v, why = "pass", f"traded-symbol held-out mean net R per decision {m['mean_net_r']:+.4f} >= 0 at n={m['n']}"
    else:
        v, why = "fail", f"traded-symbol held-out mean net R per decision {m['mean_net_r']:+.4f} < 0 at n={m['n']}"
    meas = {"traded_symbols": traded, "tau": tau, "traded": {k: m.get(k) for k in ("n", "mean_net_r", "sum_net_r", "mean_gross_r",
            "mean_cost_r", "by_side", "exit_reason_counts", "bootstrap_ci95_mean_net_r_reported_not_gating")},
            "per_symbol": per_sym, "pooled_reproduction": {"n": len(taken_all), "mean_net_r": meta["pooled_heldout_mean_net_r"]},
            "git_sha": meta["git_sha"], "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(meas, indent=1, default=str) + "\n")
    vj = {"verdict": v, "read_state": "measured", "n": m["n"], "measurement": meas, "note": why,
          "population": f"c692-01 frozen model (tau {tau}) held-out {HOLDOUT_START}..{END} decisions on the bybit_2 symbols {traded}"}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "why": why, "pooled_reproduction": meas["pooled_reproduction"]}), flush=True)
    return 0


# ----------------------------------------------------------------------------------------------- a24c-01 universe-costed
# RQ-20261101-a24c-01 (decision_rule RULE-RQ20261101-a24c-01-ENTRY-UNIVERSE-COSTED). Every constant below is copied from
# the unit as registered; none is a tuning knob.
UC_C_GRID = [10.0, 15.0, 20.0, 30.0, 50.0, float("inf")]
UC_DEV_MIN_N = 1000
UC_FWD_MIN_N = 300
UC_MIN_SYMBOLS = 10
UC_MAX_MISSING_COST = 0.10
UC_Q_USD = 5000.0
UC_N_TRIALS = 12                      # 6 C values x 2 arms
UC_FUND_BPS = 1.0
UC_FROZEN_FAMILY = "ENTRY-v1"         # any ledger claim whose model_id starts with this read the SAME frozen artifact
_DAILY = "https://data.binance.vision/data/futures/um/daily/klines"


def corwin_schultz_bps(h: np.ndarray, lo: np.ndarray) -> np.ndarray:
    """Corwin & Schultz (2012) two-bar high-low spread estimate, in bps, for each bar pair (t-1, t); negative -> 0."""
    h1, l1, h2, l2 = h[:-1], lo[:-1], h[1:], lo[1:]
    with np.errstate(divide="ignore", invalid="ignore"):
        beta = np.log(h1 / l1) ** 2 + np.log(h2 / l2) ** 2
        gamma = np.log(np.maximum(h1, h2) / np.minimum(l1, l2)) ** 2
        k = 3.0 - 2.0 * np.sqrt(2.0)
        alpha = (np.sqrt(2.0 * beta) - np.sqrt(beta)) / k - np.sqrt(gamma / k)
        s = 2.0 * (np.exp(alpha) - 1.0) / (1.0 + np.exp(alpha))
    return np.r_[np.nan, np.clip(s, 0.0, None) * 1e4]


def cost_table(df: pd.DataFrame, tick: float, turnover_ratio: float, q_usd: float = UC_Q_USD,
               quoted_spread_bps: float | None = None) -> pd.DataFrame:
    """Per calendar month: spread_bps (CS monthly median, floored at one tick at the month's median price),
    sigma_daily, adv_bybit (Binance median daily quote volume x Bybit/Binance turnover ratio), impact_bps round trip
    = 2 x 1e4 x sigma_daily x sqrt(Q / adv_bybit)."""
    d = df.copy()
    d["cs"] = corwin_schultz_bps(d["high"].to_numpy(float), d["low"].to_numpy(float))
    d["month"] = d["ts"].dt.strftime("%Y-%m")
    d["day"] = d["ts"].dt.floor("D")
    daily = d.groupby("day").agg(close=("close", "last"), qv=("volume", lambda v: float((v * d.loc[v.index, "close"]).sum())))
    daily["lr"] = np.log(daily.close).diff()
    daily["month"] = daily.index.strftime("%Y-%m")
    out = []
    for m, g in d.groupby("month"):
        dg = daily[daily.month == m]
        px = float(g.close.median())
        tick_bps = 1e4 * tick / px if px > 0 else np.nan
        # re-registration 2026-11-05 (manager decision on lane ML-WEEK-1105 report 1): the venue's QUOTED spread floored at one
        # tick replaces the Corwin-Schultz estimate, which reads intrabar volatility as spread on 1h crypto bars
        # (comms/research/RQ-20261101-a24c-01/local-20261105/RESULT.md). CS is kept, reported, never used for cost.
        base = float(np.nanmedian(g.cs)) if quoted_spread_bps is None else float(quoted_spread_bps)
        spread = max(base, tick_bps)
        sig = float(dg.lr.std())
        adv = float(dg.qv.median()) * turnover_ratio
        imp = 2.0 * 1e4 * sig * np.sqrt(q_usd / adv) if adv > 0 and np.isfinite(sig) else np.nan
        out.append({"month": m, "spread_bps": spread, "cs_bps_reported": float(np.nanmedian(g.cs)), "tick_bps": tick_bps, "sigma_daily": sig, "adv_bybit": adv,
                    "impact_bps": imp})
    return pd.DataFrame(out)


def recost(tab: pd.DataFrame, costs: dict[str, pd.DataFrame], impact_mult: float = 1.0) -> pd.DataFrame:
    """Replace the flat slippage with each row's symbol-month spread + impact; fee and funding as c692-01. Adds
    ``rt_bps_{side}`` (fee + spread + impact + funding) and ``cost_ok``. ``impact_mult`` = sqrt(Q'/Q) for sensitivity."""
    t = tab.copy()
    t["month"] = t["ts"].dt.strftime("%Y-%m")
    c = pd.concat([v.assign(symbol=k) for k, v in costs.items()], ignore_index=True)[["symbol", "month", "spread_bps", "impact_bps"]]
    t = t.merge(c, on=["symbol", "month"], how="left")
    t["cost_ok"] = t.spread_bps.notna() & t.impact_bps.notna()
    var_bps = t.spread_bps + t.impact_bps * impact_mult
    for side in ("long", "short"):
        bps = FEE_BPS + var_bps + UC_FUND_BPS * t[f"nwin_{side}"]
        t[f"rt_bps_{side}"] = bps
        t[f"cost_{side}"] = t[f"per_r_{side}"] * bps / 1e4
        t[f"net_{side}"] = t[f"gross_{side}"] - t[f"cost_{side}"]
    return t


def choose_c(dev_scored: pd.DataFrame, taken: pd.DataFrame) -> dict:
    """The registered liquidity rule on the DEV folds only: symbol IN iff its dev median round-trip bps <= C; C =
    argmax pooled dev mean net R per decision (re-costed) with dev n >= UC_DEV_MIN_N; tie -> larger C."""
    med = dev_scored.groupby("symbol").apply(lambda g: float(np.nanmedian(np.r_[g.rt_bps_long, g.rt_bps_short])),
                                             include_groups=False)
    by_c = {}
    for C in UC_C_GRID:
        u = sorted(med[med <= C].index)
        tk = taken[taken.symbol.isin(u)]
        by_c[str(C)] = {"n": len(tk), "n_symbols": len(u), "mean_net_r": float(tk.net_r.mean()) if len(tk) else None,
                        "universe": u}
    elig = [C for C in UC_C_GRID if by_c[str(C)]["n"] >= UC_DEV_MIN_N and by_c[str(C)]["mean_net_r"] is not None]
    c_star = max(elig, key=lambda C: (by_c[str(C)]["mean_net_r"], C)) if elig else None
    return {"dev_median_rt_bps": {k: round(v, 2) for k, v in med.items()}, "by_c": by_c, "c_star": c_star}


def prior_reads(start: str, end: str, ledger: Path | None = None) -> list[dict]:
    import holdout_lock
    rows = holdout_lock._rows(ledger or holdout_lock.LEDGER)
    return [r for r in rows if r["model_id"].startswith(UC_FROZEN_FAMILY) and holdout_lock._overlap(r["start"], r["end"], start, end)]


def uc_verdict(c_star, fwd: dict | None, gate: dict | None, missing_share: float | None, prior: list,
               bar: dict | None = None, gate_required: bool = True) -> tuple[str, str]:
    """``prior`` reads of the frozen family no longer block the read (HOLDOUT-DEFLATED-REUSE, operator 2026-11-05): they raise the
    bar, which arrives as ``bar`` from the holdout ledger claim."""
    import holdout_lock as HL
    bar = bar or HL.bar_for(len(prior) + 1)
    if c_star is None:
        return "indeterminate", f"no C reaches dev n >= {UC_DEV_MIN_N}"
    n, ns = fwd["n"], fwd.get("n_symbols", 0)
    if n < UC_FWD_MIN_N or fwd["universe_size"] < UC_MIN_SYMBOLS:
        return "indeterminate", f"forward n={n} (floor {UC_FWD_MIN_N}) / |U(C)|={fwd['universe_size']} (floor {UC_MIN_SYMBOLS})"
    if missing_share is not None and missing_share > UC_MAX_MISSING_COST:
        return "indeterminate", f"cost model missing for {missing_share:.1%} of U(C) decisions (> {UC_MAX_MISSING_COST:.0%})"
    a_ok = HL.point_ok(fwd["mean_net_r"], fwd.get("se_net_r"), bar)
    b_ok = (not gate_required) or bool(gate and gate.get("passed"))   # gate_required False: arm B is REPORTED, never gating (RQ-20261203-9f3b-01)
    why = (f"arm A forward mean net R {fwd['mean_net_r']:+.4f} at n={n}, {ns} symbols vs a {bar['point_t_min']:.2f}-SE hurdle (read "
           f"{bar['n_tries']} of the family on this window); arm B cost_gate {gate.get('reason') if gate else None}")
    return ("pass" if a_ok and b_ok else "fail"), why


def _binance_day_quote_volume(sym: str, day: str) -> float | None:
    import requests
    r = requests.get(f"{_DAILY}/{sym}/1d/{sym}-1d-{day}.zip", timeout=60)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    raw = zf.read(zf.namelist()[0]).decode().strip().split("\n")
    row = raw[-1].split(",")
    return float(row[7])


def _frozen_models(served: Path):
    import lightgbm as lgb
    meta = json.loads(served.read_text())
    bt = meta["booster_txt"]
    bt = bt if isinstance(bt, dict) else json.loads(bt)
    return meta, {k: lgb.Booster(model_str=v) for k, v in bt.items()}


def universe_costed(args) -> int:
    cache, out = Path(args.cache) / f"thru-{args.fwd_end}", Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    specs = json.loads(Path(args.bybit_specs).read_text())
    meta, models = _frozen_models(Path(args.served))
    tau, feats = float(meta["tau"]), meta["features"]
    feats = feats if isinstance(feats, list) else json.loads(feats.replace("'", '"'))
    ref = meta["xs_reference"]
    ref = ref if isinstance(ref, list) else json.loads(ref.replace("'", '"'))
    listed = {k for k, v in specs.items() if v and v.get("status") == "Trading" and v.get("contractType") == "LinearPerpetual"}
    cands = [s for s in ref if s in listed]
    fetch(cache, ref, end=args.fwd_end)
    tab = build_table(cache, ref, xs_symbols=ref, recost_inputs=True)
    # costs per symbol-month
    snap_day = args.snapshot_day
    costs, dropped = {}, {}
    for sym in cands:
        qv = _binance_day_quote_volume(sym, snap_day)
        tv = float(specs[sym].get("turnover24h") or 0)
        if not qv or not tv:
            dropped[sym] = "no Bybit/Binance turnover ratio"
            continue
        df = pd.read_pickle(cache / f"{sym}.pkl")
        q = None
        if args.spread_source == "quoted":
            q = specs[sym].get("spread_bps")
            if q is None:
                dropped[sym] = "no quoted spread in the snapshot"
                continue
        costs[sym] = cost_table(df, float(specs[sym]["tickSize"]), tv / qv, quoted_spread_bps=q)
    tab = tab[tab.symbol.isin(list(costs))].reset_index(drop=True)
    sc = recost(tab, costs)
    hs, fs = pd.Timestamp(HOLDOUT_START, tz="UTC"), pd.Timestamp(args.fwd_start, tz="UTC")
    print(f"rows={len(sc)} cands={len(cands)} costed={len(costs)} dropped={len(dropped)} t={time.time()-t0:.0f}s", flush=True)
    # dev folds: the c692-01 recipe refit per fold (dev only, never >= HOLDOUT_START), the frozen tau, re-costed net
    dev = sc[sc.ts < hs]
    bounds = [pd.Timestamp(x, tz="UTC") for x in DEV_FOLDS] + [hs]
    full_dev = tab[tab.ts < hs]
    taken_dev = []
    for a, b in itertools.pairwise(bounds):
        test = dev[(dev.ts >= a) & (dev.ts < b - pd.Timedelta(hours=HORIZON_H + 1))]
        pl, ps = fit_predict(purge_train(full_dev, a), test)
        taken_dev.append(policy(test, pl, ps, tau))
    taken_dev = pd.concat(taken_dev, ignore_index=True)
    rule = choose_c(dev, taken_dev)
    c_star = rule["c_star"]
    rule_c = c_star                                  # the dev-chosen liquidity C (reported as the secondary universe when C is forced)
    if getattr(args, "force_c", None) is not None:
        c_star = float(args.force_c)                  # a population FIXED BEFORE THE RUN (inf = every listed + costed symbol; no liquidity filter)
    prior = prior_reads(args.fwd_start, args.fwd_end, Path(args.ledger) if args.ledger else None)
    res = {"schema": "ml_decision_entry_universe_costed/1", "unit": args.unit, "tau": tau, "c_star": c_star,
           "liquidity_rule": rule, "candidates": cands, "dropped": dropped, "prior_reads_frozen": prior,
           "q_usd": UC_Q_USD, "snapshot_day": snap_day, "git_sha": _git_sha()}
    fwd, gate, missing, claim = None, None, None, None
    if c_star is not None:      # a prior read of the family raises the bar (claim["bar"]); it no longer blocks the read
        import holdout_lock
        claim = holdout_lock.claim_read(args.model_id, args.fwd_start, args.fwd_end, args.unit, args.reader,
                                        Path(args.ledger) if args.ledger else holdout_lock.LEDGER,
                                        train_end=str((hs - pd.Timedelta(days=1)).date()))   # family ENTRY
        U = rule["by_c"][str(c_star)]["universe"]
        fw = sc[(sc.ts >= fs) & (sc.ts < pd.Timestamp(args.fwd_end, tz="UTC") + pd.Timedelta(days=1)) & sc.symbol.isin(U)]
        # provenance: predict — Booster.predict is the regressed net R of that side, not a probability
        pl, ps = models["long"].predict(fw[feats]), models["short"].predict(fw[feats])
        tk = policy(fw, pl, ps, tau)
        fwd = {**summarize(tk), "universe_size": len(U), "universe": U}
        if rule_c is not None and rule_c != c_star:      # REPORTED, never gating: the dev-chosen liquidity-filtered universe on the same window
            U2 = rule["by_c"][str(rule_c)]["universe"]
            res["secondary_universe"] = {"c": rule_c, "n_symbols": len(U2), **summarize(tk[tk.symbol.isin(U2)])}
        missing = float((~fw.cost_ok).mean()) if len(fw) else None
        # arm B: every opportunity row, better side by prediction, taken iff pred > tau
        side_long = pl >= ps
        net = np.where(side_long, fw.net_long, fw.net_short)
        taken_flag = np.maximum(pl, ps) > tau
        from ml.promotion.cost_gate import evaluate_cost_gate
        g = evaluate_cost_gate(list(zip(taken_flag.tolist(), net.astype(float).tolist())),
                               eval_cost_bases={"net": len(fw)}, value_column="net_r", threshold=tau,
                               enforced=False, n_trials=UC_N_TRIALS)
        gate = g.to_dict()
        # reported, never gating
        flat = fw.copy()
        for side in ("long", "short"):
            flat[f"net_{side}"] = flat[f"gross_{side}"] - flat[f"per_r_{side}"] * (FEE_BPS + 3.0 + UC_FUND_BPS * flat[f"nwin_{side}"]) / 1e4
        res["reported"] = {
            "flat_3bps": summarize(policy(flat, pl, ps, tau))["mean_net_r"],
            "bybit2_symbols": summarize(tk[tk.symbol.isin(traded_symbols())]),
            "per_symbol": {k: {"n": len(v), "mean_net_r": float(v.net_r.mean())} for k, v in tk.groupby("symbol")},
            "impact_sensitivity": {}}
        for mult_name, q in (("q_x0.25", 0.25), ("q_x4", 4.0)):
            s2 = recost(tab[tab.symbol.isin(U)], costs, impact_mult=float(np.sqrt(q)))
            s2 = s2[(s2.ts >= fs) & (s2.ts < pd.Timestamp(args.fwd_end, tz="UTC") + pd.Timedelta(days=1))]
            # provenance: predict — Booster.predict is the regressed net R of that side, not a probability
            pl2, ps2 = models["long"].predict(s2[feats]), models["short"].predict(s2[feats])
            res["reported"]["impact_sensitivity"][mult_name] = summarize(policy(s2, pl2, ps2, tau))["mean_net_r"]
    v, why = uc_verdict(c_star, fwd, gate, missing, prior, (claim or {}).get("bar"), gate_required=getattr(args, "arm_b_gating", "yes") != "no")
    res.update({"verdict": v, "why": why, "forward": fwd, "arm_b_cost_gate": gate, "cost_missing_share": missing,
                "holdout_claim": claim, "elapsed_s": round(time.time() - t0)})
    (out / "summary.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    vj = {"verdict": v, "read_state": "measured", "n": (fwd or {}).get("n"), "note": why,
          "population": (f"frozen ml_decision_entry_v1 (tau {tau}) decisions {args.fwd_start}..{args.fwd_end} on U(C*={c_star}) of the "
                         f"Bybit-listed c692-01 reference symbols, each re-costed fee {FEE_BPS} + Corwin-Schultz spread + sqrt impact "
                         f"(Q {UC_Q_USD:.0f} USD) + funding {UC_FUND_BPS} bps/8h"),
          "measurement": {k: res[k] for k in ("c_star", "forward", "arm_b_cost_gate", "prior_reads_frozen", "cost_missing_share",
                                              "holdout_claim", "secondary_universe", "reported") if k in res} | {"dev_by_c": {k: {kk: vv for kk, vv in x.items() if kk != "universe"}
                                                                                     for k, x in rule["by_c"].items()}}}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "why": why, "c_star": c_star}), flush=True)
    return 0


def _self_test_universe_costed() -> None:
    import tempfile
    rng = np.random.default_rng(1)
    ts = pd.date_range("2024-01-01", periods=24 * 62, freq="h", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(ts))))
    liquid = pd.DataFrame({"ts": ts, "open": c, "high": c * 1.002, "low": c * 0.998, "close": c, "volume": 1e6})
    thin = liquid.assign(high=c * 1.03, low=c * 0.97, volume=10.0)
    ct_l = cost_table(liquid, 0.0001, 1.0)
    ct_t = cost_table(thin, 0.0001, 0.1)
    assert (ct_t.spread_bps > ct_l.spread_bps).all() and (ct_t.impact_bps > 50 * ct_l.impact_bps).all(), (ct_l, ct_t)
    # a one-tick floor: a price-1 symbol with a 0.01 tick cannot quote tighter than 100 bps
    flat = liquid.assign(high=liquid.close, low=liquid.close, close=1.0)
    assert abs(cost_table(flat, 0.01, 1.0).spread_bps.iloc[0] - 100.0) < 1e-9
    # quoted source: a 0.01 bps quote on a wide-bar symbol is used as quoted (not the CS estimate), and still floored at one tick
    qt = cost_table(thin, 1e-7, 1.0, quoted_spread_bps=0.01)
    assert (qt.spread_bps == 0.01).all() and (qt.cs_bps_reported > 1.0).all(), qt
    assert abs(cost_table(flat, 0.01, 1.0, quoted_spread_bps=0.01).spread_bps.iloc[0] - 100.0) < 1e-9
    # the dev rule excludes the planted illiquid symbol at any finite C it fails, and takes the larger C on a tie
    dev = pd.DataFrame({"symbol": ["L"] * 4 + ["T"] * 4, "rt_bps_long": [14] * 4 + [400] * 4, "rt_bps_short": [14] * 4 + [400] * 4})
    taken = pd.DataFrame({"symbol": ["L"] * 1200 + ["T"] * 1200, "net_r": [0.05] * 1200 + [-0.3] * 1200})
    r = choose_c(dev, taken)
    assert r["c_star"] == 50.0 and r["by_c"]["50.0"]["universe"] == ["L"], r["by_c"]
    # recost: a 0-spread 0-impact month equals fee + funding only
    tab = pd.DataFrame({"symbol": ["L"], "ts": [ts[0]], "gross_long": [1.0], "gross_short": [-1.0], "per_r_long": [10.0],
                        "per_r_short": [10.0], "nwin_long": [3.0], "nwin_short": [3.0]})
    rc = recost(tab, {"L": pd.DataFrame({"month": ["2024-01"], "spread_bps": [0.0], "impact_bps": [0.0]})})
    assert abs(rc.net_long.iloc[0] - (1.0 - 10.0 * (FEE_BPS + 3.0) / 1e4)) < 1e-12
    # the window clause: a prior frozen-v1 read makes the verdict indeterminate whatever the numbers
    with tempfile.TemporaryDirectory() as d:
        led = Path(d) / "reads.jsonl"
        led.write_text(json.dumps({"model_id": "ENTRY-v1-frozen-ref-x", "start": "2026-10-01", "end": "2026-10-31",
                                   "read_at": "t", "reader": "r", "unit": "u"}) + "\n")
        pr = prior_reads("2026-10-01", "2026-10-31", led)
        assert len(pr) == 1 and not prior_reads("2026-11-01", "2026-11-30", led)
        # a prior read no longer blocks (HOLDOUT-DEFLATED-REUSE): it raises the bar. mean 0.01 at se 0.05 clears read 1 (>= 0) but
        # not read 2 (needs >= 0.52 se, t here 0.2); mean 0.01 at se 0.005 (t = 2) clears both
        fw = {"n": 999, "n_symbols": 40, "universe_size": 40, "mean_net_r": 0.01, "se_net_r": 0.05}
        assert uc_verdict(50.0, fw, {"passed": True}, 0.0, pr)[0] == "fail"
        assert uc_verdict(50.0, fw, {"passed": True}, 0.0, [])[0] == "pass"
        assert uc_verdict(50.0, {**fw, "se_net_r": 0.005}, {"passed": True}, 0.0, pr)[0] == "pass"
    v, _ = uc_verdict(50.0, {"n": 999, "n_symbols": 40, "universe_size": 40, "mean_net_r": 0.01}, {"passed": True}, 0.0, [])
    assert v == "pass"
    v, _ = uc_verdict(50.0, {"n": 999, "n_symbols": 40, "universe_size": 40, "mean_net_r": 0.01}, {"passed": False, "reason": "x"}, 0.0, [])
    assert v == "fail"
    print("universe-costed self-test ok")


# ----------------------------------------------------------------------------------------------- self-test
# ----------------------------------------------------------------------------------------------- by-side-by-fold
# ML-D3-UNLOCK-20261123 (IPW-ML-ENTRY-SIDE-SPLIT). Descriptive: does the long-loses / short-earns split of the served ENTRY model
# persist across the dev folds, or is it one regime? Nothing here selects a model, a tau or a gate; tau is the served tau.
SF_EXT_FOLDS = ["2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01", "2026-10-01"]   # post-dev folds, read only with --ext-folds


def side_stats(taken: pd.DataFrame) -> dict:
    """n, mean net R, iid se, week-clustered se, mean gross R and mean cost R for one set of taken decisions."""
    n = len(taken)
    if n == 0:
        return {"n": 0, "mean_net_r": None, "se_net_r": None, "se_week_clustered": None, "mean_gross_r": None, "mean_cost_r": None}
    r = taken.net_r.to_numpy(float)
    m = float(r.mean())
    wk = pd.to_datetime(taken.ts, utc=True).dt.strftime("%G-%V").to_numpy()
    dev = pd.Series(r - m).groupby(wk).sum().to_numpy()
    return {"n": n, "mean_net_r": m, "se_net_r": float(r.std(ddof=1) / np.sqrt(n)) if n > 1 else None,
            "se_week_clustered": float(np.sqrt((dev ** 2).sum()) / n) if n > 1 else None,
            "mean_gross_r": float(taken.gross_r.mean()), "mean_cost_r": float(taken.cost_r.mean())}


def split_by_side(taken: pd.DataFrame) -> dict:
    return {side: side_stats(taken[taken.side == side]) for side in ("long", "short")} | {"all": side_stats(taken)}


def fold_regime(test: pd.DataFrame) -> dict:
    """What the fold's market did, independent of any model: mean net R of ALWAYS taking each side (every decision row, no
    sequencing) and the always-long / always-short sequential baselines under the same one-position mechanics."""
    al = sequential_baseline(test, lambda r: "long")
    ash = sequential_baseline(test, lambda r: "short")
    return {"rows_mean_net_long": float(test.net_long.mean()), "rows_mean_net_short": float(test.net_short.mean()),
            "always_long_seq": {"n": len(al), "mean_net_r": float(al.net_r.mean()) if len(al) else None},
            "always_short_seq": {"n": len(ash), "mean_net_r": float(ash.net_r.mean()) if len(ash) else None}}


def persistence(folds: list[dict], key: str = "refit") -> dict:
    """Across-fold persistence of the split on the ``key`` arm: sign counts, and the mean of the per-fold (short - long) gap with a
    fold-level se (the folds are the independent units here; n_folds is small, so this is reported, never a gate)."""
    rows = [(f[key]["long"]["mean_net_r"], f[key]["short"]["mean_net_r"]) for f in folds
            if f.get(key) and f[key]["long"]["n"] and f[key]["short"]["n"]]
    gaps = np.array([sh - lo for lo, sh in rows], float)
    k = len(gaps)
    out = {"n_folds_with_both_sides": k, "folds_long_negative": int(sum(1 for lo, _ in rows if lo < 0)),
           "folds_short_positive": int(sum(1 for _, sh in rows if sh > 0)), "folds_short_beats_long": int((gaps > 0).sum())}
    if k > 1:
        sd = gaps.std(ddof=1)
        out |= {"mean_gap_short_minus_long": float(gaps.mean()), "se_gap_across_folds": float(sd / np.sqrt(k)),
                "t_gap_across_folds": float(gaps.mean() / (sd / np.sqrt(k))) if sd > 0 else None}
    return out


GATE_TREND_RULE = {"id": "RULE-ML-D3-SIDE-GATE-TREND-20261123", "min_delta_r": 0.05, "min_t": 2.0, "min_gated_n": 3000}


def gate_masks(test: pd.DataFrame, kind: str) -> tuple[np.ndarray, np.ndarray]:
    """Which sides a decision row may take. ``trend``: long only when the symbol's own trailing 168 h return is > 0, short only when
    < 0 (point-in-time: ret_168 is a bar-t-close feature). ``short_only``: the static gate, reported as the control."""
    if kind == "trend":
        return (test.ret_168.to_numpy() > 0), (test.ret_168.to_numpy() < 0)
    if kind == "short_only":
        return np.zeros(len(test), bool), np.ones(len(test), bool)
    raise ValueError(kind)


def arm_diff(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """mean(a.net_r) - mean(b.net_r) over two decision sets that need not be the same decisions (a gated arm re-sequences), with a
    week-clustered se from the influence of each ISO week on both means. Reported with n of each arm."""
    if len(a) < 2 or len(b) < 2:
        return {"n_a": len(a), "n_b": len(b), "delta": None, "se_week_clustered": None, "t": None}
    ma, mb = a.net_r.mean(), b.net_r.mean()
    wa = pd.Series(a.net_r.to_numpy() - ma).groupby(pd.to_datetime(a.ts, utc=True).dt.strftime("%G-%V").to_numpy()).sum() / len(a)
    wb = pd.Series(b.net_r.to_numpy() - mb).groupby(pd.to_datetime(b.ts, utc=True).dt.strftime("%G-%V").to_numpy()).sum() / len(b)
    c = wa.sub(wb, fill_value=0.0)
    se = float(np.sqrt((c ** 2).sum()))
    d = float(ma - mb)
    return {"n_a": len(a), "n_b": len(b), "mean_a": float(ma), "mean_b": float(mb), "delta": d, "se_week_clustered": se,
            "t": d / se if se > 0 else None}


def gate_verdict(d: dict, rule: dict = GATE_TREND_RULE) -> tuple[str, str]:
    """Registered rule: PASS iff delta >= min_delta AND t >= min_t AND gated n >= min_gated_n; FAIL iff n ok and delta + min_t*se < min_delta
    (the interval excludes the bar); INDETERMINATE otherwise."""
    if d.get("delta") is None or d["n_a"] < rule["min_gated_n"]:
        return "indeterminate", f"gated n={d.get('n_a')} < {rule['min_gated_n']} or no delta"
    if d["delta"] >= rule["min_delta_r"] and d["t"] is not None and d["t"] >= rule["min_t"]:
        return "pass", f"delta {d['delta']:+.4f} >= {rule['min_delta_r']} and t {d['t']:.2f} >= {rule['min_t']}"
    if d["delta"] + rule["min_t"] * d["se_week_clustered"] < rule["min_delta_r"]:
        return "fail", f"delta {d['delta']:+.4f} + {rule['min_t']} se {d['se_week_clustered']:.4f} < {rule['min_delta_r']}"
    return "indeterminate", f"delta {d['delta']:+.4f}, t {d['t']:.2f}: between the bars"


def by_side_by_fold(tab: pd.DataFrame, tau: float, frozen: dict, dev_folds: list[str] | None = None,
                    dev_end: str | None = None, ext_folds: list[str] | None = None, data_end: pd.Timestamp | None = None,
                    n_jobs: int | None = None, gates: list[str] | None = None) -> dict:
    """Per fold and per side: n, mean net R, se, cost stack. ``refit`` = the registered recipe refit per fold (the only OUT-OF-SAMPLE
    arm on dev folds). ``frozen[name]`` = (meta, boosters) of a served model scored on the same rows; it is IN-SAMPLE (flagged) for any fold that starts before the
    artifact's ``train_end_exclusive``, and out-of-sample only for folds after it. Other commands are untouched."""
    end = dev_end or HOLDOUT_START
    d_bounds = [pd.Timestamp(x, tz="UTC") for x in (dev_folds or DEV_FOLDS)] + [pd.Timestamp(end, tz="UTC")]
    bounds = list(itertools.pairwise(d_bounds))
    if ext_folds:
        eb = [pd.Timestamp(x, tz="UTC") for x in ext_folds] + [data_end or (tab.ts.max() + pd.Timedelta(hours=1))]
        bounds += list(itertools.pairwise(eb))
    dev_cut = pd.Timestamp(end, tz="UTC")
    out, pooled = [], {g: [] for g in (gates or [])} | {"both": []}
    for a, b in bounds:
        test = tab[(tab.ts >= a) & (tab.ts < b - pd.Timedelta(hours=HORIZON_H + 1))]
        if test.empty:
            continue
        train = purge_train(tab, a)       # expanding, strictly before a minus the registered embargo; dev folds see only dev rows
        pl, ps = fit_predict(train, test, None, n_jobs)
        rec = {"test_start": str(a.date()), "test_end": str(b.date()), "kind": "ext" if a >= dev_cut else "dev",
               "n_test_rows": len(test), "n_train": len(train), "regime": fold_regime(test),
               "refit": split_by_side(policy(test, pl, ps, tau)), "frozen": {}}
        if gates:
            rec["gated"] = {}
            both = policy(test, pl, ps, tau)
            if rec["kind"] == "dev":
                pooled["both"].append(both)
            for g in gates:
                lo, so = gate_masks(test, g)
                tk = policy(test, np.where(lo, pl, -np.inf), np.where(so, ps, -np.inf), tau)
                rec["gated"][g] = split_by_side(tk)
                if rec["kind"] == "dev":
                    pooled[g].append(tk)
        for name, (meta, boosters) in frozen.items():
            # provenance: predict — Booster.predict is the regressed net R of that side, not a probability
            fl = boosters["long"].predict(test[meta["features"]])
            fs = boosters["short"].predict(test[meta["features"]])
            te = pd.Timestamp(meta["train_end_exclusive"])
            te = te.tz_localize("UTC") if te.tzinfo is None else te
            rec["frozen"][name] = split_by_side(policy(test, fl, fs, tau)) | {"in_sample": bool(a < te)}
        out.append(rec)
        print(json.dumps({k: rec[k] for k in ("test_start", "test_end", "kind")} | {"refit": {s: (rec["refit"][s]["n"], rec["refit"][s]["mean_net_r"])
                                                                                      for s in ("long", "short")}}), flush=True)
    dev_f = [f for f in out if f["kind"] == "dev"]
    res = {"folds": out, "persistence_refit_dev": persistence(dev_f)}
    if ext_folds:
        res["persistence_refit_all"] = persistence(out)
    if gates:
        both = pd.concat(pooled["both"], ignore_index=True)
        res["gate_vs_both_dev"] = {g: arm_diff(pd.concat(pooled[g], ignore_index=True), both) for g in gates}
    return res


def side_fold_table(res: dict) -> str:
    rows = ["| fold | kind | arm | long n | long mean | long se | short n | short mean | short se | always-long | always-short |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]

    def f2(x):
        return "—" if x is None else f"{x:+.3f}"
    for f in res["folds"]:
        arms = {"refit": f["refit"]} | dict(f["frozen"])
        for arm, v in arms.items():
            tag = arm + (" (in-sample)" if v.get("in_sample") else "")
            rows.append(f"| {f['test_start']}..{f['test_end']} | {f['kind']} | {tag} | {v['long']['n']} | {f2(v['long']['mean_net_r'])} | "
                        f"{f2(v['long']['se_net_r'])} | {v['short']['n']} | {f2(v['short']['mean_net_r'])} | {f2(v['short']['se_net_r'])} | "
                        f"{f2(f['regime']['always_long_seq']['mean_net_r'])} | {f2(f['regime']['always_short_seq']['mean_net_r'])} |")
    return "\n".join(rows)


def side_by_fold_cmd(args) -> int:
    from datetime import date

    import ml_entry_retrain as R
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if args.fetch:
        R.fetch_through(cache, universe(), R.plan(date.fromisoformat(args.run_date)))
    tab = build_table(cache, universe())
    frozen, tau = {}, None
    for spec in args.frozen:
        name, _, path = spec.partition("=")
        meta, boosters = _frozen_models(Path(path))
        feats = meta["features"]
        meta = dict(meta, features=feats if isinstance(feats, list) else json.loads(feats.replace("'", '"')))
        frozen[name] = (meta, boosters)
        tau = float(meta["tau"]) if tau is None else tau
    tau = float(args.tau) if args.tau is not None else tau
    if tau is None:
        raise SystemExit("no tau: pass --frozen name=path or --tau")
    claim = None
    if args.ext_folds:
        import holdout_lock
        claim = holdout_lock.claim_read("ENTRY-v1-side-by-fold", "2025-10-01", str(tab.ts.max().date()), args.unit or "ml-side-by-fold",
                                        args.reader, Path(args.ledger) if args.ledger else holdout_lock.LEDGER, train_end="2025-09-22",
                                        family="ENTRY")
    res = by_side_by_fold(tab, tau, frozen, ext_folds=SF_EXT_FOLDS if args.ext_folds else None, data_end=tab.ts.max() + pd.Timedelta(hours=1),
                          gates=args.gate or None)
    res |= {"schema": "ml_decision_entry_side_by_fold/1", "unit": args.unit, "tau": tau, "git_sha": _git_sha(),
            "table_rows": len(tab), "table_max_ts": str(tab.ts.max()), "n_symbols": int(tab.symbol.nunique()),
            "cost_stack": f"fee {FEE_BPS} bps rt + slippage 3.0 bps + funding 1.0 bps/8h (label_symbol net R, same as the grade harness)",
            "frozen_models": {k: {"model_id": m.get("model_id"), "train_end_exclusive": m.get("train_end_exclusive")} for k, (m, _) in frozen.items()},
            "holdout_claim": claim, "read_state": "measured", "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    (out / "table.md").write_text(side_fold_table(res) + "\n")
    print(side_fold_table(res))
    print(json.dumps(res["persistence_refit_dev"]), flush=True)
    if "trend" in (args.gate or []):
        v, why = gate_verdict(res["gate_vs_both_dev"]["trend"])
        vj = {"verdict": v, "read_state": "measured", "n": res["gate_vs_both_dev"]["trend"]["n_a"], "note": why, "rule": GATE_TREND_RULE,
              "population": (f"registered recipe refit per dev fold {DEV_FOLDS[0]}..{HOLDOUT_START} (60-perp frozen universe), tau {tau}, "
                             f"trend-aligned side gate vs both sides, net R fee {FEE_BPS}+slip 3+funding 1 bps/8h, week-clustered se"),
              "measurement": {"gate_vs_both_dev": res["gate_vs_both_dev"], "persistence_refit_dev": res["persistence_refit_dev"]}}
        (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
        print(json.dumps({"verdict": v, "why": why}), flush=True)
    return 0


# ----------------------------------------------------------------------------------------------- lever arms (2026-11-24)
# ML-ENTRY-REVIEW-20261124 (docs/research/ml-entry-review-2026-11-24.md): the served model's side is set by MARKET-WIDE inputs
# (live SHAP: btc_vol24 +0.255 and btc_ret24 +0.114 toward long on the 22 crypto long packages since 11-16), i.e. a contrarian
# "buy the BTC panic" rule with no input that says which REGIME the panic is in. Two one-factor arms, both on the dev folds only:
#   regime  = the registered recipe + 5 slow market-STATE columns (REGIME_FEATURES), against a 5-column NOISE placebo (the lever map
#             records that the recipe overfits any extra column: 9 noise columns cost -0.017), so a pass must beat the placebo too;
#   top1    = per decision bar, take only the best-predicted symbol among those clearing tau (the 4-5 same-sign entries in one bar are
#             one bet), against a matched-random 1-of-k pick from the same candidates.
# Nothing here selects a tau, refits a served model, reads a held-out window or touches the order path.
REGIME_FEATURES = ["btc_ret168", "btc_ret720", "btc_vol_pct90d", "btc_dist_sma1200", "breadth_up168"]
NOISE_FEATURES = [f"noise_{k}" for k in range(len(REGIME_FEATURES))]
RANDOM_DRAWS = 100                         # matched-random 1-of-k draws per fold (top1 control), pooled
LEVER_RULE = {"id": "RULE-ML-ENTRY-LEVER-ARMS-20261124", "min_delta_r": 0.0068, "min_t": 2.0, "min_n": 3000,
              "min_folds_better": 6, "min_years_same_sign": 3}


def regime_columns(cache: Path, symbols: list[str], tab: pd.DataFrame, hole_safe: bool = True) -> pd.DataFrame:
    """The 5 REGIME_FEATURES per row of ``tab`` (joined on ts) plus NOISE_FEATURES (one N(0,1) draw per ts per column, shared across
    symbols like the market-wide columns they stand in for; seeded). Point-in-time: every input is a bar-t-close value."""
    btc = pd.read_pickle(cache / "BTCUSDT.pkl").reset_index(drop=True)
    if hole_safe:
        btc = regrid_hourly(btc)
    c = np.log(btc["close"].astype(float))
    lr = c.diff()
    v24 = lr.rolling(24).std()
    win = 2160                                          # 90 days of 1h bars
    pct = v24.rolling(win, min_periods=win).apply(lambda w: (w[:-1] < w[-1]).mean() if np.isfinite(w[-1]) else np.nan, raw=True)
    reg = pd.DataFrame({"ts": btc["ts"], "btc_ret168": c - c.shift(168), "btc_ret720": c - c.shift(720), "btc_vol_pct90d": pct,
                        "btc_dist_sma1200": c - np.log(btc["close"].astype(float).rolling(1200).mean())})
    r168 = {}
    for sym in symbols:
        df = pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True)
        if hole_safe:
            df = regrid_hourly(df)
        cc = np.log(df["close"].astype(float))
        r168[sym] = pd.Series((cc - cc.shift(168)).to_numpy(), index=df["ts"])
    r = pd.DataFrame(r168)
    reg = reg.set_index("ts")
    reg["breadth_up168"] = ((r > 0).sum(axis=1) / r.notna().sum(axis=1)).reindex(reg.index)
    rng = np.random.default_rng(SEED + 1124)
    for k in NOISE_FEATURES:
        reg[k] = rng.standard_normal(len(reg))
    out = reg.reindex(pd.to_datetime(tab["ts"], utc=True)).reset_index(drop=True)
    return out[REGIME_FEATURES + NOISE_FEATURES]


def policy_bar_topk(test: pd.DataFrame, p_long: np.ndarray, p_short: np.ndarray, tau: float, k: int = 1,
                    rng: np.random.Generator | None = None) -> pd.DataFrame:
    """``policy`` with a per-bar cap: at each ts, of the free symbols whose better side clears tau, take the top ``k`` by prediction
    (``rng`` given: k drawn at random from the same candidates, the matched-random control). A skipped symbol is NOT blocked."""
    t = test.assign(p_long=p_long, p_short=p_short).sort_values(["ts", "symbol"])
    busy: dict = {}
    out = []
    for ts, g in t.groupby("ts", sort=True):
        cand = []
        for row in g.itertuples(index=False):
            if row.i <= busy.get(row.symbol, -1):
                continue
            side = "long" if row.p_long >= row.p_short else "short"
            p = row.p_long if side == "long" else row.p_short
            if p > tau:
                cand.append((p, row, side))
        if not cand:
            continue
        if rng is None:
            pick = sorted(cand, key=lambda x: (-x[0], x[1].symbol))[:k]
        else:
            idx = rng.choice(len(cand), size=min(k, len(cand)), replace=False)
            pick = [cand[j] for j in sorted(idx)]
        for p, row, side in pick:
            out.append((row.symbol, row.ts, side, getattr(row, f"net_{side}"), getattr(row, f"gross_{side}"),
                        getattr(row, f"cost_{side}"), int(getattr(row, f"reason_{side}")), p))
            busy[row.symbol] = row.i + getattr(row, f"bars_{side}")
    return pd.DataFrame(out, columns=["symbol", "ts", "side", "net_r", "gross_r", "cost_r", "reason", "pred"])


def bar_risk(taken: pd.DataFrame) -> dict:
    """Per decision BAR (all entries at one ts summed, each at full risk): n bars, mean R per bar, sd, mean/sd, max drawdown in R.
    Reported, never gating: it is the concentration the per-trade sizing does not see."""
    if taken.empty:
        return {"n_bars": 0}
    b = taken.groupby("ts").net_r.sum().sort_index()
    eq = np.concatenate([[0.0], b.cumsum().to_numpy()])          # the book starts flat: a first-bar loss is a drawdown
    dd = float((np.maximum.accumulate(eq) - eq).max())
    sd = float(b.std(ddof=1)) if len(b) > 1 else None
    return {"n_bars": len(b), "mean_r_per_bar": float(b.mean()), "sd_r_per_bar": sd,
            "mean_over_sd": float(b.mean() / sd) if sd else None, "max_dd_r": dd,
            "mean_entries_per_bar": float(len(taken) / len(b))}


def lever_verdict(diffs: dict, folds_better: int, years_same: int, rule: dict = LEVER_RULE, control: str | None = None) -> tuple[str, str]:
    """PASS iff n >= min_n AND delta(arm - base) >= min_delta AND week-clustered t >= min_t AND (control given) delta(arm - control)
    >= min_delta AND arm beats base in >= min_folds_better dev folds AND the yearly delta has the PASS sign in >= min_years_same_sign
    years. FAIL iff n ok and delta + min_t*se < min_delta. INDETERMINATE otherwise."""
    d = diffs["vs_base"]
    if d.get("delta") is None or d["n_a"] < rule["min_n"]:
        return "indeterminate", f"arm n={d.get('n_a')} < {rule['min_n']} or no delta"
    ok_ctl = control is None or (diffs[control].get("delta") is not None and diffs[control]["delta"] >= rule["min_delta_r"])
    if (d["delta"] >= rule["min_delta_r"] and d["t"] is not None and d["t"] >= rule["min_t"] and ok_ctl
            and folds_better >= rule["min_folds_better"] and years_same >= rule["min_years_same_sign"]):
        return "pass", (f"delta {d['delta']:+.4f} t {d['t']:.2f}; control ok {ok_ctl}; folds {folds_better}; years {years_same}")
    if d["delta"] + rule["min_t"] * d["se_week_clustered"] < rule["min_delta_r"]:
        return "fail", f"delta {d['delta']:+.4f} + {rule['min_t']} se {d['se_week_clustered']:.4f} < {rule['min_delta_r']}"
    return "indeterminate", (f"delta {d['delta']:+.4f}, t {d['t']}; control ok {ok_ctl}; folds {folds_better}; years {years_same}")


# STALENESS + CAPACITY arms (drift-remediation step 3 for ml_entry, RQ-20261127-c4e2-02/-03). c4e2-01 (run 45976150814) found the
# served v1 (train_end 2025-09-22) at -0.085 R/decision on 2026-11 with a -0.46 R long side far outside its dev history; the side and
# regime arms are spent (f1a0-01/03, e1a7-01, d3a1-01). These arms ask whether FRESHER weighting (recency / rolling window) or a
# BIGGER learner (deeper GBDT, XGBoost on GPU) beats the registered expanding-window recipe on the same dev folds, policy and costs.
ARM_SPECS: dict[str, dict] = {
    **{f"rec{h}": {"kind": "recency", "half_life_days": h} for h in (90, 180, 365, 730)},
    **{f"win{m}": {"kind": "window", "months": m} for m in (12, 24, 36)},
    "lgb_big": {"kind": "lgb", "params": {"n_estimators": 2000, "learning_rate": 0.01, "num_leaves": 127, "min_child_samples": 200}},
    "xgb_d6": {"kind": "xgb", "params": {"max_depth": 6, "n_estimators": 600, "learning_rate": 0.05}},
    "xgb_d8": {"kind": "xgb", "params": {"max_depth": 8, "n_estimators": 2000, "learning_rate": 0.02}},
    "xgb_d10": {"kind": "xgb", "params": {"max_depth": 10, "n_estimators": 3000, "learning_rate": 0.01}},
}
# SCORE-BAND CAP arms (lever map research/levers/ml-entry.yaml declared lever `score_band_cap`, hypothesis "the top band is
# over-confident and loses"; never tested). The registered model abstains on a bar whose better-side predicted net R is above the
# CAP quantile of the TRAIN fold's in-sample better-side predictions that clear tau (fitted on train rows only, no test row read).
# Control: abstain on the same NUMBER of above-tau bars drawn at random (seeded), so the arm must beat removing that many trades
# blindly, not just removing trades. One knob changes: the upper bound; tau, recipe, costs and sequencing are the registered ones.
CAP_ARMS = {"cap95": 0.95, "cap90": 0.90, "cap80": 0.80}


def cap_threshold(train_best: np.ndarray, tau: float, q: float) -> float | None:
    """The q-quantile of the train-fold in-sample better-side predictions above tau; None if fewer than 50 clear tau."""
    above = train_best[train_best > tau]
    return float(np.quantile(above, q)) if len(above) >= 50 else None


def capped(p_long: np.ndarray, p_short: np.ndarray, cap: float | None) -> tuple[np.ndarray, np.ndarray]:
    """Abstain (both sides -inf) on rows whose better side is above ``cap``; None -> unchanged."""
    if cap is None:
        return p_long, p_short
    over = np.maximum(p_long, p_short) > cap
    return np.where(over, -np.inf, p_long), np.where(over, -np.inf, p_short)


def random_capped(p_long: np.ndarray, p_short: np.ndarray, tau: float, cap: float | None,
                  rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """The control: abstain on as many above-tau rows as ``capped`` removes, drawn uniformly from the above-tau rows."""
    if cap is None:
        return p_long, p_short
    best = np.maximum(p_long, p_short)
    k = int((best > cap).sum())
    pool = np.flatnonzero(best > tau)
    drop = np.zeros(len(best), bool)
    if k and len(pool):
        drop[rng.choice(pool, size=min(k, len(pool)), replace=False)] = True
    return np.where(drop, -np.inf, p_long), np.where(drop, -np.inf, p_short)


# CALIBRATION arms (lever map research/levers/ml-entry.yaml declared lever `calibration`, hypothesis "non-monotone remap repairs the
# top band"; manifest family `calibration` untested). Per fold the registered recipe is fitted on the first CAL_FIT_SHARE of the train
# rows (by time) and scores the rest (the calibration slice, out of sample for that fit). Each side's slice predictions are mapped to
# realised net R: cal_iso = isotonic (monotone), cal_bin10 = mean net R per decile of the slice's predictions (may be non-monotone).
# The full-train model's test predictions are then remapped and the registered policy (tau 0.10) applied. Control for cal_bin10:
# random_cal_bin10 = the same decile means permuted across deciles (seeded), i.e. the remap's size without its information.
CAL_ARMS = ("cal_iso", "cal_bin10")
CAL_FIT_SHARE = 0.8


def calib_map(pred_slice: np.ndarray, real_slice: np.ndarray, kind: str, rng: np.random.Generator | None = None):
    """A function pred -> calibrated net R fitted on the calibration slice. kind: iso | bin10 | bin10_perm."""
    if kind == "iso":
        from sklearn.isotonic import IsotonicRegression
        m = IsotonicRegression(out_of_bounds="clip").fit(pred_slice, real_slice)
        return m.predict
    edges = np.unique(np.quantile(pred_slice, np.linspace(0, 1, 11)))
    idx = np.clip(np.searchsorted(edges, pred_slice, side="right") - 1, 0, len(edges) - 2)
    means = np.array([real_slice[idx == b].mean() if (idx == b).any() else 0.0 for b in range(len(edges) - 1)])
    if kind == "bin10_perm":
        means = (rng or np.random.default_rng(SEED)).permutation(means)
    return lambda x: means[np.clip(np.searchsorted(edges, x, side="right") - 1, 0, len(edges) - 2)]


def calibrated_preds(train: pd.DataFrame, pl: np.ndarray, ps: np.ndarray, n_jobs: int | None,
                     rng: np.random.Generator) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """{arm: (p_long, p_short)} for cal_iso, cal_bin10 and the control random_cal_bin10; the slice never sees a test row."""
    tr = train.sort_values("ts")
    cut = int(len(tr) * CAL_FIT_SHARE)
    fit, sl = tr.iloc[:cut], tr.iloc[cut:]
    sl_l, sl_s = fit_predict(fit, sl, None, n_jobs)
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for arm, kind in (("cal_iso", "iso"), ("cal_bin10", "bin10"), ("random_cal_bin10", "bin10_perm")):
        fl = calib_map(sl_l, sl["net_long"].to_numpy(), kind, rng)
        fs = calib_map(sl_s, sl["net_short"].to_numpy(), kind, rng)
        out[arm] = (np.asarray(fl(pl), float), np.asarray(fs(ps), float))
    return out


XGB_BASE = {"tree_method": "hist", "subsample": 0.8, "colsample_bytree": 0.8, "min_child_weight": 50.0, "reg_lambda": 5.0,
            "random_state": SEED, "verbosity": 0}


def recency_weights(ts: pd.Series, fold_start: pd.Timestamp, half_life_days: float) -> np.ndarray:
    """0.5 ** (age / half-life), age = days from the row's bar to the fold's first test bar (every train row is older)."""
    age = (fold_start - pd.to_datetime(ts, utc=True)).dt.total_seconds().to_numpy() / 86400.0
    return np.power(0.5, np.clip(age, 0.0, None) / float(half_life_days))


def fit_predict_spec(train: pd.DataFrame, test: pd.DataFrame, spec: dict, fold_start: pd.Timestamp, n_jobs: int | None = None,
                     placebo: bool = False, xgb_device: str = "cpu") -> tuple[np.ndarray, np.ndarray]:
    """The registered two-regressor recipe with ONE thing changed per ``spec``. ``placebo`` (recency only) fits the same weight
    values shuffled across rows: the same effective sample size with the recency information removed."""
    feats, weight = FEATURES, None
    if spec["kind"] == "window":
        train = train[train.ts >= fold_start - pd.DateOffset(months=int(spec["months"]))]
    if spec["kind"] == "recency":
        weight = recency_weights(train.ts, fold_start, spec["half_life_days"])
        if placebo:
            weight = np.random.default_rng(SEED + int(fold_start.timestamp()) % 9973).permutation(weight)
    preds = []
    for side in ("long", "short"):
        if spec["kind"] == "xgb":
            import xgboost as xgb
            m = xgb.XGBRegressor(**XGB_BASE, **spec["params"], device=xgb_device, n_jobs=n_jobs or LGB_PARAMS["n_jobs"])
        else:
            import lightgbm as lgb
            params = {**LGB_PARAMS, **(spec.get("params") or {})}
            if n_jobs is not None:
                params["n_jobs"] = n_jobs
            m = lgb.LGBMRegressor(**params)
        m.fit(train[feats], train[f"net_{side}"], sample_weight=weight)
        # provenance: predict — a regressor's predict is the regressed net R of that side, not a probability
        preds.append(m.predict(test[feats]))
    return preds[0], preds[1]


def sidak_t(k: int, alpha: float = 0.025) -> float:
    """One-sided Sidak z for k arms graded in one unit (k = 1 -> 1.96); the unit's PASS bar is max(LEVER_RULE min_t, this)."""
    from statistics import NormalDist
    return NormalDist().inv_cdf(1.0 - (1.0 - (1.0 - alpha) ** (1.0 / max(1, k))))


# PRETRAINED TIME-SERIES ENCODER arm (MLP-F-COVARIATE-TSFM, RQ-20261127-c4e2-04; the next family c4e2-03's fail_action names).
# A FROZEN Chronos (amazon/chronos-t5-small, Apache-2.0) encodes each decision row's trailing TSFM_CONTEXT hourly closes; the
# mean-pooled encoder state is reduced per dev fold to TSFM_K principal components fitted on that fold's TRAIN rows only, and those
# columns are added to the registered 20 features. Control: the same recipe + TSFM_K N(0,1) columns (prices the extra-column overfit).
# Point-in-time: a context ends at bar t's close, the same bar every registered feature reads. Nothing is fine-tuned.
TSFM_K = 8
TSFM_CONTEXT = 256
TSFM_FEATURES = [f"tsfm_{k}" for k in range(TSFM_K)]
TSFM_NOISE = [f"tsfm_noise_{k}" for k in range(TSFM_K)]
TSFM_PREFIX = "chronos-t5-small__"      # how the model files travel flat in the Kaggle bundle (sub-directories are skipped)


def chronos_model_dir() -> str | None:
    """$CHRONOS_MODEL_DIR, else the flat bundle files under $CHRONOS_BUNDLE_DIR re-assembled as a model dir; None = unavailable."""
    import os
    if os.environ.get("CHRONOS_MODEL_DIR"):
        return os.environ["CHRONOS_MODEL_DIR"]
    src = os.environ.get("CHRONOS_BUNDLE_DIR")
    if not src:
        return None
    files = sorted(Path(src).glob(TSFM_PREFIX + "*"))
    if not any(f.name.endswith("config.json") for f in files):
        return None
    dst = Path("/tmp/chronos-t5-small")
    dst.mkdir(parents=True, exist_ok=True)
    for f in files:
        link = dst / f.name[len(TSFM_PREFIX):]
        if not link.exists():
            link.symlink_to(f)
    return str(dst)


def tsfm_contexts(closes: np.ndarray, idx: np.ndarray, context: int = TSFM_CONTEXT) -> tuple[np.ndarray, np.ndarray]:
    """(contexts [n_ok, context], ok mask over idx): closes[i-context+1 .. i] for every row index i with a full window."""
    ok = idx >= context - 1
    rows = idx[ok]
    win = np.lib.stride_tricks.sliding_window_view(closes, context)
    return win[rows - context + 1].astype(np.float32), ok


def tsfm_embeddings(cache: Path, tab: pd.DataFrame, model_dir: str | None = None, context: int = TSFM_CONTEXT, batch: int = 512,
                    device: str = "cuda", embed_fn=None, hole_safe: bool = True) -> tuple[np.ndarray, dict]:
    """Mean-pooled frozen-encoder state per row of ``tab`` (float32 [len(tab), d]); NaN rows lack a full context. ``embed_fn``
    (tests) maps a float32 [b, context] array to [b, d]; otherwise a Chronos pipeline from ``model_dir`` is used (fp16 on CUDA,
    a batch with any non-finite value is recomputed in fp32)."""
    info = {"context": context, "device": device, "batches": 0, "fp32_retries": 0, "rows_no_context": 0}
    if embed_fn is None:
        import torch
        from chronos import ChronosPipeline
        dt = torch.float16 if device == "cuda" else torch.float32
        pipe = ChronosPipeline.from_pretrained(model_dir, device_map=device, torch_dtype=dt)
        pipe32 = []

        def embed_fn(x: np.ndarray) -> np.ndarray:
            with torch.no_grad():
                e, _ = pipe.embed(torch.from_numpy(x))
                out = e.float().mean(dim=1).cpu().numpy()
            if not np.isfinite(out).all():
                if not pipe32:
                    pipe32.append(ChronosPipeline.from_pretrained(model_dir, device_map=device, torch_dtype=torch.float32))
                info["fp32_retries"] += 1
                with torch.no_grad():
                    e, _ = pipe32[0].embed(torch.from_numpy(x))
                    out = e.float().mean(dim=1).cpu().numpy()
            return out
    out = None
    for sym, g in tab.groupby("symbol", sort=False):
        df = pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True)
        if hole_safe:
            df = regrid_hourly(df)
        closes = df["close"].astype(float).to_numpy()
        ctx, ok = tsfm_contexts(closes, g["i"].to_numpy().astype(int), context)
        info["rows_no_context"] += int((~ok).sum())
        pos = g.index.to_numpy()[ok]
        for a in range(0, len(ctx), batch):
            e = embed_fn(ctx[a:a + batch])
            info["batches"] += 1
            if out is None:
                out = np.full((len(tab), e.shape[1]), np.nan, dtype=np.float32)
            out[pos[a:a + batch]] = e
    return (out if out is not None else np.full((len(tab), 1), np.nan, dtype=np.float32)), info


def pca_fit_project(train_x: np.ndarray, test_x: np.ndarray, k: int = TSFM_K, max_fit_rows: int = 100_000,
                    seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """Top-k principal components fitted on finite TRAIN rows only (a seeded subsample above ``max_fit_rows``); rows with no
    embedding project to NaN (LightGBM's missing value)."""
    fin = np.isfinite(train_x).all(axis=1)
    fit = train_x[fin]
    if len(fit) > max_fit_rows:
        fit = fit[np.random.default_rng(seed).choice(len(fit), max_fit_rows, replace=False)]
    mu = fit.mean(axis=0)
    _, _, vt = np.linalg.svd(fit - mu, full_matrices=False)
    comp = vt[:k].T

    def proj(x: np.ndarray) -> np.ndarray:
        y = np.full((len(x), k), np.nan)
        m = np.isfinite(x).all(axis=1)
        y[m] = (x[m] - mu) @ comp
        return y
    return proj(train_x), proj(test_x)


# ZERO-SHOT TSFM FORECAST arm (frontier reopen, RQ-20261128-e2c0-01; the ts_foundation_model family after c4e2-04's Chronos
# encoder came back INDETERMINATE at +0.0097 R, t 1.27). A FROZEN TiRex-2 (NX-AI/TiRex-2, Apache-2.0, LICENSE + NOTICE read on the
# Hub 2026-11-28) forecasts each decision row's next TIREX_H hourly closes from its trailing TIREX_CONTEXT closes; its 9 quantiles
# are turned into TIREX_K scale-free columns (log-return median, spread, skew, signal-to-spread) added to the registered 20 features.
# Unlike the Chronos arm there is no PCA: the columns are the model's forecast itself. Control: the SAME columns permuted across
# rows within each fold's train and test separately (seeded), which keeps their marginal and breaks their link to the row.
# Point-in-time: a context ends at bar t's close, the same bar every registered feature reads. Nothing is fine-tuned.
TIREX_CONTEXT = 512
TIREX_H = 24
TIREX_FEATURES = ["tx_med_4", "tx_med_24", "tx_spread_4", "tx_spread_24", "tx_skew_24", "tx_snr_24"]
TIREX_PERM = [f"{c}_perm" for c in TIREX_FEATURES]
TIREX_PREFIX = "tirex-2__"               # how the model files travel flat in the Kaggle bundle (sub-directories are skipped)


def tirex2_model_dir() -> str | None:
    """$TIREX2_MODEL_DIR, else the flat bundle files under $TIREX2_BUNDLE_DIR re-assembled as a model dir; None = unavailable."""
    import os
    if os.environ.get("TIREX2_MODEL_DIR"):
        return os.environ["TIREX2_MODEL_DIR"]
    src = os.environ.get("TIREX2_BUNDLE_DIR")
    if not src:
        return None
    files = sorted(Path(src).glob(TIREX_PREFIX + "*"))
    names = {f.name[len(TIREX_PREFIX):] for f in files}
    if not {"config.json", "model.safetensors"} <= names:
        return None
    dst = Path("/tmp/tirex-2")
    dst.mkdir(parents=True, exist_ok=True)
    for f in files:
        link = dst / f.name[len(TIREX_PREFIX):]
        if not link.exists():
            link.symlink_to(f)
    return str(dst)


def tirex2_quantile_features(q: np.ndarray, last: np.ndarray) -> np.ndarray:
    """[n, 9 quantiles (0.1..0.9), H] price forecasts + [n] last close -> [n, TIREX_K] scale-free columns (NaN where undefined):
    median log return at h 4 / 24, q90-q10 log spread at h 4 / 24, Bowley skew at h 24, median / spread at h 24."""
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.log(np.clip(q, 1e-12, None) / last[:, None, None])
        lo, med, hi = r[:, 0, :], r[:, 4, :], r[:, 8, :]
        h4, h24 = min(3, r.shape[2] - 1), r.shape[2] - 1
        sp4, sp24 = hi[:, h4] - lo[:, h4], hi[:, h24] - lo[:, h24]
        skew = np.where(sp24 > 0, (hi[:, h24] + lo[:, h24] - 2 * med[:, h24]) / sp24, np.nan)
        snr = np.where(sp24 > 0, med[:, h24] / sp24, np.nan)
        out = np.column_stack([med[:, h4], med[:, h24], sp4, sp24, skew, snr]).astype(np.float32)
    out[~np.isfinite(out)] = np.nan
    return out


def tirex2_features(cache: Path, tab: pd.DataFrame, model_dir: str | None = None, context: int = TIREX_CONTEXT, horizon: int = TIREX_H,
                    batch: int = 512, device: str = "cuda", forecast_fn=None, hole_safe: bool = True,
                    deadline: float | None = None) -> tuple[np.ndarray, dict]:
    """TIREX_K forecast columns per row of ``tab`` (float32 [len(tab), K]); NaN rows lack a full context. ``forecast_fn`` (tests)
    maps a float32 [b, context] array to [b, 9, horizon] quantile prices; otherwise TiRex-2 is loaded from ``model_dir``. Past
    ``deadline`` (epoch s) it stops and reports ``budget_cut`` so the caller records INDETERMINATE, never a partial verdict."""
    info = {"context": context, "horizon": horizon, "device": device, "batches": 0, "rows_no_context": 0, "budget_cut": False}
    if forecast_fn is None:
        import torch
        from tirex2 import TimeseriesType, load_model
        model = load_model(model_dir, device=device)

        def forecast_fn(x: np.ndarray) -> np.ndarray:
            ts = [TimeseriesType(target=torch.from_numpy(c).unsqueeze(0), past_covariates=None, future_covariates=None) for c in x]
            f = model.forecast(ts, prediction_length=horizon, output_type="numpy", batch_size=len(x))
            return np.stack(f)[:, 0, :, :]
    out = np.full((len(tab), len(TIREX_FEATURES)), np.nan, dtype=np.float32)
    for sym, g in tab.groupby("symbol", sort=False):
        df = pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True)
        if hole_safe:
            df = regrid_hourly(df)
        closes = df["close"].astype(float).to_numpy()
        ctx, ok = tsfm_contexts(closes, g["i"].to_numpy().astype(int), context)
        info["rows_no_context"] += int((~ok).sum())
        pos = g.index.to_numpy()[ok]
        for a in range(0, len(ctx), batch):
            if deadline is not None and time.time() > deadline:
                info["budget_cut"] = True
                return out, info
            x = ctx[a:a + batch]
            fin = np.isfinite(x).all(axis=1)          # a regridded hole inside the window: that row stays NaN (LightGBM missing)
            if fin.any():
                out[pos[a:a + batch][fin]] = tirex2_quantile_features(forecast_fn(x[fin]), x[fin][:, -1].astype(float))
            info["batches"] += 1
    return out, info


#: RQ-20261128-e2c0-02 (the next iteration after e2c0-01's null): does the frozen TiRex-2 forecast carry ANY directional rank information
#: about the 24 h outcome, off the GBDT? y = net_long - net_short (the payoff of being long rather than short at the decision bar); the
#: statistic is the Spearman IC of each forecast column with y over the DEV rows (< HOLDOUT_START; the sealed window is never touched),
#: with a week-block bootstrap (resample ISO weeks) so the 24 h overlapping outcomes do not fake precision.
TIREX_IC_RULE = {"id": "RULE-RQ20261128-E2C0-02-TIREX-IC", "col": "tx_med_24", "min_ic": 0.01, "boot": 2000, "min_years_same_sign": 3,
                 "pass": "pooled Spearman IC of tx_med_24 vs y >= +0.01 AND its week-block bootstrap 95% lower bound > 0 AND the same sign in >= 3 of 4 years",
                 "fail": "the week-block 95% UPPER bound < +0.01 (the data exclude an IC at the floor)",
                 "indeterminate": "otherwise, or the forecaster did not finish"}


def _rank_pearson_week_boot(xr: np.ndarray, yr: np.ndarray, weeks: np.ndarray, boot: int, seed: int) -> dict:
    """Pearson correlation of two already-ranked vectors with a week-block bootstrap from per-week sufficient statistics."""
    ok = np.isfinite(xr) & np.isfinite(yr)
    xr, yr, weeks = xr[ok], yr[ok], weeks[ok]
    n = len(xr)
    if n < 100:
        return {"n": int(n), "ic": None, "lo95": None, "hi95": None}
    wk, inv = np.unique(weeks, return_inverse=True)
    S = np.zeros((len(wk), 6))
    for j, v in enumerate((np.ones(n), xr, yr, xr * yr, xr * xr, yr * yr)):
        S[:, j] = np.bincount(inv, weights=v, minlength=len(wk))

    def corr(T: np.ndarray) -> float:
        N, sx, sy, sxy, sxx, syy = T
        den = np.sqrt(max(N * sxx - sx * sx, 0.0) * max(N * syy - sy * sy, 0.0))
        return float((N * sxy - sx * sy) / den) if den > 0 else float("nan")
    rng = np.random.default_rng(seed)
    draws = np.array([corr(S[rng.integers(0, len(wk), len(wk))].sum(axis=0)) for _ in range(boot)])
    return {"n": int(n), "ic": corr(S.sum(axis=0)), "lo95": float(np.nanpercentile(draws, 2.5)), "hi95": float(np.nanpercentile(draws, 97.5)),
            "n_weeks": int(len(wk))}


def tirex_rank_ic(tab: pd.DataFrame, tirex_x: np.ndarray, rule: dict = TIREX_IC_RULE) -> dict:
    """Rank IC of every forecast column vs y = net_long - net_short over the dev rows, pooled and per calendar year."""
    dev = (tab.ts < pd.Timestamp(HOLDOUT_START, tz="UTC")).to_numpy()
    y = (tab.net_long - tab.net_short).to_numpy(float)
    ts = pd.to_datetime(tab.ts, utc=True)
    weeks = ts.dt.strftime("%G-%V").to_numpy()
    years = ts.dt.year.to_numpy()
    out: dict = {"y": "net_long - net_short (payoff of long over short)", "dev_rows": int(dev.sum()), "cols": {}}
    for k, c in enumerate(TIREX_FEATURES):
        x = tirex_x[:, k].astype(float)
        m = dev & np.isfinite(x) & np.isfinite(y)
        xr = pd.Series(x[m]).rank().to_numpy()
        yr = pd.Series(y[m]).rank().to_numpy()
        rec = _rank_pearson_week_boot(xr, yr, weeks[m], rule["boot"], seed=1000 + k)
        by_year = {}
        for yv in sorted(set(years[m].tolist())):
            mm = years[m] == yv
            r = _rank_pearson_week_boot(pd.Series(x[m][mm]).rank().to_numpy(), pd.Series(y[m][mm]).rank().to_numpy(), weeks[m][mm], 200, 7)
            by_year[str(yv)] = {"n": r["n"], "ic": r["ic"]}
        out["cols"][c] = rec | {"by_year": by_year}
    return out


def tirex_ic_verdict(ic: dict, rule: dict = TIREX_IC_RULE) -> tuple[str, str]:
    r = ic["cols"].get(rule["col"]) or {}
    if r.get("ic") is None:
        return "indeterminate", f"no usable rows for {rule['col']}"
    years = [v["ic"] for v in r["by_year"].values() if v["ic"] is not None]
    same = sum(1 for v in years if v > 0)
    why = (f"{rule['col']} IC {r['ic']:+.4f} (95% week-block [{r['lo95']:+.4f}, {r['hi95']:+.4f}], n {r['n']}, weeks {r.get('n_weeks')}), "
           f"positive in {same}/{len(years)} years")
    if r["ic"] >= rule["min_ic"] and r["lo95"] > 0 and same >= rule["min_years_same_sign"]:
        return "pass", why
    if r["hi95"] < rule["min_ic"]:
        return "fail", why
    return "indeterminate", why


def permute_within(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Rows of ``x`` in a seeded random order (the placebo keeps each column's marginal, breaks its link to the row)."""
    return x[rng.permutation(len(x))]


def lever_arms(tab: pd.DataFrame, tau: float, arms: list[str], n_jobs: int | None = None, rule: dict = LEVER_RULE,
               xgb_device: str = "cpu", tsfm_emb: np.ndarray | None = None, tirex_x: np.ndarray | None = None) -> dict:
    """Dev folds only (DEV_FOLDS .. HOLDOUT_START), registered recipe refit per fold, same tau / cost stack / sequencing."""
    d_bounds = [pd.Timestamp(x, tz="UTC") for x in DEV_FOLDS] + [pd.Timestamp(HOLDOUT_START, tz="UTC")]
    dev = tab[tab.ts < d_bounds[-1]]
    pooled: dict[str, list] = {k: [] for k in ("base", "regime", "placebo", "top1", "random1")}
    folds = []
    for a, b in itertools.pairwise(d_bounds):
        test = dev[(dev.ts >= a) & (dev.ts < b - pd.Timedelta(hours=HORIZON_H + 1))]
        if test.empty:
            continue
        train = purge_train(dev, a)
        pl, ps = fit_predict(train, test, None, n_jobs)
        rec = {"test_start": str(a.date()), "test_end": str(b.date()), "n_test_rows": len(test)}
        tk = {"base": policy(test, pl, ps, tau)}
        if "regime" in arms:
            rl, rs = fit_predict(train, test, FEATURES + REGIME_FEATURES, n_jobs)
            nl, ns = fit_predict(train, test, FEATURES + NOISE_FEATURES, n_jobs)
            tk["regime"], tk["placebo"] = policy(test, rl, rs, tau), policy(test, nl, ns, tau)
        if "top1" in arms:
            tk["top1"] = policy_bar_topk(test, pl, ps, tau, 1)
            rng = np.random.default_rng(SEED + int(a.timestamp()) % 9973)   # RANDOM_DRAWS seeded draws, pooled: the control's mean
            tk["random1"] = pd.concat([policy_bar_topk(test, pl, ps, tau, 1, rng=rng).assign(draw=k) for k in range(RANDOM_DRAWS)],
                                      ignore_index=True)
        if "tsfm" in arms and tsfm_emb is not None:
            ptr, pte = pca_fit_project(tsfm_emb[train.index.to_numpy()], tsfm_emb[test.index.to_numpy()])
            rng_t = np.random.default_rng(SEED + 1127 + int(a.timestamp()) % 9973)
            tr2 = train.assign(**{c: ptr[:, k] for k, c in enumerate(TSFM_FEATURES)},
                               **{c: rng_t.standard_normal(len(train)) for c in TSFM_NOISE})
            te2 = test.assign(**{c: pte[:, k] for k, c in enumerate(TSFM_FEATURES)},
                              **{c: rng_t.standard_normal(len(test)) for c in TSFM_NOISE})
            tl, ts_ = fit_predict(tr2, te2, FEATURES + TSFM_FEATURES, n_jobs)
            nl, ns = fit_predict(tr2, te2, FEATURES + TSFM_NOISE, n_jobs)
            tk["tsfm"], tk["placebo_tsfm"] = policy(test, tl, ts_, tau), policy(test, nl, ns, tau)
        if "tirex2" in arms and tirex_x is not None:
            xtr, xte = tirex_x[train.index.to_numpy()], tirex_x[test.index.to_numpy()]
            rng_x = np.random.default_rng(SEED + 1130 + int(a.timestamp()) % 9973)
            ptr_, pte_ = permute_within(xtr, rng_x), permute_within(xte, rng_x)
            tr3 = train.assign(**{c: xtr[:, k] for k, c in enumerate(TIREX_FEATURES)}, **{c: ptr_[:, k] for k, c in enumerate(TIREX_PERM)})
            te3 = test.assign(**{c: xte[:, k] for k, c in enumerate(TIREX_FEATURES)}, **{c: pte_[:, k] for k, c in enumerate(TIREX_PERM)})
            xl, xs = fit_predict(tr3, te3, FEATURES + TIREX_FEATURES, n_jobs)
            ql_, qs_ = fit_predict(tr3, te3, FEATURES + TIREX_PERM, n_jobs)
            tk["tirex2"], tk["placebo_tirex2"] = policy(test, xl, xs, tau), policy(test, ql_, qs_, tau)
        if any(x in CAL_ARMS for x in arms):
            cp = calibrated_preds(train, pl, ps, n_jobs, np.random.default_rng(SEED + 1129 + int(a.timestamp()) % 9973))
            for arm in (x for x in arms if x in CAL_ARMS):
                tk[arm] = policy(test, *cp[arm], tau)
            if "cal_bin10" in arms:
                tk["random_cal_bin10"] = policy(test, *cp["random_cal_bin10"], tau)
        cap_arms = [x for x in arms if x in CAP_ARMS]
        if cap_arms:
            both = pd.concat([test, train], ignore_index=True)
            bl, bs = fit_predict(train, both, None, n_jobs)
            tl_, ts2 = bl[:len(test)], bs[:len(test)]
            tr_best = np.maximum(bl[len(test):], bs[len(test):])
            rng_c = np.random.default_rng(SEED + 1128 + int(a.timestamp()) % 9973)
            for arm in cap_arms:
                cap = cap_threshold(tr_best, tau, CAP_ARMS[arm])
                rec[f"cap_{arm}"] = cap
                tk[arm] = policy(test, *capped(tl_, ts2, cap), tau)
                tk[f"random_{arm}"] = policy(test, *random_capped(tl_, ts2, tau, cap, rng_c), tau)
        for arm in (x for x in arms if x in ARM_SPECS):
            spec = ARM_SPECS[arm]
            al, as_ = fit_predict_spec(train, test, spec, a, n_jobs, xgb_device=xgb_device)
            tk[arm] = policy(test, al, as_, tau)
            if spec["kind"] == "recency":
                ql, qs = fit_predict_spec(train, test, spec, a, n_jobs, placebo=True)
                tk[f"placebo_{arm}"] = policy(test, ql, qs, tau)
        for k, v in tk.items():
            pooled.setdefault(k, []).append(v)
            rec[k] = split_by_side(v)
        folds.append(rec)
        print(json.dumps({"fold": rec["test_start"]} | {k: (rec[k]["all"]["n"], rec[k]["all"]["mean_net_r"]) for k in tk}), flush=True)
    cat = {k: pd.concat(v, ignore_index=True) for k, v in pooled.items() if v}
    res = {"folds": folds, "pooled": {k: split_by_side(v) | {"bar_risk": bar_risk(v)} for k, v in cat.items()}, "arms": {}}
    pairs = {"regime": {"vs_base": "base", "vs_placebo": "placebo"}, "top1": {"vs_base": "base", "vs_random1": "random1"},
             "tsfm": {"vs_base": "base", "vs_placebo": "placebo_tsfm"},
             "tirex2": {"vs_base": "base", "vs_placebo": "placebo_tirex2"}}
    for arm in (x for x in arms if x in CAP_ARMS):
        pairs[arm] = {"vs_base": "base", "vs_random": f"random_{arm}"}
    pairs["cal_iso"] = {"vs_base": "base"}
    pairs["cal_bin10"] = {"vs_base": "base", "vs_random": "random_cal_bin10"}
    for arm in (x for x in arms if x in ARM_SPECS):
        pairs[arm] = ({"vs_base": "base", "vs_placebo": f"placebo_{arm}"} if ARM_SPECS[arm]["kind"] == "recency"
                      else {"vs_base": "base"})
    for arm in arms:
        diffs = {name: arm_diff(cat[arm], cat[ref]) for name, ref in pairs[arm].items()}
        fb = sum(1 for f in folds if f.get(arm) and f[arm]["all"]["mean_net_r"] is not None and f["base"]["all"]["mean_net_r"] is not None
                 and f[arm]["all"]["mean_net_r"] > f["base"]["all"]["mean_net_r"])
        yearly = {}
        for y in sorted({pd.Timestamp(f["test_start"]).year for f in folds}):
            a_ = cat[arm][pd.to_datetime(cat[arm].ts, utc=True).dt.year == y]
            b_ = cat["base"][pd.to_datetime(cat["base"].ts, utc=True).dt.year == y]
            yearly[str(y)] = (float(a_.net_r.mean() - b_.net_r.mean()) if len(a_) and len(b_) else None)
        ys = sum(1 for v in yearly.values() if v is not None and v > 0)
        ctl = next((k for k in pairs[arm] if k != "vs_base"), None)
        v, why = lever_verdict(diffs, fb, ys, rule=rule, control=ctl)
        res["arms"][arm] = {"diffs": diffs, "folds_better": fb, "n_folds": len(folds), "yearly_delta": yearly, "years_positive": ys,
                            "verdict": v, "why": why}
    return res


def lever_arms_cmd(args) -> int:
    from datetime import date

    import ml_entry_retrain as R
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cache_report = None
    if getattr(args, "cache_source", "fetch") == "published":
        import os

        import ml_entry_residual as RES
        root = Path(os.environ.get("ML_DATA_ROOT", ""))
        if not (root / "datasets-out").is_dir():
            raise SystemExit(f"--cache-source published needs $ML_DATA_ROOT with datasets-out/ (got {str(root)!r})")
        cache_report, _present = RES.cache_from_published(cache, universe(), root)
    elif args.fetch:
        R.fetch_through(cache, universe(), R.plan(date.fromisoformat(args.run_date)))
    tab = build_table(cache, universe())
    arms = args.arm or ["regime", "top1"]
    rule = dict(LEVER_RULE)
    k_new = sum(1 for x in arms if x in ARM_SPECS or x in CAP_ARMS or x in CAL_ARMS)   # the registered regime/top1 units keep their exact rule
    if k_new > 1:   # several arms graded in one unit: the family bar (Sidak) applies to each arm's t
        rule |= {"min_t": round(max(LEVER_RULE["min_t"], sidak_t(k_new)), 4), "n_arms": k_new}
    xgb_device = getattr(args, "xgb_device", "cpu")
    tsfm_emb, tsfm_info = None, None
    if "tsfm" in arms:
        mdir = chronos_model_dir()
        try:
            import torch
            dev = "cuda" if torch.cuda.is_available() else None
        except Exception:  # noqa: BLE001  # allow-silent: no torch = the arm is unavailable; recorded as verdict could_not_look below, never a FAIL
            dev = None
        if mdir is None or dev is None:
            why = f"tsfm arm unavailable: model_dir={mdir} cuda={dev} (the Chronos weights / GPU did not reach this run)"
            (out / "verdict.json").write_text(json.dumps({"verdict": "indeterminate", "read_state": "could_not_look", "n": 0,
                                                          "note": why, "rule": rule, "arm": "tsfm"}, indent=1) + "\n")
            print(why, flush=True)
            return 0
        t_e = time.time()
        try:
            tsfm_emb, tsfm_info = tsfm_embeddings(cache, tab, mdir, device=dev)
        except Exception as exc:  # noqa: BLE001  # allow-silent: the encoder failure is written to verdict.json (could_not_look, with the exception) and printed
            why = f"tsfm arm unavailable: the Chronos encoder failed to load or run ({type(exc).__name__}: {str(exc)[:300]})"
            (out / "verdict.json").write_text(json.dumps({"verdict": "indeterminate", "read_state": "could_not_look", "n": 0,
                                                          "note": why, "rule": rule, "arm": "tsfm"}, indent=1) + "\n")
            print(why, flush=True)
            return 0
        tsfm_info |= {"elapsed_s": round(time.time() - t_e), "dim": int(tsfm_emb.shape[1]), "model": "amazon/chronos-t5-small",
                      "k": TSFM_K, "rows_with_embedding": int(np.isfinite(tsfm_emb).all(axis=1).sum()), "rows": len(tab)}
        print(json.dumps({"tsfm_embeddings": tsfm_info}), flush=True)
    tirex_x, tirex_info = None, None
    if "tirex2" in arms:
        def _unavailable(why: str) -> int:
            (out / "verdict.json").write_text(json.dumps({"verdict": "indeterminate", "read_state": "could_not_look", "n": 0,
                                                          "note": why, "rule": rule, "arm": "tirex2"}, indent=1) + "\n")
            print(why, flush=True)
            return 0
        mdir = tirex2_model_dir()
        try:
            import torch
            dev = "cuda" if torch.cuda.is_available() else None
        except Exception:  # noqa: BLE001  # allow-silent: no torch = the arm is unavailable; recorded as verdict could_not_look below, never a FAIL
            dev = None
        if mdir is None or dev is None:
            return _unavailable(f"tirex2 arm unavailable: model_dir={mdir} cuda={dev} (the TiRex-2 weights / GPU did not reach this run)")
        t_e = time.time()
        budget = getattr(args, "tsfm_budget_min", None)
        try:
            tirex_x, tirex_info = tirex2_features(cache, tab, mdir, device=dev,
                                                  deadline=(t_e + 60 * float(budget)) if budget else None)
        except Exception as exc:  # noqa: BLE001  # allow-silent: the model failure is written to verdict.json (could_not_look, with the exception) and printed
            return _unavailable(f"tirex2 arm unavailable: TiRex-2 failed to load or run ({type(exc).__name__}: {str(exc)[:300]})")
        tirex_info |= {"elapsed_s": round(time.time() - t_e), "model": "NX-AI/TiRex-2", "k": len(TIREX_FEATURES),
                       "rows_with_features": int(np.isfinite(tirex_x).all(axis=1).sum()), "rows": len(tab)}
        print(json.dumps({"tirex2_features": tirex_info}), flush=True)
        if tirex_info["budget_cut"]:
            return _unavailable(f"tirex2 arm budget-cut: features for {tirex_info['rows_with_features']}/{len(tab)} rows after "
                                f"{tirex_info['elapsed_s']} s (--tsfm-budget-min {budget}); a partial table is never graded")
    if getattr(args, "ic_only", False) and tirex_x is not None:
        ic = tirex_rank_ic(tab, tirex_x)
        v, why = tirex_ic_verdict(ic)
        (out / "forecast_ic.json").write_text(json.dumps({"rule": TIREX_IC_RULE, "tirex2": tirex_info, "ic": ic}, indent=1, default=str) + "\n")
        (out / "verdict.json").write_text(json.dumps({"verdict": v, "read_state": "measured", "n": ic["cols"][TIREX_IC_RULE["col"]].get("n"),
                                                      "note": why, "rule": TIREX_IC_RULE, "arm": "tirex2_ic",
                                                      "population": f"dev rows < {HOLDOUT_START}, {len(tab)} table rows, frozen NX-AI/TiRex-2, y = net_long - net_short",
                                                      "measurement": {"ic": ic, "tirex2": tirex_info}}, indent=1, default=str) + "\n")
        print(json.dumps({"arm": "tirex2_ic", "verdict": v, "why": why}), flush=True)
        return 0
    if "regime" in arms:
        tab = pd.concat([tab.reset_index(drop=True), regime_columns(cache, universe(), tab)], axis=1)
        tab = tab.dropna(subset=REGIME_FEATURES).reset_index(drop=True)
    tau = float(args.tau) if args.tau is not None else 0.10
    res = lever_arms(tab, tau, arms, getattr(args, "n_jobs", None), rule=rule, xgb_device=xgb_device, tsfm_emb=tsfm_emb,
                     tirex_x=tirex_x)
    res |= {"schema": "ml_decision_entry_lever_arms/1", "unit": args.unit, "tau": tau, "git_sha": _git_sha(), "rule": rule,
            "xgb_device": xgb_device, "tsfm": tsfm_info, "tirex2": tirex_info, "cache_source": getattr(args, "cache_source", "fetch"), "cache_report": cache_report,
            "arm_specs": {k: ARM_SPECS[k] for k in arms if k in ARM_SPECS},
            "table_rows": len(tab), "table_min_ts": str(tab.ts.min()), "table_max_ts": str(tab.ts.max()), "n_symbols": int(tab.symbol.nunique()),
            "regime_features": REGIME_FEATURES, "cost_stack": f"fee {FEE_BPS} bps rt + slippage 3.0 bps + funding 1.0 bps/8h (label_symbol net R)",
            "read_state": "measured", "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    for arm, r in res["arms"].items():
        vj = {"verdict": r["verdict"], "read_state": "measured", "n": r["diffs"]["vs_base"]["n_a"], "note": r["why"], "rule": rule,
              "arm": arm, "population": (f"registered recipe refit per dev fold {DEV_FOLDS[0]}..{HOLDOUT_START} (60-perp frozen universe), tau {tau}, "
                                         f"net R fee {FEE_BPS}+slip 3+funding 1 bps/8h, week-clustered se"),
              "measurement": r | {"pooled": {k: res["pooled"][k] for k in res["pooled"]}}}
        (out / f"verdict_{arm}.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
        print(json.dumps({"arm": arm, "verdict": r["verdict"], "why": r["why"]}), flush=True)
    # THE HARNESS CONTRACT (scripts/research/script_run.py::derive_record) reads exactly <out>/verdict.json; a run that wrote only
    # verdict_<arm>.json landed as producer_failed (RQ-20261124-e1a7-02 run 45455675005, PI-20261124-RQFAILS-0001). One arm per unit:
    # verdict.json is that arm's verdict. Several arms: the first arm's verdict, with every arm's verdict beside it.
    if res["arms"]:
        first = next(iter(res["arms"]))
        vj = json.loads((out / f"verdict_{first}.json").read_text())
        if len(res["arms"]) > 1:
            vj["arm_verdicts"] = {k: r["verdict"] for k, r in res["arms"].items()}
            vj["note"] = f"{first}: {vj['note']} | " + "; ".join(f"{k}: {r['verdict']}" for k, r in res["arms"].items())
        (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    return 0


def _self_test_staleness_capacity() -> None:
    fs = pd.Timestamp("2025-01-01", tz="UTC")
    w = recency_weights(pd.Series(pd.to_datetime(["2024-12-02", "2024-10-03", "2025-01-01"], utc=True)), fs, 30)
    assert abs(w[0] - 0.5) < 1e-9 and abs(w[1] - 0.125) < 1e-9 and abs(w[2] - 1.0) < 1e-9, w
    assert abs(sidak_t(1) - 1.959964) < 1e-4 and sidak_t(7) > 2.6, sidak_t(7)
    rng = np.random.default_rng(0)
    n = 4000
    ts = pd.date_range("2022-01-01", periods=n, freq="4h", tz="UTC")
    tr = pd.DataFrame({f: rng.normal(size=n) for f in FEATURES} | {"ts": ts})
    tr["net_long"] = tr[FEATURES[0]] * 0.1 + rng.normal(scale=1.0, size=n)
    tr["net_short"] = -tr["net_long"]
    te = tr.tail(50)
    for arm in ("rec90", "win12", "lgb_big"):
        spec = {**ARM_SPECS[arm], **({"params": {"n_estimators": 20, "num_leaves": 7, "min_child_samples": 20}} if arm == "lgb_big" else {})}
        pl, ps = fit_predict_spec(tr, te, spec, ts[-1], n_jobs=1)
        assert len(pl) == len(te) == len(ps) and np.isfinite(pl).all()
    a, b = fit_predict_spec(tr, te, ARM_SPECS["rec90"], ts[-1], n_jobs=1, placebo=True), fit_predict_spec(tr, te, ARM_SPECS["rec90"], ts[-1], n_jobs=1)
    assert not np.allclose(a[0], b[0]), "the placebo must fit different (shuffled) weights"


def _self_test_tsfm() -> None:
    closes = np.arange(10, dtype=float)
    ctx, ok = tsfm_contexts(closes, np.array([1, 3, 9]), context=4)
    assert list(ok) == [False, True, True] and ctx.tolist() == [[0, 1, 2, 3], [6, 7, 8, 9]], (ok, ctx)
    rng = np.random.default_rng(1)
    tr = rng.normal(size=(500, 16))
    tr[:, 0] *= 10
    te = rng.normal(size=(20, 16))
    te[3] = np.nan
    a, b = pca_fit_project(tr, te, k=3)
    assert a.shape == (500, 3) and b.shape == (20, 3) and np.isnan(b[3]).all() and np.isfinite(b[[0, 1, 2, 4]]).all()
    assert abs(a[:, 0].var() - tr[:, 0].var()) / tr[:, 0].var() < 0.05      # PC1 is the inflated column


def _self_test_tirex2() -> None:
    last = np.array([100.0, 50.0])
    lv = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9])
    q = np.zeros((2, 9, 24))
    q[0] = (100 * np.exp(0.01 + 0.02 * (lv - 0.5)))[:, None]             # median +1%, symmetric spread 0.016
    q[1] = 50.0
    f = tirex2_quantile_features(q, last)
    assert f.shape == (2, len(TIREX_FEATURES))
    assert abs(f[0, 1] - 0.01) < 1e-6 and abs(f[0, 3] - 0.016) < 1e-6 and abs(f[0, 4]) < 1e-5 and abs(f[0, 5] - 0.625) < 1e-4, f[0]
    assert f[1, 3] == 0 and np.isnan(f[1, 4]) and np.isnan(f[1, 5]), f[1]   # zero spread: skew / snr undefined, never inf
    x = np.arange(20, dtype=float).reshape(10, 2)
    p = permute_within(x, np.random.default_rng(3))
    assert sorted(p[:, 0].tolist()) == x[:, 0].tolist() and not np.array_equal(p, x) and np.array_equal(p[:, 1] - p[:, 0], np.ones(10))


def _self_test_lever_arms() -> None:
    ts = pd.to_datetime(["2025-01-01 00:00", "2025-01-01 00:00", "2025-01-01 00:00", "2025-01-01 04:00"], utc=True)
    test = pd.DataFrame({"symbol": ["A", "B", "C", "A"], "i": [0, 0, 0, 4], "ts": ts,
                         "net_long": [1.0, -1.0, 0.5, 2.0], "net_short": [0.0] * 4, "gross_long": [1.0, -1.0, 0.5, 2.0],
                         "gross_short": [0.0] * 4, "cost_long": [0.0] * 4, "cost_short": [0.0] * 4, "reason_long": [2, 1, 0, 2],
                         "reason_short": [0] * 4, "bars_long": [24, 24, 24, 24], "bars_short": [24] * 4})
    pl, ps = np.array([0.5, 0.9, 0.05, 0.6]), np.zeros(4)
    tk = policy_bar_topk(test, pl, ps, 0.1, 1)
    assert list(tk.symbol) == ["B", "A"], tk              # C is below tau; B beats A at 00:00; A was skipped, NOT blocked, so it trades at 04:00
    full = policy(test, pl, ps, 0.1)
    assert list(full.symbol) == ["A", "B"], full          # the uncapped policy takes A and B at 00:00 and A is then busy at 04:00
    r = policy_bar_topk(test, pl, ps, 0.1, 1, rng=np.random.default_rng(0))
    assert len(r) == 2 and set(r.symbol) <= {"A", "B"}
    br = bar_risk(pd.DataFrame({"ts": ts, "net_r": [1.0, -1.0, -1.0, 0.5]}))
    assert br["n_bars"] == 2 and abs(br["mean_r_per_bar"] + 0.25) < 1e-12 and abs(br["max_dd_r"] - 1.0) < 1e-12
    d = {"vs_base": {"n_a": 5000, "delta": 0.02, "t": 2.5, "se_week_clustered": 0.008}, "vs_placebo": {"delta": 0.01}}
    assert lever_verdict(d, 6, 3, control="vs_placebo")[0] == "pass"
    assert lever_verdict(d, 5, 3, control="vs_placebo")[0] == "indeterminate"
    d["vs_placebo"]["delta"] = 0.0
    assert lever_verdict(d, 6, 3, control="vs_placebo")[0] == "indeterminate"
    assert lever_verdict({"vs_base": {"n_a": 5000, "delta": -0.02, "t": -2.0, "se_week_clustered": 0.01}}, 0, 0)[0] == "fail"


def _self_test_side_by_fold() -> None:
    ts = pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-09", "2025-01-10"], utc=True)
    tk = pd.DataFrame({"symbol": ["A"] * 4, "ts": ts, "side": ["long", "long", "short", "short"], "net_r": [-1.0, 0.0, 2.0, 1.0],
                       "gross_r": [-0.9, 0.1, 2.1, 1.1], "cost_r": [0.1] * 4})
    s = split_by_side(tk)
    assert s["long"]["n"] == 2 and abs(s["long"]["mean_net_r"] + 0.5) < 1e-12 and abs(s["short"]["mean_net_r"] - 1.5) < 1e-12
    assert abs(s["long"]["se_net_r"] - 0.5) < 1e-12                     # sd 0.7071 / sqrt 2
    assert abs(s["long"]["se_week_clustered"]) < 1e-12                  # both longs share one ISO week: deviations cancel in the cluster
    assert side_stats(tk.iloc[0:0])["n"] == 0
    p = persistence([{"refit": {"long": {"n": 5, "mean_net_r": -0.5}, "short": {"n": 5, "mean_net_r": 0.5}}},
                     {"refit": {"long": {"n": 5, "mean_net_r": -0.1}, "short": {"n": 5, "mean_net_r": 0.3}}},
                     {"refit": {"long": {"n": 5, "mean_net_r": 0.2}, "short": {"n": 0, "mean_net_r": None}}}])
    assert p["n_folds_with_both_sides"] == 2 and p["folds_long_negative"] == 2 and p["folds_short_beats_long"] == 2
    t = pd.DataFrame({"ret_168": [0.1, -0.1, 0.0]})
    lo, so = gate_masks(t, "trend")
    assert list(lo) == [True, False, False] and list(so) == [False, True, False]      # ret_168 == 0 trades neither side


def _self_test() -> None:
    H = 4
    o = np.array([[100, 100, 100, 100.]])
    h = o + 1
    lw = o - 1
    c = o.copy()
    # long, atr=1 -> sl 98, tp 103: never hit -> time stop at close of bar H
    px, j, r = bracket_outcome(o, h, lw, c, np.array([100.]), np.array([1.]), +1)
    assert r[0] == 0 and j[0] == H and px[0] == 100.0
    # bar 2 touches both sl and tp -> SL (tie conservative)
    h2 = h.copy()
    l2 = lw.copy()
    h2[0, 1] = 104
    l2[0, 1] = 97
    px, j, r = bracket_outcome(o, h2, l2, c, np.array([100.]), np.array([1.]), +1)
    assert r[0] == 1 and j[0] == 2 and px[0] == 98.0, (px, j, r)
    # gap through the stop at bar 3 open -> fill at that open (95), worse than 98
    o3 = o.copy()
    o3[0, 2] = 95
    l3 = lw.copy()
    l3[0, 2] = 94
    h3 = h.copy()
    h3[0, 2] = 96
    px, j, r = bracket_outcome(o3, h3, l3, c, np.array([100.]), np.array([1.]), +1)
    assert r[0] == 1 and j[0] == 3 and px[0] == 95.0, (px, j, r)
    # short: tp at 97 hit at bar 2 low
    l4 = lw.copy()
    l4[0, 1] = 96.5
    px, j, r = bracket_outcome(o, h, l4, c, np.array([100.]), np.array([1.]), -1)
    assert r[0] == 2 and j[0] == 2 and px[0] == 97.0, (px, j, r)
    # cost arithmetic equals the canonical roundtrip_cost_r
    from src.runtime.execution_costs import roundtrip_cost_r
    ref = roundtrip_cost_r(entry=100.0, exit_price=103.0, risk=2.0, entry_time=0, exit_time=9 * 3600,
                           fee_bps_roundtrip=FEE_BPS, slippage_bps_roundtrip=3.0, funding_bps_per_window=1.0)
    fee, slip, fund = _cost_r(np.array([100.]), np.array([103.]), np.array([2.]), np.array([0.]), np.array([9 * 3600.]))
    assert abs((fee + slip + fund)[0] - ref["total_cost_r"]) < 1e-12, (fee + slip + fund, ref)
    # policy: one position per symbol at a time
    test = pd.DataFrame({"symbol": ["A"] * 3, "i": [0, 4, 30], "ts": pd.to_datetime(["2025-01-01"] * 3, utc=True),
                         "net_long": [1.0, 1.0, -1.0], "net_short": [0, 0, 0], "gross_long": [1, 1, -1],
                         "gross_short": [0, 0, 0], "cost_long": [.1] * 3, "cost_short": [.1] * 3,
                         "reason_long": [2, 2, 1], "reason_short": [0] * 3, "bars_long": [24, 24, 24], "bars_short": [24] * 3})
    tk = policy(test, np.array([1., 1., 1.]), np.array([0., 0., 0.]), 0.0)
    assert list(tk.net_r) == [1.0, -1.0], tk  # the i=4 bar is blocked by the open position from i=0
    t = traded_symbols()
    assert t and all(x.endswith("USDT") for x in t), t
    _self_test_universe_costed()
    _self_test_side_by_fold()
    _self_test_lever_arms()
    _self_test_staleness_capacity()
    _self_test_tsfm()
    _self_test_tirex2()
    print("self-test ok")


# ----------------------------------------------------------------------------------------------- live-gap decomposition
def _cut(taken: pd.DataFrame, by: str) -> dict:
    if taken.empty:
        return {}
    return {str(k): {"n": len(g), "mean_net_r": float(g.net_r.mean()), "sum_net_r": float(g.net_r.sum()),
                     "se_net_r": float(g.net_r.std(ddof=1) / np.sqrt(len(g))) if len(g) > 1 else None}
            for k, g in taken.groupby(by)}


def live_gap_cmd(args) -> int:
    """DESCRIPTIVE decomposition (drift-remediation skill step 2, row IPW/ML-ENTRY real-money work, 2026-11-27): the SERVED
    ml_entry model (``--served``, default the frozen v1) replayed on ``--fwd-start..--fwd-end`` with the harness bracket and cost stack,
    cut by side, symbol, the bybit_2 traded population, week and exit reason. It grades NOTHING: each cut is a diagnosis input for a
    lever unit registered separately. The window is post-training, so the read is recorded through holdout_lock BEFORE any outcome is
    touched (``--model-id``, ``--reader``, ``--ledger``)."""
    from datetime import date

    import holdout_lock
    import ml_entry_retrain as R
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    meta, models = _frozen_models(Path(args.served))
    feats = meta["features"]
    feats = feats if isinstance(feats, list) else json.loads(feats.replace("'", '"'))
    tau = float(meta["tau"])
    train_end = str(pd.Timestamp(meta["train_end_exclusive"]).date())
    claim = holdout_lock.claim_read(args.model_id, args.fwd_start, args.fwd_end, args.unit or "live-gap", args.reader,
                                    Path(args.ledger) if args.ledger else holdout_lock.LEDGER, train_end=train_end)
    if args.fetch:
        R.fetch_through(cache, universe(), R.plan(date.fromisoformat(args.run_date)))
    tab = build_table(cache, universe())
    a, b = pd.Timestamp(args.fwd_start, tz="UTC"), pd.Timestamp(args.fwd_end, tz="UTC") + pd.Timedelta(days=1)
    win = tab[(tab.ts >= a) & (tab.ts < b)].reset_index(drop=True)
    # provenance: predict -- the served booster's regressed net R of each side (policy() thresholds at tau), not a probability
    pl, ps = models["long"].predict(win[feats]), models["short"].predict(win[feats])
    taken = policy(win, pl, ps, tau)
    traded = traded_symbols()
    taken = taken.assign(week=pd.to_datetime(taken.ts, utc=True).dt.strftime("%G-W%V"),
                         exit=taken.reason.map({0: "time", 1: "sl", 2: "tp"}),
                         population=np.where(taken.symbol.isin(traded), "traded", "other"))
    tr = taken[taken.population == "traded"]
    meas = {"schema": "ml_decision_entry_live_gap/1", "served": str(args.served), "model_id": meta.get("model_id"), "tau": tau,
            "window": [args.fwd_start, args.fwd_end], "traded_symbols": traded, "holdout_claim": claim,
            "all": summarize(taken), "traded": summarize(tr),
            "by_side": _cut(taken, "side"), "traded_by_side": _cut(tr, "side"), "by_symbol": _cut(taken, "symbol"),
            "by_week": _cut(taken, "week"), "traded_by_week": _cut(tr, "week"), "by_exit": _cut(taken, "exit"),
            "traded_by_exit": _cut(tr, "exit"), "git_sha": _git_sha(), "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(meas, indent=1, default=str) + "\n")
    n = len(taken)
    vj = {"verdict": "indeterminate", "read_state": "measured", "n": n, "measurement": meas,
          "note": (f"DESCRIPTIVE (grades nothing): served {meta.get('model_id')} on {args.fwd_start}..{args.fwd_end}: all n={n} "
                   f"mean {meas['all'].get('mean_net_r')}; traded n={len(tr)} mean {meas['traded'].get('mean_net_r')}"),
            "population": f"served {meta.get('model_id')} (tau {tau}) decisions {args.fwd_start}..{args.fwd_end}, 60-perp universe; "
                          f"traded = the bybit_2 symbols {traded}"}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(vj["note"], flush=True)
    return 0


# ------------------------------------------------------------------ live-gap-regime (ML-ENTRY-WIN-W49 root-cause test, 2026-12-03)
#: REGISTERED 2026-12-03 BEFORE ANY RUN (ML-PRIMARY; manager 12-03a approved the holdout read, operator 10:27Z: fix the regime
#: classification at the root). Question: do the FROZEN served v1's LONGS lose in a slow-bear BTC regime and not outside it, on data
#: AFTER its training cut and BEFORE the live window (so disjoint from the population that raised ENTRY_LIVE_NEGATIVE)?
#: bear = btc_ret720 < 0 AND btc_dist_sma1200 < 0 at the decision bar (point-in-time; same two features as the rsw regime state).
#: PASS ("a slow-regime state is the root lever"): n_long_bear >= 1500 AND n_long_nonbear >= 1500 AND mean_long_bear + 2 se_wk < 0 AND
#:   gap = mean_long_nonbear - mean_long_bear >= +0.15 R AND gap / se_gap >= 2.0.
#: FAIL ("killed: the slow regime is not what separates v1's bad longs"): both n floors met AND (gap + 2 se_gap < +0.05 OR mean_long_bear >= 0).
#: INDETERMINATE otherwise. se_wk = week-clustered; se_gap = sqrt(se_bear^2 + se_nonbear^2) (cells independent: conservative-ish).
#: Reported, never gating: shorts by cell, all-side cells, per-year gap. The live window (>= 2026-11-09) is NEVER inside this read.
REGIME_GAP_RULE = {"id": "RULE-RQ20261203-LIVEGAP-REGIME-V1", "min_cell_n": 1500, "pass_gap_r": 0.15, "pass_t": 2.0, "fail_gap_r": 0.05, "fail_k_se": 2.0}


def _wk_se(r: np.ndarray, wk: np.ndarray) -> float | None:
    n = len(r)
    if n < 2:
        return None
    d = r - r.mean()
    g = pd.Series(d).groupby(wk).sum()
    return float(np.sqrt((g ** 2).sum()) / n)


def regime_gap_verdict(bear: dict, nonbear: dict, rule: dict = REGIME_GAP_RULE) -> tuple[str, str, dict]:
    """``bear`` / ``nonbear``: {"n", "mean", "se_wk"} for the LONG decisions in each slow-regime cell."""
    if min(bear.get("n", 0), nonbear.get("n", 0)) < rule["min_cell_n"] or bear.get("se_wk") is None or nonbear.get("se_wk") is None:
        return "indeterminate", f"a long cell has n < {rule['min_cell_n']} (bear {bear.get('n')}, nonbear {nonbear.get('n')})", {}
    gap = nonbear["mean"] - bear["mean"]
    se_gap = float(np.hypot(bear["se_wk"], nonbear["se_wk"]))
    t = gap / se_gap if se_gap > 0 else None
    st = {"gap": gap, "se_gap": se_gap, "t": t}
    if (bear["mean"] + 2 * bear["se_wk"] < 0 and gap >= rule["pass_gap_r"] and t is not None and t >= rule["pass_t"]):
        return "pass", f"bear long {bear['mean']:+.4f} (n {bear['n']}), non-bear long {nonbear['mean']:+.4f}; gap {gap:+.4f} t {t:.2f}", st
    if gap + rule["fail_k_se"] * se_gap < rule["fail_gap_r"] or bear["mean"] >= 0:
        return "fail", f"gap {gap:+.4f} se {se_gap:.4f}; bear long mean {bear['mean']:+.4f}", st
    return "indeterminate", f"gap {gap:+.4f} t {t if t is None else round(t, 2)}; bear long mean {bear['mean']:+.4f}", st


def live_gap_regime_cmd(args) -> int:
    """The registered REGIME_GAP_RULE read of the frozen served v1 on ``--fwd-start..--fwd-end`` (post-cut, before the live window).
    The holdout read is claimed BEFORE any outcome is touched (holdout_lock deflation applies)."""
    from datetime import date

    import holdout_lock
    import ml_entry_retrain as R
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if pd.Timestamp(args.fwd_end) >= pd.Timestamp("2026-11-09"):
        raise SystemExit("live-gap-regime: --fwd-end must be < 2026-11-09 (the live window is never inside this read)")
    meta, models = _frozen_models(Path(args.served))
    feats = meta["features"]
    feats = feats if isinstance(feats, list) else json.loads(feats.replace("'", '"'))
    tau = float(meta["tau"])
    claim = holdout_lock.claim_read(args.model_id, args.fwd_start, args.fwd_end, args.unit or "live-gap-regime", args.reader,
                                    Path(args.ledger) if args.ledger else holdout_lock.LEDGER,
                                    train_end=str(pd.Timestamp(meta["train_end_exclusive"]).date()))
    if args.fetch:
        R.fetch_through(cache, universe(), R.plan(date.fromisoformat(args.run_date)))
    syms = universe()
    tab = build_table(cache, syms).reset_index(drop=True)
    tab = pd.concat([tab, regime_columns(cache, syms, tab)[REGIME_FEATURES]], axis=1)
    a, b = pd.Timestamp(args.fwd_start, tz="UTC"), pd.Timestamp(args.fwd_end, tz="UTC") + pd.Timedelta(days=1)
    win = tab[(tab.ts >= a) & (tab.ts < b)].reset_index(drop=True)
    # provenance: predict — Booster.predict is the regressed net R of that side, not a probability (policy() thresholds it at tau)
    pl, ps = models["long"].predict(win[feats]), models["short"].predict(win[feats])
    taken = policy(win, pl, ps, tau)
    st = win.drop_duplicates("ts").set_index("ts")[["btc_ret720", "btc_dist_sma1200"]]
    s = st.reindex(pd.to_datetime(taken.ts, utc=True))
    bear = ((s.btc_ret720.to_numpy() < 0) & (s.btc_dist_sma1200.to_numpy() < 0))
    ok = s.btc_ret720.notna().to_numpy() & s.btc_dist_sma1200.notna().to_numpy()
    taken = taken.assign(cell=np.where(bear, "bear", "nonbear"), wk=pd.to_datetime(taken.ts, utc=True).dt.strftime("%G-W%V"),
                         yr=pd.to_datetime(taken.ts, utc=True).dt.year)[ok]

    def cell(df):
        r = df.net_r.to_numpy()
        return {"n": int(len(r)), "mean": float(r.mean()) if len(r) else None, "se_wk": _wk_se(r, df.wk.to_numpy())}
    cells = {sd: {c: cell(taken[(taken.side == sd) & (taken.cell == c)]) for c in ("bear", "nonbear")} for sd in ("long", "short")}
    v, why, stats = regime_gap_verdict(cells["long"]["bear"], cells["long"]["nonbear"])
    per_year = {str(y): {c: cell(taken[(taken.side == "long") & (taken.cell == c) & (taken.yr == y)]) for c in ("bear", "nonbear")}
                for y in sorted(taken.yr.unique())}
    meas = {"schema": "ml_decision_entry_live_gap_regime/1", "served": str(args.served), "model_id": meta.get("model_id"), "tau": tau,
            "window": [args.fwd_start, args.fwd_end], "rule": REGIME_GAP_RULE, "holdout_claim": claim, "cells": cells, "gap_stats": stats,
            "per_year_long": per_year, "rows_without_regime_state": int((~ok).sum()), "all": summarize(taken),
            "git_sha": _git_sha(), "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(meas, indent=1, default=str) + "\n")
    vj = {"verdict": v, "read_state": "measured", "n": int(len(taken)), "measurement": meas,
          "note": f"{why}; decision_rule {REGIME_GAP_RULE['id']}",
          "population": f"served {meta.get('model_id')} (tau {tau}) taken decisions {args.fwd_start}..{args.fwd_end}, 60-perp universe, BTC slow-regime cells"}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(vj["note"], flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "universe-arms", "traded-subset", "universe-costed", "side-by-fold", "lever-arms", "live-gap", "live-gap-regime"])
    ap.add_argument("--cache", default="/tmp/ml_decision_klines")
    ap.add_argument("--out", default="/tmp/ml_decision_entry_out")
    ap.add_argument("--unit", default="")
    ap.add_argument("--entry-summary", default="")
    ap.add_argument("--bybit-specs", default="comms/research/ML-ENTRY-UNIVERSE/local-20261101T1830Z/bybit_specs_20261101.json")
    ap.add_argument("--spread-source", choices=["quoted", "cs"], default="quoted",
                    help="quoted = the Bybit snapshot spread floored at one tick (a24c-01 as re-registered 2026-11-05); cs = Corwin-Schultz")
    ap.add_argument("--snapshot-day", default="2026-11-01", help="UTC day of the Bybit snapshot; Binance 1d quote volume of that day")
    ap.add_argument("--served", default=str(REPO / "ml/served/ml_decision_entry_v1/model.json"))
    ap.add_argument("--fwd-start", default="2026-10-01")
    ap.add_argument("--fwd-end", default="2026-10-31")
    ap.add_argument("--model-id", default="ENTRY-v1-universe-costed")
    ap.add_argument("--reader", default="research-script-run")
    ap.add_argument("--ledger", default="")
    ap.add_argument("--run-date", default="2026-11-22", help="side-by-fold: data through the previous UTC day (only with --fetch)")
    ap.add_argument("--fetch", action="store_true", help="side-by-fold: refresh the klines cache through --run-date first")
    ap.add_argument("--frozen", action="append", default=[], metavar="NAME=PATH", help="side-by-fold: a served model.json to score per fold (repeatable)")
    ap.add_argument("--tau", type=float, default=None, help="side-by-fold: tau (default: the first --frozen model's)")
    ap.add_argument("--gate", action="append", default=[], choices=["trend", "short_only"], help="side-by-fold: also run this side gate vs both sides on the dev folds")
    ap.add_argument("--ext-folds", action="store_true", help="side-by-fold: also refit-score the post-dev quarters (claims a holdout read)")
    ap.add_argument("--ic-only", dest="ic_only", action="store_true", help="lever-arms with --arm tirex2: stop after the forecast pass and grade the rank IC (e2c0-02)")
    ap.add_argument("--arm", action="append", default=[], choices=["regime", "top1", "tsfm", "tirex2", *ARM_SPECS, *CAP_ARMS, *CAL_ARMS],
                    help="lever-arms: which arm(s); default regime + top1")
    ap.add_argument("--cache-source", dest="cache_source", choices=("fetch", "published"), default="fetch",
                    help="lever-arms: published = $ML_DATA_ROOT metis-market-bp2 market_raw (Kaggle, no internet)")
    ap.add_argument("--xgb-device", dest="xgb_device", choices=("cpu", "cuda"), default="cpu", help="lever-arms: xgb_* arms device")
    ap.add_argument("--tsfm-budget-min", dest="tsfm_budget_min", type=float, default=None,
                    help="lever-arms tirex2: stop the forecast pass after this many minutes and record INDETERMINATE (budget-cut)")
    ap.add_argument("--n-jobs", dest="n_jobs", type=int, default=None, help="lever-arms: threads per fit (default LGB_PARAMS n_jobs)")
    ap.add_argument("--force-c", dest="force_c", type=float, default=None,
                    help="universe-costed: fix the population (inf = every Bybit-listed symbol with a cost table, no liquidity filter) instead of the dev-chosen C*")
    ap.add_argument("--arm-b-gating", dest="arm_b_gating", choices=("yes", "no"), default="yes",
                    help="universe-costed: 'no' reports the v2 cost-gate arm without letting it gate the verdict")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if a.cmd == "traded-subset":
        return traded_subset(a)
    if a.cmd == "universe-costed":
        return universe_costed(a)
    if a.cmd == "side-by-fold":
        return side_by_fold_cmd(a)
    if a.cmd == "lever-arms":
        return lever_arms_cmd(a)
    if a.cmd == "live-gap":
        return live_gap_cmd(a)
    if a.cmd == "live-gap-regime":
        return live_gap_regime_cmd(a)
    return universe_arms(a) if a.cmd == "universe-arms" else run(a)


if __name__ == "__main__":
    sys.exit(main())
