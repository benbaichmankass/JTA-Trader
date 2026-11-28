"""scripts/ops/mandate_resolver.py — every clause, across all THREE verdicts.

Each REFUSE/NEEDS_DATA test starts from the SAME passing fixture and breaks
exactly one thing, so a test that goes red names the clause that broke. The
FIRE tests are the positive controls: without them, a resolver that refused
everything would pass every REFUSE test, and a resolver that answered
NEEDS_DATA to everything would pass every NEEDS_DATA test.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "ops"))
import mandate_resolver as mr  # noqa: E402
import pipeline  # noqa: E402

LEG = "ada_pullback_2h"
LEG_CFG = {"enabled": True, "execution": "live", "timeframe": "2h",
           "symbols": ["ADAUSDT"], "atr_stop_mult": 1.5}
EQ_LEG = "spy_trend_long_1d"
EQ_CFG = {"enabled": True, "execution": "live", "timeframe": "1d", "symbols": ["SPY"]}
SLV_LEG = "slv_trend_1h"
SLV_CFG = {"enabled": True, "execution": "shadow", "timeframe": "1h", "symbols": ["SLV"]}

BAR = {"min_n_closed": 30, "expectancy_gt": 0, "fold_majority": True, "cost_tolerance_bps": 0.0}
CAP = {"basis": mr.CAP_BASIS, "max_auto_share": 0.25}


def _mandate(mid, direction, **extra):
    m = {"id": mid, "grants": "x", "direction": direction, "granted_by": "operator",
         "granted_at": "2026-09-24", "bar": dict(BAR)}
    if direction == "add_risk":
        m["cap"] = dict(CAP)
    m.update(extra)
    return m


MANDATES = {"mandates": [
    _mandate("MD-PROMOTE-S0-S1", "add_risk"),
    _mandate("MD-PROMOTE-S1-S2", "add_risk"),
    _mandate("MD-DEMOTE-S2-S1", "derisk_only"),
    _mandate("MD-DEMOTE-S1-OFF", "derisk_only"),
], "proposed": []}


def _acct(cls, exchange, legs, risk_pct=0.015):
    return {"account_class": cls, "exchange": exchange, "mode": "live",
            "risk": {"risk_pct": risk_pct}, "strategies": list(legs)}


ACCOUNTS = {"accounts": {
    "bybit_1": _acct("paper", "bybit", [LEG, "l1", "l2"]),
    "bybit_2": _acct("real_money", "bybit", ["a", "b", "c", "d"]),
    "bybit_portfolio": _acct("paper", "bybit", ["a", "b", "c", "d"]),
    "alpaca_paper": _acct("paper", "alpaca", [EQ_LEG]),
    "alpaca_live": _acct("real_money", "alpaca", ["e", "f", "g"], 0.02),
    "alpaca_portfolio": _acct("paper", "alpaca", ["e", "f", "g"]),
}}


def _record(leg, cfg, *, slippage=5.0, n=56, folds_net=(4.8583, 2.2583, 8.3058, 3.5996),
            fidelity="faithful"):
    net = round(sum(folds_net), 4)
    return {
        "strategy": leg, "config_fingerprint": mr.b1.config_fingerprint(cfg),
        "coverage_state": "measured", "harness": "pullback",
        "n_trades_oos": n, "net_r_oos": net, "expectancy_r_oos": round(net / n, 4),
        "folds": len(folds_net), "folds_positive": sum(1 for x in folds_net if x > 0),
        "fold_detail": [{"fold": i + 1, "net_r": x} for i, x in enumerate(folds_net)],
        "cost_stack": {"fees": 7.5, "slippage": slippage, "funding": 1.0},
        "decision_rule": {"id": "RULE-D1", "rule": "net_r_oos > 0 net of full cost",
                          "registered_at": "2026-09-22T05:34:08Z", "verdict": "pass"},
        "generated_at": "2026-09-24T12:41:53+00:00",
        "source_run": f"comms/strategy_evidence/runs/x/{leg}__trades.jsonl",
        "fidelity": fidelity,
    }


def _r3(verdicts=None, *, modelled=5.0, as_of="2026-09-25T13:23:21+00:00"):
    """A record in the shape `scripts/research/r3_cost_fidelity.py` writes.

    `verdicts` maps leg -> the rule's per-leg verdict string, or to a full
    `{"verdict": ..., "from_account": ..., "basis": ...}` block when a test
    cares about the deciding cell. `modelled` is what R3 says it GRADED
    against, which the resolver cross-checks against the committed record.
    """
    if verdicts is None:
        # The shape of the real 2026-09-25 record: the perp leg has a market
        # cell that decided, the equity leg has no measured exits at all.
        verdicts = {LEG: "consistent", EQ_LEG: "insufficient_n"}
    per_leg = {}
    for leg, v in verdicts.items():
        block = dict(v) if isinstance(v, dict) else {
            "verdict": v,
            "from_account": "bybit_2" if leg == LEG else None,
            "basis": "market" if leg == LEG else None,
        }
        per_leg[leg] = {"modelled_slippage_bps": modelled, "leg": block}
    return {"as_of": as_of, "rule": {"id": mr.R3_RULE_ID}, "per_leg": per_leg}


R3_DATED = f"{mr.R3_DIR_REL}/2026-09-25.json"

#: Committed setups per leg, in the shape build_strategy_evidence.py's
#: source_run carries. Both directions, so the side_filter population is real.
SETUPS = {
    LEG: [{"symbol": "ADAUSDT", "entry_time": f"2026-09-{d:02d} 00:00:00+00:00",
           "direction": "long" if d % 2 else "short", "entry": 0.70,
           "sl": 0.68 if d % 2 else 0.72, "confidence": 1.0} for d in range(1, 11)],
    EQ_LEG: [{"symbol": "SPY", "entry_time": f"2026-09-{d:02d} 00:00:00+00:00",
              "direction": "long" if d % 2 else "short", "entry": 500.0,
              "sl": 490.0 if d % 2 else 510.0, "confidence": 1.0} for d in range(1, 11)],
}


def _snapshot(account, equity, *, age_days=0.0, buying_power=None):
    from datetime import datetime, timedelta, timezone
    ts = datetime.now(timezone.utc) - timedelta(days=age_days)
    return {"account_id": account, "captured_at": ts.isoformat(), "equity_usd": equity,
            "buying_power_usd": equity if buying_power is None else buying_power,
            "source": "test"}


#: Default: both Stage-2 accounts richly funded, so R-AFFORD passes and every
#: pre-existing test keeps meaning what it meant. Affordability tests override.
SNAPSHOTS = {"bybit_2": 100_000.0, "alpaca_live": 100_000.0}


def _w(root: Path, rel: str, data, as_yaml=False):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data) if as_yaml else json.dumps(data), encoding="utf-8")


@pytest.fixture(autouse=True)
def _legs_are_retired_unless_testing_the_demo_floor_gate(request, monkeypatch):
    """DEMO-FLOOR RULE (operator 2026-10-27, "Demote stops at the floor"): an S1 -> OFF edit on a demo-floor account is refused
    for any leg that is not retired by record (R-DEMO-FLOOR). The tests below exercise the cut / cost-fidelity CLAUSE machinery,
    which still applies to a RETIRED leg's removal from its floor roster, so they run with the leg retired; the gate itself is
    tested by the `*_demo_floor_*` tests, which are the only ones that see the real `_retired_by_record`."""
    if "demo_floor" in request.node.name:
        return
    monkeypatch.setattr(mr, "_retired_by_record", lambda root, leg: True)


@pytest.fixture
def repo(tmp_path):
    def build(mandates=None, accounts=None, records=None, r3=..., firings=(), mirror=None,
              snapshots=None, setups=None):
        if r3 is ...:
            r3 = _r3()
        _w(tmp_path, mr.MANDATES_REL, mandates or MANDATES, as_yaml=True)
        _w(tmp_path, mr.ACCOUNTS_REL, accounts or ACCOUNTS, as_yaml=True)
        _w(tmp_path, mr.STRATEGIES_REL, {"strategies": {LEG: LEG_CFG, EQ_LEG: EQ_CFG}}, as_yaml=True)
        recs = records if records is not None else {LEG: _record(LEG, LEG_CFG),
                                                    EQ_LEG: _record(EQ_LEG, EQ_CFG)}
        for leg, rec in recs.items():
            _w(tmp_path, f"{mr.EVIDENCE_DIR_REL}/{leg}.json", rec)
            if rec.get("source_run"):
                (tmp_path / rec["source_run"]).parent.mkdir(parents=True, exist_ok=True)
                rows = (setups or SETUPS).get(leg, [])
                (tmp_path / rec["source_run"]).write_text(
                    "".join(json.dumps(r) + "\n" for r in rows) or "{}\n")
        for acct, snap in (SNAPSHOTS if snapshots is None else snapshots).items():
            _w(tmp_path, f"{mr.ACCOUNT_SNAPSHOT_DIR_REL}/{acct}.json",
               snap if isinstance(snap, dict) else _snapshot(acct, snap))
        if r3 is not None:
            _w(tmp_path, R3_DATED, r3)
        for i, f in enumerate(firings):
            _w(tmp_path, f"{mr.FIRINGS_DIR_REL}/{i}.json", f)
        if mirror is not None:
            _w(tmp_path, f"{mr.MIRROR_DIR_REL}/{mirror['leg']}.json", mirror)
            if mirror.get("source_run"):
                (tmp_path / mirror["source_run"]).parent.mkdir(parents=True, exist_ok=True)
                (tmp_path / mirror["source_run"]).write_text("{}\n")
        return tmp_path
    return build


def _s1s2(root, leg=LEG, account="bybit_2", **kw):
    return mr.resolve(leg, "S1", "S2", account, root=root, **kw)


# ── positive controls ──────────────────────────────────────────────────────
def test_fire_s1_to_s2_proposes_live_and_mirror(repo):
    res = _s1s2(repo())
    assert res["verdict"] == "FIRE", res
    assert res["proposal"]["roster_add"] == {"bybit_2": [LEG], "bybit_portfolio": [LEG]}
    # Promotion MOVES the leg: production is not on general paper (STRATEGY-STATUS-MODEL, 2026-10-28).
    assert res["proposal"]["roster_remove"] == {"bybit_1": [LEG]}
    assert res["proposal"]["writes_nothing"] is True
    assert res["caveats"] == []  # perps are measured, no placeholder caveat
    cf = res["evidence"]["cost_fidelity"]
    assert cf["verdict"] == "consistent"          # the Gate-1 pass, per leg
    assert cf["from_account"] == "bybit_2" and cf["basis"] == "market"
    assert cf["record"] == R3_DATED and cf["rule"] == mr.R3_RULE_ID
    assert cf["basis_of_comparison"] == "MEASURED"
    # 1 auto leg on a 5-leg roster = 20% <= 25%
    assert res["evidence"]["cap"]["auto_promoted_after"] == 1
    assert res["evidence"]["cap"]["roster_after"] == 5


def test_equity_leg_with_no_decisive_verdict_is_needs_data_not_fire(repo):
    # ⚠️ CORRECTED 2026-09-29 (operator directive, PR #13698): before this
    # change, a provisional-venue leg with an `insufficient_n` R3 verdict
    # FIRED, carrying two caveats instead of blocking. That is the exact shape
    # of the #13698 near-miss (slv_trend_1h, alpaca_equities, insufficient_n)
    # -- a caveat is not a substitute for a decision. It must be NEEDS_DATA.
    res = _s1s2(repo(), leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-COST-FIDELITY")
    assert "insufficient_n" in res["detail"]
    assert res["evidence"]["cost_fidelity"]["basis_of_comparison"] == "PROVISIONAL"
    # The provisional-venue caveat still rides the result -- it is set in
    # `_decide()` before the cost-fidelity clause runs -- but it is no longer
    # the ONLY thing standing between this leg and real money.
    assert res["caveats"] == [mr.PROVISIONAL_CAVEAT]
    assert "insufficient_n" in res["data_task"]["what"]


def test_fire_s0_to_s1(repo):
    root = repo(accounts={"accounts": {**ACCOUNTS["accounts"],
                                       "bybit_1": _acct("paper", "bybit", ["l1", "l2", "l3"])}})
    res = mr.resolve(LEG, "S0", "S1", "bybit_1", root=root)
    assert res["verdict"] == "FIRE", res
    assert res["proposal"]["roster_add"] == {"bybit_1": [LEG]}


# ── C5 fidelity (operator 2026-10-11, GUARD-FIDELITY) ─────────────────────
def test_real_money_promotion_on_an_approximate_record_refuses_on_b1_c5(repo):
    rec = _record(LEG, LEG_CFG, fidelity="approximate")
    rec["omitted_levers"] = ["trail_decay_stall_bars", "trail_decay_tight_mult"]
    res = _s1s2(repo(records={LEG: rec}))
    _refused(res, "R-B1-C5")
    assert "trail_decay_stall_bars" in res["detail"]


def test_paper_promotion_on_an_approximate_record_is_not_refused_by_c5(repo):
    """C5 binds a NEW RISK-BEARING add only (the operator's words: Stage-0
    evidence for a real-money roster add). S0 -> S1 lands on a paper soak
    account, which is exactly where an approximate leg should go to be learned
    from -- so the same record that refuses above must FIRE here."""
    root = repo(accounts={"accounts": {**ACCOUNTS["accounts"],
                                       "bybit_1": _acct("paper", "bybit", ["l1", "l2", "l3"])}},
                records={LEG: _record(LEG, LEG_CFG, fidelity="approximate")})
    res = mr.resolve(LEG, "S0", "S1", "bybit_1", root=root)
    assert res["verdict"] == "FIRE", res
    assert res["proposal"]["roster_add"] == {"bybit_1": [LEG]}


def _stage2_accts():
    """LEG in production: on real money + mirror and OFF general paper (STRATEGY-STATUS-MODEL, 2026-10-28)."""
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_1"]["strategies"].remove(LEG)
    accts["accounts"]["bybit_2"]["strategies"].append(LEG)
    accts["accounts"]["bybit_portfolio"]["strategies"].append(LEG)
    return accts


def _t3_mirror(root, windows=(-6.0, -6.0), stage0=(1.0, -0.8, 0.6, -1.0, 1.2), **over):
    """Give LEG a Stage-0 per-trade stream and write the T3 mirror-window record
    the gate would write for `windows` (oldest first)."""
    src = (mr._json(root / f"{mr.EVIDENCE_DIR_REL}/{LEG}.json") or {})["source_run"]
    (root / src).write_text("".join(json.dumps({"net_r": x}) + "\n" for x in stage0))
    p = mr.stage0_block_p10(LEG, root)
    rec = {"leg": LEG, "rule": mr.T3_RULE_ID, "n_closed": 40,
           "net_r_net_of_full_cost": round(sum(windows), 4),
           "windows": [{"n_closed": 20, "net_r": w} for w in windows],
           "p10_threshold": p["p10"], "bootstrap_seed": mr.T3_BOOTSTRAP_SEED,
           "evidence_record": p["evidence_record"],
           "source_run": "comms/mandate_evidence/runs/m.jsonl", **over}
    _w(root, f"{mr.MIRROR_DIR_REL}/{LEG}.json", rec)
    (root / rec["source_run"]).parent.mkdir(parents=True, exist_ok=True)
    (root / rec["source_run"]).write_text("{}\n")
    return p


def test_fire_demote_s2_to_s1_when_both_t3_windows_are_below_p10(repo):
    root = repo(accounts=_stage2_accts())
    p = _t3_mirror(root)
    assert -6.0 < p["p10"] < 0, p
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == "FIRE", res
    assert res["proposal"]["roster_remove"] == {"bybit_2": [LEG], "bybit_portfolio": [LEG]}
    # Demotion MOVES the leg back onto general paper (STRATEGY-STATUS-MODEL, 2026-10-28).
    assert res["proposal"]["roster_add"] == {"bybit_1": [LEG]}
    assert res["evidence"]["t3_p10"] == p["p10"]


# ── operator amendment 2026-11-28: never the SOLE tested incumbent of an ML decision step ──────────────────────────────────
def _plan(root, lines):
    _w(root, mr.ML_PLAN_REL, {"schema": 1, "lines": lines}, as_yaml=True)


def _d3(line_id, leg, books, stage="production", slot="D3", kind="model"):
    return {"id": line_id, "slot": slot, "kind": kind, "stage": stage, "subject": f"{leg} model",
            "consumer": {"class": "real_money", "books": books, "legs": [leg]}}


def test_sole_incumbent_demotion_returns_replacement_search_not_fire(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"])])
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == mr.REPLACEMENT_SEARCH == "REPLACEMENT-SEARCH", res
    assert res["clause"] == "R-SOLE-INCUMBENT"
    assert res["proposal"] is None                       # nothing is demoted, no roster edit is proposed
    assert res["evidence"]["sole_incumbent"]["slot"] == "D3"
    assert res["data_task"]["next_action"] == "start_replacement_search"
    assert res["verdict"] != mr.FIRE


def test_ordinary_strategy_leg_still_demotes_when_a_plan_exists(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    _plan(root, [_d3("MLP-D3-X", "some_other_leg", ["bybit_2", "bybit_portfolio"])])
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == "FIRE", res


def test_a_passed_replacement_lets_the_incumbent_demote(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"]),
                 _d3("MLP-D3-Y", "challenger_leg", ["bybit_1"], stage="passed_waiting")])
    assert mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)["verdict"] == "FIRE"


def test_a_challenger_that_has_not_passed_is_not_a_replacement(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    for stage in ("testing_book", "iterating", "failed", "idea"):
        _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"]),
                     _d3("MLP-D3-Y", "challenger_leg", ["bybit_1"], stage=stage)])
        assert mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)["verdict"] == mr.REPLACEMENT_SEARCH, stage


def test_another_live_incumbent_on_the_same_book_means_the_step_keeps_a_decision(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"]),
                 _d3("MLP-D3-Z", "second_live_leg", ["bybit_2", "bybit_portfolio"])])
    assert mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)["verdict"] == "FIRE"


def test_incumbent_on_a_different_venue_is_not_this_legs_book(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"]),
                 _d3("MLP-D3-EQ", "equity_leg", ["alpaca_live", "alpaca_portfolio"])])
    # the equity incumbent serves other books: it does not keep the crypto step alive
    assert mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)["verdict"] == mr.REPLACEMENT_SEARCH


def test_non_originating_slots_do_not_block_a_leg_demotion(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    for slot in ("D4", "D7", "D8", "D9"):
        _plan(root, [_d3("MLP-X", LEG, ["bybit_2", "bybit_portfolio"], slot=slot)])
        assert mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)["verdict"] == "FIRE", slot


def test_the_incumbent_guard_never_overrides_evidence_that_does_not_support_a_demotion(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root, windows=(+2.0, -6.0))               # T3 not met
    _plan(root, [_d3("MLP-D3-X", LEG, ["bybit_2", "bybit_portfolio"])])
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == "REFUSE" and res["clause"] == "R-T3", res


def test_an_unreadable_plan_cannot_demote_an_ml_leg_but_does_not_block_ordinary_legs(tmp_path):
    assert mr.sole_incumbent("ada_pullback_2h", "bybit_2", tmp_path) is None
    with pytest.raises(mr._NeedsData) as e:
        mr.sole_incumbent("ml_entry", "bybit_2", tmp_path)
    assert e.value.clause == "R-INCUMBENT-UNREADABLE"


def test_real_plan_names_ml_entry_as_the_sole_d3_incumbent_and_a_strategy_leg_as_none():
    inc = mr.sole_incumbent("ml_entry", "bybit_2", REPO)
    assert inc is not None and inc["slot"] == "D3", inc          # the step the operator named (ml_entry, D3)
    assert mr.sole_incumbent("trend_donchian_eth_4h", "bybit_2", REPO) is None


@pytest.mark.parametrize("windows,clause", [
    ((+2.0, -6.0), "R-T3"),              # only one window bad: T3 not met
    ((-1.0, -6.0), "R-T3"),              # both negative, one above p10
    ((-6.0, +7.0), "R-EXPECTANCY"),      # 40-trade net non-negative: never-clause
])
def test_refuse_demotion_when_t3_is_not_met(repo, windows, clause):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root, windows=windows)
    _refused(mr.resolve(LEG, "S2", "S1", "bybit_2", root=root), clause)


def test_positive_p10_never_fires_on_a_positive_window(repo):
    root = repo(accounts=_stage2_accts())
    p = _t3_mirror(root, windows=(0.5, 0.5), stage0=(1.5, 0.9, 1.1, -0.2, 1.3))
    assert p["p10"] > 1.0
    _refused(mr.resolve(LEG, "S2", "S1", "bybit_2", root=root), "R-EXPECTANCY")


def test_needs_data_on_a_pre_t3_record_or_short_windows_or_no_stage0(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root, rule=None)
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == mr.NEEDS_DATA and res["clause"] == "R-T3-WINDOWS"
    _t3_mirror(root, n_closed=39)
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == mr.NEEDS_DATA and res["clause"] == "R-N"
    _t3_mirror(root, stage0=(0.4,))
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=root)
    assert res["verdict"] == mr.NEEDS_DATA and res["clause"] == "R-T3-NO-EVIDENCE"
    assert res["data_task"]["what"]


def test_refuse_a_record_that_contradicts_itself_or_its_threshold(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root, net_r_net_of_full_cost=-20.0)
    _refused(mr.resolve(LEG, "S2", "S1", "bybit_2", root=root), "R-T3-WINDOWS")
    _t3_mirror(root, p10_threshold=5.0)
    _refused(mr.resolve(LEG, "S2", "S1", "bybit_2", root=root), "R-T3-THRESHOLD")


def test_stage0_p10_is_deterministic_and_seeded(repo):
    root = repo(accounts=_stage2_accts())
    _t3_mirror(root)
    a, b = mr.stage0_block_p10(LEG, root), mr.stage0_block_p10(LEG, root)
    assert a == b and a["seed"] == mr.T3_BOOTSTRAP_SEED
    assert mr.stage0_block_p10(LEG, root, seed=1)["p10"] != a["p10"]


def test_real_stage2_thresholds_match_the_operators_pricing():
    """The operator was told xrp_4h, ief and iaum have POSITIVE p10 and the
    other Stage-2 legs negative (SIGNAL-0005). Pin that on the real records.

    Re-stated 2026-10-12 (RQ-20261007-023 PASS, RULE-RQ1007-XRP4H-STAGE0-1460D):
    the 1460d xrp_4h record (n=46, p10 -3.885) replaced the 365d n=16 one, and its
    p10 is NEGATIVE, so xrp_4h now pins False. SIGNAL-0005's pricing is reported
    to the operator as changed, not silently kept.

    Re-stated 2026-10-22 (OPERATOR-DECISIONS-1022): the six 1d pullback records and
    xrp_4h were rebuilt after the tp_r 3.5 / ADX-trail declares (records were STALE
    on config_fingerprint). ief_pullback_1d's rebuilt 365d record (n_oos 6, window to
    2026-10-22) has p10 -5.4691 (was +14.9357), so ief now pins False. ief left the
    real-money rosters in #19403, so no live book's pricing rests on it; the change
    is reported to the operator through the manager, not silently kept."""
    for leg, positive in (("trend_donchian_xrp_4h", False), ("ief_pullback_1d", False),
                          ("iaum_pullback_1d", True), ("xrp_pullback_2h", False),
                          ("ada_pullback_2h", False), ("trend_donchian_eth_4h", False),
                          ("slv_pullback_1d", False)):
        p = mr.stage0_block_p10(leg, REPO)
        assert p["p10"] is not None, (leg, p["why"])
        assert (p["p10"] > 0) == positive, (leg, p["p10"])


def test_proposal_never_writes(repo):
    root = repo()
    before = (root / mr.ACCOUNTS_REL).read_text()
    assert _s1s2(root)["verdict"] == "FIRE"
    assert (root / mr.ACCOUNTS_REL).read_text() == before


# ── refusals: the ones the dispatch named ──────────────────────────────────
def _refused(res, clause):
    assert res["verdict"] == "REFUSE", res
    assert res["clause"] == clause, res
    assert res["proposal"] is None
    assert res["data_task"] is None, res  # collapsed-state check: never both


def _needs_data(res, clause):
    assert res["verdict"] == mr.NEEDS_DATA, res
    assert res["clause"] == clause, res
    assert res["proposal"] is None
    task = res["data_task"]
    assert isinstance(task, dict) and task.get("clears_when") and task.get("what"), res
    assert task.get("next_action") in pipeline.NEXT_ACTIONS, res


def test_needs_data_missing_record(repo):
    # No Stage-0 backtest exists for this leg at all -- that is an absent
    # measurement, not a decisive one, so it is NEEDS_DATA, never REFUSE.
    _needs_data(_s1s2(repo(records={EQ_LEG: _record(EQ_LEG, EQ_CFG)})), "R-RECORD-MISSING")


def test_refuse_source_run_absent_from_repo(repo):
    rec = _record(LEG, LEG_CFG)
    root = repo(records={LEG: rec})
    (root / rec["source_run"]).unlink()
    _refused(_s1s2(root), "R-SOURCE-RUN-ABSENT")


def test_refuse_source_run_outside_the_repo(repo):
    rec = dict(_record(LEG, LEG_CFG), source_run="../../etc/passwd")
    rec_root = repo(records={LEG: rec})
    _refused(_s1s2(rec_root), "R-SOURCE-RUN-ABSENT")


def test_needs_data_n_below_30(repo):
    # Below the mandate's own floor is "not enough closed trades yet", the
    # same shape as R3's insufficient_n -- NEEDS_DATA, never REFUSE.
    rec = _record(LEG, LEG_CFG, n=29)
    _needs_data(_s1s2(repo(records={LEG: rec})), "R-N")


def test_n_of_exactly_30_passes(repo):
    rec = _record(LEG, LEG_CFG, n=30)
    assert _s1s2(repo(records={LEG: rec}))["verdict"] == "FIRE"


def test_refuse_no_fold_majority(repo):
    rec = _record(LEG, LEG_CFG, folds_net=(6.0, 5.0, -0.1, -0.2))  # 2 of 4 is not a majority
    _refused(_s1s2(repo(records={LEG: rec})), "R-FOLDS")


def test_refuse_fold_count_that_disagrees_with_fold_detail(repo):
    rec = _record(LEG, LEG_CFG, folds_net=(6.0, 5.0, -0.1, -0.2))
    rec["folds_positive"] = 3
    _refused(_s1s2(repo(records={LEG: rec})), "R-FOLDS")


def test_refuse_cap_exceeded(repo):
    # bybit_2 already carries one auto-promoted leg ("a"): adding a second makes
    # 2 of 5 = 40% > 25%.
    root = repo(firings=[{"mandate": "MD-PROMOTE-S1-S2", "action": "add", "leg": "a",
                          "accounts": ["bybit_2", "bybit_portfolio"]}])
    _refused(_s1s2(root), "R-CAP")


def test_cap_ignores_hand_placed_and_departed_legs(repo):
    # a firing for a leg no longer on the roster does not consume the cap
    root = repo(firings=[{"action": "add", "leg": "gone", "accounts": ["bybit_2"]}])
    assert _s1s2(root)["verdict"] == "FIRE"


def test_refuse_derisk_only_mandate_asked_to_add(repo):
    res = mr.resolve(LEG, "S1", "S2", "bybit_2", root=repo(), mandate_id="MD-DEMOTE-S1-OFF")
    _refused(res, "R-DERISK-ADD")


def test_demotion_moving_a_production_leg_back_to_general_paper_is_not_an_add(repo):
    # STRATEGY-STATUS-MODEL (operator 2026-10-28) REVERSES the old pin here: a production leg is OFF bybit_1, so
    # S2 -> S1 re-adds it there. That is the demotion itself (paper money), not added risk, so derisk_only does not
    # refuse it; the demotion's own evidence clauses still decide (here: no mirror-window record -> NEEDS-DATA).
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=repo(accounts=_stage2_accts()))
    assert res.get("clause") != "R-DERISK-ADD", res
    assert res["verdict"] == "NEEDS-DATA" and res["clause"] == "R-RECORD-MISSING", res


# ── refusals: the rest of the clauses ──────────────────────────────────────
def test_refuse_expectancy_not_positive(repo):
    rec = _record(LEG, LEG_CFG, folds_net=(1.0, 1.0, 1.0, -4.0))
    _refused(_s1s2(repo(records={LEG: rec})), "R-EXPECTANCY")


def test_refuse_expectancy_that_disagrees_with_net_over_n(repo):
    rec = _record(LEG, LEG_CFG)
    rec["expectancy_r_oos"] = 0.9
    _refused(_s1s2(repo(records={LEG: rec})), "R-EXPECTANCY")


def test_refuse_fee_only_record_via_b1_c3(repo):
    rec = _record(LEG, LEG_CFG)
    del rec["cost_stack"]
    _refused(_s1s2(repo(records={LEG: rec})), "R-B1-C3")


def test_refuse_post_hoc_rule_via_b1_c4(repo):
    rec = _record(LEG, LEG_CFG)
    rec["decision_rule"]["registered_at"] = "2026-09-25T00:00:00Z"
    _refused(_s1s2(repo(records={LEG: rec})), "R-B1-C4")


def test_refuse_stale_record_via_b1_identity(repo):
    rec = _record(LEG, dict(LEG_CFG, atr_stop_mult=2.0))
    _refused(_s1s2(repo(records={LEG: rec})), "R-B1-IDENTITY")


def test_refuse_mandate_in_proposed_only(repo):
    m = copy.deepcopy(MANDATES)
    moved = [x for x in m["mandates"] if x["id"] == "MD-PROMOTE-S1-S2"]
    m["mandates"] = [x for x in m["mandates"] if x["id"] != "MD-PROMOTE-S1-S2"]
    m["proposed"] = moved
    _refused(_s1s2(repo(mandates=m)), "R-MANDATE-NOT-GRANTED")


def test_refuse_mandate_without_a_grantor(repo):
    m = copy.deepcopy(MANDATES)
    for x in m["mandates"]:
        x.pop("granted_by")
    _refused(_s1s2(repo(mandates=m)), "R-MANDATE-NOT-GRANTED")


def test_refuse_mandate_without_a_stated_bar(repo):
    m = copy.deepcopy(MANDATES)
    for x in m["mandates"]:
        x.pop("bar")
    _refused(_s1s2(repo(mandates=m)), "R-MANDATE-NOT-GRANTED")


def test_refuse_blocked_mandate(repo):
    m = copy.deepcopy(MANDATES)
    for x in m["mandates"]:
        x["blocked_until"] = "D3 passes"
    _refused(_s1s2(repo(mandates=m)), "R-MANDATE-BLOCKED")


def test_needs_data_not_soaked(repo):
    # Never been on the Stage-1 soak roster at all -- absent evidence, not
    # decisive evidence.
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_1"]["strategies"].remove(LEG)
    _needs_data(_s1s2(repo(accounts=accts)), "R-NOT-SOAKED")


def test_needs_data_execution_shadow(repo):
    # #13698: ON the Stage-1 soak roster, but `execution: shadow` -- it logs
    # order packages and places no real order, so roster membership there is
    # not a soak. Must NEVER fire on this alone.
    root = repo()
    strat = yaml.safe_load((root / mr.STRATEGIES_REL).read_text())
    strat["strategies"][LEG]["execution"] = "shadow"
    (root / mr.STRATEGIES_REL).write_text(yaml.safe_dump(strat))
    res = _s1s2(root)
    _needs_data(res, "R-EXECUTION-SHADOW")
    assert "shadow" in res["detail"]


def test_refuse_promotion_on_a_divergent_r3_verdict(repo):
    res = _s1s2(repo(r3=_r3({LEG: "divergent"})))
    _refused(res, "R-COST-FIDELITY")
    assert "divergent" in res["detail"]
    assert res["evidence"]["cost_fidelity"]["verdict"] == "divergent"


def test_needs_data_promotion_on_an_inconclusive_r3_verdict(repo):
    # The CI straddles the threshold: the measurement exists and cannot decide
    # -- that is an absent decision, never a refusal.
    res = _s1s2(repo(r3=_r3({LEG: "inconclusive"})))
    _needs_data(res, "R-COST-FIDELITY")
    assert "inconclusive" in res["detail"]


def test_insufficient_n_needs_data_and_consistent_fires(repo):
    """The negative control: ONE field differs between these two runs.

    Without the FIRE half, a resolver that answered NEEDS_DATA to every
    promotion would pass the NEEDS_DATA half, which is the whole reason this
    is one test. This is also the directive's headline correction: before
    2026-09-29 `insufficient_n` FIRED on a provisional venue (see the caveat
    tests below); it must never fire on ANY venue.
    """
    assert _s1s2(repo(r3=_r3({LEG: "consistent"})))["verdict"] == "FIRE"
    res = _s1s2(repo(r3=_r3({LEG: "insufficient_n"})))
    _needs_data(res, "R-COST-FIDELITY")
    assert "insufficient_n" in res["detail"]


def test_needs_data_promotion_on_a_no_record_r3_verdict(repo):
    _needs_data(_s1s2(repo(r3=_r3({LEG: "no_record"}))), "R-COST-FIDELITY")


def test_needs_data_promotion_when_the_leg_is_absent_from_the_r3_record(repo):
    # "graded and found too few fills" and "never graded" are different facts;
    # neither is decisive, and the detail says which.
    res = _s1s2(repo(r3=_r3({EQ_LEG: "consistent"})))
    _needs_data(res, "R-COST-FIDELITY")
    assert "carries no entry" in res["detail"]


def test_needs_data_promotion_when_a_verdict_is_outside_the_rules_vocabulary(repo):
    res = _s1s2(repo(r3=_r3({LEG: "probably_fine"})))
    _needs_data(res, "R-COST-FIDELITY")
    assert "not one of" in res["detail"]


def test_needs_data_promotion_when_no_r3_record_is_committed(repo):
    res = _s1s2(repo(r3=None))
    _needs_data(res, "R-COST-FIDELITY")
    assert mr.R3_DIR_REL in res["detail"]


def test_needs_data_promotion_on_a_verdict_graded_against_a_different_record(repo):
    # The record was regenerated at 5.0 bps; R3 graded it at 3.0. The verdict
    # answers a question about a record that no longer exists -- not decisive.
    res = _s1s2(repo(r3=_r3({LEG: "consistent"}, modelled=3.0)))
    _needs_data(res, "R-COST-FIDELITY")
    assert "has since changed" in res["detail"]
    assert res["evidence"]["cost_fidelity"]["stale"]


def test_a_stale_verdict_on_a_provisional_venue_is_needs_data_not_fire(repo):
    # ⚠️ CORRECTED 2026-09-29 (operator directive, PR #13698): this used to
    # assert FIRE-with-a-caveat. A stale verdict is "no decisive measurement",
    # exactly like insufficient_n, and it must never fire either.
    res = _s1s2(repo(r3=_r3({EQ_LEG: "consistent"}, modelled=3.0)),
                leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-COST-FIDELITY")
    assert "has since changed" in res["detail"]
    assert res["evidence"]["cost_fidelity"]["stale"]
    # The provisional-venue caveat is set unconditionally in `_decide()` before
    # the cost-fidelity clause runs, so it still rides a NEEDS_DATA result.
    assert res["caveats"] == [mr.PROVISIONAL_CAVEAT]


def test_a_divergent_verdict_bites_on_a_provisional_venue_too(repo):
    # The placeholder is a FALLBACK, not an exemption: it applies only while no
    # decisive verdict exists. Before this change the provisional branch
    # returned early and never looked at a measurement at all.
    res = _s1s2(repo(r3=_r3({EQ_LEG: "divergent"})), leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-COST-FIDELITY")
    assert "divergent" in res["detail"]


def test_the_newest_dated_record_decides_and_a_pull_log_is_not_a_record(repo):
    """Regression: the producer writes three files per run into this directory.

    A bare `*.json` glob sorts `<date>__fills_pull_log.json` last and picks it.
    That is what the D3 reader this replaces actually did against the committed
    tree, and because the pull log is a JSON *list* the clause then refused with
    "cannot compare" no matter what the measurement said.
    """
    root = repo(r3=_r3({LEG: "divergent"}))            # the OLDER record
    _w(root, f"{mr.R3_DIR_REL}/2026-09-26.json", _r3({LEG: "consistent"}))
    _w(root, f"{mr.R3_DIR_REL}/2026-09-27__fills_pull_log.json",
       [{"account_id": "bybit_1", "count": 1000}])     # sorts last, is not a record
    res = _s1s2(root)
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["cost_fidelity"]["record"].endswith("2026-09-26.json")


def test_refuse_equity_record_costed_below_the_placeholder(repo):
    rec = _record(EQ_LEG, EQ_CFG, slippage=2.0)
    res = _s1s2(repo(records={EQ_LEG: rec}), leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-COST-FIDELITY")
    assert res["caveats"] == [mr.PROVISIONAL_CAVEAT]  # the caveat rides refusals too


def test_refuse_wrong_stage_account(repo):
    _refused(_s1s2(repo(), account="bybit_portfolio"), "R-ACCOUNT")


def test_refuse_account_class_drift(repo):
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_2"]["account_class"] = "paper"
    _refused(_s1s2(repo(accounts=accts)), "R-ACCOUNT")


def test_refuse_unknown_transition(repo):
    _refused(mr.resolve(LEG, "S0", "S2", "bybit_2", root=repo()), "R-TRANSITION")


def test_refuse_kill_question_is_not_a_roster_transition(repo):
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=repo(), mandate_id="MD-KILL-QUESTION")
    _refused(res, "R-TRANSITION")


def test_refuse_no_op(repo):
    _refused(_s1s2(repo(accounts=_stage2_accts())), "R-NO-OP")


def test_refuse_demotion_on_a_positive_mirror_window(repo):
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_2"]["strategies"].append(LEG)
    root = repo(accounts=accts, mirror={"leg": LEG, "n_closed": 40, "net_r_net_of_full_cost": 1.0,
                                        "source_run": "comms/mandate_evidence/runs/m.jsonl"})
    _refused(mr.resolve(LEG, "S2", "S1", "bybit_2", root=root), "R-EXPECTANCY")


def test_needs_data_demotion_without_a_mirror_record(repo):
    # The mirror window has not accrued yet -- absent evidence, not decisive.
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_2"]["strategies"].append(LEG)
    res = mr.resolve(LEG, "S2", "S1", "bybit_2", root=repo(accounts=accts))
    _needs_data(res, "R-RECORD-MISSING")


def test_s1_off_fires_on_a_divergent_verdict(repo):
    fired = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=repo(r3=_r3({LEG: "divergent"})))
    assert fired["verdict"] == "FIRE", fired
    assert fired["proposal"]["roster_remove"] == {"bybit_1": [LEG]}
    assert fired["evidence"]["cost_fidelity"]["verdict"] == "divergent"


def test_s1_off_refuses_on_a_consistent_verdict(repo):
    # `consistent` is DECISIVE: realized cost matches what was modelled, so
    # the evidence affirmatively does not support a demotion. REFUSE, not
    # NEEDS_DATA.
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=repo())
    _refused(res, "R-COST-FIDELITY")
    assert "consistent" in res["detail"]


@pytest.mark.parametrize("verdict", ["insufficient_n", "inconclusive", "no_record"])
def test_s1_off_needs_data_on_anything_that_is_not_divergent_or_consistent(repo, verdict):
    """The mandate's own `never:`: "could not measure" must not read as
    "diverged" -- and, symmetrically, must not read as "does not diverge"
    either. Under a per-leg rule "could not measure" IS `insufficient_n` /
    `inconclusive` / `no_record`, and DECIDING either way on it takes a leg
    off (or keeps it on) its soak book on the strength of a measurement that
    said it could not decide. NEEDS_DATA, never REFUSE or FIRE."""
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=repo(r3=_r3({LEG: verdict})))
    _needs_data(res, "R-COST-FIDELITY")
    assert verdict in res["detail"]


def test_s1_off_needs_data_when_there_is_no_verdict_to_read(repo):
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=repo(r3=None))
    _needs_data(res, "R-RECORD-MISSING")
    assert "not 'diverged'" in res["detail"]


def test_s1_off_needs_data_on_a_stale_verdict(repo):
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1",
                     root=repo(r3=_r3({LEG: "divergent"}, modelled=3.0)))
    _needs_data(res, "R-COST-FIDELITY")
    assert "has since changed" in res["detail"]


def test_cli_exit_codes(repo):
    root = repo()
    assert mr.main(["--leg", LEG, "--from", "S1", "--to", "S2", "--account", "bybit_2",
                    "--root", str(root)]) == 0
    assert mr.main(["--leg", LEG, "--from", "S1", "--to", "S2", "--account", "bybit_1",
                    "--root", str(root)]) == 1
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["bybit_1"]["strategies"].remove(LEG)
    root2 = repo(accounts=accts)
    assert mr.main(["--leg", LEG, "--from", "S1", "--to", "S2", "--account", "bybit_2",
                    "--root", str(root2)]) == 3


def test_the_verdict_vocabulary_matches_the_producer_that_owns_it():
    """`scripts/research/r3_cost_fidelity.py` OWNS the five verdict strings; this
    module mirrors them. A mirror with no assertion drifts silently and, worse,
    fails OPEN in one direction: a renamed verdict stops matching `R3_CONSISTENT`
    (safe, refuses) but also stops matching `R3_DIVERGENT`, so a demotion that
    should fire would quietly stop firing. Compare them instead of trusting the
    copy."""
    sys.path.insert(0, str(REPO / "scripts" / "research"))
    import r3_cost_fidelity as r3src

    assert mr.R3_VERDICTS == {r3src.CONSISTENT, r3src.DIVERGENT, r3src.INCONCLUSIVE,
                              r3src.INSUFFICIENT, r3src.NO_RECORD}
    assert (mr.R3_CONSISTENT, mr.R3_DIVERGENT) == (r3src.CONSISTENT, r3src.DIVERGENT)
    assert mr.R3_RULE_ID == r3src.RULE_ID and mr.R3_RULE_DOC == r3src.RULE_DOC


def test_the_reader_finds_a_positive_in_the_COMMITTED_r3_record():
    """RULE ONE: prove the probe can find a positive before trusting its silence.

    Every other test here grades a fixture this file wrote, so all of them would
    still pass if the committed record's shape and the reader's expectations had
    drifted apart. This one reads the real artifact. It pins the SHAPE (a dated
    record is found, a leg in it resolves to a verdict in the rule's vocabulary,
    a leg not in it does not) and deliberately NOT the verdict VALUE, which
    moves every time the measurement is re-run.
    """
    rel, doc = mr.latest_r3(REPO)
    assert rel and mr.DATED_RECORD.match(Path(rel).name), rel
    graded = sorted((doc or {}).get("per_leg") or {})
    assert graded, f"{rel} grades no legs"
    hit = mr.r3_leg_verdict(graded[0], REPO)
    assert hit["verdict"] in mr.R3_VERDICTS, hit        # the positive
    miss = mr.r3_leg_verdict("definitely_not_a_leg", REPO)
    assert miss["verdict"] is None and "carries no entry" in miss["why"]  # the negative


def test_real_repo_refuses_rather_than_crashing():
    # Against the committed tree the answer depends on what is granted; it must
    # always be a verdict with a clause, never an exception.
    res = mr.resolve(LEG, "S1", "S2", "bybit_2", root=REPO)
    assert res["verdict"] in (mr.FIRE, mr.REFUSE, mr.NEEDS_DATA) and res["clause"]
    # collapsed-state check on the real tree, not just the fixtures: data_task
    # is present-and-a-dict on NEEDS_DATA only, never on the other two.
    if res["verdict"] == mr.NEEDS_DATA:
        assert isinstance(res["data_task"], dict)
    else:
        assert res["data_task"] is None


# ── #13698: the real regression this change was written for ────────────────
def test_real_slv_trend_1h_is_live_on_the_demo_floor_so_the_shadow_clause_no_longer_applies():
    """Re-pinned 2026-10-27 (DEMO-FLOOR RULE, operator rule relayed by the manager).

    This test used to assert the REAL `slv_trend_1h` was `execution: shadow` and that the resolver answered
    NEEDS_DATA / R-EXECUTION-SHADOW (the #13698 regression). The demo-floor rule put the leg live on the paper
    floor, so that premise is gone BY DECISION, not by drift. The shadow-clause regression itself is still
    pinned, hermetically, by `test_the_slv_shape_reproduced_in_a_fixture` below; this test now pins the new
    premise on the real tree so a silent flip back is loud.
    """
    strategies = (mr._yaml(REPO, mr.STRATEGIES_REL) or {}).get("strategies") or {}
    cfg = strategies.get("slv_trend_1h") or {}
    assert str(cfg.get("execution", "live")).strip().lower() == "live"
    res = mr.resolve("slv_trend_1h", "S1", "S2", "alpaca_live", root=REPO)
    assert res["clause"] != "R-EXECUTION-SHADOW", res


def test_the_slv_shape_reproduced_in_a_fixture(repo):
    """The same case as above, but hermetic -- pinned to a fixture rather than
    to live repo state, so it survives whatever happens to the real roster."""
    root = repo(records={LEG: _record(LEG, LEG_CFG), EQ_LEG: _record(EQ_LEG, EQ_CFG),
                         SLV_LEG: _record(SLV_LEG, SLV_CFG)})
    strat = yaml.safe_load((root / mr.STRATEGIES_REL).read_text())
    strat["strategies"][SLV_LEG] = SLV_CFG
    (root / mr.STRATEGIES_REL).write_text(yaml.safe_dump(strat))
    accts = yaml.safe_load((root / mr.ACCOUNTS_REL).read_text())
    accts["accounts"]["alpaca_paper"]["strategies"].append(SLV_LEG)
    (root / mr.ACCOUNTS_REL).write_text(yaml.safe_dump(accts))
    res = mr.resolve(SLV_LEG, "S1", "S2", "alpaca_live", root=root)
    _needs_data(res, "R-EXECUTION-SHADOW")


# ── needs_data_pipeline_item() / file_needs_data() ──────────────────────────
def test_needs_data_pipeline_item_validates(repo):
    res = _s1s2(repo(), leg=EQ_LEG, account="alpaca_live")  # insufficient_n
    assert res["verdict"] == mr.NEEDS_DATA
    item = mr.needs_data_pipeline_item(res, "session_TESTFIXTURE")
    pipeline.validate(item)  # raises PipelineError if malformed
    assert item["due_when"]["kind"] == "observation"
    assert "insufficient_n" in item["what"]
    assert res["clause"] in item["what"] and res["mandate"] in item["what"]
    assert item["origin"]["rerun"].startswith("python3 scripts/ops/mandate_resolver.py")
    assert item["state"] == "queued"


def test_needs_data_pipeline_item_refuses_a_fire_result(repo):
    res = _s1s2(repo())
    assert res["verdict"] == mr.FIRE
    with pytest.raises(ValueError, match="not a NEEDS_DATA result"):
        mr.needs_data_pipeline_item(res, "session_TESTFIXTURE")


def test_file_needs_data_appends_a_readable_item(tmp_path, repo):
    res = _s1s2(repo(accounts={**ACCOUNTS, "accounts": {
        **ACCOUNTS["accounts"],
        "bybit_1": _acct("paper", "bybit", ["l1", "l2"]),  # LEG removed -> not soaked
    }}))
    _needs_data(res, "R-NOT-SOAKED")
    store = tmp_path / "pipeline"
    filed = mr.file_needs_data(res, "session_TESTFIXTURE", store=store)
    log = pipeline.read_log(store)
    assert filed["id"] in log.items
    assert log.items[filed["id"]]["what"] == filed["what"]


# ── R-AFFORD: can the Stage-2 account size the leg at all? ──────────────────
# PI-20260928-E8Y3BGBS-0003. On 2026-09-28 the armed MD-PROMOTE-S1-S2 FIREd
# gld_pullback_1h onto alpaca_live, a ~$194 whole-share cash book, with one GLD
# share at ~$393. The clause re-sizes the leg's committed setups through the
# live sizer (RiskManager.position_size) at the account's measured equity.

GLD_LIKE = {EQ_LEG: [{"symbol": "GLD", "entry_time": f"2026-09-{d:02d} 17:00:00+00:00",
                      "direction": "long" if d % 2 else "short", "entry": 393.01,
                      "sl": 390.23 if d % 2 else 395.79, "confidence": 1.0}
                     for d in range(1, 11)]}
EQ_R3 = {EQ_LEG: {"verdict": "consistent", "from_account": "alpaca_live", "basis": "market"}}


def test_afford_refuses_a_leg_whose_one_share_exceeds_the_account(repo):
    """The 2026-09-28 fire, reproduced: FIRE on a funded book (control), REFUSE
    at the $123.45 measured on alpaca_live 2026-09-30T05:36Z. One field differs."""
    ok = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3)), leg=EQ_LEG, account="alpaca_live")
    assert ok["verdict"] == "FIRE", ok
    assert ok["evidence"]["affordability"]["setups_sized"] == 10
    res = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3),
                     snapshots={"bybit_2": 100_000.0, "alpaca_live": 123.45}),
                leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-AFFORD")
    assert "0 of 10" in res["detail"] and "whole-unit" in res["detail"]
    assert res["evidence"]["affordability"]["ref_price"] == 393.01


def test_afford_is_decided_before_cost_fidelity(repo):
    """An unaffordable leg must not come back NEEDS_DATA "collect more fills"."""
    res = _s1s2(repo(setups=GLD_LIKE, r3=_r3({EQ_LEG: "insufficient_n"}),
                     snapshots={"bybit_2": 100_000.0, "alpaca_live": 123.45}),
                leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-AFFORD")


def test_afford_counts_only_directions_the_account_permits(repo):
    """side_filter: long on alpaca_live -- an all-short leg never trades there."""
    accts = copy.deepcopy(ACCOUNTS)
    accts["accounts"]["alpaca_live"]["side_filter"] = "long"
    shorts = {EQ_LEG: [dict(r, direction="short", sl=510.0) for r in SETUPS[EQ_LEG]]}
    res = _s1s2(repo(accounts=accts, setups=shorts, r3=_r3(EQ_R3)),
                leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-AFFORD")
    assert "side_filter:long" in res["detail"]
    mixed = _s1s2(repo(accounts=accts, r3=_r3(EQ_R3)), leg=EQ_LEG, account="alpaca_live")
    assert mixed["verdict"] == "FIRE", mixed
    assert mixed["evidence"]["affordability"]["setups_permitted"] == 5


def test_afford_reprices_old_setups_to_the_latest_committed_price(repo):
    """A cheap 2025 setup is not evidence the leg is affordable today."""
    old_cheap = [dict(r, entry=150.0, sl=148.0 if r["direction"] == "long" else 152.0,
                      entry_time="2025-01-01 00:00:00+00:00") for r in GLD_LIKE[EQ_LEG][:-1]]
    rows = {EQ_LEG: old_cheap + GLD_LIKE[EQ_LEG][-1:]}
    res = _s1s2(repo(setups=rows, r3=_r3(EQ_R3),
                     snapshots={"bybit_2": 100_000.0, "alpaca_live": 123.45}),
                leg=EQ_LEG, account="alpaca_live")
    _refused(res, "R-AFFORD")


@pytest.mark.parametrize("snap", [
    None,                                              # never measured
    {"account_id": "alpaca_live", "captured_at": "2026-01-01T00:00:00+00:00",
     "equity_usd": 1e6},                               # stale
    {"account_id": "alpaca_live", "captured_at": None, "equity_usd": 1e6},
    {"account_id": "bybit_2", "captured_at": "2099-01-01T00:00:00+00:00",
     "equity_usd": 1e6},                               # another account's reading
])
def test_afford_needs_data_when_equity_is_not_measured(repo, snap):
    snaps = {"bybit_2": 100_000.0}
    if snap is not None:
        snaps["alpaca_live"] = snap
    res = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3), snapshots=snaps),
                leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-AFFORD")
    assert "broker_account_status?account_id=alpaca_live" in res["data_task"]["what"]


def test_afford_on_the_real_committed_gld_record(tmp_path):
    """The real 2026-09-28 gld_pullback_1h record, source_run, mandates and
    accounts from THIS tree, with alpaca_live at its measured $123.45 (fresh
    timestamp, so the test does not rot as the committed snapshot ages)."""
    import shutil
    leg = "gld_pullback_1h"
    rec = json.loads((REPO / mr.EVIDENCE_DIR_REL / f"{leg}.json").read_text())
    for rel in (mr.MANDATES_REL, mr.ACCOUNTS_REL, mr.STRATEGIES_REL,
                f"{mr.EVIDENCE_DIR_REL}/{leg}.json", rec["source_run"]):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, tmp_path / rel)
    # MD-S1-CUT-ON-STAGE0-FAIL took the leg off alpaca_paper on 2026-10-05 (on this
    # very R-AFFORD verdict); re-roster it in the COPY so the clause is still reached.
    accts = yaml.safe_load((tmp_path / mr.ACCOUNTS_REL).read_text())
    soak = accts["accounts"]["alpaca_paper"]["strategies"]
    if leg not in soak:
        soak.append(leg)
    _w(tmp_path, mr.ACCOUNTS_REL, accts, as_yaml=True)
    _w(tmp_path, f"{mr.ACCOUNT_SNAPSHOT_DIR_REL}/alpaca_live.json",
       _snapshot("alpaca_live", 123.45))
    # The 2026-10-15 amendment (bar.soak_passed) checks the mechanical soak BEFORE
    # affordability; give the COPY a passed contract so R-AFFORD is still reached.
    _w(tmp_path, mr.SOAKS_REL, {"soaks": [{
        "id": f"SOAK-stage1-alpaca_paper-{leg}",
        "disposition": {"verdict": "PASS", "trades": ["fixture"],
                        "decided_at": "2026-10-15T00:00:00Z"}}]})
    res = mr.resolve(leg, "S1", "S2", "alpaca_live", root=tmp_path)
    _refused(res, "R-AFFORD")
    aff = res["evidence"]["affordability"]
    assert aff["setups_sized"] == 0 and aff["setups_permitted"] > 0
    assert aff["ref_price"] > 123.45


_DIAG_ALPACA = {"captured_at": "2026-09-30T05:36:08.978715+00:00",
                "requested_account_id": "alpaca_live",
                "accounts": [{"account_id": "alpaca_live", "exchange": "alpaca", "error": None,
                              "status_flags": {"shorting_enabled": False, "capacity": {
                                  "multiplier": "1", "buying_power": "123.45",
                                  "cash": "123.45", "equity": "123.45"}}}]}


def test_snapshot_writer_commits_no_balance(repo):
    """Manager 2026-11-01: a committed balance is a rule violation in this public repo. The writer commits the
    per-leg answer of the resolver's own sizer; no equity / buying power / cash key and no dollar figure."""
    import snapshot_account_for_mandate as snapw
    root = repo(setups=GLD_LIKE, r3=_r3(EQ_R3))
    snap = snapw.build(_DIAG_ALPACA, "alpaca_live", root, legs=[EQ_LEG])
    text = json.dumps(snap)
    assert not any(k in snap for k in ("equity_usd", "buying_power_usd", "cash_usd"))
    assert "123.45" not in text and snap["balance_committed"] is False
    assert snap["schema"] == mr.AFFORD_SNAPSHOT_SCHEMA and snap["captured_at"] == _DIAG_ALPACA["captured_at"]
    ans = snap["legs"][EQ_LEG]
    assert ans["setups_sized"] == 0 and ans["affordable"] is False and ans["refuse"]
    bad = copy.deepcopy(_DIAG_ALPACA)
    bad["accounts"][0]["status_flags"]["capacity"] = {}
    bad["accounts"][0]["available_margin"] = {"could_not_look": True}
    with pytest.raises(SystemExit):
        snapw.build(bad, "alpaca_live", root, legs=[EQ_LEG])   # never writes an answer it did not compute


def _v2(account, legs_answers, age_days=0.0):
    from datetime import datetime, timedelta, timezone
    ts = datetime.now(timezone.utc) - timedelta(days=age_days)
    return {"account_id": account, "captured_at": ts.isoformat(), "schema": mr.AFFORD_SNAPSHOT_SCHEMA,
            "balance_committed": False, "legs": legs_answers}


def _answer_for(root, leg, equity):
    return mr.affordability_answer(leg, "alpaca_live", equity, equity, root=root)


def test_afford_v2_answer_matches_the_balance_path(repo):
    """The committed per-leg answer reaches the same verdict the balance path does, both ways."""
    for equity, want in ((1e6, "FIRE"), (123.45, mr.REFUSE)):
        root = repo(setups=GLD_LIKE, r3=_r3(EQ_R3))
        legacy = _s1s2(root, leg=EQ_LEG, account="alpaca_live")  # default fixture: 100k equity
        ans = _answer_for(root, EQ_LEG, equity)
        _w(root, f"{mr.ACCOUNT_SNAPSHOT_DIR_REL}/alpaca_live.json", _v2("alpaca_live", {EQ_LEG: ans}))
        res = _s1s2(root, leg=EQ_LEG, account="alpaca_live")
        assert res["verdict"] == want, res
        assert legacy["verdict"] == "FIRE"
        if want == mr.REFUSE:
            assert "123.45" not in res["detail"]


@pytest.mark.parametrize("mutate,why", [
    (lambda a: {}, "no affordability answer"),
    (lambda a: {EQ_LEG: dict(a, config_fingerprint="sha256:other")}, "another record"),
    (lambda a: {EQ_LEG: dict(a, source_run="comms/other.jsonl")}, "another record"),
    (lambda a: {EQ_LEG: dict(a, setups_sized="many")}, "malformed"),
])
def test_afford_v2_answer_missing_or_for_another_record_is_needs_data(repo, mutate, why):
    root = repo(setups=GLD_LIKE, r3=_r3(EQ_R3))
    ans = _answer_for(root, EQ_LEG, 1e6)
    _w(root, f"{mr.ACCOUNT_SNAPSHOT_DIR_REL}/alpaca_live.json", _v2("alpaca_live", mutate(ans)))
    res = _s1s2(root, leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-AFFORD")
    assert why in res["detail"], res["detail"]


def test_afford_v2_stale_snapshot_is_needs_data(repo):
    root = repo(setups=GLD_LIKE, r3=_r3(EQ_R3))
    ans = _answer_for(root, EQ_LEG, 1e6)
    _w(root, f"{mr.ACCOUNT_SNAPSHOT_DIR_REL}/alpaca_live.json", _v2("alpaca_live", {EQ_LEG: ans}, age_days=9))
    _needs_data(_s1s2(root, leg=EQ_LEG, account="alpaca_live"), "R-AFFORD")


def test_no_balance_redacts_money_figures():
    t = mr._no_balance("0 of 5 size on alpaca_live (equity $123.45, buying power $123.45, whole-unit venue) at 393.01")
    assert "123.45" not in t and "393.01" in t


def test_committed_snapshots_carry_no_balance():
    """Every committed account snapshot in THIS tree is schema 2 with no balance key."""
    for p in sorted((REPO / mr.ACCOUNT_SNAPSHOT_DIR_REL).glob("*.json")):
        d = json.loads(p.read_text())
        assert d.get("balance_committed") is False, p
        assert not any(k in d for k in ("equity_usd", "buying_power_usd", "cash_usd")), p


def test_afford_rejects_a_future_dated_snapshot(repo):
    """A captured_at ahead of now would have a negative age and never go stale."""
    snap = _snapshot("alpaca_live", 1e6, age_days=-2)
    res = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3),
                     snapshots={"bybit_2": 100_000.0, "alpaca_live": snap}),
                leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-AFFORD")
    assert "future" in res["detail"]
    # Within the 1h skew allowance it is still a reading (positive control).
    ok = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3),
                    snapshots={"bybit_2": 100_000.0,
                               "alpaca_live": _snapshot("alpaca_live", 1e6, age_days=-0.5 / 24)}),
               leg=EQ_LEG, account="alpaca_live")
    assert ok["verdict"] == "FIRE", ok


