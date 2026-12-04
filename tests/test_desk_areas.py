"""Desk AREAS (row DESK-EXPANSION-BUILD, operator 2026-12-02 Q2-Q5): src/runtime/desk_event_trigger.py area detectors
(schedule, calendar_class, brief_condition), run_areas, and the shipped config/desk_areas.yaml."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from scripts.ops import desk_intake as di
from src.runtime import desk_event_trigger as det

cdr = di.cdr
ROOT = Path(__file__).resolve().parents[1]
AREAS = yaml.safe_load((ROOT / "config/desk_areas.yaml").read_text())["areas"]
# Wed 2026-12-02 15:05Z = 10:05 ET (EST, UTC-5): inside the 10:00 ET open wake and the 10:35 ET EIA entry is 30 min away.
WED = datetime(2026, 12, 2, 15, 5, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _wake_switches_all_on(tmp_path, monkeypatch):
    """Posting tests: the console switches default some wake types OFF (src/runtime/wake_toggles.py)."""
    from src.runtime import wake_toggles as _wt
    monkeypatch.setenv("RUNTIME_STATE_DIR", str(tmp_path / "_wt_state"))
    monkeypatch.setenv("RUNTIME_LOGS_DIR", str(tmp_path / "_wt_logs"))
    monkeypatch.delenv("WAKE_TOGGLES_REMOTE", raising=False)
    for _k in _wt.TOGGLES:
        _wt.set_toggle(_k, True, "test")


def _cfg(name):
    return dict(copy.deepcopy(AREAS[name]), area=name)


# --------------------------------------------------------------------------- the shipped config

def test_shipped_config_has_the_three_approved_areas_with_briefs_and_no_daily_event_cap():
    assert set(AREAS) == {"macro_followthrough", "us_etf", "commodities_energy"}
    for name, a in AREAS.items():
        assert a.get("enabled") is True and len(" ".join(str(a["brief"]).split())) > 200, name
        assert a["max_per_day"] is None, f"{name}: Q5 -- the 25/day figure is a measuring stick, never a cap"
        assert a["timeframe"] in det.TF_S and a["horizons"], name
    assert "brief_condition" in AREAS["macro_followthrough"]["detectors"]
    assert {"SPY", "QQQ", "IWM", "GLD", "TLT"} <= set(AREAS["us_etf"]["symbols"])
    assert {"MGC", "MHG", "MES", "USO", "SLV"} == set(AREAS["commodities_energy"]["symbols"])


def test_every_area_symbol_is_a_claude_desk_symbol_so_a_proposal_can_trade():
    leg = set(yaml.safe_load((ROOT / "config/strategies.yaml").read_text())["strategies"]["claude_desk"]["symbols"])
    for name, a in AREAS.items():
        assert set(a.get("symbols") or []) <= leg, (name, set(a.get("symbols") or []) - leg)


def test_cap_null_means_no_limit_and_missing_keeps_the_default():
    assert det._cap({"max_per_day": None}, "max_per_day", 12) is None
    assert det._cap({}, "max_per_day", 12) == 12
    assert det.cost_line({"wakes": []}, {"max_per_day": None}, WED)["usd_ceiling_per_day"] is None


# --------------------------------------------------------------------------- schedule / calendar_class

def test_open_wake_fires_once_at_ten_et_and_lists_the_pre_open_releases():
    events = [{"class": "adp", "time": "2026-12-02T13:15:00Z", "impact": 0.9},
              {"class": "ism", "time": "2026-12-02T15:00:00Z", "impact": 0.9},
              {"class": "cpi", "time": "2026-12-01T13:30:00Z", "impact": 0.9}]
    fs = det.detect_schedule("us_etf", _cfg("us_etf"), WED, events)
    (f,) = fs
    assert f["kind"] == "schedule" and f["symbol"] == "US_ETF" and "SPY" in f["symbols"]
    assert f["detail"]["event"] == "us_open_30m" and f["detail"]["at"] == "2026-12-02T15:00Z"
    assert [e["class"] for e in f["detail"]["today_events"]] == ["adp", "ism"]  # yesterday's CPI is not today's
    assert det.detect_schedule("us_etf", _cfg("us_etf"), WED + timedelta(minutes=30), events) == []  # window passed
    assert det.detect_schedule("us_etf", _cfg("us_etf"), WED.replace(day=5), events) == []  # Saturday


def test_open_wake_follows_new_york_dst():
    summer = datetime(2026, 7, 1, 14, 2, tzinfo=timezone.utc)  # 10:02 EDT
    assert det.detect_schedule("us_etf", _cfg("us_etf"), summer, [])[0]["detail"]["at"] == "2026-07-01T14:00Z"


def test_eia_wake_is_wednesday_only_and_dated_entries_fire_after_their_offset():
    cfg = _cfg("commodities_energy")
    at = WED.replace(hour=15, minute=40)  # 10:40 ET Wednesday
    assert [f["detail"]["event"] for f in det.detect_schedule("commodities_energy", cfg, at, [])] == ["eia_petroleum"]
    assert det.detect_schedule("commodities_energy", cfg, at + timedelta(days=1), []) == []
    cfg["detectors"]["schedule"]["dated"] = [{"name": "opec_plus", "time": "2026-12-06T12:00:00Z", "offset_min": 30}]
    t = datetime(2026, 12, 6, 12, 35, tzinfo=timezone.utc)
    (f,) = det.detect_schedule("commodities_energy", cfg, t, [])
    assert f["detail"]["event"] == "opec_plus" and f["key"] == "commodities_energy|schedule|opec_plus@2026-12-06T12:00Z"


def test_calendar_class_fires_after_the_release_for_its_classes_only():
    events = [{"class": "cpi", "time": "2026-12-10T13:30:00Z", "impact": 0.9},
              {"class": "jobless_claims", "time": "2026-12-10T13:30:00Z", "impact": 0.5},
              {"class": "treasury_auction", "time": "2026-12-10T13:30:00Z", "impact": 0.2}]
    cfg = _cfg("commodities_energy")
    t = datetime(2026, 12, 10, 13, 36, tzinfo=timezone.utc)
    assert [f["detail"]["event"] for f in det.detect_calendar_class("commodities_energy", cfg, t, events)] == ["cpi"]
    assert det.detect_calendar_class("commodities_energy", cfg, t - timedelta(minutes=4), events) == []  # before +5
    assert det.detect_calendar_class("commodities_energy", cfg, t + timedelta(minutes=30), events) == []


# --------------------------------------------------------------------------- brief_condition (macro follow-through)

BRIEF = {
    "schema": "desk_macro_brief/1", "brief_id": "DMB-20261202T1817Z", "info_cutoff_at": "2026-12-02T18:17:00Z",
    "trades": [{"proposal": {"symbol": "ETHUSDT", "side": "short", "timeframe": "1d", "horizon_bars": 5,
                             "entry": {"type": "limit", "level": 1700.0, "good_till_bars": 3},
                             "stop": {"level": 1775.0}, "tp": {"level": 1560.0}},
                "management": {"expected_path": "bounce then roll over",
                               "watch_for": [{"signal": "daily close above 1,775 (stop)", "check": {"kind": "close_above", "level": 1775.0}},
                                             {"signal": "daily close below 1,650: momentum confirms", "check": {"kind": "close_below", "level": 1650.0}},
                                             {"signal": "ETF flows turn positive"}],
                               "tighten_if": [{"signal": "low below 1,600: trail", "check": {"kind": "low_below", "level": 1600.0}}]}}]}


def _day(t0, close, low=None):
    return {"time": t0, "open": close, "high": close + 10, "low": low if low is not None else close - 10, "close": close}


def test_a_fresh_daily_close_fires_once_and_bracket_levels_and_unchecked_items_are_skipped():
    d0 = int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp())  # the 12-02 bar closes 12-03 00:00Z, after the cutoff
    daily = {"ETHUSDT": [_day(d0 - 86400, 1700.0), _day(d0, 1640.0)]}
    now = datetime(2026, 12, 3, 0, 4, tzinfo=timezone.utc)
    fs, unread = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now, [BRIEF],
                                             daily, {"ETHUSDT": []}, "1h")
    assert unread == []
    (f,) = fs
    assert f["kind"] == "brief_condition" and f["symbol"] == "ETHUSDT"
    assert f["key"] == "ETHUSDT|brief_condition|close_below|1650"
    d = f["detail"]
    assert d["brief_id"] == "DMB-20261202T1817Z" and d["group"] == "watch_for" and d["item_index"] == 1
    assert d["observed"]["close"] == 1640.0 and d["observed"]["closed_at"] == "2026-12-03T00:00Z"
    assert d["trade"]["side"] == "short" and d["trade"]["stop"] == 1775.0
    # a day later the same close is no longer news (max_fire_age_h 26)
    late, _ = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now + timedelta(hours=27),
                                          [BRIEF], daily, {"ETHUSDT": []}, "1h")
    assert late == []


def test_a_daily_bar_that_closed_before_the_brief_is_not_a_firing():
    d0 = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())  # closes 12-02 00:00Z, before the 18:17Z cutoff
    fs, _ = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"),
                                        datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc), [BRIEF],
                                        {"ETHUSDT": [_day(d0, 1600.0)]}, {"ETHUSDT": []}, "1h")
    assert fs == []


def test_an_intraday_low_fires_on_closed_bars_after_the_cutoff_and_unreadable_candles_are_named():
    h = int(datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc).timestamp())
    intra = {"ETHUSDT": [{"time": h, "open": 1650, "high": 1655, "low": 1590.0, "close": 1610}]}
    now = datetime(2026, 12, 2, 22, 1, tzinfo=timezone.utc)
    fs, _ = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now, [BRIEF],
                                        {"ETHUSDT": []}, intra, "1h")
    assert [(f["detail"]["group"], f["detail"]["check"]["kind"]) for f in fs] == [("tighten_if", "low_below")]
    fs, unread = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now, [BRIEF],
                                             {"ETHUSDT": None}, {"ETHUSDT": None}, "1h")
    assert fs == [] and set(unread) == {"ETHUSDT:1d", "ETHUSDT:1h"}


def test_us_equity_daily_close_is_the_session_close_not_midnight():
    bar = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc).timestamp()  # SPY's daily bar is stamped 05:00Z
    assert datetime.fromtimestamp(det.daily_close_ts("SPY", bar), timezone.utc) == datetime(2026, 12, 2, 21, 15, tzinfo=timezone.utc)
    assert det.daily_close_ts("ETHUSDT", 0) == 86400.0


def test_superseded_briefs_are_dropped(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(dict(BRIEF, brief_id="A")))
    (tmp_path / "b.json").write_text(json.dumps(dict(BRIEF, brief_id="B", supersedes="A")))
    (tmp_path / "x.json").write_text("not json")
    assert [b["brief_id"] for b in det.load_briefs(tmp_path)] == ["B"]


def test_market_closed_is_all_symbols_closed():
    sat = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
    assert det.market_closed({"symbols": ["SPY", "QQQ"]}, sat) is True
    assert det.market_closed({"symbol": "ETHUSDT"}, sat) is False
    assert det.market_closed({"symbols": ["SPY"]}, WED) is False


# --------------------------------------------------------------------------- run_areas end to end (fakes)

class _Http:
    def __init__(self, code=201):
        self.code, self.posts = code, []

    def __call__(self, method, url, body, auth):
        self.posts.append((method, url, json.loads(body)))
        return self.code, {"html_url": "u"}


def _stage(tmp_path, trig):
    p = copy.deepcopy(cdr.GOOD_SCAN)
    p["meta"]["trigger"] = trig
    st = tmp_path / "stage"
    from scripts.ops import desk_branch
    assert desk_branch.publish(p, st, det.TRIGGER_POINTER)["state"] == "ok"
    return st


def _areas(tmp_path, now, *, briefs=(), events=(), http=None, areas=None, bars=None):
    http = http or _Http()
    calls = []

    def build(f, cfg, text):
        calls.append((f, cfg, det.trigger_record(f, cfg)))
        return _stage(tmp_path / f"s{len(calls)}", det.trigger_record(f, cfg)), None

    res = det.run_areas(areas=areas if areas is not None else {k: copy.deepcopy(v) for k, v in AREAS.items()},
                        now_fn=lambda: now, logs=tmp_path / "logs", receipt=tmp_path / "area_receipt.json",
                        events_fn=lambda: list(events), briefs_fn=lambda: list(briefs),
                        bars_fn=bars or (lambda syms, tf, n: {s: [] for s in syms}), auth_fn=lambda: "tok",
                        fetch=lambda url, auth: (404, None), http=http, pr_fn=lambda: 7, build_fn=build,
                        commit_fn=lambda *a, **k: ("c" * 40, None), calendar_fn=None)
    labels = [json.loads(x) for x in (tmp_path / "logs" / "trigger_labels.jsonl").read_text().splitlines()] \
        if (tmp_path / "logs" / "trigger_labels.jsonl").exists() else []
    return res, calls, http, labels


def test_open_wake_lands_an_area_packet_and_posts_a_marker_naming_the_area(tmp_path):
    res, calls, http, labels = _areas(tmp_path, WED)
    assert res["areas"]["us_etf"]["state"] == "posted"
    (f, cfg, trig), = [c for c in calls if c[1]["area"] == "us_etf"]
    assert trig["symbol"] == "US_ETF" and trig["detail"]["area"] == "us_etf" and "SPY" in trig["detail"]["symbols"]
    assert trig["detail"]["area_brief"].startswith("US-SESSION ETF")
    bodies = [b["body"] for _, _, b in http.posts]
    (body,) = [b for b in bodies if "us_etf" in b]
    marker = json.loads(body.split(det.dpw.marker_module().MARKER, 1)[1].rsplit("-->", 1)[0])
    assert marker["kind"] == "desk-trigger-wake" and marker["area"] == "us_etf" and "area_brief" not in json.dumps(marker)
    assert res["wakes_today"]["areas"] >= 1 and res["measuring_stick_wakes_per_day"] == 25
    assert any(x.get("area") == "us_etf" and x["disposition"] == "posted" for x in labels)
    assert json.loads((tmp_path / "area_receipt.json").read_text())["areas"]["us_etf"]["state"] == "posted"
    # next pass, same occurrence: deduped, no second wake
    res2, calls2, _, _ = _areas(tmp_path, WED + timedelta(minutes=2))
    assert [c for c in calls2 if c[1]["area"] == "us_etf"] == []


def test_a_firing_while_every_market_is_closed_waits_and_wakes_at_the_open(tmp_path):
    spy_brief = copy.deepcopy(BRIEF)
    t = spy_brief["trades"][0]
    t["proposal"].update(symbol="SPY", stop={"level": 760.0}, tp={"level": 700.0})
    t["management"] = {"watch_for": [{"signal": "daily close below 735", "check": {"kind": "close_below", "level": 735.0}}]}
    spy_brief["info_cutoff_at"] = "2026-12-03T13:00:00Z"
    bar = int(datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc).timestamp())  # closes 21:15Z Thursday
    def bars(syms, tf, n):
        return {s: ([_day(bar, 730.0)] if tf == "1d" else []) for s in syms}
    only = {"macro_followthrough": copy.deepcopy(AREAS["macro_followthrough"])}
    after_close = datetime(2026, 12, 3, 21, 20, tzinfo=timezone.utc)
    res, calls, _, labels = _areas(tmp_path, after_close, briefs=[spy_brief], areas=only, bars=bars)
    assert calls == [] and res["areas"]["macro_followthrough"]["held_market_closed"] == 1
    assert [x["disposition"] for x in labels] == ["market_closed"]
    res, calls, _, labels = _areas(tmp_path, after_close + timedelta(minutes=2), briefs=[spy_brief], areas=only, bars=bars)
    assert calls == [] and [x["disposition"] for x in labels] == ["market_closed"]  # labelled once while it waits
    open_ = datetime(2026, 12, 4, 14, 31, tzinfo=timezone.utc)  # Friday 09:31 ET, still inside max_fire_age_h (26 h)
    res, calls, _, _ = _areas(tmp_path, open_, briefs=[spy_brief], areas=only, bars=bars)
    assert res["areas"]["macro_followthrough"]["state"] == "posted"
    assert calls[0][0]["symbol"] == "SPY" and calls[0][2]["detail"]["brief_id"] == "DMB-20261202T1817Z"


def test_a_rate_limited_area_firing_is_retried_not_dropped(tmp_path):
    events = [{"class": "cpi", "time": "2026-12-10T13:30:00Z", "impact": 0.9}]
    cfg = copy.deepcopy(AREAS["commodities_energy"])
    cfg["max_per_hour"] = 0  # every firing is hour-capped this pass
    t = datetime(2026, 12, 10, 13, 36, tzinfo=timezone.utc)
    res, calls, _, labels = _areas(tmp_path, t, events=events, areas={"commodities_energy": cfg})
    assert calls == [] and [x["disposition"] for x in labels] == ["hour_cap"]
    cfg["max_per_hour"] = 2
    res, calls, _, _ = _areas(tmp_path, t + timedelta(minutes=2), events=events, areas={"commodities_energy": cfg})
    assert res["areas"]["commodities_energy"]["state"] == "posted" and calls[0][0]["detail"]["event"] == "cpi"


def test_an_area_detector_failure_is_named_and_one_area_never_stops_the_next(tmp_path):
    def boom():
        raise RuntimeError("x")
    res = det.run_areas(areas={"macro_followthrough": copy.deepcopy(AREAS["macro_followthrough"]),
                               "us_etf": copy.deepcopy(AREAS["us_etf"])},
                        now_fn=lambda: WED, logs=tmp_path, receipt=tmp_path / "r.json", events_fn=list,
                        briefs_fn=boom, bars_fn=lambda s, tf, n: {x: [] for x in s}, auth_fn=lambda: None,
                        fetch=lambda u, a: (404, None), calendar_fn=None)
    assert "macro_briefs: RuntimeError" in res["areas"]["macro_followthrough"]["unread"]
    assert res["areas"]["us_etf"]["state"] == "could_not_commit"  # it fired (no credential in this test), not skipped


def test_disabled_and_missing_config_states(tmp_path):
    res = det.run_areas(areas={"us_etf": {"enabled": False}}, now_fn=lambda: WED, logs=tmp_path, receipt=tmp_path / "r.json")
    assert res["areas"]["us_etf"] == {"state": "disabled"}
    res = det.run_areas(areas={}, now_fn=lambda: WED, logs=tmp_path, receipt=tmp_path / "r.json")
    assert res["state"] == "no_areas"


def test_the_trigger_thread_runs_the_areas_after_the_crypto_pass():
    src = (ROOT / "src/runtime/desk_event_trigger.py").read_text()
    body = src.split("def _run_locked() -> None:", 1)[1].split("def kick(", 1)[0]
    assert body.index("run_once()") < body.index("run_areas()")


def test_the_area_trigger_record_passes_the_packet_schema(tmp_path):
    f = det.detect_schedule("us_etf", _cfg("us_etf"), WED, [])[0]
    p = copy.deepcopy(cdr.GOOD_SCAN)
    p["meta"]["trigger"] = det.trigger_record(f, _cfg("us_etf"))
    assert not [x for x in cdr.packet_problems(p, json.loads(cdr.PACKET_SCHEMA.read_text())) if "trigger" in x]


def test_the_diag_route_serves_the_area_receipt():
    src = (ROOT / "src/web/api/routers/diag.py").read_text()
    assert '"desk_area_trigger_receipt": _DESK_AREA_TRIGGER_RECEIPT' in src


def test_position_items_fire_only_on_an_open_symbol_and_an_unread_book_never_silences():
    h = int(datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc).timestamp())
    intra = {"ETHUSDT": [{"time": h, "open": 1650, "high": 1655, "low": 1590.0, "close": 1610}]}
    now = datetime(2026, 12, 2, 22, 1, tzinfo=timezone.utc)
    def run(book):
        return det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now, [BRIEF],
                                           {"ETHUSDT": []}, intra, "1h", book)[0]
    assert run(set()) == []                       # the book was read and nothing is open on ETH: a trail has nothing to act on
    assert len(run({"ETHUSDT"})) == 1             # open: the tighten_if fires
    assert len(run(None)) == 1                    # could not look: fire, never silence on doubt
    hourly = {"system_book": {"read_state": "read", "items": [{"symbol": "ETHUSDT", "status": "open"},
                                                              {"symbol": "SOLUSDT", "status": "near_signal"}]}}
    assert det.open_symbols_of(hourly) == {"ETHUSDT"}
    assert det.open_symbols_of({"system_book": {"read_state": "could_not_look"}}) is None


def test_position_items_need_the_desks_own_position_on_the_trades_side_not_a_strategy_leg():
    """DESK-INFRA 2026-12-04: gld_pullback_1d SHORT kept a brief's closed claude_desk_macro GLD LONG 'open' and a tighten_if
    wake posted for a position that was already closed."""
    h = int(datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc).timestamp())
    intra = {"ETHUSDT": [{"time": h, "open": 1650, "high": 1655, "low": 1590.0, "close": 1610}]}
    now = datetime(2026, 12, 2, 22, 1, tzinfo=timezone.utc)
    side = BRIEF["trades"][0]["proposal"]["side"]
    other = "short" if side == "long" else "long"

    def run(positions):
        return det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"), now, [BRIEF],
                                           {"ETHUSDT": []}, intra, "1h", {"ETHUSDT"}, open_positions=positions)[0]
    assert run({("ETHUSDT", side)}) and len(run({("ETHUSDT", side)})) == 1      # the desk holds this side: fires
    assert run({("ETHUSDT", other)}) == []                                      # only the opposite side open: nothing to act on
    assert run(set()) == []                                                      # nothing open
    assert len(run(None)) == 1                                                   # could not look: never silence on doubt
    hourly = {"system_book": {"read_state": "read", "items": [
        {"symbol": "GLD", "status": "open", "leg": "gld_pullback_1d", "side": "short"},
        {"symbol": "GLD", "status": "closed", "leg": "claude_desk_macro", "side": "long"},
        {"symbol": "SPY", "status": "open", "leg": "claude_desk", "side": "long"},
        {"symbol": "XLU", "status": "open", "side": "Long"}]}}
    assert det.open_desk_positions_of(hourly) == {("SPY", "long"), ("XLU", "long")}
    assert det.open_desk_positions_of({"system_book": {"read_state": "could_not_look"}}) is None


def test_the_same_condition_restated_by_two_briefs_is_one_firing():
    d0 = int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp())
    again = dict(copy.deepcopy(BRIEF), brief_id="DMB-20261202T2000Z", info_cutoff_at="2026-12-02T20:00:00Z")
    fs, _ = det.detect_brief_conditions("macro_followthrough", _cfg("macro_followthrough"),
                                        datetime(2026, 12, 3, 0, 4, tzinfo=timezone.utc), [BRIEF, again],
                                        {"ETHUSDT": [_day(d0, 1640.0)]}, {"ETHUSDT": []}, "1h")
    assert [f["key"] for f in fs] == ["ETHUSDT|brief_condition|close_below|1650"]


def test_a_brief_condition_marker_says_whether_it_is_an_entry_cue_or_a_position_instruction():
    entry = {"packet_id": "DP-20261202T2200Z-x", "packet_sha": "a" * 64, "commit": "c" * 40, "area": "macro_followthrough",
             "trigger": {"kind": "brief_condition", "symbol": "ETHUSDT", "bar": "b", "detail": {"group": "tighten_if"}}}
    assert "OPEN macro position" in det.render_marker(entry, WED)
    entry["trigger"]["detail"]["group"] = "watch_for"
    body = det.render_marker(entry, WED)
    assert "entry cue" in body and "area `macro_followthrough`" in body


def test_a_symbol_level_area_firing_builds_its_packet_on_the_whole_area():
    """DESK-INFRA 2026-12-04: a MES level_break in commodities_energy built a MES-only packet; the area brief names five symbols."""
    area = ["MGC", "MHG", "MES", "USO", "SLV"]
    f_sym = {"kind": "level_break", "symbol": "MES", "bar": "b", "key": "k"}
    f_area = {"kind": "schedule", "symbol": "AREA", "symbols": ["MGC", "MES"], "bar": "b", "key": "k2"}
    det.spread_area_symbols([f_sym, f_area], area)
    assert f_sym["symbols"] == ["MES", "MGC", "MHG", "USO", "SLV"]    # trigger symbol first, then the rest of the area
    assert f_area["symbols"] == ["MGC", "MES"]                         # an area-level firing keeps the symbols it named
    g = {"kind": "brief_condition", "symbol": "GLD", "bar": "b", "key": "k3"}
    det.spread_area_symbols([g], [])                                   # an area with no symbols list (macro_followthrough)
    assert "symbols" not in g
