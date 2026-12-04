#!/usr/bin/env python3
# wiring: research/queue/RQ-20261202-8839-01.yaml (lane ML-ENTRY-NT8-FUTURES)
"""POOLED ML ENTRY over the NinjaTrader-tradable futures population (row ML-ENTRY-NT8-FUTURES).

Operator 2026-11-29 (verbatim): "building a general ML entry for all the symbols on that account, like the other MLs that we have for the
other accounts" and 2026-12-01 "getting an ML entry variation for NinjaTrader should be a top priority". ML-UNIVERSE-RULE applies: ONE
pooled test over the whole population, net of EACH CONTRACT'S OWN costs, filter fixed BEFORE the run; per-symbol results are reported,
never gate; no per-symbol config.

Same recipe as ml_entry_eq (equity-native), adapted to futures:
* Bars: Yahoo continuous front-month DAILY bars ('=F'), the only free multi-year futures history (1h reaches ~730 days). Unadjusted
  continuous series: roll gaps are real in the data, so a registered ROLL_GAP filter drops any decision whose ATR window, entry bar or label
  window contains an open-vs-prior-close gap > ROLL_GAP_ATR x ATR14 (symmetric, reported as a share of rows).
* Decision: every daily close, next-open entry, SL 2 ATR14 / TP 3 ATR14 / 10-bar time stop, ONE position per symbol (a decision is skipped
  while that symbol's previous trade is open). BOTH sides: two LightGBM net-R regressors (long, short); take the side with the larger
  prediction when it exceeds tau (shorting is available on futures; this differs from the long-only equity book and is declared).
* Cost stack, per contract (USD, converted to R by the leg's own 1-contract risk 2 ATR x multiplier): NT8 commission + exchange/NFA/clearing
  per round trip + SLIP_TICKS ticks each way. The dollar table below is PROVISIONAL (commission MEASURED from NT8's template; exchange fees
  CLAIM, not read) and is fixed before the run; the cost is charged to every trade, so a wrong table moves the level, not the verdict's logic.
* Features: own price/volume/volatility (the c692 harness set, daily bars) + cross-sectional ranks / breadth / relative vol across the pool
  on the same date. No symbol-identity, class or calendar-event feature (a pooled model that generalises, not a per-symbol one).
* DEV stage: purged expanding walk-forward on dates <= TRAIN_END ONLY; a fixed grid CONFIGS x TAUS (8 draws); selection = max pooled dev OOF
  mean net R subject to n >= MIN_OOF_N and mean > 0. CONFIRM stage: refit the selected cell on all rows <= TRAIN_END, score
  CONFIRM_START..last complete month ONCE (claimed in the holdout ledger), graded by the registered rule.

    python3 scripts/research/ml_entry_futures.py --self-test
    python3 scripts/research/ml_entry_futures.py run --cache /tmp/c --out /tmp/o --unit RQ-... --where research-script-run
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]

import holdout_lock as HL  # noqa: E402
import ml_decision_entry as E  # noqa: E402

SCHEMA = "ml_entry_futures/1"
FAMILY = "ENTRY-FUT"
H = 10                      # label time stop, daily bars
SL_ATR, TP_ATR = 2.0, 3.0
ROLL_GAP_ATR = 4.0          # registered roll-gap filter
MIN_BARS = 750              # population filter: >= 750 daily bars (~3 yrs) of the series by the run date
DATA_START = "2000-01-01"
TRAIN_END = "2021-12-31"
CONFIRM_START = "2022-02-01"   # > TRAIN_END + EMBARGO
EMBARGO_DAYS = 14
PURGE_DAYS = 20             # > 2 x the 10-bar label horizon in calendar days
DEV_FOLDS = ["2016-01-01", "2017-01-01", "2018-01-01", "2019-01-01", "2020-01-01", "2021-01-01"]  # each tests [start, next); last to TRAIN_END
TAUS = [0.05, 0.10, 0.15, 0.20]
MIN_OOF_N = 300
N_FLOOR = 100
LB_Z = 1.2816               # one-sided 90% (= lb80 two-sided convention of the live bar) on the month-clustered se
OWN = ["ret_1", "ret_4", "ret_12", "ret_24", "ret_72", "ret_168", "vol24", "vol_ratio", "atr_pct", "range_pos_24",
       "range_pos_168", "vol_z", "rsi14", "dow"]
XS = ["xs_rank_ret24", "xs_rank_ret168", "xs_rank_vol24", "xs_rank_volz", "breadth_up24", "rel_vol"]
CONFIGS = {"A": {"features": OWN + XS, "params": {}}, "B": {"features": OWN, "params": {}}}
BASE_PARAMS = {"n_estimators": 300, "learning_rate": 0.03, "num_leaves": 31, "min_child_samples": 300, "subsample": 0.8,
               "subsample_freq": 1, "colsample_bytree": 0.8, "reg_lambda": 5.0, "random_state": 20261202, "verbose": -1, "n_jobs": 4}

BAR_NAME, BAR_TD = "daily", pd.Timedelta(days=1)


def set_bar(mode: str) -> None:
    """`1h` (ML-ENTRY-NT8-FUTURES-1H): the SAME pooled recipe on Yahoo 1h bars (the history reaches ~730 days), registered windows below, fixed
    before any 1h run. `daily` restores the RQ-20261202-8839-01 constants exactly (that unit stays reproducible)."""
    global FAMILY, TRAIN_END, CONFIRM_START, EMBARGO_DAYS, PURGE_DAYS, DEV_FOLDS, MIN_BARS, BAR_NAME, BAR_TD, MIN_OOF_N
    MIN_OOF_N = 300
    if mode == "4h":   # ML-ENTRY-NT8-FUTURES-4H: Yahoo 1h bars resampled to 4h; fewer bars so a lower registered OOF floor
        FAMILY, BAR_NAME, BAR_TD = "ENTRY-FUT4H", "4h", pd.Timedelta(hours=4)
        TRAIN_END, CONFIRM_START, EMBARGO_DAYS, PURGE_DAYS = "2025-08-31", "2025-09-15", 7, 8
        DEV_FOLDS, MIN_BARS, MIN_OOF_N = ["2025-01-01", "2025-03-01", "2025-05-01", "2025-07-01"], 1800, 200
    elif mode == "1h":
        FAMILY, BAR_NAME, BAR_TD = "ENTRY-FUT1H", "1h", pd.Timedelta(hours=1)
        TRAIN_END, CONFIRM_START, EMBARGO_DAYS, PURGE_DAYS = "2025-08-31", "2025-09-15", 7, 2
        DEV_FOLDS, MIN_BARS = ["2025-01-01", "2025-03-01", "2025-05-01", "2025-07-01"], 8000
    elif mode == "daily":
        FAMILY, BAR_NAME, BAR_TD = "ENTRY-FUT", "daily", pd.Timedelta(days=1)
        TRAIN_END, CONFIRM_START, EMBARGO_DAYS, PURGE_DAYS = "2021-12-31", "2022-02-01", 14, 20
        DEV_FOLDS = ["2016-01-01", "2017-01-01", "2018-01-01", "2019-01-01", "2020-01-01", "2021-01-01"]
        MIN_BARS = 750
    else:
        raise ValueError(mode)


# yahoo ticker -> (nt8 root, $ per 1.0 price unit per contract, tick size in price units, rt exchange+NFA+clearing USD, class)
# commission: NT8 Free plan $0.80/side = $1.60 RT (MEASURED from NT8's template, nt8-small-account-contracts-2026-11-29.md); exchange+NFA+clearing
# per micro ~ $0.62 RT for CME index micros and ~$1.00 for other micros (CLAIM, not read -- PROVISIONAL, fixed here before the run).
COMMISSION_RT = 1.60
SLIP_TICKS = 1.0            # ticks each way (2 ticks round trip)
CONTRACTS = {
    "ES=F": ("MES", 5.0, 0.25, 0.62, "index"), "NQ=F": ("MNQ", 2.0, 0.25, 0.62, "index"),
    "RTY=F": ("M2K", 5.0, 0.10, 0.62, "index"), "YM=F": ("MYM", 0.5, 1.0, 0.62, "index"),
    "GC=F": ("MGC", 10.0, 0.10, 1.00, "metal"), "SI=F": ("SIL", 1000.0, 0.005, 1.00, "metal"),
    "HG=F": ("MHG", 1250.0, 0.0005, 1.00, "metal"), "CL=F": ("MCL", 100.0, 0.01, 1.00, "energy"),
    "6E=F": ("M6E", 12500.0, 0.0001, 1.00, "fx"), "6B=F": ("M6B", 6250.0, 0.0001, 1.00, "fx"),
    "6A=F": ("M6A", 5000.0, 0.0001, 1.00, "fx"), "BTC=F": ("MBT", 0.1, 5.0, 1.00, "crypto"),
    "ETH=F": ("MET", 0.1, 0.5, 1.00, "crypto"),
}


def cost_usd_rt(tick: float, mult: float, exch: float) -> float:
    return COMMISSION_RT + exch + 2 * SLIP_TICKS * tick * mult


def to_4h(df: pd.DataFrame) -> pd.DataFrame:
    """Resample 1h bars to 4h on UTC 4h boundaries (open first, high max, low min, close last, volume sum); empty bars dropped."""
    g = df.set_index("ts").resample("4h", label="left", closed="left")
    o = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(),
                      "volume": g["volume"].sum()}).dropna(subset=["open", "close"])
    return o.reset_index()


def fetch(cache: Path, end_day: str) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    cache.mkdir(parents=True, exist_ok=True)
    bars = {}
    for tk in CONTRACTS:
        p = cache / (f"{tk}.csv" if BAR_NAME == "daily" else f"{tk}.1h.csv")  # the 4h mode resamples the same 1h cache
        if not p.exists():
            if BAR_NAME == "daily":
                d = yf.download(tk, start=DATA_START, end=end_day, interval="1d", auto_adjust=False, progress=False)
            else:
                d = yf.download(tk, period="730d", interval="1h", auto_adjust=False, progress=False)
            if d is None or len(d) == 0:
                print(f"[fetch] {tk}: EMPTY", flush=True)
                continue
            d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
            d = d.reset_index().rename(columns={"Date": "ts", "Datetime": "ts", "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
            d[["ts", "open", "high", "low", "close", "volume"]].to_csv(p, index=False)
        df = pd.read_csv(p, parse_dates=["ts"])
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        if BAR_NAME == "4h":
            df = to_4h(df)
        bars[tk] = df.dropna(subset=["open", "high", "low", "close"]).query("close > 0 and high >= low").reset_index(drop=True)
    return bars


def population(bars: dict[str, pd.DataFrame]) -> tuple[list[str], dict]:
    """REGISTERED FILTER (fixed before the run): the CONTRACTS table symbols whose Yahoo daily series has >= MIN_BARS bars."""
    keep = [t for t in CONTRACTS if t in bars and len(bars[t]) >= MIN_BARS]
    return keep, {"candidates": list(CONTRACTS), "kept": keep, "excluded": {t: (len(bars[t]) if t in bars else 0) for t in CONTRACTS if t not in keep}}


def symbol_rows(tk: str, df: pd.DataFrame) -> pd.DataFrame:
    root, mult, tick, exch, klass = CONTRACTS[tk]
    f = E.features_symbol(df[["ts", "open", "high", "low", "close", "volume"]])
    o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
    tr[0] = np.nan
    atr = pd.Series(tr).rolling(14, min_periods=14).mean().to_numpy()
    gap = np.abs(o - pc) / np.r_[np.nan, atr[:-1]]
    bad = (gap > ROLL_GAP_ATR).astype(float)
    n = len(df)
    cand = np.where(~np.isnan(atr))[0]
    cand = cand[cand + H < n]
    if len(cand) == 0:
        return pd.DataFrame()
    # a decision is dropped if a flagged roll gap lies in [i-14, i+H] (ATR window, entry bar, label window)
    cs = np.r_[0.0, np.cumsum(np.nan_to_num(bad))]
    lo_i, hi_i = np.maximum(cand - 14, 0), cand + H + 1
    clean = (cs[hi_i] - cs[lo_i]) == 0
    win = cand[:, None] + np.arange(1, H + 1)[None, :]
    entry = o[win][:, 0]
    a = atr[cand]
    risk_px = SL_ATR * a
    risk_usd = risk_px * mult
    cost_r = cost_usd_rt(tick, mult, exch) / risk_usd
    out = {"i": cand, "ts": (df["ts"] + BAR_TD).to_numpy()[cand], "symbol": tk, "root": root, "klass": klass,
           "risk_usd": risk_usd, "cost_r": cost_r, "clean": clean}
    for side, nm in ((1, "long"), (-1, "short")):
        px, j, _reason = E.bracket_outcome(o[win], h[win], lo[win], c[win], entry, a, side, SL_ATR, TP_ATR)
        gross = side * (px - entry) / risk_px
        out[f"gross_{nm}"], out[f"net_{nm}"], out[f"bars_{nm}"] = gross, gross - cost_r, j
    rows = pd.DataFrame(out).join(f.drop(columns=["ts"]), on="i")
    rows["ts"] = pd.to_datetime(rows["ts"], utc=True)
    return rows


def build_table(bars: dict[str, pd.DataFrame], pool: list[str]) -> pd.DataFrame:
    fr = [symbol_rows(t, bars[t]) for t in pool]
    t = pd.concat([f for f in fr if len(f)], ignore_index=True)
    t["ret168_raw"] = t["ret_168"] * t["vol24"] * np.sqrt(168)
    t["ret24_raw"] = t["ret_24"] * t["vol24"] * np.sqrt(24)
    g = t.groupby("ts")
    t["xs_rank_ret24"] = g["ret24_raw"].rank(pct=True)
    t["xs_rank_ret168"] = g["ret168_raw"].rank(pct=True)
    t["xs_rank_vol24"] = g["vol24"].rank(pct=True)
    t["xs_rank_volz"] = g["vol_z"].rank(pct=True)
    t["breadth_up24"] = g["ret24_raw"].transform(lambda x: float((x > 0).mean()))
    t["rel_vol"] = t["vol24"] / g["vol24"].transform("median")
    return t.replace([np.inf, -np.inf], np.nan)


def _lgb(params):
    import lightgbm as lgb
    return lgb.LGBMRegressor(**{**BASE_PARAMS, **params})


def fit_pair(tr: pd.DataFrame, feats: list[str], params: dict):
    tr = tr.dropna(subset=feats + ["net_long", "net_short"])
    return _lgb(params).fit(tr[feats], tr["net_long"]), _lgb(params).fit(tr[feats], tr["net_short"]), len(tr)


def take(rows: pd.DataFrame, pl: np.ndarray, ps: np.ndarray, tau: float) -> pd.DataFrame:
    """Side = the larger prediction when it exceeds tau; one position per symbol (skip while that symbol's previous trade is open);
    rows with a roll gap in their window are not decisions."""
    r = rows.assign(pl=pl, ps=ps)
    r = r[r["clean"]].sort_values(["symbol", "ts"])
    r["side"] = np.where(r.pl >= r.ps, 1, -1)
    r["best"] = np.where(r.side == 1, r.pl, r.ps)
    r = r[r.best > tau]
    keep = []
    for _, g in r.groupby("symbol", sort=False):
        free_ts = None
        for ix, ts, side, bl, bs in zip(g.index, g.ts, g.side, g.bars_long, g.bars_short):
            if free_ts is not None and ts <= free_ts:
                continue
            keep.append(ix)
            free_ts = ts + pd.Timedelta(days=int(bl if side == 1 else bs) * 7 // 5 + 1)
    tk = r.loc[keep].copy()
    tk["net_r"] = np.where(tk.side == 1, tk.net_long, tk.net_short)
    tk["gross_r"] = np.where(tk.side == 1, tk.gross_long, tk.gross_short)
    return tk


def stats(tk: pd.DataFrame) -> dict:
    if tk.empty:
        return {"n": 0, "mean_net_r": None}
    m = tk.assign(m=tk.ts.dt.strftime("%Y-%m")).groupby("m").net_r.sum()
    cse = float(m.std(ddof=1) / len(tk) * np.sqrt(len(m))) if len(m) > 1 else None
    return {"n": len(tk), "mean_net_r": float(tk.net_r.mean()), "mean_gross_r": float(tk.gross_r.mean()),
            "mean_cost_r": float(tk.cost_r.mean()), "n_symbols": int(tk.symbol.nunique()), "n_months": len(m),
            "se_iid": float(tk.net_r.std(ddof=1) / np.sqrt(len(tk))) if len(tk) > 1 else None, "se_month_clustered": cse,
            "share_long": float((tk.side == 1).mean())}


def purge(tr: pd.DataFrame, cut: pd.Timestamp) -> pd.DataFrame:
    return tr[tr.ts < cut - pd.Timedelta(days=PURGE_DAYS)]


def dev_stage(tab: pd.DataFrame) -> dict:
    bounds = [pd.Timestamp(x, tz="UTC") for x in DEV_FOLDS] + [pd.Timestamp(TRAIN_END, tz="UTC") + pd.Timedelta(days=1)]
    dev = tab[tab.ts < bounds[-1]]
    oof = {}
    for cfg, spec in CONFIGS.items():
        parts = []
        for a, b in itertools.pairwise(bounds):
            tr = purge(dev[dev.ts < a], a)
            te = dev[(dev.ts >= a) & (dev.ts < b)].dropna(subset=spec["features"] + ["net_long", "net_short"])
            if len(tr) < 2000 or te.empty:
                continue
            ml_, ms_, _ = fit_pair(tr, spec["features"], spec["params"])
            # provenance: predict -- the regressed net R (long / short) per decision, not a probability
            parts.append((te, ml_.predict(te[spec["features"]]), ms_.predict(te[spec["features"]])))
        oof[cfg] = parts
    grid, sel = {}, None
    for cfg, parts in oof.items():
        for tau in TAUS:
            tks = [take(te, pl, ps, tau) for te, pl, ps in parts]
            tk = pd.concat(tks) if tks else pd.DataFrame()
            st = stats(tk) if len(tk) else {"n": 0, "mean_net_r": None}
            st["by_fold_mean"] = [None if t.empty else round(float(t.net_r.mean()), 4) for t in tks]
            grid[f"{cfg}|{tau}"] = st
            if st["n"] >= MIN_OOF_N and st["mean_net_r"] is not None and st["mean_net_r"] > 0 and (sel is None or st["mean_net_r"] > sel["mean_net_r"]):
                sel = {"key": f"{cfg}|{tau}", "config": cfg, "tau": tau, **st}
    return {"grid": grid, "selected": sel, "n_selection_draws": len(grid), "selection_rule": f"max pooled dev out-of-fold mean net R over (config, tau) subject to >= {MIN_OOF_N} OOF trades and mean > 0; none -> FAIL(no selectable cell)"}


REGISTERED_SELECTION = (f"max pooled dev out-of-fold mean net R over (config, tau) subject to >= {MIN_OOF_N} OOF trades and mean > 0; none -> FAIL(no selectable cell)")


def confirm_stage(tab: pd.DataFrame, sel: dict, unit: str, ledger_dir: Path, end_day: str, pool: list[str]) -> dict:
    HL.check_window_disjoint(TRAIN_END, CONFIRM_START)
    if pd.Timestamp(CONFIRM_START) < pd.Timestamp(TRAIN_END) + pd.Timedelta(days=EMBARGO_DAYS):
        raise RuntimeError("confirm start is inside the embargo")
    spec = CONFIGS[sel["config"]]
    te_cut = pd.Timestamp(TRAIN_END, tz="UTC") + pd.Timedelta(days=1)
    ml_, ms_, n_tr = fit_pair(purge(tab[tab.ts < te_cut], te_cut), spec["features"], spec["params"])
    sha = hashlib.sha256((ml_.booster_.model_to_string() + ms_.booster_.model_to_string()).encode()).hexdigest()
    ledger_dir.mkdir(parents=True, exist_ok=True)
    ledger = ledger_dir / "holdout_reads.jsonl"
    if HL.LEDGER.exists() and not ledger.exists():
        shutil.copy(HL.LEDGER, ledger)
    model_id = f"{FAMILY}-v1-{sel['config']}-tau{sel['tau']}"
    rec = HL.claim_read(model_id, CONFIRM_START, end_day, unit, "lane ML-ENTRY-NT8-FUTURES (research-script-run)", ledger=ledger,
                        symbols=pool, train_end=TRAIN_END, family=FAMILY)
    bar = rec["bar"]
    hs, he = pd.Timestamp(CONFIRM_START, tz="UTC"), pd.Timestamp(end_day, tz="UTC") + pd.Timedelta(days=1)
    te = tab[(tab.ts >= hs) & (tab.ts < he)].dropna(subset=spec["features"] + ["net_long", "net_short"])
    # provenance: predict -- the regressed net R (long / short) per decision, not a probability
    tk = take(te, ml_.predict(te[spec["features"]]), ms_.predict(te[spec["features"]]), sel["tau"])
    st = stats(tk)
    n, mean, cse = st["n"], st.get("mean_net_r"), st.get("se_month_clustered")
    if n < N_FLOOR:
        v, why = "indeterminate", f"confirm n={n} < {N_FLOOR}"
    else:
        ok_pt = HL.point_ok(mean, st["se_iid"], bar)
        ok_lb = cse is not None and mean - LB_Z * cse > 0
        v = "pass" if (ok_pt and ok_lb and sel["mean_net_r"] > 0) else "fail"
        why = (f"confirm mean net R {mean:+.4f} (iid se {st['se_iid']:.4f}, month-clustered se {cse if cse is None else round(cse, 4)}) at n={n}; "
               f"deflated point bar t_min {bar['point_t_min']} {'met' if ok_pt else 'NOT met'}; lower bound mean-{LB_Z}*cse "
               f"{'> 0' if ok_lb else '<= 0'}; dev OOF {sel['mean_net_r']:+.4f}")
    by_sym = {} if tk.empty else tk.groupby("symbol").net_r.agg(["count", "mean"]).round(4).to_dict("index")
    by_cls = {} if tk.empty else tk.groupby("klass").net_r.agg(["count", "mean"]).round(4).to_dict("index")
    by_year = {} if tk.empty else tk.assign(y=tk.ts.dt.year).groupby("y").net_r.agg(["count", "mean"]).round(4).to_dict("index")
    fit = {} if tk.empty else {"share_trades_1ct_stop_le_2pct_of_200usd": float((tk.risk_usd <= 4.0).mean()),
                               "mean_net_r_fit_subset": None if not (tk.risk_usd <= 4.0).any() else float(tk[tk.risk_usd <= 4.0].net_r.mean()),
                               "n_fit_subset": int((tk.risk_usd <= 4.0).sum())}
    return {"verdict": v, "note": why, "stats": st, "bar": bar, "booster_sha256": sha, "train_rows": n_tr, "config": sel["config"], "tau": sel["tau"],
            "dev_oof_mean": sel["mean_net_r"], "by_symbol_reported_never_gating": by_sym, "by_class": by_cls, "by_year": by_year,
            "account_fit_reported_never_gating": fit, "decision_rows": len(te), "roll_gap_dropped_share": float(1 - te["clean"].mean()) if len(te) else None,
            "window": {"train_end": TRAIN_END, "start": CONFIRM_START, "end": end_day, "embargo_days": EMBARGO_DAYS}}


def main_run(a) -> int:
    set_bar(getattr(a, "bar", "daily"))
    t0 = time.time()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    end_day = (pd.Timestamp.now(tz="UTC").normalize().replace(day=1) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    bars = fetch(Path(a.cache), (pd.Timestamp(end_day) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    for t in bars:   # nothing after the last complete month enters any stage
        bars[t] = bars[t][bars[t].ts < pd.Timestamp(end_day, tz="UTC") + pd.Timedelta(days=1)].reset_index(drop=True)
    pool, prep = population(bars)
    print(f"[pool] {len(pool)} contracts: {pool}; excluded {prep['excluded']}", flush=True)
    tab = build_table(bars, pool)
    print(f"[table] {len(tab)} rows t={time.time()-t0:.0f}s", flush=True)
    costs = {CONTRACTS[t][0]: round(cost_usd_rt(CONTRACTS[t][2], CONTRACTS[t][1], CONTRACTS[t][3]), 3) for t in pool}
    d = dev_stage(tab)
    d.update({"pool": prep, "n_pool": len(pool), "cost_usd_rt_by_root": costs, "train_end": TRAIN_END})
    gen = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
    if d["selected"] is None:
        c = {"verdict": "fail", "note": f"no (config, tau) cell reached dev OOF n >= {MIN_OOF_N} with mean net R > 0; the confirming window was NOT read",
             "stats": {"n": 0}}
    else:
        c = confirm_stage(tab, d["selected"], a.unit, out / "ledger", end_day, pool)
    row = {"schema_version": 1, "research_unit": a.unit, "read_state": "measured", "verdict": c["verdict"], "note": c["note"], "generated_at": gen,
           "decision_rule": {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True},
           "population": {"n": c["stats"].get("n"), "description": f"pooled ML ENTRY (both sides) on {len(pool)} NT8 micro-futures contracts, Yahoo continuous {BAR_NAME} bars, "
                          f"confirming window {CONFIRM_START}..{end_day}, net of each contract's own cost stack"},
           "measurement": {"dev": d, "confirm": c, "runtime_s": round(time.time() - t0, 1)}, "n": c["stats"].get("n"),
           "produced_by": {"tool": "python3 scripts/research/ml_entry_futures.py run", "where": a.where}}
    (out / f"{a.unit}.json").write_text(json.dumps(row, indent=1, default=str))
    (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
    print(f"RUN {row['verdict']}: {row['note']}", flush=True)
    return 0


def _synth(seed=0, n=1600) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2014-01-01", periods=n, tz="UTC")
    bars = {}
    for tk, (_r, mult, tick, _e, _k) in list(CONTRACTS.items())[:6]:
        base = 100.0 * (tick / 0.01 if tick < 0.01 else 1.0)
        c = base * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
        o = np.r_[c[0], c[:-1]] * (1 + rng.normal(0, 0.001, n))
        hi = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.004, n)))
        lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.004, n)))
        bars[tk] = pd.DataFrame({"ts": idx, "open": o, "high": hi, "low": lo, "close": c, "volume": rng.integers(1000, 9000, n).astype(float)})
    return bars


def self_test() -> int:
    bars = _synth()
    pool = list(bars)
    tab = build_table(bars, pool)
    assert len(tab) > 5000 and {"net_long", "net_short", "cost_r", "xs_rank_ret24", "clean"} <= set(tab.columns)
    assert (tab.cost_r > 0).all(), "own-cost stack must charge every row"
    # cost is per-contract own: the same price move costs more R on the contract with the smaller dollar risk
    assert abs(cost_usd_rt(0.25, 5.0, 0.62) - (1.6 + 0.62 + 2 * 0.25 * 5.0)) < 1e-9
    # gross - cost = net on both sides
    assert np.allclose(tab.gross_long - tab.cost_r, tab.net_long) and np.allclose(tab.gross_short - tab.cost_r, tab.net_short)
    # roll gap: inject a gap, the windows around it are dropped
    b2 = {k: v.copy() for k, v in bars.items()}
    k0 = pool[0]
    b2[k0].loc[800:, ["open", "high", "low", "close"]] *= 1.5
    t2 = symbol_rows(k0, b2[k0])
    assert (~t2["clean"]).sum() >= 10 and (~t2.loc[t2.i < 780, "clean"]).sum() == 0
    # one position per symbol, no overlap
    pl = np.full(len(tab), 1.0)
    ps = np.zeros(len(tab))
    tk = take(tab, pl, ps, 0.1)
    for _, g in tk.groupby("symbol"):
        ts = g.ts.sort_values().to_numpy()
        assert (np.diff(ts).astype("timedelta64[D]").astype(int) >= 1).all()
        assert len(g) < len(tab[tab.symbol == g.symbol.iloc[0]]) / 2
    # embargo / disjointness constants
    HL.check_window_disjoint(TRAIN_END, CONFIRM_START)
    assert pd.Timestamp(CONFIRM_START) >= pd.Timestamp(TRAIN_END) + pd.Timedelta(days=EMBARGO_DAYS)
    try:
        import lightgbm  # noqa: F401
    except ImportError:
        print("self-test OK (lightgbm absent: fit path skipped)")
        return 0
    d = dev_stage(tab[tab.ts < "2019-12-31"].assign(ts=lambda x: x.ts))  # smoke: runs end to end
    assert "grid" in d
    _self_test_1h()
    print("self-test OK")
    return 0


def _self_test_1h() -> None:
    """The 1h mode shifts decisions by ONE HOUR (not a day), keeps disjoint registered windows, and restores the daily constants."""
    rng = np.random.default_rng(1)
    n = 400
    idx = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.003, n)))
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({"ts": idx, "open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999, "close": c,
                       "volume": rng.integers(1000, 9000, n).astype(float)})
    set_bar("1h")
    try:
        HL.check_window_disjoint(TRAIN_END, CONFIRM_START)
        assert FAMILY == "ENTRY-FUT1H" and pd.Timestamp(CONFIRM_START) >= pd.Timestamp(TRAIN_END) + pd.Timedelta(days=EMBARGO_DAYS)
        t = symbol_rows("ES=F", df)
        assert len(t) > 100 and (t["ts"].to_numpy() == (df["ts"] + pd.Timedelta(hours=1)).to_numpy()[t["i"].to_numpy()]).all()
    finally:
        set_bar("daily")
    assert FAMILY == "ENTRY-FUT" and TRAIN_END == "2021-12-31" and MIN_BARS == 750 and MIN_OOF_N == 300   # the 8839-01 unit is unchanged
    # 4h: a resample of the 1h bars (open first, close last, 4 source bars each) and a FOUR-hour decision shift
    r1 = pd.DataFrame({"ts": idx, "open": o, "high": df["high"], "low": df["low"], "close": c, "volume": df["volume"]})
    r4 = to_4h(r1)
    assert len(r4) == n // 4 and abs(r4["open"].iloc[1] - r1["open"].iloc[4]) < 1e-12 and abs(r4["close"].iloc[1] - r1["close"].iloc[7]) < 1e-12
    set_bar("4h")
    try:
        t4 = symbol_rows("ES=F", r4.assign(volume=r4["volume"]))
        assert FAMILY == "ENTRY-FUT4H" and MIN_OOF_N == 200 and (t4["ts"].to_numpy() == (r4["ts"] + pd.Timedelta(hours=4)).to_numpy()[t4["i"].to_numpy()]).all()
    finally:
        set_bar("daily")
    assert MIN_OOF_N == 300


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("run")
    for k in ("--cache", "--out", "--unit", "--where", "--rule-id", "--registered-at"):
        p.add_argument(k, default="")
    p.add_argument("--bar", choices=["daily", "1h", "4h"], default="daily")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.cmd == "run":
        return main_run(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