@pytest.mark.parametrize("field", ["equity_usd", "buying_power_usd"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_afford_rejects_non_finite_equity(repo, field, bad):
    """json accepts NaN/Infinity; an infinite equity would size anything."""
    snap = _snapshot("alpaca_live", 1e6)
    snap[field] = bad
    res = _s1s2(repo(setups=GLD_LIKE, r3=_r3(EQ_R3),
                     snapshots={"bybit_2": 100_000.0, "alpaca_live": snap}),
                leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-AFFORD")


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_afford_needs_data_on_a_non_finite_setup_confidence(repo, bad):
    """PI-20260930-MGR01HYQ-0001: an unreadable confidence used to default to
    1.0 and size at full risk. Present-but-non-finite is NEEDS_DATA; a MISSING
    confidence keeps the documented 1.0 default (positive control)."""
    rows = {EQ_LEG: [dict(r, confidence=bad) for r in GLD_LIKE[EQ_LEG]]}
    res = _s1s2(repo(setups=rows, r3=_r3(EQ_R3)), leg=EQ_LEG, account="alpaca_live")
    _needs_data(res, "R-AFFORD")
    assert "confidence" in res["detail"]
    missing = {EQ_LEG: [{k: v for k, v in r.items() if k != "confidence"}
                        for r in GLD_LIKE[EQ_LEG]]}
    ok = _s1s2(repo(setups=missing, r3=_r3(EQ_R3)), leg=EQ_LEG, account="alpaca_live")
    assert ok["verdict"] == "FIRE", ok


# ── MD-S1-CUT-ON-STAGE0-FAIL ────────────────────────────────────────────────
# Same discipline as above: one passing (FIRE) fixture, each test breaks one thing.
CUT_ID = "MD-S1-CUT-ON-STAGE0-FAIL"
CUT_LEG = "eth_pullback_2h"
CUT_CFG = {"enabled": True, "execution": "live", "timeframe": "2h", "symbols": ["ETHUSDT"]}
CUT_BAR = {"min_n_closed": 30, "expectancy_gt": 0, "fold_majority": True, "affordability": True,
           "soak_states": ["passed", "mechanical_fail"], "soak_snapshot_max_age_days": 7}


def _cut_mandates(**over):
    m = {"id": CUT_ID, "grants": "x", "direction": "derisk_only", "granted_by": "operator",
         "granted_at": "2026-10-04", "scope_accounts": ["bybit_1", "alpaca_paper"],
         "bar": dict(CUT_BAR)}
    m.update(over)
    return {"mandates": MANDATES["mandates"] + [m], "proposed": []}


def _cut_accounts(extra_on=None):
    a = copy.deepcopy(ACCOUNTS)
    a["accounts"]["bybit_1"]["strategies"].append(CUT_LEG)
    if extra_on:
        a["accounts"][extra_on]["strategies"].append(CUT_LEG)
    return a


def _soak_snap(state="passed", *, age_days=0.0, leg=CUT_LEG, account="bybit_1"):
    from datetime import datetime, timedelta, timezone
    ts = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat()
    return {"captured_at": ts, "source": "test",
            "soaks": [{"id": f"SOAK-stage1-{account}-{leg}", "leg": leg, "state": state,
                       "progress": "38/10 closes"}]}


@pytest.fixture
def cut_repo(repo):
    def build(*, record=None, mandates=None, accounts=None, soak=..., execution="live",
              snapshots=None):
        root = repo(mandates=mandates or _cut_mandates(), accounts=accounts or _cut_accounts(),
                    records={LEG: _record(LEG, LEG_CFG), EQ_LEG: _record(EQ_LEG, EQ_CFG)},
                    snapshots=snapshots)
        cfg = dict(CUT_CFG, execution=execution)
        _w(root, mr.STRATEGIES_REL, {"strategies": {LEG: LEG_CFG, EQ_LEG: EQ_CFG, CUT_LEG: cfg}},
           as_yaml=True)
        rec = record if record is not None else _record(
            CUT_LEG, CUT_CFG, n=62, folds_net=(-1.0, -0.5, 0.9, -1.1))
        _w(root, f"{mr.EVIDENCE_DIR_REL}/{CUT_LEG}.json", rec)
        (root / rec["source_run"]).parent.mkdir(parents=True, exist_ok=True)
        (root / rec["source_run"]).write_text("{}\n")
        if soak is ...:
            soak = _soak_snap()
        if soak is not None:
            _w(root, f"{mr.SOAK_SNAPSHOT_DIR_REL}/2026-10-04.json", soak)
        return root
    return build


def _cut(root, account="bybit_1", leg=CUT_LEG):
    return mr.resolve(leg, "S1", "OFF", account, root=root, mandate_id=CUT_ID)


def test_cut_fires_on_a_failing_record_after_a_complete_soak(cut_repo):
    res = _cut(cut_repo())
    assert res["verdict"] == "FIRE", res
    assert res["proposal"]["roster_remove"] == {"bybit_1": [CUT_LEG]}
    assert res["proposal"]["roster_add"] == {}
    clauses = {f["clause"] for f in res["evidence"]["stage0_failures"]}
    assert clauses == {"R-CUT-EXPECTANCY", "R-CUT-FOLDS"}
    assert res["evidence"]["soak"]["state"] == "passed"


def test_cut_fires_on_a_mechanically_failed_soak(cut_repo):
    assert _cut(cut_repo(soak=_soak_snap("mechanical_fail")))["verdict"] == "FIRE"


def test_cut_fires_on_folds_alone_and_on_n_alone(cut_repo):
    folds = _record(CUT_LEG, CUT_CFG, n=62, folds_net=(3.0, 2.0, -0.5, -0.4))  # 2/4, net > 0
    res = _cut(cut_repo(record=folds))
    assert res["verdict"] == "FIRE" and \
        [f["clause"] for f in res["evidence"]["stage0_failures"]] == ["R-CUT-FOLDS"]
    small = _record(CUT_LEG, CUT_CFG, n=18)  # passing record, n below the floor
    res = _cut(cut_repo(record=small))
    assert res["verdict"] == "FIRE" and \
        [f["clause"] for f in res["evidence"]["stage0_failures"]] == ["R-CUT-N"]


def test_cut_fires_on_a_failing_registered_rule(cut_repo):
    rec = _record(CUT_LEG, CUT_CFG, n=62)
    rec["decision_rule"]["verdict"] = "fail"
    res = _cut(cut_repo(record=rec))
    assert res["verdict"] == "FIRE"
    assert [f["clause"] for f in res["evidence"]["stage0_failures"]] == ["R-CUT-RULE"]


def test_cut_refuses_when_the_record_passes(cut_repo):
    # A passing record whose committed setups size on the Stage-2 account.
    rec = _record(CUT_LEG, CUT_CFG, n=62)
    root = cut_repo(record=rec)
    (root / rec["source_run"]).write_text(json.dumps(
        {"symbol": "ETHUSDT", "entry_time": "2026-09-01 00:00:00+00:00", "direction": "long",
         "entry": 4000.0, "sl": 3900.0, "confidence": 1.0}) + "\n")
    _refused(_cut(root), "R-STAGE0-PASSES")
    # ...and one with no setups to size is not "unaffordable": NEEDS-DATA.
    _needs_data(_cut(cut_repo(record=rec)), "R-CUT-AFFORD")


def test_cut_refuses_a_leg_also_on_a_real_money_or_mirror_roster(cut_repo):
    for acct in ("bybit_2", "bybit_portfolio"):
        _refused(_cut(cut_repo(accounts=_cut_accounts(extra_on=acct))), "R-REAL-MONEY")


def test_cut_refuses_outside_scope_accounts(cut_repo):
    root = cut_repo(mandates=_cut_mandates(scope_accounts=["alpaca_paper"]))
    _refused(_cut(root), "R-ACCOUNT")


def test_cut_refuses_a_shadow_leg(cut_repo):
    _refused(_cut(cut_repo(execution="shadow")), "R-EXECUTION-SHADOW")


def test_cut_refuses_when_not_granted(cut_repo):
    root = cut_repo(mandates={"mandates": MANDATES["mandates"], "proposed": []})
    _refused(_cut(root), "R-MANDATE-NOT-GRANTED")


def test_cut_refuses_any_other_transition(cut_repo):
    res = mr.resolve(CUT_LEG, "S2", "S1", "bybit_2", root=cut_repo(), mandate_id=CUT_ID)
    assert res["verdict"] == "REFUSE", res


@pytest.mark.parametrize("soak", [None, _soak_snap("awaiting_first_trade"), _soak_snap("in_progress"),
                                  _soak_snap("unknown"), _soak_snap(age_days=8),
                                  _soak_snap(leg="other_leg")])
def test_cut_needs_data_unless_the_soak_is_complete_and_fresh(cut_repo, soak):
    _needs_data(_cut(cut_repo(soak=soak)), "R-SOAK-INCOMPLETE")


def test_cut_needs_data_on_a_record_that_is_not_decisive(cut_repo):
    fee_only = _record(CUT_LEG, CUT_CFG, n=62, folds_net=(-1.0, -0.5, 0.9, -1.1))
    fee_only["cost_stack"] = {"fees": 7.5}
    _needs_data(_cut(cut_repo(record=fee_only)), "R-B1-C3")
    stale = _record(CUT_LEG, dict(CUT_CFG, atr_stop_mult=9.0), n=62,
                    folds_net=(-1.0, -0.5, 0.9, -1.1))
    _needs_data(_cut(cut_repo(record=stale)), "R-B1-IDENTITY")


def test_cut_afford_fires_only_when_stage2_sizes_nothing(cut_repo):
    rec = _record(CUT_LEG, CUT_CFG, n=62)  # passes every other clause
    rec["source_run"] = f"comms/strategy_evidence/runs/x/{CUT_LEG}__trades.jsonl"
    root = cut_repo(record=rec, snapshots={"bybit_2": 0.01, "alpaca_live": 100_000.0})
    (root / rec["source_run"]).write_text("".join(json.dumps(
        {"symbol": "ETHUSDT", "entry_time": f"2026-09-{d:02d} 00:00:00+00:00", "direction": "long",
         "entry": 4000.0, "sl": 3900.0, "confidence": 1.0}) + "\n" for d in range(1, 6)))
    res = _cut(root)
    assert res["verdict"] == "FIRE", res
    assert [f["clause"] for f in res["evidence"]["stage0_failures"]] == ["R-CUT-AFFORD"]


# ── MD-PROMOTE-S1-S2 amendment (proposed 2026-10-15, SOAK-REDEFINE) ────────
# Switched on by bar.soak_passed + bar.cost_basis: venue_symbol. The resolver
# code is DORMANT until the granted entry carries those fields.
AMENDED = {"mandates": [
    _mandate("MD-PROMOTE-S1-S2", "add_risk",
             bar=dict(BAR, soak_passed=True, cost_basis=mr.COST_BASIS_VENUE_SYMBOL,
                      soak_snapshot_max_age_days=7)),
], "proposed": []}
SOAK_ID = f"SOAK-stage1-bybit_1-{LEG}"


def _soaks(passed=True):
    c = {"id": SOAK_ID, "leg": LEG, "account": "bybit_1", "kind": "stage1"}
    if passed:
        c["disposition"] = {"verdict": "PASS", "decided_at": "2026-10-15", "trades": [1, 2],
                            "evidence": ["comms/research/soak_mechanics/2026-10-15.json"], "reason": "r"}
    return {"soaks": [c]}


def _rows(real=(1.0, 1.5, 0.5, 1.2, 0.8, 1.1, 0.9, 1.3, 0.7, 1.0), paper=(), symbol="ADAUSDT"):
    out = []
    for cls, vals in (("real_money", real), ("paper", paper)):
        for side in ("entry", "exit"):
            out += [{"venue": "bybit_perps", "symbol": symbol, "account_class": cls, "side": side,
                     "bps": v} for v in vals]
    return "".join(json.dumps(r) + "\n" for r in out)


def _amended_repo(repo, *, passed=True, rows=None, r3_leg="insufficient_n"):
    root = repo(mandates=AMENDED, r3=_r3({LEG: r3_leg}))
    _w(root, mr.SOAKS_REL, _soaks(passed))
    (root / R3_DATED.replace(".json", "__rows.jsonl")).write_text(rows if rows is not None else _rows())
    return root


def test_amended_promotion_fires_on_a_passed_soak_and_a_consistent_venue_cost(repo):
    # The per-leg R3 verdict reads insufficient_n: under the amendment it is
    # monitoring and gates nothing; the venue's pooled cost for ADAUSDT decides.
    res = _s1s2(_amended_repo(repo))
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["soak"]["state"] == "passed"
    assert res["evidence"]["cost_fidelity"]["basis"] == "market"


def test_amended_promotion_needs_data_until_the_mechanical_soak_passes(repo):
    _needs_data(_s1s2(_amended_repo(repo, passed=False)), "R-SOAK-NOT-PASSED")


def test_amended_promotion_refuses_a_divergent_venue_cost(repo):
    _refused(_s1s2(_amended_repo(repo, rows=_rows(real=tuple(20.0 + i / 10 for i in range(10))))),
             "R-COST-FIDELITY")


def test_amended_promotion_uses_paper_fills_when_real_money_is_below_the_floor(repo):
    res = _s1s2(_amended_repo(repo, rows=_rows(real=(1.0, 2.0), paper=(1.0, 1.5, 0.5, 1.2, 0.8,
                                                                           1.1, 0.9, 1.3, 0.7, 1.0))))
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["cost_fidelity"]["basis"] == "simulator"


def test_amended_promotion_needs_data_when_the_venue_has_too_few_fills(repo):
    _needs_data(_s1s2(_amended_repo(repo, rows=_rows(real=(1.0,)))), "R-COST-FIDELITY")


def test_the_unamended_mandate_still_reads_the_per_leg_verdict(repo):
    # Dormant until granted: without the bar fields the per-leg R3 clause decides.
    root = _amended_repo(repo)
    _w(root, mr.MANDATES_REL, MANDATES, as_yaml=True)
    _needs_data(_s1s2(root), "R-COST-FIDELITY")


# ── R-HOLDOUT (operator decision 2026-10-16, "Require holdout") ────────────
# Planted/clean pairs over ONE valid confirmation: each planted test breaks
# exactly one thing in it. The clean controls (FIRE on both promotions) are what
# stop a resolver that answers NEEDS-DATA to everything from passing them all.
HBAR = {**BAR, "holdout_required": True, "holdout_min_n": 25}
H_MANDATES = {"mandates": [
    _mandate("MD-PROMOTE-S0-S1", "add_risk", bar=dict(HBAR)),
    _mandate("MD-PROMOTE-S1-S2", "add_risk", bar=dict(HBAR)),
    _mandate("MD-DEMOTE-S2-S1", "derisk_only"),
    _mandate("MD-DEMOTE-S1-OFF", "derisk_only"),
], "proposed": []}
H_SRC = "comms/research/RQ-HOLDOUT-TEST/1/verdict.json"


def _hc(cfg=LEG_CFG, **over):
    hc = {"verdict": "confirmed", "research_unit": "RQ-HOLDOUT-TEST",
          "decision_rule": {"id": "RULE-HOLDOUT-TEST", "registered_at": "2026-10-16",
                            "registered_before_run": True},
          "selected_config_fingerprint": mr.b1.config_fingerprint(cfg), "selected_from": 9,
          "evaluations_on_holdout": 1,
          "discovery": {"start": "2020-10-15 00:00:00+00:00", "end": "2025-03-01 00:00:00+00:00"},
          "holdout": {"start": "2025-03-02 00:00:00+00:00", "end": "2026-10-15 00:00:00+00:00",
                      "share": 0.25},
          "n_holdout": 40, "net_r_holdout": 6.0, "expectancy_r_holdout": 0.15,
          "cost_stack": {"fees": 7.5, "slippage": 3.0, "funding": 1.0},
          "source_run": H_SRC}
    hc.update(over)
    return hc


def _h_repo(repo, hc=..., *, s0s1=False):
    rec = _record(LEG, LEG_CFG)
    if hc is ...:
        hc = _hc()
    if hc is not None:
        rec[mr.HOLDOUT_FIELD] = hc
    kw = {}
    if s0s1:
        kw["accounts"] = {"accounts": {**ACCOUNTS["accounts"],
                                       "bybit_1": _acct("paper", "bybit", ["l1", "l2", "l3"])}}
    root = repo(mandates=H_MANDATES, records={LEG: rec, EQ_LEG: _record(EQ_LEG, EQ_CFG)}, **kw)
    _w(root, H_SRC, {"verdict": "pass"})
    return root


def _plant_unit(root, leg=LEG, uid="RQ-20261016-hold-01"):
    _w(root, f"{mr.QUEUE_DIR_REL}/{uid}.yaml",
       {"id": uid, "status": "queued", "holdout_rerun": {"leg": leg}}, as_yaml=True)


def test_holdout_clean_confirmation_fires_s1_s2(repo):
    res = _s1s2(_h_repo(repo))
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["holdout"]["passed"] is True


def test_holdout_clean_confirmation_fires_s0_s1(repo):
    res = mr.resolve(LEG, "S0", "S1", "bybit_1", root=_h_repo(repo, s0s1=True))
    assert res["verdict"] == "FIRE", res


@pytest.mark.parametrize("frm,to,account", [("S1", "S2", "bybit_2"), ("S0", "S1", "bybit_1")])
def test_holdout_absent_is_needs_data_naming_the_unit_never_refuse(repo, frm, to, account):
    root = _h_repo(repo, hc=None, s0s1=(frm == "S0"))
    _plant_unit(root)
    res = mr.resolve(LEG, frm, to, account, root=root)
    _needs_data(res, mr.HOLDOUT_CLAUSE)
    assert res["verdict"] != mr.REFUSE
    assert res["data_task"]["research_unit"] == "RQ-20261016-hold-01"
    assert "RQ-20261016-hold-01" in res["data_task"]["what"]
    item = mr.needs_data_pipeline_item(res, "session_test")
    assert "R-HOLDOUT" in item["what"] and item["origin"]["rerun"]


def test_holdout_absent_without_a_unit_says_author_one(repo):
    res = _s1s2(_h_repo(repo, hc=None))
    _needs_data(res, mr.HOLDOUT_CLAUSE)
    assert res["data_task"]["research_unit"] is None
    assert "author and run a holdout re-run unit" in res["data_task"]["what"]


def test_a_unit_for_another_leg_is_not_named(repo):
    root = _h_repo(repo, hc=None)
    _plant_unit(root, leg="some_other_leg")
    assert _s1s2(root)["data_task"]["research_unit"] is None


# PI-20261101-RXABACKP-0003 (operator 2026-11-01 ~11:47Z "Yes, and fix the bug (Rec.)"): a MEASURED zero venue
# fee (a commission-free venue in config/instruments.yaml) is a full cost stack; an unknown venue's zero is not.
def test_holdout_zero_fee_on_a_measured_commission_free_venue_fires(repo, monkeypatch):
    monkeypatch.setattr(mr, "_venue_fee_bps", lambda symbol: 0.0)
    res = _s1s2(_h_repo(repo, hc=_hc(cost_stack={"fees": 0.0, "slippage": 5.0, "funding": 0.0})))
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["holdout"]["venue_fee_bps"] == 0.0


@pytest.mark.parametrize("venue_fee", [None, 11.0])
def test_holdout_zero_fee_on_an_unknown_or_charging_venue_is_needs_data(repo, monkeypatch, venue_fee):
    monkeypatch.setattr(mr, "_venue_fee_bps", lambda symbol: venue_fee)
    res = _s1s2(_h_repo(repo, hc=_hc(cost_stack={"fees": 0.0, "slippage": 5.0, "funding": 0.0})))
    _needs_data(res, mr.HOLDOUT_CLAUSE)
    assert "full stack" in res["detail"], res["detail"]


def test_venue_fee_reads_the_real_instrument_config():
    assert mr._venue_fee_bps("TQQQ") == 0.0          # Alpaca ETF: commission-free venue, measured zero
    assert mr._venue_fee_bps("BTCUSDT") == 11.0      # bybit:linear measured fee
    assert mr._venue_fee_bps("NOT-A-SYMBOL") is None  # unknown venue is never read as zero
    assert mr._venue_fee_bps(None) is None


@pytest.mark.parametrize("over,why", [
    ({"evaluations_on_holdout": 2}, "evaluations_on_holdout"),
    ({"evaluations_on_holdout": 0}, "evaluations_on_holdout"),
    ({"verdict": "no_discovery", "evaluations_on_holdout": 1}, "evaluations_on_holdout"),
    ({"decision_rule": {"id": "R", "registered_before_run": False}}, "registered before the run"),
    ({"source_run": "comms/research/nope/verdict.json"}, "not a committed file"),
    ({"cost_stack": {"fees": 0.0, "slippage": 3.0, "funding": 1.0}}, "full stack"),
    ({"cost_stack": {"fees": 7.5, "funding": 1.0}}, "full stack"),
    ({"holdout": {"start": "2025-02-01 00:00:00+00:00", "end": "2026-10-15"}}, "not disjoint"),
    ({"selected_config_fingerprint": "deadbeef"}, "unconfirmed"),
    ({"verdict": "looks_good"}, "verdict"),
    ({"verdict": "underpowered", "n_holdout": 12, "net_r_holdout": 3.0,
      "expectancy_r_holdout": 0.25}, "below the floor"),
    ({"n_holdout": 24, "net_r_holdout": 2.4, "expectancy_r_holdout": 0.1}, "below the floor"),
    ({"expectancy_r_holdout": 0.9}, "disagrees with itself"),
    ({"verdict": "insufficient_discovery", "evaluations_on_holdout": 0,
      "selected_config_fingerprint": None}, "too few discovery trades"),
])
def test_holdout_planted_invalid_or_thin_is_needs_data(repo, over, why):
    res = _s1s2(_h_repo(repo, hc=_hc(**over)))
    _needs_data(res, mr.HOLDOUT_CLAUSE)
    assert why in res["detail"], res["detail"]


@pytest.mark.parametrize("over", [
    {"verdict": "not_replicated", "net_r_holdout": -2.0, "expectancy_r_holdout": -0.05},
    {"verdict": "confirmed", "net_r_holdout": 0.0, "expectancy_r_holdout": 0.0},
    {"verdict": "no_discovery", "evaluations_on_holdout": 0, "selected_config_fingerprint": None,
     "n_holdout": None, "net_r_holdout": None, "expectancy_r_holdout": None},
])
def test_holdout_valid_but_failed_is_a_decisive_refuse(repo, over):
    _refused(_s1s2(_h_repo(repo, hc=_hc(**over))), mr.HOLDOUT_CLAUSE)


def test_holdout_clause_is_dormant_without_the_bar_field(repo):
    # The pre-2026-10-16 bar (no holdout_required) never reads the block.
    assert _s1s2(repo())["verdict"] == "FIRE"


def test_real_mandates_require_holdout_on_both_promotions_and_not_on_demotion():
    doc = yaml.safe_load((REPO / mr.MANDATES_REL).read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in doc["mandates"]}
    for mid in ("MD-PROMOTE-S0-S1", "MD-PROMOTE-S1-S2"):
        assert by_id[mid]["bar"]["holdout_required"] is True, mid
        assert by_id[mid]["bar"]["holdout_min_n"] == 25, mid
    # Demotion stays on live net-of-cost (operator, 2026-10-16).
    assert "holdout" not in json.dumps(by_id["MD-DEMOTE-S2-S1"])


# ── DEMO-FLOOR RULE: demotion stops at the floor ───────────────────────────────
@pytest.mark.parametrize("mandate", ["MD-DEMOTE-S1-OFF", CUT_ID])
def test_s1_off_on_a_demo_floor_account_is_refused_for_a_leg_that_is_not_retired_demo_floor(repo, mandate):
    """The same fixture that FIRES with the leg retired (above) REFUSES with R-DEMO-FLOOR when it is not."""
    root = repo(mandates=_cut_mandates() if mandate == CUT_ID else None, r3=_r3({LEG: "divergent"}))
    res = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=root, mandate_id=mandate)
    _refused(res, "R-DEMO-FLOOR")


def test_a_leg_retired_by_record_may_leave_the_floor_demo_floor(repo, monkeypatch):
    root = repo(r3=_r3({LEG: "divergent"}))
    import yaml as _y
    strat = _y.safe_load((root / mr.STRATEGIES_REL).read_text())
    strat["strategies"][LEG] = dict(LEG_CFG, enabled=False)
    (root / mr.STRATEGIES_REL).write_text(_y.safe_dump(strat))
    assert mr._retired_by_record(root, LEG) is True
    fired = mr.resolve(LEG, "S1", "OFF", "bybit_1", root=root)
    assert fired["verdict"] == "FIRE", fired


def test_unreadable_strategies_is_not_a_retirement_demo_floor(tmp_path):
    assert mr._retired_by_record(tmp_path, LEG) is False


# ── PROMOTION-NO-SOAK (operator, 2026-11-01): mechanics_proven replaces a paper soak ────────────
MECH_AMENDED = {"mandates": [
    dict(x, bar=dict(x["bar"], mechanics_proven=True)) if x.get("id") == "MD-PROMOTE-S1-S2" else x
    for x in AMENDED["mandates"]], "proposed": []}


def _mech_repo(repo, *, other_passed=True, delta="none", on_soak_roster=False):
    root = repo(mandates=MECH_AMENDED, r3=_r3({LEG: "insufficient_n"}))
    accts = yaml.safe_load((root / mr.ACCOUNTS_REL).read_text())
    legs = accts["accounts"]["bybit_1"]["strategies"]
    if not on_soak_roster and LEG in legs:
        legs.remove(LEG)
    (root / mr.ACCOUNTS_REL).write_text(yaml.safe_dump(accts))
    other = {"id": "SOAK-stage1-bybit_1-other_leg", "leg": "other_leg", "account": "bybit_1", "kind": "stage1"}
    if other_passed:
        other["disposition"] = {"verdict": "PASS", "decided_at": "2026-10-20", "trades": [1], "evidence": [], "reason": "r"}
    _w(root, mr.SOAKS_REL, {"soaks": [other]})
    reg = {"legs": {LEG: {"path": "p1", "exchange": "bybit", "delta": delta},
                    "other_leg": {"path": "p1", "exchange": "bybit", "delta": "none"}}}
    _w(root, "config/mechanics_paths.yaml", reg, as_yaml=True)
    (root / R3_DATED.replace(".json", "__rows.jsonl")).write_text(_rows())
    return root


def test_no_soak_promotion_fires_when_the_path_is_proven(repo):
    res = _s1s2(_mech_repo(repo))
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["mechanics"]["basis"] == "path_soak"
    assert "soak" not in res["evidence"]  # no per-leg soak was consulted


def test_no_soak_promotion_needs_data_when_the_path_is_unproven(repo):
    _needs_data(_s1s2(_mech_repo(repo, other_passed=False)), "R-NOT-SOAKED")


def test_new_code_leg_is_not_proven_by_a_path(repo):
    _needs_data(_s1s2(_mech_repo(repo, delta="new_code")), "R-NOT-SOAKED")


def test_mechanics_does_not_waive_the_stage0_record(repo):
    root = _mech_repo(repo)
    (root / mr.EVIDENCE_DIR_REL / f"{LEG}.json").unlink()
    _needs_data(_s1s2(root), "R-RECORD-MISSING")


def test_without_the_bar_flag_a_proven_path_does_not_skip_the_soak(repo):
    root = _mech_repo(repo)
    _w(root, mr.MANDATES_REL, AMENDED, as_yaml=True)  # AMENDED has no mechanics_proven
    _needs_data(_s1s2(root), "R-NOT-SOAKED")


# ── SOAK STEP RETIRED (operator, chat 2026-11-12, verbatim: "There is nothing in between proving edge on
# back testing and real money. Absolutely no steps.") -- `bar.soak_step: retired` ────────────────────
RETIRED = {"mandates": [
    dict(x, bar=dict(x["bar"], soak_step="retired")) if x.get("id") == "MD-PROMOTE-S1-S2" else x
    for x in AMENDED["mandates"]], "proposed": []}


def test_soak_step_retired_fires_with_an_unproven_path_and_no_soak(repo):
    # Same fixture that NEEDS_DATA R-NOT-SOAKED under the old bar: path unproven, leg off the soak
    # roster, no passed soak contract. With the step retired the Stage-0 record alone decides.
    root = _mech_repo(repo, other_passed=False)
    _w(root, mr.MANDATES_REL, RETIRED, as_yaml=True)
    res = _s1s2(root)
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["mechanics"]["proven"] is False  # recorded, not required
    assert "retired" in res["evidence"]["soak_step"]


def test_soak_step_retired_fires_for_new_code_leg(repo):
    root = _mech_repo(repo, delta="new_code")
    _w(root, mr.MANDATES_REL, RETIRED, as_yaml=True)
    assert _s1s2(root)["verdict"] == "FIRE"


def test_soak_step_retired_still_needs_the_stage0_record(repo):
    root = _mech_repo(repo, other_passed=False)
    _w(root, mr.MANDATES_REL, RETIRED, as_yaml=True)
    (root / mr.EVIDENCE_DIR_REL / f"{LEG}.json").unlink()
    _needs_data(_s1s2(root), "R-RECORD-MISSING")


# ── LIVE-BAR PATH (OPERATING-PLAN § 2 "Live-performance promotion path", LIVE-BAR-LADDER-FEED part 2) ────────
# Decisive only when the GRANTED entry's bar states `live_bar_path: true`; otherwise REPORTED as evidence only.

def _live_feed(root, leg=LEG, *, verdict="pass", n=45, sum_r=41.4, lcb80=0.31, age_h=1.0, measured="pass", schema=1,
               measured_n=None, excluded=(), drop_exclusions_key=False):
    from datetime import datetime, timedelta, timezone
    row = {"verdict": verdict, "n": n, "sum_r": sum_r, "mean_r": round(sum_r / n, 4), "lcb80": lcb80,
           "pooled": {"accounts": ["bybit_1"], "paper": n, "real_money": 0},
           "pnl_measured_subset": {"verdict": measured, "n": measured_n if measured_n is not None else n}}
    doc = {"schema": schema, "rule": {"min_n": 20},
           "generated_at": (datetime.now(timezone.utc) - timedelta(hours=age_h)).isoformat(),
           "excluded_from_promotion_read": list(excluded), "legs": {leg: row}}
    if drop_exclusions_key:
        del doc["excluded_from_promotion_read"]
    _w(root, mr.LIVE_BAR_REL, doc)
    return root


def _with_live_bar_path(on=True):
    md = copy.deepcopy(MANDATES)
    for m in md["mandates"]:
        if m["id"] == "MD-PROMOTE-S1-S2":
            m["bar"]["live_bar_path"] = on
    return md


def _fee_only():
    rec = _record(LEG, LEG_CFG)
    del rec["cost_stack"]  # B1 C3 refuses this record
    return rec


def test_live_bar_is_reported_but_never_decisive_without_the_grant(repo):
    root = _live_feed(repo(records={LEG: _fee_only()}))
    res = _s1s2(root)
    _refused(res, "R-B1-C3")  # unchanged Stage-0 answer
    lb = res["evidence"]["live_bar"]
    assert lb["read_state"] == "read" and lb["verdict"] == "pass" and lb["n"] == 45
    assert "promotion_path" not in res["evidence"]


def test_live_bar_path_fires_when_stage0_refuses_and_the_bar_passes(repo):
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={LEG: _fee_only()}))
    res = _s1s2(root)
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["promotion_path"] == "live_bar"
    assert res["evidence"]["stage0_path"]["verdict"] == mr.REFUSE
    assert res["evidence"]["stage0_path"]["clause"] == "R-B1-C3"
    assert res["proposal"]["roster_add"] == {"bybit_2": [LEG], "bybit_portfolio": [LEG]}
    assert "fidelity-check unit" in res["proposal"]["fidelity_unit_required"]
    assert any(c.startswith("LIVE-BAR PATH") for c in res["caveats"])
    assert res["evidence"]["affordability"]["setups_sized"] > 0  # affordability still ran
    assert "cap" in res["evidence"]  # and the cap


