"""PROP-TRAIL: the leg's declared trail applied by amending the resting SL."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import pandas as pd
import pytest

from src.prop import prop_trail as pt
from src.prop.platform.base import Position
from src.prop.prop_executor import ExecutorConfig

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)   # signal bar CLOSE
# ``decision_bar: closed`` here: signal_time at/after T0 is then already in
# harness bar entry_i+1. The live breakout legs are ``forming`` (the default);
# test_forming_leg_does_not_manage_its_signal_bar covers that shift.
SOL = {"timeframe": "1h", "atr_stop_mult": 2.5, "trail_mult": 3.5, "tp_r": 6.0, "decision_bar": "closed"}
ETH = {**SOL, "stale_exit_bars": 12, "stale_exit_below_r": 0.0, "trail_decay_stall_bars": 10,
       "trail_decay_tight_mult": 1.8, "trail_decay_arm_r": 2.99}


def bars(rows, start=T0, forming=None):
    """rows: (high, low, close) per CLOSED 1h bar from ``start``; ``forming``
    appends a still-open bar (its close is the current price)."""
    out = [{"timestamp": int((start + timedelta(hours=i)).timestamp() * 1000),
            "open": c, "high": h, "low": lo, "close": c, "volume": 1.0} for i, (h, lo, c) in enumerate(rows)]
    if forming is not None:
        h, lo, c = forming
        out.append({"timestamp": int((start + timedelta(hours=len(rows))).timestamp() * 1000),
                    "open": c, "high": h, "low": lo, "close": c, "volume": 1.0})
    return pd.DataFrame(out)


def now_after(n_closed):
    return T0 + timedelta(hours=n_closed, minutes=5)


# entry 100, sl 95 -> risk 5, atr = 5 / 2.5 = 2.0; trail = ext - 3.5*2 = ext - 7
def test_long_trail_replays_the_harness_and_floors_to_step():
    c = bars([(104.003, 99, 103), (108.007, 102, 107)], forming=(108, 106, 106.5))
    p = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0 + timedelta(seconds=30),
                      resting_sl=95, candles=c, now=now_after(2), price_step=0.01)
    assert p.action == "tighten"
    assert p.replay_sl == pytest.approx(108.007 - 7.0)
    assert p.sl == pytest.approx(101.0)          # floored, never past the harness value
    assert p.bars == 2


def test_never_loosens_and_needs_a_full_step():
    c = bars([(104, 99, 103)], forming=(104, 102, 103))
    p = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=97.5, candles=c, now=now_after(1), price_step=0.01)
    assert p.action == "hold" and p.sl is None   # replay 97.0 < resting 97.5
    p = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=96.995, candles=c, now=now_after(1), price_step=0.01)
    assert p.action == "hold"                    # 97.00 is under one step above 96.995


def test_forming_bar_is_not_managed():
    c = bars([(101, 99, 100)], forming=(120, 100, 119))
    p = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=95, candles=c, now=now_after(1), price_step=0.01)
    assert p.bars == 1 and p.replay_sl == pytest.approx(95.0)   # 101-7=94 < 95


def test_stop_through_current_price_is_an_exit_not_a_hold():
    # PI-20261015-JWMGXOTH-0002: the replay (120 - 7 = 113) is through the price 112, so the harness
    # (scripts/backtest_trend.py::_stop_or_target) has exited; "hold" left the stale stop resting forever
    c = bars([(120, 100, 119)], forming=(113, 111, 112))
    p = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=95, candles=c, now=now_after(1), price_step=0.01)
    assert p.action == "exit" and "through the current price" in p.why
    assert p.sl is None and p.replay_sl == pytest.approx(113.0) and p.detail["exit_px"] == 112


def test_short_trail_crossed_is_an_exit():
    c = bars([(101, 80, 81)], forming=(90, 88, 89))        # replay 80 + 7 = 87, price 89 above it
    p = pt.plan_trail(leg=SOL, direction="short", entry=100, initial_sl=105, signal_time=T0,
                      resting_sl=105, candles=c, now=now_after(1), price_step=0.01)
    assert p.action == "exit" and p.replay_sl == pytest.approx(87.0) and p.detail["exit_px"] == 89


def test_exit_stop_buffer_math():
    # buffer = max(2 steps, EXIT_BUF_FRAC x price, QUOTE_BUFFER_ATR x atr), rounded AWAY from the price
    assert pt.exit_stop("long", 112.0, 0.01, 2.0) == pytest.approx(111.8)      # 0.1 x atr 2.0 = 0.2 wins
    assert pt.exit_stop("short", 89.0, 0.01, 2.0) == pytest.approx(89.2)
    # the live 2026-10-15 ETH short: atr 18.4 -> 1.84 < 0.001 x 2353.04 = 2.353; ceil to the step
    assert pt.exit_stop("short", 2353.04, 0.01, 18.404) == pytest.approx(2355.40)
    assert pt.exit_stop("long", 2353.04, 0.01, 18.404) == pytest.approx(2350.68)
    assert pt.exit_stop("short", 100.0, 0.5, 0.0) == pytest.approx(101.0)      # 2 steps win
    # never on the wrong side of the price, never a sub-step price
    for side in ("long", "short"):
        for px in (0.5, 99.99, 2353.04):
            s = pt.exit_stop(side, px, 0.01, 1.0)
            assert (s < px) if side == "long" else (s > px)
            assert abs(s * 100 - round(s * 100)) < 1e-6


def test_tightens_is_tighten_only():
    assert pt.tightens("short", 2504.25, 2355.40, 0.01) and not pt.tightens("short", 2350.0, 2355.40, 0.01)
    assert pt.tightens("long", 95.0, 111.8, 0.01) and not pt.tightens("long", 111.9, 111.8, 0.01)
    assert not pt.tightens("long", 111.795, 111.8, 0.01)                         # under one step
    assert not pt.tightens("short", None, 1.0, 0.01)


def test_short_mirror():
    c = bars([(101, 92, 93)], forming=(94, 92, 93))
    p = pt.plan_trail(leg=SOL, direction="short", entry=100, initial_sl=105, signal_time=T0,
                      resting_sl=105, candles=c, now=now_after(1), price_step=0.01)
    assert p.action == "tighten" and p.sl == pytest.approx(99.0)   # 92 + 7


def test_eth_trail_decay_arms_at_r():
    # ext 115 -> peak_r = 3.0 >= 2.99 -> mult 1.8 -> 115 - 3.6 = 111.4
    c = bars([(115, 100, 114)], forming=(114, 113, 113.5))
    p = pt.plan_trail(leg=ETH, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=95, candles=c, now=now_after(1), price_step=0.01)
    assert p.sl == pytest.approx(111.4)


def test_stale_lever_is_flagged_never_acted_on():
    c = bars([(100.5, 98, 99)] * 12, forming=(99, 98, 99))
    p = pt.plan_trail(leg=ETH, direction="long", entry=100, initial_sl=95, signal_time=T0,
                      resting_sl=95, candles=c, now=now_after(12), price_step=0.01)
    # flagged only: the plan never closes (the 10-bar stall-decay may still tighten)
    assert p.close_lever == "stale_exit_bars" and p.action in ("hold", "tighten")
    assert p.sl == pytest.approx(100.5 - 1.8 * 2.0)
    p11 = pt.plan_trail(leg=ETH, direction="long", entry=100, initial_sl=95, signal_time=T0,
                        resting_sl=95, candles=bars([(100.5, 98, 99)] * 11), now=now_after(11), price_step=0.01)
    assert p11.close_lever is None
    sol = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=T0,
                        resting_sl=95, candles=c, now=now_after(12), price_step=0.01)
    assert sol.close_lever is None               # SOL declares no stale lever


def test_unmodelled_sl_lever_skips_the_leg():
    p = pt.plan_trail(leg={**SOL, "be_floor_r": 1.0}, direction="long", entry=100, initial_sl=95,
                      signal_time=T0, resting_sl=95, candles=bars([(120, 99, 119)]), now=now_after(1))
    assert p.action == "skip"


# ── the venue step ────────────────────────────────────────────────────────


class Adapter:
    """``guard=True`` behaves like the rollout guard on an armed step: it
    writes the account's rollout record (here "verified"), which since
    NO-HALT (operator 2026-10-09) is evidence only and blocks nothing.
    ``guard=False`` writes no record."""
    def __init__(self, positions: List[Position], apply: bool = True, guard: bool = True):
        self.positions, self.apply, self.guard, self.calls, self.rollouts = positions, apply, guard, [], []

    def read_positions(self, page):
        return [Position(**p.as_dict()) for p in self.positions]

    quote = {"bid": 109.0, "ask": 109.02}

    def read_quote(self, page, venue_symbol):
        return self.quote

    def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
        self.calls.append((position.symbol, stop_loss, take_profit, arm))
        self.rollouts.append(rollout)
        if arm and self.apply:
            for p in self.positions:
                if p.symbol == position.symbol:
                    p.stop_loss = stop_loss
        if arm and self.guard and rollout is not None:
            rollout.record("verified", sl=stop_loss)
        return {"ok": True, "clicked": arm, "why": "x"}


class Api:
    def __init__(self):
        self.posted: List[Dict[str, Any]] = []

    def open_fills(self, account_id):
        return [{"ticket_id": "t1", "symbol": "SOLUSDT", "direction": "long", "status": "open"}]

    def all_tickets(self, account_id):
        return [{"ticket_id": "t1", "strategy": "trend_donchian_sol_prop", "entry": 100, "sl": 95,
                 "signal_time": T0.isoformat()}]

    def post_report(self, body):
        self.posted.append(body)
        return {"ok": True}


def cfg(enabled=("SOLUSD",)):
    return ExecutorConfig(account_id="breakout_1", enabled_venue_symbols=list(enabled),
                          symbols={"SOLUSDT": {"venue": "SOLUSD", "price_step": 0.01}})


def run(adapter, api, mode, tmp_path, c=None, enabled=("SOLUSD",), now=None):
    c = c if c is not None else bars([(110, 99, 109)], forming=(109, 108, 108.5))
    return pt.run_trail_step(adapter=adapter, page=None, api=api, cfg=cfg(enabled), mode=mode,
                             state_dir=tmp_path, candles_fn=lambda s, tf: c, now=now or now_after(1),
                             legs={"trend_donchian_sol_prop": SOL})


def cycles(n, start=None):
    """``n`` executor cycles, each an hour apart (past the backoff cap), so a
    failing ticket is due again on every one of them."""
    t0 = start or now_after(1)
    return [t0 + timedelta(hours=i) for i in range(n)]


def pos(sl=95.0):
    return Position(symbol="SOLUSD", side="long", quantity=1, entry_price=100, stop_loss=sl, take_profit=130)


STEP_SL = 98.15   # resting 95, bid 109, target 103: one rollout step = 0.9 x 25% x 14 = 3.15


def test_live_amends_one_bounded_sl_step_confirms_and_reports(tmp_path):
    a, api = Adapter([pos()], guard=False), Api()
    res = run(a, api, "live", tmp_path)
    assert a.calls == [("SOLUSD", pytest.approx(STEP_SL), None, True)]   # TP untouched, bounded step
    assert api.posted and api.posted[0]["kind"] == "amend" and api.posted[0]["sl"] == pytest.approx(STEP_SL)
    assert "rollout step toward 103" in api.posted[0]["reason"]
    assert not res.alerts
    a.calls.clear()
    for _ in range(5):                            # no latch: steps walk to the target
        run(a, api, "live", tmp_path)
    assert a.positions[0].stop_loss == pytest.approx(103.0)
    n = len(a.calls)
    run(a, api, "live", tmp_path)                 # resting SL now equals the replay
    assert len(a.calls) == n


def test_read_only_walks_disarmed_and_writes_nothing(tmp_path):
    a, api = Adapter([pos()]), Api()
    run(a, api, "read_only", tmp_path)
    assert a.calls == [("SOLUSD", pytest.approx(103.0), None, False)] and api.posted == []


def test_unconfirmed_amend_alerts_once_keeps_retrying_and_red_flags_once(tmp_path):
    # NO-HALT (operator 2026-10-09): never capped. First failure alerts, the
    # RED_FLAG_AFTER-th raises ONE red flag, every cycle still retries.
    a, api = Adapter([pos()], apply=False, guard=False), Api()
    alerts = []
    for t in cycles(8):
        alerts += run(a, api, "live", tmp_path, now=t).alerts
    assert len(a.calls) == 8 and api.posted == []
    assert sum("not confirmed" in x and "retrying next cycle" in x for x in alerts) == 1
    assert sum("RED FLAG" in x for x in alerts) == 1
    assert pt.RED_FLAG_AFTER == 3 and any(f"failed {pt.RED_FLAG_AFTER} consecutive" in x for x in alerts)


def test_recovery_after_a_red_flag_is_announced_once(tmp_path):
    a, api = Adapter([pos()], apply=False, guard=False), Api()
    ts = cycles(6)
    for t in ts[:3]:
        run(a, api, "live", tmp_path, now=t)
    a.apply = True                                       # the venue starts applying the step
    alerts = run(a, api, "live", tmp_path, now=ts[3]).alerts
    assert sum("recovered after 3 consecutive failures" in x for x in alerts) == 1 and api.posted
    st = json.loads((tmp_path / pt.STATE_FILE).read_text())["t1"]
    assert "fail_streak" not in st and "red_flagged" not in st
    assert not any("recovered" in x for x in run(a, api, "live", tmp_path, now=ts[4]).alerts)


def test_failing_ticket_backs_off_but_never_stops(tmp_path):
    a, api = Adapter([pos()], apply=False, guard=False), Api()
    t = now_after(1)
    for _ in range(3):                                   # streaks 1, 2 retry the next cycle
        run(a, api, "live", tmp_path, now=t)
        t += timedelta(minutes=5)
    assert len(a.calls) == 3
    run(a, api, "live", tmp_path, now=t)                 # streak 3 -> waits RETRY_BACKOFF_BASE_S
    assert len(a.calls) == 3
    run(a, api, "live", tmp_path, now=t + timedelta(seconds=pt.RETRY_BACKOFF_BASE_S))
    assert len(a.calls) == 4
    assert [pt.retry_wait_s(n) for n in (1, 2, 3, 4, 5, 6, 50)] == [0, 0, 600, 1200, 2400, 3600, 3600]


def test_symbol_not_enabled_is_untouched(tmp_path):
    a, api = Adapter([pos()]), Api()
    run(a, api, "live", tmp_path, enabled=())     # tradeify_1 declares none
    assert a.calls == [] and api.posted == []


def test_off_does_nothing(tmp_path):
    a = Adapter([pos()])
    run(a, Api(), "off", tmp_path)
    assert a.calls == []


class LooseningAdapter(Adapter):
    """Simulates an edit form whose SL field is not a price: the venue ends
    up with a stop far below the one we had (unguarded adapter path)."""
    def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
        self.calls.append((position.symbol, stop_loss, take_profit, arm))
        if arm:
            self.positions[0].stop_loss = 50.0 if len(self.calls) == 1 else stop_loss
        return {"ok": True, "clicked": arm, "why": "x"}


def test_loosened_stop_is_not_restored_in_the_same_breath_and_retightens_next_cycle(tmp_path):
    # Manager review of #15316: no second modify_bracket call in this branch.
    # NO-HALT (operator 2026-10-09): no lock either -- the next cycle plans
    # from the looser RESTING SL and re-tightens it with a tighten-only step.
    a, api = LooseningAdapter([pos()], guard=False), Api()
    res = run(a, api, "live", tmp_path)
    assert len(a.calls) == 1                                   # the step only, no "restore"
    assert a.positions[0].stop_loss == 50.0                    # left as the venue has it
    assert any("SL LOOSENED" in x and "re-tightens" in x for x in res.alerts)
    assert not any("trail locked" in x for x in res.alerts) and api.posted == []
    run(a, api, "live", tmp_path)
    assert len(a.calls) == 2                                   # retried: not locked
    assert a.calls[1][1] > 50.0                                # a TIGHTEN from the resting 50
    assert a.positions[0].stop_loss > 50.0


def test_no_venue_quote_means_no_amend(tmp_path):
    a, api = Adapter([pos()]), Api()
    a.quote = None
    run(a, api, "live", tmp_path)
    assert a.calls == []


def test_stop_within_buffer_of_venue_bid_is_not_amended(tmp_path):
    a, api = Adapter([pos()]), Api()
    a.quote = {"bid": 103.1, "ask": 103.12}     # new stop 103.0; buffer 0.2 (0.1 x atr 2.0)
    run(a, api, "live", tmp_path)
    assert a.calls == []


def test_adapter_refusal_alerts_once_then_one_red_flag_and_keeps_trying(tmp_path):
    class Refusing(Adapter):
        def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
            self.calls.append((position.symbol, stop_loss, take_profit, arm))
            return {"ok": False, "clicked": False, "why": "refused: the SL/TP edit dialog is unmeasured"}
    a, api = Refusing([pos()]), Api()
    alerts = []
    for t in cycles(5):
        alerts += run(a, api, "live", tmp_path, now=t).alerts
    assert len(a.calls) == 5 and api.posted == []
    assert sum("refused by the adapter" in x and "RED FLAG" not in x for x in alerts) == 1
    assert sum("RED FLAG" in x for x in alerts) == 1


def test_an_exception_inside_the_step_is_contained(tmp_path):
    class Boom(Adapter):
        def read_quote(self, page, venue_symbol):
            raise TimeoutError("playwright")
    res = run(Boom([pos()]), Api(), "live", tmp_path)
    assert any("step failed (TimeoutError)" in x for x in res.alerts)


def test_unparsed_sl_after_amend_is_not_treated_as_loosened(tmp_path):
    class Blank(Adapter):
        def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
            self.calls.append((position.symbol, stop_loss, take_profit, arm))
            if arm:
                self.positions[0].stop_loss = None
            return {"ok": True, "clicked": arm, "why": "x"}
    a = Blank([pos()])
    res = run(a, Api(), "live", tmp_path)
    assert len(a.calls) == 1                       # no blind "restore" click
    assert any("not confirmed" in x for x in res.alerts)


def test_forming_leg_does_not_manage_its_signal_bar():
    # A ``decision_bar: forming`` leg (both live breakout legs) fires INSIDE
    # the bar that broke the channel: that bar is harness bar i, and the trail
    # starts at entry_i+1 (scripts/backtest_trend.py), one bar later.
    forming_leg = {k: v for k, v in SOL.items() if k != "decision_bar"}
    c = bars([(130, 99, 103), (104, 102, 103.5)], forming=(104, 103, 103.5))
    sig = T0 + timedelta(minutes=20)                         # inside the bar opening at T0
    p = pt.plan_trail(leg=forming_leg, direction="long", entry=100, initial_sl=95, signal_time=sig,
                      resting_sl=95, candles=c, now=now_after(2), price_step=0.01)
    assert p.bars == 1                                       # the T0 bar (high 130) is not replayed
    assert p.replay_sl == pytest.approx(104 - 7.0)           # extreme from the managed bar only
    closed = pt.plan_trail(leg=SOL, direction="long", entry=100, initial_sl=95, signal_time=sig,
                           resting_sl=95, candles=c, now=now_after(2), price_step=0.01)
    assert closed.bars == 2                                  # a closed-bar leg manages from the T0 bar
    assert closed.replay_sl == pytest.approx(130 - 7.0)


# ── the rollout guard (manager 2026-10-02 23:30Z) ────────────────────────


def test_every_step_carries_the_accounts_rollout_record(tmp_path):
    a = Adapter([pos()])
    run(a, Api(), "live", tmp_path)
    assert a.rollouts and a.rollouts[0] is not None
    assert a.rollouts[0].latch_path == tmp_path / "modify_rollout.json"   # the path _contain passes too
    assert a.rollouts[0].path == tmp_path / "modify_rollout_last.json"    # the non-blocking record


def test_a_verified_step_does_not_pause_the_next_one(tmp_path):
    # NO-HALT (operator 2026-10-09): the old latch paused every ticket after
    # one step until executor-clear-rollout. Now each cycle steps again.
    a, api = Adapter([pos()]), Api()
    alerts = []
    for _ in range(4):
        alerts += run(a, api, "live", tmp_path).alerts
    assert len(a.calls) == 4 and not alerts
    assert all(b[1] > prev[1] for prev, b in zip(a.calls, a.calls[1:]))    # each a further bounded tighten
    assert not (tmp_path / "modify_rollout.json").exists()


def test_a_stale_latch_and_a_stale_ticket_lock_are_ignored_and_removed(tmp_path):
    (tmp_path / "modify_rollout.json").write_text('{"state": "verify_failed", "at": 1}')
    (tmp_path / pt.STATE_FILE).write_text(json.dumps({"t1": {"locked": True, "rollout_paused_alerted": True}}))
    a, api = Adapter([pos()]), Api()
    res = run(a, api, "live", tmp_path)
    assert len(a.calls) == 1 and api.posted                             # trailed despite both
    assert not (tmp_path / "modify_rollout.json").exists()
    assert len(list(tmp_path.glob("modify_rollout.json.retired-*"))) == 1
    whats = [x["what"] for x in res.actions]
    assert "trail_stale_latch_removed" in whats and "trail_stale_lock_removed" in whats
    st = json.loads((tmp_path / pt.STATE_FILE).read_text())["t1"]
    assert "locked" not in st and "rollout_paused_alerted" not in st


def test_read_only_walks_even_with_the_latch_set(tmp_path):
    (tmp_path / "modify_rollout.json").write_text('{"state": "verified"}')
    a = Adapter([pos()])
    run(a, Api(), "read_only", tmp_path)
    assert a.calls == [("SOLUSD", pytest.approx(103.0), None, False)]


class _VerifyFailing(Adapter):
    """The guard's next-read verify fails on every step; the SL never moves."""
    def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
        self.calls.append((position.symbol, stop_loss, take_profit, arm))
        rollout.record("verify_failed", why="next read shows SL 95")
        return {"ok": False, "clicked": True, "rollout": "verify_failed",
                "why": "ROLLOUT VERIFY FAILED after Modify Position: x -- this step failed; the next cycle retries"}


