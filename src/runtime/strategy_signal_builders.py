"""Per-strategy signal builder functions — extracted from pipeline.py (PR-6).

Each builder fetches candles, calls the strategy unit, and returns a
pipeline-shape signal dict: {symbol, side, price, stop_loss, take_profit,
meta}. No qty — sizing is the per-account RiskManager's job (S-026 G1).

The module-level ``_build_killzone_exchange`` shim is kept as a named
attribute so tests can monkeypatch it: ``monkeypatch.setattr(
strategy_signal_builders, "_build_killzone_exchange", ...)``.

S3 (M11): every builder now also attaches a typed ``SignalPackage`` under
``sig["signal_package"]`` via ``_with_signal_package()``. All existing dict
keys are preserved unchanged — live pipeline consumers are unaffected.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from src.runtime.regime import detect_regime, detect_vol_regime
from src.utils.signal_audit_logger import log_signal

logger = logging.getLogger(__name__)


def _stamp_regime_on_meta(
    meta: Dict[str, Any],
    candles_df: Any,
    *,
    symbol: Optional[str] = None,
    timeframe: Optional[str] = None,
) -> Dict[str, Any]:
    """Stamp the trend + vol regime axes onto a signal's meta dict.

    Phase 2 of the regime router carries the detector's verdict through
    ``signal.meta`` so ``intent_from_signal`` can attach it to the typed
    ``StrategyIntent`` and ``aggregate_intents`` can evaluate the policy
    table in shadow mode (log-only, no enforcement). Mirrors the phase-1
    audit-row stamp (``_stamp_regime``) — same fields (``regime``,
    ``adx_14``, ``regime_source``), same setdefault semantics (a builder
    that pre-computed its own regime is not overwritten), same
    "never raise" contract (phase-2 is observability-only).

    S-MLOPT-S15b adds the **vol axis**: when ``symbol`` + ``timeframe`` are
    given, the vol-regime detector classifies the same candles into
    ``calm`` / ``volatile`` against the deployed head's frozen ``vol_bucket``
    edges (``vol_regime`` + ``rolling_log_return_vol`` + ``vol_regime_source``).
    Absent a frozen spec for ``(symbol, timeframe)`` — or when called without
    them — ``vol_regime`` stays ``unknown`` and the 2-D policy falls through to
    permissive, leaving the tick unchanged. Observe-only.

    Returns the meta dict for fluent chaining.
    """
    try:
        rg = detect_regime(candles_df)
        meta.setdefault("regime", rg["regime"])
        meta.setdefault("adx_14", rg["adx"])
        meta.setdefault("regime_source", rg["source"])
    except Exception:  # noqa: BLE001 — observability-only, never break a tick
        meta.setdefault("regime", "unknown")
        meta.setdefault("adx_14", None)
        meta.setdefault("regime_source", "adx-14")
    try:
        vr = detect_vol_regime(candles_df, symbol=symbol, timeframe=timeframe)
        meta.setdefault("vol_regime", vr["vol_regime"])
        meta.setdefault("rolling_log_return_vol", vr["rolling_log_return_vol"])
        meta.setdefault("vol_regime_source", vr["source"])
    except Exception:  # noqa: BLE001 — observability-only, never break a tick
        meta.setdefault("vol_regime", "unknown")
        meta.setdefault("rolling_log_return_vol", None)
        meta.setdefault("vol_regime_source", "vol-bucket-edges")
    return meta


def _stamp_trend_align_on_meta(meta: Dict[str, Any], candles_df: Any, *, symbol: Optional[str] = None,
                               timeframe: Optional[str] = None, direction: Any = None,
                               fetch_d1: Any = None) -> Dict[str, Any]:
    """Stamp TREND-ALIGN-V1 (row TREND-ALIGNMENT-FEATURE step 3) onto a signal's meta as ``meta.trend_align``.

    OBSERVE-ONLY: a tag, never a gate — nothing downstream reads it to suppress or size a trade. The LEG label comes from
    ``candles_df`` (the leg's own decision frame); the D1 label needs 1d candles, fetched best-effort via ``fetch_d1`` (a
    0-arg callable; for a 1d leg the leg frame is reused). Any failure leaves a null label with a reason and never raises
    (same contract as ``_stamp_regime_on_meta``). ``setdefault`` so a builder that pre-stamped is not overwritten."""
    try:
        from src.runtime.trend_alignment import meta_for_entry
        d1 = None
        if str(timeframe) != "1d" and callable(fetch_d1):
            try:
                d1 = fetch_d1()
            except Exception:  # noqa: BLE001 — a 1d fetch failure must not break a tick; D1 stays null
                d1 = None
        meta.setdefault("trend_align", meta_for_entry(candles_df, d1, direction, timeframe))
    except Exception:  # noqa: BLE001 — observability-only, never break a tick
        meta.setdefault("trend_align", {"definition": "TREND-ALIGN-V1", "LEG": {"label": None, "missing_reason": "error"},
                                        "D1": {"label": None, "missing_reason": "error"}, "agreement": "other"})
    return meta


def _stamp_trend_align_on_signal(sig: Dict[str, Any], candles_df: Any, *, symbol: Optional[str] = None,
                                 timeframe: Optional[str] = None, exchange: Any = None,
                                 candle_symbol: Optional[str] = None) -> Dict[str, Any]:
    """Row TREND-ALIGN-LABEL-ALL: stamp ``meta.trend_align`` (TREND-ALIGN-V1, LEG + D1) on an ACTIONABLE signal.

    LABEL ONLY -- nothing reads it to decide, size or bracket; it changes no key of ``sig`` other than
    ``sig["meta"]["trend_align"]`` (pinned by tests/test_trend_align_label_all.py). A non-actionable signal
    (side none) is returned untouched, so a tick that emits nothing costs nothing. The D1 frame is ONE
    ``fetch_candles(<symbol>, "1d", limit=200)`` through the builder's own exchange client, only on an actionable
    signal; it goes through the shared candle cache (a Bybit symbol shares one slot across legs and accounts) and a
    failure leaves D1 null with a reason. Never raises (``_stamp_trend_align_on_meta``'s contract)."""
    try:
        side = str(sig.get("side") or "").strip().lower()
        if side not in ("buy", "sell"):
            return sig
        # TREND-ALIGN-D1-LATENCY-TEST (pre-registered rule TRIPPED 2026-11-15 16:21Z): no 1d fetch on the order path.
        # A daily leg labels D1 from its own frame (unchanged); a non-daily leg gets D1 null with reason d1_off_path and
        # the ESTIMATED backfill labeller computes it off-path. The LEG label is unchanged.
        meta = sig.setdefault("meta", {})
        pre_stamped = "trend_align" in meta
        _stamp_trend_align_on_meta(meta, candles_df, symbol=symbol, timeframe=timeframe, direction=side, fetch_d1=None)
        ta_node = meta.get("trend_align")
        if str(timeframe) != "1d" and isinstance(ta_node, dict) and not pre_stamped:
            from src.runtime.trend_alignment import D1_OFF_PATH_REASON, agreement as _agreement
            ta_node["D1"] = {"label": None, "missing_reason": D1_OFF_PATH_REASON, "adx": None, "pdi": None, "mdi": None,
                             "regime_label": None, "bar_close_used": None, "n_bars_used": None}
            try:
                ta_node["agreement"] = _agreement(ta_node.get("LEG") or {}, ta_node["D1"])
            except Exception:  # noqa: BLE001 -- observability-only
                ta_node["agreement"] = "other"
    except Exception:  # noqa: BLE001 -- observability-only, never break a tick
        logger.debug("trend_align stamp failed for %s", symbol, exc_info=True)
    return sig


def _stamp_regime(payload: Dict[str, Any], candles_df: Any) -> Dict[str, Any]:
    """Stamp the ADX-14 regime detector's output onto an eval audit row.

    Phase 1 of the regime router (``PERF-20260601-002`` step 2): every
    per-strategy ``*_eval`` row in ``signal_audit.jsonl`` carries the
    regime + ADX value computed on the same candles the strategy was
    evaluated against (per-strategy timeframe — matches how the
    regime-roster matrix was measured). Pure observability — no
    enforcement, no decision change. Returns the payload (mutated in
    place) so call sites stay one-liners:
    ``log_signal(_stamp_regime({...eval row...}, candles_df))``.

    The detector NEVER raises; missing columns / empty frames / NaN
    bars produce ``regime="unknown"``, ``adx_14=None``. ``setdefault`` is
    used so a builder that has its own ADX (e.g. fade/fvg gate on it)
    can pre-set ``regime``/``adx_14`` and we won't clobber it.
    """
    try:
        rg = detect_regime(candles_df)
        payload.setdefault("regime", rg["regime"])
        payload.setdefault("adx_14", rg["adx"])
        payload.setdefault("regime_source", rg["source"])
    except Exception:  # noqa: BLE001 — observability-only, never break a tick
        payload.setdefault("regime", "unknown")
        payload.setdefault("adx_14", None)
        payload.setdefault("regime_source", "adx-14")
    # Frame fingerprint for the live-vs-replay parity check
    # (scripts/ops/live_replay_parity.py): the open time and close of the LAST
    # row of the frame this decision ran on. Without them the replay has to
    # infer the decision bar from logged_at_utc and can only bracket the
    # forming-bar close inside a 15m candle; with them a candle mismatch is
    # exact. Observability only, never raises, never changes a decision.
    try:
        last = candles_df.iloc[-1]
        ts = last["timestamp"]
        if hasattr(ts, "timestamp"):
            payload.setdefault("bar_open_ts", float(ts.timestamp()))
        payload.setdefault("bar_close", float(last["close"]))
    except Exception:  # noqa: BLE001 — observability-only, never break a tick
        pass
    return payload


def _build_killzone_exchange(settings: dict):
    """Shim — canonical home is ``src.runtime.market_data._build_exchange_client``."""
    from src.runtime.market_data import _build_exchange_client
    return _build_exchange_client(settings)


def _publish_liquidity_state(symbol: str, candles_df: Any) -> None:
    """Best-effort hook to persist per-symbol liquidity zones."""
    try:
        from src.runtime.liquidity_state import write_state
        write_state(symbol, candles_df)
    except Exception:
        logger.exception("liquidity state publish failed for symbol=%s", symbol)


def _log_market_closed_report_only(strategy_id: str, symbol: Any, reason: str) -> None:
    """GATE-MARKET-HOURS, report-only (operator 2026-11-12 decisions page, Gates tab).

    Record: ``comms/gates/gate_decisions_2026-11-12.json``. Until 2026-11-12 every
    us_equity / fx builder returned ``side=none`` when ``market_hours.is_market_open``
    read closed. The operator decided it may exist as a check but not a gate: *"If the
    market is closed the trade won't go through, it can exist as a check but not a
    gate."* So the builder now carries on and builds its signal, and this logs the
    market state with a named cause. The venue's own answer (reject, or queue for the
    open) is the outcome. Best-effort: an audit failure never changes the signal.
    """
    logger.info(
        "%s: market reads closed (%s) for %s — building the signal anyway "
        "(GATE-MARKET-HOURS report-only; the venue answers)", strategy_id, reason, symbol,
    )
    try:
        log_signal({
            "event": "market_closed_report_only",
            "strategy": strategy_id,
            "symbol": symbol,
            "cause": reason,
        })
    except Exception:  # a report never changes the signal
        logger.exception("%s: market-closed report emit failed", strategy_id)


def _with_signal_package(strategy_id: str, sig: dict) -> dict:
    """Attach a typed SignalPackage to a builder result dict (S3 wiring).

    Purely additive — all existing dict keys are preserved unchanged.
    Downstream pipeline consumers that expect a plain dict are unaffected.
    S4 (allocator wiring) will consume sig["signal_package"] directly.
    """
    from datetime import datetime, timezone
    from src.core.signal_contract import SignalPackage
    raw_side = sig.get("side", "none")
    sp_side: str = {"buy": "long", "sell": "short"}.get(raw_side, "none")
    sig["signal_package"] = SignalPackage(
        strategy_id=strategy_id,
        symbol=str(sig.get("symbol", "")),
        account_id="",  # bound by allocator in S4
        side=sp_side,  # type: ignore[arg-type]
        entry_price=sig.get("price") or sig.get("entry_price"),
        stop_loss=sig.get("stop_loss"),
        take_profit=sig.get("take_profit"),
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        raw={k: v for k, v in sig.items() if k != "signal_package"},
        source_context=dict(sig.get("meta") or {}),
    )
    return sig


def _resolve_side_filter(cfg: dict) -> str:
    """Resolve a strategy's directional gate to ``"long" | "short" | "both"``.

    One reusable gate for the trend + pullback signal builders (Tier-1 capability
    added 2026-07-30 for the crypto short-only fine-tunes — the alt-crypto LONG
    side is a persistent bearish-regime drag on ``sol_pullback_2h`` /
    ``trend_donchian_xrp_4h``; see docs/research/crypto-finetune-proposals-2026-07-30.md).

    Precedence:
      1. an explicit ``side_filter: long|short|both`` in the strategy config wins;
      2. otherwise the legacy ``long_only: true`` maps to ``"long"`` (back-compat
         — the pre-existing flag on trend_donchian variants);
      3. otherwise the default is ``"both"`` (two-sided — omitting the key never
         strands a side, per the two-execution-gate discipline).

    An unrecognised ``side_filter`` value is ignored (warned) and resolution falls
    back to the ``long_only``/``both`` rule rather than silently gating a side.
    """
    raw = cfg.get("side_filter")
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in ("long", "short", "both"):
            return val
        logger.warning(
            "side_filter=%r unrecognised (expected long|short|both) — "
            "falling back to long_only/both resolution", raw)
    return "long" if bool(cfg.get("long_only", False)) else "both"


def _side_filter_suppresses(direction: str, side_filter: str) -> bool:
    """True when ``side_filter`` suppresses this signal's ``direction``.

    ``both`` never suppresses; ``long`` suppresses shorts; ``short`` suppresses
    longs. ``direction`` is the order package's ``"long"``/``"short"``.
    """
    if side_filter == "long":
        return direction != "long"
    if side_filter == "short":
        return direction != "short"
    return False


def _side_filter_reason(side_filter: str) -> str:
    """Audit/meta reason string for a side_filter suppression.

    The ``long`` gate keeps the legacy ``short_suppressed_long_only`` string
    (back-compat: the pre-existing ``long_only`` flag and downstream analytics
    key on it); the new ``short`` gate uses the symmetric
    ``long_suppressed_short_only``.
    """
    return (
        "short_suppressed_long_only" if side_filter == "long"
        else "long_suppressed_short_only"
    )


def _pullback_cooldown_skip(name: str, cfg: dict, candles_df) -> Tuple[Optional[str], bool]:
    """Entry cooldown for the htf_pullback family → ``(skip_reason | None, record_decision)``.

    Harness-equal to ``scripts/backtest_pullback.py --cooldown-bars`` (an entry on
    bar ``i`` needs ``i >= exit_idx + 1 + cooldown_bars``); the rule and its
    adapters live in ``src.units.strategies.htf_pullback_trend_2h``
    (STRAT-COOLDOWN16-LIVE-IMPL). Called only once ``order_package`` produced an
    actionable package, so an undeclared leg never pays the journal read.

    * ``cooldown_bars`` absent / 0 → ``(None, True)`` without touching the journal:
      byte-identical to the builder before the key existed.
    * ``cooling`` → ``(reason, True)``: a COMPLETED decision (the bar is decided,
      no entry), the live twin of the harness skipping the bar.
    * ``unreadable`` (journal or frame timestamps could not be read) →
      ``(reason, False)``: no entry THIS tick and the closed bar is NOT recorded,
      so the next tick decides it again (contained per item and retried, the
      pairs sleeve's ``unreadable`` discipline; logged at ERROR every time).
    """
    from src.units.strategies.htf_pullback_trend_2h import (
        entry_cooldown_state, last_strategy_close, resolve_cooldown_bars)

    cd = resolve_cooldown_bars(cfg)
    if cd <= 0:
        return None, True
    from src.utils.paths import trade_journal_db_path

    last = last_strategy_close(name, str(trade_journal_db_path()))
    state = entry_cooldown_state(cd, last, candles_df)
    if state == "clear":
        return None, True
    if state == "cooling":
        reason = (f"Strategy '{name}': entry cooldown -- last close {last[1].isoformat()} is "
                  f"inside cooldown_bars={cd} (harness next_idx = exit_idx + 1 + cooldown_bars), "
                  "non-actionable.")
        logger.info("%s: %s", name, reason)
        return reason, True
    reason = f"Strategy '{name}': entry cooldown unreadable (journal={last[0]}) -- no entry this tick, retried."
    logger.error("%s: %s", name, reason)
    return reason, False


# Per-process shadow predictor cache for the signal-builder path.
# Keyed by (strategy_name, tuple(resolved_model_ids)) so a config reload
# or registry promotion that changes the resolved set gets a fresh
# resolution. The coordinator keeps its own _shadow_predictors_cache for
# the order_package() path — which is dead in the multiplexed live
# pipeline — so this cache covers the signal-builder path that bypasses
# the coordinator.
_SHADOW_PREDICTOR_CACHE: dict = {}

# Sentinel distinguishing "key absent / None" (auto-wire) from an
# explicit "shadow_model_ids: []" (opt-out), mirroring
# Coordinator._get_shadow_predictors.
_SHADOW_IDS_MISSING = object()


def _resolve_shadow_predictors(strategy_name: str, strat_cfg: dict) -> list:
    """Resolve the shadow predictor list for a strategy's signal-builder path.

    Mirrors ``Coordinator._get_shadow_predictors`` tri-state semantics
    (the 2026-05-19 auto-wire default), which the previous vwap-only
    emitter did not — it read ``shadow_model_ids`` directly and returned
    on the empty/omitted case, so the auto-wire default (every strategy
    omits the key) silenced shadow observation entirely in the live
    multiplexed pipeline:

      * ``shadow_model_ids`` missing / None — auto-wire every model at
        ``target_deployment_stage == "shadow"`` from the registry.
      * ``shadow_model_ids: []`` — explicit opt-out, no predictors.
      * ``shadow_model_ids: [...]`` — exactly those ids (the factory
        still applies its own per-id stage gate).

    Cached per (strategy, resolved ids). Never raises — any failure
    yields an empty list so the signal-builder hot path is unaffected.
    """
    try:
        raw_ids = strat_cfg.get("shadow_model_ids", _SHADOW_IDS_MISSING)
        auto_wire = raw_ids is _SHADOW_IDS_MISSING or raw_ids is None
        explicit_ids = [] if auto_wire else list(raw_ids)
        if not auto_wire and not explicit_ids:
            return []  # explicit opt-out
        from pathlib import Path
        from ml.registry.model_registry import ModelRegistry
        from ml.shadow.factory import (
            DEFAULT_REGISTRY_ROOT,
            discover_shadow_stage_model_ids,
            resolve_predictors,
        )
        from src.utils.paths import runtime_logs_dir
        registry_root = Path(
            strat_cfg.get("_shadow_registry_root") or DEFAULT_REGISTRY_ROOT
        )
        configured_log = strat_cfg.get("_shadow_log_path")
        log_path = (
            Path(configured_log) if configured_log
            else runtime_logs_dir() / "shadow_predictions.jsonl"
        )
        registry = ModelRegistry(registry_root)
        # Symbol-aware auto-wire (2026-06-18): restrict the auto-discovered
        # shadow set to models trained on THIS strategy's symbol (or the
        # symbol-agnostic `symbol_scope: all` decision models). Without this,
        # an alt/futures strategy auto-wires BTC-only regime heads that score
        # it out-of-distribution and pollute those heads' shadow track record.
        _syms = strat_cfg.get("symbols") or []
        _strat_symbol = _syms[0] if _syms else None
        ids = (
            discover_shadow_stage_model_ids(registry, symbol=_strat_symbol)
            if auto_wire else explicit_ids
        )
        if not ids:
            return []
        cache_key = (strategy_name, tuple(ids))
        if cache_key not in _SHADOW_PREDICTOR_CACHE:
            _SHADOW_PREDICTOR_CACHE[cache_key] = resolve_predictors(
                list(ids), registry, log_path=log_path,
            )
        return _SHADOW_PREDICTOR_CACHE[cache_key]
    except Exception:  # noqa: BLE001
        logger.warning(
            "%s: shadow predictor resolve failed", strategy_name, exc_info=False
        )
        return []


def influencing_conviction_block(
    strategy_name: str,
    confidence: float,
    captured: Dict[str, Any],
    *,
    direction: str,
    calibrators: Any = None,
    regime_alignment: Any = None,
) -> Dict[str, Any]:
    """The ``meta["conviction_influencing"]`` block: the ONLY conviction the order path reads.

    ML-SHADOW-NO-ORDER-HANDLE (operator 2026-11-12, "handled through structuring the functionality
    correctly, not with a gate"): built from ``influencing_scores(captured)`` -- the advisory+ subset --
    so a shadow-stage score is never an input to it. ``conviction_sizing`` (apply and annotate) and
    ``allocator_ev.intent_allocation_score`` (slice allocation) read this block and nothing else; the
    observe-only blend that includes shadow scores stays in ``meta["conviction"]`` for the soak and
    analytics, where no order-path reader looks.
    """
    from src.runtime.conviction import compute_conviction
    from src.runtime.conviction_inputs import build_conviction_inputs, influencing_scores

    inputs, prov = build_conviction_inputs(
        strategy_name, confidence, influencing_scores(captured),
        calibrators=calibrators, direction=direction,
        regime_alignment=regime_alignment,
    )
    return {**compute_conviction(inputs).to_dict(), "provenance": prov}


def conviction_stamp(
    strategy_name: str,
    confidence: float,
    captured: Dict[str, Any],
    *,
    direction: str,
    calibrators: Any = None,
    regime_alignment: Any = None,
) -> Dict[str, Any]:
    """The OBSERVE-ONLY ``meta["conviction"]`` block stamped at signal time.

    ``conviction`` blends every captured score, SHADOW-stage included: it is the soak number and is
    read by analytics only. ``influencing`` repeats the advisory+-only conviction for those readers.
    No order-path function reads this block: they read ``meta["conviction_influencing"]``
    (``influencing_conviction_block``), which is built without shadow inputs.
    """
    from src.runtime.conviction import compute_conviction
    from src.runtime.conviction_inputs import build_conviction_inputs

    conv_inputs, conv_prov = build_conviction_inputs(
        strategy_name, confidence, captured,
        calibrators=calibrators, direction=direction,
        regime_alignment=regime_alignment,
    )
    conv = compute_conviction(conv_inputs)
    infl = influencing_conviction_block(
        strategy_name, confidence, captured, direction=direction,
        calibrators=calibrators, regime_alignment=regime_alignment,
    )
    return {
        **conv.to_dict(), "provenance": conv_prov,
        "influencing": infl["conviction"],
        "influencing_provenance": infl["provenance"],
    }


def _emit_shadow_preds(
    strategy_name: str,
    sig: dict,
    strat_cfg: dict,
    symbol: str,
    *,
    timeframe: str = "",
    candles_df: Any = None,
) -> None:
    """Emit shadow predictions for an actionable signal (side=buy/sell).

    Called as a side-effect from each strategy's signal builder. Per WS7:
    zero effect on order placement or trading decisions — data gathering
    only. Swallows all exceptions so a factory failure never breaks the
    signal-builder hot path.

    Regime-model wiring (2026-05-22): regime classifiers key on
    ``vol_bucket``, which the trade-signal row lacks — so before this they
    fell to their training marginal and logged a constant score every
    tick. Each predictor is now scored on a row tailored to it: a regime
    model whose ``(symbol, timeframe)`` match this signal's gets the live
    ``vol_bucket`` computed from ``candles_df`` against the edges frozen
    in its model state; a mismatched regime model is skipped; everything
    else is scored on the base trade-signal row exactly as before. See
    ``src/runtime/regime_shadow.py``.
    """
    # Setup-candidates decision-time features (B2, plan
    # docs/plans/ml-live-promotion-plan-2026-10-29.md § 4): computed once from the
    # leg's CLOSED candles by the dataset family's own functions and stashed on
    # the signal meta, so the execution-time advisory path
    # (src.runtime.advisory_sizing) reads the same numbers the shadow path does.
    # Stamped before the predictor check: an advisory-stage head scores at
    # execution even when no shadow model is resolved here.
    try:
        from src.runtime.closed_bars import drop_forming_bar
        from src.runtime.setup_features import stash_decision_features

        if sig.get("side") in ("buy", "sell"):
            sig_meta0 = sig.get("meta")
            if not isinstance(sig_meta0, dict):
                sig_meta0 = {}
                sig["meta"] = sig_meta0
            stash_decision_features(
                sig_meta0,
                drop_forming_bar(candles_df, str(timeframe or "")),
                str(sig.get("symbol") or symbol),
                str(timeframe or ""),
            )
    except Exception:  # noqa: BLE001 — observe-only, never strand a signal
        pass
    try:
        predictors = _resolve_shadow_predictors(strategy_name, strat_cfg)
        if not predictors:
            return
        from src.runtime.shadow_adapter import capture_shadow_preds
        from src.runtime.regime_shadow import (
            closes_from_candles,
            feature_row_for_predictor,
        )
        from src.runtime.setup_features import META_KEY, row_for_predictor
        meta = sig.get("meta") or {}
        sig_symbol = str(sig.get("symbol") or symbol)
        base_row = {
            "strategy_name": strategy_name,
            "symbol": sig_symbol,
            "direction": "long" if sig.get("side") == "buy" else "short",
            "confidence": float(
                sig.get("confidence") or meta.get("confidence") or 0.0
            ),
            "setup_type": str(meta.get("setup_type") or ""),
            "killzone": str(meta.get("killzone") or ""),
        }
        # Regime features on the last CLOSED bar — training rows are closed
        # bars; the live frame ends on the forming one (FIX-CA-23).
        from src.runtime.closed_bars import drop_forming_bar

        candles_df = drop_forming_bar(candles_df, str(timeframe or ""))
        closes = closes_from_candles(candles_df)
        captured: dict[str, dict[str, Any]] = {}
        for predictor in predictors:
            row = feature_row_for_predictor(
                predictor,
                base_row,
                closes=closes,
                symbol=sig_symbol,
                timeframe=str(timeframe or ""),
                candles_df=candles_df,
            )
            if row is None:
                continue  # mismatched regime model — skip (don't log a constant)
            # A setup_candidates head (frozen serve_spec) gets its training row;
            # every other head gets ``row`` unchanged.
            row, _setup_state = row_for_predictor(predictor, row, meta.get(META_KEY))
            # One predictor per call preserves the per-model try/except
            # isolation + ShadowPredictor type-check. capture_shadow_preds
            # runs the same single predict() (so the audit log is unchanged)
            # but returns the score so we can persist the ML decisions onto
            # the order package — observe-only, never fed back into the order.
            captured.update(
                capture_shadow_preds([predictor], row)
            )
        # Stamp the per-model scores onto the signal's meta so they flow with
        # the signal → intent → order_packages.meta and get persisted as part
        # of the trade record (a cheap SELECT later, instead of recompiling
        # from the prediction log). Mutate sig["meta"] in place (sig.get(...)
        # may have returned a detached copy above).
        if captured:
            sig_meta = sig.get("meta")
            if not isinstance(sig_meta, dict):
                sig_meta = {}
                sig["meta"] = sig_meta
            existing = sig_meta.get("model_scores")
            if isinstance(existing, dict):
                existing.update(captured)
            else:
                sig_meta["model_scores"] = captured
        # OBSERVE-ONLY unified conviction (design doc § 3 / § 4a, P1). Blends the
        # strategy's calibrated signal confidence with the captured model scores
        # (each gated by its own stage) into a single conviction, stamped on meta
        # alongside model_scores. The observed blend is never read back into an
        # order; the order path reads ``conviction_influencing``, built from
        # advisory+ scores only (ML-SHADOW-NO-ORDER-HANDLE).
        try:
            from src.runtime.conviction_inputs import (
                load_calibrators_cached,
                load_regime_alignment_cached,
            )

            sig_meta2 = sig.get("meta")
            if isinstance(sig_meta2, dict):
                _cals, _ra = load_calibrators_cached(), load_regime_alignment_cached()
                sig_meta2["conviction"] = conviction_stamp(
                    strategy_name, base_row["confidence"], captured,
                    direction=base_row["direction"],
                    calibrators=_cals, regime_alignment=_ra,
                )
                # The order path's conviction: built from advisory+ scores only.
                sig_meta2["conviction_influencing"] = influencing_conviction_block(
                    strategy_name, base_row["confidence"], captured,
                    direction=base_row["direction"],
                    calibrators=_cals, regime_alignment=_ra,
                )
        except Exception:  # noqa: BLE001 — observe-only, never strand a signal
            pass
    except Exception:  # noqa: BLE001
        logger.warning(
            "%s: shadow prediction emit failed", strategy_name, exc_info=False
        )


def turtle_soup_signal_builder(settings: dict) -> Dict[str, Any]:
    """Sweep + reversal at 15m. S-012 PR C3 wires it into the multiplexer.

    Calls the units-layer ``src.units.strategies.turtle_soup.order_package``
    so the same signal logic exercised by tests/test_s012_turtle_soup.py
    is what runs in production. Routes through the same pipeline-level
    signal shape used by VWAP / killzone / ict so downstream consumers
    (multiplexer, RiskManager, order layer) need no changes.

    Returns
    -------
    dict
        Pipeline signal: {symbol, side, price, stop_loss, take_profit,
        meta, signal_package} where side ∈ {"buy", "sell", "none"}.
        ``signal_package`` is a typed ``SignalPackage`` (S3 wiring).
        S-026 G1: no qty — sizing is the per-account RiskManager's job.
    """
    from src.units.strategies.turtle_soup import order_package
    from src.runtime.market_data import fetch_candles

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))
    timeframe = settings.get("TURTLE_SOUP_TIMEFRAME", settings.get("timeframe", "15m"))

    # Construct the connector through the local shim (patched by
    # existing tests) and hand it to fetch_candles.
    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"Turtle Soup: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. "
            "Check that the exchange connection is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe}
    # Merge per-strategy params from config/strategies.yaml when available.
    try:
        from src.units.strategies import load_strategy_config
        params = load_strategy_config().get("turtle_soup", {})
        cfg.update(params)
    except Exception as exc:
        logger.warning("Turtle Soup: could not load strategies.yaml params (%s); using adapter defaults", exc)

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        # No setup in the lookback window — return a flat signal, not an error.
        # Surface per-stage rejection counts when the detector attached
        # them so the audit log can answer "which gate killed this
        # candidate". See src/units/strategies/turtle_soup.py for the
        # gate ordering (sweep depth → reversal close → body strength).
        stage_rejections = getattr(exc, "stage_rejections", None)
        logger.info(
            "Turtle Soup: no actionable signal (%s) stage_rejections=%s",
            exc, stage_rejections,
        )
        # The multiplexer absorbs per-strategy ``side=none`` signals
        # and emits one combined ``strategy=multiplexed`` row per tick,
        # so the per-strategy meta we attach below is invisible in the
        # audit JSONL on flat ticks. Land a dedicated turtle-only row
        # (``event=turtle_soup_eval``) directly so the stage_rejections
        # data the operator needs to tune cadence is queryable in
        # ``signal_audit.jsonl`` regardless of multiplexer routing.
        # Best-effort — never let an audit failure break the strategy.
        try:
            log_signal(_stamp_regime(
                {
                    "event": "turtle_soup_eval",
                    "strategy": "turtle_soup",
                    "symbol": symbol,
                    "side": "none",
                    "reason": str(exc),
                    "stage_rejections": stage_rejections,
                }
            , candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("Turtle Soup: dedicated audit emit failed")
        meta: Dict[str, Any] = {
            "strategy_name": "turtle_soup",
            "reason": str(exc),
        }
        if stage_rejections is not None:
            meta["stage_rejections"] = stage_rejections
        return _with_signal_package("turtle_soup", {
            "symbol": symbol,
            "side": "none",
            "meta": meta,
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "Turtle Soup: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    # Mirror of the no-signal path's dedicated audit row: every
    # turtle eval lands a row keyed off ``event=turtle_soup_eval`` so
    # the operator can reconstruct cadence + stage rejections per
    # tick even when the multiplexer routes a different strategy's
    # signal through the main pipeline_result row.
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime(
            {
                "event": "turtle_soup_eval",
                "strategy": "turtle_soup",
                "symbol": symbol,
                "side": side,
                "entry": pkg["entry"],
                "sl": pkg["sl"],
                "tp": pkg["tp"],
                "confidence": pkg["confidence"],
                "bars_back_of_setup": pkg_meta.get("bars_back_of_setup"),
                "stage_rejections": pkg_meta.get("stage_rejections"),
            }
        , candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("Turtle Soup: dedicated audit emit failed")
    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        # Set ``pattern`` at the top level so the pipeline-result audit
        # row (`signal.get("signal_type") or signal.get("pattern")`)
        # has a non-null value the dashboard can filter on. Other
        # builders rely on the strategy-registry prefix lookup; turtle
        # soup pre-fix emitted with no pattern, which made
        # /api/bot/signals?pattern=... blind to its rows.
        "pattern": "turtle_soup",
        "meta": {
            **pkg_meta,
            "strategy_name": "turtle_soup",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "turtle_soup", sig, cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("turtle_soup", sig)


def ict_scalp_signal_builder(settings: dict) -> Dict[str, Any]:
    """ICT scalp v1 — liquidity sweep + displacement + FVG mitigation.

    Default timeframe is 5m; ``config/strategies.yaml::ict_scalp_5m.timeframe``
    is the source of truth and can be flipped to "1m" (or any other TF
    the connector serves) without touching this builder.

    Honours the ``enabled`` flag in ``config/strategies.yaml``. When
    ``enabled: false`` (the default) the builder short-circuits to a
    ``side="none"`` no-op so live behaviour is unchanged — the
    multiplexer's existing skip path absorbs it. Flipping the flag to
    ``true`` is the deliberate operator action that promotes the
    strategy into the live loop.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.ict_scalp import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    ict_cfg = strategies_cfg.get("ict_scalp_5m", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(ict_cfg.get("enabled", False)):
        logger.info(
            "ict_scalp_5m: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("ict_scalp_5m", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "ict_scalp_5m",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        ict_cfg.get("timeframe")
        or settings.get("ICT_SCALP_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "5m"
    )

    exchange = _build_killzone_exchange(settings)
    # Same lookback as turtle_soup so the rolling windows have headroom.
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"ict_scalp_5m: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    # HTF bias fetch (v2): see _fetch_htf_bias. Failure degrades to no-gate.
    htf_close, htf_ema = _fetch_htf_bias("ict_scalp_5m", symbol, ict_cfg, exchange)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **ict_cfg}
    if htf_close is not None and htf_ema is not None:
        cfg["htf_close"] = htf_close
        cfg["htf_ema"] = htf_ema

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("ict_scalp_5m: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "ict_scalp_eval",
                "strategy": "ict_scalp_5m",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("ict_scalp_5m: dedicated audit emit failed")
        return _with_signal_package("ict_scalp_5m", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "ict_scalp_5m",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "ict_scalp_5m: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "ict_scalp_eval",
            "strategy": "ict_scalp_5m",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
            # Decision geometry the strategy already computed (order_package
            # meta) — surfaced so the dashboard can DRAW the FVG zone +
            # liquidity-sweep level it actually traded on. Not new tracking;
            # purely the values this evaluation already produced.
            "fvg_low": pkg_meta.get("fvg_low"),
            "fvg_high": pkg_meta.get("fvg_high"),
            "sweep_level": pkg_meta.get("sweep_level"),
            "sweep_extreme": pkg_meta.get("sweep_extreme"),
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("ict_scalp_5m: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "ict_scalp",
        "meta": {
            **pkg_meta,
            "strategy_name": "ict_scalp_5m",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "ict_scalp_5m", sig, ict_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("ict_scalp_5m", sig)


_HTF_WARN_INTERVAL_S = 3600.0
_htf_last_warned: Dict[str, float] = {}


def _htf_warn_due(name: str) -> bool:
    """True at most once per leg per hour, so a persistent HTF outage does not
    write one WARNING per tick per leg. The filter still degrades to no-gate on
    every tick; only the log line is rate-limited."""
    import time

    now = time.monotonic()
    last = _htf_last_warned.get(name)
    if last is not None and now - last < _HTF_WARN_INTERVAL_S:
        return False
    _htf_last_warned[name] = now
    return True


def _fetch_htf_bias(
    name: str, symbol: str, cfg: Dict[str, Any], exchange: Any,
) -> "tuple[Optional[float], Optional[float]]":
    """Fetch HTF candles and return ``(htf_close, htf_ema)`` for ict_scalp's
    HTF trend-bias filter, or ``(None, None)``.

    Shared by ``ict_scalp_signal_builder`` and ``_ict_scalp_variant_builder``
    (CA-A05-001: the variant builder never fetched, so the filter that
    ``ict_scalp._DEFAULTS`` turns on never received data). ``cfg`` is the
    strategy's YAML block; the flag defaults True, matching the unit default.
    Any failure degrades to ``(None, None)`` — the unit treats missing values
    as filter-off — with a warning, never an exception.
    """
    from src.runtime.market_data import fetch_candles

    if not bool(cfg.get("htf_trend_filter_enabled", True)):
        return None, None
    htf_tf = str(cfg.get("htf_filter_timeframe") or "1h")
    ema_period = int(cfg.get("htf_filter_ema_period") or 20)
    try:
        htf_df = fetch_candles(
            symbol, htf_tf, exchange_client=exchange,
            limit=max(ema_period * 3, 60),
        )
        if htf_df is not None and not htf_df.empty and "close" in htf_df.columns:
            ema_series = htf_df["close"].ewm(span=ema_period, adjust=False).mean()
            if pd.notna(ema_series.iloc[-1]):
                htf_close = float(htf_df["close"].iloc[-1])
                htf_ema = float(ema_series.iloc[-1])
                logger.info(
                    "%s: HTF bias %s (close=%.2f ema=%.2f tf=%s)",
                    name, "bullish" if htf_close > htf_ema else "bearish",
                    htf_close, htf_ema, htf_tf,
                )
                return htf_close, htf_ema
    except Exception as exc:  # noqa: BLE001 — degrade to no-gate
        if _htf_warn_due(name):
            logger.warning(
                "%s: HTF fetch failed for symbol=%s tf=%s: %s — "
                "filter degrades to no-gate this tick (warning rate-limited "
                "to once per hour per leg)",
                name, symbol, htf_tf, exc,
            )
        return None, None
    if _htf_warn_due(name):
        logger.warning(
            "%s: no usable HTF candles for symbol=%s tf=%s — filter degrades "
            "to no-gate this tick (warning rate-limited to once per hour per "
            "leg)", name, symbol, htf_tf,
        )
    return None, None


def _ict_scalp_variant_builder(name: str, settings: dict) -> Dict[str, Any]:
    """Shared builder for the M27 P0 Batch-1 ict_scalp per-symbol alt variants
    (ict_scalp_sol_5m / ict_scalp_xrp_5m / ict_scalp_avax_5m).

    Reuses ``src.units.strategies.ict_scalp.order_package`` parametrised by the
    variant's own ``<name>`` config block, mirroring
    ``_trend_donchian_variant_builder``. The traded symbol is pinned from the
    variant's ``symbols:`` (single-instrument), NOT the tick settings.

    **Strategy-local regime off-cell gate** (M27 Batch-1 evidence:
    docs/research/M27-P0-crypto-findings-2026-07-20.md) — deliberately NOT the
    global ``config/regime_policy.yaml`` / ML-registry mechanism: that path
    resolves the live vol axis from a REGISTERED shadow-stage regime head per
    ``(symbol, timeframe)`` (``src.runtime.regime.vol_detector.resolve_vol_specs``),
    and no such head is trained for SOL/XRP/AVAX yet — a regime_policy.yaml cell
    for these symbols would silently never fire (vol_regime stays "unknown").
    Instead, when the variant's config carries ``off_cells: [[trend, vol], ...]``
    + ``vol_spec: {...}`` (the exact frozen 5m tercile edges the Batch-1 backtest
    derived), a signal whose current (ADX-14 trend regime, frozen-spec vol
    regime) pair matches a listed off-cell is suppressed — reproducing the
    "off_cells_5m" k-fold rule Batch-1 validated for that symbol. Omit
    ``off_cells``/``vol_spec`` for a variant whose OWN evidence passes UNGATED
    (SOL, AVAX) — XRP's pass was conditional on this gate (ungated 2/4 folds
    fails; gated 4/4 passes), so XRP carries both.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.ict_scalp import order_package
    from src.runtime.market_data import fetch_candles
    from src.runtime.regime.vol_detector import vol_regime_from_spec

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001
        strategies_cfg = {}
    vcfg = strategies_cfg.get(name, {}) or {}

    syms = vcfg.get("symbols") or []
    symbol = str(syms[0]) if syms else settings.get("SYMBOL", settings.get("symbol", ""))

    if not bool(vcfg.get("enabled", False)):
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": "disabled_in_yaml"},
        })

    timeframe = str(vcfg.get("timeframe") or "5m")
    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200)
    if candles_df is None:
        raise RuntimeError(
            f"{name}: no candle data for symbol={symbol} timeframe={timeframe}.")

    _publish_liquidity_state(symbol, candles_df)
    htf_close, htf_ema = _fetch_htf_bias(name, symbol, vcfg, exchange)
    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **vcfg}
    if htf_close is not None and htf_ema is not None:
        cfg["htf_close"] = htf_close
        cfg["htf_ema"] = htf_ema

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("%s: no actionable signal (%s)", name, exc)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": str(exc)},
        })

    off_cells = vcfg.get("off_cells") or []
    vol_spec = vcfg.get("vol_spec")
    if off_cells and vol_spec:
        trend_label = (detect_regime(candles_df) or {}).get("regime") or "unknown"
        vol_label, _ = vol_regime_from_spec(vol_spec, candles_df["close"])
        off_pairs = {tuple(c) for c in off_cells}
        if (trend_label, vol_label) in off_pairs:
            logger.info(
                "%s: signal suppressed by local off-cell gate (trend=%s vol=%s)",
                name, trend_label, vol_label,
            )
            try:
                log_signal(_stamp_regime({
                    "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                    "timeframe": timeframe, "side": "none",
                    "reason": "regime_off_cell_local",
                    "regime": trend_label, "vol_regime": vol_label,
                }, candles_df))
            except Exception:  # noqa: BLE001
                logger.exception("%s: dedicated audit emit failed", name)
            return _with_signal_package(name, {
                "symbol": symbol, "side": "none",
                "meta": {
                    "strategy_name": name,
                    "reason": "regime_off_cell_local",
                    "regime": trend_label,
                    "vol_regime": vol_label,
                },
            })

    side = "buy" if pkg["direction"] == "long" else "sell"
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": f"{name}_eval", "strategy": name, "symbol": symbol,
            "timeframe": timeframe, "side": side, "entry": pkg["entry"],
            "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
            "fvg_low": pkg_meta.get("fvg_low"),
            "fvg_high": pkg_meta.get("fvg_high"),
            "sweep_level": pkg_meta.get("sweep_level"),
            "sweep_extreme": pkg_meta.get("sweep_extreme"),
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", name)

    sig = {
        "symbol": symbol, "side": side, "price": pkg["entry"],
        "entry_price": pkg["entry"], "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
        "pattern": name,
        "meta": {
            **pkg_meta, "strategy_name": name, "confidence": pkg["confidence"],
            "direction": pkg["direction"], "timeframe": timeframe,
        },
    }
    _emit_shadow_preds(name, sig, vcfg, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package(name, sig)


def ict_scalp_sol_5m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on SOLUSDT 5m (M27 Batch-1: STRONG PASS, own-evidence ungated k-fold 4/4 +37.7R)."""
    return _ict_scalp_variant_builder("ict_scalp_sol_5m", settings)


def ict_scalp_xrp_5m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on XRPUSDT 5m (M27 Batch-1: PASS, gate load-bearing — strategy-local off-cells)."""
    return _ict_scalp_variant_builder("ict_scalp_xrp_5m", settings)


def ict_scalp_avax_5m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on AVAXUSDT 5m (M27 Batch-1: PASS, own-evidence ungated k-fold 4/4 +60.8R)."""
    return _ict_scalp_variant_builder("ict_scalp_avax_5m", settings)


def ict_scalp_xrp_15m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on XRPUSDT 15m (M27 P1: STRONG PASS, baseline k-fold 4/4 +20.66R AND
    off-cells 4/4 +15.89R). bybit_1 paper soak; the variant builder reads the 15m
    timeframe from config. Evidence: docs/research/M27-P1-15m-findings-2026-07-22.md."""
    return _ict_scalp_variant_builder("ict_scalp_xrp_15m", settings)


def ict_scalp_eth_15m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on ETHUSDT 15m (M27 P1: PASS, baseline k-fold 3/4 +23.28R;
    off-cells 4/4 +14.31R exp 0.142). bybit_1 paper soak."""
    return _ict_scalp_variant_builder("ict_scalp_eth_15m", settings)


def ict_scalp_sol_15m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on SOLUSDT 15m (M27 P1: PASS, baseline k-fold 3/4 +26.47R,
    baseline the stronger config). bybit_1 paper soak."""
    return _ict_scalp_variant_builder("ict_scalp_sol_15m", settings)


def ict_scalp_mgc_15m_signal_builder(settings: dict) -> Dict[str, Any]:
    """ict_scalp on MGC (micro gold futures) 15m — M27 gold re-target (2026-07-28,
    Tier-3 paper soak). The venue-blocked XAUUSD 15m ict_scalp winner re-targeted
    onto IBKR MGC micro-gold, live-tradeable on ib_paper (the same venue/contract as
    mgc_trend_1h). Deep 4-fold walk-forward on the powered Dukascopy spot-XAU proxy
    under MGC per-contract economics replicates the UNGATED edge (Σ +41.09 net-R,
    exp-R +0.094, 3/4 folds); the fitted-confidence gate is fragile so it ships
    UNGATED (no off_cells/vol_spec). Reuses the shared _ict_scalp_variant_builder,
    which reads the 15m timeframe + [MGC] symbol from config and routes the candle
    fetch to IBKR the same way mgc_trend_1h does (settings["EXCHANGE"] resolves to
    interactive_brokers on the MGC tick). Evidence:
    docs/research/M27-P0-MGC-15m-findings-2026-07-28.md."""
    return _ict_scalp_variant_builder("ict_scalp_mgc_15m", settings)


def vwap_signal_builder(settings: dict) -> Dict[str, Any]:
    """
    Fetch OHLCV candles from the configured exchange and return a VWAP
    mean-reversion signal.

    Safe in dry-run mode: fetches market data for signal computation but
    relies on safe_place_order to prevent any actual order submission.

    If candle data is unavailable or insufficient, raises a clear,
    non-secret error rather than silently doing nothing.

    Timeframe resolution (S-015 mid-sprint fix):

      1. Per-strategy ``timeframe`` from ``config/strategies.yaml`` —
         the operator-controlled source of truth. VWAP runs at 5m as
         of S-015; the legacy 15m setting is no longer compatible.
      2. ``settings["TIMEFRAME"]`` env var, then ``settings["timeframe"]``
         — only consulted if the strategies.yaml entry is missing.
      3. Hard default ``"5m"``.

    This ordering ensures the YAML change wins even on accounts whose
    .env file still has the legacy ``TIMEFRAME=15m`` line.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.vwap import build_vwap_signal

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    vwap_cfg = strategies_cfg.get("vwap", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    # Honour the YAML ``enabled`` flag as the single source of truth — match
    # every other builder (ict_scalp/trend_donchian/fade/htf_pullback/…) which
    # short-circuit to side="none" BEFORE any fetch + eval emission. vwap was
    # the lone builder missing this gate, so the M7-killed (enabled:false) vwap
    # kept emitting ``vwap_eval`` rows + burning per-tick eval cycles even
    # though the order path correctly skipped it (BL-20260610-001). A disabled
    # strategy must go fully silent on the audit surface.
    if not bool(vwap_cfg.get("enabled", False)):
        logger.info(
            "vwap: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("vwap", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "vwap",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = (
        vwap_cfg.get("timeframe")
        or settings.get("TIMEFRAME")
        or settings.get("timeframe")
        or "5m"
    )

    from src.runtime.market_data import fetch_candles

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=100,
    )
    if candles_df is None:
        raise RuntimeError(
            f"VWAP strategy: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. "
            "Check that the exchange connection is configured and the symbol is valid."
        )

    if candles_df[["high", "low", "close", "volume"]].isnull().all().any():
        raise RuntimeError(
            f"VWAP strategy: candle data for symbol={symbol} timeframe={timeframe} "
            "contains all-NaN columns after parsing. Data may be malformed."
        )

    _publish_liquidity_state(symbol, candles_df)

    logger.info(
        "VWAP signal builder: symbol=%s timeframe=%s candles=%d",
        symbol, timeframe, len(candles_df),
    )

    # Legacy HTF trend gate (4h EMA-200) — kept in code but only runs when
    # explicitly enabled. DISABLED 2026-05-13: gate was biased long by the
    # 38-month bull-market training dataset (see strategies.yaml comment).
    htf_close: Optional[float] = None
    htf_ema: Optional[float] = None
    htf_band_pct: Optional[float] = None
    htf_filter_cfg = vwap_cfg.get("htf_trend_filter") or {}
    if htf_filter_cfg.get("enabled"):
        htf_tf = str(htf_filter_cfg.get("htf_timeframe") or "4h")
        ema_period = int(htf_filter_cfg.get("ema_period") or 200)
        htf_band_pct = float(htf_filter_cfg.get("band_pct") or 0.02)
        try:
            htf_df = fetch_candles(
                symbol, htf_tf, exchange_client=exchange,
                limit=max(ema_period * 2, 250),
            )
            if htf_df is not None and not htf_df.empty and "close" in htf_df.columns:
                ema_series = htf_df["close"].ewm(span=ema_period, adjust=False).mean()
                if pd.notna(ema_series.iloc[-1]):
                    htf_close = float(htf_df["close"].iloc[-1])
                    htf_ema = float(ema_series.iloc[-1])
        except Exception as exc:  # noqa: BLE001 — degrade to no-gate
            logger.warning(
                "VWAP HTF fetch failed for symbol=%s tf=%s: %s — degrading to no-gate",
                symbol, htf_tf, exc,
            )

    # Daily bias filter (operator directive 2026-05-13): fetch ≤24h of 1h
    # candles to compute the intra-day directional lean. Informational only
    # — neither side is blocked. Failure degrades gracefully to no bias data.
    # Recent context filter (operator directive 2026-05-13): fetch ≤24h of
    # 1h candles for a recency-weighted short-term trend measure. Informational
    # only — neither side is blocked. Failure degrades gracefully to no context.
    recent_context_df: Optional[pd.DataFrame] = None
    recent_context_filter_cfg = vwap_cfg.get("recent_context_filter") or {}
    if recent_context_filter_cfg.get("enabled"):
        ctx_tf = str(recent_context_filter_cfg.get("timeframe") or "1h")
        lookback_bars = int(recent_context_filter_cfg.get("lookback_bars") or 24)
        try:
            recent_context_df = fetch_candles(
                symbol, ctx_tf, exchange_client=exchange, limit=lookback_bars,
            )
            if recent_context_df is not None and recent_context_df.empty:
                recent_context_df = None
        except Exception as exc:  # noqa: BLE001 — degrade gracefully
            logger.warning(
                "VWAP recent-context fetch failed for symbol=%s tf=%s: %s — skipping",
                symbol, ctx_tf, exc,
            )

    kwargs: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe}
    if htf_close is not None and htf_ema is not None:
        kwargs["htf_close"] = htf_close
        kwargs["htf_ema"] = htf_ema
        if htf_band_pct is not None:
            kwargs["htf_band_pct"] = htf_band_pct
    if recent_context_df is not None:
        kwargs["recent_context_candles_df"] = recent_context_df
        neutral_band = recent_context_filter_cfg.get("neutral_band_pct")
        if neutral_band is not None:
            kwargs["recent_context_neutral_band_pct"] = float(neutral_band)

    sig = build_vwap_signal(candles_df, **kwargs)

    # Shadow predictions: emit on every actionable vwap signal regardless
    # of the pipeline-level open-package gate (which fires after signal
    # generation and would otherwise suppress all shadow data while a
    # trade is open). Per WS7: zero effect on order placement.
    if sig.get("side") in ("buy", "sell"):
        _emit_shadow_preds(
            "vwap", sig, vwap_cfg, symbol,
            timeframe=timeframe, candles_df=candles_df,
        )

    # Mirror turtle_soup's per-tick audit row (event=turtle_soup_eval at
    # L482-491 / L518-531 of the original pipeline.py). VWAP previously
    # emitted nothing on flat ticks, leaving operators with no way to
    # distinguish "evaluating but no signal" from "strategy not running" —
    # the very gap that turned an 8h silence on 2026-05-10 into a
    # multi-hour debug session. Best-effort; never let an audit failure
    # break the strategy.
    try:
        _sig = sig or {}
        _meta = _sig.get("meta") or {}
        log_signal(_stamp_regime({
            "event": "vwap_eval",
            "strategy": "vwap",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": _sig.get("side", "none"),
            "entry": _sig.get("entry_price") or _sig.get("price"),
            "stop_loss": _sig.get("stop_loss"),
            "take_profit": _sig.get("take_profit"),
            "confidence": _sig.get("confidence") or _meta.get("confidence"),
            "vwap": _meta.get("vwap"),
            "deviation_std": _meta.get("deviation_std"),
            "htf_blocked": _meta.get("htf_blocked"),
            "recent_context": _meta.get("recent_context"),
            "recent_context_pct": _meta.get("recent_context_pct"),
            "reason": _meta.get("reason") or _sig.get("reason"),
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("VWAP: dedicated audit emit failed")
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("vwap", sig)


def trend_donchian_signal_builder(settings: dict) -> Dict[str, Any]:
    """Donchian-breakout trend-follower (S-STRAT-IMPROVE-S8).

    Fetches 1h candles, calls
    ``src.units.strategies.trend_donchian.order_package``, and maps the
    result into the pipeline-shape signal dict. The first net-positive
    strategy in the strategy-improvement program (net +22.5R/3yr; see
    docs/audits/complementary-trend-strategy-2026-05-23.md), going live
    on bybit_2 per docs/sprint-plans/TREND-GOLIVE-PLAN-2026-05-23.md.

    Honours the ``enabled`` flag in ``config/strategies.yaml`` as the
    single source of truth: ``enabled: false`` short-circuits to
    ``side="none"`` without code changes.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    trend_cfg = strategies_cfg.get("trend_donchian", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(trend_cfg.get("enabled", False)):
        logger.info(
            "trend_donchian: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("trend_donchian", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "trend_donchian",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        trend_cfg.get("timeframe")
        or settings.get("TREND_DONCHIAN_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "1h"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"trend_donchian: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **trend_cfg}
    cfg["strategy_label"] = "trend_donchian"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("trend_donchian: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "trend_donchian_eval",
                "strategy": "trend_donchian",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("trend_donchian: dedicated audit emit failed")
        return _with_signal_package("trend_donchian", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "trend_donchian",
                "reason": str(exc),
            },
        })

    # DIRECTIONAL gate (side_filter, Tier-3 per-strategy). The
    # regime×direction matrix (docs/research/regime-roster-matrix-2026-06-01.md)
    # showed trend_donchian's SHORT side is a net −37 R drag that earns only in
    # chop, while the LONG side is the +47 R trend edge. Honour a per-strategy
    # ``side_filter: long|short|both`` (legacy ``long_only: true`` → ``long``);
    # default ``both``, so omitting it preserves the two-sided behaviour.
    _side_filter = _resolve_side_filter(trend_cfg)
    if _side_filter_suppresses(pkg["direction"], _side_filter):
        _reason = _side_filter_reason(_side_filter)
        logger.info("trend_donchian: signal suppressed (side_filter=%s)", _side_filter)
        try:
            log_signal(_stamp_regime({
                "event": "trend_donchian_eval",
                "strategy": "trend_donchian",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": _reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("trend_donchian: dedicated audit emit failed")
        return _with_signal_package("trend_donchian", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "trend_donchian",
                "reason": _reason,
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "trend_donchian: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "trend_donchian_eval",
            "strategy": "trend_donchian",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("trend_donchian: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "trend_donchian",
        "meta": {
            **pkg_meta,
            "strategy_name": "trend_donchian",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
            # Carry the conservative per-strategy risk multiplier from
            # this strategy's YAML directly on the signal meta. The
            # registry-driven STRATEGY_RISK_PCT does NOT surface the
            # strategies.yaml `risk_pct` field (load_strategies() omits
            # it), so without this the downstream sizer would default
            # the multiplier to 1.0 and trade trend at the FULL account
            # risk_pct instead of the operator-mandated 0.3 for the
            # initial live period. Both multiplexers preserve a
        },
    }
    _emit_shadow_preds(
        "trend_donchian", sig, trend_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("trend_donchian", sig)


def fade_breakout_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """Failed-breakout fade (S-STRAT-IMPROVE-S9), the mirror of the trend
    follower: fades failed Donchian breakouts (pierce-and-reject) in chop
    (ADX<20) with a Chandelier trail.

    Fetches 4h candles, calls
    ``src.units.strategies.fade_breakout_4h.order_package``, and maps the
    result into the pipeline-shape signal dict. Validated as an
    uncorrelated complement to trend_donchian (monthly_corr 0.035; blend
    ret/DD 1.97->3.80) but more fragile OOS, so it is run
    ``execution: shadow`` — logs order packages on real ticks, never
    sends a live order. Full evidence:
    docs/audits/fade-breakout-complement-2026-05-24.md.

    Honours the ``enabled`` flag in ``config/strategies.yaml`` as the
    single source of truth: ``enabled: false`` short-circuits to
    ``side="none"`` without code changes. (The ``execution: shadow``
    gate is enforced downstream in the Accounts layer, not here — this
    builder always produces the real signal so the shadow log captures
    exactly what would have traded.)
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.fade_breakout_4h import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    fade_cfg = strategies_cfg.get("fade_breakout_4h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(fade_cfg.get("enabled", False)):
        logger.info(
            "fade_breakout_4h: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("fade_breakout_4h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "fade_breakout_4h",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        fade_cfg.get("timeframe")
        or settings.get("FADE_BREAKOUT_4H_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "4h"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"fade_breakout_4h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **fade_cfg}

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("fade_breakout_4h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "fade_breakout_4h_eval",
                "strategy": "fade_breakout_4h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("fade_breakout_4h: dedicated audit emit failed")
        return _with_signal_package("fade_breakout_4h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "fade_breakout_4h",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "fade_breakout_4h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "fade_breakout_4h_eval",
            "strategy": "fade_breakout_4h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("fade_breakout_4h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "fade_breakout_4h",
        "meta": {
            **pkg_meta,
            "strategy_name": "fade_breakout_4h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
            # Same rationale as trend_donchian: carry the per-strategy risk
            # multiplier from YAML on the signal meta because the
            # registry-driven STRATEGY_RISK_PCT does not surface the
            # strategies.yaml `risk_pct` field. Moot while execution:shadow
            # (never sends a live order) but correct for any future flip.
        },
    }
    _emit_shadow_preds(
        "fade_breakout_4h", sig, fade_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("fade_breakout_4h", sig)


def htf_pullback_trend_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """HTF-pullback trend-follower (overnight research 2026-06-01).

    Requires an HTF Donchian-midline uptrend, then buys a pullback into the
    lower ``pullback_frac`` of the recent range, with the shared Chandelier
    ATR trail (let-winners-run). Fetches 2h candles, calls
    ``src.units.strategies.htf_pullback_trend_2h.order_package``, maps to the
    pipeline-shape signal dict.

    Cleared for ``execution: shadow`` after net-of-fee + walk-forward
    (IS +32.7R / OOS +22.4R), 3-fold robustness (+30/+42/+8 across 2y folds),
    fee-robustness (+67R even at 15 bps), and additive correlation to the live
    roster (0.20-0.54). Validated config: trend_lookback 40 / pullback_frac
    0.5 / trail_mult 5.0. Evidence:
    docs/research/overnight-strategy-research-2026-06-01.md; harness:
    scripts/backtest_pullback.py.

    Honours the YAML ``enabled`` flag as the single source of truth
    (``enabled: false`` short-circuits to ``side="none"``). The
    ``execution: shadow`` gate is enforced downstream in the Accounts layer,
    not here - this builder always produces the real signal so the shadow log
    captures exactly what would have traded.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    hp_cfg = strategies_cfg.get("htf_pullback_trend_2h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(hp_cfg.get("enabled", False)):
        logger.info(
            "htf_pullback_trend_2h: strategy disabled in config/strategies.yaml - "
            "returning side=none"
        )
        return _with_signal_package("htf_pullback_trend_2h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "htf_pullback_trend_2h",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        hp_cfg.get("timeframe")
        or settings.get("HTF_PULLBACK_TREND_2H_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "2h"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"htf_pullback_trend_2h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **hp_cfg}
    cfg["strategy_label"] = "htf_pullback_trend_2h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("htf_pullback_trend_2h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "htf_pullback_trend_2h_eval",
                "strategy": "htf_pullback_trend_2h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("htf_pullback_trend_2h: dedicated audit emit failed")
        return _with_signal_package("htf_pullback_trend_2h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "htf_pullback_trend_2h",
                "reason": str(exc),
            },
        })

    # Entry cooldown (cooldown_bars; absent/0 = off, no journal read).
    _cd_reason, _ = _pullback_cooldown_skip("htf_pullback_trend_2h", hp_cfg, candles_df)
    if _cd_reason is not None:
        return _with_signal_package("htf_pullback_trend_2h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "htf_pullback_trend_2h", "reason": _cd_reason},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "htf_pullback_trend_2h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "htf_pullback_trend_2h_eval",
            "strategy": "htf_pullback_trend_2h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("htf_pullback_trend_2h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "htf_pullback_trend_2h",
        "meta": {
            **pkg_meta,
            "strategy_name": "htf_pullback_trend_2h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "htf_pullback_trend_2h", sig, hp_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("htf_pullback_trend_2h", sig)


def trend_donchian_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on the 1h timeframe with a wide trail — shadow A/B
    (overnight research 2026-06-01).

    A faster-timeframe / wider-trail variant of the LIVE trend_donchian
    flagship: same Donchian-breakout entry + Chandelier ATR trail, but on 1h
    candles with donchian 20 / trail_mult 5.0. Reuses the SAME unit
    (``src.units.strategies.trend_donchian.order_package``) parametrised by its
    own ``trend_donchian_1h`` config block — it is a distinct strategy instance,
    NOT a change to the live 2h strategy.

    Cleared for ``execution: shadow`` after the overnight sweep + pre-shadow
    validation: net-of-fee walk-forward IS +42.4R / OOS +43.8R (near-symmetric),
    net-positive in all three 2y folds (+14/+54/+24), fee-robust (+55R at 15bps),
    and only 0.46 monthly-return correlation to the live 2h trend_donchian
    (additive A/B, not a re-skin). Evidence:
    docs/research/overnight-strategy-research-2026-06-01.md.

    Honours the YAML ``enabled`` flag as the single source of truth. The
    ``execution: shadow`` gate is enforced downstream in the Accounts layer —
    this builder always produces the real signal so the shadow log captures
    exactly what would have traded.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    td1h_cfg = strategies_cfg.get("trend_donchian_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(td1h_cfg.get("enabled", False)):
        logger.info(
            "trend_donchian_1h: strategy disabled in config/strategies.yaml - "
            "returning side=none"
        )
        return _with_signal_package("trend_donchian_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "trend_donchian_1h",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        td1h_cfg.get("timeframe")
        or settings.get("TREND_DONCHIAN_1H_TIMEFRAME")
        or "1h"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"trend_donchian_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **td1h_cfg}
    cfg["strategy_label"] = "trend_donchian_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("trend_donchian_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "trend_donchian_1h_eval",
                "strategy": "trend_donchian_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("trend_donchian_1h: dedicated audit emit failed")
        return _with_signal_package("trend_donchian_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "trend_donchian_1h",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "trend_donchian_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "trend_donchian_1h_eval",
            "strategy": "trend_donchian_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("trend_donchian_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "trend_donchian_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "trend_donchian_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "trend_donchian_1h", sig, td1h_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("trend_donchian_1h", sig)


#: The NORMAL decision window after a bar closes (live tick ~2 min → 3 chances).
#: Since RESTART-SAFE it no longer decides whether a closed bar is actionable —
#: the ledger + staleness bound do (``src.runtime.decision_bar_ledger``). It is
#: the floor of that bound, and the line between an in-window decision (quiet)
#: and a caught-up one (logged, price-checked).
_CLOSED_DECISION_FRESH_SECONDS = 360.0
#: A tick landing this soon after the boundary waits for the next tick: the
#: venue may not have folded the bar's last trades into it yet. (One observed
#: point: the 16:00Z close read final at +3 s. Not a guarantee.)
_CLOSED_DECISION_SETTLE_SECONDS = 5.0

#: leg -> bar open whose previous-process disposition was already logged by this
#: process. Logging de-dup ONLY — what was decided lives in the on-disk ledger.
_CLOSED_BAR_INFO_LOGGED: dict[str, float] = {}


#: Closed-bar skip reasons that are NORMAL every-tick states (the bar was already
#: decided, or the boundary is a few seconds old) and stay out of the audit.
_CLOSED_SKIP_QUIET = frozenset({"closed_bar_already_evaluated", "closed_bar_settling"})
#: (leg key, reason, bar open) already written to the audit by this process.
_CLOSED_SKIP_AUDITED: set = set()


def _audit_closed_skip(name: str, timeframe: str, reason: str | None,
                       bar_open: float | None) -> None:
    """Write ONE ``<strategy>_eval`` side=none audit row when a closed-bar leg
    leaves its bar undecided for a non-routine reason (stale_skipped,
    unconfirmed, unreadable).

    Before this, those exits returned without any audit row, so a bar the leg
    never decided was indistinguishable from a bar it never saw: live-vs-replay
    parity could only say ``dropped_no_package`` (PI-20261111-LRP-C5F97202,
    ADA 2026-11-09 02:00Z-open bar). Logging only; never changes a decision.
    De-duplicated per (leg, reason, bar) within the process.
    """
    if not reason or reason in _CLOSED_SKIP_QUIET:
        return
    key = (name, reason, bar_open)
    if key in _CLOSED_SKIP_AUDITED:
        return
    _CLOSED_SKIP_AUDITED.add(key)
    strategy, _, symbol = str(name).partition(":")
    payload: Dict[str, Any] = {
        "event": f"{strategy}_eval", "strategy": strategy, "timeframe": timeframe,
        "side": "none", "reason": reason, "closed_bar_skip": True,
        "bar_open_ts": bar_open,
    }
    if symbol:
        payload["symbol"] = symbol
    try:
        log_signal(payload)
    except Exception:  # noqa: BLE001 — an audit hiccup must never break a tick
        logger.exception("%s: closed-bar skip audit emit failed", name)


def _utc_iso(ts: Any) -> str:
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return "?"


def _closed_fresh_seconds(vcfg: dict) -> float:
    return float(vcfg.get("decision_bar_fresh_seconds") or _CLOSED_DECISION_FRESH_SECONDS)


def _closed_bar_disposition(name: str, open_s: float, tf_s: float, vcfg: dict,
                            now_s: float) -> str | None:
    """Has the closed bar opened at ``open_s`` already been disposed of, or is it
    too old to decide on? ``None`` = decide on it now.

    Driven by the on-disk ledger (any process, any restart) and the candle
    timestamps — not by wall-clock windows inside one process. A bar too old to
    decide on is recorded ``stale_skipped`` with its reason so it is never
    decided later either (RESTART-SAFE, PI-20261003-OJTPWGCC-0001).
    """
    from src.runtime import decision_bar_ledger as ledger
    row = ledger.get(name)
    row_open = ledger.num((row or {}).get("bar_open"))
    if row_open is not None and row_open >= open_s:
        disposition = str(row.get("disposition") or "evaluated")
        if ledger.by_previous_process(row) and _CLOSED_BAR_INFO_LOGGED.get(name) != open_s:
            _CLOSED_BAR_INFO_LOGGED[name] = open_s
            logger.info(
                "%s: closed bar opened %s was %s by a previous process (pid %s at %s) "
                "— not re-evaluated", name, _utc_iso(row["bar_open"]),
                disposition.replace("_", " "), row.get("pid"), _utc_iso(row.get("at")))
        return ("closed_bar_stale_skipped" if disposition == "stale_skipped"
                else "closed_bar_already_evaluated")
    close_s = open_s + tf_s
    age = now_s - close_s
    bound = ledger.catchup_bound_seconds(tf_s, vcfg, floor_s=_closed_fresh_seconds(vcfg))
    if age <= bound:
        return None
    if ledger.PROCESS_STARTED > close_s:
        why = (f"this process started {ledger.PROCESS_STARTED - close_s:.0f}s after the close "
               f"(restart longer than the bound)")
    elif ledger.num((row or {}).get("at")) is not None:
        why = f"no tick reached it in time (tick gap; last evaluation {_utc_iso(row['at'])})"
    else:
        why = "no tick reached it in time (tick gap)"
    ledger.update(name, bar_open=open_s, tf_s=tf_s, disposition="stale_skipped",
                  at=now_s, reason=why)
    logger.warning(
        "%s: closed bar opened %s skipped as stale — closed %.0fs ago, beyond the "
        "%.0fs catch-up bound; %s", name, _utc_iso(open_s), age, bound, why)
    return "closed_bar_stale_skipped"


def _closed_window_skip(timeframe: str, vcfg: dict, *, name: str = "",
                        now: float | None = None) -> str | None:
    """Skip reason for a ``decision_bar: closed`` leg BEFORE any candle fetch.

    A closed-bar leg has work to do only while its latest closed bar is
    undecided and inside the staleness bound, so otherwise it must not fetch at
    all (which also removes a venue round-trip per tick); when it does, the
    caller fetches with the cache bypassed so the closed bar is read from a frame
    fetched AFTER the close (PI-20260930-GQPT6PQF-0002: a cached frame can
    predate the close and hand back the still-forming bar as if it had closed).
    Returns ``None`` when the leg should evaluate; ``forming`` legs always return
    ``None``.
    """
    if str(vcfg.get("decision_bar") or "forming").lower() != "closed":
        return None
    import time as _time
    from src.runtime.closed_bars import TF_SECONDS
    tf_s = TF_SECONDS.get(str(timeframe))
    if not tf_s:
        return "closed_bar_unreadable"
    now_s = _time.time() if now is None else float(now)
    boundary = (now_s // tf_s) * tf_s
    if now_s - boundary < _CLOSED_DECISION_SETTLE_SECONDS:
        return "closed_bar_settling"
    skip = _closed_bar_disposition(name, boundary - tf_s, tf_s, vcfg, now_s)
    _audit_closed_skip(name, str(timeframe), skip, boundary - tf_s)
    return skip


def _closed_catchup_age(frame: Any, timeframe: str, vcfg: dict,
                        now: float) -> float | None:
    """Seconds since the decided closed bar closed, when that is past the normal
    window (a caught-up decision); ``None`` for an in-window one."""
    from src.runtime.closed_bars import TF_SECONDS, _epoch_seconds, _last_timestamp
    tf_s = TF_SECONDS.get(str(timeframe))
    open_s = _epoch_seconds(_last_timestamp(frame))
    if not tf_s or open_s is None:
        return None
    age = float(now) - (open_s + tf_s)
    return age if age > _closed_fresh_seconds(vcfg) else None


def _decision_frame(candles_df: Any, timeframe: str, vcfg: dict, *,
                    name: str = "", now: float | None = None,
                    record: bool = True) -> tuple[Any, str | None]:
    """Frame the leg's entry decision runs on: ``(frame, skip_reason)``.

    ``decision_bar: forming`` (default — unchanged behaviour) evaluates the
    frame as fetched, whose last row is the still-forming bar. ``closed``
    trims it (``src.runtime.closed_bars``, FIX-CA-23) so the decision is read
    on the CLOSED bar exactly as the Stage-0 harness scores it
    (PI-20260930-QZSE4AMA-0002), and returns a ``skip_reason`` once that bar
    was already decided (by this or a previous process) or is beyond the
    staleness bound. ``record=True`` writes the decided bar to the on-disk
    ledger here; a builder passes ``record=False`` and calls
    ``_record_closed_decision`` once the decision has COMPLETED (a signal or a
    clean no-signal), so a builder that raises leaves the bar undecided and the
    next tick retries it — no restart, and no exception, can lose or repeat it.
    """
    mode = str(vcfg.get("decision_bar") or "forming").lower()
    if mode == "forming":
        return candles_df, None
    if mode != "closed":
        raise ValueError(f"decision_bar={mode!r} (expected closed|forming)")
    import time as _time
    from src.runtime.closed_bars import (
        TF_SECONDS, _epoch_seconds, _last_timestamp, drop_forming_bar,
        last_bar_is_forming,
    )
    now_s = _time.time() if now is None else float(now)
    frame = drop_forming_bar(candles_df, timeframe, now=now_s)
    tf_s = TF_SECONDS.get(str(timeframe))
    open_s = _epoch_seconds(_last_timestamp(frame))
    if tf_s is None or open_s is None:
        _audit_closed_skip(name, str(timeframe), "closed_bar_unreadable", open_s)
        return frame, "closed_bar_unreadable"
    skip = _closed_bar_disposition(name, open_s, tf_s, vcfg, now_s)
    if skip is not None:
        _audit_closed_skip(name, str(timeframe), skip, open_s)
        return frame, skip
    # The bar may only be decided on once the VENUE has opened the next one: a
    # frame whose last row is not forming (no next bar yet — a fresh response a
    # few seconds after the boundary, a pre-close frame, or a venue/VM clock
    # skew) ends in the just-closed bar, possibly without its final trades, and
    # drop_forming_bar (which reads only the clock) would keep it. Not recorded:
    # the next tick retries.
    if not last_bar_is_forming(candles_df, timeframe, now=now_s):
        _audit_closed_skip(name, str(timeframe), "closed_bar_unconfirmed", open_s)
        return frame, "closed_bar_unconfirmed"
    if record:
        _record_closed_decision(name, frame, timeframe, vcfg, now_s)
    return frame, None


def _record_closed_decision(name: str, frame: Any, timeframe: str, vcfg: dict,
                            now: float) -> None:
    """Write the closed bar ``frame`` ends in as DECIDED (call only once the
    decision completed). Logs the caught-up line for a decision past the
    normal window."""
    from src.runtime import decision_bar_ledger as ledger
    from src.runtime.closed_bars import TF_SECONDS, _epoch_seconds, _last_timestamp
    tf_s = TF_SECONDS.get(str(timeframe))
    open_s = _epoch_seconds(_last_timestamp(frame))
    if not tf_s or open_s is None:
        return
    age = float(now) - (open_s + tf_s)
    catchup = age > _closed_fresh_seconds(vcfg)
    ledger.update(name, bar_open=open_s, tf_s=tf_s, disposition="evaluated",
                  at=float(now), catchup=catchup)
    if catchup:
        logger.info(
            "%s: caught up after restart/tick gap — decided closed bar opened %s, "
            "closed %.0fs ago (bound %.0fs)", name, _utc_iso(open_s), age,
            ledger.catchup_bound_seconds(tf_s, vcfg, floor_s=_closed_fresh_seconds(vcfg)))


def _trend_donchian_variant_builder(name: str, settings: dict) -> Dict[str, Any]:
    """Shared builder for the prop alt variants (trend_donchian_sol/_eth).

    Reuses ``src.units.strategies.trend_donchian.order_package`` parametrised by
    the variant's own ``<name>`` config block. The traded symbol is pinned from
    the variant's ``symbols:`` (it is a single-instrument prop instance), NOT
    from the tick settings — so the variant always evaluates its own alt even if
    invoked on another tick symbol. Honours an opt-in per-variant ``long_only``
    flag (PB-20260616-004 A/B: SOL holds long-only, ETH stays two-sided) and
    ``enabled`` as the single source of truth; the ``execution: live|shadow``
    gate is enforced downstream.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001
        strategies_cfg = {}
    vcfg = strategies_cfg.get(name, {}) or {}

    syms = vcfg.get("symbols") or []
    symbol = str(syms[0]) if syms else settings.get("SYMBOL", settings.get("symbol", ""))

    if not bool(vcfg.get("enabled", False)):
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": "disabled_in_yaml"},
        })

    timeframe = str(vcfg.get("timeframe") or "1h")
    _closed = str(vcfg.get("decision_bar") or "forming").lower() == "closed"
    import time as _time
    _now = _time.time()
    if _closed:
        _skip = _closed_window_skip(timeframe, vcfg, name=name, now=_now)
        if _skip is not None:
            return _with_signal_package(name, {
                "symbol": symbol, "side": "none",
                "meta": {"strategy_name": name, "reason": _skip},
            })
    exchange = _build_killzone_exchange(settings)
    # closed legs bypass the candle cache: the frame must be fetched AFTER the close
    candles_df = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200,
                               **({"bypass_cache": True} if _closed else {}))
    if candles_df is None:
        raise RuntimeError(
            f"{name}: no candle data for symbol={symbol} timeframe={timeframe}.")

    _publish_liquidity_state(symbol, candles_df)
    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **vcfg}
    cfg["strategy_label"] = name

    _fetched_df = candles_df
    candles_df, _skip = _decision_frame(candles_df, timeframe, vcfg, name=name, now=_now,
                                        record=False)
    if _skip is not None:
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": _skip},
        })
    _catchup_age = (_closed_catchup_age(candles_df, timeframe, vcfg, _now)
                    if _closed else None)

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        if _closed:   # a clean no-signal IS a completed decision
            _record_closed_decision(name, candles_df, timeframe, vcfg, _now)
        logger.info("%s: no actionable signal (%s)", name, exc)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": str(exc)},
        })

    if _closed:   # the decision completed (any other exception above retries)
        _record_closed_decision(name, candles_df, timeframe, vcfg, _now)

    # A caught-up closed-bar decision enters at TODAY's price, not the close the
    # strategy read: refuse it unless the live price (the forming bar the venue
    # just returned) is still inside the trade's brackets and near its entry
    # (decision_bar_ledger, bound 2). Unreadable price = refused (fail closed).
    if _catchup_age is not None:
        from src.runtime import decision_bar_ledger as _ledger
        try:
            _cur = float(_fetched_df["close"].iloc[-1])
        except Exception:  # noqa: BLE001
            _cur = None
        _ok, _why = _ledger.catchup_price_check(
            pkg["direction"], pkg["entry"], pkg["sl"], pkg.get("tp"), _cur,
            float(vcfg.get("decision_bar_catchup_max_drift_stop_frac")
                  or _ledger.DEFAULT_MAX_DRIFT_STOP_FRAC))
        if not _ok:
            logger.warning(
                "%s: caught-up %s signal skipped as stale — %s (bar closed %.0fs ago)",
                name, pkg["direction"], _why, _catchup_age)
            return _with_signal_package(name, {
                "symbol": symbol, "side": "none",
                "meta": {"strategy_name": name,
                         "reason": f"closed_bar_catchup_stale_price: {_why}"},
            })
        logger.info("%s: caught-up %s signal accepted — %s", name, pkg["direction"], _why)

    # DIRECTIONAL gate (side_filter, Tier-3 per-variant). Mirrors the flagship
    # trend_donchian builder's directional discipline. The Breakout daily-swap
    # walk-forward A/B (PB-20260616-004) showed SOL's edge survives long-only
    # (pre +$1,325 → post +$1,158, EV@1.5% +$1,131/86%, 4/4 folds) while ETH's
    # edge is short-side-dependent (long-only flips it negative). The 2yr WF
    # (crypto-finetune-proposals-2026-07-30) then showed trend_donchian_xrp_4h's
    # LONG side is a persistent drag (long −2.05R stable_drag) while short carries
    # it (+7.34R) — so it takes ``side_filter: short``. Honoured per-variant from
    # strategies.yaml (``side_filter: long|short|both``; legacy ``long_only: true``
    # → ``long``); default ``both``.
    _side_filter = _resolve_side_filter(vcfg)
    if _side_filter_suppresses(pkg["direction"], _side_filter):
        _reason = _side_filter_reason(_side_filter)
        logger.info("%s: signal suppressed (side_filter=%s)", name, _side_filter)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                "timeframe": timeframe, "side": "none",
                "reason": _reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {
                "strategy_name": name,
                "reason": _reason,
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": f"{name}_eval", "strategy": name, "symbol": symbol,
            "timeframe": timeframe, "side": side, "entry": pkg["entry"],
            "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", name)

    sig = {
        "symbol": symbol, "side": side, "price": pkg["entry"],
        "entry_price": pkg["entry"], "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
        "pattern": name,
        "meta": {
            **pkg_meta, "strategy_name": name, "confidence": pkg["confidence"],
            "direction": pkg["direction"], "timeframe": timeframe,
        },
    }
    _emit_shadow_preds(name, sig, vcfg, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package(name, sig)


def trend_donchian_sol_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on SOLUSDT for the Breakout prop account (PB-20260616-004)."""
    return _trend_donchian_variant_builder("trend_donchian_sol", settings)


def trend_donchian_eth_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on ETHUSDT for the Breakout prop account (shadow soak)."""
    return _trend_donchian_variant_builder("trend_donchian_eth", settings)


# ── SWAP-ROBUST prop exit variants (Unit C, Phase 0) — breakout_1 shadow soak ───
# Tightened-exit prop-only siblings of trend_donchian_sol / trend_donchian_eth:
# same entries, but the eth_pullback_prop_2h exit recipe (trail_mult 3.5,
# tp_r 6.0 vs the live 5.0/50.0) so multi-day holds don't bleed to the Breakout
# daily swap. Both reuse the symbol-generic _trend_donchian_variant_builder,
# which pins the traded symbol from each variant's own `symbols:` block and
# reads the tightened exits from its config. Routed to breakout_1 as
# execution: shadow (observe-only — DRAFT Tier-3, prop-EV-gated; 2026-06-29).
def trend_donchian_sol_prop_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian SOLUSDT 1h, swap-robust prop exits — breakout_1 shadow soak."""
    return _trend_donchian_variant_builder("trend_donchian_sol_prop", settings)


def trend_donchian_eth_prop_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian ETHUSDT 1h, swap-robust prop exits — breakout_1 shadow soak."""
    return _trend_donchian_variant_builder("trend_donchian_eth_prop", settings)


# ── trend_4h alt cells — bybit_1 DEMO soak (paper_ready, WS-C-validated) ────────
# Five symbol-pinned trend_donchian instances on the 4h candle (ETH/SOL/XRP/ADA/
# AVAX), routed to bybit_1 (Bybit demo — paper money) for decision/ML soak. The
# M15 WS-C k-fold sweep classified the trend_4h cell `paper_ready`: net-of-fee
# positive overall + survives 2x fees, failing only the strict every-fold gate on
# the recent (late-2025) regime (SRQ-20260618-001). Demo-only, observe-for-soak —
# NOT live-money-ready (real-money bybit_2 stays a separate Tier-3 gate). Each is
# BOTH-SIDES (no long_only — matches the WS-C validation run, unlike the prop
# trend_donchian_sol long-only cell). All reuse the symbol-generic
# _trend_donchian_variant_builder, which pins the traded symbol from each
# variant's own `symbols:` block and honours `enabled` as the single source of
# truth (2026-06-18, Tier-3).
def trend_donchian_eth_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on ETHUSDT 4h — bybit_1 demo soak (paper_ready)."""
    return _trend_donchian_variant_builder("trend_donchian_eth_4h", settings)


def trend_donchian_eth_4h_hd_signal_builder(settings: dict) -> Dict[str, Any]:
    """ETHUSDT 4h donchian EXIT-HEAD TWIN — bybit_1 demo floor (Tier-3, 2026-11-29). Entries byte-identical to trend_donchian_eth_4h;
    its config block adds exit_head_action: close + exit_head_model (the control leg only annotates)."""
    return _trend_donchian_variant_builder("trend_donchian_eth_4h_hd", settings)


def trend_donchian_sol_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on SOLUSDT 4h — bybit_1 demo soak (paper_ready)."""
    return _trend_donchian_variant_builder("trend_donchian_sol_4h", settings)


def trend_donchian_xrp_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on XRPUSDT 4h — bybit_1 demo soak (paper_ready)."""
    return _trend_donchian_variant_builder("trend_donchian_xrp_4h", settings)


def trend_donchian_xrp_adx25_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on XRPUSDT 4h with the ADX-tightened trail declared — bybit_1
    (Bybit demo) soak alias of trend_donchian_xrp_4h (OPERATOR-DECISIONS-1022)."""
    return _trend_donchian_variant_builder("trend_donchian_xrp_adx25", settings)


def trend_donchian_ada_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on ADAUSDT 4h — bybit_1 demo soak (paper_ready)."""
    return _trend_donchian_variant_builder("trend_donchian_ada_4h", settings)


def trend_donchian_avax_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """trend_donchian on AVAXUSDT 4h — bybit_1 demo soak (paper_ready)."""
    return _trend_donchian_variant_builder("trend_donchian_avax_4h", settings)


def mes_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """MES daily LONG-ONLY trend-follower (overnight research 2026-06-01).

    A BTC-uncorrelated equity-index diversifier: Donchian-breakout + Chandelier
    ATR trail on the MES daily candle, reusing the SAME unit
    (``src.units.strategies.trend_donchian.order_package``) but **gated
    long-only** — short signals are suppressed (``side="none"``) because the
    equity-index edge is the long side (the secular uptrend punishes
    trend-breakout shorts; the research short-side was net-negative on SPX/MES).

    Routed to the IBKR ``ib_paper`` account (MES futures); ``fetch_candles``
    routes the MES symbol to IBKR automatically via
    ``connector_for_symbol``. Cleared for ``execution: shadow`` after the
    overnight sweep + pre-shadow validation on SPX (the CFD proxy): net-positive
    in IS+OOS across THREE independent families (trend/TSMOM/MA-cross),
    near-zero correlation to the BTC roster, tiny drawdown. CAVEAT: validated on
    SPX500-CFD, not live MES, and live MES history is short — this shadow run
    collects the live-instrument data needed before any promotion. Evidence:
    docs/research/overnight-strategy-research-2026-06-01.md (PERF-20260531-001).

    Honours the YAML ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    mes_cfg = strategies_cfg.get("mes_trend_long_1d", {}) or {}

    # This strategy is routed only to the MES (ib_paper) account, so the tick
    # symbol is MES; default to MES if a caller omits it.
    symbol = settings.get("SYMBOL", settings.get("symbol", "MES"))

    if not bool(mes_cfg.get("enabled", False)):
        logger.info(
            "mes_trend_long_1d: strategy disabled in config/strategies.yaml - "
            "returning side=none"
        )
        return _with_signal_package("mes_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "mes_trend_long_1d",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        mes_cfg.get("timeframe")
        or settings.get("MES_TREND_LONG_1D_TIMEFRAME")
        or "1d"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"mes_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the IBKR connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **mes_cfg}
    cfg["strategy_label"] = "mes_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("mes_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "mes_trend_long_1d_eval",
                "strategy": "mes_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("mes_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("mes_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "mes_trend_long_1d",
                "reason": str(exc),
            },
        })

    # LONG-ONLY gate: suppress short signals — the equity-index edge is the long
    # side only (the validated short-side was net-negative). This is the one
    # behavioural difference from the live trend_donchian unit.
    if pkg["direction"] != "long":
        logger.info("mes_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "mes_trend_long_1d_eval",
                "strategy": "mes_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("mes_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("mes_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "mes_trend_long_1d",
                "reason": "short_suppressed_long_only",
            },
        })

    side = "buy"
    logger.info(
        "mes_trend_long_1d: buy signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "mes_trend_long_1d_eval",
            "strategy": "mes_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("mes_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "mes_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "mes_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": "long",
        },
    }
    _emit_shadow_preds(
        "mes_trend_long_1d", sig, mes_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("mes_trend_long_1d", sig)


def _metals_pullback_signal_builder(
    settings: dict,
    *,
    strategy_name: str,
    default_symbol: str,
) -> Dict[str, Any]:
    """Shared body for the WS-A metals pullback sleeve (MGC / MHG).

    A BTC-uncorrelated WS-A-validated diversifier: the HTF trend-pullback
    continuation unit (``src.units.strategies.htf_pullback_trend_2h.order_package``)
    on the COMEX-micro-metal daily candle, routed to the IBKR ``ib_paper``
    account. Unlike ``mes_trend_long_1d`` this trades BOTH directions — the
    pullback edge is symmetric (long pullbacks in uptrends, short pullbacks in
    downtrends), so there is NO long-only gate. The live config exactly
    reproduces the backtest-validated WS-A S2/S3 params (mirrored by
    ``scripts/backtest_pullback.py``); honours the YAML ``enabled`` flag as the
    single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    strat_cfg = strategies_cfg.get(strategy_name, {}) or {}

    # Routed only to the metals (ib_paper) account, so the tick symbol is the
    # metal; default to it if a caller omits it.
    symbol = settings.get("SYMBOL", settings.get("symbol", default_symbol))

    if not bool(strat_cfg.get("enabled", False)):
        logger.info(
            "%s: strategy disabled in config/strategies.yaml - returning side=none",
            strategy_name,
        )
        return _with_signal_package(strategy_name, {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": strategy_name,
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(strat_cfg.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"{strategy_name}: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the IBKR connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **strat_cfg}
    cfg["strategy_label"] = strategy_name

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("%s: no actionable signal (%s)", strategy_name, exc)
        try:
            log_signal(_stamp_regime({
                "event": f"{strategy_name}_eval",
                "strategy": strategy_name,
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", strategy_name)
        return _with_signal_package(strategy_name, {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": strategy_name,
                "reason": str(exc),
            },
        })

    # No long-only gate: the pullback edge is symmetric, so honour BOTH
    # directions (the deliberate difference from mes_trend_long_1d).
    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "%s: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        strategy_name, side, symbol, pkg["entry"], pkg["sl"], pkg["tp"],
        pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": f"{strategy_name}_eval",
            "strategy": strategy_name,
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", strategy_name)

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": strategy_name,
        "meta": {
            **pkg_meta,
            "strategy_name": strategy_name,
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        strategy_name, sig, strat_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package(strategy_name, sig)


def mgc_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """Micro Gold (MGC) daily HTF-pullback diversifier (WS-A S2/S3).

    Reuses ``htf_pullback_trend_2h.order_package`` on the MGC daily candle,
    routed to the IBKR ``ib_paper`` account (COMEX Micro Gold). Trades both
    directions (no long-only gate). Validated params (pullback_frac 0.618,
    trend_lookback 40, pullback_lookback 15) live in config/strategies.yaml and
    are mirrored by scripts/backtest_pullback.py. Honours the YAML ``enabled``
    flag as the single source of truth.
    """
    return _metals_pullback_signal_builder(
        settings, strategy_name="mgc_pullback_1d", default_symbol="MGC",
    )


def mhg_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """Micro Copper (MHG) daily HTF-pullback diversifier (WS-A S2/S3).

    Reuses ``htf_pullback_trend_2h.order_package`` on the MHG daily candle,
    routed to the IBKR ``ib_paper`` account (COMEX Micro Copper). Trades both
    directions (no long-only gate). Validated params (pullback_frac 0.5,
    trend_lookback 40, pullback_lookback 15) live in config/strategies.yaml and
    are mirrored by scripts/backtest_pullback.py. Honours the YAML ``enabled``
    flag as the single source of truth.
    """
    return _metals_pullback_signal_builder(
        settings, strategy_name="mhg_pullback_1d", default_symbol="MHG",
    )


def squeeze_breakout_4h_signal_builder(settings: dict) -> Dict[str, Any]:
    """Volatility-squeeze breakout (S-STRAT-IMPROVE-S9), member-#3 candidate.

    Fetches 4h candles, calls
    ``src.units.strategies.squeeze_breakout_4h.order_package``, maps to the
    pipeline-shape signal dict. The best member-#3 candidate found
    (uncorrelated 0.30 vs the live trend, robust plateau) but run
    ``execution: shadow`` — logs order packages on real ticks, never sends
    a live order — pending live proof. Evidence:
    docs/audits/squeeze-breakout-complement-2026-05-24.md. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.squeeze_breakout_4h import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    sqz_cfg = strategies_cfg.get("squeeze_breakout_4h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(sqz_cfg.get("enabled", False)):
        logger.info(
            "squeeze_breakout_4h: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("squeeze_breakout_4h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "squeeze_breakout_4h",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        sqz_cfg.get("timeframe")
        or settings.get("SQUEEZE_BREAKOUT_4H_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "4h"
    )

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"squeeze_breakout_4h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **sqz_cfg}

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("squeeze_breakout_4h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "squeeze_breakout_4h_eval",
                "strategy": "squeeze_breakout_4h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("squeeze_breakout_4h: dedicated audit emit failed")
        return _with_signal_package("squeeze_breakout_4h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "squeeze_breakout_4h",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "squeeze_breakout_4h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "squeeze_breakout_4h_eval",
            "strategy": "squeeze_breakout_4h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("squeeze_breakout_4h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "squeeze_breakout_4h",
        "meta": {
            **pkg_meta,
            "strategy_name": "squeeze_breakout_4h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
            # Moot while execution:shadow (never sends a live order) but
            # carried for any future flip, same pattern as the other members.
        },
    }
    _emit_shadow_preds(
        "squeeze_breakout_4h", sig, sqz_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("squeeze_breakout_4h", sig)


def fvg_range_15m_signal_builder(settings: dict) -> Dict[str, Any]:
    """FVG range / mean-reversion (S-STRAT-IMPROVE, 2026-05-30) — the range
    member the roster was missing. Inside a confirmed STATIC horizontal range
    (low ADX = chop, sane width, both boundaries touched >=4x), an unfilled FVG
    in the lower/upper third is a mean-reversion S/R level: enter on a
    wick-rejection at the gap, stop beyond the gap/boundary, target the OPPOSITE
    boundary (full-range reversion). The deliberate opposite of ict_scalp_5m,
    which uses an FVG DIRECTIONALLY (continuation, not reversion).

    Fetches 15m candles, calls
    ``src.units.strategies.fvg_range_15m.order_package``, and maps the result
    into the pipeline-shape signal dict. Validated net-positive in the chop
    regime where the trend-followers are flat (FULL 5y +24.4R, exp +0.363; OOS
    2024-2026 +21.8R, exp +0.518, no overfit decay) but low-frequency and
    recent-regime-concentrated, so it runs ``execution: shadow`` — logs order
    packages on real ticks, never sends a live order. Full evidence:
    docs/audits/fvg-range-complement-2026-05-30.md.

    Honours the ``enabled`` flag in ``config/strategies.yaml`` as the single
    source of truth: ``enabled: false`` short-circuits to ``side="none"``. The
    ``execution: shadow`` gate is enforced downstream in the Accounts layer, not
    here — this builder always produces the real signal so the shadow log
    captures exactly what would have traded.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.fvg_range_15m import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 — never fail-open on a config error
        strategies_cfg = {}
    fvg_cfg = strategies_cfg.get("fvg_range_15m", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "BTCUSDT"))

    if not bool(fvg_cfg.get("enabled", False)):
        logger.info(
            "fvg_range_15m: strategy disabled in config/strategies.yaml — "
            "returning side=none"
        )
        return _with_signal_package("fvg_range_15m", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "fvg_range_15m",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(
        fvg_cfg.get("timeframe")
        or settings.get("FVG_RANGE_TIMEFRAME")
        or settings.get("TIMEFRAME")
        or "15m"
    )

    exchange = _build_killzone_exchange(settings)
    # range_lookback (48) + ADX/ATR warmup; 250 gives generous headroom.
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=250,
    )
    if candles_df is None:
        raise RuntimeError(
            f"fvg_range_15m: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the exchange connection "
            "is configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **fvg_cfg}

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("fvg_range_15m: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "fvg_range_15m_eval",
                "strategy": "fvg_range_15m",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("fvg_range_15m: dedicated audit emit failed")
        return _with_signal_package("fvg_range_15m", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "fvg_range_15m",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "fvg_range_15m: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "fvg_range_15m_eval",
            "strategy": "fvg_range_15m",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
            # Decision geometry the strategy already computed — surfaced so the
            # dashboard can DRAW the FVG zone it traded on (same keys as
            # ict_scalp). range_hi/range_lo bound the channel for the overlay.
            "fvg_low": pkg_meta.get("fvg_low"),
            "fvg_high": pkg_meta.get("fvg_high"),
            "range_hi": pkg_meta.get("range_hi"),
            "range_lo": pkg_meta.get("range_lo"),
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("fvg_range_15m: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "fvg_range_15m",
        "meta": {
            **pkg_meta,
            "strategy_name": "fvg_range_15m",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
            # Moot while execution:shadow (never sends a live order) but carried
            # for any future flip, same pattern as the other members.
        },
    }
    _emit_shadow_preds(
        "fvg_range_15m", sig, fvg_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("fvg_range_15m", sig)


def xauusd_trend_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """XAU/USD 1h trend-follower (M15 Phase 3, S-M15-PHASE3-XAU-SHADOW).

    The strongest cell of the M15 Phase-0 generalization sweep
    (docs/research/m15-phase0-results-2026-06-10.md): Donchian-breakout +
    Chandelier ATR trail on gold 1h, net-of-fee train +78.4R (1024
    trades) / OOS +36.8R (245 trades) at the harness defaults pinned in
    config/strategies.yaml. Reuses the SAME unit
    (``src.units.strategies.trend_donchian.order_package``),
    BIDIRECTIONAL — both sides validated on gold (unlike the long-only
    equity-index variant). Routed only to the ``oanda_practice`` account
    (paper money); ``fetch_candles`` routes XAUUSD to OANDA via the
    instrument profile.

    FX WEEKEND GATE: gold trades 24/5 — from Friday 21:00 UTC to Sunday
    21:00 UTC the market is closed and the last fetched candles are
    stale. The builder returns ``side=none`` (reason
    ``fx_market_closed``) during that window so closed-market data can
    never produce entries. Fail-permissive: only an explicit closed
    verdict from ``src.runtime.market_hours`` gates.

    Honours the YAML ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    xau_cfg = strategies_cfg.get("xauusd_trend_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "XAUUSD"))

    if not bool(xau_cfg.get("enabled", False)):
        logger.info(
            "xauusd_trend_1h: strategy disabled in config/strategies.yaml - "
            "returning side=none"
        )
        return _with_signal_package("xauusd_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "xauusd_trend_1h",
                "reason": "disabled_in_yaml",
            },
        })

    try:
        fx_open = is_market_open("fx")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        fx_open = True
    if not fx_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("xauusd_trend_1h", symbol, "fx_market_closed")

    timeframe = str(xau_cfg.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"xauusd_trend_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the OANDA connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **xau_cfg}
    cfg["strategy_label"] = "xauusd_trend_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("xauusd_trend_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "xauusd_trend_1h_eval",
                "strategy": "xauusd_trend_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("xauusd_trend_1h: dedicated audit emit failed")
        return _with_signal_package("xauusd_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "xauusd_trend_1h",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "xauusd_trend_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "xauusd_trend_1h_eval",
            "strategy": "xauusd_trend_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("xauusd_trend_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "xauusd_trend_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "xauusd_trend_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "xauusd_trend_1h", sig, xau_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("xauusd_trend_1h", sig)


def mgc_trend_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """MGC (micro gold futures) 1h trend-follower — the IBKR sibling of
    ``xauusd_trend_1h``.

    Same validated edge, same underlying (gold), different venue: MGC is
    COMEX micro-gold futures on IBKR, so the strategy runs on the same
    Donchian-breakout + Chandelier ATR trail
    (``src.units.strategies.trend_donchian.order_package``), BIDIRECTIONAL,
    at the params pinned in ``config/strategies.yaml``. Confirmatory backtest
    (gold 1h at MGC-realistic 1.5 bps round-trip cost): TRAIN 2019-24 +49.4R /
    1024t, OOS 2025-26 +32.2R / 245t (expectancy 0.13R, maxDD 9.1R), robust to
    3 bps (+27.6R OOS). MGC's low futures cost (~1-1.5 bps) is why this venue
    clears where OANDA spot was marginal — see the #3447/#3448 trainer
    backtests. Routed to the IBKR ``ib_paper`` account (paper money);
    ``fetch_candles`` routes MGC to IBKR via the instrument profile.

    No FX weekend gate (unlike the OANDA-spot ``xauusd_trend_1h``): MGC is a
    CME future, ``market_hours`` has no CME asset class, and the sibling IBKR
    futures sleeves (``mes_trend_long_1d``, ``mgc_pullback_1d``) don't gate —
    IBKR won't fire a fresh Donchian breakout on repeated stale closed-market
    candles. Honours the YAML ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    mgc_cfg = strategies_cfg.get("mgc_trend_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "MGC"))

    if not bool(mgc_cfg.get("enabled", False)):
        logger.info(
            "mgc_trend_1h: strategy disabled in config/strategies.yaml - "
            "returning side=none"
        )
        return _with_signal_package("mgc_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "mgc_trend_1h",
                "reason": "disabled_in_yaml",
            },
        })

    timeframe = str(mgc_cfg.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(
        symbol, timeframe, exchange_client=exchange, limit=200,
    )
    if candles_df is None:
        raise RuntimeError(
            f"mgc_trend_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the IBKR connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **mgc_cfg}
    cfg["strategy_label"] = "mgc_trend_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("mgc_trend_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "mgc_trend_1h_eval",
                "strategy": "mgc_trend_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("mgc_trend_1h: dedicated audit emit failed")
        return _with_signal_package("mgc_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {
                "strategy_name": "mgc_trend_1h",
                "reason": str(exc),
            },
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "mgc_trend_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "mgc_trend_1h_eval",
            "strategy": "mgc_trend_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("mgc_trend_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "mgc_trend_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "mgc_trend_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(
        "mgc_trend_1h", sig, mgc_cfg, symbol,
        timeframe=timeframe, candles_df=candles_df,
    )
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("mgc_trend_1h", sig)



#: leg -> open (epoch s) of the stale last bar this process already logged.
_SESSION_BAR_LOGGED: dict[str, float] = {}

#: (venue, symbol, timeframe) -> epoch s of the last cache-bypassing re-read made while the
#: session read CLOSED. TICK-SESSION-REREAD (Manager 26a ruling 2026-11-27 13:35Z): outside the
#: session that re-read can only return the previous session's bar again. Since GATE-MARKET-HOURS
#: went report-only (2026-11-12) it ran on every tick from the US close to the next open. Measured
#: over 19 ticks after the 12:58Z restart (pre-open): fetch.1d 279 venue calls, ~5.4 s/tick.
_SESSION_REREAD_AT: dict[tuple, float] = {}

#: At most one bypass re-read per (venue, symbol, timeframe) per this many seconds while the
#: session reads closed. This is a RATE LIMIT, not a gate. If the calendar is wrong (a special
#: open, a misread half day), the bar is picked up on the next re-read, at most this late, and a
#: whole session is never missed. Inside the session the re-read runs on every tick, as before.
_SESSION_REREAD_CLOSED_INTERVAL_S = 300.0


def _session_reads_closed(now_s: float) -> bool:
    """True only when market_hours positively reads the US equity session as CLOSED at ``now_s``.

    Any error reads OPEN, so the re-read runs on every tick (today's behaviour) and is never
    rate-limited on a guess."""
    try:
        from datetime import datetime as _dt, timezone as _tz
        from src.runtime.market_hours import is_market_open
        return not is_market_open("us_equity", _dt.fromtimestamp(now_s, tz=_tz.utc))
    except Exception:  # noqa: BLE001  # allow-silent: fail-open to today's every-tick re-read
        return False


def _session_reread_key(exchange: Any, symbol: str, timeframe: str) -> tuple:
    try:
        from src.runtime.market_data import _venue_of_client
        venue = _venue_of_client(exchange)
    except Exception:  # noqa: BLE001  # allow-silent: an unnamed venue keeps its own bucket
        venue = "unknown"
    return (venue, str(symbol).upper(), str(timeframe))


def _fetch_session_frame(name: str, symbol: str, timeframe: str, exchange: Any,
                         *, now: float | None = None) -> tuple[Any, str | None]:
    """Candles for a US-session ``decision_bar: forming`` leg: ``(frame, skip)``.

    WHY (PREVBAR, 2026-10-03): such a leg decides on the frame's LAST row as the
    session's still-forming bar. At the US open that row was the PREVIOUS
    session's bar. On 2026-09-28 the first fetch after the 13:30Z open (13:31Z)
    returned a 1d frame ending in Friday 09-25's bar. The candle cache
    (``CANDLE_CACHE_TTL_MAX_S`` = 300 s live) then served that frame to the
    13:33Z and 13:35Z ticks. ``slv_pullback_1d`` and ``gdx_pullback_1d`` each
    printed three buys on Friday's bar, each with an identical adx_14
    fingerprint. Both flipped to ``none`` at 13:37Z on the first fresh frame,
    which held Monday's bar. Source: ``signals`` rows via ``/api/diag/audit_query``,
    read 2026-10-03.

    So: a frame whose last bar has already CLOSED (``closed_bars.last_bar_is_forming``
    is False) is not this session's decision bar. Re-read it once, bypassing
    the cache, because a cached copy may predate the bar's publication. If the
    venue still has not published the session's bar, return the skip reason
    ``session_bar_not_published``: no decision is made on the old bar, and the
    next tick tries again. An unknown timeframe or an unreadable timestamp is
    passed through unchanged, because refusing needs certainty.
    """
    from src.runtime.closed_bars import TF_SECONDS, _epoch_seconds, _last_timestamp, last_bar_is_forming
    from src.runtime.market_data import fetch_candles
    import time as _time
    frame = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200)
    if frame is None or not TF_SECONDS.get(str(timeframe)):
        return frame, None
    now_s = _time.time() if now is None else float(now)
    if last_bar_is_forming(frame, timeframe, now=now_s) or _epoch_seconds(_last_timestamp(frame)) is None:
        return frame, None
    if _session_reads_closed(now_s):
        # TICK-SESSION-REREAD: closed session, so the re-read is rate-limited, not skipped.
        key = _session_reread_key(exchange, symbol, timeframe)
        last = _SESSION_REREAD_AT.get(key)
        if last is not None and 0 <= now_s - last < _SESSION_REREAD_CLOSED_INTERVAL_S:
            return frame, "session_bar_not_published"
        _SESSION_REREAD_AT[key] = now_s
    frame = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200,
                          bypass_cache=True)
    if frame is None or last_bar_is_forming(frame, timeframe, now=now_s):
        return frame, None
    last_open = _epoch_seconds(_last_timestamp(frame))
    if _SESSION_BAR_LOGGED.get(name) != last_open:
        _SESSION_BAR_LOGGED[name] = last_open
        logger.info(
            "%s: venue has not published this session's %s bar yet (last bar opened "
            "%s is already closed) — not deciding on the previous bar; retrying next tick",
            name, timeframe, last_open)
    return frame, "session_bar_not_published"


def spy_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """SPY daily LONG-ONLY trend-follower (M15 Phase 4 buildout, S-M15-PHASE4).

    The direct ETF replacement for the MES futures leg (Phase-0: train +16.0R / OOS +9.2R). Runs on the ``alpaca_paper`` account (PAPER money; bracket
    orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.trend_donchian.order_package`` unit. LONG-ONLY (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("spy_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SPY"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("spy_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("spy_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("spy_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("spy_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("spy_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"spy_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "spy_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("spy_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "spy_trend_long_1d_eval",
                "strategy": "spy_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("spy_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("spy_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_trend_long_1d", "reason": str(exc)},
        })

    # LONG-ONLY gate: the equity-index edge is the long side (mirrors
    # mes_trend_long_1d; the validated short side was net-negative).
    if pkg["direction"] != "long":
        logger.info("spy_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "spy_trend_long_1d_eval",
                "strategy": "spy_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("spy_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("spy_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "spy_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "spy_trend_long_1d_eval",
            "strategy": "spy_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("spy_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "spy_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "spy_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("spy_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("spy_trend_long_1d", sig)


def iwm_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """IWM daily LONG-ONLY trend-follower (ETF-breadth daily sweep 2026-06-20).

    Russell-2000 small-cap ETF trend leg — the small-cap sibling of
    spy_trend_long_1d / qqq_trend_long_1d. The only ``live_ready`` /
    every-fold cell in the ETF-breadth daily sweep (2026-06-20). Runs on the
    ``alpaca_paper`` account (PAPER money; bracket orders carry broker-side
    SL/TP). Reuses the ``src.units.strategies.trend_donchian.order_package``
    unit. LONG-ONLY (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("iwm_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "IWM"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("iwm_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("iwm_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iwm_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("iwm_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("iwm_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("iwm_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iwm_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"iwm_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "iwm_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("iwm_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "iwm_trend_long_1d_eval",
                "strategy": "iwm_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("iwm_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("iwm_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iwm_trend_long_1d", "reason": str(exc)},
        })

    # LONG-ONLY gate: the equity-index edge is the long side (mirrors
    # spy_trend_long_1d; the validated short side was net-negative).
    if pkg["direction"] != "long":
        logger.info("iwm_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "iwm_trend_long_1d_eval",
                "strategy": "iwm_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("iwm_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("iwm_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iwm_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "iwm_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "iwm_trend_long_1d_eval",
            "strategy": "iwm_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("iwm_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "iwm_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "iwm_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("iwm_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("iwm_trend_long_1d", sig)


def splg_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """SPYM daily LONG-ONLY trend-follower (cheap-share SPY proxy).

    SPDR Portfolio S&P 500 ETF (SPYM) trend leg — a cheap-share (~$84) proxy
    for SPY, the S&P-500 sibling of spy_trend_long_1d / iwm_trend_long_1d.
    Runs on the ``alpaca_paper`` account (PAPER money; bracket orders carry
    broker-side SL/TP). Reuses the
    ``src.units.strategies.trend_donchian.order_package`` unit. LONG-ONLY
    (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("splg_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SPYM"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("splg_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("splg_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "splg_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("splg_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("splg_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("splg_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "splg_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"splg_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "splg_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("splg_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "splg_trend_long_1d_eval",
                "strategy": "splg_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("splg_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("splg_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "splg_trend_long_1d", "reason": str(exc)},
        })

    # LONG-ONLY gate: the equity-index edge is the long side (mirrors
    # spy_trend_long_1d; the validated short side was net-negative).
    if pkg["direction"] != "long":
        logger.info("splg_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "splg_trend_long_1d_eval",
                "strategy": "splg_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("splg_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("splg_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "splg_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "splg_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "splg_trend_long_1d_eval",
            "strategy": "splg_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("splg_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "splg_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "splg_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("splg_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("splg_trend_long_1d", sig)


def scha_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """SCHA daily LONG-ONLY trend-follower (cheap-share IWM proxy).

    Schwab US Small-Cap ETF (SCHA) trend leg — a cheap-share (~$35) proxy for
    IWM, a small-cap sibling of iwm_trend_long_1d. Observe-only paper soak:
    the edge is marginal (backtest +9.8R / +0.19R expectancy vs IWM +12.3R).
    Runs on the ``alpaca_paper`` account (PAPER money; bracket orders carry
    broker-side SL/TP). Reuses the
    ``src.units.strategies.trend_donchian.order_package`` unit. LONG-ONLY
    (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("scha_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SCHA"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("scha_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("scha_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "scha_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("scha_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("scha_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("scha_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "scha_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"scha_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "scha_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("scha_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "scha_trend_long_1d_eval",
                "strategy": "scha_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("scha_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("scha_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "scha_trend_long_1d", "reason": str(exc)},
        })

    # LONG-ONLY gate: the equity-index edge is the long side (mirrors
    # spy_trend_long_1d; the validated short side was net-negative).
    if pkg["direction"] != "long":
        logger.info("scha_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "scha_trend_long_1d_eval",
                "strategy": "scha_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("scha_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("scha_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "scha_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "scha_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "scha_trend_long_1d_eval",
            "strategy": "scha_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("scha_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "scha_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "scha_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("scha_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("scha_trend_long_1d", sig)


def qqq_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """QQQ daily LONG-ONLY trend-follower (M15 Phase 4 buildout, S-M15-PHASE4).

    Equity-index ETF diversifier, mes_trend_long_1d mirror (Phase-0: train +16.2R / OOS +10.9R). Runs on the ``alpaca_paper`` account (PAPER money; bracket
    orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.trend_donchian.order_package`` unit. LONG-ONLY (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("qqq_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "QQQ"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("qqq_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("qqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("qqq_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("qqq_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("qqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"qqq_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "qqq_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("qqq_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "qqq_trend_long_1d_eval",
                "strategy": "qqq_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qqq_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("qqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_trend_long_1d", "reason": str(exc)},
        })

    # LONG-ONLY gate: the equity-index edge is the long side (mirrors
    # mes_trend_long_1d; the validated short side was net-negative).
    if pkg["direction"] != "long":
        logger.info("qqq_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "qqq_trend_long_1d_eval",
                "strategy": "qqq_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qqq_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("qqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "qqq_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "qqq_trend_long_1d_eval",
            "strategy": "qqq_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("qqq_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "qqq_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "qqq_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("qqq_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("qqq_trend_long_1d", sig)


def tqqq_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """TQQQ (3x Nasdaq-100) daily LONG-ONLY trend-follower.

    Leveraged-ETF sibling of ``qqq_trend_long_1d`` — same validated
    ``trend_donchian`` unit, same params (donchian 30 / atr-stop 2.5 /
    trail 4.0), same US-session gate, LONG-ONLY. TQQQ tracks 3x the daily
    Nasdaq-100; backtested on the ACTUAL TQQQ price series (which embeds
    leverage decay + the ~0.95% expense ratio): net +13.8R OOS 2019-2026,
    `paper_ready`, beat the QQQ cell — the Donchian trend filter sidesteps
    the high-vol chop where leveraged decay bites (docs/research/
    leveraged-etf-research-2026-06-30.md). Runs on ``alpaca_paper`` (PAPER
    money), bracket orders carry broker-side SL/TP. Honours the YAML
    ``enabled`` flag.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("tqqq_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "TQQQ"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("tqqq_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("tqqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tqqq_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("tqqq_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("tqqq_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("tqqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tqqq_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"tqqq_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "tqqq_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("tqqq_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "tqqq_trend_long_1d_eval",
                "strategy": "tqqq_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("tqqq_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("tqqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tqqq_trend_long_1d", "reason": str(exc)},
        })

    if pkg["direction"] != "long":
        logger.info("tqqq_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "tqqq_trend_long_1d_eval",
                "strategy": "tqqq_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("tqqq_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("tqqq_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tqqq_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "tqqq_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "tqqq_trend_long_1d_eval",
            "strategy": "tqqq_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("tqqq_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "tqqq_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "tqqq_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("tqqq_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("tqqq_trend_long_1d", sig)


#: symbol -> (entry session date, SIP closed-bar frame): closed daily bars do not change within a session, so the SIP read is made
#: once per symbol per session (18 reads a day), not on every tick (row INDEX-CAPIT-SIP-CLOSED-BARS).
_INDEX_CAPIT_SIP_CACHE: Dict[str, tuple] = {}


def _index_capit_sip_frame(symbol: str, exchange: Any, frame: Any, window: int = 200) -> tuple:
    """``(frame, signal_feed)`` for ``index_capitulation_1x``: the CLOSED daily rows from Alpaca ``feed=sip`` plus the venue frame's
    last (forming entry-session) row, which stays on the account's feed (IEX) as the entry reference. Row INDEX-CAPIT-SIP-CLOSED-BARS.

    WHY: measured over 975 sessions on 12 tickers, the IEX daily bars reproduce 144 of the backtest's 148 signals but add 21 IEX-only
    signals and cost ~4.9 R in entry price on matched trades (``comms/research/INDEX-CAPIT-1X-LEG/feed_agreement.json``). The backtest
    read consolidated bars; SIP is the consolidated tape, and the free plan serves it for requests ending > 15 minutes ago
    (``AlpacaMarketData.get_closed_bars``). Only this leg's signal input changes; ``ALPACA_DATA_FEED`` and every other consumer keep
    their feed.

    When SIP cannot be read (a venue without ``get_closed_bars``, a failed read, or SIP not yet holding the previous session), the
    venue frame is returned unchanged and ``signal_feed`` names why (``iex_fallback:<reason>``): the leg keeps trading on the feed
    it traded on before this row (the manager's accepted option A), and the reason is on every eval row and package. Never raises.
    """
    from src.units.strategies.index_capitulation_1x import _session_dates

    getter = getattr(exchange, "get_closed_bars", None)
    if getter is None:
        return frame, "venue_default"
    try:
        dates = _session_dates(frame)
        entry_session = dates[-1]
        prev_session = dates[-2] if len(dates) >= 2 else None
        cached = _INDEX_CAPIT_SIP_CACHE.get(symbol)
        if cached is not None and cached[0] == entry_session:
            sip_closed = cached[1]
        else:
            sip = getter(symbol, "1d", limit=window + 5, feed="sip")
            if sip is None or len(sip) == 0:
                state = (getattr(exchange, "last_read_state", {}) or {}).get(symbol) or "none"
                return frame, f"iex_fallback:sip_{state}"
            sip_dates = _session_dates(sip)
            keep = [i for i, d in enumerate(sip_dates) if d < entry_session]
            sip_closed = sip.iloc[keep].reset_index(drop=True)
            if len(sip_closed) == 0:
                return frame, "iex_fallback:sip_no_closed_rows"
            last_closed = _session_dates(sip_closed)[-1]
            if prev_session is not None and last_closed < prev_session:
                return frame, f"iex_fallback:sip_stale:{last_closed}<{prev_session}"
            _INDEX_CAPIT_SIP_CACHE[symbol] = (entry_session, sip_closed)
        cols = [c for c in frame.columns if c in sip_closed.columns]
        out = pd.concat([sip_closed[cols].tail(window - 1), frame[cols].iloc[[-1]]], ignore_index=True)
        return out, "sip_closed"
    except Exception as exc:  # noqa: BLE001 - the venue frame is the floor; the reason rides on the eval row
        logger.warning("index_capitulation_1x: SIP closed-bar splice failed for %s (%s); signal on the venue feed", symbol, exc)
        return frame, f"iex_fallback:splice_error:{type(exc).__name__}"


def index_capitulation_1x_signal_builder(settings: dict) -> Dict[str, Any]:
    """Daily LONG-ONLY capitulation-bounce leg on 18 1x index ETFs (row INDEX-CAPIT-1X-LEG; module
    ``src.units.strategies.index_capitulation_1x``, spec ``comms/research/INDEX-CAPIT-1X-LEG/spec.json``).

    Decides on the CLOSED daily bars and enters during the entry session (spec: "buy the next session's open"). So it emits only
    in US regular hours, on a frame whose last row is that session's bar (``_fetch_session_frame``), and only once per signal:
    a package already created for this symbol in the entry session means the signal's one trade was taken (a stop-out followed
    by a bounce above the stop the same day must not re-enter; the bar debounce that used to hold this was removed 2026-11-12).
    These three are the strategy's own entry rule, not account or execution gates. Honours the YAML ``enabled`` flag.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.index_capitulation_1x import NAME, order_package
    from src.runtime.market_hours import us_equity_session

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get(NAME, {}) or {}
    symbol = settings.get("SYMBOL", settings.get("symbol", ""))

    signal_feed: Dict[str, Any] = {"feed": None}

    def _none(reason: str, candles_df: Any = None) -> Dict[str, Any]:
        if candles_df is not None:
            try:
                log_signal(_stamp_regime({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol,
                                          "timeframe": "1d", "side": "none", "reason": reason,
                                          "signal_feed": signal_feed["feed"]}, candles_df))
            except Exception:  # noqa: BLE001
                logger.exception("%s: dedicated audit emit failed", NAME)
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": reason}})

    if not bool(cfg_yaml.get("enabled", False)):
        return _none("disabled_in_yaml")
    if symbol not in (cfg_yaml.get("symbols") or []):
        return _none("symbol_not_in_leg_population")
    try:
        session = us_equity_session()
    except Exception:  # noqa: BLE001 - unreadable clock: let the frame check below decide
        session = "rth"
    if session != "rth":
        return _none(f"outside_entry_session:{session}")

    timeframe = "1d"
    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame(NAME, symbol, timeframe, exchange)
    if _session_skip is not None:
        return _none(_session_skip)
    if candles_df is None:
        raise RuntimeError(f"{NAME}: no candle data returned for symbol={symbol} timeframe={timeframe}")
    _publish_liquidity_state(symbol, candles_df)
    # INDEX-CAPIT-SIP-CLOSED-BARS: the signal reads SIP closed bars; the forming row (entry reference) stays on the venue feed
    candles_df, signal_feed["feed"] = _index_capit_sip_frame(symbol, exchange, candles_df)

    cfg: Dict[str, Any] = {**cfg_yaml, "symbol": symbol, "timeframe": timeframe, "strategy_label": NAME}
    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        return _none(str(exc), candles_df)

    try:
        from src.runtime.strategy_monocle import _same_bar_entry_for_strategy
        taken = _same_bar_entry_for_strategy(NAME, symbol=symbol)
    except Exception:  # noqa: BLE001 - an unreadable journal must not strand the leg; the open-package gate still holds stacking
        taken = None
    if taken is not None:
        return _none(f"signal_already_entered:{taken.get('order_package_id')}", candles_df)

    pkg_meta = pkg.get("meta") or {}
    logger.info("%s: buy signal at %s (signal %s, entry=%s sl=%s tp=%s K*=%s)", NAME, symbol,
                pkg_meta.get("signal_date"), pkg["entry"], pkg["sl"], pkg["tp"], pkg_meta.get("k_star"))
    try:
        log_signal(_stamp_regime({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": timeframe,
                                  "side": "buy", "entry": pkg["entry"], "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
                                  "confidence": pkg["confidence"], "signal_date": pkg_meta.get("signal_date"),
                                  "signal_feed": signal_feed["feed"]}, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", NAME)
    sig = {
        "symbol": symbol,
        "side": "buy",
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": NAME,
        "meta": {**pkg_meta, "strategy_name": NAME, "confidence": pkg["confidence"], "direction": "long",
                 "signal_feed": signal_feed["feed"]},
    }
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # label only
    return _with_signal_package(NAME, sig)


def qld_trend_long_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """QLD (2x Nasdaq-100) daily LONG-ONLY trend-follower.

    2x-leveraged sibling of ``qqq_trend_long_1d`` / ``tqqq_trend_long_1d`` —
    same ``trend_donchian`` unit + params, US-session gate, LONG-ONLY. QLD
    tracks 2x the daily Nasdaq-100 (lower decay than the 3x TQQQ).
    Backtested on the actual QLD price series: net +12.7R OOS 2019-2026,
    `paper_ready` (docs/research/leveraged-etf-research-2026-06-30.md).
    Runs on ``alpaca_paper`` (PAPER money). Honours the YAML ``enabled`` flag.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("qld_trend_long_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "QLD"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("qld_trend_long_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("qld_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qld_trend_long_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("qld_trend_long_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("qld_trend_long_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("qld_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qld_trend_long_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"qld_trend_long_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "qld_trend_long_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("qld_trend_long_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "qld_trend_long_1d_eval",
                "strategy": "qld_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qld_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("qld_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qld_trend_long_1d", "reason": str(exc)},
        })

    if pkg["direction"] != "long":
        logger.info("qld_trend_long_1d: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "qld_trend_long_1d_eval",
                "strategy": "qld_trend_long_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qld_trend_long_1d: dedicated audit emit failed")
        return _with_signal_package("qld_trend_long_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qld_trend_long_1d", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "qld_trend_long_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "qld_trend_long_1d_eval",
            "strategy": "qld_trend_long_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("qld_trend_long_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "qld_trend_long_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "qld_trend_long_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("qld_trend_long_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("qld_trend_long_1d", sig)


def gld_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """GLD daily HTF-pullback (bidirectional) (M15 Phase 4 buildout, S-M15-PHASE4).

    The ETF replacement for the MGC futures leg (Phase-0: train +4.9R / OOS +19.7R). Runs on the ``alpaca_paper`` account (PAPER money; bracket
    orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit.

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("gld_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "GLD"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("gld_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("gld_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("gld_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("gld_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("gld_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"gld_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "gld_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("gld_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "gld_pullback_1d_eval",
                "strategy": "gld_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("gld_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("gld_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "gld_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "gld_pullback_1d_eval",
            "strategy": "gld_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("gld_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "gld_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "gld_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("gld_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("gld_pullback_1d", sig)


def iaum_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """IAUM daily HTF-pullback (bidirectional) (cheap-share GLD proxy).

    iShares Gold Trust Micro ETF (IAUM) pullback leg — a cheap-share (~$41)
    proxy for GLD, the gold sibling of gld_pullback_1d. Runs on the
    ``alpaca_paper`` account (PAPER money; bracket orders carry broker-side
    SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit
    (trades both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("iaum_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "IAUM"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("iaum_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("iaum_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iaum_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("iaum_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("iaum_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("iaum_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iaum_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"iaum_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "iaum_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("iaum_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "iaum_pullback_1d_eval",
                "strategy": "iaum_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("iaum_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("iaum_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "iaum_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "iaum_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "iaum_pullback_1d_eval",
            "strategy": "iaum_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("iaum_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "iaum_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "iaum_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("iaum_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("iaum_pullback_1d", sig)


def tlt_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """TLT daily HTF-pullback (bidirectional) (ETF-breadth daily sweep 2026-06-20).

    20+ year Treasury bond ETF pullback leg — the long-duration bond sibling
    of gld_pullback_1d. ETF-breadth daily sweep (2026-06-20): paper_ready +
    fee-robust (pooled book Sharpe 3.88, all holdouts positive). Runs on the
    ``alpaca_paper`` account (PAPER money; bracket orders carry broker-side
    SL/TP). Reuses the ``src.units.strategies.htf_pullback_trend_2h.order_package``
    unit (trades both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("tlt_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "TLT"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("tlt_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("tlt_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("tlt_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("tlt_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("tlt_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"tlt_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "tlt_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("tlt_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "tlt_pullback_1d_eval",
                "strategy": "tlt_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("tlt_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("tlt_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "tlt_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "tlt_pullback_1d_eval",
            "strategy": "tlt_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("tlt_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "tlt_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "tlt_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("tlt_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("tlt_pullback_1d", sig)


def slv_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """SLV daily HTF-pullback (bidirectional) (Tier-3 wiring 2026-06-28).

    SLV (iShares Silver Trust) daily pullback — the silver sibling of
    gld_pullback_1d (a gold-correlated but lower-price diversifier). Same
    htf_pullback_trend_2h unit and parameters as gld/tlt; trades both
    directions (no long-only gate). Routed to alpaca_paper + alpaca_live
    (Tier-3 approved 2026-06-27; builder wired 2026-06-28, SRQ-20260627-SLV).
    Whole-share bracket orders carry broker-side SL/TP.

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` -> side=none, reason
    ``us_market_closed``) so closed-market candles never produce entries.
    Fail-permissive on gate errors. Honours the YAML ``enabled`` flag as the
    single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("slv_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SLV"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("slv_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("slv_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("slv_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("slv_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("slv_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"slv_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "slv_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("slv_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "slv_pullback_1d_eval",
                "strategy": "slv_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("slv_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("slv_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "slv_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "slv_pullback_1d_eval",
            "strategy": "slv_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("slv_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "slv_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "slv_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("slv_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("slv_pullback_1d", sig)


def gdx_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """GDX daily HTF-pullback (bidirectional) (Tier-3 wiring 2026-06-28).

    GDX (VanEck Gold Miners ETF) daily pullback — the gold-miners sibling of
    gld_pullback_1d / slv_pullback_1d (~$43/share, fits the alpaca_live budget
    at 0.3% risk). Same htf_pullback_trend_2h unit and parameters as gld;
    trades both directions (no long-only gate). Routed to alpaca_paper +
    alpaca_live (Tier-3 approved 2026-06-27; builder wired 2026-06-28,
    SRQ-20260627-GDX). Whole-share bracket orders carry broker-side SL/TP.

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` -> side=none, reason
    ``us_market_closed``) so closed-market candles never produce entries.
    Fail-permissive on gate errors. Honours the YAML ``enabled`` flag as the
    single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("gdx_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "GDX"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("gdx_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("gdx_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gdx_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("gdx_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("gdx_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("gdx_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gdx_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"gdx_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "gdx_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("gdx_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "gdx_pullback_1d_eval",
                "strategy": "gdx_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("gdx_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("gdx_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gdx_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "gdx_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "gdx_pullback_1d_eval",
            "strategy": "gdx_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("gdx_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "gdx_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "gdx_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("gdx_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("gdx_pullback_1d", sig)


def ief_pullback_1d_signal_builder(settings: dict) -> Dict[str, Any]:
    """IEF daily HTF-pullback (bidirectional) (ETF-breadth daily sweep 2026-06-20).

    7-10 year Treasury bond ETF pullback leg — the intermediate-duration bond
    sibling of gld_pullback_1d / tlt_pullback_1d. ETF-breadth daily sweep
    (2026-06-20): paper_ready + fee-robust (pooled book Sharpe 3.88, all
    holdouts positive). Runs on the ``alpaca_paper`` account (PAPER money;
    bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit (trades
    both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("ief_pullback_1d", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "IEF"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("ief_pullback_1d: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("ief_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "ief_pullback_1d", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("ief_pullback_1d", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1d")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("ief_pullback_1d", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("ief_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "ief_pullback_1d", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"ief_pullback_1d: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "ief_pullback_1d"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("ief_pullback_1d: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "ief_pullback_1d_eval",
                "strategy": "ief_pullback_1d",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("ief_pullback_1d: dedicated audit emit failed")
        return _with_signal_package("ief_pullback_1d", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "ief_pullback_1d", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "ief_pullback_1d: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "ief_pullback_1d_eval",
            "strategy": "ief_pullback_1d",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("ief_pullback_1d: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "ief_pullback_1d",
        "meta": {
            **pkg_meta,
            "strategy_name": "ief_pullback_1d",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("ief_pullback_1d", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("ief_pullback_1d", sig)


def gld_pullback_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """GLD INTRADAY (1h) HTF-pullback (bidirectional) (intraday ETF sweep 2026-06-20).

    Intraday (1h) sibling of gld_pullback_1d — the same gold-ETF bidirectional
    HTF-pullback logic on the 1-hour timeframe. PROVENANCE: intraday 1h ETF
    sweep (2026-06-20, § 0e) — GLD pullback trail4 was live_ready (+78.9R,
    2x-fee +61.5R; see docs/research/expansion-backtesting-research-2026-06-20.md).
    Pilot for the intraday ETF-breadth sleeve. Runs on the ``alpaca_paper``
    account (PAPER money; bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit (trades
    both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("gld_pullback_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "GLD"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("gld_pullback_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("gld_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("gld_pullback_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("gld_pullback_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("gld_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"gld_pullback_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "gld_pullback_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("gld_pullback_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "gld_pullback_1h_eval",
                "strategy": "gld_pullback_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("gld_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("gld_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "gld_pullback_1h", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "gld_pullback_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "gld_pullback_1h_eval",
            "strategy": "gld_pullback_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("gld_pullback_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "gld_pullback_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "gld_pullback_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("gld_pullback_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("gld_pullback_1h", sig)


def slv_trend_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """SLV INTRADAY (1h) BIDIRECTIONAL Donchian trend-follower (intraday ETF sweep 2026-06-20).

    Silver-ETF intraday (1h) Donchian trend leg. Structurally a clone of
    spy_trend_long_1d (the ``trend_donchian`` unit) BUT trades BOTH directions
    — silver trends down as well as up, so there is NO long-only suppression
    here (buy for long, sell for short). PROVENANCE: intraday 1h ETF sweep
    (2026-06-20, § 0e) — SLV trend both_donch24 was live_ready (+85.5R, 2x-fee
    +77R; see docs/research/expansion-backtesting-research-2026-06-20.md). Pilot
    for the intraday ETF-breadth sleeve. Runs on the ``alpaca_paper`` account
    (PAPER money; bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.trend_donchian.order_package`` unit.

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("slv_trend_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SLV"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("slv_trend_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("slv_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_trend_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("slv_trend_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("slv_trend_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("slv_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_trend_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"slv_trend_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "slv_trend_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("slv_trend_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "slv_trend_1h_eval",
                "strategy": "slv_trend_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("slv_trend_1h: dedicated audit emit failed")
        return _with_signal_package("slv_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "slv_trend_1h", "reason": str(exc)},
        })

    # BIDIRECTIONAL: no long-only suppression — silver trends both ways, so
    # both the long and short sides are traded (the validated short side was
    # net-positive in the intraday 1h sweep).
    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "slv_trend_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "slv_trend_1h_eval",
            "strategy": "slv_trend_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("slv_trend_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "slv_trend_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "slv_trend_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("slv_trend_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("slv_trend_1h", sig)


def spy_pullback_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """SPY INTRADAY (1h) HTF-pullback (bidirectional) (intraday ETF sweep 2026-06-20).

    Intraday (1h) S&P-500-ETF bidirectional HTF-pullback leg — structurally the
    gld_pullback_1h sibling on SPY. PROVENANCE: intraday 1h ETF sweep
    (2026-06-20, § 0e) — SPY pullback frac618 was +42R (2x-fee +30.6R; see
    docs/research/expansion-backtesting-research-2026-06-20.md). Round 2b
    completing the intraday ETF-breadth sleeve. Runs on the ``alpaca_paper``
    account (PAPER money; bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit (trades
    both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("spy_pullback_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "SPY"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("spy_pullback_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("spy_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_pullback_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("spy_pullback_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("spy_pullback_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("spy_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_pullback_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"spy_pullback_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "spy_pullback_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("spy_pullback_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "spy_pullback_1h_eval",
                "strategy": "spy_pullback_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("spy_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("spy_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "spy_pullback_1h", "reason": str(exc)},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "spy_pullback_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "spy_pullback_1h_eval",
            "strategy": "spy_pullback_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("spy_pullback_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "spy_pullback_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "spy_pullback_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("spy_pullback_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("spy_pullback_1h", sig)


def qqq_pullback_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """QQQ INTRADAY (1h) HTF-pullback (bidirectional) (intraday ETF sweep 2026-06-20).

    Intraday (1h) Nasdaq-100-ETF bidirectional HTF-pullback leg — the
    gld_pullback_1h sibling on QQQ (same frac618 params as spy_pullback_1h).
    PROVENANCE: intraday 1h ETF sweep (2026-06-20, § 0e) — QQQ pullback frac618
    was +45.3R (2x-fee +36.7R; see
    docs/research/expansion-backtesting-research-2026-06-20.md). Round 2b
    completing the intraday ETF-breadth sleeve. Runs on the ``alpaca_paper``
    account (PAPER money; bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit (trades
    both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("qqq_pullback_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "QQQ"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("qqq_pullback_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("qqq_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_pullback_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("qqq_pullback_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("qqq_pullback_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("qqq_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_pullback_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"qqq_pullback_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "qqq_pullback_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("qqq_pullback_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "qqq_pullback_1h_eval",
                "strategy": "qqq_pullback_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qqq_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("qqq_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "qqq_pullback_1h", "reason": str(exc)},
        })

    # DIRECTIONAL gate (side_filter), the same _resolve_side_filter / _side_filter_suppresses pair the trend, _htf_pullback_variant_builder
    # and tlt_pullback_1h legs use. Added 2026-11-28 with the qqq_pullback_1h long-only declare (RQ-20261124-bd30-02 discovery,
    # RQ-20261125-0838-05 confirmation; docs/research/qqq-pullback-1h-long-only-tier3-packet-2026-11-28.md): this builder never read
    # side_filter, so the key would have been INERT (tests/test_side_filter_builder_coverage.py fails an inert key). No key (or `both`) is
    # byte-for-byte unchanged.
    _side_filter = _resolve_side_filter(cfg_yaml)
    if _side_filter_suppresses(pkg["direction"], _side_filter):
        _reason = _side_filter_reason(_side_filter)
        logger.info("qqq_pullback_1h: signal suppressed (side_filter=%s)", _side_filter)
        try:
            log_signal(_stamp_regime({
                "event": "qqq_pullback_1h_eval", "strategy": "qqq_pullback_1h", "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": _reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("qqq_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("qqq_pullback_1h", {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": "qqq_pullback_1h", "reason": _reason},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "qqq_pullback_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "qqq_pullback_1h_eval",
            "strategy": "qqq_pullback_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("qqq_pullback_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "qqq_pullback_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "qqq_pullback_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("qqq_pullback_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("qqq_pullback_1h", sig)


def tlt_pullback_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """TLT INTRADAY (1h) HTF-pullback (bidirectional) (intraday ETF sweep 2026-06-20).

    Intraday (1h) long-duration Treasury-bond-ETF bidirectional HTF-pullback leg
    — the gld_pullback_1h sibling on TLT (frac 0.5, trail 4.0). PROVENANCE:
    intraday 1h ETF sweep (2026-06-20, § 0e) — TLT pullback trail4 was +50.6R
    (2x-fee +34R; see
    docs/research/expansion-backtesting-research-2026-06-20.md). Round 2b
    completing the intraday ETF-breadth sleeve. Runs on the ``alpaca_paper``
    account (PAPER money; bracket orders carry broker-side SL/TP). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit (trades
    both directions — no long-only gate).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("tlt_pullback_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "TLT"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("tlt_pullback_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("tlt_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("tlt_pullback_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("tlt_pullback_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("tlt_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"tlt_pullback_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "tlt_pullback_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("tlt_pullback_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "tlt_pullback_1h_eval",
                "strategy": "tlt_pullback_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("tlt_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("tlt_pullback_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1h", "reason": str(exc)},
        })

    # DIRECTIONAL gate (side_filter), the same _resolve_side_filter / _side_filter_suppresses pair the trend and
    # _htf_pullback_variant_builder legs use. Added 2026-11-14 with the tlt_pullback_1h real-money promotion
    # (operator popup "Promote long-only 3.5R (Recommended)"; RQ-20261114-db1a-10 arm L35): this builder never read
    # side_filter, so the long-only config would have been INERT and live would still have traded shorts. No key
    # (or `both`) is byte-for-byte unchanged.
    _side_filter = _resolve_side_filter(cfg_yaml)
    if _side_filter_suppresses(pkg["direction"], _side_filter):
        _reason = _side_filter_reason(_side_filter)
        logger.info("tlt_pullback_1h: signal suppressed (side_filter=%s)", _side_filter)
        try:
            log_signal(_stamp_regime({
                "event": "tlt_pullback_1h_eval", "strategy": "tlt_pullback_1h", "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": _reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("tlt_pullback_1h: dedicated audit emit failed")
        return _with_signal_package("tlt_pullback_1h", {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": "tlt_pullback_1h", "reason": _reason},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "tlt_pullback_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "tlt_pullback_1h_eval",
            "strategy": "tlt_pullback_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("tlt_pullback_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "tlt_pullback_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "tlt_pullback_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("tlt_pullback_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("tlt_pullback_1h", sig)


def uso_trend_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """USO INTRADAY (1h) LONG-ONLY Donchian trend-follower (intraday ETF sweep 2026-06-20).

    Crude-oil-ETF intraday (1h) Donchian trend leg. Structurally a clone of
    spy_trend_long_1d / iwm_trend_long_1d (the ``trend_donchian`` unit) and
    LONG-ONLY — the short-suppression block is KEPT. PROVENANCE: intraday 1h ETF
    sweep (2026-06-20, § 0e) — USO trend donch24 LONG-ONLY was live_ready
    (+39.5R, 2x-fee +35.2R; the both-sides variant was REJECTED, so this cell is
    long-only; see docs/research/expansion-backtesting-research-2026-06-20.md).
    Round 2b completing the intraday ETF-breadth sleeve. Runs on the
    ``alpaca_paper`` account (PAPER money; bracket orders carry broker-side
    SL/TP). Reuses the ``src.units.strategies.trend_donchian.order_package``
    unit. LONG-ONLY (shorts suppressed).

    US-SESSION GATE: evaluation is skipped outside the US cash session
    (``market_hours.is_market_open("us_equity")`` → side=none, reason
    ``us_market_closed``) so closed-market candles never produce
    entries. Fail-permissive on gate errors. Honours the YAML
    ``enabled`` flag as the single source of truth.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.trend_donchian import order_package
    from src.runtime.market_hours import is_market_open

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get("uso_trend_1h", {}) or {}

    symbol = settings.get("SYMBOL", settings.get("symbol", "USO"))

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("uso_trend_1h: strategy disabled in config/strategies.yaml - returning side=none")
        return _with_signal_package("uso_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "uso_trend_1h", "reason": "disabled_in_yaml"},
        })

    try:
        us_open = is_market_open("us_equity")
    except Exception:  # noqa: BLE001 — gate is best-effort, never strands
        us_open = True
    if not us_open:
        # Gate decision: operator 2026-11-12 decisions page, Gates tab — GATE-MARKET-HOURS: MAKE REPORT-ONLY.
        # Record: comms/gates/gate_decisions_2026-11-12.json. Operator: "If the market is closed the trade
        # won't go through, it can exist as a check but not a gate." The signal is built anyway; the venue answers.
        _log_market_closed_report_only("uso_trend_1h", symbol, "us_market_closed")

    timeframe = str(cfg_yaml.get("timeframe") or "1h")

    exchange = _build_killzone_exchange(settings)
    candles_df, _session_skip = _fetch_session_frame("uso_trend_1h", symbol, timeframe, exchange)
    if _session_skip is not None:
        return _with_signal_package("uso_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "uso_trend_1h", "reason": _session_skip},
        })
    if candles_df is None:
        raise RuntimeError(
            f"uso_trend_1h: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Alpaca connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = "uso_trend_1h"

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        logger.info("uso_trend_1h: no actionable signal (%s)", exc)
        try:
            log_signal(_stamp_regime({
                "event": "uso_trend_1h_eval",
                "strategy": "uso_trend_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("uso_trend_1h: dedicated audit emit failed")
        return _with_signal_package("uso_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "uso_trend_1h", "reason": str(exc)},
        })

    # LONG-ONLY gate: the validated USO edge is the long side (mirrors
    # spy_trend_long_1d / iwm_trend_long_1d; the both-sides variant was REJECTED
    # in the intraday 1h sweep § 0e).
    if pkg["direction"] != "long":
        logger.info("uso_trend_1h: short signal suppressed (long-only strategy)")
        try:
            log_signal(_stamp_regime({
                "event": "uso_trend_1h_eval",
                "strategy": "uso_trend_1h",
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": "short_suppressed_long_only",
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("uso_trend_1h: dedicated audit emit failed")
        return _with_signal_package("uso_trend_1h", {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": "uso_trend_1h", "reason": "short_suppressed_long_only"},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "uso_trend_1h: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": "uso_trend_1h_eval",
            "strategy": "uso_trend_1h",
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("uso_trend_1h: dedicated audit emit failed")

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": "uso_trend_1h",
        "meta": {
            **pkg_meta,
            "strategy_name": "uso_trend_1h",
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds("uso_trend_1h", sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package("uso_trend_1h", sig)


def _htf_pullback_variant_builder(
    name: str, settings: dict, *, default_symbol: str = "",
) -> Dict[str, Any]:
    """Shared builder for the htf_pullback_trend_2h alt-cell variants.

    Symbol-generic refactor (2026-06-18) of the original
    ``eth_pullback_2h_signal_builder``: reads the named ``<name>`` config
    block, pins the traded symbol from that block's ``symbols:`` (a
    single-instrument crypto instance, like the trend_donchian variant
    builder), fetches that symbol's candles, runs the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit at the
    block's params, emits shadow predictions, and honours ``enabled`` as the
    single source of truth. Behaviour-preserving for ``eth_pullback_2h``
    (the symbol resolves the same way — its ``symbols: [ETHUSDT]`` block pins
    ETHUSDT, with the ``settings``/``default_symbol`` chain preserved as the
    fallback for an un-pinned call). Backs ``eth_pullback_2h`` plus the four
    WS-C ``paper_ready`` alt cells (SOL/XRP/ADA/AVAX 2h) on bybit_1 demo.
    """
    from src.units.strategies import load_strategy_config
    from src.units.strategies.htf_pullback_trend_2h import order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001 - never fail-open on a config error
        strategies_cfg = {}
    cfg_yaml = strategies_cfg.get(name, {}) or {}

    syms = cfg_yaml.get("symbols") or []
    symbol = (
        str(syms[0]) if syms
        else settings.get("SYMBOL", settings.get("symbol", default_symbol))
    )

    if not bool(cfg_yaml.get("enabled", False)):
        logger.info("%s: strategy disabled in config/strategies.yaml - returning side=none", name)
        return _with_signal_package(name, {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": name, "reason": "disabled_in_yaml"},
        })

    timeframe = str(cfg_yaml.get("timeframe") or "2h")

    # decision_bar: closed|forming (DECISION-BAR-CLOSED-1018; default forming =
    # byte-identical). Mirrors _trend_donchian_variant_builder: a closed leg
    # evaluates only while its latest closed bar is undecided and inside the
    # staleness bound (_closed_window_skip), fetches with the cache bypassed so
    # the closed bar is read from a frame fetched AFTER the close, trims the
    # forming row (_decision_frame) and records the decided bar in the on-disk
    # ledger once the decision COMPLETED (_record_closed_decision).
    _closed = str(cfg_yaml.get("decision_bar") or "forming").lower() == "closed"
    import time as _time
    _now = _time.time()
    if _closed:
        _skip = _closed_window_skip(timeframe, cfg_yaml, name=name, now=_now)
        if _skip is not None:
            return _with_signal_package(name, {
                "symbol": symbol, "side": "none",
                "meta": {"strategy_name": name, "reason": _skip},
            })

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200,
                               **({"bypass_cache": True} if _closed else {}))
    if candles_df is None:
        raise RuntimeError(
            f"{name}: no candle data returned for symbol={symbol} "
            f"timeframe={timeframe}. Check that the Bybit connection is "
            "configured and the symbol is valid."
        )

    _publish_liquidity_state(symbol, candles_df)

    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **cfg_yaml}
    cfg["strategy_label"] = name

    _fetched_df = candles_df
    candles_df, _skip = _decision_frame(candles_df, timeframe, cfg_yaml, name=name, now=_now,
                                        record=False)
    if _skip is not None:
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": _skip},
        })
    _catchup_age = (_closed_catchup_age(candles_df, timeframe, cfg_yaml, _now)
                    if _closed else None)

    try:
        pkg = order_package(cfg, candles_df=candles_df)
    except ValueError as exc:
        if _closed:   # a clean no-signal IS a completed decision
            _record_closed_decision(name, candles_df, timeframe, cfg_yaml, _now)
        logger.info("%s: no actionable signal (%s)", name, exc)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval",
                "strategy": name,
                "symbol": symbol,
                "timeframe": timeframe,
                "side": "none",
                "reason": str(exc),
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol,
            "side": "none",
            "meta": {"strategy_name": name, "reason": str(exc)},
        })

    # Entry cooldown (cooldown_bars; absent/0 = off, no journal read). Before the
    # closed-bar record: a cooling bar IS a completed decision, an unreadable one
    # is retried next tick (see _pullback_cooldown_skip).
    _cd_reason, _cd_record = _pullback_cooldown_skip(name, cfg_yaml, candles_df)
    if _cd_reason is not None:
        if _closed and _cd_record:
            _record_closed_decision(name, candles_df, timeframe, cfg_yaml, _now)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": _cd_reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": _cd_reason},
        })

    if _closed:   # the decision completed (any other exception above retries)
        _record_closed_decision(name, candles_df, timeframe, cfg_yaml, _now)

    # A caught-up closed-bar decision enters at TODAY's price, not the close the
    # strategy read: refuse it unless the live price (the forming bar the venue
    # just returned) is still inside the trade's brackets and near its entry
    # (decision_bar_ledger, bound 2). Unreadable price = refused (fail closed).
    if _catchup_age is not None:
        from src.runtime import decision_bar_ledger as _ledger
        try:
            _cur = float(_fetched_df["close"].iloc[-1])
        except Exception:  # noqa: BLE001
            _cur = None
        _ok, _why = _ledger.catchup_price_check(
            pkg["direction"], pkg["entry"], pkg["sl"], pkg.get("tp"), _cur,
            float(cfg_yaml.get("decision_bar_catchup_max_drift_stop_frac")
                  or _ledger.DEFAULT_MAX_DRIFT_STOP_FRAC))
        if not _ok:
            logger.warning(
                "%s: caught-up %s signal skipped as stale — %s (bar closed %.0fs ago)",
                name, pkg["direction"], _why, _catchup_age)
            return _with_signal_package(name, {
                "symbol": symbol, "side": "none",
                "meta": {"strategy_name": name,
                         "reason": f"closed_bar_catchup_stale_price: {_why}"},
            })
        logger.info("%s: caught-up %s signal accepted — %s", name, pkg["direction"], _why)

    # DIRECTIONAL gate (side_filter, Tier-3 per-variant). Default ``both`` — the
    # pullback family was two-sided until now, so omitting the key is byte-for-byte
    # unchanged. The 2yr walk-forward (crypto-finetune-proposals-2026-07-30) found
    # ``sol_pullback_2h``'s LONG side is the whole loss (long −12.39R / short
    # +6.96R), a single-symbol bearish-alt drag — so it takes ``side_filter:
    # short``. Honoured per-variant from strategies.yaml (``side_filter:
    # long|short|both``; legacy ``long_only: true`` → ``long``).
    _side_filter = _resolve_side_filter(cfg_yaml)
    if _side_filter_suppresses(pkg["direction"], _side_filter):
        _reason = _side_filter_reason(_side_filter)
        logger.info("%s: signal suppressed (side_filter=%s)", name, _side_filter)
        try:
            log_signal(_stamp_regime({
                "event": f"{name}_eval", "strategy": name, "symbol": symbol,
                "timeframe": timeframe, "side": "none", "reason": _reason,
            }, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _with_signal_package(name, {
            "symbol": symbol, "side": "none",
            "meta": {"strategy_name": name, "reason": _reason},
        })

    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(
        "%s: %s signal at %s (entry=%s sl=%s tp=%s confidence=%.3f)",
        name, side, symbol, pkg["entry"], pkg["sl"], pkg["tp"], pkg["confidence"],
    )
    pkg_meta = pkg.get("meta") or {}
    try:
        log_signal(_stamp_regime({
            "event": f"{name}_eval",
            "strategy": name,
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "entry": pkg["entry"],
            "stop_loss": pkg["sl"],
            "take_profit": pkg["tp"],
            "confidence": pkg["confidence"],
        }, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", name)

    sig = {
        "symbol": symbol,
        "side": side,
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "pattern": name,
        "meta": {
            **pkg_meta,
            "strategy_name": name,
            "confidence": pkg["confidence"],
            "direction": pkg["direction"],
        },
    }
    _emit_shadow_preds(name, sig, cfg_yaml, symbol, timeframe=timeframe, candles_df=candles_df)
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package(name, sig)


def eth_pullback_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """ETH/USDT 2h HTF-pullback (bidirectional) — M15 WS-C alt sleeve.

    The strongest cell of the WS-C alt generalization sweep
    (docs/research/m15-ws-c-alt-sweep-2026-06-11.md): net of 7.5 bps,
    train +35.4R / OOS +33.5R with the matrix's best OOS expectancy
    (+0.36R/trade, 93 trades). Reuses the
    ``src.units.strategies.htf_pullback_trend_2h.order_package`` unit at
    the SAME params as the live BTC leg (lookback 40/10, frac 0.5,
    stop 2.5x, trail 5.0x). Routed ONLY to bybit_1 (Bybit demo — paper
    money); per the paper-accounts-execute policy it ships
    ``execution: live`` there. Crypto trades 24/7 — no session gate.

    CORRELATION CAVEAT: ETH correlates ~0.7–0.9 with BTC; this leg buys
    frequency, not diversification — size assuming concurrent drawdown
    with the BTC roster. Honours the YAML ``enabled`` flag as the single
    source of truth. Delegates to the symbol-generic
    ``_htf_pullback_variant_builder`` (2026-06-18 refactor; behaviour-
    preserving — its ``symbols: [ETHUSDT]`` block pins the same symbol).
    """
    return _htf_pullback_variant_builder(
        "eth_pullback_2h", settings, default_symbol="ETHUSDT")


def eth_pullback_prop_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """SWAP-ROBUST prop variant of eth_pullback_2h for Breakout (DRAFT, Tier-3).

    Same ETHUSDT 2h pullback unit + live base params, but with swap-robust exits
    (``tp_r: 6.0`` / ``trail_mult: 3.5`` vs the live 50/5.0) so the days-to-weeks
    holds don't bleed to Breakout's flat 0.09%/day swap. Routed ONLY to
    ``breakout_1`` as ``execution: shadow`` (observe-only — logs order packages,
    never emits a prop ticket). Funded-EV gate: full-period 12-mo EV +$538
    @72.7% P(net>0), walk-forward 4/4 folds EV-positive — but realised post-swap
    is regime-dependent (negative in 2/4 folds), so this is a soak candidate, NOT
    a live-money promotion. (2026-11-12: there is no shadow step — a leg goes to
    real money when its committed backtest evidence clears the bar.) Eval: docs/research/eth-pullback-prop-swap-aware-2026-06-25.md.
    Delegates to the shared ``_htf_pullback_variant_builder`` (reads the
    ``eth_pullback_prop_2h`` config block, which pins the swap-robust exits).
    """
    return _htf_pullback_variant_builder(
        "eth_pullback_prop_2h", settings, default_symbol="ETHUSDT")


# ── pullback_2h alt cells — bybit_1 DEMO soak (paper_ready, WS-C-validated) ─────
# Four symbol-pinned htf_pullback_trend_2h instances on the 2h candle (SOL/XRP/
# ADA/AVAX), routed to bybit_1 (Bybit demo — paper money) for decision/ML soak.
# The M15 WS-C k-fold sweep classified the htf_pullback_2h cell `paper_ready`:
# net-of-fee positive overall + survives 2x fees, failing only the strict
# every-fold gate on the recent regime (SRQ-20260618-002). Demo-only,
# observe-for-soak — NOT live-money-ready (real-money bybit_2 stays a separate
# Tier-3 gate). Each mirrors eth_pullback_2h's params EXACTLY (lookback 40/10,
# frac 0.5, stop 2.5x, trail 5.0x, min_confidence 0.0) — only the symbol differs;
# all delegate to the shared _htf_pullback_variant_builder (2026-06-18, Tier-3).
def sol_pullback_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """SOLUSDT 2h HTF-pullback — bybit_1 demo soak (paper_ready)."""
    return _htf_pullback_variant_builder(
        "sol_pullback_2h", settings, default_symbol="SOLUSDT")


def xrp_pullback_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """XRPUSDT 2h HTF-pullback — bybit_1 demo soak (paper_ready)."""
    return _htf_pullback_variant_builder(
        "xrp_pullback_2h", settings, default_symbol="XRPUSDT")


def ada_pullback_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """ADAUSDT 2h HTF-pullback — bybit_1 demo soak (paper_ready)."""
    return _htf_pullback_variant_builder(
        "ada_pullback_2h", settings, default_symbol="ADAUSDT")


def ada_pullback_2h_hd_signal_builder(settings: dict) -> Dict[str, Any]:
    """ADAUSDT 2h HTF-pullback EXIT-HEAD TWIN — bybit_1 demo floor (Tier-3, 2026-11-29). Entries byte-identical to ada_pullback_2h;
    its config block adds exit_head_action: close + exit_head_model (the control leg only annotates)."""
    return _htf_pullback_variant_builder(
        "ada_pullback_2h_hd", settings, default_symbol="ADAUSDT")


def avax_pullback_2h_signal_builder(settings: dict) -> Dict[str, Any]:
    """AVAXUSDT 2h HTF-pullback — bybit_1 demo soak (paper_ready)."""
    return _htf_pullback_variant_builder(
        "avax_pullback_2h", settings, default_symbol="AVAXUSDT")


# ── Monitor-unit tags (aliased strategies) ─────────────────────────────────────
# Aliased strategies are a distinct config instance that REUSES a base unit via
# its signal builder (the WS-A metals + M15 equity/fx sleeves, ict_scalp_5m on
# the ict_scalp unit). The order-monitor imports a strategy's module by NAME to
# call monitor(); these strategies have no same-name module, so we tag each
# builder with the base unit module that owns its monitor() — co-located with
# the builders (the source of truth for which unit they reuse).
# pipeline.monitor_unit_for() reads this off the builder registry; plain
# strategies carry no tag and resolve to their own module. The drift guard
# tests/test_strategy_monitor_unit_resolution.py fails CI if a registered
# strategy ends up with no resolvable monitor().
for _builder, _monitor_unit in (
    (ict_scalp_signal_builder, "ict_scalp"),
    # M27 P0 Batch-1 alt variants (SOL/XRP/AVAX) — reuse the ict_scalp unit's
    # monitor() for break-even trail / SL-TP-cross exit management.
    (ict_scalp_sol_5m_signal_builder, "ict_scalp"),
    (ict_scalp_xrp_5m_signal_builder, "ict_scalp"),
    (ict_scalp_avax_5m_signal_builder, "ict_scalp"),
    # M27 P1 15m legs (XRP/ETH/SOL) — bybit_1 paper soak (2026-07-22); reuse the
    # ict_scalp unit's monitor() for break-even trail / SL-TP-cross exits.
    (ict_scalp_xrp_15m_signal_builder, "ict_scalp"),
    (ict_scalp_eth_15m_signal_builder, "ict_scalp"),
    (ict_scalp_sol_15m_signal_builder, "ict_scalp"),
    # M27 gold re-target (2026-07-28) — MGC 15m ict_scalp on ib_paper; reuse the
    # ict_scalp unit's monitor() for break-even trail / SL-TP-cross exits.
    (ict_scalp_mgc_15m_signal_builder, "ict_scalp"),
    (trend_donchian_1h_signal_builder, "trend_donchian"),
    (trend_donchian_sol_signal_builder, "trend_donchian"),
    (trend_donchian_eth_signal_builder, "trend_donchian"),
    # SWAP-ROBUST prop exit variants — breakout_1 shadow soak (Unit C, DRAFT Tier-3, 2026-06-29).
    (trend_donchian_sol_prop_signal_builder, "trend_donchian"),
    (trend_donchian_eth_prop_signal_builder, "trend_donchian"),
    # trend_4h alt cells — bybit_1 demo soak (paper_ready, 2026-06-18).
    (trend_donchian_eth_4h_signal_builder, "trend_donchian"),
    (trend_donchian_eth_4h_hd_signal_builder, "trend_donchian"),
    (trend_donchian_sol_4h_signal_builder, "trend_donchian"),
    (trend_donchian_xrp_4h_signal_builder, "trend_donchian"),
    (trend_donchian_xrp_adx25_signal_builder, "trend_donchian"),
    (trend_donchian_ada_4h_signal_builder, "trend_donchian"),
    (trend_donchian_avax_4h_signal_builder, "trend_donchian"),
    (mes_trend_long_1d_signal_builder, "trend_donchian"),
    (mgc_trend_1h_signal_builder, "trend_donchian"),
    (xauusd_trend_1h_signal_builder, "trend_donchian"),
    (spy_trend_long_1d_signal_builder, "trend_donchian"),
    (qqq_trend_long_1d_signal_builder, "trend_donchian"),
    # tqqq_trend_long_1d / qld_trend_long_1d — leveraged Nasdaq-100 ETF trend
    # cells (2026-06-30), TQQQ (3x) + QLD (2x) siblings of qqq (reuse the
    # trend_donchian unit).
    (tqqq_trend_long_1d_signal_builder, "trend_donchian"),
    (qld_trend_long_1d_signal_builder, "trend_donchian"),
    # iwm_trend_long_1d — ETF-breadth daily sweep (2026-06-20), small-cap
    # trend sibling of spy/qqq (reuses the trend_donchian unit).
    (iwm_trend_long_1d_signal_builder, "trend_donchian"),
    # splg_trend_long_1d / scha_trend_long_1d — sub-$100 proxy trend cells
    # (2026-07-07): SPYM (S&P 500 proxy for spy) + SCHA (small-cap proxy for
    # iwm), both reuse the trend_donchian unit.
    (splg_trend_long_1d_signal_builder, "trend_donchian"),
    (scha_trend_long_1d_signal_builder, "trend_donchian"),
    (mgc_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    (mhg_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    (gld_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    # tlt_pullback_1d / ief_pullback_1d — ETF-breadth daily sweep (2026-06-20),
    # bond-pullback siblings of gld (reuse the htf_pullback_trend_2h unit).
    (tlt_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    (ief_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    # slv_pullback_1d / gdx_pullback_1d — gold/silver-complex pullback siblings of
    # gld (reuse the htf_pullback_trend_2h unit); wired 2026-06-28 (Tier-3) after
    # the audit found them enabled+live in YAML but missing a builder.
    (slv_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    (gdx_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    # iaum_pullback_1d — sub-$100 gold proxy for gld (2026-07-07); reuses the
    # htf_pullback_trend_2h unit.
    (iaum_pullback_1d_signal_builder, "htf_pullback_trend_2h"),
    # gld_pullback_1h / slv_trend_1h — intraday 1h ETF pilot (2026-06-20 § 0e):
    # GLD 1h bidirectional pullback (htf_pullback_trend_2h unit) + SLV 1h
    # bidirectional Donchian trend (trend_donchian unit, both-sides).
    (gld_pullback_1h_signal_builder, "htf_pullback_trend_2h"),
    (slv_trend_1h_signal_builder, "trend_donchian"),
    # intraday ETF rollout 2b (2026-06-20 § 0e) — completes the intraday ETF
    # sleeve: SPY/QQQ/TLT 1h bidirectional pullback (htf_pullback_trend_2h unit)
    # + USO 1h LONG-ONLY Donchian trend (trend_donchian unit).
    (spy_pullback_1h_signal_builder, "htf_pullback_trend_2h"),
    (qqq_pullback_1h_signal_builder, "htf_pullback_trend_2h"),
    (tlt_pullback_1h_signal_builder, "htf_pullback_trend_2h"),
    (uso_trend_1h_signal_builder, "trend_donchian"),
    (eth_pullback_2h_signal_builder, "htf_pullback_trend_2h"),
    # swap-robust prop variant — breakout_1 shadow soak (DRAFT, Tier-3, 2026-06-25).
    (eth_pullback_prop_2h_signal_builder, "htf_pullback_trend_2h"),
    # pullback_2h alt cells — bybit_1 demo soak (paper_ready, 2026-06-18).
    (sol_pullback_2h_signal_builder, "htf_pullback_trend_2h"),
    (xrp_pullback_2h_signal_builder, "htf_pullback_trend_2h"),
    (ada_pullback_2h_signal_builder, "htf_pullback_trend_2h"),
    (ada_pullback_2h_hd_signal_builder, "htf_pullback_trend_2h"),
    (avax_pullback_2h_signal_builder, "htf_pullback_trend_2h"),
):
    _builder.monitor_unit = _monitor_unit


#: (tick token, what) -> value: the claude_desk builder's per-tick reads (Manager 26a 2026-11-27
#: 13:35Z, cache-only). The builder runs once per tick SYMBOL (779 calls / 19 ticks, ~61 ms each,
#: measured after the 12:58Z restart), and each call re-read the strategies config and the queue
#: file. Only those two are memoised. The journal read that yields the CONSUMED decision ids is NOT:
#: a package minted for a symbol earlier in the tick must be visible to that symbol's next call on
#: another account, or a second package could be minted.
_DESK_TICK_MEMO: dict[tuple, Any] = {}


def _desk_tick_read(what: Any, read):
    """``read()`` once per tick per ``what``; fresh on every call outside a tick. ``what`` names the
    source (the queue PATH, the config loader's identity), so a different source is never served."""
    try:
        from src.runtime.tick_cost import current_tick_token
        token = current_tick_token()
    except Exception:  # noqa: BLE001  # allow-silent: no token means read fresh (today's behaviour)
        token = None
    if token is None:
        return read()
    key = (token, what)
    if key in _DESK_TICK_MEMO:
        return _DESK_TICK_MEMO[key]
    value = read()
    # Keep only this tick's entries: a stale token can never be read again.
    for k in [k for k in _DESK_TICK_MEMO if k[0] != token]:
        _DESK_TICK_MEMO.pop(k, None)
    _DESK_TICK_MEMO[key] = value
    return value


#: (journal path, Database class) -> one Database for the claude_desk builder's consumed-ids read (DESK-JOURNAL-DB-ONCE,
#: 2026-11-27). ``Database()`` runs ``create_tables()`` -- ~58 CREATE ... IF NOT EXISTS statements and a commit -- on every
#: construction, and the builder constructed one on every call (~42 calls/tick). MEASURED after the 18:18Z restart
#: (tick_cost 19:23Z, 41 ticks): claude_desk 1,722 calls, mean 118.7 ms, max 3,090.6 ms (= the connection's 3 s
#: busy_timeout, i.e. a schema read waited on another writer), 4.98 s/tick, the largest builder. Only the CONSTRUCTION is
#: shared: ``get_order_packages_by_strategy`` opens a fresh connection and re-reads on every call, so a package minted for
#: a symbol earlier in the tick is still seen by that symbol's next call (the reason that read is not memoised).
_DESK_JOURNAL_DB: dict[tuple, Any] = {}


def _desk_journal_db():
    """The Database the claude_desk builder reads consumed decision ids from: built once per (path, class)."""
    from src.units.db.database import Database
    from src.utils.paths import trade_journal_db_path
    key = (str(trade_journal_db_path()), id(Database))
    db = _DESK_JOURNAL_DB.get(key)
    if db is None:
        db = Database(db_path=key[0])
        _DESK_JOURNAL_DB[key] = db
    return db


def claude_desk_signal_builder(settings: dict) -> Dict[str, Any]:
    """The Claude trading desk's DEMO-FLOOR leg: the paper book of the accepted-proposal queue. See _claude_desk_build."""
    return _claude_desk_build(settings, "claude_desk", "paper")


def claude_desk_macro_signal_builder(settings: dict) -> Dict[str, Any]:
    """MACRO-REAL-MONEY-ROUTE (operator 2026-11-29, popup ~15:54Z, verbatim "Grant it, per-trade approval (Recommended)"):
    the desk's REAL-MONEY alias leg. The same queue and unit as ``claude_desk``, but it trades ONLY rows of the
    ``real_money`` book, which ``scripts/ops/desk_intake.py`` writes for a macro-brief trade the operator approved, or --
    while mandate MD-MACRO-BRIEF-ENTRY is granted (operator 2026-12-03, row MACRO-DESK-AUTO-RELEASE: "those don't need my
    approval anymore before being sent to the broker") -- releases automatically. Rostered on the real-money accounts + their mirrors;
    ``claude_desk`` stays on the demo floor (strategy-status-guard: one leg, one book)."""
    return _claude_desk_build(settings, "claude_desk_macro", "real_money")


# The alias's unit (the max-hold close lives in units/strategies/claude_desk). Table form so check_tp_doctrine's alias probe
# (and pipeline.monitor_unit_for) resolve it like every other aliased leg.
for _b, _mu in ((claude_desk_macro_signal_builder, "claude_desk"),):
    _b.monitor_unit = _mu


def _claude_desk_build(settings: dict, name: str, book: str) -> Dict[str, Any]:
    """The Claude trading desk's leg (DESK-17, design § 3.7) — accepted proposals, not candles.

    Reads ``runtime_logs/desk/accepted_proposals.jsonl`` (written by ``scripts/ops/desk_intake.py``
    only once ``MD-TRADE-DESK.functions.entry_generation.blocked_until`` clears) and emits at most
    ONE actionable signal for this tick's symbol: the oldest unconsumed, unexpired proposal, with the
    proposal's own entry / stop / TP and its ``decision_id`` in ``meta`` (journaled on the order
    package). A proposal is consumed once a ``claude_desk`` order package carries its decision_id;
    that is read from the journal, and an unreadable journal emits nothing this tick (fail closed —
    a second package for one decision is the failure to avoid). Refused / expired proposals are
    recorded once in ``runtime_logs/desk/desk_leg.jsonl``. Honours ``enabled``.
    """
    from datetime import datetime, timezone

    from src.units.strategies import claude_desk as cd
    from src.units.strategies import load_strategy_config

    symbol = cd.norm_symbol(settings.get("SYMBOL", settings.get("symbol", "")))

    def _none(reason: str) -> Dict[str, Any]:
        return _with_signal_package(name, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": name, "reason": reason}})

    try:
        cfg = (_desk_tick_read(("config", id(load_strategy_config)), load_strategy_config) or {}).get(name) or {}
    except Exception as exc:  # noqa: BLE001
        return _none(f"config_unreadable: {exc}")
    if not bool(cfg.get("enabled", False)):
        return _none("disabled")
    rows = [r for r in (_desk_tick_read(("queue", str(cd.queue_path())), cd.read_queue) or [])
            if isinstance(r, dict) and cd.queue_book(r) == book]
    if name == cd.NAME and any(cd.is_macro_paper_row(r) for r in rows):
        # DESK-SCAN-REAL-MONEY: a macro brief's automatic paper row trades on this leg only while every account
        # rostering it is demo/paper (macro real money is per-trade operator approval, via claude_desk_macro).
        # Fail closed: an unreadable accounts file skips them too. Skipped rows are recorded once, never placed.
        try:
            from src.config.accounts_loader import _resolve_path, load_accounts_dict
            _acc = _desk_tick_read(("accounts", str(_resolve_path(None))), lambda: load_accounts_dict(None))
        except Exception:  # noqa: BLE001  # allow-silent: unreadable => off the floor (fail closed), named below
            _acc = None
        _off = cd.off_floor_accounts(_acc) if _acc else None   # load_accounts_dict returns {} on a read failure
        if _off is None or _off:
            from datetime import datetime as _dt, timezone as _tz
            _skip = [r for r in rows if cd.is_macro_paper_row(r)]
            cd.record([(r, f"{cd.R_MACRO_PAPER_OFF_FLOOR}:{','.join(_off) if _off else 'accounts_unreadable'}")
                       for r in _skip], now=_dt.now(_tz.utc))
            rows = [r for r in rows if not cd.is_macro_paper_row(r)]
    if not rows:
        return _none("no_accepted_proposals")
    try:
        pkgs = _desk_journal_db().get_order_packages_by_strategy(name)
    except Exception as exc:  # noqa: BLE001 -- fail closed: never mint a second package
        return _none(f"journal_unreadable: {type(exc).__name__}")
    now = datetime.now(timezone.utc)
    pkg, terminal = cd.select(rows, symbol=symbol, consumed=cd.consumed_decision_ids(pkgs),
                              now=now, cfg=cfg)
    cd.record(terminal, now=now)
    if pkg is None:
        return _none("no_open_proposal_for_symbol")
    # DESK-PAPER-ACCOUNTS: a desk entry is a MARKET order, so a proposal on an ETF (alpaca_paper) or a CME micro
    # (ib_paper) waits while its market is closed -- no package, NOT consumed and NOT terminal: it is re-tried every
    # tick and becomes expired_unfilled at its good_till_bars like any other unfilled proposal. Crypto is 24/7.
    # The max-hold exit is a market close too, so the market must still be open when it comes due.
    from datetime import timedelta

    from src.runtime.market_hours import asset_class_for_symbol, is_market_open
    _cls = asset_class_for_symbol(pkg["symbol"])
    if not is_market_open(_cls, now):
        return _none(f"market_closed:{_cls}")
    _mh = (pkg.get("meta") or {}).get("max_hold_min")
    if isinstance(_mh, int) and not isinstance(_mh, bool) and _mh > 0 \
            and not is_market_open(_cls, now + timedelta(minutes=_mh)):
        return _none(f"market_closes_before_max_hold:{_cls}:{_mh}m")
    if (pkg.get("meta") or {}).get("entry_type") == "limit":
        # DESK-MACRO v2 (b1): a leg-held limit waits -- NOT consumed, NOT terminal -- until this tick's price reaches it
        # inside the bracket; good_till_bars ends it as expired_unfilled (cd.select). The price is the tick's last close.
        try:
            from src.runtime.market_data import fetch_candles
            _df = fetch_candles(pkg["symbol"], "5m", settings=settings, limit=2)
            _px = float(_df["close"].iloc[-1]) if _df is not None and len(_df) else None
        except Exception:  # noqa: BLE001  # allow-silent: an unreadable price waits (named), never enters
            _px = None
        _waiting_pkg = pkg
        pkg, _why = cd.limit_touch(pkg, _px, now)
        try:
            cd.note_limit_wait(_waiting_pkg, _px, _why, now, touched=pkg is not None)   # MACRO-LIMIT-WAIT-VISIBILITY
        except Exception:  # noqa: BLE001  # allow-silent: status only; the order path never depends on it (note_limit_wait also never raises)
            pass
        if pkg is None:
            return _none(_why)
    meta = dict(pkg["meta"], strategy_name=name)
    return _with_signal_package(name, {
        "symbol": pkg["symbol"],
        "side": "buy" if pkg["direction"] == "long" else "sell",
        "price": pkg["entry"],
        "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"],
        "take_profit": pkg["tp"],
        "confidence": pkg["confidence"],
        "meta": meta,
    })


def e4_oi_shock_1h_signal_builder(settings: dict) -> Dict[str, Any]:
    """E4 open-interest-shock continuation (row E4-DEMO-LEG; the frozen RQ-20261030-e18g-02 rule).

    Every tick: refresh this symbol's live open-interest store (``src.runtime.oi_feed``, rate-limited,
    point-in-time ``known_at``). Once per CLOSED 1h bar per symbol (the decision-bar ledger keyed
    ``e4_oi_shock_1h:<SYMBOL>``): if an E4 event's cutoff is that bar's close, emit a market package
    on the side of the bar's return with the frozen 1.5 / 3.0 ATR14 bracket
    (``src.units.strategies.e4_oi_shock_1h``). The OI row that closes the hour may land a little after
    the boundary, so the decision waits up to ``oi_feed.DECISION_WAIT_S`` for it (not recorded meanwhile);
    a row seen later than that rolls to the next cutoff, as point-in-time requires. An unreadable
    feed decides nothing and retries. Each decided bar is one line in
    ``runtime_logs/oi_feed/e4_decisions.jsonl``. Honours ``enabled``.
    """
    import json as _json
    import time as _time
    from pathlib import Path as _Path

    from src.runtime import oi_feed
    from src.runtime.market_data import fetch_candles
    from src.units.strategies import e4_oi_shock_1h as e4
    from src.units.strategies import load_strategy_config

    name = e4.NAME
    symbol = str(settings.get("SYMBOL", settings.get("symbol", "")) or "").upper()

    def _none(reason: str, **extra: Any) -> Dict[str, Any]:
        return _with_signal_package(name, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": name, "reason": reason, **extra}})

    try:
        vcfg = (load_strategy_config() or {}).get(name) or {}
    except Exception as exc:  # noqa: BLE001
        return _none(f"config_unreadable: {exc}")
    if not bool(vcfg.get("enabled", False)):
        return _none("disabled_in_yaml")
    if symbol not in {str(s).upper() for s in (vcfg.get("symbols") or [])}:
        return _none("symbol_not_in_scope")

    now = _time.time()
    feed = oi_feed.refresh(symbol, now=now)
    timeframe = "1h"
    key = f"{name}:{symbol}"
    skip = _closed_window_skip(timeframe, vcfg, name=key, now=now)
    if skip is not None:
        return _none(skip)
    rows = feed.get("rows") or []
    if not rows:
        return _none("oi_could_not_look", oi_error=feed.get("last_error"))
    boundary = (now // 3600) * 3600
    if max(float(r[0]) for r in rows) + oi_feed.BAR_S < boundary and now - boundary < oi_feed.DECISION_WAIT_S:
        return _none("oi_row_for_cutoff_pending")

    exchange = _build_killzone_exchange(settings)
    candles_df = fetch_candles(symbol, timeframe, exchange_client=exchange, limit=200, bypass_cache=True)
    if candles_df is None:
        raise RuntimeError(f"{name}: no candle data for symbol={symbol} timeframe={timeframe}.")
    _fetched_df = candles_df
    candles_df, skip = _decision_frame(candles_df, timeframe, vcfg, name=key, now=now, record=False)
    if skip is not None:
        return _none(skip)
    catchup_age = _closed_catchup_age(candles_df, timeframe, vcfg, now)
    # Only rows known at the decision cutoff take part (oi_feed.known_at: a row seen too late rolls on).
    usable = [r for r in rows if oi_feed.known_at(r) <= boundary]
    cfg: Dict[str, Any] = {"symbol": symbol, **vcfg}

    def _log(outcome: Dict[str, Any]) -> None:
        try:
            p = oi_feed.store_dir() / "e4_decisions.jsonl"
            _Path(p).parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(_json.dumps({"at": round(now, 1), "symbol": symbol, "cutoff": int(boundary),
                                      "oi_rows": len(usable), "oi_read_state": feed.get("read_state"),
                                      "oi_newest_age_s": feed.get("newest_age_s"), **outcome}) + "\n")
        except Exception:  # noqa: BLE001
            logger.exception("%s: decision log write failed", name)

    try:
        pkg = e4.order_package(cfg, candles_df=candles_df, oi_rows=usable)
    except ValueError as exc:
        _record_closed_decision(key, candles_df, timeframe, vcfg, now)
        _log({"decision": "none", "reason": str(exc)})
        try:
            log_signal(_stamp_regime({"event": f"{name}_eval", "strategy": name, "symbol": symbol,
                                      "timeframe": timeframe, "side": "none", "reason": str(exc)}, candles_df))
        except Exception:  # noqa: BLE001
            logger.exception("%s: dedicated audit emit failed", name)
        return _none(str(exc))
    _record_closed_decision(key, candles_df, timeframe, vcfg, now)

    if catchup_age is not None:
        from src.runtime import decision_bar_ledger as _ledger
        try:
            _cur = float(_fetched_df["close"].iloc[-1])
        except Exception:  # noqa: BLE001
            _cur = None
        _ok, _why = _ledger.catchup_price_check(
            pkg["direction"], pkg["entry"], pkg["sl"], pkg.get("tp"), _cur,
            float(vcfg.get("decision_bar_catchup_max_drift_stop_frac") or _ledger.DEFAULT_MAX_DRIFT_STOP_FRAC))
        if not _ok:
            _log({"decision": "skipped", "reason": f"closed_bar_catchup_stale_price: {_why}"})
            return _none(f"closed_bar_catchup_stale_price: {_why}")

    side = "buy" if pkg["direction"] == "long" else "sell"
    meta = pkg.get("meta") or {}
    _log({"decision": side, "z": meta.get("oi_event_z"), "oi_event_ts": meta.get("oi_event_ts"),
          "entry": pkg["entry"], "sl": pkg["sl"], "tp": pkg["tp"]})
    logger.info("%s: %s signal at %s (cutoff %s, OI z %s; entry=%s sl=%s tp=%s)", name, side, symbol,
                meta.get("decision_cutoff"), meta.get("oi_event_z"), pkg["entry"], pkg["sl"], pkg["tp"])
    try:
        log_signal(_stamp_regime({"event": f"{name}_eval", "strategy": name, "symbol": symbol,
                                  "timeframe": timeframe, "side": side, "entry": pkg["entry"],
                                  "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
                                  "confidence": pkg["confidence"]}, candles_df))
    except Exception:  # noqa: BLE001
        logger.exception("%s: dedicated audit emit failed", name)
    sig = {
        "symbol": symbol, "side": side, "price": pkg["entry"], "entry_price": pkg["entry"],
        "stop_loss": pkg["sl"], "take_profit": pkg["tp"], "pattern": name,
        "meta": {**meta, "strategy_name": name, "confidence": pkg["confidence"],
                 "direction": pkg["direction"], "timeframe": timeframe},
    }
    _stamp_regime_on_meta(sig.setdefault("meta", {}), candles_df, symbol=symbol, timeframe=timeframe)
    _stamp_trend_align_on_signal(sig, candles_df, symbol=symbol, timeframe=timeframe, exchange=exchange)  # TREND-ALIGN-LABEL-ALL, label only
    return _with_signal_package(name, sig)


# ── ml_entry — the pooled ML ENTRY decision model (row ML-ENTRY-LIVE-ADAPTER, Tier 3) ──────────────────────
_ML_ENTRY_REF_CACHE: Dict[str, Any] = {}
#: Frames already fetched this decision bar, per (reference venue, bar, symbol, limit), shared ACROSS slots. Measured
#: 2026-11-06 08:01:41/46Z: two slots (ml_entry's profile universe and ml_entry_v2's xs_reference) each fetched the
#: same 52 symbols -- ~52 duplicate venue calls inside the bar-close burst. Cleared with the slots on a new bar.
_ML_ENTRY_REF_FRAMES: Dict[tuple, Any] = {}


class _RefFrames(dict):
    """The reference frames (a plain dict to every reader) plus ``retry_pending``: symbols still owed a fetch this
    bar. A short set with ``retry_pending > 0`` is TRANSIENT (a 10006 cooldown cut the loop), not a refusal."""
    retry_pending = 0


def _ml_entry_candle_symbol(symbol: str, exchange: Any = None, venue: str = "bybit") -> str:
    """The symbol to ASK the venue for when fetching ml_entry's candles.

    BybitConnector builds ccxt with ``defaultType: spot``, so the bare id ``BTCUSDT`` resolves to the SPOT market
    wherever one exists (and to the linear perp only where it does not): a spot/perp MIX the model was never trained or
    scored on (volume features, basis, a different reference set). The model is defined on the LINEAR PERPS
    (``ml_decision_shadow`` and the Stage-0 corpus read category=linear), so a Bybit fetch asks for ccxt's unified
    perp symbol ``BASE/USDT:USDT``. Non-Bybit venues and already-unified symbols pass through unchanged
    (PI-20261103-MLV2-0001, lane ML-V1-PARITY)."""
    s = str(symbol or "")
    if str(venue or "bybit").lower() != "bybit" or "/" in s or not s.endswith("USDT") or len(s) <= 4:
        return s
    if exchange is not None and "bybit" not in type(exchange).__name__.lower():
        return s
    return f"{s[:-4]}/USDT:USDT"


def _ml_entry_frame(df: Any) -> Any:
    """Normalise a fetched candle frame to ``ts`` (UTC bar OPEN time) + OHLCV, the shape the features read."""
    import pandas as pd
    out = df.copy()
    col = out["timestamp"] if "timestamp" in out.columns else out.index.to_series()
    if pd.api.types.is_numeric_dtype(col):
        ts = pd.to_datetime(col.astype("int64"), unit="ms" if float(col.iloc[-1]) > 1e11 else "s", utc=True)
    else:
        ts = pd.to_datetime(col, utc=True)
    out["ts"] = ts.to_numpy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    return out[["ts", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


def _ml_entry_reference_frames(symbols: list, bar_open_iso: str, exchange: Any, limit: int = 200,
                               venue: str = "bybit", reference_venue: str = "bybit") -> Dict[str, Any]:
    """Closed 1h frames of the cross-sectional reference perps, fetched ONCE per (venue, decision bar).

    The model's cross-sectional / BTC features are defined against its 60 Bybit-listed USDT perps, so the frames
    come from BYBIT PUBLIC market data whatever the trading account's venue (row ALPACA-LIVE-ACTIVITY-ML, operator
    2026-11-01 "Paper now, v2 for live (Rec.)": ml_entry on alpaca_paper; an Alpaca client lists no perps and
    every decision read n_reference=0). On a Bybit account the account's own client is reused. Frames are NOT
    filtered on timestamp equality here: ``ml_decision_features.decision_row`` aligns them AS-OF the decision bar's
    close. A symbol that fails to fetch is skipped and counted by the caller (``n_reference``); the strategy
    refuses below its ``min_reference_symbols``.

    ``reference_venue`` (row ML-ENTRY-ALL-ACCOUNTS; ``account_profiles.<acct>.reference.venue``): the reference
    source is a per-account declaration INDEPENDENT of the trading venue; default ``bybit`` (the pre-2026-11-04 rule).
    The account's own client is reused only when it IS the reference venue. The cache holds one slot per
    (reference venue, trading venue, universe, decision bar), so a tick that walks bybit and alpaca symbols in turn
    fetches each set once instead of refetching on every switch."""
    from src.runtime.closed_bars import drop_forming_bar
    from src.runtime.market_data import fetch_candles
    ref_venue = str(reference_venue or "bybit").lower()
    key = (ref_venue, str(venue or "bybit").lower(), bar_open_iso, tuple(str(x) for x in symbols))
    # A SHORT SET IS NOT CACHED AS FINAL (manager 2026-11-05b, PI-20261106-5A1BGFHC-0003). Measured 2026-11-06
    # 04:00:07Z: one Bybit retCode 10006 after ~6 reference fetches started the shared 15 s cooldown, the rest of
    # this loop got None, and the 6-frame set was cached for the whole decision bar -- so the 04:02Z retry read
    # the same short set and ml_entry refused ALL FIVE symbols (reference_symbols:5<40 / 6<40) on the one
    # real-money leg; the next decision bar is 4 h later. Now the slot keeps what it has and remembers what is
    # missing; a later call (the next tick, same decision bar) fetches only the missing symbols, each at most
    # _ML_ENTRY_REF_MAX_TRIES times per bar (a genuinely unlisted symbol cannot cost a call on every tick).
    slot = _ML_ENTRY_REF_CACHE.get(key)
    if slot is not None and not slot["missing"]:
        return _ref_result(slot)
    if any(k[2] != bar_open_iso for k in _ML_ENTRY_REF_CACHE) or (slot is None and len(_ML_ENTRY_REF_CACHE) >= 8):
        _ML_ENTRY_REF_CACHE.clear()  # a new decision bar: older slots can never be asked for again
        slot = None
    if not _ML_ENTRY_REF_CACHE or any(k[1] != bar_open_iso for k in _ML_ENTRY_REF_FRAMES):
        _ML_ENTRY_REF_FRAMES.clear()  # the shared store lives exactly as long as the bar's slots
    if slot is None:
        slot = {"frames": {}, "missing": [str(x) for x in symbols], "tries": {}}
        _ML_ENTRY_REF_CACHE[key] = slot
    reuse_client = key[1] == ref_venue
    frames: Dict[str, Any] = slot["frames"]
    still_missing: list = []
    fetched_now = 0
    cooldown_stop = False
    for s in slot["missing"]:
        if slot["tries"].get(s, 0) >= _ML_ENTRY_REF_MAX_TRIES:
            continue                                     # given up for this bar; counted short by the caller
        shared = _ML_ENTRY_REF_FRAMES.get((ref_venue, bar_open_iso, s, int(limit)))
        if shared is not None:
            frames[s] = shared                           # another slot already fetched it this bar: no venue call
            continue
        if ref_venue == "bybit" and _bybit_cooldown_active():
            # While the shared Bybit cooldown runs, get_ohlcv returns None without a call -- iterating on would
            # only burn this symbol's tries. Stop; the next call resumes here.
            cooldown_stop = True
            still_missing.append(s)
            continue
        slot["tries"][s] = slot["tries"].get(s, 0) + 1
        try:
            if reuse_client:
                df = fetch_candles(_ml_entry_candle_symbol(s, exchange, ref_venue), "1h", exchange_client=exchange,
                                   limit=limit, bypass_cache=True)
            else:
                df = fetch_candles(_ml_entry_candle_symbol(s, None, ref_venue), "1h", settings={"EXCHANGE": ref_venue},
                                   limit=limit, bypass_cache=True)
            fetched_now += 1
            if df is None or len(df) == 0:
                still_missing.append(s)
                continue
            fr = _ml_entry_frame(drop_forming_bar(df, "1h"))
            if len(fr):
                frames[s] = fr
                _ML_ENTRY_REF_FRAMES[(ref_venue, bar_open_iso, s, int(limit))] = fr
            else:
                still_missing.append(s)
        except Exception:  # noqa: BLE001 -- one missing reference symbol never blocks the decision
            logger.debug("ml_entry: reference fetch failed for %s", s, exc_info=True)
            still_missing.append(s)
    slot["missing"] = [s for s in still_missing if slot["tries"].get(s, 0) < _ML_ENTRY_REF_MAX_TRIES]
    if fetched_now or cooldown_stop:
        # One line per build / top-up: the observation for PI-20261106-5A1BGFHC-0003 reads these.
        gave_up = sorted(x for x, n in slot["tries"].items() if n >= _ML_ENTRY_REF_MAX_TRIES and x not in frames)
        logger.info("ml_entry_refs bar=%s ref_venue=%s venue=%s have=%d/%d fetched_now=%d retry_pending=%d "
                    "cooldown_stop=%s gave_up=%s", bar_open_iso, ref_venue, key[1], len(frames), len(symbols),
                    fetched_now, len(slot["missing"]), cooldown_stop, ",".join(gave_up) or "-")
    return _ref_result(slot)


def _ref_result(slot: Dict[str, Any]) -> "_RefFrames":
    out = _RefFrames(slot["frames"])
    out.retry_pending = len(slot["missing"])
    return out


def _ml_entry_refs_pending(refs: Any, cfg: Dict[str, Any]) -> bool:
    """True when the reference set is short of ``min_reference_symbols`` ONLY because fetches are still owed this bar
    (a 10006 cooldown cut the loop). The caller then returns WITHOUT recording the closed decision, so the next tick
    decides the same bar. Measured 2026-11-06 08:00:06Z: ETHUSDT decided inside a cooldown with 0/60 references,
    was refused ``feature_row_unformable`` and the refusal consumed its bar, while BTC/SOL/XRP/ADA decided a tick later
    at 52/60. Bounded: once every owed symbol is fetched or out of tries, retry_pending is 0 and a short set is a real
    refusal again."""
    try:
        return int(getattr(refs, "retry_pending", 0) or 0) > 0 and len(refs) < int(cfg.get("min_reference_symbols") or 40)
    except (TypeError, ValueError):
        return False


#: Per decision bar, how many times one reference symbol is fetched before it is left short for that bar.
_ML_ENTRY_REF_MAX_TRIES = 5


def _bybit_cooldown_active() -> bool:
    """True while the shared Bybit retCode-10006 cooldown (bybit_connector, #23580) is running. Never raises."""
    try:
        from src.exchange.bybit_connector import _cooldown_remaining
        return _cooldown_remaining() > 0.0
    except Exception:  # noqa: BLE001
        return False


def _ml_entry_pending(name: str, symbol: str, refs: Any) -> Dict[str, Any]:
    """The no-decision-yet result: the closed decision is NOT recorded, so the next tick decides this bar."""
    reason = f"reference_set_pending:{len(refs)}+{int(getattr(refs, 'retry_pending', 0) or 0)}_owed"
    logger.info("%s_decision symbol=%s outcome=pending (%s) -- bar not consumed, next tick retries", name, symbol, reason)
    return _with_signal_package(name, {"symbol": symbol, "side": "none",
                                       "meta": {"strategy_name": name, "reason": reason}})


def _ml_entry_decision_line(symbol: str, bars: Any, reason: Any = None, side: Any = None,
                            meta: Any = None) -> str:
    """The one INFO line per symbol per ml_entry closed-bar decision (observability only, no behaviour): symbol, bars available,
    outcome = evaluated (a package) | no_signal (below_tau) | no_decision_bar | refused: <reason>. Row ML-ENTRY-SERVE-FIXES: the
    journal used to say only 'returned no actionable signal', so 'refused insufficient_bars' could not be told from 'no signal'.
    2026-11-26 (manager-approved, Tier 1, logging only): a ``no_signal`` line now CARRIES the model's numbers from the
    ``below_tau:pred=..;p_long=..;p_short=..;tau=..;n_ref=..`` reason (the decision itself is unchanged: the reason string is
    built by ``ml_entry.order_package`` before this line runs), and an evaluated line carries p_long / p_short / tau / n_ref
    from the package meta, so how far a bar sat from tau is readable from the journal."""
    if reason is None:
        outcome = f"evaluated side={side}"
        if isinstance(meta, dict):
            nums = ";".join(f"{k}={meta[k]}" for k in ("p_long", "p_short", "tau", "n_reference") if meta.get(k) is not None)
            if nums:
                outcome += f" ({nums})"
    else:
        r = str(reason)
        if r.startswith("below_tau"):
            detail = r.split(":", 1)[1] if ":" in r else ""
            outcome = f"no_signal ({detail})" if detail else "no_signal"
        else:
            outcome = "no_decision_bar" if r == "not_a_decision_bar" else f"refused: {r}"
    return f"ml_entry_decision symbol={symbol} bars={bars} outcome={outcome}"


def _ml_score_record(name: str, symbol: str, timeframe: str, **kw: Any) -> None:
    """DESK-MERGED-SETUP-BUILD item 3b: keep the score behind an ml_entry decision (structured audit row + latest-score snapshot,
    src/runtime/ml_served_scores.py). OBSERVATION ONLY: it reads the decision's own values, never raises and returns nothing."""
    try:
        from src.runtime import ml_served_scores as _MS

        _MS.record(name, symbol, timeframe, **kw)
    except Exception:  # noqa: BLE001  # observation only: a failure here must never change a decision
        logger.exception("%s: served-score record failed", name)


def ml_entry_signal_builder(settings: dict) -> Dict[str, Any]:
    """ml_entry: one pooled model decides LONG / SHORT / NOTHING per traded symbol at every 4th closed 1h bar.

    Closed-bar decisions through the shared ``decision_bar: closed`` ledger, keyed per symbol
    (``ml_entry|<SYMBOL>``) so one symbol's decision never marks another's bar decided."""
    from src.units.strategies import load_strategy_config
    from src.units.strategies.ml_entry import NAME, load_model, order_package
    from src.runtime.market_data import fetch_candles
    from src.config.symbol_sets import leg_symbols

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001
        strategies_cfg = {}
    vcfg = dict(strategies_cfg.get(NAME, {}) or {})
    vcfg.setdefault("decision_bar", "closed")
    symbol = str(settings.get("SYMBOL", settings.get("symbol", "")) or "")
    # The leg's union, after its per-symbol pass record (src/config/ml_universe.py); no record = symbols: verbatim.
    syms = [str(s) for s in leg_symbols(vcfg, None, leg=NAME)]
    if not bool(vcfg.get("enabled", False)) or (syms and symbol not in syms):
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": "disabled_or_out_of_scope"}})
    key = f"{NAME}|{symbol}"
    timeframe = "1h"
    import time as _time
    _now = _time.time()
    _skip = _closed_window_skip(timeframe, vcfg, name=key, now=_now)
    if _skip is not None:
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": _skip}})
    exchange = _build_killzone_exchange(settings)
    _venue = str(settings.get("EXCHANGE") or settings.get("exchange") or "bybit").lower()
    raw = fetch_candles(_ml_entry_candle_symbol(symbol, exchange, _venue), timeframe, exchange_client=exchange,
                        limit=400, bypass_cache=True)
    if raw is None:
        raise RuntimeError(f"{NAME}: no candle data for symbol={symbol}")
    _publish_liquidity_state(symbol, raw)
    frame, _skip = _decision_frame(raw, timeframe, vcfg, name=key, now=_now, record=False)
    if _skip is not None:
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": _skip}})
    df = _ml_entry_frame(frame)
    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **vcfg}
    try:
        model = load_model()
        from src.units.strategies.ml_entry import is_decision_bar
        if not is_decision_bar(df["ts"].iloc[-1], int(model["meta"]["bracket"]["decision_every_h"])):
            raise ValueError("not_a_decision_bar")  # before the reference fetch: 60 venue calls only every 4th bar
        venue = str(settings.get("EXCHANGE") or settings.get("exchange") or "bybit").lower()
        # Per-account profile (row ML-ENTRY-ALL-ACCOUNTS, src/runtime/ml_entry_profile.py): reference source, anchor,
        # sides, session and cost basis from strategies.yaml::ml_entry.account_profiles; none declared = defaults.
        from src.runtime import ml_entry_profile as _PR
        prof = _PR.resolve(vcfg, symbol, NAME)
        cfg["_profile"] = prof
        if venue != "bybit" and prof["declared"]:
            cfg["_candle_venue"] = venue  # the moving-TP check-in reads the own frame from this venue (else Bybit)
        refs = _ml_entry_reference_frames(_PR.reference_universe(prof, model["meta"]), df["ts"].iloc[-1].isoformat(),
                                          exchange, venue=venue, reference_venue=prof["reference_venue"])
        if _ml_entry_refs_pending(refs, cfg):
            return _ml_entry_pending(NAME, symbol, refs)
        pkg = order_package(cfg, candles_df=df, reference_frames=refs, model=model)
    except ValueError as exc:
        _record_closed_decision(key, frame, timeframe, vcfg, _now)
        logger.info(_ml_entry_decision_line(symbol, len(df), reason=exc))
        _ml_score_record(NAME, symbol, timeframe, reason=exc)
        try:
            log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": timeframe,
                        "side": "none", "reason": str(exc)})
        except Exception:  # noqa: BLE001
            logger.exception("%s: audit emit failed", NAME)
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": str(exc)}})
    _record_closed_decision(key, frame, timeframe, vcfg, _now)
    side = "buy" if pkg["direction"] == "long" else "sell"
    logger.info(_ml_entry_decision_line(symbol, len(df), side=pkg["direction"], meta=pkg.get("meta")))
    _ml_score_record(NAME, symbol, timeframe, side=pkg["direction"], meta=pkg.get("meta"))
    try:
        log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": timeframe,
                    "side": side, "entry": pkg["entry"], "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
                    "p_long": pkg["meta"]["p_long"], "p_short": pkg["meta"]["p_short"]})
    except Exception:  # noqa: BLE001
        logger.exception("%s: audit emit failed", NAME)
    sig = {"symbol": symbol, "side": side, "price": pkg["entry"], "entry_price": pkg["entry"],
           "stop_loss": pkg["sl"], "take_profit": pkg["tp"], "pattern": NAME,
           "meta": {**pkg["meta"], "strategy_name": NAME, "confidence": pkg["confidence"],
                    "direction": pkg["direction"], "timeframe": timeframe}}
    _stamp_trend_align_on_signal(sig, frame, symbol=symbol, timeframe=timeframe, exchange=exchange,  # TREND-ALIGN-LABEL-ALL, label only
                                 candle_symbol=_ml_entry_candle_symbol(symbol, exchange, _venue))
    return _with_signal_package(NAME, sig)


def ml_entry_v2_signal_builder(settings: dict) -> Dict[str, Any]:
    """ml_entry_v2: the v2 candidate (testing leg, bybit_1 demo only); one pooled model decides LONG / SHORT / NOTHING per traded symbol at every 4th closed 1h bar.

    Closed-bar decisions through the shared ``decision_bar: closed`` ledger, keyed per symbol
    (``ml_entry|<SYMBOL>``) so one symbol's decision never marks another's bar decided."""
    from src.units.strategies import load_strategy_config
    from src.units.strategies.ml_entry_v2 import NAME, load_model, order_package
    from src.runtime.market_data import fetch_candles

    try:
        strategies_cfg = load_strategy_config()
    except Exception:  # noqa: BLE001
        strategies_cfg = {}
    vcfg = dict(strategies_cfg.get(NAME, {}) or {})
    vcfg.setdefault("decision_bar", "closed")
    symbol = str(settings.get("SYMBOL", settings.get("symbol", "")) or "")
    syms = [str(s) for s in (vcfg.get("symbols") or [])]
    if not bool(vcfg.get("enabled", False)) or (syms and symbol not in syms):
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": "disabled_or_out_of_scope"}})
    key = f"{NAME}|{symbol}"
    timeframe = "1h"
    import time as _time
    _now = _time.time()
    _skip = _closed_window_skip(timeframe, vcfg, name=key, now=_now)
    if _skip is not None:
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": _skip}})
    exchange = _build_killzone_exchange(settings)
    _venue = str(settings.get("EXCHANGE") or settings.get("exchange") or "bybit").lower()
    raw = fetch_candles(_ml_entry_candle_symbol(symbol, exchange, _venue), timeframe, exchange_client=exchange,
                        limit=400, bypass_cache=True)
    if raw is None:
        raise RuntimeError(f"{NAME}: no candle data for symbol={symbol}")
    _publish_liquidity_state(symbol, raw)
    frame, _skip = _decision_frame(raw, timeframe, vcfg, name=key, now=_now, record=False)
    if _skip is not None:
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": _skip}})
    df = _ml_entry_frame(frame)
    cfg: Dict[str, Any] = {"symbol": symbol, "timeframe": timeframe, **vcfg}
    try:
        model = load_model()
        from src.units.strategies.ml_entry_v2 import is_decision_bar
        if not is_decision_bar(df["ts"].iloc[-1], int(model["meta"]["bracket"]["decision_every_h"])):
            raise ValueError("not_a_decision_bar")  # before the reference fetch: 60 venue calls only every 4th bar
        refs = _ml_entry_reference_frames(list(model["meta"]["xs_reference"]), df["ts"].iloc[-1].isoformat(), exchange)
        if _ml_entry_refs_pending(refs, cfg):
            return _ml_entry_pending(NAME, symbol, refs)
        pkg = order_package(cfg, candles_df=df, reference_frames=refs, model=model)
    except ValueError as exc:
        _record_closed_decision(key, frame, timeframe, vcfg, _now)
        _ml_score_record(NAME, symbol, timeframe, reason=exc)
        try:
            log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": timeframe,
                        "side": "none", "reason": str(exc)})
        except Exception:  # noqa: BLE001
            logger.exception("%s: audit emit failed", NAME)
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none",
                                           "meta": {"strategy_name": NAME, "reason": str(exc)}})
    _record_closed_decision(key, frame, timeframe, vcfg, _now)
    side = "buy" if pkg["direction"] == "long" else "sell"
    _ml_score_record(NAME, symbol, timeframe, side=pkg["direction"], meta=pkg.get("meta"))
    try:
        log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": timeframe,
                    "side": side, "entry": pkg["entry"], "stop_loss": pkg["sl"], "take_profit": pkg["tp"],
                    "p_long": pkg["meta"]["p_long"], "p_short": pkg["meta"]["p_short"]})
    except Exception:  # noqa: BLE001
        logger.exception("%s: audit emit failed", NAME)
    sig = {"symbol": symbol, "side": side, "price": pkg["entry"], "entry_price": pkg["entry"],
           "stop_loss": pkg["sl"], "take_profit": pkg["tp"], "pattern": NAME,
           "meta": {**pkg["meta"], "strategy_name": NAME, "confidence": pkg["confidence"],
                    "direction": pkg["direction"], "timeframe": timeframe}}
    _stamp_trend_align_on_signal(sig, frame, symbol=symbol, timeframe=timeframe, exchange=exchange,  # TREND-ALIGN-LABEL-ALL, label only
                                 candle_symbol=_ml_entry_candle_symbol(symbol, exchange, _venue))
    return _with_signal_package(NAME, sig)


# ── ml_entry_eq — the EQUITY-NATIVE entry model, alpaca_paper testing leg (row ML-ENTRY-EQUITY-NATIVE, Tier 2) ──
from src.runtime.ml_pool_scoring import decided_set as _pool_decided_set   # noqa: E402 -- the memo is shared with the tick's pool picker
_ML_ENTRY_EQ_DECIDED: set = _pool_decided_set("ml_entry_eq")
_ML_ENTRY_EQ_STRUCT_DECIDED: set = _pool_decided_set("ml_entry_eq_struct")


def ml_entry_eq_signal_builder(settings: dict) -> Dict[str, Any]:
    return _ml_entry_eq_build(settings, "ml_entry_eq", _ML_ENTRY_EQ_DECIDED)


def ml_entry_eq_struct_signal_builder(settings: dict) -> Dict[str, Any]:
    """ml_entry_eq_struct: the SAME module/snapshot as ml_entry_eq with its own artifact (5-booster structure ensemble), config block and SL-only structure exit."""
    return _ml_entry_eq_build(settings, "ml_entry_eq_struct", _ML_ENTRY_EQ_STRUCT_DECIDED)


for _b, _mu in ((ml_entry_eq_struct_signal_builder, "ml_entry_eq"),):   # monitor_unit alias, same form as the table above (tp-doctrine-guard reads it)
    _b.monitor_unit = _mu


_REFUSAL_LOGGED: set = set()


def _log_refusal_once(name: str, symbol: str, bar: str, reason: str) -> None:
    """INFO-log a ml_entry_eq* builder refusal at most once per (strategy, symbol, bar, reason) -- the reason used to live only in meta.reason."""
    key = (name, symbol, bar, reason)
    if key in _REFUSAL_LOGGED:
        return
    if len(_REFUSAL_LOGGED) > 8192:
        _REFUSAL_LOGGED.clear()
    _REFUSAL_LOGGED.add(key)
    logger.info("%s: refused %s bar=%s reason=%s", name, symbol, bar or "-", reason)


def _ml_entry_eq_build(settings: dict, NAME: str, _DECIDED: set) -> Dict[str, Any]:
    """ml_entry_eq: restricted LONG per pool ETF at each decision close, scored from the POOL SNAPSHOT only.

    NO network and no candle fetch on this tick: the 173-symbol pass is the refresher thread's job (src/runtime/ml_entry_eq_refresher.py, MEASURED
    #23619: an unpaced pass = 104 x 429). A stale / incomplete / missing snapshot is a named per-trade refusal, never a halt. One decision per
    (symbol, snapshot bar_close): a memo PERSISTED to data_dir (src/runtime/ml_pool_scoring.py::DecidedMemo, row ML-ENTRY-EQ-RESTART-REDECIDE), so
    neither a repeated tick on the same bar nor a trader restart can re-emit the same package."""
    import pandas as pd
    from src.units.strategies import load_strategy_config
    from src.units.strategies import ml_entry_eq as L
    from src.runtime import ml_entry_eq_features as EF
    from src.runtime.ml_entry_eq_refresher import snapshot_path

    def _none(reason: str, symbol: str, bar: str = "") -> Dict[str, Any]:
        _log_refusal_once(NAME, symbol, bar, reason)
        return _with_signal_package(NAME, {"symbol": symbol, "side": "none", "meta": {"strategy_name": NAME, "reason": reason}})

    try:
        vcfg = dict(load_strategy_config().get(NAME, {}) or {})
    except Exception:  # noqa: BLE001
        vcfg = {}
    symbol = str(settings.get("SYMBOL", settings.get("symbol", "")) or "")
    if not bool(vcfg.get("enabled", False)):
        return _none("disabled_or_out_of_scope", symbol)
    snap, why = EF.read_snapshot(snapshot_path(), pd.Timestamp.now(tz="UTC"), max_age_h=float(vcfg.get("max_snapshot_age_h", 4.0)))
    if snap is None:
        return _none(why or EF.REFUSE_MISSING, symbol, "no_snapshot")
    memo = (symbol, snap["bar_close"])
    if memo in _DECIDED:
        return _none("already_decided_this_bar", symbol, str(snap["bar_close"]))
    # The WHOLE pool is scored once per decision close (src/runtime/ml_pool_scoring.py, row ML-ENTRY-EQ-STRUCT-FULL-POOL); this tick only looks its
    # symbol up. A symbol outside the leg's declared list falls back to the one-symbol path (same function, same answer).
    from src.runtime import ml_pool_scoring as PS
    try:
        res = PS.batch(NAME, vcfg, snap)
        pkg = res.get(symbol)
        if pkg is None:
            pkg = L.order_package({"symbol": symbol, **vcfg}, snap)
        elif isinstance(pkg, str):
            raise ValueError(pkg)
        elif memo in PS.refused_set(NAME):
            # the pool refused this symbol when it first scored this close (before a restart): the close is already decided
            # (row ML-ENTRY-EQ-RESTART-REDECIDE) -- a restarted process's new answer is not entered late
            _DECIDED.add(memo)
            return _none("already_decided_this_bar", symbol, str(snap["bar_close"]))
    except ValueError as exc:
        if str(exc) != "not_a_decision_bar":
            _DECIDED.add(memo)
            # ML-EQ-NOPKG-AUDIT (2026-11-14): audit the DECIDED no-package close too (once: the memo above), so live-vs-replay
            # parity can confirm a close where neither side holds a package. Before this only a buy was audited, and a real-money
            # leg read could_not_check every day (comms/live_parity 11-11..11-14). Observability only; the decision is unchanged.
            try:
                log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": "1h", "side": "none",
                            "reason": str(exc), "bar_close": str(snap["bar_close"])})
            except Exception:  # noqa: BLE001
                logger.exception("%s: audit emit failed", NAME)
        if len(_DECIDED) > 4096:   # prune OLDER bars only: clearing the current bar's memo could re-emit a package already sent this bar
            for _m in [m for m in _DECIDED if m[1] != snap["bar_close"]]:
                _DECIDED.discard(_m)
        return _none(str(exc), symbol, str(snap["bar_close"]))
    _DECIDED.add(memo)
    try:
        log_signal({"event": f"{NAME}_eval", "strategy": NAME, "symbol": symbol, "timeframe": "1h", "side": "buy", "entry": pkg["entry"],
                    "stop_loss": pkg["sl"], "take_profit": pkg["tp"], "pred_net_r": pkg["meta"]["pred_net_r"]})
    except Exception:  # noqa: BLE001
        logger.exception("%s: audit emit failed", NAME)
    sig = {"symbol": symbol, "side": "buy", "price": pkg["entry"], "entry_price": pkg["entry"], "stop_loss": pkg["sl"],
           "take_profit": pkg["tp"], "pattern": NAME,
           "meta": {**pkg["meta"], "strategy_name": NAME, "confidence": pkg["confidence"], "direction": "long", "timeframe": "1h"}}
    # TREND-ALIGN-LABEL-ALL (label only): this leg scores from the pool snapshot with NO candle frame on the tick (no fetch,
    # by design), so the package carries an explicit null label with its reason -- rendered "—", never neutral.
    from src.runtime.trend_alignment import unlabelled as _ta_unlabelled
    sig["meta"].setdefault("trend_align", _ta_unlabelled("snapshot_scored_no_candles", "buy"))
    return _with_signal_package(NAME, sig)
