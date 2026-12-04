"""S-557 — GET /api/bot/trades/closed.

Tier-1 read endpoint for the dashboard's Journals tab. Reads
``trade_journal.db::trades`` rows with ``status='closed'`` and the
non-backtest filter. ``closedAt`` prefers the canonical ``trades.closed_at``
column (P1-B, written by every close path); for rows predating that column /
its backfill it falls back to the legacy derivation
(``order_packages.updated_at`` via the join, then ``notes.closed_at`` JSON).

The dashboard already has a fallback path that derives best-effort
closed-trade rows from ``/api/bot/logs`` when this endpoint isn't
deployed yet (``ict-trader-dashboard/src/services/api.ts``
``getClosedTrades`` handles the 404). Once this endpoint deploys, the
fallback path goes silent automatically — no dashboard change needed.

Wire-shape (camelCase per the dashboard ``ClosedTrade`` interface):

    { id, account, symbol, side, pattern, qty, entryPrice, exitPrice,
      realizedPnl, realizedPnlPct, openedAt, closedAt, closeReason,
      pnlProvenance, reconstructedPnl, reconstructedPnlProvenance }

See ``docs/api-tier-policy.md`` Tier 1.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Response

from src.utils.paths import trade_journal_db_path
from src.web.api._asset_class import asset_class_for_symbol
from src.web.api._since import parse_since
from src.web.api._clean_trades import (
    account_class_wire,
    exclude_superseded_predicate,
    not_paper_predicate,
)
from src.web.api._closed_at import (
    close_time_sql,
    closed_at_norm_sql,
    normalize_closed_at_value,
)
from src.runtime.local_pnl import compute_realized_pnl, contract_value_usd_for
from src.runtime.provenance import UNVERIFIED, classify_pnl
from src.runtime.broker_truth import journal_trust_for, journal_trust_map

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/bot", tags=["bot"])

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DB_PATH = Path(trade_journal_db_path())

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


# closed_at normalisation is the single source of truth in
# src/web/api/_closed_at.py (shared with /api/bot/performance + /api/bot/stats
# pnl24h, which previously lacked this guard — the "/performance shows 0 closed
# trades while lifetime is non-zero" bug). The thin aliases below preserve the
# private names this module already uses throughout.
_closed_at_norm_sql = closed_at_norm_sql
_normalize_closed_at_value = normalize_closed_at_value


# The ordering / since key: normalise closed_at first (epoch-ms aware),
# then fall back to the order_packages.updated_at join, then the open
# timestamp — mirroring the wire ``closedAt`` derivation in _row_to_wire.
_CLOSED_AT_SORT_SQL = close_time_sql("t.closed_at", "op.updated_at", "t.timestamp")

# Paper/not-paper split + the account_class wire helper come from the canonical
# src.web.api._clean_trades module (single source of truth). Joined ``trades``
# alias is ``t``. No reconciler exclusion here — /trades/closed is a transparent
# closed-trade LIST; an ``orphan_adopt`` row stays visible carrying its own
# strategy name (it is not silently dropped from a list the way it is from KPIs).
_NOT_PAPER_PREDICATE = not_paper_predicate("t.")
# Superseded rows are confirmed-void phantom orphan-flap DUPLICATES
# (orphan-flap hardening #5) — drop them from the list (distinct from the
# un-consolidated orphan_adopt rows, which the note above keeps visible).
_EXCLUDE_SUPERSEDED = exclude_superseded_predicate("t.")
_account_class_wire = account_class_wire

# direction values seen in the wild + their wire-shape side equivalents.
_SIDE_MAP = {
    "buy": "buy",
    "sell": "sell",
    "long": "buy",
    "short": "sell",
}

# exit_reason → closeReason normaliser. Anything matching `reconciler*`
# (e.g. `reconciler_filled`, `reconciler_orphaned`) collapses to
# `reconciler`; the four-known-reasons union matches the dashboard's
# `ClosedTrade.closeReason` type so renderers can switch on it.
_KNOWN_REASONS = {"tp", "sl", "manual"}
_CROSS_REASONS = {"sl_cross": "sl", "tp_cross": "tp"}


from src.web.api.close_reasons import close_reason_label, raw_close_reason  # noqa: E402


def _normalise_side(direction: Any) -> str:
    if not isinstance(direction, str):
        return str(direction or "")
    return _SIDE_MAP.get(direction.strip().lower(), direction.strip().lower())


def _normalise_close_reason(exit_reason: Any) -> Optional[str]:
    if not isinstance(exit_reason, str) or not exit_reason.strip():
        return None
    raw = exit_reason.strip().lower()
    if raw in _KNOWN_REASONS:
        return raw
    # A monitor-decided close at the stop/target level is still a stop/target
    # exit; `strategies.py` already folds them the same way. Without this the
    # SPA labelled bybit_2 trade 6565 (an `sl_cross`) "other" (CLOSE-PNL-NULL).
    if raw in _CROSS_REASONS:
        return _CROSS_REASONS[raw]
    if raw.startswith("reconciler"):
        return "reconciler"
    return "other"


def _decode_notes_closed_at(notes: Any) -> Optional[str]:
    """The reconciler-close path stuffs ``closed_at`` into the trade's
    ``notes`` JSON (see ``src/runtime/order_monitor.py:2237``). We use
    this as a fallback when the trade has no linked order_packages row."""
    if not isinstance(notes, str) or not notes:
        return None
    try:
        decoded = json.loads(notes)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(decoded, dict):
        return None
    val = decoded.get("closed_at")
    return str(val) if val is not None else None


def _unmeasured_zero_reconstruction(row: sqlite3.Row) -> Optional[float]:
    """USD value of a close whose stored ``pnl`` is a 0.0 that means "unvalued".

    ``ib_execution`` closes written before PROV-IB (2026-10-11) stored IB's
    UNSET ``realizedPNL`` (coerced to 0.0) as ``pnl``. ``classify_pnl`` already
    demotes such a row to UNVERIFIED because the row's own entry->exit move is
    non-zero (``ict_scalp_mgc_15m``: 9 rows, 77 contracts at 4169.9 -> 4196.39
    stored 0.0 against -20,397 at the MGC multiplier of 10). Returns the
    ESTIMATED value rebuilt from the row's own entry / exit / qty and the
    instrument multiplier, or ``None`` when the 0.0 is not that case (a genuine
    flat, or a row we cannot value).
    """
    if row["pnl"] is None or float(row["pnl"]) != 0.0:
        return None
    bucket, why = classify_pnl(row)
    if bucket != UNVERIFIED or "is not a measurement" not in why:
        return None
    return compute_realized_pnl(
        entry_price=row["entry_price"], exit_price=row["exit_price"],
        qty=row["position_size"], direction=row["direction"],
        contract_value_usd=contract_value_usd_for(row["symbol"]),
    )


def _row_to_wire(row: sqlite3.Row,
                 trust_map: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    notes_closed_at = _decode_notes_closed_at(row["notes"])
    # Prefer the canonical closed_at COLUMN (P1-B); fall back to the legacy
    # derivation (order_packages.updated_at -> notes.closed_at) for rows that
    # predate the column / its backfill. The column / notes value may be a
    # raw epoch-ms string (reconciler-filled writer) — normalise it to ISO
    # so the dashboard shows a real timestamp, not "1781839121796".
    closed_at = (
        _normalize_closed_at_value(row["closed_at"])
        or row["op_updated_at"]
        or _normalize_closed_at_value(notes_closed_at)
    )
    raw_pnl = row["pnl"]
    # A stored 0.0 that is really "could not value" (see
    # _unmeasured_zero_reconstruction) is rendered null, never $0.00; the
    # rebuilt figure rides beside it labelled ESTIMATED.
    reconstructed = _unmeasured_zero_reconstruction(row)
    if reconstructed is not None:
        raw_pnl = None
    return {
        "id": str(row["id"]),
        "account": row["account_id"],
        # ``accountClass`` ("paper" | "real_money") — the canonical
        # paper/real funding category (trades.account_class, mirrored from
        # config/accounts.yaml). Never null: falls back to is_demo for rows
        # predating the column/backfill.
        "accountClass": _account_class_wire(row["account_class"], row["is_demo"]),
        # ``isDemo`` retained for back-compat (dual-emit). Source: the
        # legacy trades.is_demo boolean, kept in sync with account_class.
        "isDemo": bool(row["is_demo"]),
        "symbol": row["symbol"],
        # ``assetClass`` — coarse reporting bucket for the symbol (crypto /
        # index / commodity / bond / equity / fx / unknown) so a consumer can
        # group/filter closed trades by asset group. Reporting-only,
        # config-driven (config/instruments.yaml) with a heuristic fallback;
        # never null.
        "assetClass": asset_class_for_symbol(row["symbol"]),
        "side": _normalise_side(row["direction"]),
        "pattern": row["strategy_name"] if row["strategy_name"] else None,
        "qty": float(row["position_size"]) if row["position_size"] is not None else 0.0,
        "entryPrice": float(row["entry_price"]) if row["entry_price"] is not None else 0.0,
        "exitPrice": float(row["exit_price"]) if row["exit_price"] is not None else None,
        # 2026-06-04 reporting-cleanup: stop coercing NULL pnl to 0.0 —
        # the reconciler fallback path closes trades with pnl=NULL when
        # the broker close-pnl lookup fails (exit_reason ='reconciler_incomplete'
        # marks them). Coercing to 0 used to render them as "$0.00 closed
        # trade", indistinguishable from a real flat. Now they render as
        # ``realizedPnl: null`` and the consumer shows an em-dash.
        "realizedPnl": round(float(raw_pnl), 4) if raw_pnl is not None else None,
        # ``pnlProvenance`` — is realizedPnl a MEASUREMENT or a manufacture?
        # Lower-cased bucket from provenance.classify_pnl (worst-recognised
        # across pnl_source + exit_price_source in the notes JSON):
        # "measured" | "estimated" | "fabricated" | "unverified". Null when
        # realizedPnl is null (there is no number to grade). Consumers render
        # fabricated/unverified rows with a caveat, never silently alike —
        # the per-row sibling of /performance's pnlCoverage (P0.3, 2026-07-31).
        "pnlProvenance": (
            classify_pnl(row)[0].lower() if raw_pnl is not None else None
        ),
        # ``reconstructedPnl`` — non-null ONLY when the stored pnl was an
        # unvalued 0.0 (realizedPnl is then null): entry/exit/qty x the
        # contract multiplier, provenance ESTIMATED. Not broker truth.
        "reconstructedPnl": (
            round(reconstructed, 4) if reconstructed is not None else None
        ),
        "reconstructedPnlProvenance": (
            "estimated" if reconstructed is not None else None
        ),
        # ``journalTrust`` — is this ACCOUNT's per-row pnl known to disagree
        # with the broker? (2026-08-26.) ``pnlProvenance`` above grades how
        # THIS ROW's number was derived; this grades whether the account's
        # rows reconcile with the venue's wallet at all. They are different
        # questions and a row can be `measured` on an account that does not
        # reconcile — `bybit_2` is exactly that, wallet-truth −$262.52 against
        # a per-row journal sum ~8× smaller.
        #
        # ⚠️ `no_record` IS NOT "trusted". comms/broker_truth_ledger.json is
        # populated by hand from an operator's venue export, so an absent
        # record means nobody has reconciled the account — never that it
        # reconciles. `unreadable` means we could not look. Three states,
        # never collapsed; a consumer that renders anything but
        # `known_divergent` as a clean bill of health has reintroduced the
        # bug (BL-20260826-JOURNAL-READS-DO-NOT-CONSULT-THE-BROKER-TRUTH-LEDGER).
        # collapsed-state: unreadable — this route only SYNTHESISES the
        # `unreadable` fallback map when the ledger read raised (trust_map is
        # None); every real read_state is produced by
        # broker_truth.journal_trust_map and graded per account by
        # journal_trust_for, which is where read/absent are told apart.
        "journalTrust": journal_trust_for(
            row["account_id"], trust_map if trust_map is not None
            else {"read_state": "unreadable", "accounts": {}},
        )["state"],
        "realizedPnlPct": (
            round(float(row["pnl_percent"]), 6)
            if row["pnl_percent"] is not None else None
        ),
        "openedAt": row["timestamp"],
        "closedAt": closed_at,
        "closeReason": _normalise_close_reason(row["exit_reason"]),
        # The truth behind the legacy bucket above (operator 2026-11-29).
        "closeReasonRaw": raw_close_reason(row["exit_reason"]),
        "closeReasonLabel": close_reason_label(row["exit_reason"]),
    }


def _query_closed_trades(
    db_path: Path, limit: int, since: Optional[str],
    account_id: Optional[str] = None,
    include_demo: bool = False,
    offset: int = 0,
) -> "tuple[List[Dict[str, Any]], int]":
    """Return up to *limit* closed trades, newest-first by closedAt
    (``op.updated_at``), filtered by *since* (ISO-8601 UTC) when provided.

    Trades with no linked ``order_packages`` row fall through with
    ``op_updated_at = NULL``; those still appear in the result and use
    ``timestamp`` for ordering + ``notes.closed_at`` (when present) for
    the wire-shape ``closedAt``.

    ``include_demo``: when True, demo-account rows are included alongside
    live rows (each tagged via the ``isDemo`` field). When False (default),
    demo rows are excluded — preserves the pre-2026-06-04 behavior. The
    ``account_id`` filter, when set, always wins (returns only that
    account's rows regardless of this flag).
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        # _CLOSED_AT_SORT_SQL — COALESCE(normalised(t.closed_at),
        # datetime(op.updated_at), datetime(t.timestamp)) — is the ordering
        # key, and the same expression filters *since*. The normalisation
        # converts a raw epoch-ms closed_at (reconciler-filled writer) so it
        # doesn't datetime()-to-NULL and sink below the LIMIT. Backtest rows
        # are excluded so the dashboard never shows synthetic trades.
        sql = """
            SELECT t.id, t.account_id, t.is_demo, t.account_class, t.symbol,
                   t.direction, t.strategy_name,
                   t.position_size, t.entry_price, t.exit_price,
                   t.pnl, t.pnl_percent,
                   t.timestamp, t.closed_at, t.exit_reason, t.notes,
                   op.updated_at AS op_updated_at
            FROM trades t
            LEFT JOIN (
                SELECT linked_trade_id, MIN(updated_at) AS updated_at
                FROM order_packages
                WHERE linked_trade_id IS NOT NULL
                GROUP BY linked_trade_id
            ) op ON op.linked_trade_id = t.id
            WHERE t.status = 'closed'
              AND COALESCE(t.is_backtest, 0) = 0
        """
        sql += _EXCLUDE_SUPERSEDED
        params: List[Any] = []
        if account_id:
            sql += " AND t.account_id = ?"
            params.append(account_id)
        elif not include_demo:
            # Exclude paper-money trades from the live journal view.
            sql += _NOT_PAPER_PREDICATE
        if since:
            sql += f" AND {_CLOSED_AT_SORT_SQL} >= datetime(?)"
            params.append(since)
        # The MATCHING count, computed over the SAME WHERE the page is drawn
        # from and BEFORE the LIMIT is applied. Without it a full page is
        # indistinguishable from an exhausted one: a caller asking for the last
        # 400 closes gets 200 rows and no way to tell "that is all there is"
        # from "you were truncated" — the silent-truncation half of
        # BL-20260906-TRADES-CLOSED-SILENTLY-RETURNS-EMPTY-ABOVE-LIMIT-200-AND-FOR-ANY-SINCE.
        total = int(conn.execute(
            f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0])
        sql += f" ORDER BY {_CLOSED_AT_SORT_SQL} DESC LIMIT ? OFFSET ?"
        params.append(limit)
        params.append(offset)
        cur = conn.execute(sql, params)
        rows = cur.fetchall()
    finally:
        conn.close()
    # ONE ledger read per request, not one per row.
    trust_map = journal_trust_map()
    return [_row_to_wire(r, trust_map) for r in rows], total


@router.get("/trades/closed")
def get_closed_trades(
    response: Response,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    since: Optional[str] = Query(None, max_length=64),
    account_id: Optional[str] = Query(None, max_length=64),
    include_paper: bool = Query(False),
    include_demo: bool = Query(False),
    include_prop: bool = Query(False),
) -> List[Dict[str, Any]]:
    """Return up to ``limit`` closed (non-backtest) trades, newest first.

    ``include_prop=true`` (UI backend item 1, 2026-12-04) also appends the closed PROP trades from the prop journal in the
    same row shape (``accountClass: "prop"``, ``source: "prop_journal"``, SL/TP/R and provenance: see
    :mod:`src.prop.prop_wire`), merged newest-first inside the page. ``X-Prop-State`` says whether the prop journal was
    read (``read`` | ``unreadable`` | ``not_requested``); an unreadable one never reads as "no prop trades".

    Each row carries ``accountClass`` ("paper" | "real_money") plus the
    legacy ``isDemo`` flag so consumers can split paper vs real in their UI.

    Filters:
      - ``account_id`` — return only that account's rows. Takes precedence.
      - ``include_paper=true`` — include paper-money rows alongside
        real-money (default false: real-money only).
      - ``include_demo`` — DEPRECATED alias for ``include_paper`` (kept for
        back-compat). Effective include = include_paper OR include_demo.
      - ``offset`` — page back through the matching set. ``MAX_LIMIT`` caps ONE
        PAGE, not the reachable window: a caller that wants the last 400 closes
        makes two calls. Before this existed the window above the cap was
        UNREACHABLE, and a 422 naming the cap told the caller its request was
        refused without telling it what to do instead.

    **THIS ROUTE EITHER SERVES THE WINDOW OR REFUSES IT WITH A REASON. IT NEVER
    RETURNS A BARE ``[]`` TO MEAN "SOMETHING WENT WRONG"**
    (BL-20260906-TRADES-CLOSED-SILENTLY-RETURNS-EMPTY-ABOVE-LIMIT-200-AND-FOR-ANY-SINCE). This is the
    route a performance review grades from, so an unreadable journal rendering
    as *"no closed trades yet"* is a clean, confident, WRONG negative — the
    §"Collapsed states" failure applied to a whole endpoint: *we could not look*
    and *we looked and there is nothing* had one representation.

      * missing DB / locked DB / sqlite error / unexpected error → **503**
        with a machine-readable ``reason``. The four are distinguished, because
        they have different remedies.
      * ``limit`` above ``MAX_LIMIT`` → **422** (FastAPI's own bound), already
        naming the cap. That is a refusal WITH a reason and is correct — but see
        ``offset`` above for how to reach the window anyway.
      * a genuinely empty result → **200** with ``[]``. That is the ONLY thing
        an empty list may mean.

      * an unparseable ``since`` → **422** with ``filter_state: "unparsed"``
        (a bare ``+00:00`` in a URL decodes to a space -- encode it ``%2B``).
        Before this it matched nothing and returned ``[]``
        (PI-20261005-MWOP8C4X-0003). A parsed/absent filter is reported in the
        ``X-Filter-State`` header (``parsed`` | ``none``).

    Two response headers make truncation distinguishable from exhaustion —
    without them a full page and a complete answer render identically:

      * ``X-Total-Count`` — rows matching the filters BEFORE ``limit``/``offset``
      * ``X-Has-More``  — ``"true"``/``"false"``; whether rows remain after this page

    They are headers rather than a wrapper object on purpose: the SPA's
    ``ClosedTrade[]`` contract is an ARRAY, and changing the body shape to add
    metadata would break the only live consumer.
    """
    effective_include = include_paper or include_demo
    # 422 (filter_state "unparsed") on a bad value -- never a bare [].
    since, filter_state = parse_since(since)
    response.headers["X-Filter-State"] = filter_state
    if not _DB_PATH.exists():
        # NOT an empty journal — we could not look at one. A caller that reads
        # this as "no closed trades" has been handed a false negative.
        raise HTTPException(
            status_code=503,
            detail={"error": "journal_unavailable", "reason": "db_file_missing",
                    "path": _DB_PATH.name},
        )
    try:
        rows, total = _query_closed_trades(
            _DB_PATH, limit, since, account_id=account_id,
            include_demo=effective_include, offset=offset,
        )
    except sqlite3.OperationalError as exc:
        # Locked / schema-mismatched / unreadable file. Separated from the
        # generic sqlite3.Error below because "the DB is busy" is a RETRY and
        # "the schema is wrong" is a DEPLOY — different remedies, so they must
        # not share one message.
        logger.exception("trades_closed: sqlite operational failure")
        raise HTTPException(
            status_code=503,
            detail={"error": "journal_unavailable", "reason": "db_operational",
                    "detail": str(exc)},
        ) from exc
    except sqlite3.Error as exc:  # allow-silent: NOT silent — logged (logger.exception) and RE-RAISED as a 503 naming `db_read_failed`; this handler is the FIX for the bare-[] this guard exists to catch (MI-144)
        logger.exception("trades_closed: sqlite read failed")
        raise HTTPException(
            status_code=503,
            detail={"error": "journal_unavailable", "reason": "db_read_failed",
                    "detail": str(exc)},
        ) from exc
    except Exception as exc:  # noqa: BLE001  # allow-silent: NOT silent — logged and RE-RAISED as a 503 naming `unexpected_error`; the blanket catch is deliberate so an unforeseen failure still REFUSES rather than 500-ing or emptying (MI-144)
        logger.exception("trades_closed: unexpected error")
        raise HTTPException(
            status_code=503,
            detail={"error": "journal_unavailable", "reason": "unexpected_error"},
        ) from exc
    prop_state = "not_requested"
    if include_prop and not account_id and offset > 0:
        prop_state = "first_page_only"  # merged into offset 0 only: a merged sort cannot be paged by the main journal's offset
    elif include_prop and not account_id:
        try:
            from src.prop import prop_wire

            prop_rows = prop_wire.closed_rows(prop_wire.read_prop_fills(), since)
            prop_state = "read"
            if prop_rows:
                # Merge inside the window the caller asked for: the main page is already offset/limited, so draw the prop
                # rows that sort into the same span (newest-first) and keep the total honest.
                total += len(prop_rows)
                rows = sorted(rows + prop_rows, key=lambda r: r.get("closedAt") or "", reverse=True)[:limit]
        except Exception:  # noqa: BLE001  # allow-silent: NOT silent — the header says unreadable; the main rows still serve
            logger.warning("trades_closed: prop journal read failed", exc_info=True)
            prop_state = "unreadable"
    response.headers["X-Prop-State"] = prop_state
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Has-More"] = "true" if (offset + len(rows)) < total else "false"
    return rows
