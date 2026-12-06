"""DESK-16-SCAN-PACKETS: the scan-packet builder (scripts/ops/desk_scan_packet.py)."""
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("dsp", REPO / "scripts/ops/desk_scan_packet.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


def test_self_test_passes():
    assert m._self_test() == 0


def _packet(bars, cutoff):
    return m.build_scan_packet(cutoff=cutoff, tf="1h", universe=[{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}],
                               candles={"ETHUSDT": bars}, horizons=(4,), lookback=200, system_book=[], desk_book=[],
                               built_at=cutoff)


def test_point_in_time_and_guard_valid():
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = m._walk(400, 100.0, 1.0, t0, 3600)
    cut = datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc)
    p = _packet(bars, cut)
    assert m.validate(p) == []
    later = bars[:300] + [dict(b, close=b["close"] * 2) for b in bars[300:]]
    assert m.cdr.packet_sha(_packet(later, cut)) == m.cdr.packet_sha(p)


def test_read_only_no_order_path_imports():
    src = (REPO / "scripts/ops/desk_scan_packet.py").read_text()
    for banned in ("place_order", "multi_account_execute", "set-account-mode", "accounts.yaml\").write", "executor"):
        assert banned not in src


def test_masked_packet_leaks_no_identity():
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    p = _packet(m._walk(400, 2500.0, 10.0, t0, 3600), datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc))
    masked, key = m.mask_packet(p)
    blob = json.dumps(masked)
    assert "ETHUSDT" not in blob and "2026-" not in blob and m.validate(masked) == []
    assert key["alias"] == {"ASSET_01": "ETHUSDT"} and key["real_info_cutoff_at"].startswith("2026-")
    assert masked["meta"]["mode"] == "historical_masked"
    assert m.cdr.expected_training(dict(m.cdr.GOOD_ENTRY_DECISION, label_source="historical_masked"))[1] is False


def test_first_trend_read_in_a_fresh_process_is_not_lost_to_a_shadowed_import(tmp_path):
    """scripts/ml/__init__.py exists, so with `scripts` FIRST on sys.path the top-level `ml` package is shadowed and the first
    `src.runtime.regime` import raises inside trend_now(), which swallows it: after the candle reader had been imported, the first packet
    built in a process lost htf_trend for its first symbol and the second did not (found 2026-10-26 by the DESK-18 replay self-check,
    whose packet sha flapped between runs)."""
    import subprocess
    import sys
    bars = m._walk(120, 100.0, 1.0, 1767225600, 3600)
    (tmp_path / "ETHUSDT_1h.csv").write_text("timestamp,open,high,low,close\n" + "".join(
        f"{datetime.fromtimestamp(b['time'], tz=timezone.utc).isoformat()},{b['open']},{b['high']},{b['low']},{b['close']}\n" for b in bars))
    code = ("import sys; sys.path.insert(0, 'scripts/ops'); import desk_scan_packet as d; from pathlib import Path; "
            f"got = d.candles_from_dir(Path({str(tmp_path)!r}), ['ETHUSDT'], '1h')['ETHUSDT']; "
            "print(d.htf_trend(got), d.htf_trend(got))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-500:]
    first, second = out.stdout.split()
    assert first == second and first != "None", out.stdout


def test_a_named_symbol_outside_every_pull_list_is_part_of_the_scan():
    """DESK-AREA-COMMODITIES-BUILD-FAILING: a us_etf trigger on XLV (in no account's pull list) gave an EMPTY universe and the guard
    refused the packet; a symbol the caller names with --symbols joins the scan, once, with no account class."""
    have = [{"symbol": "SPY", "venue": "alpaca", "classes": ["paper"]}]
    extra = m.requested_outside_pull_lists(have, ["XLV", "SPY", "XLV", "SMH"])
    assert [u["symbol"] for u in extra] == ["XLV", "SMH"] and all(u["classes"] == [] for u in extra)
    assert m.requested_outside_pull_lists(have, ["SPY"]) == []
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = m._walk(400, 100.0, 1.0, t0, 3600)
    cut = datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc)
    p = m.build_scan_packet(cutoff=cut, tf="1h", universe=m.requested_outside_pull_lists([], ["XLV"]), candles={"XLV": bars},
                            horizons=(4,), lookback=200, system_book=[], desk_book=[], built_at=cut)
    assert p["universe"] and m.validate(p) == []                       # not "universe is empty"


