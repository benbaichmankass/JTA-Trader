"""NT8-E2E-LIVE-ROUNDTRIP: one real-money MES round trip on NinjaTrader account 1753042 (nt8_live), end to end.

Runbook: docs/runbooks/nt8-e2e-live-roundtrip-2026-12-02.md. Operator approval (relayed by Manager 2026-12-02c):
popup ~06:12Z, verbatim "Run it now (Recommended)" for "BUY 1 MES at market, SL 4 points below, TP 4 points above,
hold at most 5 min, then flatten. Max loss is about $20 plus fees".

Path: VM -> BridgeStore.enqueue_bracket -> laptop bridge (nt8-bridge.ps1 / nt8-exec.ps1) -> NT8. No broker session.
Run ON THE VM from the repo root:  cd /home/ubuntu/ict-trading-bot && <venv>/bin/python nt8_e2e_roundtrip.py
Prints ONE JSON summary on stdout (progress on stderr). Exit 0 = round trip completed and flat; 2 = aborted before
any order (nothing placed); 3 = aborted after entry (flattened, see summary); 4 = could not confirm flat (ACT NOW).

Price: the VM's MES feed (GET http://127.0.0.1:8001/api/bot/candles?symbol=MES&interval=5m, the web API's own IB path)
was measured ~15 min DELAYED on 2026-12-03. So the bracket is enqueued WIDE (L +/- 10 pts, always protective) and,
once the entry FILLS, both legs are moved to fill -/+ 4.00 pts (the approved spec, relative to the real entry) with
enqueue_change. If the move is not confirmed within 10 s the position is flattened.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from datetime import datetime, timezone

import os as _os

#: NT8 account. Default the real-money account; set NT8_E2E_ACCOUNT=Sim101 for the paper dry run first.
ACCOUNT = _os.environ.get("NT8_E2E_ACCOUNT", "1753042").strip() or "1753042"
if ACCOUNT not in ("1753042", "Sim101"):
    raise SystemExit(f"NT8_E2E_ACCOUNT must be 1753042 or Sim101, got {ACCOUNT!r}")
SYMBOL = "MES"
TICK = 0.25
SL_PTS = 4.0
TP_PTS = 4.0
WIDE_PTS = 10.0                 # initial protective bracket around a delayed price
MAX_PRICE_AGE_S = 25 * 60       # 5m bar OPEN time; the feed is ~15 min delayed
ENTRY_FILL_TIMEOUT_S = 60
LEGS_WORKING_TIMEOUT_S = 15
CHANGE_TIMEOUT_S = 30         # attempt 2 (08:28Z): NT8 applied the change in 3 s; the read-back round trip
                               # (bridge poll -> exec -> next bridge POST) can exceed 10 s
HOLD_S = 300
FLAT_TIMEOUT_S = 90
POLL_S = 1                     # short phases: read every second
HOLD_POLL_S = 5
FRESH_S = 120
LEG_LIVE = ("ACCEPTED", "WORKING")
CANDLES_URL = "http://127.0.0.1:8001/api/bot/candles?symbol=MES&interval=5m&limit=3"


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).strftime('%H:%M:%SZ')} {msg}", file=sys.stderr, flush=True)


def tick(x: float) -> float:
    return round(round(x / TICK) * TICK, 2)


def window_refusal(now: datetime) -> str | None:
    """P6: refuse the CME daily halt, the weekend, and the RTH open/close edges (US winter: RTH 14:30-21:00Z)."""
    wd, hm = now.weekday(), now.hour * 60 + now.minute
    if wd == 5 or (wd == 4 and hm >= 21 * 60 + 55) or (wd == 6 and hm < 23 * 60 + 5):
        return "weekend: CME closed (Fri 21:55Z - Sun 23:05Z)"
    if 21 * 60 + 55 <= hm < 23 * 60 + 5:
        return "CME daily halt window 21:55-23:05Z"
    if 14 * 60 + 25 <= hm < 14 * 60 + 45:
        return "RTH open edge 14:25-14:45Z"
    if 20 * 60 + 55 <= hm < 21 * 60 + 5:
        return "RTH close edge 20:55-21:05Z"
    return None


def _fresh(row: dict) -> bool:
    age = row.get("age_s")
    return age is not None and float(age) < FRESH_S


def preflight(store, now_ts: float) -> list[str]:
    """P5: laptop host connected and fresh, 1753042 polled and equity fresh, no open attention rows."""
    s = store.status()
    bad = []
    hosts = [h for h in s.get("hosts", []) if h.get("live_state") == "connected" and _fresh(h)]
    if not hosts:
        bad.append(f"no host live_state=connected with age_s<{FRESH_S}: {[(h.get('host'), h.get('live_state'), h.get('age_s')) for h in s.get('hosts', [])]}")
    hb = [h for h in s.get("heartbeats", []) if h.get("account") == ACCOUNT and _fresh(h)]
    if not hb:
        bad.append(f"no bridge poll for {ACCOUNT} within {FRESH_S}s")
    eq = [e for e in s.get("equity", []) if e.get("account") == ACCOUNT and _fresh(e)]
    if not eq:
        bad.append(f"no {ACCOUNT} equity row with age_s<{FRESH_S}")
    att = store.needs_attention()
    if att:
        bad.append(f"open attention rows: {[(a.get('kind'), a.get('request_id')) for a in att]}")
    return bad


def http_last_price(now_ts: float) -> tuple[float, float]:
    """Last MES close from the VM's own feed. Returns (price, bar_open_epoch_s). Raises on no/old data."""
    with urllib.request.urlopen(CANDLES_URL, timeout=40) as r:
        d = json.loads(r.read().decode())
    c = d.get("candles") or []
    if not c:
        raise RuntimeError(f"no MES candles ({d.get('error')})")
    last = c[-1]
    age = now_ts - float(last["time"])
    if age > MAX_PRICE_AGE_S:
        raise RuntimeError(f"MES price too old: bar opened {age:.0f}s ago")
    return float(last["close"]), float(last["time"])


