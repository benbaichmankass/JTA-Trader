#!/usr/bin/env python3
# wiring: research/queue/RQ-20261101-383f-01.yaml (ml_entry MOVING TP, lane ML-ENTRY-TP-REVISION), research/queue/RQ-20261202-d6b1-01.yaml (U4 structure SL-only stop vs fixed SL, run-structure-sl-year); spec docs/research/ml-decision-models-2026-11-01/TP-REVISION.md
"""ml_entry MOVING TP: a pooled first-passage model re-scored at each 4h check-in moves the TP (Tier-1 research).

Spec (pre-registered before any run): docs/research/ml-decision-models-2026-11-01/TP-REVISION.md; rule in
research/queue/RQ-20261101-383f-01.yaml. Builds on scripts/research/ml_decision_entry.py (labels, features, cost stack,
ENTRY policy) and the served ENTRY artifact ml/served/ml_decision_entry_v1/model.json, unchanged.

Stages of ``run``:
1. dev table from the monthly cache (2020-07..2026-09, the c692-01 table).
2. dev ENTRY OOS trades at the served tau: the c692-01 walk-forward folds (2022-01..2025-09, its recipe) + the served
   model on 2025-10..2026-09 (trained < 2025-09-22, so out of sample).
3. TP-model training rows: check-ins (4, 8, .., 20 bars held, SL not yet hit) of every candidate position (each decision
   row, both sides), random subsample; label = 18 classes (highest TP-grid level touched before the stop) x (stop hit).
4. TP-model walk-forward in yearly folds -> OOS class probabilities at every dev ENTRY trade check-in; the margin m is
   chosen on the pooled dev Δ; the best static entry-time TP is chosen on dev.
5. ONE read of the forward window (2026-10, Binance Vision DAILY 1h klines): final fit on all dev rows (purged +
   embargoed), served ENTRY trades, policy vs fixed 3 ATR TP with ties from 1m for both arms, controls, verdict.

    python3 scripts/research/ml_entry_tp_revision.py run --cache /tmp/ml_decision_klines --out /tmp/tpr_out
    python3 scripts/research/ml_entry_tp_revision.py --self-test
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import io
import itertools
import json
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]

import ml_decision_entry as E  # noqa: E402
import ml_variant_ledger as MVL  # noqa: E402

SCHEMA = "ml_entry_tp_revision/1"
UNIT = "RQ-20261101-383f-01"
SERVED = REPO / "ml" / "served" / "ml_decision_entry_v1" / "model.json"
GRID = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0]       # TP levels, x ATR14(entry) from entry
BASE_TP = 3.0
CHECKINS = [4, 8, 12, 16, 20]                          # bars held at each 4h check-in
MIN_GAP_ATR = 0.25                                     # a candidate rests >= this beyond the check-in close
VENUE_CAP_PCT = 0.099                                  # src/runtime/tp_venue_cap.TP_VENUE_CAP_PCT (asserted in self-test)
MARGINS = [0.0, 0.02, 0.05, 0.10]
N_CLASS = 2 * (len(GRID) + 1)                          # reach 0..8 x stop hit
TRAIN_MAX_ROWS = 1_500_000
TRAIN_FRAC = 0.10
FWD_START, FWD_END = "2026-10-01", "2026-10-31"
DEV_END = "2026-10-01"                                 # exclusive; the forward window starts here
TP_FOLDS = ["2022-01-01", "2023-01-01", "2024-01-01", "2025-01-01", "2025-10-01", "2026-10-01"]
EXTEND_ONLY = False                                    # run-extend-only-year: dev margin choice + forward policy refuse pull-ins
FWD_FROM_DEV_CACHE = False                             # run-extend-only-year: the forward window is inside the dev cache (no daily fetch)
N_FLOOR, SYMBOL_FLOOR, MOVED_FLOOR = 300, 10, 30
CLOSE = -1                                             # chooser sentinel: close the position at this check-in (D8)
RANDOM_DRAWS = 200
SEED = 20261101
TP_LGB = {"objective": "multiclass", "num_class": N_CLASS, "n_estimators": 200, "learning_rate": 0.05,
          "num_leaves": 31, "min_child_samples": 500, "subsample": 0.8, "subsample_freq": 1, "colsample_bytree": 0.8,
          "reg_lambda": 5.0, "random_state": SEED, "verbose": -1, "n_jobs": 4}
STATE = ["side", "bars_held", "open_r", "mfe_r", "mae_r", "dist_sl_atr", "atr_ratio", "sret_4", "sret_24"]
TP_FEATURES = E.FEATURES + STATE
H = E.HORIZON_H


# ------------------------------------------------------------------------------------------------ data
def _daily(sym: str, day: str, tf: str) -> pd.DataFrame | None:
    import requests
    url = f"https://data.binance.vision/data/futures/um/daily/klines/{sym}/{tf}/{sym}-{tf}-{day}.zip"
    for wait in (0, 2, 4, 8):
        time.sleep(wait)
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            raw = zipfile.ZipFile(io.BytesIO(r.content))
            txt = raw.read(raw.namelist()[0]).decode()
            first = txt.split("\n", 1)[0]
            df = pd.read_csv(io.StringIO(txt), header=0 if first.startswith("open_time") else None).iloc[:, :6]
            df.columns = ["open_time", "open", "high", "low", "close", "volume"]
            return df
        except Exception:  # noqa: BLE001, S112  # allow-silent: retried with backoff; the final failure raises below
            continue
    raise RuntimeError(f"fetch failed {url}")


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["open_time"] = pd.to_numeric(df["open_time"], errors="coerce")
    df = df.dropna().drop_duplicates("open_time").sort_values("open_time")
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = df[c].astype(float)
    df["ts"] = pd.to_datetime(df["open_time"].astype("int64"), unit="ms", utc=True)
    return df[["ts", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


def forward_cache(dev_cache: Path, fwd_cache: Path, symbols: list[str]) -> dict:
    """dev pickles + 2026-10 daily 1h zips -> fwd_cache. Symbols with no October data are reported and left out."""
    fwd_cache.mkdir(parents=True, exist_ok=True)
    days = [d.strftime("%Y-%m-%d") for d in pd.date_range(FWD_START, FWD_END, freq="D")]
    rep = {}

    def one(sym):
        frames = [d for d in (_daily(sym, day, "1h") for day in days) if d is not None]
        if not frames:
            return sym, {"oct_days": 0}
        new = _norm(pd.concat(frames, ignore_index=True))
        old = pd.read_pickle(dev_cache / f"{sym}.pkl")
        df = pd.concat([old, new], ignore_index=True).drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
        df.to_pickle(fwd_cache / f"{sym}.pkl")
        return sym, {"oct_days": len(frames), "oct_rows": len(new)}

    with cf.ThreadPoolExecutor(12) as ex:
        for sym, r in ex.map(one, symbols):
            rep[sym] = r
    return rep


class OneMinute:
    """Same-bar SL/TP ties from Binance Vision daily 1m klines, fetched lazily per (symbol, day) and cached."""

    def __init__(self, cache: Path):
        self.cache = cache
        cache.mkdir(parents=True, exist_ok=True)
        self.mem: dict = {}
        self.counts = {"no_tie": 0, "1m": 0, "still_ambiguous": 0, "no_1m_data": 0}

    def _day(self, sym: str, day: str):
        k = (sym, day)
        if k not in self.mem:
            p = self.cache / f"{sym}-{day}.pkl"
            if p.exists():
                self.mem[k] = pd.read_pickle(p)
            else:
                d = _daily(sym, day, "1m")
                d = None if d is None else _norm(d).set_index("ts")
                pd.to_pickle(d, p)
                self.mem[k] = d
        return self.mem[k]

    def resolve(self, sym: str, bar_ts: pd.Timestamp, side: int, sl: float, tp: float) -> str:
        d = self._day(sym, bar_ts.strftime("%Y-%m-%d"))
        if d is None:
            self.counts["no_1m_data"] += 1
            return "sl"
        m = d.loc[bar_ts: bar_ts + pd.Timedelta(minutes=59)]
        t0 = int(bar_ts.timestamp())
        mins = [{"time": int(ts.timestamp()), "high": float(hi), "low": float(lo)}
                for ts, hi, lo in zip(m.index, m["high"].to_numpy(), m["low"].to_numpy())]
        res = resolve_same_bar({"time": t0}, 3600, mins, side > 0, tp, sl)
        if res is None:
            self.counts["still_ambiguous"] += 1      # one 1m bar touched both, or the 1m data does not cover the bar
            return "sl"
        self.counts["1m"] += 1
        return "sl" if res == "invalidation_first" else "tp"


def _local_resolve_same_bar(bar, bar_s, bars_1m, up, tgt, inv):
    """Identical semantics to scripts/research/forecast_first_passage.py::resolve_same_bar (PR #22077, lane
    FORECAST-GRADE-FIRST-PASSAGE), used only while that module is not importable here."""
    if not bars_1m:
        return None
    lo, hi = bar["time"], bar["time"] + bar_s
    sub = [m for m in bars_1m if lo <= m["time"] < hi]
    if not sub or sub[0]["time"] > lo or len(sub) < bar_s // 60:
        return None
    for m in sub:
        i = (m["low"] <= inv) if up else (m["high"] >= inv)
        t = (m["high"] >= tgt) if up else (m["low"] <= tgt)
        if i and t:
            return None
        if i:
            return "invalidation_first"
        if t:
            return "target_first"
    return None


try:  # the shared same-bar resolver (manager 2026-11-01): reuse it, never fork it
    from forecast_first_passage import resolve_same_bar
    TIE_RESOLVER = "scripts/research/forecast_first_passage.py::resolve_same_bar"
except ImportError:  # not on this branch's base yet (#22077); identical semantics, asserted in the self-test once it lands
    resolve_same_bar = _local_resolve_same_bar
    TIE_RESOLVER = "local copy of forecast_first_passage.resolve_same_bar (PR #22077 not on base)"


# ------------------------------------------------------------------------------------------------ panel
def load_bars(cache: Path, symbols: list[str]) -> dict:
    """Bars on the SAME hourly grid build_table indexes (hole_safe default since ML-ENTRY-HOLE-SAFE-ADOPT 2026-11-12):
    a table row's ``i`` is a position in the regridded frame, so the bars must be regridded too, or every symbol with an
    archive hole (e.g. SOLUSDT 2022-03 / 2022-04) misaligns. Idempotent on hole-free symbols."""
    return {s: E.regrid_hourly(pd.read_pickle(cache / f"{s}.pkl").reset_index(drop=True)) for s in symbols}


def feature_panel(bars: dict) -> dict:
    """Per-symbol per-bar ENTRY features (FEATURES) for EVERY bar, with the cross-sectional block computed exactly as
    ml_decision_entry.build_table does (xs_symbols=None). Asserted equal to the table rows in ``run``."""
    feats = {s: E.features_symbol(E.regrid_hourly(df)) for s, df in bars.items()}   # hole-safe, as build_table's default
    r24 = pd.DataFrame({s: f.set_index("ts")["ret24_raw"] for s, f in feats.items()})
    v24 = pd.DataFrame({s: f.set_index("ts")["vol24"] for s, f in feats.items()})
    rank = r24.rank(axis=1, pct=True)
    breadth = (r24 > 0).sum(axis=1) / r24.notna().sum(axis=1)
    med_vol = v24.median(axis=1)
    out = {}
    for s, f in feats.items():
        ts = f["ts"]
        g = f.copy()
        g["xs_rank_ret24"] = rank[s].reindex(ts).to_numpy()
        g["btc_ret24"] = r24["BTCUSDT"].reindex(ts).to_numpy()
        g["btc_vol24"] = v24["BTCUSDT"].reindex(ts).to_numpy()
        g["breadth_up24"] = breadth.reindex(ts).to_numpy()
        g["rel_vol"] = g["vol24"].to_numpy() / med_vol.reindex(ts).to_numpy()
        g = g.replace([np.inf, -np.inf], np.nan)
        pc = bars[s]["close"].shift(1)
        tr = pd.concat([bars[s]["high"] - bars[s]["low"], (bars[s]["high"] - pc).abs(), (bars[s]["low"] - pc).abs()],
                       axis=1).max(axis=1)
        g["atr"] = tr.rolling(E.ATR_N, min_periods=E.ATR_N).mean().to_numpy()
        out[s] = g
    return out


def windows(df: pd.DataFrame, i: np.ndarray):
    w = i[:, None] + np.arange(1, H + 1)[None, :]
    return tuple(df[k].to_numpy(float)[w] for k in ("open", "high", "low", "close"))


# ------------------------------------------------------------------------------------------------ check-in rows
def checkin_rows(sym: str, df: pd.DataFrame, pan: pd.DataFrame, i: np.ndarray, atr: np.ndarray, side: np.ndarray,
                 with_label: bool, checkins=None) -> pd.DataFrame:
    """One row per (position, check-in) with the SL not yet hit. ``side`` +1/-1 per position.

    ``checkins`` defaults to CHECKINS. Check-in 0 (Pointer v0, D6) is the decision bar itself: features at bar i,
    close = bar i's close, no path seen yet (mfe/mae 0); its label is the same first-passage class over bars 1..stop-1."""
    checkins = CHECKINS if checkins is None else checkins
    Ob, Hh, L, C = windows(df, i)
    entry = Ob[:, 0]
    risk = E.SL_ATR * atr
    sl = entry - side * risk
    fav = np.where(side[:, None] > 0, Hh, -L)                     # favourable extreme, sign-adjusted
    adv = np.where(side[:, None] > 0, L, -Hh)
    hit = np.where(side[:, None] > 0, L <= sl[:, None], Hh >= sl[:, None])
    j_sl = np.where(hit.any(1), hit.argmax(1) + 1, H + 1)        # 1-based first stop bar
    t_ns = df["ts"].to_numpy().astype("datetime64[ns]").astype("int64")
    rows = []
    closes = df["close"].to_numpy(float)
    for jc in checkins:
        alive = j_sl > jc
        if not alive.any():
            continue
        a = np.where(alive)[0]
        ic = i[a] + jc
        f = pan.iloc[ic]
        s = side[a]
        r = {"symbol": sym, "pos": a, "i": i[a], "ic": ic, "ts_checkin": df["ts"].to_numpy()[ic]}
        for k in E.FEATURES:
            r[k] = f[k].to_numpy()
        c_now = C[a, jc - 1] if jc > 0 else closes[i[a]]
        r["side"] = s.astype(float)
        r["bars_held"] = np.full(len(a), float(jc))
        r["open_r"] = s * (c_now - entry[a]) / risk[a]
        if jc > 0:
            r["mfe_r"] = (fav[a, :jc].max(1) - np.where(s > 0, entry[a], -entry[a])) / risk[a]
            r["mae_r"] = (adv[a, :jc].min(1) - np.where(s > 0, entry[a], -entry[a])) / risk[a]
        else:
            r["mfe_r"] = np.zeros(len(a))
            r["mae_r"] = np.zeros(len(a))
        r["dist_sl_atr"] = s * (c_now - sl[a]) / atr[a]
        r["atr_ratio"] = f["atr"].to_numpy() / atr[a]
        r["sret_4"] = s * f["ret_4"].to_numpy()
        r["sret_24"] = s * f["ret_24"].to_numpy()
        if with_label:
            # reach over bars jc+1 .. j_sl-1 (bars before the stop bar: ties SL-first)
            js = j_sl[a]
            mask = (np.arange(1, H + 1)[None, :] > jc) & (np.arange(1, H + 1)[None, :] < js[:, None])
            fa = np.where(mask, fav[a], -np.inf).max(1)
            reach_atr = (fa - np.where(s > 0, entry[a], -entry[a])) / atr[a]
            ridx = np.searchsorted(np.array(GRID), reach_atr, side="right")       # levels <= reach
            stop = js <= H
            # outcome net R of the path WITHOUT a TP (stop fill or the 24-bar close)
            jj = np.minimum(js, H) - 1
            o_sl = Ob[a, jj]
            gap = np.where(s > 0, o_sl <= sl[a], o_sl >= sl[a])
            px = np.where(stop, np.where(gap, o_sl, sl[a]), C[a, H - 1])
            j_exit = np.where(stop, js, H)
            fee, slip, fund = E._cost_r(entry[a], px, risk[a], t_ns[i[a] + 1] / 1e9, t_ns[i[a] + j_exit] / 1e9 + 3600.0)
            r["y"] = (ridx + (len(GRID) + 1) * stop).astype(int)
            r["path_net_r"] = s * (px - entry[a]) / risk[a] - fee - slip - fund
        rows.append(pd.DataFrame(r))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def training_rows(tab: pd.DataFrame, bars: dict, panel: dict, end_excl: pd.Timestamp, rng_seed: int,
                  checkins=None) -> pd.DataFrame:
    """Candidate positions (each decision row x both sides) with decision ts < end_excl; random subsample."""
    rng = np.random.default_rng(rng_seed)
    parts = []
    for sym, g in tab[tab.ts < end_excl].groupby("symbol"):
        for s in (1, -1):
            keep = rng.random(len(g)) < TRAIN_FRAC
            gg = g[keep]
            if gg.empty:
                continue
            parts.append(checkin_rows(sym, bars[sym], panel[sym], gg["i"].to_numpy(), gg["atr"].to_numpy(),
                                      np.full(len(gg), s), True, checkins))
    out = pd.concat(parts, ignore_index=True)
    if len(out) > TRAIN_MAX_ROWS:
        out = out.sample(TRAIN_MAX_ROWS, random_state=rng_seed)
    return out