def test_live_bar_path_is_not_used_when_stage0_already_fires(repo):
    res = _s1s2(_live_feed(repo(mandates=_with_live_bar_path())))
    assert res["verdict"] == "FIRE", res
    assert "promotion_path" not in res["evidence"] and "fidelity_unit_required" not in res["proposal"]


def test_live_bar_path_with_no_record_is_needs_data_on_affordability(repo):
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={EQ_LEG: _record(EQ_LEG, EQ_CFG)}))
    res = _s1s2(root)
    _needs_data(res, "R-AFFORD")
    assert res["evidence"]["stage0_path"]["clause"] == "R-RECORD-MISSING"


@pytest.mark.parametrize("feed_kw", [
    {"age_h": 30.0},                 # stale feed
    {"verdict": "fail"},             # the leg fails the bar
    {"verdict": "n_short", "n": 12},
    {"lcb80": -0.01},                # labelled pass, numbers disagree: the cross-check refuses the label
    {"n": 19},                       # labelled pass under the 20-trade floor
    {"schema": 2},                   # a feed this resolver cannot read
    {"measured": "n_short", "measured_n": 11},   # declared R passes, the venue-measured subset is short
    {"measured": "fail"},                        # the venue-measured subset fails
    {"measured": "pass", "measured_n": 19},      # labelled pass under the floor
])
def test_live_bar_path_does_not_carry_a_non_pass(repo, feed_kw):
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={LEG: _fee_only()}), **feed_kw)
    _refused(_s1s2(root), "R-B1-C3")


