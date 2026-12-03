#!/usr/bin/env python3
# wiring: manual-only — MLP-D7-AM-STUDENT label build (ML-2B-W49); run by a research lane, writes comms/research/am_close_now_labels/.
"""Close-now label set for the active-management student (MLP-D7-AM-STUDENT, operator D3 2026-12-02).

    python3 scripts/research/am_close_now_labels.py --live --write

The desk's reviews carry ~33 PRICED closes; every other review (mostly ``hold``) is a decision point that was
never priced as "close now". This prices EVERY review row as a close-now counterfactual from the leg's own price
path, so the student can learn close-vs-hold from ~all review rows instead of the reviewer's own close calls.

LABEL: ``d_close`` = net R of closing the whole position at the OPEN of the first bar at/after ``reviewed_at``
minus net R of holding (the untouched bracket + the leg's own trail), through ``live_review_counterfactual.
price_review`` with the review re-stated as ``close`` (method ``paired_replay_v1``; the same pricer and cost stack
as RULE-DESK-AM-JUDGEMENT-V1, desk_am_judgement_grade.py: fee + slippage + funding). Positive = closing now beat
holding. ``null`` is could-not-look (reason kept), never 0.

FEATURES (leakage-safe): only what the review row recorded AT review time -- ``features_at_review``, ``state``
(open_r, peak_r, giveback, bars_held, atr ratio, regime cells), the trigger event, leg, symbol, side, hour.
NOT used as features: ``recommendation``, ``options``, ``outcome*``, ``applied`` (all decided or measured after
the state). ``judge_prior`` is excluded too (it is the reviewer's own call). ``reviewed_at`` orders the split.

The ``applied`` flag in reviews.jsonl is false on every row (PI-20261202-ML2W49-0006); the realised trade is
therefore priced as the hold anchor, with the fidelity check ``price_review`` already does. A row whose replay
cannot reproduce the trade's own exit is ``could_not_price`` (kept in the output with its reason).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "research"))
sys.path.insert(0, str(REPO))

import live_review_counterfactual as cf  # noqa: E402

OUT_DIR = REPO / "comms" / "research" / "am_close_now_labels"
FEATURE_STATE_KEYS = ("open_r", "peak_r", "giveback_r", "bars_held", "atr_now_over_entry",
                      "regime_cell_now", "regime_cell_entry")


def close_variant(review: dict) -> dict:
    """The review re-stated as a whole-position close (everything else about the review untouched)."""
    return dict(review, recommendation={"action": "close", "level": None, "basis": "ev_positive"}, applied=False)


def close_vs_realised(review: dict, pkg: Optional[dict], trade: Optional[dict], bars: Optional[List[dict]]) -> Optional[float]:
    """Tier-B label: net R of closing at the first review-bar open MINUS the REALISED net R of the trade (the reviewer
    did not apply the call, so the realised trade is the hold path). Needs only the bars' open and the cost stack, not
    the hold replay, so it survives the ``replay_mismatch`` filter that drops 311 rows from tier A. Same cost stack as
    ``_price_paired``. None = could not look."""
    if not (pkg and trade and bars) or str(trade.get("status") or "").lower() != "closed":
        return None
    side = str(pkg.get("direction") or "").lower()
    entry, sl0 = cf._num(pkg.get("entry")), cf.initial_stop(pkg)
    t0 = cf._ts(review.get("reviewed_at"))
    if side not in ("long", "short") or entry is None or sl0 is None or entry == sl0 or t0 is None:
        return None
    meta = cf._meta(pkg)
    tf_s = cf._TF_SECONDS.get(str(meta.get("timeframe") or "1h"), 3600)
    if bars[0]["time"] > t0 + tf_s:
        return None
    r_dist = abs(entry - sl0)
    lab = cf._r_label(trade, sl0)
    shut = cf.exit_at_open(bars, side=side, entry=entry, r_dist=r_dist, start_ts=t0)
    if lab is None or shut is None:
        return None
    t_entry = cf._ts(pkg.get("created_at")) or cf._ts(meta.get("entry_time")) or cf._ts(trade.get("timestamp"))
    t_close = cf._ts(trade.get("closed_at"))
    if t_close is not None and shut["ts"] >= t_close:
        return None                                  # the trade had already exited by the review bar: nothing to close
    fee_r, fund_r, slip_r, _ = cf.cost_legs(trade, str(pkg.get("symbol")), entry, r_dist, lab["risk_usd"])
    span = (t_close - t_entry) if (t_close and t_entry and t_close > t_entry) else None
    frac = ((shut["ts"] - t_entry) / span) if span else 1.0
    return round(cf.net_of_costs(shut["gross_r"], fee_r, fund_r, slip_r, frac) - lab["net_R"], 8)


def features(review: dict, pkg: Optional[dict]) -> dict:
    far = review.get("features_at_review") or {}
    st = review.get("state") or {}
    f: Dict[str, Any] = {k: far.get(k, st.get(k)) for k in FEATURE_STATE_KEYS}
    for k in ("bars_since_peak", "r_to_stop", "r_to_target"):
        f[k] = far.get(k)
    f["trigger_event"] = (review.get("trigger") or {}).get("event")
    f["leg"] = review.get("leg")
    f["side"] = str((pkg or {}).get("direction") or "").lower() or None
    f["symbol"] = (pkg or {}).get("symbol")
    t0 = cf._ts(review.get("reviewed_at"))
    f["hour_utc"] = datetime.fromtimestamp(t0, timezone.utc).hour if t0 else None
    return f


def build(reviews: List[dict], packages: Dict[str, dict], trades: Dict[int, dict], candle_fn) -> List[dict]:
    cache: Dict[Any, Any] = {}

    def bars_for(sym: str, tf: str):
        if (sym, tf) not in cache:
            cache[(sym, tf)] = candle_fn(sym, tf)
        return cache[(sym, tf)]

    rows: List[dict] = []
    for r in reviews:
        pkg = packages.get(r.get("order_package_id"))
        tid = r.get("trade_id") if r.get("trade_id") is not None else (pkg or {}).get("linked_trade_id")
        trade = trades.get(int(tid)) if tid is not None else None
        tf = str((cf._meta(pkg).get("timeframe") if pkg else None) or "1h")
        bars = bars_for(str(pkg.get("symbol")), tf) if pkg else None
        res = cf.price_review(close_variant(r), pkg, trade, bars)
        out = res.get("outcome") or {}
        d = out.get("delta_r") if res.get("state") == "priced" else None
        rows.append({
            "review_id": r["review_id"], "order_package_id": r["order_package_id"],
            "reviewed_at": r.get("reviewed_at"), "reviewer_action": (r.get("recommendation") or {}).get("action"),
            "d_close": d, "d_close_vs_realised": close_vs_realised(r, pkg, trade, bars), "close_r": out.get("rec_r"), "hold_r": out.get("cf_r"),
            "price_state": res.get("state"), "price_reason": res.get("reason"),
            "replay_fidelity": out.get("replay_fidelity"), "features": features(r, pkg)})
    return rows


def summarise(rows: List[dict], reviews_total: int) -> dict:
    priced = [x for x in rows if x["d_close"] is not None]
    pk = {x["order_package_id"] for x in priced}
    ts = sorted(x["reviewed_at"] for x in priced)
    by_act = Counter(x["reviewer_action"] for x in priced)
    by_reason = Counter(x["price_reason"] or x["price_state"] for x in rows if x["d_close"] is None)
    tb = [x for x in rows if x["d_close_vs_realised"] is not None]
    mean = lambda xs: round(sum(xs) / len(xs), 4) if xs else None  # noqa: E731
    return {
        "population": f"all rows of comms/live_review/reviews.jsonl ({reviews_total}) re-priced as close-now",
        "n_rows": len(rows), "n_priced": len(priced), "n_packages_priced": len(pk),
        "period": [ts[0], ts[-1]] if ts else None,
        "priced_by_reviewer_action": dict(by_act), "unpriced_by_reason": dict(by_reason),
        "mean_d_close_all_priced": mean([x["d_close"] for x in priced]),
        "positive_share": round(sum(x["d_close"] > 0 for x in priced) / len(priced), 4) if priced else None,
        "tier_b": {"n_rows": len(tb), "n_packages": len({x["order_package_id"] for x in tb}),
                   "period": [min(x["reviewed_at"] for x in tb), max(x["reviewed_at"] for x in tb)] if tb else None,
                   "mean": mean([x["d_close_vs_realised"] for x in tb]),
                   "positive_share": round(sum(x["d_close_vs_realised"] > 0 for x in tb) / len(tb), 4) if tb else None,
                   "by_reviewer_action": {a: mean([x["d_close_vs_realised"] for x in tb if x["reviewer_action"] == a])
                                          for a in sorted({x["reviewer_action"] for x in tb})}},
        "mean_d_close_by_reviewer_action": {a: mean([x["d_close"] for x in priced if x["reviewer_action"] == a])
                                            for a in by_act}}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--live", action="store_true", help="journal + candles from the live API (required)")
    ap.add_argument("--write", action="store_true", help=f"write {OUT_DIR.relative_to(REPO)}/")
    a = ap.parse_args(argv)
    if not a.live:
        print("am_close_now_labels: --live is required")
        return 2
    reviews = cf.read_jsonl(cf.REVIEWS)
    packages, trades = cf.load_live_sources(reviews)
    rows = build(reviews, packages, trades, cf.fetch_candles_live)
    summ = summarise(rows, len(reviews))
    summ["computed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(json.dumps(summ, indent=1))
    if a.write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "labels.jsonl").write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in rows))
        (OUT_DIR / "summary.json").write_text(json.dumps(summ, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
