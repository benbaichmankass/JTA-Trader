"""NinjaTrader 8 bridge queue: the VM side of the VM <-> laptop order path (NT8-VM-BRIDGE-AND-GOLIVE-LIST).

NinjaTrader 8 runs on the operator's Windows laptop and takes orders only as local OIF files. The laptop cannot be
reached from the VM, so the laptop PULLS: it polls ``GET /api/bot/nt8/requests`` and posts every RESULT line back
to ``POST /api/bot/nt8/results`` (``src/web/api/routers/nt8_bridge.py``). This module is the queue both sides
share. It is a SQLite file of its own (``src.utils.paths.nt8_bridge_db_path``) so a 2-second poll can never lock
``trade_journal.db``.

Wire contract (the laptop's, built to exactly; design ``docs/research/nt8-vm-bridge-design-2026-11-29.md``):

    REQUEST {"id","action":PLACE|CANCEL|CHANGE,"account","instrument","side":BUY|SELL,"qty",
             "type":LIMIT|MARKET|STOPMARKET|STOPLIMIT,"limit","stop","tif","oco","orderid"}
    RESULT  {"t","id","event":SENT|STATE|REFUSED|ERROR|NO_STATE,
             "state":SUBMITTED|ACCEPTED|WORKING|FILLED|CANCELLED|REJECTED,"filled","avg","oif"}

Rules this module keeps:

* **Idempotency by id.** A request id is its primary key; enqueuing the same id twice is a no-op. Delivery is
  at-least-once: a request is re-delivered on every poll until a terminal RESULT arrives, and the laptop dedupes
  by id. A RESULT line is stored once, keyed by the hash of its canonical JSON, so a re-post is harmless.
* **Bracket at entry (TP doctrine).** ``enqueue_bracket`` writes the entry plus its stop (STOPMARKET) and target (LIMIT)
  legs at once, linked by one ``oco`` value. The two exit legs are HELD until the entry's FILLED is read back, so
  an exit can never open a position on its own. NT8 then manages the OCO pair at the venue.
* **No halting.** Every failure is contained to its own request: it is marked, written to ``nt8_attention`` and
  reported once; the queue keeps serving every other request. Nothing here refuses new entries or flips a mode.
* **Read-back is the truth.** An order's state is what the laptop read back from NT8's ``outgoing\\`` folder,
  never what we sent.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

ACTIONS = frozenset({"PLACE", "CANCEL", "CHANGE"})
ORDER_TYPES = frozenset({"LIMIT", "MARKET", "STOPMARKET", "STOPLIMIT"})
#: NinjaTrader 8's OIF order types are exactly MARKET, LIMIT, STOPMARKET, STOPLIMIT (NT8 help, "Commands and Valid
#: Parameters"). Plain "STOP" is NOT one: NT8 silently drops such an OIF line (no outgoing state file), which is how the
#: 2026-12-03 06:51Z real-money round trip on 1753042 ran with NO stop at the venue (NT8-E2E-LIVE-ROUNDTRIP). Any
#: caller's "STOP" is normalised to "STOPMARKET" before it is queued.
_OIF_TYPE_ALIASES = {"STOP": "STOPMARKET"}


def oif_order_type(order_type: str) -> str:
    t = str(order_type or "").upper()
    return _OIF_TYPE_ALIASES.get(t, t)


#: A flatten (``enqueue_close``) holds its MARKET order until the exit-leg cancels read back. If a cancel never reads
#: back (the leg was never at the venue, or the laptop lost it), waiting forever leaves the position NAKED: measured
#: 2026-12-03 06:51:51Z-06:57Z on 1753042, closed by hand by the operator. After this many seconds the next laptop poll
#: re-sends the cancels under new ids, RELEASES the flatten anyway, and raises a high-priority attention row + alert
#: (no silent blocks: retry + alert + workaround). The reversed-position risk this accepts is smaller than a naked
#: position, and is caught: an exit leg that fills after a forced release raises ``possible_reversed_position``.
CLOSE_CANCEL_WAIT_S = 10
#: ...but a held close OLDER than this is not a live flatten decision any more (the position may have been closed by
#: hand meanwhile, as on 2026-12-03 ~06:57Z): it is retired with a ``stale_held_close`` attention row and NO order is
#: sent, so a deploy can never fire an old SELL into an account that is already flat.
CLOSE_FORCE_MAX_AGE_S = 300
EVENTS = frozenset({"SENT", "STATE", "REFUSED", "ERROR", "NO_STATE"})
STATES = frozenset({"SUBMITTED", "ACCEPTED", "WORKING", "FILLED", "CANCELLED", "REJECTED"})
TERMINAL_STATES = frozenset({"FILLED", "CANCELLED", "REJECTED"})
TERMINAL_EVENTS = frozenset({"REFUSED", "ERROR"})

#: An ENTRY nobody has picked up within this many seconds is expired, not sent late: a market order placed minutes
#: after its signal is a different trade. Exit legs, cancels and changes never expire (protection must land).
DEFAULT_ENTRY_TTL_S = 120
#: A delivered request with no RESULT at all after this long is a needs-attention item (it is still re-delivered).
DEFAULT_NO_RESULT_S = 90
#: No poll from the laptop for this long while requests are pending is a needs-attention item.
DEFAULT_HEARTBEAT_STALE_S = 120

# data-wiring: enrichment sidecar (nt8_bridge.db) -- the VM<->laptop order queue and the laptop's read-backs; the trade truth stays in trade_journal.db (journal rows written by execute_pkg; reconcile from these read-backs is row NT8-JOURNAL-RECONCILE). New store, nothing to backfill.
# data-wiring: enrichment sidecar (nt8_bridge.db), NT8-LAPTOP-SCRIPTS -- nt8_host_state / nt8_equity are the laptop's latest self-report (live connection state; NT8's own read of account cash / net liq / buying power), one row per host / (host, account), overwritten each poll; the venue (NT8) is the truth and no other store holds these. nt8_codes holds a relayed sign-in code for <= 3 min, single use. Nothing to backfill: latest-value tables, empty until the first poll.
# data-wiring: enrichment sidecar (nt8_bridge.db), NT8-JOURNAL-RECONCILE -- nt8_notified is the idempotency ledger for operator pings (first fill per entry, one alert per attention row); a key is written only when its ping went out, nothing else holds it. Nothing to backfill.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS nt8_requests (
    id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    trade_id TEXT,
    role TEXT NOT NULL,              -- entry | sl | tp | cancel | change | close
    parent_id TEXT,                  -- the entry an exit leg waits for
    target_id TEXT,                  -- the order a CANCEL / CHANGE acts on
    payload TEXT NOT NULL,           -- the REQUEST json, exactly as delivered
    status TEXT NOT NULL,            -- held | queued | delivered | acked | terminal | expired
    created_at REAL NOT NULL,
    released_at REAL,
    expires_at REAL,
    first_delivered_at REAL,
    last_delivered_at REAL,
    delivered_count INTEGER NOT NULL DEFAULT 0,
    terminal_at REAL,
    terminal_reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_nt8_req_status ON nt8_requests(account, status);
CREATE INDEX IF NOT EXISTS ix_nt8_req_parent ON nt8_requests(parent_id);
CREATE TABLE IF NOT EXISTS nt8_results (
    line_hash TEXT PRIMARY KEY,
    id TEXT NOT NULL,
    t TEXT,
    event TEXT,
    state TEXT,
    filled TEXT,
    avg TEXT,
    host TEXT,
    received_at REAL NOT NULL,
    raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_nt8_res_id ON nt8_results(id, received_at);
CREATE TABLE IF NOT EXISTS nt8_heartbeat (
    host TEXT NOT NULL,
    account TEXT NOT NULL,
    last_seen REAL NOT NULL,
    polls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (host, account)
);
CREATE TABLE IF NOT EXISTS nt8_attention (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    request_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT,
    resolved_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_nt8_att_open ON nt8_attention(request_id, kind) WHERE resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS nt8_notified (
    key TEXT PRIMARY KEY,            -- e.g. first_fill:<base> / attn:<seq>: one operator ping per key, ever
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS nt8_host_state (
    host TEXT PRIMARY KEY,
    live_state TEXT NOT NULL,        -- one of LIVE_STATES (the laptop's nt8-live-state.txt, sent on every poll)
    live_state_since REAL NOT NULL,
    last_seen REAL NOT NULL,
    alert_state TEXT,                -- the operator state last alerted for, and when (throttle: ALERT_REPEAT_S)
    alert_at REAL
);
CREATE TABLE IF NOT EXISTS nt8_equity (
    host TEXT NOT NULL,
    account TEXT NOT NULL,
    cash REAL,                       -- NULL = the laptop could not read it (never 0)
    net_liq REAL,
    buying_power REAL,
    source TEXT,
    reported_at REAL NOT NULL,
    PRIMARY KEY (host, account)
);
CREATE TABLE IF NOT EXISTS nt8_codes (
    host TEXT PRIMARY KEY,           -- '*' = any host
    code TEXT NOT NULL,              -- a one-time sign-in code: single use, short TTL, never logged
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
"""

