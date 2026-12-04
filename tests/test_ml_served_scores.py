"""DESK-MERGED-SETUP-BUILD item 3b: the served-score record is OBSERVATION ONLY, and the read route states what it read."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from src.runtime import ml_served_scores as MS
from src.runtime import strategy_signal_builders as B
from src.web.api.routers import ml_served_scores as R
from tests.test_ml_entry_reference_retry import _df, _stub_builder  # the real builders, every dependency stubbed

BELOW = "below_tau:pred=-0.0123;p_long=0.3100;p_short=0.2200;tau=0.4000;n_ref=52;feat=1.0,2.0"
GATED = "cost_gate:est_cost_r=0.5000>0.3;p_long=0.7000;p_short=0.1000;tau=0.4000;n_ref=48"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr("src.runtime.closed_bars.drop_forming_bar", lambda df, tf: df)
    B._ML_ENTRY_REF_CACHE.clear()
    monkeypatch.setattr(MS, "snapshot_path", lambda: tmp_path / MS.SNAPSHOT_NAME)
    rows = []
    monkeypatch.setattr("src.utils.signal_audit_logger.log_signal", lambda e: rows.append(dict(e)))
    yield rows
    B._ML_ENTRY_REF_CACHE.clear()


def test_parse_reason_reads_the_numbers_and_nothing_else():
    assert MS.parse_reason(BELOW) == {"pred_net_r": -0.0123, "p_long": 0.31, "p_short": 0.22, "tau": 0.4, "n_ref": 52}
    assert MS.parse_reason(GATED)["p_long"] == 0.7 and "pred_net_r" not in MS.parse_reason(GATED)
    assert MS.parse_reason("not_a_decision_bar") == {} and MS.parse_reason(None) == {}


def test_build_record_outcomes_and_the_no_score_cases():
    t = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)
    r = MS.build_record("ml_entry", "ETHUSDT", "1h", reason=BELOW, now=t)
    assert (r["outcome"], r["p_long"], r["tau"], r["n_ref"], r["side"]) == ("no_signal", 0.31, 0.4, 52, None)
    assert MS.build_record("ml_entry", "ETHUSDT", "1h", reason=GATED)["outcome"] == "cost_gated"
    ev = MS.build_record("ml_entry", "ETHUSDT", "1h", side="long",
                         meta={"p_long": 0.8, "p_short": 0.1, "tau": 0.4, "n_reference": 50})
    assert ev["outcome"] == "evaluated" and ev["side"] == "long" and ev["n_ref"] == 50
    for no_score in ("not_a_decision_bar", "reference_symbols:5<40", "session:closed"):
        assert MS.build_record("ml_entry", "ETHUSDT", "1h", reason=no_score) is None  # nothing to keep: not recorded


def test_record_writes_one_audit_row_and_the_latest_snapshot(_clean, tmp_path):
    MS.record("ml_entry", "ETHUSDT", "1h", reason=BELOW)
    MS.record("ml_entry", "ETHUSDT", "1h", reason=GATED)       # a later decision replaces the earlier one for that key
    MS.record("ml_entry_v2", "BTCUSDT", "1h", side="short", meta={"p_long": 0.1, "p_short": 0.9, "tau": 0.5, "n_reference": 40})
    assert [r["event"] for r in _clean] == ["ml_entry_score"] * 3
    snap = json.loads((tmp_path / MS.SNAPSHOT_NAME).read_text())["items"]
    assert set(snap) == {"ml_entry|ETHUSDT", "ml_entry_v2|BTCUSDT"} and snap["ml_entry|ETHUSDT"]["outcome"] == "cost_gated"


def test_record_never_raises_even_when_both_writers_fail(monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr("src.utils.signal_audit_logger.log_signal", boom)
    monkeypatch.setattr(MS, "_write_snapshot", boom)
    assert MS.record("ml_entry", "ETHUSDT", "1h", reason=BELOW) is None      # logged, swallowed, nothing returned
    B._ml_score_record("ml_entry", "ETHUSDT", "1h", reason=BELOW)            # the builder-side wrapper too


def _drive(monkeypatch, mod_name, kind):
    import importlib
    refs = B._RefFrames({"BTCUSDT": _df(), "ETHUSDT": _df()})
    builder, recorded, _ = _stub_builder(monkeypatch, mod_name, refs)
    mod = importlib.import_module(mod_name)
    if kind == "below":
        def order_package(cfg, **k):
            raise ValueError(BELOW)
    else:
        def order_package(cfg, **k):
            return {"direction": "long", "entry": 100.0, "sl": 95.0, "tp": 110.0, "confidence": 0.6,
                    "meta": {"p_long": 0.8, "p_short": 0.1, "tau": 0.4, "n_reference": 50}}
    monkeypatch.setattr(mod, "order_package", order_package)
    monkeypatch.setattr(B, "_stamp_trend_align_on_signal", lambda *a, **k: None)
    out = builder({"SYMBOL": "ETHUSDT", "EXCHANGE": "bybit"})
    # SignalPackage has no __eq__: compare its repr (symbol, side, entry...) and every other field of the decision as plain data
    norm = {k: (repr(v) if k == "signal_package" else v) for k, v in out.items()}
    return norm, list(recorded)


@pytest.mark.parametrize("mod_name", ["src.units.strategies.ml_entry", "src.units.strategies.ml_entry_v2"])
@pytest.mark.parametrize("kind", ["below", "accepted"])
def test_the_decision_is_identical_with_the_recorder_working_raising_or_absent(monkeypatch, mod_name, kind):
    """The same bar through the real builder three ways: result and the closed-bar record must be equal. A recorder that raises
    (or is gone) changes nothing about the decision."""
    with_rec = _drive(monkeypatch, mod_name, kind)
    assert with_rec[0] is not None
    monkeypatch.setattr(MS, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("recorder down")))
    raising = _drive(monkeypatch, mod_name, kind)
    monkeypatch.setattr(B, "_ml_score_record", lambda *a, **k: None)
    absent = _drive(monkeypatch, mod_name, kind)
    assert with_rec == raising == absent


@pytest.mark.parametrize("mod_name", ["src.units.strategies.ml_entry", "src.units.strategies.ml_entry_v2"])
def test_the_builder_leaves_the_score_behind(monkeypatch, _clean, tmp_path, mod_name):
    _drive(monkeypatch, mod_name, "below")
    _drive(monkeypatch, mod_name, "accepted")
    assert [r["outcome"] for r in _clean if r["event"] == "ml_entry_score"] == ["no_signal", "evaluated"]
    snap = json.loads((tmp_path / MS.SNAPSHOT_NAME).read_text())["items"]
    assert len(snap) == 1 and next(iter(snap.values()))["outcome"] == "evaluated"


def test_route_states(tmp_path):
    now = datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc)
    absent = R.build_payload(now, tmp_path / "nope.json")
    assert absent["read_state"] == "could_not_look" and absent["items"] is None and absent["n"] is None   # never an empty list
    torn = tmp_path / "torn.json"
    torn.write_text("{not json")
    assert R.build_payload(now, torn)["read_state"] == "could_not_look"
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"version": 1, "items": {
        "ml_entry|ETHUSDT": {"strategy": "ml_entry", "symbol": "ETHUSDT", "timeframe": "1h", "outcome": "no_signal", "side": None,
                             "p_long": 0.31, "p_short": 0.22, "tau": None, "pred_net_r": None, "n_ref": 52,
                             "decided_at_utc": "2026-12-04T00:00:00+00:00"}}}))
    p = R.build_payload(now, ok)
    row = p["items"][0]
    assert p["read_state"] == "read" and p["n"] == 1 and row["age_min"] == 240.0
    assert row["tau"] is None and row["pred_net_r"] is None          # missing is null (a dash), never 0
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"version": 1, "items": {}}))
    assert R.build_payload(now, empty)["items"] == [] and R.build_payload(now, empty)["read_state"] == "read"


def test_route_is_registered_and_get_only():
    from src.web.api.main import app
    paths = app.openapi()["paths"]       # included routers are nested objects in app.routes; OpenAPI flattens them
    assert set(paths["/api/bot/ml/served_scores"]) == {"get"}