# ── tradable_by comes from venue capability over rostered accounts, not from the accounts' pull lists ───────────────
# (operator 2026-12-04: nt8_live, real money, roster claude_desk_macro, no `symbols:`, was missing, so every micro
# future read ['paper']; "unrequested gate")

ACCTS = {
    "ib_paper": {"exchange": "interactive_brokers", "account_class": "paper", "symbols": ["MES", "MGC"], "strategies": ["leg_f"]},
    "nt8_sim": {"exchange": "ninjatrader", "account_class": "paper", "strategies": ["claude_desk_macro"]},
    "nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": ["claude_desk_macro"]},
    "bybit_1": {"exchange": "bybit", "account_class": "paper", "symbols": ["BTCUSDT"], "strategies": ["leg_c"]},
    "bybit_2": {"exchange": "bybit", "account_class": "real_money", "symbols": ["BTCUSDT"], "strategies": ["leg_c"]},
    "alpaca_live": {"exchange": "alpaca", "account_class": "real_money", "strategies": []},   # opted out
    "breakout_2": {"exchange": "breakout", "account_class": "prop", "strategies": ["leg_c"]},
}
STRATS = {"leg_f": {"symbols": ["MES", "MGC"]}, "leg_c": {"symbols": ["BTCUSDT"]}}


def test_futures_are_real_money_via_nt8_live_with_no_symbols_list():
    assert m.tradable_classes("MGC", ACCTS) == ["paper", "real_money"]
    assert m.tradable_classes("MES", ACCTS) == ["paper", "real_money"]
    uni = {u["symbol"]: u for u in m.pulled_universe(ACCTS, STRATS)}
    assert uni["MGC"]["classes"] == ["paper", "real_money"]


def test_the_universe_venue_is_the_real_money_venue_that_trades_it_not_the_data_venue():
    """Manager 12-04b: MES's row read interactive_brokers (the pull/profile venue) beside tradable_by real_money, which can
    mislead the desk; the label is the venue of the real-money account that can trade it (ninjatrader)."""
    uni = {u["symbol"]: u for u in m.pulled_universe(ACCTS, STRATS)}
    assert uni["MES"]["venue"] == "ninjatrader" and uni["MGC"]["venue"] == "ninjatrader"
    assert uni["BTCUSDT"]["venue"] == "bybit"
    # no real-money account can trade it -> the pulling account's venue is kept (SPY: alpaca_live rosters nothing)
    assert m.trading_venue("SPY", ACCTS, "alpaca") == "alpaca"
    req = m.requested_outside_pull_lists([], ["MNQ"], ACCTS)
    assert req[0]["venue"] == "ninjatrader" and req[0]["classes"] == ["paper", "real_money"]


def test_crypto_is_real_money_via_bybit_2_and_prop_via_breakout():
    assert m.tradable_classes("BTCUSDT", ACCTS) == ["paper", "real_money", "prop"]


def test_an_empty_roster_contributes_nothing_and_an_unconfigured_account_too():
    assert m.tradable_classes("SPY", ACCTS) == ["paper"]   # alpaca_live rosters nothing (no real_money); ib_paper trades it
    only = {"x": {"exchange": "bybit", "account_class": "real_money", "strategies": []}}
    assert m.tradable_classes("BTCUSDT", only) == []
    off = {"x": {"exchange": "bybit", "account_class": "real_money", "strategies": ["a"], "configured": False}}
    assert m.tradable_classes("BTCUSDT", off) == []
    assert m.tradable_classes("MES", {"x": {"exchange": "ninjatrader", "account_class": "real_money"}}) == ["real_money"]  # no roster key = every strategy


