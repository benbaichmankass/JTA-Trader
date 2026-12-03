"""Every rostered leg that declares ``cooldown_bars`` in config/strategies.yaml must have a builder that ENFORCES it.

Why (STRAT-COOLDOWN16-LIVE-IMPL, 2026-12-03): before this the live pullback unit had no cooldown at all, so the
operator-approved ``cooldown_bars: 16`` (D4 2026-12-02) would have been INERT -- a YAML key a builder ignores is silent.
Same shape as tests/test_side_filter_builder_coverage.py.

A builder enforces it when its source calls ``_pullback_cooldown_skip`` or calls a builder that does (the shared
``_htf_pullback_variant_builder``). Only the htf_pullback family implements the harness-equal cooldown today; any other
family declaring the key fails here until its builder enforces it.

Population: legs in config/strategies.yaml on at least one config/accounts.yaml roster that declare a non-zero
``cooldown_bars``. The pairs sleeve (no in-process builder; its own cooldown lives in config/pairs.yaml) is out of scope.
Offline: source inspection only.
"""
from __future__ import annotations

import inspect
from pathlib import Path

import yaml

import src.runtime.strategy_signal_builders as ssb
from src.runtime.intent_multiplexer import _resolve_builders

REPO = Path(__file__).resolve().parents[1]
_GATE = "_pullback_cooldown_skip"


def _gate_functions() -> set:
    return {n for n, f in inspect.getmembers(ssb, inspect.isfunction)
            if n != _GATE and f"{_GATE}(" in inspect.getsource(f)}


def enforces(fn, gaters: set) -> bool:
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return False
    return f"{_GATE}(" in src or any(f"{g}(" in src for g in gaters)


def _declares(cfg: dict) -> bool:
    raw = cfg.get("cooldown_bars")
    if raw is None:
        return False
    try:
        return int(raw) != 0
    except (TypeError, ValueError):
        return True   # a malformed declaration is still a declaration nothing may silently ignore


def test_every_rostered_cooldown_leg_has_a_builder_that_enforces_it():
    strategies = yaml.safe_load((REPO / "config" / "strategies.yaml").read_text())["strategies"]
    accounts = yaml.safe_load((REPO / "config" / "accounts.yaml").read_text())["accounts"]
    rostered = {s for a in accounts.values() if isinstance(a, dict) for s in (a.get("strategies") or [])}
    builders = _resolve_builders()
    gaters = _gate_functions()
    inert = []
    for name, cfg in strategies.items():
        if not isinstance(cfg, dict) or name not in rostered or not _declares(cfg):
            continue
        fn = builders.get(name)
        if fn is None:
            continue  # no in-process builder; nothing here can read a key
        if not enforces(fn, gaters):
            inert.append(f"{name}: declares cooldown_bars={cfg.get('cooldown_bars')} but "
                         f"{getattr(fn, '__name__', fn)} never applies it")
    assert not inert, "INERT cooldown_bars key(s):\n  " + "\n  ".join(inert)


def test_the_two_d4_legs_resolve_to_an_enforcing_builder():
    """Holds whether or not the config value is applied yet: the legs D4 names reach the gate."""
    builders = _resolve_builders()
    gaters = _gate_functions()
    for name in ("xrp_pullback_2h", "ada_pullback_2h"):
        assert name in builders, f"{name} has no builder -- the probe cannot see it"
        assert enforces(builders[name], gaters), name


def test_the_sweep_catches_a_builder_that_ignores_the_key():
    """Positive control."""
    gaters = _gate_functions()

    def ignores_it(settings):  # noqa: ARG001
        return {"side": "buy"}

    def reads_it(settings):  # noqa: ARG001
        return ssb._pullback_cooldown_skip("x", {}, None)

    assert not enforces(ignores_it, gaters)
    assert enforces(reads_it, gaters)
    assert {"_htf_pullback_variant_builder", "htf_pullback_trend_2h_signal_builder"} <= gaters
    # A clone builder that calls the unit's order_package directly does NOT inherit the gate.
    assert not enforces(ssb.gld_pullback_1d_signal_builder, gaters)
