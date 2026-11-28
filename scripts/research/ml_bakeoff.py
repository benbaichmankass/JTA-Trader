#!/usr/bin/env python3
# wiring: research/queue units declaring run.command ["python3","scripts/research/ml_bakeoff.py",...]
#         via .github/workflows/research-script-run.yml (runner) or research-script-run-trainer.yml (trainer VM)
"""Generic ML bake-off: a LEARNER LIST on ONE dataset with ONE metric against a BASELINE,
graded by the unit's REGISTERED decision rule — the ML twin of a strategy harness unit.

WHY (ML-RQ-RUNNER, 2026-10-11)
------------------------------
Strategy units flow dispatcher -> runner -> result record -> research-ops applies the
pre-registered rule. ML tests had no such path: every ML unit was a prose note ("trainer-vm-diag
issue") that only a session could run. This engine is the missing instrument, and it rides the
EXISTING plumbing: the unit declares ``run.command`` (this script), ``script_run.py`` runs it
and ``verdict.json`` becomes the E5 result record the collector lands and research-ops reads.
Nothing here is a parallel pipeline.

THE UNIT BLOCK (``ml_bakeoff:`` in the unit YAML — registered BEFORE the run, with the rule)
--------------------------------------------------------------------------------------------
::

    ml_bakeoff:
      task: classification            # classification | regression
      metric: macro_f1                # macro_f1 | f1_class:<label> | accuracy | logloss | brier | auc_ovr | mae | rmse
      higher_is_better: true          # default true for f1/accuracy/auc, false for logloss/brier/mae/rmse
      dataset:
        kind: parquet|csv|jsonl|synthetic   # path may be a glob; relative paths resolve from $ML_DATA_ROOT, then the repo
                                    # (trainer shards: datasets-out/market_features/<SYM>/<tf>/<vNNN>/data.jsonl; tail_rows: N keeps the last N)
        path: ...                     # or per-group: groups: {BTCUSDT: {path: ...}, ETHUSDT: {path: ...}}
        ts_col: ts
        target: regime_label
        features: [log_return, ...]
        group_col: symbol             # optional (single-frame multi-group)
        # POOLED (ML-GRU-POOLED-BP2, 2026-11-26): ``paths: <glob>`` reads EVERY match (tail_rows applies per file) into ONE
        # group "POOLED"; ``entity_col: symbol`` sorts rows by (ts, entity) so row folds are calendar folds across all
        # entities, and torch_gru builds its windows INSIDE each entity (a window never spans two symbols). Absent = unchanged.
        holdout_after: '2025-09-01'   # optional extra window ("holdout") graded by the same rule
      cv: {folds: 5, embargo_rows: 96, min_train_frac: 0.4}    # purged expanding walk-forward
      # optional: cv.row_bootstrap: {block_rows: 96, n_boot: 1000, seed: 0} -- a paired moving-block bootstrap of the
      # POOLED out-of-sample metric delta (row level, not fold level); a rule clause reads it with ``stat: boot_ci_low``
      # or ``stat: boot_mean`` (FRONTIER-Q-GRU-RESOLVABLE / ML-F29). Absent = every output byte-identical to before.
      baseline: incumbent             # name in learners
      controls: [har_rv_control]      # names in learners (reported + usable as `vs` in the rule)
      candidates: [chronos2, ...]     # names in learners (the arms under test)
      learners:
        incumbent: {kind: lightgbm, params: {...}, feature_blocks: [...]}
        # kinds: prior · numpy_logit · lightgbm · catboost · sklearn_hgb · sklearn_extratrees · sklearn_mlp ·
        #        sklearn_logit_calibrated (isotonic/sigmoid-calibrated linear head) · tabicl · tabpfn (research-only;
        #        CPU-capped: params max_train_rows (5000) / n_members / subsample random|recent) · torch_gru (window_bars, hidden,
        #        layers, epochs, lr, seed)
        ...
      rule: {...}                     # machine form of decision_rule.rule — see ``evaluate_rule``
      # optional NULL CONTROLS (row ML-BAKEOFF-NULL-ARM, MG2): the SAME learners and the SAME registered rule are re-run on data with NO
      # signal; a candidate that clears pass_if on a null FAILS the bakeoff (the rule is not selective, so its pass is not evidence).
      null_controls: {kinds: [shuffled_target, synthetic_martingale], seed: 20261128, always: false}
      #   shuffled_target       the target permuted WITHIN each of cv.folds+1 contiguous time segments (marginal and segment balance kept,
      #                         feature-target association destroyed); synthetic_martingale = the target regenerated from i.i.d. mean-zero
      #                         increments (regression: N(0, sd of y); classification: the same class proportions assigned by the rank of the
      #                         increment). Only baseline + candidates are re-run (controls skipped). ``always: false`` (default) runs the
      #                         nulls ONLY when the real run would PASS (a null can only demote a pass); ``always: true`` reports them on any verdict.
      #                         Absent block = every output byte-identical to before.

A learner arm whose library/weights are unavailable is recorded ``status: unavailable`` with the
reason; it is NEVER silently dropped and NEVER scored. A FAIL requires every declared candidate to
have been evaluated (a FAIL closes only what was tested); otherwise the verdict is INDETERMINATE.
Licence/research-only flags ride through to the result (TabPFN weights are non-commercial).

Tier-1 research tooling. Reads a dataset, writes only ``--out``. No config, no order path.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

_REPO = Path(__file__).resolve().parents[2]

HIGHER_BETTER = {"macro_f1": True, "accuracy": True, "auc_ovr": True, "logloss": False,
                 "brier": False, "mae": False, "rmse": False}

# two-sided 95% t critical values, df 1..30 (beyond: 1.96) — no scipy on a bare runner
_T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145,
        2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048,
        2.045, 2.042]


# ── metrics (numpy only) ─────────────────────────────────────────────────────
def _f1_per_class(y: np.ndarray, p: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros(k)
    for c in range(k):
        tp = float(np.sum((y == c) & (p == c)))
        fp = float(np.sum((y != c) & (p == c)))
        fn = float(np.sum((y == c) & (p != c)))
        out[c] = 0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn)
    return out


def _auc_binary(y: np.ndarray, s: np.ndarray) -> float:
    """Mann-Whitney AUC with average ranks for ties."""
    npos, nneg = int((y == 1).sum()), int((y == 0).sum())
    if npos == 0 or nneg == 0:
        return float("nan")
    order = np.argsort(s, kind="mergesort")
    sorted_s = s[order]
    ranks = np.empty(len(s))
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and sorted_s[j + 1] == sorted_s[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return float((ranks[y == 1].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def compute_metric(name: str, y: np.ndarray, out: np.ndarray, classes: List[Any]) -> float:
    """``out`` is a proba matrix (n, C) for classification, a vector for regression."""
    if name in ("mae", "rmse"):
        e = out.astype(float) - y.astype(float)
        return float(np.mean(np.abs(e))) if name == "mae" else float(math.sqrt(np.mean(e * e)))
    k = len(classes)
    yi = y.astype(int)
    pred = np.argmax(out, axis=1)
    if name == "macro_f1":
        present = np.array([np.any(yi == c) or np.any(pred == c) for c in range(k)])
        return float(_f1_per_class(yi, pred, k)[present].mean()) if present.any() else float("nan")
    if name.startswith("f1_class:"):
        label = name.split(":", 1)[1]
        idx = [str(c) for c in classes].index(label)
        return float(_f1_per_class(yi, pred, k)[idx])
    if name == "accuracy":
        return float(np.mean(pred == yi))
    if name == "logloss":
        pr = np.clip(out[np.arange(len(yi)), yi], 1e-12, 1.0)
        return float(-np.mean(np.log(pr)))
    if name == "brier":
        oh = np.eye(k)[yi]
        return float(np.mean(np.sum((out - oh) ** 2, axis=1)))
    if name == "auc_ovr":
        aucs = [_auc_binary((yi == c).astype(int), out[:, c]) for c in range(k)]
        aucs = [a for a in aucs if not math.isnan(a)]
        return float(np.mean(aucs)) if aucs else float("nan")
    raise ValueError(f"unknown metric {name!r}")


def metric_higher_is_better(name: str, declared: Optional[bool]) -> bool:
    if declared is not None:
        return bool(declared)
    return HIGHER_BETTER.get(name, True) if not name.startswith("f1_class:") else True


# ── feature blocks ───────────────────────────────────────────────────────────
def _roll_mean(x: np.ndarray, w: int) -> np.ndarray:
    c = np.cumsum(np.insert(np.nan_to_num(x), 0, 0.0))
    out = np.full(len(x), np.nan)
    if len(x) >= w:
        out[w - 1:] = (c[w:] - c[:-w]) / w
    return out


def block_har_rv(df, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Causal HAR-RV regressors (Corsi 2009): realised-vol proxies at day/week/month horizons from the
    return column. The learner combines them — this is the NO-NEURAL CONTROL, not a fitted forecast."""
    col = spec.get("return_col", "log_return")
    r2 = np.asarray(df[col], dtype=float) ** 2
    d, w, m = (int(spec.get(k, v)) for k, v in (("d", 1), ("w", 5), ("m", 22)))
    sc = int(spec.get("bars_per_unit", 1))
    return {"har_rv_d": _roll_mean(r2, d * sc), "har_rv_w": _roll_mean(r2, w * sc), "har_rv_m": _roll_mean(r2, m * sc)}


def _fmt(text: str, df) -> str:
    """Substitute ``{group}`` (the dataset group this frame belongs to) in a block's path/name strings, so ONE learner
    spec serves every symbol of a multi-group bake-off."""
    g = str(getattr(df, "attrs", {}).get("group", ""))
    # ``{group_sym}`` = the group name before its first '_' (BTCUSDT_1h -> BTCUSDT), for a side file keyed by symbol only.
    return str(text).replace("{group_sym}", g.split("_")[0]).replace("{group}", g)


def _read_jsonl_cols(path: str, cols: List[str], tail: int = 0):
    import pandas as pd
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                rows.append({c: r.get(c) for c in cols})
    return pd.DataFrame(rows[-tail:] if tail else rows)


