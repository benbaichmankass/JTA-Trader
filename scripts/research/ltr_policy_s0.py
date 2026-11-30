"""LTR-TIGHTEN v2 (docs/research/ltr-tighten-redesign-2026-11-29.md): a LEARNED per-bar stop-tighten policy, graded Stage-0.

The old family fired a hand-written price event and moved the stop to a fixed level; every one FAILED, and only on trades that had
already moved. This decides at EVERY bar of EVERY open trade, from the trade's own state, whether to move the stop and to which level.

Target (per trade, bar j, level L in LEVELS): GBA(j, L) = net R of the trade if the stop moves to +L R from bar j+1
(``ltr_action_trigger_s0.price_tighten_be``, full cost stack) minus the trade's recorded hold net R. Only levels that leave room
(price_tighten_be not None) are candidates. State at the close of bar j: bars since entry, open R, peak R, give-back from peak,
ATR in R, room above the level in ATR, and the leg one-hot. NO information after bar j except the next open the pricer's room test
already uses.
Policy: walk-forward by calendar fold (fit on trades of EARLIER folds only, RidgeCV per level on standardised state; fold 0 has no
policy and holds). A trade tightens at the FIRST bar where the best candidate level's predicted GBA > MARGIN (fixed, not tuned), once.
Graded by ``ltr_action_trigger_s0.grade`` (RULE-AM-RISK-ADJUSTED-V1; 200 matched random-intervention books: same trades, random bar and
random level from LEVELS) against hold. Gates this adds or changes: none.

    python3 scripts/research/ltr_policy_s0.py --out DIR            # all committed corpora
    python3 scripts/research/ltr_policy_s0.py --self-test
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import yaml  # noqa: E402

import am_risk_adjusted as ra  # noqa: E402
import live_review_outcomes as lro  # noqa: E402
import ltr_action_trigger_s0 as lsa  # noqa: E402

LEVELS = (0.0, 0.25, 0.5, 1.0)     # stop moved to +L R from bar j+1 (breakeven, +0.25, +0.5, +1.0)
TRAIL_ATRS = (3.0, 2.0, 1.5, 1.0)  # GRID "trail": the stop moves to (close at the decision bar) - m x ATR, m in this tuple, i.e. a level RELATIVE TO PRICE and volatility
GRID = "be"                        # "be" = the registered fixed-R grid (LEVELS); "trail" = the behind-price ATR grid (RQ-20261130 ltr-tighten-sl iteration, design doc section 6)
MARGIN = 0.02                      # fixed: act only when the predicted gain exceeds 0.02 R
FOLDS = 6
ALPHAS = [1.0, 10.0, 100.0, 1000.0]
SEED = lsa.SEED
STATE = ["k", "open_r", "peak_r", "giveback_r", "atr_r", "room_atr"]


def _levels() -> Tuple[float, ...]:
    return TRAIL_ATRS if GRID == "trail" else LEVELS


def _level_r(rec: dict, j: int, L: float) -> Optional[float]:
    """The stop level in R (relative to entry) that grid value ``L`` means at bar j: ``be`` = L itself; ``trail`` = close_j - L x ATR_j (None
    when ATR is unread or the level is not a tighten, i.e. at or below -1 R)."""
    if GRID != "trail":
        return float(L)
    t, path, atr_r = rec["ctx"]
    a = atr_r[j]
    if a is None or a <= 0:
        return None
    lvl = float(path["close"][j]) - float(L) * float(a)
    return lvl if lvl > -1.0 else None


def _price(rec: dict, j: int, level: float) -> Optional[Tuple[float, Any]]:
    t, path, atr_r = rec["ctx"]
    lvl = _level_r(rec, j, level)
    if lvl is None:
        return None
    return lsa.price_tighten_be(t, path, j, be_plus_r=lvl, min_room_atr=1.0, atr_r=atr_r)


def state_rows(rec: dict, legs: List[str]) -> List[dict]:
    """One row per (bar j, level L) where the tighten is applicable: state + target GBA. Pure per-trade, causal in the state."""
    t, path, atr_r = rec["ctx"]
    out = []
    peak = -1e9
    for j in range(rec["n_bars"]):
        peak = max(peak, float(path["hi"][j]))
        a = atr_r[j]
        if a is None or a <= 0:
            continue
        close = float(path["close"][j])
        for L in _levels():
            v = _price(rec, j, L)
            if v is None:
                continue
            lvl = _level_r(rec, j, L)
            row = {"key": rec["key"], "j": j, "L": L, "k": float(j), "open_r": close, "peak_r": peak, "giveback_r": peak - close,
                   "atr_r": float(a), "room_atr": (float(path["open"][j + 1]) - lvl) / float(a), "gba": float(v[0]) - rec["net_r"]}
            for lg in legs:
                row[f"leg_{lg}"] = 1.0 if rec["leg"] == lg else 0.0
            out.append(row)
    return out


def _features(legs: List[str]) -> List[str]:
    return STATE + [f"leg_{lg}" for lg in legs]


FAMILY = "ridge"                   # "ridge" = the graded linear policy; "gbdt" = the descriptive twin (docs section 2.3c): same state, same targets,
                                   # same margin and walk-forward, per-level HistGradientBoostingRegressor in place of RidgeCV. Reported, NEVER a graded arm.
GBDT_PARAMS = dict(max_iter=150, learning_rate=0.05, max_depth=3, min_samples_leaf=40, l2_regularization=1.0, random_state=SEED)


def _make_regressor():
    if FAMILY == "gbdt":
        from sklearn.ensemble import HistGradientBoostingRegressor  # noqa: PLC0415
        return HistGradientBoostingRegressor(**GBDT_PARAMS)
    from sklearn.linear_model import RidgeCV  # noqa: PLC0415
    return RidgeCV(alphas=ALPHAS)


def fit_level_models(rows: List[dict], legs: List[str]) -> Dict[float, Any]:
    feats = _features(legs)
    models: Dict[float, Any] = {}
    for L in _levels():
        sub = [r for r in rows if r["L"] == L]
        if len(sub) < 200:
            continue
        x = np.array([[r[f] for f in feats] for r in sub], float)
        mu, sd = x.mean(0), x.std(0)
        sd[sd == 0] = 1.0
        y = np.array([r["gba"] for r in sub], float)
        models[L] = (_make_regressor().fit((x - mu) / sd, y), mu, sd)
    return models


def first_fire(rec: dict, models: Dict[float, Any], legs: List[str], margin: float = MARGIN, max_peak_r: Optional[float] = None) -> Optional[Tuple[int, float]]:
    """First bar j whose best applicable level has predicted GBA > margin -> (j, level), else None."""
    if not models:
        return None
    feats = _features(legs)
    rows = [r for r in state_rows(rec, legs) if (max_peak_r is None or r["peak_r"] < max_peak_r) and r["L"] in models]
    if not rows:
        return None
    # one batched predict per level (identical values to a per-row predict; a per-row call made the gbdt twin ~1000x slower)
    pred: Dict[int, float] = {}
    for L in {r["L"] for r in rows}:
        idx = [i for i, r in enumerate(rows) if r["L"] == L]
        m, mu, sd = models[L]
        x = (np.array([[rows[i][f] for f in feats] for i in idx], float) - mu) / sd
        # provenance: predict — the regressor's .predict (RidgeCV or the gbdt twin) is the regressed give-back-avoided R (a gain in R), not a probability
        for i, v in zip(idx, m.predict(x)):
            pred[i] = float(v)
    by_j: Dict[int, List[Tuple[float, float]]] = {}
    for i, r in enumerate(rows):
        by_j.setdefault(r["j"], []).append((pred[i], r["L"]))
    for j in sorted(by_j):
        best = None
        for p_, lv in by_j[j]:
            if best is None or p_ > best[0]:
                best = (p_, lv)
        if best is not None and best[0] > margin:
            return j, best[1]
    return None


def attach_policy(recs: List[dict], max_peak_r: Optional[float] = None) -> Dict[str, Any]:
    """Walk-forward: fold f's trades use a model fit on trades of folds < f. Sets rec['act']['policy'] and a random-(bar, level) rec['at']."""
    legs = sorted({r["leg"] for r in recs})
    holds = [{"entry_time": r["entry_time"]} for r in recs]
    edges = ra.calendar_edges(holds, FOLDS)
    fold = [next((k for k in range(len(edges) - 1) if ra._in_fold(h, edges, k)), -1) for h in holds]
    rows_by_fold: Dict[int, List[dict]] = {}
    for r, f in zip(recs, fold):
        rows_by_fold.setdefault(f, []).extend(state_rows(r, legs))
    info: Dict[str, Any] = {"folds": FOLDS, "legs": legs, "per_fold": {}}
    for f in range(FOLDS):
        train = [x for g in range(f) for x in rows_by_fold.get(g, []) if max_peak_r is None or x["peak_r"] < max_peak_r]
        models = fit_level_models(train, legs) if f > 0 else {}
        n_fire = 0
        for r, fr in zip(recs, fold):
            if fr != f or not models:
                continue
            ff = first_fire(r, models, legs, max_peak_r=max_peak_r)
            if ff is None:
                continue
            v = _price(r, ff[0], ff[1])
            if v is not None:
                r["act"]["policy"] = v
                n_fire += 1
        info["per_fold"][str(f)] = {"train_rows": len(train), "levels_fit": sorted(models), "fired": n_fire}

    def make_at(rec: dict) -> Callable[[int], Optional[Tuple[float, Any]]]:
        def at(j: int, _r=rec) -> Optional[Tuple[float, Any]]:
            lv = _levels()[random.Random(f"{SEED}:{_r['key']}:{j}").randrange(len(_levels()))]
            return _price(_r, j, lv)
        return at
    for r in recs:
        r["at"] = make_at(r)
    return info


