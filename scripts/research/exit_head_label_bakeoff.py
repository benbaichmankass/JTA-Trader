#!/usr/bin/env python3
# wiring: research/queue/RQ-20261117-aadc-04.yaml run.command (one trainer dispatch: rows.jsonl + candles are trainer-resident)
"""LABEL family -> EXIT HEAD: does training exit-head-donchian-1h-v1's recipe on a different TARGET improve its out-of-sample
exits, in that head's own walk-forward replay on one cost stack? (orphan ml-exit-head-donchian-1h, PI-20261117-ZFRREVN5-0003)

WHY: every graded iteration of this head changed FEATURES (volume composition at lookback 500 / 250: flat), UNIVERSE (BTC, SOL,
ETH: sign flips) or POOLING (donchian-4h family: FAIL). The lever map lists `labels` and `recipe` as untested. The shipped target
`holding_pays` = 1[final_r - open_r(t) >= +0.25 R] is read off a path whose tail is shaped by the trailing stop, so it asks
"will the trail leave me >= 0.25 R better off" -- a noisy question for a chandelier exit. Two targets already carried by
rows.jsonl ask it differently:
    holding_pays_0 = 1[future_r_delta >= 0]          (does holding pay AT ALL; the 0.25 R margin removed)
    more_mfe       = 1 - peak_is_in                  (is there still > 0.25 R of NEW favourable excursion ahead; a pure
                                                      truncation observable, independent of how the trail gives it back)

WHAT IT DOES (the volcomp_exit_head_bakeoff driver; every scoring primitive imported UNMODIFIED)
  * baseline trades: live-faithful harness (exit_head_replay._load_harness -> scripts/backtest_trend.py, params from
    config/strategies.yaml, _apply_venue_cost_policy = fee + slippage + funding);
  * sequential trade-count folds (exit_head_walkforward_multifold._fold_boundaries), 7-day embargo;
  * per fold, one head PER TARGET trained by train_exit_head.train_model (unchanged hyper-parameters, the shipped FEATURES)
    on pooled rows.jsonl rows with bar_t <= fold start - embargo;
  * every OOS trade re-resolved by exit_head_replay.replay_trade with the LIVE predicate (shape below_half_r, tau 0.10, close)
    once per arm; paired d = replayed_r(arm) - replayed_r(champion) on identical trades.
An arm whose target column is absent from rows.jsonl is reported `could_not_look`, never silently dropped.

Tier-1 research tooling: writes only --json. No config, model, registry or order path.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (_REPO_ROOT, os.path.join(_REPO_ROOT, "scripts", "ml"), os.path.join(_REPO_ROOT, "scripts", "research")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

UNIT = "RQ-20261117-aadc-04"
RULE_ID = "RULE-RQ20261117-aadc-04-EXITHEAD-LABEL"
LEGS = [("trend_donchian", "BTCUSDT"), ("trend_donchian_eth", "ETHUSDT"), ("trend_donchian_sol", "SOLUSDT")]
SHAPE = {"policy": "below_half_r", "tau": 0.10, "below_r": 0.5}     # the live artifact's shape
ACTION = "close"
CHAMPION = "holding_pays"
# derived target -> (source column, function of the source value); computed on a COPY of each training row
TARGETS = {
    "holding_pays_0": ("future_r_delta", lambda v: 1 if float(v) >= 0.0 else 0),
    "more_mfe": ("peak_is_in", lambda v: 1 - int(v)),
    # RQ-20261117-aadc-10: the margin lever continued past 0 (holding pays unless the trail will cost > 0.25 R)
    "holding_pays_neg25": ("future_r_delta", lambda v: 1 if float(v) >= -0.25 else 0),
}
# HORIZON family (lane ML-PRIMARY, 2026-12-02; research/levers/ml-exit-head-donchian-1h.yaml `horizon: untested`): the champion's
# holding_pays asks "does holding to the END of the trade pay >= +0.25 R"; these ask "does holding H more bars pay >= +0.25 R"
# (value at bar age+H, else the trade's final R when it ends first). Derived from the rows already built (per-bar open_r and the
# constant per-trade final_r), so NO rows rebuild: `--derive-horizon 12,24` stamps holding_pays_h<H> in place (derive_horizon_labels).
HORIZONS = (12, 24)
TARGETS_HORIZON = {f"hor_h{h}": (f"holding_pays_h{h}", lambda v: int(v)) for h in HORIZONS}
TARGETS.update(TARGETS_HORIZON)
DEFAULT_ARMS = ("holding_pays_0", "more_mfe")   # aadc-04's registered arms
# THRESHOLD family (lane ML-PRIMARY, 2026-11-28; research/levers/ml-exit-head-donchian-1h.yaml `threshold: untested`; orphan drain):
# the champion TARGET and FEATURES, a different firing threshold `tau` on the live below_half_r policy (live tau 0.10). One knob.
THRESHOLD_ARMS = {"thr_tau05": 0.05, "thr_tau20": 0.20, "thr_tau30": 0.30}


def arm_shape(arm: str) -> dict:
    """The policy shape an arm replays with: SHAPE, with tau replaced for a THRESHOLD arm."""
    return {**SHAPE, "tau": THRESHOLD_ARMS[arm]} if arm in THRESHOLD_ARMS else SHAPE
# FEATURE family (lane ML-PRIMARY-17, 2026-11-20; research/levers/ml-exit-head-donchian-1h.yaml `features: untested` after the
# neg25 label lever closed): same champion TARGET and hyper-parameters, a different FEATURE LIST. Each arm is a pure function of
# train_exit_head.FEATURES / FEATURES_EXH, resolved at run time. Every listed column is emitted by the live
# src.runtime.exit_head_shadow._feature_row, so the replay scores each arm on the same rows the monitor would build.
FEATURE_ARMS = {
    "feat_exh": lambda base, exh: list(base) + list(exh),                                    # + M20 P4.3 exhaustion block
    "feat_no_calendar": lambda base, exh: [f for f in base if f not in ("hour_of_day", "dayofweek")],
    "feat_no_volume": lambda base, exh: [f for f in base if f != "vol_ratio_vs_entry"],
    "feat_path_only": lambda base, exh: [f for f in base if f in ("age_bars", "open_r", "mfe_r", "mae_r", "giveback_r",
                                                                   "dist_to_stop_r", "is_long")],
}
# RECIPE family (lane ML-PRIMARY, 2026-11-30; levers file `recipe: untested`): the champion TARGET, FEATURES and tau, a different
# LightGBM recipe (overrides on train_exit_head.train_model's fixed parameters). CALIBRATION family: the champion recipe fitted on
# the earliest CAL_TRAIN_SHARE of the train rows (by bar_t), then an isotonic map P(class=1) fitted on the remaining latest rows
# (so the tau gate reads a calibrated probability); it trains on fewer rows, a disclosed confound.
RECIPE_ARMS = {
    "rec_shallow": {"n_estimators": 150, "num_leaves": 7, "min_child_samples": 200},
    "rec_deep": {"n_estimators": 600, "learning_rate": 0.03, "num_leaves": 63, "min_child_samples": 20},
}
CAL_ARMS = ("cal_isotonic",)
CAL_TRAIN_SHARE = 0.8
FEATURE_COVERAGE_MIN = 0.90   # an arm whose ADDED columns are non-null on fewer rows is could_not_look (not trained)


def arm_features(teh, arm: str) -> List[str]:
    """The feature list an arm trains and replays on: the shipped FEATURES for the champion and every label arm."""
    if arm in FEATURE_ARMS:
        return FEATURE_ARMS[arm](teh.FEATURES, getattr(teh, "FEATURES_EXH", []))
    return list(teh.FEATURES)


def feature_coverage(rows: List[dict], feats: List[str], base: List[str]) -> float:
    """Share of rows on which every column the arm ADDS over the shipped list is non-null (1.0 for a pure ablation)."""
    added = [f for f in feats if f not in base]
    if not added or not rows:
        return 1.0 if rows else 0.0
    return sum(1 for r in rows if all(r.get(f) is not None for f in added)) / len(rows)


class _IsoWrapped:
    """predict_proba -> [[1-p, p]] with p the isotonic-calibrated P(class=1) of the wrapped booster."""
    def __init__(self, booster, iso):
        self.booster, self.iso = booster, iso

    def predict_proba(self, vec):
        p = float(self.iso.predict([float(self.booster.predict_proba(vec)[0][1])])[0])
        return [[1.0 - p, p]]


def _train_recipe(teh, rows: List[dict], overrides: Dict[str, Any]):
    """train_exit_head.train_model's classifier with `overrides` on its fixed parameters (its matrix() reads teh.FEATURES)."""
    import lightgbm as lgb
    X, y = teh.matrix(rows)
    params = dict(n_estimators=300, learning_rate=0.05, num_leaves=31, min_child_samples=50, subsample=0.9,
                  colsample_bytree=0.9, reg_lambda=1.0, random_state=7, verbose=-1)
    params.update(overrides)
    clf = lgb.LGBMClassifier(**params)
    clf.fit(X, y)
    return clf


