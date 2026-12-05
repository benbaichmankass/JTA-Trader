"""UI-LAST-LTR-REVIEW: every /positions row carries lastLtrReview {at, action, reviewId, readState}."""
from __future__ import annotations

import asyncio

import pytest

from src.web.api import _last_ltr_review as m
from src.web.api.routers import dashboard as dash


@pytest.fixture(autouse=True)
def _fresh():
    m.reset_cache()
    yield
    m.reset_cache()


def _row(rid, pkg, at, action="hold"):
    return {"review_id": rid, "order_package_id": pkg, "reviewed_at": at, "recommendation": {"action": action}}


def test_latest_review_per_package_wins():
    loaded = {"state": "read", "rows": [
        _row("a", "pkg-1", "2026-12-05T10:00:00Z", "hold"),
        _row("b", "pkg-1", "2026-12-05T12:00:00Z", "tighten_sl"),
        _row("c", "pkg-1", "2026-12-04T09:00:00Z", "close"),
        _row("d", "pkg-2", "2026-12-05T11:00:00Z", "hold"),
    ]}
    rows = [{"orderPackageId": "pkg-1"}, {"orderPackageId": "pkg-3"}, {"orderPackageId": None}]
    m.attach(rows, loader=lambda: loaded)
    assert rows[0]["lastLtrReview"] == {"at": "2026-12-05T12:00:00Z", "action": "tighten_sl", "reviewId": "b", "readState": "read"}
    assert rows[1]["lastLtrReview"] == {"at": None, "action": None, "reviewId": None, "readState": "none"}
    assert rows[2]["lastLtrReview"]["readState"] == "no_package"


def test_unreadable_reviews_are_could_not_look_not_none():
    rows = [{"orderPackageId": "pkg-1"}]
    m.attach(rows, loader=lambda: {"state": "could_not_look", "rows": []})
    assert rows[0]["lastLtrReview"] == {"at": None, "action": None, "reviewId": None, "readState": "could_not_look"}


def test_loader_exception_is_could_not_look():
    def boom():
        raise RuntimeError("x")
    rows = [{"orderPackageId": "pkg-1"}]
    m.attach(rows, loader=boom)
    assert rows[0]["lastLtrReview"]["readState"] == "could_not_look"
    assert rows[0]["lastLtrReview"]["at"] is None


def test_parse_is_memoised():
    calls = []

    def loader():
        calls.append(1)
        return {"state": "read", "rows": []}
    m.attach([{"orderPackageId": "p"}], loader=loader)
    m.attach([{"orderPackageId": "p"}], loader=loader)
    assert len(calls) == 1


def test_positions_build_carries_the_field(monkeypatch):
    row = (1, "bybit_2", "BTCUSDT", "long", 0.01, 90000.0, "2026-12-05T00:00:00Z", None, None, "p", 0, "real_money", None, "pkg-1")
    monkeypatch.setattr(dash, "_fetch_open_position_rows", lambda include: [row])
    monkeypatch.setattr(dash, "_telemetry_map", lambda: {})
    monkeypatch.setattr(dash, "_account_exchanges", lambda: {})

    async def fast(fn, *a):
        return 1.0, "broker"
    monkeypatch.setattr(dash, "run_account_read", fast)
    monkeypatch.setattr(m, "_index", lambda loader=None, now=None: m.build_index(
        {"state": "read", "rows": [_row("x", "pkg-1", "2026-12-05T12:00:00Z", "hold")]}))
    out = asyncio.run(dash._build_positions(True))
    assert out[0]["lastLtrReview"]["reviewId"] == "x"
    assert out[0]["lastLtrReview"]["readState"] == "read"