def test_live_bar_path_never_carries_a_decisive_affordability_refusal(repo):
    md = _with_live_bar_path()
    root = repo(mandates=md, setups=GLD_LIKE, r3=_r3(EQ_R3),
                snapshots={"bybit_2": 100_000.0, "alpaca_live": 123.45})
    _live_feed(root, leg=EQ_LEG)
    _refused(_s1s2(root, leg=EQ_LEG, account="alpaca_live"), "R-AFFORD")


def test_live_bar_states_the_measured_subset_n(repo):
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={LEG: _fee_only()}), measured_n=30)
    res = _s1s2(root)
    assert res["verdict"] == "FIRE", res
    assert res["evidence"]["live_bar"]["measured_subset_n"] == 30
    assert any("venue-measured subset pass at n=30" in c for c in res["caveats"])


def test_live_bar_absent_feed_reads_could_not_look(repo):
    res = _s1s2(repo())
    assert res["evidence"]["live_bar"]["read_state"] == "could_not_look"
    assert res["evidence"]["live_bar"]["n"] is None  # never a collapsed 0


# ── PER-LEG DECISION (resolver half of LIVE-BAR-LADDER-FEED, 2026-11-28): FIRE / REFUSE / NEEDS_DATA, always reported ──

def _decision(res):
    return res["evidence"]["live_bar"]["decision"]


