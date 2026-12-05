"""LTR-STALE-RECORD-BLOCKS-APPLY (incident 2026-12-01, LR-20261201T1638Z-pkg-dde2de36851040d4).

Operator, verbatim: "I want pinged but close the trade, in any case I don't understand why this decision was put to me
instead of being implemented automatically."

A directed move_tp moved the ETH ml_entry venue TP 1764.85 -> 1741.0 on all three accounts and never wrote the package
record back; the next review scored every account a mechanics MISMATCH (a TP level only), routed its CLOSE operator_ask,
and trade_approvals refused the ask because 'mismatch' was not a button verdict: no apply and no ping. Three fixes:

(a) a bracket-moving trade action writes the package sl/tp record back (live_review_apply.run);
(b) a level-only bracket difference with the position resting at the venue is a ``close_verdict: match`` on that
    account (prop accounts included), so a close / partial close is routed and dispatched on it;
(c) every operator_ask row pings: 'mismatch' is on the ask path and the ping shows the mismatch detail.
"""
from __future__ import annotations

import pytest

from scripts.ops import live_review_apply as lra
from scripts.ops import live_review_dispatch as lrd
from scripts.ops import live_review_packet as pk
from src.runtime import live_review_intent as lri
from src.runtime import trade_approvals as ta
from tests import test_live_review_apply as tla
from tests.test_live_review_apply import wired  # noqa: F401  (fixture)
from tests.test_live_review_trade_actions import _run, _ti, _tr


@pytest.fixture
def act(wired, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lra, "_exec_trade_action",
                        lambda db, leg, pkg, cls, v, intent: {"result": lra.X_APPLIED})
    monkeypatch.setattr(lra, "_fresh_entry", lambda aid, cfg, pkg, intent, stop, tp: (True, "ok", 100.0))
    return wired


def _tk(tid, aid):
    return {"ticket_id": tid, "account_id": aid, "status": "filled", "sl": 0.22, "tp": 0.19, "entry": 0.21,
            "meta": None}


# ------------------------------------------------------------------------------------------------ (a) write-back

def test_a_package_wide_move_tp_writes_the_package_tp_back(act):
    db = tla._ApplyDB([_tr(1, "bybit_2"), _tr(2, "bybit_portfolio")], tla.PKG)
    act["tickets"] = [_tk("t1", "tradeify_1")]
    res = _run(db, act, _ti("move_tp", new_tp=0.1850))
    assert all(a["executed"] for a in res["accounts"]), res["accounts"]
    assert res["package_record_moved"] == {"field": "tp", "from": 0.19, "to": 0.185}
    w = [x for x in db.package_writes if "tp" in x]
    assert len(w) == 1 and w[0]["tp"] == 0.185
    assert w[0]["meta"]["last_tp_move"]["to"] == 0.185 and w[0]["meta"]["last_tp_move"]["from"] == 0.19
    assert "move_tp" in w[0]["meta"]["last_tp_move"]["detail"]


def test_a_package_wide_widen_writes_the_package_sl_back_with_its_mover(act):
    db = tla._ApplyDB([_tr(1, "bybit_2"), _tr(2, "bybit_portfolio")], tla.PKG)
    res = _run(db, act, _ti("widen_sl", new_sl=0.2300))
    assert res["package_record_moved"] == {"field": "sl", "from": 0.22, "to": 0.23}
    w = [x for x in db.package_writes if "sl" in x]
    assert len(w) == 1 and w[0]["sl"] == 0.23
    assert w[0]["meta"]["last_sl_move"]["source"] == "live_review_apply"


def test_no_write_back_when_one_leg_did_not_apply(act, monkeypatch):
    monkeypatch.setattr(lra, "_exec_trade_action",
                        lambda db, leg, pkg, cls, v, intent: {"result": lra.X_APPLIED if leg["account_id"] == "bybit_2"
                                                              else lra.X_APPLY_FAILED, "detail": "venue refused"})
    db = tla._ApplyDB([_tr(1, "bybit_2"), _tr(2, "bybit_portfolio")], tla.PKG)
    res = _run(db, act, _ti("move_tp", new_tp=0.1850))
    assert res["package_record_moved"] is None
    assert not [x for x in db.package_writes if "tp" in x]


