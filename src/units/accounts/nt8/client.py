"""NT8BridgeClient: the trader-side face of the NinjaTrader bridge (NT8-VM-BRIDGE-AND-GOLIVE-LIST).

The executor (``src/units/accounts/execute.py``) talks to this the way it talks to ``AlpacaClient`` / ``IBClient``:
``place`` / ``modify_protective`` / ``close`` return the retCode-style envelope. Placing means QUEUEING the bracket
in :class:`~src.units.accounts.nt8.bridge_store.BridgeStore`; the laptop pulls it. A queued order is not a fill:
the fill and every state change come back as RESULT lines and are read with :meth:`read_back`.

The NT8 account name (``Sim101``, later the live account number) comes from the account's ``nt8_account`` field in
``config/accounts.yaml``. The contract month is resolved from ``config/instruments.yaml`` (the same ``ib:`` roll
rules the IB path uses), never from a per-account symbol map.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from src.units.accounts.nt8.bridge_store import BridgeStore

#: CME equity-index micros: quarterly, cash-settled, roll 8 calendar days before the 3rd-Friday expiry
#: (the CME roll date is the Thursday 8 days before; the venue's own instrument list on the laptop is the check).
_QUARTERLY = (3, 6, 9, 12)
_INDEX_ROLL_DAYS_BEFORE_EXPIRY = 8


def _third_friday(y: int, m: int) -> date:
    d = date(y, m, 15)
    while d.weekday() != 4:
        d += timedelta(days=1)
    return d


def nt8_contract_name(symbol: str, today: date | None = None) -> str:
    """``"MES 12-26"``-style NT8 instrument name for the front contract an OPENING order should use.

    Physically delivered metals (MGC, MHG) use their ``ib:`` ``active_months`` + ``roll_days_before_month`` from
    ``config/instruments.yaml`` (IB-MGC-INACTIVE-1125). Index micros with no ``active_months`` are quarterly and
    roll 8 days before the 3rd Friday. Raises ``ValueError`` for a symbol with no futures spec.
    """
    from src.units.accounts.ib_instruments import ib_instrument_spec, in_roll_window

    today = today or datetime.now(timezone.utc).date()
    sym = str(symbol).upper()
    spec = ib_instrument_spec(sym)
    if spec.sec_type != "FUT":
        raise ValueError(f"nt8_contract_name: {sym} is not a futures symbol (sec_type={spec.sec_type})")
    months = spec.active_months or _QUARTERLY
    y, m = today.year, today.month
    for _ in range(30):
        if m in months:
            ym = f"{y:04d}{m:02d}"
            if spec.roll_days_before_month is not None:
                ok = not in_roll_window(ym, spec, today)
            else:
                ok = today < _third_friday(y, m) - timedelta(days=_INDEX_ROLL_DAYS_BEFORE_EXPIRY)
            if ok:
                return f"{sym} {m:02d}-{y % 100:02d}"
        m += 1
        if m > 12:
            y, m = y + 1, 1
    raise ValueError(f"nt8_contract_name: no contract found for {sym}")


class NT8BridgeClient:
    """One per NT8-routed account. Stateless apart from the shared queue."""

    def __init__(self, account_cfg: dict, store: BridgeStore | None = None):
        self.account_cfg = account_cfg
        self.nt8_account = str(account_cfg.get("nt8_account") or "").strip()
        if not self.nt8_account:
            raise ValueError(f"nt8 account '{account_cfg.get('account_id')}' has no nt8_account set")
        self.store = store or BridgeStore()

    def place(self, order: dict) -> dict:
        try:
            instrument = nt8_contract_name(order["symbol"])
            side = str(order.get("side") or order.get("direction") or "").upper()
            base = self.store.enqueue_bracket(
                account=self.nt8_account, instrument=instrument, side=side, qty=order["qty"],
                sl=order.get("sl"), tp=order.get("tp"),
                entry_type=str(order.get("entry_type") or "MARKET"), limit=float(order.get("entry") or 0)
                if str(order.get("entry_type") or "MARKET").upper() == "LIMIT" else 0.0,
                trade_id=order.get("client_order_id"),
            )
        except (ValueError, TypeError, KeyError) as exc:
            return {"retCode": 1, "retMsg": f"nt8 bracket refused before queueing: {exc}"}
        return {"retCode": 0, "result": {"orderId": base, "instrument": instrument, "queued": True}}

    def modify_protective(self, base_id: str, *, symbol: str, side: str, qty: int,
                          sl: float | None = None, tp: float | None = None) -> dict:
        """Queue CHANGE requests for the bracket's resting legs. ``side`` is the ENTRY side."""
        exit_side = "SELL" if str(side).upper() in ("BUY", "LONG") else "BUY"
        instrument = nt8_contract_name(symbol)
        ids = []
        try:
            if sl is not None:
                ids.append(self.store.enqueue_change(account=self.nt8_account, orderid=f"{base_id}-SL",
                                                     instrument=instrument, side=exit_side, qty=int(qty),
                                                     order_type="STOP", stop=float(sl), trade_id=base_id))
            if tp is not None:
                ids.append(self.store.enqueue_change(account=self.nt8_account, orderid=f"{base_id}-TP",
                                                     instrument=instrument, side=exit_side, qty=int(qty),
                                                     order_type="LIMIT", limit=float(tp), trade_id=base_id))
        except (ValueError, TypeError) as exc:
            return {"retCode": 1, "retMsg": f"nt8 change refused: {exc}"}
        return {"retCode": 0, "result": {"queued": ids, "readback": "pending"}}

    def close(self, base_id: str, *, symbol: str, side: str, qty: int) -> dict:
        try:
            mid = self.store.enqueue_close(account=self.nt8_account, base_id=base_id,
                                           instrument=nt8_contract_name(symbol), entry_side=side, qty=int(qty))
        except (ValueError, TypeError) as exc:
            return {"retCode": 1, "retMsg": f"nt8 close refused: {exc}"}
        return {"retCode": 0, "result": {"orderId": mid, "readback": "pending"}}

    def read_back(self, order_id: str) -> dict:
        return self.store.read_back(order_id)


def nt8_client_for(account: dict, store: Any | None = None) -> NT8BridgeClient | None:
    """Factory (``clients.py`` convention): the client, or ``None`` when the account names no NT8 account."""
    try:
        return NT8BridgeClient(account, store=store)
    except ValueError:
        return None
