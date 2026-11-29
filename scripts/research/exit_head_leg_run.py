#!/usr/bin/env python3
# wiring: scripts/research/exit_head_kaggle_bakeoff.py::emit_trades, scripts/research/exit_head_label_bakeoff.py::_leg_backtest (D7 v3 build B3)
"""One leg's in-process harness run for the exit-head bake-offs, dispatched by the leg's FAMILY (D7 v3 build B3, 2026-11-29).

The bake-offs (``exit_head_label_bakeoff`` / ``exit_head_kaggle_bakeoff``) used to call the DONCHIAN harness's ``run_backtest`` directly with
the donchian kwargs, so only donchian twins could be measured. This module owns the dispatch:

* ``donchian`` (and anything ``build_exit_head_dataset.family_of`` does not call ``pullback``): the exact call the bake-offs made before, byte for
  byte (``timeout_bars=200, cooldown_bars=1``), on the supplied trend harness module.
* ``pullback``: the leg's OWN config mapped to the harness CLI by ``regime_debt_matrix.build_harness_cmd`` (the faithful mapping the whole repo
  uses: never a hand-copied subset of the ~40 pullback params) and run through ``backtest_pullback.main(argv, trades_out=...)``, which returns
  the engine's Trade objects. Trade fields match the donchian Trade (entry, risk, entry_index, exit_index, r_multiple, direction), so
  ``exit_head_replay.replay_trade`` and ``build_exit_head_dataset`` work unchanged; the row builder derives its features from the candles.

``faithful`` / ``omitted_levers`` come from ``build_harness_cmd`` and are returned so a caller can state the basis instead of assuming it.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[2]
for _p in (_REPO, _REPO / "scripts", _REPO / "scripts" / "ml", _REPO / "scripts" / "research"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def family(strategy: str) -> str:
    import build_exit_head_dataset as B
    return B.family_of(strategy)


def run_leg(strategy: str, cfg: dict[str, Any], symbol: str, timeframe: str, candles_csv: Path, emit_path: Path, trades_out: list,
            *, harness: Any = None, df: Any = None) -> dict[str, Any]:
    """Run ``strategy``'s harness on ``candles_csv`` (donchian: on ``df`` when given), writing the emit JSONL and appending Trade objects to
    ``trades_out``. Returns ``{"family", "faithful", "omitted_levers"}``; raises on a non-zero harness exit (a producer failure is loud)."""
    fam = family(strategy)
    emit_path.parent.mkdir(parents=True, exist_ok=True)
    if fam == "pullback":
        import backtest_pullback as bp
        import regime_debt_matrix as R
        cfg2 = {**cfg, "symbols": [symbol]}
        with tempfile.TemporaryDirectory(prefix="exithead_pb_") as td:
            argv, faithful, omitted = R.build_harness_cmd(strategy, cfg2, "pullback", str(candles_csv), timeframe, str(emit_path),
                                                          str(Path(td) / "bt.json"))
            rc = bp.main(argv[1:], trades_out=trades_out)   # argv[0] is the interpreter; main() parses argv[1:], so it gets [script, flags...]
        if rc != 0:
            raise RuntimeError(f"backtest_pullback.main exited {rc} for {strategy} {symbol}")
        return {"family": fam, "faithful": bool(faithful), "omitted_levers": list(omitted)}
    if harness is None:
        raise ValueError("a donchian-family leg needs the trend harness module")
    d = df if df is not None else harness._load_candles(str(candles_csv))
    harness.run_backtest(
        d.copy(), donchian=int(cfg.get("donchian", 20)), atr_period=int(cfg.get("atr_period", 14)),
        atr_stop_mult=float(cfg.get("atr_stop_mult", 2.5)), trail_mult=float(cfg.get("trail_mult", 3.0)),
        timeout_bars=200, cooldown_bars=1, timeframe=timeframe, symbol=symbol,
        min_confidence=float(cfg.get("min_confidence", 0.0)), long_only=bool(cfg.get("long_only")),
        emit_path=str(emit_path), strategy_name=strategy, trades_out=trades_out)
    return {"family": fam, "faithful": True, "omitted_levers": []}