def test_a_guard_verify_failure_does_not_stop_the_next_cycle_on_that_ticket(tmp_path):
    a, api = _VerifyFailing([pos()]), Api()
    res = run(a, api, "live", tmp_path)
    assert len(a.calls) == 1 and api.posted == []                       # no restore in the same breath
    assert any("ROLLOUT VERIFY FAILED" in x for x in res.alerts)
    assert not any("locked" in x for x in res.alerts)
    res2 = run(a, api, "live", tmp_path)                                # the very next cycle
    assert len(a.calls) == 2 and a.calls[1][1] == a.calls[0][1]         # same tighten from the resting SL
    assert not res2.alerts                                              # alerted once, not every tick
    assert all(sl > 95.0 for _, sl, _, _ in a.calls)                    # never a loosening request


def test_a_verify_failure_on_one_ticket_does_not_stop_another_ticket(tmp_path):
    class TwoApi(Api):
        def open_fills(self, account_id):
            return [{"ticket_id": "t1", "symbol": "SOLUSDT", "direction": "long", "status": "open"},
                    {"ticket_id": "t2", "symbol": "ETHUSDT", "direction": "long", "status": "open"}]

        def all_tickets(self, account_id):
            return [{"ticket_id": t, "strategy": "trend_donchian_sol_prop", "entry": 100, "sl": 95,
                     "signal_time": T0.isoformat()} for t in ("t1", "t2")]

    class HalfFailing(Adapter):
        def modify_bracket(self, page, position, stop_loss, take_profit, *, arm=False, rollout=None):
            if position.symbol == "SOLUSD":
                return _VerifyFailing.modify_bracket(self, page, position, stop_loss, take_profit,
                                                     arm=arm, rollout=rollout)
            return Adapter.modify_bracket(self, page, position, stop_loss, take_profit, arm=arm, rollout=rollout)

    eth = Position(symbol="ETHUSD", side="long", quantity=1, entry_price=100, stop_loss=95.0, take_profit=130)
    a, api = HalfFailing([pos(), eth]), TwoApi()
    two = ExecutorConfig(account_id="breakout_1", enabled_venue_symbols=["SOLUSD", "ETHUSD"],
                         symbols={"SOLUSDT": {"venue": "SOLUSD", "price_step": 0.01},
                                  "ETHUSDT": {"venue": "ETHUSD", "price_step": 0.01}})
    c = bars([(110, 99, 109)], forming=(109, 108, 108.5))
    for t in cycles(2):
        pt.run_trail_step(adapter=a, page=None, api=api, cfg=two, mode="live", state_dir=tmp_path,
                          candles_fn=lambda s, tf: c, now=t, legs={"trend_donchian_sol_prop": SOL})
    assert [x[0] for x in a.calls].count("SOLUSD") == 2                  # failing ticket retried
    assert [x[0] for x in a.calls].count("ETHUSD") == 2                  # the other ticket trails on
    assert eth.stop_loss > 95.0 and api.posted and all(b["ticket_id"] == "t2" for b in api.posted)