def test_a_symbols_list_alone_no_longer_makes_an_account_a_trader_of_it():
    # ib_paper pulls an equity-looking list but its VENUE cannot trade crypto: the pull list decides nothing
    acc = {"a": {"exchange": "alpaca", "account_class": "real_money", "symbols": ["BTCUSDT"], "strategies": ["l"]}}
    assert m.tradable_classes("BTCUSDT", acc) == []


def test_effective_roster_overlays_the_live_config_and_falls_back_named():
    in_tree = {"nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": []}}
    assert m.tradable_classes("MES", in_tree) == []
    live = {"accounts": {"nt8_live": {"strategies": ["claude_desk_macro"]}}}
    eff, src = m.effective_accounts(in_tree, fetch=lambda path: live)
    assert src == "live_config" and m.tradable_classes("MES", eff) == ["real_money"]
    assert in_tree["nt8_live"]["strategies"] == []          # the input is not mutated
    eff, src = m.effective_accounts(in_tree, fetch=lambda path: (_ for _ in ()).throw(OSError("down")))
    assert src == "in_tree_fallback" and eff is in_tree
    eff, src = m.effective_accounts(in_tree, fetch=lambda path: {"accounts": {}})
    assert src == "in_tree_fallback"


def test_a_named_symbol_outside_the_pull_lists_gets_capability_classes_too():
    rows = m.requested_outside_pull_lists([], ["MGC"], ACCTS)
    assert rows[0]["classes"] == ["paper", "real_money"]
    assert m.requested_outside_pull_lists([], ["MGC"])[0]["classes"] == []   # no roster given: none, as before


def test_nw_stats_shrinks_the_sample_for_overlapping_windows_and_not_for_iid():
    import numpy as np
    from scripts.ops import desk_scan_packet as dsp
    rng = np.random.default_rng(7)
    iid = rng.normal(0.05, 1.0, 4000)
    n_eff, t = dsp.nw_stats(list(iid), 11)
    assert n_eff > 0.7 * len(iid)                 # iid: nothing to correct
    h = 12
    ret = rng.normal(0.0, 1.0, 4000 + h)
    ov = [float(ret[i:i + h].sum()) / h ** 0.5 for i in range(4000)]   # h-bar overlapping sums: autocorrelation ~ (h-lag)/h
    n_eff_ov, t_ov = dsp.nw_stats(ov, h - 1)
    assert n_eff_ov < 0.2 * len(ov)               # ~ n/h
    assert dsp.nw_stats([1.0, 2.0], 3) == (None, None)
    assert dsp.nw_stats([1.0] * 10, 2) == (None, None)  # zero variance is unreadable, never an infinite t
# ---- DESK-MULTI-TIMEFRAME-INTRADAY (2026-12-06): 15m/30m/2h rows and recent bars for the six desk perps only -------------------------------

def _multi_tf_packet(masked=False):
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    cut = datetime.fromtimestamp(t0 + 1000 * 3600, tz=timezone.utc)
    uni = [{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}, {"symbol": "SPY", "venue": "alpaca", "classes": ["paper"]}]
    secs = {"1h": 3600, "15m": 900, "30m": 1800, "2h": 7200, "4h": 14400}
    cand = {tf: {s["symbol"]: m._walk(max(400, int(1000 * 3600 / sec)), 100.0, 1.0, t0, sec) for s in uni} for tf, sec in secs.items()}
    p = m.build_scan_packet(cutoff=cut, tf="1h", universe=uni, candles=cand["1h"], horizons=(4,), lookback=200, system_book=[], desk_book=[],
                            built_at=cut, extra_candles={k: v for k, v in cand.items() if k != "1h"})
    return m.mask_packet(p)[0] if masked else p


