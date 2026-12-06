"""LTR-0: conditional outcome table for an open trade (scripts/research/live_review_outcomes.py)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("live_review_outcomes", REPO / "scripts/research/live_review_outcomes.py")
lro = importlib.util.module_from_spec(_spec)
sys.modules["live_review_outcomes"] = lro
_spec.loader.exec_module(lro)

T0 = pd.Timestamp("2026-01-01 00:00", tz="UTC")


def _candles(bars):
    """bars: (open, high, low, close) per 2h bar, bar 0 = entry bar."""
    idx = [T0 + pd.Timedelta(hours=2 * i) for i in range(len(bars))]
    return pd.DataFrame(bars, index=pd.DatetimeIndex(idx, name="timestamp"),
                        columns=["open", "high", "low", "close"])


def _short(net_r, exit_i, mfe_r, **extra):
    """A short at 100 with 1R = 1.0 (sl 101). Costs: fee .03, slip .01, funding .04 over its life."""
    t = {"symbol": "ADAUSDT", "direction": "short", "entry": 100.0, "sl": 101.0, "mfe_r": mfe_r,
         "entry_time": str(T0), "exit_time": str(T0 + pd.Timedelta(hours=2 * exit_i)),
         "net_r": net_r, "cost_fee_r": 0.03, "cost_slippage_r": 0.01, "cost_funding_r": 0.04}
    t.update(extra)
    return t


# short, 1R = 1.0, entry ATR = 1R / atr_stop_mult(2) = 0.5 price units
# bar1 low 96 -> 4R MFE; bar2 rebounds to 98 (2R); bar3 high 100.5 (stop out at orig trail).
BARS = [(100, 100, 100, 100), (100, 100.2, 96, 96.5), (96.5, 98.5, 96.4, 98), (98, 100.5, 97.9, 100.4)]


def _one(**kw):
    return lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), side="short", open_r=3.8,
                           peak_r=4.0, bars_held=1, atr_stop_mult=2.0, n_floor=1, **kw)


def test_tighten_replays_and_applies_full_cost_stack():
    res = _one(tighten=["atr:1.0"])            # stop = ext - 1.0*0.5/1.0 R = 4.0 - 0.5 = +3.5R... 
    hold, tight = res["options"]
    assert hold["mean_r"] == -0.5                      # HOLD = the recorded net_r, untouched
    # ATR 1.0 -> 0.5 R behind the 4R extreme -> stop at +3.5R; bar2 favourable low is -2.0R... hit at bar2
    # gross +3.5 (stop price), minus fee .03 + slip .01 + funding .04 * (bars 2 / 3)
    expected = 3.5 - 0.03 - 0.01 - 0.04 * (2 / 3)
    assert tight["mean_r"] == pytest.approx(expected, abs=1e-3)
    assert tight["ev_cost_r"] == pytest.approx(-0.5 - expected, abs=1e-3)
    assert tight["mean_r"] < 3.5                       # net is below gross: the cost stack is applied


def test_stop_fill_slip_charges_the_tighten_only():
    base = _one(tighten=["atr:1.0"])["options"]
    slip = _one(tighten=["atr:1.0"], stop_fill_slip_r=0.1)["options"]
    assert slip[0]["mean_r"] == base[0]["mean_r"]
    assert slip[1]["mean_r"] == pytest.approx(base[1]["mean_r"] - 0.1, abs=1e-3)


def test_policy_cost_fallback_when_record_has_no_cost_columns():
    t = {k: v for k, v in _short(-0.5, 3, 4.0).items() if not k.startswith("cost_")}
    fee, slip, fund, src = lro.trade_costs(t, r_dist=1.0)
    assert src == "policy" and fee > 0 and slip > 0 and fund > 0


def test_recorded_exit_stands_when_tighten_never_hit():
    # a stop 1.0 ATR behind a 4R extreme is never touched if price keeps running
    bars = [(100, 100, 100, 100), (100, 100, 95, 95.2), (95.2, 95.2, 93, 93.2)]
    res = lro.build_table([_short(4.1, 2, 7.0)], _candles(bars), side="short", open_r=4.5, peak_r=4.0,
                          bars_held=1, atr_stop_mult=2.0, n_floor=1, tighten=["atr:1.0"])
    assert res["options"][1]["mean_r"] == res["options"][0]["mean_r"] == 4.1


def test_insufficient_n_is_null_not_zero():
    res = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), side="short", open_r=3.8,
                          peak_r=4.0, bars_held=1, atr_stop_mult=2.0, tighten=["atr:1.0"])  # floor 20
    for o in res["options"]:
        assert o["state"] == "insufficient_n" and o["n"] == 1
        assert o["mean_r"] is None and o["worst_r"] is None and o["sd_r"] is None
    assert res["options"][1]["ev_cost_r"] is None and res["read_state"] == "insufficient_n"


def test_no_candles_is_could_not_look():
    res = lro.build_table([_short(-0.5, 3, 4.0)], None, side="short", open_r=3.8, peak_r=4.0,
                          bars_held=1, atr_stop_mult=2.0, n_floor=1, tighten=["atr:1.0"])
    assert res["options"][0]["state"] == "measured"        # hold needs no path
    assert res["options"][1]["state"] == "could_not_look" and res["options"][1]["mean_r"] is None


def test_invalid_level_stop_not_behind_mark():
    res = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), side="short", open_r=3.0,
                          peak_r=4.0, bars_held=1, atr_stop_mult=2.0, n_floor=1, tighten=["atr:1.0"])
    assert res["options"][1]["state"] == "invalid_level"    # stop +3.5R is above open +3.0R


def test_population_is_accounted():
    trades = [_short(-0.5, 3, 4.0), _short(1.0, 3, 1.0), dict(_short(-0.5, 3, 4.0), direction="long")]
    res = lro.build_table(trades, _candles(BARS), side="short", open_r=3.8, peak_r=4.0, bars_held=1,
                          atr_stop_mult=2.0, n_floor=1, tighten=[])
    p = res["population"]
    assert (p["corpus_trades"], p["never_reached_peak"], p["side_excluded"], p["comparable"]) == (3, 1, 1, 1)


def test_bounds_flags():
    res = _one(tighten=["atr:1.0"])
    assert res["options"][1]["within_auto_bound"] is False or res["options"][1]["within_auto_bound"] is True
    o = res["options"][1]
    assert o["within_shadow_bound"] == (o["ev_cost_r"] <= 0.5)
    assert o["within_auto_bound"] == (o["ev_cost_r"] <= 0.25)


def test_committed_ada_corpus_stage0_trades_are_found_and_replay():
    """Real committed records: the leg's 67 Stage-0 trades + committed 2h candles (no network)."""
    trades, src = lro.load_trades("ada_pullback_2h")
    # 61 -> 67 on 2026-11-06: the record was rebuilt at the holdout-confirmed config C7 (source_run runs/2026-11-06/, n=67).
    assert len(trades) == 67 and src.endswith("ada_pullback_2h__trades.jsonl")
    cpath = lro.find_candles("ADAUSDT", "2h")
    assert cpath, "committed ADAUSDT 2h candles"
    res = lro.build_table(trades, lro.load_candles(cpath), side=None, open_r=3.44, peak_r=3.4,
                          bars_held=17, atr_stop_mult=1.5, tighten=["atr:1.5"])
    # comparable follows the newest committed Stage-0 run (load_trades), which #20966 re-costed at 11.0 bps
    # on 2026-10-28 (same 61 trades, one more reaches peak_r under the new costs): 7 -> 8.
    # 2026-11-06: the corpus is the rebuilt C7 record (67 trades, 2025-11-06..2026-11-05): 7 comparable rows.
    assert res["population"]["comparable"] == 7 and res["population"]["mfe_replay_mismatch"] == 0
    assert res["read_state"] == "insufficient_n"             # n=7 < 20: never a number from 7 trades
    assert all(o["mean_r"] is None for o in res["options"])
    floor5 = lro.build_table(trades, lro.load_candles(cpath), side=None, open_r=3.44, peak_r=3.4,
                             bars_held=17, atr_stop_mult=1.5, tighten=["atr:1.5"], n_floor=5)
    hold, tight = floor5["options"]
    assert hold["worst_r"] < tight["worst_r"]                # tightening removes the giveback tail
    assert tight["ev_cost_r"] is not None


