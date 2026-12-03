#!/usr/bin/env python3
"""ml_entry desk review, SHADOW pilot: one `ml-entry-review-wake` marker per batch of new ml_entry order packages.

Row ML-ENTRY-DESK-REVIEW-SHADOW (operator 2026-12-03 ~11:03Z, verbatim: "Set up the shadow pilot"; context ~10:57Z: "Maybe we
need a desk review of ml entries before they post to the broker"; the manager's answer: test it in shadow first, no gate).

SHADOW means this NEVER delays, blocks or changes an order. It only READS the packages the trader already created, builds ONE
review packet per package (information cutoff = the package's creation time, nothing later), lands the packets (and a receipt
for the batch) on branch ``records`` in ONE fast-forward commit, and posts ONE hidden-marker comment on the standing ops-flags
PR. The manager forwards that marker to DESK-OPS (no new session per wake), which writes ONE row per package
(verdict allow|veto, confidence 0-1, a one-line reason, review_id, packet_sha) to
``comms/desk/ml_entry_shadow/<date>.jsonl`` on ``records`` (append-only, validated by ``--check-rows``). The grader is the sibling row
ML-ENTRY-DESK-REVIEW-GRADE. Gates this adds: none.

Dedupe: on (decision bar, batch). A package already named by a posted marker is never posted again; a package that arrives after
its bar's marker (a late one) forms the next batch of that bar (``<bar>#2``). A batch is ready only once its newest package is
``SETTLE_MIN`` old (they arrive in groups of 3-5 symbols a few minutes after the decision bar). Failure states are named, never
silent: ``could_not_look`` (the package read failed), ``could_not_build`` (a packet could not be built),
``could_not_commit`` (the packets did not land on ``records``: the wake is NOT posted for them, so no reviewer starts on
evidence the branch does not carry). A failure posts at most one flag per ``FLAG_COOLDOWN_MIN``.

Run: ``python3 scripts/ops/ml_entry_review_wake.py [--live] [--from-file packages.json] [--self-test]``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
FETCH = ROOT / "scripts" / "ops" / "diag_fetch.sh"
MARKER = "ml-entry-review-wake"
BRANCH = "records"
BASE_DIR = "comms/desk/ml_entry_shadow"
PACKETS_DIR = f"{BASE_DIR}/packets"
RECEIPTS_DIR = f"{BASE_DIR}/receipts"
STRATEGY = "ml_entry"
SETTLE_MIN = 3             # the newest package of a batch must be this old before the batch posts
LOOKBACK_H = 8             # only packages created in this window are considered
PILOT_START = datetime(2026, 12, 3, 12, 15, tzinfo=timezone.utc)  # packages created before this are never reviewed: the open book is read
                                                                  # at build time, so an old package would carry a book that is not its own
MAX_PACKAGES = 12          # per wake; the rest ride the next 5-minute run
FLAG_COOLDOWN_MIN = 360    # one could_not_* flag per this long
BARS_1H = 48               # the last 48 closed 1h bars before the cutoff
SLOW_RETURN_H = 720
SLOW_SMA_H = 1200
REPO = os.environ.get("GITHUB_REPOSITORY", "benbaichmankass/JTA-Trader")
API = "https://api.github.com"
Http = Callable[[str, str, Optional[bytes], str], Tuple[Optional[int], Any]]


# ---------------------------------------------------------------- pure helpers
def _ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _json(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        d = json.loads(v) if isinstance(v, str) else {}
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def ops_flags_pr() -> int:
    import yaml

    cfg = yaml.safe_load((ROOT / "scripts" / "research" / "research_watchdog.yaml").read_text())
    return int(cfg["ops_flags"]["pr_number"])


def parse_markers(comments: Optional[list]) -> List[dict]:
    out: List[dict] = []
    for c in comments or []:
        body = (c or {}).get("body") or ""
        i = body.find(f"<!-- {MARKER} ")
        if i < 0:
            continue
        j = body.find(" -->", i)
        try:
            m = json.loads(body[i + len(f"<!-- {MARKER} "):j])
        except ValueError:
            continue
        if isinstance(m, dict):
            out.append(m)
    return out


def ml_entry_packages(rows: Any, now: datetime) -> List[Dict[str, Any]]:
    """The ml_entry order packages created inside the look-back, newest last. A package carries its model scores in
    ``signal_logic`` (p_long / p_short / tau / decision_bar), as the trader writes them."""
    rows = rows.get("rows", []) if isinstance(rows, dict) else rows
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("strategy_name") != STRATEGY:
            continue
        t = _ts(r.get("created_at"))
        if t is None or now - t > timedelta(hours=LOOKBACK_H) or t > now or t < PILOT_START:
            continue
        sl = _json(r.get("signal_logic"))
        out[str(r.get("order_package_id"))] = {
            "order_package_id": str(r.get("order_package_id")), "symbol": r.get("symbol"),
            "direction": r.get("direction"), "entry": r.get("entry"), "sl": r.get("sl"), "tp": r.get("tp"),
            "created_at": t.isoformat(), "status": r.get("status"), "decision_bar": sl.get("decision_bar"),
            "model": {"model_id": sl.get("model_id"), "p_long": sl.get("p_long"), "p_short": sl.get("p_short"),
                      "tau": sl.get("tau"), "atr14": sl.get("atr14"), "risk_per_unit": sl.get("risk_per_unit")}}
    return sorted(out.values(), key=lambda p: (p["created_at"], p["order_package_id"]))


def plan(packages: List[Dict[str, Any]], posted: List[dict], now: datetime) -> Dict[str, Any]:
    """``{"kind": "quiet" | "wake", "batches": [{"bar", "batch", "batch_id", "packages"}], "why"}``. Pure."""
    seen = {p for m in posted if m.get("kind") == "wake" for p in (m.get("package_ids") or [])}
    fresh = [p for p in packages if p["order_package_id"] not in seen]
    if not fresh:
        return {"kind": "quiet", "batches": [], "why": "no new ml_entry package"}
    by_bar: Dict[str, List[Dict[str, Any]]] = {}
    for p in fresh:
        by_bar.setdefault(str(p.get("decision_bar") or p["created_at"][:13]), []).append(p)
    batches, waiting = [], 0
    for bar in sorted(by_bar):
        pk = by_bar[bar]
        if now - max(_ts(p["created_at"]) for p in pk) < timedelta(minutes=SETTLE_MIN):
            waiting += len(pk)
            continue
        n = 1 + sum(1 for m in posted if m.get("kind") == "wake" and m.get("bar") == bar)
        batches.append({"bar": bar, "batch": n, "batch_id": f"{bar}#{n}", "packages": pk[:MAX_PACKAGES]})
    if not batches:
        return {"kind": "quiet", "batches": [], "why": f"{waiting} new package(s) still inside the {SETTLE_MIN}-minute settle"}
    return {"kind": "wake", "batches": batches, "why": f"{sum(len(b['packages']) for b in batches)} new package(s)"}


def _closes(bars: Sequence[dict], cutoff: datetime, period_s: int) -> List[Tuple[int, float]]:
    """(open time, close) of the bars that CLOSED at or before ``cutoff`` (open + period <= cutoff), oldest first."""
    cut = cutoff.timestamp()
    out = [(int(b["time"]), float(b["close"])) for b in bars if int(b["time"]) + period_s <= cut]
    return sorted(out)


def btc_slow_regime(btc_4h: Optional[Sequence[dict]], cutoff: datetime) -> Dict[str, Any]:
    """720 h return and the distance to the 1200 h SMA, from 4h closes (180 and 300 bars) closed before the cutoff. The basis is
    named: this is the mean of the last 300 4h closes, not a 1200-bar 1h SMA (the candle route serves at most 1000 bars)."""
    if not btc_4h:
        return {"read_state": "could_not_look", "reason": "no BTCUSDT 4h candles"}
    c = _closes(btc_4h, cutoff, 4 * 3600)
    need = SLOW_SMA_H // 4
    if len(c) < need + 1:
        return {"read_state": "could_not_look", "reason": f"only {len(c)} closed 4h bars; need {need + 1}"}
    last = c[-1][1]
    ret = last / c[-1 - SLOW_RETURN_H // 4][1] - 1.0
    sma = sum(x[1] for x in c[-need:]) / need
    return {"read_state": "read", "basis": "BTCUSDT 4h closes closed before the package's creation; sma = mean of the last 300 4h closes (1200 h)",
            "last_close": last, "ret_720h": round(ret, 6), "sma_1200h": round(sma, 4), "dist_to_sma_1200h": round(last / sma - 1.0, 6)}


def last_bars(bars_1h: Optional[Sequence[dict]], cutoff: datetime) -> Dict[str, Any]:
    if not bars_1h:
        return {"read_state": "could_not_look", "reason": "no 1h candles", "bars": None}
    cut = cutoff.timestamp()
    ok = sorted((b for b in bars_1h if int(b["time"]) + 3600 <= cut), key=lambda b: int(b["time"]))[-BARS_1H:]
    return {"read_state": "read" if len(ok) == BARS_1H else "could_not_look",
            **({} if len(ok) == BARS_1H else {"reason": f"only {len(ok)} closed 1h bars"}),
            "bars": [{k: b[k] for k in ("time", "open", "high", "low", "close", "volume") if k in b} for b in ok]}


def open_book(book_rows: Optional[Sequence[dict]]) -> Dict[str, Any]:
    if book_rows is None:
        return {"read_state": "could_not_look", "items": None}
    return {"read_state": "read", "items": [
        {k: r.get(k) for k in ("strategy_name", "symbol", "direction", "status", "entry", "sl", "tp", "accounts") if k in r}
        for r in book_rows if isinstance(r, dict) and r.get("status") == "open"]}


def build_packet(pkg: Dict[str, Any], now: datetime, bars_1h: Optional[Sequence[dict]],
                 btc_4h: Optional[Sequence[dict]], book_rows: Optional[Sequence[dict]], batch_id: str) -> Dict[str, Any]:
    """ONE review packet. The information cutoff is the package's creation time: no bar after it, no model score after it."""
    cutoff = _ts(pkg["created_at"])
    assert cutoff is not None
    body = {
        "schema": "ml-entry-review-packet/v1", "info_cutoff_at": cutoff.isoformat(), "built_at": now.isoformat(),
        "batch_id": batch_id, "mode": "shadow",
        "package": {k: pkg[k] for k in ("order_package_id", "symbol", "direction", "entry", "sl", "tp", "created_at", "decision_bar", "status")},
        "leg": STRATEGY, "model": pkg["model"],
        "risk": {"r_unit": pkg["model"].get("risk_per_unit"), "note": "entry/sl/tp are the package's own values; r_unit is the model's declared signal-time risk"},
        "btc_slow_regime": btc_slow_regime(btc_4h, cutoff), "bars_1h": last_bars(bars_1h, cutoff),
        "open_book": dict(open_book(book_rows), note="the book at build time (minutes after creation), not at the cutoff"),
        "reviewer_instructions": "Write ONE row: verdict allow|veto, confidence 0-1, a one-line reason. SHADOW: the order is already placed; nothing you write changes it.",
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    sha = hashlib.sha256(raw).hexdigest()
    rid = f"MER-{cutoff.strftime('%Y%m%dT%H%MZ')}-{pkg['order_package_id'][:24]}"
    return {**body, "review_id": rid, "packet_sha": sha}


def packet_files(packet: Dict[str, Any]) -> List[Tuple[str, bytes]]:
    return [(f"{PACKETS_DIR}/{packet['review_id']}.json", (json.dumps(packet, indent=1, sort_keys=True, default=str) + "\n").encode())]


def receipt_file(batch: Dict[str, Any], packets: List[Dict[str, Any]], now: datetime) -> Tuple[str, bytes]:
    doc = {"schema": "ml-entry-review-receipt/v1", "batch_id": batch["batch_id"], "bar": batch["bar"], "built_at": now.isoformat(),
           "packages": [{"order_package_id": p["package"]["order_package_id"], "review_id": p["review_id"],
                         "packet_sha": p["packet_sha"]} for p in packets]}
    name = batch["batch_id"].replace(":", "").replace("+", "").replace("#", "-")
    return f"{RECEIPTS_DIR}/{name}.json", (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()


ROW_FIELDS = ("review_id", "packet_sha", "verdict", "confidence", "reason")


def check_rows(lines: Sequence[str]) -> List[str]:
    """Schema check for the reviewer's append-only rows file. Returns problems (empty = valid)."""
    problems: List[str] = []
    seen = set()
    for n, ln in enumerate(lines, 1):
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except ValueError:
            problems.append(f"line {n}: not JSON")
            continue
        if not isinstance(r, dict):
            problems.append(f"line {n}: not an object")
            continue
        for f in ROW_FIELDS:
            if f not in r:
                problems.append(f"line {n}: missing {f}")
        if r.get("verdict") not in ("allow", "veto"):
            problems.append(f"line {n}: verdict must be allow|veto")
        c = r.get("confidence")
        if not isinstance(c, (int, float)) or isinstance(c, bool) or not 0 <= c <= 1 or (isinstance(c, float) and math.isnan(c)):
            problems.append(f"line {n}: confidence must be a number in [0, 1]")
        if not str(r.get("reason") or "").strip() or "\n" in str(r.get("reason")):
            problems.append(f"line {n}: reason must be one non-empty line")
        if r.get("review_id") in seen:
            problems.append(f"line {n}: duplicate review_id {r.get('review_id')}")
        seen.add(r.get("review_id"))
    return problems


def render(plan_doc: Dict[str, Any], built: Dict[str, List[Dict[str, Any]]], commit: Optional[str], now: datetime, run_url: str = "") -> str:
    marker = {"kind": "wake", "posted_at": now.isoformat(), "bar": None, "batch_id": None, "package_ids": [], "commit": commit}
    lines = ["**ml-entry-review-wake (SHADOW pilot, no gate)**: new ml_entry packages to review. Manager: forward this to DESK-OPS "
             "(no new session per wake). DESK-OPS: for each packet write ONE row `{review_id, packet_sha, verdict allow|veto, confidence 0-1, "
             f"reason (one line)}}` to `{BASE_DIR}/<date>.jsonl` on branch `{BRANCH}` (append-only, no PR). "
             "The orders are already placed; nothing you write changes them.", ""]
    markers = []
    for b in plan_doc["batches"]:
        pk = built.get(b["batch_id"]) or []
        if not pk:
            continue
        m = dict(marker, bar=b["bar"], batch_id=b["batch_id"], package_ids=[p["package"]["order_package_id"] for p in pk])
        markers.append(m)
        lines.append(f"**Batch `{b['batch_id']}`** ({len(pk)} package(s)), packets on `{BRANCH}` at commit `{str(commit)[:10]}`:")
        for p in pk:
            pkg = p["package"]
            lines.append(f"- `{p['review_id']}` {pkg['symbol']} {pkg['direction']} entry {pkg['entry']} sl {pkg['sl']} tp {pkg['tp']} "
                         f"(p_long {p['model'].get('p_long')}, p_short {p['model'].get('p_short')}); sha `{p['packet_sha'][:12]}`; "
                         f"path `{PACKETS_DIR}/{p['review_id']}.json`")
        lines.append("")
    if run_url:
        lines += [f"Run: {run_url}", ""]
    lines += [f"<!-- {MARKER} {json.dumps(m, separators=(',', ':'))} -->" for m in markers]
    lines += ["", "---", "_Generated by [Claude Code](https://claude.ai/code)_"]
    return "\n".join(lines)


def render_flag(state: str, why: str, now: datetime, run_url: str = "") -> str:
    m = {"kind": "flag", "state": state, "posted_at": now.isoformat()}
    return "\n".join([f"**ml-entry-review-wake: {state}**: {why}. NO review wake was posted for the affected packages (shadow pilot, "
                      "nothing about any order changed); the next 5-minute run retries.", "", *([f"Run: {run_url}", ""] if run_url else []),
                      f"<!-- {MARKER} {json.dumps(m, separators=(',', ':'))} -->", "", "---", "_Generated by [Claude Code](https://claude.ai/code)_"])


def flag_due(posted: List[dict], state: str, now: datetime) -> bool:
    for m in posted:
        t = _ts(m.get("posted_at"))
        if m.get("kind") == "flag" and m.get("state") == state and t and now - t < timedelta(minutes=FLAG_COOLDOWN_MIN):
            return False
    return True


# ---------------------------------------------------------------- IO
def http_json(method: str, url: str, body: Optional[bytes], auth: str) -> Tuple[Optional[int], Any]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": auth, "Accept": "application/vnd.github+json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except Exception as exc:  # noqa: BLE001
        return None, {"_error": f"{type(exc).__name__}: {exc}"}


def commit_files(files: List[Tuple[str, bytes]], message: str, auth: str, http: Http = http_json) -> Tuple[Optional[str], Optional[int]]:
    """ONE fast-forward commit of ``files`` onto ``records`` through the git data API (never forced; a 422 re-reads the tip and retries)."""
    base = f"{API}/repos/{REPO}/git"
    code: Optional[int] = None
    for _ in range(4):
        code, ref = http("GET", f"{base}/ref/heads/{BRANCH}", None, auth)
        if code != 200 or not isinstance(ref, dict):
            return None, code
        head = ref["object"]["sha"]
        code, cm = http("GET", f"{base}/commits/{head}", None, auth)
        if code != 200 or not isinstance(cm, dict):
            return None, code
        entries = []
        for rel, data in files:
            code, blob = http("POST", f"{base}/blobs", json.dumps({"content": base64.b64encode(data).decode(), "encoding": "base64"}).encode(), auth)
            if code != 201 or not isinstance(blob, dict):
                return None, code
            entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        code, tree = http("POST", f"{base}/trees", json.dumps({"base_tree": cm["tree"]["sha"], "tree": entries}).encode(), auth)
        if code != 201 or not isinstance(tree, dict):
            return None, code
        code, new = http("POST", f"{base}/commits", json.dumps({"message": message, "tree": tree["sha"], "parents": [head]}).encode(), auth)
        if code != 201 or not isinstance(new, dict):
            return None, code
        code, _p = http("PATCH", f"{base}/refs/heads/{BRANCH}", json.dumps({"sha": new["sha"], "force": False}).encode(), auth)
        if code == 200:
            return new["sha"], None
        if code != 422:
            return None, code
    return None, code


def _gh(args: List[str]) -> Optional[str]:
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def read_posted(repo: str, pr: int) -> Optional[List[dict]]:
    out = _gh(["api", "--paginate", f"repos/{repo}/issues/{pr}/comments?per_page=100", "--jq",
               f'.[] | select(.body | contains("<!-- {MARKER} ")) | {{body: .body}}'])
    if out is None:
        return None
    return parse_markers([json.loads(x) for x in out.splitlines() if x.strip()])


def _diag(path: str) -> Any:
    r = subprocess.run(["bash", str(FETCH), path], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    t = r.stdout
    i = min([x for x in (t.find("["), t.find("{")) if x >= 0] or [0])
    try:
        return json.JSONDecoder().raw_decode(t[i:])[0]
    except ValueError:
        return None


def _candles(symbol: str, interval: str, limit: int) -> Optional[List[dict]]:
    import urllib.request

    try:
        with urllib.request.urlopen(f"https://ict-bot.duckdns.org/api/bot/candles?symbol={symbol}&interval={interval}&limit={limit}", timeout=30) as r:
            return (json.loads(r.read()) or {}).get("candles") or None
    except Exception:  # noqa: BLE001  # named in the packet as could_not_look
        return None


def _book() -> Optional[List[dict]]:
    try:
        from live_review_packet import collect
        from desk_scan_packet import system_book_from_snapshot, system_book_read_errors

        snap = collect(max_pages=1)
        return None if system_book_read_errors(snap) else system_book_from_snapshot(snap)
    except Exception:  # noqa: BLE001
        return None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="land packets + post the comment (default: print only)")
    ap.add_argument("--from-file", help="evaluate a saved order_packages payload instead of fetching")
    ap.add_argument("--pr", type=int, default=None, help="default: research_watchdog.yaml ops_flags.pr_number")
    ap.add_argument("--check-rows", help="validate a reviewer rows file (jsonl) and exit")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if a.check_rows:
        probs = check_rows(Path(a.check_rows).read_text().splitlines())
        print("\n".join(probs) if probs else "ml-entry-review rows: OK")
        return 1 if probs else 0
    pr = a.pr or ops_flags_pr()
    now = datetime.now(timezone.utc)
    run_url = os.environ.get("RUN_URL", "")
    posted = read_posted(REPO, pr) if a.live else []
    if posted is None:
        print(f"::error::cannot read ops-flags PR #{pr} comments: dedupe unknown, not posting", file=sys.stderr)
        return 1

    def flag(state: str, why: str) -> int:
        print(f"ml-entry-review-wake: {state}: {why}")
        if a.live and flag_due(posted, state, now):
            if _gh(["pr", "comment", str(pr), "--repo", REPO, "--body", render_flag(state, why, now, run_url)]) is None:
                print("::error::posting the ops-flags comment failed", file=sys.stderr)
        return 0

    rows = json.loads(Path(a.from_file).read_text()) if a.from_file else _diag("/api/diag/journal?table=order_packages&limit=400")
    if rows is None:
        return flag("could_not_look", "the order_packages read failed")
    p = plan(ml_entry_packages(rows, now), posted, now)
    print(f"ml-entry-review-wake: {p['kind']}: {p['why']}")
    if p["kind"] == "quiet":
        return 0
    if not a.live:
        for b in p["batches"]:
            print(f"  would post {b['batch_id']}: {[x['symbol'] for x in b['packages']]}")
        return 0
    btc = _candles("BTCUSDT", "4h", 1000)
    book = _book()
    built: Dict[str, List[Dict[str, Any]]] = {}
    files: List[Tuple[str, bytes]] = []
    for b in p["batches"]:
        pk = []
        for x in b["packages"]:
            try:
                pk.append(build_packet(x, now, _candles(x["symbol"], "1h", 200), btc, book, b["batch_id"]))
            except Exception as exc:  # noqa: BLE001
                return flag("could_not_build", f"{x['order_package_id']}: {type(exc).__name__}: {str(exc)[:120]}")
        built[b["batch_id"]] = pk
        for pkt in pk:
            files += packet_files(pkt)
        files.append(receipt_file(b, pk, now))
    token = os.environ.get("EVIDENCE_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    sha, code = commit_files(files, f"ml-entry-review: packets for {', '.join(b['batch_id'] for b in p['batches'])} (machine, shadow)", f"token {token}")
    if not sha:
        return flag("could_not_commit", f"the packets did not land on {BRANCH} (http {code})")
    body = render(p, built, sha, now, run_url)
    print(body)
    if _gh(["pr", "comment", str(pr), "--repo", REPO, "--body", body]) is None:
        print("::error::posting the ops-flags comment failed", file=sys.stderr)
        return 1
    return 0


def _self_test() -> int:
    ok = True

    def expect(name: str, cond: bool) -> None:
        nonlocal ok
        ok = ok and bool(cond)
        print(("  PASS  " if cond else "  FAIL  ") + name)

    now = datetime(2026, 12, 3, 14, 10, tzinfo=timezone.utc)

    def row(i: str, sym: str, mins_ago: int, bar: str = "2026-12-03T12:00:00+00:00", strat: str = "ml_entry") -> dict:
        t = (now - timedelta(minutes=mins_ago)).isoformat()
        return {"order_package_id": i, "strategy_name": strat, "symbol": sym, "direction": "long", "entry": 100.0, "sl": 99.0, "tp": 103.0,
                "created_at": t, "status": "emitted",
                "signal_logic": json.dumps({"model_id": "m", "decision_bar": bar, "p_long": 0.2, "p_short": -0.1, "tau": 0.1, "risk_per_unit": 1.0})}

    pk = ml_entry_packages([row("a", "ETHUSDT", 6), row("b", "SOLUSDT", 5), row("x", "ETHUSDT", 6, strat="e4_oi_shock_1h"),
                            row("old", "ETHUSDT", 60 * 9)], now)
    expect("only ml_entry packages inside the look-back are read", [p["order_package_id"] for p in pk] == ["a", "b"])
    pre = ml_entry_packages([row("early", "ETHUSDT", 60 * 3)], now)      # created 11:10Z, before PILOT_START (12:15Z)
    expect("a package created before PILOT_START is never reviewed", pre == [])
    expect("PILOT_START is 12:15Z: the 12:00-bar batch (reviewed and closed live at 12:08Z) is not a shadow sample",
           PILOT_START.isoformat() == "2026-12-03T12:15:00+00:00")
    expect("a batch whose newest package is >= the settle is posted as <bar>#1",
           plan(pk, [], now)["kind"] == "wake" and plan(pk, [], now)["batches"][0]["batch_id"].endswith("#1"))
    young = ml_entry_packages([row("a", "ETHUSDT", 6), row("b", "SOLUSDT", 1)], now)
    expect("...and is held while the newest package is inside the settle", plan(young, [], now)["kind"] == "quiet")
    posted = [{"kind": "wake", "bar": "2026-12-03T12:00:00+00:00", "package_ids": ["a", "b"]}]
    expect("dedupe: packages named by a posted marker are never posted again", plan(pk, posted, now)["kind"] == "quiet")
    late = ml_entry_packages([row("a", "ETHUSDT", 6), row("b", "SOLUSDT", 5), row("c", "ADAUSDT", 4)], now)
    pl = plan(late, posted, now)
    expect("a late package forms batch #2 of the same bar", pl["kind"] == "wake" and pl["batches"][0]["batch_id"].endswith("#2")
           and [p["order_package_id"] for p in pl["batches"][0]["packages"]] == ["c"])
    # packets: the information cutoff is the creation time
    cutoff = _ts(pk[0]["created_at"])
    t0 = int(cutoff.timestamp()) // 3600 * 3600
    bars = [{"time": t0 - 3600 * k, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1} for k in range(0, 80)]
    packet = build_packet(pk[0], now, bars, None, [{"status": "open", "strategy_name": "x", "symbol": "S"}], "B#1")
    tms = [b["time"] for b in packet["bars_1h"]["bars"]]
    expect("48 closed 1h bars, none that closes after the cutoff", len(tms) == 48 and max(tms) + 3600 <= cutoff.timestamp())
    expect("the unread BTC regime is could_not_look, never 0", packet["btc_slow_regime"]["read_state"] == "could_not_look")
    b4 = [{"time": 1_700_000_000 + 14400 * k, "open": 1, "high": 1, "low": 1, "close": 100.0 + k * 0.1, "volume": 1} for k in range(400)]
    reg = btc_slow_regime(b4, datetime.fromtimestamp(1_700_000_000 + 14400 * 400, timezone.utc))
    expect("BTC slow regime = 720 h return and distance to the 1200 h SMA (4h basis, named)",
           reg["read_state"] == "read" and reg["ret_720h"] > 0 and reg["dist_to_sma_1200h"] > 0 and "300 4h closes" in reg["basis"])
    again = build_packet(pk[0], now, bars, None, [{"status": "open", "strategy_name": "x", "symbol": "S"}], "B#1")
    expect("review_id and packet_sha are set, and the sha is stable for the same inputs",
           packet["review_id"].startswith("MER-") and len(packet["packet_sha"]) == 64 and packet["packet_sha"] == again["packet_sha"])
    # rows schema
    good = json.dumps({"review_id": "r1", "packet_sha": "s", "verdict": "veto", "confidence": 0.7, "reason": "regime against the side"})
    expect("a valid reviewer row passes", check_rows([good]) == [])
    bad = good.replace('"veto"', '"maybe"').replace("0.7", "1.4").replace("r1", "r2")
    probs = check_rows([good, bad, good])
    expect("a bad verdict, an out-of-range confidence and a duplicate id are each named",
           any("verdict" in x for x in probs) and any("confidence" in x for x in probs) and any("duplicate" in x for x in probs))
    # render + parse round trip, and the flag cooldown
    built = {pl["batches"][0]["batch_id"]: [packet]}
    body = render(pl, built, "c" * 40, now)
    m = parse_markers([{"body": body}])
    expect("the posted marker names the batch and its package ids, and parses back", m and m[0]["batch_id"] == pl["batches"][0]["batch_id"]
           and m[0]["package_ids"] == [packet["package"]["order_package_id"]])
    f = parse_markers([{"body": render_flag("could_not_look", "x", now)}])
    expect("a could_not_* flag is rate-limited per state", not flag_due(f, "could_not_look", now + timedelta(hours=1))
           and flag_due(f, "could_not_look", now + timedelta(hours=7)) and flag_due(f, "could_not_commit", now))
    print("ml_entry_review_wake self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