def _train_calibrated(teh, rows: List[dict]):
    """Champion recipe on the earliest CAL_TRAIN_SHARE of rows by bar_t; isotonic P(class=1) on the rest. None if a split is one-class."""
    from sklearn.isotonic import IsotonicRegression
    ordered = sorted(rows, key=lambda r: float(r.get("bar_t", 0)))
    k = int(len(ordered) * CAL_TRAIN_SHARE)
    fit, cal = ordered[:k], ordered[k:]
    if len({int(r[CHAMPION]) for r in fit}) < 2 or len({int(r[CHAMPION]) for r in cal}) < 2:
        return None
    booster = teh.train_model(fit)
    X, y = teh.matrix(cal)
    p = [float(v) for v in booster.predict_proba(X)[:, 1]]
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(p, [int(v) for v in y])
    return _IsoWrapped(booster, iso)


def train_with_features(teh, rows: List[dict], feats: List[str], arm: str = CHAMPION):
    """train_exit_head.train_model on `feats` (its matrix() reads the module global FEATURES); the global is restored."""
    saved = teh.FEATURES
    teh.FEATURES = list(feats)
    try:
        if arm in RECIPE_ARMS:
            return _train_recipe(teh, rows, RECIPE_ARMS[arm])
        if arm in CAL_ARMS:
            return _train_calibrated(teh, rows)
        return teh.train_model(rows)
    finally:
        teh.FEATURES = saved
N_OOS_MIN = 300
PASS_DR = 0.01
Z_DEFLATED = 2.241   # two-sided Bonferroni over the 2 label arms (alpha 0.05 / 2 -> z 2.241)


def _epoch(v: Any) -> Optional[int]:
    import pandas as pd
    try:
        return int(pd.Timestamp(v).tz_localize("UTC").timestamp()) if pd.Timestamp(v).tzinfo is None \
            else int(pd.Timestamp(v).timestamp())
    except Exception:  # noqa: BLE001  # allow-silent: an unparseable stamp is returned as None and the row is skipped by the caller
        return None


PEAK_EPS_R = 0.25   # scripts/ml/build_exit_head_dataset.py HOLDING_PAYS_R, the eps its peak_is_in pass uses


def derive_peak_is_in(rows: List[dict]) -> Dict[str, Any]:
    """D8 more_mfe (RQ-20261119-a10d-06): stamp peak_is_in on rows built before the builder's second pass existed, IN PLACE,
    with the builder's own definition (build_exit_head_dataset.py, "M20 P4.2 label"): per trade, final MFE = the running
    mfe_r at the trade's last bar (the builder emits one row per bar of the hold and mfe_r is a running max, so it is the
    trade's max mfe_r); peak_is_in = 1 iff final MFE - mfe_r(t) <= 0.25 R. A truncation observable from the row's own trade,
    no barrier re-simulation. Rows that already carry peak_is_in are left untouched; rows without trade_key or mfe_r are
    left without it (could_not_look, never imputed). Returns the counts so the result can say where the label came from."""
    final: Dict[str, float] = {}
    for r in rows:
        k, m = r.get("trade_key"), r.get("mfe_r")
        if k is None or m is None:
            continue
        final[k] = max(final.get(k, float("-inf")), float(m))
    had = derived = missing = 0
    for r in rows:
        if r.get("peak_is_in") is not None:
            had += 1
            continue
        k, m = r.get("trade_key"), r.get("mfe_r")
        if k is None or m is None or k not in final:
            missing += 1
            continue
        fmd = final[k] - float(m)
        r["future_mfe_delta"] = round(fmd, 4)
        r["peak_is_in"] = 1 if fmd <= PEAK_EPS_R else 0
        derived += 1
    return {"rows": len(rows), "already_labelled": had, "derived": derived, "not_derivable": missing, "trades": len(final)}


def derive_horizon_labels(rows: List[dict], horizons=HORIZONS) -> Dict[str, Any]:
    """Stamp holding_pays_h<H> (and future_r_delta_h<H>) IN PLACE: per trade (trade_key), v = open_r at age_bars + H when that bar exists,
    else the trade's final_r (the trade ended inside the horizon, exactly the champion's label there); label = 1 iff v - open_r(t) >=
    +0.25 R (build_exit_head_dataset.HOLDING_PAYS_R). Rows lacking trade_key, age_bars, open_r or final_r are left without the label
    (could_not_look, never imputed); rows already carrying the column are untouched. Returns counts for the result."""
    path: Dict[str, Dict[int, float]] = {}
    for r in rows:
        k, a, m = r.get("trade_key"), r.get("age_bars"), r.get("open_r")
        if k is None or a is None or m is None:
            continue
        path.setdefault(k, {})[int(a)] = float(m)
    out: Dict[str, Any] = {"rows": len(rows), "trades": len(path), "horizons": {}}
    for h in horizons:
        col, dcol = f"holding_pays_h{h}", f"future_r_delta_h{h}"
        had = derived = missing = 0
        for r in rows:
            if r.get(col) is not None:
                had += 1
                continue
            k, a, m, fr = r.get("trade_key"), r.get("age_bars"), r.get("open_r"), r.get("final_r")
            if k is None or a is None or m is None or fr is None or k not in path:
                missing += 1
                continue
            v = path[k].get(int(a) + h, float(fr))
            delta = v - float(m)
            r[dcol] = round(delta, 4)
            r[col] = 1 if delta >= PEAK_EPS_R else 0
            derived += 1
        out["horizons"][str(h)] = {"already_labelled": had, "derived": derived, "not_derivable": missing}
    return out


PEAK_MIN_DERIVABLE = 0.90   # a10d-06: below this share of rows labelled, more_mfe is could_not_look (INDETERMINATE)