@pytest.mark.parametrize("side,resting,target,price", [("long", 95.0, 103.0, 109.0),
                                                        ("short", 105.0, 97.0, 91.0)])
def test_bounded_step_always_passes_the_guards_own_check(side, resting, target, price):
    from src.prop.platform.dxtrade import rollout_tighten_mismatch
    sl = pt.bounded_rollout_sl(side, resting, target, price, 0.01)
    assert sl is not None and abs(sl - resting) <= 0.25 * abs(price - resting)
    assert (sl > resting) if side == "long" else (sl < resting)
    quote = {"bid": price, "ask": price + 0.02} if side == "long" else {"bid": price - 0.02, "ask": price}
    assert rollout_tighten_mismatch(side, resting, 130.0, sl, None, quote) == []


def test_bounded_step_keeps_a_near_target_and_refuses_a_sub_step_move():
    assert pt.bounded_rollout_sl("long", 95.0, 96.0, 109.0, 0.01) == pytest.approx(96.0)
    assert pt.bounded_rollout_sl("long", 95.0, 95.004, 109.0, 0.01) is None


# ── trail crossed on the venue (PI-20261015-JWMGXOTH-0002) ─────────────────

CROSSED = bars([(120, 100, 119)], forming=(113, 111, 112))     # long replay 113, price 112