def run(store, contract: str, price_fn=http_last_price, clock=time.time, sleep=time.sleep,
        now_dt=lambda: datetime.now(timezone.utc)) -> tuple[int, dict]:
    t0 = clock()
    out: dict = {"account": ACCOUNT, "symbol": SYMBOL, "contract": contract, "started_at": now_dt().isoformat(),
                 "events": []}

    def ev(name: str, **kw) -> None:
        kw.update(event=name, t=now_dt().isoformat(), elapsed_s=round(clock() - t0, 1))
        out["events"].append(kw)
        log(f"{name} {kw}")

    def rb(oid: str) -> dict:
        return store.read_back(oid)

    # ---- P5 + P6 (nothing placed on any failure) ----------------------------------------------------------------
    bad = preflight(store, clock())
    w = window_refusal(now_dt())
    if w:
        bad.append(w)
    if bad:
        out.update(result="aborted_preflight", reasons=bad)
        return 2, out
    try:
        last, bar_t = price_fn(clock())
    except Exception as exc:  # noqa: BLE001
        out.update(result="aborted_preflight", reasons=[f"price: {type(exc).__name__}: {exc}"])
        return 2, out
    out["ref_price"] = {"close": last, "bar_open_utc": datetime.fromtimestamp(bar_t, timezone.utc).isoformat(),
                        "bar_age_s": round(clock() - bar_t)}
    base = f"{'NTLIVE1' if ACCOUNT == '1753042' else 'NTSIM1'}-{now_dt().strftime('%H%M')}"
    ids = {"entry": f"{base}-E", "sl": f"{base}-SL", "tp": f"{base}-TP"}
    out.update(base_id=base, ids=ids)

    entered = False          # an entry request exists at the venue side
    position_open = False    # entry FILLED and no exit/flatten confirmed
    code = 0
    try:
        wide_sl, wide_tp = tick(last - WIDE_PTS), tick(last + WIDE_PTS)
        store.enqueue_bracket(account=ACCOUNT, instrument=contract, side="BUY", qty=1, sl=wide_sl, tp=wide_tp,
                              entry_type="MARKET", base_id=base, entry_ttl_s=ENTRY_FILL_TIMEOUT_S)
        entered = True
        ev("enqueued", sl_initial=wide_sl, tp_initial=wide_tp)

        # ---- entry fill (60 s) ----
        fill = None
        deadline = clock() + ENTRY_FILL_TIMEOUT_S
        while True:  # read first; the read at/after the deadline is never skipped
            r = rb(ids["entry"])
            if r.get("state") == "FILLED":
                fill = r
                break
            if r.get("state") in ("REJECTED", "CANCELLED") or r.get("request_status") == "expired":
                ev("entry_not_filled", readback=r)
                out.update(result="aborted_entry_" + str(r.get("state") or r.get("request_status")).lower())
                return 3, out
            if clock() >= deadline:
                break
            sleep(POLL_S)
        if fill is None:
            store.enqueue_cancel(account=ACCOUNT, orderid=ids["entry"])
            ev("entry_cancel_sent", reason=f"not FILLED within {ENTRY_FILL_TIMEOUT_S}s")
            deadline = clock() + FLAT_TIMEOUT_S
            while True:  # read first; the read at/after the deadline is never skipped
                r = rb(ids["entry"])
                if r.get("state") == "FILLED":       # filled during the cancel race: it is a position now
                    fill = r
                    ev("entry_filled_during_cancel", readback=r)
                    break
                if r.get("state") in ("CANCELLED", "REJECTED") or r.get("request_status") in ("expired", "terminal"):
                    ev("entry_cancelled", readback=r)
                    out.update(result="aborted_no_fill")
                    return 3, out
                if clock() >= deadline:
                    break
                sleep(POLL_S)
            if fill is None:
                out.update(result="entry_state_unknown_after_cancel")
                return 4, out
        position_open = True
        fill_clock = clock()
        fill_px = float(fill.get("avg") or 0) or None
        out["fill"] = {"price": fill_px, "t": fill.get("t"), "filled": fill.get("filled")}
        ev("entry_filled", price=fill_px)
        if not fill_px:
            raise RuntimeError("entry FILLED with no avg price: cannot place the 4-pt bracket")

        # ---- exit legs live (10 s) ----
        deadline = clock() + LEGS_WORKING_TIMEOUT_S
        legs = {}
        while True:  # read first; the read at/after the deadline is never skipped
            legs = {k: rb(ids[k]) for k in ("sl", "tp")}
            if any(v.get("state") == "FILLED" for v in legs.values()):
                break
            if all(v.get("state") in LEG_LIVE for v in legs.values()):
                break
            if any(v.get("state") == "REJECTED" for v in legs.values()):
                break
            if clock() >= deadline:
                break
            sleep(POLL_S)
        if not all(v.get("state") in LEG_LIVE + ("FILLED",) for v in legs.values()):
            ev("exit_legs_not_working", legs=legs)
            raise _Flatten("exit legs not WORKING within 10 s of the fill")
        ev("exit_legs_working", legs={k: v.get("state") for k, v in legs.items()})

        # ---- move the legs to the approved 4-pt bracket around the real fill ----
        sl_px, tp_px = tick(fill_px - SL_PTS), tick(fill_px + TP_PTS)
        out["bracket"] = {"sl": sl_px, "tp": tp_px}
        if not any(v.get("state") == "FILLED" for v in legs.values()):
            cids = [store.enqueue_change(account=ACCOUNT, orderid=ids["sl"], instrument=contract, side="SELL", qty=1,
                                         order_type="STOP", stop=sl_px),
                    store.enqueue_change(account=ACCOUNT, orderid=ids["tp"], instrument=contract, side="SELL", qty=1,
                                         order_type="LIMIT", limit=tp_px)]
            ev("bracket_change_sent", sl=sl_px, tp=tp_px, change_ids=cids)
            deadline = clock() + CHANGE_TIMEOUT_S
            ok = False
            while True:  # read first; the read at/after the deadline is never skipped
                cr = [rb(c) for c in cids]
                if all(x.get("state") in LEG_LIVE or x.get("request_status") == "terminal" and
                       str(x.get("terminal_reason") or "").startswith("change_") for x in cr):
                    ok = True
                    break
                if any(x.get("state") == "REJECTED" for x in cr):
                    break
                if clock() >= deadline:
                    break
                sleep(POLL_S)
            if not ok:
                ev("bracket_change_unconfirmed", readbacks=cr)
                raise _Flatten("could not confirm the 4-pt bracket within 10 s")
            ev("bracket_confirmed", sl=sl_px, tp=tp_px)

        # ---- hold (<= 300 s from the fill, or until a leg fills) ----
        deadline = fill_clock + HOLD_S
        while True:  # read first; the read at/after the deadline is never skipped
            legs = {k: rb(ids[k]) for k in ("sl", "tp")}
            hit = [k for k, v in legs.items() if v.get("state") == "FILLED"]
            if hit:
                k = hit[0]
                position_open = False
                out["exit"] = {"reason": k, "price": legs[k].get("avg"), "t": legs[k].get("t")}
                ev("exit_leg_filled", leg=k, price=legs[k].get("avg"))
                _wait_sibling_cancelled(store, ids["tp" if k == "sl" else "sl"], clock, sleep, ev)
                out.update(result="completed_" + k, legs_final={x: rb(ids[x]) for x in ("sl", "tp")})
                return 0, out
            if any(v.get("state") == "REJECTED" for v in legs.values()):
                raise _Flatten("an exit leg was REJECTED during the hold")
            if clock() >= deadline:
                break
            sleep(HOLD_POLL_S)
        raise _Flatten("hold time 300 s elapsed", reason="time")
    except _Flatten as fl:
        ev("flatten", why=str(fl))
        code = _flatten(store, base, contract, ids, clock, sleep, ev, out, reason=fl.reason) if position_open else 3
        if not position_open:
            out.setdefault("result", "aborted_" + fl.reason)
        return code, out
    except Exception as exc:  # noqa: BLE001 -- anything after enqueue: protect the account first
        ev("exception", error=f"{type(exc).__name__}: {exc}")
        out["exception"] = f"{type(exc).__name__}: {exc}"
        if position_open:
            return _flatten(store, base, contract, ids, clock, sleep, ev, out, reason="exception"), out
        if entered:
            try:
                store.enqueue_cancel(account=ACCOUNT, orderid=ids["entry"])
                ev("entry_cancel_sent_after_exception")
            except Exception as exc2:  # noqa: BLE001
                ev("entry_cancel_failed", error=str(exc2))
            out.update(result="exception_before_fill_entry_cancelled_check_venue")
            return 4, out
        out.update(result="exception_before_entry")
        return 2, out