def block_join_columns(df, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Join a precomputed side-stream (e.g. fc_* from build_forecasts.py for another backend) on ts."""
    import pandas as pd
    path = _resolve_path(_fmt(spec["path"], df))
    sp = str(path)
    if sp.endswith(".parquet"):
        side = pd.read_parquet(path)
    elif sp.endswith(".jsonl"):
        side = pd.read_json(path, lines=True)
    else:
        side = pd.read_csv(path)
    on = spec.get("on", "ts")
    side[on] = pd.to_datetime(side[on], utc=True)
    left = pd.DataFrame({on: pd.to_datetime(df[on], utc=True)})
    merged = left.merge(side[[on] + list(spec["columns"])], on=on, how="left")
    pre = spec.get("prefix", "")
    return {pre + c: merged[c].to_numpy(dtype=float) for c in spec["columns"]}


def block_df_columns(df, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Give ONE learner extra columns that ride in the dataset itself (declare them in ``dataset.extra_columns`` so
    the loader reads them but the shared base feature list does not include them) -- e.g. the shard's own ``fc_*``
    Chronos columns for the arm that tests them, against an arm that does not get them. A column missing from the
    shard is NaN (the loader's rule), so a dead side-stream shows up as a dead feature, never as a silent drop."""
    return {c: np.asarray(df[c], dtype=float) for c in spec["columns"]}


def block_raw_bars(df, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """RAW per-bar inputs from the group's ``market_raw`` OHLCV (RQ-20261126-9e73-01, the representation iteration of the
    GRU after 9e72-01 tied LightGBM on the 10 engineered features). Joined on ts (left; a bar missing from market_raw is NaN,
    never dropped). Columns, each a function of bar t and bar t-1 only (no lookahead):
      ``<p>r1``   log(close_t / close_{t-1})                       ``<p>hl``  log(high_t / low_t)
      ``<p>co``   log(close_t / open_t)                            ``<p>gap`` log(open_t / close_{t-1})
      ``<p>lv``   log(volume_t) - its trailing ``vol_window``-bar median of log volume (past bars only; default 96)
    The sequence model sees these over its own ``window_bars`` lookback, so the LENGTH of history it uses is the arm's lever.
    spec: path (market_raw jsonl/csv/parquet; ``{group}`` ok, or ``{entity}`` with entity_col for a pooled frame), on (default ts),
    prefix (default raw_), vol_window, tail_rows, entity_col."""
    import pandas as pd
    on, pre = spec.get("on", "ts"), spec.get("prefix", "raw_")
    cols = [on, "open", "high", "low", "close", "volume"]
    names = ("r1", "hl", "co", "gap", "lv")

    def one(path_text: str):
        path = _resolve_path(path_text)
        sp = str(path)
        if sp.endswith(".jsonl"):
            side = _read_jsonl_cols(sp, cols, int(spec.get("tail_rows", 0)))
        elif sp.endswith(".parquet"):
            side = pd.read_parquet(path, columns=cols)
        else:
            side = pd.read_csv(path, usecols=lambda c: c in set(cols))
        side[on] = pd.to_datetime(side[on], utc=True)
        side = side.dropna(subset=[on]).drop_duplicates(on).sort_values(on).reset_index(drop=True)
        o, h, lo, c = (pd.to_numeric(side[k], errors="coerce").to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        v = pd.to_numeric(side["volume"], errors="coerce").to_numpy(dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            c_prev = np.r_[np.nan, c[:-1]]
            lvol = np.log(np.where(v > 0, v, np.nan))
            med = pd.Series(lvol).shift(1).rolling(int(spec.get("vol_window", 96)), min_periods=10).median().to_numpy()
            f = {"r1": np.log(c / c_prev), "hl": np.log(h / lo), "co": np.log(c / o), "gap": np.log(o / c_prev), "lv": lvol - med}
        return side[[on]].assign(**{pre + k: np.where(np.isfinite(x), x, np.nan) for k, x in f.items()})

    ent = spec.get("entity_col")
    if ent:   # pooled frame: one market_raw file per entity (path carries {entity}); joined on (entity, ts)
        parts = []
        for e in pd.unique(df[ent].astype(str)):
            try:
                parts.append(one(str(spec["path"]).replace("{entity}", e)).assign(**{ent: e}))
            except FileNotFoundError as exc:   # allow-silent: an entity with no market_raw shard keeps NaN raw columns (a visible dead feature)
                print(f"raw_bars: no market_raw for {e}: {exc}", file=sys.stderr)
        side = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=[on, ent] + [pre + k for k in names])
        left = pd.DataFrame({on: pd.to_datetime(df[on], utc=True), ent: df[ent].astype(str).to_numpy()})
        merged = left.merge(side, on=[ent, on], how="left")
    else:
        side = one(_fmt(spec["path"], df))
        merged = pd.DataFrame({on: pd.to_datetime(df[on], utc=True)}).merge(side, on=on, how="left")
    return {pre + k: merged[pre + k].to_numpy(dtype=float) for k in names}


def _ridge_solve(X: np.ndarray, Y: np.ndarray, lam: float) -> np.ndarray:
    """Ridge with an unpenalised intercept; returns the (p+1, m) coefficient matrix."""
    Xa = np.column_stack([np.ones(len(X)), X])
    pen = lam * np.eye(Xa.shape[1])
    pen[0, 0] = 0.0
    return np.linalg.solve(Xa.T @ Xa + pen, Xa.T @ Y)


def block_var_price_vector(df, spec: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Multivariate linear (VAR-style) PREDICTED PRICE VECTOR -- the BASELINE arm every TSFM must beat
    (operator IDEAS 2026-10-21: "a predictive ML that uses multivariate regressions to create a predicted price vector").

    Causal rolling ridge VAR(p) over K assets' 1-bar log returns r and absolute returns |r| (the second block is what
    makes it informative for a VOLATILITY head): at each refit point the model is fit ONLY on rows whose next-bar
    target is already known, then used to predict the next-bar [r_{t+1}] and [|r_{t+1}|] vectors for every asset.
    Emits ``<prefix>ret_<SYM>`` / ``<prefix>abs_<SYM>`` (the vector) plus ``<prefix>ret_own`` / ``<prefix>abs_own``
    for the group's own asset. No forward information: row t's prediction uses returns up to and including t.

    spec: own (symbol name of this group's asset; ``{group}`` ok), return_col (default log_return), peers {SYM: jsonl/csv/parquet
    path with ts + return_col}, lags (default 4), window (default 2000 rows), refit_every (default 96), ridge (default 1.0)
    """
    import pandas as pd
    on = spec.get("on", "ts")
    rc = spec.get("return_col", "log_return")
    p = int(spec.get("lags", 4))
    win = int(spec.get("window", 2000))
    step = int(spec.get("refit_every", 96))
    lam = float(spec.get("ridge", 1.0))
    pre = spec.get("prefix", "var_")
    own = _fmt(spec.get("own", "OWN"), df)
    t = pd.to_datetime(df[on], utc=True)
    series = {own: np.asarray(df[rc], dtype=float)}
    for sym, path in (spec.get("peers") or {}).items():
        if str(sym) == own:
            continue
        fp = str(_resolve_path(_fmt(path, df)))
        if fp.endswith(".jsonl"):
            side = _read_jsonl_cols(fp, [on, rc], int(spec.get("peer_tail_rows", 0)))   # shards are 480 MB wide
        else:
            side = pd.read_parquet(fp) if fp.endswith(".parquet") else pd.read_csv(fp)
        side[on] = pd.to_datetime(side[on], utc=True)
        m = pd.DataFrame({on: t}).merge(side[[on, rc]], on=on, how="left")
        series[str(sym)] = m[rc].to_numpy(dtype=float)
    syms = list(series)
    n, K = len(df), len(syms)
    R = np.column_stack([np.nan_to_num(series[s]) for s in syms])      # (n, K)
    A = np.abs(R)
    Z = np.column_stack([R, A])                                         # (n, 2K) state at t
    feats = np.column_stack([np.roll(Z, j, axis=0) for j in range(p)])  # lags 0..p-1 -> (n, 2K*p)
    feats[: p - 1] = np.nan
    Y = np.roll(Z, -1, axis=0)                                          # next-bar vector, known from t+1
    Y[-1] = np.nan
    pred = np.full((n, 2 * K), np.nan)
    first = max(win // 2, p + 10)
    for a in range(first, n, step):
        lo = max(p - 1, a - win)
        hi = a - 1                                                     # rows lo..hi-1 have a target at <= a-1+... known by a
        Xtr, Ytr = feats[lo:hi], Y[lo:hi]
        ok = np.isfinite(Xtr).all(axis=1) & np.isfinite(Ytr).all(axis=1)
        if ok.sum() < 4 * feats.shape[1]:
            continue
        W = _ridge_solve(Xtr[ok], Ytr[ok], lam)
        b = min(a + step, n)
        Xb = feats[a:b]
        good = np.isfinite(Xb).all(axis=1)
        pb = np.full((b - a, 2 * K), np.nan)
        pb[good] = np.column_stack([np.ones(good.sum()), Xb[good]]) @ W
        pred[a:b] = pb
    out: Dict[str, np.ndarray] = {}
    for i, s in enumerate(syms):
        out[f"{pre}ret_{s}"] = pred[:, i]
        out[f"{pre}abs_{s}"] = pred[:, K + i]
    out[f"{pre}ret_own"] = pred[:, 0]
    out[f"{pre}abs_own"] = pred[:, K]
    return out


FEATURE_BLOCKS: Dict[str, Callable[..., Dict[str, np.ndarray]]] = {
    "har_rv": block_har_rv, "join_columns": block_join_columns, "df_columns": block_df_columns,
    "var_price_vector": block_var_price_vector, "raw_bars": block_raw_bars}


# ── learners ─────────────────────────────────────────────────────────────────
class Unavailable(Exception):
    pass


def _fit_prior(Xtr, ytr, Xte, k, params):  # inert: Xtr, params — the class prior ignores features and has no parameters (shared learner signature)
    freq = np.bincount(ytr.astype(int), minlength=k).astype(float)
    freq = freq / max(freq.sum(), 1.0)
    return np.tile(freq, (len(Xte), 1))


def _fit_numpy_logit(Xtr, ytr, Xte, k, params):
    """Multinomial ridge-logit by gradient descent — dependency-free, so the engine runs on a bare runner."""
    mu, sd = np.nanmean(Xtr, axis=0), np.nanstd(Xtr, axis=0) + 1e-9
    A = np.nan_to_num((Xtr - mu) / sd)
    B = np.nan_to_num((Xte - mu) / sd)
    A = np.hstack([A, np.ones((len(A), 1))])
    B = np.hstack([B, np.ones((len(B), 1))])
    Y = np.eye(k)[ytr.astype(int)]
    W = np.zeros((A.shape[1], k))
    lr, l2 = float(params.get("lr", 0.5)), float(params.get("l2", 1e-3))
    for _ in range(int(params.get("iters", 300))):
        Z = A @ W
        Z -= Z.max(axis=1, keepdims=True)
        P = np.exp(Z)
        P /= P.sum(axis=1, keepdims=True)
        W -= lr * (A.T @ (P - Y) / len(A) + l2 * W)
    Z = B @ W
    Z -= Z.max(axis=1, keepdims=True)
    P = np.exp(Z)
    return P / P.sum(axis=1, keepdims=True)


def _pad_proba(P: np.ndarray, present: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros((len(P), k))
    out[:, present] = P
    return out


def _fit_sklearn_like(make: Callable[[Dict[str, Any]], Any]):
    def fit(Xtr, ytr, Xte, k, params):
        m = make(params)
        m.fit(Xtr, ytr.astype(int))
        present = np.array(sorted(set(ytr.astype(int))))
        return _pad_proba(m.predict_proba(Xte), present, k)
    return fit


def _mk_lightgbm(p):
    try:
        import lightgbm as lgb
    except ImportError as e:
        raise Unavailable(f"lightgbm not importable: {e}")
    return lgb.LGBMClassifier(**{"verbose": -1, "n_estimators": 200, "learning_rate": 0.05, "num_leaves": 31, **p})


def _mk_catboost(p):
    try:
        from catboost import CatBoostClassifier
    except ImportError as e:
        raise Unavailable(f"catboost not importable: {e}")
    # defaults first, unit params override: a unit declaring verbose must not raise "multiple values for keyword argument"
    # (RQ-20261014-4591-04 landed catboost as unavailable for exactly that, 2026-10-14)
    return CatBoostClassifier(**{"verbose": 0, "iterations": 300, **p})


def _mk_hgb(p):
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
    except ImportError as e:
        raise Unavailable(f"scikit-learn not importable: {e}")
    return HistGradientBoostingClassifier(**p)


def _mk_extratrees(p):
    """Bagged randomised trees (variance reduction, not boosting) -- a different inductive bias from the GBDT family."""
    try:
        from sklearn.ensemble import ExtraTreesClassifier
        from sklearn.impute import SimpleImputer
        from sklearn.pipeline import make_pipeline
    except ImportError as e:
        raise Unavailable(f"scikit-learn not importable: {e}")
    return make_pipeline(SimpleImputer(strategy="median"),
                         ExtraTreesClassifier(**{"n_estimators": 300, "min_samples_leaf": 20, "n_jobs": 1,
                                                 "random_state": 0, **p}))


def _mk_mlp(p):
    """Small standardised MLP (the neural tabular family; CPU, seeded, early-stopped)."""
    try:
        from sklearn.impute import SimpleImputer
        from sklearn.neural_network import MLPClassifier
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as e:
        raise Unavailable(f"scikit-learn not importable: {e}")
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         MLPClassifier(**{"hidden_layer_sizes": (32, 16), "alpha": 1e-3, "max_iter": 200,
                                          "early_stopping": True, "random_state": 0, **p}))


def _mk_logit_calibrated(p):
    """Calibrated LINEAR head (linear_logit family, ML-UNBLOCK-1018): a standardised multinomial logistic
    regression wrapped in CalibratedClassifierCV (isotonic by default; `method: sigmoid` for Platt). The point is
    probability QUALITY -- log-loss / Brier against the GBDT incumbent -- not rank skill; it is the cheapest
    family that can serve on the money box (numpy at inference) if it ever earns a candidate manifest."""
    try:
        from sklearn.calibration import CalibratedClassifierCV
        from sklearn.impute import SimpleImputer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as e:
        raise Unavailable(f"scikit-learn not importable: {e}")
    q = dict(p or {})
    method = str(q.pop("method", "isotonic"))
    cv = int(q.pop("cv", 5))
    base = LogisticRegression(**{"C": 1.0, "max_iter": 500, **q})
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         CalibratedClassifierCV(base, method=method, cv=cv))


def _mk_tabicl(p):
    try:
        from tabicl import TabICLClassifier
    except ImportError as e:
        raise Unavailable(f"tabicl not importable: {e}")
    return _capped(lambda q: TabICLClassifier(**q), p, 10**9) if {"max_train_rows", "n_members"} & set(p or {}) \
        else TabICLClassifier(**p)


class _CappedEnsemble:
    """Wrap an in-context learner whose CPU path refuses large inputs (TabPFN: >5,000 samples on CPU).

    ``fit`` gives each of ``n_members`` fresh base models at most ``max_train_rows`` training rows (seeded, order-
    preserving subsample; ``recent`` takes the newest rows instead) and ``predict_proba`` averages the members, scoring
    the test block in chunks of at most ``max_predict_rows``. With ``n_members=1`` and n <= cap it is a plain
    pass-through. The cap is a declared PARAMETER, so the result record shows what the arm actually saw -- an
    ensemble of 5k-row members is a different (cheaper) learner than a full-n fit, and is graded as such."""

    def __init__(self, make_base: Callable[[], Any], max_train_rows: int, n_members: int, subsample: str,
                 seed: int, max_predict_rows: int):
        self._make_base, self._cap, self._members = make_base, int(max_train_rows), max(1, int(n_members))
        self._mode, self._seed, self._chunk = subsample, int(seed), int(max_predict_rows)
        self._fitted: List[Any] = []
        self.classes_: np.ndarray = np.array([])

    def _rows(self, n: int, j: int) -> np.ndarray:
        if n <= self._cap:
            return np.arange(n)
        if self._mode == "recent":
            return np.arange(n - self._cap, n)
        return np.sort(np.random.RandomState(self._seed + j).choice(n, self._cap, replace=False))

    def fit(self, X, y):
        y = np.asarray(y)
        self.classes_ = np.array(sorted(set(y.tolist())))
        self._fitted = []
        for j in range(self._members):
            idx = self._rows(len(X), j)
            m = self._make_base()
            m.fit(X[idx], y[idx])
            self._fitted.append(m)
            if self._mode == "recent" or len(X) <= self._cap:
                break  # identical draws -- more members would only repeat the same fit
        return self

    def predict_proba(self, X):
        out = np.zeros((len(X), len(self.classes_)))
        for m in self._fitted:
            cols = [int(np.searchsorted(self.classes_, c)) for c in m.classes_]
            for a in range(0, len(X), self._chunk):
                out[a:a + self._chunk][:, cols] += m.predict_proba(X[a:a + self._chunk])
        return out / max(len(self._fitted), 1)


def _capped(make_base: Callable[[Dict[str, Any]], Any], p: Dict[str, Any], default_cap: int):
    q = dict(p or {})
    cap = int(q.pop("max_train_rows", default_cap))
    members = int(q.pop("n_members", 1))
    mode = str(q.pop("subsample", "random"))
    seed = int(q.pop("subsample_seed", 0))
    chunk = int(q.pop("max_predict_rows", cap))
    if mode not in ("random", "recent"):
        raise ValueError(f"subsample must be 'random' or 'recent', got {mode!r}")
    return _CappedEnsemble(lambda: make_base(dict(q)), cap, members, mode, seed, chunk)


def _mk_tabpfn(p):
    """TabPFN on CPU refuses > 5,000 training samples (ff8f-02 arm_status.tabpfn == error, 2026-10-18). The cap is
    therefore ON by default: members never see more than ``max_train_rows`` (default 5000) rows; raise ``n_members``
    to recover coverage of a larger set. Weights still need the Prior Labs licence + TABPFN_TOKEN (ML-TABPFN-LICENCE)
    -- that gate is separate and is reported as the arm's own error if it is the thing that fails."""
    try:
        from tabpfn import TabPFNClassifier
    except ImportError as e:
        raise Unavailable(f"tabpfn not importable: {e}")
    return _capped(lambda q: TabPFNClassifier(**q), p, 5000)


def _fit_torch_gru(Xtr, ytr, Xte, k, params):
    """GRU over a trailing window of the ENGINEERED feature columns (deep_sequence family, ML-F22).

    Windows are built INSIDE each block (train rows only see earlier train rows; test rows only see earlier rows of
    the test block, the first ``window_bars - 1`` rows of a block being edge-padded), so no test information reaches
    training and no row looks forward. Seeded, fixed epochs, standardised on train statistics; the newest
    ``max_train_windows`` train rows are used so the cost stays bounded. ``Unavailable`` without torch.

    DEVICE (row ML-BAKEOFF-TORCH-DEVICE, 2026-11-17): ``params.device`` = ``auto`` (default: cuda when
    ``torch.cuda.is_available()``, else cpu) | ``cpu`` | ``cuda`` (``Unavailable`` if no GPU). The device used is
    logged to stderr and recorded in ``TORCH_DEVICES_USED`` so a GPU-routed unit can show it ran on the GPU.

    EARLY STOPPING + CALIBRATION (RQ-20261126-9e72-01, the re-open of 9e71-01 whose GRU was worse than the class prior =
    overconfident): all OPT-IN, absent = byte-identical to before. ``val_frac`` (0 < f < 0.5) holds out the NEWEST f of
    the (capped) train windows, chronologically, as a validation set; ``patience`` (>= 1, needs val_frac) stops when the
    validation log-loss has not improved for that many epochs and restores the best epoch's weights (``epochs`` is then a
    maximum); ``calibrate: temperature`` (needs val_frac) fits one scalar T > 0 on the validation logits by minimising NLL
    and divides the test logits by it; ``weight_decay`` is passed to Adam. Nothing from the test block is used. The epochs
    run, best epoch, best validation log-loss and T per fit are appended to ``TORCH_GRU_FIT_INFO``."""
    try:
        import torch
        from torch import nn
    except ImportError as e:
        raise Unavailable(f"torch not importable: {e}")
    W = int(params.get("window_bars", 32))
    hidden, layers = int(params.get("hidden", 32)), int(params.get("layers", 1))
    epochs, batch = int(params.get("epochs", 8)), int(params.get("batch_size", 256))
    lr, seed = float(params.get("lr", 3e-3)), int(params.get("seed", 0))
    cap = int(params.get("max_train_windows", 20000))
    val_frac, patience = float(params.get("val_frac", 0.0)), int(params.get("patience", 0))
    calibrate, wd = str(params.get("calibrate", "none")).lower(), float(params.get("weight_decay", 0.0))
    if not 0.0 <= val_frac < 0.5:
        raise Unavailable(f"torch_gru val_frac {val_frac} not in [0, 0.5)")
    if (patience or calibrate != "none") and val_frac <= 0.0:
        raise Unavailable("torch_gru patience / calibrate need val_frac > 0")
    if calibrate not in ("none", "temperature"):
        raise Unavailable(f"torch_gru calibrate {calibrate!r} not in none|temperature")
    ent_tr, ent_te = params.pop("_entity_tr", None), params.pop("_entity_te", None)
    mu, sd = np.nanmean(Xtr, axis=0), np.nanstd(Xtr, axis=0) + 1e-9
    mu = np.nan_to_num(mu)

    def windows(X):
        Z = np.nan_to_num((X - mu) / sd).astype(np.float32)
        Zp = np.vstack([np.repeat(Z[:1], W - 1, axis=0), Z]) if W > 1 else Z
        idx = np.arange(len(Z))[:, None] + np.arange(W)[None, :]
        return torch.from_numpy(Zp[idx])  # (n, W, F)

    if ent_tr is None:
        Xw, yt = windows(Xtr), torch.from_numpy(ytr.astype(np.int64))
        if len(Xw) > cap:
            Xw, yt = Xw[-cap:], yt[-cap:]
    else:   # pooled: windows inside each entity; the newest `cap` rows are chosen BEFORE windows are materialised
        keep = np.arange(max(0, len(Xtr) - cap), len(Xtr))
        Xw = torch.from_numpy(entity_windows(np.nan_to_num((Xtr - mu) / sd).astype(np.float32), ent_tr, W, keep))
        yt = torch.from_numpy(ytr[keep].astype(np.int64))
    Xv = yv = None
    if val_frac > 0.0:
        nv = max(1, int(round(len(Xw) * val_frac)))
        Xw, Xv, yt, yv = Xw[:-nv], Xw[-nv:], yt[:-nv], yt[-nv:]
    torch.manual_seed(seed)
    torch.set_num_threads(max(1, int(params.get("threads", 1))))
    dev = _torch_device(torch, params.get("device", "auto"))
    if dev.type == "cuda":
        torch.cuda.manual_seed_all(seed)

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.rnn = nn.GRU(Xw.shape[2], hidden, num_layers=layers, batch_first=True)
            self.head = nn.Linear(hidden, k)

        def forward(self, x):
            o, _ = self.rnn(x)
            return self.head(o[:, -1])

    net = Net().to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=lr, weight_decay=wd) if wd else torch.optim.Adam(net.parameters(), lr=lr)
    lossf = nn.CrossEntropyLoss()
    g = torch.Generator().manual_seed(seed)

    def logits_of(X):
        net.eval()
        out = []
        with torch.no_grad():
            for a in range(0, len(X), 2048):
                out.append(net(X[a:a + 2048].to(dev)).cpu())
        return torch.cat(out) if out else torch.zeros((0, k))

    best = {"loss": float("inf"), "epoch": -1, "state": None}
    ran, bad = 0, 0
    for ep in range(epochs):
        net.train()
        perm = torch.randperm(len(Xw), generator=g)
        for a in range(0, len(perm), batch):
            b = perm[a:a + batch]
            opt.zero_grad()
            lossf(net(Xw[b].to(dev)), yt[b].to(dev)).backward()
            opt.step()
        ran = ep + 1
        if Xv is not None:
            vl = float(nn.functional.cross_entropy(logits_of(Xv), yv))
            if vl < best["loss"] - 1e-6:
                best = {"loss": vl, "epoch": ep, "state": {kk: vv.detach().clone() for kk, vv in net.state_dict().items()}}
                bad = 0
            else:
                bad += 1
                if patience and bad >= patience:
                    break
    if patience and best["state"] is not None:
        net.load_state_dict(best["state"])
    temp = 1.0
    if calibrate == "temperature":
        lv = logits_of(Xv)
        grid = np.exp(np.linspace(np.log(0.05), np.log(20.0), 121))
        nll = [float(nn.functional.cross_entropy(lv / float(t), yv)) for t in grid]
        temp = float(grid[int(np.argmin(nll))])
    TORCH_GRU_FIT_INFO.append({"epochs_run": ran, "best_epoch": best["epoch"] if Xv is not None else None,
                               "best_val_logloss": round(best["loss"], 6) if Xv is not None else None,
                               "temperature": round(temp, 4), "n_train": int(len(Xw)), "n_val": int(len(Xv)) if Xv is not None else 0})
    if ent_te is None:
        lt = logits_of(windows(Xte))
    else:
        Zte = np.nan_to_num((Xte - mu) / sd).astype(np.float32)
        lt = logits_of(torch.from_numpy(entity_windows(Zte, ent_te, W, np.arange(len(Xte)))))
    return torch.softmax(lt / temp, dim=1).numpy() if len(lt) else np.zeros((0, k))


def entity_windows(Z: np.ndarray, ent: np.ndarray, W: int, keep: np.ndarray) -> np.ndarray:
    """(len(keep), W, F) trailing windows for rows ``keep`` of a time-ordered pooled block, built INSIDE each row's entity:
    row i sees only earlier rows of its own entity within this block, the first W-1 rows of an entity edge-padded with
    that entity's first row (the single-entity case equals ``_fit_torch_gru.windows``). ML-GRU-POOLED-BP2."""
    n = len(Z)
    order = np.lexsort((np.arange(n), ent))                 # by entity, then time position
    ent_sorted = ent[order]
    first = np.searchsorted(ent_sorted, ent_sorted, side="left")   # start (in `order`) of each sorted row's entity
    rank = np.empty(n, dtype=np.int64)
    rank[order] = np.arange(n) - first
    start = np.empty(n, dtype=np.int64)
    start[order] = first
    r, s0 = rank[keep][:, None], start[keep][:, None]
    off = np.arange(W)[None, :] - (W - 1)                   # -(W-1) .. 0
    idx = order[s0 + np.maximum(r + off, 0)]
    return Z[idx]


ENTITY_AWARE = {"torch_gru"}


TORCH_DEVICES_USED: List[str] = []
TORCH_GRU_FIT_INFO: List[Dict[str, Any]] = []


def _torch_device(torch, want: Any = "auto"):
    """cuda -> cpu selection for the torch arms; logs and records the choice (never silent)."""
    want = str(want or "auto").lower()
    if want not in ("auto", "cpu", "cuda"):
        raise Unavailable(f"torch device {want!r} not in auto|cpu|cuda")
    has_cuda = bool(torch.cuda.is_available())
    if want == "cuda" and not has_cuda:
        raise Unavailable("torch device 'cuda' requested but torch.cuda.is_available() is False")
    name = "cuda" if (want == "cuda" or (want == "auto" and has_cuda)) else "cpu"
    TORCH_DEVICES_USED.append(name)
    print(f"ml_bakeoff torch device={name} (requested {want}, cuda_available={has_cuda})", file=sys.stderr, flush=True)
    return torch.device(name)


def _probe_torch_gru(_p):
    try:
        import torch
    except ImportError as e:
        raise Unavailable(f"torch not importable: {e}")
    want = str((_p or {}).get("device", "auto")).lower()
    if want not in ("auto", "cpu", "cuda"):
        raise Unavailable(f"torch device {want!r} not in auto|cpu|cuda")
    if want == "cuda" and not torch.cuda.is_available():
        raise Unavailable("torch device 'cuda' requested but torch.cuda.is_available() is False")


# kind -> (fit_predict, licence, research_only)
LEARNERS: Dict[str, Tuple[Callable, str, bool]] = {
    "prior": (_fit_prior, "n/a", False),
    "numpy_logit": (_fit_numpy_logit, "n/a", False),
    "lightgbm": (_fit_sklearn_like(_mk_lightgbm), "MIT", False),
    "catboost": (_fit_sklearn_like(_mk_catboost), "Apache-2.0", False),
    "sklearn_hgb": (_fit_sklearn_like(_mk_hgb), "BSD-3-Clause", False),
    "sklearn_extratrees": (_fit_sklearn_like(_mk_extratrees), "BSD-3-Clause", False),
    "sklearn_mlp": (_fit_sklearn_like(_mk_mlp), "BSD-3-Clause", False),
    "sklearn_logit_calibrated": (_fit_sklearn_like(_mk_logit_calibrated), "BSD-3-Clause", False),
    "tabicl": (_fit_sklearn_like(_mk_tabicl), "BSD-3-Clause (verify on the Hub)", False),
    # Prior Labs weights are `license:other` (non-commercial): offline research evaluation ONLY.
    "tabpfn": (_fit_sklearn_like(_mk_tabpfn), "Prior Labs non-commercial (license:other)", True),
    "torch_gru": (_fit_torch_gru, "BSD-3-Clause (torch)", False),
}


def probe_learner(kind: str, params: Dict[str, Any]) -> Optional[str]:
    """None when the arm can run; else the reason it cannot (an import check — no data touched)."""
    if kind not in LEARNERS:
        return f"unknown learner kind {kind!r} (known: {sorted(LEARNERS)})"
    try:
        probe = {"lightgbm": _mk_lightgbm, "catboost": _mk_catboost, "sklearn_hgb": _mk_hgb,
                 "sklearn_extratrees": _mk_extratrees, "sklearn_mlp": _mk_mlp,
                 "sklearn_logit_calibrated": _mk_logit_calibrated, "tabicl": _mk_tabicl, "tabpfn": _mk_tabpfn,
                 "torch_gru": _probe_torch_gru}.get(kind)
        if probe:
            probe(dict(params or {}))
    except Unavailable as e:
        return str(e)
    except Exception as e:  # allow-silent: returned as the arm's `unavailable` reason in the result, never dropped
        return f"{type(e).__name__}: {e}"
    return None


# ── datasets ─────────────────────────────────────────────────────────────────
def _resolve_path(p: str) -> Path:
    cand = [Path(p)]
    root = os.environ.get("ML_DATA_ROOT")
    if root:
        cand.insert(0, Path(root) / p)
    cand.append(_REPO / p)
    for c in cand:
        hits = sorted(glob.glob(str(c)))
        if hits:
            # A glob resolves to the alphabetically-last match (newest version dir). Say which, every time, and
            # record it: an implicit input is how a bake-off silently grades a different dataset than intended.
            print(f"ml_bakeoff: dataset {p!r} -> {hits[-1]} (1 of {len(hits)} match(es))", file=sys.stderr)
            return Path(hits[-1])
    raise FileNotFoundError(f"dataset path {p!r} not found (tried {[str(c) for c in cand]})")


POOLED_FILES: List[str] = []


def _resolve_all(p: str) -> List[str]:
    """Every match of a pooled ``paths`` glob, from the first root that has any ($ML_DATA_ROOT, cwd, repo). Each file is
    named on stderr and recorded (POOLED_FILES -> result.measurement.pooled_files) so the population is explicit."""
    cand = [Path(p)]
    root = os.environ.get("ML_DATA_ROOT")
    if root:
        cand.insert(0, Path(root) / p)
    cand.append(_REPO / p)
    for c in cand:
        hits = sorted(glob.glob(str(c)))
        if hits:
            print(f"ml_bakeoff: pooled dataset {p!r} -> {len(hits)} file(s) under {c}", file=sys.stderr)
            return hits
    raise FileNotFoundError(f"pooled dataset paths {p!r} matched nothing (tried {[str(c) for c in cand]})")


def synthetic_frame(n: int, seed: int, signal: float, n_classes: int = 3):
    import pandas as pd
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(n, 4))
    latent = signal * (x[:, 0] * x[:, 1] + 0.5 * np.abs(x[:, 2])) + rng.normal(size=n)
    qs = np.quantile(latent, np.linspace(0, 1, n_classes + 1)[1:-1])
    y = np.digitize(latent, qs)
    ts = pd.date_range("2024-01-01", periods=n, freq="15min", tz="UTC")
    return pd.DataFrame({"ts": ts, "x0": x[:, 0], "x1": x[:, 1], "x2": x[:, 2], "x3": x[:, 3],
                         "log_return": rng.normal(scale=0.01, size=n), "label": y})


def load_groups(ds: Dict[str, Any]) -> Dict[str, Any]:
    import pandas as pd
    kind = ds.get("kind", "parquet")
    out: Dict[str, Any] = {}
    if kind == "synthetic":
        for i, g in enumerate(ds.get("groups") or ["G0"]):
            out[str(g)] = synthetic_frame(int(ds.get("n", 3000)), int(ds.get("seed", 7)) + i,
                                          float(ds.get("signal", 1.5)))
        return out
    want = [c for c in dict.fromkeys([ds.get("ts_col", "ts"), ds["target"], *list(ds["features"]),
                                      *([ds["group_col"]] if ds.get("group_col") else []),
                                      *([ds["entity_col"]] if ds.get("entity_col") else []),
                                      *list(ds.get("extra_columns") or [])])]

    def read(path: str):
        p = _resolve_path(path)
        sp = str(p)
        if sp.endswith(".parquet"):
            return pd.read_parquet(p, columns=[c for c in want if c])
        if sp.endswith((".jsonl", ".json")):
            # Trainer dataset shards are data.jsonl (BTC 15m v520 = 480 MB): stream line by line and keep ONLY the
            # declared columns so a 6 GB box never holds the full width. A column missing from a row is NaN, never
            # silently dropped from the frame (a declared-but-absent feature is the 'dead column' bug class).
            rows = []
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    rows.append({c: r.get(c) for c in want})
            tail = int(ds.get("tail_rows") or 0)
            return pd.DataFrame(rows[-tail:] if tail else rows)
        return pd.read_csv(p, usecols=lambda c: c in set(want))
    if ds.get("paths"):
        files = _resolve_all(str(ds["paths"]))
        frames = [read(f) for f in files]
        POOLED_FILES[:] = [str(f) for f in files]
        out["POOLED"] = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=want)
        return out
    if isinstance(ds.get("groups"), dict):
        for g, gs in ds["groups"].items():
            out[str(g)] = read(gs["path"])
    else:
        df = read(ds["path"])
        gc = ds.get("group_col")
        if gc:
            for g, sub in df.groupby(gc):
                out[str(g)] = sub.reset_index(drop=True)
        else:
            out["ALL"] = df
    return out