def run(args: argparse.Namespace, candle_loader: Optional[Callable[..., Any]] = None,
        corpora: Optional[List[Tuple[str, dict, List[dict]]]] = None) -> Dict[str, Any]:
    cfg = yaml.safe_load((REPO / "config/live_trade_review.yaml").read_text())["due"]
    corpora = corpora if corpora is not None else lsa.load_corpora(Path(args.corpus_dir), args.legs.split(",") if args.legs else None)
    opts = {"partial_frac": 0.5, "tp_keep": 0.5, "pivot_bars": 5, "pivot_buffer_atr": 0.1, "max_real_tp_r": 10.0,
            "be_plus_r": 0.25, "min_room_atr": 1.0}
    recs, excluded = lsa.build_trades(corpora, action="tighten_be", triggers=[], cfg=cfg, opts=opts, candle_loader=candle_loader)
    pop = (f"{len(recs)} trades priced of {sum(len(r) for _, _, r in corpora)} in {len(corpora)} committed Stage-0 corpora "
           f"({', '.join(lbl for lbl, _, _ in corpora)}); learned per-bar tighten policy, grid {GRID}, levels {list(_levels())}, margin {MARGIN}")
    base = {"schema": "ltr_policy_s0/v1", "family": FAMILY, "grid": GRID, "levels": list(_levels()), "margin": MARGIN, "population": pop,
            "computed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "excluded": dict(excluded),
            "by_leg_priced": dict(Counter(r["leg"] for r in recs)), "provenance": "MEASURED"}
    if not recs:
        return {**base, "verdict": "indeterminate", "read_state": "no_data", "n": None, "note": "no trade could be priced"}
    info = attach_policy(recs, getattr(args, "max_peak_r", None))
    g = lsa.grade(recs, action="tighten_be", triggers=["policy"], draws=args.draws, beat_frac=args.min_control_beat_frac, n_cmp=args.n_comparisons)
    cand = {c: {k: r[k] for k in ("verdict", "label", "r_cost_per_trade", "dd_cut_pct", "cvar5_cut_pct", "folds_held", "n_folds",
                                  "clauses", "controls", "L1_drop_best_leg", "s0_report", "vs_best_static_mean_dR")}
            for c, r in g["candidates"].items()}
    n_fired = sum(1 for r in recs if "policy" in r["act"])
    verdict = g["verdict"]
    note = (f"SCREEN under {ra.RULE_ID} (per-trade R; graduation_eligible false). n_fired {n_fired}; "
            + "; ".join(f"{c}: {r['verdict']} ({r['label']})" for c, r in cand.items()))
    if FAMILY == "gbdt":     # the twin is descriptive by registration (docs section 2.3c): its clauses are reported, its verdict is not a grade
        note = f"DESCRIPTIVE gbdt twin of the ridge policy (not graded; clause verdict would read {verdict}). " + note
        verdict = "indeterminate"
    return {**base, "verdict": verdict, "read_state": "measured", "n": len(recs), "n_fired": n_fired, "walk_forward": info,
            "note": note,
            "measurement": {"rule": g["rule"], "baseline_book": g["baseline_book"], "candidates": cand, "passing": g["passing"],
                            "min_control_beat_frac": args.min_control_beat_frac, "n_comparisons": args.n_comparisons}}


