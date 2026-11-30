"""workplan.by_owner groups by the owner's NAME, not by its re-ownership history (the raw strings made 173 keys and pushed the reply over the budget)."""
from __future__ import annotations

from src.console_connector import tabs


def test_owner_head_drops_the_parenthesised_history():
    assert tabs._owner_head("manager (re-owned 2026-11-26 by BACKLOG-DRAIN-20261126; was: manager (re-owned 2026-11-25 by X; was: AM-ML (session_01AF") == "manager"
    assert tabs._owner_head("AM-TRADING (session_01AFoLuMroLtr)") == "AM-TRADING"
    assert tabs._owner_head("ML-PRIMARY") == "ML-PRIMARY"
    assert tabs._owner_head("None") == "None" and tabs._owner_head("") == ""


def test_the_real_workplan_has_few_owner_keys_and_keeps_every_count():
    from tests.console_offline import isolate
    import pytest
    from src.console_connector import server as s
    mp = pytest.MonkeyPatch()
    isolate(mp)
    try:
        out = s.call_tool("workplan", {"limit": 6})
    finally:
        mp.undo()
    assert len(out["by_owner"]) < 100                                      # 72 after, was 173 on 2026-11-30
    assert sum(out["by_owner"].values()) == out["population"]["live_rows"]  # grouping only: no row lost