PARITY = REPO / "tests/fixtures/ada_pullback_2h_eba2_03_trades.jsonl"
PARITY_CANDLES = REPO / "tests/fixtures/ADAUSDT_2h_2020-06-03_2026-10-15.csv"


def _parity_table():
    import json
    trades = [json.loads(ln) for ln in PARITY.read_text().splitlines() if ln.strip()]
    return lro.build_table(trades, lro.load_candles(str(PARITY_CANDLES)), side=None,
                           open_r=3.44, peak_r=3.4, bars_held=17, atr_stop_mult=1.5, tighten=["atr:1.5"])


def test_ada_case_parity_hold_n32_319():
    """eba2-03 arm A (402 trades, committed) on full-window Binance-vision 2h candles: HOLD reproduces."""
    res = _parity_table()
    assert res["population"]["corpus_trades"] == 402 and res["population"]["no_candles"] == 0
    hold = res["options"][0]
    assert hold["n"] == 32 and round(hold["mean_r"], 2) == 3.19


@pytest.mark.xfail(strict=True, reason=(
    "LTR-0 finding: the TIGHTEN half of the ADA hand calc (+2.96, PR #19891) does NOT reproduce. The design's "
    "level 0.2053 is 1.51 ATR behind the 0.2009 low (not ~1.0) and +2.50 R: the tool gives atr:1.5 = 2.87 "
    "and the fixed level r:2.5 = 2.94 (worst 1.31, sd 0.81; design says worst 2.32, sd 0.56). 2.958 appears "
    "only at atr:1.0, which is not the level the operator set. The assertion is NOT loosened; strict xfail "
    "flips red if the tool ever produces 2.96 here."))