# ── cross-validation ─────────────────────────────────────────────────────────
def purged_folds(n: int, folds: int, embargo: int, min_train_frac: float) -> List[Tuple[np.ndarray, np.ndarray]]:
    start = int(n * min_train_frac)
    edges = np.linspace(start, n, folds + 1).astype(int)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        tr_end = a - embargo
        if tr_end < max(50, int(0.1 * n)) or b - a < 20:
            continue
        out.append((np.arange(0, tr_end), np.arange(a, b)))
    return out


def run_group(df, spec: Dict[str, Any], learner_specs: Dict[str, Dict[str, Any]], metric: str,
              status: Dict[str, Optional[str]]) -> Dict[str, Any]:
    ds, cv = spec["dataset"], spec.get("cv") or {}
    ts_col, target = ds.get("ts_col", "ts"), ds["target"]
    ent_col = ds.get("entity_col")
    if ent_col:   # pooled: calendar order across entities, ties broken by entity (stable, deterministic)
        df = df.dropna(subset=[target]).sort_values([ts_col, ent_col], kind="mergesort").reset_index(drop=True)
        ent_all = df[ent_col].astype("category").cat.codes.to_numpy()
    else:
        df = df.dropna(subset=[target]).sort_values(ts_col).reset_index(drop=True)
        ent_all = None
    if spec.get("task", "classification") == "classification":
        classes = sorted(df[target].dropna().unique().tolist(), key=str)
        cmap = {c: i for i, c in enumerate(classes)}
        y_all = df[target].map(cmap).to_numpy()
    else:
        classes = []
        y_all = df[target].to_numpy(dtype=float)
    k = len(classes)
    base_cols = list(ds["features"])
    windows: Dict[str, List[Tuple[np.ndarray, np.ndarray]]] = {}
    windows["cv"] = purged_folds(len(df), int(cv.get("folds", 5)), int(cv.get("embargo_rows", 0)),
                                 float(cv.get("min_train_frac", 0.4)))
    if ds.get("holdout_after"):
        import pandas as pd
        cut = pd.Timestamp(ds["holdout_after"], tz="UTC")
        t = pd.to_datetime(df[ts_col], utc=True)
        te = np.where(t >= cut)[0]
        tr = np.where(t < cut)[0]
        tr = tr[: max(0, len(tr) - int(cv.get("embargo_rows", 0)))]
        windows["holdout"] = [(tr, te)] if len(tr) >= 50 and len(te) >= 20 else []
    res: Dict[str, Any] = {"n_rows": int(len(df)), "classes": [str(c) for c in classes], "arms": {}}
    if spec.get("common_rows"):
        # SAME ROWS for every arm (RQ-20261011-9da8-01 'identical rows'): a feature block marked ``require_finite: true``
        # (a sparse fc_* side-stream: one forecast per stride, NaN between) votes; train/test indices are restricted to
        # rows where EVERY available arm's marked columns are finite. Without this, arms with a denser or sparser
        # side-stream would be graded on different rows.
        common = np.ones(len(df), dtype=bool)
        for name, ls in learner_specs.items():
            if status.get(name):
                continue
            for blk in ls.get("feature_blocks") or []:
                if blk.get("require_finite"):
                    for arr in FEATURE_BLOCKS[blk["kind"]](df, blk).values():
                        common &= np.isfinite(arr)
        windows = {w: [(tr[common[tr]], te[common[te]]) for tr, te in wf] for w, wf in windows.items()}
        windows = {w: [(tr, te) for tr, te in wf if len(tr) >= 50 and len(te) >= 20] for w, wf in windows.items()}
        res["n_common_rows"] = int(common.sum())
    for name, ls in learner_specs.items():
        why = status.get(name)
        if why:
            res["arms"][name] = {"status": "unavailable", "reason": why}
            continue
        # ``base_features`` (opt-in, RQ-20261126-9e73-01): a learner may REPLACE the shared base list (e.g. [] = only its own
        # feature_blocks, so a raw-window GRU never sees the engineered columns the baseline uses). Absent = the shared list.
        own_base = ls.get("base_features")
        cols = dict((c, df[c].to_numpy(dtype=float)) for c in (base_cols if own_base is None else list(own_base)))
        for blk in ls.get("feature_blocks") or []:
            cols.update(FEATURE_BLOCKS[blk["kind"]](df, blk))
        names = list(cols)
        X = np.column_stack([cols[c] for c in names]) if names else np.zeros((len(df), 0))
        fit = LEARNERS[ls["kind"]][0]
        arm: Dict[str, Any] = {"status": "ok", "features": names, "windows": {}}
        keep = bool(cv.get("row_bootstrap"))
        try:
            for wname, wf in windows.items():
                vals, ntest, oos = [], 0, []
                for tr, te in wf:
                    prm = dict(ls.get("params") or {})
                    if ent_all is not None and ls["kind"] in ENTITY_AWARE:
                        prm["_entity_tr"], prm["_entity_te"] = ent_all[tr], ent_all[te]
                    out = fit(X[tr], y_all[tr], X[te], k, prm)
                    vals.append(compute_metric(metric, y_all[te], out, classes))
                    ntest += len(te)
                    if keep:
                        oos.append((te, np.asarray(out)))
                arm["windows"][wname] = {"fold_metric": vals, "n_test_rows": ntest}
                if keep:   # in-memory only (popped before the verdict is written): the rows behind the row bootstrap
                    arm["windows"][wname]["_oos"] = (np.concatenate([t for t, _ in oos]) if oos else np.zeros(0, int),
                                                     np.concatenate([o for _, o in oos]) if oos else np.zeros(0))
        except Unavailable as e:
            arm = {"status": "unavailable", "reason": str(e)}
        except Exception as e:  # allow-silent: one arm breaking is contained and recorded as status=error + reason in the result
            arm = {"status": "error", "reason": f"{type(e).__name__}: {e}"}
        res["arms"][name] = arm
    if ent_col:
        res["n_entities"] = int(df[ent_col].nunique())
    if cv.get("row_bootstrap"):
        res["_y"], res["_classes"] = y_all, classes
    return res