def peak_derivable_share(src: Dict[str, Any]) -> float:
    return (src["already_labelled"] + src["derived"]) / src["rows"] if src.get("rows") else 0.0


def with_target(rows: List[dict], arm: str) -> Optional[List[dict]]:
    """Copies of `rows` carrying the arm's target under train_exit_head.TARGET's name; None if the source column is absent."""
    if arm == CHAMPION or arm in FEATURE_ARMS or arm in THRESHOLD_ARMS or arm in RECIPE_ARMS or arm in CAL_ARMS:
        return rows
    src, fn = TARGETS[arm]
    have = [r for r in rows if r.get(src) is not None]
    if not have:
        return None
    return [{**r, CHAMPION: fn(r[src])} for r in have]


def paired(d: List[float], z: float = 1.96) -> Dict[str, Any]:
    n = len(d)
    if n < 2:
        return {"n": n, "mean": (d[0] if n else None), "se": None, "ci": None, "z": z}
    m = sum(d) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in d) / (n - 1))
    se = sd / math.sqrt(n)
    return {"n": n, "mean": round(m, 5), "se": round(se, 5), "ci": [round(m - z * se, 5), round(m + z * se, 5)], "z": z}


def judge(arm_d: Dict[str, List[float]], z: float = None, pass_dr: float = None) -> Dict[str, Any]:
    """RULE-RQ20261117-aadc-04 (registered before any run). Per arm: paired d vs champion, CI at Z_DEFLATED.
    PASS iff some arm has n >= N_OOS_MIN, mean >= PASS_DR and CI lower > 0 (chosen = highest mean among those).
    FAIL iff every arm is measured (n >= N_OOS_MIN) and every CI upper < PASS_DR. INDETERMINATE otherwise."""
    z = Z_DEFLATED if z is None else z
    pass_dr = PASS_DR if pass_dr is None else pass_dr
    stats = {a: paired(d, z) for a, d in arm_d.items()}
    measured = {a: s for a, s in stats.items() if s["n"] >= N_OOS_MIN and s["ci"] is not None}
    winners = [a for a, s in measured.items() if s["mean"] >= pass_dr and s["ci"][0] > 0]
    if winners:
        best = max(winners, key=lambda a: measured[a]["mean"])
        return {"verdict": "pass", "chosen": best, "why": f"{best} - champion {measured[best]['mean']:+.4f} R/trade, "
                f"deflated CI LB {measured[best]['ci'][0]:+.4f} > 0", "arms": stats}
    if measured and len(measured) == len(stats) and all(s["ci"][1] < pass_dr for s in measured.values()):
        return {"verdict": "fail", "chosen": None, "why": "every arm's deflated CI upper bound < +0.01 R/trade",
                "arms": stats}
    return {"verdict": "indeterminate", "chosen": None,
            "why": "an arm is below n_oos or between the pass bar and the fail floor", "arms": stats}


def _leg_backtest(strategy: str, symbol: str, a, harness, conf) -> Dict[str, Any]:
    """The leg's live-faithful harness trades on its candles: {df, ordered, candle_source} or a producer_failed row."""
    cfg = conf.get("strategies", conf).get(strategy)
    if not isinstance(cfg, dict):
        return {"leg": strategy, "read_state": "producer_failed", "why": f"no strategy {strategy!r} in config"}
    path, resample = None, None
    if a.candles_dir:
        cand = [os.path.join(a.candles_dir, f"{symbol}_{a.timeframe}.csv"), os.path.join(a.candles_dir, f"{symbol}.csv")]
        path = next((c for c in cand if os.path.exists(c)), None)
    if path is None:
        from scripts.ops import backtest_data_source
        res = backtest_data_source.resolve_or_refuse(symbol, a.timeframe, None)
        if not res.ok:
            return {"leg": strategy, "read_state": "producer_failed",
                    "why": backtest_data_source.refusal_message(res, harness="exit_head_label_bakeoff.py", legacy_default=None)}
        path, resample = res.path, res.resample
    from scripts.ops.backtest_data_source import load_resolved_frame
    df = load_resolved_frame(harness, path, resample)   # honour the resolver's grain (5m/15m file -> the leg's tf)
    trades: List[Any] = []
    import tempfile
    from pathlib import Path as _P

    import exit_head_leg_run as LR
    # family dispatch (D7 v3 build B3): donchian = the call this function always made; pullback = the leg's own config via the pullback CLI mapping
    with tempfile.TemporaryDirectory(prefix="exithead_leg_") as _td:
        LR.run_leg(strategy, cfg, symbol, a.timeframe, _P(path), _P(_td) / "emit.jsonl", trades, harness=harness, df=df)
    ordered = sorted(trades, key=lambda t: t.entry_time)
    return {"df": df, "ordered": ordered, "candle_source": {"path": str(path), "resampled_to": resample, "bars": len(df)}}


def run_leg(strategy: str, symbol: str, rows: List[dict], arms: List[str], a, harness, conf) -> Dict[str, Any]:
    import exit_head_walkforward_multifold as MF
    import train_exit_head as teh
    from exit_head_replay import replay_trade

    bt = _leg_backtest(strategy, symbol, a, harness, conf)
    if bt.get("read_state") == "producer_failed":
        return bt
    df, ordered = bt["df"], bt["ordered"]
    path, resample = bt["candle_source"]["path"], bt["candle_source"]["resampled_to"]
    fold_defs, block_n = MF._fold_boundaries([_epoch(t.entry_time) for t in ordered], a.num_folds)
    emb = a.embargo_days * 86400
    folds, recs = [], []
    for fd in fold_defs:
        test = ordered[fd["test_start_idx"]:fd["test_end_idx"]]
        cut = fd["test_start_ts"] - emb
        train = [r for r in rows if float(r.get("bar_t", 0)) <= cut]
        f = {"fold_index": fd["index"], "n_test_trades": len(test), "train_rows_n": len(train)}
        if len(test) < MF.MIN_FOLD_TEST_N or len(train) < MF._MIN_FOLD_TRAIN_ROWS:
            f.update({"read_state": "unestablishable", "reason": f"test n {len(test)} / train rows {len(train)} under floor"})
            folds.append(f)
            continue
        per_arm: Dict[str, List[dict]] = {}
        for arm in arms:
            tr = with_target(train, arm)
            if tr is None or len({int(r[CHAMPION]) for r in tr}) < 2:
                continue
            feats = arm_features(teh, arm)
            if feature_coverage(tr, feats, teh.FEATURES) < FEATURE_COVERAGE_MIN:
                continue   # could_not_look: the added columns are absent from these rows; never trained on NaN
            booster = train_with_features(teh, tr, feats, arm)
            if booster is None:
                continue   # could_not_look: a calibration split was one-class
            art = {"features": feats, "shape": arm_shape(arm)}

            def predict(vec, _b=booster):
                # provenance: predict_proba — P(class=1) (was .predict = the class label, fixed 2026-11-18) of the binary booster for this arm's target (holding_pays-shaped)
                return float(_b.predict_proba(vec)[0][1])  # P(class=1); .predict would be the 0/1 class label
            per_arm[arm] = [replay_trade(df, t, art, predict, ACTION, lookback=a.lookback) for t in test]
        if CHAMPION not in per_arm:
            f.update({"read_state": "unestablishable", "reason": "champion did not train"})
            folds.append(f)
            continue
        for i, t in enumerate(test):
            recs.append({"leg": strategy, "fold": fd["index"], "baseline_r": float(t.r_multiple),
                         **{f"r_{arm}": float(per_arm[arm][i]["replayed_r"]) for arm in per_arm},
                         **{f"fired_{arm}": bool(per_arm[arm][i]["exit_head_fired"]) for arm in per_arm}})
        f.update({"read_state": "measured", "arms_trained": sorted(per_arm),
                  "n_fired": {arm: sum(1 for r in per_arm[arm] if r["exit_head_fired"]) for arm in per_arm}})
        folds.append(f)
        print(json.dumps({"leg": strategy, **{k: f[k] for k in ("fold_index", "n_test_trades", "n_fired")}}), flush=True)
    return {"leg": strategy, "symbol": symbol, "candle_source": {"path": str(path), "resampled_to": resample, "bars": len(df)}, "read_state": "measured" if recs else "unestablishable",
            "n_total_trades": len(ordered), "block_n": block_n, "folds": folds, "records": recs}