def test_live_bar_decision_fire_is_reported_without_the_grant(repo):
    res = _s1s2(_live_feed(repo(records={LEG: _fee_only()})))
    _refused(res, "R-B1-C3")                       # not decisive: the grant is absent
    assert _decision(res)["verdict"] == mr.FIRE and _decision(res)["clause"] == "R-LIVE-BAR-PASS"


def test_live_bar_decision_needs_data_under_twenty_trades(repo):
    # claude_desk on 2026-11-28: n 13, sum R +7.68, lcb80 +0.31, n_short -> NEEDS_DATA, never a FIRE, even with the grant
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={LEG: _fee_only()}),
                      verdict="n_short", n=13, sum_r=7.68, lcb80=0.31, measured="n_short", measured_n=12)
    res = _s1s2(root)
    _refused(res, "R-B1-C3")                       # Stage 0's answer stands
    d = _decision(res)
    assert d["verdict"] == mr.NEEDS_DATA and d["clause"] == "R-LIVE-BAR-N" and "13" in d["why"]


def test_live_bar_decision_needs_data_when_only_the_measured_subset_is_short(repo):
    res = _s1s2(_live_feed(repo(records={LEG: _fee_only()}), measured="n_short", measured_n=11))
    assert _decision(res)["verdict"] == mr.NEEDS_DATA and _decision(res)["clause"] == "R-LIVE-BAR-MEASURED-N"


