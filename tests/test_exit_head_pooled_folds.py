"""Pooled calendar folds + the D8 power census (COMPUTE-FILL-W48, plan node P2-PR1125-D8-exit-now-powered)."""
import json
import math
import random
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))
import exit_head_kaggle_bakeoff as K  # noqa: E402


def _synth(seed: int, n=4000):
    rng = random.Random(seed)
    px, t0, rows = 100.0, 1_600_000_000, []
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + 0.004 * math.sin(i / 150.0 + seed) + rng.gauss(0, 0.006)))
        rows.append({"timestamp": (t0 + 3600 * i) * 1000, "open": o, "high": max(o, px) * 1.001,
                     "low": min(o, px) * 0.999, "close": px, "volume": 1000.0 + rng.random()})
    return rows


def test_census_mde_and_fold_floor():
    a = SimpleNamespace(num_folds=5, pool_folds=True, power_sd=0.99, power_mde=0.05, unit="U", rule_id="R",
                        registered_at="2026-11-25", candle_source="candle_dataset")
    legs = [{"leg": "L", "symbol": f"S{i}", "n_trades": 100} for i in range(60)]           # 6,000 pooled
    row = K.census_row(a, legs, {}, {})
    assert row["n"] == 5000 and abs(row["measurement"]["mde_r"] - 2.801585 * 0.99 / math.sqrt(5000)) < 1e-9
    assert row["verdict"] == "pass"                                                        # 0.0392 <= 0.05
    a.pool_folds = False                                                                   # per leg: 100 // 6 < 64
    assert K.census_row(a, legs, {}, {})["n"] == 0 and K.census_row(a, legs, {}, {})["verdict"] == "fail"


def test_universe_twins_are_the_60_perp_bp2_set():
    legs = K.universe_legs("bp2", "trend_donchian_eth_4h")
    assert len(legs) == 60 and {s for s, _ in legs} == {"trend_donchian_eth_4h"} and ("trend_donchian_eth_4h", "BTCUSDT") in legs


def test_pooled_mode_pools_every_leg_and_reports_one_pooled_leg(tmp_path, monkeypatch):
    import pandas as pd

    def fake_fetch(sym, dst, start, end=None):
        return K._csv_from_df(pd.DataFrame(_synth(abs(hash(sym)) % 1000)), dst)

    monkeypatch.setattr(K, "fetch_bybit_candles", fake_fetch)
    out = tmp_path / "o"
    K.main(["--unit", "RQ-TEST", "--out", str(out), "--candle-source", "bybit", "--pool-folds",
            "--legs", "trend_donchian:LINKUSDT,trend_donchian:XRPUSDT", "--arms", "holding_pays_neg25",
            "--num-folds", "2", "--registered-at", "2026-11-25", "--rule-id", "RULE-TEST"])
    v = json.loads((out / "verdict.json").read_text())
    legs = v["measurement"]["legs"]
    pooled = [lg for lg in legs if lg["leg"] == "POOLED"]
    per = [lg for lg in legs if lg.get("read_state") == "pooled"]
    assert len(pooled) == 1 and len(per) == 2
    assert pooled[0]["n_total_trades"] == sum(lg["n_total_trades"] for lg in per) > 0
    assert "POOLED entry times" in v["population"]


def test_causal_random_control_never_closes_a_trade_after_its_own_exit():
    import pandas as pd
    import exit_head_label_bakeoff as L
    df = pd.DataFrame({"close": [100.0 + i for i in range(50)]})
    T = lambda e, x, r: SimpleNamespace(entry_index=e, exit_index=x, entry=100.0 + e + 1, risk=1.0, direction="long", r_multiple=r)  # noqa: E731
    test = [(0, "L", "S", df, T(0, 3, 9.0)), (0, "L", "S", df, T(10, 40, 2.0))]
    # the head closed trade 2 at age 5 (exit_bar_index 16); trade 1 (exits at bar 3) can never reach age 5
    champ = [{"exit_head_fired": False}, {"exit_head_fired": True, "exit_bar_index": 16}]
    sums = L._causal_random_fold(test, champ, draws=200, seed=1)
    # draws that pick trade 1 keep its declared exit (dR 0); draws that pick trade 2 close at bar 16: r = (116-111)/1 = 5 vs 2.0 -> +3
    assert set(round(x, 6) for x in sums) <= {0.0, 3.0} and 0.0 in sums and 3.0 in sums
    summ = L._causal_random_summary([{"r_holding_pays": 2.0, "baseline_r": 2.0}] * 2, [sums], 200)
    assert summ["draws"] == 200 and summ["control_p95"] == 1.5 and summ["head_mean_dr_per_trade"] == 0.0