def _bar_hours(tf: str) -> float:
    """'1h' -> 1.0, '4h' -> 4.0, '15m' -> 0.25 (the replay's bar length, for funding on the actual hold)."""
    tf = str(tf).strip().lower()
    return float(tf[:-1]) / 60.0 if tf.endswith("m") else float(tf[:-1]) if tf.endswith("h") else float(tf[:-1]) * 24.0


def trade_cost_r(entry: float, risk: float, cost: Optional[Dict[str, Any]], hold_bars: float, bar_h: float,
                 extra_bps: float = 0.0) -> Optional[float]:
    """Full cost of ONE round trip in R (EXITHEAD-NETCOST, D7 v3 build B2; docs/research/d7-active-management-diagnosis-
    2026-11-28.md): (fee + slippage round trip + ``extra_bps``) on notional, plus funding per window over the ACTUAL hold,
    converted to R by notional / risk (1 R = the stop distance per unit, notional per unit = entry). ``cost`` is the venue
    cost policy dict exit_head_replay._apply_venue_cost_policy returns; None (or a non-positive risk) = not computable."""
    if not cost or not risk or risk <= 0 or not entry:
        return None
    bps = float(cost.get("fee_bps_roundtrip", 0.0)) + float(cost.get("slippage_bps_roundtrip", 0.0)) + float(extra_bps)
    win = float(cost.get("funding_window_hours") or 8.0)
    fund = float(cost.get("funding_bps_per_window", 0.0)) * max(0.0, float(hold_bars)) * bar_h / win
    return (bps + fund) / 1e4 * float(entry) / float(risk)


def _cost_fn(costs: Dict[str, Dict[str, Any]], bar_h: float, extra_bps: float):
    """(symbol, trade, hold_bars, early) -> cost in R; an early market exit by a head (or the random control) pays
    ``extra_bps`` on top (it replaces the declared bracket exit), the declared exit never does. ``early`` may be a float
    weight in [0, 1]: the share of the position that left early (partial50 = 0.5)."""
    def fn(sym: str, t, hold_bars: float, early) -> Optional[float]:
        return trade_cost_r(float(t.entry), float(t.risk), costs.get(sym), hold_bars, bar_h, extra_bps * float(early))
    return fn


# D7 v3 build B1 (docs/research/d7-active-management-diagnosis-2026-11-28.md § 3): the SAME head signal (or random age)
# applied as an action that KEEPS the position open. "close" is the D8 exit-now replay, unchanged.
ACTION_MODES = ("close", "partial50", "be_tighten")


def apply_action(mode: str, df, t, i: int) -> tuple:
    """The trade's R under ``mode`` acted at bar ``i`` (entry_index < i <= exit_index), from the candles and the declared
    trade alone. Returns (r, hold_bars for funding, early-exit weight for the extra-bps charge).
    - close: exit the whole position at bar i's close (the exit-now replay).
    - partial50: half exits at bar i's close, the other half rides the declared exit (its rules do not depend on size).
      Fee + slippage are proportional to notional, so the total round-trip cost is unchanged; funding is the average hold.
    - be_tighten: the stop moves to the entry price at bar i's close. A later bar (i+1 .. exit_index) that reaches entry
      exits there (at the bar's open when it gaps past entry); otherwise the declared exit stands. Valid because a bar
      before exit_index that reaches entry proves the declared trail was at or below entry (else the trade had already
      exited), and on the exit bar a declared loss (r < 0) means the price crossed entry first or gapped through it."""
    is_long = t.direction == "long"
    risk, entry = float(t.risk), float(t.entry)
    hold_decl = int(t.exit_index) - int(t.entry_index)
    if mode == "close":
        close = float(df["close"].iloc[i])
        return ((close - entry) if is_long else (entry - close)) / risk, i - int(t.entry_index), 1.0
    if mode == "partial50":
        close = float(df["close"].iloc[i])
        r_i = ((close - entry) if is_long else (entry - close)) / risk
        return 0.5 * r_i + 0.5 * float(t.r_multiple), 0.5 * (i - int(t.entry_index)) + 0.5 * hold_decl, 0.5
    if mode == "be_tighten":
        last = int(t.exit_index)
        for j in range(i + 1, last + 1):
            o, lo, hi = float(df["open"].iloc[j]), float(df["low"].iloc[j]), float(df["high"].iloc[j])
            touched = lo <= entry if is_long else hi >= entry
            if not touched or (j == last and float(t.r_multiple) >= 0):
                continue
            gap = (o < entry) if is_long else (o > entry)
            r = (((o - entry) if is_long else (entry - o)) / risk) if gap else 0.0
            return max(r, float(t.r_multiple)) if j == last else r, j - int(t.entry_index), 1.0
        return float(t.r_multiple), hold_decl, 0.0
    raise ValueError(f"unknown action mode {mode!r} (one of {ACTION_MODES})")


