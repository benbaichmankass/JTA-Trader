"""Row DAILY-PULLBACK-WRONG-SYMBOL-1202 (2026-12-02): a torn strategies.yaml read put eight
daily legs on another leg's symbol (ADAUSDT at 17:52:08Z, MES at 08:01:28Z).

Reproduces the defect (an empty / partial read made the multiplexer's per-strategy symbol
scope permissive for every leg) and pins the three fixes:

* ``read_strategies_stable`` refuses a torn read (empty, changed during read, just written,
  truncated-but-parseable without a ``strategies`` mapping) and returns ``None``;
* ``_collect_intents`` skips the pass when the scope is unreadable instead of running every
  leg on the tick symbol;
* ``Coordinator.multi_account_execute`` refuses, for every account, a package whose symbol
  is outside its leg's own universe, with a critical alert (and only then).
"""
from __future__ import annotations

import os
import time

import pytest

from src.runtime import intent_multiplexer as im
from src.runtime import leg_symbol_universe as lsu

CFG = (
    "strategies:\n"
    "  slv_pullback_1d:\n"
    "    symbols: [SLV]\n"
    "  mgc_pullback_1d:\n"
    "    symbols: [MGC]\n"
    "  trend_donchian_ada_4h:\n"
    "    symbols: [ADAUSDT]\n"
)


def _old(path, age_s=60.0):
    t = time.time() - age_s
    os.utime(path, (t, t))


def _tick_symbol_builder(settings):
    # The *_pullback_1d builders take their symbol from the tick SYMBOL -- the leak path.
    sym = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))
    return {"symbol": sym, "side": "sell", "price": 0.147, "entry_price": 0.147,
            "stop_loss": 0.164, "take_profit": 0.132, "meta": {}}


BUILDERS = {"slv_pullback_1d": _tick_symbol_builder, "mgc_pullback_1d": _tick_symbol_builder,
            "trend_donchian_ada_4h": _tick_symbol_builder}
LEGS = list(BUILDERS)


# --------------------------------------------------------------------------- stable read
def test_complete_old_file_reads(tmp_path):
    p = tmp_path / "strategies.yaml"
    p.write_text(CFG)
    _old(p)
    got = lsu.read_strategies_stable(str(p), sleep_s=0)
    assert set(got) == {"slv_pullback_1d", "mgc_pullback_1d", "trend_donchian_ada_4h"}


@pytest.mark.parametrize("text", ["", "strategies:\n", "strategies: {}\n", "other: 1\n",
                                  "strategies:\n  slv_pullback_1d:\n    symbols: [SL"])
def test_torn_or_empty_read_is_unreadable_not_empty(tmp_path, text):
    p = tmp_path / "strategies.yaml"
    p.write_text(text)
    _old(p)
    assert lsu.read_strategies_stable(str(p), attempts=2, sleep_s=0) is None


def test_missing_file_is_unreadable(tmp_path):
    assert lsu.read_strategies_stable(str(tmp_path / "nope.yaml"), attempts=2, sleep_s=0) is None


def test_just_written_file_is_retried_then_accepted(tmp_path, monkeypatch):
    p = tmp_path / "strategies.yaml"
    p.write_text(CFG)   # mtime = now: a writer may still be going
    sleeps = []
    monkeypatch.setattr(lsu.time, "sleep", lambda s: sleeps.append(s))
    got = lsu.read_strategies_stable(str(p), attempts=3, settle_s=30.0, sleep_s=0.3)
    assert got is not None and len(sleeps) == 2   # refused twice as fresh, accepted on the last


def test_recovers_once_the_writer_finishes(tmp_path, monkeypatch):
    p = tmp_path / "strategies.yaml"
    p.write_text("")   # truncated by an in-place rewrite
    _old(p)

    def _finish(_s):
        p.write_text(CFG)
        _old(p)
    monkeypatch.setattr(lsu.time, "sleep", _finish)
    assert lsu.read_strategies_stable(str(p), attempts=3) is not None


# --------------------------------------------------------------------------- multiplexer
def _names(intents):
    return {i.strategy for i in intents}


def test_reproduces_2026_12_02_unreadable_scope_no_longer_leaks(monkeypatch):
    """17:52:08Z: the ADAUSDT pass read an empty strategies.yaml. Before the fix the scope was
    ``{}`` and every leg ran on ADAUSDT; now the pass is skipped."""
    monkeypatch.setattr(lsu, "read_strategies_stable", lambda *a, **k: None)
    out = im._collect_intents({"SYMBOL": "ADAUSDT"}, builders=BUILDERS, strategies=LEGS,
                              target_qty_hint=0.0)
    assert out == []


