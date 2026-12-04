"""A stuck IB pinned thread must not stall the trader (TRADER-STALL-20261204-IB-THREAD).

Live incident 2026-12-04 00:03-00:10Z (MEASURED, trader journal): after one
reqHistoricalData was cancelled on its 8s cap, every IB fetch in the process
came back as a 29.0s pinned-thread queue timeout until the watchdog restart.
The worker was stuck in one request that never returned (a Gateway-side wedge,
cleared only by a Gateway restart; row IB-GATEWAY-HISTDATA-20261204). Callers
that gave up never cancelled their futures, so more requests queued behind it;
every IB call cost the full 29s, one tick ran ~8 min, and the tick-start
heartbeat went stale.

These tests reproduce that shape with a worker held on one request and assert:
  * a caller that gives up leaves nothing behind (its request never reaches the venue);
  * while the worker is stuck past the timeout, callers fail fast (same None +
    queue-timeout flag) instead of each paying the full wait;
  * the path recovers by itself the moment the stuck request returns;
  * the multi-symbol tick beats the heartbeat per symbol.
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("pandas")


class _Bar:
    date = "2026-12-04 00:00:00"
    open = high = low = close = 3000.0
    volume = 1


class _BlockingClient:
    """IBClient stand-in whose reqHistoricalData blocks until released."""

    def __init__(self):
        self.symbol = "MGC"
        self.calls = 0
        self.release = threading.Event()
        self._lock = threading.Lock()

    def connect(self):
        return self

    def _ensure_event_loop(self):
        return None

    def _build_contract(self, symbol):
        return object()

    def reqMarketDataType(self, *_a, **_k):
        return None

    def reqHistoricalData(self, *_a, **_k):
        with self._lock:
            self.calls += 1
        self.release.wait(10.0)
        return [_Bar()]


@pytest.fixture
def stall(monkeypatch):
    from src.exchange import ib_connector
    from src.exchange.ib_connector import IBMarketData

    monkeypatch.setattr(ib_connector, "_IB_FETCH_QUEUE_TIMEOUT_S", 0.3)
    client = _BlockingClient()
    md = IBMarketData(port=4002, client_id=1, _client=client)
    ib_connector.consume_queue_timeout()
    yield ib_connector, md, client
    client.release.set()
    # Drain the worker so the next test starts with an idle pinned thread.
    ib_connector._IB_FETCH_EXECUTOR.submit(lambda: None).result(timeout=10)


def test_abandoned_request_never_reaches_the_venue(stall):
    """The incident's root defect: a timed-out caller's request still ran later."""
    ib_connector, md, client = stall

    holder = threading.Thread(target=md.get_ohlcv, args=("MGC", "1h", 5))
    holder.start()
    deadline = time.time() + 5
    while client.calls == 0 and time.time() < deadline:
        time.sleep(0.005)
    assert client.calls == 1  # worker is now held on request #1

    # Queued behind it (worker not yet stuck past the timeout) -> waits, times out.
    assert md.get_ohlcv("MES", "5m", 5) is None
    assert ib_connector.consume_queue_timeout() is True

    client.release.set()
    holder.join(5)
    ib_connector._IB_FETCH_EXECUTOR.submit(lambda: None).result(timeout=5)
    assert client.calls == 1, (
        "the abandoned MES request ran after its caller gave up -- "
        "this is what kept the 2026-12-04 queue from ever draining"
    )


def test_callers_fail_fast_while_the_worker_is_stuck(stall):
    """Ten IB calls during a stuck worker must not cost ten timeouts."""
    ib_connector, md, client = stall

    assert md.get_ohlcv("MGC", "1h", 5) is None  # holds the worker, times out
    assert ib_connector.consume_queue_timeout() is True
    time.sleep(0.05)  # worker age now >= the 0.3s timeout

    t0 = time.monotonic()
    for _ in range(10):
        assert md.get_ohlcv("MES", "5m", 5) is None
        # Same three-state signal as a real queue timeout, so the per-pass
        # monitor breaker still trips.
        assert ib_connector.consume_queue_timeout() is True
    elapsed = time.monotonic() - t0
    assert elapsed < 0.3, f"10 calls took {elapsed:.2f}s -- each paid the wait"
    assert client.calls == 1


def test_recovers_once_the_stuck_request_returns(stall):
    ib_connector, md, client = stall

    assert md.get_ohlcv("MGC", "1h", 5) is None
    assert ib_connector.consume_queue_timeout() is True
    time.sleep(0.05)
    assert ib_connector.pinned_thread_stuck() is not None

    client.release.set()
    ib_connector._IB_FETCH_EXECUTOR.submit(lambda: None).result(timeout=5)
    assert ib_connector.pinned_thread_stuck() is None

    df = md.get_ohlcv("MGC", "1h", 5)
    assert df is not None and len(df) == 1
    assert ib_connector.consume_queue_timeout() is False


def test_multi_symbol_tick_beats_heartbeat_per_symbol(monkeypatch):
    import src.main as main

    beats: list[tuple] = []
    monkeypatch.setattr(main, "_resolve_tick_symbols", lambda _s: ["BTCUSDT", "MES", "MGC"])
    monkeypatch.setattr(main, "_exchange_for_symbol", lambda _s: None)
    monkeypatch.setattr(main, "_per_symbol_client", lambda _s, _p: None)
    monkeypatch.setattr(main, "_run_symbol_tick", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(main, "write_heartbeat", lambda **kw: beats.append((kw["status"], kw["tick"])))
    monkeypatch.setitem(main._TICK_STATE, "n", 7)

    out = main.run_one_tick({"SYMBOL": "BTCUSDT"}, object(), None)
    assert out["multi_symbol"] is True
    assert beats == [("tick_progress", 7)] * 3