def test_no_write_back_on_a_scoped_apply_or_a_close(act):
    db = tla._ApplyDB([_tr(1, "bybit_2"), _tr(2, "bybit_portfolio")], tla.PKG)
    res = _run(db, act, _ti("move_tp", new_tp=0.1850, account_scope=("bybit_2",)))
    assert res["package_record_moved"] is None
    res = _run(db, act, _ti("move_tp", new_tp=0.1850, directed_by="manager:x", operator_quote="q",
                            target_account_id="bybit_2"))
    assert res["package_record_moved"] is None
    res = _run(db, act, _ti("close"))
    assert res["package_record_moved"] is None
    assert not [x for x in db.package_writes if "tp" in x or "sl" in x]


def test_a_dry_run_never_writes_the_record(act):
    db = tla._ApplyDB([_tr(1, "bybit_2")], tla.PKG)
    res = lra.run(_ti("move_tp", new_tp=0.1850), apply=False, db=db, accounts=tla.ACCOUNTS, strategies=tla.STRATS,
                  review_cfg={"apply_mode": "apply"}, granted={lri.TRADE_MANDATE_ID}, write_log=False, state={})
    assert res["package_record_moved"] is None and db.package_writes == []


# ------------------------------------------------------------------------------------------------ (b) close path

V_READ = {"state": "read", "position": True, "sl": 1700.0, "tp": 1741.0, "src": "bybit_open_orders",
          "matched_by": "order_id"}


def test_compare_levels_counts_a_tp_level_difference_as_level_only():
    bad, ev, compared = pk._compare_levels("bybit_2", "ETHUSDT", "bybit", 1700.0, 1764.85, V_READ)
    assert (bad, compared) == (1, 2) and "venue TP 1741.0 != package TP 1764.85" in ev[0]


def test_prop_level_difference_is_level_only_too():
    """velotrade_1 read ``level_only: false`` on the incident packet, so no close path existed on it."""
    from tests.test_live_review_packet import _prop_mech
    m = _prop_mech([{"symbol": "SOLUSDT", "direction": "short", "sl": 89.105, "tp": 76.535}])
    a = m["per_account"]["velotrade_1"]
    assert a["verdict"] == "mismatch" and a["level_only"] is True and a["close_verdict"] == "match"
    assert m["verdict"] == "mismatch" and m["close_verdict"] == "match"   # strict verdict unchanged


def test_prop_unattributable_rows_never_become_a_close_match():
    from tests.test_live_review_packet import _prop_mech
    m = _prop_mech([{"symbol": "SOLUSDT", "direction": "short", "sl": 89.1, "tp": 78.9}] * 2)
    assert m["per_account"]["velotrade_1"]["close_verdict"] == "could_not_look"
    assert m["close_verdict"] == "could_not_look"


def test_close_verdict_rules():
    assert pk.close_verdict({"verdict": "match"}) == "match"
    assert pk.close_verdict({"verdict": "mismatch", "level_only": True}) == "match"
    assert pk.close_verdict({"verdict": "mismatch", "level_only": False}) == "mismatch"   # missing / wrong-side leg
    assert pk.close_verdict({"verdict": "could_not_look"}) == "could_not_look"
    assert pk.package_close_verdict({"a": {"close_verdict": "match"}, "b": {"close_verdict": "mismatch"}}) == "match"
    assert pk.package_close_verdict({"a": {"close_verdict": "mismatch"}}) == "mismatch"
    assert pk.package_close_verdict({"a": {"close_verdict": "could_not_look"}}) == "could_not_look"
    assert pk.package_close_verdict({}) == "could_not_look"


INCIDENT_ROW = {
    "review_id": "LR-20261201T1638Z-pkg-dde2de36851040d4", "order_package_id": "pkg-dde2de36851040d4",
    "leg": "ml_entry", "symbol": "ETHUSDT", "accounts": ["bybit_2", "velotrade_1", "bybit_portfolio"],
    "recommendation": {"action": "close", "basis": "table", "ev_delta_r": 0.41, "confidence": 0.7,
                       "reason": "close beats hold by +0.41R"},
    "disposition": {"route": "recommended", "mandate": "MD-TRADE-DESK"},
    "mechanics": {"verdict": "mismatch", "close_verdict": "match", "per_account": {
        "bybit_2": {"verdict": "mismatch", "level_only": True, "close_verdict": "match",
                    "evidence": "bybit_2: venue TP 1741.0 != package TP 1764.85"},
        "bybit_portfolio": {"verdict": "mismatch", "level_only": True, "close_verdict": "match",
                            "evidence": "bybit_portfolio: venue TP 1741.0 != package TP 1764.85"},
        "velotrade_1": {"verdict": "mismatch", "level_only": True, "close_verdict": "match",
                        "evidence": "velotrade_1: venue TP 1741.0 != package TP 1764.85"}}}}