def test_exit_now_judge_reads_the_pooled_control():
    a = SimpleNamespace(n_floor=3000, pass_dr=0.05)
    mk = lambda n, h, p: {"measurement": {"legs": [{"leg": "POOLED", "random_control": {"n_oos": n, "head_mean_dr_per_trade": h, "control_p95": p}}]}}  # noqa: E731
    assert K.exit_now_verdict(mk(9000, 0.06, 0.02), a)["verdict"] == "pass"
    assert K.exit_now_verdict(mk(9000, 0.06, 0.07), a)["verdict"] == "fail"      # does not beat random
    assert K.exit_now_verdict(mk(9000, 0.03, 0.0), a)["verdict"] == "fail"       # below the bar
    assert K.exit_now_verdict(mk(2000, 0.09, 0.0), a)["verdict"] == "indeterminate"
    assert K.exit_now_verdict({"measurement": {"legs": []}}, a)["verdict"] == "indeterminate"


# ---- B2 (EXITHEAD-NETCOST): per-arm cost, risk_bps, net-of-cost control and judge -------------------------------------
COST = {"fee_bps_roundtrip": 7.5, "slippage_bps_roundtrip": 3.0, "funding_bps_per_window": 1.0, "funding_window_hours": 8.0}


def test_trade_cost_r_exact():
    import exit_head_label_bakeoff as L
    # entry 100, risk 2 (200 bps): notional/risk = 50. 10.5 bps rt -> 0.0525 R; funding 1 bps per 8 h over 16 h on 4h bars
    # (4 bars) = 2 bps -> 0.01 R; extra 5 bps -> 0.025 R
    assert abs(L.trade_cost_r(100.0, 2.0, COST, 0, 4.0) - 0.0525) < 1e-12
    assert abs(L.trade_cost_r(100.0, 2.0, COST, 4, 4.0) - 0.0625) < 1e-12
    assert abs(L.trade_cost_r(100.0, 2.0, COST, 4, 4.0, extra_bps=5.0) - 0.0875) < 1e-12
    assert L.trade_cost_r(100.0, 2.0, None, 4, 4.0) is None and L.trade_cost_r(100.0, 0.0, COST, 4, 4.0) is None
    assert L._bar_hours("4h") == 4.0 and L._bar_hours("15m") == 0.25 and L._bar_hours("1d") == 24.0


def test_causal_random_net_uses_the_same_draws_and_prices_the_early_close():
    import pandas as pd
    import exit_head_label_bakeoff as L
    df = pd.DataFrame({"close": [100.0 + i for i in range(50)]})
    T = lambda e, x, r: SimpleNamespace(entry_index=e, exit_index=x, entry=100.0 + e + 1, risk=1.0, direction="long", r_multiple=r)  # noqa: E731
    test = [(0, "L", "S", df, T(0, 3, 9.0)), (0, "L", "S", df, T(10, 40, 2.0))]
    champ = [{"exit_head_fired": False}, {"exit_head_fired": True, "exit_bar_index": 16}]
    cfn = L._cost_fn({"S": COST}, 1.0, 5.0)
    gross = L._causal_random_fold(test, champ, draws=200, seed=1)
    net = L._causal_random_fold(test, champ, draws=200, seed=1, cost_fn=cfn)
    t2 = test[1][4]
    # the early close on trade 2: hold 6 bars + extra 5 bps vs declared hold 30 bars, priced on entry 111 / risk 1
    c_new = L.trade_cost_r(111.0, 1.0, COST, 6, 1.0, 5.0)
    c_old = L.trade_cost_r(111.0, 1.0, COST, 30, 1.0)
    for g, n in zip(gross, net):
        assert (g == 0.0 and n == 0.0) or abs(n - (g - (c_new - c_old))) < 1e-9, (g, n)
    assert t2.exit_index == 40 and any(g == 3.0 for g in gross)