def fit_tp_model(train: pd.DataFrame):
    import lightgbm as lgb
    m = lgb.LGBMClassifier(**TP_LGB)
    y = train["y"].to_numpy()
    m.fit(train[TP_FEATURES], y)
    cls = list(m.classes_)
    means = np.zeros(N_CLASS)
    for c in range(N_CLASS):
        sel = y == c
        means[c] = float(train["path_net_r"].to_numpy()[sel].mean()) if sel.any() else 0.0
    return {"model": m, "classes": cls, "class_mean_net_r": means,
            "class_counts": np.bincount(y, minlength=N_CLASS).tolist(), "n_train": len(train)}


def predict_probs(tm: dict, rows: pd.DataFrame) -> np.ndarray:
    # provenance: predict_proba — LGBMClassifier class probabilities of the 18 first-passage classes (MEASURED model output)
    p = tm["model"].predict_proba(rows[TP_FEATURES])
    full = np.zeros((len(rows), N_CLASS))
    full[:, tm["classes"]] = p
    return full


# ------------------------------------------------------------------------------------------------ policy + walker
def expected_net_r(probs: np.ndarray, means: np.ndarray, level_cost_r: np.ndarray) -> np.ndarray:
    """(K,) expected net R of a TP at each grid level q, from one row of 18 class probabilities."""
    G = len(GRID) + 1
    p_free, p_stop = probs[:G], probs[G:]
    m_free, m_stop = means[:G], means[G:]
    out = np.empty(len(GRID))
    for q in range(1, len(GRID) + 1):
        p_tp = p_free[q:].sum() + p_stop[q:].sum()
        rest = (p_free[:q] * m_free[:q]).sum() + (p_stop[:q] * m_stop[:q]).sum()
        out[q - 1] = p_tp * (GRID[q - 1] / E.SL_ATR - level_cost_r[q - 1]) + rest
    return out


def valid_levels(side: int, entry: float, atr: float, close: float) -> np.ndarray:
    lv = entry + side * np.array(GRID) * atr
    beyond = side * (lv - close) >= MIN_GAP_ATR * atr
    cap = np.abs(lv - close) <= VENUE_CAP_PCT * close
    return beyond & cap


#: ML-SL-ONLY-STRUCTURE-ARM (RQ-20261103-5e04-01): bars of history before the decision bar handed to the structure
#: detector. A level older than this is not seen; the live monitor's candle fetch is also bounded, so this is a
#: stated window, not a fidelity claim beyond it (the parity test pins the arm to structure_exit_live.replay on
#: the same window).
STRUCT_LOOKBACK = 500


def structure_sl_path(highs, lows, closes, i: int, entry: float, atr: float, side: int, spec: str,
                      lookback: int = STRUCT_LOOKBACK) -> list:
    """The SL-ONLY structure stop for one trade, from the LIVE verdict source itself
    (src/runtime/structure_exit_live.replay, the function the ml_entry monitor calls), so the arm cannot drift
    from live. ``sl_path[j]`` (j = 1..H) is the stop resting DURING walk bar j (df index i + j): the replayed SL
    after the close of bar i + j - 1. Bar ``i`` is the decision bar (the live entry_idx: ts <= entry_time), the
    entry stop is ``entry - side * SL_ATR * atr`` and the stop never loosens past it. Causal: every value at
    bar k uses bars <= k only (StructureLevels confirms a pivot N bars after it; pinned by the parity test)."""
    from src.runtime import structure_exit_live as sxl
    params = sxl.declared({"structure_exit": spec})
    if params is None:
        raise ValueError(f"--structure-sl expects pivot=N, got {spec!r}")
    a = max(0, i - lookback)
    end = min(len(closes), i + H)            # last bar index + 1 the walk can need (bar i + H - 1 closes before i + H)
    risk = E.SL_ATR * atr
    entry_sl = entry - side * risk
    out = sxl.replay(highs=highs[a:end], lows=lows[a:end], closes=closes[a:end], entry_idx=i - a, entry=entry,
                     is_long=side > 0, entry_sl=entry_sl, atr=atr, params=params)
    by_bar = {}
    for mv in out["moves"]:
        if mv.get("sl_after") is not None:
            by_bar[mv["bar_idx"] + a] = mv["sl_after"]
    path, sl = [None], entry_sl
    for j in range(1, H + 1):
        k = i + j - 1                        # the bar whose close sets the stop for walk bar j
        if k in by_bar:
            sl = by_bar[k]
        path.append(sl)
    return path


def walk(Ob, Hh, L, C, entry, atr, side, chooser, tie=None, sl_path=None):
    """Sequential first passage with a TP that may move at each check-in (applies from the next bar). SL fixed,
    unless ``sl_path`` (structure_sl_path) is given: then the stop resting in bar j is ``sl_path[j]``, and a stop
    the replay ratchets THROUGH the bar's close exits at that close (live: structure_sl_cross closes at price).
    Gap rule and tie rule exactly as ml_decision_entry.bracket_outcome (tie -> ``tie`` callback, default SL).
    ``chooser(jc, tp_level_idx) -> new level idx | None``. Returns (exit_px, exit_j, reason, moves)."""
    risk = E.SL_ATR * atr
    sl = entry - side * risk
    q = GRID.index(BASE_TP)
    tp = entry + side * GRID[q] * atr
    moves = []
    for j in range(1, H + 1):
        if sl_path is not None:
            sl = sl_path[j]
        o, h, lo = Ob[j - 1], Hh[j - 1], L[j - 1]
        hit_sl = lo <= sl if side > 0 else h >= sl
        hit_tp = h >= tp if side > 0 else lo <= tp
        if hit_sl and hit_tp and tie is not None:
            gap = o <= sl if side > 0 else o >= sl
            res = "sl" if gap else tie(j, sl, tp)
            hit_sl, hit_tp = res == "sl", res == "tp"
        if hit_sl:
            gap = o <= sl if side > 0 else o >= sl
            return (o if gap else sl), j, 1, moves
        if hit_tp:
            return tp, j, 2, moves
        if sl_path is not None and j < H:
            nxt = sl_path[j + 1]
            if (side > 0 and nxt >= C[j - 1]) or (side < 0 and nxt <= C[j - 1]):
                return C[j - 1], j, 1, moves       # the ratcheted stop is through the close: close at price
        if j in CHECKINS and chooser is not None:
            nq = chooser(j, q)
            if nq == CLOSE:
                moves.append((j, q, CLOSE))
                return C[j - 1], j, 3, moves       # exit-now (D8 exit-now-v0): market close at the check-in close
            if nq is not None and nq != q:
                moves.append((j, q, nq))
                q = nq
                tp = entry + side * GRID[q] * atr
    return C[H - 1], H, 0, moves


def trade_net(entry, px, j, atr, t_ns, i):
    risk = E.SL_ATR * atr
    fee, slip, fund = E._cost_r(np.array([entry]), np.array([px]), np.array([risk]), np.array([t_ns[i + 1] / 1e9]),
                                np.array([t_ns[i + j] / 1e9 + 3600.0]))
    return float((px - entry) / risk), float((fee + slip + fund)[0])