def test_ada_case_parity_tighten_296():
    assert round(_parity_table()["options"][1]["mean_r"], 2) == 2.96


# ---- ADA-AM-CASE: pullback conditioning, partial_close, move_tp, full-history corpus -------------------

def _pb(**kw):
    """peak 4R reached on bar 1, retraced to the 2R mark on bar 2 (the review bar), exit on bar 3."""
    return lro.build_table([_short(-0.5, 3, 4.0, **kw.pop("trade", {}))], _candles(BARS), side="short",
                           open_r=2.0, peak_r=4.0, bars_held=None, atr_stop_mult=2.0, n_floor=1,
                           tighten=[], condition="pullback", **kw)


def test_pullback_condition_picks_first_retrace_bar_and_counts_misses():
    res = _pb(partial=[0.5])
    assert res["population"]["comparable"] == 1 and res["population"]["no_pullback_after_peak"] == 0
    # a state that never retraces that far with a bar left to act on is excluded, not zero
    out = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), side="short", open_r=0.5, peak_r=4.0,
                          bars_held=None, atr_stop_mult=2.0, n_floor=1, tighten=[], condition="pullback")
    assert out["population"]["comparable"] == 0 and out["population"]["no_pullback_after_peak"] == 1


def test_partial_banks_at_open_r_with_costs_and_rest_keeps_recorded_exit():
    res = _pb(partial=[0.5])
    hold, part = res["options"]
    banked = 2.0 - 0.03 - 0.01 - 0.04 * (2 / 3)          # review bar 2 of 3 -> 2/3 of the funding
    assert part["mean_r"] == pytest.approx(0.5 * banked + 0.5 * -0.5, abs=1e-3)
    assert part["ev_cost_r"] == pytest.approx(hold["mean_r"] - part["mean_r"], abs=1e-3)


def test_move_tp_fills_at_level_when_reached_and_is_sl_first_on_a_stop_exit_bar():
    hit = _pb(move_tp=[2.05], trade={"exit_reason": "take_profit"})["options"][1]
    assert hit["mean_r"] == pytest.approx(2.05 - 0.03 - 0.01 - 0.04, abs=1e-3)
    stop = _pb(move_tp=[2.05], trade={"exit_reason": "stop"})["options"][1]
    assert stop["mean_r"] == pytest.approx(-0.5)           # recorded exit bar was a stop: SL-first
    assert _pb(move_tp=[1.5])["options"][1]["state"] == "invalid_level"   # below the mark: not a TP


def test_corpus_auto_prefers_committed_full_history_and_needs_both_files(tmp_path):
    (tmp_path / "comms/strategy_evidence/ltr_corpus").mkdir(parents=True)
    d = tmp_path / "comms/strategy_evidence/ltr_corpus"
    (d / "x__trades.jsonl").write_text('{"net_r": 1.0}\n')
    assert lro.resolve_corpus("x", tmp_path) is None            # trades file alone is not a corpus
    (d / "x__corpus.json").write_text("{}")
    assert lro.resolve_corpus("x", tmp_path) == "comms/strategy_evidence/ltr_corpus/x__trades.jsonl"
    rows, src = lro.load_trades("x", tmp_path, corpus="auto")
    assert rows == [{"net_r": 1.0}] and src.endswith("x__trades.jsonl")


