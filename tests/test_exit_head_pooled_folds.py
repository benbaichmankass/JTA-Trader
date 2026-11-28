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