class Scorer:
    """Scores a trade set under: fixed TP (any grid level), the model policy (margin m), matched random moves."""

    def __init__(self, trades: pd.DataFrame, bars: dict, probs: dict, means: np.ndarray, tie_maker=None,
                 structure_sl: str = ""):
        self.trades = trades.reset_index(drop=True)
        self.structure_sl = structure_sl
        self.bars, self.probs, self.means = bars, probs, means
        self.tie_maker = tie_maker
        self.t_ns = {s: df["ts"].to_numpy().astype("datetime64[ns]").astype("int64") for s, df in bars.items()}
        self.win = {}
        for k, t in self.trades.iterrows():
            df = bars[t.symbol]
            Ob, Hh, L, C = windows(df, np.array([t.i]))
            self.win[k] = (Ob[0], Hh[0], L[0], C[0])

    def _one(self, k, chooser_factory):
        t = self.trades.loc[k]
        s = 1 if t.side == "long" else -1
        Ob, Hh, L, C = self.win[k]
        entry = Ob[0]
        ch = chooser_factory(k, t, s, entry, C) if chooser_factory else None
        tie = self.tie_maker(t, s) if self.tie_maker else None
        slp = None
        if self.structure_sl:
            df = self.bars[t.symbol]
            slp = structure_sl_path(df["high"].to_numpy(float), df["low"].to_numpy(float),
                                    df["close"].to_numpy(float), int(t.i), entry, t.atr, s, self.structure_sl)
        px, j, reason, moves = walk(Ob, Hh, L, C, entry, t.atr, s, ch, tie, slp)
        g, c = trade_net(entry, px, j, t.atr, self.t_ns[t.symbol], int(t.i))
        return s * g - c, reason, moves

    def fixed(self, level: float):
        """Hold-to-bracket with the entry-time TP at ``level`` (BASE_TP = the baseline exactly as ml_entry trades)."""
        if level == BASE_TP:
            return [self._one(k, None) for k in self.trades.index]
        q0 = GRID.index(level)
        out = []
        for k in self.trades.index:
            t = self.trades.loc[k]
            s = 1 if t.side == "long" else -1
            Ob, Hh, L, C = self.win[k]
            px, j, reason, _ = walk_static(Ob, Hh, L, C, Ob[0], t.atr, s, GRID[q0],
                                           self.tie_maker(t, s) if self.tie_maker else None)
            g, c = trade_net(Ob[0], px, j, t.atr, self.t_ns[t.symbol], int(t.i))
            out.append((s * g - c, reason, []))
        return out

    def policy(self, margin: float, log: list | None = None, extend_only: bool = False):
        """``extend_only``: only levels farther from entry than the resting TP are candidates (the live policy,
        operator 2026-11-01 ~22:50Z); default False = the two-way policy RQ-20261101-383f-01 registered."""
        def fac(k, t, s, entry, C):
            pr = self.probs.get(k, {})

            def ch(jc, q):
                if jc not in pr:
                    return None
                close = C[jc - 1]
                ok = valid_levels(s, entry, t.atr, close)
                if extend_only:
                    ok = ok & (np.arange(len(GRID)) > q)
                cost = level_cost(entry, t.atr, s)
                ev = expected_net_r(pr[jc], self.means, cost)
                cur = ev[q]
                cand = np.where(ok, ev, -np.inf)
                best = int(np.argmax(cand))
                eligible = bool((ok & (np.arange(len(GRID)) != q)).any())
                if log is not None:
                    log.append({"k": k, "jc": jc, "eligible": eligible, "q": q})
                if np.isfinite(cand[best]) and best != q and cand[best] - cur > margin:
                    return best
                return None
            return ch
        return [self._one(k, fac) for k in self.trades.index]

    def random(self, rate: float, p_in: float, rng):
        def fac(k, t, s, entry, C):  # inert: k — the chooser factory signature is shared with policy(), which keys probs by k
            def ch(jc, q):
                ok = valid_levels(s, entry, t.atr, C[jc - 1])
                ok[q] = False
                if not ok.any() or rng.random() >= rate:
                    return None
                ins = [x for x in np.where(ok)[0] if x < q]
                outs = [x for x in np.where(ok)[0] if x > q]
                pool = ins if (ins and (not outs or rng.random() < p_in)) else outs
                return int(rng.choice(pool))
            return ch
        return [self._one(k, fac) for k in self.trades.index]


def walk_static(Ob, Hh, L, C, entry, atr, side, level, tie):
    risk = E.SL_ATR * atr
    sl = entry - side * risk
    tp = entry + side * level * atr
    for j in range(1, H + 1):
        o, h, lo = Ob[j - 1], Hh[j - 1], L[j - 1]
        hit_sl = lo <= sl if side > 0 else h >= sl
        hit_tp = h >= tp if side > 0 else lo <= tp
        if hit_sl and hit_tp and tie is not None:
            gap = o <= sl if side > 0 else o >= sl
            res = "sl" if gap else tie(j, sl, tp)
            hit_sl, hit_tp = res == "sl", res == "tp"
        if hit_sl:
            gap = o <= sl if side > 0 else o >= sl
            return (o if gap else sl), j, 1, []
        if hit_tp:
            return tp, j, 2, []
    return C[H - 1], H, 0, []


def level_cost(entry: float, atr: float, side: int) -> np.ndarray:
    """Cost (R) of a TP fill at each grid level, funding at 1.5 windows (the arithmetic of execution_costs)."""
    from src.runtime.execution_costs import resolve_cost_policy
    slip_bps, fund_bps = resolve_cost_policy("BTCUSDT")
    risk = E.SL_ATR * atr
    lv = entry + side * np.array(GRID) * atr
    per_r = ((abs(entry) + np.abs(lv)) / 2.0) / risk
    return (E.FEE_BPS + slip_bps + 1.5 * fund_bps) / 1e4 * per_r


# ------------------------------------------------------------------------------------------------ trades
def entry_trades_wf(tab: pd.DataFrame, tau: float) -> pd.DataFrame:
    """c692-01 walk-forward fold trades (2022-01..2025-09) at ``tau``, its recipe unchanged."""
    dev = tab[tab.ts < pd.Timestamp(E.HOLDOUT_START, tz="UTC")]
    bounds = [pd.Timestamp(x, tz="UTC") for x in E.DEV_FOLDS] + [pd.Timestamp(E.HOLDOUT_START, tz="UTC")]
    out = []
    for a, b in itertools.pairwise(bounds):
        test = dev[(dev.ts >= a) & (dev.ts < b - pd.Timedelta(hours=H + 1))]
        pl, ps = E.fit_predict(E.purge_train(dev, a), test)
        out.append(policy_with_i(test, pl, ps, tau))
        print(f"entry fold {a.date()} trades={len(out[-1])}", flush=True)
    return pd.concat(out, ignore_index=True)


def policy_with_i(test, pl, ps, tau):
    tk = E.policy(test, pl, ps, tau)
    key = test.assign(p_long=pl, p_short=ps)[["symbol", "ts", "i", "atr"]]
    return tk.merge(key, on=["symbol", "ts"], how="left")


def served_trades(tab: pd.DataFrame, lo: str, hi: str, art: dict) -> pd.DataFrame:
    import lightgbm as lgb
    test = tab[(tab.ts >= pd.Timestamp(lo, tz="UTC")) & (tab.ts < pd.Timestamp(hi, tz="UTC"))]
    bl = lgb.Booster(model_str=art["booster_txt"]["long"])
    bs = lgb.Booster(model_str=art["booster_txt"]["short"])
    # provenance: predict — the served ENTRY regressors' net R per side (the artifact ml_entry serves)
    pl, ps = bl.predict(test[art["features"]]), bs.predict(test[art["features"]])
    return policy_with_i(test, pl, ps, float(art["tau"]))


def trade_checkins(trades: pd.DataFrame, bars: dict, panel: dict, checkins=None) -> pd.DataFrame:
    parts = []
    for sym, g in trades.groupby("symbol"):
        s = np.where(g.side.to_numpy() == "long", 1, -1)
        r = checkin_rows(sym, bars[sym], panel[sym], g["i"].to_numpy(), g["atr"].to_numpy(), s, True, checkins)
        if len(r):
            r["k"] = g.index.to_numpy()[r["pos"].to_numpy()]
            parts.append(r)
    return pd.concat(parts, ignore_index=True)


def probs_by_trade(rows: pd.DataFrame, P: np.ndarray) -> dict:
    out: dict = {}
    for k, jc, p in zip(rows["k"].to_numpy(), rows["bars_held"].to_numpy().astype(int), P):
        out.setdefault(int(k), {})[jc] = p
    return out


# ------------------------------------------------------------------------------------------------ reporting
def calibration(rows: pd.DataFrame, P: np.ndarray) -> dict:
    """Brier + 10-bin reliability per first-passage class at the 3 ATR level (target_first / stop_first / timeout)."""
    G = len(GRID) + 1
    q = GRID.index(BASE_TP) + 1
    y = rows["y"].to_numpy()
    reach, stop = y % G, y >= G
    real = {"target_first": reach >= q, "stop_first": stop & (reach < q), "timeout": (~stop) & (reach < q)}
    pred = {"target_first": P[:, q:G].sum(1) + P[:, G + q:].sum(1), "stop_first": P[:, G:G + q].sum(1),
            "timeout": P[:, :q].sum(1)}
    out = {}
    for c, yb in real.items():
        yv, pv = yb.astype(float), pred[c]
        bins = np.clip((pv * 10).astype(int), 0, 9)
        rel = [{"bin": b, "n": int((bins == b).sum()), "mean_pred": round(float(pv[bins == b].mean()), 4),
                "realized": round(float(yv[bins == b].mean()), 4)} for b in range(10) if (bins == b).any()]
        out[c] = {"brier": round(float(np.mean((pv - yv) ** 2)), 5), "base_rate": round(float(yv.mean()), 4),
                  "brier_climatology": round(float(np.mean((yv.mean() - yv) ** 2)), 5), "reliability": rel}
    return {"n_checkins": len(rows), "level_atr": BASE_TP, "classes": out}


def summarize_delta(trades: pd.DataFrame, base: list, pol: list, rng) -> dict:
    from intervention_controls import boot_ci_by_group
    b = np.array([x[0] for x in base])
    p = np.array([x[0] for x in pol])
    d = p - b
    moved = np.array([len(x[2]) > 0 for x in pol])
    kinds = [mv for x in pol for mv in x[2]]
    n_in = sum(1 for _, q0, q1 in kinds if q1 < q0)
    first_kind = np.array([("in" if x[2][0][2] < x[2][0][1] else "out") if x[2] else "" for x in pol])
    _mean, lo, hi = boot_ci_by_group(d, None, rng, draws=5000)
    res = {"n": len(d), "n_symbols": int(trades.symbol.nunique()), "baseline_mean_net_r": float(b.mean()),
           "policy_mean_net_r": float(p.mean()), "mean_delta_per_trade": float(d.mean()),
           "bootstrap_ci95_delta_by_trade_reported": [lo, hi], "n_trades_moved": int(moved.sum()),
           "mean_delta_per_moved_trade": float(d[moved].mean()) if moved.any() else None,
           "n_moves": len(kinds), "n_pull_in": n_in, "n_extend": len(kinds) - n_in,
           "delta_by_first_move": {k: {"n": int((first_kind == k).sum()), "mean_delta": float(d[first_kind == k].mean())}
                                   for k in ("in", "out") if (first_kind == k).any()},
           "exit_reasons_policy": {str(r): int(sum(1 for x in pol if x[1] == r)) for r in (0, 1, 2)},
           "exit_reasons_baseline": {str(r): int(sum(1 for x in base if x[1] == r)) for r in (0, 1, 2)},
           "by_side": {sd: {"n": int((trades.side == sd).sum()), "mean_delta": float(d[(trades.side == sd).to_numpy()].mean())}
                       for sd in ("long", "short") if (trades.side == sd).any()}}
    return res


def verdict(h: dict, bar: dict | None = None) -> tuple[str, str]:
    """``bar`` = the holdout ledger's deflated bar for this read (HOLDOUT-DEFLATED-REUSE, operator 2026-11-05). On the 1st read
    of the family on the window it is exactly the original rule (mean delta >= 0); the N-th read needs mean delta >=
    point_t_min x SE, with SE taken from the reported bootstrap CI95 (width / 3.92)."""
    import holdout_lock as HL
    n, ns, nm, d = h["n"], h["n_symbols"], h["n_trades_moved"], h["mean_delta_per_trade"]
    if n < N_FLOOR or ns < SYMBOL_FLOOR or nm < MOVED_FLOOR:
        return "indeterminate", f"held-out trades={n} (floor {N_FLOOR}) symbols={ns} (floor {SYMBOL_FLOOR}) moved={nm} (floor {MOVED_FLOOR})"
    ci = h.get("bootstrap_ci95_delta_by_trade_reported") or [None, None]
    se = (ci[1] - ci[0]) / 3.92 if None not in ci else None
    t_min = (bar or HL.bar_for(1))["point_t_min"]
    if HL.point_ok(d, se, bar):
        return "pass", f"held-out mean delta net R per trade {d:+.4f} clears the deflated point bar (t_min {t_min}) at n={n}, {ns} symbols, {nm} moved"
    return "fail", f"held-out mean delta net R per trade {d:+.4f} misses the deflated point bar (t_min {t_min}, se {se}) at n={n}, {ns} symbols, {nm} moved"


def claim_read(out: Path, unit: str, reader: str) -> dict:
    """Record this read of the forward window in the holdout ledger BEFORE any forward outcome is touched and return its
    deflated bar (HOLDOUT-DEFLATED-REUSE; replaces the old one-read marker). The runner does not carry the repo ledger back, so
    the claim is made against a COPY inside ``out`` (it lands with the result); the lane appends that line to
    comms/research/holdout_reads.jsonl (the ml_decision_manage.claim_read pattern)."""
    import shutil

    import holdout_lock as HL
    led = out / "holdout_reads.jsonl"
    if not led.exists() and HL.LEDGER.exists():
        shutil.copy(HL.LEDGER, led)
    train_end = str((pd.Timestamp(FWD_START) - pd.Timedelta(days=1)).date())   # the TP model fits on dev rows before FWD_START
    return HL.claim_read(model_id=f"TPREV-{unit}", start=FWD_START, end=FWD_END, unit=unit, reader=reader, ledger=led,
                         train_end=train_end, family="TPREV")


