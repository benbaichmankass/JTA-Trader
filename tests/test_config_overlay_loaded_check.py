"""VM-OVERLAY-RESET-WINDOW: ``config_overlay.check_loaded_roster`` alerts when the TRADER's loaded accounts roster differs
from main + overlay on 2 consecutive checks, or an overlay file vanished. MEASURED 2026-12-03 19:50:06Z-20:04Z: the trader
held main's roster (tlt_pullback_1h on alpaca_live/alpaca_portfolio, real money) for ~14 min and nothing said so."""
from __future__ import annotations

import json
import time
from pathlib import Path

from src.config import config_overlay as co

MAIN = """accounts:
  alpaca_live:
    strategies: [tqqq_trend_long_1d, tlt_pullback_1h]
  alpaca_paper:
    strategies: [spy_trend_long_1d]
  retired_acct:
    enabled: false
    strategies: [x]
"""
OVERLAY = """accounts:
  alpaca_live:
    strategies:
      __remove__: [tlt_pullback_1h]
  alpaca_paper:
    strategies:
      __append__: [tlt_pullback_1h]
"""
GOOD = {"alpaca_live": ["tqqq_trend_long_1d"], "alpaca_paper": ["spy_trend_long_1d", "tlt_pullback_1h"]}
MAIN_ROSTER = {"alpaca_live": ["tqqq_trend_long_1d", "tlt_pullback_1h"], "alpaca_paper": ["spy_trend_long_1d"]}


def _setup(tmp: Path, overlay: str | None = OVERLAY) -> tuple[Path, Path]:
    ov = tmp / "overlay"
    (ov / "config").mkdir(parents=True)
    if overlay is not None:
        (ov / "config" / "accounts.yaml").write_text(overlay)
    return ov, tmp / "repo"


def _status(tmp: Path, roster: dict, *, snap: float | None = None, held: str = "loaded") -> Path:
    from datetime import datetime, timezone
    ts = datetime.fromtimestamp(snap if snap is not None else time.time(), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    p = tmp / "runtime_status.json"
    p.write_text(json.dumps({"process": {"snapshot_utc": ts, "accounts_yaml": {
        "held_state": held, "loaded_at_utc": ts, "resolved": {k: {"strategies": v} for k, v in roster.items()}}}}))
    return p


def _check(tmp: Path, ov: Path, repo: Path, status: Path, alerts: list):
    return co.check_loaded_roster(ov, repo, status, tmp / "state.json", main_text_fn=lambda _r, _rel: MAIN,
                                  alert_fn=lambda *a: alerts.append(a))


def test_matching_roster_is_ok_and_silent(tmp_path):
    ov, repo = _setup(tmp_path)
    alerts: list = []
    st = _check(tmp_path, ov, repo, _status(tmp_path, GOOD), alerts)
    assert st["state"] == "ok" and st["expected_basis"] == "main + overlay"
    assert alerts == []


def test_main_roster_loaded_alerts_on_second_consecutive_check_only_once(tmp_path):
    """The 19:50Z incident: the process holds main's roster while the overlay says otherwise."""
    ov, repo = _setup(tmp_path)
    alerts: list = []
    s = _status(tmp_path, MAIN_ROSTER)
    first = _check(tmp_path, ov, repo, s, alerts)
    assert first["state"] == "diverged" and first["streak"] == 1
    assert alerts == []  # one tick of reload lag is normal: no alert yet
    second = _check(tmp_path, ov, repo, s, alerts)
    assert second["streak"] == 2 and second["alerted"] is True
    assert len(alerts) == 1 and alerts[0][0] == "config_overlay_roster_diverged"
    assert "tlt_pullback_1h" in alerts[0][2] and "alpaca_live" in alerts[0][2]
    _check(tmp_path, ov, repo, s, alerts)
    assert len(alerts) == 1  # one alert per divergence, not one per tick
    ok = _check(tmp_path, ov, repo, _status(tmp_path, GOOD), alerts)
    assert ok["state"] == "ok" and len(alerts) == 1


def test_one_tick_lag_then_reload_never_alerts(tmp_path):
    ov, repo = _setup(tmp_path)
    alerts: list = []
    _check(tmp_path, ov, repo, _status(tmp_path, MAIN_ROSTER), alerts)
    assert _check(tmp_path, ov, repo, _status(tmp_path, GOOD), alerts)["state"] == "ok"
    assert alerts == []


def test_unreadable_or_stale_status_is_unknown_not_ok(tmp_path):
    ov, repo = _setup(tmp_path)
    alerts: list = []
    assert _check(tmp_path, ov, repo, tmp_path / "missing.json", alerts)["state"] == "unknown"
    stale = _status(tmp_path, GOOD, snap=time.time() - 3600)
    assert _check(tmp_path, ov, repo, stale, alerts)["state"] == "unknown"
    never = _status(tmp_path, GOOD, held="never_loaded")
    assert _check(tmp_path, ov, repo, never, alerts)["state"] == "unknown"
    assert alerts == []


def test_unknown_between_two_divergent_checks_keeps_the_streak(tmp_path):
    ov, repo = _setup(tmp_path)
    alerts: list = []
    _check(tmp_path, ov, repo, _status(tmp_path, MAIN_ROSTER), alerts)
    _check(tmp_path, ov, repo, tmp_path / "missing.json", alerts)
    st = _check(tmp_path, ov, repo, _status(tmp_path, MAIN_ROSTER), alerts)
    assert st["streak"] == 2 and len(alerts) == 1


def test_removed_overlay_file_alerts(tmp_path):
    ov, repo = _setup(tmp_path)
    alerts: list = []
    _check(tmp_path, ov, repo, _status(tmp_path, GOOD), alerts)
    (ov / "config" / "accounts.yaml").unlink()
    st = _check(tmp_path, ov, repo, _status(tmp_path, MAIN_ROSTER), alerts)
    assert st["overlay_files_gone"] == ["config/accounts.yaml"]
    assert [a[0] for a in alerts] == ["config_overlay_file_removed"]
    assert st["expected_basis"] == "main (no overlay)" and st["state"] == "ok"  # main's roster is now the configured one


def test_malformed_overlay_expects_main(tmp_path):
    ov, repo = _setup(tmp_path, overlay="accounts: [unclosed")
    alerts: list = []
    st = _check(tmp_path, ov, repo, _status(tmp_path, MAIN_ROSTER), alerts)
    assert st["state"] == "ok" and st["expected_basis"].startswith("main (overlay malformed")


def test_cli_never_fails_the_tick(tmp_path):
    ov, _repo = _setup(tmp_path)
    assert co.main(["check-loaded", "--overlay-dir", str(ov), "--repo-dir", str(tmp_path / "nope"),
                    "--status", str(tmp_path / "missing.json"), "--state", str(tmp_path / "s.json")]) == 0
