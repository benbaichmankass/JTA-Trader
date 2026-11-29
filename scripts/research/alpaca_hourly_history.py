#!/usr/bin/env python3
# wiring: manual-only - the history source named by research/queue/blocked/RQ-20261113-e44a-04.yaml (a runner unit is added when it is unblocked); tests/test_alpaca_hourly_history.py. Row NO-WAIT-HAND-BUILDS (lane INFRA-BUILD-20261128).
"""Alpaca SIP 1-minute bars -> 09:30-ET-aligned hourly RTH bars, with a parity check against a committed hourly file.

Why: RQ-20261113-e44a-04 needs GDX (+GDXJ/SIL) hourly history back to ~2016, but the committed corpus starts 2024-10-21. The committed
bars are session-aligned (first bar 09:30 ET, bars 09:30-10:30 .. 15:30-16:00, the last one a half hour). Alpaca's own ``1Hour``
bars are clock-aligned (09:00 ET), so this builds the hourly bars from 1-minute bars instead and PROVES the aggregation reproduces the
committed file before the older history is trusted (``--parity-against``; the parity table is written beside the output).

    python3 scripts/research/alpaca_hourly_history.py --symbols GDX,GDXJ,SIL --start 2016-01-01 --end 2024-10-21 \
        --parity-against comms/research/RQ-20261018-ef5d-01/<run>/data/GDX_60.csv --parity-symbol GDX --out OUT
    python3 scripts/research/alpaca_hourly_history.py --self-test
Read-only (``alpaca_readonly`` allowlist; paper key pair from env). Output: ``OUT/<SYM>_60.csv`` (same columns as the committed files),
``OUT/history_manifest.json`` (per symbol: span, rows, calls, read_state) and, when asked, ``OUT/parity_<SYM>.json``.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "research"))
NY = "America/New_York"
OPEN_MIN = 9 * 60 + 30            # 09:30 ET
CLOSE_MIN = 16 * 60               # 16:00 ET
CLOSE_TOL = 1e-3                  # parity: |close_a / close_b - 1| <= 10 bps counts as a match (different feeds print different last trades)


def aggregate(minute_bars: List[Dict[str, Any]]) -> pd.DataFrame:
    """1-min bars (Alpaca dicts t,o,h,l,c,v) -> hourly bars aligned to 09:30 ET, RTH only. Index = UTC bar start."""
    if not minute_bars:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    d = pd.DataFrame(minute_bars)
    d["ts"] = pd.to_datetime(d["t"], utc=True)
    d = d.rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"}).set_index("ts").sort_index()
    et = d.index.tz_convert(NY)
    mins = et.hour * 60 + et.minute
    d = d[(mins >= OPEN_MIN) & (mins < CLOSE_MIN)]
    if d.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    et = d.index.tz_convert(NY)
    slot = ((et.hour * 60 + et.minute - OPEN_MIN) // 60).astype(int)
    key = pd.Series(list(zip(et.date, slot)), index=d.index)
    g = d.groupby(key.values, sort=True)
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                        "close": g["close"].last(), "volume": g["volume"].sum()})
    starts = g.apply(lambda x: x.index[0].floor("min") - pd.Timedelta(minutes=((x.index[0].tz_convert(NY).minute - 30) % 60)))
    out.index = pd.DatetimeIndex(list(starts.values), tz="UTC")
    return out.sort_index()


def parity(built: pd.DataFrame, committed_path: Path) -> Dict[str, Any]:
    c = pd.read_csv(committed_path)
    c["ts"] = pd.to_datetime(c["timestamp"], utc=True)
    c = c.set_index("ts").sort_index()
    both = built.index.intersection(c.index)
    lo, hi = c.index[0], c.index[-1]
    b_in = built[(built.index >= lo) & (built.index <= hi)]
    if len(both) == 0:
        return {"read_state": "no_overlap", "n_committed": int(len(c)), "n_built_in_span": int(len(b_in)), "n_both": 0}
    rel = (built.loc[both, "close"] / c.loc[both, "close"] - 1.0).abs()
    return {"read_state": "measured", "span": [str(lo), str(hi)], "n_committed": int(len(c)), "n_built_in_span": int(len(b_in)),
            "n_both": int(len(both)), "coverage_of_committed": round(len(both) / len(c), 4),
            "bars_only_in_committed": int(len(c) - len(both)), "bars_only_in_built": int(len(b_in) - len(both)),
            "close_match_frac": round(float((rel <= CLOSE_TOL).mean()), 4), "close_abs_rel_diff_max": float(rel.max()),
            "close_abs_rel_diff_median": float(rel.median()),
            "volume_ratio_median": float((built.loc[both, "volume"] / c.loc[both, "volume"].replace(0, float("nan"))).median()),
            "tolerance": CLOSE_TOL}


#: RULE-RQ20261128-9D4B-01-GDX-HOURLY-HISTORY (registered before any run). The history is trusted only if the 1-minute aggregation REPRODUCES the
#: committed hourly file over their overlap; older bars are then usable by RQ-20261113-e44a-04.
HISTORY_RULE = {"id": "RULE-RQ20261128-9D4B-01-GDX-HOURLY-HISTORY", "min_overlap_bars": 200, "min_close_match": 0.95, "min_rows_before_committed": 14000,
                "pass": "parity measured AND n_both >= 200 AND close_match_frac >= 0.95 (|close_a/close_b - 1| <= 10 bps) AND >= 14,000 built bars before the committed file starts",
                "fail": "parity measured with n_both >= 200 and close_match_frac < 0.95 (the aggregation does not reproduce the committed bars: do NOT trust the older history)",
                "indeterminate": "no data, no overlap, n_both < 200, or fewer than 14,000 older bars (a partial history is never graded as built)"}


def grade_history(man: Dict[str, Any], symbol: str, rule: Dict[str, Any] = HISTORY_RULE) -> Dict[str, Any]:
    """The registered rule as a pure function of the manifest: {verdict, read_state, n, note}."""
    rec = (man.get("symbols") or {}).get(symbol) or {}
    if rec.get("read_state") != "measured":
        return {"verdict": "indeterminate", "read_state": "could_not_look", "n": 0, "note": f"{symbol}: no history returned ({rec.get('read_state') or 'absent'})"}
    par = rec.get("parity") or {}
    older = rec.get("rows_before_committed")
    if par.get("read_state") != "measured" or int(par.get("n_both") or 0) < rule["min_overlap_bars"]:
        return {"verdict": "indeterminate", "read_state": "measured", "n": rec.get("rows"),
                "note": f"parity unreadable or overlap too small (n_both {par.get('n_both')} < {rule['min_overlap_bars']}): the aggregation is not proven"}
    cm = float(par.get("close_match_frac") or 0.0)
    note = f"rows {rec.get('rows')}, older-than-committed {older}, overlap {par.get('n_both')} bars, close_match_frac {cm} (need >= {rule['min_close_match']})"
    if cm < rule["min_close_match"]:
        return {"verdict": "fail", "read_state": "measured", "n": rec.get("rows"), "note": "parity FAILED: " + note}
    if older is None or int(older) < rule["min_rows_before_committed"]:
        return {"verdict": "indeterminate", "read_state": "measured", "n": rec.get("rows"), "note": "history too short: " + note}
    return {"verdict": "pass", "read_state": "measured", "n": rec.get("rows"), "note": "BUILT: " + note}


def fetch_symbol(client: Any, sym: str, start: str, end: str, feed: str = "sip") -> pd.DataFrame:
    """One year-sized request per page loop keeps memory bounded; returns hourly bars for the whole span."""
    frames, calls = [], 0
    y0, y1 = date.fromisoformat(start), date.fromisoformat(end)
    cur = y0
    while cur < y1:
        nxt = min(date(cur.year + 1, 1, 1), y1)
        res = client.bars([sym], "1Min", f"{cur.isoformat()}T00:00:00Z", f"{nxt.isoformat()}T00:00:00Z", feed=feed)
        frames.append(aggregate(res.get(sym, [])))
        calls += 1
        cur = nxt
    h = pd.concat(frames) if frames else pd.DataFrame()
    return h[~h.index.duplicated()].sort_index() if len(h) else h


def run(symbols: List[str], start: str, end: str, out: Path, parity_path: Optional[Path], parity_symbol: str, client: Any = None) -> Dict[str, Any]:
    if client is None:
        import alpaca_readonly as A
        client = A.AlpacaReadOnly.from_env()
    out.mkdir(parents=True, exist_ok=True)
    man: Dict[str, Any] = {"start": start, "end": end, "feed": "sip", "symbols": {}}
    for s in symbols:
        h = fetch_symbol(client, s, start, end)
        if h.empty:
            man["symbols"][s] = {"read_state": "no_data", "rows": 0}
            continue
        h.index.name = "timestamp"
        h.to_csv(out / f"{s}_60.csv")
        man["symbols"][s] = {"read_state": "measured", "rows": int(len(h)), "span": [str(h.index[0]), str(h.index[-1])]}
        if parity_path and s == parity_symbol:
            p = parity(h, parity_path)
            (out / f"parity_{s}.json").write_text(json.dumps(p, indent=1) + "\n")
            man["symbols"][s]["parity"] = p
            if p.get("read_state") == "measured":
                man["symbols"][s]["rows_before_committed"] = int((h.index < pd.Timestamp(p["span"][0])).sum())
    (out / "history_manifest.json").write_text(json.dumps(man, indent=1) + "\n")
    if parity_path:      # the registered verdict, in the runner's result contract (a script that grades nothing lands producer_failed)
        v = grade_history(man, parity_symbol)
        rec = (man.get("symbols") or {}).get(parity_symbol) or {}
        par = rec.get("parity") or {}
        # script_run.py requires `population` (a non-empty string) and `n` in verdict.json; without it the run lands producer_failed
        # (run 46197706416: "verdict.json malformed: population is required")
        pop = (f"{parity_symbol}: Alpaca SIP 1-minute bars aggregated to 09:30-ET hourly RTH bars, {start}..{end}, {rec.get('rows')} bars built; "
               f"parity vs the committed hourly file over {par.get('n_both')} overlapping bars (close_match_frac {par.get('close_match_frac')}); "
               f"{rec.get('rows_before_committed')} bars before the committed file starts")
        (out / "verdict.json").write_text(json.dumps({**v, "population": pop, "rule": HISTORY_RULE, "measurement": man}, indent=1, default=str) + "\n")
    return man


class _Fake:
    def __init__(self, bars: Dict[str, List[Dict[str, Any]]]):
        self.b = bars
        self.requests: List[tuple] = []          # (timeframe, feed, adjustment) of every call: the self-test asserts what the builder asked for

    def bars(self, symbols, timeframe, start, end, feed="sip", adjustment="split"):
        self.requests.append((timeframe, feed, adjustment))
        lo, hi = pd.Timestamp(start), pd.Timestamp(end)
        return {s: [x for x in self.b.get(s, []) if lo <= pd.Timestamp(x["t"]) < hi] for s in symbols}


def _minutes(day: str, tz_off: str, price0: float) -> List[Dict[str, Any]]:
    """RTH minutes 09:30..15:59 ET of ``day`` (tz_off = '-05:00' winter / '-04:00' summer), price = price0 + minute index / 100."""
    base = pd.Timestamp(f"{day}T09:30:00{tz_off}")
    rows = []
    for i in range(390):
        t = (base + pd.Timedelta(minutes=i)).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        p = price0 + i / 100.0
        rows.append({"t": t, "o": p, "h": p + 0.05, "l": p - 0.05, "c": p + 0.01, "v": 100})
    # pre-market and after-hours prints that must be dropped
    rows.append({"t": pd.Timestamp(f"{day}T08:00:00{tz_off}").tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 5})
    rows.append({"t": pd.Timestamp(f"{day}T16:00:00{tz_off}").tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"), "o": 1, "h": 1, "l": 1, "c": 1, "v": 5})
    return rows


def _self_test() -> None:
    for day, off, utc_open in (("2025-01-15", "-05:00", "14:30"), ("2025-07-15", "-04:00", "13:30")):   # winter + summer: alignment follows ET, not UTC
        h = aggregate(_minutes(day, off, 50.0))
        assert len(h) == 7, (day, len(h))                                  # 09:30,10:30,...,14:30 hourly + 15:30 half-hour = 7 bars
        assert str(h.index[0]).endswith(f"{utc_open}:00+00:00"), h.index[0]
        assert h["volume"].iloc[0] == 6000 and h["volume"].iloc[-1] == 3000, h["volume"].tolist()   # 60 and 30 one-lot-100 minutes
        assert h["open"].iloc[0] == 50.0 and abs(h["close"].iloc[0] - (50.0 + 59 / 100 + 0.01)) < 1e-9
        assert abs(h["high"].iloc[0] - (50.0 + 59 / 100 + 0.05)) < 1e-9 and abs(h["low"].iloc[0] - 49.95) < 1e-9
        assert 1 not in h["open"].tolist()                                 # the 08:00 and 16:00 prints are out
    assert aggregate([]).empty
    # parity against a committed-style file, and the multi-year fetch loop through a fake client
    import tempfile
    mins = _minutes("2025-07-15", "-04:00", 50.0)
    h = aggregate(mins)
    with tempfile.TemporaryDirectory() as td:
        cp = Path(td) / "c.csv"
        c = h.copy()
        c.index = c.index.strftime("%Y-%m-%d %H:%M:%S+00:00")
        c.index.name = "timestamp"
        c.iloc[:6].to_csv(cp)                                              # committed file lacks the last bar
        p = parity(h, cp)
        assert p["n_both"] == 6 and p["coverage_of_committed"] == 1.0 and p["close_match_frac"] == 1.0 and p["bars_only_in_built"] == 0 and p["n_built_in_span"] == 6, p  # the 7th bar is past the committed span: not counted
        fake = _Fake({"ZZZ": mins})
        v = run(["ZZZ", "NOPE"], "2025-01-01", "2026-01-01", Path(td) / "o", cp, "ZZZ", client=fake)
        assert set(fake.requests) == {("1Min", "sip", "split")}, fake.requests      # 1-minute SIP bars, split-adjusted, every call
        assert v["symbols"]["ZZZ"]["rows"] == 7 and v["symbols"]["NOPE"]["read_state"] == "no_data" and v["symbols"]["ZZZ"]["parity"]["n_both"] == 6
        vj = json.loads((Path(td) / "o" / "verdict.json").read_text())     # the runner's result contract (script_run.py): population (non-empty str), n, verdict, read_state
        assert str(vj.get("population") or "").strip() and "n" in vj and vj["verdict"] in ("pass", "fail", "indeterminate") and vj["read_state"], vj
    print("alpaca_hourly_history self-test OK (winter+summer alignment, RTH filter, half-hour close bar, parity, fetch loop)")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--symbols")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--out")
    ap.add_argument("--parity-against")
    ap.add_argument("--parity-symbol", default="GDX")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not (a.symbols and a.start and a.end and a.out):
        ap.error("--symbols, --start, --end and --out are required")
    man = run([s.strip() for s in a.symbols.split(",") if s.strip()], a.start, a.end, Path(a.out),
              Path(a.parity_against) if a.parity_against else None, a.parity_symbol)
    print(json.dumps(man, indent=1))
    return 0 if all(v.get("read_state") == "measured" for v in man["symbols"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