# ── statistics + rule ────────────────────────────────────────────────────────
def paired_delta(a: List[float], b: List[float]) -> Dict[str, Any]:
    d = np.array([x - y for x, y in zip(a, b)], dtype=float)
    d = d[~np.isnan(d)]
    n = len(d)
    if n == 0:
        return {"n_folds": 0, "mean": None, "ci95": None}
    mean = float(d.mean())
    if n < 2:
        return {"n_folds": n, "mean": mean, "ci95": None, "note": "single fold: no interval"}
    se = float(d.std(ddof=1) / math.sqrt(n))
    t = _T95[n - 2] if n - 1 <= len(_T95) else 1.96
    return {"n_folds": n, "mean": mean, "ci95": [mean - t * se, mean + t * se],
            "sign_consistent": bool(np.all(d > 0) or np.all(d < 0))}


def block_bootstrap_delta(y: np.ndarray, out_a: np.ndarray, out_b: np.ndarray, metric: str, classes: List[Any],
                          sign: float, block_rows: int, n_boot: int, seed: int) -> Dict[str, Any]:
    """Paired moving-block bootstrap of the POOLED metric delta sign x (metric(a) - metric(b)) on the SAME rows.
    Rows are in out-of-sample time order; circular blocks of ``block_rows`` keep the serial dependence of
    overlapping labels inside a block. Percentile 95% interval."""
    n = len(y)
    if n < 2 * max(1, block_rows):
        return {"n_rows": int(n), "mean": None, "ci95": None, "note": "too few rows for the block length"}
    point = sign * (compute_metric(metric, y, out_a, classes) - compute_metric(metric, y, out_b, classes))
    rng = np.random.default_rng(seed)
    nb = int(math.ceil(n / block_rows))
    reps = np.empty(n_boot)
    for i in range(n_boot):
        starts = rng.integers(0, n, nb)
        idx = ((starts[:, None] + np.arange(block_rows)[None, :]) % n).ravel()[:n]
        reps[i] = sign * (compute_metric(metric, y[idx], out_a[idx], classes)
                          - compute_metric(metric, y[idx], out_b[idx], classes))
    lo, hi = np.nanpercentile(reps, [2.5, 97.5])
    return {"n_rows": int(n), "mean": float(point), "ci95": [float(lo), float(hi)], "sd": float(np.nanstd(reps, ddof=1)),
            "block_rows": int(block_rows), "n_boot": int(n_boot), "seed": int(seed)}


