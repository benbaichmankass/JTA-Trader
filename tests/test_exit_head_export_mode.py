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
