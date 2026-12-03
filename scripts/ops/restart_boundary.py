#!/usr/bin/env python3
"""Boundary-aware trader restart (row TRADER-DEPLOY-RESTART-BOUNDARY-AWARE).

MEASURED (docs/reviews/2026-11-12-trader-restart-accounting.md): every deploy restart of ``ict-trader-live`` leaves the trader blind
about 75 s (stop to first tick; 36 restarts in 18.5 h, ~45 min no ticking). A restart that lands just before or after a bar close of
a rostered timeframe makes the trader miss or late-process that bar. This helper tells ``scripts/deploy_pull_restart.sh`` whether NOW is
inside the window around such a close, so the restart can wait for the next git-sync tick (about 5 minutes later), which re-diffs
from the trader's own deployed sha and restarts then, ONE restart for every deploy batch that arrived meanwhile.

Window: ``[close - BEFORE_S, close + AFTER_S]`` of every bar grid in ``timeframes`` (default: the timeframes of live-executing legs in
config/strategies.yaml that are >= ``MIN_TF_S``, i.e. 15m, 1h, 2h, 4h, 1d; the 5m legs are Stage-1 demo and are not protected, because
a 5m grid would put 40 % of all ticks inside a window).

NEVER skips a deploy indefinitely (no halting, no new gate): a deferral is bounded by ``--max-defer`` consecutive deferrals and
``--max-age-s`` since the first, after which the restart goes ahead whatever the clock says; ``DEPLOY_FORCE_RESTART=1`` (a manual
pull-and-deploy) bypasses it in the shell. Any failure here prints ``go`` (restart as before).

Usage: ``python3 scripts/ops/restart_boundary.py --check --state runtime_logs/trader_restart_deferred.json`` prints one JSON line
``{"action": "defer"|"go", "why": ..., ...}`` and records/clears the deferral state. ``--self-test`` runs the cases.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[2]
BEFORE_S = 30
AFTER_S = 90
MIN_TF_S = 900
MAX_DEFER = 2
MAX_AGE_S = 900
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "1d": 86400}


def rostered_timeframes(cfg: Dict[str, Any], min_tf_s: int = MIN_TF_S) -> List[int]:
    """Seconds of every distinct timeframe of a live-executing leg that is >= ``min_tf_s``."""
    out = set()
    for v in (cfg.get("strategies") or {}).values():
        if isinstance(v, dict) and v.get("execution") == "live":
            s = TF_SECONDS.get(str(v.get("timeframe")))
            if s and s >= min_tf_s:
                out.add(s)
    return sorted(out)


def in_window(now: float, tfs_s: Iterable[int], before: int = BEFORE_S, after: int = AFTER_S) -> Optional[Dict[str, Any]]:
    """The first timeframe whose close is within [-before, +after] of ``now`` (epoch seconds), else None. Bars close at multiples of the
    timeframe since the epoch (all of them are exchange-aligned UTC grids: 1d closes 00:00Z)."""
    for tf in sorted(set(tfs_s)):
        r = now % tf
        if r >= tf - before:
            return {"tf_s": tf, "to_close_s": round(tf - r, 1), "clear_in_s": round((tf - r) + after, 1)}
        if r <= after:
            return {"tf_s": tf, "since_close_s": round(r, 1), "clear_in_s": round(after - r, 1)}
    return None


def decide(now: float, tfs_s: List[int], state: Dict[str, Any], *, max_defer: int = MAX_DEFER, max_age_s: int = MAX_AGE_S) -> Dict[str, Any]:
    """Pure. Returns {"action", "why", "state"}; ``state`` = {"count", "since"} of consecutive deferrals (empty = none)."""
    hit = in_window(now, tfs_s) if tfs_s else None
    if hit is None:
        return {"action": "go", "why": "outside every bar-close window" if tfs_s else "no rostered timeframe to protect", "state": {}}
    count, since = int(state.get("count") or 0), float(state.get("since") or now)
    if count >= max_defer:
        return {"action": "go", "why": f"deferred {count} time(s) already (max {max_defer}); restarting inside the window", "state": {}, "window": hit}
    if now - since > max_age_s:
        return {"action": "go", "why": f"first deferral {int(now - since)} s ago (max {max_age_s}); restarting inside the window", "state": {}, "window": hit}
    return {"action": "defer", "why": f"inside the {hit['tf_s']}s bar-close window; the next git-sync tick re-diffs and restarts once",
            "state": {"count": count + 1, "since": since}, "window": hit}


def _read_state(p: Path) -> Dict[str, Any]:
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--state", type=Path)
    ap.add_argument("--now", type=float, help="epoch seconds (testing)")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "strategies.yaml")
    ap.add_argument("--min-tf-s", type=int, default=MIN_TF_S)
    ap.add_argument("--max-defer", type=int, default=MAX_DEFER)
    ap.add_argument("--max-age-s", type=int, default=MAX_AGE_S)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    try:
        import yaml

        tfs = rostered_timeframes(yaml.safe_load(a.config.read_text()) or {}, a.min_tf_s)
        now = a.now if a.now is not None else float(os.environ.get("RESTART_BOUNDARY_NOW") or time.time())  # env: tests only
        res = decide(now, tfs, _read_state(a.state) if a.state else {}, max_defer=a.max_defer, max_age_s=a.max_age_s)
        if a.state:
            if res["state"]:
                a.state.parent.mkdir(parents=True, exist_ok=True)
                a.state.write_text(json.dumps(res["state"]))
            elif a.state.exists():
                a.state.unlink()
        print(json.dumps({k: v for k, v in res.items() if k != "state"}))
    except Exception as exc:  # allow-silent: any failure restarts exactly as before; the line names why
        print(json.dumps({"action": "go", "why": f"restart_boundary failed ({type(exc).__name__}: {str(exc)[:100]}); restarting as before"}))
    return 0


def _self_test() -> int:
    ok = True

    def expect(name: str, cond: bool) -> None:
        nonlocal ok
        ok = ok and bool(cond)
        print(("  PASS  " if cond else "  FAIL  ") + name)

    day = 1_800_000_000 - 1_800_000_000 % 86400          # a UTC midnight
    at = lambda h, m, s=0: day + h * 3600 + m * 60 + s    # noqa: E731
    tfs = [900, 3600, 14400]
    expect("30 s before a 15m close is inside the window", in_window(at(5, 14, 30), tfs) is not None)
    expect("29 s before is outside the 'before' edge (5:14:29 is 31 s before)", in_window(at(5, 14, 29), tfs) is None)
    expect("90 s after a close is inside, 91 s after is outside", in_window(at(5, 15, 90), tfs) is not None and in_window(at(5, 16, 31), tfs) is None)
    expect("the hour and the 4h close are windows too (15m grid contains them, so a 1h-only roster still protects :00)",
           in_window(at(8, 0, 10), [3600]) is not None and in_window(at(8, 7, 0), [3600]) is None)
    expect("a mid-bar time is clear", in_window(at(5, 7, 30), tfs) is None)
    expect("no rostered timeframe -> go", decide(at(5, 15, 0), [], {})["action"] == "go")
    d1 = decide(at(5, 15, 0), tfs, {})
    expect("inside the window: defer once, recording the count", d1["action"] == "defer" and d1["state"]["count"] == 1)
    d2 = decide(at(5, 15, 20), tfs, d1["state"])
    d3 = decide(at(5, 15, 40), tfs, d2["state"])
    expect("bounded: the 3rd consecutive deferral goes ahead (max 2)", d2["action"] == "defer" and d3["action"] == "go" and d3["state"] == {})
    old = decide(at(5, 15, 0), tfs, {"count": 1, "since": at(5, 15, 0) - 1000})
    expect("bounded by age: a first deferral older than 900 s goes ahead", old["action"] == "go")
    expect("outside the window the state is cleared", decide(at(5, 7, 0), tfs, {"count": 2, "since": at(5, 1)})["state"] == {})
    cfg = {"strategies": {"a": {"execution": "live", "timeframe": "5m"}, "b": {"execution": "live", "timeframe": "1h"},
                          "c": {"execution": "shadow", "timeframe": "15m"}, "d": {"execution": "live", "timeframe": "4h"},
                          "e": {"execution": "live"}}}
    expect("timeframes: live legs only, >= 15m (5m demo grid and shadow legs excluded)", rostered_timeframes(cfg) == [3600, 14400])
    print("restart_boundary self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