def test_trail_crossed_moves_the_stop_to_the_quote_minus_buffer_bounded_and_alerts_once(tmp_path):
    a, api = Adapter([pos()], guard=False), Api()
    a.quote = {"bid": 112.0, "ask": 112.02}
    res = run(a, api, "live", tmp_path, c=CROSSED)
    # exit stop = bid 112 - max(0.02, 0.112, 0.2) = 111.8; the bounded rollout steps toward it from 95
    assert len(a.calls) == 1 and a.calls[0][2] is None and a.calls[0][3] is True
    assert 95.0 < a.calls[0][1] <= 111.8
    assert sum("trail CROSSED" in x for x in res.alerts) == 1
    prev = a.positions[0].stop_loss
    for _ in range(8):
        res = run(a, api, "live", tmp_path, c=CROSSED)
        assert not any("trail CROSSED" in x for x in res.alerts)          # one alert per ticket
        cur = a.positions[0].stop_loss
        assert prev < cur <= 111.8                                       # each bounded step only tightens
        prev = cur
    # the ModifyRollout bound (<= 0.9 x 25% of the stop's distance from the quote per step) converges on the
    # exit stop; a stop already AT it is never amended again
    a.positions[0].stop_loss = 111.8
    n = len(a.calls)
    run(a, api, "live", tmp_path, c=CROSSED)
    assert len(a.calls) == n


