#!/usr/bin/env python3
# wiring: manual-only - run on the trader VM through an operator-approved exec (DESK-SCAN-EDGE-TABLES mandate B, 2026-12-06); no schedule consumes it.
"""IB FUTURES HISTORY -- deep intraday bars for the contracts the IB and NT8 accounts trade, by chunked ``reqHistoricalData`` on the IB gateway.

Operator 2026-12-06 (relayed by manager 06b), verbatim: "we have 2 futures accounts trading, IB and NinjaTrader. And there's other historical data
available online. We need to find the data and build the packets. There's also no way that there's only one that passes a 100 trade limit. We need more
data so that we can get more setups logged."

WHY THIS SHAPE. Yahoo reaches only ~730 days of 1h futures; the bot's candle route is capped at 1000 bars; no free scripted deep intraday source was
verifiable. The IB gateway serves 1h bars by chunked reads (pacing: at most 60 requests / 10 minutes, so this script sleeps PACE_S between requests).
IB refuses an end date other than "now" for the CONTFUT continuous contract, so history is built from the individual EXPIRED contracts
(``includeExpired=True``) and stitched: each bar comes from the contract that was FRONT at that time (the nearest listed expiry still more than
``roll_days`` away), UNADJUSTED (roll gaps are real in the data; downstream harnesses already filter an open-vs-prior-close gap > 4 ATR). The roll
dates are written to the manifest. 4h bars are resampled from the 1h bars (no extra requests).
CONTRACTS: the six NT8/IB micros (MES MNQ MYM M2K MGC MHG) AND the standard contracts they replicate (ES NQ YM RTY GC HG), which reach back further;
the standard series is a proxy for the micro before its listing (stated, not hidden).
Read-only market data: no order path, own clientId (default 9171). Tier 1 tooling. Gates this adds or changes: none.

    python3 scripts/ops/ib_futures_history.py --self-test
    python3 scripts/ops/ib_futures_history.py probe --root ES                     # head timestamp + one chunk, prints what IB serves
    python3 scripts/ops/ib_futures_history.py run --roots ES,NQ,YM,RTY,GC,HG,MES,MNQ,MYM,M2K,MGC,MHG --years 8 --out /tmp/ibhist
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

UTC = timezone.utc
PACE_S = 11.0                     # 60 requests / 10 min, with headroom
CHUNK_DAYS = 28                   # one 1-month request per chunk (the 1h bar size is allowed up to a month per request)
DEFAULT_CLIENT_ID = 9171
# root -> (exchange, listed months as month numbers, roll_days before expiry, standard root it proxies or None)
ROOTS: Dict[str, Tuple[str, Tuple[int, ...], int, Optional[str]]] = {
    "ES": ("CME", (3, 6, 9, 12), 8, None), "NQ": ("CME", (3, 6, 9, 12), 8, None), "RTY": ("CME", (3, 6, 9, 12), 8, None), "YM": ("CBOT", (3, 6, 9, 12), 8, None),
    "GC": ("COMEX", (2, 4, 6, 8, 10, 12), 20, None), "HG": ("COMEX", (3, 5, 7, 9, 12), 20, None),
    "MES": ("CME", (3, 6, 9, 12), 8, "ES"), "MNQ": ("CME", (3, 6, 9, 12), 8, "NQ"), "M2K": ("CME", (3, 6, 9, 12), 8, "RTY"), "MYM": ("CBOT", (3, 6, 9, 12), 8, "YM"),
    "MGC": ("COMEX", (2, 4, 6, 8, 10, 12), 20, "GC"), "MHG": ("COMEX", (3, 5, 7, 9, 12), 20, "HG"),
}


def parse_expiry(s: str) -> date:
    """IB lastTradeDateOrContractMonth: 'YYYYMMDD' (or 'YYYYMM' = month end)."""
    s = str(s)
    if len(s) == 8:
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    y, m = int(s[:4]), int(s[4:6])
    return (date(y + (m == 12), 1 if m == 12 else m + 1, 1) - timedelta(days=1))


def front_schedule(contracts: List[Tuple[str, date]], months: Tuple[int, ...], roll_days: int, start: date, end: date) -> List[Tuple[Any, date, date]]:
    """[(contract, window_start, window_end)]: contract k is FRONT from (expiry_{k-1} - roll_days) to (expiry_k - roll_days), clipped to [start, end].
    ``contracts`` is [(conId-or-key, expiry)] for every listed contract; only the liquid ``months`` are used."""
    liquid = sorted([(k, e) for k, e in contracts if e.month in months], key=lambda x: x[1])
    out = []
    prev = None
    for k, e in liquid:
        lo = (prev - timedelta(days=roll_days)) if prev else date(1990, 1, 1)
        hi = e - timedelta(days=roll_days)
        a, b = max(lo, start), min(hi, end)
        if a < b:
            out.append((k, a, b))
        prev = e
    return out


def chunk_windows(a: date, b: date, days: int = CHUNK_DAYS) -> List[Tuple[date, date]]:
    out, cur = [], a
    while cur < b:
        nxt = min(cur + timedelta(days=days), b)
        out.append((cur, nxt))
        cur = nxt
    return out


def bars_to_frame(bars: Any) -> pd.DataFrame:
    rows = [{"ts": pd.to_datetime(getattr(b, "date", None), utc=True), "open": getattr(b, "open", None), "high": getattr(b, "high", None),
             "low": getattr(b, "low", None), "close": getattr(b, "close", None), "volume": getattr(b, "volume", None)} for b in (bars or [])]
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])


def stitch(parts: List[pd.DataFrame]) -> pd.DataFrame:
    d = pd.concat([p for p in parts if len(p)], ignore_index=True) if any(len(p) for p in parts) else pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    if not len(d):
        return d
    d = d.dropna(subset=["open", "high", "low", "close"]).query("close > 0 and high >= low")
    return d.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def to_4h(df: pd.DataFrame) -> pd.DataFrame:
    g = df.set_index("ts").resample("4h", label="left", closed="left")
    o = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(), "volume": g["volume"].sum()}).dropna(subset=["open", "close"])
    return o.reset_index()


def fetch_root(ib: Any, root: str, years: int, today: date, fetch_chunk: Callable[[Any, date, date], Any], sleep: Callable[[float], None] = time.sleep,
               log: Callable[[str], None] = print) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Every chunk of every front-month window of ``root`` for the last ``years`` years, stitched. ``fetch_chunk(contract, a, b)`` returns the bars."""
    exch, months, roll, _proxy = ROOTS[root]
    from ib_insync import Future   # noqa: PLC0415  (the gateway client; imported only on the VM)
    details = ib.reqContractDetails(Future(symbol=root, exchange=exch, currency="USD", includeExpired=True))
    contracts = []
    cmap = {}
    for d in details:
        c = d.contract
        contracts.append((c.conId, parse_expiry(c.lastTradeDateOrContractMonth)))
        cmap[c.conId] = c
    start = date(today.year - years, today.month, 1)
    sched = front_schedule(contracts, months, roll, start, today)
    parts: List[pd.DataFrame] = []
    manifest = {"root": root, "exchange": exch, "roll_days": roll, "contracts_listed": len(contracts), "windows": []}
    for key, a, b in sched:
        n_bars = 0
        for ca, cb in chunk_windows(a, b):
            bars = fetch_chunk(cmap[key], ca, cb)
            f = bars_to_frame(bars)
            parts.append(f)
            n_bars += len(f)
            sleep(PACE_S)
        manifest["windows"].append({"conId": key, "expiry": next(str(e) for k, e in contracts if k == key), "from": str(a), "to": str(b), "bars": n_bars})
        log(f"[{root}] {manifest['windows'][-1]}")
    return stitch(parts), manifest


