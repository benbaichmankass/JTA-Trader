"""DIAG-VERSION-TELEGRAM-BOT-SHA (Manager 12-03d): /api/diag/version could not say whether ict-telegram-bot restarted on a deploy.

MEASURED 2026-12-03: ``deployed_sha_by_unit`` listed only ict-web-api and ict-trader-live, and /api/diag/services answered only active / inactive, so
"did the telegram bot restart with #31374 (the ping drainer, src/bot/cloud_notifier.py)?" needed a journal read. ``unit_started_at_by_unit`` now carries
each deployed unit's own ``ActiveEnterTimestamp`` (UTC ISO, from systemd), three-way: a time, or None = could not look. It claims nothing about WHICH sha
a unit runs (only the web-api and the trader have a running-sha marker); compare its start time with the deploy's own time."""
from __future__ import annotations

from datetime import datetime, timezone

from src.web.api.routers import diag

BOT = "ict-telegram-bot.service"
START = "Thu 2026-12-03 23:05:40 UTC"


def _show(props_by_unit):
    return lambda units, _p: {u: props_by_unit[u] for u in units if u in props_by_unit}


def test_each_unit_gets_its_own_start_time_as_utc_iso():
    got = diag._unit_started_at([BOT, diag.WEB_API_UNIT], show=_show({
        BOT: {"ActiveEnterTimestamp": START}, diag.WEB_API_UNIT: {"ActiveEnterTimestamp": "Thu 2026-12-03 22:53:53 UTC"}}))
    assert got[BOT] == datetime(2026, 12, 3, 23, 5, 40, tzinfo=timezone.utc).isoformat()
    assert got[diag.WEB_API_UNIT] == datetime(2026, 12, 3, 22, 53, 53, tzinfo=timezone.utc).isoformat()


def test_could_not_look_is_none_never_a_guess():
    assert diag._unit_started_at([BOT], show=lambda u, p: {})[BOT] is None                               # systemctl absent / timed out
    assert diag._unit_started_at([BOT], show=_show({BOT: {"ActiveEnterTimestamp": ""}}))[BOT] is None   # never started
    assert diag._unit_started_at([BOT], show=_show({BOT: {"ActiveEnterTimestamp": "Thu 2026-12-03 23:05:40 CET"}}))[BOT] is None  # another zone
    assert diag._unit_started_at([BOT], show=_show({BOT: {}}))[BOT] is None


def test_a_raising_systemctl_read_is_none_for_every_unit():
    def boom(units, props):
        raise RuntimeError("systemctl exploded")
    assert diag._unit_started_at([BOT, diag.TRADER_UNIT], show=boom) == {BOT: None, diag.TRADER_UNIT: None}


def test_the_version_route_lists_the_bot_beside_the_web_api_and_the_trader(monkeypatch):
    monkeypatch.setattr(diag, "_systemctl_show", lambda units, props: {u: {"ActiveEnterTimestamp": START, "FragmentPath": "", "DropInPaths": "",
                                                                          "NeedDaemonReload": "no"} for u in units})
    assert BOT in diag.VERSION_STARTED_UNITS and diag.WEB_API_UNIT in diag.VERSION_STARTED_UNITS and diag.TRADER_UNIT in diag.VERSION_STARTED_UNITS
    out = diag._unit_started_at(list(diag.VERSION_STARTED_UNITS))
    assert set(out) == set(diag.VERSION_STARTED_UNITS) and all(v for v in out.values())
