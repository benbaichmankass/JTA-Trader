#!/usr/bin/env python3
# wiring: manual-only - an on-demand review instrument run by audit/review lanes (rerun command in its review doc); not a scheduled job
"""Execution / risk / sizing audit, measured from the journal (lane EXECUTION-RISK-SIZING-AUDIT, 2026-12-02).

Read-only. Pulls ``trades``, ``order_packages`` and ``balance_snapshots`` pages from ``/api/diag/journal`` through
``scripts/ops/diag_fetch.sh`` (or reads previously saved pages with ``--from-dir``) and prints, per account, over the
window of trades OPENED in ``[--since, now)``:

* closed n, ΣR, mean R (+SE), 10th / 25th percentile R  -- R on SIGNAL-TIME risk (see below)
* fee R per trade, maker share of fees, venue-net gross vs net R
* sizing efficiency: signal-time risk / (account risk_pct x balance at entry)
* refusal tokens (rejected / exchange_rejected rows) by reason
* hourly open risk as % of equity, gross notional / equity, directional share (|Σ signed risk| / Σ risk)

R BASIS. ``trades.stop_loss`` and ``order_packages.sl`` are overwritten as stops trail or ratchet, so R built on them
is wrong (measured 2026-12-02: 9 of the 12 largest-|R| bybit_1 closes shrink >10x when re-based). Signal-time risk is
``order_packages.meta.risk_per_unit`` x qty x contract value. Rows without it are counted as ``no_risk`` and excluded.

Prints RATIOS only -- never a balance or an account dollar figure (public repo).
Provenance: every number is MEASURED from the journal rows named; a missing value prints as "—".
"""
from __future__ import annotations

import argparse
import bisect
import collections
import datetime as dt
import json
import math
import pathlib
import re
import statistics as st
import subprocess
import sys


ROOT = pathlib.Path(__file__).resolve().parents[2]
DASH = "—"


def _fetch(table: str, pages: int, save: pathlib.Path | None) -> list[dict]:
    out: list[dict] = []
    for i in range(pages):
        res = subprocess.run([str(ROOT / "scripts/ops/diag_fetch.sh"), f"journal?table={table}&limit=1000&offset={i * 1000}"],
                             capture_output=True, text=True, check=True)
        rows = json.loads(res.stdout)
        if save:
            (save / f"{table}_{i}.json").write_text(res.stdout)
        out += rows
        if len(rows) < 1000:
            break
    return out


def _load(d: pathlib.Path, table: str) -> list[dict]:
    rows: list[dict] = []
    for p in sorted(d.glob(f"{table}_[0-9]*.json")):
        rows += json.loads(p.read_text())
    return rows


def _j(v):
    if isinstance(v, dict):
        return v
    try:
        return json.loads(v or "{}")
    except (TypeError, ValueError):
        return {}


def _q(v, p):
    v = sorted(v)
    return v[int(p * (len(v) - 1))] if v else None