def test_live_bar_decision_refuses_a_failing_bar_at_twenty_or_more(repo):
    res = _s1s2(_live_feed(repo(records={LEG: _fee_only()}), verdict="fail", n=25, sum_r=-3.0, lcb80=-0.4,
                           measured="fail"))
    assert _decision(res)["verdict"] == mr.REFUSE and _decision(res)["clause"] == "R-LIVE-BAR-FAIL"


def test_live_bar_decision_on_a_stale_feed_is_needs_data(repo):
    res = _s1s2(_live_feed(repo(records={LEG: _fee_only()}), age_h=30.0))
    assert _decision(res)["verdict"] == mr.NEEDS_DATA and _decision(res)["clause"] == "R-LIVE-BAR-STALE"


def test_a_feed_without_the_exclusions_list_is_unreadable_and_never_carried(repo):
    root = _live_feed(repo(mandates=_with_live_bar_path(), records={LEG: _fee_only()}), drop_exclusions_key=True)
    res = _s1s2(root)
    _refused(res, "R-B1-C3")                       # a passing row on that feed is NOT carried
    assert res["evidence"]["live_bar"]["read_state"] == "unreadable"
    assert _decision(res)["verdict"] == mr.NEEDS_DATA


def test_the_legs_promotion_exclusions_are_reported_beside_the_verdict(repo):
    ex = [{"strategy": LEG, "trade_id": 4773, "account_id": "bybit_1", "decided": "2026-11-25", "reason": "r"},
          {"strategy": "other_leg", "trade_id": 1, "account_id": "x", "decided": "2026-11-25", "reason": "r"}]
    res = _s1s2(_live_feed(repo(records={LEG: _fee_only()}), excluded=ex))
    assert [x["trade_id"] for x in res["evidence"]["live_bar"]["excluded_for_leg"]] == [4773]