def _attach_bootstrap(deltas: Dict[str, Any], groups: Dict[str, Any], metric: str, better_high: bool,
                      cfg: Dict[str, Any]) -> None:
    """Adds ``boot`` to each deltas[group][window][learner][ref] whose two arms scored the SAME test rows."""
    sign = 1.0 if better_high else -1.0
    for g, by_w in deltas.items():
        gr = groups[g]
        for w, by_l in by_w.items():
            for lname, by_r in by_l.items():
                for r, d in by_r.items():
                    la = ((gr["arms"].get(lname) or {}).get("windows") or {}).get(w, {}).get("_oos")
                    ra = ((gr["arms"].get(r) or {}).get("windows") or {}).get(w, {}).get("_oos")
                    if la is None or ra is None or len(la[0]) != len(ra[0]) or not np.array_equal(la[0], ra[0]):
                        d["boot"] = {"mean": None, "ci95": None, "note": "arms did not score identical rows"}
                        continue
                    d["boot"] = block_bootstrap_delta(gr["_y"][la[0]], la[1], ra[1], metric, gr["_classes"], sign,
                                                      int(cfg.get("block_rows", 96)), int(cfg.get("n_boot", 1000)),
                                                      int(cfg.get("seed", 0)))


def _strip_private(groups: Dict[str, Any]) -> None:
    for gr in groups.values():
        gr.pop("_y", None)
        gr.pop("_classes", None)
        for arm in gr.get("arms", {}).values():
            for wd in (arm.get("windows") or {}).values():
                wd.pop("_oos", None)