# ------------------------------------------------------------------------------------------------ run
def dev_stage(cache: Path) -> dict:
    t0 = time.time()
    art = json.loads(SERVED.read_text())
    syms = E.universe()
    E.fetch(cache, syms)
    tab = E.build_table(cache, syms)
    bars = load_bars(cache, syms)
    panel = feature_panel(bars)
    # parity: the per-bar panel equals the table's features on its rows
    smp = tab.sample(min(20000, len(tab)), random_state=SEED)
    worst = 0.0
    for sym, g in smp.groupby("symbol"):
        a = panel[sym].iloc[g["i"].to_numpy()][E.FEATURES].to_numpy(float)
        b = g[E.FEATURES].to_numpy(float)
        both = ~(np.isnan(a) | np.isnan(b))
        worst = max(worst, float(np.nanmax(np.abs(a - b)[both])) if both.any() else 0.0)
        assert (np.isnan(a) == np.isnan(b)).all(), sym
    assert worst < 1e-9, worst
    print(f"dev table rows={len(tab)} panel parity max|diff|={worst:.2e} t={time.time()-t0:.0f}s", flush=True)
    tau = float(art["tau"])
    wf = entry_trades_wf(tab, tau)
    # run-extend-only-year moves DEV_END back to HOLDOUT_START: no served-model rows remain inside dev
    sv = served_trades(tab, E.HOLDOUT_START, DEV_END, art) if E.HOLDOUT_START < DEV_END else wf.iloc[0:0]
    trades = pd.concat([wf, sv], ignore_index=True)
    # walker parity: the fixed 3 ATR walk reproduces the c692-01 label net R on every dev trade
    sc0 = Scorer(trades, bars, {}, np.zeros(N_CLASS))
    base = sc0.fixed(BASE_TP)
    diff = np.abs(np.array([x[0] for x in base]) - trades.net_r.to_numpy())
    assert diff.max() < 1e-9, diff.max()
    print(f"dev ENTRY trades={len(trades)} (wf {len(wf)} + served {len(sv)}), walker parity max|diff|={diff.max():.1e} "
          f"t={time.time()-t0:.0f}s", flush=True)
    # TP-model walk-forward
    tr_rows = trade_checkins(trades, bars, panel)
    probs, fold_rec = {}, []
    bounds = [pd.Timestamp(x, tz="UTC") for x in TP_FOLDS]
    for a, b in itertools.pairwise(bounds):
        cut = a - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
        train = training_rows(tab, bars, panel, cut, SEED)
        tm = fit_tp_model(train)
        tts = pd.to_datetime(trades.loc[tr_rows.k, "ts"].to_numpy(), utc=True)
        sel = tr_rows[(tts >= a) & (tts < b)]          # a trade belongs to the fold holding its decision bar
        P = predict_probs(tm, sel)
        for k, v in probs_by_trade(sel, P).items():
            probs[k] = (v, tm["class_mean_net_r"])
        fold_rec.append({"test_start": str(a.date()), "n_train": tm["n_train"], "n_checkins": len(sel)})
        print(json.dumps(fold_rec[-1]), f"t={time.time()-t0:.0f}s", flush=True)
    in_wf = trades.ts >= bounds[0]
    dtr = trades[in_wf].copy()
    # each trade carries its own fold's class means: score per fold, pooled
    by_margin = {}
    for m in MARGINS:
        res = []
        for fm in {id(v[1]): v[1] for v in probs.values()}.values():
            ks = [k for k, v in probs.items() if v[1] is fm]
            sub = trades.loc[ks]
            sc = Scorer(sub, bars, {kk: probs[k][0] for kk, k in zip(range(len(ks)), ks)}, fm)
            res += [(a0[0] - b0, len(a0[2]) > 0) for a0, b0 in zip(sc.policy(m, extend_only=EXTEND_ONLY), sub.net_r.to_numpy())]
        d = np.array([x[0] for x in res])
        by_margin[str(m)] = {"n": len(d), "mean_delta": float(d.mean()), "n_moved": int(sum(x[1] for x in res))}
        print("margin", m, by_margin[str(m)], f"t={time.time()-t0:.0f}s", flush=True)
    m_star = max(MARGINS, key=lambda m: (by_margin[str(m)]["mean_delta"], m))
    stat = {}
    sc_all = Scorer(dtr, bars, {}, np.zeros(N_CLASS))
    for lv in GRID:
        v = np.array([x[0] for x in sc_all.fixed(lv)])
        stat[str(lv)] = {"n": len(v), "mean_net_r": float(v.mean())}
    best_static = max(GRID, key=lambda lv: (stat[str(lv)]["mean_net_r"], -abs(lv - BASE_TP)))
    return {"tab_rows": len(tab), "dev_trades": len(trades), "dev_trades_scored": int(in_wf.sum()),
            "tp_folds": fold_rec, "dev_by_margin": by_margin, "margin_star": m_star,
            "dev_static_by_level": stat, "best_static_level": best_static, "tau": tau,
            "data_fingerprint": hashlib.sha256(pd.util.hash_pandas_object(tab[["ts", "symbol", "net_long", "net_short"]],
                                                                           index=False).to_numpy().tobytes()).hexdigest()[:16]}


STRUCT_SL = ""     # run-structure-sl-year (U4, 2026-12-02): when set (e.g. "pivot=5"), forward_stage ALSO scores the structure-SL arm; "" = unchanged
STRUCT_RULE = {"id": "RULE-RQ20261202-U4-STRUCTURE-SL", "min_n": 3000, "min_delta_r": 0.01, "min_t": 2.0, "fail_delta_r": 0.0, "fail_k_se": 2.0}


def struct_compare(f_net, e_net, ts, spec: str, draws: int = 2000, seed: int = 20261202) -> dict:
    """U4: the live SL-ONLY structure stop (arm F) vs the fixed 2-ATR SL it replaces, on the SAME trades, SAME extend-only TP policy, SAME costs.
    delta = mean(F - E) per trade; week-clustered bootstrap (ISO weeks of the entry bar) gives se and t. PASS iff n >= 3000 AND delta >= +0.01 R
    AND t >= 2.0 (keep the structure stop); FAIL iff delta + 2 se < 0 (the structure stop is worse than the plain SL: a Tier-3 revert proposal, the
    revert clause is on the config line); else INDETERMINATE. The left tail (mean of the worst 5% trades) of each arm is reported beside."""
    f, e = np.asarray(f_net, float), np.asarray(e_net, float)
    n = len(f)
    out: dict = {"rule": STRUCT_RULE["id"], "spec": spec, "n": int(n), "mean_f": float(f.mean()) if n else None, "mean_e": float(e.mean()) if n else None}
    if n == 0 or len(e) != n:
        return {**out, "verdict": "indeterminate", "why": "no trades or arm length mismatch", "delta": None, "se": None, "t": None}
    d = f - e
    iso = pd.to_datetime(pd.Series(np.asarray(ts)), utc=True).dt.isocalendar()
    wk = pd.factorize(iso.year.astype(str) + "-" + iso.week.astype(str).str.zfill(2))[0]
    k = int(wk.max()) + 1
    sums, cnts = np.bincount(wk, weights=d, minlength=k), np.bincount(wk, minlength=k).astype(float)
    idx = np.random.default_rng(seed).integers(0, k, size=(draws, k))
    boot = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    delta, se = float(d.mean()), float(boot.std(ddof=1))
    t = delta / se if se > 0 else None

    def es5(x):
        q = max(1, int(np.ceil(0.05 * len(x))))
        return float(np.sort(x)[:q].mean())
    out |= {"delta": delta, "se": se, "t": t, "n_weeks": k, "es5_f": es5(f), "es5_e": es5(e), "frac_trades_changed": float(np.mean(np.abs(d) > 1e-9))}
    r = STRUCT_RULE
    if n >= r["min_n"] and delta >= r["min_delta_r"] and t is not None and t >= r["min_t"]:
        return {**out, "verdict": "pass", "why": f"structure SL-only beats the fixed SL: delta {delta:+.4f} R/trade, t {t:.2f}, n {n}"}
    if delta + r["fail_k_se"] * se < r["fail_delta_r"]:
        return {**out, "verdict": "fail", "why": f"structure SL-only is worse than the fixed SL: delta {delta:+.4f} + 2 se {se:.4f} < 0"}
    return {**out, "verdict": "indeterminate", "why": f"delta {delta:+.4f}, t {t}, n {n}: between the pass bar and the fail floor"}


def forward_stage(cache: Path, out: Path, dev: dict) -> dict:
    """THE ONE READ of the forward window."""
    t0 = time.time()
    art = json.loads(SERVED.read_text())
    syms = E.universe()
    if FWD_FROM_DEV_CACHE:                      # run-extend-only-year: the window is already in the dev cache
        fwd, have = cache, [s for s in syms if (cache / f"{s}.pkl").exists()]
    else:
        fwd = out / "fwd_klines"
        rep = forward_cache(cache, fwd, syms)
        have = [s for s in syms if rep[s].get("oct_days")]
    # dev rows for the final TP fit come from the DEV cache (bars < 2026-10-01); forward rows from the forward cache
    tab_dev = E.build_table(cache, syms)
    bars_dev = load_bars(cache, syms)
    panel_dev = feature_panel(bars_dev)
    cut = pd.Timestamp(DEV_END, tz="UTC") - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
    tm = fit_tp_model(training_rows(tab_dev, bars_dev, panel_dev, cut, SEED))
    print(f"final TP fit n_train={tm['n_train']} t={time.time()-t0:.0f}s", flush=True)
    del tab_dev, bars_dev, panel_dev
    # cross-sectional context needs every universe symbol present at a ts: symbols without October simply drop out of it,
    # exactly as a delisted symbol drops out of the live reference set
    for s in syms:
        if s not in have and not FWD_FROM_DEV_CACHE:
            (fwd / f"{s}.pkl").write_bytes((cache / f"{s}.pkl").read_bytes())
    tab = E.build_table(fwd, syms)
    bars = load_bars(fwd, syms)
    panel = feature_panel(bars)
    lo, hi = pd.Timestamp(FWD_START, tz="UTC"), pd.Timestamp(FWD_END, tz="UTC") + pd.Timedelta(days=1)
    trades = served_trades(tab, FWD_START, str(hi.date()), art)
    trades = trades[(trades.ts >= lo) & (trades.ts + pd.Timedelta(hours=H + 1) <= hi)].reset_index(drop=True)
    rows = trade_checkins(trades, bars, panel)
    P = predict_probs(tm, rows)
    probs = probs_by_trade(rows, P)
    om = OneMinute(out / "klines_1m")

    def tie_maker(t, s):
        df = bars[t.symbol]

        def tie(j, sl, tp):
            return om.resolve(t.symbol, pd.Timestamp(df["ts"].iloc[int(t.i) + j]), s, sl, tp)
        return tie
    sc = Scorer(trades, bars, probs, tm["class_mean_net_r"], tie_maker)
    base = sc.fixed(BASE_TP)
    log: list = []
    # ML-PROP-ITERATE: record each trade's walk so the policy's ETH+SOL ledger can be emitted (ledger_ethsol.jsonl, read by the prop gate).
    # Observation only: the spy forwards every call unchanged, so pol / base / the verdict are byte-identical to an un-spied run.
    global walk
    _walk0, _rec = walk, []

    def _spy(*a, **k):
        r = _walk0(*a, **k)
        _rec.append(r[:3])
        return r
    walk = _spy
    try:
        pol = sc.policy(dev["margin_star"], log, extend_only=EXTEND_ONLY)
    finally:
        walk = _walk0
    try:
        led = MVL.ledger_from_walks(trades, _rec, sc.win, bars, E.SL_ATR)
        read_state = "emitted"
    except ValueError as exc:  # noqa: BLE001  # allow-silent: reported as ledger_state below, the variant's own result is unaffected
        led, read_state = [], f"not_emitted: {exc}"
    MVL.write_ledger(led, out)
    rng = np.random.default_rng(SEED)
    h = summarize_delta(trades, base, pol, rng)
    if STRUCT_SL:
        scf = Scorer(trades, bars, probs, tm["class_mean_net_r"], tie_maker, structure_sl=STRUCT_SL)
        polf = scf.policy(dev["margin_star"], [], extend_only=EXTEND_ONLY)
        h["structure_sl"] = struct_compare([x[0] for x in polf], [x[0] for x in pol], trades.ts.to_numpy(), STRUCT_SL)
    h["ledger_ethsol"] = {"rows": len(led), "read_state": read_state, "window": "forward served-trade window (policy arm)"}
    elig = [x for x in log if x["eligible"]]
    rate = h["n_moves"] / max(1, len(elig))
    p_in = h["n_pull_in"] / max(1, h["n_moves"])
    b = np.array([x[0] for x in base])
    draws = []
    for _ in range(RANDOM_DRAWS):
        rd = sc.random(rate, p_in, rng)
        draws.append(float(np.mean([x[0] for x in rd]) - b.mean()))
    h["matched_random"] = {"draws": RANDOM_DRAWS, "move_rate_per_eligible_checkin": rate, "p_pull_in": p_in,
                           "mean_delta_of_draws": float(np.mean(draws)), "p5": float(np.percentile(draws, 5)),
                           "p95": float(np.percentile(draws, 95)),
                           "policy_percentile": float(np.mean([x < h["mean_delta_per_trade"] for x in draws]))}
    bs = np.array([x[0] for x in sc.fixed(dev["best_static_level"])])
    h["best_static_dev_chosen"] = {"level_atr": dev["best_static_level"], "mean_net_r": float(bs.mean()),
                                   "mean_delta_vs_base": float((bs - b).mean())}
    h["calibration_reported"] = calibration(rows, P)
    h["ties"] = {**om.counts, "resolver": TIE_RESOLVER}
    h["window"] = [str(trades.ts.min()), str(trades.ts.max())]
    h["forward_fetch"] = {"symbols_with_october": len(have), "symbols_without": [s for s in syms if s not in have]}
    h["final_fit"] = {"n_train": tm["n_train"], "class_counts": tm["class_counts"],
                      "class_mean_net_r": [round(float(x), 4) for x in tm["class_mean_net_r"]]}
    h["elapsed_s"] = round(time.time() - t0)
    return h


