"""Self-test of scripts/research/am_student_v0.py (unit RQ-20261202-5a1d-01) and the label builder's pure helpers."""
import importlib.util
from pathlib import Path

_R = Path(__file__).resolve().parents[1] / "scripts" / "research"


def _mod(name):
    spec = importlib.util.spec_from_file_location(name, _R / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_student_self_test():
    _mod("am_student_v0")._self_test()


def test_close_variant_is_a_whole_close_and_unapplied():
    m = _mod("am_close_now_labels")
    r = m.close_variant({"review_id": "x", "recommendation": {"action": "hold"}, "applied": True})
    assert r["recommendation"]["action"] == "close" and r["applied"] is False


def test_features_exclude_post_review_fields():
    m = _mod("am_close_now_labels")
    f = m.features({"reviewed_at": "2026-11-01T03:00:00Z", "recommendation": {"action": "close"},
                    "features_at_review": {"open_r": 1.0}, "trigger": {"event": "x"}}, {"direction": "Long"})
    assert f["open_r"] == 1.0 and f["hour_utc"] == 3 and f["side"] == "long"
    assert not {"recommendation", "applied", "outcome", "options"} & set(f)


def test_load_live_sources_pages_until_linked_trades_covered(monkeypatch):
    """PI-20261202-ML2W49-0005: a review with trade_id None joins on the package's linked_trade_id; paging must reach it."""
    cf = _mod("live_review_counterfactual")
    pk = [{"order_package_id": "pkg-a", "linked_trade_id": 1}]
    pages = {0: [{"id": i} for i in range(5000, 6000)], 1000: [{"id": i} for i in range(4000, 5000)],
             2000: [{"id": i} for i in range(1, 1001)] }

    def fake(path):
        if "order_packages" in path:
            return pk if "offset=0" in path else []
        return pages[int(path.split("offset=")[1])]

    monkeypatch.setattr(cf, "fetch_diag", fake)
    _p, trades = cf.load_live_sources([{"order_package_id": "pkg-a", "trade_id": None}])
    assert 1 in trades
