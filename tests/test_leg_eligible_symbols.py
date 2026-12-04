"""Real-money eligibility for the desk's macro alias leg: the leg's symbols list PLUS every future a real-money account that
rosters the leg can trade by venue capability (operator 2026-12-04: nt8_live has no symbols list, so a list-only rule made every
futures macro trade paper_only)."""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "ops"))

from src.config.accounts_loader import effective_accounts  # noqa: E402
from src.config.venue_capability import LegEligibleSymbols  # noqa: E402

LEG = "claude_desk_macro"
LISTED = ["BTCUSDT", "ETHUSDT", "SPY", "GLD"]
ACCTS = {
    "bybit_2": {"exchange": "bybit", "account_class": "real_money", "strategies": [LEG]},
    "nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": [LEG]},
    "nt8_sim": {"exchange": "ninjatrader", "account_class": "paper", "strategies": [LEG]},
    "alpaca_live": {"exchange": "alpaca", "account_class": "real_money", "strategies": ["other"]},
}


def test_futures_are_eligible_through_nt8_live_with_no_symbols_list():
    s = LegEligibleSymbols(LEG, LISTED, ACCTS)
    for fut in ("MES", "MGC", "MHG", "MNQ"):
        assert fut in s, fut
    assert s.venues == ["bybit", "ninjatrader"]
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, ACCTS, derive=False)


def test_every_class_a_rostering_real_money_venue_can_trade_is_eligible():
    # operator 2026-12-02 "everything we can trade" / 2026-11-04 "an account configures strategies, never symbols"
    acc = dict(ACCTS, alpaca_live={"exchange": "alpaca", "account_class": "real_money", "strategies": [LEG]})
    s = LegEligibleSymbols(LEG, LISTED, acc)
    assert all(x in s for x in LISTED)
    assert "USO" in s and "TLT" in s                     # equities/ETFs through alpaca_live (rosters the leg)
    assert "DOGEUSDT" in s and "MES" in s                # crypto through bybit_2, futures through nt8_live
    assert "" not in s and None not in s
    # a venue that does not roster the leg adds nothing: no alpaca_live roster -> equities only via the declared list
    narrow = LegEligibleSymbols(LEG, LISTED, ACCTS)
    assert "USO" not in narrow and "GLD" in narrow and "MES" in narrow and "DOGEUSDT" in narrow


def test_without_the_live_roster_only_the_declared_list_counts():
    s = LegEligibleSymbols(LEG, LISTED, ACCTS, derive=False)
    assert all(x in s for x in LISTED)
    assert "MES" not in s and "USO" not in s and "DOGEUSDT" not in s
    assert not LegEligibleSymbols(LEG, [], ACCTS, derive=False)


def test_a_paper_only_or_non_rostering_account_makes_no_future_eligible():
    only_paper = {"nt8_sim": ACCTS["nt8_sim"]}
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, only_paper)
    not_rostered = {"nt8_live": dict(ACCTS["nt8_live"], strategies=["other"])}
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, not_rostered)
    empty_roster = {"nt8_live": dict(ACCTS["nt8_live"], strategies=[])}
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, empty_roster)
    off = {"nt8_live": dict(ACCTS["nt8_live"], configured=False)}
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, off)


def test_intake_and_decisions_use_it_with_the_live_roster_overlay(monkeypatch):
    import desk_intake
    import desk_macro_decisions as dmd

    live = {"accounts": {"nt8_live": {"strategies": [LEG]}}}
    in_tree = {"nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": []},
               "bybit_2": {"exchange": "bybit", "account_class": "real_money", "strategies": [LEG]}}
    eff, src = effective_accounts(in_tree, fetch=lambda p: live)
    assert src == "live_config" and "MES" in LegEligibleSymbols(LEG, LISTED, eff)
    assert "MES" not in LegEligibleSymbols(LEG, LISTED, in_tree)       # in-tree alone would still hold futures paper-only
    rm = dmd.real_money_symbols(accounts=eff)
    assert "MES" in rm and "BTCUSDT" in rm
    assert "MES" not in dmd.real_money_symbols(accounts=eff, derive=False)       # live read failed: declared list only
    monkeypatch.setattr("src.config.accounts_loader.effective_accounts", lambda a, fetch=None: (eff, "live_config"))
    rmi = desk_intake._real_money_symbols()
    assert rmi is not None and "MES" in rmi and "GLD" in rmi
    # the decision plan: a futures trade is no longer paper_only for real money (it auto-releases under the mandate);
    # a symbol no rostering venue can trade (an unprofiled non-ticker) still is
    def trade(sym):
        return {"proposal": {"symbol": sym, "venue_class": "future" if sym == "MES" else "etf", "side": "long",
                             "expected_r_net": 0.4}, "judge_prior": 0.6}
    brief = {"brief_id": "B1", "judged_at": "2026-12-04T08:00:00Z", "trades": [trade("MES"), trade("EURUSD=X")]}
    pl = dmd.plan(brief, cal={"calibrated": True}, granted=True, symbols={"MES", "EURUSD=X"}, rm_symbols=rm)
    by = {r["symbol"]: r["real_money"]["decision"] for r in pl["trades"]}
    assert by["MES"] == "auto" and by["EURUSD=X"] == "paper_only", by
    old = dmd.plan(brief, cal={"calibrated": True}, granted=True, symbols={"MES", "EURUSD=X"}, rm_symbols=set(LISTED))
    assert {r["symbol"]: r["real_money"]["decision"] for r in old["trades"]}["MES"] == "paper_only"   # the list-only rule


def test_effective_accounts_falls_back_named_and_never_mutates():
    in_tree = {"nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": []}}
    eff, src = effective_accounts(in_tree, fetch=lambda p: (_ for _ in ()).throw(OSError("down")))
    assert src == "in_tree_fallback" and eff is in_tree
    eff, src = effective_accounts(in_tree, fetch=lambda p: {"accounts": {}})
    assert src == "in_tree_fallback"
    eff, src = effective_accounts(in_tree, fetch=lambda p: {"accounts": [{"id": "nt8_live", "strategies": [LEG]}]})
    assert src == "live_config" and eff["nt8_live"]["strategies"] == [LEG] and in_tree["nt8_live"]["strategies"] == []