def test_net_summary_refuses_a_partial_cost_basis():
    import exit_head_label_bakeoff as L
    rec = {"r_holding_pays": 1.0, "baseline_r": 0.9, "cost_r_holding_pays": 0.05, "cost_baseline_r": 0.06, "fired_holding_pays": True}
    s = L._causal_random_summary_net([rec, rec], [[0.0] * 10], 10)
    assert abs(s["head_mean_net_dr_per_trade"] - 0.11) < 1e-9 and s["head_fire_share"] == 1.0
    assert L._causal_random_summary_net([rec, dict(rec, cost_baseline_r=None)], [[0.0] * 10], 10) is None


def test_exit_now_judge_net_basis():
    a = SimpleNamespace(n_floor=3000, pass_dr=0.05, grade_on="net")
    mk = lambda h, net: {"measurement": {"legs": [{"leg": "POOLED", "random_control": {"n_oos": 9000, "head_mean_dr_per_trade": h,  # noqa: E731
                                                                                        "control_p95": 0.0, **({"net": net} if net else {})}}]}}
    assert K.exit_now_verdict(mk(0.06, {"n_oos": 9000, "head_mean_net_dr_per_trade": 0.04, "control_p95": 0.0}), a)["verdict"] == "fail"
    assert K.exit_now_verdict(mk(0.06, {"n_oos": 9000, "head_mean_net_dr_per_trade": 0.07, "control_p95": 0.01}), a)["verdict"] == "pass"
    assert K.exit_now_verdict(mk(0.06, None), a)["verdict"] == "indeterminate"
    assert K.exit_now_verdict(mk(0.06, None), SimpleNamespace(n_floor=3000, pass_dr=0.05))["verdict"] == "pass"   # default gross unchanged


# ---- B1 (D7 v3): keep-open action modes ---------------------------------------------------------------------------------
def _ohlc(rows):
    import pandas as pd
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"])


def _T(e, x, r, entry=100.0, risk=2.0, d="long"):
    return SimpleNamespace(entry_index=e, exit_index=x, entry=entry, risk=risk, direction=d, r_multiple=r)


def test_apply_action_close_and_partial():
    import exit_head_label_bakeoff as L
    df = _ohlc([(100, 101, 99, 100)] * 3 + [(103, 105, 102, 104)] + [(100, 101, 99, 100)] * 6)
    t = _T(0, 9, -1.0)
    assert L.apply_action("close", df, t, 3) == (2.0, 3, 1.0)                 # (104-100)/2
    r, hb, w = L.apply_action("partial50", df, t, 3)
    assert abs(r - (0.5 * 2.0 + 0.5 * -1.0)) < 1e-12 and hb == 0.5 * 3 + 0.5 * 9 and w == 0.5


def test_apply_action_be_tighten_paths():
    import exit_head_label_bakeoff as L
    # long, entry 100: after the fire at bar 3 the price returns to 100 at bar 5 -> exit at breakeven (R 0), hold 5
    df = _ohlc([(100, 101, 99, 100)] * 3 + [(103, 105, 102, 104), (104, 106, 103, 105), (102, 103, 99.5, 101)] + [(98, 99, 96, 97)] * 4)
    assert L.apply_action("be_tighten", df, _T(0, 9, -1.0), 3) == (0.0, 5, 1.0)
    # gap through entry at bar 5's open 98 -> exit at the open: (98-100)/2 = -1.0 ... but never worse than the declared loss
    df2 = _ohlc([(100, 101, 99, 100)] * 3 + [(103, 105, 102, 104), (104, 106, 103, 105), (98, 99, 97, 98)] + [(98, 99, 96, 97)] * 4)
    assert L.apply_action("be_tighten", df2, _T(0, 9, -1.5), 3) == (-1.0, 5, 1.0)
    # never returns to entry before the declared (profitable) exit -> the declared exit stands, no early-exit charge
    df3 = _ohlc([(100, 101, 99, 100)] * 3 + [(103, 105, 102, 104)] * 7)
    assert L.apply_action("be_tighten", df3, _T(0, 9, 1.8), 3) == (1.8, 9, 0.0)
    # short mirror: entry 100, price rises back to 100 at bar 4
    df4 = _ohlc([(100, 101, 99, 100)] * 3 + [(97, 98, 96, 97), (99, 100.5, 98, 100)] + [(101, 102, 100, 101)] * 5)
    assert L.apply_action("be_tighten", df4, _T(0, 9, -1.0, d="short"), 3) == (0.0, 4, 1.0)
    try:
        L.apply_action("nope", df, _T(0, 9, 0.0), 3)
        raise AssertionError("an unknown mode must raise")
    except ValueError:
        pass


