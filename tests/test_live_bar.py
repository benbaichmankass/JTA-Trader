"""The live bar (operator 2026-11-17): >= 20 confirmed-R trades, sum R > 0, one-sided 80% LCB > 0."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import live_bar as lb  # noqa: E402


def test_verdicts():
    assert lb.verdict([])["verdict"] == "no_data"
    assert lb.verdict([1.0] * 19)["verdict"] == "n_short"
    v = lb.verdict([1.0, -0.5] * 10 + [0.5])          # 21 trades, mean > 0, tight
    assert v["verdict"] == "pass" and v["n"] == 21 and v["lcb80"] > 0
    noisy = lb.verdict([3.0, -2.8] * 10)              # sum > 0 but the 80% bound is below zero
    assert noisy["sum_r"] > 0 and noisy["lcb80"] < 0 and noisy["verdict"] == "fail"
    assert lb.verdict([-1.0, 0.5] * 10)["verdict"] == "fail"


def test_only_confirmed_initial_counts_and_pools_by_leg():
    meta = {"risk_per_unit": 1.0}
    def t(i, pnl, cls, stop=99.0, pkg="p"):
        return {"id": i, "status": "closed", "pnl": pnl, "entry_price": 100.0, "stop_loss": stop, "take_profit_1": 103.0,
                "direction": "long", "qty": 1.0, "symbol": "SPY", "strategy_name": "leg_a", "account_id": cls,
                "account_class": "real_money" if cls == "live" else "paper", "order_package_id": pkg}
    trades = [t(1, 2.0, "live"), t(2, -1.0, "demo", pkg="q"), t(3, 5.0, "demo", pkg="nometa"), {"status": "open", "pnl": None}]
    out = lb.live_bar(trades, {"p": meta, "q": meta})
    leg = out["legs"]["leg_a"]
    # trade 3 has no declared initial risk -> its R basis is not declared_initial -> excluded
    assert leg["n"] == 2 and leg["verdict"] == "n_short"
    assert leg["stop_unmoved_subset"]["n"] == 2
    assert leg["pooled"]["real_money"] == 1 and leg["pooled"]["paper"] == 1
    assert abs(leg["sum_r"] - 1.0) < 1e-9


def test_a_trailed_winner_counts_but_is_not_in_the_stop_unmoved_subset():
    meta = {"risk_per_unit": 1.0}
    win = {"status": "closed", "pnl": 3.0, "entry_price": 100.0, "stop_loss": 101.5, "take_profit_1": 104.0,
           "direction": "long", "qty": 1.0, "symbol": "SPY", "strategy_name": "leg_b", "account_id": "a",
           "account_class": "paper", "order_package_id": "p"}   # stop trailed above entry: classify_r -> not confirmed_initial
    out = lb.live_bar([win], {"p": meta})["legs"]["leg_b"]
    assert out["n"] == 1 and abs(out["sum_r"] - 3.0) < 1e-9
    assert out["stop_unmoved_subset"]["n"] == 0


def test_write_latest_stamps_generated_at_and_writes_atomically(tmp_path):
    """LIVE-BAR-LADDER-FEED: the daily feed file carries generated_at (its freshness) and schema."""
    import json
    from datetime import datetime, timezone
    out = {"rule": {"min_n": 20}, "population": {"confirmed_r_trades": 0}, "legs": {}}
    p = lb.write_latest(out, tmp_path / "live_bar" / "latest.json",
                        now=datetime(2026, 11, 19, 5, 47, tzinfo=timezone.utc))
    doc = json.loads(p.read_text())
    assert doc["generated_at"] == "2026-11-19T05:47:00+00:00" and doc["schema"] == 1 and doc["legs"] == {}
    assert not list((tmp_path / "live_bar").glob("*.tmp"))
    assert out.get("generated_at") is None  # the caller's dict is not mutated


def test_cli_write_uses_saved_inputs(tmp_path):
    import json
    trades = tmp_path / "t.json"
    pk = tmp_path / "p.json"
    trades.write_text("[]")
    pk.write_text("[]")
    dest = tmp_path / "latest.json"
    assert lb.main(["--trades", str(trades), "--packages", str(pk), "--json", "--write", str(dest)]) == 0
    doc = json.loads(dest.read_text())
    assert doc["population"]["trades_read"] == 0 and "generated_at" in doc


def test_operator_excluded_trade_is_out_of_the_read_but_listed():
    """Operator 2026-11-25 (W48 Q3): trade 4773 is excluded from every promotion/demotion read and stays visible, labelled."""
    meta = {"risk_per_unit": 1.0}
    def t(i, pnl):
        return {"id": i, "status": "closed", "pnl": pnl, "entry_price": 100.0, "stop_loss": 99.0, "take_profit_1": 103.0,
                "direction": "long", "qty": 1.0, "symbol": "MGC", "strategy_name": "leg_x", "account_id": "ib_paper",
                "account_class": "paper", "order_package_id": "p"}
    out = lb.live_bar([t(1, 2.0), t(4773, 250000.0)], {"p": meta})
    assert out["legs"]["leg_x"]["n"] == 1 and out["legs"]["leg_x"]["sum_r"] < 5.0   # 4773 does not count (its R would be ~25000)
    ex = out["excluded_from_promotion_read"]
    assert [e["trade_id"] for e in ex] == [4773] and ex[0]["provenance"] == "ESTIMATED"


def _row(i, pnl, acct, pkg, cls="paper", qty=1.0, sym="SOLUSDT"):
    return {"id": i, "status": "closed", "pnl": pnl, "entry_price": 100.0, "stop_loss": 99.0, "take_profit_1": 103.0,
            "direction": "long", "qty": qty, "symbol": sym, "strategy_name": "leg_d", "account_id": acct,
            "account_class": cls, "order_package_id": pkg}


def test_mirror_and_prop_copies_of_one_package_count_once():
    """LIVE-BAR-KEY-BY-CONFIG: one package placed on bybit_1 + bybit_2 + bybit_portfolio is ONE decision."""
    meta = {"risk_per_unit": 1.0}
    rows = [_row(1, 2.0, "bybit_1", "p1"), _row(2, 1.0, "bybit_2", "p1", cls="real_money"), _row(3, 3.0, "bybit_portfolio", "p1"),
            _row(4, -1.0, "bybit_1", "p2")]
    leg = lb.live_bar(rows, {"p1": meta, "p2": meta})["legs"]["leg_d"]
    assert leg["n"] == 2 and leg["n_rows"] == 4
    assert abs(leg["sum_r"] - (2.0 - 1.0)) < 1e-9          # p1 -> median(2, 1, 3) = 2; p2 -> -1
    assert leg["pooled"]["real_money"] == 1 and leg["pooled"]["paper"] == 1
    assert leg["pooled"]["rows_real_money"] == 1 and leg["pooled"]["rows_paper"] == 3


def test_re_emitted_packages_on_one_signal_bar_count_once():
    """A re-emitted signal writes a NEW package per re-emission (SLV 2026-11-18: 7 packages, one 13:00 bar)."""
    rows = [_row(i, 6.0, "alpaca_portfolio", f"r{i}") for i in range(7)] + [_row(9, -1.0, "alpaca_portfolio", "other")]
    pk = {f"r{i}": {"risk_per_unit": 1.0, "entry_time": "2026-11-18 13:00:00+00:00"} for i in range(7)}
    pk["other"] = {"risk_per_unit": 1.0, "entry_time": "2026-11-19 13:00:00+00:00"}
    leg = lb.live_bar(rows, pk)["legs"]["leg_d"]
    assert leg["n"] == 2 and leg["n_rows"] == 8 and abs(leg["sum_r"] - 5.0) < 1e-9


def test_signal_bar_reads_signal_logic_first_and_unkeyed_rows_never_merge():
    assert lb.signal_bar({"entry_time": "m"}, '{"entry_time": "s"}', "short") == "short@s"
    assert lb.signal_bar({"decision_bar": "d", "direction": "LONG"}) == "long@d"
    assert lb.signal_bar({"decision_bar": "d"}) == "?@d"
    assert lb.signal_bar(None, None, "long") is None
    meta = {"risk_per_unit": 1.0}                       # no signal bar recorded -> key falls back to the package id
    rows = [_row(1, 1.0, "a", "x"), _row(2, 1.0, "a", "y"), _row(3, 1.0, "a", "x")]
    leg = lb.live_bar(rows, {"x": meta, "y": meta})["legs"]["leg_d"]
    assert leg["n"] == 2 and leg["n_rows"] == 3


def test_measured_subset_is_graded_per_decision_too():
    meta = {"risk_per_unit": 1.0}
    rows = [_row(1, 2.0, "bybit_1", "p1"), _row(2, 2.0, "bybit_2", "p1", cls="real_money")]
    leg = lb.live_bar(rows, {"p1": meta})["legs"]["leg_d"]
    sub = leg["pnl_measured_subset"]
    assert sub["n"] <= 1 and sub["n_rows"] <= 2          # never more decisions than the full read


def test_side_comes_from_the_package_not_the_trade_row():
    """Measured 2026-11-29: one trend_donchian package is short on two accounts and its bybit_2 row reads long."""
    rows = [_row(1, 1.5, "bybit_1", "p"), _row(2, 1.5, "bybit_portfolio", "p"), _row(3, -0.3, "bybit_2", "p", cls="real_money")]
    rows[2]["direction"] = "short"                       # the journal row disagrees with the package
    pk = {"p": {"risk_per_unit": 1.0, "entry_time": "2026-07-26 22:00", "direction": "long"}}
    leg = lb.live_bar(rows, pk)["legs"]["leg_d"]
    assert leg["n"] == 1 and leg["n_rows"] == 3