#: What the laptop's nt8-ensure / login scripts report as the LIVE connection state of a host.
LIVE_STATES = frozenset({"connected", "signing_in", "not_connected", "needs_human", "needs_code", "unknown",
                         "stale"})
#: States that need the operator: entering one raises ONE alert (the router sends it) and an attention row.
OPERATOR_LIVE_STATES = frozenset({"needs_human", "needs_code"})
#: The same operator state on the same host alerts again only after this long (a stuck prompt retried every 10 min
#: by nt8-ensure must not page the operator every 10 min).
ALERT_REPEAT_S = 3600
#: A relayed sign-in code lives this long, then it is gone (single use either way).
CODE_TTL_S = 180
#: An authenticator / e-mail code: letters, digits, at most one dash; never anything else.
_CODE_RE = re.compile(r"^(?=.{3,21}$)[A-Za-z0-9]+(-[A-Za-z0-9]+)?$")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def new_base_id() -> str:
    """A short, OIF-safe base id (letters/digits only): ``J`` + 11 hex."""
    return "J" + uuid.uuid4().hex[:11].upper()


_QUEUE_READ_MAX = 500
_PAYLOAD_FIELDS = ("action", "instrument", "side", "qty", "quantity", "order_type", "type", "limit", "limit_price",
                   "stop", "stop_price", "tif", "oco", "orderid", "valid_until")


def read_queue(path: str | None = None, *, account: str | None = None, status: str | None = None,
               trade_id: str | None = None, limit: int = 100, clock=time.time) -> dict:
    """A READ-ONLY view of the bridge queue for the diag surface (NT8 wiring: sessions could not see a request reach the
    venue). Opens the DB with ``mode=ro`` and only SELECTs: unlike ``pending_requests`` it never marks a request
    delivered, never records a heartbeat and never releases a close, so reading it cannot change the queue.

    Shape: ``read_state`` (``read`` | ``absent`` when the DB file does not exist | ``could_not_look`` with ``why``),
    ``counts`` (``<account>:<status>``), ``heartbeats``, ``hosts``, ``equity``, ``attention_open``, ``requests`` (newest
    first, each with its stored RESULT lines under ``results``) and ``results_without_request`` (newest RESULT lines
    whose id matches none of the listed requests). A request's ``payload`` is the order fields only."""
    import os as _os

    now = clock()
    out: dict[str, Any] = {"as_of": _iso(now), "read_state": "could_not_look", "requests": [], "counts": {}}
    try:
        if path is None:
            from src.utils.paths import nt8_bridge_db_path
            path = nt8_bridge_db_path()
        if not _os.path.exists(path):
            out["read_state"] = "absent"
            return out
        lim = max(1, min(int(limit), _QUEUE_READ_MAX))
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA query_only=ON")
            where, args = [], []
            for col, val in (("account", account), ("status", status), ("trade_id", trade_id)):
                if val:
                    where.append(f"{col} = ?")
                    args.append(val)
            sql = ("SELECT * FROM nt8_requests" + (" WHERE " + " AND ".join(where) if where else "")
                   + " ORDER BY created_at DESC LIMIT ?")
            reqs = c.execute(sql, (*args, lim)).fetchall()
            ids = [r["id"] for r in reqs]
            res_by: dict[str, list[dict]] = {}
            if ids:
                marks = ",".join("?" * len(ids))
                for r in c.execute(f"SELECT * FROM nt8_results WHERE id IN ({marks}) ORDER BY received_at", ids):
                    res_by.setdefault(r["id"], []).append(_result_row(r))
            for r in reqs:
                try:
                    pl = json.loads(r["payload"])
                    pl = {k: pl[k] for k in _PAYLOAD_FIELDS if isinstance(pl, dict) and k in pl}
                except (TypeError, ValueError):
                    pl = None
                out["requests"].append({
                    "id": r["id"], "account": r["account"], "trade_id": r["trade_id"], "role": r["role"],
                    "parent_id": r["parent_id"], "target_id": r["target_id"], "status": r["status"],
                    "created_at": _iso(r["created_at"]),
                    "released_at": _iso(r["released_at"]) if r["released_at"] else None,
                    "first_delivered_at": _iso(r["first_delivered_at"]) if r["first_delivered_at"] else None,
                    "last_delivered_at": _iso(r["last_delivered_at"]) if r["last_delivered_at"] else None,
                    "delivered_count": r["delivered_count"],
                    "terminal_at": _iso(r["terminal_at"]) if r["terminal_at"] else None,
                    "terminal_reason": r["terminal_reason"], "payload": pl,
                    "results": res_by.get(r["id"], [])})
            out["results_without_request"] = [
                _result_row(r) for r in c.execute(
                    "SELECT * FROM nt8_results WHERE id NOT IN (SELECT id FROM nt8_requests) "
                    "ORDER BY received_at DESC LIMIT ?", (min(lim, 50),))]
            out["counts"] = {f"{r['account']}:{r['status']}": r["n"] for r in c.execute(
                "SELECT account, status, COUNT(*) n FROM nt8_requests GROUP BY account, status")}
            out["results_stored"] = c.execute("SELECT COUNT(*) FROM nt8_results").fetchone()[0]
            out["heartbeats"] = [{"host": r["host"], "account": r["account"], "last_seen": _iso(r["last_seen"]),
                                  "age_s": round(now - r["last_seen"], 1), "polls": r["polls"]}
                                 for r in c.execute("SELECT * FROM nt8_heartbeat ORDER BY last_seen DESC")]
            out["hosts"] = [{"host": r["host"], "live_state": r["live_state"],
                             "live_state_since": _iso(r["live_state_since"]), "last_seen": _iso(r["last_seen"]),
                             "age_s": round(now - r["last_seen"], 1)}
                            for r in c.execute("SELECT * FROM nt8_host_state ORDER BY last_seen DESC")]
            out["equity"] = [{"host": r["host"], "account": r["account"], "cash": r["cash"], "net_liq": r["net_liq"],
                              "buying_power": r["buying_power"], "source": r["source"],
                              "reported_at": _iso(r["reported_at"])}
                             for r in c.execute("SELECT * FROM nt8_equity ORDER BY account, host")]
            out["attention_open"] = [{"kind": r["kind"], "request_id": r["request_id"], "at": _iso(r["at"]),
                                      "detail": r["detail"]}
                                     for r in c.execute("SELECT * FROM nt8_attention WHERE resolved_at IS NULL "
                                                        "ORDER BY seq")]
        finally:
            c.close()
        out["read_state"] = "read"
        out["population"] = (f"newest {len(out['requests'])} request(s) (limit {lim}"
                             + (f", account={account}" if account else "") + (f", status={status}" if status else "")
                             + (f", trade_id={trade_id}" if trade_id else "") + "); counts cover every request")
    except Exception as exc:  # allow-silent: reported as read_state could_not_look with the reason, never as an empty queue
        out["read_state"] = "could_not_look"
        out["why"] = f"{type(exc).__name__}: {exc}"[:240]
    return out