def build_deltas(groups: Dict[str, Any], names: List[str], refs: List[str], windows: List[str],
                 better_high: bool) -> Dict[str, Any]:
    """deltas[group][window][learner][ref] — signed so that POSITIVE always means 'learner is better'."""
    out: Dict[str, Any] = {}
    sign = 1.0 if better_high else -1.0
    for g, gr in groups.items():
        for w in windows:
            for lname in names:
                for r in refs:
                    la, ra = gr["arms"].get(lname, {}), gr["arms"].get(r, {})
                    lv = (la.get("windows") or {}).get(w, {}).get("fold_metric")
                    rv = (ra.get("windows") or {}).get(w, {}).get("fold_metric")
                    if lv is None or rv is None or len(lv) != len(rv):
                        continue
                    d = paired_delta([sign * x for x in lv], [sign * x for x in rv])
                    out.setdefault(g, {}).setdefault(w, {}).setdefault(lname, {})[r] = d
    return out


_OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, "<": lambda a, b: a < b}


def _clause_value(cl: Dict[str, Any], d: Optional[Dict[str, Any]]) -> Optional[float]:
    """The number a clause compares: the fold-level paired mean (default, unchanged), or with ``stat`` the row-level
    block bootstrap's point delta (``boot_mean``) or 95% lower bound (``boot_ci_low``)."""
    if not d:
        return None
    stat = cl.get("stat", "mean")
    if stat == "mean":
        return d.get("mean")
    b = d.get("boot") or {}
    if stat == "boot_mean":
        return b.get("mean")
    if stat == "boot_ci_low":
        return (b.get("ci95") or [None])[0]
    raise ValueError(f"unknown clause stat {stat!r}")


def _clause_holds(cl: Dict[str, Any], cand: str, deltas: Dict[str, Any], baseline: str) -> Tuple[bool, str]:
    ref = baseline if cl["vs"] == "baseline" else cl["vs"]
    win = cl.get("window", "cv")
    groups = cl.get("group", "any")
    glist = [groups] if isinstance(groups, str) and groups != "any" else (groups if isinstance(groups, list) else None)

    def one(g: str) -> Optional[bool]:
        d = _clause_value(cl, deltas.get(g, {}).get(win, {}).get(cand, {}).get(ref))
        if d is None:
            return None
        return _OPS[cl["op"]](d, float(cl["value"]))
    if glist is None:   # any group
        vals = [one(g) for g in deltas]
        return any(v is True for v in vals), f"any group {cl['op']} {cl['value']} vs {ref}/{win}"
    vals = [one(g) for g in glist]
    return (all(v is True for v in vals) and len(vals) > 0), f"{glist} {cl['op']} {cl['value']} vs {ref}/{win}"


def _clause_evaluable(cl: Dict[str, Any], cand: str, deltas: Dict[str, Any], baseline: str) -> bool:
    """True when every group the clause names has a measured delta (mean not None) in its window."""
    ref = baseline if cl["vs"] == "baseline" else cl["vs"]
    win = cl.get("window", "cv")
    groups = cl.get("group", "any")
    glist = list(deltas) if groups == "any" else ([groups] if isinstance(groups, str) else list(groups or []))
    return bool(glist) and all(_clause_value(cl, deltas.get(g, {}).get(win, {}).get(cand, {}).get(ref)) is not None
                               for g in glist)


def evaluate_rule(rule: Dict[str, Any], deltas: Dict[str, Any], candidates: List[str], baseline: str,
                  arm_status: Dict[str, str], min_folds: int, folds_seen: int) -> Dict[str, Any]:
    """Apply the REGISTERED machine rule. PASS: some candidate meets ALL ``pass_if`` clauses.
    FAIL: ``fail_if_no_candidate_reaches`` is declared AND no candidate meets ANY of its clauses AND every
    candidate was evaluated. Otherwise INDETERMINATE. Too few folds is INDETERMINATE regardless."""
    detail: Dict[str, Any] = {"candidates": {}}
    if folds_seen < min_folds:
        return {"verdict": "indeterminate", "why": f"only {folds_seen} usable folds < min_folds {min_folds}", **detail}
    passed = []
    for c in candidates:
        if arm_status.get(c) != "ok":
            detail["candidates"][c] = {"evaluated": False, "status": arm_status.get(c)}
            continue
        checks = [(_clause_holds(cl, c, deltas, baseline), cl) for cl in rule.get("pass_if", [])]
        ok = bool(checks) and all(r[0] for r, _ in checks)
        detail["candidates"][c] = {"evaluated": True, "passes_all": ok,
                                   "clauses": [{"holds": r[0], "what": r[1]} for r, _ in checks]}
        if ok:
            passed.append(c)
    if passed:
        return {"verdict": "pass", "why": f"candidate(s) {passed} meet every pass_if clause", "passing": passed, **detail}
    floor = rule.get("fail_if_no_candidate_reaches")
    evaluated_all = all(arm_status.get(c) == "ok" for c in candidates)
    if floor is not None:
        alive = [c for c in candidates if arm_status.get(c) == "ok"
                 and any(_clause_holds(cl, c, deltas, baseline)[0] for cl in floor)]
        # ⚠️ A floor clause over a window that produced NO folds (mean None -- e.g. an empty
        # 30-day holdout) was never measured; reading it as "does not hold" landed FAIL on
        # RQ-20261012-75b2-25/-27 whose own rules say holdout rows < 20 is INDETERMINATE
        # (RESEARCH-GRADE-BACKLOG, 2026-10-15). A FAIL needs every floor clause evaluated.
        unmeasured = sorted({_clause_holds(cl, c, deltas, baseline)[1] for c in candidates
                             if arm_status.get(c) == "ok" for cl in floor
                             if not _clause_evaluable(cl, c, deltas, baseline)})
        if not alive and evaluated_all and unmeasured:
            return {"verdict": "indeterminate",
                    "why": f"no candidate reaches the floor, but floor clause(s) {unmeasured} have no measured "
                           "folds -- an unmeasured window is not a FAIL", **detail}
        if not alive and evaluated_all:
            return {"verdict": "fail", "why": "no candidate reaches the registered floor on any clause", **detail}
        if not alive and not evaluated_all:
            return {"verdict": "indeterminate",
                    "why": "no evaluated candidate reaches the floor, but some declared arms were unavailable — "
                           "a FAIL closes only what was tested, so this is not a FAIL", **detail}
    return {"verdict": "indeterminate", "why": "between the pass bar and the fail floor", **detail}


def headline_checks(rule: Dict[str, Any], deltas: Dict[str, Any], baseline: str) -> List[Dict[str, Any]]:
    out = []
    for h in rule.get("headline_checks") or []:
        cl = {"group": h.get("group", "any"), "vs": h.get("vs", "baseline"), "window": h.get("window", "cv"),
              "op": h["op"], "value": h["value"]}
        holds, what = _clause_holds(cl, h["learner"], deltas, baseline)
        out.append({"name": h.get("name", h["learner"]), "holds": holds, "what": f"{h['learner']}: {what}"})
    return out


# ── unit driver ──────────────────────────────────────────────────────────────
def metric_caveats(metric: str, baseline_kind: Optional[str], k: int) -> List[str]:
    """Reading caveats recorded beside the verdict (never change it: the rule is registered).

    IDEA-REVIEW-1016 (2026-10-16): on a k>=3-class DIRECTION label, macro-F1 of the class PRIOR is below
    chance (it predicts one class, so it scores F1>0 on one class only: ~0.22 measured on the 3-class
    direction labels, vs ~1/k = 0.33 for a uniform coin). A "lift vs prior" on macro-F1 can therefore be
    pure chance. Log-loss / Brier vs the prior is a proper, chance-calibrated comparison -- prefer it
    when registering a direction unit (research/queue/PLANNING.md section 1)."""
    out: List[str] = []
    if metric in ("macro_f1", "accuracy") and baseline_kind == "prior" and k >= 3:
        out.append(f"{metric} vs a class-prior baseline on a {k}-class label is not chance-corrected "
                   f"(a uniform coin scores ~{1.0 / k:.2f} macro-F1 while the prior scores below it); a lift "
                   "here may be chance -- read logloss/brier for the same arms before acting")
    return out