def test_committed_ada_corpus_is_the_full_history_harness_run():
    rows, src = lro.load_trades("ada_pullback_2h", corpus="auto")
    assert src.endswith("ltr_corpus/ada_pullback_2h__trades.jsonl") and len(rows) >= 400
    assert all("net_r" in r and "mfe_r" in r and "cost_funding_r" in r for r in rows)   # full cost stack


# ---- LTR-GRADER-COVERAGE (2026-11-05): on-demand venue bars (no repo data) + named invalid_level ----------------

BARS_FULL = [(100, 100, 100, 100), (100, 100.2, 96, 96.5), (96.5, 98.5, 96.4, 98), (98, 100.5, 97.9, 100.4)]


def _stub_fetch(calls):
    """A Bybit stand-in serving BARS_FULL (2h bars from T0); records every call."""
    def f(symbol, code, start_ms, end_ms):
        calls.append((symbol, code, start_ms, end_ms))
        df = _candles(BARS_FULL).reset_index()
        return [{"timestamp": r.timestamp.to_pydatetime(), "open": r.open, "high": r.high, "low": r.low,
                 "close": r.close, "volume": 1.0} for r in df.itertuples()]
    return f


def test_venue_candles_fetches_once_into_cache_outside_repo(tmp_path):
    """The live VM has no research candles; bars come from the venue once, then from the cache (no network)."""
    trades = [_short(-1.0, 3, 4.0)]
    calls = []
    p = lro.venue_candles("ADAUSDT", "2h", trades, cache_dir=tmp_path, fetch=_stub_fetch(calls))
    assert p and Path(p).parent == tmp_path and len(calls) == 1 and calls[0][1] == "120"
    assert len(lro.load_candles(p)) == 4
    p2 = lro.venue_candles("ADAUSDT", "2h", trades, cache_dir=tmp_path, fetch=_stub_fetch(calls))
    assert p2 == p and len(calls) == 1           # covered -> no second fetch


def test_venue_candles_degrades_to_none_never_raises(tmp_path):
    trades = [_short(-1.0, 3, 4.0)]
    def boom(*a):
        raise RuntimeError("403")
    assert lro.venue_candles("ADAUSDT", "2h", trades, cache_dir=tmp_path, fetch=boom) is None
    assert lro.venue_candles("ADAUSDT", "7h", trades, cache_dir=tmp_path, fetch=_stub_fetch([])) is None
    assert lro.venue_candles("ADAUSDT", "2h", [], cache_dir=tmp_path, fetch=_stub_fetch([])) is None


def test_venue_bars_price_a_tighten_that_was_no_candles(tmp_path):
    trades = [_short(-1.0, 3, 4.0)] * 25
    kw = dict(side="short", open_r=3.2, peak_r=3.5, bars_held=None, atr_stop_mult=2.0, tighten=["atr:1.0"])
    none = lro.build_table(trades, None, **kw)
    o = [x for x in none["options"] if x["action"] == "tighten"][0]
    assert (o["state"], o["reason"]) == ("could_not_look", "no_candles")
    c = lro.load_candles(lro.venue_candles("ADAUSDT", "2h", trades, cache_dir=tmp_path, fetch=_stub_fetch([])))
    got = lro.build_table(trades, c, **kw)
    o = [x for x in got["options"] if x["action"] == "tighten"][0]
    assert o["state"] == "measured" and o["mean_r"] is not None
    # positive control: the same bars handed in directly price to identical numbers
    ref = lro.build_table(trades, _candles(BARS_FULL), **kw)
    assert [x for x in ref["options"] if x["action"] == "tighten"][0] == o


def test_invalid_level_names_its_reason():
    """r:2.0 with the trade only at +0.02R is a stop above price: invalid by construction, and says so."""
    trades = [_short(-1.0, 3, 4.0)] * 25
    t = lro.build_table(trades, None, side="short", open_r=0.02, peak_r=0.2, bars_held=None, atr_stop_mult=2.0,
                        tighten=["r:2.0"])
    opt = [o for o in t["options"] if o["action"] == "tighten"][0]
    assert opt["state"] == "invalid_level" and opt["reason"] == "stop_level_not_below_price"


def test_no_candle_data_is_committed_for_the_live_review_pricer():
    """Operator 2026-11-04/05: the repo is not a database - the pricer must not depend on committed candle stores."""
    assert not (REPO / "comms/live_review/candles").exists()
    assert not hasattr(lro, "LTR_CANDLE_STORE")


