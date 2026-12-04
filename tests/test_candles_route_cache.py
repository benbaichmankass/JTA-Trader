"""DESK-PACKET-DEFECTS-1204: the candle route must not multiply Bybit calls or turn a rate-limited read into a silent empty."""
from __future__ import annotations

import asyncio

import pytest

from src.web.api.routers import candles as C


def _series(n: int, t0: int = 1_000_000, step: int = 60) -> list[dict]:
    return [{"time": t0 + i * step, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0 + i * 0.001, "volume": 1.0} for i in range(n)]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    C._CACHE.clear()
    C._NEG.clear()
    clock = {"t": 10_000.0}
    monkeypatch.setattr(C.time, "time", lambda: clock["t"])
    yield clock
    C._CACHE.clear()
    C._NEG.clear()


class Fetcher:
    def __init__(self, fail=False):
        self.calls: list[tuple] = []
        self.fail = fail

    def __call__(self, symbol, interval, limit):
        self.calls.append((symbol, interval, limit))
        if self.fail == "raise":
            raise RuntimeError("bybit 10006 Too many visits")
        return [] if self.fail else _series(limit)


def get(symbol="SOLUSDT", interval="1h", limit=200):
    return asyncio.run(C.get_candles(symbol=symbol, interval=interval, limit=limit))


def test_one_wide_series_serves_every_smaller_limit(monkeypatch):
    f = Fetcher()
    monkeypatch.setattr(C, "_fetch_candles", f)
    big = get(limit=1000)
    for lim in (200, 120, 60, 30):
        r = get(limit=lim)
        assert r["count"] == lim and r["candles"] == big["candles"][-lim:]
    assert len(f.calls) == 1, f.calls            # was one Bybit call per distinct limit


def test_a_narrow_first_read_widens_once_then_serves_all(monkeypatch):
    f = Fetcher()
    monkeypatch.setattr(C, "_fetch_candles", f)
    get(limit=30)
    get(limit=1000)
    get(limit=120)
    get(limit=1000)
    assert [c[2] for c in f.calls] == [200, 1000], f.calls   # first read fetches the 200 floor, then one widening, then no more


def test_ttl_scales_with_the_bar(monkeypatch, _clean):
    assert C._ttl_s("1m") == 10.0 and C._ttl_s("5m") == 30.0 and C._ttl_s("1h") == 120.0 and C._ttl_s("1d") == 120.0
    f = Fetcher()
    monkeypatch.setattr(C, "_fetch_candles", f)
    get(interval="5m")
    _clean["t"] += 29
    get(interval="5m")
    assert len(f.calls) == 1
    _clean["t"] += 2
    get(interval="5m")
    assert len(f.calls) == 2                      # past 30 s: refetched


@pytest.mark.parametrize("mode", [True, "raise"])
def test_a_failed_read_serves_the_last_good_series_marked_stale(monkeypatch, _clean, mode):
    f = Fetcher()
    monkeypatch.setattr(C, "_fetch_candles", f)
    good = get(interval="5m", limit=50)
    assert good["stale"] is False and good["count"] == 50
    f.fail = mode
    _clean["t"] += 60                              # past the 5m TTL
    r = get(interval="5m", limit=50)
    assert r["count"] == 50 and r["stale"] is True and r["stale_age_s"] == 60 and r["error"] is None
    assert r["candles"] == good["candles"]


def test_stale_series_expires_and_a_failure_is_never_cached_as_data(monkeypatch, _clean):
    f = Fetcher()
    monkeypatch.setattr(C, "_fetch_candles", f)
    get(interval="1h", limit=50)
    f.fail = True
    _clean["t"] += C._STALE_MAX_S + 1
    r = get(interval="1h", limit=50)
    assert r["count"] == 0 and r["error"] == "no_data" and r["stale"] is False
    n = len(f.calls)
    get(interval="1h", limit=50)                   # inside _NEG_TTL_S of the failure with nothing held: no new call
    assert len(f.calls) == n
    _clean["t"] += C._NEG_TTL_S + 1
    f.fail = False
    assert get(interval="1h", limit=50)["count"] == 50   # recovered on the next window: the failure was not sticky


def test_first_ever_failure_returns_empty_without_hammering(monkeypatch, _clean):
    f = Fetcher(fail="raise")
    monkeypatch.setattr(C, "_fetch_candles", f)
    assert get()["count"] == 0
    get()
    get()
    assert len(f.calls) == 1
