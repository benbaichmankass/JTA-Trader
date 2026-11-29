"""D7 v3 build B3: the exit-head bake-offs dispatch a leg's harness by FAMILY. A pullback twin runs through backtest_pullback (the leg's own config,
via regime_debt_matrix.build_harness_cmd), emits trades, builds rows under rows/pullback/, and reports faithful/omitted_levers; donchian is unchanged."""
import math
import random
import sys
from pathlib import Path

import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[1]
for _p in (REPO, REPO / "scripts", REPO / "scripts" / "ml", REPO / "scripts" / "research"):
    sys.path.insert(0, str(_p))
import exit_head_kaggle_bakeoff as K  # noqa: E402
import exit_head_leg_run as LR  # noqa: E402


def _csv(tmp_path, seed=3, n=9000):
    rng = random.Random(seed)
    px, t0, rows = 100.0, 1_600_000_000, []
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.0035 * math.sin(i / 180.0) + 0.002 * math.sin(i / 40.0) + rng.gauss(0, 0.007)))
        rows.append({"timestamp": (t0 + 7200 * i) * 1000, "open": o, "high": max(o, px) * 1.002, "low": min(o, px) * 0.998, "close": px, "volume": 1000.0})
    p = tmp_path / "ADAUSDT_2h.csv"
    K._csv_from_df(pd.DataFrame(rows), p)
    return p


def test_family_dispatch():
    assert LR.family("ada_pullback_2h") == "pullback" and LR.family("trend_donchian_eth_4h") == "donchian"


def test_pullback_twin_emits_trades_and_builds_rows_under_the_pullback_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(K, "TF", "2h")
    conf = yaml.safe_load((REPO / "config" / "strategies.yaml").read_text(encoding="utf-8"))
    csv = _csv(tmp_path)
    emit = tmp_path / "emit" / "ada_pullback_2h_ADAUSDT.jsonl"
    r = K.emit_trades("ada_pullback_2h", "ADAUSDT", csv, emit, conf)
    assert r["read_state"] == "measured" and r["family"] == "pullback" and r["n_trades"] > 20, r
    assert r["faithful"] is True and r["omitted_levers"] == [] and emit.exists()
    built = K.build_rows([emit], {"ADAUSDT": csv}, tmp_path / "rows", "pullback")
    assert built["rows_exist"] and built["rows_path"].endswith("pullback/rows.jsonl") and built["rows_by_source"] == {"harness": built["rows_by_source"]["harness"]}
    assert built["rows_by_source"]["harness"] > 100


def test_pooled_pullback_bakeoff_runs_end_to_end(tmp_path, monkeypatch):
    """Synthetic pooled read on 4 pullback twins at 2h: harness -> rows -> folds -> head -> causal random control -> exit_now verdict. The numbers are
    synthetic noise (no edge claimed); the test proves the chain runs on pullback Trade objects."""
    import pytest
    pytest.importorskip("lightgbm")
    import json
    monkeypatch.setattr(K, "fetch_binance_vision_candles", lambda sym, dst, start, end=None: K._csv_from_df(pd.read_csv(_csv(tmp_path, abs(hash(sym)) % 997)), dst))
    out = tmp_path / "o"
    rc = K.main(["--unit", "RQ-TEST", "--out", str(out), "--candle-source", "binance_vision", "--timeframe", "2h",
                 "--legs", ",".join(f"ada_pullback_2h:{s}" for s in ("ADAUSDT", "XRPUSDT", "LINKUSDT", "DOGEUSDT")), "--arms", "holding_pays_neg25",
                 "--num-folds", "2", "--registered-at", "2026-11-29", "--rule-id", "RULE-TEST", "--pool-folds", "--random-control", "10",
                 "--judge", "exit_now", "--n-floor", "50"])
    v = json.loads((out / "verdict.json").read_text())
    assert rc == 0 and v["read_state"] == "measured" and v["n"] > 200, v
    assert all(h["family"] == "pullback" and h["faithful"] for h in v["measurement"]["harness_legs"])
