"""--export-head: the served-artifact export mode of exit_head_kaggle_bakeoff (D8 A+B Tier-2 prerequisite, 2026-11-28)."""
import json
import math
import random
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))
pytest.importorskip("lightgbm")
import exit_head_kaggle_bakeoff as K  # noqa: E402


def _synth(seed, n=6000):
    rng = random.Random(seed)
    px, t0, rows = 100.0, 1_600_000_000, []
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.004 * math.sin(i / 150.0) + rng.gauss(0, 0.006)))
        rows.append({"timestamp": (t0 + 14400 * i) * 1000, "open": o, "high": max(o, px) * 1.001,
                     "low": min(o, px) * 0.999, "close": px, "volume": 1000.0 + rng.random()})
    return rows


def _run(tmp_path, monkeypatch, publish):
    import pandas as pd
    monkeypatch.setattr(K, "fetch_binance_vision_candles",
                        lambda sym, dst, start, end=None: K._csv_from_df(pd.DataFrame(_synth(abs(hash(sym)) % 997)), dst))
    out = tmp_path / "o"
    argv = ["--unit", "RQ-TEST", "--out", str(out), "--candle-source", "binance_vision", "--timeframe", "4h",
            "--legs", "trend_donchian_eth_4h:ETHUSDT,trend_donchian_eth_4h:SOLUSDT",
            "--export-head", "exit-head-test-4h-neg25-v1", "--export-only"]
    if publish:
        argv += ["--export-publish-dir", str(publish)]
    return K.main(argv), out


def test_export_writes_advisory_neg25_artifact_with_reload_parity(tmp_path, monkeypatch):
    rc, out = _run(tmp_path, monkeypatch, None)
    v = json.loads((out / "verdict.json").read_text())
    ex = v["measurement"]["head_export"]
    assert rc == 0 and ex["read_state"] == "measured" and ex["reload_parity_ok"] is True
    art = json.loads((out / "exit-head-test-4h-neg25-v1.json").read_text())
    assert art["target"] == "holding_pays_neg25" and art["tf"] == "4h" and art["family"] == "donchian"
    assert art["stage"] == "advisory" and art["shape"] == {"policy": "below_half_r", "tau": 0.1, "below_r": 0.5}
    assert set(art["symbols"]) == {"ETHUSDT", "SOLUSDT"} and ex["published_to"] is None


def test_publish_dir_gets_a_new_file_and_never_overwrites(tmp_path, monkeypatch):
    pub = tmp_path / "mirror"
    rc, _ = _run(tmp_path, monkeypatch, pub)
    assert rc == 0 and (pub / "exit-head-test-4h-neg25-v1.json").exists()
    before = (pub / "exit-head-test-4h-neg25-v1.json").read_text()
    rc2, out2 = _run(tmp_path / "again", monkeypatch, pub)
    v = json.loads((out2 / "verdict.json").read_text())
    assert rc2 == 2 and v["read_state"] == "producer_failed" and "refusing to overwrite" in v["note"]
    assert (pub / "exit-head-test-4h-neg25-v1.json").read_text() == before


def test_reload_parity_keeps_missing_features_as_nan(tmp_path, monkeypatch):
    """d8e1-01 regression: a row with a missing feature must be scored as NaN in the reload check (as train_exit_head.matrix does), not 0.0."""
    import numpy as np
    import train_exit_head as teh
    monkeypatch.setattr(teh, "TARGET", "holding_pays")   # the export tests above leave it at holding_pays_neg25 (module global)
    rows = [{"age_bars": 1, "open_r": None, "mfe_r": 0.5, "mae_r": 0.1, "giveback_r": 0.0, "chop_frac_so_far": 0.2, "stagnation_run": 0,
             "dist_to_stop_r": 1.0, "vol_ratio_vs_entry": None, "atr_ratio_vs_entry": 1.0, "donchian_mid_dist_atr": 0.3, "hour_of_day": 4,
             "dayofweek": 2, "is_long": 1}]
    X, _ = teh.matrix([dict(r, holding_pays=1) for r in rows])
    assert np.isnan(X[0, teh.FEATURES.index("open_r")]) and np.isnan(X[0, teh.FEATURES.index("vol_ratio_vs_entry")])
    src = (REPO / "scripts/research/exit_head_kaggle_bakeoff.py").read_text()
    assert "else np.nan) for f in art[\"features\"]" in src and "or 0.0) for f in art" not in src


def test_pullback_family_exports_a_servable_artifact_with_reload_parity(tmp_path, monkeypatch):
    """2026-11-29 (Manager 29b GO, pullback exit-head route): the pullback family exports the way donchian does: family token
    'pullback' (what htf_pullback_trend_2h declares to the scorer), tf 2h, target holding_pays (the champion head arm a4b1-01 / a4c1-01
    graded), advisory stage, and the reload parity that gates publishing."""
    import pandas as pd

    def synth2h(seed, n=9000):
        rows = _synth(seed, n)
        for i, r in enumerate(rows):
            r["timestamp"] = (1_600_000_000 + 7200 * i) * 1000
        return rows

    monkeypatch.setattr(K, "fetch_binance_vision_candles",
                        lambda sym, dst, start, end=None: K._csv_from_df(pd.DataFrame(synth2h(abs(hash(sym)) % 997)), dst))
    out = tmp_path / "o"
    rc = K.main(["--unit", "RQ-TEST", "--out", str(out), "--candle-source", "binance_vision", "--timeframe", "2h",
                 "--legs", "ada_pullback_2h:ADAUSDT,ada_pullback_2h:SOLUSDT",
                 "--export-head", "exit-head-test-2h-v1", "--export-target", "holding_pays", "--export-only"])
    v = json.loads((out / "verdict.json").read_text())
    ex = v["measurement"]["head_export"]
    assert rc == 0 and ex["read_state"] == "measured" and ex["reload_parity_ok"] is True, ex
    art = json.loads((out / "exit-head-test-2h-v1.json").read_text())
    assert art["family"] == "pullback" and art["tf"] == "2h" and art["target"] == "holding_pays" and art["stage"] == "advisory"
    assert set(art["symbols"]) == {"ADAUSDT", "SOLUSDT"}
