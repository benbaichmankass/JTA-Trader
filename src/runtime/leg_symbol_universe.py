"""A leg's own symbol universe, read so that a torn config read can never widen it.

Row DAILY-PULLBACK-WRONG-SYMBOL-1202 (Tier 2, order path). MEASURED 2026-12-02 from the
ict-trader-live and ict-git-sync journals: at 17:52:08Z ``ict-git-sync`` ran
``git reset --hard`` (``HEAD is now at 7a4fdb4b60``, 17:52:08) and then the VM config overlay
copied ``config/strategies.yaml`` back over the repo copy. Both are NON-ATOMIC rewrites of the
file the trader reads every pass. The ADAUSDT pass of the 17:52 tick read it mid-rewrite;
``intent_multiplexer._strategy_symbol_scope`` got an empty / partial tree, returned ``{}``
WITHOUT a warning (an empty parse is not an exception), and the scope check is permissive for a
leg it has no declaration for. So every leg whose builder takes the tick ``SYMBOL``
(mgc/mhg/gld/tlt/ief/slv/gdx/iaum ``*_pullback_1d``, the ``*_trend_long_1d`` family, ...) was
evaluated on ADA candles. Eight emitted ADA shorts at entry 0.147; packages reached
alpaca_paper / alpaca_options_paper (rejected: asset not found) and nt8_sim.

Two things live here, both used by the order path:

* :func:`read_strategies_stable` reads ``strategies.yaml`` and refuses a read that may be torn
  (file changed during the read, empty, or written in the last ``settle_s``). It retries a few
  times, then returns ``None`` (UNREADABLE) instead of a partial tree. ``None`` is a distinct
  state from "readable, declares nothing".
* :func:`check_symbol` answers whether one package's symbol is in its leg's own universe
  (``symbol_sets.leg_symbols(cfg, None, leg=name)``: the leg's ``symbols:`` plus every passed
  ML population, the same set the builders evaluate). The coordinator refuses a package only
  on ``mismatch``: a leg that is known, has a declared universe, and does not contain the
  symbol. That is an impossible state (a strategy defines its own symbol, CLAUDE.md "An account
  configures strategies, never symbols"), not a trading gate.

Never raises.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Optional, Set, Tuple

logger = logging.getLogger(__name__)

#: A file modified this recently may still be being written (git checkout writes in place; the
#: overlay used ``cp -p``, which sets the old mtime only AFTER the copy). Seconds.
SETTLE_S = 1.0
#: Pause between attempts, and attempts. Worst case ~1.2 s, and only right after a rewrite.
RETRY_SLEEP_S = 0.3
ATTEMPTS = 5

MISMATCH = "mismatch"
OK = "ok"
UNKNOWN_LEG = "unknown_leg"
UNREADABLE = "unreadable"


def _default_path() -> str:
    from src.units.strategies import _DEFAULT_STRATEGIES_YAML
    return _DEFAULT_STRATEGIES_YAML


def norm(symbol: Any) -> str:
    return str(symbol or "").strip().upper().replace("/", "")


def read_strategies_stable(
    path: Optional[str] = None,
    *,
    attempts: int = ATTEMPTS,
    settle_s: float = SETTLE_S,
    sleep_s: float = RETRY_SLEEP_S,
) -> Optional[Dict[str, Any]]:
    """The ``strategies:`` mapping of a COMPLETE read of *path*, or ``None`` when no attempt
    produced one. A read is refused when the file changed while it was read, is empty, its
    text length differs from its size, it was modified less than ``settle_s`` ago (accepted on
    the last attempt if otherwise consistent), it does not parse, or it has no non-empty
    ``strategies:`` mapping."""
    from src.utils.yaml_parse_cache import safe_load_text

    p = path or _default_path()
    attempts = max(1, int(attempts))
    for i in range(attempts):
        last = i == attempts - 1
        try:
            st1 = os.stat(p)
            with open(p, "rb") as fh:
                raw = fh.read()
            st2 = os.stat(p)
        except OSError as exc:
            why = f"os_error: {exc}"
        else:
            sig1 = (st1.st_ino, st1.st_size, st1.st_mtime_ns)
            sig2 = (st2.st_ino, st2.st_size, st2.st_mtime_ns)
            fresh = (time.time() - st2.st_mtime) < settle_s
            if sig1 != sig2:
                why = "changed_during_read"
            elif st2.st_size == 0 or not raw:
                why = "empty"
            elif len(raw) != st2.st_size:
                why = "short_read"
            elif fresh and not last:
                why = "recently_modified"
            else:
                try:
                    tree = safe_load_text(raw.decode("utf-8"))
                except Exception as exc:  # noqa: BLE001 - a parse error is a torn/invalid read
                    why = f"parse_error: {type(exc).__name__}"
                else:
                    strategies = tree.get("strategies") if isinstance(tree, dict) else None
                    if isinstance(strategies, dict) and strategies:
                        return dict(strategies)
                    why = "no_strategies_mapping"
        if not last:
            logger.info("leg_symbol_universe: strategies.yaml read refused (%s), retry %d/%d",
                        why, i + 1, attempts - 1)
            time.sleep(sleep_s)
        else:
            logger.warning("leg_symbol_universe: strategies.yaml UNREADABLE after %d attempts (%s)",
                           attempts, why)
    return None


def declared_scope(strategies: Optional[Dict[str, Any]]) -> Optional[Dict[str, Set[str]]]:
    """``{leg: {declared symbols:}}`` for legs that declare any; ``None`` when *strategies* is ``None``."""
    if strategies is None:
        return None
    scope: Dict[str, Set[str]] = {}
    for name, c in strategies.items():
        syms = (c or {}).get("symbols") if isinstance(c, dict) else None
        if syms:
            scope[name] = {norm(s) for s in syms}
    return scope


def leg_universe(strategy: str, strategies: Dict[str, Any]) -> Optional[Set[str]]:
    """The leg's own universe (``symbols:`` plus passed ML populations), or ``None`` when the leg
    is absent or declares nothing."""
    cfg = strategies.get(strategy)
    if not isinstance(cfg, dict):
        return None
    try:
        from src.config.symbol_sets import leg_symbols
        syms = leg_symbols(cfg, None, leg=str(strategy))
    except Exception:  # noqa: BLE001 - fall back to the declared list; never narrow on an error
        logger.exception("leg_symbol_universe: leg_symbols failed for %s; using symbols:", strategy)
        syms = cfg.get("symbols") or []
    out = {norm(s) for s in (syms or []) if norm(s)}
    return out or None


def check_symbol(
    strategy: Any,
    symbol: Any,
    *,
    strategies: Optional[Dict[str, Any]] = None,
    path: Optional[str] = None,
) -> Tuple[str, Optional[Set[str]]]:
    """``(verdict, universe)`` for one package. Verdicts: ``ok``, ``mismatch`` (refuse),
    ``unknown_leg`` (absent from a complete config, or declares nothing), ``unreadable``."""
    cfg = strategies if strategies is not None else read_strategies_stable(path)
    if cfg is None:
        return UNREADABLE, None
    universe = leg_universe(str(strategy or ""), cfg)
    if universe is None:
        return UNKNOWN_LEG, None
    return (OK if norm(symbol) in universe else MISMATCH), universe
