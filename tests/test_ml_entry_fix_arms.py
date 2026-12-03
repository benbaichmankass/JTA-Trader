"""ml_entry fix arms (RQ-20261124-f1a0-01..05) and the lever-arms verdict.json harness contract (PI-20261124-RQFAILS-0001)."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "research"))
sys.path.insert(0, str(REPO))


def test_fix_arms_self_test():
    import ml_entry_fix_arms as F
    F._self_test()


def test_lever_arms_writes_the_harness_verdict_json():
    """script_run.derive_record reads exactly <out>/verdict.json; lever-arms used to write only verdict_<arm>.json, which landed a
    measured run as producer_failed (RQ-20261124-e1a7-02 run 45455675005)."""
    src = (REPO / "scripts/research/ml_decision_entry.py").read_text()
    body = src[src.index("def lever_arms_cmd"):src.index("def _self_test_lever_arms")]
    assert '(out / "verdict.json").write_text' in body


def test_fix_arms_writes_the_harness_verdict_json():
    src = (REPO / "scripts/research/ml_entry_fix_arms.py").read_text()
    assert '(out / "verdict.json").write_text' in src


def test_run_arm_never_rebinds_its_per_run_inputs_inside_the_fold_loop():
    """f1a0-14 (run 45532031095) died at fold 2: `alt, alt2 = alt` inside the fold loop turned the per-run (fixed, vol) pair into a DataFrame on
    fold 1, so fold 2's unpack raised. No assignment inside run_arm's loops may target `alt` or `tab`."""
    import ast
    src = (Path(__file__).resolve().parents[1] / "scripts/research/ml_entry_fix_arms.py").read_text()
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "run_arm")
    bad = []
    for loop in (n for n in ast.walk(fn) if isinstance(n, (ast.For, ast.While))):
        for n in ast.walk(loop):
            if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                for tgt in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                    bad += [n.lineno for nm in ast.walk(tgt) if isinstance(nm, ast.Name) and nm.id in ("alt", "tab")]
    assert bad == [], f"run_arm rebinds alt/tab inside a fold loop at lines {bad}"


def test_clf_target_breakeven_and_edge_scores():
    """clf_target: p* = mean|loss| / (mean win + mean|loss|) from TRAINING labels only, the score is P(net>0) - p*, and a side whose
    signal is pure noise scores near -p* + base rate (so the policy rarely trades it)."""
    import ml_decision_entry as M
    import ml_entry_fix_arms as F
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(0)
    n = 4000
    X = pd.DataFrame(rng.normal(size=(n, len(M.FEATURES))), columns=M.FEATURES)
    sig = X[M.FEATURES[0]].to_numpy()
    long_ = np.where(sig + rng.normal(0, 0.5, n) > 0, 1.5, -1.0)          # long label learnable from feature 0
    short_ = np.where(rng.random(n) < 0.3, 1.5, -1.0)                       # short label pure noise, 30% win
    df = X.assign(net_long=long_, net_short=short_)
    tr, te = df.iloc[:3000], df.iloc[3000:]
    cl, cs, info = F.clf_predict(tr, te, n_jobs=1)
    assert abs(info["long"]["p_star"] - 1.0 / 2.5) < 1e-6 and abs(info["short"]["p_star"] - 1.0 / 2.5) < 1e-6
    assert cl.shape == cs.shape == (len(te),)
    hi = te[M.FEATURES[0]].to_numpy() > 0.5
    assert cl[hi].mean() > 0.2 and cl[~hi].mean() < cl[hi].mean()       # the learnable side clears p* where the feature says so
    assert info["short"]["test_share_above_p_star"] < 0.2                  # the noise side (30% win < p* 40%) rarely clears
    assert "clf_target" in F.ARMS



def test_h8_retrain_relabels_on_the_registered_bracket_with_an_8h_time_stop(tmp_path):
    """h8_retrain (the registered fail_action of f1a0-31/33): the SAME 2/3 ATR bracket with an 8-bar label/time-stop horizon. No 8 h label
    holds longer than 8 bars, while the registered 24-bar labels on the same rows do."""
    import ml_decision_entry as M
    import ml_entry_fix_arms as F
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(1)
    n = 24 * 60
    ts = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n)))
    o = np.r_[c[0], c[:-1]]
    pd.DataFrame({"ts": ts, "open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999, "close": c,
                  "volume": 1.0}).to_pickle(tmp_path / "BTCUSDT.pkl")
    dec = ts[((ts + pd.Timedelta(hours=1)).hour % M.DECISION_EVERY_H == 0)][20:-30]
    tab = pd.DataFrame({"symbol": "BTCUSDT", "ts": dec})
    lab8 = F.alt_labels(tmp_path, ["BTCUSDT"], tab, M.SL_ATR, M.TP_ATR, horizon=F.H8)
    lab24 = F.alt_labels(tmp_path, ["BTCUSDT"], tab, M.SL_ATR, M.TP_ATR, horizon=None)
    assert F.H8 == 8 and "h8_retrain" in F.ARMS
    assert lab8["net_long"].notna().all() and len(lab8) == len(tab)
    assert lab8[["bars_long", "bars_short"]].max().max() <= 8
    assert lab24[["bars_long", "bars_short"]].max().max() > 8


def test_score_band_cap_threshold_and_control_remove_the_same_count():
    """CAP arms (lever `score_band_cap`): the cap is fitted on TRAIN predictions only, abstains above it, and the random control
    removes exactly as many above-tau rows, so the arm is graded against blind removal of the same size."""
    import numpy as np
    import ml_decision_entry as M
    rng = np.random.default_rng(0)
    train_best = rng.normal(0.15, 0.1, 5000)
    cap = M.cap_threshold(train_best, 0.10, 0.90)
    above = train_best[train_best > 0.10]
    assert abs(cap - np.quantile(above, 0.90)) < 1e-12
    assert M.cap_threshold(np.full(10, 0.5), 0.10, 0.9) is None            # < 50 above tau -> no cap, arm == base
    pl, ps = rng.normal(0.12, 0.1, 2000), rng.normal(0.12, 0.1, 2000)
    cl, cs = M.capped(pl, ps, cap)
    removed = np.isinf(cl) & np.isinf(cs)
    assert removed.sum() == int((np.maximum(pl, ps) > cap).sum()) and removed.sum() > 0
    assert not np.isinf(cl[~removed]).any()                                 # every other row untouched
    rl, rs = M.random_capped(pl, ps, 0.10, cap, np.random.default_rng(1))
    r_removed = np.isinf(rl) & np.isinf(rs)
    assert r_removed.sum() == removed.sum()                                 # same count
    assert (np.maximum(pl, ps)[r_removed] > 0.10).all()                     # drawn only from above-tau rows
    assert M.capped(pl, ps, None)[0] is pl and M.random_capped(pl, ps, 0.1, None, np.random.default_rng(1))[0] is pl


def test_cap_arms_are_on_the_cli_and_paired_with_their_random_control():
    src = (REPO / "scripts/research/ml_decision_entry.py").read_text()
    assert "*ARM_SPECS, *CAP_ARMS" in src
    assert 'pairs[arm] = {"vs_base": "base", "vs_random": f"random_{arm}"}' in src


def test_cap_arms_count_toward_the_sidak_family_bar():
    """Three cap arms in one unit must be graded at the k=3 family bar (t >= 2.3909), not the single-arm 2.0."""
    src = (REPO / "scripts/research/ml_decision_entry.py").read_text()
    assert "k_new = sum(1 for x in arms if x in ARM_SPECS or x in CAP_ARMS" in src


def test_calibration_maps_fit_on_the_slice_and_the_control_keeps_the_values():
    """CAL arms (lever `calibration`): iso is monotone, bin10 returns per-decile means (may be non-monotone), and the control
    bin10_perm uses the SAME decile means permuted (the remap's size without its information)."""
    import numpy as np
    import ml_decision_entry as M
    rng = np.random.default_rng(0)
    pred = rng.normal(0, 1, 4000)
    real = np.where(pred > 1.3, -1.0, pred)                    # a losing top band: what the declared hypothesis describes
    iso = M.calib_map(pred, real, "iso")
    xs = np.linspace(-3, 3, 50)
    assert (np.diff(iso(xs)) >= -1e-12).all()                  # monotone non-decreasing
    b10 = M.calib_map(pred, real, "bin10")
    assert b10(np.array([3.0]))[0] < b10(np.array([1.0]))[0]   # non-monotone: the top decile maps below the one under it
    perm = M.calib_map(pred, real, "bin10_perm", np.random.default_rng(3))
    grid = np.quantile(pred, np.linspace(0.05, 0.95, 10))
    assert sorted(np.round(b10(grid), 10)) == sorted(np.round(perm(grid), 10))   # same values, different order


def test_cal_arms_on_cli_paired_and_counted_in_the_family_bar():
    src = (REPO / "scripts/research/ml_decision_entry.py").read_text()
    assert "*CAP_ARMS, *CAL_ARMS]" in src
    assert 'pairs["cal_bin10"] = {"vs_base": "base", "vs_random": "random_cal_bin10"}' in src
    assert "or x in CAL_ARMS)" in src


def test_exit_head_threshold_arms_change_only_tau():
    """THRESHOLD arms (lever `threshold` on ml-exit-head-donchian-1h): champion target and features, tau replaced."""
    import exit_head_label_bakeoff as L
    assert L.arm_shape("holding_pays") == L.SHAPE
    for arm, tau in L.THRESHOLD_ARMS.items():
        s = L.arm_shape(arm)
        assert s["tau"] == tau and {k: v for k, v in s.items() if k != "tau"} == {k: v for k, v in L.SHAPE.items() if k != "tau"}
        rows = [{"holding_pays": 1}, {"holding_pays": 0}]
        assert L.with_target(rows, arm) is rows                     # the champion's target, unchanged


def test_weekly_series_matrix():
    """--emit-series: per-config per-ISO-week net R sums; control draws excluded; empty week zero-filled."""
    import pandas as pd

    import ml_entry_fix_arms as A
    cat = {
        "base": pd.DataFrame({"ts": pd.to_datetime(["2025-01-06", "2025-01-07", "2025-01-20"], utc=True), "net_r": [1.0, -0.5, 2.0]}),
        "arm": pd.DataFrame({"ts": pd.to_datetime(["2025-01-06"], utc=True), "net_r": [0.25]}),
        "control": pd.DataFrame({"ts": pd.to_datetime(["2025-01-06"], utc=True), "net_r": [9.0]}),
    }
    s = A.weekly_series(cat)
    assert s["configs"] == ["arm", "base"]
    assert s["weeks"] == ["2025-W02", "2025-W04"]
    assert s["matrix"]["base"] == [0.5, 2.0]
    assert s["matrix"]["arm"] == [0.25, 0.0]
    assert s["n_trades"] == {"arm": 1, "base": 3}


def _meta_frames(n=4000, seed=7):
    import numpy as np
    import pandas as pd

    import ml_decision_entry as M
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({f: rng.normal(size=n) for f in M.FEATURES})
    df["ts"] = pd.date_range("2022-01-01", periods=n, freq="h", tz="UTC")
    # planted: the rule side's net R is positive iff the first feature is high (a learnable take/skip signal)
    edge = np.where(df[M.FEATURES[0]] > 0, 0.5, -0.5) + rng.normal(scale=0.5, size=n)
    df["net_long"], df["net_short"] = edge, edge
    return df.iloc[: n // 2].reset_index(drop=True), df.iloc[n // 2:].reset_index(drop=True)


def test_meta_take_proba_learns_a_planted_take_signal_linear_and_gbdt():
    """ML-ENTRY-REDESIGN R1: the model decides take/skip on the RULE side; a planted signal must be found by both families."""
    import ml_decision_entry as M
    import ml_entry_fix_arms as A
    tr, te = _meta_frames()
    want = te[M.FEATURES[0]].to_numpy() > 0
    for linear in (True, False):
        p = A.meta_take_proba(tr, te, linear=linear)
        assert p.shape == (len(te),) and ((p > A.META_P) == want).mean() > 0.8, linear
    assert {"meta_rule_linear", "meta_rule_gbdt", "meta_rule_linear_base"} <= set(A.ARMS)
    assert "meta_rule_linear_base" in A.META_ARMS
    prev = A.meta_train_prevalence(tr)
    assert 0.0 < prev < 1.0
    # a base rate below 0.5 puts the R1b threshold under the fixed 0.5: the take set can only grow, never shrink
    assert (prev < A.META_P) == bool(prev < 0.5)
    assert A.META_RULE["min_delta_r"] == 0.010 and A.META_RULE["min_t"] == 2.24


def test_xs_book_is_market_neutral_and_ridge_finds_a_planted_cross_sectional_signal():
    """ML-ENTRY-REDESIGN R2: daily long top-k / short bottom-k; a planted relative signal must lift the book over random."""
    import numpy as np
    import pandas as pd

    import ml_decision_entry as M
    import ml_entry_fix_arms as A
    rng = np.random.default_rng(3)
    days, syms = 120, [f"S{i}" for i in range(30)]
    rows = []
    for d in range(days):
        ts = pd.Timestamp("2023-01-01", tz="UTC") + pd.Timedelta(days=d, hours=A.XS_HOUR)   # decision rows carry the bar OPEN time
        mkt = rng.normal(scale=1.0)                                    # common market move: cancels in a neutral book
        for s in syms:
            f = {c: rng.normal() for c in M.FEATURES}
            rel = 0.4 * f[M.FEATURES[0]] + rng.normal(scale=0.5)       # planted relative edge on feature 0
            rows.append({**f, "ts": ts, "symbol": s, "net_long": mkt + rel, "net_short": -mkt - rel,
                         "gross_long": mkt + rel, "gross_short": -mkt - rel, "cost_long": 0.0, "cost_short": 0.0})
    df = pd.DataFrame(rows)
    tr, te = df[df.ts < df.ts.min() + pd.Timedelta(days=60)], df[df.ts >= df.ts.min() + pd.Timedelta(days=60)]
    book = A.xs_book(te, A.xs_scores(tr, te, ridge=True))
    per_bar = book.groupby("ts").size()
    assert (per_bar == 2 * A.XS_K).all() and set(book.side) == {"long", "short"}
    rnd = A.xs_book(te, rng.random(len(te)))
    assert book.net_r.sum() > rnd.net_r.sum() + 5.0                    # the model book beats a random book
    assert {"xs_rank_ridge", "xs_rank_gbdt"} <= set(A.ARMS)


def test_long_trend_gate_arm_is_registered():
    """P2-PR1125-D3 (RQ-20261128-d3e1-01): longs only when the symbol's ret_72 > 0, shorts unchanged; random-mute control."""
    import ml_entry_fix_arms as A
    assert "long_trend_gate" in A.ARMS
    src = (REPO / "scripts/research/ml_entry_fix_arms.py").read_text()
    body = src[src.index('elif arm == "long_trend_gate"'):src.index('elif arm == "regime_heads"')]
    assert "test.ret_72" in body and 'tk["control"]' in body and "seq.run(np.where(mute, -np.inf, pl), ps)" in body


def test_xs_hour_is_an_hour_the_decision_table_can_actually_emit():
    """a1e0-02 regression: decision rows are every DECISION_EVERY_H-th bar CLOSE, `ts` is the bar OPEN, so ts.hour + 1 must be a decision hour.
    XS_HOUR 0 matched nothing and every R2 arm read 0 trades."""
    import ml_decision_entry as M
    import ml_entry_fix_arms as A
    assert (A.XS_HOUR + 1) % M.DECISION_EVERY_H == 0 and A.XS_HOUR == 23


def test_r1c_holdout_verdict_is_the_registered_rule_and_fails_closed():
    """RQ-20261128-a1e0-04: PASS needs n >= 3000, delta >= +0.010, t >= the M13 point bar at N, delta vs control >= +0.010; FAIL needs the
    80% upper bound below +0.010; anything else is INDETERMINATE (an underpowered window never reads as a kill)."""
    import ml_entry_fix_arms as A
    import holdout_lock as HL
    bar = HL.bar_for(33)
    d = lambda n, dl, t, c, se=0.01: {"vs_base": {"n_a": n, "delta": dl, "t": t, "se_week_clustered": se}, "vs_control": {"delta": c}}   # noqa: E731
    assert A.holdout_verdict(d(5000, 0.020, 2.5, 0.02), bar)[0] == "pass"
    assert A.holdout_verdict(d(5000, 0.020, 2.0, 0.02, se=0.04), bar)[0] == "indeterminate"   # t short, upper bound still above +0.010
    assert A.holdout_verdict(d(5000, -0.030, -3.0, -0.02), bar)[0] == "fail"                  # 80% upper bound -0.0172 < +0.010
    assert A.holdout_verdict(d(5000, 0.009, 0.9, 0.02), bar)[0] == "indeterminate"
    assert A.holdout_verdict(d(5000, 0.020, 3.0, 0.005), bar)[0] == "indeterminate"            # does not beat the random take, not excluded
    assert A.holdout_verdict(d(2999, 0.050, 9.0, 0.05), bar)[0] == "indeterminate"            # n floor
    assert A.holdout_verdict(d(5000, None, None, None), bar)[0] == "indeterminate"
    assert A.HOLDOUT_ARM in A.ARMS and A.HOLDOUT_RULE["min_delta_r"] == 0.010 and A.HOLDOUT_END == "2026-11-20"


def test_holdout_meta_refuses_to_claim_on_an_empty_test_window(tmp_path):
    """c7e5-02 follow-up: an empty sealed window must not spend a ledger slot."""
    import holdout_lock as HL
    import ml_entry_fix_arms as A
    import pandas as pd
    tab = pd.DataFrame({"ts": pd.to_datetime(["2020-01-01", "2020-01-02"], utc=True), "symbol": ["A", "A"], "i": [0, 1], "ret_168": [0.1, 0.1],
                        "net_long": [0.0, 0.0], "net_short": [0.0, 0.0]})
    ledger = tmp_path / "ledger.jsonl"
    res = A.run_holdout_meta(tab, "RQ-TEST", "pytest", ledger)
    assert res["verdict"] == "indeterminate" and res["read_state"] == "no_data" and res["n"] == 0
    assert res["holdout_claim"]["claimed"] is False and res["holdout_claim"]["refused"] == "empty_holdout_scope"
    assert not ledger.exists() and HL.empty_scope_refusal(1, "x") is None and HL.empty_scope_refusal(0, "x")["claimed"] is False


def test_w4_side_tau_arms_are_registered_and_use_the_long_only_tau():
    """W4 (programme node P2-PR1202-mlentry-W4): a long needs predicted net R > k x TAU (k 1.5 / 2.0), shorts keep TAU; random-mute control."""
    import ml_entry_fix_arms as A
    assert {"side_tau_1p5", "side_tau_2"} <= set(A.ARMS) and A.SIDE_TAU_ARMS == {"side_tau_1p5": 1.5, "side_tau_2": 2.0}
    src = (REPO / "scripts/research/ml_entry_fix_arms.py").read_text()
    body = src[src.index("elif arm in SIDE_TAU_ARMS"):src.index('elif arm == "regime_heads"')]
    assert "SIDE_TAU_ARMS[arm] * TAU" in body and 'tk["control"]' in body and "seq.run(np.where(mute, -np.inf, pl), ps)" in body


def test_w_verdict_is_the_registered_w4_rule():
    """PASS iff n>=3000 AND delta>=+0.02 AND t>=2.24 AND folds>=6 AND years>=3; FAIL iff delta+2se < +0.0068; else INDETERMINATE."""
    import ml_entry_fix_arms as A
    d = lambda n, dl, t, se: {"vs_base": {"n_a": n, "delta": dl, "t": t, "se_week_clustered": se}}   # noqa: E731
    assert A.w_verdict(d(5000, 0.025, 2.5, 0.01), 6, 3)[0] == "pass"
    assert A.w_verdict(d(5000, 0.025, 2.2, 0.0115), 6, 3)[0] == "indeterminate"        # t below the Bonferroni 2.24 bar
    assert A.w_verdict(d(5000, 0.025, 2.5, 0.01), 5, 3)[0] == "indeterminate"          # folds
    assert A.w_verdict(d(5000, 0.025, 2.5, 0.01), 6, 2)[0] == "indeterminate"          # years
    assert A.w_verdict(d(5000, -0.010, -1.0, 0.004), 1, 1)[0] == "fail"                # -0.010 + 0.008 < +0.0068
    assert A.w_verdict(d(5000, 0.010, 1.0, 0.010), 6, 3)[0] == "indeterminate"         # 0.010 + 0.020 >= 0.0068
    assert A.w_verdict(d(2999, 0.050, 9.0, 0.005), 8, 4)[0] == "indeterminate"         # n floor


def test_w2_combo_w49_is_two_components_on_the_xwide_h48_label_set():
    """W2 (EDITED by PROGRAMME-REVIEW-20261202): rsw regime-weighted scores + the ret_72 long mute on ONE xwide H48 label set; lim_paired dropped."""
    import ml_entry_fix_arms as A
    assert "combo_w49" in A.ARMS and A.W2_RULE["min_delta_r"] == 0.03 and A.W2_RULE["min_t"] == 2.0 and A.W2_RULE["fail_delta_r"] == 0.0068
    src = (REPO / "scripts/research/ml_entry_fix_arms.py").read_text()
    body = src[src.index('elif arm in COMBO_ARMS'):src.index('elif arm == "rsw_xwide_h48"')]
    assert "regime_weights(" in body and "test.ret_72" in body and "lim_" not in body and 'tk["gate_only"]' in body and 'tk["rsw_only"]' in body
    assert 'tk["arm"] = seq_alt.run(gate(wl), ws)' in body and "SEED + fi" in body
    # built on the same labels as rsw_xwide_h48: regime columns, SL4/TP6, horizon H48
    assert src.count('COMBO_ARMS') >= 6 and A.COMBO_ARMS == ("combo_w49", "combo_w49_btc")


def test_w2b_combo_btc_gates_on_btc_ret168_with_sidak_bar():
    """W2B (ML-PRIMARY 2026-12-03): the W2 combo with the long mute keyed on BTC ret_168 (W3 market gate); same bar as W2 but t >= 2.24."""
    import ml_entry_fix_arms as A
    assert "combo_w49_btc" in A.ARMS and A.W2B_RULE["min_t"] == 2.24 and A.W2B_RULE["min_delta_r"] == 0.03
    assert A.W2B_RULE["id"] != A.W2_RULE["id"] and A.W2B_RULE["fail_delta_r"] == A.W2_RULE["fail_delta_r"]
    src = (REPO / "scripts/research/ml_entry_fix_arms.py").read_text()
    assert 'test.btc_ret168 if arm == "combo_w49_btc" else test.ret_72' in src
    assert 'rule = W2B_RULE if arm == "combo_w49_btc" else W2_RULE' in src
    d = {"vs_base": {"n_a": 5000, "delta": 0.031, "t": 2.1, "se_week_clustered": 0.015}}
    assert A.w_verdict(d, 7, 3, A.W2_RULE)[0] == "pass" and A.w_verdict(d, 7, 3, A.W2B_RULE)[0] == "indeterminate"


def test_w_verdict_w2_rule_thresholds():
    import ml_entry_fix_arms as A
    d = lambda n, dl, t, se: {"vs_base": {"n_a": n, "delta": dl, "t": t, "se_week_clustered": se}}   # noqa: E731
    assert A.w_verdict(d(5000, 0.035, 2.1, 0.015), 6, 3, A.W2_RULE)[0] == "pass"
    assert A.w_verdict(d(5000, 0.025, 2.5, 0.01), 8, 4, A.W2_RULE)[0] == "indeterminate"      # delta below +0.03
    assert A.w_verdict(d(5000, 0.035, 1.9, 0.018), 8, 4, A.W2_RULE)[0] == "indeterminate"     # t below 2.0
    assert A.w_verdict(d(5000, -0.02, -2.0, 0.005), 2, 1, A.W2_RULE)[0] == "fail"


def test_base_regime_cells_rule_constants_and_verdict():
    import numpy as np  # noqa: F401
    import pandas as pd  # noqa: F401
    """Regime-cell DEV read (registered 2026-12-03 before any run): bar set against what is material on dev (+0.05 R), not the live gap."""
    import ml_entry_fix_arms as A
    r = A.REGIME_DEV_RULE
    assert r["id"] == "RULE-RQ20261203-DEV-REGIME-CELLS-V1" and r["min_cell_n"] == 3000 and r["pass_gap_r"] == 0.05 and r["fail_gap_r"] == 0.02
    C = lambda n, m, se: {"n": n, "mean": m, "se_wk": se}   # noqa: E731
    assert A.regime_dev_verdict(C(5000, -0.08, 0.02), C(6000, 0.0, 0.02), 7, 4)[0] == "pass"
    assert A.regime_dev_verdict(C(5000, -0.08, 0.02), C(6000, 0.0, 0.02), 5, 4)[0] == "indeterminate"      # folds
    assert A.regime_dev_verdict(C(5000, -0.08, 0.02), C(6000, 0.0, 0.02), 7, 2)[0] == "indeterminate"      # years
    assert A.regime_dev_verdict(C(5000, -0.001, 0.002), C(6000, 0.0, 0.002), 4, 2)[0] == "fail"       # gap 0.001 + 2*0.0028 < 0.02: cannot be material
    assert A.regime_dev_verdict(C(5000, 0.01, 0.02), C(6000, 0.2, 0.02), 8, 4)[0] == "fail"                # bear long >= 0
    assert A.regime_dev_verdict(C(2999, -0.2, 0.02), C(6000, 0.2, 0.02), 8, 4)[0] == "indeterminate"      # n floor


def test_base_regime_cells_end_to_end_on_a_synthetic_dev_table(monkeypatch):
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    n = 600
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    bear = (np.arange(n) % 2 == 0)
    tab = pd.DataFrame({"symbol": "AAAUSDT", "ts": ts, "i": np.arange(n),
                        "btc_ret720": np.where(bear, -1.0, 1.0), "btc_dist_sma1200": np.where(bear, -1.0, 1.0),
                        "bars_long": 0, "bars_short": 0, "net_long": np.where(bear, -0.5, 0.5), "net_short": 0.1,
                        "gross_long": np.where(bear, -0.4, 0.6), "gross_short": 0.2, "cost_long": 0.1, "cost_short": 0.1,
                        "reason_long": 0, "reason_short": 0})
    monkeypatch.setattr(A.M, "DEV_FOLDS", ["2024-01-01", "2024-01-13"])
    monkeypatch.setattr(A.M, "HOLDOUT_START", "2024-01-26")
    monkeypatch.setattr(A.M, "HORIZON_H", 1)
    monkeypatch.setattr(A.M, "purge_train", lambda dev, a: dev[dev.ts < a])
    monkeypatch.setattr(A.M, "fit_predict", lambda train, test, feats, nj: (np.full(len(test), 0.5), np.full(len(test), 0.3)))
    res = A.run_arm(tab, "base_regime_cells")
    assert res["arm"] == "base_regime_cells" and "verdict" in res and res["rows_without_regime_state"] == 0
    lc = res["cells"]["long"]
    assert lc["bear"]["n"] > 0 and lc["nonbear"]["n"] > 0 and lc["nonbear"]["mean"] > lc["bear"]["mean"]
    assert res["rule"]["id"] == "RULE-RQ20261203-DEV-REGIME-CELLS-V1"
    assert set(res["mix_all"]) == {"bear", "nonbear"} and res["mix_all"]["bear"]["long_share"] is not None and "AAAUSDT" in res["mix_by_symbol"]
    assert sorted(res["fold_gap"]) == ["0", "1"], res["fold_gap"]          # rows must map to their own folds (b8d1-01 mapped all to fold 0)


def test_window_distribution_counts_windows_and_shares_exactly():
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    ts = pd.date_range("2024-01-01", periods=360, freq="8h", tz="UTC")           # 3 decisions/day for 120 days, one symbol, all bear
    r = np.where(np.arange(360) < 180, -1.0, 1.0)                                 # first half -1, second half +1
    b = pd.DataFrame({"ts": ts, "symbol": "BTCUSDT", "cell": "bear", "side": "long", "net_r": r})
    wd = A.window_distribution(b)
    assert wd["n_decisions"] == 360 and wd["windows_all"] > 5
    assert wd["share_all_le_m070"] is not None and 0 < wd["share_all_le_m070"] < 1     # early windows read -1, late +1
    assert wd["min_all"] == -1.0 and wd["quantiles_all"]["0.5"] is not None
    other = b.assign(symbol="DOGEUSDT")                                           # not a live symbol -> excluded
    assert A.window_distribution(other)["windows"] == 0


def test_base_window_dist_end_to_end_is_descriptive(monkeypatch):
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    n = 600
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    tab = pd.DataFrame({"symbol": "BTCUSDT", "ts": ts, "i": np.arange(n), "btc_ret720": -1.0, "btc_dist_sma1200": -1.0,
                        "bars_long": 0, "bars_short": 0, "net_long": -0.5, "net_short": 0.1, "gross_long": -0.4, "gross_short": 0.2,
                        "cost_long": 0.1, "cost_short": 0.1, "reason_long": 0, "reason_short": 0})
    monkeypatch.setattr(A.M, "DEV_FOLDS", ["2024-01-01", "2024-01-13"])
    monkeypatch.setattr(A.M, "HOLDOUT_START", "2024-01-26")
    monkeypatch.setattr(A.M, "HORIZON_H", 1)
    monkeypatch.setattr(A.M, "purge_train", lambda dev, a: dev[dev.ts < a])
    monkeypatch.setattr(A.M, "fit_predict", lambda train, test, feats, nj: (np.full(len(test), 0.5), np.full(len(test), 0.3)))
    res = A.run_arm(tab, "base_window_dist")
    assert res["verdict"] == "indeterminate" and "DESCRIPTIVE" in res["why"] and res["window_dist"]["n_decisions"] > 0


def test_seq_run_carries_the_other_sides_score_for_the_margin():
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    n = 4
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    tab = pd.DataFrame({"symbol": "X", "ts": ts, "i": np.arange(n), "bars_long": 0, "bars_short": 0, "net_long": 1.0, "net_short": -1.0,
                        "gross_long": 1.0, "gross_short": -1.0, "cost_long": 0.0, "cost_short": 0.0, "reason_long": 0, "reason_short": 0})
    tk = A.Seq(tab).run(np.array([0.5, 0.2, 0.9, 0.0]), np.array([0.3, 0.6, 0.1, 0.0]))
    assert list(tk.side) == ["long", "short", "long"] and list(np.round(tk.pred - tk.pred_other, 6)) == [0.2, 0.4, 0.8]


def test_margin_distribution_terciles_and_side_means():
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    n = 300
    rng = np.random.default_rng(0)
    margin = rng.uniform(0, 1, n)
    side = np.where(np.arange(n) % 2 == 0, "long", "short")
    b = pd.DataFrame({"ts": pd.date_range("2024-01-01", periods=n, freq="6h", tz="UTC"), "symbol": "BTCUSDT", "cell": "bear", "side": side,
                      "pred": 0.5 + margin, "pred_other": 0.5, "net_r": np.where(side == "long", margin - 0.5, 0.1)})
    b["wk"] = pd.to_datetime(b.ts, utc=True).dt.strftime("%G-W%V")
    md = A.margin_distribution(b)
    lo, hi = md["pooled_all"]["0"], md["pooled_all"]["2"]
    assert lo["n"] + md["pooled_all"]["1"]["n"] + hi["n"] == n and lo["long_mean_net_r"] < hi["long_mean_net_r"]    # small-margin longs lose more
    assert abs(lo["short_mean_net_r"] - 0.1) < 1e-9 and len(md["margin_edges_terciles"]) == 2 and md["live5_bear"]["0"]["n"] == lo["n"]


def test_base_margin_end_to_end_is_descriptive(monkeypatch):
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    n = 600
    ts = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    tab = pd.DataFrame({"symbol": "BTCUSDT", "ts": ts, "i": np.arange(n), "btc_ret720": -1.0, "btc_dist_sma1200": -1.0,
                        "bars_long": 0, "bars_short": 0, "net_long": -0.5, "net_short": 0.1, "gross_long": -0.4, "gross_short": 0.2,
                        "cost_long": 0.1, "cost_short": 0.1, "reason_long": 0, "reason_short": 0})
    monkeypatch.setattr(A.M, "DEV_FOLDS", ["2024-01-01", "2024-01-13"])
    monkeypatch.setattr(A.M, "HOLDOUT_START", "2024-01-26")
    monkeypatch.setattr(A.M, "HORIZON_H", 1)
    monkeypatch.setattr(A.M, "purge_train", lambda dev, a: dev[dev.ts < a])
    rng = np.random.default_rng(1)
    monkeypatch.setattr(A.M, "fit_predict", lambda train, test, feats, nj: (rng.uniform(0.0, 1.0, len(test)), rng.uniform(0.0, 1.0, len(test))))
    res = A.run_arm(tab, "base_margin")
    assert res["verdict"] == "indeterminate" and "DESCRIPTIVE" in res["why"]
    md = res["margin_dist"]
    assert md["pooled_all"]["0"]["n"] > 0 and md["live5_bear"]["2"]["n"] > 0 and md["margin_quantiles"]["0.5"] is not None


def test_redesign_rules_are_the_registered_ones():
    import ml_entry_fix_arms as A
    r, c = A.EV_LCB_RULE, A.COST_SYM_RULE
    assert r["id"] == "RULE-RQ20261203-REDESIGN-U1-EV-LCB" and r["min_delta_r"] == 0.010 and r["min_t"] == 2.24 and r["min_vs_control_r"] == 0.010
    assert r["calib_spearman_min"] == 0.6 and A.LCB_Z == 1.645 and A.K_SEEDS == 5 and A.EV_TAU == 0.0
    assert c["id"] == "RULE-RQ20261203-REDESIGN-U2-COST-SYM" and c["min_t"] == 2.24 and c["min_delta_r"] == 0.010
    assert "ev_lcb" in A.ARMS and "cost_sym" in A.ARMS


def test_calibration_clause_and_lcb_verdict():
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    rng = np.random.default_rng(3)
    pred = rng.uniform(0, 1, 2000)
    good = pd.DataFrame({"pred": pred, "net_r": pred - 0.3 + rng.normal(0, 0.05, 2000)})      # realised rises with the score
    flat = pd.DataFrame({"pred": pred, "net_r": rng.normal(-0.02, 0.05, 2000)})                # no relation; top decile negative
    assert A.calibration_clause(good)["ok"] and not A.calibration_clause(flat)["ok"]
    d = {"vs_base": {"n_a": 5000, "delta": 0.02, "t": 2.5, "se_week_clustered": 0.008}, "vs_control": {"delta": 0.015}}
    assert A.lcb_verdict(d, 7, 3, {"ok": True, "spearman": 0.9, "top_decile_mean_net_r": 0.1})[0] == "pass"
    assert A.lcb_verdict(d, 7, 3, {"ok": False})[0] == "indeterminate"                       # calibration clause gates the PASS
    assert A.lcb_verdict({**d, "vs_control": {"delta": 0.001}}, 7, 3, {"ok": True, "spearman": 0.9, "top_decile_mean_net_r": 0.1})[0] == "indeterminate"
    assert A.lcb_verdict({"vs_base": {"n_a": 5000, "delta": -0.02, "t": -3, "se_week_clustered": 0.005}, "vs_control": {"delta": 0}}, 1, 0, {"ok": False})[0] == "fail"
    assert A.lcb_verdict({"vs_base": {"n_a": 100, "delta": 0.5, "t": 9, "se_week_clustered": 0.01}, "vs_control": {"delta": 0.5}}, 8, 4, {"ok": True})[0] == "indeterminate"


def _redesign_table(n=900):
    import numpy as np
    import pandas as pd
    import ml_entry_fix_arms as A
    rng = np.random.default_rng(5)
    t = pd.DataFrame({"symbol": "BTCUSDT", "ts": pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC"), "i": np.arange(n),
                      "bars_long": 0, "bars_short": 0, "net_long": rng.normal(0.0, 1.0, n), "net_short": rng.normal(0.0, 1.0, n),
                      "gross_long": 0.0, "gross_short": 0.0, "cost_long": 0.1, "cost_short": 0.1, "reason_long": 0, "reason_short": 0})
    for c in A.M.FEATURES:
        t[c] = rng.normal(0, 1, n)
    return t


def test_ev_lcb_end_to_end_on_a_synthetic_dev_table(monkeypatch):
    import numpy as np
    import ml_entry_fix_arms as A
    tab = _redesign_table()
    monkeypatch.setattr(A.M, "DEV_FOLDS", ["2024-01-02", "2024-01-14"])
    monkeypatch.setattr(A.M, "HOLDOUT_START", "2024-02-02")
    monkeypatch.setattr(A.M, "HORIZON_H", 1)
    monkeypatch.setattr(A.M, "purge_train", lambda dev, a: dev[dev.ts < a])
    rng = np.random.default_rng(1)
    monkeypatch.setattr(A.M, "fit_predict", lambda tr, te, f, nj: (rng.uniform(-0.2, 0.6, len(te)), rng.uniform(-0.2, 0.6, len(te))))
    monkeypatch.setattr(A, "CALIB_BLOCKS", 2)
    monkeypatch.setattr(A, "DRAWS", 3)
    monkeypatch.setattr(A, "fit_seed_ensemble", lambda tr, te, pl, ps, nj=None, k=5: (pl, np.full(len(pl), 0.02), ps, np.full(len(ps), 0.02)))
    res = A.run_arm(tab, "ev_lcb")
    assert res["rule"]["id"] == "RULE-RQ20261203-REDESIGN-U1-EV-LCB" and "calibration_clause" in res["diffs"]
    assert {"calib_k0", "ens_mean"} <= set(res["pooled"]) and res["folds"][0]["lcb"]["long"]["oof_n"] > 0
    assert 0.0 <= res["folds"][0]["lcb"]["short"]["share_test_lcb_pos"] <= res["folds"][0]["lcb"]["short"]["share_test_calibrated_ev_pos"] <= 1.0


def test_cost_sym_trains_the_base_on_flat_labels_and_the_arm_on_per_symbol_labels(monkeypatch):
    import numpy as np
    import ml_entry_fix_arms as A
    tab = _redesign_table()
    tab["netf_long"], tab["netf_short"] = tab["net_long"] + 0.5, tab["net_short"] + 0.5      # flat labels differ from the per-symbol net_*
    monkeypatch.setattr(A.M, "DEV_FOLDS", ["2024-01-02", "2024-01-14"])
    monkeypatch.setattr(A.M, "HOLDOUT_START", "2024-02-02")
    monkeypatch.setattr(A.M, "HORIZON_H", 1)
    monkeypatch.setattr(A.M, "purge_train", lambda dev, a: dev[dev.ts < a])
    seen = []

    def stub(tr, te, f, nj):
        seen.append(float(tr.net_long.mean()) - float(tr.netf_long.mean()))      # -0.5 iff trained on the per-symbol net, 0.0 iff on the flat labels
        return np.full(len(te), 0.5), np.full(len(te), 0.3)
    monkeypatch.setattr(A.M, "fit_predict", stub)
    res = A.run_arm(tab, "cost_sym")
    assert seen[0::2] == [0.0] * (len(seen) // 2) and all(abs(v + 0.5) < 1e-9 for v in seen[1::2])      # base call first (flat), arm call second (per-symbol)
    assert res["rule"]["id"] == "RULE-RQ20261203-REDESIGN-U2-COST-SYM" and res["n"] > 0