def test_trail_crossed_never_loosens_a_tighter_resting_stop(tmp_path):
    a, api = Adapter([pos(sl=111.9)]), Api()
    a.quote = {"bid": 112.0, "ask": 112.02}
    run(a, api, "live", tmp_path, c=CROSSED)
    assert a.calls == []


def test_trail_crossed_without_a_quote_does_nothing(tmp_path):
    a, api = Adapter([pos()]), Api()
    a.quote = None
    run(a, api, "live", tmp_path, c=CROSSED)
    assert a.calls == []


# ---------------------------------------------- PROP-TRAIL-BAD-CANDLE-EXT: an implausible feed moves nothing

def test_implausible_feed_bounds_are_wide_and_pure():
    ok = bars([(104, 99, 103), (130, 60, 120)])                       # a big real move stays inside [0.5x, 2x]
    assert pt.implausible_feed(ok, 100.0) is None
    assert "bar low 22.93" in pt.implausible_feed(bars([(104, 99, 103), (90, 22.93, 85)]), 87.64)
    assert "bar high 250" in pt.implausible_feed(bars([(250, 99, 103)]), 100.0)
    assert pt.implausible_feed(bars([]), 100.0) is None


def test_a_corrupt_bar_skips_the_plan_and_names_the_bar():
    # the 2026-11-11 shape: a short at 87.64 whose feed carries a 22.93 low (real low 81.27)
    c = bars([(88, 86, 87), (87, 22.93, 85), (86, 84, 85)], forming=(86, 84, 85))
    p = pt.plan_trail(leg=SOL, direction="short", entry=87.64, initial_sl=89.10464286, signal_time=T0,
                      resting_sl=89.105, candles=c, now=now_after(3), price_step=0.001)
    assert p.action == "skip" and p.why.startswith(pt.IMPLAUSIBLE_FEED)
    assert p.detail["feed"]["min_low"] == pytest.approx(22.93) and p.detail["feed"]["n"] == 3
    clean = bars([(88, 86, 87), (87, 81.27, 85), (86, 84, 85)], forming=(86, 84, 85))
    assert pt.plan_trail(leg=SOL, direction="short", entry=87.64, initial_sl=89.10464286, signal_time=T0,
                         resting_sl=89.105, candles=clean, now=now_after(3), price_step=0.001).action != "skip"


