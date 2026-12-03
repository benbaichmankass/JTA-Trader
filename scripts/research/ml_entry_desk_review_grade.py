#!/usr/bin/env python3
# wiring: manual-only - run by the manager/DESK-OPS to read the ml_entry desk-review shadow pilot once enough shadow rows exist (row ML-ENTRY-DESK-REVIEW-GRADE); a scheduled run is added when the pilot has accrued rows
"""Grader for the ml_entry desk-review SHADOW pilot (row ML-ENTRY-DESK-REVIEW-GRADE).

Joins each shadow row (``comms/desk/ml_entry_shadow/<date>.jsonl`` on branch ``records``: review_id, packet_sha, verdict allow|veto,
confidence, reason) to its package's realised net R once the package has closed on ``bybit_2``, plus a modelled DELAY COST, and
applies the rule that was written on the rows BEFORE the first wake (manager 12-03a, operator 2026-12-03 "Set up the shadow pilot").

POPULATION: closed ``ml_entry`` packages on ``bybit_2`` that have a shadow row (the bybit_portfolio mirror is identical, so it is
not an independent sample and is not counted).

REALISED R = the closed trade's ``pnl`` (venue-measured where the journal carries it; USD, already net of the fees the venue
reports) / (the package's declared signal-time risk per unit x the trade's ``position_size``). The declared risk is the model's
``risk_per_unit`` carried in the review packet, so it is the same 1R the model was scored on.

DELAY COST (R) = side x (price 5 minutes after creation - package entry) / risk_per_unit, side = +1 long, -1 short: what it would
have cost to enter 5 minutes later (positive = a worse fill, negative = a better one). Every package would have been delayed
by a hold-then-release check, so ``adj_R = realised R - delay cost`` for BOTH groups. A package whose price 5 minutes later could not
be read has no ``adj_R`` and is left out, named in ``excluded`` (never counted as 0).

RULE (pre-registered; do not edit without a new registration):
  PASS: >= 20 vetoed AND >= 20 allowed AND mean(allowed) - mean(vetoed) >= +0.30 R AND Welch t >= 2.0 AND mean(vetoed adj_R) < 0.
  FAIL: both floors met AND (diff + 2 se < +0.10 R OR mean(vetoed adj_R) >= 0).
  Otherwise INDETERMINATE (keep accruing, no deadline).
A PASS does NOT turn anything on: it lets the manager propose a real hold-then-release check (release on timeout, never halts) to the
operator, whose explicit OK that gate needs.

Run: ``python3 scripts/research/ml_entry_desk_review_grade.py [--records-ref origin/records] [--out grade.json] [--self-test]``.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
BASE = "comms/desk/ml_entry_shadow"
ACCOUNT = "bybit_2"
STRATEGY = "ml_entry"
N_FLOOR = 20
DIFF_PASS = 0.30
T_PASS = 2.0
DIFF_FAIL_BOUND = 0.10
DELAY_MIN = 5


def _ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def mean_sd(xs: Sequence[float]) -> Tuple[float, float]:
    n = len(xs)
    m = sum(xs) / n
    v = sum((x - m) ** 2 for x in xs) / (n - 1) if n > 1 else 0.0
    return m, math.sqrt(v)


def realised_r(trade: Dict[str, Any], risk_per_unit: Any) -> Optional[float]:
    try:
        pnl, qty, r = float(trade["pnl"]), float(trade["position_size"]), float(risk_per_unit)
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(pnl) and qty > 0 and r > 0):
        return None
    return pnl / (r * qty)


def delay_cost_r(packet: Dict[str, Any], price_after: Optional[float]) -> Optional[float]:
    """Positive = entering DELAY_MIN minutes later would have been worse, in R. None when the later price was not read."""
    pkg = packet.get("package") or {}
    try:
        entry, r = float(pkg["entry"]), float((packet.get("model") or {})["risk_per_unit"])
    except (KeyError, TypeError, ValueError):
        return None
    side = 1.0 if str(pkg.get("direction")).lower() == "long" else -1.0 if str(pkg.get("direction")).lower() == "short" else None
    if side is None or price_after is None or r <= 0:
        return None
    return side * (float(price_after) - entry) / r


def grade(rows: Sequence[Dict[str, Any]], packets: Dict[str, Dict[str, Any]], trades: Sequence[Dict[str, Any]],
          price_after: Callable[[Dict[str, Any]], Optional[float]]) -> Dict[str, Any]:
    """Pure. ``rows``: shadow rows; ``packets``: review_id -> packet; ``trades``: journal trades (any account);
    ``price_after(packet)``: the price DELAY_MIN minutes after the package's creation, or None."""
    by_pkg: Dict[str, Dict[str, Any]] = {}
    for t in trades:
        if t.get("account_id") == ACCOUNT and t.get("strategy_name") == STRATEGY and t.get("status") == "closed" and t.get("order_package_id"):
            by_pkg.setdefault(str(t["order_package_id"]), t)
    seen: Dict[str, Dict[str, Any]] = {}
    excluded: Dict[str, str] = {}
    dup = 0
    for r in rows:
        rid = r.get("review_id")
        pk = packets.get(rid)
        if not pk:
            excluded[str(rid)] = "no committed packet for this review_id"
            continue
        if r.get("verdict") not in ("allow", "veto"):
            excluded[str(rid)] = "verdict is not allow|veto"
            continue
        if r.get("packet_sha") != pk.get("packet_sha"):
            excluded[str(rid)] = "packet_sha does not match the committed packet"
            continue
        pid = (pk.get("package") or {}).get("order_package_id")
        if pid in seen:
            dup += 1
            continue                       # one row per package: the first one stands
        seen[pid] = {"row": r, "packet": pk}
    allowed: List[float] = []
    vetoed: List[float] = []
    detail: List[Dict[str, Any]] = []
    open_n = 0
    for pid, x in seen.items():
        t = by_pkg.get(pid)
        if t is None:
            open_n += 1
            continue
        rr = realised_r(t, (x["packet"].get("model") or {}).get("risk_per_unit"))
        dc = delay_cost_r(x["packet"], price_after(x["packet"]))
        if rr is None or dc is None:
            excluded[x["row"]["review_id"]] = "realised R or the 5-minute price could not be read"
            continue
        adj = rr - dc
        (vetoed if x["row"]["verdict"] == "veto" else allowed).append(adj)
        detail.append({"review_id": x["row"]["review_id"], "package": pid, "verdict": x["row"]["verdict"], "realised_r": round(rr, 4),
                       "delay_cost_r": round(dc, 4), "adj_r": round(adj, 4)})
    out: Dict[str, Any] = {
        "schema": "ml-entry-desk-review-grade/v1",
        "population": f"closed {STRATEGY} packages on {ACCOUNT} with a shadow row (one row per package; the bybit_portfolio mirror is not independent)",
        "rows_read": len(rows), "packages_with_row": len(seen), "still_open_or_unclosed": open_n, "duplicate_rows_ignored": dup,
        "excluded": excluded, "n_allowed": len(allowed), "n_vetoed": len(vetoed), "detail": detail,
        "rule": f"PASS: n>={N_FLOOR} each, diff>=+{DIFF_PASS}, t>={T_PASS}, mean(vetoed adj_R)<0 | FAIL: floors met and (diff+2se<{DIFF_FAIL_BOUND} or mean(vetoed)>=0) | else INDETERMINATE",
    }
    floors = len(allowed) >= N_FLOOR and len(vetoed) >= N_FLOOR
    if len(allowed) >= 2 and len(vetoed) >= 2:
        ma, sa = mean_sd(allowed)
        mv, sv = mean_sd(vetoed)
        diff = ma - mv
        se = math.sqrt(sa ** 2 / len(allowed) + sv ** 2 / len(vetoed))
        t = diff / se if se > 0 else (math.inf if diff > 0 else 0.0)
        out.update({"mean_allowed_adj_r": round(ma, 4), "mean_vetoed_adj_r": round(mv, 4), "diff": round(diff, 4),
                    "se": round(se, 4), "t": round(t, 3) if math.isfinite(t) else "inf"})
        if floors and diff >= DIFF_PASS and t >= T_PASS and mv < 0:
            out["verdict"] = "PASS"
        elif floors and (diff + 2 * se < DIFF_FAIL_BOUND or mv >= 0):
            out["verdict"] = "FAIL"
        else:
            out["verdict"] = "INDETERMINATE"
    else:
        out["verdict"] = "INDETERMINATE"
    out["floors_met"] = floors
    if out["verdict"] == "PASS":
        out["next"] = "the manager may PROPOSE a hold-then-release check to the operator; it needs the operator's explicit OK and is not implied by this grade"
    return out