def test_the_dispatcher_closes_every_level_only_account_including_prop():
    scope, skipped, refusal = lrd.mechanics_scope(INCIDENT_ROW, "close")
    assert refusal is None and scope == ["bybit_2", "bybit_portfolio", "velotrade_1"] and skipped == {}
    # a level-dependent action keeps the strict verdict: a tighten / move_tp on a stale record is still skipped
    scope, skipped, refusal = lrd.mechanics_scope(INCIDENT_ROW, "move_tp")
    assert scope is None and refusal == "mechanics_mismatch"


def test_the_dispatcher_honours_close_verdict_without_level_only():
    row = {"mechanics": {"verdict": "mismatch", "per_account": {
        "bybit_2": {"verdict": "mismatch", "close_verdict": "match"},
        "bybit_portfolio": {"verdict": "mismatch", "close_verdict": "mismatch", "evidence": "no position"}}}}
    scope, skipped, refusal = lrd.mechanics_scope(row, "close")
    assert scope == ["bybit_2"] and "bybit_portfolio" in skipped and refusal is None


# ------------------------------------------------------------------------------------------------ (c) never silent

def _ask_row(mech, route="operator_ask"):
    r = dict(INCIDENT_ROW, disposition={"route": route})
    r["mechanics"] = {"verdict": mech, "evidence": "bybit_2: venue TP 1741.0 != package TP 1764.85",
                      "per_account": INCIDENT_ROW["mechanics"]["per_account"]}
    return r


def test_a_mismatch_operator_ask_now_gets_a_button():
    assert ta.wants_button(_ask_row("mismatch"), None) == (True, "ok")
    assert ta.wants_button(_ask_row("could_not_look"), None) == (True, "ok")
    assert ta.wants_button(_ask_row("match"), None) == (True, "ok")


def test_the_ping_shows_the_mismatch_detail(tmp_path):
    sent = []
    rec = ta.offer(_ask_row("mismatch"), send=lambda text, markup: sent.append(text) or True,
                   fallback=lambda t: False, root=tmp_path)
    assert rec["state"] == "offered" and rec["sent"] is True
    text = sent[0]
    assert "mechanics: mismatch" in text
    assert "venue TP 1741.0 != package TP 1764.85" in text
    assert "the venue read did not complete" not in text        # that line is only for could_not_look


def test_an_operator_ask_the_button_cannot_carry_still_pings(tmp_path):
    """An ask with no directed executor (add_entry) or a flag_mechanics still reaches the operator as a plain alert."""
    alerts = []
    for action in ("add_entry", "flag_mechanics"):
        row = _ask_row("mismatch")
        row["recommendation"] = dict(row["recommendation"], action=action)
        row["review_id"] = f"LR-{action}"
        rec = ta.offer(row, send=lambda text, markup: pytest.fail("no button for this ask"),
                       fallback=lambda t: alerts.append(t) or True, root=tmp_path)
        assert rec["state"] == "alerted", rec
    assert len(alerts) == 2 and all("needs you" in a for a in alerts)
    assert all("venue TP 1741.0" in a for a in alerts)
    # idempotent per review_id: a re-seen row never pings twice
    rec = ta.offer(row, send=lambda *a: True, fallback=lambda t: alerts.append(t) or True, root=tmp_path)
    assert rec["state"] == "already_alerted" and len(alerts) == 2


def test_rows_that_need_no_operator_never_ping(tmp_path):
    for route, action in (("none", "hold"), ("recommended", "close"), ("none", "no_recommendation")):
        row = _ask_row("mismatch", route=route)
        row["recommendation"] = dict(row["recommendation"], action=action)
        rec = ta.offer(row, send=lambda *a: pytest.fail("sent"), fallback=lambda t: pytest.fail("alerted"),
                       root=tmp_path)
        assert rec["state"] == "not_offered"