def run_pooled(legs: List[tuple], rows: List[dict], arms: List[str], a, conf) -> List[Dict[str, Any]]:
    """POOLED calendar folds across legs (COMPUTE-FILL-W48, 2026-11-25; plan node P2-PR1125-D8-exit-now-powered: the D8
    exit head on a WIDENED POOLED corpus). Per-leg folding (run_leg) needs >= MIN_FOLD_TEST_N (64) test trades per fold per
    leg, i.e. ~6 x 64 trades per leg: a 4h donchian twin holds ~100-200 trades over 2020-2026, so a wide 4h universe
    graded per leg yields ZERO measured folds. Here every leg's trades (same harness call as run_leg) are pooled, sorted by
    entry time and cut by exit_head_walkforward_multifold._fold_boundaries on the POOLED entry times; per fold ONE head per
    arm is trained on rows with bar_t <= fold start - embargo (the rows are already pooled), and every test trade is
    replayed on ITS OWN symbol's candles. Floors are unchanged (64 test trades, 500 train rows per fold). Costs: the
    replay's delta is on gross r_multiple exactly as in run_leg (the trade loop reads no cost term); since B2 each record
    also carries risk_bps, both arms' holds and per-arm costs, and random_control.net grades the same draws net of cost."""
    import exit_head_walkforward_multifold as MF
    import train_exit_head as teh
    from exit_head_replay import _apply_venue_cost_policy, _load_harness, replay_trade

    pool, out_legs, costs = [], [], {}
    bar_h = _bar_hours(getattr(a, "timeframe", "1h"))
    extra_bps = float(getattr(a, "head_close_extra_bps", 0.0) or 0.0)
    cfn = _cost_fn(costs, bar_h, extra_bps)
    mode = getattr(a, "action_mode", "close") or "close"
    head_arm = getattr(a, "control_arm", None) or CHAMPION   # the head under test for the random control and the judge
    for strategy, symbol in legs:
        harness = _load_harness()
        costs[symbol] = _apply_venue_cost_policy(harness, symbol)
        bt = _leg_backtest(strategy, symbol, a, harness, conf)
        if bt.get("read_state") == "producer_failed":
            out_legs.append(bt)
            continue
        out_legs.append({"leg": strategy, "symbol": symbol, "candle_source": bt["candle_source"], "read_state": "pooled",
                         "n_total_trades": len(bt["ordered"])})
        pool += [(_epoch(t.entry_time), strategy, symbol, bt["df"], t) for t in bt["ordered"]]
    pool.sort(key=lambda x: x[0])
    fold_defs, block_n = MF._fold_boundaries([x[0] for x in pool], a.num_folds) if pool else ([], 0)
    emb = a.embargo_days * 86400
    folds, recs, ctl_folds, ctl_net_folds = [], [], [], []
    for fd in fold_defs:
        test = pool[fd["test_start_idx"]:fd["test_end_idx"]]
        cut = fd["test_start_ts"] - emb
        train = [r for r in rows if float(r.get("bar_t", 0)) <= cut]
        f = {"fold_index": fd["index"], "n_test_trades": len(test), "train_rows_n": len(train),
             "test_symbols": len({x[2] for x in test})}
        if len(test) < MF.MIN_FOLD_TEST_N or len(train) < MF._MIN_FOLD_TRAIN_ROWS:
            f.update({"read_state": "unestablishable", "reason": f"test n {len(test)} / train rows {len(train)} under floor"})
            folds.append(f)
            continue
        per_arm: Dict[str, List[dict]] = {}
        for arm in arms:
            tr = with_target(train, arm)
            if tr is None or len({int(r[CHAMPION]) for r in tr}) < 2:
                continue
            feats = arm_features(teh, arm)
            if feature_coverage(tr, feats, teh.FEATURES) < FEATURE_COVERAGE_MIN:
                continue
            booster = train_with_features(teh, tr, feats, arm)
            if booster is None:
                continue   # could_not_look: a calibration split was one-class
            art = {"features": feats, "shape": arm_shape(arm)}

            def predict(vec, _b=booster):
                # provenance: predict_proba — P(class=1) of the binary booster for this arm's target (as run_leg)
                return float(_b.predict_proba(vec)[0][1])
            per_arm[arm] = [replay_trade(x[3], x[4], art, predict, ACTION, lookback=a.lookback) for x in test]
        if CHAMPION not in per_arm:
            f.update({"read_state": "unestablishable", "reason": "champion did not train"})
            folds.append(f)
            continue
        for i, x in enumerate(test):
            t = x[4]
            hold_decl = int(t.exit_index) - int(t.entry_index)
            rec = {"leg": x[1], "symbol": x[2], "fold": fd["index"], "baseline_r": float(t.r_multiple),
                   **{f"r_{arm}": float(per_arm[arm][i]["replayed_r"]) for arm in per_arm},
                   **{f"fired_{arm}": bool(per_arm[arm][i]["exit_head_fired"]) for arm in per_arm},
                   # B2 (EXITHEAD-NETCOST): what a net-of-cost grade needs, persisted per trade
                   "risk_bps": (round(float(t.risk) / float(t.entry) * 1e4, 3) if t.entry else None),
                   "hold_bars_declared": hold_decl, "cost_baseline_r": cfn(x[2], t, hold_decl, False)}
            for arm in per_arm:
                pr = per_arm[arm][i]
                if pr.get("exit_head_fired"):
                    r_a, hb, w = apply_action(mode, x[3], t, int(pr["exit_bar_index"]))
                    rec[f"r_{arm}"] = float(r_a)        # == the replay's replayed_r when mode is 'close'
                else:
                    hb, w = hold_decl, 0.0
                rec[f"hold_bars_{arm}"] = hb
                rec[f"cost_r_{arm}"] = cfn(x[2], t, hb, w)
            recs.append(rec)
        f.update({"read_state": "measured", "arms_trained": sorted(per_arm),
                  "n_fired": {arm: sum(1 for r in per_arm[arm] if r["exit_head_fired"]) for arm in per_arm}})
        if a.random_control > 0 and head_arm in per_arm:
            ctl_folds.append(_causal_random_fold(test, per_arm[head_arm], a.random_control, seed=1000 + fd["index"],
                                                 mode=mode))
            # the SAME draws (same seed) priced net of cost: a random early close also saves funding and pays extra_bps
            ctl_net_folds.append(_causal_random_fold(test, per_arm[head_arm], a.random_control, seed=1000 + fd["index"],
                                                     cost_fn=cfn, mode=mode))
        folds.append(f)
        print(json.dumps({"pooled": True, **{k: f[k] for k in ("fold_index", "n_test_trades", "n_fired")}}), flush=True)
    pooled = {"leg": "POOLED", "symbol": "*", "read_state": "measured" if recs else "unestablishable",
              "n_total_trades": len(pool), "block_n": block_n, "folds": folds, "records": recs}
    if a.random_control > 0 and recs and ctl_folds and all(f"r_{head_arm}" in r for r in recs):
        pooled["random_control"] = (_causal_random_summary(recs, ctl_folds, a.random_control, arm=head_arm)
                                    | {"action_mode": mode, "head_arm": head_arm})
        net = _causal_random_summary_net(recs, ctl_net_folds, a.random_control, arm=head_arm)
        if net is not None:
            pooled["random_control"]["net"] = net | {"head_close_extra_bps": extra_bps, "bar_hours": bar_h,
                                                     "cost_basis": {k: costs[k] for k in sorted(costs)}}
    out_legs.append(pooled)
    return out_legs


def _causal_random_fold(test: list, champ: List[dict], draws: int, seed: int, cost_fn=None, mode: str = "close") -> List[float]:
    """CAUSAL matched random-exit control for one fold (the AM v2 lesson: c7e3-05's control placed actions with exit-time
    knowledge, docs/reviews/2026-11-25-weekly-walkthrough.md). Each draw picks as many test trades as the champion head
    closed in this fold; each picked trade gets an age k sampled from the head's close AGES in this fold (a fold-level
    distribution, no per-trade information) and the rule 'close at bar age k if still open' -- decided before the trade
    runs, so a trade that ends before age k keeps its declared exit. Returns, per draw, the summed dR (random minus declared).
    With ``cost_fn`` (B2) each early close is priced net: dR - (cost of the shorter hold + extra bps - declared cost); the
    rng sequence is identical, so the same seed gives the same draws gross and net."""
    rng = random.Random(seed)
    ages = [int(r["exit_bar_index"]) - (x[4].entry_index + 1) for x, r in zip(test, champ) if r.get("exit_head_fired")]
    if not ages:
        return [0.0] * draws
    k_fire = len(ages)
    sums = []
    for _ in range(draws):
        tot = 0.0
        for j in rng.sample(range(len(test)), min(k_fire, len(test))):
            _ts, _leg, _sym, df, t = test[j]
            i = t.entry_index + 1 + rng.choice(ages)
            if i <= t.exit_index:
                r, hb, w = apply_action(mode, df, t, i)      # B1: the same action the head takes, at a random age
                d = r - float(t.r_multiple)
                if cost_fn is not None:
                    c_new = cost_fn(_sym, t, hb, w)
                    c_old = cost_fn(_sym, t, int(t.exit_index) - int(t.entry_index), False)
                    d -= (c_new - c_old) if (c_new is not None and c_old is not None) else 0.0
                tot += d
        sums.append(tot)
    return sums