def test_a_corrupt_feed_amends_nothing_sl_or_tp_and_alerts_once(tmp_path):
    a, api = Adapter([pos()]), Api()
    bad = bars([(110, 30, 109)], forming=(109, 108, 108.5))          # a 30 low on a long entered at 100
    first = run(a, api, "live", tmp_path, c=bad)
    second = run(a, api, "live", tmp_path, c=bad)
    assert a.calls == [] and api.posted == []                         # no SL step, no TP step, nothing reported
    assert len(first.alerts) == 1 and pt.IMPLAUSIBLE_FEED in first.alerts[0] and second.alerts == []
    good = run(a, api, "live", tmp_path)                              # a sane feed: trailing resumes
    assert a.calls and not good.alerts


def test_a_corrupt_feed_still_applies_an_approved_sl_floor(tmp_path):
    # PROP-FLOOR-ON-BAD-FEED: the 2026-11-12 shape, a floor approved on the ticket while the feed carries a
    # corrupt bar. The floor reads no candles, so it steps (bounded, tighten-only, quote-guarded) anyway.
    class FloorApi(Api):
        def all_tickets(self, account_id):
            return [{"ticket_id": "t1", "strategy": "trend_donchian_sol_prop", "entry": 100, "sl": 95,
                     "signal_time": T0.isoformat(), "sl_floor": 103.0}]
    a, api = Adapter([pos()], guard=False), FloorApi()
    bad = bars([(110, 30, 109)], forming=(109, 108, 108.5))
    res = run(a, api, "live", tmp_path, c=bad)
    assert a.calls and a.calls[0][1] > 95.0 and a.calls[0][1] <= 103.0   # tightened toward the floor, never past
    assert any(pt.IMPLAUSIBLE_FEED in x for x in res.alerts)            # the bad feed is still flagged