def _self_test() -> int:
    import pandas as pd  # noqa: F401
    fails: List[str] = []

    def check(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    for revert in (True, False):
        rows, df = lsa._synthetic(160, revert=revert)
        man = {"params": {"timeframe": "1h"}}
        corpora = [("SYN", man, rows)]
        cfg = yaml.safe_load((REPO / "config/live_trade_review.yaml").read_text())["due"]
        opts = {"partial_frac": 0.5, "tp_keep": 0.5, "pivot_bars": 5, "pivot_buffer_atr": 0.1, "max_real_tp_r": 10.0,
                "be_plus_r": 0.25, "min_room_atr": 1.0}
        recs, _ = lsa.build_trades(corpora, action="tighten_be", triggers=[], cfg=cfg, opts=opts,
                                   candle_loader=lambda *_a, **_k: (df, "syn"))
        check(f"revert={revert}: trades priced", len(recs) >= 100)
        info = attach_policy(recs)
        fired = [r for r in recs if "policy" in r["act"]]
        dT = [r["act"]["policy"][0] - r["net_r"] for r in fired]
        if revert:   # PLANTED POSITIVE: every trade gives back to -1R after +1.3R; tightening early saves ~1R
            check("planted positive: policy fires on most test-fold trades", len(fired) >= 0.5 * sum(
                1 for r in recs if info["per_fold"]))
            check("planted positive: mean dT vs hold > +0.5 R", bool(dT) and sum(dT) / len(dT) > 0.5)
        else:        # PLANTED NEGATIVE: every trade runs to +3R; any tighten stops it out early and costs R
            check("planted negative: the policy does not tighten (or costs nothing)", (not dT) or sum(dT) / len(dT) > -0.05)
    print("self-test " + ("FAILED: " + "; ".join(fails) if fails else "ok"))
    return 1 if fails else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--corpus-dir", default=str(REPO / lro.LTR_CORPUS_DIR))
    ap.add_argument("--legs", default="")
    ap.add_argument("--draws", type=int, default=200)
    ap.add_argument("--min-control-beat-frac", type=float, default=0.95)
    ap.add_argument("--n-comparisons", type=int, default=2)
    ap.add_argument("--max-peak-r", type=float, default=None, help="restrict training and firing to bars where the trade's peak R so far is below this (the loser-side question)")
    ap.add_argument("--grid", choices=["be", "trail"], default="be", help="be = fixed-R levels (registered e8b1); trail = stop at close - m x ATR, m in (3, 2, 1.5, 1)")
    ap.add_argument("--family", choices=["ridge", "gbdt"], default="ridge", help="gbdt = the descriptive twin (reported, never graded)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    global FAMILY, GRID
    FAMILY = a.family
    GRID = a.grid
    if a.self_test:
        return _self_test()
    if not a.out:
        ap.error("--out is required (or --self-test)")
    res = run(a)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "verdict.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(res["population"])
    print(res["verdict"], res.get("note", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