NULL_KINDS = ("shuffled_target", "synthetic_martingale")


def null_variant(df, spec: Dict[str, Any], kind: str, seed: int):
    """A copy of ``df`` (sorted exactly as ``run_group`` sorts it) whose TARGET carries no information about the features. ``kind`` in NULL_KINDS."""
    import pandas as pd
    ds = spec["dataset"]
    ts_col, target, ent = ds.get("ts_col", "ts"), ds["target"], ds.get("entity_col")
    d = df.dropna(subset=[target])
    d = (d.sort_values([ts_col, ent], kind="mergesort") if ent else d.sort_values(ts_col)).reset_index(drop=True)
    n, rng = len(d), np.random.default_rng(seed)
    y = d[target].to_numpy()
    if kind == "shuffled_target":
        out = y.copy()
        for seg in np.array_split(np.arange(n), int((spec.get("cv") or {}).get("folds", 5)) + 1):
            out[seg] = y[rng.permutation(seg)]
        d[target] = out
    elif kind == "synthetic_martingale":
        e = rng.standard_normal(n)                       # i.i.d. mean-zero increments: no predictable component by construction
        if spec.get("task", "classification") == "classification":
            classes = sorted(pd.Series(y).dropna().unique().tolist(), key=str)
            share = np.array([np.sum(y == c) for c in classes], dtype=float) / max(n, 1)
            rank = np.argsort(np.argsort(e)) / max(n, 1)
            idx = np.minimum(np.searchsorted(np.cumsum(share), rank, side="right"), len(classes) - 1)
            d[target] = pd.Series([classes[i] for i in idx], index=d.index)
        else:
            d[target] = e * float(np.nanstd(y.astype(float)))
    else:
        raise ValueError(f"unknown null control {kind!r} (expected one of {NULL_KINDS})")
    return d


def run_null_controls(spec: Dict[str, Any], gdata: Dict[str, Any], learners: Dict[str, Any], status: Dict[str, Optional[str]],
                      metric: str, better_high: bool, baseline: str, candidates: List[str], windows: List[str],
                      rule: Dict[str, Any]) -> Dict[str, Any]:
    """Re-run baseline + candidates on each null variant and apply the REGISTERED rule unchanged. Returns {kind: {verdict, cleared, passing, why}}."""
    nc = spec.get("null_controls") or {}
    kinds = list(nc.get("kinds") or NULL_KINDS)
    seed = int(nc.get("seed", 20261128))
    sub = {n: learners[n] for n in [baseline, *candidates]}
    out: Dict[str, Any] = {}
    for ki, kind in enumerate(kinds):
        groups = {g: run_group(null_variant(df, spec, kind, seed + 1000 * ki + gi), spec, sub, metric, status)
                  for gi, (g, df) in enumerate(sorted(gdata.items()))}
        arm_status = {}
        for n in sub:
            sts = {gr["arms"][n]["status"] for gr in groups.values()}
            arm_status[n] = "ok" if sts == {"ok"} else sorted(sts - {"ok"})[0]
        deltas = build_deltas(groups, list(candidates), [baseline], windows, better_high)
        if (spec.get("cv") or {}).get("row_bootstrap"):
            _attach_bootstrap(deltas, groups, metric, better_high, spec["cv"]["row_bootstrap"])
        _strip_private(groups)
        folds = min((len((gr["arms"][baseline].get("windows") or {}).get("cv", {}).get("fold_metric") or [])
                     for gr in groups.values()), default=0)
        g = evaluate_rule(rule, deltas, list(candidates), baseline, arm_status, int(rule.get("min_folds", 3)), folds)
        out[kind] = {"verdict": g["verdict"], "cleared": g["verdict"] == "pass", "passing": g.get("passing", []), "why": g["why"],
                     "arm_status": arm_status, "n_folds_cv_min_over_groups": folds, "seed": seed + 1000 * ki}
    return out


def run_spec(spec: Dict[str, Any], *, unit: str = "(inline)") -> Dict[str, Any]:
    """Run one ml_bakeoff block end to end; returns the verdict.json dict."""
    t0 = time.time()
    learners = spec["learners"]
    baseline = spec["baseline"]
    candidates = list(spec.get("candidates") or [])
    controls = list(spec.get("controls") or [])
    for n in [baseline, *candidates, *controls]:
        if n not in learners:
            raise ValueError(f"{n!r} is not in ml_bakeoff.learners")
    metric = spec["metric"]
    better_high = metric_higher_is_better(metric, spec.get("higher_is_better"))
    status = {n: probe_learner(ls["kind"], ls.get("params") or {}) for n, ls in learners.items()}
    gdata = load_groups(spec["dataset"])
    for g, df in gdata.items():
        df.attrs["group"] = g
    groups = {g: run_group(df, spec, learners, metric, status) for g, df in gdata.items()}
    arm_status: Dict[str, str] = {}
    for n in learners:
        sts = {gr["arms"][n]["status"] for gr in groups.values()}
        arm_status[n] = "ok" if sts == {"ok"} else sorted(sts - {"ok"})[0] if sts - {"ok"} else "ok"
    windows = ["cv"] + (["holdout"] if spec["dataset"].get("holdout_after") else [])
    refs = [baseline, *controls]
    deltas = build_deltas(groups, [n for n in learners if n != baseline], refs, windows, better_high)
    if (spec.get("cv") or {}).get("row_bootstrap"):
        _attach_bootstrap(deltas, groups, metric, better_high, spec["cv"]["row_bootstrap"])
    _strip_private(groups)
    folds_seen = min((len((gr["arms"][baseline].get("windows") or {}).get("cv", {}).get("fold_metric") or [])
                      for gr in groups.values()), default=0)
    rule = spec.get("rule") or {}
    graded = evaluate_rule(rule, deltas, candidates, baseline, arm_status,
                           int(rule.get("min_folds", 3)), folds_seen)
    null_block = None
    nc_spec = spec.get("null_controls")
    if nc_spec is not None and (graded["verdict"] == "pass" or nc_spec.get("always")):
        null_block = run_null_controls(spec, gdata, learners, status, metric, better_high, baseline, candidates, windows, rule)
        cleared = sorted(k for k, v in null_block.items() if v["cleared"])
        if cleared and graded["verdict"] == "pass":
            graded = {**graded, "verdict": "fail", "null_control_cleared": cleared,
                      "why": f"NULL CONTROL CLEARED: the registered pass_if also passes on {cleared} (data with no signal), so the pass is not evidence; "
                             f"real-data result was: {graded['why']}"}
    base_ok = arm_status.get(baseline) == "ok"
    rows = sum(gr["arms"][baseline].get("windows", {}).get("cv", {}).get("n_test_rows", 0)
               for gr in groups.values() if base_ok)
    licences = {n: {"kind": ls["kind"], "licence": LEARNERS[ls["kind"]][1] if ls["kind"] in LEARNERS else "?",
                    "research_only": LEARNERS[ls["kind"]][2] if ls["kind"] in LEARNERS else False,
                    "weights": ls.get("weights_note", "")} for n, ls in learners.items()}
    caveats = metric_caveats(metric, learners.get(baseline, {}).get("kind"),
                             max((len(gr.get("classes") or []) for gr in groups.values()), default=0))
    measurement = {"engine": "scripts/research/ml_bakeoff.py", "metric": metric, "higher_is_better": better_high,
                   "metric_caveats": caveats,
                   "delta_sign": "positive = learner better than reference", "baseline": baseline,
                   "controls": controls, "candidates": candidates, "arm_status": arm_status,
                   "torch_devices": sorted(set(TORCH_DEVICES_USED)), "torch_gru_fit": list(TORCH_GRU_FIT_INFO),
                   "groups": groups, "deltas": deltas, "rule_evaluation": graded,
                   "headline_checks": headline_checks(rule, deltas, baseline),
                   "licences": licences, "n_folds_cv_min_over_groups": folds_seen,
                   "seconds": round(time.time() - t0, 1)}
    if null_block is not None:
        measurement["null_controls"] = null_block
    if POOLED_FILES:   # pooled population, named file by file (ML-GRU-POOLED-BP2)
        measurement["pooled_files"] = {"n": len(POOLED_FILES), "files": [os.path.relpath(f, os.environ.get("ML_DATA_ROOT") or ".")
                                                                        for f in POOLED_FILES]}
    if not base_ok:
        return {"verdict": "not_applicable", "read_state": "producer_failed", "n": None,
                "population": f"{unit}: the BASELINE arm {baseline!r} could not run ({arm_status.get(baseline)}) — NEVER MEASURED",
                "note": "baseline unavailable/errored: nothing is graded against a missing baseline", "measurement": measurement}
    if rows == 0:
        return {"verdict": "not_applicable", "read_state": "no_data", "n": 0,
                "population": f"{unit}: no usable folds (dataset too short for cv.folds/embargo)",
                "note": "no_data: looked, the dataset produced zero evaluable test rows", "measurement": measurement}
    unavailable = {n: next((gr["arms"][n].get("reason") for gr in groups.values() if gr["arms"][n].get("reason")), s)
                   for n, s in arm_status.items() if s != "ok"}
    return {"verdict": graded["verdict"], "read_state": "measured", "n": int(rows),
            "population": (f"{len(groups)} group(s) {sorted(groups)}; baseline {baseline}; candidates "
                           f"{candidates}; metric {metric}; n = baseline OOS test rows summed over groups; "
                           f"cv folds per group >= {folds_seen}"),
            "note": graded["why"] + (f" | UNAVAILABLE ARMS: {unavailable}" if unavailable else "")
                    + (f" | METRIC CAVEAT: {caveats[0]}" if caveats else ""),
            "measurement": measurement}


def load_unit_spec(unit: str, queue_dir: Optional[Path] = None) -> Dict[str, Any]:
    import yaml
    qd = queue_dir or (_REPO / "research" / "queue")
    raw = yaml.safe_load((qd / f"{unit}.yaml").read_text(encoding="utf-8")) or {}
    spec = raw.get("ml_bakeoff")
    if not isinstance(spec, dict):
        raise ValueError(f"{unit}: no `ml_bakeoff:` block in the unit file")
    return spec


