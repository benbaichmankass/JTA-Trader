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
dates are written to the manifest. TIMEFRAMES (operator 2026-12-06: "4-hour bars are not enough. We need smaller time frames and bigger time frames"): every size IB serves
historically: 1m, 5m, 15m, 30m, 1h, 1d are REQUESTED; 4h is resampled from 1h and 1w from 1d (no extra requests). PRIORITY for the micros: 5m, 15m, 1h, then 1d, then 1m.
DEPTH PER TIMEFRAME: IB's documented limits are on bars of 30 s or smaller (6 months); 1m and larger have no hard cutoff but IB trims by contract age, so the depth is
MEASURED by ``probe`` (``reqHeadTimeStamp`` + a read of the oldest window), never assumed. Cost: ~11 s per request (60 / 10 min cap): 1 h is ~13 requests per root-year,
5m ~26, 15m ~13, 1m ~75 (1m is planned for 2 years of the six micros only, ~25 min per root).
CONTRACTS: the six NT8/IB micros (MES MNQ MYM M2K MGC MHG) AND the standard contracts they replicate (ES NQ YM RTY GC HG), which reach back further;
the standard series is a proxy for the micro before its listing (stated, not hidden).
Read-only market data: no order path, own clientId (default 9171). Tier 1 tooling. Gates this adds or changes: none.

    python3 scripts/ops/ib_futures_history.py --self-test
    python3 scripts/ops/ib_futures_history.py probe --root ES --tfs 5m,1h,1d --port 4002   # head timestamp + one year of each timeframe, prints what IB serves
    python3 scripts/ops/ib_futures_history.py run --roots MES,MNQ,MYM,M2K,MGC,MHG --tfs 5m,15m,1h,1d --port 4002 --out /home/ubuntu/ibhist
    python3 scripts/ops/ib_futures_history.py push --out /home/ubuntu/ibhist --branch research-data/ibhist   # no PR: an orphan data branch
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
CHUNK_DAYS = 28                   # default chunk
# timeframe -> (IB barSizeSetting, days per request, default years of history). 4h and 1w are derived (see DERIVED).
TFS: Dict[str, Tuple[str, int, int]] = {"1m": ("1 min", 5, 2), "5m": ("5 mins", 14, 6), "15m": ("15 mins", 28, 8), "30m": ("30 mins", 28, 8),
                                        "1h": ("1 hour", 28, 8), "1d": ("1 day", 90, 20)}
DERIVED = {"4h": ("1h", "4h"), "1w": ("1d", "W-MON")}
PRIORITY = ("5m", "15m", "1h", "1d", "30m", "1m")
DEFAULT_CLIENT_ID = 9171
# root -> (exchange, listed months as month numbers, roll_days before expiry, standard root it proxies or None). BUILT FROM config/futures_universe.yaml (the NT8
# universe, sourced from NinjaTrader's own margin table: comms/research/universe/nt8_universe_2026-12-06.json), liquidity-ordered; the fallback below is only the
# original twelve. Listed months and roll days are per product family (provisional: the exchange calendar decides, IB's contract list is the check).
_MONTHS = {"HMUZ": (3, 6, 9, 12), "ALL": tuple(range(1, 13)), "GC": (2, 4, 6, 8, 10, 12), "HKNUZ": (3, 5, 7, 9, 12), "FHKNQUX": (1, 3, 5, 7, 8, 9, 11),
           "FHKNQUVZ": (1, 3, 5, 7, 8, 9, 10, 12), "GJMQVZ": (2, 4, 6, 8, 10, 12), "GJKMNQVZ": (2, 4, 5, 6, 7, 8, 10, 12), "FHJKQUVX": (1, 3, 4, 5, 8, 9, 10, 11),
           "FJNV": (1, 4, 7, 10)}