def test_a_missing_protective_leg_is_never_level_only():
    """Keep mismatch meaningful: no resting TP leg at all, or none at the package level, is a missing protective
    order, not a stale level."""
    v = {"state": "read", "position": True, "sl": 1700.0, "tp": None, "tp_levels": []}
    bad, ev, compared, level = pk._compare_levels_detail("bybit_2", "ETHUSDT", "bybit", 1700.0, 1764.85, v)
    assert (bad, level) == (1, 0) and "NO resting TP leg" in ev[0]
    v = {"state": "read", "position": True, "sl": 1700.0, "tp": None, "tp_levels": [1800.0]}
    bad, ev, compared, level = pk._compare_levels_detail("bybit_2", "ETHUSDT", "bybit", 1700.0, 1764.85, v)
    assert (bad, level) == (1, 0)
    bad, ev, compared, level = pk._compare_levels_detail("bybit_2", "ETHUSDT", "bybit", 1700.0, 1764.85, V_READ)
    assert (bad, level) == (1, 1)


def test_an_inverted_venue_bracket_is_a_wrong_side_mismatch_not_level_only():
    v = {"state": "read", "position": True, "sl": 1750.0, "tp": 1741.0}      # a long whose SL sits above its TP
    bad, ev, compared, level = pk._compare_levels_detail("bybit_2", "ETHUSDT", "bybit", 1700.0, 1764.85, v, "long")
    assert bad == 2 and level == 0 and "wrong-side" in ev[0]


# ------------------------------------------------------------------------- PROP-VELOTRADE-TP-MISMATCH: SL axis alone

TIGHTEN_ROW = {
    "order_package_id": "pkg-e2784b0411434895",
    "recommendation": {"action": "tighten_sl", "level": 1431.0},
    "mechanics": {"verdict": "mismatch", "per_account": {
        "bybit_2": {"verdict": "match", "sl_verdict": "match"},
        "velotrade_1": {"verdict": "mismatch", "level_only": True, "sl_verdict": "match",
                        "evidence": "velotrade_1: venue TP 1273.87 != package TP 1238.39747"}}}}


def test_a_tighten_reaches_a_prop_account_whose_only_difference_is_a_capped_tp():
    scope, skipped, refusal = lrd.mechanics_scope(TIGHTEN_ROW, "tighten_sl")
    assert refusal is None and scope == ["bybit_2", "velotrade_1"] and skipped == {}


def test_widen_move_tp_and_unstated_actions_keep_the_strict_verdict():
    for act in ("move_tp", "widen_sl", None):
        scope, skipped, _refusal = lrd.mechanics_scope(TIGHTEN_ROW, act)
        assert scope == ["bybit_2"] and list(skipped) == ["velotrade_1"], act


def test_a_tighten_skips_an_account_whose_sl_axis_does_not_match():
    row = {"mechanics": {"verdict": "mismatch", "per_account": {
        "velotrade_1": {"verdict": "mismatch", "level_only": True, "sl_verdict": "mismatch", "evidence": "SL differs"}}}}
    scope, _skipped, refusal = lrd.mechanics_scope(row, "tighten_sl")
    assert scope is None and refusal == "mechanics_mismatch"


def test_check_row_passes_the_action_so_a_tighten_is_scoped_by_the_sl_axis():
    _plan, refusal = lrd.check_row(TIGHTEN_ROW, None)
    assert refusal != "mechanics_mismatch"


def test_the_packet_grades_the_sl_axis_alone_on_a_prop_row():
    pos = [{"symbol": "ETHUSDT", "direction": "short", "sl": 1431.0, "tp": 1273.87}]
    bad_both, _ev, _cmp_both = pk._compare_prop_levels("velotrade_1", "ETHUSDT", "short", 1431.0, 1238.4, pos)
    bad_sl, _ev, cmp_sl = pk._compare_prop_levels("velotrade_1", "ETHUSDT", "short", 1431.0, None, pos)
    assert bad_both == 1 and (bad_sl, cmp_sl) == (0, 1)
    bad_wrong, _ev, _c = pk._compare_prop_levels("velotrade_1", "ETHUSDT", "short", 1431.0, None,
                                                 [{"symbol": "ETHUSDT", "direction": "short", "sl": 1488.2, "tp": 1273.87}])
    assert bad_wrong == 1
