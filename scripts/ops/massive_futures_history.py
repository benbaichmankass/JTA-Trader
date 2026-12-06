#!/usr/bin/env python3
# wiring: manual-only - run by the ML-PRIMARY lane / an approved exec against the free Massive key (DESK-SCAN-EDGE-TABLES mandate B, 2026-12-06); no schedule consumes it.
"""Free-tier Massive (ex-Polygon) futures history: ~2y of per-contract bars, stitched to a front-month series per root.

Free plan = 5 calls/min and ~2 years, so this spaces calls 12.5 s apart. Key only from env MASSIVE_API_KEY (never printed, logged or committed).
Endpoint: GET https://api.massive.com/futures/v1/aggs/{CONTRACT}?resolution=1session|1hour|1min|5min..&window_start.gte=..&limit=50000
Contract tickers are generated from month codes (the contracts listing returns dated snapshots, not a clean list); a contract that does not
exist returns an empty page and is skipped. Stitch: for each calendar day, the contract with the largest volume that day (the volume-leader roll);
bars of the other contracts are dropped. Output per root/timeframe: <root>_<tf>.csv.gz (+ manifest with licence note), pushed by push_dir
to the orphan branch research-data/massive.

Usage: massive_futures_history.py run --roots ES,NQ --tfs 1d,1h,1m --out /tmp/mas ; push ; --self-test
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pandas as pd

HOST = "https://api.massive.com"
UTC = timezone.utc
MIN_GAP_S = 12.5                       # 5 calls / minute
RES = {"1d": "1session", "1h": "1hour", "5m": "5min", "15m": "15min", "30m": "30min", "1m": "1min"}
QUARTERLY = "HMUZ"
ALL_MONTHS = "FGHJKMNQUVXZ"
CYCLE = {r: ALL_MONTHS for r in ("CL", "NG", "RB", "HO", "GC", "SI", "HG", "PL", "PA", "ZC", "ZS", "ZW", "ZL", "ZM", "ZO", "LE", "HE", "GF", "BZ")}
LICENCE = "Massive free plan data: internal research use only, no redistribution."
Fetch = Callable[[str], Optional[dict]]


def month_tickers(root: str, since: date, until: date) -> List[str]:
    cyc = CYCLE.get(root, QUARTERLY)
    out = []
    for y in range(since.year, until.year + 2):
        for m in cyc:
            mi = ALL_MONTHS.index(m) + 1
            if date(y, mi, 28) >= since - timedelta(days=60) and date(y, mi, 1) <= until + timedelta(days=200):
                out.append(f"{root}{m}{y % 10}")
    return out


def make_fetch(key: str, state: dict) -> Fetch:
    def go(path_qs: str) -> Optional[dict]:
        wait = MIN_GAP_S - (time.time() - state.get("t", 0))
        if wait > 0:
            time.sleep(wait)
        state["t"] = time.time()
        url = path_qs if path_qs.startswith("http") else f"{HOST}/{path_qs}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (404, 400):
                return None
            if e.code == 429:
                time.sleep(60)
                return go(path_qs)
            raise RuntimeError(f"HTTP {e.code} {path_qs.split('?')[0]}") from None
    return go


def pull_contract(fetch: Fetch, ticker: str, tf: str, since: date) -> pd.DataFrame:
    qs = f"futures/v1/aggs/{ticker}?resolution={RES[tf]}&window_start.gte={since.isoformat()}&limit=50000&sort=window_start.asc"
    rows: List[dict] = []
    nxt: Optional[str] = qs
    while nxt:
        d = fetch(nxt)
        if not d:
            break
        rows += d.get("results", [])
        nxt = d.get("next_url")
    if not rows:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "contract"])
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["window_start"], unit="ns", utc=True)
    df["contract"] = ticker
    return df[["ts", "open", "high", "low", "close", "volume", "contract"]]


def stitch(frames: List[pd.DataFrame]) -> pd.DataFrame:
    """Volume-leader roll: per UTC day keep only the contract with the most volume that day."""
    fr = [f for f in frames if len(f)]
    if not fr:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume", "contract"])
    d = pd.concat(fr, ignore_index=True)
    d["day"] = d["ts"].dt.floor("D")
    vol = d.groupby(["day", "contract"])["volume"].sum().reset_index()
    lead = vol.sort_values(["day", "volume"], ascending=[True, False]).drop_duplicates("day")[["day", "contract"]]
    out = d.merge(lead, on=["day", "contract"]).drop(columns="day")
    return out.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def run(fetch: Fetch, roots: List[str], tfs: List[str], out: Path, today: date, years: float = 1.95) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    since = today - timedelta(days=int(365 * years))
    report: Dict[str, dict] = {}
    for root in roots:
        for tf in tfs:
            frames, hit = [], []
            for t in month_tickers(root, since, today):
                f = pull_contract(fetch, t, tf, since)
                if len(f):
                    frames.append(f)
                    hit.append(t)
            st = stitch(frames)
            report[f"{root}_{tf}"] = {"contracts": hit, "rows": int(len(st)), "first": str(st["ts"].iloc[0]) if len(st) else None, "last": str(st["ts"].iloc[-1]) if len(st) else None}
            if len(st):
                with gzip.open(out / f"{root}_{tf}.csv.gz", "wt") as g:
                    st.to_csv(g, index=False)
                (out / f"{root}_{tf}_manifest.json").write_text(json.dumps({"source": "Massive futures/v1/aggs per contract, volume-leader stitched", "licence": LICENCE, **report[f"{root}_{tf}"]}, indent=1))
    (out / "massive_report.json").write_text(json.dumps(report, indent=1))
    return report


def push_dir(out: Path, branch: str, remote: str, work: Path) -> str:
    import shutil
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    def sh(*a):
        return subprocess.run(a, cwd=work, check=True, capture_output=True, text=True).stdout.strip()
    sh("git", "init", "-q")
    sh("git", "checkout", "-q", "-b", branch)
    for f in out.iterdir():
        shutil.copy(f, work / f.name)
    sh("git", "add", "-A")
    sh("git", "-c", "user.name=ml-primary", "-c", "user.email=ml-primary@users.noreply.github.com", "commit", "-q", "-m", "massive futures history (free plan, internal use)")
    sh("git", "push", "-q", "-f", remote, f"{branch}:{branch}")
    return sh("git", "rev-parse", "--short", "HEAD")


def self_test() -> int:
    fails = []
    def ok(c, label):
        print(("ok   " if c else "FAIL ") + label)
        if not c:
            fails.append(label)
    t = month_tickers("ES", date(2024, 12, 1), date(2026, 12, 6))
    ok("ESZ4" in t and "ESM6" in t and "ESU6" in t and all(x[2] in QUARTERLY for x in t), "quarterly month tickers for ES")
    ok("CLF5" in month_tickers("CL", date(2024, 12, 1), date(2026, 12, 6)), "monthly cycle for CL")
    base = pd.Timestamp("2026-01-05", tz="UTC")
    def fr(c, vols):
        return pd.DataFrame({"ts": [base + pd.Timedelta(days=i) for i in range(len(vols))], "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": vols, "contract": c})
    st = stitch([fr("ESH6", [9, 9, 1, 1]), fr("ESM6", [1, 1, 9, 9])])
    ok(list(st["contract"]) == ["ESH6", "ESH6", "ESM6", "ESM6"], "stitch keeps the volume leader per day")
    fake = {"futures/v1/aggs/ESH6": {"results": [{"window_start": int(base.value), "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}]}}
    f = pull_contract(lambda p: fake.get(p.split("?")[0]), "ESH6", "1d", date(2025, 1, 1))
    ok(len(f) == 1 and f["contract"].iloc[0] == "ESH6", "pull_contract parses a page")
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", nargs="?", choices=("run", "push"))
    ap.add_argument("--roots", default="ES,NQ,CL,GC,ZN")
    ap.add_argument("--tfs", default="1d,1h")
    ap.add_argument("--out", default="/tmp/mas")
    ap.add_argument("--branch", default="research-data/massive")
    ap.add_argument("--remote", default="")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.mode == "push":
        remote = a.remote or subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=True).stdout.strip()
        print("pushed", push_dir(Path(a.out), a.branch, remote, Path("/tmp/mas_push")), "to", a.branch)
        return 0
    key = os.environ.get("MASSIVE_API_KEY", "")
    if a.mode != "run" or not key:
        ap.error("mode run and MASSIVE_API_KEY (environment only) are required")
    rep = run(make_fetch(key, {}), [r for r in a.roots.split(",") if r], [t for t in a.tfs.split(",") if t], Path(a.out), datetime.now(UTC).date())
    print(json.dumps({k: {"rows": v["rows"], "first": v["first"], "last": v["last"], "n_contracts": len(v["contracts"])} for k, v in rep.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
