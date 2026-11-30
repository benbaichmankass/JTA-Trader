#!/usr/bin/env python3
# wiring: research/queue/RQ-20261130-c2f1-01.yaml (run.command) -> research-script-run.yml
"""Point-in-time COVARIATE-native TSFM forecast table (Chronos-2) for the prop ETH+SOL slice. (Tier-1 research tooling; reads files, writes files.)

Question it serves (programme node P2-MPA1126-cov-tsfm-prop-entry): does a zero-shot forecaster that sees funding + open-interest history carry a
net-of-cost entry signal the raw funding/OI columns did not? This script only BUILDS the side-stream; prop_ml_leg.py's opt-in F0+TSFM arm grades it.

ORIGINS   every bar close T on the BAR_H-hour grid (T = a bar open + BAR_H, hour % BAR_H == 0).
CONTEXT   the last CONTEXT hourly bars whose CLOSE is <= T. Target = log(close). Past covariates = hourly funding z-score, 24 h OI log-change and the
          taker long/short ratio, each as of that hourly bar's close (the same causal f1_features prop_ml_leg uses, at BAR_H = 1).
FORECAST  the Chronos-2 quantiles (0.1, 0.5, 0.9) of the log level HORIZON hours ahead, minus the last context log close = the forecast return quantiles.
FEATURES  tsfm_med (median return), tsfm_disp (q90 - q10, the forecast dispersion), tsfm_skew ((q90 + q10 - 2 q50) / disp, the quantile skew).
          The pre-registered first variant of the node is "dispersion and skew alone"; the median is carried so the arm can also be read with it.

CAUSALITY  a row stamped T is a function of inputs stamped <= T only. ``--self-test`` plants a change in every input AFTER T and asserts the row at T is
          unchanged, that the context never contains a bar closing after T, and that an unavailable forecaster yields NaN (never 0).

    python3 scripts/research/tsfm_cov_forecast.py build --cache DIR --symbols ETHUSDT,SOLUSDT --out OUT [--bar-hours 4] [--smoke]
    python3 scripts/research/tsfm_cov_forecast.py --self-test
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd

SCHEMA = "tsfm_cov_forecast/1"
MODEL_ID = "amazon/chronos-2"
CONTEXT = 512            # hourly bars (~21 days)
HORIZON = 48             # hours ahead (the prop entry's H = 48 h)
QUANTILES = (0.1, 0.5, 0.9)
COVARIATES = ("fund_z", "oi_chg24", "taker_ratio")
FEATURES = ("tsfm_med", "tsfm_disp", "tsfm_skew")
MIN_CONTEXT = 128

ForecastFn = Callable[[list[dict], int], np.ndarray]   # (inputs, horizon) -> [n, len(QUANTILES)] return quantiles at step `horizon`


def origins(ts_open: pd.Series, bar_h: int) -> pd.DatetimeIndex:
    """Bar closes T on the BAR_H grid for which a bar opened at T - 1h exists."""
    close = pd.DatetimeIndex(ts_open) + pd.Timedelta(hours=1)
    return close[(close.hour % bar_h == 0)]


def context_at(kl: pd.DataFrame, cov: pd.DataFrame, T: pd.Timestamp, context: int = CONTEXT) -> dict | None:
    """The forecaster input at origin T: only hourly bars whose close (open + 1h) is <= T. None when fewer than MIN_CONTEXT bars exist."""
    n = int(pd.DatetimeIndex(kl["ts"]).searchsorted(T - pd.Timedelta(hours=1), side="right"))   # bars with open <= T - 1h
    lo = max(0, n - context)
    if n - lo < MIN_CONTEXT:
        return None
    logc = np.log(kl["close"].to_numpy(dtype=float)[lo:n])
    past = {c: cov[c].to_numpy(dtype=float)[lo:n] for c in COVARIATES if c in cov.columns}
    return {"target": logc, "past_covariates": past, "_last": float(logc[-1])}


def features_from_quantiles(q: np.ndarray) -> np.ndarray:
    """q: [n, 3] = (q10, q50, q90) forecast RETURNS -> [n, 3] = (med, disp, skew); NaN stays NaN, a zero dispersion gives NaN skew (never 0)."""
    q = np.asarray(q, dtype=float)
    med = q[:, 1]
    disp = q[:, 2] - q[:, 0]
    with np.errstate(invalid="ignore", divide="ignore"):
        skew = np.where(disp > 0, (q[:, 2] + q[:, 0] - 2 * q[:, 1]) / disp, np.nan)
    return np.column_stack([med, disp, skew])


def build_table(kl: pd.DataFrame, cov: pd.DataFrame, fn: ForecastFn | None, bar_h: int, *, symbol: str, limit: int | None = None,
                batch: int = 64, horizon: int = HORIZON, context: int = CONTEXT, log=print) -> pd.DataFrame:
    """One row per origin T on the grid (stamped T = the bar close). Rows the forecaster cannot serve carry NaN features (read_state in `ok`)."""
    ts = origins(kl["ts"], bar_h)
    if limit:
        ts = ts[-limit:]
    rows, pend = [], []

    def flush():
        if not pend:
            return
        if fn is None:
            res = np.full((len(pend), len(QUANTILES)), np.nan)
        else:
            res = np.asarray(fn([p[1] for p in pend], horizon), dtype=float)
        feats = features_from_quantiles(res)   # fn already returns RETURN quantiles (level forecast minus the last context log close)
        for (T, _), f in zip(pend, feats, strict=True):
            rows.append({"T": T, "symbol": symbol, **dict(zip(FEATURES, f, strict=True)), "ok": bool(np.isfinite(f[0]))})
        pend.clear()

    t0 = time.time()
    for i, T in enumerate(ts):
        c = context_at(kl, cov, T, context)
        if c is None:
            rows.append({"T": T, "symbol": symbol, **{f: np.nan for f in FEATURES}, "ok": False})
            continue
        pend.append((T, c))
        if len(pend) >= batch:
            flush()
            if (i // batch) % 20 == 0:
                log(f"  {symbol}: {i + 1}/{len(ts)} origins, {time.time() - t0:.0f}s")
    flush()
    return pd.DataFrame(rows).sort_values("T").reset_index(drop=True)


def chronos2_fn(model: str = MODEL_ID, device: str | None = None) -> ForecastFn:
    """The real forecaster: Chronos-2 zero-shot with past covariates. Returns RETURN quantiles (log level at `horizon` minus the last context log close)."""
    import torch
    from chronos import Chronos2Pipeline
    dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
    pipe = Chronos2Pipeline.from_pretrained(model, device_map=dev)

    def fn(inputs: list[dict], horizon: int) -> np.ndarray:
        clean = [{"target": i["target"], "past_covariates": i["past_covariates"]} for i in inputs]
        quants, _ = pipe.predict_quantiles(clean, prediction_length=horizon, quantile_levels=list(QUANTILES))
        out = np.full((len(inputs), len(QUANTILES)), np.nan)
        for k, (q, inp) in enumerate(zip(quants, inputs, strict=True)):
            out[k] = q[0, horizon - 1, :].float().cpu().numpy() - inp["_last"]    # (n_variates=1, horizon, n_q)
        return out
    return fn


RULE_ID = "RULE-MLP-F-COVARIATE-TSFM-BUILD-20261130"
OK_SHARE_MIN = 0.97      # share of origins with a full context that must carry finite features
AUDIT_TOL = 1e-5         # recomputing a row alone must reproduce it (measured batch-vs-single diff 5e-8, CPU, 2026-11-30)


def audit_rows(tables: dict, fn: ForecastFn, bar_h: int, n: int) -> dict:
    """Recompute n sampled ok rows ONE AT A TIME from the raw inputs and compare with the stored row (a determinism + no-batch-leak check)."""
    rng = np.random.default_rng(20261130)
    diffs = []
    for s, (tab, kl, cov) in tables.items():
        ok = tab.index[tab["ok"]].to_numpy()
        if not len(ok):
            continue
        for i in rng.choice(ok, size=min(n, len(ok)), replace=False):
            c = context_at(kl, cov, pd.Timestamp(tab.loc[i, "T"]))
            if c is None:
                continue
            f = features_from_quantiles(np.asarray(fn([c], HORIZON), dtype=float))[0]
            diffs.append(float(np.nanmax(np.abs(f - tab.loc[i, list(FEATURES)].to_numpy(dtype=float)))))
    return {"n": len(diffs), "max_abs_diff": max(diffs) if diffs else None, "pass": (max(diffs) <= AUDIT_TOL) if diffs else None}


def verdict_of(meta: dict, audit: dict) -> dict:
    """PASS iff the forecaster ran (measured), every symbol's ok-share >= OK_SHARE_MIN, and the audit reproduced; INDETERMINATE when it could not run."""
    syms = meta["symbols"]
    n_ok = sum(v["ok"] for v in syms.values())
    base = {"rule": RULE_ID, "n": n_ok, "read_state": meta["read_state"], "population": f"{len(syms)} symbols, {meta['bar_hours']}h origin grid, "
            f"{sum(v['rows'] for v in syms.values())} origins, {n_ok} with finite features", "audit": audit, "per_symbol": syms}
    if meta["read_state"] != "measured":
        return {**base, "verdict": "indeterminate", "note": "the forecaster did not run (could_not_look): no features, nothing measured"}
    shares = {s: (v["ok"] / v["rows"] if v["rows"] else 0.0) for s, v in syms.items()}
    good = all(x >= OK_SHARE_MIN for x in shares.values()) and audit.get("pass") is True
    return {**base, "verdict": "pass" if good else "fail", "ok_share": {s: round(x, 4) for s, x in shares.items()},
            "note": ("ok-share >= %.2f on every symbol and the audit reproduced" % OK_SHARE_MIN) if good else "ok-share below the bar or the audit did not reproduce"}


