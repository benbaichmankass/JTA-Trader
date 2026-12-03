"""DESK-AREA-COMMODITIES-BUILD-FAILING: near-signal candle reads are parallel and share ONE wall-clock budget (the sequential reads kept
every commodities-area futures build alive past its 900 s unit, 41 of 41 from 2026-12-02 23:31Z)."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import desk_near_signals as dns  # noqa: E402

ROWS = [{"leg": f"l{i}", "symbol": s, "timeframe": tf} for i, (s, tf) in
        enumerate([("MGC", "15m"), ("MES", "15m"), ("MHG", "1h"), ("MGC", "1h"), ("SLV", "1d")])]


def test_all_pairs_are_read_in_parallel_and_returned():
    seen = []

    def reader(s, tf):
        time.sleep(0.2)
        seen.append((s, tf))
        return [{"time": 1}]
    t0 = time.monotonic()
    out = dns.collect(ROWS, reader=reader, budget_s=10, workers=5, log=lambda m: None)
    assert time.monotonic() - t0 < 0.9                      # 5 x 0.2 s sequential would be 1.0 s
    assert set(out) == {(r["symbol"], r["timeframe"]) for r in ROWS} and all(v for v in out.values())


def test_a_hung_read_costs_the_budget_not_the_build_and_is_named_unread():
    logs = []

    def reader(s, tf):
        if (s, tf) == ("MES", "15m"):
            time.sleep(30)                                  # a read that never returns in time
        return [{"time": 1}]
    t0 = time.monotonic()
    out = dns.collect(ROWS, reader=reader, budget_s=1.0, workers=5, log=logs.append)
    assert time.monotonic() - t0 < 3.0
    assert out[("MES", "15m")] is None and out[("MGC", "15m")] == [{"time": 1}]
    assert any("budget" in m and "MES" in m for m in logs)


def test_a_raising_read_is_none_and_the_others_still_read():
    def reader(s, tf):
        if s == "MHG":
            raise RuntimeError("boom")
        return [{"time": 1}]
    logs = []
    out = dns.collect(ROWS, reader=reader, budget_s=5, workers=3, log=logs.append)
    assert out[("MHG", "1h")] is None and out[("SLV", "1d")] == [{"time": 1}] and any("MHG" in m for m in logs)


def test_the_local_candle_dir_path_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(dns.dsp, "candles_from_dir", lambda d, syms, tf: {s: [{"time": 2}] for s in syms})
    out = dns.collect(ROWS, tmp_path)
    assert all(v == [{"time": 2}] for v in out.values())