def test_new_intraday_timeframes_are_built_for_the_six_desk_perps_only_and_stay_guard_valid():
    p = _multi_tf_packet()
    assert m.validate(p) == []
    tfs = {(r["symbol"], r["timeframe"]) for r in p["history"]["rows"]}
    for tf in ("15m", "30m", "2h"):
        assert ("ETHUSDT", tf) in tfs and ("SPY", tf) not in tfs          # SPY is not a desk perp: no row, and no missing_inputs noise for it
    assert ("SPY", "4h") in tfs                                            # the existing 4h/1d rows still cover every symbol
    assert not any("history.15m.SPY" in x for x in p["meta"]["missing_inputs"])


def test_recent_bars_are_the_last_12_closed_bars_per_timeframe_before_the_cutoff_and_masked_away():
    p = _multi_tf_packet()
    rb = p["history"]["recent_bars"]
    assert set(rb) == {"ETHUSDT"} and set(rb["ETHUSDT"]) == {"15m", "1h", "4h"}
    cut = m.cdr._ts(p["meta"]["info_cutoff_at"]).timestamp()
    for tf, bars in rb["ETHUSDT"].items():
        assert len(bars) == 12 and all(len(b) == 5 for b in bars)
        assert bars[-1][0] + m.TF_SECONDS[tf] <= cut and [b[0] for b in bars] == sorted(b[0] for b in bars)
    masked = _multi_tf_packet(masked=True)
    assert "recent_bars" not in masked["history"] and m.validate(masked) == []
    assert any("recent_bars: masked" in x for x in masked["meta"]["missing_inputs"])


# ---- DESK-CANDIDATE-MENU (2026-12-06): the priced structure menu ----------------------------------------------------------------------------

def _ramp(n, t0, sec, step=1.0, start=100.0):
    return [{"time": t0 + i * sec, "open": start + i * step, "high": start + i * step, "low": start + i * step, "close": start + i * step}
            for i in range(n)]


