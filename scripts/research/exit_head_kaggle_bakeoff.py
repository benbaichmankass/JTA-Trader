#!/usr/bin/env python3
# wiring: research/queue/RQ-20261118-f7c1-02.yaml run.command (ML-EXITHEAD-ROWS-KAGGLE: exit-head bake-off on kaggle_cpu from PUBLISHED market candles)
"""EXIT-HEAD BAKE-OFF OFF THE TRAINER, from published MARKET data only (row ML-EXITHEAD-ROWS-KAGGLE, 2026-11-18).

WHY. Every exit-head unit routed to the one-slot trainer because rows.jsonl lives only there. Publishing rows.jsonl is NOT
an option: the trainer corpus includes live journal trades (build_exit_head_dataset.py --db), which are OURS, and
docs/research/ml-data-classification-2026-10-13.md approves publishing MARKET data only. So nothing new is published.
This driver REBUILDS a backtest-source-only exit-head corpus inside the run, from the already-published market_raw 1h
shards (metis-market-data, allowlisted in scripts/research/market_data_export.py::ALLOW), then runs the unchanged
exit_head_label_bakeoff on it.

ONE COMMAND (script_run allows only scripts/research/*.py, no shell):
  1. candles: $ML_DATA_ROOT/datasets-out/market_raw/<SYM>/1h/v002/data.jsonl -> <work>/candles/<SYM>_1h.csv
     (read with candle_io.load_candles, the harness's own reader). The span of every shard is recorded.
  2. harness trades: scripts/backtest_trend.py run_backtest per leg (params from config/strategies.yaml, the same call
     exit_head_label_bakeoff.run_leg makes, on the venue cost policy) -> <work>/emit/<leg>.jsonl.
  3. rows: scripts/ml/build_exit_head_dataset.py main() with --trades/--candles and NO --db -> harness rows only. The run
     REFUSES if any built row has source != "harness".
  4. bake-off: exit_head_label_bakeoff.main(--rows <built> --candles-dir <work>/candles ...). Its result row is
     re-labelled with this unit's rule, the rows' source, the shard spans and the build report, and written to
     <out>/verdict.json.

POPULATION CHANGE (stated in every result): backtest-source rows only, on the published market_raw window. Not the trainer
corpus, so a result here REPLICATES / PROVES the route; it does not replace a trainer-corpus unit (aadc-04/11/12).

    python3 scripts/research/exit_head_kaggle_bakeoff.py --unit RQ-20261118-f7c1-02 --out O [--data-root D] [--arms ...]
    python3 scripts/research/exit_head_kaggle_bakeoff.py --self-test

Tier-1 research tooling: writes only --out (and a work dir under it). No config, model, registry or order path.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[2]
for _p in (_REPO, _REPO / "scripts", _REPO / "scripts" / "ml", _REPO / "scripts" / "research"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

UNIT = "RQ-20261118-f7c1-02"
RULE_ID = "RULE-RQ20261118-f7c1-02-EXITHEAD-KAGGLE-NEG25"
REGISTERED_AT = "2026-11-18"
LEGS: list[tuple[str, str]] = [("trend_donchian", "BTCUSDT"), ("trend_donchian_eth", "ETHUSDT"), ("trend_donchian_sol", "SOLUSDT")]
SHARD = "datasets-out/market_raw/{sym}/1h/v002/data.jsonl"
TF = "1h"                                  # set from --timeframe in run() (1h | 2h | 4h)
#: Families a served exit head may be exported for: each has a consuming monitor that declares its family to the scorer.
SERVED_FAMILIES = ("donchian", "pullback")
_INTERVAL = {"1h": "60", "2h": "120", "4h": "240"}      # Bybit interval codes, as fetch_backtest_candles / candle_dataset speak them


def shard_path(root: Path, sym: str) -> tuple[str, Path]:
    rel = SHARD.format(sym=sym)
    from scripts.research import market_data_export as mde
    if not mde.covers(rel):
        raise SystemExit(f"refused: {rel} is not in the published allowlist (market_data_export.ALLOW)")
    return rel, root / rel


def fetch_bybit_candles(sym: str, dst: Path, start: str, end: str | None = None) -> dict[str, Any]:
    """RUNNER ROUTE (RESEARCH-FILL-20261122): public Bybit linear-perp 1h klines for a symbol that is NOT in the published
    market_raw allowlist (LINK/BNB/XRP/ADA/AVAX). Same venue and same pager the trainer's candle history uses
    (scripts/ops/fetch_backtest_candles.fetch_klines). Needs the internet, so the unit declares why_runner. Market data only."""
    from datetime import datetime, timezone
    sys.path.insert(0, str(_REPO / "scripts" / "ops"))
    import fetch_backtest_candles as fbc
    t0 = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    t1 = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) if end else datetime.now(timezone.utc)
    rows = fbc.fetch_klines(sym, _INTERVAL[TF], int(t0.timestamp() * 1000), int(t1.timestamp() * 1000))
    if not rows:
        return {"read_state": "could_not_look", "why": "bybit returned no klines"}
    import pandas as pd
    df = pd.DataFrame(rows)
    df = df.drop_duplicates("timestamp").sort_values("timestamp")
    return _csv_from_df(df, dst)


def fetch_binance_vision_candles(sym: str, dst: Path, start: str, end: str | None = None) -> dict[str, Any]:
    """RUNNER ROUTE, geoblock-safe (RQ-20261122-fa22-02 failed 3x on 403s: Bybit REST is country-blocked from GitHub runners).
    Binance USD-M perp 1h klines from the public data.binance.vision archive (globally reachable; the same fallback
    fetch_backtest_candles uses). Market data only. A perp-vs-Bybit basis exists and is stated in every result."""
    from datetime import datetime, timezone
    sys.path.insert(0, str(_REPO / "scripts" / "ops"))
    import fetch_backtest_candles as fbc
    t0 = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    t1 = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) if end else datetime.now(timezone.utc)
    rows = fbc.fetch_klines_binance_vision(sym, _INTERVAL[TF], int(t0.timestamp() * 1000), int(t1.timestamp() * 1000))
    if not rows:
        return {"read_state": "could_not_look", "why": "binance_vision returned no klines"}
    import pandas as pd
    df = pd.DataFrame(rows).drop_duplicates("timestamp").sort_values("timestamp")
    return _csv_from_df(df, dst)


def _csv_from_df(df, dst: Path) -> dict[str, Any]:
    cols = ["timestamp", "open", "high", "low", "close"] + (["volume"] if "volume" in df.columns else [])
    out = df[cols].copy()
    import pandas as pd
    ts = pd.to_datetime(out["timestamp"], utc=True, unit="ms" if str(out["timestamp"].dtype).startswith(("int", "float")) else None)
    out["timestamp"] = ts.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(dst, index=False)
    return {"read_state": "measured", "bars": len(out),
            "first_ts": str(out["timestamp"].iloc[0]) if len(out) else None,
            "last_ts": str(out["timestamp"].iloc[-1]) if len(out) else None, "has_volume": "volume" in cols}


def write_candles(src: Path, dst: Path) -> dict[str, Any]:
    """Published market_raw JSONL -> the harness / builder CSV shape (timestamp ISO, open, high, low, close, volume)."""
    import candle_io
    df = candle_io.load_candles(str(src))
    cols = ["timestamp", "open", "high", "low", "close"] + (["volume"] if "volume" in df.columns else [])
    out = df[cols].copy()
    out["timestamp"] = out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    dst.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(dst, index=False)
    return {"bars": len(out), "first_ts": str(out["timestamp"].iloc[0]) if len(out) else None,
            "last_ts": str(out["timestamp"].iloc[-1]) if len(out) else None, "has_volume": "volume" in cols}


def emit_trades(strategy: str, symbol: str, candles_csv: Path, emit: Path, conf: dict[str, Any]) -> dict[str, Any]:
    """The same harness call exit_head_label_bakeoff.run_leg makes, on the venue cost policy, emitting the JSONL. The harness is chosen by the
    leg's FAMILY (exit_head_leg_run.run_leg): donchian = the call this function always made; pullback = the leg's own config through the pullback CLI
    mapping (D7 v3 build B3)."""
    import exit_head_leg_run as LR
    from exit_head_replay import _apply_venue_cost_policy, _load_harness
    cfg = conf.get("strategies", conf).get(strategy)
    if not isinstance(cfg, dict):
        return {"leg": strategy, "read_state": "producer_failed", "why": f"no strategy {strategy!r} in config"}
    fam = LR.family(strategy)
    harness = _load_harness()
    cost = _apply_venue_cost_policy(harness, symbol) if fam != "pullback" else {"source": "backtest_pullback.main resolves execution_costs.resolve_cost_policy itself"}
    trades: list[Any] = []
    info = LR.run_leg(strategy, cfg, symbol, TF, candles_csv, emit, trades, harness=harness, df=None if fam == "pullback" else harness._load_candles(str(candles_csv)))
    return {"leg": strategy, "symbol": symbol, "read_state": "measured", "n_trades": len(trades), "cost_basis": cost, "family": info["family"],
            "faithful": info["faithful"], "omitted_levers": info["omitted_levers"]}


def harness_only_sources(rows_p: Path) -> dict[str, int]:
    """Row count by `source`; REFUSES (SystemExit) if any row is not 'harness' -- this route never holds journal rows."""
    sources: dict[str, int] = {}
    if rows_p.exists():
        with rows_p.open() as fh:
            for line in fh:
                if line.strip():
                    s = str(json.loads(line).get("source"))
                    sources[s] = sources.get(s, 0) + 1
    bad = {s: n for s, n in sources.items() if s != "harness"}
    if bad:
        raise SystemExit(f"refused: built rows carry non-harness sources {bad}; this route may hold backtest rows only")
    return sources


def build_rows(emits: list[Path], candles: dict[str, Path], out: Path, fam: str = "donchian") -> dict[str, Any]:
    """build_exit_head_dataset.main with NO --db: harness rows only. Refuses any row whose source is not 'harness'."""
    import build_exit_head_dataset as B
    argv = ["build_exit_head_dataset"] + [x for e in emits for x in ("--trades", str(e))] \
        + [x for s, p in candles.items() for x in ("--candles", f"{s}={p}")] + ["--tf", TF, "--out", str(out)]
    rc = B.main(argv)
    rep_p = out / "build_report.json"
    rep = json.loads(rep_p.read_text()) if rep_p.exists() else {}
    rows_p = out / fam / "rows.jsonl"
    sources = harness_only_sources(rows_p)
    return {"rc": rc, "rows_path": str(rows_p), "rows_exist": rows_p.exists(), "rows_by_source": sources,
            "build_report": rep}


def universe_legs(name: str, template: str) -> list[tuple[str, str]]:
    """TWIN legs: one config/strategies.yaml leg (`template`, its params unchanged) on every symbol of a frozen universe.
    `bp2` = the 60-perp ML-DATA-BROAD-PATHS universe ml_decision_entry trades (comms/research/broad_paths/bp2-*).
    `bp2_next60` = the NEXT 60 perps under the same frozen listing rule (broad_paths_corpus.select_universe, same END and
    min-days, ordered by first month then symbol), minus every bp2 symbol: a population DISJOINT from bp2, for confirming
    a bp2 result on symbols its grading never saw (operator 2026-11-23: a number measured only over the grading window
    never promotes). Listed from data.binance.vision at run time; the harness records the symbols it used."""
    import ml_decision_entry as E
    if name == "bp2":
        return [(template, sym) for sym in E.universe()]
    if name == "bp2_next60":
        return [(template, sym) for sym in next60(E.universe(), E.wide_universe())]
    if name == "bp2_third60":   # D7 v3 build B4: a THIRD population, disjoint from bp2 AND bp2_next60 (1e75-01 read next60)
        return [(template, sym) for sym in third60(E.universe(), E.wide_universe())]
    raise SystemExit(f"refused: unknown universe {name!r} (have: bp2, bp2_next60, bp2_third60)")


def next60(bp2: list[str], wide: list[str], n: int = 60) -> list[str]:
    """The first `n` symbols of the listing-rule order `wide` that are not in `bp2`. Pure, so it is self-tested."""
    seen = set(bp2)
    return [s for s in wide if s not in seen][:n]


def third60(bp2: list[str], wide: list[str], n: int = 60) -> list[str]:
    """Listing-rule ranks 121-180 outside bp2: the `n` symbols AFTER next60 in the same order, so disjoint from bp2 and from
    bp2_next60 (D7 v3 build B4). Fewer than `n` when the listing rule admits fewer perps; the harness records what it used."""
    seen = set(bp2)
    return [s for s in wide if s not in seen][n:2 * n]


def candle_dataset_candles(sym: str, dst: Path, start: str, end: str | None = None) -> dict[str, Any]:
    """Binance USD-M perp candles for `sym` at TF: the mounted metis-research-candles dataset when it holds the feed
    (a Kaggle kernel, internet off), else the data.binance.vision archive (runner / trainer). Market data only."""
    from datetime import datetime, timezone

    import candle_dataset as cd
    days = int((datetime.now(timezone.utc) - datetime.fromisoformat(start).replace(tzinfo=timezone.utc)).days) + 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        if cd.serve(("binance", sym, _INTERVAL[TF]), days, str(dst)):
            import pandas as pd
            df = pd.read_csv(dst)
            info = _csv_from_df(df, dst)
            return {**info, "served_by": "candle_dataset"}
    except Exception as exc:  # noqa: BLE001  # allow-silent: a dataset miss falls back to the archive below and says so
        miss = f"{type(exc).__name__}: {exc}"
    else:
        miss = "feed not in the mounted dataset"
    try:
        info = fetch_binance_vision_candles(sym, dst, start, end)
    except Exception as exc:  # noqa: BLE001  # allow-silent: lands as could_not_look in verdict.json, never a silent empty
        info = {"read_state": "could_not_look", "why": f"{type(exc).__name__}: {exc}"}
    return {**info, "served_by": "binance_vision", "dataset_miss": miss}


def exit_now_verdict(row: dict, a) -> dict[str, Any]:
    """--judge exit_now (plan node P2-PR1125-D8-exit-now-powered): the head under test is the CHAMPION exit-now head vs the
    leg's DECLARED exit, on the POOLED OOS trades, against the causal matched random-exit control.
    PASS iff n_oos >= --n-floor AND head mean dR/trade >= --pass-dr AND head mean > the control's 95th percentile.
    INDETERMINATE iff n_oos < --n-floor or the pooled leg / control is absent. FAIL otherwise."""
    pooled = next((lg for lg in (row.get("measurement") or {}).get("legs", []) if lg.get("leg") == "POOLED"), None)
    rc = (pooled or {}).get("random_control")
    if not rc:
        return {"verdict": "indeterminate", "n": 0, "note": "exit_now judge: no pooled leg or no random control (needs --pool-folds --random-control)"}
    basis = getattr(a, "grade_on", "gross")
    if basis == "net":      # B2: the registered rule reads the same thresholds on the net-of-cost block
        rc = rc.get("net")
        if not rc:
            return {"verdict": "indeterminate", "n": 0, "note": "exit_now judge (net): no net-of-cost block (a symbol had no cost basis)"}
        n, head, p95 = int(rc["n_oos"]), float(rc["head_mean_net_dr_per_trade"]), float(rc["control_p95"])
    else:
        n, head, p95 = int(rc["n_oos"]), float(rc["head_mean_dr_per_trade"]), float(rc["control_p95"])
    q = str(getattr(a, "control_quantile", 0.95) or 0.95)
    if q != "0.95":         # a stricter control quantile (e.g. 0.975 = Sidak for 2 arms graded in one family)
        qs = rc.get("control_quantiles") or {}
        if q not in qs:
            return {"verdict": "indeterminate", "n": n, "note": f"exit_now judge ({basis}): control quantile {q} not recorded"}
        p95 = float(qs[q])
    need = int(getattr(a, "min_folds_positive", 0) or 0)
    fp = rc.get("folds_positive") or {}
    if n < a.n_floor:
        v, why = "indeterminate", f"n_oos {n} < floor {a.n_floor}"
    elif need and not fp:
        v, why = "indeterminate", f"--min-folds-positive {need} but no per-fold record"
    elif head >= a.pass_dr and head > p95 and (not need or int(fp.get("positive", 0)) >= need):
        v, why = "pass", f"head {head:+.4f} R/trade >= {a.pass_dr} and > control q{q} {p95:+.4f}" + (f", folds {fp.get('positive')}/{fp.get('folds')}" if need else "")
    else:
        v, why = "fail", f"head {head:+.4f} R/trade vs bar {a.pass_dr}, control q{q} {p95:+.4f}" + (f", folds {fp.get('positive')}/{fp.get('folds')} (need {need})" if need else "")
    return {"verdict": v, "n": n, "note": f"exit_now judge ({basis}): " + why, "label_arm_judge_note": row.get("note")}


def census_row(a, harness_legs: list[dict], built: dict, spans: dict) -> dict[str, Any]:
    """--census-only: the POWER RECOUNT the D8 node asks for before any bake-off is authored (P2-PR1125-D8-exit-now-powered:
    'author only if the recount powers MDE <= 0.05 R'). Counts harness trades per leg and pooled, the OOS share the
    sequential folds test (num_folds of num_folds+1 blocks), and MDE = (z_a + z_b) x sd / sqrt(n_oos) at alpha 0.05 two-sided,
    power 0.8, with sd = --power-sd (stated; default 0.99 R = the per-trade dR sd MEASURED by RQ-20261118-f7c1-02: se 0.0448
    at n 485). Under --pool-folds the 64-trade fold floor applies to the pool; per leg it applies to each leg."""
    import math
    n_by_leg = {f"{h.get('leg')}:{h.get('symbol')}": int(h.get("n_trades") or 0) for h in harness_legs}
    total = sum(n_by_leg.values())
    k = a.num_folds
    if a.pool_folds:
        n_oos = int(total * k / (k + 1)) if total // (k + 1) >= 64 else 0
    else:
        n_oos = sum(int(n * k / (k + 1)) for n in n_by_leg.values() if n // (k + 1) >= 64)
    mde = (1.959964 + 0.841621) * a.power_sd / math.sqrt(n_oos) if n_oos else None
    powered = mde is not None and mde <= a.power_mde
    return {"schema_version": 1, "research_unit": a.unit, "read_state": "measured" if total else "no_data",
            "verdict": "pass" if powered else "fail", "n": n_oos,
            "note": (f"census: {total} harness trades on {sum(1 for v in n_by_leg.values() if v)} legs; OOS n {n_oos} "
                     f"({'pooled' if a.pool_folds else 'per-leg'} folds); MDE {mde if mde is None else round(mde, 4)} R vs bar {a.power_mde}"),
            "decision_rule": {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True},
            "population": f"BACKTEST-SOURCE harness trades only ({a.candle_source}, {TF}); no journal trades",
            "measurement": {"n_trades_by_leg": n_by_leg, "n_trades_total": total, "n_oos": n_oos, "mde_r": mde,
                            "power_sd_r": a.power_sd, "power_mde_bar_r": a.power_mde, "num_folds": k,
                            "pool_folds": bool(a.pool_folds), "rows_build": built, "candle_spans": spans,
                            "harness_legs": harness_legs}}


def export_head(a, fam_dir: Path, out: Path) -> dict[str, Any]:
    """Train the registered head on ALL harness rows of the built corpus and write the served-artifact JSON beside verdict.json
    (scripts/ml/export_exit_head.py; Tier-2 serving prerequisite for D8 A+B, operator 2026-11-28). Then RELOAD the artifact the way the
    live scorer does (booster_txt -> Booster, artifact feature order) and compare its probabilities with the in-process model on the
    same rows: a serialization / feature-order parity check. It is NOT an out-of-sample replay: the artifact is fitted on every row."""
    if fam_dir.name not in SERVED_FAMILIES:     # the families exit_head_shadow._ACCEPTED_FAMILIES has a consuming unit for: donchian (trend_donchian.monitor) and pullback (htf_pullback_trend_2h.monitor, 2026-11-29)
        return {"read_state": "producer_failed", "note": f"--export-head is for the {'/'.join(SERVED_FAMILIES)} families only (rows dir {fam_dir.name!r}): no served consumer for it"}
    import numpy as np

    from scripts.ml._heavy_queue import take_heavy_queue
    _lock = take_heavy_queue("exit-head-export")
    sys.path.insert(0, str(_REPO / "scripts" / "ml"))
    import export_exit_head as X
    import train_exit_head as teh
    art_p = out / f"{a.export_head}.json"
    rc = X.main(["export_exit_head", "--family-dir", str(fam_dir), "--tf", TF, "--family", fam_dir.name, "--model-id", a.export_head,
                 "--target", a.export_target, "--stage", "advisory", "--tau", "0.10", "--below-r", "0.5",
                 "--evidence", f"research unit {a.unit}; recipe = cf48-04 corpus ({a.universe or a.legs})", "--out", str(art_p)])
    if rc != 0 or not art_p.exists():
        return {"read_state": "producer_failed", "note": f"export_exit_head rc {rc}"}
    art = json.loads(art_p.read_text())
    import lightgbm as lgb
    rows = [r for r in teh.load_rows(fam_dir / "rows.jsonl") if r["source"] == "harness"]
    teh.TARGET = a.export_target
    X_, _y = teh.matrix(rows)
    ref = teh.train_model(rows).predict_proba(X_)[:, 1]
    booster = lgb.Booster(model_str=art["booster_txt"])
    # the SAME missing-value rule as train_exit_head.matrix (None -> NaN, never 0.0): a 0.0 here made the parity check disagree with the artifact on
    # every row that has a missing feature (run 46189967526: max abs diff 0.131 over 261,380 rows, nothing published)
    feats = [[float(r.get(f) if r.get(f) is not None else np.nan) for f in art["features"]] for r in rows]
    got = booster.predict(np.asarray(feats, dtype=float))
    maxdiff = float(np.max(np.abs(got - ref)))
    published = None
    if getattr(a, "export_publish_dir", None) and maxdiff < 1e-9:
        # Tier-2 serving step (operator 2026-11-28 "A+B"): drop the artifact in the trainer-mirror exit_head dir, which
        # publish_trainer_mirror.sh syncs to the live VM. A NEW file only: an existing head is never overwritten.
        dst = Path(a.export_publish_dir) / f"{a.export_head}.json"
        if dst.exists():
            return {"read_state": "producer_failed", "note": f"refusing to overwrite an existing served artifact {dst}"}
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(art_p.read_text())
        published = str(dst)
    return {"read_state": "measured", "published_to": published, "model_id": a.export_head, "artifact": str(art_p), "target": art["target"], "tf": art["tf"],
            "family": art["family"], "stage": art["stage"], "n_symbols": len(art.get("symbols") or []),
            "train_rows": art["train_rows"], "train_trades": art["train_trades"], "train_start": art["train_start"],
            "train_end": art["train_end"], "shape": art["shape"], "reload_parity_max_abs_diff": maxdiff,
            "reload_parity_n": len(rows), "reload_parity_ok": maxdiff < 1e-9,
            "note": "reload parity only; the artifact is fitted on all rows so it has no OOS replay of its own"}


def run(a) -> int:
    root = Path(a.data_root or os.environ.get("ML_DATA_ROOT") or "")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="exithead_kaggle_"))
    import yaml
    conf = yaml.safe_load((_REPO / "config/strategies.yaml").read_text(encoding="utf-8"))
    global TF
    TF = a.timeframe
    if a.timeframe != "1h" and a.candle_source == "published":
        raise SystemExit("refused: published market_raw is 1h only; use --candle-source candle_dataset|binance_vision for 4h")
    legs = universe_legs(a.universe, a.leg_template) if a.universe else [tuple(x.split(":")) for x in a.legs.split(",") if x]
    a.legs = ",".join(f"{s}:{y}" for s, y in legs)
    spans: dict[str, Any] = {}
    csvs: dict[str, Path] = {}
    if a.candle_source == "candle_dataset":
        # I/O-bound (one archive zip per symbol-month): fetch symbols in parallel; each writes only its own CSV
        from concurrent.futures import ThreadPoolExecutor
        syms = list(dict.fromkeys(sym for _, sym in legs))
        with ThreadPoolExecutor(max_workers=max(1, a.fetch_workers)) as ex:
            got = dict(zip(syms, ex.map(lambda y: candle_dataset_candles(y, work / "candles" / f"{y}_{TF}.csv", a.start, a.end), syms)))
        for sym, info in got.items():
            spans[sym] = {"source": "candle_dataset (metis-research-candles) else binance_vision", **info}
            if info.get("read_state") == "measured":
                csvs[sym] = work / "candles" / f"{sym}_{TF}.csv"
    for _, sym in legs:
        if sym in csvs or sym in spans:
            continue
        if a.candle_source in ("bybit", "binance_vision"):
            csvs[sym] = work / "candles" / f"{sym}_{TF}.csv"
            fetcher = fetch_bybit_candles if a.candle_source == "bybit" else fetch_binance_vision_candles
            try:
                info = fetcher(sym, csvs[sym], a.start, a.end)
            except Exception as exc:  # noqa: BLE001  # allow-silent: network/pager failure lands as could_not_look in verdict.json, never a silent empty
                info = {"read_state": "could_not_look", "why": f"{type(exc).__name__}: {exc}"}
            spans[sym] = {"source": "bybit_public_klines" if a.candle_source == "bybit" else "binance_vision_um_perp_klines", **info}
            if info.get("read_state") != "measured":
                csvs.pop(sym)
            continue
        rel, src = shard_path(root, sym)
        if not src.is_file():
            spans[sym] = {"shard": rel, "read_state": "could_not_look", "why": f"not found under ML_DATA_ROOT={root!s}"}
            continue
        csvs[sym] = work / "candles" / f"{sym}_{TF}.csv"
        spans[sym] = {"shard": rel, "read_state": "measured", **write_candles(src, csvs[sym])}
    emits, harness_legs = [], []
    for strategy, sym in legs:
        if sym not in csvs:
            harness_legs.append({"leg": strategy, "read_state": "could_not_look", "why": "no published candles"})
            continue
        e = work / "emit" / f"{strategy}_{sym}.jsonl"
        harness_legs.append(emit_trades(strategy, sym, csvs[sym], e, conf))
        if e.exists():
            emits.append(e)
    extra = {"rows_source": "harness_only (backtest-source rows; NO journal trades: nothing OURS is read or published)",
             "published_shard_spans": spans, "harness_legs": harness_legs}
    if not emits:
        row = {"schema_version": 1, "research_unit": a.unit, "read_state": "producer_failed", "verdict": "not_applicable",
               "n": 0, "note": "no harness trades emitted (see published_shard_spans / harness_legs)",
               "decision_rule": {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True},
               "measurement": extra}
        (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
        print(json.dumps({k: row[k] for k in ("read_state", "verdict", "note")}))
        return 2
    import exit_head_leg_run as LR
    fam = LR.family(legs[0][0])
    built = build_rows(emits, csvs, work / "rows", fam)
    extra["rows_build"] = built
    if not built["rows_exist"]:
        row = {"schema_version": 1, "research_unit": a.unit, "read_state": "producer_failed", "verdict": "not_applicable",
               "n": 0, "note": f"row build produced no {fam} rows.jsonl", "measurement": extra,
               "decision_rule": {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True}}
        (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
        print(json.dumps({k: row[k] for k in ("read_state", "verdict", "note")}))
        return 2
    if getattr(a, "export_head", None):
        ex = export_head(a, Path(built["rows_path"]).parent, out)
        extra["head_export"] = ex
        if a.export_only:
            row = {"schema_version": 1, "research_unit": a.unit, "read_state": ex["read_state"],
                   "verdict": "not_applicable", "n": ex.get("train_trades", 0),
                   "note": "head EXPORT only (no OOS read; the verdict is cf48-04 / f4d8-01); " + str(ex.get("note", "")),
                   "measurement": extra}
            (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
            print(json.dumps({k: row[k] for k in ("read_state", "verdict", "note")}))
            return 0 if ex["read_state"] == "measured" else 2
    if a.census_only:
        row = census_row(a, harness_legs, built, spans)
        (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
        print(json.dumps({k: row.get(k) for k in ("read_state", "verdict", "note", "n")}))
        return 0
    import exit_head_label_bakeoff as L
    bj = work / "bakeoff.json"
    rc = L.main(["--rows", built["rows_path"], "--candles-dir", str(work / "candles"), "--timeframe", TF,
                 "--legs", a.legs, "--arms", a.arms, "--unit", a.unit, "--rule-id", a.rule_id, "--z", str(a.z),
                 "--pass-dr", str(a.pass_dr), "--num-folds", str(a.num_folds), "--embargo-days", str(a.embargo_days),
                 "--lookback", str(a.lookback), "--registered-at", a.registered_at, "--json", str(bj)]
                + (["--feature-arms", a.feature_arms] if a.feature_arms else [])
                + (["--threshold-arms", a.threshold_arms] if a.threshold_arms else [])
                + (["--pool-folds"] if a.pool_folds else [])
                + (["--random-control", str(a.random_control)] if a.random_control else [])
                + (["--head-close-extra-bps", str(a.head_close_extra_bps)] if getattr(a, "head_close_extra_bps", 0.0) else [])
                + (["--action-mode", a.action_mode] if getattr(a, "action_mode", "close") != "close" else [])
                + (["--control-arm", a.control_arm] if getattr(a, "control_arm", None) else []))
    row = json.loads(bj.read_text())
    if (work / "records.jsonl.gz").exists():     # per-trade OOS records, landed beside verdict.json (f4d8-01 descriptive re-run)
        import shutil
        shutil.copy(work / "records.jsonl.gz", out / "records.jsonl.gz")
    if a.judge == "exit_now":
        row.update(exit_now_verdict(row, a))
    row["decision_rule"] = {"id": a.rule_id, "registered_at": a.registered_at, "registered_before_run": True}
    row["population"] = (f"BACKTEST-SOURCE ROWS ONLY (rebuilt in-run from { {'bybit': f'public Bybit {TF} klines', 'binance_vision': f'public Binance-vision USD-M perp {TF} klines (basis vs Bybit not measured)', 'candle_dataset': f'Binance USD-M perp {TF} candles (metis-research-candles, else data.binance.vision)'}.get(a.candle_source, 'published market_raw 1h v002') }; no journal trades) -- "
                         + str(row.get("population", "")))
    row.setdefault("measurement", {}).update(extra)
    row["produced_by"] = {"tool": "python3 scripts/research/exit_head_kaggle_bakeoff.py (-> exit_head_label_bakeoff.py)"}
    (out / "verdict.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
    print(json.dumps({k: row.get(k) for k in ("read_state", "verdict", "note", "n")}))
    return rc


def _self_test() -> int:
    """Synthetic market_raw shards (canonical 9-key rows, `ts` ISO, ml/datasets/adapters/base.py) -> candles -> harness trades -> rows; proves the harness-only refusal and the allowlist."""
    import math
    import random
    from datetime import datetime, timezone
    rng = random.Random(7)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rel, src = shard_path(root, "BTCUSDT")
        src.parent.mkdir(parents=True, exist_ok=True)
        px, t0 = 100.0, 1_600_000_000
        with src.open("w") as fh:
            for i in range(3000):                     # trending regimes so a Donchian breakout fires
                drift = 0.004 * math.sin(i / 150.0)
                o = px
                px = max(1.0, px * (1 + drift + rng.gauss(0, 0.006)))
                hi, lo = max(o, px) * (1 + abs(rng.gauss(0, 0.002))), min(o, px) * (1 - abs(rng.gauss(0, 0.002)))
                ts = datetime.fromtimestamp(t0 + 3600 * i, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                fh.write(json.dumps({"ts": ts, "symbol": "BTCUSDT", "timeframe": "1h", "open": o, "high": hi, "low": lo,
                                     "close": px, "volume": 1000 + rng.random(), "source": "synthetic"}) + "\n")
        csv_p = root / "w" / "candles" / "BTCUSDT_1h.csv"
        span = write_candles(src, csv_p)
        assert span["bars"] == 3000 and span["first_ts"].startswith("2020-09-13"), span
        conf = {"strategies": {"trend_donchian": {"donchian": 20, "atr_period": 14, "atr_stop_mult": 2.5, "trail_mult": 3.0}}}
        e = root / "w" / "emit" / "trend_donchian.jsonl"
        h = emit_trades("trend_donchian", "BTCUSDT", csv_p, e, conf)
        assert h["read_state"] == "measured" and h["n_trades"] > 5 and e.exists(), h
        built = build_rows([e], {"BTCUSDT": csv_p}, root / "w" / "rows")
        assert built["rows_exist"] and set(built["rows_by_source"]) == {"harness"}, built
        # the refusal: a row with a live source must stop the run
        with open(built["rows_path"], "a") as fh:
            fh.write(json.dumps({"source": "live"}) + "\n")
        try:
            harness_only_sources(Path(built["rows_path"]))
            raise AssertionError("a live row was not refused")
        except SystemExit as ex:
            assert "non-harness" in str(ex), ex
        # the allowlist: a non-published path is refused
        import scripts.research.market_data_export as mde
        assert not mde.covers("datasets-out/exit_head/1h/donchian/rows.jsonl")
        # the router reads routing.published_paths
        from scripts.research import compute_router as cr
        assert cr.unit_dataset_paths({"routing": {"published_paths": [rel]}}) == [rel]
        # bp2_next60 is disjoint from bp2 and keeps the listing-rule order
        nx = next60(["A", "B"], ["A", "C", "B", "D", "E"], n=2)
        assert nx == ["C", "D"] and not set(nx) & {"A", "B"}, nx
        th = third60(["A", "B"], ["A", "C", "B", "D", "E", "F", "G"], n=2)
        assert th == ["E", "F"] and not set(th) & (set(nx) | {"A", "B"}), th
    print(json.dumps({"self_test": "ok", "synthetic_trades": h["n_trades"], "rows": built["rows_by_source"]}))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--unit", default=UNIT)
    ap.add_argument("--out", default="out/exit_head_kaggle")
    ap.add_argument("--data-root", default=None, help="dir containing datasets-out/ (default $ML_DATA_ROOT)")
    ap.add_argument("--legs", default=",".join(f"{s}:{y}" for s, y in LEGS))
    ap.add_argument("--arms", default="holding_pays_neg25")
    ap.add_argument("--rule-id", default=RULE_ID)
    ap.add_argument("--z", type=float, default=1.96)
    ap.add_argument("--pass-dr", type=float, default=0.01)
    ap.add_argument("--num-folds", type=int, default=5)
    ap.add_argument("--feature-arms", default="", help="feature arms vs the champion (exit_head_label_bakeoff.FEATURE_ARMS)")
    ap.add_argument("--threshold-arms", default="", help="threshold arms vs the champion (exit_head_label_bakeoff.THRESHOLD_ARMS)")
    ap.add_argument("--embargo-days", type=float, default=7.0)
    ap.add_argument("--lookback", type=int, default=500)
    ap.add_argument("--registered-at", default=REGISTERED_AT, help="the unit's decision_rule.registered_at")
    ap.add_argument("--candle-source", choices=("published", "bybit", "binance_vision", "candle_dataset"), default="published",
                    help="published = metis-market-data market_raw (kaggle_cpu, internet off); bybit = public klines (runner; "
                         "403 from GitHub runners); binance_vision = data.binance.vision archive (runner, geoblock-safe)")
    ap.add_argument("--start", default="2020-06-01", help="bybit source: first bar date")
    ap.add_argument("--end", default=None, help="bybit source: last bar date (default now)")
    ap.add_argument("--timeframe", choices=("1h", "2h", "4h"), default="1h")
    ap.add_argument("--universe", default="", help="bp2 = the 60-perp ML universe; bp2_next60 = the next 60 perps by the same rule, disjoint from bp2; bp2_third60 = the 60 after those, disjoint from both; with --leg-template builds TWIN legs")
    ap.add_argument("--leg-template", default="trend_donchian_eth_4h", help="the config leg whose params every twin uses")
    ap.add_argument("--pool-folds", action="store_true", help="pooled calendar folds across legs (exit_head_label_bakeoff)")
    ap.add_argument("--fetch-workers", type=int, default=8, help="candle_dataset source: parallel symbol fetches")
    ap.add_argument("--random-control", type=int, default=0, help="pooled mode: causal matched random-exit control draws")
    ap.add_argument("--judge", choices=("label_arms", "exit_now"), default="label_arms",
                    help="exit_now = the D8 rule: champion head vs the declared exit and the causal random control")
    ap.add_argument("--n-floor", type=int, default=3000, help="exit_now judge: OOS n below which the read is INDETERMINATE")
    ap.add_argument("--control-quantile", dest="control_quantile", choices=("0.95", "0.975", "0.99"), default="0.95",
                    help="exit_now judge: the control quantile the head must beat (0.975 = Sidak for 2 arms in one family)")
    ap.add_argument("--min-folds-positive", dest="min_folds_positive", type=int, default=0,
                    help="exit_now judge: also require the head's mean dR > 0 in at least this many pooled folds (0 = off)")
    ap.add_argument("--grade-on", dest="grade_on", choices=("gross", "net"), default="gross",
                    help="exit_now judge: grade the gross dR (cf48-04 / 1e75-01 as registered) or the B2 net-of-cost block")
    ap.add_argument("--head-close-extra-bps", dest="head_close_extra_bps", type=float, default=0.0,
                    help="B2: extra bps on every head / random early close on top of the venue cost policy (net block)")
    ap.add_argument("--control-arm", dest="control_arm", default=None,
                    help="the head under test for the random control + exit_now judge (default the champion holding_pays); it must be in --arms")
    ap.add_argument("--action-mode", dest="action_mode", choices=("close", "partial50", "be_tighten"), default="close",
                    help="B1: what the champion head's fire does (D8 close-all, or the D7 keep-open actions); random control matches it")
    ap.add_argument("--export-head", dest="export_head", default=None, help="after the row build, train + write the served exit-head artifact with this model id (Tier-2 serving prerequisite)")
    ap.add_argument("--export-target", dest="export_target", default="holding_pays_neg25", choices=("holding_pays", "holding_pays_neg25"))
    ap.add_argument("--export-publish-dir", dest="export_publish_dir", default=None, help="with --export-head: also write the artifact (new file only) here, e.g. runtime_logs/trainer_mirror/exit_head on the trainer")
    ap.add_argument("--export-only", dest="export_only", action="store_true", help="with --export-head: stop after the export (no bake-off)")
    ap.add_argument("--census-only", action="store_true", help="stop after the row build; write the power recount")
    ap.add_argument("--power-sd", type=float, default=0.99, help="census: per-trade dR sd in R (default f7c1-02 measured)")
    ap.add_argument("--power-mde", type=float, default=0.05, help="census: the MDE bar in R (D8 node: 0.05)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    return run(a)


if __name__ == "__main__":
    raise SystemExit(main())