def test_a_corrupt_feed_ignores_a_floor_that_would_loosen(tmp_path):
    class LooseApi(Api):
        def all_tickets(self, account_id):
            return [{"ticket_id": "t1", "strategy": "trend_donchian_sol_prop", "entry": 100, "sl": 95,
                     "signal_time": T0.isoformat(), "sl_floor": 90.0}]
    a = Adapter([pos()], guard=False)
    run(a, LooseApi(), "live", tmp_path, c=bars([(110, 30, 109)], forming=(109, 108, 108.5)))
    assert a.calls == []


def test_structure_leg_tightens_before_a_bar_closes_after_the_signal_bar():
    """PROP-STRUCTURE-SL-LAG: no closed bar since the signal bar must not hold a structure leg's stop at the entry stop."""
    leg = {**SOL, "structure_exit": "pivot=2;sl_only"}
    # closed decision-bar leg: bars through T0 (the decision bar) are closed, the signal bar (T0+1h) is still forming
    c = bars([(101, 97, 98), (100, 90, 92), (99, 91, 93)], start=T0 - timedelta(hours=2), forming=(95, 92, 93))
    sig = T0 + timedelta(minutes=8)
    p = pt.plan_trail(leg=leg, direction="short", entry=100, initial_sl=105, signal_time=sig,
                      resting_sl=105, candles=c, now=T0 + timedelta(minutes=20), price_step=0.01)
    assert p.bars == 0
    assert p.why != "no closed bar since the signal bar"
    chand = pt.plan_trail(leg=SOL, direction="short", entry=100, initial_sl=105, signal_time=sig,
                          resting_sl=105, candles=c, now=T0 + timedelta(minutes=20), price_step=0.01)
    assert chand.why == "no closed bar since the signal bar"