# ---- READ LEDGER beside the holdout clause (MEASURE-READ-LEDGER-PBO, design T6): reported, never decisive --------------
def _ledger(root, n_reads, subject=LEG, start="2025-01-01", end="2026-12-31"):
    _w(root, mr.READ_LEDGER_REL, {"schema": 1, "subjects": [{"subject": subject, "windows": [
        {"start": start, "end": end, "n_reads": n_reads, "n_claimed": 1, "n_unclaimed": n_reads - 1,
         "next_bar": {"n_tries": n_reads + 1}}]}]})


def test_ledger_mismatch_is_reported_and_the_decision_is_unchanged(repo):
    root = _h_repo(repo)
    base = _s1s2(root)
    _ledger(root, 5)                                   # the record self-claims 1 read; the ledger counts 5
    res = _s1s2(root)
    assert res["verdict"] == base["verdict"] == "FIRE", res
    led = res["evidence"]["holdout"]["ledger"]
    assert led["read_state"] == "measured" and led["n_reads"] == 5 and led["decisive"] is False
    assert led["mismatch"]["clause"] == mr.LEDGER_MISMATCH_CLAUSE and led["mismatch"]["record_says"] == 1


def test_ledger_agreement_and_absence_are_stated_not_collapsed(repo):
    root = _h_repo(repo)
    assert _s1s2(root)["evidence"]["holdout"]["ledger"]["read_state"] == "could_not_look"   # no ledger file
    _ledger(root, 1)
    assert _s1s2(root)["evidence"]["holdout"]["ledger"]["mismatch"] is False
    _ledger(root, 3, subject="some_other_leg")
    led = _s1s2(root)["evidence"]["holdout"]["ledger"]
    assert led["read_state"] == "no_reads" and led["n_reads"] == 0


def test_ledger_falls_back_to_the_newest_weekly_run_copy(repo):
    root = _h_repo(repo)
    for run, n in (("100", 2), ("200", 4)):
        _w(root, f"comms/research/RQ-20261016-6013-01/{run}/read_ledger.json", {"schema": 1, "subjects": [{"subject": LEG,
           "windows": [{"start": "2025-01-01", "end": "2026-12-31", "n_reads": n, "n_unclaimed": 0}]}]})
    led = _s1s2(root)["evidence"]["holdout"]["ledger"]
    assert led["n_reads"] == 4 and led["ledger"].endswith("/200/read_ledger.json")
