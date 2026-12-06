#!/usr/bin/env python3
# wiring: manual-only - read-only latency measurement from committed desk records (row DESK-SCAN-EDGE-TABLES, EVIDENCE-WAKE); no schedule consumes it.
"""DESK-WAKE-LATENCY -- from a 5m bar CLOSING to the desk's judgement being written, per hop, from the committed desk records.

Reads ``comms/desk/packets/*.json`` (``meta.trigger.bar`` = the 5m bar's OPEN time, ``meta.info_cutoff_at`` = when the detector pass saw it, ``meta.built_at``) joined to
``comms/desk/decisions.jsonl`` (``judged_at``, ``model``) by packet id. Hops: bar close -> detector cutoff, cutoff -> packet built, built -> judged, and the total.
A trigger packet whose ``bar`` is not a 5m timestamp (area / brief triggers) is excluded and counted; an auto-skip row (``model: auto``) is reported separately
(its judged_at is written by the VM, not a desk session). ``scripts/ops/desk_latency_hops.py`` covers the LATER hops (judged -> intake -> package -> submit -> fill).
Tier 1, read-only. ``--self-test`` plants a known latency and reads it back.
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
BAR_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\dZ")
HOPS = (("detect", "bar close -> detector cutoff"), ("build", "cutoff -> packet built"), ("judge", "built -> judged"), ("total", "bar close -> judged"))


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def measure(packets: List[dict], decisions: List[dict]) -> Dict[str, Any]:
    by_pid = {d["packet_id"]: d for d in decisions}
    rows: List[Dict[str, Any]] = []
    excluded_non5m = 0
    for p in packets:
        m = p["meta"]
        t = m.get("trigger")
        if not t:
            continue
        if not BAR_RE.fullmatch(str(t.get("bar"))):
            excluded_non5m += 1
            continue
        d = by_pid.get(m["packet_id"])
        if not d:
            continue
        close = _ts(t["bar"]) + timedelta(minutes=5)
        rows.append({"auto": d.get("model") == "auto", "detect": (_ts(m["info_cutoff_at"]) - close).total_seconds(),
                     "build": (_ts(m["built_at"]) - _ts(m["info_cutoff_at"])).total_seconds(),
                     "judge": (_ts(d["judged_at"]) - _ts(m["built_at"])).total_seconds(), "total": (_ts(d["judged_at"]) - close).total_seconds()})

    def q(xs: List[float], p: float) -> Optional[float]:
        s = sorted(xs)
        return round(s[min(len(s) - 1, int(p * len(s)))], 1) if s else None

    def block(sel: List[dict]) -> Dict[str, Any]:
        return {"n": len(sel), **{k: {"p50_s": q([r[k] for r in sel], .5), "p90_s": q([r[k] for r in sel], .9), "max_s": q([r[k] for r in sel], 1.0)}
                                  for k, _ in HOPS}} if sel else {"n": 0}
    wakes = [r for r in rows if not r["auto"]]
    return {"population": f"{len(rows)} trigger packets with a 5m bar and a decision ({len(wakes)} desk-judged wakes, {len(rows) - len(wakes)} auto-skip); "
                          f"{excluded_non5m} area/brief trigger packets excluded",
            "desk_judged_wakes": block(wakes), "auto_skip": block([r for r in rows if r["auto"]]),
            "note": "p50/p90/max in seconds; a hop that could not be read is excluded, never zero; the max hop is dominated by outliers (backlog/stale packets)"}


def _self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    pk = [{"meta": {"packet_id": "A", "trigger": {"bar": "2026-12-06T11:00Z"}, "info_cutoff_at": "2026-12-06T11:07:00Z", "built_at": "2026-12-06T11:08:30Z"}},
          {"meta": {"packet_id": "B", "trigger": {"bar": "DP-x-scan-1h"}, "info_cutoff_at": "2026-12-06T11:07:00Z", "built_at": "2026-12-06T11:08:30Z"}},
          {"meta": {"packet_id": "C", "info_cutoff_at": "2026-12-06T11:07:00Z", "built_at": "2026-12-06T11:08:30Z"}}]
    dec = [{"packet_id": "A", "judged_at": "2026-12-06T11:10:30Z", "model": "sonnet-tier"}, {"packet_id": "B", "judged_at": "2026-12-06T11:10:30Z", "model": "sonnet-tier"}]
    r = measure(pk, dec)
    w = r["desk_judged_wakes"]
    expect("a planted latency reads back: close 11:05, cutoff 11:07 = 120 s, built +90 s, judged +120 s, total 330 s",
           (w["detect"]["p50_s"], w["build"]["p50_s"], w["judge"]["p50_s"], w["total"]["p50_s"]) == (120.0, 90.0, 120.0, 330.0))
    expect("a non-5m trigger packet and a packet with no trigger are excluded, the first named", "1 area/brief trigger packets excluded" in r["population"] and w["n"] == 1)
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 1 if fails else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--desk-dir", default=str(REPO / "comms/desk"))
    ap.add_argument("--since", help="ISO date: only packets whose cutoff is on or after it")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    d = Path(a.desk_dir)
    pk = [json.loads(Path(f).read_text()) for f in sorted(glob.glob(str(d / "packets/*.json")))]
    if a.since:
        pk = [p for p in pk if p["meta"]["info_cutoff_at"] >= a.since]
    dec = [json.loads(ln) for ln in (d / "decisions.jsonl").read_text().splitlines() if ln.strip()]
    print(json.dumps(measure(pk, dec), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