def test_menu_rows_price_the_bracket_exactly_on_a_deterministic_ramp():
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    rows = m._menu_rows("ETHUSDT", "1h", _ramp(400, t0, 3600), 300)
    assert rows, "no menu rows"
    col = ["symbol", "timeframe", "side", "horizon_bars", "sl_atr", "n", "n_indep", "mean_r", "p_tp", "p_sl", "mean_cost_r"]
    by = {(r[2], r[3], r[4]): dict(zip(col, r)) for r in rows}
    long_ = by[("long", 12, 1.5)]          # a 1-per-bar ramp, ATR 1: the 3-unit target is hit on bar 3, the stop never
    short_ = by[("short", 12, 1.5)]        # the same ramp against a short: the 1.5-unit stop is hit on bar 2, the target never
    assert long_["p_tp"] == 1.0 and long_["p_sl"] == 0.0 and 1.5 < long_["mean_r"] < 2.0
    assert short_["p_sl"] == 1.0 and short_["p_tp"] == 0.0 and -1.5 < short_["mean_r"] < -1.0
    assert long_["mean_r"] == round(2.0 - long_["mean_cost_r"], 6)       # gross +2 R less the cost stack
    assert {(r[3], r[4]) for r in rows} == {(h, k) for h in m.MENU_HORIZONS["1h"] for k in m.MENU_SL_ATR}
    assert all(dict(zip(col, r))["n_indep"] == max(1, dict(zip(col, r))["n"] // dict(zip(col, r))["horizon_bars"]) for r in rows)


def test_the_menu_is_for_the_desk_perps_only_is_guard_valid_and_masked_away():
    p = _multi_tf_packet()
    cm = p["history"]["candidate_menu"]
    assert m.validate(p) == [] and cm["confirmed_cells"]["rows"] == [] and cm["confirmed_cells"]["read_state"] == "none_confirmed"
    assert {r[0] for r in cm["rows"]} == {"ETHUSDT"} and {r[1] for r in cm["rows"]} == {"15m", "1h", "4h"}
    assert len(cm["columns"]) == len(cm["rows"][0]) and "NOT A FORECAST" in cm["warning"] and "n_indep" in cm["columns"]
    masked = _multi_tf_packet(masked=True)
    assert "candidate_menu" not in masked["history"] and m.validate(masked) == []
    assert any("candidate_menu: masked" in x for x in masked["meta"]["missing_inputs"])


def test_evidence_block_names_committed_records_for_the_universe_only(tmp_path):
    import json
    from scripts.ops import desk_scan_packet as dsp
    rec = {"strategy": "mgc_trend_1h", "symbol": "MGC", "timeframe": "1h", "basis": "harness_timefolds", "coverage_state": "measured", "fidelity": "faithful",
           "n_trades_oos": 118, "expectancy_r_oos": 0.2171, "net_r_oos": 25.612, "folds": 4, "param_selection_provenance": "not_established"}
    (tmp_path / "mgc_trend_1h.json").write_text(json.dumps(rec))
    (tmp_path / "thin.json").write_text(json.dumps({**rec, "strategy": "thin", "n_trades_oos": 3}))
    (tmp_path / "other.json").write_text(json.dumps({**rec, "strategy": "other", "symbol": "ZZZ"}))
    (tmp_path / "failed.json").write_text(json.dumps({**rec, "strategy": "failed", "coverage_state": "harness_failed"}))
    (tmp_path / "bad.json").write_text("{not json")
    b = dsp.evidence_block(["MGC", "MES"], evidence_dir=tmp_path, cells=[])
    assert [r["strategy"] for r in b["records"]] == ["mgc_trend_1h"]
    r = b["records"][0]
    assert r["n"] == 118 and r["meets_n_floor"] is True and r["held_out"] is False and r["mean_r_net"] == 0.2171
    assert b["confirmed_cells"] == {"read_state": "none_confirmed", "cells": []} and b["n_floor"] == 30
    (tmp_path / "mid.json").write_text(json.dumps({**rec, "strategy": "mid", "n_trades_oos": 45}))
    (tmp_path / "low.json").write_text(json.dumps({**rec, "strategy": "low", "n_trades_oos": 29}))
    flags = {x["strategy"]: x["meets_n_floor"] for x in dsp.evidence_block(["MGC"], evidence_dir=tmp_path, cells=[])["records"]}
    assert flags["mid"] is True and flags["low"] is False
    mid = next(x for x in dsp.evidence_block(["MGC"], evidence_dir=tmp_path, cells=[])["records"] if x["strategy"] == "mid")
    assert mid["evidence_grade"] == "oos_folds" and mid["admissible"] is True
    (tmp_path / "neg.json").write_text(json.dumps({**rec, "strategy": "neg", "expectancy_r_oos": -0.05}))
    (tmp_path / "ins.json").write_text(json.dumps({**rec, "strategy": "ins", "basis": "in_sample_fit"}))
    g = {x["strategy"]: (x["evidence_grade"], x["admissible"]) for x in dsp.evidence_block(["MGC"], evidence_dir=tmp_path, cells=[])["records"]}
    assert g["neg"] == ("oos_folds", False) and g["ins"] == ("in_sample", False) and g["low"] == ("oos_folds", False)
    held = {**rec, "strategy": "heldout", "param_selection_provenance": "DEV 2025-11..2026-09 then frozen; held-out scored once"}
    (tmp_path / "heldout.json").write_text(json.dumps(held))
    hd = {x["strategy"]: x for x in dsp.evidence_block(["MGC"], evidence_dir=tmp_path, cells=[])["records"]}["heldout"]
    assert hd["held_out"] is True and hd["evidence_grade"] == "held_out" and hd["admissible"] is True
    assert dsp.evidence_block(["MGC"], evidence_dir=tmp_path / "missing", cells=[]) is None


def test_evidence_block_carries_released_confirmed_cells(tmp_path):
    from scripts.ops import desk_scan_packet as dsp
    cell = {"family": "x"}
    b = dsp.evidence_block([], evidence_dir=tmp_path, cells=[cell])
    assert b["confirmed_cells"] == {"read_state": "released", "cells": [cell]} and b["records"] == []