YEAR_WINDOW = ("2025-10-01", "2026-09-30")   # ENTRY v1's held-out year; the refit TP recipe trains strictly before it


def configure_extend_only_year() -> None:
    """RQ-20261101-383f-02 as amended 2026-11-15 (ML-PRIMARY-3): the TP RECIPE refit with its dev cut at 2025-10-01, the margin
    re-chosen on pre-2025-10 dev with the EXTEND-ONLY chooser, read once per claim on 2025-10-01..2026-09-30. The served
    ml_entry_tp_revision_v1 artifact was fit on rows up to 2026-09-30, so this window can only be read by a refit (holdout_lock
    refuses a window that overlaps training). Module globals only; every other subcommand keeps the October defaults."""
    global FWD_START, FWD_END, DEV_END, TP_FOLDS, EXTEND_ONLY, FWD_FROM_DEV_CACHE
    FWD_START, FWD_END = YEAR_WINDOW
    DEV_END = E.HOLDOUT_START
    TP_FOLDS = [f for f in TP_FOLDS if f <= DEV_END]
    EXTEND_ONLY = FWD_FROM_DEV_CACHE = True
    assert FWD_END <= E.END and TP_FOLDS[-1] == DEV_END == FWD_START


def run_extend_only_year(args) -> int:
    configure_extend_only_year()
    return run(args)


def run_structure_sl_year(args) -> int:
    """U4 (RQ-20261202-d6b1-01): the sealed year, with the SL-only structure stop scored against the fixed SL on the same trades."""
    global STRUCT_SL
    STRUCT_SL = "pivot=5"
    return run_extend_only_year(args)


def run(args) -> int:
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    dev_p = out / "dev.json"
    if dev_p.exists():
        dev = json.loads(dev_p.read_text())
    else:
        dev = dev_stage(cache)
        dev_p.write_text(json.dumps(dev, indent=1, default=str) + "\n")
    print(json.dumps({k: dev[k] for k in ("dev_by_margin", "margin_star", "best_static_level")}), flush=True)
    if args.dev_only:
        return 0
    claim = claim_read(out, args.unit or UNIT, getattr(args, "reader", None) or "research-script-run")
    (out / "holdout_claim.json").write_text(json.dumps(claim, indent=1) + "\n")
    h = forward_stage(cache, out, dev)
    v, why = verdict(h, claim["bar"])
    if STRUCT_SL:
        v, why = h["structure_sl"]["verdict"], h["structure_sl"]["why"]
    summary = {"schema": SCHEMA, "unit": args.unit or UNIT, "verdict": v, "why": why, "git_sha": E._git_sha(),
               "variants_read_on_window": claim["variants_on_window"], "n_tries": claim["n_tries"],
               "holdout_bar": claim["bar"], "config": {k: globals()[k] for k in (
                   "GRID", "BASE_TP", "CHECKINS", "MIN_GAP_ATR", "VENUE_CAP_PCT", "MARGINS", "TRAIN_FRAC", "TRAIN_MAX_ROWS",
                   "FWD_START", "FWD_END", "TP_FOLDS", "N_FLOOR", "SYMBOL_FLOOR", "MOVED_FLOOR", "RANDOM_DRAWS", "SEED",
                   "TP_LGB", "TP_FEATURES")}, "dev": dev, "heldout": h, "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    vj = {"verdict": v, "read_state": "measured", "n": h["n"],
          "population": (f"ml_entry trades of the served ENTRY model (tau {dev['tau']}) on the 60-perp universe, forward "
                         f"{FWD_START}..{FWD_END} (Binance Vision daily 1h; ties from 1m), SL 2 ATR / TP 3 ATR / 24h, net of "
                         f"fee {E.FEE_BPS} + slip 3.0 bps + funding 1 bps/8h; moving-TP policy margin {dev['margin_star']}"),
          "measurement": {k: h[k] for k in h if k != "calibration_reported"}, "note": why}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "why": why}), flush=True)
    return 0


# ------------------------------------------------------------------------------------------------ self-test
def _self_test() -> None:
    from src.runtime.tp_venue_cap import TP_VENUE_CAP_PCT
    assert VENUE_CAP_PCT == TP_VENUE_CAP_PCT
    o = np.full(H, 100.0)
    hh, ll, cc = o + 1, o - 1, o.copy()
    # fixed TP parity with bracket_outcome on random paths, ties SL-first, gaps at the open
    rng = np.random.default_rng(1)
    for _ in range(300):
        side = int(rng.choice([1, -1]))
        steps = rng.normal(0, 1.2, H).cumsum() + 100
        Ob = steps + rng.normal(0, .3, H)
        C = steps
        Hh = np.maximum(Ob, C) + rng.random(H) * 1.5
        L = np.minimum(Ob, C) - rng.random(H) * 1.5
        px, j, r = E.bracket_outcome(Ob[None], Hh[None], L[None], C[None], np.array([Ob[0]]), np.array([1.0]), side)
        px2, j2, r2, _ = walk(Ob, Hh, L, C, Ob[0], 1.0, side, None)
        assert (abs(px[0] - px2) < 1e-12) and j[0] == j2 and r[0] == r2, (px, px2, j, j2, r, r2)
    # a move at a check-in binds from the next bar: TP 3 ATR -> 1 ATR at bar 4 then bar 5 high 101.5 fills at 101
    hh2 = hh.copy()
    hh2[4] = 101.5
    px, j, r, mv = walk(o, hh2, ll, cc, 100.0, 1.0, 1, lambda jc, q: 0 if jc == 4 else None)
    assert (px, j, r) == (101.0, 5, 2) and mv == [(4, GRID.index(3.0), 0)], (px, j, r, mv)
    # without the move the same path times out
    px, j, r, mv = walk(o, hh2, ll, cc, 100.0, 1.0, 1, None)
    assert r == 0 and j == H
    # tie callback decides a same-bar double touch
    hh3, ll3 = hh.copy(), ll.copy()
    hh3[2], ll3[2] = 104, 97
    assert walk(o, hh3, ll3, cc, 100.0, 1.0, 1, None, lambda j, sl, tp: "tp")[2] == 2
    assert walk(o, hh3, ll3, cc, 100.0, 1.0, 1, None, lambda j, sl, tp: "sl")[2] == 1
    # expected net R: all mass on "reach >= 4 (3.0 ATR), no stop" -> level 3.0 pays 1.5R - cost, level 4.0 pays the class mean
    G = len(GRID) + 1
    p = np.zeros(N_CLASS)
    p[5] = 1.0
    means = np.zeros(N_CLASS)
    means[5] = 0.7
    ev = expected_net_r(p, means, np.zeros(len(GRID)))
    assert abs(ev[GRID.index(3.0)] - 1.5) < 1e-12 and abs(ev[GRID.index(4.0)] - 0.7) < 1e-12, ev
    assert abs(ev[0] - 0.5) < 1e-12
    # valid levels: never through price, >= MIN_GAP_ATR beyond the close
    ok = valid_levels(1, 100.0, 1.0, 102.3)
    assert not ok[GRID.index(2.5)] and ok[GRID.index(3.0)] and not ok[GRID.index(2.0)], ok
    ok = valid_levels(-1, 100.0, 1.0, 99.0)
    assert ok[GRID.index(1.5)] and not ok[GRID.index(1.0)]
    assert G == 9 and N_CLASS == 18
    # shared 1m tie resolver contract: first minute decides; a minute touching both, or partial coverage, is None
    mins = [{"time": 60 * k, "high": 100.5, "low": 99.5} for k in range(60)]
    mins[7] = {"time": 420, "high": 103.5, "low": 99.0}
    assert resolve_same_bar({"time": 0}, 3600, mins, True, 103.0, 98.0) == "target_first"
    mins[3] = {"time": 180, "high": 100.0, "low": 97.0}
    assert resolve_same_bar({"time": 0}, 3600, mins, True, 103.0, 98.0) == "invalidation_first"
    assert resolve_same_bar({"time": 0}, 3600, mins[:30], True, 103.0, 98.0) is None
    mins[3] = {"time": 180, "high": 104.0, "low": 97.0}
    assert resolve_same_bar({"time": 0}, 3600, mins, True, 103.0, 98.0) is None
    # exit-now (D8): CLOSE at a check-in exits at that bar's close, reason 3
    px, j, r, mv = walk(o, hh, ll, cc + 0.4, 100.0, 1.0, 1, lambda jc, q: CLOSE if jc == 8 else None)
    assert (px, j, r) == (100.4, 8, 3) and mv == [(8, GRID.index(3.0), CLOSE)], (px, j, r, mv)
    cv = close_value_r(1, 100.0, 1.0, 102.0)                   # +1 R open (2 ATR SL), minus a small positive cost
    assert 0.9 < cv < 1.0 and close_value_r(-1, 100.0, 1.0, 102.0) < -1.0, cv
    # Pointer v0 (D6): check-in 0 rows sit on the decision bar, see no path, and label the same first passage
    nb = 3 * H + 10
    tsx = pd.date_range("2024-01-01", periods=nb, freq="h", tz="UTC")
    px0 = 100.0 + np.arange(nb) * 0.05
    dfx = pd.DataFrame({"ts": tsx, "open": px0, "high": px0 + 0.5, "low": px0 - 0.5, "close": px0})
    panx = pd.DataFrame({k: np.zeros(nb) for k in E.FEATURES})
    panx["atr"], panx["ret_4"], panx["ret_24"] = 1.0, 0.0, 0.0
    r0 = checkin_rows("X", dfx, panx, np.array([5]), np.array([1.0]), np.array([1]), True, [0])
    assert len(r0) == 1 and r0.bars_held.iloc[0] == 0 and r0.mfe_r.iloc[0] == 0 and r0.mae_r.iloc[0] == 0
    assert abs(r0.open_r.iloc[0] - (px0[5] - px0[6]) / (E.SL_ATR * 1.0)) < 1e-12        # close(i) vs entry open(i+1)
    r4 = checkin_rows("X", dfx, panx, np.array([5]), np.array([1.0]), np.array([1]), True, [4])
    assert int(r4.y.iloc[0]) <= int(r0.y.iloc[0])                                       # a later check-in reaches less
    # the chooser keeps 3 ATR unless another valid level beats it by more than the margin
    p = np.zeros(N_CLASS)
    p[5] = 1.0
    assert pv0_choose(p, np.zeros(N_CLASS), 1, 100.0, 1.0, 100.0, 0.0) == GRID.index(3.0)
    p = np.zeros(N_CLASS)
    p[8] = 1.0                                                                          # reach all 8 levels, no stop
    assert pv0_choose(p, np.zeros(N_CLASS), 1, 100.0, 1.0, 100.0, 0.0) == len(GRID) - 1
    assert pv0_choose(p, np.zeros(N_CLASS), 1, 100.0, 1.0, 100.0, 10.0) == GRID.index(3.0)
    # holdout ledger (HOLDOUT-DEFLATED-REUSE): the 1st read is exactly the original rule, the N-th is deflated; claims go to a copy
    import tempfile

    import holdout_lock as HL
    hv = {"n": 1000, "n_symbols": 20, "n_trades_moved": 100, "mean_delta_per_trade": 0.01,
          "bootstrap_ci95_delta_by_trade_reported": [-0.0096, 0.0296]}       # se = 0.01
    assert verdict(hv, HL.bar_for(1))[0] == "pass"
    assert verdict(hv, HL.bar_for(12))[0] == "fail"                           # 0.01 < 1.66 x 0.01
    assert verdict({**hv, "mean_delta_per_trade": -0.001}, HL.bar_for(1))[0] == "fail"
    assert verdict({**hv, "n": 10}, HL.bar_for(1))[0] == "indeterminate"
    with tempfile.TemporaryDirectory() as td:
        before = HL.LEDGER.read_text() if HL.LEDGER.exists() else None
        c1 = claim_read(Path(td), "RQ-SELFTEST", "self-test")
        c2 = claim_read(Path(td), "RQ-SELFTEST", "self-test")
        assert c2["n_tries"] == c1["n_tries"] + 1 and c1["family"] == "TPREV"
        assert (HL.LEDGER.read_text() if HL.LEDGER.exists() else None) == before   # the repo ledger is never written
    # run-extend-only-year (383f-02 amended 2026-11-15): the refit window is claimable (no overlap with the refit's training)
    g0 = (FWD_START, FWD_END, DEV_END, list(TP_FOLDS), EXTEND_ONLY, FWD_FROM_DEV_CACHE)
    configure_extend_only_year()
    try:
        assert (FWD_START, FWD_END, DEV_END) == ("2025-10-01", "2026-09-30", "2025-10-01") and EXTEND_ONLY and FWD_FROM_DEV_CACHE
        assert TP_FOLDS[-1] == "2025-10-01" and all(f <= DEV_END for f in TP_FOLDS)
        HL.check_window_disjoint(str((pd.Timestamp(FWD_START) - pd.Timedelta(days=1)).date()), FWD_START)
        try:
            HL.check_window_disjoint("2026-09-30", "2025-10-01")    # the served v1 artifact's training end: refused
            raise AssertionError("an overlapping window must be refused")
        except HL.WindowOverlapsTraining:
            pass
    finally:
        globals().update(dict(zip(("FWD_START", "FWD_END", "DEV_END", "TP_FOLDS", "EXTEND_ONLY", "FWD_FROM_DEV_CACHE"), g0)))
    print("self-test ok")