_FAMILY = {"ES": "HMUZ", "NQ": "HMUZ", "YM": "HMUZ", "RTY": "HMUZ", "NKD": "HMUZ", "ZN": "HMUZ", "ZB": "HMUZ", "ZF": "HMUZ", "ZT": "HMUZ", "UB": "HMUZ",
           "6E": "HMUZ", "6J": "HMUZ", "6B": "HMUZ", "6A": "HMUZ", "6C": "HMUZ", "6S": "HMUZ", "6N": "HMUZ", "PA": "HMUZ", "GC": "GC", "HG": "HKNUZ", "SI": "HKNUZ",
           "ZC": "HKNUZ", "ZW": "HKNUZ", "ZO": "HKNUZ", "ZS": "FHKNQUX", "ZL": "FHKNQUVZ", "ZM": "FHKNQUVZ", "LE": "GJMQVZ", "HE": "GJKMNQVZ", "GF": "FHJKQUVX",
           "PL": "FJNV", "CL": "ALL", "NG": "ALL", "RB": "ALL", "HO": "ALL", "BZ": "ALL", "BTC": "ALL", "ETH": "ALL"}
_ROLL = {"Equity index": 8, "FX": 8, "Rates": 15, "Metals": 20, "Energy": 5, "Grains": 15, "Meats": 10, "Crypto": 3}


def _build_roots() -> Dict[str, Tuple[str, Tuple[int, ...], int, Optional[str]]]:
    try:
        import yaml
        doc = yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "futures_universe.yaml").read_text(encoding="utf-8"))
    except Exception:  # allow-silent: no universe file (a bare checkout) -> the original twelve
        return {"ES": ("CME", (3, 6, 9, 12), 8, None), "NQ": ("CME", (3, 6, 9, 12), 8, None), "RTY": ("CME", (3, 6, 9, 12), 8, None), "YM": ("CBOT", (3, 6, 9, 12), 8, None),
                "GC": ("COMEX", (2, 4, 6, 8, 10, 12), 20, None), "HG": ("COMEX", (3, 5, 7, 9, 12), 20, None),
                "MES": ("CME", (3, 6, 9, 12), 8, "ES"), "MNQ": ("CME", (3, 6, 9, 12), 8, "NQ"), "M2K": ("CME", (3, 6, 9, 12), 8, "RTY"), "MYM": ("CBOT", (3, 6, 9, 12), 8, "YM"),
                "MGC": ("COMEX", (2, 4, 6, 8, 10, 12), 20, "GC"), "MHG": ("COMEX", (3, 5, 7, 9, 12), 20, "HG")}
    std: Dict[str, Tuple[str, Tuple[int, ...], int, Optional[str]]] = {}
    micro: Dict[str, Tuple[str, Tuple[int, ...], int, Optional[str]]] = {}
    for r in sorted(doc["roots"], key=lambda x: x["liquidity_rank"]):
        months = _MONTHS[_FAMILY.get(r["root"], "HMUZ")]
        roll = _ROLL.get(r["group"], 8)
        std[r["root"]] = (r["exchange"], months, roll, None)
        if r["traded"] != r["root"]:
            micro[r["traded"]] = (r["exchange"], months, roll, r["root"])
    return {**std, **micro}                # standard roots first (deeper history, most liquid first), then the micros that proxy them


ROOTS: Dict[str, Tuple[str, Tuple[int, ...], int, Optional[str]]] = _build_roots()
_IB_SYMBOL: Dict[str, str] = {}            # root -> IB symbol where it differs (FX futures trade as EUR, JPY, ...)
try:
    import yaml as _yaml
    _IB_SYMBOL = {r["root"]: r["ib_symbol"] for r in _yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "futures_universe.yaml").read_text(encoding="utf-8"))["roots"]
                  if r["ib_symbol"] != r["root"]}
except Exception:  # allow-silent: no universe file -> roots trade under their own symbol
    _IB_SYMBOL = {}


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


def to_4h(df: pd.DataFrame, rule: str = "4h") -> pd.DataFrame:
    """Resample to ``rule`` (4h from 1h, W-MON weekly from 1d) on UTC boundaries; empty bars dropped."""
    g = df.set_index("ts").resample(rule, label="left", closed="left")
    o = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(), "volume": g["volume"].sum()}).dropna(subset=["open", "close"])
    return o.reset_index()


