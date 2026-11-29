#!/usr/bin/env python3
"""PAPER proof of the FRACTIONAL-ETF-EXECUTION client path (this repo's own AlpacaClient code).

Phase ``client`` (needs the US regular session): on the Alpaca PAPER endpoint only,
  1. ``AlpacaClient.place`` with a fractional qty -> expect a SIMPLE DAY market buy + an immediate DAY stop;
  2. read open orders on the symbol -> expect exactly one stop, qty == the fractional qty, tif day;
  3. ``AlpacaClient.place_protective`` (the naked sweep's re-arm) -> expect its own stop replaced by one DAY stop;
  4. ``AlpacaClient.close(symbol, qty)`` (the trade-scoped close the system-held TP uses) -> expect flat, no residual orders.
Refuses to run if the probe symbol already has a position or open orders (the paper account also runs the bot), and in
``finally`` cancels only orders it created and closes only its own qty. Logs an allowlist of fields only (public log).
Design: docs/plans/fractional-etf-execution-design.md.
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
os.environ["ALPACA_ENV"] = "paper"  # never live: the client resolves the host from this

from src.units.accounts.alpaca_client import AlpacaClient  # noqa: E402

SYM = os.environ.get("PROBE_SYMBOL", "SH")
QTY = float(os.environ.get("PROBE_QTY", "0.5"))
KEYS = ("symbol", "side", "type", "time_in_force", "order_class", "qty", "filled_qty", "status", "stop_price",
        "limit_price", "retCode", "retMsg", "fractional", "target", "orderId", "avgPrice", "filledQty")


def show(label, obj):
    def f(o):
        if isinstance(o, list):
            return [f(x) for x in o]
        if isinstance(o, dict):
            return {k: f(v) for k, v in o.items() if k in KEYS or k in ("result", "protection")}
        return o
    print(json.dumps({"step": label, "out": f(obj)}, default=str)[:1500], flush=True)


def open_orders(cli):
    env = cli._request("GET", f"/v2/orders?status=open&symbols={SYM}")
    return env.get("result") or [] if env.get("retCode") == 0 else None


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else "client"
    cli = AlpacaClient(env="paper")
    assert cli.base_url.startswith("https://paper-api."), "refusing: not the paper host"
    if phase != "client":
        sys.exit(f"unknown phase {phase!r}")
    clock = cli.clock() or {}
    print("market is_open:", clock.get("is_open"), flush=True)
    if not clock.get("is_open"):
        sys.exit("refusing: phase client needs the regular session")
    if cli.position_present(SYM) is not False or open_orders(cli):
        sys.exit(f"refusing: {SYM} already has a position or open orders on this account")
    px = (cli.latest_trade(SYM) or {}).get("price")
    if not px:
        sys.exit("no price")
    sl, tp = round(px * 0.97, 2), round(px * 1.03, 2)
    mine, opened, ok = [], False, True
    try:
        out = cli.place({"symbol": SYM, "side": "Buy", "qty": QTY, "sl": sl, "tp": tp})
        show("1 place(fractional)", out)
        opened = out.get("retCode") == 0
        mine.append((out.get("result") or {}).get("orderId"))
        time.sleep(3)
        oo = open_orders(cli) or []
        show("2 open orders after entry", oo)
        ok &= (len(oo) == 1 and oo[0].get("type") == "stop" and oo[0].get("time_in_force") == "day"
               and abs(float(oo[0].get("qty") or 0) - QTY) < 1e-9)
        mine += [o.get("id") for o in oo]
        rp = cli.place_protective({"symbol": SYM, "direction": "long", "qty": QTY, "sl": sl, "tp": tp,
                                   "sibling_qtys": []})
        show("3 place_protective(re-arm)", rp)
        mine.append((rp.get("result") or {}).get("orderId"))
        time.sleep(2)
        oo2 = open_orders(cli) or []
        show("3b open orders after re-arm", oo2)
        ok &= rp.get("retCode") == 0 and len(oo2) == 1 and oo2[0].get("id") != (oo[0].get("id") if oo else None)
        cl = cli.close(SYM, qty=QTY)
        show("4 close(symbol, qty)", cl)
        time.sleep(3)
        flat = cli.position_present(SYM)
        left = open_orders(cli)
        show("4b after close", {"position_present": flat, "open_orders": left})
        ok &= flat is False and left == []
        opened = opened and flat is not False
    finally:
        for oid in [m for m in mine if m]:
            cli._request("DELETE", f"/v2/orders/{oid}")
        if opened:
            cli._request("DELETE", f"/v2/positions/{SYM}?qty={QTY}")
    print("RESULT", "PASS" if ok else "FAIL", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