class _Flatten(Exception):
    def __init__(self, msg: str, reason: str = "deviation"):
        super().__init__(msg)
        self.reason = reason


def _wait_sibling_cancelled(store, oid, clock, sleep, ev) -> None:
    deadline = clock() + 30
    while True:  # read first; the read at/after the deadline is never skipped
        r = store.read_back(oid)
        if r.get("state") in ("CANCELLED", "FILLED") or r.get("request_status") in ("terminal", "expired"):
            ev("sibling_terminal", id=oid, state=r.get("state"))
            return
        if clock() >= deadline:
            break
        sleep(POLL_S)
    ev("sibling_not_confirmed_cancelled", id=oid)


def _flatten(store, base, contract, ids, clock, sleep, ev, out, reason) -> int:
    """enqueue_close: cancels the resting exit legs, then a held SELL 1 MARKET released only once both cancels
    read back (bridge_store.py:280 _release_close_if_ready; never sent if a leg already FILLED)."""
    mx = f"{base}-MX"
    try:
        store.enqueue_close(account=ACCOUNT, base_id=base, instrument=contract, entry_side="BUY", qty=1)
        ev("close_enqueued", close_id=mx)
    except Exception as exc:  # noqa: BLE001
        ev("close_enqueue_failed", error=f"{type(exc).__name__}: {exc}")
        out.update(result="FLATTEN_FAILED_ACT_NOW")
        return 4
    deadline = clock() + FLAT_TIMEOUT_S
    while True:  # read first; the read at/after the deadline is never skipped
        legs = {k: store.read_back(ids[k]) for k in ("sl", "tp")}
        m = store.read_back(mx)
        if m.get("state") == "FILLED":
            out["exit"] = {"reason": reason, "price": m.get("avg"), "t": m.get("t"), "order": mx}
            ev("flat", via="close", price=m.get("avg"))
            out.update(result=f"flattened_{reason}", legs_final=legs)
            return 0 if reason == "time" else 3
        if m.get("terminal_reason") == "position_already_closed_by_exit_leg":
            k = next((x for x, v in legs.items() if v.get("state") == "FILLED"), None)
            out["exit"] = {"reason": k or "exit_leg", "price": legs.get(k, {}).get("avg"),
                           "t": legs.get(k, {}).get("t")}
            ev("flat", via=f"exit_leg_{k}")
            out.update(result=f"flat_by_{k}", legs_final=legs)
            return 0 if reason == "time" else 3
        if m.get("state") == "REJECTED":
            ev("close_rejected", readback=m)
            out.update(result="CLOSE_REJECTED_ACT_NOW", legs_final=legs)
            return 4
        if clock() >= deadline:
            break
        sleep(POLL_S)
    out.update(result="FLAT_NOT_CONFIRMED_ACT_NOW",
               legs_final={k: store.read_back(ids[k]) for k in ("sl", "tp")}, close=store.read_back(mx))
    return 4


def main() -> int:
    from src.units.accounts.nt8.bridge_store import BridgeStore
    from src.units.accounts.nt8.client import nt8_contract_name
    code, out = run(BridgeStore(), nt8_contract_name(SYMBOL))
    out["exit_code"] = code
    out["finished_at"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(out, default=str, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