def _folds_positive(recs: List[dict], arm: str, net: bool = False) -> Dict[str, int]:
    """Per pooled fold, is the head-under-test's mean dR (net of cost when ``net``) > 0? {"positive": k, "folds": n}."""
    by: Dict[Any, List[float]] = {}
    for r in recs:
        d = (r[f"r_{arm}"] - r["baseline_r"]) if not net else \
            ((r[f"r_{arm}"] - r[f"cost_r_{arm}"]) - (r["baseline_r"] - r["cost_baseline_r"]))
        by.setdefault(r.get("fold"), []).append(d)
    return {"positive": sum(1 for v in by.values() if v and sum(v) / len(v) > 0), "folds": len(by)}


def _quantiles(ctl: List[float]) -> Dict[str, float]:
    """Upper quantiles of the sorted control distribution a judge may gate on (0.95 default; 0.975 = Sidak for 2 arms)."""
    q = lambda p: ctl[min(len(ctl) - 1, int(p * len(ctl)))]   # noqa: E731
    return {k: round(q(float(k)), 5) for k in ("0.95", "0.975", "0.99")}


def _causal_random_summary(recs: List[dict], ctl_folds: List[List[float]], draws: int, arm: str = CHAMPION) -> Dict[str, Any]:
    """Head mean dR per trade (the head-under-test replay minus declared, every OOS trade) vs the causal control's distribution."""
    n = len(recs)
    head = sum(r[f"r_{arm}"] - r["baseline_r"] for r in recs) / n
    ctl = sorted(sum(f[d] for f in ctl_folds) / n for d in range(draws))
    q = lambda p: ctl[min(len(ctl) - 1, int(p * len(ctl)))]   # noqa: E731
    return {"n_oos": n, "draws": draws, "head_mean_dr_per_trade": round(head, 5), "control_p50": round(q(0.5), 5),
            "control_p95": round(q(0.95), 5), "head_beats_share": round(sum(1 for c in ctl if head > c) / len(ctl), 4),
            "control_quantiles": _quantiles(ctl), "folds_positive": _folds_positive(recs, arm),
            "design": "causal: per fold, matched count of trades closed at an age drawn from the head's fold-level close ages; "
                      "a trade shorter than the age keeps its declared exit"}


def _causal_random_summary_net(recs: List[dict], ctl_folds: List[List[float]], draws: int,
                               arm: str = CHAMPION) -> Optional[Dict[str, Any]]:
    """B2: the head's mean NET dR per trade ((champion replay - its cost) - (declared - declared cost)) vs the same causal
    draws priced net. None when any record lacks a cost (a symbol with no cost basis), so a partial net grade never exists."""
    if not recs or not ctl_folds or any(r.get("cost_baseline_r") is None or r.get(f"cost_r_{arm}") is None for r in recs):
        return None
    n = len(recs)
    head = sum((r[f"r_{arm}"] - r[f"cost_r_{arm}"]) - (r["baseline_r"] - r["cost_baseline_r"]) for r in recs) / n
    ctl = sorted(sum(f[d] for f in ctl_folds) / n for d in range(draws))
    q = lambda p: ctl[min(len(ctl) - 1, int(p * len(ctl)))]   # noqa: E731
    fired = sum(1 for r in recs if r.get(f"fired_{arm}"))
    return {"n_oos": n, "draws": draws, "head_mean_net_dr_per_trade": round(head, 5), "control_p50": round(q(0.5), 5),
            "control_p95": round(q(0.95), 5), "head_beats_share": round(sum(1 for c in ctl if head > c) / len(ctl), 4),
            "head_fire_share": round(fired / n, 4), "control_quantiles": _quantiles(ctl),
            "folds_positive": _folds_positive(recs, arm, net=True),
            "mean_cost_baseline_r": round(sum(r["cost_baseline_r"] for r in recs) / n, 5),
            "mean_cost_head_r": round(sum(r[f"cost_r_{arm}"] for r in recs) / n, 5),
            "descriptive_robustness": _robustness(recs, arm)}