def _result_row(r: sqlite3.Row) -> dict:
    raw = str(r["raw"] or "")
    return {"id": r["id"], "t": r["t"], "event": r["event"], "state": r["state"], "filled": r["filled"],
            "avg": r["avg"], "host": r["host"], "received_at": _iso(r["received_at"]),
            "raw": raw[:400] + ("..." if len(raw) > 400 else "")}


class BridgeStore:
    """The queue. One instance per DB path; every method opens its own short connection (two processes share it)."""

    def __init__(self, path: str | None = None, *, clock=time.time):
        if path is None:
            from src.utils.paths import nt8_bridge_db_path
            path = nt8_bridge_db_path()
        self.path = path
        self._clock = clock
        with self._conn() as c:
            c.executescript(_SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=10000")
            yield c
        finally:
            c.close()

    # ------------------------------------------------------------------ enqueue
    def _insert(self, c: sqlite3.Connection, req: dict, *, account: str, role: str, trade_id: str | None,
                parent_id: str | None = None, target_id: str | None = None, held: bool = False,
                ttl_s: float | None = None) -> bool:
        now = self._clock()
        cur = c.execute(
            "INSERT OR IGNORE INTO nt8_requests(id, account, trade_id, role, parent_id, target_id, payload, status,"
            " created_at, released_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (req["id"], account, trade_id, role, parent_id, target_id, json.dumps(req, sort_keys=True),
             "held" if held else "queued", now, None if held else now,
             (now + ttl_s) if ttl_s else None))
        return cur.rowcount == 1

    def enqueue_bracket(self, *, account: str, instrument: str, side: str, qty: int, sl: float, tp: float,
                        entry_type: str = "MARKET", limit: float = 0.0, tif: str = "DAY",
                        base_id: str | None = None, trade_id: str | None = None,
                        entry_ttl_s: float = DEFAULT_ENTRY_TTL_S) -> str:
        """Queue an entry with its linked stop + target. Returns the base id (the entry's id is ``<base>-E``).

        The exit legs are GTC (they must outlive the session the entry filled in) and are held until the entry's
        FILLED read-back. Raises ``ValueError`` on a malformed order: nothing partial is ever written.
        """
        side = str(side).upper()
        if side in ("LONG",):
            side = "BUY"
        if side in ("SHORT",):
            side = "SELL"
        if side not in ("BUY", "SELL"):
            raise ValueError(f"nt8 bracket: bad side {side!r}")
        entry_type = str(entry_type).upper()
        if entry_type not in ("MARKET", "LIMIT"):
            raise ValueError(f"nt8 bracket: entry type must be MARKET or LIMIT, got {entry_type!r}")
        q = int(qty)
        if q < 1 or q != qty:
            raise ValueError(f"nt8 bracket: qty must be a whole number of contracts >= 1, got {qty!r}")
        sl, tp = float(sl), float(tp)
        if not (sl > 0 and tp > 0):
            raise ValueError("nt8 bracket: a real SL and TP are required at entry (TP doctrine)")
        ref = float(limit) if entry_type == "LIMIT" else None
        if ref is not None and not ((side == "BUY" and sl < ref < tp) or (side == "SELL" and tp < ref < sl)):
            raise ValueError(f"nt8 bracket: SL/entry/TP out of order for {side} ({sl}/{ref}/{tp})")
        if ref is None and not ((side == "BUY" and sl < tp) or (side == "SELL" and tp < sl)):
            raise ValueError(f"nt8 bracket: SL/TP out of order for {side} ({sl}/{tp})")
        base = base_id or new_base_id()
        exit_side = "SELL" if side == "BUY" else "BUY"
        oco = f"{base}-OCO"
        entry = {"id": f"{base}-E", "action": "PLACE", "account": account, "instrument": instrument, "side": side,
                 "qty": q, "type": entry_type, "limit": ref or 0, "stop": 0, "tif": tif, "oco": "",
                 "orderid": f"{base}-E"}
        stop = {"id": f"{base}-SL", "action": "PLACE", "account": account, "instrument": instrument,
                "side": exit_side, "qty": q, "type": "STOPMARKET", "limit": 0, "stop": sl, "tif": "GTC", "oco": oco,
                "orderid": f"{base}-SL"}
        target = {"id": f"{base}-TP", "action": "PLACE", "account": account, "instrument": instrument,
                  "side": exit_side, "qty": q, "type": "LIMIT", "limit": tp, "stop": 0, "tif": "GTC", "oco": oco,
                  "orderid": f"{base}-TP"}
        tid = trade_id or base
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                self._insert(c, entry, account=account, role="entry", trade_id=tid, ttl_s=entry_ttl_s)
                self._insert(c, stop, account=account, role="sl", trade_id=tid, parent_id=entry["id"], held=True)
                self._insert(c, target, account=account, role="tp", trade_id=tid, parent_id=entry["id"], held=True)
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return base

    def enqueue_cancel(self, *, account: str, orderid: str, request_id: str | None = None,
                       trade_id: str | None = None) -> str:
        rid = request_id or f"{orderid}-X"
        req = {"id": rid, "action": "CANCEL", "account": account, "orderid": orderid}
        with self._conn() as c:
            self._insert(c, req, account=account, role="cancel", trade_id=trade_id, target_id=orderid)
        return rid

    def enqueue_change(self, *, account: str, orderid: str, instrument: str, side: str, qty: int, order_type: str,
                       stop: float = 0.0, limit: float = 0.0, trade_id: str | None = None) -> str:
        """Move a resting leg. The id carries the new price, so re-asking for the same move is idempotent."""
        order_type = oif_order_type(order_type)
        price = stop if order_type in ("STOPMARKET", "STOPLIMIT") else limit
        digest = hashlib.sha1(f"{orderid}|{stop}|{limit}|{qty}".encode()).hexdigest()[:6].upper()
        rid = f"{orderid}-C{digest}"
        req = {"id": rid, "action": "CHANGE", "account": account, "instrument": instrument, "side": side.upper(),
               "qty": int(qty), "type": order_type.upper(), "limit": float(limit), "stop": float(stop), "tif": "GTC",
               "oco": "", "orderid": orderid}
        if not price or float(price) <= 0:
            raise ValueError(f"nt8 change: no price for {order_type} move of {orderid}")
        with self._conn() as c:
            self._insert(c, req, account=account, role="change", trade_id=trade_id, target_id=orderid)
        return rid

    def enqueue_close(self, *, account: str, base_id: str, instrument: str, entry_side: str, qty: int) -> str:
        """Flatten one bracket: cancel its resting exit legs, then a MARKET order on the opposite side.

        The market leg is HELD until both cancels read back CANCELLED (or the leg was already terminal), so a
        resting stop can never fill on top of the flatten and leave the account reversed.
        """
        exit_side = "SELL" if str(entry_side).upper() in ("BUY", "LONG") else "BUY"
        mkt_id = f"{base_id}-MX"
        req = {"id": mkt_id, "action": "PLACE", "account": account, "instrument": instrument, "side": exit_side,
               "qty": int(qty), "type": "MARKET", "limit": 0, "stop": 0, "tif": "DAY", "oco": "", "orderid": mkt_id}
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                for leg in ("SL", "TP"):
                    oid = f"{base_id}-{leg}"
                    row = c.execute("SELECT status FROM nt8_requests WHERE id=?", (oid,)).fetchone()
                    if row is None or row["status"] in ("terminal", "expired"):
                        continue
                    if row["status"] == "held":  # never sent: retire it locally, nothing to cancel at the venue
                        self._terminal(c, oid, "closed_before_release")
                        continue
                    self._insert(c, {"id": f"{oid}-X", "action": "CANCEL", "account": account, "orderid": oid},
                                 account=account, role="cancel", trade_id=base_id, target_id=oid)
                self._insert(c, req, account=account, role="close", trade_id=base_id, parent_id=f"{base_id}-E",
                             held=True)
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        self._release_close_if_ready(base_id)
        return mkt_id

    # ------------------------------------------------------------------ laptop side
    def pending_requests(self, account: str, host: str = "") -> list[dict]:
        """Requests the laptop should act on now (at-least-once). Records the poll as a heartbeat.

        First releases any flatten stuck on a cancel read-back for longer than ``CLOSE_CANCEL_WAIT_S`` (see
        ``release_stuck_closes``); what it released is left in ``self.forced_releases`` for the caller to alert on.
        """
        try:
            self.forced_releases = self.release_stuck_closes(account)
        except Exception:  # allow-silent: the sweep must never stop the order poll; the next poll retries it
            self.forced_releases = []
        now = self._clock()
        out: list[dict] = []
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute(
                    "INSERT INTO nt8_heartbeat(host, account, last_seen, polls) VALUES (?,?,?,1)"
                    " ON CONFLICT(host, account) DO UPDATE SET last_seen=excluded.last_seen, polls=polls+1",
                    (host or "?", account, now))
                for r in c.execute("SELECT id FROM nt8_requests WHERE account=? AND status='queued'"
                                   " AND role='entry' AND expires_at IS NOT NULL AND expires_at < ?"
                                   " AND delivered_count=0", (account, now)).fetchall():
                    self._expire_entry(c, r["id"], "entry_not_picked_up_in_time")
                rows = c.execute("SELECT id, payload FROM nt8_requests WHERE account=? AND status IN"
                                 " ('queued','delivered') ORDER BY created_at, id", (account,)).fetchall()
                for r in rows:
                    out.append(json.loads(r["payload"]))
                    c.execute("UPDATE nt8_requests SET status='delivered', delivered_count=delivered_count+1,"
                              " first_delivered_at=COALESCE(first_delivered_at, ?), last_delivered_at=? WHERE id=?",
                              (now, now, r["id"]))
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return out

    def record_results(self, lines: Iterable[Any], host: str = "") -> dict:
        """Store RESULT lines (deduped by content) and apply each to its request. Returns counts.

        A malformed line is counted ``invalid`` and skipped; it never fails the batch.
        """
        accepted = duplicate = invalid = 0
        now = self._clock()
        touched_bases: set[str] = set()
        with self._conn() as c:
            for raw in lines:
                if not isinstance(raw, dict) or not str(raw.get("id") or "").strip() \
                        or str(raw.get("event") or "").upper() not in EVENTS:
                    invalid += 1
                    continue
                canon = json.dumps(raw, sort_keys=True, separators=(",", ":"))
                h = hashlib.sha256(canon.encode()).hexdigest()
                cur = c.execute(
                    "INSERT OR IGNORE INTO nt8_results(line_hash, id, t, event, state, filled, avg, host,"
                    " received_at, raw) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (h, str(raw["id"]), str(raw.get("t") or ""), str(raw.get("event") or "").upper(),
                     str(raw.get("state") or "").upper(), str(raw.get("filled") or ""), str(raw.get("avg") or ""),
                     host, now, canon))
                if cur.rowcount != 1:
                    duplicate += 1
                    continue
                accepted += 1
                base = self._apply(c, raw)
                if base:
                    touched_bases.add(base)
        for b in touched_bases:
            self._release_close_if_ready(b)
        return {"accepted": accepted, "duplicate": duplicate, "invalid": invalid}

    # ------------------------------------------------------------------ host live state + equity (NT8-LAPTOP-SCRIPTS)
    def record_host_state(self, host: str, live_state: str | None) -> dict:
        """Record what the laptop says about its LIVE connection.

        Returns ``{"live_state","previous","changed","alert"}``; ``alert`` is True when the caller should send the
        operator ONE alert: the host just entered an operator state and that state was not alerted for this host in
        the last :data:`ALERT_REPEAT_S`.

        ``live_state`` outside :data:`LIVE_STATES` is stored as ``unknown`` (a typo never fails a poll). Entering a
        state in :data:`OPERATOR_LIVE_STATES` opens ONE attention row for the host; leaving it resolves that row.
        ``None`` (an old laptop script that sends nothing) records nothing and reports ``changed=False``.
        """
        if live_state is None or not str(live_state).strip():
            return {"live_state": None, "previous": None, "changed": False, "alert": False}
        s = str(live_state).strip().lower()
        if s not in LIVE_STATES:
            s = "unknown"
        h = (host or "?")[:64]
        now = self._clock()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                row = c.execute("SELECT live_state, alert_state, alert_at FROM nt8_host_state WHERE host=?",
                                (h,)).fetchone()
                prev = row["live_state"] if row else None
                alert = False
                if prev == s:
                    c.execute("UPDATE nt8_host_state SET last_seen=? WHERE host=?", (now, h))
                else:
                    c.execute("INSERT INTO nt8_host_state(host, live_state, live_state_since, last_seen)"
                              " VALUES (?,?,?,?) ON CONFLICT(host) DO UPDATE SET live_state=excluded.live_state,"
                              " live_state_since=excluded.live_state_since, last_seen=excluded.last_seen",
                              (h, s, now, now))
                    rid = f"host:{h}"
                    if prev in OPERATOR_LIVE_STATES:
                        c.execute("UPDATE nt8_attention SET resolved_at=? WHERE request_id=? AND kind=? AND"
                                  " resolved_at IS NULL", (now, rid, f"live_{prev}"))
                    if s in OPERATOR_LIVE_STATES:
                        self._attention(c, rid, f"live_{s}",
                                        f"NT8 on {h}: live connection is {s} (was {prev or 'never reported'})")
                        last_at = row["alert_at"] if row else None
                        if not (row and row["alert_state"] == s and last_at and now - last_at < ALERT_REPEAT_S):
                            alert = True
                            c.execute("UPDATE nt8_host_state SET alert_state=?, alert_at=? WHERE host=?", (s, now, h))
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return {"live_state": s, "previous": prev, "changed": prev != s, "alert": alert}

    def host_live_state(self, host: str) -> str | None:
        with self._conn() as c:
            row = c.execute("SELECT live_state FROM nt8_host_state WHERE host=?", ((host or "?")[:64],)).fetchone()
        return row["live_state"] if row else None

    @staticmethod
    def _money(v: Any) -> float | None:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            f = float(str(v).replace(",", ""))
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    def record_equity(self, host: str, account: str, *, cash: Any = None, net_liq: Any = None,
                      buying_power: Any = None, source: str | None = None) -> bool:
        """Store the laptop's read of one account's balances. A value it could not read stays NULL, never 0.

        Returns ``False`` (and writes nothing) when no value was readable, so an unread poll can never make an old
        reading look fresh.
        """
        vals = (self._money(cash), self._money(net_liq), self._money(buying_power))
        if all(v is None for v in vals):
            return False
        with self._conn() as c:
            c.execute("INSERT INTO nt8_equity(host, account, cash, net_liq, buying_power, source, reported_at)"
                      " VALUES (?,?,?,?,?,?,?) ON CONFLICT(host, account) DO UPDATE SET cash=excluded.cash,"
                      " net_liq=excluded.net_liq, buying_power=excluded.buying_power, source=excluded.source,"
                      " reported_at=excluded.reported_at",
                      ((host or "?")[:64], account[:64], *vals, (source or "")[:32] or None, self._clock()))
        return True

    def latest_equity(self, account: str) -> dict | None:
        """The freshest laptop-reported balance row for one NT8 account name (any host), with its age in seconds.

        ``None`` when no host has ever reported a readable value for it. The caller judges staleness; a NULL column
        stays ``None`` (the laptop could not read it), never 0. Read by the sizing path
        (``data_loaders._nt8_balance_diagnostic``, NT8-VM-BALANCE-READER).
        """
        now = self._clock()
        with self._conn() as c:
            r = c.execute("SELECT * FROM nt8_equity WHERE account=? ORDER BY reported_at DESC LIMIT 1",
                          ((account or "")[:64],)).fetchone()
        if r is None:
            return None
        return {"host": r["host"], "account": r["account"], "cash": r["cash"], "net_liq": r["net_liq"],
                "buying_power": r["buying_power"], "source": r["source"], "reported_at": _iso(r["reported_at"]),
                "age_s": round(now - r["reported_at"], 1)}

    # ------------------------------------------------------------------ 2FA code relay (NT8-LAPTOP-SCRIPTS)
    @staticmethod
    def valid_code(code: Any) -> bool:
        return isinstance(code, str) and bool(_CODE_RE.match(code.strip()))

    def put_code(self, code: str, host: str = "*", *, ttl_s: float = CODE_TTL_S) -> float:
        """Hold one sign-in code for ``host`` (``*`` = whichever host asks). Replaces any earlier code for that host.

        Returns the expiry (epoch s). Raises ``ValueError`` on a malformed code. The code is never logged or echoed.
        """
        if not self.valid_code(code):
            raise ValueError("code must be 3-21 letters/digits (one dash allowed)")
        now = self._clock()
        h = (host or "*").strip()[:64] or "*"
        with self._conn() as c:
            c.execute("DELETE FROM nt8_codes WHERE expires_at < ?", (now,))
            c.execute("INSERT INTO nt8_codes(host, code, created_at, expires_at) VALUES (?,?,?,?)"
                      " ON CONFLICT(host) DO UPDATE SET code=excluded.code, created_at=excluded.created_at,"
                      " expires_at=excluded.expires_at", (h, code.strip(), now, now + ttl_s))
        return now + ttl_s

    def take_code(self, host: str) -> str | None:
        """Hand the held code to ``host`` ONCE, and only while that host's live state is ``needs_code``.

        The row is deleted in the same transaction it is read in (single use). Expired codes are purged first.
        """
        h = (host or "?")[:64]
        now = self._clock()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("DELETE FROM nt8_codes WHERE expires_at < ?", (now,))
                st = c.execute("SELECT live_state FROM nt8_host_state WHERE host=?", (h,)).fetchone()
                code = None
                if st is not None and st["live_state"] == "needs_code":
                    row = c.execute("SELECT host, code FROM nt8_codes WHERE host=? OR host='*'"
                                    " ORDER BY CASE WHEN host='*' THEN 1 ELSE 0 END LIMIT 1", (h,)).fetchone()
                    if row is not None:
                        code = row["code"]
                        c.execute("DELETE FROM nt8_codes WHERE host=?", (row["host"],))
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        return code

    def code_pending(self, host: str | None = None) -> bool:
        with self._conn() as c:
            if host:
                row = c.execute("SELECT 1 FROM nt8_codes WHERE (host=? OR host='*') AND expires_at >= ?",
                                (host, self._clock())).fetchone()
            else:
                row = c.execute("SELECT 1 FROM nt8_codes WHERE expires_at >= ?", (self._clock(),)).fetchone()
        return row is not None

    # ------------------------------------------------------------------ apply one RESULT
    def _terminal(self, c: sqlite3.Connection, rid: str, reason: str) -> None:
        c.execute("UPDATE nt8_requests SET status='terminal', terminal_at=?, terminal_reason=?"
                  " WHERE id=? AND status NOT IN ('terminal','expired')", (self._clock(), reason, rid))

    def _attention(self, c: sqlite3.Connection, rid: str | None, kind: str, detail: str) -> None:
        c.execute("INSERT OR IGNORE INTO nt8_attention(at, request_id, kind, detail) VALUES (?,?,?,?)",
                  (self._clock(), rid, kind, detail[:500]))

    def _expire_entry(self, c: sqlite3.Connection, entry_id: str, reason: str) -> None:
        c.execute("UPDATE nt8_requests SET status='expired', terminal_at=?, terminal_reason=? WHERE id=?",
                  (self._clock(), reason, entry_id))
        for ch in c.execute("SELECT id FROM nt8_requests WHERE parent_id=? AND status='held'", (entry_id,)):
            c.execute("UPDATE nt8_requests SET status='expired', terminal_at=?, terminal_reason=? WHERE id=?",
                      (self._clock(), f"parent_{reason}", ch["id"]))
        self._attention(c, entry_id, "entry_expired", reason)

    def _apply(self, c: sqlite3.Connection, res: dict) -> str | None:
        rid = str(res["id"])
        event = str(res.get("event") or "").upper()
        state = str(res.get("state") or "").upper()
        row = c.execute("SELECT * FROM nt8_requests WHERE id=?", (rid,)).fetchone()
        if row is None:
            # A RESULT for an id we never queued (a hand-placed order, or a laptop-side test id): keep it, flag it.
            self._attention(c, rid, "result_for_unknown_id", json.dumps(res, sort_keys=True))
            return None
        role = row["role"]
        base = str(row["trade_id"] or "")
        if event in TERMINAL_EVENTS:
            self._terminal(c, rid, f"{event.lower()}:{res.get('state') or ''}")
            sev = "exit_leg_" if role in ("sl", "tp", "close") else ""
            self._attention(c, rid, f"{sev}{event.lower()}", json.dumps(res, sort_keys=True))
            if role == "entry":
                self._retire_children(c, rid, f"parent_{event.lower()}")
            return base
        # Any RESULT proves the laptop holds this request: stop re-delivering it (it dedupes by id anyway).
        c.execute("UPDATE nt8_requests SET status='acked' WHERE id=? AND status IN ('queued','delivered')", (rid,))
        if event == "NO_STATE":
            self._attention(c, rid, "no_state", json.dumps(res, sort_keys=True))
            return None
        if role == "change" and state in ("ACCEPTED", "WORKING"):
            self._terminal(c, rid, f"change_{state.lower()}")
            return base
        if state not in TERMINAL_STATES:
            return None
        self._terminal(c, rid, state.lower())
        if role == "cancel" and state == "CANCELLED" and row["target_id"]:
            self._terminal(c, row["target_id"], "cancelled")
            rid = row["target_id"]
            role = "cancelled_target"
        if role == "entry":
            if state == "FILLED":
                c.execute("UPDATE nt8_requests SET status='queued', released_at=? WHERE parent_id=? AND"
                          " status='held' AND role IN ('sl','tp')", (self._clock(), rid))
            else:
                self._retire_children(c, rid, f"parent_{state.lower()}")
                if state == "REJECTED":
                    # NT8-JOURNAL-RECONCILE: the ENTRY never opened (its held SL/TP are retired above); say so,
                    # with the laptop's RESULT line (incl. any 'reason' it sent), so the operator is not left
                    # with a quiet queue and a journal row that still reads open.
                    self._attention(c, rid, "entry_rejected", json.dumps(res, sort_keys=True))
        elif role in ("sl", "tp") and state == "REJECTED":
            self._attention(c, rid, "exit_leg_rejected",
                            "a protective leg was rejected at NT8: the position may be unprotected")
        elif role in ("sl", "tp") and state == "FILLED":
            # The OCO sibling is cancelled by NT8 itself; its CANCELLED read-back closes it here.
            mx = c.execute("SELECT status FROM nt8_requests WHERE id=?", (f"{base}-MX",)).fetchone()
            forced = c.execute("SELECT 1 FROM nt8_attention WHERE request_id=? AND kind='close_forced_release'",
                               (f"{base}-MX",)).fetchone()
            if mx is not None and forced is not None and mx["status"] != "held":
                self._attention(c, rid, "possible_reversed_position",
                                f"exit leg {rid} FILLED after the flatten {base}-MX was force-released: the account "
                                "may now hold the OPPOSITE position. Check the venue and flatten.")
        elif role == "close" and state == "REJECTED":
            self._attention(c, rid, "close_rejected", "the flatten order was rejected: position still open")
        # A CANCEL / CHANGE request closes when its own id reaches a terminal state (handled above). A cancel's
        # target that reads back CANCELLED also closes the cancel request.
        for cx in c.execute("SELECT id FROM nt8_requests WHERE target_id=? AND role='cancel' AND status NOT IN"
                            " ('terminal','expired')", (rid,)).fetchall():
            self._terminal(c, cx["id"], f"target_{state.lower()}")
        return base

    def _retire_children(self, c: sqlite3.Connection, entry_id: str, reason: str) -> None:
        for ch in c.execute("SELECT id FROM nt8_requests WHERE parent_id=? AND status='held'", (entry_id,)):
            self._terminal(c, ch["id"], reason)

    def _release_close_if_ready(self, base_id: str) -> None:
        mkt_id = f"{base_id}-MX"
        with self._conn() as c:
            row = c.execute("SELECT status FROM nt8_requests WHERE id=?", (mkt_id,)).fetchone()
            if row is None or row["status"] != "held":
                return
            pending = c.execute("SELECT COUNT(*) FROM nt8_requests WHERE trade_id=? AND role='cancel' AND status NOT"
                                " IN ('terminal','expired')", (base_id,)).fetchone()[0]
            if pending:
                return
            legs = {r["id"]: r for r in c.execute(
                "SELECT id, status, terminal_reason FROM nt8_requests WHERE id IN (?,?)",
                (f"{base_id}-SL", f"{base_id}-TP"))}
            if any(r["terminal_reason"] == "filled" for r in legs.values()):
                # A protective leg already filled: the position is flat at the venue; sending a market order
                # would OPEN a new one. Retire the close and record why.
                self._terminal(c, mkt_id, "position_already_closed_by_exit_leg")
                return
            c.execute("UPDATE nt8_requests SET status='queued', released_at=? WHERE id=?", (self._clock(), mkt_id))

    def release_stuck_closes(self, account: str | None = None, *, wait_s: float = CLOSE_CANCEL_WAIT_S,
                             max_age_s: float = CLOSE_FORCE_MAX_AGE_S) -> list[dict]:
        """Release every flatten held longer than ``wait_s`` on a cancel read-back. Returns what it did.

        For each such close: if an exit leg already FILLED the position is flat, so the close is retired (as in
        ``_release_close_if_ready``). Otherwise each still-open exit leg gets a FRESH cancel (new id ``<leg>-X2``, so a
        laptop that deduped the first one acts again), the MARKET flatten is queued, and a high-priority
        ``close_forced_release`` attention row records why. Never raises for one close; the rest still run.
        """
        now = self._clock()
        out: list[dict] = []
        q = ("SELECT id, trade_id, account, created_at FROM nt8_requests WHERE role='close' AND status='held'"
             " AND created_at < ?")  # ts-compare-ok: nt8_requests.created_at is REAL epoch seconds (self._clock()), compared to an epoch float
        args: list = [now - wait_s]
        if account:
            q += " AND account=?"
            args.append(account)
        with self._conn() as c:
            stuck = c.execute(q, args).fetchall()
        for r in stuck:
            base, mkt_id, acct = str(r["trade_id"]), r["id"], r["account"]
            with self._conn() as c:
                c.execute("BEGIN IMMEDIATE")
                try:
                    row = c.execute("SELECT status FROM nt8_requests WHERE id=?", (mkt_id,)).fetchone()
                    if row is None or row["status"] != "held":
                        c.execute("COMMIT")
                        continue
                    legs = {x["id"]: x for x in c.execute(
                        "SELECT id, status, terminal_reason FROM nt8_requests WHERE id IN (?,?)",
                        (f"{base}-SL", f"{base}-TP"))}
                    if any(x["terminal_reason"] == "filled" for x in legs.values()):
                        self._terminal(c, mkt_id, "position_already_closed_by_exit_leg")
                        c.execute("COMMIT")
                        out.append({"close_id": mkt_id, "action": "retired_leg_filled"})
                        continue
                    age = now - float(r["created_at"])
                    if age > max_age_s:
                        self._terminal(c, mkt_id, "stale_held_close_not_sent")
                        self._attention(c, mkt_id, "stale_held_close",
                                        f"flatten {mkt_id} was held {age:.0f}s (> {max_age_s:.0f}s) with no cancel "
                                        "read-back; retired WITHOUT sending (the position may already be closed). "
                                        "Check the venue.")
                        c.execute("COMMIT")
                        out.append({"close_id": mkt_id, "action": "retired_stale", "age_s": round(age)})
                        continue
                    resent = []
                    for oid, x in legs.items():
                        if x["status"] in ("terminal", "expired"):
                            continue
                        rid = f"{oid}-X2"
                        if self._insert(c, {"id": rid, "action": "CANCEL", "account": acct, "orderid": oid},
                                        account=acct, role="cancel", trade_id=f"{base}#forced", target_id=oid):
                            resent.append(rid)
                    c.execute("UPDATE nt8_requests SET status='queued', released_at=? WHERE id=?", (now, mkt_id))
                    detail = (f"flatten {mkt_id} held {now - r['created_at']:.0f}s with no cancel read-back; "
                              f"released anyway (cancels re-sent: {resent or 'none open'}). Check the venue: "
                              "an exit leg filling now would reverse the position.")
                    self._attention(c, mkt_id, "close_forced_release", detail)
                    c.execute("COMMIT")
                    out.append({"close_id": mkt_id, "action": "released", "cancels_resent": resent,
                                "account": acct, "detail": detail})
                except Exception:
                    c.execute("ROLLBACK")
                    continue
        return out

    # ------------------------------------------------------------------ reads
    def read_back(self, order_id: str) -> dict:
        """The latest read-back for one order id: ``{"state","filled","avg","event","t","read_state"}``.

        ``read_state`` is ``"read"`` when at least one RESULT exists, ``"no_result_yet"`` otherwise (never a 0).
        """
        with self._conn() as c:
            row = c.execute("SELECT * FROM nt8_results WHERE id=? AND state != '' ORDER BY received_at DESC,"
                            " rowid DESC LIMIT 1", (order_id,)).fetchone()
            req = c.execute("SELECT status, terminal_reason FROM nt8_requests WHERE id=?", (order_id,)).fetchone()
        if row is None:
            return {"id": order_id, "read_state": "no_result_yet", "state": None, "filled": None, "avg": None,
                    "request_status": req["status"] if req else None}
        return {"id": order_id, "read_state": "read", "state": row["state"], "filled": _num(row["filled"]),
                "avg": _num(row["avg"]) or None, "event": row["event"], "t": row["t"],
                "request_status": req["status"] if req else None,
                "terminal_reason": req["terminal_reason"] if req else None}

    def needs_attention(self, *, no_result_s: float = DEFAULT_NO_RESULT_S,
                        heartbeat_stale_s: float = DEFAULT_HEARTBEAT_STALE_S) -> list[dict]:
        """Open attention rows plus the computed ones (no result yet; laptop silent while work is pending)."""
        now = self._clock()
        out: list[dict] = []
        with self._conn() as c:
            for r in c.execute("SELECT a.*, q.account AS account FROM nt8_attention a LEFT JOIN nt8_requests q"
                               " ON q.id = a.request_id WHERE a.resolved_at IS NULL ORDER BY a.seq"):
                out.append({"kind": r["kind"], "request_id": r["request_id"], "at": _iso(r["at"]),
                            "detail": r["detail"], "source": "recorded", "seq": r["seq"],
                            "account": r["account"]})
            for r in c.execute("SELECT r.id, r.first_delivered_at FROM nt8_requests r WHERE r.status='delivered'"
                               " AND r.first_delivered_at < ? AND NOT EXISTS (SELECT 1 FROM nt8_results x"
                               " WHERE x.id = r.id)", (now - no_result_s,)):
                out.append({"kind": "delivered_no_result", "request_id": r["id"],
                            "at": _iso(r["first_delivered_at"]), "detail": f"no RESULT after {no_result_s:.0f}s",
                            "source": "computed"})
            pend = c.execute("SELECT account, COUNT(*) n FROM nt8_requests WHERE status IN ('queued','delivered')"
                             " GROUP BY account").fetchall()
            for p in pend:
                hb = c.execute("SELECT MAX(last_seen) FROM nt8_heartbeat WHERE account=?",
                               (p["account"],)).fetchone()[0]
                if hb is None or hb < now - heartbeat_stale_s:
                    out.append({"kind": "laptop_silent", "request_id": None,
                                "at": _iso(hb) if hb else None,
                                "detail": f"{p['n']} request(s) pending for {p['account']}; last poll "
                                          f"{'never' if hb is None else _iso(hb)}",
                                "source": "computed"})
        return out

    def raise_attention(self, request_id: str | None, kind: str, detail: str) -> None:
        """Record one open needs-attention row (idempotent per request + kind while it is open)."""
        with self._conn() as c:
            self._attention(c, request_id, kind, detail)

    def claim_notification(self, key: str) -> bool:
        """True exactly once per ``key`` (the first caller); False for every later call. Idempotency for pings."""
        with self._conn() as c:
            cur = c.execute("INSERT OR IGNORE INTO nt8_notified(key, at) VALUES (?,?)", (key, self._clock()))
            return cur.rowcount == 1

    def was_notified(self, key: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM nt8_notified WHERE key=?", (key,)).fetchone() is not None

    def release_notification(self, key: str) -> None:
        """Forget a claim whose ping could not be sent, so the next sweep tries again."""
        with self._conn() as c:
            c.execute("DELETE FROM nt8_notified WHERE key=?", (key,))

    def bracket_view(self, base_id: str) -> dict:
        """Everything the journal reconcile needs about one bracket, from the laptop read-backs.

        ``{"known": bool, "account", "legs": {"entry"|"sl"|"tp"|"close": leg}}`` where a leg is
        ``{"id", "request_status", "terminal_reason", "state", "filled", "avg", "t", "received_at"}`` or ``None``
        when no such request was ever queued. ``state`` is ``None`` (never ``""`` / 0) when nothing read back yet.
        """
        ids = {"entry": f"{base_id}-E", "sl": f"{base_id}-SL", "tp": f"{base_id}-TP", "close": f"{base_id}-MX"}
        legs: dict[str, dict | None] = {}
        account = None
        with self._conn() as c:
            for name, oid in ids.items():
                req = c.execute("SELECT account, status, terminal_reason FROM nt8_requests WHERE id=?",
                                (oid,)).fetchone()
                if req is None:
                    legs[name] = None
                    continue
                account = account or req["account"]
                # A FILLED read-back is final: a later non-fill line (a stale re-post) must not hide it.
                res = c.execute("SELECT t, state, filled, avg, received_at FROM nt8_results WHERE id=? AND"
                                " state='FILLED' ORDER BY received_at ASC, rowid ASC LIMIT 1", (oid,)).fetchone()
                if res is None:
                    res = c.execute("SELECT t, state, filled, avg, received_at FROM nt8_results WHERE id=? AND"
                                    " state != '' ORDER BY received_at DESC, rowid DESC LIMIT 1", (oid,)).fetchone()
                legs[name] = {"id": oid, "request_status": req["status"], "terminal_reason": req["terminal_reason"],
                              "state": res["state"] if res else None,
                              "filled": _num(res["filled"]) if res else None,
                              "avg": (_num(res["avg"]) or None) if res else None,
                              "t": res["t"] if res else None, "received_at": res["received_at"] if res else None}
        return {"known": legs["entry"] is not None, "account": account, "legs": legs}

    def resolve_attention(self, request_id: str | None, kind: str) -> int:
        with self._conn() as c:
            cur = c.execute("UPDATE nt8_attention SET resolved_at=? WHERE kind=? AND resolved_at IS NULL AND"
                            " (request_id IS ? OR request_id=?)", (self._clock(), kind, request_id, request_id))
            return cur.rowcount

    def status(self) -> dict:
        now = self._clock()
        with self._conn() as c:
            hbs = [{"host": r["host"], "account": r["account"], "last_seen": _iso(r["last_seen"]),
                    "age_s": round(now - r["last_seen"], 1), "polls": r["polls"]}
                   for r in c.execute("SELECT * FROM nt8_heartbeat ORDER BY last_seen DESC")]
            counts = {f"{r['account']}:{r['status']}": r["n"] for r in c.execute(
                "SELECT account, status, COUNT(*) n FROM nt8_requests GROUP BY account, status")}
            n_results = c.execute("SELECT COUNT(*) FROM nt8_results").fetchone()[0]
            codes = {r["host"] for r in c.execute("SELECT host FROM nt8_codes WHERE expires_at >= ?", (now,))}
            hosts = [{"host": r["host"], "live_state": r["live_state"],
                      "live_state_since": _iso(r["live_state_since"]), "last_seen": _iso(r["last_seen"]),
                      "age_s": round(now - r["last_seen"], 1),
                      "code_pending": r["host"] in codes or "*" in codes}
                     for r in c.execute("SELECT * FROM nt8_host_state ORDER BY last_seen DESC")]
            equity = [{"host": r["host"], "account": r["account"], "cash": r["cash"], "net_liq": r["net_liq"],
                       "buying_power": r["buying_power"], "source": r["source"],
                       "reported_at": _iso(r["reported_at"]), "age_s": round(now - r["reported_at"], 1)}
                      for r in c.execute("SELECT * FROM nt8_equity ORDER BY account, host")]
        return {"as_of": _iso(now), "heartbeats": hbs, "request_counts": counts, "results_stored": n_results,
                "hosts": hosts, "hosts_read_state": "read" if hosts else "none_reported",
                "equity": equity, "equity_read_state": "read" if equity else "none_reported",
                "needs_attention": self.needs_attention(), "read_state": "read"}