# ----------------------------------------------------------------- IO
def _git(args: List[str]) -> Optional[str]:
    r = subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def read_records(ref: str) -> Tuple[List[dict], Dict[str, dict]]:
    names = _git(["ls-tree", "-r", "--name-only", ref, BASE])
    if names is None:
        raise SystemExit(f"could_not_look: git ls-tree {ref} {BASE} failed (git fetch origin records first)")
    rows: List[dict] = []
    packets: Dict[str, dict] = {}
    for p in names.splitlines():
        body = _git(["show", f"{ref}:{p}"])
        if body is None:
            continue
        if p.startswith(f"{BASE}/packets/") and p.endswith(".json"):
            try:
                d = json.loads(body)
                packets[d["review_id"]] = d
            except (ValueError, KeyError):
                pass
        elif p.endswith(".jsonl") and "/packets/" not in p and "/receipts/" not in p:
            for ln in body.splitlines():
                if ln.strip():
                    try:
                        rows.append(json.loads(ln))
                    except ValueError:
                        pass
    return rows, packets


def read_trades() -> List[dict]:
    out: List[dict] = []
    for off in (0, 1000, 2000):
        r = subprocess.run(["bash", str(ROOT / "scripts/ops/diag_fetch.sh"), f"/api/diag/journal?table=trades&limit=1000&offset={off}"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            break
        t = r.stdout
        i = t.find("[")
        try:
            page = json.JSONDecoder().raw_decode(t[i:])[0]
        except ValueError:
            break
        page = page if isinstance(page, list) else page.get("rows", [])
        out += page
        if len(page) < 1000:
            break
    return out


def price_after_from_api(packet: Dict[str, Any]) -> Optional[float]:
    import urllib.request

    pkg = packet.get("package") or {}
    c0 = _ts(pkg.get("created_at"))
    if c0 is None:
        return None
    try:
        with urllib.request.urlopen(f"https://ict-bot.duckdns.org/api/bot/candles?symbol={pkg['symbol']}&interval=5m&limit=1000", timeout=30) as r:
            bars = (json.loads(r.read()) or {}).get("candles") or []
    except (OSError, ValueError) as exc:  # network / HTTP / bad JSON: the price stays unread and the package is excluded, named
        print(f"could_not_look: 5m candles for {pkg.get('symbol')}: {type(exc).__name__}: {str(exc)[:100]}", file=sys.stderr)
        return None
    target = (c0 + timedelta(minutes=DELAY_MIN)).timestamp()
    for b in sorted(bars, key=lambda b: int(b["time"])):
        if int(b["time"]) <= target < int(b["time"]) + 300:
            return float(b["open"]) if abs(int(b["time"]) - target) < 1 else float(b["close"])
    return None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--records-ref", default="origin/records")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    rows, packets = read_records(a.records_ref)
    res = grade(rows, packets, read_trades(), price_after_from_api)
    text = json.dumps(res, indent=1, sort_keys=True) + "\n"
    if a.out:
        a.out.write_text(text)
    print(text)
    return 0


def _self_test() -> int:
    ok = True

    def expect(name: str, cond: bool) -> None:
        nonlocal ok
        ok = ok and bool(cond)
        print(("  PASS  " if cond else "  FAIL  ") + name)

    def mk(i: int, verdict: str, adj_target: float, side: str = "long"):
        pid, rid = f"pkg-{i}", f"R{i}"
        pk = {"review_id": rid, "packet_sha": f"s{i}", "package": {"order_package_id": pid, "entry": 100.0, "direction": side,
                                                                  "symbol": "ETHUSDT", "created_at": "2026-12-03T00:00:00+00:00"},
              "model": {"risk_per_unit": 1.0}}
        tr = {"order_package_id": pid, "account_id": ACCOUNT, "strategy_name": STRATEGY, "status": "closed", "pnl": adj_target, "position_size": 1.0}
        return {"review_id": rid, "packet_sha": f"s{i}", "verdict": verdict}, pk, tr

    def run(allow_vals, veto_vals, price=100.0):
        rows, pks, trs = [], {}, []
        for i, v in enumerate(list(allow_vals) + list(veto_vals)):
            r, p, t = mk(i, "allow" if i < len(allow_vals) else "veto", v)
            rows.append(r)
            pks[r["review_id"]] = p
            trs.append(t)
        return grade(rows, pks, trs, lambda p: price)

    import random
    rnd = random.Random(5)
    noise = lambda n, m: [m + rnd.gauss(0, 0.5) for _ in range(n)]  # noqa: E731
    g = run(noise(30, 0.4), noise(30, -0.3))
    expect("PASS: both floors met, diff >= 0.30, t >= 2, mean(vetoed) < 0", g["verdict"] == "PASS" and g["diff"] >= 0.3 and g["t"] >= 2)
    g = run(noise(30, 0.4), noise(30, 0.35))
    expect("FAIL: floors met and the vetoed mean is not negative (mean(vetoed) >= 0)", g["verdict"] == "FAIL")
    g = run(noise(200, 0.05), noise(200, 0.0))
    expect("FAIL: floors met and diff + 2se < +0.10", g["verdict"] == "FAIL" and g["diff"] + 2 * g["se"] < 0.1)
    g = run(noise(10, 0.5), noise(10, -0.5))
    expect("INDETERMINATE below the floors, whatever the numbers", g["verdict"] == "INDETERMINATE" and not g["floors_met"])
    g = run([0.65, -0.35] * 15, [0.45, -0.55] * 15)           # means +0.15 / -0.05: diff 0.20 < 0.30, diff + 2se ~ 0.46 >= 0.10
    expect("INDETERMINATE: floors met, diff 0.20 (< 0.30) but not low enough to FAIL, mean(vetoed) < 0",
           g["verdict"] == "INDETERMINATE" and g["floors_met"] and abs(g["diff"] - 0.2) < 1e-9)
    # delay cost: a long whose price rose 0.5 R in 5 minutes costs +0.5 R; adj = realised - cost
    g = run([1.0], [], price=100.5)
    expect("delay cost is subtracted from the realised R (long, price +0.5 R in 5 min -> adj = 1.0 - 0.5)", g["detail"][0]["adj_r"] == 0.5)
    r, p, t = mk(1, "allow", 1.0, side="short")
    gs = grade([r], {r["review_id"]: p}, [t], lambda _p: 100.5)
    expect("a short is signed the other way (price +0.5 R against the short = a better delayed fill, cost -0.5)",
           gs["detail"][0]["delay_cost_r"] == -0.5 and gs["detail"][0]["adj_r"] == 1.5)
    # exclusions are named, never counted as 0
    r, p, t = mk(2, "allow", 1.0)
    gx = grade([r, dict(r, review_id="ghost")], {r["review_id"]: p}, [t], lambda _p: None)
    expect("an unreadable 5-minute price excludes the package (named), and a row with no packet is named", len(gx["excluded"]) == 2
           and gx["n_allowed"] == 0)
    r, p, t = mk(3, "veto", 1.0)
    gb = grade([dict(r, packet_sha="WRONG")], {r["review_id"]: p}, [t], lambda _p: 100.0)
    expect("a row whose packet_sha does not match the committed packet is excluded", "packet_sha" in list(gb["excluded"].values())[0])
    gd = grade([r, dict(r)], {r["review_id"]: p}, [t], lambda _p: 100.0)
    expect("one row per package: a duplicate row is ignored and counted", gd["duplicate_rows_ignored"] == 1 and gd["n_vetoed"] == 1)
    other = dict(t, account_id="bybit_portfolio")
    gm = grade([r], {r["review_id"]: p}, [other], lambda _p: 100.0)
    expect("only bybit_2 trades are the population (the mirror is not counted)", gm["n_vetoed"] == 0 and gm["still_open_or_unclosed"] == 1)
    print("ml_entry_desk_review_grade self-test:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
