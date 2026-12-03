"""ML-ENTRY-LIVE-MONITOR (operator 2026-12-03, decision q2): "Keep the simple rule; publish the clustered figure beside it". The monitor state and the brief
carry day- and week-clustered SE next to the simple SE with the cluster counts; the flags still read the simple SE and no threshold moved."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

from src.runtime import ml_entry_live_monitor as MON


def test_cluster_se_matches_the_hand_computation():
    # rs 2,2,0,0 mean 1; day clusters {2,2} and {0,0}: S = +2, -2; var = (4+4)/16 * G/(G-1) = 0.5 * 2 = 1.0 -> se 1.0 (simple SE would be 0.577)
    got = MON.cluster_se([2, 2, 0, 0], ["d1", "d1", "d2", "d2"])
    assert math.isclose(got["se"], 1.0, rel_tol=1e-12) and got["clusters"] == 2 and got["unlocated"] == 0
    assert math.isclose(MON.summarize_rs([2, 2, 0, 0])["se"], math.sqrt(4 / 3) / 2, rel_tol=1e-12)


def test_one_trade_per_cluster_equals_the_simple_se():
    rs = [1.0, -0.5, 0.2, -1.0, 0.7]
    got = MON.cluster_se(rs, [f"k{i}" for i in range(len(rs))])
    assert math.isclose(got["se"], MON.summarize_rs(rs)["se"], rel_tol=1e-12) and got["clusters"] == 5


def test_fewer_than_two_clusters_is_unknown_not_zero_and_unlocated_trades_are_singletons():
    assert MON.cluster_se([1.0, -1.0], ["d1", "d1"]) == {"se": None, "clusters": 1, "unlocated": 0}
    assert MON.cluster_se([], []) == {"se": None, "clusters": 0, "unlocated": 0}
    got = MON.cluster_se([1.0, -1.0, 0.5], [None, None, "d1"])
    assert got["clusters"] == 3 and got["unlocated"] == 2 and got["se"] is not None


def _rows(n, days_apart=0.25):
    t0 = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    out = []
    for i in range(n):
        win = i % 3 == 0
        out.append({"id": i, "account_id": "bybit_2", "strategy_name": "ml_entry", "exit_reason": "tp" if win else "sl",
                    "entry_price": 100.0, "stop_loss": 98.0, "position_size": 10.0, "pnl": 20.0 if win else -20.0,
                    "fee_taker_usd": 0.0, "fee_maker_usd": 0.0, "funding_paid_usd": 0.0, "cost_source": "broker",
                    "is_backtest": 0, "status": "closed", "pnl_basis": "venue_net", "setup_type": "ml_entry",
                    "closed_at": (t0 + timedelta(days=i * days_apart)).isoformat()})
    return out


def test_assess_carries_day_and_week_clusters_and_the_flags_still_read_the_simple_se():
    rows = _rows(120)
    g = MON.assess(rows)["bybit_2"]
    assert g["n"] == 120 and g["clusters_day"] == len({r["closed_at"][:10] for r in rows})
    assert 0 < g["clusters_week"] < g["clusters_day"] and g["se_day"] is not None and g["se_week"] is not None
    assert g["flags"] == MON.flags_for(g["mean"], g["se"])                     # the simple rule, untouched
    # same R values, no close times at all: clusters degrade to singletons, the flags do not move
    stripped = [dict(r, closed_at=None, timestamp=None) for r in rows]
    h = MON.assess(stripped)["bybit_2"]
    assert h["cluster_unlocated"] == 120 and h["flags"] == g["flags"] and h["se"] == g["se"]


def test_state_and_brief_publish_the_clustered_figure_beside_the_simple_one(tmp_path, monkeypatch):
    monkeypatch.setattr(MON, "_state_path", lambda: tmp_path / "state.json")
    monkeypatch.setattr(MON, "served_model_freshness", lambda now=None, artifact_path=None: {"grade": "fresh"})
    monkeypatch.setattr(MON, "_send_alert", lambda msg: None)
    out = MON.run_ml_entry_live_monitor(rows=_rows(120), force=True)
    assert out["checked"] is True
    st = json.loads((tmp_path / "state.json").read_text())["bybit_2"]
    for blk in (st["current"], st["evaluated"]):
        assert blk["se_day"] is not None and blk["clusters_day"] and blk["clusters_week"] and "se" in blk
    line = MON.brief_line(json.loads((tmp_path / "state.json").read_text()))
    assert "SE by day" in line and "SE by week" in line and "days)" in line and "weeks)" in line and "SE " in line


def test_describe_shows_both_and_says_the_flags_read_the_simple_se():
    g = MON.assess(_rows(120))["bybit_2"]
    g = dict(g, flags=["ENTRY_LIVE_NEGATIVE"])
    text = MON.describe("bybit_2", g)
    assert "simple; the flags read this" in text and "SE by day" in text and "SE by week" in text