def _self_test_caveats() -> None:
    assert metric_caveats("macro_f1", "prior", 3) and metric_caveats("accuracy", "prior", 4)
    assert metric_caveats("macro_f1", "prior", 2) == [] and metric_caveats("logloss", "prior", 3) == []
    assert metric_caveats("macro_f1", "lightgbm", 3) == []


def _self_test() -> int:
    _self_test_caveats()
    spec = {"task": "classification", "metric": "macro_f1",
            "dataset": {"kind": "synthetic", "groups": ["A", "B"], "n": 2400, "signal": 2.0, "ts_col": "ts",
                        "target": "label", "features": ["x0", "x1", "x2", "x3"]},
            "cv": {"folds": 4, "embargo_rows": 10, "min_train_frac": 0.4},
            "baseline": "prior", "controls": [], "candidates": ["logit", "ghost"],
            "learners": {"prior": {"kind": "prior"}, "logit": {"kind": "numpy_logit"},
                         "ghost": {"kind": "tabpfn"}},
            "rule": {"min_folds": 3, "pass_if": [{"group": ["A", "B"], "vs": "baseline", "op": ">=", "value": 0.0}],
                     "fail_if_no_candidate_reaches": [{"group": "any", "vs": "baseline", "op": ">", "value": 0.02}]}}
    v = run_spec(spec, unit="selftest")
    assert v["read_state"] == "measured" and v["verdict"] in ("pass", "indeterminate"), v
    assert v["measurement"]["arm_status"]["logit"] == "ok"
    # an empty window (holdout with no folds) is unmeasured: never a FAIL (RESEARCH-GRADE-BACKLOG)
    nofold = {"n_folds": 0, "mean": None, "ci95": None}
    dl = {"ALL": {"cv": {"c": {"prior": {"n_folds": 5, "mean": -0.01}}}, "holdout": {"c": {"prior": nofold}}}}
    floor = [{"group": ["ALL"], "vs": "baseline", "op": ">=", "value": 0.1, "window": w} for w in ("cv", "holdout")]
    ev = evaluate_rule({"pass_if": floor, "fail_if_no_candidate_reaches": floor}, dl, ["c"], "prior", {"c": "ok"}, 3, 5)
    assert ev["verdict"] == "indeterminate" and "no measured" in ev["why"], ev
    dl["ALL"]["holdout"]["c"]["prior"] = {"n_folds": 1, "mean": -0.01}
    assert evaluate_rule({"pass_if": floor, "fail_if_no_candidate_reaches": floor}, dl, ["c"], "prior",
                         {"c": "ok"}, 3, 5)["verdict"] == "fail"
    # row bootstrap (FRONTIER-Q-GRU-RESOLVABLE): opt-in; absent = byte-identical; present = a CI the rule can read
    assert all("boot" not in d for g in v["measurement"]["deltas"].values() for w in g.values()
               for lv in w.values() for d in lv.values())
    sb = json.loads(json.dumps(spec))
    sb["cv"]["row_bootstrap"] = {"block_rows": 20, "n_boot": 200, "seed": 1}
    sb["rule"]["pass_if"] = [{"group": ["A", "B"], "vs": "baseline", "op": ">", "value": 0.0, "stat": "boot_ci_low"}]
    vb = run_spec(sb, unit="selftest-boot")
    bd = vb["measurement"]["deltas"]["A"]["cv"]["logit"]["prior"]["boot"]
    assert bd["ci95"][0] <= bd["mean"] <= bd["ci95"][1] and bd["n_rows"] > 0, bd
    assert vb["measurement"]["deltas"]["A"]["cv"]["logit"]["prior"]["mean"] == \
        v["measurement"]["deltas"]["A"]["cv"]["logit"]["prior"]["mean"]          # fold-level stat untouched
    assert vb["verdict"] == "pass", vb["note"]                                      # signal 2.0: logit beats the prior
    json.dumps(vb)                                                                  # no arrays leak into the verdict
    # identical-row guard and the null case: a learner against itself has a zero delta and a CI around 0
    y = np.array([0, 1, 2] * 50)
    o = np.eye(3)[y] * 0.8 + 0.1
    z = block_bootstrap_delta(y, o, o, "macro_f1", [0, 1, 2], 1.0, 10, 100, 0)
    assert z["mean"] == 0.0 and z["ci95"] == [0.0, 0.0], z
    # NULL CONTROLS (ML-BAKEOFF-NULL-ARM): absent = byte-identical; a selective rule keeps its pass; a permissive rule is demoted
    assert "null_controls" not in v["measurement"]
    import tempfile
    import pandas as pd
    # The built-in synthetic frame hides its signal in an x0*x1 interaction and |x2| that a linear logit cannot learn (its macro_f1 'win' over
    # the prior is the metric artefact in metric_caveats, not signal), so the null-control checks use a frame with a LINEAR signal, as a CSV.
    _rng = np.random.default_rng(3)
    _n = 2400
    _x = _rng.normal(size=(_n, 4))
    _lat = 2.0 * _x[:, 0] + _rng.normal(size=_n)
    _fr = pd.DataFrame({"ts": pd.date_range("2024-01-01", periods=_n, freq="15min", tz="UTC"), "x0": _x[:, 0], "x1": _x[:, 1],
                        "x2": _x[:, 2], "x3": _x[:, 3], "label": np.digitize(_lat, np.quantile(_lat, [1 / 3, 2 / 3]))})
    _tmp = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
    _fr.to_csv(_tmp.name, index=False)
    sn = json.loads(json.dumps(spec))
    sn["dataset"] = {"kind": "csv", "path": _tmp.name, "ts_col": "ts", "target": "label", "features": ["x0", "x1", "x2", "x3"]}
    sn["candidates"] = ["logit"]
    sn["learners"].pop("ghost")
    # macro_f1 against the constant prior is NOT selective (metric_caveats): on pure noise a model that guesses all three classes scores
    # ~0.33 against the prior's ~0.2, so a macro_f1 `> 0.05` rule is cleared by a null. That is what the controls exist to expose; the
    # selective check below uses accuracy, where noise gains nothing over the prior.
    sn["metric"] = "accuracy"
    sn["rule"] = {"min_folds": 3, "pass_if": [{"group": ["ALL"], "vs": "baseline", "op": ">", "value": 0.05}]}
    base = run_spec(sn, unit="selftest-nonull")
    assert base["verdict"] == "pass" and "null_controls" not in base["measurement"], base["note"]
    sn["null_controls"] = {"seed": 7}
    sel = run_spec(sn, unit="selftest-null-selective")
    nb = sel["measurement"]["null_controls"]
    assert set(nb) == set(NULL_KINDS) and not any(x["cleared"] for x in nb.values()), nb          # signal 2.0 beats the prior; noise does not
    assert sel["verdict"] == "pass" and sel["measurement"]["deltas"] == base["measurement"]["deltas"]   # real-data numbers untouched
    sn["rule"] = {"min_folds": 3, "pass_if": [{"group": ["ALL"], "vs": "baseline", "op": ">=", "value": -1.0}]}   # passes on anything
    perm = run_spec(sn, unit="selftest-null-permissive")
    assert perm["verdict"] == "fail" and "NULL CONTROL CLEARED" in perm["note"], perm["note"]
    assert perm["measurement"]["rule_evaluation"].get("null_control_cleared") == sorted(NULL_KINDS)
    # a rule that FAILS on real data never runs the nulls unless asked (a null can only demote a pass); always: true reports them
    sn["rule"] = {"min_folds": 3, "pass_if": [{"group": ["ALL"], "vs": "baseline", "op": ">", "value": 99.0}]}
    nof = run_spec(sn, unit="selftest-null-notpass")
    assert nof["verdict"] != "pass" and "null_controls" not in nof["measurement"]
    sn["null_controls"] = {"seed": 7, "always": True}
    assert "null_controls" in run_spec(sn, unit="selftest-null-always")["measurement"]
    # the variants: shuffled keeps the marginal per segment, martingale keeps the class shares and is independent of the real target
    import pandas as pd
    fr = pd.DataFrame({"ts": pd.date_range("2025-01-01", periods=600, freq="h", tz="UTC"), "x": np.arange(600.0),
                       "label": np.repeat(["a", "b", "c"], 200)})
    sp = {"dataset": {"ts_col": "ts", "target": "label"}, "cv": {"folds": 4}, "task": "classification"}
    sh = null_variant(fr, sp, "shuffled_target", 1)
    assert sorted(sh["label"]) == sorted(fr["label"]) and (sh["label"].to_numpy() != fr["label"].to_numpy()).any()
    mg = null_variant(fr, sp, "synthetic_martingale", 1)
    assert {c: int((mg["label"] == c).sum()) for c in "abc"} == {"a": 200, "b": 200, "c": 200}
    assert (null_variant(fr, sp, "shuffled_target", 1)["label"].to_numpy() == sh["label"].to_numpy()).all()    # seeded: reproducible
    rg = null_variant(fr.assign(label=np.arange(600.0)), {**sp, "task": "regression"}, "synthetic_martingale", 1)
    assert abs(float(rg["label"].mean())) < 0.3 * float(np.arange(600.0).std())                               # mean-zero increments
    os.unlink(_tmp.name)
    print("ml_bakeoff self-test OK:", v["verdict"], v["note"][:80])
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--unit")
    ap.add_argument("--out", help="directory to write verdict.json into")
    ap.add_argument("--queue-dir", default=None)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if not a.unit or not a.out:
        ap.error("--unit and --out are required")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    # On the 6 GB trainer a bake-off takes the SAME shared heavy-job lock as training; the helper is
    # inert everywhere else (CI, runner, sandbox) and fail-open on infrastructure errors.
    try:
        sys.path.insert(0, str(_REPO))
        from scripts.ml._heavy_queue import take_heavy_queue
        _lock = take_heavy_queue(f"ml-bakeoff:{a.unit}")   # noqa: F841 — held for the process lifetime
    except Exception as e:  # allow-silent: fail-open by design (the helper is inert off-trainer); stderr line printed
        print(f"ml_bakeoff: heavy-queue helper unavailable ({type(e).__name__}); proceeding unlocked", file=sys.stderr)
    try:
        verdict = run_spec(load_unit_spec(a.unit, Path(a.queue_dir) if a.queue_dir else None), unit=a.unit)
    except Exception as e:  # allow-silent: error.txt + stderr + exit 1; script_run derives producer_failed
        (out / "error.txt").write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
        print(f"ml_bakeoff: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    (out / "verdict.json").write_text(json.dumps(verdict, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"ml_bakeoff {a.unit}: verdict={verdict['verdict']} read_state={verdict['read_state']} n={verdict['n']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
