"""DESK-16B-NEAR-SIGNALS: the near-signal producer (scripts/ops/desk_near_signals.py)."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("dns", REPO / "scripts/ops/desk_near_signals.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


def test_self_test_passes():
    assert m._self_test() == 0


def test_rostered_legs_skips_disabled_and_opted_out_and_dedupes():
    acc = {"a": {"strategies": ["x_trend_1d", "off_trend_1d"]}, "b": {"strategies": ["x_trend_1d"]},
           "c": {"configured": False, "strategies": ["y_trend_1d"]}, "d": {"strategies": []}}
    strat = {"x_trend_1d": {"symbols": ["AAA", "BBB"], "timeframe": "1d"}, "off_trend_1d": {"enabled": False, "symbols": ["CCC"]},
             "y_trend_1d": {"symbols": ["DDD"]}}
    rows = m.rostered_legs(acc, strat)
    assert [(r["leg"], r["symbol"]) for r in rows] == [("x_trend_1d", "AAA"), ("x_trend_1d", "BBB")]


def test_every_current_rostered_leg_resolves_to_a_unit():
    """The mapping is by name family; a new family must not silently become 'unlooked' for want of a rule."""
    dsp = m.dsp
    acc, strat = dsp._load_cfg()
    unresolved = sorted({r["leg"] for r in m.rostered_legs(acc, strat) if m.unit_for(r["leg"]) is None and not m.not_probeable_reason(r["leg"])})
    # 2026-12-03 (DESK-PACKET-NEARSIGNALS-ML-MISSING): the four breakout/range/soup legs got name-family rules; the served-model ML legs
    # (ml_entry*), OI-driven e4_oi_shock and entry-session index_capitulation are NOT PROBEABLE by design (named in NOT_PROBEABLE and
    # published in the packet's near_signals_scope). A NEW leg with neither a unit nor a not-probeable reason fails this test.
    assert unresolved == []


def test_the_desk_leg_is_not_in_the_system_book():
    """claude_desk's signal is a desk proposal, not a candle pattern: probing it would always read
    unlooked. It is excluded by name (from the desk schema), and only it."""
    assert m.DESK_LEG == "claude_desk"
    acc = {"bybit_1": {"strategies": ["claude_desk", "x_trend_1d"]}}
    strat = {"claude_desk": {"symbols": ["AVAXUSDT"]}, "x_trend_1d": {"symbols": ["AAA"]}}
    assert [r["leg"] for r in m.rostered_legs(acc, strat)] == ["x_trend_1d"]


def test_read_only_no_order_path():
    src = (REPO / "scripts/ops/desk_near_signals.py").read_text()
    for banned in ("place_order", "multi_account_execute", "log_signal", "signal_builder(", ".write_text", "open("):
        assert banned not in src


def test_unit_failure_is_unlooked_not_quiet():
    sec = m.dsp.TF_SECONDS["1d"]
    t0 = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = [{"time": t0 + i * sec, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0} for i in range(200)]
    cut = datetime.fromtimestamp(t0 + 200 * sec, tz=timezone.utc)

    def boom(_unit):
        def op(cfg, candles_df=None):
            raise KeyError("x")
        return op

    row = {"leg": "z_trend_1d", "symbol": "Z", "timeframe": "1d", "cfg": {"enabled": True}}
    res = m.look_at_leg(row, bars, cut, resolve_unit=boom, side_filter=lambda c: "both")
    assert res["unlooked"] and "KeyError" in res["unlooked"] and res["items"] == []


def test_a_read_packet_publishes_its_scope_and_the_guard_accepts_it():
    """DESK-PACKET-NEARSIGNALS-ML-MISSING: a `read` names how many pairs it probed and which legs are not probeable, by reason."""
    import copy

    from scripts.ci import check_desk_records as cdr
    from scripts.ops import desk_near_signals as dns
    from scripts.ops import desk_scan_packet as dsp
    scope = dns.near_signals_scope(53, [{"leg": "ml_entry_v2", "symbol": "BTCUSDT", "reason": "served-model score"},
                                        {"leg": "ml_entry_v2", "symbol": "ETHUSDT", "reason": "served-model score"}])
    assert scope == {"n_looked": 53, "n_not_probeable": 2,
                     "not_probeable_legs": [{"leg": "ml_entry_v2", "reason": "served-model score", "n_symbols": 2}]}
    p = copy.deepcopy(cdr.GOOD_SCAN)
    p["system_book"]["near_signals_scope"] = scope
    assert dsp.validate(p) == []
    bad = copy.deepcopy(p)
    bad["system_book"]["near_signals_scope"]["n_looked"] = -1
    assert dsp.validate(bad)