def test_non_crypto_prefers_yahoo_then_alpaca_then_nothing(monkeypatch):
    """Equity/futures bars: Yahoo first (the corpus' own source), Alpaca only as fallback, [] when neither serves."""
    import types
    row = {"timestamp": T0.to_pydatetime(), "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 3.0}
    yf_ok = types.SimpleNamespace(fetch_klines_yfinance=lambda *a: [row])
    assert lro._fetch_non_crypto(yf_ok, "MGC", "D", 0, 1) == [row]
    def boom(*a):
        raise RuntimeError("no yfinance")
    yf_bad = types.SimpleNamespace(fetch_klines_yfinance=boom)
    feh = types.SimpleNamespace(make_getter=lambda: (lambda *a: None), pick_feed=lambda g, f: "iex",
                                fetch_bars=lambda *a: pd.DataFrame([{**row, "timestamp": pd.Timestamp(T0)}]))
    monkeypatch.setitem(sys.modules, "fetch_etf_history", feh)
    got = lro._fetch_non_crypto(yf_bad, "SPY", "D", 0, 10**12)
    assert len(got) == 1 and got[0]["close"] == 1.5
    feh.fetch_bars = lambda *a: pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    assert lro._fetch_non_crypto(yf_bad, "MGC", "D", 0, 10**12) == []         # futures: Alpaca serves none
    assert lro._fetch_non_crypto(yf_bad, "SPY", "2h", 0, 10**12) == []        # unsupported tf, no fabricated bars


def test_default_tighten_levels_are_relative_to_the_current_state():
    """Was a fixed r:1/r:2 grid: at +0.02R both were stops above the market (307 of 520 options a week)."""
    low = lro.default_tighten(0.0179, -1.0)
    assert "r:0" in low and "r:1" not in low and "r:2" not in low
    hi = lro.default_tighten(2.6, -1.0)                       # whole-R rungs return where they fit
    assert {"r:0", "r:1", "r:1.3", "r:2"} <= set(hi)
    assert "r:0" not in lro.default_tighten(1.5, 0.0)         # a stop already at breakeven: r:0 would not tighten
    assert lro.default_tighten(-0.4, -1.0) == list(lro.ATR_TIGHTEN)   # underwater: no R stop fits between stop and price
    assert lro.default_tighten(0.8) [:3] == list(lro.ATR_TIGHTEN)


def test_explicit_r_level_at_or_below_the_current_stop_is_invalid_not_priced():
    trades = [_short(-1.0, 3, 4.0)] * 25
    t = lro.build_table(trades, _candles(BARS_FULL), side="short", open_r=3.2, peak_r=3.5, bars_held=None,
                        atr_stop_mult=2.0, tighten=["r:1.0"], stop_r=1.5)
    o = [x for x in t["options"] if x["action"] == "tighten"][0]
    assert o["state"] == "invalid_level" and o["reason"] == "stop_level_not_above_current_stop"


# ---- LTR-GRADER-COVERAGE adverse-state gap: --condition state -------------------------------------------

def test_state_condition_resolves_to_pullback_below_the_peak_and_peak_at_it():
    assert lro.resolve_condition("state", -0.79, 0.2) == "pullback"
    assert lro.resolve_condition("state", 2.0, 4.0) == "pullback"
    assert lro.resolve_condition("state", 4.0, 4.0) == "peak"
    assert lro.resolve_condition("peak", -0.79, 0.2) == "peak"        # explicit choices are untouched


def test_state_condition_matches_pullback_table_and_records_what_was_asked():
    kw = dict(side="short", open_r=2.0, peak_r=4.0, bars_held=None, atr_stop_mult=2.0, n_floor=1, tighten=[])
    st = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), condition="state", **kw)
    pb = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), condition="pullback", **kw)
    assert st["options"] == pb["options"] and st["population"] == pb["population"]
    assert st["state"]["condition"] == "pullback" and st["state"]["condition_asked"] == "state"


def test_packet_prices_from_the_current_state():
    src = (Path(__file__).resolve().parents[1] / "scripts" / "ops" / "live_review_packet.py").read_text()
    assert '"--condition", "state"' in src


# ---- LTR-TABLE-CF-ENRICH (a): continuation after the review bar -----------------------------------------------------