def export(args) -> int:
    """Refit the FINAL TP model exactly as ``forward_stage`` did (dev cache only: no forward bar is read), assert it
    reproduces the run's final fit (row count, class counts, class means), and write the served artifact that
    ``src/units/strategies/ml_entry.py`` loads. The margin is the dev-chosen one from the same summary."""
    cache = Path(args.cache)
    s = json.loads(Path(args.summary).read_text())
    syms = E.universe()
    tab = E.build_table(cache, syms)
    bars = load_bars(cache, syms)
    panel = feature_panel(bars)
    cut = pd.Timestamp(DEV_END, tz="UTC") - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
    tm = fit_tp_model(training_rows(tab, bars, panel, cut, SEED))
    ff = s["heldout"]["final_fit"]
    assert tm["n_train"] == ff["n_train"] and tm["class_counts"] == ff["class_counts"], (tm["n_train"], ff["n_train"])
    got = [round(float(x), 4) for x in tm["class_mean_net_r"]]
    assert got == ff["class_mean_net_r"], (got, ff["class_mean_net_r"])
    art = {"model_id": "ml-entry-tp-revision-v1", "schema": "ml_entry_tp_revision_model/1", "unit": UNIT,
           "evidence": [f"research/results/{UNIT}/local-20261101T1030Z.jsonl"],
           "features": TP_FEATURES, "classes": [int(c) for c in tm["classes"]],
           "class_mean_net_r": [float(x) for x in tm["class_mean_net_r"]], "grid_atr": GRID, "base_tp_atr": BASE_TP,
           "checkins_bars_held": CHECKINS, "min_gap_atr": MIN_GAP_ATR, "margin_r": float(s["dev"]["margin_star"]),
           "sl_atr": E.SL_ATR, "horizon_h": H, "fee_bps": E.FEE_BPS, "n_train": tm["n_train"],
           "train_end_exclusive": str(cut), "lgb_params": TP_LGB, "git_sha": E._git_sha(),
           "booster_txt": tm["model"].booster_.model_to_string()}
    out = Path(args.artifact)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(art) + "\n")
    print(json.dumps({"artifact": str(out), "bytes": out.stat().st_size, "n_train": tm["n_train"]}), flush=True)
    return 0


def entry_forward(args) -> int:
    """RQ-20261101-383f-03: the frozen served ENTRY model on the October 2026 forward window, labels exactly as
    c692-01 (ties SL-first); 1m-tie variant, baselines and splits reported. Monitoring only (operator 2026-11-01)."""
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    art = json.loads(SERVED.read_text())
    syms = E.universe()
    fwd = out / "fwd_klines"
    if not fwd.exists() or len(list(fwd.glob("*.pkl"))) < len(syms):
        rep = forward_cache(cache, fwd, syms)
        for sym in syms:
            if not rep[sym].get("oct_days"):
                (fwd / f"{sym}.pkl").write_bytes((cache / f"{sym}.pkl").read_bytes())
    tab = E.build_table(fwd, syms)
    lo = pd.Timestamp(FWD_START, tz="UTC")
    hi = pd.Timestamp(FWD_END, tz="UTC") + pd.Timedelta(days=1)
    test = tab[(tab.ts >= lo) & (tab.ts < hi)]
    trades = served_trades(tab, FWD_START, str(hi.date()), art)
    trades = trades[trades.ts >= lo].reset_index(drop=True)
    m = E.summarize(trades)
    n, mean, ns = m["n"], m["mean_net_r"], m.get("n_symbols", 0)
    if n < N_FLOOR or ns < SYMBOL_FLOOR:
        v, why = "indeterminate", f"forward n={n} (floor {N_FLOOR}) / symbols={ns} (floor {SYMBOL_FLOOR})"
    elif mean >= 0:
        v, why = "pass", f"forward mean net R per decision {mean:+.4f} >= 0 at n={n}, {ns} symbols"
    else:
        v, why = "fail", f"forward mean net R per decision {mean:+.4f} < 0 at n={n}, {ns} symbols"
    bars = load_bars(fwd, syms)
    om = OneMinute(out / "klines_1m")

    def tie_maker(t, s):
        df = bars[t.symbol]

        def tie(j, sl, tp):
            return om.resolve(t.symbol, pd.Timestamp(df["ts"].iloc[int(t.i) + j]), s, sl, tp)
        return tie
    m1 = np.array([x[0] for x in Scorer(trades, bars, {}, np.zeros(N_CLASS), tie_maker).fixed(BASE_TP)])
    al = E.sequential_baseline(test, lambda r: "long")
    n_free = len(al)
    p_take = min(1.0, n / max(1, n_free))
    p_long = float((trades.side == "long").mean()) if n else 0.5
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(RANDOM_DRAWS):
        rd = E.sequential_baseline(test, lambda r: (("long" if r.random() < p_long else "short")
                                                    if r.random() < p_take else None), rng)
        draws.append(float(rd.net_r.mean()) if len(rd) else 0.0)
    meas = {"forward_mean_net_r_per_decision": mean, "n": n, "n_symbols": ns, "tau": art["tau"],
            "model_detail": {k: m.get(k) for k in ("mean_gross_r", "mean_cost_r", "by_side", "exit_reason_counts",
                                                   "ex_max_symbol", "by_month",
                                                   "bootstrap_ci95_mean_net_r_reported_not_gating")},
            "ties_from_1m_reported": {"mean_net_r": float(m1.mean()), "n": len(m1), **om.counts,
                                      "resolver": TIE_RESOLVER},
            "baseline_always_long": {"n": len(al), "mean_net_r": float(al.net_r.mean()) if len(al) else None},
            "baseline_random_matched": {"draws": RANDOM_DRAWS, "p_take": p_take, "p_long": p_long,
                                        "mean_of_means": float(np.mean(draws)), "p95": float(np.percentile(draws, 95)),
                                        "model_percentile": float(np.mean([d < mean for d in draws]))},
            "per_symbol": {k: {"n": len(g), "mean_net_r": round(float(g.net_r.mean()), 4)}
                           for k, g in trades.groupby("symbol")},
            "window": [str(trades.ts.min()), str(trades.ts.max())], "git_sha": E._git_sha(),
            "elapsed_s": round(time.time() - t0)}
    vj = {"verdict": v, "read_state": "measured", "n": n, "measurement": meas, "note": why,
          "population": (f"served ENTRY model ml_decision_entry_v1 (tau {art['tau']}) decisions {FWD_START}..{FWD_END} on the "
                         f"60-perp universe (Binance Vision daily 1h), SL 2 / TP 3 ATR14 / 24h, one position per symbol, ties "
                         f"SL-first, net of fee {E.FEE_BPS} + slip 3.0 bps + funding 1 bps/8h")}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": v, "why": why, "ties_1m_mean": meas["ties_from_1m_reported"]["mean_net_r"]}), flush=True)
    return 0