def test_an_approved_sl_floor_applies_before_a_bar_closes_after_the_signal_bar():
    c = bars([(101, 97, 98)], start=T0 - timedelta(hours=1), forming=(99, 97, 98))
    p = pt.plan_trail(leg=SOL, direction="short", entry=100, initial_sl=105, signal_time=T0 + timedelta(minutes=8),
                      resting_sl=105, candles=c, now=T0 + timedelta(minutes=20), price_step=0.01, sl_floor=102.0)
    assert p.bars == 0 and p.action == "tighten" and p.sl == pytest.approx(102.0)


def test_the_trail_replays_from_the_emitted_stop_not_the_packages_current_stop(tmp_path):
    """PROP-STRUCTURE-SL-LAG: the tickets API's ``sl`` is the package's current stop; ``ticket_sl`` is the emitted one."""
    class TightenedApi(Api):
        def all_tickets(self, account_id):
            return [{"ticket_id": "t1", "strategy": "trend_donchian_sol_prop", "entry": 100, "sl": 99,
                     "ticket_sl": 95, "signal_time": T0.isoformat()}]
    a, api = Adapter([pos()], guard=False), TightenedApi()
    run(a, api, "live", tmp_path)
    assert a.calls == [("SOLUSD", pytest.approx(STEP_SL), None, True)]       # the same step as an untightened ticket
    assert "rollout step toward 103" in api.posted[0]["reason"]


def test_a_leg_with_no_trail_still_applies_an_approved_sl_floor():
    """PROP-FLOOR-NO-TRAIL (2026-12-04, velotrade_1 BTC claude_desk_macro): a non-trailing leg's approved
    meta.sl_floor used to be dropped by the 'leg declares no trail_mult/atr_stop_mult' skip."""
    leg = {"timeframe": "1d"}                                     # no trail_mult / atr_stop_mult
    c = bars([(101, 97, 98)], start=T0 - timedelta(hours=1), forming=(99, 97, 98))
    kw = {"leg": leg, "direction": "long", "entry": 100, "initial_sl": 90, "signal_time": T0, "resting_sl": 90,
          "candles": c, "now": T0 + timedelta(minutes=20), "price_step": 0.01}
    p = pt.plan_trail(**kw, sl_floor=95.0)
    assert p.action == "tighten" and p.sl == pytest.approx(95.0) and p.detail["source"] == "sl_floor_no_trail"
    assert pt.plan_trail(**kw).action == "skip"                   # no floor: unchanged skip
    assert pt.plan_trail(**kw, sl_floor=85.0).action == "skip"    # a floor that would loosen: never applied
    through = pt.plan_trail(**kw, sl_floor=99.0)                  # at/through the last close: never an instant stop
    assert through.action == "skip" and "through the current price" in through.why
    short = pt.plan_trail(**{**kw, "direction": "short", "entry": 100, "initial_sl": 110, "resting_sl": 110},
                          sl_floor=104.0)
    assert short.action == "tighten" and short.sl == pytest.approx(104.0)


# ----------------------------------------------------- PROP-VELOTRADE-TP-MISMATCH: the TP rule's entry bar anchor

def test_entry_bar_open_is_a_bar_timestamp_and_lets_the_donchian_rule_resolve_a_target():
    import pandas as pd
    from datetime import datetime, timezone
    from src.prop.prop_trail import entry_bar_open
    from src.runtime.tp_revision import plan_tp_revision

    leg = {"timeframe": "4h", "decision_bar": "closed", "donchian": 20,
           "tp_revision": {"rule": "donchian_measured_move", "width_mult": 0.5}}
    t0 = pd.Timestamp("2026-12-01 00:00", tz="UTC")
    ts = [t0 + pd.Timedelta(hours=4 * i) for i in range(60)]
    bars = pd.DataFrame({"timestamp": ts, "high": [1500.0 - i for i in range(60)],
                         "low": [1450.0 - i for i in range(60)]})
    sig = datetime(2026, 12, 4, 20, 18, 5, tzinfo=timezone.utc)           # wall clock, inside bar 20:00
    anchor = entry_bar_open(leg, sig, 240)
    assert anchor == datetime(2026, 12, 4, 16, 0, tzinfo=timezone.utc)    # closed leg: the bar BEFORE the one holding it
    assert entry_bar_open({**leg, "decision_bar": "forming"}, sig, 240) == datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
    closed = bars[bars["timestamp"] < pd.Timestamp("2026-12-10 00:00", tz="UTC")]
    kw = dict(leg=leg, direction="short", entry=1413.0, risk=75.0, bars=closed, ref_price=1380.0)
    assert plan_tp_revision(entry_time=sig, **kw) is None                 # the raw wall clock matches no bar (the bug)
    rev = plan_tp_revision(entry_time=anchor, **kw)
    assert rev is not None and rev.tp < 1380.0
