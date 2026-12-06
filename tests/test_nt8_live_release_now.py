"""NT8-LIVE-RELEASE-NOW (Tier 3; operator 2026-12-06 ~14:15Z, verbatim: "the desk ... It is not the risk manager. It is only
deciding the trades for the accounts risk manager to make decisions on. And the accounts risk manager should be allowing trades
as long as we have enough cash in the account to buy at least one").

1. A desk propose_entry on a symbol that ONLY NinjaTrader trades for claude_desk_macro (the futures) is released whatever its
   expected_r_net (the desk's -0.05 'no evidence' placeholder included); bybit / alpaca symbols keep the > 0 floor.
2. nt8_live at net_liq 190.61 with buying_power 0.0 sizes a 1-lot futures entry (no margin clamp for futures, no buying-power
   input on the ninjatrader path) and its risk gate admits it.
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import desk_intake as di  # noqa: E402
from tests.test_desk_intake_macro import NOW, _auto, _brief, _log, _rm_rows  # noqa: E402

LEG = "claude_desk_macro"
# The VM's effective rosters (GET /api/bot/config 2026-12-06 ~14:30Z): every account rostering the leg.
ACCOUNTS = {"accounts": {
    "bybit_2": {"exchange": "bybit", "account_class": "real_money", "strategies": [LEG]},
    "bybit_portfolio": {"exchange": "bybit", "account_class": "paper", "strategies": [LEG]},
    "nt8_live": {"exchange": "ninjatrader", "account_class": "real_money", "strategies": [LEG], "market_type": "futures"},
    "nt8_sim": {"exchange": "ninjatrader", "account_class": "paper", "strategies": [LEG], "market_type": "futures"},
    "alpaca_live": {"exchange": "alpaca", "account_class": "real_money", "strategies": [LEG]},
    "alpaca_portfolio": {"exchange": "alpaca", "account_class": "paper", "strategies": [LEG]},
    "velotrade_1": {"exchange": "breakout", "account_class": "prop", "strategies": [LEG]},
}}
FUTURES = ["MES", "MNQ", "MYM", "M2K", "MGC", "MHG"]


def _prop(sym, er=-0.05):
    return {"symbol": sym, "side": "short", "timeframe": "1d", "expected_r_net": er,
            "entry": {"type": "limit", "level": 690.0, "good_till_bars": 1},
            "stop": {"level": 720.0}, "tp": {"level": 650.0, "p_hit": 0.4}}


# ---------------------------------------------------------------- 1. the exemption (pure)

@pytest.mark.parametrize("sym", FUTURES)
def test_ninjatrader_only_symbols_are_exempt(sym):
    assert di.ev_floor_exempt(sym, ACCOUNTS, venues=("ninjatrader",))


@pytest.mark.parametrize("sym", ["BTCUSDT", "ETHUSDT", "SPY", "TIP"])
def test_bybit_alpaca_symbols_are_not_exempt(sym):
    assert not di.ev_floor_exempt(sym, ACCOUNTS, venues=("ninjatrader",))


@pytest.mark.parametrize("er", [-0.05, 0, None, -3.0])
def test_futures_release_at_any_ev(er):
    p = _prop("MES", er)
    if er is None:
        p.pop("expected_r_net")
    assert di.proposal_ev_check(p, ACCOUNTS) == (True, "")


@pytest.mark.parametrize("sym", ["BTCUSDT", "SPY"])
@pytest.mark.parametrize("er", [-0.05, 0.0])
def test_bybit_and_alpaca_still_refused_at_or_below_zero(sym, er):
    ok, why = di.proposal_ev_check(_prop(sym, er), ACCOUNTS)
    assert ok is False and why.startswith("ev_threshold:")
    assert di.proposal_ev_check(_prop(sym, 0.1), ACCOUNTS)[0] is True


def test_no_accounts_doc_keeps_the_floor():
    """Callers that pass no accounts (and unreadable accounts) keep the old > 0 rule: the exemption never fails open."""
    assert di.proposal_ev_check(_prop("MES"))[0] is False
    assert di.proposal_ev_check(_prop("MES"), None)[0] is False
    assert di.ev_floor_exempt("MES", None) is False and di.ev_floor_exempt("MES", {"accounts": {}}) is False


def test_a_second_non_exempt_real_money_venue_restores_the_floor():
    """If an IB account (non-exempt) rosters the leg, MES is no longer NinjaTrader-only and the floor applies."""
    acc = {"accounts": dict(ACCOUNTS["accounts"], ib_live={"exchange": "interactive_brokers", "account_class": "real_money",
                                                           "strategies": [LEG]})}
    assert not di.ev_floor_exempt("MES", acc, venues=("ninjatrader",))
    # ...but a PAPER IB account does not count
    acc2 = {"accounts": dict(ACCOUNTS["accounts"], ib_paper={"exchange": "interactive_brokers", "account_class": "paper",
                                                             "strategies": [LEG]})}
    assert di.ev_floor_exempt("MES", acc2, venues=("ninjatrader",))


def test_the_venue_list_is_config_with_a_code_default():
    assert di.ev_release_floor_exempt_venues({"strategies": {LEG: {}}}) == ("ninjatrader",)
    assert di.ev_release_floor_exempt_venues({"strategies": {LEG: {di.EV_EXEMPT_KEY: []}}}) == ()
    assert di.ev_release_floor_exempt_venues({"strategies": {LEG: {di.EV_EXEMPT_KEY: ["NinjaTrader"]}}}) == ("ninjatrader",)
    # the committed config carries the operator's value
    assert di.ev_release_floor_exempt_venues() == ("ninjatrader",)
    # [] is the rollback: nothing is exempt
    assert not di.ev_floor_exempt("MES", ACCOUNTS, venues=())


def test_scan_release_is_exempt_for_futures_too():
    row = {"decision_id": "D1", "proposal": _prop("MES")}
    auto = {"id": "MD-MACRO-BRIEF-ENTRY", "granted_by": "o", "granted_at": "2026-12-03", "sources": ["desk_macro", "desk_scan"]}
    assert di.scan_rm_classify(row, problems=[], stale=None, rm_symbols=["MES"], auto=auto, accounts_doc=ACCOUNTS) is None
    btc = {"decision_id": "D2", "proposal": _prop("BTCUSDT")}
    out = di.scan_rm_classify(btc, problems=[], stale=None, rm_symbols=["BTCUSDT"], auto=auto, accounts_doc=ACCOUNTS)
    assert out[0] == di.V_SCAN_NOT_RELEASED and out[1].startswith("ev_threshold:")


# ---------------------------------------------------------------- 1b. the macro pass end to end

def _fut_trade(sym, er=-0.05, jp=0.3):
    return {"judge_prior": jp, "management": {"design": "d"}, "proposal": dict(_prop(sym, er), venue_class="futures_nt8")}


def test_macro_pass_releases_todays_futures_shorts_and_refuses_the_crypto(tmp_path):
    """The 2026-12-06 brief shape: six futures shorts and crypto shorts, every one at -0.05."""
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    syms = FUTURES + ["BTCUSDT"]
    kw = dict(accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: syms, rm_symbols_fn=lambda: syms)
    pings = []
    _auto(briefs, logs, pings, **kw)                                     # seed
    _brief(briefs, "DMB-NT8", [_fut_trade(s) for s in FUTURES] + [_fut_trade("BTCUSDT") | {
        "proposal": dict(_prop("BTCUSDT"), venue_class="perp")}])
    st = _auto(briefs, logs, pings, **kw)
    released = sorted(r["proposal"]["symbol"] for r in _rm_rows(logs))
    assert released == sorted(FUTURES)
    nr = {r["decision_id"]: r["detail"] for r in _log(logs) if r["verdict"] == "not_released"}
    assert list(nr) == ["DMB-NT8/T7#real_money"] and nr["DMB-NT8/T7#real_money"].startswith("ev_threshold:")
    assert st["verdicts"]["auto_released_real_money"] == 6 and len(pings) == 6
    # expected_r_net is RECORDED on the released row, not dropped
    assert all(r["proposal"]["expected_r_net"] == -0.05 for r in _rm_rows(logs))


def test_one_position_per_symbol_still_applies_to_exempt_futures(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    kw = dict(accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: ["MES"], rm_symbols_fn=lambda: ["MES"],
              packages_fn=lambda: {"OLD#real_money": [{"status": "open", "symbol": "MES"}]})
    _auto(briefs, logs, **kw)
    _brief(briefs, "DMB-OCC", [_fut_trade("MES")])
    _auto(briefs, logs, **kw)
    assert _rm_rows(logs) == []
    (d,) = [r["detail"] for r in _log(logs) if r["verdict"] == "not_released"]
    assert d.startswith("one_position_per_symbol:")


def test_a_stale_brief_still_never_releases(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    kw = dict(accounts_fn=lambda: ACCOUNTS, symbols_fn=lambda: ["MES"], rm_symbols_fn=lambda: ["MES"])
    _auto(briefs, logs, **kw)
    _brief(briefs, "DMB-OLD", [_fut_trade("MES")], judged=NOW - timedelta(hours=7))
    _auto(briefs, logs, **kw)
    assert _rm_rows(logs) == []


def test_the_macro_decisions_report_agrees():
    from scripts.ops import desk_macro_decisions as dmd
    exempt = {"MES"}
    assert dmd._ev_ok({"proposal": {"symbol": "MES", "expected_r_net": -0.05}}, exempt)
    assert not dmd._ev_ok({"proposal": {"symbol": "BTCUSDT", "expected_r_net": -0.05}}, exempt)
    assert not dmd._ev_ok({"proposal": {"symbol": "MES", "expected_r_net": -0.05}})


# ---------------------------------------------------------------- 2. nt8_live sizing at 190.61 / buying_power 0.0

def _pkg(symbol="MES", entry=7305.0, sl=7531.97, tp=7002.37, direction="short"):
    from src.core.coordinator import OrderPackage
    return OrderPackage(strategy=LEG, symbol=symbol, direction=direction, entry=entry, sl=sl, tp=tp,
                        meta={"strategy_name": LEG})


@pytest.mark.parametrize("sym,entry,sl,tp", [("MES", 7305.0, 7531.97, 7002.37), ("MNQ", 26937.75, 28279.43, 25148.85),
                                             ("MGC", 3783.3, 3960.71, 3546.75), ("MHG", 5.6555, 5.9345, 5.2834)])
def test_nt8_live_sizes_one_contract_at_190_with_zero_buying_power(sym, entry, sl, tp):
    from src.units.accounts.risk import RiskManager
    # nt8_live's effective risk block (GET /api/bot/config 2026-12-06): risk_pct 0.03, dd switch not armed.
    rm = RiskManager({"risk_pct": 0.03, "daily_dd_switch": {"armed": False, "limit_pct": 0.06}})
    meta: dict = {}
    # The coordinator feeds buying_power only on alpaca/oanda; even if a 0.0 reached the sizer, futures skip the margin clamp.
    for avail in (None, 0.0):
        q = rm.position_size(_pkg(sym, entry, sl, tp), 190.61, market_type="futures", available_usd=avail,
                             margin_basis_out=meta)
        assert q == 1.0, (sym, avail, q)
    assert meta.get("min_one_unit") is True


def test_nt8_live_risk_gate_admits_the_entry():
    from src.units.accounts.risk import RiskManager
    rm = RiskManager({"risk_pct": 0.03, "daily_dd_switch": {"armed": False, "limit_pct": 0.06}})
    ok, why = rm.evaluate(_pkg())
    assert ok, why


def test_ninjatrader_is_not_a_slice_account():
    """slice_budget_exhausted is a NETTED-SLICES refusal: only `position_model: slices` accounts (bybit) run it."""
    from src.runtime.positions import account_uses_slices
    assert not account_uses_slices({"exchange": "ninjatrader", "market_type": "futures"})


def test_committed_strategies_yaml_carries_the_key():
    import yaml
    doc = yaml.safe_load((ROOT / "config" / "strategies.yaml").read_text())
    assert doc["strategies"][LEG][di.EV_EXEMPT_KEY] == ["ninjatrader"]
    assert json.dumps(doc["strategies"][LEG][di.EV_EXEMPT_KEY]) == '["ninjatrader"]'