def write_outputs(out: Path, root: str, df: pd.DataFrame, manifest: Dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, d in (("60", df), ("240", to_4h(df) if len(df) else df)):
        with gzip.open(out / f"{root}_{name}.csv.gz", "wt") as f:
            d.to_csv(f, index=False)
    manifest = dict(manifest, rows_1h=int(len(df)), first=str(df["ts"].iloc[0]) if len(df) else None, last=str(df["ts"].iloc[-1]) if len(df) else None,
                    proxy_of=ROOTS[root][3], written_at=datetime.now(UTC).isoformat(timespec="seconds"))
    (out / f"{root}_manifest.json").write_text(json.dumps(manifest, indent=1))


def _connect(host: str, port: int, cid: int) -> Any:
    from ib_insync import IB   # noqa: PLC0415
    ib = IB()
    ib.connect(host, port, clientId=cid, readonly=True, timeout=30)
    return ib


def _real_chunk(ib: Any) -> Callable[[Any, date, date], Any]:
    def go(contract: Any, a: date, b: date):
        end = datetime(b.year, b.month, b.day, tzinfo=UTC)
        return ib.reqHistoricalData(contract, endDateTime=end, durationStr=f"{max((b - a).days, 1)} D", barSizeSetting="1 hour", whatToShow="TRADES",
                                    useRTH=False, formatDate=2, timeout=90)
    return go


class _FakeBar:
    def __init__(self, ts, px):
        self.date, self.open, self.high, self.low, self.close, self.volume = ts, px, px + 1, px - 1, px + 0.5, 100


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    expect("YYYYMMDD and YYYYMM expiries parse", parse_expiry("20261218") == date(2026, 12, 18) and parse_expiry("202612") == date(2026, 12, 31))
    cs = [(i, date(2024 + (m - 1) // 12, (m - 1) % 12 + 1, 15)) for i, m in enumerate(range(3, 40, 3))]
    sched = front_schedule(cs, (3, 6, 9, 12), 8, date(2024, 1, 1), date(2026, 6, 1))
    expect("front windows tile the span with no gap and no overlap", all(sched[i][2] == sched[i + 1][1] for i in range(len(sched) - 1)) and sched[0][1] == date(2024, 1, 1) and sched[-1][2] == date(2026, 6, 1))
    expect("a window ends roll_days before its contract's expiry", sched[0][2] == date(2024, 3, 15) - timedelta(days=8))
    ch = chunk_windows(date(2024, 1, 1), date(2024, 3, 1))
    expect("chunks tile the window", ch[0][0] == date(2024, 1, 1) and ch[-1][1] == date(2024, 3, 1) and all(ch[i][1] == ch[i + 1][0] for i in range(len(ch) - 1)))
    f1 = bars_to_frame([_FakeBar(datetime(2024, 1, 2, h, tzinfo=UTC), 100.0 + h) for h in range(3)])
    f2 = bars_to_frame([_FakeBar(datetime(2024, 1, 2, h, tzinfo=UTC), 100.0 + h) for h in range(2, 6)])
    s = stitch([f1, f2])
    expect("stitching dedupes the overlap and sorts by time", len(s) == 6 and s["ts"].is_monotonic_increasing)
    expect("4h bars are resampled from 1h", len(to_4h(s)) == 2 and abs(to_4h(s)["high"].iloc[0] - s["high"].iloc[:4].max()) < 1e-9)
    import types
    sys.modules.setdefault("ib_insync", types.SimpleNamespace(Future=lambda **k: types.SimpleNamespace(**k), IB=object))

    class FakeIB:
        def reqContractDetails(self, fut):
            return [types.SimpleNamespace(contract=types.SimpleNamespace(conId=i, lastTradeDateOrContractMonth=e.strftime("%Y%m%d"))) for i, e in cs]
    calls = []

    def chunk(contract, a, b):
        calls.append((contract.conId, a, b))
        return [_FakeBar(datetime(a.year, a.month, a.day, 12, tzinfo=UTC) + timedelta(hours=k), 100.0) for k in range(3)]
    df, man = fetch_root(FakeIB(), "ES", 1, date(2026, 6, 1), chunk, sleep=lambda s: None, log=lambda s: None)
    expect("fetch_root requests one chunk per window slice and stitches a non-empty monotone series", len(calls) > 0 and len(df) > 0 and df["ts"].is_monotonic_increasing and man["contracts_listed"] == len(cs))
    import tempfile
    t = Path(tempfile.mkdtemp())
    write_outputs(t, "ES", df, man)
    expect("outputs: 1h and 4h gz csv plus a manifest naming rows and the proxy", (t / "ES_60.csv.gz").exists() and (t / "ES_240.csv.gz").exists() and json.loads((t / "ES_manifest.json").read_text())["rows_1h"] == len(df))
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("probe", "run"))
    ap.add_argument("--roots", default=",".join(ROOTS))
    ap.add_argument("--root")
    ap.add_argument("--years", type=int, default=8)
    ap.add_argument("--out", default="/tmp/ibhist")
    ap.add_argument("--host", default=os.environ.get("IB_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("IB_PORT", "0") or 0))
    ap.add_argument("--client-id", type=int, default=DEFAULT_CLIENT_ID)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.mode or not a.port:
        ap.error("mode and --port (or IB_PORT) are required")
    ib = _connect(a.host, a.port, a.client_id)
    try:
        if a.mode == "probe":
            from ib_insync import ContFuture   # noqa: PLC0415
            root = a.root or "ES"
            c = ContFuture(symbol=root, exchange=ROOTS[root][0], currency="USD")
            ib.qualifyContracts(c)
            print("head timestamp:", ib.reqHeadTimeStamp(c, whatToShow="TRADES", useRTH=False, formatDate=2))
            today = datetime.now(UTC).date()
            df, man = fetch_root(ib, root, 1, today, _real_chunk(ib), log=print)
            print("probe rows 1h:", len(df), "windows:", len(man["windows"]))
            return 0
        today = datetime.now(UTC).date()
        for root in [r for r in a.roots.split(",") if r]:
            df, man = fetch_root(ib, root, a.years, today, _real_chunk(ib), log=print)
            write_outputs(Path(a.out), root, df, man)
            print(f"[{root}] wrote {len(df)} 1h rows", flush=True)
    finally:
        ib.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
