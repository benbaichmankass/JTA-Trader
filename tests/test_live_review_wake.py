"""LTR-1B part B: the live-review wake (due event -> one ops-flags comment)."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("lrw", ROOT / "scripts/ops/live_review_wake.py")
lrw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lrw)

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
CFG = lrw.load_cfg()


def due(*pkgs):
    return {"read_state": "looked", "due_count": len(pkgs), "generated_at": NOW.isoformat(),
            "due": list(pkgs)}


def pkg(pid="pkg-1", acct="bybit_2", events=(("r_milestone", 1),)):
    return {"order_package_id": pid, "leg": "ada_pullback_2h", "symbol": "ADAUSDT", "account_id": acct,
            "telemetry_updated_at": NOW.isoformat(),
            "events": [{"event": e, "level": lvl, "why": "x"} for e, lvl in events]}


def posted_from(plan, at):
    body = lrw.render(plan, at, "run")
    return lrw.parse_markers([{"body": body}])


def test_listed_accounts_wake_an_unlisted_one_does_not():
    # paper is in scope since the operator's 2026-10-26 "All accounts now"
    p = lrw.plan(due(pkg(), pkg("pkg-2", acct="bybit_1"), pkg("pkg-3", acct="oanda_practice")), [], CFG, NOW)
    assert p["kind"] == "wake" and [e["order_package_id"] for e in p["entries"]] == ["pkg-1", "pkg-2"]


def test_daily_floor_never_wakes():
    p = lrw.plan(due(pkg(events=(("daily_floor", "2026-10-26"),))), [], CFG, NOW)
    assert p["kind"] == "quiet"


def test_dedupe_and_cooldown_round_trip_through_the_marker():
    first = lrw.plan(due(pkg()), [], CFG, NOW)
    posted = posted_from(first, NOW - timedelta(minutes=10))
    assert posted[0]["entries"][0]["event"] == "r_milestone"
    assert lrw.plan(due(pkg()), posted, CFG, NOW)["kind"] == "quiet"            # same level: deduped
    nxt = due(pkg(events=(("r_milestone", 2),)))
    # LTR-PROFIT-TRIGGER-COOLDOWN (operator 2026-12-05): r_milestone is cooldown-exempt, a NEW level wakes at once
    assert lrw.plan(nxt, posted, CFG, NOW)["kind"] == "wake"
    # a NON-exempt event keeps the poster's per-(package, event) cooldown: a second swing level inside it is quiet
    s1 = due(pkg(events=(("swing", "s1"),)))
    sposted = posted_from(lrw.plan(s1, [], CFG, NOW), NOW - timedelta(minutes=10))
    nxt = due(pkg(events=(("swing", "s2"),)))
    assert lrw.plan(nxt, sposted, CFG, NOW)["kind"] == "quiet"                  # new level, in cooldown
    later = NOW + timedelta(minutes=lrw.COOLDOWN_MIN)
    assert lrw.plan(nxt, sposted, CFG, later)["kind"] == "wake"                 # cooldown over
    gb = due(pkg(events=(("giveback", 1.5),)))
    gposted = posted_from(lrw.plan(gb, [], CFG, NOW), NOW - timedelta(minutes=5))
    assert lrw.plan(due(pkg(events=(("giveback", 2.0),))), gposted, CFG, NOW)["kind"] == "wake"  # exempt


def test_one_package_on_two_accounts_is_one_entry():
    p = lrw.plan(due(pkg(acct="bybit_2"), pkg(acct="bybit_portfolio")), [], CFG, NOW)
    assert len(p["entries"]) == 1 and p["entries"][0]["accounts"] == ["bybit_2", "bybit_portfolio"]


def test_could_not_look_flags_once_then_quiet():
    bad = {"read_state": "could_not_look", "due_count": None, "reason": "telemetry_table_absent"}
    p = lrw.plan(bad, [], CFG, NOW)
    assert p["kind"] == "could_not_look"
    posted = posted_from(p, NOW - timedelta(minutes=30))
    assert lrw.plan(bad, posted, CFG, NOW)["kind"] == "quiet"
    assert lrw.plan(bad, posted, CFG, NOW + timedelta(hours=7))["kind"] == "could_not_look"


def test_marker_carries_the_fields_the_manager_needs():
    m = posted_from(lrw.plan(due(pkg()), [], CFG, NOW), NOW)[0]["entries"][0]
    assert {"order_package_id", "leg", "accounts", "event", "level", "due_at"} <= set(m)
    assert json.dumps(m)


def test_cli_from_file_prints_and_does_not_post(tmp_path):
    f = tmp_path / "d.json"
    f.write_text(json.dumps(due(pkg())))
    assert lrw.main(["--from-file", str(f)]) == 0


def test_wake_comment_prints_packet_health_even_for_an_omitted_packet():
    """PACKET-HEALTH (2026-11-05): the manager sees a defective packet without trusting the reviewer."""
    w = lrw
    bad = {"packet_health": {"status": "degraded", "defects": [
        {"field": "priced_options.candles", "reason": "candles_missing", "count": 3, "denominator": 5}]}}
    assert w.health_line("pkg-1", bad) == "PACKET HEALTH `pkg-1`: degraded (candles_missing @ priced_options.candles 3/5)"
    assert "no defects" in w.health_line("pkg-1", {"packet_health": {"status": "ok", "defects": []}})
    assert "could_not_look" in w.health_line("pkg-1", {})   # no block is never "ok"


def test_render_carries_the_health_line_for_a_built_bundle():
    entry = {"order_package_id": "pkg-1", "leg": "l", "symbol": "S", "accounts": ["a"], "event": "mechanics", "level": 1,
             "why": "w", "due_at": "t"}
    p = {"kind": "wake", "entries": [entry]}
    bundles = {"pkg-1": {"state": "built", "packet_sha": "0" * 64, "table_path": None, "table": None,
                         "packet": {"review_id": "LR-x", "packet_health": {"status": "degraded", "defects": [
                             {"field": "mechanics", "reason": "venue_read_unreachable", "count": 1, "denominator": 1}]}}}}
    body = lrw.render(p, NOW, "run", bundles)
    assert "PACKET HEALTH `pkg-1`: degraded (venue_read_unreachable @ mechanics 1/1)" in body


import pytest as _pytest_wt  # noqa: E402


@_pytest_wt.fixture(autouse=True)
def _wake_switches_all_on(tmp_path, monkeypatch):
    """These tests exercise posting; the console switches default some types OFF (src/runtime/wake_toggles.py)."""
    from src.runtime import wake_toggles as _wt
    monkeypatch.setenv("RUNTIME_STATE_DIR", str(tmp_path / "_wt_state"))
    monkeypatch.setenv("RUNTIME_LOGS_DIR", str(tmp_path / "_wt_logs"))
    monkeypatch.delenv("WAKE_TOGGLES_REMOTE", raising=False)
    for _k in _wt.TOGGLES:
        _wt.set_toggle(_k, True, "test")


def test_prop_package_carries_all_its_accounts_and_the_prop_label():
    from src.runtime import wake_toggles as wt
    d = pkg("pkg-prop", acct="breakout_2")
    d["accounts"] = ["breakout_2", "tradeify_1", "velotrade_1"]
    p = lrw.plan(due(d), [], CFG, NOW)
    assert p["kind"] == "wake" and p["entries"][0]["accounts"] == ["velotrade_1"]  # breakout_2 on ice 2026-11-12 (#25306), tradeify_1 retired 2026-12-05: neither is on the reviewed-accounts list
    assert wt.ltr_label(p["entries"]) == "prop"


def test_a_failed_marker_entry_blocks_a_repost_for_ten_minutes_then_is_due_again():
    """LTR-FAILED-MARKER-RETRY: a could_not_commit wake started no reviewer; it must not suppress the review forever."""
    import sys as _s
    from datetime import datetime, timedelta, timezone
    from pathlib import Path as _P
    _s.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts" / "ops"))
    import live_review_wake as wake
    now = datetime(2026, 11, 25, 19, 40, tzinfo=timezone.utc)
    cfg = wake.load_cfg()
    acct = sorted(cfg["accounts"])[0]
    doc = {"read_state": "looked", "due_count": 1, "generated_at": now.isoformat(),
           "due": [{"order_package_id": "pkg-1", "account_id": acct, "telemetry_updated_at": now.isoformat(),
                    "events": [{"event": "near_target", "level": 1, "why": "x"}]}]}
    ent = {"order_package_id": "pkg-1", "event": "near_target", "level": 1, "evidence_state": "could_not_commit"}

    def marker(at, e):
        return [{"kind": "wake", "posted_at": at.isoformat(), "entries": [e]}]
    assert wake.plan(doc, marker(now - timedelta(minutes=3), ent), cfg, now)["kind"] != "wake"   # just posted
    assert wake.plan(doc, marker(now - timedelta(minutes=12), ent), cfg, now)["kind"] == "wake"  # retried
    ok = dict(ent, evidence_state="committed")
    assert wake.plan(doc, marker(now - timedelta(minutes=12), ok), cfg, now)["kind"] != "wake"   # a good one stays deduped

def test_a_build_timeout_names_the_reads_still_in_flight(monkeypatch):
    """LTR-PACKET-BUILD-TIMEOUT: could_not_build used to record only 'TimeoutExpired'."""
    import subprocess as sp
    import json as _j
    import sys as _s
    from pathlib import Path as _P
    _s.path.insert(0, str(_P(__file__).resolve().parents[1] / "scripts" / "ops"))
    import live_review_wake as wake

    def fake_run(cmd, **kw):
        _P(kw["env"]["LTR_STAGE_FILE"]).write_text(_j.dumps(["bybit_open_orders", "prop_status:tradeify_1"]))
        raise sp.TimeoutExpired(cmd, 180)
    monkeypatch.setattr(wake.subprocess, "run", fake_run)
    b = wake.build_bundle("pkg-1")
    assert b["state"] == "could_not_build" and "TimeoutExpired after 180s" in b["reason"]
    assert "bybit_open_orders" in b["reason"] and "prop_status:tradeify_1" in b["reason"]


# --- LTR-WAKE-ACTIONS-ERRPATH-IMPORT (2026-11-25): the HTTP error path must work on the Actions runner, where the script
# is run as `python3 scripts/ops/live_review_wake.py` and the repo root is NOT on sys.path.
_ERRPATH_PROBE = r"""
import importlib.util, io, json, sys, urllib.error, urllib.request
repo = sys.argv[1]
assert repo not in sys.path and "src" not in sys.modules      # the runner condition
spec = importlib.util.spec_from_file_location("lrw", repo + "/scripts/ops/live_review_wake.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
if len(sys.argv) > 2 and sys.argv[2] == "no-src":
    sys.modules["src.runtime.live_review_wake_post"] = None       # import raises ImportError
    sys.modules["src.runtime"] = None
    sys.modules["src"] = None
def boom(req, timeout=None):
    raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b'{"message": "Not Found"}'))
urllib.request.urlopen = boom
code, doc = m.http_json("GET", "https://api.github.com/repos/x/y/contents/z", None, "token t")
print(json.dumps([code, doc]))
"""


def _run_errpath(tmp_path, *extra):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-I", "-c", _ERRPATH_PROBE, str(ROOT), *extra], cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_http_error_path_works_without_src_on_sys_path(tmp_path):
    code, doc = _run_errpath(tmp_path)
    assert code == 404
    assert doc == {"_error": {"message": "Not Found"}}


def test_http_error_path_falls_back_when_src_cannot_be_imported(tmp_path):
    code, doc = _run_errpath(tmp_path, "no-src")
    assert code == 404
    assert doc == {"_error": {"message": "Not Found"}}
