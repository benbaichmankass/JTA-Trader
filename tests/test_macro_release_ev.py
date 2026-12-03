"""MACRO-RELEASE-EV-THRESHOLD (operator 2026-12-03 ~13:23Z, 'Positive EV net of costs'): the auto-release sends to real money ONLY a
trade whose proposal.expected_r_net is a finite number > 0; anything else is not_released with the reason and never placed."""
import math

import pytest

from scripts.ops import desk_intake as di
from tests.test_desk_intake_macro import _auto, _brief, _log, _ranked, _rm_rows


@pytest.mark.parametrize("er,ok", [(0.2, True), (1e-9, True), (0, False), (0.0, False), (-0.1, False), (None, False),
                                   ("0.3", False), (math.nan, False), (math.inf, False), (True, False)])
def test_ev_release_check(er, ok):
    t = _ranked("SPY", 0.4, er)
    if er is None:
        t["proposal"].pop("expected_r_net")
    b = {"trades": [t]}
    got = di.ev_release_check(b, 0)
    assert got[0] is ok            # +inf is a number but not finite: an unparseable value never releases
    if not got[0]:
        assert got[1].startswith("ev_threshold:")


def test_a_negative_or_missing_ev_trade_is_logged_not_released_and_never_placed(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    pings = []
    _auto(briefs, logs, pings)
    missing = _ranked("GLD", 0.5, 0.2)
    missing["proposal"].pop("expected_r_net")
    _brief(briefs, "DMB-EV", [_ranked("SPY", 0.9, -0.2), missing, _ranked("SPY", 0.1, 0.05)])
    st = _auto(briefs, logs, pings)
    # T3 (+0.05R, low judge_prior) is the ONLY release: the higher-ranked negative-EV T1 neither releases nor suppresses it
    assert [r["decision_id"] for r in _rm_rows(logs)] == ["DMB-EV/T3#real_money"]
    nr = {r["decision_id"]: r["detail"] for r in _log(logs) if r["verdict"] == "not_released"}
    assert set(nr) == {"DMB-EV/T1#real_money", "DMB-EV/T2#real_money"}
    assert all(d.startswith("ev_threshold:") for d in nr.values())
    assert st["verdicts"]["not_released"] == 2 and st["verdicts"]["auto_released_real_money"] == 1 and pings == [("DMB-EV", 2)]


def test_every_negative_ev_idea_is_listed_and_none_is_placed(tmp_path):
    briefs, logs = tmp_path / "b", tmp_path / "l"
    briefs.mkdir(), logs.mkdir()
    _auto(briefs, logs)
    _brief(briefs, "DMB-NEG", [_ranked("SPY", 0.6, -0.1), _ranked("GLD", 0.5, 0.0)])
    st = _auto(briefs, logs)
    assert _rm_rows(logs) == [] and st["verdicts"]["not_released"] == 2 and "auto_released_real_money" not in st["verdicts"]


def test_the_macro_decisions_plan_agrees_with_the_release_rule():
    from scripts.ops import desk_macro_decisions as dmd
    assert dmd._ev_ok({"proposal": {"expected_r_net": 0.01}}) and not dmd._ev_ok({"proposal": {"expected_r_net": 0}})
    assert not dmd._ev_ok({"proposal": {}}) and not dmd._ev_ok({"proposal": {"expected_r_net": "0.3"}})
    assert not dmd._ev_ok({"proposal": {"expected_r_net": math.nan}}) and not dmd._ev_ok({"proposal": {"expected_r_net": True}})