def _covariates(kl: pd.DataFrame, fund: pd.DataFrame, met: pd.DataFrame) -> pd.DataFrame:
    """Hourly covariates as of each hourly bar's close, via prop_ml_leg.f1_features at BAR_H = 1 (the same causal definitions)."""
    import prop_ml_leg as P
    old = P.BAR_H
    P.BAR_H = 1
    try:
        f1 = P.f1_features(kl, fund, met)
    finally:
        P.BAR_H = old
    out = pd.DataFrame({"ts": kl["ts"]})
    for c in COVARIATES:
        out[c] = f1[c].to_numpy() if c in f1.columns else np.nan
    return out.replace([np.inf, -np.inf], np.nan)   # an infinite covariate (log of a zero ratio) is a missing value, never a number


def cmd_build(a) -> int:
    import prop_ml_leg as P
    cache, out = Path(a.cache), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
    P.E.fetch(cache, syms)
    fund, met = P.fetch_funding(cache, syms), P.fetch_metrics(cache, syms)
    try:
        fn = None if a.no_model else chronos2_fn(a.model, a.device)
        state = "model_unavailable" if fn is None else "measured"
    except Exception as exc:  # noqa: BLE001  # allow-silent: an unavailable forecaster is written to meta.json as could_not_look (NaN features), never as a 0
        print(f"forecaster unavailable: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
        fn, state = None, "could_not_look"
    tables: dict[str, tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]] = {}
    meta = {"schema": SCHEMA, "model": a.model, "bar_hours": a.bar_hours, "context": CONTEXT, "horizon": HORIZON, "quantiles": list(QUANTILES),
            "covariates": list(COVARIATES), "features": list(FEATURES), "read_state": state, "symbols": {}}
    for s in syms:
        P.BAR_H = 1
        kl = P.load_kl(cache, s)
        cov = _covariates(kl, fund.get(s, pd.DataFrame()), met.get(s, pd.DataFrame()))
        if a.smoke:
            keep = kl["ts"] < pd.Timestamp("2022-06-01", tz="UTC")
            kl, cov = kl[keep].reset_index(drop=True), cov[keep].reset_index(drop=True)
        tab = build_table(kl, cov, fn, a.bar_hours, symbol=s, limit=a.limit)
        tab.to_csv(out / f"{s}.csv", index=False)
        tables[s] = (tab, kl, cov)
        meta["symbols"][s] = {"rows": int(len(tab)), "ok": int(tab["ok"].sum()), "first": str(tab["T"].min()), "last": str(tab["T"].max())}
        print(f"{s}: {meta['symbols'][s]}", flush=True)
    audit = audit_rows(tables, fn, a.bar_hours, a.audit) if fn is not None else {"n": 0, "max_abs_diff": None, "pass": None}
    meta["audit"] = audit
    (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    v = verdict_of(meta, audit)
    (out / "verdict.json").write_text(json.dumps(v, indent=1) + "\n")
    print(json.dumps(v), flush=True)
    return 0


def _self_test() -> int:
    ok_all = True

    def check(name: str, cond: bool) -> None:
        nonlocal ok_all
        ok_all &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name)

    rng = np.random.default_rng(3)
    n = 1500
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    kl = pd.DataFrame({"ts": ts, "close": 100 * np.exp(np.cumsum(rng.normal(0, 0.005, n)))})
    cov = pd.DataFrame({"ts": ts, **{c: rng.normal(size=n) for c in COVARIATES}})

    def fake(inputs, horizon):    # a function of the context ONLY: the last 24 returns' mean/std, so any lookahead would change it
        res = []
        for i in inputs:
            r = np.diff(i["target"])[-24:]
            res.append([r.mean() - r.std(), r.mean(), r.mean() + 2 * r.std()])
        return np.array(res)

    tab = build_table(kl, cov, fake, 4, symbol="X", batch=16)
    g = pd.DatetimeIndex(tab["T"])
    check("origins sit on the 4h grid and are bar CLOSES (open + 1h)", bool((g.hour % 4 == 0).all()) and set(g) <= set(ts + pd.Timedelta(hours=1)))
    check("rows with < MIN_CONTEXT bars are NaN, not 0", bool((~tab["ok"][:5]).all()) and bool(tab.loc[~tab["ok"], list(FEATURES)].isna().all().all()))
    T = tab.loc[tab["ok"], "T"].iloc[40]
    c = context_at(kl, cov, T)
    check("context never contains a bar closing after the origin", bool(c is not None and len(c["target"]) <= CONTEXT and
          np.isclose(kl.loc[kl["ts"] + pd.Timedelta(hours=1) <= T, "close"].iloc[-1], np.exp(c["target"][-1]))))
    kl2, cov2 = kl.copy(), cov.copy()
    after = (kl2["ts"] + pd.Timedelta(hours=1)) > T
    kl2.loc[after, "close"] *= 7.0
    cov2.loc[after, list(COVARIATES)] += 100.0
    tab2 = build_table(kl2, cov2, fake, 4, symbol="X", batch=16)
    before = tab["T"] <= T
    check("planted change AFTER origin T leaves every row stamped <= T unchanged",
          np.allclose(tab.loc[before, list(FEATURES)].to_numpy(dtype=float), tab2.loc[before, list(FEATURES)].to_numpy(dtype=float), equal_nan=True))
    check("...and does change later rows (the test can see a change)", not np.allclose(tab.loc[~before, "tsfm_med"].to_numpy(dtype=float)[:30],
                                                                                    tab2.loc[~before, "tsfm_med"].to_numpy(dtype=float)[:30], equal_nan=True))
    dead = build_table(kl, cov, None, 4, symbol="X")
    check("no forecaster: features NaN, ok False (could_not_look is not a zero)", bool(dead[list(FEATURES)].isna().all().all()) and bool((~dead["ok"]).all()))
    f = features_from_quantiles(np.array([[-0.02, 0.0, 0.02], [0.0, 0.0, 0.0], [np.nan, np.nan, np.nan]]))
    check("features: symmetric -> skew 0, zero dispersion -> NaN skew, NaN in -> NaN out", f[0, 2] == 0 and np.isnan(f[1, 2]) and np.isnan(f[2]).all() and abs(f[0, 1] - 0.04) < 1e-12)
    print("self-test:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build")
    b.add_argument("--cache", default="/tmp/prop_ml_cache")
    b.add_argument("--symbols", default="ETHUSDT,SOLUSDT")
    b.add_argument("--out", required=True)
    b.add_argument("--bar-hours", type=int, default=4, dest="bar_hours")
    b.add_argument("--model", default=MODEL_ID)
    b.add_argument("--device", default=None)
    b.add_argument("--smoke", action="store_true")
    b.add_argument("--limit", type=int, default=None, help="the LAST N origins per symbol (timing probe; combine with --smoke for a short real run)")
    b.add_argument("--audit", type=int, default=12, help="rows per symbol recomputed alone and compared with the table")
    b.add_argument("--no-model", action="store_true", dest="no_model", help="plumbing only: NaN features")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if a.cmd == "build":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        return cmd_build(a)
    ap.error("a subcommand or --self-test is required")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