def fetch_root(ib: Any, root: str, years: int, today: date, fetch_chunk: Callable[[Any, date, date], Any], sleep: Callable[[float], None] = time.sleep,
               log: Callable[[str], None] = print, chunk_days: int = CHUNK_DAYS) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Every chunk of every front-month window of ``root`` for the last ``years`` years, stitched. ``fetch_chunk(contract, a, b)`` returns the bars."""
    exch, months, roll, _proxy = ROOTS[root]
    from ib_insync import Future   # noqa: PLC0415  (the gateway client; imported only on the VM)
    details = ib.reqContractDetails(Future(symbol=_IB_SYMBOL.get(root, root), exchange=exch, currency="USD", includeExpired=True))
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
        for ca, cb in chunk_windows(a, b, chunk_days):
            bars = fetch_chunk(cmap[key], ca, cb)
            f = bars_to_frame(bars)
            parts.append(f)
            n_bars += len(f)
            sleep(PACE_S)
        manifest["windows"].append({"conId": key, "expiry": next(str(e) for k, e in contracts if k == key), "from": str(a), "to": str(b), "bars": n_bars})
        log(f"[{root}] {manifest['windows'][-1]}")
    return stitch(parts), manifest


def write_outputs(out: Path, root: str, df: pd.DataFrame, manifest: Dict[str, Any], tf: str = "1h") -> None:
    """``<ROOT>_<tf>.csv.gz`` (+ the derived 4h from 1h and 1w from 1d) and ``<ROOT>_<tf>_manifest.json`` naming rows, span, roll windows and the proxy."""
    out.mkdir(parents=True, exist_ok=True)
    files = {tf: df}
    for name, (src, rule) in DERIVED.items():
        if src == tf and len(df):
            files[name] = to_4h(df, rule)
    for name, d in files.items():
        with gzip.open(out / f"{root}_{name}.csv.gz", "wt") as f:
            d.to_csv(f, index=False)
    manifest = dict(manifest, timeframe=tf, derived=[k for k in files if k != tf], rows=int(len(df)), first=str(df["ts"].iloc[0]) if len(df) else None,
                    last=str(df["ts"].iloc[-1]) if len(df) else None, proxy_of=ROOTS[root][3], written_at=datetime.now(UTC).isoformat(timespec="seconds"))
    (out / f"{root}_{tf}_manifest.json").write_text(json.dumps(manifest, indent=1))


def push_dir(src: Path, branch: str, remote_url: str, work: Path, message: str = "ib futures history (DESK-SCAN-EDGE-TABLES mandate B)") -> str:
    """Commit every file under ``src`` to ``branch`` of ``remote_url`` (an orphan data branch, no PR) with whatever git credentials the host has. Returns the commit sha."""
    import shutil
    import subprocess

    def git(*a: str, cwd: Optional[Path] = None) -> str:
        return subprocess.run(["git", *a], cwd=str(cwd or work), check=True, capture_output=True, text=True).stdout.strip()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    git("init", "-q")
    git("remote", "add", "origin", remote_url)
    try:
        git("fetch", "-q", "origin", branch)
        git("checkout", "-q", "-B", branch, "FETCH_HEAD")
    except subprocess.CalledProcessError:
        git("checkout", "-q", "--orphan", branch)
    dest = work / "ibhist"
    dest.mkdir(exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            shutil.copy2(f, dest / f.name)
    git("add", "-A")
    git("-c", "user.name=ib-history", "-c", "user.email=ib-history@localhost", "commit", "-q", "-m", message)
    git("push", "-q", "origin", f"HEAD:{branch}")
    return git("rev-parse", "HEAD")


def _connect(host: str, port: int, cid: int) -> Any:
    from ib_insync import IB   # noqa: PLC0415
    ib = IB()
    ib.connect(host, port, clientId=cid, readonly=True, timeout=30)
    return ib


def _real_chunk(ib: Any, bar: str = "1 hour") -> Callable[[Any, date, date], Any]:
    def go(contract: Any, a: date, b: date):
        end = datetime(b.year, b.month, b.day, tzinfo=UTC)
        return ib.reqHistoricalData(contract, endDateTime=end, durationStr=f"{max((b - a).days, 1)} D", barSizeSetting=bar, whatToShow="TRADES",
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
            self.asked = getattr(fut, "symbol", None)      # the fake records which root was asked for
            return [types.SimpleNamespace(contract=types.SimpleNamespace(conId=i, lastTradeDateOrContractMonth=e.strftime("%Y%m%d"))) for i, e in cs]
    calls = []

    def chunk(contract, a, b):
        calls.append((contract.conId, a, b))
        return [_FakeBar(datetime(a.year, a.month, a.day, 12, tzinfo=UTC) + timedelta(hours=k), 100.0) for k in range(3)]
    df, man = fetch_root(FakeIB(), "ES", 1, date(2026, 6, 1), chunk, sleep=lambda s: None, log=lambda s: None)
    expect("fetch_root requests one chunk per window slice and stitches a non-empty monotone series", len(calls) > 0 and len(df) > 0 and df["ts"].is_monotonic_increasing and man["contracts_listed"] == len(cs))
    import subprocess
    import tempfile
    t = Path(tempfile.mkdtemp())
    write_outputs(t, "ES", df, man, "1h")
    expect("outputs: 1h and the derived 4h gz csv plus a manifest naming rows, timeframe and the proxy",
           (t / "ES_1h.csv.gz").exists() and (t / "ES_4h.csv.gz").exists() and json.loads((t / "ES_1h_manifest.json").read_text())["rows"] == len(df)
           and json.loads((t / "ES_1h_manifest.json").read_text())["derived"] == ["4h"])
    write_outputs(t, "ES", df, man, "1d")
    expect("daily bars derive the weekly series", (t / "ES_1d.csv.gz").exists() and (t / "ES_1w.csv.gz").exists())
    expect("every requested timeframe has a bar size, a chunk and a depth, and 4h / 1w are derived", set(TFS) == {"1m", "5m", "15m", "30m", "1h", "1d"} and set(DERIVED) == {"4h", "1w"}
           and all(v[1] >= 1 for v in TFS.values()))
    origin = Path(tempfile.mkdtemp()) / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    sha = push_dir(t, "research-data/ibhist", str(origin), Path(tempfile.mkdtemp()) / "w")
    shown = subprocess.run(["git", "--git-dir", str(origin), "ls-tree", "-r", "--name-only", "research-data/ibhist"], check=True, capture_output=True, text=True).stdout.split()
    expect("push_dir commits every file to an orphan data branch and pushes it", bool(sha) and "ibhist/ES_1h.csv.gz" in shown)
    t2 = Path(tempfile.mkdtemp())
    write_outputs(t2, "NQ", df, man, "1h")
    sha2 = push_dir(t2, "research-data/ibhist", str(origin), Path(tempfile.mkdtemp()) / "w")
    shown2 = subprocess.run(["git", "--git-dir", str(origin), "ls-tree", "-r", "--name-only", "research-data/ibhist"], check=True, capture_output=True, text=True).stdout.split()
    expect("a second push appends to the branch (earlier files kept)", sha2 != sha and "ibhist/ES_1h.csv.gz" in shown2 and "ibhist/NQ_1h.csv.gz" in shown2)
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("probe", "run", "push", "specs"))
    ap.add_argument("--roots", default=",".join(ROOTS), help="default = the whole NT8 research universe, standard roots by liquidity then their micros")
    ap.add_argument("--root")
    ap.add_argument("--tfs", default="5m,15m,1h,1d,30m,1m", help="comma list of 1m,5m,15m,30m,1h,1d (4h and 1w are derived); 1m is planned for the micros only")
    ap.add_argument("--years", type=int, default=0, help="0 = each timeframe's default depth (TFS)")
    ap.add_argument("--out", default="/home/ubuntu/ibhist")
    ap.add_argument("--host", default=os.environ.get("IB_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("IB_PORT", "0") or 0))
    ap.add_argument("--client-id", type=int, default=DEFAULT_CLIENT_ID)
    ap.add_argument("--branch", default="research-data/ibhist")
    ap.add_argument("--remote", default="", help="push: the repo remote URL (default: `git remote get-url origin` of the checkout)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.mode == "push":
        import subprocess
        remote = a.remote or subprocess.run(["git", "remote", "get-url", "origin"], check=True, capture_output=True, text=True).stdout.strip()
        print("pushed", push_dir(Path(a.out), a.branch, remote, Path("/tmp/ibhist_push")), "to", a.branch)
        return 0
    if not a.mode or not a.port:
        ap.error("mode and --port (or IB_PORT) are required")
    tfs = [t for t in a.tfs.split(",") if t]
    bad = [t for t in tfs if t not in TFS]
    if bad:
        ap.error(f"unknown timeframe(s) {bad}; requested ones: {list(TFS)} (4h and 1w are derived)")
    tfs.sort(key=lambda t: PRIORITY.index(t))
    ib = _connect(a.host, a.port, a.client_id)
    try:
        today = datetime.now(UTC).date()
        if a.mode == "specs":      # compare config/futures_universe.yaml multiplier / tick with what IB reports, write every difference
            import yaml
            from ib_insync import Future   # noqa: PLC0415
            doc = yaml.safe_load((Path(__file__).resolve().parents[2] / "config" / "futures_universe.yaml").read_text(encoding="utf-8"))
            out_rows = []
            for r in doc["roots"]:
                sym = _IB_SYMBOL.get(r["traded"], r["traded"])
                det = ib.reqContractDetails(Future(symbol=sym, exchange=r["exchange"], currency="USD"))
                time.sleep(2.0)
                c = det[0] if det else None
                out_rows.append({"root": r["root"], "traded": r["traded"], "ib_symbol": sym, "yaml_multiplier": r["multiplier_usd_per_1"], "yaml_tick": r["tick"],
                                 "ib_multiplier": getattr(getattr(c, "contract", None), "multiplier", None), "ib_min_tick": getattr(c, "minTick", None),
                                 "ib_price_magnifier": getattr(c, "priceMagnifier", None), "resolved": c is not None})
            Path(a.out).mkdir(parents=True, exist_ok=True)
            (Path(a.out) / "specs_check.json").write_text(json.dumps(out_rows, indent=1))
            print(json.dumps([x for x in out_rows if not x["resolved"]], indent=1), "unresolved above; full table in specs_check.json")
            return 0
        if a.mode == "probe":
            from ib_insync import ContFuture   # noqa: PLC0415
            root = a.root or "ES"
            c = ContFuture(symbol=root, exchange=ROOTS[root][0], currency="USD")
            ib.qualifyContracts(c)
            print("head timestamp:", ib.reqHeadTimeStamp(c, whatToShow="TRADES", useRTH=False, formatDate=2))
            for tf in tfs:
                bar, days, _y = TFS[tf]
                df, man = fetch_root(ib, root, 1, today, _real_chunk(ib, bar), log=lambda s: None, chunk_days=days)
                print(f"probe {root} {tf}: rows {len(df)} windows {len(man['windows'])} first {df['ts'].iloc[0] if len(df) else None}")
            return 0
        for tf in tfs:                      # priority order across ALL roots: 5m, 15m, 1h, 1d, 30m, 1m
            bar, days, ydef = TFS[tf]
            roots = [r for r in a.roots.split(",") if r]
            if tf == "1m":
                roots = [r for r in roots if ROOTS[r][3] is not None]   # 1m only for the micros
            for root in roots:
                df, man = fetch_root(ib, root, a.years or ydef, today, _real_chunk(ib, bar), log=print, chunk_days=days)
                write_outputs(Path(a.out), root, df, man, tf)
                print(f"[{root} {tf}] wrote {len(df)} rows", flush=True)
    finally:
        ib.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