def _write_trades_jsonl(path: Path, trades: pd.DataFrame, scored: list, v: np.ndarray, leg: str, arm: str) -> None:
    """Per-trade Stage-0 rows: ``net_r`` (net of the full cost stack this harness applies) plus enough identity to
    audit each row. Refuses to write if the rows would not reproduce ``v`` exactly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    reason = {0: "time", 1: "sl", 2: "tp"}
    rows = []
    for k, (net, rsn, moves) in zip(trades.index, scored):
        t = trades.loc[k]
        rows.append({"leg": leg, "arm": arm, "symbol": str(t.symbol), "side": str(t.side),
                     "decision_ts": str(t.ts), "net_r": float(net), "exit_reason": reason.get(int(rsn), str(rsn)),
                     "n_tp_moves": len(moves)})
    tot = sum(r["net_r"] for r in rows)
    if len(rows) != len(v) or abs(tot - float(v.sum())) > 1e-9:
        raise RuntimeError(f"per-trade rows do not reproduce the summary: n {len(rows)} vs {len(v)}, sum {tot} vs {v.sum()}")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"[trades-jsonl] {len(rows)} rows -> {path} (sum net_r {tot:.6f})", flush=True)


def evidence_extend_only(args) -> int:
    """The faithful re-measure for comms/strategy_evidence/ml_entry.json once the leg declares the extend-only TP
    revision: the record's own population (the served ENTRY model's held-out trades 2025-10-01..2026-09-30 on the
    bybit_2 symbols, c692-06) under the fixed 3 ATR TP, the two-way and the EXTEND-ONLY policy (margin from the dev
    stage). The TP model is the TP walk-forward fold for that window (trained < 2025-10-01 minus purge + embargo), so its
    predictions are out of sample; the margin was chosen on dev OOS trades that INCLUDE this window (stated)."""
    cache, out = Path(args.cache), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    dev = json.loads(Path(args.dev_json).read_text())
    art = json.loads(SERVED.read_text())
    syms = E.universe()
    # RQ-20261103-5e04-01 runs 41730977727 / 41735818537: producer_failed (FileNotFoundError on
    # /tmp/ml_decision_klines/<SYM>.pkl) because this subcommand assumed a warm cache on a fresh runner.
    # E.fetch is idempotent (a cached symbol is read, not re-downloaded), as dev_stage() already calls it.
    E.fetch(cache, syms)
    tab = E.build_table(cache, syms)
    bars = load_bars(cache, syms)
    panel = feature_panel(bars)
    a = pd.Timestamp(E.HOLDOUT_START, tz="UTC")
    cut = a - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
    tm = fit_tp_model(training_rows(tab, bars, panel, cut, SEED))
    traded = E.traded_symbols()
    trades = served_trades(tab, E.HOLDOUT_START, DEV_END, art)
    trades = trades[trades.symbol.isin(traded)].reset_index(drop=True)
    rows = trade_checkins(trades, bars, panel)
    probs = probs_by_trade(rows, predict_probs(tm, rows))
    sc = Scorer(trades, bars, probs, tm["class_mean_net_r"])
    m = float(dev["margin_star"])
    base = np.array([x[0] for x in sc.fixed(BASE_TP)])
    res = {"population": f"served ENTRY trades {E.HOLDOUT_START}..{DEV_END} on {traded}", "n": len(base),
           "margin_r": m, "tp_fold_train_end_exclusive": str(cut), "n_train": tm["n_train"],
           "fixed_3atr": {"mean_net_r": float(base.mean()), "sum_net_r": float(base.sum())}}
    for name, eo in (("two_way", False), ("extend_only", True)):
        pol = sc.policy(m, extend_only=eo)
        v = np.array([x[0] for x in pol])
        mv = [x for x in pol if x[2]]
        res[name] = {"mean_net_r": float(v.mean()), "sum_net_r": float(v.sum()), "mean_delta": float((v - base).mean()),
                     "n_trades_moved": len(mv), "n_pull_in": sum(1 for x in pol for _, q0, q1 in x[2] if q1 < q0),
                     "exit_reasons": {str(r): int(sum(1 for x in pol if x[1] == r)) for r in (0, 1, 2)},
                     "per_symbol": {s: round(float(v[(trades.symbol == s).to_numpy()].mean()), 4)
                                    for s in traded if (trades.symbol == s).any()}}
    if getattr(args, "structure_sl", ""):
        # RQ-20261103-5e04-01 arm F: the LIVE ml_entry exit (operator option B): SL-only structure stop + the
        # extend-only ml_first_passage TP, same trades, same TP model, same margin, same cost stack.
        scf = Scorer(trades, bars, probs, tm["class_mean_net_r"], structure_sl=args.structure_sl)
        polf = scf.policy(m, extend_only=True)
        vf = np.array([x[0] for x in polf])
        res["structure_sl"] = args.structure_sl
        res["extend_only_structure_sl"] = {
            "mean_net_r": float(vf.mean()), "sum_net_r": float(vf.sum()),
            "mean_delta_vs_extend_only": float((vf - np.array([x[0] for x in sc.policy(m, extend_only=True)])).mean()),
            "exit_reasons": {str(r): int(sum(1 for x in polf if x[1] == r)) for r in (0, 1, 2)},
            "per_symbol": {s: round(float(vf[(trades.symbol == s).to_numpy()].mean()), 4)
                           for s in traded if (trades.symbol == s).any()},
            "rule": "RULE-RQ20261103-5E04-01-ML-SLONLY: PASS if mean_net_r >= 0 (parent RULE-RQ20261101-c692-06-TRADED-SUBSET)",
            "verdict": "pass" if vf.mean() >= 0 else "fail"}
        if getattr(args, "trades_jsonl", ""):
            # PERF-F1-DEMOTION-SIGNAL (2026-11-12): one row per arm-F trade (the LIVE exit), so
            # mandate_resolver.stage0_block_p10 / r4_demotion_gate.py and live_vs_backtest.py can bootstrap the
            # leg's own per-trade net R. Same trades, same order, same numbers as the summary above (the row
            # count and sum are asserted against it); exit_reason: 0 time, 1 sl, 2 tp (walk()).
            _write_trades_jsonl(Path(args.trades_jsonl), trades, polf, vf, "ml_entry",
                                "RQ-20261103-5e04-01 arm F (SL-only structure pivot=5 + extend-only ml_first_passage TP + 24h)")
        # RQ-20261103-5e04-01 grading: the runner pipeline reads <out>/verdict.json (run 41783308121 measured
        # arm F but wrote no verdict.json -> producer_failed). The registered INDETERMINATE clause: arm A
        # (extend_only, the pre-override exit) must reproduce the committed record within 0.005 R/decision.
        rec_path = REPO / "comms" / "strategy_evidence" / "ml_entry.json"
        try:
            rec_exp = float(json.loads(rec_path.read_text())["expectancy_r_oos"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # An unreadable/malformed record is "could not check" -> verdict INDETERMINATE below, never a pass.
            print(f"[5e04-01] committed record {rec_path} unreadable ({type(exc).__name__}: {exc}); "
                  f"INDETERMINATE clause applies", file=sys.stderr)
            rec_exp = None
        a_mean = res["extend_only"]["mean_net_r"]
        repro_ok = rec_exp is not None and abs(a_mean - rec_exp) <= 0.005
        n_f = int(len(vf))
        verdict = ("indeterminate" if (n_f < 100 or not repro_ok)
                   else ("pass" if vf.mean() >= 0 else "fail"))
        vj = {"verdict": verdict, "read_state": "measured", "n": n_f,
              "population": res["population"] + "; net of the full cost stack this harness applies",
              "rule_id": "RULE-RQ20261103-5E04-01-ML-SLONLY",
              "rule": "PASS IF arm F held-out mean net R/decision >= 0 (parent RULE-RQ20261101-c692-06-TRADED-SUBSET); "
                      "INDETERMINATE if n < 100 or arm A does not reproduce the committed record within 0.005 R",
              "measurement": {"arm_F_mean_net_r": float(vf.mean()), "arm_F_sum_net_r": float(vf.sum()),
                              "arm_A_extend_only_mean_net_r": a_mean,
                              "arm_A_record_expectancy_r_oos": rec_exp, "arm_A_reproduces": repro_ok,
                              "fixed_3atr_mean_net_r": res["fixed_3atr"]["mean_net_r"],
                              **{k: v for k, v in res["extend_only_structure_sl"].items()
                                 if k not in ("rule", "verdict")}}}
        (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    res["elapsed_s"] = round(time.time() - t0)
    res["git_sha"] = E._git_sha()
    (out / "evidence_extend_only.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(json.dumps({k: res[k] for k in ("n", "fixed_3atr", "two_way", "extend_only")}, default=str)[:1500], flush=True)
    return 0


# ------------------------------------------------------------------------------------------------ Pointer v0 (D6)
# Unit RQ-20261114-82fd-01 (lane ML-PRIMARY). Rule RULE-RQ20261114-82fd-01-POINTER-V0, registered in the unit BEFORE the run.
# D6 = the bracket at entry. Pointer v0 = the TP-revision recipe extended with check-in 0, scored ONCE at the decision bar to
# choose a STATIC entry-time TP level from GRID (no in-trade move), vs the fixed 3 ATR TP ml_entry trades today, on the same
# trades and SL, net of the full cost stack (ml_decision_entry._cost_r: fee 11 bps + slippage + funding).
PV0_CHECKINS = [0] + CHECKINS                       # the training rows: the 1b recipe plus the decision bar
PV0_MARGIN_SELECT = ("2022-01-01", "2024-10-01")    # m* is chosen on these trades only (before both read windows)
PV0_WINDOWS = {"prior_year": ("2024-10-01", "2025-10-01"), "record_year": ("2025-10-01", "2026-10-01")}
PV0_NI_MARGIN = -0.02                               # non-inferiority: CI95 lower bound of the delta >= -0.02 R/trade
PV0_MAX_CI_WIDTH = 0.08                             # declared power: a CI95 wider than this is INDETERMINATE (underpowered)
PV0_N_FLOOR, PV0_SYMBOL_FLOOR, PV0_MOVED_FLOOR = 300, 10, 30
PV0_RANDOM_DRAWS = 100                              # matched-random-level control draws (intervention_controls contract)
REAL_MONEY_5 = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "ADAUSDT", "SOLUSDT"]   # config/strategies.yaml ml_entry crypto set; reported only, the pooled population is graded


def pv0_choose(p0: np.ndarray, means: np.ndarray, side: int, entry: float, atr: float, close: float, margin: float) -> int:
    """Grid index of the entry-time TP: the valid level with the highest expected net R, if it beats 3 ATR by > margin."""
    q0 = GRID.index(BASE_TP)
    ev = expected_net_r(p0, means, level_cost(entry, atr, side))
    ok = valid_levels(side, entry, atr, close)
    cand = np.where(ok, ev, -np.inf)
    best = int(np.argmax(cand))
    if np.isfinite(cand[best]) and best != q0 and cand[best] - ev[q0] > margin:
        return best
    return q0


def pv0_score(trades: pd.DataFrame, bars: dict, levels: dict) -> np.ndarray:
    """Net R of each trade held to a STATIC bracket at its chosen level (walk_static; same SL, same cost stack)."""
    out = np.empty(len(trades))
    t_ns = {s: df["ts"].to_numpy().astype("datetime64[ns]").astype("int64") for s, df in bars.items()}
    for n, (k, t) in enumerate(trades.iterrows()):
        df = bars[t.symbol]
        Ob, Hh, L, C = (x[0] for x in windows(df, np.array([t.i])))
        s = 1 if t.side == "long" else -1
        px, j, _r, _ = walk_static(Ob, Hh, L, C, Ob[0], t.atr, s, GRID[levels[k]], None)
        g, c = trade_net(Ob[0], px, j, t.atr, t_ns[t.symbol], int(t.i))
        out[n] = s * g - c
    return out


def pv0_window(name: str, sub: pd.DataFrame, pol: np.ndarray, base: np.ndarray, moved: np.ndarray, rnd: list,
               static: np.ndarray, rng) -> dict:
    from intervention_controls import boot_ci_by_group
    d = pol - base
    days = pd.to_datetime(sub.ts, utc=True).dt.floor("D").to_numpy()
    _m, lo, hi = boot_ci_by_group(d, days, rng, draws=5000)          # day-clustered (concurrent decisions share a day)
    _m2, plo, phi = boot_ci_by_group(pol, days, rng, draws=5000)
    rm5 = sub.symbol.isin(REAL_MONEY_5).to_numpy()
    rec = {"window": name, "n": int(len(d)), "n_symbols": int(sub.symbol.nunique()), "n_moved": int(moved.sum()),
           "baseline_mean_net_r": float(base.mean()), "policy_mean_net_r": float(pol.mean()),
           "policy_ci95_day_clustered": [plo, phi], "mean_delta": float(d.mean()), "delta_ci95_day_clustered": [lo, hi],
           "mean_delta_moved": float(d[moved].mean()) if moved.any() else None,
           "control_matched_random": {"draws": len(rnd), "mean_delta_p50": float(np.median([(r - base).mean() for r in rnd])),
                                      "policy_delta_pctile_vs_random": float(np.mean([(r - base).mean() < d.mean() for r in rnd]))},
           "control_best_static_delta": float((static - base).mean()),
           "real_money_5_reported": {"n": int(rm5.sum()), "baseline": float(base[rm5].mean()) if rm5.any() else None,
                                     "policy": float(pol[rm5].mean()) if rm5.any() else None}}
    if len(d) < PV0_N_FLOOR or rec["n_symbols"] < PV0_SYMBOL_FLOOR or rec["n_moved"] < PV0_MOVED_FLOOR:
        rec["clause"], rec["why"] = "indeterminate", "below a floor (n / symbols / moved)"
    elif pol.mean() < 0 or hi < 0:
        rec["clause"], rec["why"] = "fail", "policy loses net of cost, or the delta CI95 is wholly below 0"
    elif d.mean() >= 0 and lo >= PV0_NI_MARGIN and (hi - lo) <= PV0_MAX_CI_WIDTH:
        rec["clause"], rec["why"] = "pass", "policy >= 0 net, delta >= 0, CI95 lower >= -0.02, CI width within power"
    elif d.mean() < 0 and lo < PV0_NI_MARGIN:
        rec["clause"], rec["why"] = "fail", "delta < 0 and non-inferiority not shown"
    else:
        rec["clause"], rec["why"] = "indeterminate", "between the pass bar and the fail floor, or underpowered"
    return rec


def pointer_v0(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        cache = Path(args.cache)
        art = json.loads(SERVED.read_text())
        syms = E.universe()
        E.fetch(cache, syms)
        tab = E.build_table(cache, syms)
        bars = load_bars(cache, syms)
        panel = feature_panel(bars)
        tau = float(art["tau"])
        trades = pd.concat([entry_trades_wf(tab, tau), served_trades(tab, E.HOLDOUT_START, DEV_END, art)],
                           ignore_index=True)
        sc0 = Scorer(trades, bars, {}, np.zeros(N_CLASS))
        base_all = np.array([x[0] for x in sc0.fixed(BASE_TP)])
        assert np.abs(base_all - trades.net_r.to_numpy()).max() < 1e-9      # walker parity with the label
        rows0 = trade_checkins(trades, bars, panel, [0])
        print(f"pointer-v0 trades={len(trades)} bar0 rows={len(rows0)} t={time.time()-t0:.0f}s", flush=True)
        probs0, folds = {}, []
        bounds = [pd.Timestamp(x, tz="UTC") for x in TP_FOLDS]
        for a, b in itertools.pairwise(bounds):
            cut = a - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
            tm = fit_tp_model(training_rows(tab, bars, panel, cut, SEED, PV0_CHECKINS))
            tts = pd.to_datetime(trades.loc[rows0.k, "ts"].to_numpy(), utc=True)
            sel = rows0[(tts >= a) & (tts < b)]
            if len(sel):
                for k, p in zip(sel.k.to_numpy(), predict_probs(tm, sel)):
                    probs0[int(k)] = (p, tm["class_mean_net_r"])
            folds.append({"test_start": str(a.date()), "n_train": tm["n_train"], "n_bar0": int(len(sel))})
            print(json.dumps(folds[-1]), f"t={time.time()-t0:.0f}s", flush=True)
        closes = {s: df["close"].to_numpy(float) for s, df in bars.items()}
        entries = {k: float(windows(bars[t.symbol], np.array([t.i]))[0][0, 0]) for k, t in trades.iterrows()}

        def levels_at(m):
            lv = {}
            for k, t in trades.iterrows():
                if k not in probs0:
                    continue
                s = 1 if t.side == "long" else -1
                p, means = probs0[k]
                lv[k] = pv0_choose(p, means, s, entries[k], t.atr, closes[t.symbol][int(t.i)], m)
            return lv

        ts = pd.to_datetime(trades.ts, utc=True)
        q0 = GRID.index(BASE_TP)
        sel_mask = (ts >= pd.Timestamp(PV0_MARGIN_SELECT[0], tz="UTC")) & (ts < pd.Timestamp(PV0_MARGIN_SELECT[1], tz="UTC"))
        by_margin, lv_by_m = {}, {}
        for m in MARGINS:
            lv_by_m[m] = levels_at(m)
            ks = [k for k in trades.index[sel_mask.to_numpy()] if k in lv_by_m[m]]
            pol = pv0_score(trades.loc[ks], bars, lv_by_m[m])
            d_sel = pol - base_all[ks]
            fin = np.isfinite(d_sel)            # a walk into an archive hole (NaN bars) is dropped from BOTH arms, counted
            by_margin[str(m)] = {"n": int(fin.sum()), "n_dropped_nonfinite": int((~fin).sum()),
                                 "mean_delta": float(d_sel[fin].mean()) if fin.any() else None,
                                 "n_moved": int(sum(lv_by_m[m][k] != q0 for k, f in zip(ks, fin) if f))}
            print("margin", m, by_margin[str(m)], f"t={time.time()-t0:.0f}s", flush=True)
        # 82fd-01 defect (2026-11-15): NaN means made max() ill-defined and it returned m=0.0. Only finite means compete.
        finite_m = [m for m in MARGINS if by_margin[str(m)]["mean_delta"] is not None]
        m_star = max(finite_m, key=lambda m: (by_margin[str(m)]["mean_delta"], m))
        lv = lv_by_m[m_star]
        ks_sel = list(trades.index[sel_mask.to_numpy()])
        st = {}
        for q in range(len(GRID)):
            v = pv0_score(trades.loc[ks_sel], bars, {k: q for k in ks_sel})
            st[q] = float(np.nanmean(v)) if np.isfinite(v).any() else float("-inf")
        q_static = max(st, key=lambda q: (st[q], -abs(GRID[q] - BASE_TP)))     # chosen outside both read windows
        rng = np.random.default_rng(SEED)
        wins = {}
        for name, (lo_s, hi_s) in PV0_WINDOWS.items():
            wm = ((ts >= pd.Timestamp(lo_s, tz="UTC")) & (ts < pd.Timestamp(hi_s, tz="UTC"))).to_numpy()
            ks = [k for k in trades.index[wm] if k in lv]
            sub = trades.loc[ks]
            pol = pv0_score(sub, bars, lv)
            moved = np.array([lv[k] != q0 for k in ks])
            rate = moved.mean() if len(moved) else 0.0
            others = [q for q in range(len(GRID)) if q != q0]
            rnd = [pv0_score(sub, bars, {k: (int(rng.choice(others)) if rng.random() < rate else q0) for k in ks})
                   for _ in range(PV0_RANDOM_DRAWS)]
            static = pv0_score(sub, bars, {k: q_static for k in ks})
            fin = np.isfinite(pol) & np.isfinite(base_all[ks]) & np.isfinite(static)
            for r_ in rnd:
                fin &= np.isfinite(r_)
            sub, pol, moved, static = sub[fin], pol[fin], moved[fin], static[fin]
            rnd = [r_[fin] for r_ in rnd]
            wins[name] = pv0_window(name, sub, pol, base_all[ks][fin], moved, rnd, static, rng)
            wins[name]["n_dropped_nonfinite"] = int((~fin).sum())
            wins[name]["level_mix"] = {str(GRID[q]): int(sum(lv[k] == q for k in ks)) for q in range(len(GRID))}
            print(json.dumps({k: v for k, v in wins[name].items() if k != "level_mix"}, default=str), flush=True)
        clauses = [w["clause"] for w in wins.values()]
        verdict_ = "fail" if "fail" in clauses else ("pass" if all(c == "pass" for c in clauses) else "indeterminate")
        n = sum(w["n"] for w in wins.values())
        res = {"schema": "ml_entry_tp_revision/pointer_v0/1", "unit": args.unit, "verdict": verdict_, "m_star": m_star,
               "best_static": {"level_atr": GRID[q_static], "by_level_on_select": {str(GRID[q]): v for q, v in st.items()}},
               "margin_select": {"window": PV0_MARGIN_SELECT, "by_margin": by_margin}, "tp_folds": folds,
               "windows": wins, "cost_stack": "ml_decision_entry._cost_r: fee 11 bps + execution_costs slippage + funding "
               "(BTCUSDT policy applied to every symbol, as the 1b harness)", "tau": tau, "n_trades_all": len(trades),
               "runtime_s": round(time.time() - t0)}
        (out / "pointer_v0.json").write_text(json.dumps(res, indent=1, default=str))
        note = "; ".join(f"{w['window']}: {w['clause']} (delta {w['mean_delta']:+.4f} CI95 [{w['delta_ci95_day_clustered'][0]:+.4f}, "
                         f"{w['delta_ci95_day_clustered'][1]:+.4f}], policy {w['policy_mean_net_r']:+.4f} R, n {w['n']}, moved {w['n_moved']})"
                         for w in wins.values())
        (out / "verdict.json").write_text(json.dumps({"verdict": verdict_, "read_state": "measured",
                                                      "population": "ml_entry served-policy trades, pooled 60-perp replay",
                                                      "n": n, "measurement": res, "note": f"m*={m_star}; {note}"}, default=str))
        print(f"VERDICT {verdict_} m*={m_star}; {note}", flush=True)
        return 0
    except Exception as exc:  # allow-silent: landed as read_state=producer_failed with the reason in verdict.json
        (out / "verdict.json").write_text(json.dumps({"verdict": "not_applicable", "read_state": "producer_failed",
                                                      "population": "ml_entry served-policy trades", "n": None,
                                                      "note": f"{type(exc).__name__}: {exc}"}))
        raise



# ------------------------------------------------------------------------------------------------ Exit-now v0 (D8)
# Unit RQ-20261114-1ae8-01 (lane ML-PRIMARY). Rule RULE-RQ20261114-1ae8-01-EXIT-NOW-V0, registered in the unit BEFORE the run.
# D8 = close all now. At each 4h check-in (bars 4..20, SL not hit) the 1b first-passage model (check-ins CHECKINS, walk-forward)
# gives the expected net R of HOLDING to the resting 3 ATR bracket; closing now is worth the open R minus the exit cost. Close
# iff close - hold > m. TP never moves (D7 isolated out); graded vs hold-to-bracket on the same trades, same two windows.
EN_TIMESTOPS = CHECKINS                              # best-static control: close every trade at one fixed check-in


def close_value_r(side: int, entry: float, atr: float, close: float) -> float:
    """Net R of closing at ``close`` now: open R minus the round-trip cost of that exit (execution_costs arithmetic)."""
    from src.runtime.execution_costs import resolve_cost_policy
    slip_bps, fund_bps = resolve_cost_policy("BTCUSDT")
    risk = E.SL_ATR * atr
    per_r = ((abs(entry) + abs(close)) / 2.0) / risk
    return side * (close - entry) / risk - (E.FEE_BPS + slip_bps + 1.5 * fund_bps) / 1e4 * per_r


def en_score(sc: "Scorer", probs: dict, margin: float) -> list:
    def fac(k, t, s, entry, C):
        pr = probs.get(k)

        def ch(jc, q):
            if pr is None or jc not in pr[0]:
                return None
            hold = expected_net_r(pr[0][jc], pr[1], level_cost(entry, t.atr, s))[q]
            return CLOSE if close_value_r(s, entry, t.atr, C[jc - 1]) - hold > margin else None
        return ch
    return [sc._one(k, fac) for k in sc.trades.index]


def exit_now_v0(args) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        cache = Path(args.cache)
        art = json.loads(SERVED.read_text())
        syms = E.universe()
        E.fetch(cache, syms)
        tab = E.build_table(cache, syms)
        bars = load_bars(cache, syms)
        panel = feature_panel(bars)
        trades = pd.concat([entry_trades_wf(tab, float(art["tau"])), served_trades(tab, E.HOLDOUT_START, DEV_END, art)],
                           ignore_index=True)
        sc = Scorer(trades, bars, {}, np.zeros(N_CLASS))
        base_all = np.array([x[0] for x in sc.fixed(BASE_TP)])
        assert np.abs(base_all - trades.net_r.to_numpy()).max() < 1e-9      # walker parity with the label
        rows = trade_checkins(trades, bars, panel)
        probs, folds = {}, []
        bounds = [pd.Timestamp(x, tz="UTC") for x in TP_FOLDS]
        for a, b in itertools.pairwise(bounds):
            cut = a - pd.Timedelta(days=E.EMBARGO_DAYS) - pd.Timedelta(hours=H + 1)
            tm = fit_tp_model(training_rows(tab, bars, panel, cut, SEED))
            tts = pd.to_datetime(trades.loc[rows.k, "ts"].to_numpy(), utc=True)
            sel = rows[(tts >= a) & (tts < b)]
            if len(sel):
                for k, v in probs_by_trade(sel, predict_probs(tm, sel)).items():
                    probs[k] = (v, tm["class_mean_net_r"])
            folds.append({"test_start": str(a.date()), "n_train": tm["n_train"], "n_checkins": int(len(sel))})
            print(json.dumps(folds[-1]), f"t={time.time()-t0:.0f}s", flush=True)
        ts = pd.to_datetime(trades.ts, utc=True)
        selm = ((ts >= pd.Timestamp(PV0_MARGIN_SELECT[0], tz="UTC")) & (ts < pd.Timestamp(PV0_MARGIN_SELECT[1], tz="UTC"))).to_numpy()
        ks_sel = [k for k in trades.index[selm] if k in probs]
        sc_sel = Scorer(trades.loc[ks_sel], bars, {}, np.zeros(N_CLASS))
        pr_sel = {i: probs[k] for i, k in enumerate(ks_sel)}
        by_margin = {}
        for m in MARGINS:
            r = en_score(sc_sel, pr_sel, m)
            pol = np.array([x[0] for x in r])
            by_margin[str(m)] = {"n": len(r), "mean_delta": float((pol - base_all[ks_sel]).mean()),
                                 "n_closed": int(sum(x[1] == 3 for x in r))}
            print("margin", m, by_margin[str(m)], f"t={time.time()-t0:.0f}s", flush=True)
        m_star = max(MARGINS, key=lambda m: (by_margin[str(m)]["mean_delta"], m))

        def timestop(scx, jstop):
            return np.array([x[0] for x in [scx._one(k, lambda k_, t_, s_, e_, C_: (lambda jc, q: CLOSE if jc == jstop else None))
                                            for k in scx.trades.index]])
        st = {j: float(timestop(sc_sel, j).mean()) for j in EN_TIMESTOPS}
        j_static = max(st, key=lambda j: (st[j], j))
        rng = np.random.default_rng(SEED)
        wins = {}
        for name, (lo_s, hi_s) in PV0_WINDOWS.items():
            wm = ((ts >= pd.Timestamp(lo_s, tz="UTC")) & (ts < pd.Timestamp(hi_s, tz="UTC"))).to_numpy()
            ks = [k for k in trades.index[wm] if k in probs]
            sub = trades.loc[ks]
            scw = Scorer(sub, bars, {}, np.zeros(N_CLASS))
            prw = {i: probs[k] for i, k in enumerate(ks)}
            r = en_score(scw, prw, m_star)
            pol = np.array([x[0] for x in r])
            closed = np.array([x[1] == 3 for x in r])
            n_alive = sum(len(prw[i][0]) for i in prw)
            rate = closed.sum() / max(n_alive, 1)                          # per-check-in close rate
            rnd = []
            for _ in range(PV0_RANDOM_DRAWS):
                rr = [scw._one(k, lambda k_, t_, s_, e_, C_: (lambda jc, q: CLOSE if rng.random() < rate else None))
                      for k in scw.trades.index]
                rnd.append(np.array([x[0] for x in rr]))
            static = timestop(scw, j_static)
            wins[name] = pv0_window(name, sub, pol, base_all[ks], closed, rnd, static, rng)
            print(json.dumps(wins[name], default=str), flush=True)
        clauses = [w["clause"] for w in wins.values()]
        verdict_ = "fail" if "fail" in clauses else ("pass" if all(c == "pass" for c in clauses) else "indeterminate")
        res = {"schema": "ml_entry_tp_revision/exit_now_v0/1", "unit": args.unit, "verdict": verdict_, "m_star": m_star,
               "best_static_timestop": {"checkin": j_static, "by_checkin_on_select": st},
               "margin_select": {"window": PV0_MARGIN_SELECT, "by_margin": by_margin}, "tp_folds": folds, "windows": wins,
               "note_moved": "n_moved = trades closed early by the policy", "runtime_s": round(time.time() - t0)}
        (out / "exit_now_v0.json").write_text(json.dumps(res, indent=1, default=str))
        note = "; ".join(f"{w['window']}: {w['clause']} (delta {w['mean_delta']:+.4f} CI95 [{w['delta_ci95_day_clustered'][0]:+.4f}, "
                         f"{w['delta_ci95_day_clustered'][1]:+.4f}], policy {w['policy_mean_net_r']:+.4f} R, n {w['n']}, closed {w['n_moved']})"
                         for w in wins.values())
        (out / "verdict.json").write_text(json.dumps({"verdict": verdict_, "read_state": "measured",
                                                      "population": "ml_entry served-policy trades, pooled 60-perp replay",
                                                      "n": sum(w["n"] for w in wins.values()), "measurement": res,
                                                      "note": f"m*={m_star}; {note}"}, default=str))
        print(f"VERDICT {verdict_} m*={m_star}; {note}", flush=True)
        return 0
    except Exception as exc:  # allow-silent: landed as read_state=producer_failed with the reason in verdict.json
        (out / "verdict.json").write_text(json.dumps({"verdict": "not_applicable", "read_state": "producer_failed",
                                                      "population": "ml_entry served-policy trades", "n": None,
                                                      "note": f"{type(exc).__name__}: {exc}"}))
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "run-extend-only-year", "run-structure-sl-year", "export", "entry-forward", "evidence-extend-only",
                                                                     "pointer-v0", "exit-now-v0"])
    ap.add_argument("--cache", default="/tmp/ml_decision_klines")
    ap.add_argument("--out", default="/tmp/ml_entry_tp_revision_out")
    ap.add_argument("--unit", default=UNIT)
    ap.add_argument("--reader", default="research-script-run (claimed on the runner before any forward outcome)")
    ap.add_argument("--dev-only", action="store_true", help="stop before the one read of the forward window")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--dev-json", default="comms/research/RQ-20261101-383f-01/local-20261101T1030Z/dev.json")
    ap.add_argument("--summary", default="", help="export: the run summary.json whose final fit is reproduced")
    ap.add_argument("--structure-sl", default="",
                    help="evidence-extend-only: add arm F = SL-only structure stop pivot=N (RQ-20261103-5e04-01)")
    ap.add_argument("--trades-jsonl", dest="trades_jsonl", default="",
                    help="evidence-extend-only with --structure-sl: write one row per arm-F trade (net_r) to this path")
    ap.add_argument("--artifact", default=str(REPO / "ml" / "served" / "ml_entry_tp_revision_v1" / "model.json"))
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if a.cmd == "run-extend-only-year":
        return run_extend_only_year(a)
    if a.cmd == "run-structure-sl-year":
        return run_structure_sl_year(a)
    if a.cmd == "evidence-extend-only":
        return evidence_extend_only(a)
    if a.cmd == "entry-forward":
        return entry_forward(a)
    if a.cmd == "pointer-v0":
        return pointer_v0(a)
    if a.cmd == "exit-now-v0":
        return exit_now_v0(a)
    return export(a) if a.cmd == "export" else run(a)


if __name__ == "__main__":
    sys.exit(main())
