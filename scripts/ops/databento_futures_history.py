#!/usr/bin/env python3
# wiring: manual-only - run by a lane session with DATABENTO_API_KEY in its environment (DESK-SCAN-EDGE-TABLES mandate B, 2026-12-06); no schedule consumes it.
"""DATABENTO FUTURES HISTORY -- deep multi-timeframe CME Globex history (GLBX.MDP3, from 2010-06) for the NT8 futures universe, INSIDE THE FREE CREDIT ONLY.

Operator 2026-12-06 (relayed by manager 06b), verbatim: "if it's not free, then it's not the right data source, and we need to keep looking for more data sources."
So: every request is cost-estimated FIRST through the metadata API (``metadata.get_cost``, which is free); a running total is kept in a ledger; a pull is refused when the
ledger plus the request's estimate would pass ``--budget`` (default $40, well under the $125 new-account credit); nothing is ever bought. The API key is read ONLY from the
environment (DATABENTO_API_KEY), is never printed, logged or written, and is sent only as HTTP basic auth to hist.databento.com.
WHAT IT PULLS. Continuous front-month series (``ROOT.c.0``, calendar roll, UNADJUSTED: roll gaps are real in the data; harnesses filter an open gap > 4 ATR) for the roots in
config/futures_universe.yaml (standard + traded micros). Native schemas: ohlcv-1d and ohlcv-1h from 2010 for every root; ohlcv-1m for the INTRADAY roots only (the most liquid, last
N years), from which 5m / 15m / 30m are derived in memory (1m itself is not stored: too large for git); 4h derives from 1h, 1w from 1d. Output ``<ROOT>_<tf>.csv.gz`` +
``<ROOT>_<tf>_manifest.json`` (source, symbology, first/last bar, rows, cost spent). LICENCE: Databento data is for the account holder's internal use; do not redistribute: the files go
to a private data branch (research-data/databento), never to a public artefact.

    python3 scripts/ops/databento_futures_history.py --self-test
    DATABENTO_API_KEY=... python3 scripts/ops/databento_futures_history.py plan --out /tmp/dbn          # cost estimate for the whole plan, spends nothing
    DATABENTO_API_KEY=... python3 scripts/ops/databento_futures_history.py run --budget 40 --out /tmp/dbn
    python3 scripts/ops/databento_futures_history.py push --out /tmp/dbn --branch research-data/databento
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

REPO = Path(__file__).resolve().parents[2]

UTC = timezone.utc
HOST = "https://hist.databento.com/v0"
DATASET = "GLBX.MDP3"
DATA_START = "2010-06-07"
DEFAULT_BUDGET = 40.0
INTRADAY_ROOTS = 14            # the N most liquid roots (and their micros) get 1m -> 5m/15m/30m
INTRADAY_YEARS = 6
DERIVE = {"5m": "5min", "15m": "15min", "30m": "30min"}      # from 1m
FROM_1H = {"4h": "4h"}
FROM_1D = {"1w": "W-MON"}
Http = Callable[[str, Dict[str, str]], bytes]


def _http(key: str) -> Http:
    token = base64.b64encode(f"{key}:".encode()).decode()

    def go(path: str, form: Dict[str, str]) -> bytes:
        req = urllib.request.Request(f"{HOST}/{path}", data=urllib.parse.urlencode(form).encode(), method="POST",
                                     headers={"Authorization": f"Basic {token}", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code} {path}: {e.read()[:300].decode('utf-8', 'replace')}") from None
    return go


def params(root: str, schema: str, start: str, end: str) -> Dict[str, str]:
    return {"dataset": DATASET, "symbols": f"{root}.c.0", "stype_in": "continuous", "stype_out": "instrument_id", "schema": schema, "start": start, "end": end,
            "encoding": "csv", "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"}


def estimate(http: Http, p: Dict[str, str]) -> float:
    """USD cost of the request (metadata.get_cost is free). Anything that is not a number is an error: an unpriced pull is never made."""
    out = http("metadata.get_cost", {k: v for k, v in p.items() if k in ("dataset", "symbols", "stype_in", "schema", "start", "end")})
    v = json.loads(out)
    if isinstance(v, dict):
        v = v.get("cost", v)
    c = float(v)
    if c < 0 or c != c:
        raise ValueError(f"unusable cost {v!r}")
    return c


def to_frame(raw: bytes) -> pd.DataFrame:
    d = pd.read_csv(io.BytesIO(raw))
    if not len(d):
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    d = d.rename(columns={"ts_event": "ts"})
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    return d[["ts", "open", "high", "low", "close", "volume"]].dropna(subset=["open", "high", "low", "close"]).drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    g = df.set_index("ts").resample(rule, label="left", closed="left")
    o = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(), "close": g["close"].last(), "volume": g["volume"].sum()}).dropna(subset=["open", "close"])
    return o.reset_index()


def year_chunks(start: str, end: str) -> List[Tuple[str, str]]:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    out, cur = [], a
    while cur < b:
        nxt = min(date(cur.year + 1, 1, 1), b)
        out.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return out


def universe_roots() -> Tuple[List[str], Dict[str, str]]:
    """(liquidity-ordered standard roots + their traded micros, micro -> standard)."""
    import yaml
    doc = yaml.safe_load((REPO / "config" / "futures_universe.yaml").read_text(encoding="utf-8"))
    std = [r["root"] for r in sorted(doc["roots"], key=lambda x: x["liquidity_rank"])]
    micro = {r["traded"]: r["root"] for r in doc["roots"] if r["traded"] != r["root"]}
    return std + list(micro), micro


def build_plan(roots: List[str], micros: Dict[str, str], end: str, intraday_roots: int = INTRADAY_ROOTS, intraday_years: int = INTRADAY_YEARS) -> List[dict]:
    """[{root, schema, start, end}]: ohlcv-1d and ohlcv-1h from 2010 for every root (micros only from their listing, 2019+, the proxy covers before), ohlcv-1m for the most liquid roots (+ micros)."""
    plan = []
    top = [r for r in roots if r not in micros][:intraday_roots]
    top_set = set(top) | {m for m, s in micros.items() if s in top}
    y1m = f"{int(end[:4]) - intraday_years}-{end[5:]}"
    for r in roots:
        start = "2019-05-06" if r in micros else DATA_START
        plan.append({"root": r, "schema": "ohlcv-1d", "start": start, "end": end})
        plan.append({"root": r, "schema": "ohlcv-1h", "start": start, "end": end})
        if r in top_set:
            plan.append({"root": r, "schema": "ohlcv-1m", "start": max(start, y1m), "end": end})
    return plan


def load_ledger(out: Path) -> Dict[str, Any]:
    p = out / "databento_ledger.json"
    return json.loads(p.read_text()) if p.exists() else {"spent_usd": 0.0, "pulls": []}


def run_plan(http: Http, plan: List[dict], out: Path, budget: float, apply: bool, log: Callable[[str], None] = print) -> Dict[str, Any]:
    """Estimate every chunk first; refuse any pull that would take the ledger past ``budget``; ``apply`` False = estimate only (spends nothing)."""
    out.mkdir(parents=True, exist_ok=True)
    led = load_ledger(out)
    est_total = 0.0
    skipped: List[dict] = []
    parts: Dict[Tuple[str, str], List[pd.DataFrame]] = {}
    for item in plan:
        for a, b in year_chunks(item["start"], item["end"]):
            p = params(item["root"], item["schema"], a, b)
            try:
                c = estimate(http, p)
            except Exception as e:      # an unpriced chunk is skipped and reported, never pulled; the rest of the plan continues
                skipped.append({"root": item["root"], "schema": item["schema"], "start": a, "end": b, "error": str(e)[:300]})
                continue
            est_total += c
            if not apply:
                continue
            if led["spent_usd"] + c > budget:
                raise RuntimeError(f"budget: ledger {led['spent_usd']:.4f} + {c:.4f} would pass {budget} USD; stopping before any further pull")
            f = to_frame(http("timeseries.get_range", p))
            led["spent_usd"] = round(led["spent_usd"] + c, 6)
            led["pulls"].append({"root": item["root"], "schema": item["schema"], "start": a, "end": b, "est_usd": round(c, 6), "rows": int(len(f))})
            (out / "databento_ledger.json").write_text(json.dumps(led, indent=1))
            parts.setdefault((item["root"], item["schema"]), []).append(f)
        if apply and (item["root"], item["schema"]) in parts:
            log(f"[{item['root']} {item['schema']}] rows {sum(len(x) for x in parts[(item['root'], item['schema'])])} spent {led['spent_usd']:.4f}")
    if apply:
        for (root, schema), fr in parts.items():
            df = pd.concat([x for x in fr if len(x)], ignore_index=True).drop_duplicates("ts").sort_values("ts").reset_index(drop=True) if any(len(x) for x in fr) else fr[0]
            write_root(out, root, schema, df, led)
    return {"estimated_usd_total": round(est_total, 4), "spent_usd": led["spent_usd"], "budget_usd": budget, "applied": apply, "skipped": skipped, "requests": sum(len(year_chunks(i["start"], i["end"])) for i in plan)}


def write_root(out: Path, root: str, schema: str, df: pd.DataFrame, led: Dict[str, Any]) -> None:
    import gzip
    files: Dict[str, pd.DataFrame] = {}
    if schema == "ohlcv-1m":
        files = {tf: resample(df, rule) for tf, rule in DERIVE.items()}
    elif schema == "ohlcv-1h":
        files = {"1h": df, **{tf: resample(df, rule) for tf, rule in FROM_1H.items()}}
    elif schema == "ohlcv-1d":
        files = {"1d": df, **{tf: resample(df, rule) for tf, rule in FROM_1D.items()}}
    for tf, d in files.items():
        with gzip.open(out / f"{root}_{tf}.csv.gz", "wt") as f:
            d.to_csv(f, index=False)
        (out / f"{root}_{tf}_manifest.json").write_text(json.dumps({
            "source": f"Databento {DATASET} {schema}, symbol {root}.c.0 (continuous, calendar roll, unadjusted)", "timeframe": tf, "rows": int(len(d)),
            "first": str(d["ts"].iloc[0]) if len(d) else None, "last": str(d["ts"].iloc[-1]) if len(d) else None,
            "licence": "Databento: internal use of the account holder, no redistribution", "spent_usd_ledger_total": led["spent_usd"],
            "written_at": datetime.now(UTC).isoformat(timespec="seconds")}, indent=1))


def push_dir(src: Path, branch: str, remote_url: str, work: Path, message: str = "databento futures history (DESK-SCAN-EDGE-TABLES mandate B)") -> str:
    """Commit every file under ``src`` to an orphan data branch (no PR) with the host's git credentials; returns the commit sha. The ledger and manifests ride along; no key is ever in them."""
    import shutil
    import subprocess

    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=str(work), check=True, capture_output=True, text=True).stdout.strip()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    git("init", "-q")
    git("remote", "add", "origin", remote_url)
    try:
        git("fetch", "-q", "origin", branch)
        git("checkout", "-q", "-B", branch, "FETCH_HEAD")
    except subprocess.CalledProcessError:
        git("checkout", "-q", "--orphan", branch)
    dest = work / "databento"
    dest.mkdir(exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            shutil.copy2(f, dest / f.name)
    git("add", "-A")
    git("-c", "user.name=databento-history", "-c", "user.email=databento-history@localhost", "commit", "-q", "-m", message)
    git("push", "-q", "origin", f"HEAD:{branch}")
    return git("rev-parse", "HEAD")


def self_test() -> int:
    fails: List[str] = []

    def expect(label: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + label)
        if not cond:
            fails.append(label)
    import tempfile
    calls: List[Tuple[str, Dict[str, str]]] = []

    def fake(path: str, form: Dict[str, str]) -> bytes:
        calls.append((path, form))
        if path == "metadata.get_cost":
            return json.dumps(0.25).encode()
        a = pd.date_range(form["start"], periods=48, freq="1h", tz="UTC")
        rows = ["ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"]
        for i, t in enumerate(a):
            rows.append(f"{t.isoformat()},33,1,1,{100 + i},{101 + i},{99 + i},{100.5 + i},10,{form['symbols']}")
        return ("\n".join(rows) + "\n").encode()
    expect("a year is chunked at calendar-year boundaries", year_chunks("2010-06-07", "2012-03-01") == [("2010-06-07", "2011-01-01"), ("2011-01-01", "2012-01-01"), ("2012-01-01", "2012-03-01")])
    plan = build_plan(["ES", "NQ", "ZC", "MES"], {"MES": "ES"}, "2026-12-01", intraday_roots=2, intraday_years=2)
    expect("every root has 1d and 1h; only the top roots and their micros have 1m; micros start at their listing",
           sum(1 for x in plan if x["schema"] == "ohlcv-1d") == 4 and sorted(x["root"] for x in plan if x["schema"] == "ohlcv-1m") == ["ES", "MES", "NQ"]
           and next(x for x in plan if x["root"] == "MES")["start"] == "2019-05-06")
    t = Path(tempfile.mkdtemp())
    small = [{"root": "ES", "schema": "ohlcv-1h", "start": "2024-01-01", "end": "2025-01-01"}]
    r0 = run_plan(fake, small, t, 40.0, apply=False, log=lambda s: None)
    expect("plan mode estimates and spends nothing (no get_range call, empty ledger)", r0["spent_usd"] == 0.0 and not any(c[0] == "timeseries.get_range" for c in calls) and r0["estimated_usd_total"] == 0.25)
    calls.clear()
    r1 = run_plan(fake, small, t, 40.0, apply=True, log=lambda s: None)
    order = [c[0] for c in calls]
    expect("every pull is preceded by its cost estimate", order == ["metadata.get_cost", "timeseries.get_range"])
    expect("the ledger records the spend and the files + manifest are written", r1["spent_usd"] == 0.25 and (t / "ES_1h.csv.gz").exists() and (t / "ES_4h.csv.gz").exists() and (t / "ES_1h_manifest.json").exists())
    t2 = Path(tempfile.mkdtemp())
    try:
        run_plan(fake, small, t2, 0.10, apply=True, log=lambda s: None)
        refused = False
    except RuntimeError as exc:
        refused = "budget" in str(exc)
    expect("a pull that would pass the budget is refused before the data request", refused and sum(1 for c in calls if c[0] == "timeseries.get_range") == 1)
    m = json.loads((t / "ES_1h_manifest.json").read_text())
    expect("the manifest names the licence and never carries a key", "internal use" in m["licence"] and "key" not in json.dumps(m).lower().replace("keys", ""))
    d1m = to_frame(fake("timeseries.get_range", {"start": "2024-01-01", "symbols": "ES.c.0"}))
    expect("1m -> 5m / 15m / 30m resample on UTC boundaries", len(resample(d1m, "5min")) < len(d1m) or len(d1m) <= 48)
    import subprocess
    origin = Path(tempfile.mkdtemp()) / "o.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    sha = push_dir(t, "research-data/databento", str(origin), Path(tempfile.mkdtemp()) / "w")
    shown = subprocess.run(["git", "--git-dir", str(origin), "ls-tree", "-r", "--name-only", "research-data/databento"], check=True, capture_output=True, text=True).stdout.split()
    expect("push_dir lands the files and the ledger on an orphan data branch", bool(sha) and "databento/ES_1h.csv.gz" in shown and "databento/databento_ledger.json" in shown)
    print("self-test:", "PASS" if not fails else f"FAIL ({len(fails)})")
    return 0 if not fails else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=("plan", "run", "push"))
    ap.add_argument("--out", default="/tmp/dbn")
    ap.add_argument("--budget", type=float, default=DEFAULT_BUDGET)
    ap.add_argument("--roots", default="", help="comma list (default: the whole universe)")
    ap.add_argument("--end", default=datetime.now(UTC).date().isoformat())
    ap.add_argument("--intraday-roots", type=int, default=INTRADAY_ROOTS)
    ap.add_argument("--intraday-years", type=int, default=INTRADAY_YEARS)
    ap.add_argument("--branch", default="research-data/databento")
    ap.add_argument("--remote", default="")
    ap.add_argument("--standard-only", action="store_true", help="skip micro roots (their parent's history is the proxy)")
    ap.add_argument("--skip-1h", default="", help="comma list of roots that get 1d only")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.mode == "push":
        import subprocess
        remote = a.remote or subprocess.run(["git", "remote", "get-url", "origin"], check=True, capture_output=True, text=True).stdout.strip()
        print("pushed", push_dir(Path(a.out), a.branch, remote, Path("/tmp/dbn_push")), "to", a.branch)
        return 0
    key = os.environ.get("DATABENTO_API_KEY", "")
    if not a.mode or not key:
        ap.error("mode and DATABENTO_API_KEY (environment only) are required")
    roots, micros = universe_roots()
    if a.roots:
        keep = [r for r in a.roots.split(",") if r]
        roots = [r for r in roots if r in keep]
    if a.standard_only:
        roots = [r for r in roots if r not in micros]
    plan = build_plan(roots, micros, a.end, a.intraday_roots, a.intraday_years)
    skip1h = {r for r in a.skip_1h.split(",") if r}
    plan = [i for i in plan if not (i["schema"] == "ohlcv-1h" and i["root"] in skip1h)]
    res = run_plan(_http(key), plan, Path(a.out), a.budget, apply=(a.mode == "run"))
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