def test_continuation_measures_new_peaks_after_the_review_bar():
    # review bar = bar 1 (4R extreme); bars 2,3 never make a lower low (higher price), so no new peak: further = 0
    res = _one(tighten=[])
    c = res["continuation"]
    assert c["state"] == "measured" and c["n"] == 1 and c["horizon"] == "to_recorded_exit"
    assert c["p_new_peak"] == 0.0 and c["further_mfe_r"]["p50"] == 0.0
    # a trade that keeps going: bar 2 low 95 -> 5R, a 1R new peak beyond the 4R extreme at the review bar
    bars = [(100, 100, 100, 100), (100, 100.2, 96, 96.5), (96.5, 98.5, 95, 98), (98, 100.5, 97.9, 100.4)]
    res2 = lro.build_table([_short(-0.5, 3, 5.0)], _candles(bars), side="short", open_r=3.8, peak_r=4.0, bars_held=1,
                           atr_stop_mult=2.0, n_floor=1, tighten=[])
    c2 = res2["continuation"]
    assert c2["p_new_peak"] == 1.0 and c2["p_further_ge_1r"] == 1.0
    assert c2["further_mfe_r"]["p50"] == pytest.approx(1.0, abs=1e-6)


def test_continuation_names_its_read_state_never_a_zero():
    res = lro.build_table([_short(-0.5, 3, 4.0)], None, side="short", open_r=3.8, peak_r=4.0, bars_held=1,
                          atr_stop_mult=2.0, n_floor=1, tighten=[])
    assert res["continuation"]["state"] == "could_not_look" and res["continuation"]["p_new_peak"] is None
    thin = lro.build_table([_short(-0.5, 3, 4.0)], _candles(BARS), side="short", open_r=3.8, peak_r=4.0, bars_held=1,
                           atr_stop_mult=2.0, n_floor=5, tighten=[])
    assert thin["continuation"]["state"] == "insufficient_n" and thin["continuation"]["further_mfe_r"] is None
    assert "continuation" in lro.render_text(_one(tighten=[]))


# ---- LTR-THIN-WINDOW-AGE-MISMATCH: a bar-0 package is priced only from comparables in the same state at the same age -----

def _late_red_corpus(n=26):
    """Shorts that rise to +1R (peak) in bar 1 and first close at or below open_r only at bar 5: the eth_pullback_2h shape."""
    bars = [(100, 100, 100, 100), (100, 100.1, 99, 99.1), (99.1, 99.2, 99.0, 99.1), (99.1, 99.2, 99.0, 99.1),
            (99.1, 99.2, 99.0, 99.1), (99.1, 100.4, 99.0, 100.3), (100.3, 100.6, 100.2, 100.5)]
    return [_short(-0.3, 6, 1.0) for _ in range(n)], _candles(bars)


def test_bar0_state_is_age_matched_and_never_priced_from_later_cohorts():
    trades, candles = _late_red_corpus()
    kw = dict(side="short", open_r=-0.07, peak_r=0.0, bars_held=0, atr_stop_mult=2.0, n_floor=5, tighten=[],
              condition="state", close=True)
    old = lro.build_table(trades, candles, **kw)                     # unmatched: the cell of trades that went red later
    assert old["population"]["comparable"] == 26 and old["options"][0]["state"] == "measured"
    new = lro.build_table(trades, candles, bars_slack=1.0, **kw)    # age-matched to bar 0 (<= 2 bars)
    assert new["population"]["comparable"] == 0
    assert new["population"]["beyond_bars_slack"] == 26
    assert all(o["state"] == "insufficient_n" and o["mean_r"] is None for o in new["options"])
    assert new["state"]["age_matched"] is True and old["state"]["age_matched"] is False


def test_bars_held_zero_uses_a_one_bar_floor_not_zero():
    """The age floor is max(bars_held, 1): with a wide slack the late cohort is admitted again, with slack 0 it is not, and a raw
    bars_held 0 floor of 0 bars would have excluded even a review bar at j0 = 0 whatever the slack."""
    trades, candles = _late_red_corpus()
    kw = dict(side="short", open_r=-0.07, peak_r=0.0, bars_held=0, atr_stop_mult=2.0, n_floor=5, tighten=[], condition="state")
    wide = lro.build_table(trades, candles, bars_slack=10.0, **kw)      # (j0+1) <= 1 * 11: the bar-5 cohort is admitted
    assert wide["population"]["comparable"] == 26 and wide["population"]["beyond_bars_slack"] == 0
    tight = lro.build_table(trades, candles, bars_slack=0.0, **kw)
    assert tight["population"]["comparable"] == 0