def test_causal_random_control_applies_the_same_action():
    import exit_head_label_bakeoff as L
    df = _ohlc([(100 + i, 101 + i, 99 + i, 100 + i) for i in range(50)])
    T = lambda e, x, r: SimpleNamespace(entry_index=e, exit_index=x, entry=100.0 + e + 1, risk=1.0, direction="long", r_multiple=r)  # noqa: E731
    test = [(0, "L", "S", df, T(0, 3, 9.0)), (0, "L", "S", df, T(10, 40, 2.0))]
    champ = [{"exit_head_fired": False}, {"exit_head_fired": True, "exit_bar_index": 16}]
    part = L._causal_random_fold(test, champ, draws=200, seed=1, mode="partial50")
    # trade 2 at bar 16: close 116 -> r 5.0; partial = 0.5*5 + 0.5*2 = 3.5 vs declared 2.0 -> +1.5
    assert set(round(x, 6) for x in part) <= {0.0, 1.5} and 1.5 in part


def test_third60_is_disjoint_from_bp2_and_next60():
    wide = [f"S{i:03d}" for i in range(200)]
    bp2 = wide[::3][:60]
    nx, th = K.next60(bp2, wide), K.third60(bp2, wide)
    assert len(nx) == 60 and len(th) == 60 and not (set(th) & set(nx)) and not (set(th) & set(bp2))
    rest = [s for s in wide if s not in set(bp2)]
    assert th == rest[60:120]
    assert K.third60(bp2, wide[:100]) == [s for s in wide[:100] if s not in set(bp2)][60:120]   # short list -> fewer, never overlap


def test_summaries_grade_the_named_head_arm():
    import exit_head_label_bakeoff as L
    recs = [{"r_holding_pays": 1.0, "r_holding_pays_neg25": 1.5, "baseline_r": 1.0, "cost_baseline_r": 0.05,
             "cost_r_holding_pays": 0.05, "cost_r_holding_pays_neg25": 0.04, "fired_holding_pays_neg25": True}] * 2
    assert L._causal_random_summary(recs, [[0.0] * 10], 10)["head_mean_dr_per_trade"] == 0.0
    assert L._causal_random_summary(recs, [[0.0] * 10], 10, arm="holding_pays_neg25")["head_mean_dr_per_trade"] == 0.5
    net = L._causal_random_summary_net(recs, [[0.0] * 10], 10, arm="holding_pays_neg25")
    assert abs(net["head_mean_net_dr_per_trade"] - 0.51) < 1e-9 and net["head_fire_share"] == 1.0


def test_judge_control_quantile_and_folds():
    rc = {"n_oos": 9000, "head_mean_dr_per_trade": 0.06, "control_p95": 0.02,
          "control_quantiles": {"0.95": 0.02, "0.975": 0.07, "0.99": 0.09}, "folds_positive": {"positive": 3, "folds": 5}}
    row = {"measurement": {"legs": [{"leg": "POOLED", "random_control": rc}]}}
    base = dict(n_floor=3000, pass_dr=0.05)
    assert K.exit_now_verdict(row, SimpleNamespace(**base))["verdict"] == "pass"                                   # defaults unchanged
    assert K.exit_now_verdict(row, SimpleNamespace(**base, control_quantile="0.975"))["verdict"] == "fail"         # stricter quantile
    assert K.exit_now_verdict(row, SimpleNamespace(**base, min_folds_positive=4))["verdict"] == "fail"             # 3/5 folds < 4
    assert K.exit_now_verdict(row, SimpleNamespace(**base, min_folds_positive=3))["verdict"] == "pass"


def test_summary_records_quantiles_and_folds():
    import exit_head_label_bakeoff as L
    recs = [{"fold": f, "r_holding_pays": 1.0 + (0.1 if f < 3 else -0.1), "baseline_r": 1.0} for f in range(5)]
    s = L._causal_random_summary(recs, [[float(i) / 100 for i in range(100)]], 100)
    assert s["folds_positive"] == {"positive": 3, "folds": 5} and s["control_quantiles"]["0.975"] >= s["control_quantiles"]["0.95"]