def _f(v, nd=3):
    return DASH if v is None else round(v, nd)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", default="2026-11-02")
    ap.add_argument("--from-dir", type=pathlib.Path, help="read saved <table>_<i>.json pages instead of fetching")
    ap.add_argument("--save-dir", type=pathlib.Path, help="save fetched pages here")
    ap.add_argument("--pages", type=int, default=5)
    a = ap.parse_args()
    if a.from_dir:
        trades, pkgs, bals = (_load(a.from_dir, t) for t in ("trades", "order_packages", "balance_snapshots"))
    else:
        if a.save_dir:
            a.save_dir.mkdir(parents=True, exist_ok=True)
        trades = _fetch("trades", a.pages, a.save_dir)
        pkgs = _fetch("order_packages", a.pages, a.save_dir)
        bals = _fetch("balance_snapshots", a.pages + 3, a.save_dir)
    sys.path.insert(0, str(ROOT))
    from src.config.accounts_loader import load_accounts_dict  # the canonical loader (canonical-config-loaders guard)
    accts = load_accounts_dict(ROOT / "config/accounts.yaml")
    pk = {p["order_package_id"]: p for p in pkgs}
    bal = collections.defaultdict(list)
    for b in bals:
        if b.get("balance") and b.get("api_ok"):
            bal[b["account_id"]].append((b["ts"], float(b["balance"])))
    for k in bal:
        bal[k].sort()

    def bal_at(acct, ts):
        rows = bal.get(acct)
        if not rows:
            return None
        i = bisect.bisect_right([t for t, _ in rows], ts)
        return rows[max(0, i - 1)][1]

    win = list({x["id"]: x for x in trades if (x.get("timestamp") or "") >= a.since and not x.get("is_backtest")}.values())

    def risk(x):
        m = _j((pk.get(x.get("order_package_id")) or {}).get("meta"))
        rpu, qty = m.get("risk_per_unit"), x.get("position_size")
        cv = float(_j(x.get("notes")).get("contract_value_usd") or 1.0)
        return float(rpu) * qty * cv if rpu and qty else None

    report: dict = {"window": {"opened_since": a.since, "n_rows": len(win)}, "accounts": {}}
    by = collections.defaultdict(list)
    for x in win:
        by[x["account_id"]].append(x)
    for acct, rows in sorted(by.items()):
        d = collections.defaultdict(list)
        refusals = collections.Counter()
        rp = ((accts.get(acct) or {}).get("risk") or {}).get("risk_pct")
        for x in rows:
            if x["status"] in ("rejected", "exchange_rejected"):
                reason = _j(x.get("notes")).get("reason") or (x.get("entry_reason") or "")[:60]
                refusals[re.sub(r"[\d.]+", "#", str(reason))[:70]] += 1
                continue
            if x["status"] != "closed" or x.get("pnl") is None:
                continue
            rk = risk(x)
            if not rk:
                d["no_risk"].append(x["id"])
                continue
            fee = (x.get("fee_taker_usd") or 0) + (x.get("fee_maker_usd") or 0)
            pnl = float(x["pnl"])
            d["R"].append(pnl / rk)
            d["feeR"].append(fee / rk)
            d["fee"].append(fee)
            d["maker"].append(x.get("fee_maker_usd") or 0)
            if x.get("pnl_basis") == "venue_net":
                d["gross"].append((pnl + fee + (x.get("funding_paid_usd") or 0)) / rk)
                d["net"].append(pnl / rk)
            b = bal_at(acct, x["timestamp"])
            if rp and b:
                d["eff"].append(rk / (rp * b))
        n = len(d["R"])
        # hourly utilization over the span the balance snapshots cover
        util = {}
        live = [x for x in rows if x["status"] in ("closed", "open") and x.get("position_size") and x.get("entry_price")]
        if bal.get(acct) and live:
            t = max(dt.datetime.fromisoformat(bal[acct][0][0]), dt.datetime.fromisoformat(a.since + "T00:00:00+00:00"))
            end = dt.datetime.now(dt.timezone.utc)
            ork, nt, ds, flat, hours = [], [], [], 0, 0
            while t < end:
                ts = t.isoformat()
                op = [x for x in live if x["timestamp"] <= ts and (x.get("closed_at") or "9999") > ts]
                b = bal_at(acct, ts)
                if b:
                    hours += 1
                    rr = [risk(x) or 0 for x in op]
                    flat += not op
                    ork.append(sum(rr) / b * 100)
                    nt.append(sum(abs(x["entry_price"] * x["position_size"] * float(_j(x.get("notes")).get("contract_value_usd") or 1)) for x in op) / b)
                    if sum(rr):
                        ds.append(abs(sum((1 if x["direction"] == "long" else -1) * (risk(x) or 0) for x in op)) / sum(rr))
                t += dt.timedelta(hours=1)
            util = {"hours": hours, "flat_hours": flat, "open_risk_pct_eq_med": _f(_q(ork, .5), 2), "p90": _f(_q(ork, .9), 2),
                    "max": _f(max(ork) if ork else None, 2), "gross_notional_over_eq_med": _f(_q(nt, .5), 2),
                    "gross_notional_p90": _f(_q(nt, .9), 2), "directional_share_med": _f(_q(ds, .5), 2)}
        tf = sum(d["fee"])
        report["accounts"][acct] = {
            "closed_n": n, "no_risk_n": len(d["no_risk"]),
            "sum_R": _f(sum(d["R"]) if n else None, 2), "mean_R": _f(st.mean(d["R"]) if n else None),
            "se_R": _f(st.stdev(d["R"]) / math.sqrt(n) if n > 1 else None), "p10_R": _f(_q(d["R"], .1)), "p25_R": _f(_q(d["R"], .25)),
            "fee_R_per_trade": _f(st.mean(d["feeR"]) if n else None), "maker_share_of_fees": _f(sum(d["maker"]) / tf if tf else None),
            "venue_net_n": len(d["net"]), "gross_R": _f(st.mean(d["gross"]) if d["gross"] else None),
            "net_R": _f(st.mean(d["net"]) if d["net"] else None),
            "sizing_efficiency_med": _f(_q(d["eff"], .5)), "sizing_efficiency_p10": _f(_q(d["eff"], .1)), "sizing_n": len(d["eff"]),
            "refusals_n": sum(refusals.values()), "refusals_top": refusals.most_common(6), "utilization": util,
        }
    json.dump(report, sys.stdout, indent=1, default=str)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
