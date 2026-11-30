#!/usr/bin/env python3
# wiring: research/queue/RQ-20261201-d2c1-01.yaml (row REFOCUS-D2-REGIME-CONDITION), run.command via research-script-run.yml
"""D2 regime-conditioning test (docs/research/research-refocus-2026-11-29.md section 6.1), registered before any run.

Question: on served ml_entry decisions over a window disjoint from November, would skipping entries AGAINST the regime trend label at the
decision bar (longs in a down label, shorts in an up label) have raised mean net R per decision, net of the harness cost stack?

FROZEN LABEL (registered here, before any run; the router's own trend label is ADX chop/transitional/trending and carries no direction,
so the directional label is read from the same point-in-time BTC columns the REGIME arms use, ``ml_decision_entry.regime_columns``):
    up   = btc_dist_sma1200 > 0 and btc_ret168 > 0
    down = btc_dist_sma1200 < 0 and btc_ret168 < 0
    neutral otherwise. Every input is a bar-t-close value.
The advisory vol head is not used (it carries no direction and exists only for BTC and SOL 15m).

Statistic: delta = (conditioned book - take-all book) mean net R per decision over ALL decisions; a removed decision counts 0 in the
conditioned book, so delta = -(sum of removed net R) / N. Paired day-block bootstrap, 2,000 draws, one-sided 95% bound.
Rule RULE-RQ20261201-d2c1-01-REGIME-CONDITION: PASS iff delta >= +0.02 R AND the bootstrap 5th percentile > 0 AND n >= 300 AND
>= 20% of decisions carry a non-neutral label. FAIL iff n >= 300 and delta <= 0. INDETERMINATE otherwise.
The selection window (November) and the by-side cut are reported, never graded.
Tier-1 research tooling: public Binance Vision candles, committed boosters read-only, writes only under --out.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]

RULE_ID = "RULE-RQ20261201-d2c1-01-REGIME-CONDITION"
MIN_DELTA, MIN_N, MIN_NONNEUTRAL = 0.02, 300, 0.20
BOOT, SEED = 2000, 20261201


def trend_label(dist_sma1200: np.ndarray, ret168: np.ndarray) -> np.ndarray:
    """'up' / 'down' / 'neutral' (NaN inputs -> neutral). Registered definition; see the module docstring."""
    d, r = np.asarray(dist_sma1200, float), np.asarray(ret168, float)
    out = np.full(len(d), "neutral", dtype=object)
    out[(d > 0) & (r > 0)] = "up"
    out[(d < 0) & (r < 0)] = "down"
    return out


def counter_mask(side: np.ndarray, label: np.ndarray) -> np.ndarray:
    """True where the entry is AGAINST the label: long in down, short in up."""
    side = np.asarray(side)
    return ((side == "long") & (label == "down")) | ((side == "short") & (label == "up"))


def grade(net_r: np.ndarray, side: np.ndarray, label: np.ndarray, day: np.ndarray, draws: int = BOOT, seed: int = SEED) -> dict:
    """Pure grader over per-decision arrays (one row per take-all decision)."""
    net_r = np.asarray(net_r, float)
    n = len(net_r)
    out: dict = {"rule_id": RULE_ID, "n": int(n)}
    if n == 0:
        return dict(out, verdict="indeterminate", reason="no decisions", delta=None, lb95=None)
    cm = counter_mask(side, label)
    contrib = np.where(cm, -net_r, 0.0)               # conditioned minus take-all, per decision
    delta = float(contrib.mean())
    nonneutral = float(np.mean(np.asarray(label) != "neutral"))
    days = pd.factorize(np.asarray(day))[0]
    k = int(days.max()) + 1
    sums = np.bincount(days, weights=contrib, minlength=k)
    cnts = np.bincount(days, minlength=k).astype(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, k, size=(draws, k))
    boot = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    lb = float(np.quantile(boot, 0.05))
    out.update(delta=delta, lb95=lb, n_removed=int(cm.sum()), nonneutral_share=nonneutral, n_days=k,
               take_all_mean=float(net_r.mean()), conditioned_mean=float(net_r.mean() + delta),
               sd_contrib=float(contrib.std(ddof=1)) if n > 1 else None)
    if n >= MIN_N and nonneutral >= MIN_NONNEUTRAL and delta >= MIN_DELTA and lb > 0:
        out["verdict"] = "pass"
    elif n >= MIN_N and delta <= 0:
        out["verdict"] = "fail"
    else:
        out["verdict"] = "indeterminate"
    return out


def decisions(args, win_start: str, win_end: str) -> pd.DataFrame:
    """Served-model take-all decisions on a window, each joined to the frozen trend label at its decision bar."""
    from datetime import date

    import ml_decision_entry as E
    import ml_entry_retrain as R
    cache = Path(args.cache)
    meta, models = E._frozen_models(Path(args.served))
    feats = meta["features"]
    feats = feats if isinstance(feats, list) else json.loads(feats.replace("'", '"'))
    tau = float(meta["tau"])
    if args.fetch:
        R.fetch_through(cache, E.universe(), R.plan(date.fromisoformat(args.run_date)))
    tab = E.build_table(cache, E.universe())
    a, b = pd.Timestamp(win_start, tz="UTC"), pd.Timestamp(win_end, tz="UTC") + pd.Timedelta(days=1)
    win = tab[(tab.ts >= a) & (tab.ts < b)].reset_index(drop=True)
    # provenance: predict — the served booster's regressed net R of each side (policy() thresholds at tau), not a probability
    taken = E.policy(win, models["long"].predict(win[feats]), models["short"].predict(win[feats]), tau)
    cols = E.regime_columns(cache, E.universe(), tab)       # aligned to tab rows, point-in-time
    reg = cols.assign(ts=tab["ts"].to_numpy())[["ts", "btc_ret168", "btc_dist_sma1200"]].drop_duplicates("ts")
    taken = taken.merge(reg, on="ts", how="left")
    taken["label"] = trend_label(taken["btc_dist_sma1200"].to_numpy(), taken["btc_ret168"].to_numpy())
    taken["day"] = pd.to_datetime(taken.ts, utc=True).dt.strftime("%Y-%m-%d")
    return taken


def _cut(g: pd.DataFrame) -> dict:
    r = grade(g.net_r.to_numpy(), g.side.to_numpy(), g.label.to_numpy(), g.day.to_numpy())
    return {k: r.get(k) for k in ("n", "delta", "lb95", "n_removed", "nonneutral_share", "take_all_mean", "verdict")}


def run(args) -> int:
    import holdout_lock
    import pooled_grade as PG
    t0 = time.time()
    meta_tau_end = None
    try:
        import ml_decision_entry as E
        meta, _ = E._frozen_models(Path(args.served))
        meta_tau_end = str(pd.Timestamp(meta["train_end_exclusive"]).date())
        model_id = meta.get("model_id")
    except Exception as exc:                                 # noqa: BLE001
        model_id = f"unreadable:{exc}"
    claim = holdout_lock.claim_read(args.model_id, args.fwd_start, args.fwd_end, args.unit or "d2-condition", args.reader,
                                    Path(args.ledger) if args.ledger else holdout_lock.LEDGER, train_end=meta_tau_end)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    win = decisions(args, args.fwd_start, args.fwd_end)
    g = grade(win.net_r.to_numpy(), win.side.to_numpy(), win.label.to_numpy(), win.day.to_numpy())
    sel = decisions(args, args.sel_start, args.sel_end) if args.sel_start else None
    adv = None
    if g.get("sd_contrib"):
        adv = PG.advice(max(g["n"], MIN_N), g["sd_contrib"], MIN_DELTA, 1.645, effect=MIN_DELTA)
    meas = {"schema": "ml_entry_regime_condition/1", "rule_id": RULE_ID, "served": str(args.served), "model_id": model_id,
            "window": [args.fwd_start, args.fwd_end], "holdout_claim": claim, "graded": g,
            "by_side": {s: _cut(x) for s, x in win.groupby("side")},
            "label_mix": {k: int(v) for k, v in win.label.value_counts().items()},
            "selection_window_not_graded": ({"window": [args.sel_start, args.sel_end], **_cut(sel)} if sel is not None else None),
            "advice_p_pass": adv, "elapsed_s": round(time.time() - t0)}
    (out / "summary.json").write_text(json.dumps(meas, indent=1, default=str) + "\n")
    vj = {"verdict": g["verdict"], "read_state": "measured", "n": g["n"], "measurement": meas,
          "note": (f"{RULE_ID}: delta {g.get('delta')} R/decision, 5th pct {g.get('lb95')}, n {g['n']}, removed {g.get('n_removed')}, "
                   f"non-neutral {g.get('nonneutral_share')}: {g['verdict'].upper()}"),
          "population": f"served {model_id} decisions {args.fwd_start}..{args.fwd_end}, 60-perp universe, take-all vs counter-label removed"}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(vj["note"], flush=True)
    return 0


def self_test() -> int:
    rng = np.random.default_rng(1)
    n = 2000
    side = rng.choice(["long", "short"], n)
    label = rng.choice(["up", "down", "neutral"], n)
    day = rng.integers(0, 40, n)
    # null: net R independent of label -> removing entries cannot help; delta ~ 0 (never a pass)
    r0 = rng.normal(0.0, 1.0, n)
    g0 = grade(r0, side, label, day)
    assert g0["verdict"] != "pass", g0
    # planted: counter-label entries lose 0.5 R -> conditioning helps
    cm = counter_mask(side, label)
    r1 = rng.normal(0.0, 1.0, n) - 0.5 * cm
    g1 = grade(r1, side, label, day)
    assert g1["verdict"] == "pass" and g1["delta"] > 0.05, g1
    # counter-label entries WIN -> conditioning hurts -> fail
    r2 = rng.normal(0.0, 1.0, n) + 0.5 * cm
    assert grade(r2, side, label, day)["verdict"] == "fail"
    # small n and all-neutral labels are indeterminate, never pass
    assert grade(r1[:100], side[:100], label[:100], day[:100])["verdict"] == "indeterminate"
    assert grade(r1, side, np.full(n, "neutral", dtype=object), day)["verdict"] != "pass"
    # label definition
    lab = trend_label(np.array([1, -1, 1, np.nan]), np.array([1, -1, -1, 1]))
    assert list(lab) == ["up", "down", "neutral", "neutral"], lab
    assert list(counter_mask(np.array(["long", "short", "long"]), np.array(["down", "up", "up"]))) == [True, True, False]
    print("ml_entry_regime_condition self-test OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fwd-start", dest="fwd_start", default="2026-12-01")
    ap.add_argument("--fwd-end", dest="fwd_end", default="2026-12-21")
    ap.add_argument("--sel-start", dest="sel_start", default=None, help="selection window (reported, never graded)")
    ap.add_argument("--sel-end", dest="sel_end", default=None)
    ap.add_argument("--served", default=str(REPO / "ml/served/ml_decision_entry_v1/model.json"))
    ap.add_argument("--model-id", dest="model_id", default="ENTRY-v1-d2-condition")
    ap.add_argument("--cache", default="/tmp/ml_entry_klines")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--run-date", dest="run_date", default="2026-12-22")
    ap.add_argument("--unit", default="RQ-20261201-d2c1-01")
    ap.add_argument("--reader", default="research-script-run")
    ap.add_argument("--ledger", default=None)
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