def _robustness(recs: List[dict], arm: str) -> Dict[str, Any]:
    """DESCRIPTIVE only (never a verdict input; f4d8-01 re-run): median / 5%-trimmed / 1%-winsorised mean of the per-trade NET dR,
    the mean on trades where the head fired and where it did not (those are exactly 0 by construction), and the share of the
    total net dR carried by the top 1% of trades by |dR|."""
    d = sorted((r[f"r_{arm}"] - r[f"cost_r_{arm}"]) - (r["baseline_r"] - r["cost_baseline_r"]) for r in recs)
    n = len(d)
    k5, k1 = int(n * 0.05), int(n * 0.01)
    trimmed = d[k5:n - k5] or d
    wins = [min(max(x, d[k1]), d[n - 1 - k1]) for x in d]
    fired = [(r[f"r_{arm}"] - r[f"cost_r_{arm}"]) - (r["baseline_r"] - r["cost_baseline_r"]) for r in recs if r.get(f"fired_{arm}")]
    tot = sum(d)
    top = sorted(d, key=abs, reverse=True)[:max(1, k1)]
    return {"n": n, "mean": round(tot / n, 5), "median": round(d[n // 2], 5), "trimmed5_mean": round(sum(trimmed) / len(trimmed), 5),
            "winsor1_mean": round(sum(wins) / n, 5), "fired_n": len(fired),
            "fired_mean": round(sum(fired) / len(fired), 5) if fired else None,
            "top1pct_share_of_total": round(sum(top) / tot, 4) if tot else None,
            "share_trades_positive": round(sum(1 for x in d if x > 0) / n, 4),
            "share_trades_negative": round(sum(1 for x in d if x < 0) / n, 4)}


def main(argv: Optional[List[str]] = None) -> int:
    global FEATURE_COVERAGE_MIN
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rows", default="datasets-out/exit_head/1h/donchian/rows.jsonl")
    ap.add_argument("--timeframe", default="1h")
    ap.add_argument("--legs", default=",".join(f"{s}:{y}" for s, y in LEGS))
    ap.add_argument("--num-folds", type=int, default=5)
    ap.add_argument("--embargo-days", type=float, default=7.0)
    ap.add_argument("--lookback", type=int, default=500)
    ap.add_argument("--candles-dir", default=None, help="local override: <dir>/<SYM>_<tf>.csv instead of the trainer resolver")
    ap.add_argument("--arms", default=",".join(DEFAULT_ARMS), help=f"label arms vs the champion, from {sorted(TARGETS)}; 'none' = feature arms only")
    ap.add_argument("--feature-arms", default="", help=f"feature arms vs the champion (champion target), from {sorted(FEATURE_ARMS)}")
    ap.add_argument("--coverage-min", type=float, default=FEATURE_COVERAGE_MIN,
                    help="minimum non-null share of a feature arm's ADDED columns on the training rows (default 0.90 = every earlier unit); "
                         "below it the arm is could_not_look and not trained. A unit that lowers it registers the value before the run")
    ap.add_argument("--threshold-arms", default="", help=f"threshold arms vs the champion (champion target + features), from {sorted(THRESHOLD_ARMS)}")
    ap.add_argument("--recipe-arms", default="", help=f"LightGBM-recipe and calibration arms vs the champion (champion target+features+tau), from {sorted(RECIPE_ARMS) + list(CAL_ARMS)}")
    ap.add_argument("--unit", default=UNIT)
    ap.add_argument("--exclude-train-symbol", action="append", default=[],
                    help="drop rows.jsonl rows of this symbol from every fold's training (a held-out-symbol read); repeatable")
    ap.add_argument("--z", type=float, default=Z_DEFLATED, help="CI z for the judge (default the aadc-04 deflated 2.241)")
    ap.add_argument("--pass-dr", type=float, default=PASS_DR, help="pass bar in R/trade (default +0.01)")
    ap.add_argument("--derive-horizon", dest="derive_horizon", default="",
                    help="stamp holding_pays_h<H> from trade_key + age_bars + open_r + final_r for each H in this CSV (e.g. 12,24); needed by the hor_h<H> label arms")
    ap.add_argument("--derive-peak-is-in", action="store_true",
                    help="RQ-20261119-a10d-06: stamp peak_is_in from trade_key + mfe_r on rows that predate the builder's pass")
    ap.add_argument("--rule-id", default=RULE_ID)
    ap.add_argument("--registered-at", default="2026-11-17", help="the unit's decision_rule.registered_at (default aadc-04/-11's)")
    ap.add_argument("--json", dest="json_out", required=False)
    ap.add_argument("--random-control", type=int, default=0,
                    help="with --pool-folds: draws of the CAUSAL matched random-exit control (0 = off)")
    ap.add_argument("--pool-folds", action="store_true",
                    help="calendar folds on the POOLED entry times of every leg (run_pooled), not per leg")
    ap.add_argument("--head-close-extra-bps", dest="head_close_extra_bps", type=float, default=0.0,
                    help="pooled mode (B2): extra bps charged on every head / random early close on top of the venue cost policy")
    ap.add_argument("--control-arm", dest="control_arm", default=None,
                    help="pooled mode: the head under test for the causal random control and the exit_now judge (default the champion)")
    ap.add_argument("--action-mode", dest="action_mode", choices=ACTION_MODES, default="close",
                    help="pooled mode (B1): what a head fire (and each causal random draw) does: close all, partial50, be_tighten")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if not a.json_out:
        ap.error("--json is required")
    if not 0.0 < a.coverage_min <= 1.0:
        ap.error("--coverage-min must be in (0, 1]")
    FEATURE_COVERAGE_MIN = a.coverage_min
    label_arms = [] if a.arms.strip().lower() == "none" else [x for x in a.arms.split(",") if x]
    unknown = [x for x in label_arms if x not in TARGETS]
    if unknown:
        ap.error(f"unknown arm(s) {unknown}; known {sorted(TARGETS)}")
    feat_arms = [x for x in a.feature_arms.split(",") if x]
    unknown_f = [x for x in feat_arms if x not in FEATURE_ARMS]
    if unknown_f:
        ap.error(f"unknown feature arm(s) {unknown_f}; known {sorted(FEATURE_ARMS)}")
    thr_arms = [x for x in a.threshold_arms.split(",") if x]
    unknown_t = [x for x in thr_arms if x not in THRESHOLD_ARMS]
    if unknown_t:
        ap.error(f"unknown threshold arm(s) {unknown_t}; known {sorted(THRESHOLD_ARMS)}")
    rec_arms = [x for x in a.recipe_arms.split(",") if x]
    unknown_r = [x for x in rec_arms if x not in RECIPE_ARMS and x not in CAL_ARMS]
    if unknown_r:
        ap.error(f"unknown recipe arm(s) {unknown_r}; known {sorted(RECIPE_ARMS) + list(CAL_ARMS)}")
    if not label_arms and not feat_arms and not thr_arms and not rec_arms:
        ap.error("no arm to judge: pass --arms, --feature-arms, --threshold-arms and/or --recipe-arms")
    try:
        from scripts.ml._heavy_queue import take_heavy_queue
        _lock = take_heavy_queue("exit-head-label-bakeoff")   # noqa: F841 — held for the process lifetime
    except Exception as e:  # allow-silent: fail-open by design (the helper is inert off-trainer); stderr line printed
        print(f"WARN heavy-queue helper unavailable ({type(e).__name__}); proceeding unlocked", file=sys.stderr)
    import train_exit_head as teh
    import yaml
    from pathlib import Path
    from exit_head_replay import _apply_venue_cost_policy, _load_harness

    rows_path = Path(a.rows) if os.path.isabs(a.rows) else Path(_REPO_ROOT) / a.rows
    rows = teh.load_rows(rows_path)
    peak_source = derive_peak_is_in(rows) if a.derive_peak_is_in else None
    horizon_source = derive_horizon_labels(rows, tuple(int(x) for x in a.derive_horizon.split(",") if x)) if a.derive_horizon else None
    from collections import Counter
    rows_by_symbol = dict(Counter(str(r.get("symbol") or "unknown") for r in rows))
    excl = set(a.exclude_train_symbol)
    if excl:
        rows = [r for r in rows if str(r.get("symbol") or "unknown") not in excl]
    arms = [CHAMPION] + label_arms + feat_arms + thr_arms + rec_arms
    coverage = {arm: (sum(1 for r in rows if r.get(TARGETS[arm][0]) is not None) / len(rows) if rows else 0.0)
                for arm in label_arms}
    coverage.update({arm: round(feature_coverage(rows, arm_features(teh, arm), teh.FEATURES), 4) for arm in feat_arms})
    coverage.update({arm: 1.0 for arm in thr_arms + rec_arms})   # same rows, target and features as the champion
    arm_feature_lists = {arm: arm_features(teh, arm) for arm in arms}
    conf = yaml.safe_load(open(os.path.join(_REPO_ROOT, "config/strategies.yaml"), encoding="utf-8"))
    legs = [tuple(x.split(":")) for x in a.legs.split(",") if x]
    out_legs, cost = [], {}
    if a.pool_folds:
        for _s, symbol in legs:
            cost[symbol] = _apply_venue_cost_policy(_load_harness(), symbol)
        out_legs = run_pooled(legs, rows, arms, a, conf)
    for strategy, symbol in ([] if a.pool_folds else legs):
        harness = _load_harness()
        cost[symbol] = _apply_venue_cost_policy(harness, symbol)
        out_legs.append(run_leg(strategy, symbol, rows, arms, a, harness, conf))
    recs = [r for lg in out_legs for r in lg.get("records", [])]
    arm_d = {arm: [r[f"r_{arm}"] - r[f"r_{CHAMPION}"] for r in recs if f"r_{arm}" in r] for arm in label_arms + feat_arms + thr_arms + rec_arms}
    j = judge(arm_d, a.z, a.pass_dr)
    context = {arm: paired([r[f"r_{arm}"] - r["baseline_r"] for r in recs if f"r_{arm}" in r]) for arm in arms}
    fired = {arm: sum(1 for r in recs if r.get(f"fired_{arm}")) for arm in arms}
    measured = bool(recs)
    n = max((s["n"] for s in j["arms"].values()), default=0)
    if peak_source is not None and peak_derivable_share(peak_source) < PEAK_MIN_DERIVABLE:   # a10d-06 rule: could_not_look
        j = {**j, "verdict": "indeterminate",
             "why": f"peak_is_in derivable on {peak_derivable_share(peak_source):.3f} of rows < {PEAK_MIN_DERIVABLE} (could_not_look); judge: {j['why']}"}
    row = {"schema_version": 1, "research_unit": a.unit,
           "read_state": "measured" if measured else "producer_failed",
           "verdict": j["verdict"] if measured else "not_applicable", "note": j["why"], "n": n,
           "population": (f"OOS harness trades of {[leg for leg, _ in legs]} ({a.timeframe}), {a.num_folds}-fold sequential "
                          f"walk-forward {'on POOLED entry times' if a.pool_folds else 'per leg'}, one head per target retrained per fold on pooled rows.jsonl (n {len(rows)}) "
                          f"bar_t <= fold start - {a.embargo_days} d; paired per-trade replayed R vs the holding_pays champion"),
           "decision_rule": {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True},
           "measurement": {"judge": j, "arm_dr_vs_hold_context": context, "fired": fired, "target_coverage": coverage,
                           "arm_features": arm_feature_lists,
                           "peak_is_in_source": peak_source, "horizon_label_source": horizon_source,
                           "cost_basis": cost, "lookback": a.lookback,
                           "rows_by_symbol": rows_by_symbol, "excluded_train_symbols": sorted(excl),
                           "train_rows_after_exclusion": len(rows), "z": a.z, "pass_dr": a.pass_dr,
                           "legs": [{k: v for k, v in lg.items() if k != "records"} for lg in out_legs]},
           "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "produced_by": {"tool": "python3 scripts/research/exit_head_label_bakeoff.py"}}
    open(a.json_out, "w", encoding="utf-8").write(json.dumps(row, indent=1, default=str) + "\n")
    if recs:   # per-trade records persisted beside the verdict (f4d8-01 re-run): gz jsonl, one row per OOS trade
        import gzip
        with gzip.open(os.path.join(os.path.dirname(a.json_out) or ".", "records.jsonl.gz"), "wt", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r, default=str) + "\n")
    print(json.dumps({k: row[k] for k in ("read_state", "verdict", "note", "n")}))
    return 0 if measured else 2


def _self_test() -> int:
    rows = [{"bar_t": i, "holding_pays": i % 2, "future_r_delta": (0.3 if i % 3 else -0.1), "peak_is_in": i % 4 == 0}
            for i in range(12)]
    assert with_target(rows, CHAMPION) is rows
    hn = with_target(rows, "holding_pays_neg25")
    assert all(r["holding_pays"] == 1 for r in hn), "every future_r_delta here is >= -0.25"
    h0 = with_target(rows, "holding_pays_0")
    assert [r["holding_pays"] for r in h0] == [0 if i % 3 == 0 else 1 for i in range(12)]
    assert rows[0]["holding_pays"] == 0 and rows[1]["holding_pays"] == 1, "the source rows must not be mutated"
    mm = with_target(rows, "more_mfe")
    assert [r["holding_pays"] for r in mm] == [0 if i % 4 == 0 else 1 for i in range(12)]
    assert with_target([{"bar_t": 1, "holding_pays": 1}], "more_mfe") is None, "an absent source column is could_not_look"
    # a10d-06: peak_is_in derived from trade_key + running mfe_r equals the builder's definition (final MFE - MFE(t) <= 0.25)
    tr = [{"trade_key": "A", "mfe_r": m} for m in (0.0, 0.4, 0.9, 1.0, 1.0)] + [{"trade_key": "B", "mfe_r": 0.2},
          {"trade_key": None, "mfe_r": 0.1}, {"trade_key": "C", "mfe_r": 0.5, "peak_is_in": 0}]
    st = derive_peak_is_in(tr)
    assert [r.get("peak_is_in") for r in tr] == [0, 0, 1, 1, 1, 1, None, 0], [r.get("peak_is_in") for r in tr]
    assert st == {"rows": 8, "already_labelled": 1, "derived": 6, "not_derivable": 1, "trades": 3}, st
    assert tr[1]["future_mfe_delta"] == 0.6 and with_target(tr, "more_mfe") is not None
    assert abs(peak_derivable_share(st) - 7 / 8) < 1e-12 and peak_derivable_share(st) < PEAK_MIN_DERIVABLE
    assert judge({"holding_pays_0": [0.03] * 400, "more_mfe": [0.0] * 400})["chosen"] == "holding_pays_0"
    assert judge({"holding_pays_0": [-0.01, 0.0] * 200, "more_mfe": [0.0, -0.005] * 200})["verdict"] == "fail"
    assert judge({"holding_pays_0": [0.03] * 100, "more_mfe": [0.03] * 100})["verdict"] == "indeterminate"
    assert judge({"holding_pays_neg25": [0.006, 0.004] * 200}, 1.96, 0.005)["verdict"] == "pass"
    assert judge({"holding_pays_neg25": [0.006, 0.004] * 200})["verdict"] == "fail"   # default bar +0.01
    assert judge({"holding_pays_0": [-0.01, 0.0] * 200, "more_mfe": [0.03] * 100})["verdict"] == "indeterminate"
    # feature arms: champion target unchanged, feature lists derived from the shipped lists, coverage gates added columns only
    class _T:
        FEATURES = ["age_bars", "open_r", "mfe_r", "mae_r", "giveback_r", "dist_to_stop_r", "vol_ratio_vs_entry",
                    "hour_of_day", "dayofweek", "is_long"]
        FEATURES_EXH = ["bars_since_peak", "mom_8"]
    assert with_target(rows, "feat_exh") is rows
    assert arm_features(_T, CHAMPION) == _T.FEATURES and arm_features(_T, "more_mfe") == _T.FEATURES
    assert arm_features(_T, "feat_exh") == _T.FEATURES + _T.FEATURES_EXH
    assert "hour_of_day" not in arm_features(_T, "feat_no_calendar") and len(arm_features(_T, "feat_no_calendar")) == 8
    assert arm_features(_T, "feat_no_volume") == [f for f in _T.FEATURES if f != "vol_ratio_vs_entry"]
    assert arm_features(_T, "feat_path_only") == ["age_bars", "open_r", "mfe_r", "mae_r", "giveback_r", "dist_to_stop_r", "is_long"]
    cov_rows = [{"bars_since_peak": 1, "mom_8": 0.1}, {"bars_since_peak": 2, "mom_8": None}, {}, {"bars_since_peak": 0, "mom_8": 0.0}]
    assert feature_coverage(cov_rows, arm_features(_T, "feat_exh"), _T.FEATURES) == 0.5
    assert feature_coverage(cov_rows, arm_features(_T, "feat_no_volume"), _T.FEATURES) == 1.0
    seen = {}
    class _TT(_T):
        @staticmethod
        def train_model(train_rows):
            seen["f"], seen["n"] = list(_TT.FEATURES), len(train_rows)
            return "booster"
    assert train_with_features(_TT, [{}, {}], ["open_r"]) == "booster" and seen == {"f": ["open_r"], "n": 2}
    assert _TT.FEATURES == _T.FEATURES
    assert judge({"feat_exh": [0.03] * 400})["chosen"] == "feat_exh"
    print("exit_head_label_bakeoff self-test OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
