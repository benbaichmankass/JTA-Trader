"""The pullback family consumes a served exit head (2026-11-29, Manager 29b GO on the pullback exit-head route).

Evidence for building it: RQ-20261129-a4b1-01 + RQ-20261129-a4c1-01 (CLOSE on pullback twins, two PASSes of one pre-registered
rule on symbol-disjoint populations). This pins the three things that make the build safe to ship:

* the scorer's family table knows ``pullback`` (otherwise the artifact is REFUSED, loudly, and nothing scores);
* ``htf_pullback_trend_2h.monitor`` mirrors the donchian consumer: DECLARE is the gate, stage ``advisory`` and the optional model
  pin are required for a CLOSE, ``annotate`` scores but never closes;
* a leg that declares nothing is not scored at all (byte-identical for every pullback leg live today).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.runtime import exit_head_shadow as shadow  # noqa: E402
from src.units.strategies import htf_pullback_trend_2h as pb  # noqa: E402


def test_pullback_family_tokens_are_accepted():
    assert {"pullback", "htf_pullback_trend_2h"} <= shadow._ACCEPTED_FAMILIES["pullback"]
    assert "donchian" in shadow._ACCEPTED_FAMILIES and "ict_scalp" in shadow._ACCEPTED_FAMILIES   # the existing tokens did not move


def _frame(n=120):
    ts = pd.date_range("2026-11-01", periods=n, freq="2h", tz="UTC")
    rng = np.random.default_rng(7)
    close = 100 + np.cumsum(rng.normal(0, 0.2, n))
    return pd.DataFrame({"timestamp": ts, "open": close, "high": close + 0.3, "low": close - 0.3, "close": close, "volume": 1.0})


def _pkg(meta=None):
    df = _frame()
    px = float(df["close"].iloc[-1])
    return df, {"direction": "long", "sl": px - 20.0, "tp": px + 40.0, "entry": px, "symbol": "ADAUSDT",
                "strategy_name": "ada_pullback_2h_hd", "meta": dict(meta or {})}


REC = {"model_id": "exit-head-pullback-2h-v1", "stage": "advisory", "tau": 0.10, "below_r": 0.5, "score": 0.02,
       "feature_row": {"open_r": -0.4}, "policy": "below_half_r"}


@pytest.fixture(autouse=True)
def _isolated_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNTIME_LOGS_DIR", str(tmp_path / "rl"))
    monkeypatch.setenv("RUNTIME_STATE_DIR", str(tmp_path / "rs"))


def _run(monkeypatch, cfg, rec, meta=None):
    calls = []

    def fake(meta_, open_pkg, candles_df, direction, family=None):
        calls.append(family)
        return dict(rec) if rec else None

    monkeypatch.setattr(shadow, "maybe_score_exit_head", fake)
    df, pkg = _pkg(meta)
    return pb.monitor(cfg, df, pkg), calls


def test_close_declared_and_head_fires_closes_with_the_exit_head_reason(monkeypatch):
    v, calls = _run(monkeypatch, {"exit_head_action": "close"}, REC)
    assert calls == ["pullback"]                                  # the unit DECLARES its family to the scorer
    assert v and v["action"] == "close" and v["reason"] == "exit_head"


def test_undeclared_leg_is_not_scored_and_never_closes_on_the_head(monkeypatch):
    v, calls = _run(monkeypatch, {}, REC)
    assert calls == []                                            # the declare is the gate: no scoring, no log, byte-identical
    assert not (v and v.get("reason") == "exit_head")


def test_annotate_scores_but_never_closes(monkeypatch):
    v, calls = _run(monkeypatch, {"exit_head_action": "annotate"}, REC)
    assert calls == ["pullback"]
    assert not (v and v.get("reason") == "exit_head")


@pytest.mark.parametrize("rec,why", [
    ({**REC, "stage": "shadow"}, "artifact not at stage advisory"),
    ({**REC, "score": 0.9}, "head does not fire (score above tau)"),
    ({**REC, "feature_row": {"open_r": 0.9}}, "open_r above below_r: proven trades are never touched"),
    (None, "no artifact in distribution (not scored = we did not look)"),
])
def test_close_needs_every_gate(monkeypatch, rec, why):
    v, _ = _run(monkeypatch, {"exit_head_action": "close"}, rec)
    assert not (v and v.get("reason") == "exit_head"), why


def test_model_pin_must_match(monkeypatch):
    v, _ = _run(monkeypatch, {"exit_head_action": "close", "exit_head_model": "some-other-model"}, REC)
    assert not (v and v.get("reason") == "exit_head")
    v, _ = _run(monkeypatch, {"exit_head_action": "close", "exit_head_model": "exit-head-pullback-2h-v1"}, REC)
    assert v and v.get("reason") == "exit_head"


def test_a_scorer_that_raises_never_breaks_the_monitor(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("scorer exploded")

    monkeypatch.setattr(shadow, "maybe_score_exit_head", boom)
    df, pkg = _pkg()
    v = pb.monitor({"exit_head_action": "close"}, df, pkg)
    assert not (v and v.get("reason") == "exit_head")


def test_every_exportable_family_has_a_family_the_scorer_accepts(tmp_path):
    """export_head may mint a head only for a family the live scorer will accept and a monitor consumes; the two tables must
    not drift apart (a head exported for a family the scorer refuses scores nothing, loudly)."""
    from types import SimpleNamespace

    from scripts.research import exit_head_kaggle_bakeoff as eh
    assert set(eh.SERVED_FAMILIES) == {"donchian", "pullback"}
    assert set(eh.SERVED_FAMILIES) <= set(shadow._ACCEPTED_FAMILIES)
    a = SimpleNamespace(export_head="m", export_target="holding_pays_neg25", unit="RQ-X", universe="bp2", legs="", export_publish_dir=None)
    r = eh.export_head(a, tmp_path / "squeeze", tmp_path)          # a family with no consuming monitor is refused before any training
    assert r["read_state"] == "producer_failed" and "no served consumer" in r["note"]