def test_readable_scope_keeps_each_leg_on_its_own_symbol(tmp_path, monkeypatch):
    p = tmp_path / "strategies.yaml"
    p.write_text(CFG)
    _old(p)
    monkeypatch.setattr(lsu, "_default_path", lambda: str(p))
    on_ada = im._collect_intents({"SYMBOL": "ADAUSDT"}, builders=BUILDERS, strategies=LEGS,
                                 target_qty_hint=0.0)
    assert _names(on_ada) == {"trend_donchian_ada_4h"}
    on_slv = im._collect_intents({"SYMBOL": "SLV"}, builders=BUILDERS, strategies=LEGS,
                                 target_qty_hint=0.0)
    assert _names(on_slv) == {"slv_pullback_1d"}


def test_scope_function_distinguishes_unreadable_from_empty(monkeypatch):
    monkeypatch.setattr(lsu, "read_strategies_stable", lambda *a, **k: None)
    assert im._strategy_symbol_scope() is None
    monkeypatch.setattr(lsu, "read_strategies_stable", lambda *a, **k: {"x": {"timeframe": "1d"}})
    assert im._strategy_symbol_scope() == {}


# --------------------------------------------------------------------------- check_symbol
def test_check_symbol_verdicts():
    cfg = {"slv_pullback_1d": {"symbols": ["SLV"]}, "nosyms": {"timeframe": "1d"}}
    assert lsu.check_symbol("slv_pullback_1d", "SLV", strategies=cfg)[0] == lsu.OK
    assert lsu.check_symbol("slv_pullback_1d", "slv", strategies=cfg)[0] == lsu.OK
    assert lsu.check_symbol("slv_pullback_1d", "ADAUSDT", strategies=cfg)[0] == lsu.MISMATCH
    assert lsu.check_symbol("orphan_adopt", "SH", strategies=cfg)[0] == lsu.UNKNOWN_LEG
    assert lsu.check_symbol("nosyms", "SH", strategies=cfg)[0] == lsu.UNKNOWN_LEG


def test_real_config_every_leg_owns_its_declared_symbols():
    cfg = lsu.read_strategies_stable(attempts=1)
    assert cfg, "repo strategies.yaml must read completely"
    for name, c in cfg.items():
        for s in (c or {}).get("symbols") or []:
            assert lsu.check_symbol(name, s, strategies=cfg)[0] == lsu.OK, (name, s)
    # The two 12-02 incidents are refused.
    assert lsu.check_symbol("slv_pullback_1d", "ADAUSDT", strategies=cfg)[0] == lsu.MISMATCH
    assert lsu.check_symbol("tlt_pullback_1d", "MES", strategies=cfg)[0] == lsu.MISMATCH


# --------------------------------------------------------------------------- coordinator
class _Pkg:
    def __init__(self, strategy, symbol):
        self.strategy, self.symbol, self.direction, self.meta = strategy, symbol, "short", {}


def _coord():
    from src.core.coordinator import Coordinator
    return Coordinator.__new__(Coordinator)


def test_coordinator_refuses_wrong_symbol_with_critical_alert(monkeypatch):
    monkeypatch.setattr(lsu, "read_strategies_stable",
                        lambda *a, **k: {"slv_pullback_1d": {"symbols": ["SLV"]}})
    alerts = []
    c = _coord()
    monkeypatch.setattr(c, "push_alert", lambda msg, **kw: alerts.append((msg, kw)), raising=False)
    assert c._refuse_symbol_outside_leg_universe(_Pkg("slv_pullback_1d", "ADAUSDT")) is True
    assert alerts and alerts[0][1]["level"] == "critical"
    assert "ADAUSDT" in alerts[0][0]
    # and the whole multi-account dispatch returns nothing before any account is loaded
    monkeypatch.setattr("src.runtime.runtime_flags.is_halted", lambda: False)
    def _boom(*a, **k):
        raise AssertionError("accounts must not be loaded for a refused package")
    monkeypatch.setattr("src.units.accounts.load_accounts", _boom)
    assert c.multi_account_execute(_Pkg("slv_pullback_1d", "ADAUSDT")) == []


@pytest.mark.parametrize("strategies,strategy,symbol", [
    ({"slv_pullback_1d": {"symbols": ["SLV"]}}, "slv_pullback_1d", "SLV"),   # own symbol
    ({"slv_pullback_1d": {"symbols": ["SLV"]}}, "orphan_adopt", "SH"),       # unknown leg
    (None, "slv_pullback_1d", "ADAUSDT"),                                    # unreadable: never narrows
])
def test_coordinator_passes_everything_else(monkeypatch, strategies, strategy, symbol):
    monkeypatch.setattr(lsu, "read_strategies_stable", lambda *a, **k: strategies)
    c = _coord()
    monkeypatch.setattr(c, "push_alert", lambda *a, **k: pytest.fail("no alert"), raising=False)
    assert c._refuse_symbol_outside_leg_universe(_Pkg(strategy, symbol)) is False
