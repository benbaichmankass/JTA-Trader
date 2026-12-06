#!/usr/bin/env python3
# wiring: row DESK-MACRO-DAILY (spec docs/research/desk-macro-daily-SPEC-2026-11-25.md); writes comms/desk/macro/<date>.json + <date>.md
"""Desk macro daily brief: validate a drafted brief and write it ONCE, point-in-time, with a readable render.

Tier 1 (advice-only). The brief's trades are SHADOW proposals graded later like desk proposals; nothing here places, sizes or
amends an order or writes config/. A brief that breaks a rule is REFUSED (exit 1, every problem listed), never fixed up.

Rules (spec section 2):
  - schema `desk_macro_brief/1`; required keys present; brief_id matches judged_at; model is a TIER (`*-tier`), never a model id
  - every source has retrieved_at <= judged_at and a content_sha256; every judgement cites >= 1 known source_id
  - trades: the desk proposal geometry and TP doctrine (stop/entry/tp ordering, tp < SENTINEL_R_FLOOR R, tp inside the venue cap,
    p_hit in [REACH_FLOOR, 1)); timeframe 1d; expected_r_net < tp R; no size-shaped key
  - symbol: ANY venue-tradable symbol "if it has the data to support it" (operator 2026-11-26, verbatim: "it shouldn't be limited
    to any specific symbols. It should be able to recommend trades on any symbols that we are able to trade if it has the data to
    support it."): its daily bars are measured in the packet or in a fetch file the brief lists in fetch_paths (fetch sha valid,
    tied to the same packet, retrieved_at <= judged_at), AND desk_macro_packet.is_tradable() says the proposal's venue_class can
    fill it (the venue's own answer, else the symbol is rostered on that venue). Shadow proposals only; real money follows the ladder
  - management: every trade carries a `management` block for the live-trade-review sessions that would manage it (operator
    2026-11-26: "specific instructions for the LTR sessions ... and how the trade was designed"): design, expected_path,
    watch_for[], catalyst_timing[], tighten_if[], exit_early_if[], do_not[], thesis_invalidated_by (watch_for non-empty; the other lists may be empty). watch_for / tighten_if /
    exit_early_if items are {signal, source_ids?, check?}; an optional check {kind: close_above|close_below|high_above|low_below,
    level} is machine-evaluated by desk_macro_outcomes on the replay window
  - taxonomy (v1.2, row MACRO-BRIEF-TO-EXECUTION; operator 2026-11-29: "what kinds of trades there are and what the parameters
    are, like how it's defining brackets, and like some sort of estimate for a time range ... what baseline time frame we're
    checking against"): every trade's horizon class, expected time range and review baseline are DERIVED by taxonomy() from
    horizon_bars / entry.good_till_bars (design docs/research/macro-brief-to-execution-2026-11-29.md section 2). An optional
    trades[].review {baseline_timeframe: 4h|1d|1w, expected_bars {lo, hi}, entry_conditions[] ({signal, source_ids?, check?})}
    overrides the derivation; when present it is validated (lo >= 1, hi <= good_till_bars + horizon_bars, a baseline no
    finer than the class's own)
  - informs: leg exists in config/strategies.yaml; until > judged_at
  - events: class in the v1 taxonomy
  - packet: packet_path names the desk_macro_packet the brief was drafted from (scripts/ops/desk_macro_packet.py); its sha256 must
    equal packet_sha and its built_at must be <= judged_at
  - trades == [] is REFUSED unless that packet itself shows prices could_not_look (operator 2026-11-26: "it needs to be proposing
    trades"); a thesis-free day still lists its best-ranked candidate trades, each with judge_prior. no_trade_reason is then required
  - forecasts: the brief's OWN forecasts (operator 2026-11-26, verbatim: "It should be looking at data to develop its own forecasts
    ... Not just aggregating open source data, but actually making inferences of deep big data analysis."): forecasts[] is
    non-empty; each has forecast_id, target {kind: release|asset_return|asset_p_tp, key, resolves_at > judged_at}, own_point
    inside interval {lo, hi, level}, method, inputs (source_ids and/or analysis_ref = an analysis_id from a listed analysis file:
    sha valid, same packet, computed_at <= judged_at), consensus (or null) and own_minus_consensus = own_point - consensus.
    trades[].forecast_ids, when given, must name known forecasts
  - write-once: an existing comms/desk/macro/<date>.json is never overwritten (a correction is a new brief with `supersedes`)
  - same-day correction (v1.1): a brief whose `supersedes` names the day's CURRENT head brief_id is written as
    <date>_<brief_id>.json; any other second brief that day is refused. desk_macro_outcomes grades only the head.

  python3 scripts/ops/desk_macro_write.py validate BRIEF.json
  python3 scripts/ops/desk_macro_write.py write BRIEF.json [--out-dir comms/desk/macro]
  python3 scripts/ops/desk_macro_write.py --self-test
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from scripts.ops.desk_macro_packet import is_tradable, prices_could_not_look, sha_ok  # noqa: E402
from src.runtime.target_expectation import SENTINEL_R_FLOOR  # noqa: E402  (the fleet's sentinel idiom)
from src.runtime.tp_venue_cap import TP_VENUE_CAP_PCT  # noqa: E402

SCHEMA = "desk_macro_brief/1"
REACH_FLOOR = 0.10                     # scripts/ci/check_desk_records.py REACH_FLOOR (same TP-doctrine floor)
OUT_DIR = REPO / "comms" / "desk" / "macro"
STRATEGIES = REPO / "config" / "strategies.yaml"
REQUIRED = ("schema", "brief_id", "judged_at", "info_cutoff_at", "model", "sources", "regime", "tilts", "calendar", "events",
            "trades", "informs", "training")
TAXONOMY = {
    "scheduled.macro": ("rate_decision", "cpi", "nfp", "gdp", "pmi", "claims"),
    "scheduled.earnings": ("index_heavyweight", "rostered_symbol"),
    "unscheduled.corporate": ("ceo_departure", "guidance_cut", "m_and_a", "buyback", "accounting_issue"),
    "unscheduled.tech": ("product_proof", "regulatory_approval", "outage_or_failure"),
    "unscheduled.policy": ("tariff", "sanction", "fiscal", "central_bank_unscheduled"),
    "unscheduled.geopolitical": ("conflict", "election"),
    "unscheduled.crypto": ("listing", "hack_or_exploit", "regulatory", "etf_flow"),
}
CLASSES = {f"{k}.{v}" for k, vs in TAXONOMY.items() for v in vs} | {"other"}
SIZE_KEYS = {"qty", "quantity", "size", "notional", "units", "contracts", "risk_pct", "risk_usd", "leverage", "position_size"}


#: judged_at may lead the wall clock by at most this many seconds (clock skew); a brief dated in the future is refused.
JUDGED_AT_SKEW_S = 120


def _ts(s) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def desk_universe(path: Path = STRATEGIES) -> tuple[set, set]:
    d = yaml.safe_load(path.read_text())["strategies"]
    return set(d.get("claude_desk", {}).get("symbols") or []), set(d)


def _size_keys(v, path="") -> list[str]:
    out = []
    if isinstance(v, dict):
        for k, x in v.items():
            if str(k).lower() in SIZE_KEYS:
                out.append(f"{path}.{k}")
            out += _size_keys(x, f"{path}.{k}")
    elif isinstance(v, list):
        for i, x in enumerate(v):
            out += _size_keys(x, f"{path}[{i}]")
    return out


MGMT_TEXT = ("design", "expected_path", "thesis_invalidated_by")
MGMT_LISTS = ("watch_for", "catalyst_timing", "tighten_if", "exit_early_if", "do_not")
MGMT_NONEMPTY = ("watch_for",)   # the operator asked for "anything specific that they should look out for"
CHECK_KINDS = ("close_above", "close_below", "high_above", "low_below")


# Horizon classes (design section 2.1): (name, min horizon_bars, max horizon_bars or None, review baseline timeframe, what it is).
HORIZON_CLASSES = (
    ("tactical", 1, 3, "4h", "a catalyst trade: resolves within ~3 sessions; the entry conditions are re-checked on every closed 4h bar"),
    ("swing", 4, 10, "1d", "a multi-day swing: re-checked on every daily close"),
    ("position", 11, None, "1d", "a macro position: re-checked on every daily close, thesis re-read on every weekly close"),
)
BASELINE_ORDER = ("4h", "1d", "1w")


def taxonomy(t: dict) -> dict:
    """The trade's class, expected time range (bars of its timeframe) and review baseline. Derived; trades[].review overrides."""
    p = t.get("proposal") or {}
    h = int(p.get("horizon_bars") or 0)
    gt = int((p.get("entry") or {}).get("good_till_bars") or 0)
    cls = next((c for c in HORIZON_CLASSES if h >= c[1] and (c[2] is None or h <= c[2])), HORIZON_CLASSES[-1])
    rv = t.get("review") or {}
    exp = rv.get("expected_bars") or {"lo": 1, "hi": gt + h}
    return {"horizon_class": cls[0], "class_meaning": cls[4], "timeframe": p.get("timeframe"), "horizon_bars": h,
            "entry_valid_bars": gt, "expected_bars": {"lo": exp.get("lo"), "hi": exp.get("hi")},
            "time_exit": f"close at the end of bar {h} after the fill if neither bracket hit",
            "review_baseline": rv.get("baseline_timeframe") or cls[3],
            "thesis_reread": "1w" if cls[0] == "position" else None,
            "entry_conditions": rv.get("entry_conditions") or [],
            "basis": "trades[].review" if rv else "derived from horizon_bars / entry.good_till_bars"}


def review_problems(t: dict, tag: str, sids: set) -> list[str]:
    rv = t.get("review")
    if rv is None:
        return []
    if not isinstance(rv, dict):
        return [f"{tag}.review: an object is required when present"]
    out, tx = [], taxonomy(dict(t, review=None))
    b = rv.get("baseline_timeframe")
    if b is not None and (b not in BASELINE_ORDER or BASELINE_ORDER.index(b) < BASELINE_ORDER.index(tx["review_baseline"])):
        out.append(f"{tag}.review.baseline_timeframe must be one of {BASELINE_ORDER} and no finer than the "
                   f"{tx['horizon_class']} class's {tx['review_baseline']}")
    e = rv.get("expected_bars")
    if e is not None:
        try:
            lo, hi = int(e["lo"]), int(e["hi"])
            ok = 1 <= lo <= hi <= tx["entry_valid_bars"] + tx["horizon_bars"]
        except (KeyError, TypeError, ValueError):
            ok = False
        if not ok:
            out.append(f"{tag}.review.expected_bars needs 1 <= lo <= hi <= good_till_bars + horizon_bars "
                       f"({tx['entry_valid_bars'] + tx['horizon_bars']})")
    ec = rv.get("entry_conditions")
    if ec is not None and not isinstance(ec, list):
        out.append(f"{tag}.review.entry_conditions: a list is required when present")
    elif ec:
        out += management_problems({"watch_for": ec, **{k: "x" for k in MGMT_TEXT},
                                    **{k: [] for k in MGMT_LISTS if k != "watch_for"}}, tag + ".review(entry_conditions)", sids)
    return out


def management_problems(m, tag: str, sids: set) -> list[str]:
    if not isinstance(m, dict):
        return [f"{tag}: management block is required (design, expected_path, watch_for, catalyst_timing, tighten_if, "
                "exit_early_if, do_not, thesis_invalidated_by)"]
    out = [f"{tag}.management.{k}: non-empty text required" for k in MGMT_TEXT if not str(m.get(k) or "").strip()]
    for k in MGMT_LISTS:
        v = m.get(k)
        if not isinstance(v, list):
            out.append(f"{tag}.management.{k}: a list is required (it may be empty except watch_for)")
            continue
        if k in MGMT_NONEMPTY and not v:
            out.append(f"{tag}.management.{k}: at least one item is required")
        if k in ("watch_for", "tighten_if", "exit_early_if"):
            for j, it in enumerate(v):
                it_tag = f"{tag}.management.{k}[{j}]"
                if not isinstance(it, dict) or not str(it.get("signal") or "").strip():
                    out.append(f"{it_tag}: an object with a non-empty `signal` is required")
                    continue
                bad = set(it.get("source_ids") or []) - sids
                if bad:
                    out.append(f"{it_tag}: cites unknown source_id(s) {sorted(bad)}")
                ck = it.get("check")
                if ck is not None:
                    try:
                        ok = ck.get("kind") in CHECK_KINDS and float(ck.get("level")) > 0
                    except (AttributeError, TypeError, ValueError):
                        ok = False
                    if not ok:
                        out.append(f"{it_tag}: check must be {{kind: {'|'.join(CHECK_KINDS)}, level: > 0}}")
    return out


def evidence(pkt: dict | None, fetches: list[dict], judged_at: datetime) -> tuple[dict, list[str]]:
    """symbol -> {bars, source, trad} from the packet, then each valid fetch file; plus the fetch-file problems."""
    ev, probs = {}, []

    def take(prices: dict, trad: dict, src: str):
        for s, v in (prices.get("symbols") or {}).items():
            if v.get("read_state") == "measured" or s not in ev:
                ev[s] = {"bars": v.get("read_state") == "measured", "source": src,
                         "trad": (trad.get("symbols") or {}).get(s)}
    if pkt:
        take((pkt.get("parts") or {}).get("prices") or {}, (pkt.get("parts") or {}).get("tradability") or {}, "packet")
    for f in fetches:
        fid = f.get("fetch_id", "?")
        if not sha_ok(f, "fetch_sha"):
            probs.append(f"fetch {fid}: fetch_sha does not match its body")
            continue
        if pkt and f.get("packet_sha") != pkt.get("packet_sha"):
            probs.append(f"fetch {fid}: extends a different packet")
            continue
        try:
            if _ts(f["retrieved_at"]) > judged_at:
                probs.append(f"fetch {fid}: retrieved_at is after judged_at")
                continue
        except (KeyError, ValueError):
            probs.append(f"fetch {fid}: retrieved_at missing or not ISO")
            continue
        take(f.get("prices") or {}, f.get("tradability") or {}, fid)
    return ev, probs


FORECAST_KINDS = ("release", "asset_return", "asset_p_tp")


def _z_of(level: float) -> float:
    """Two-sided normal quantile for a central interval of ``level`` (0.8 -> 1.2816)."""
    from statistics import NormalDist
    return NormalDist().inv_cdf(0.5 + level / 2)


def analyses_ok(analyses: list[dict], pkt: dict | None, judged_at: datetime) -> tuple[set, list[str]]:
    ids, probs = set(), []
    for a in analyses:
        aid = a.get("analysis_id", "?")
        if not sha_ok(a, "analysis_sha"):
            probs.append(f"analysis {aid}: analysis_sha does not match its body")
        elif pkt and a.get("packet_sha") != pkt.get("packet_sha"):
            probs.append(f"analysis {aid}: computed on a different packet")
        else:
            try:
                if _ts(a["computed_at"]) > judged_at:
                    probs.append(f"analysis {aid}: computed_at is after judged_at")
                else:
                    ids.add(aid)
            except (KeyError, ValueError):
                probs.append(f"analysis {aid}: computed_at missing or not ISO")
    return ids, probs


def forecast_problems(fs, sids: set, aids: set, jt: datetime) -> tuple[set, list[str]]:
    if not isinstance(fs, list) or not fs:
        return set(), ["forecasts[]: at least one own forecast is required (the brief develops its own forecasts, it does not only "
                       "aggregate; run scripts/ops/desk_macro_analysis.py)"]
    out, ids = [], set()
    for i, f in enumerate(fs):
        tag = f"forecasts[{i}]"
        if not isinstance(f, dict):
            out.append(f"{tag}: an object is required")
            continue
        fid = f.get("forecast_id")
        if not fid or fid in ids:
            out.append(f"{tag}: a unique forecast_id is required")
        ids.add(fid)
        tg = f.get("target") or {}
        if tg.get("kind") not in FORECAST_KINDS or not tg.get("key"):
            out.append(f"{tag}: target {{kind: {'|'.join(FORECAST_KINDS)}, key}} is required")
        try:
            if _ts(tg["resolves_at"]) <= jt:
                out.append(f"{tag}: target.resolves_at must be after judged_at (a forecast of the future)")
        except (KeyError, ValueError, TypeError):
            out.append(f"{tag}: target.resolves_at (ISO) is required")
        iv = f.get("interval") or {}
        try:
            pt, lo, hi, lvl = float(f["own_point"]), float(iv["lo"]), float(iv["hi"]), float(iv["level"])
            if not (lo <= pt <= hi and 0 < lvl < 1):
                out.append(f"{tag}: need interval.lo <= own_point <= interval.hi and 0 < interval.level < 1")
        except (KeyError, TypeError, ValueError):
            out.append(f"{tag}: own_point and interval {{lo, hi, level}} (numbers) are required")
            pt = None
        if not str(f.get("method") or "").strip():
            out.append(f"{tag}: method is required")
        inp = f.get("inputs") or {}
        src, aref = set(inp.get("source_ids") or []), inp.get("analysis_ref")
        if not src and not aref:
            out.append(f"{tag}: inputs.source_ids and/or inputs.analysis_ref is required")
        if src - sids:
            out.append(f"{tag}: cites unknown source_id(s) {sorted(src - sids)}")
        if aref and aref not in aids:
            out.append(f"{tag}: analysis_ref {aref!r} is not a valid listed analysis file (analysis_paths)")
        cons, gap = f.get("consensus"), f.get("own_minus_consensus")
        crs = f.get("consensus_read_state")
        if crs not in ("measured", "could_not_look"):
            out.append(f"{tag}: consensus_read_state must be measured | could_not_look (never a silent null; operator 2026-11-26)")
        elif crs == "could_not_look":
            if cons is not None or gap is not None:
                out.append(f"{tag}: consensus could_not_look -> consensus and own_minus_consensus are null")
            if not str(f.get("consensus_reason") or "").strip():
                out.append(f"{tag}: consensus could_not_look needs consensus_reason (where you looked)")
        else:
            if not f.get("consensus_source") or f["consensus_source"] not in sids:
                out.append(f"{tag}: a measured consensus cites its consensus_source (a known source_id)")
            try:
                c = float(cons)
                if pt is not None and (gap is None or abs(float(gap) - (pt - c)) > 1e-6):
                    out.append(f"{tag}: own_minus_consensus must equal own_point - consensus ({pt - c:.6g})")
                if pt is not None and gap is not None:
                    sigma = (float(iv["hi"]) - float(iv["lo"])) / (2 * _z_of(float(iv["level"])))
                    want = (pt - c) / sigma if sigma > 0 else None
                    gz = f.get("gap_z")
                    if want is not None and (gz is None or abs(float(gz) - want) > 1e-3):
                        out.append(f"{tag}: gap_z must be own_minus_consensus / sigma of the interval ({want:.4g})")
            except (TypeError, ValueError, KeyError):
                out.append(f"{tag}: a measured consensus is a number")
    return ids, out


def _load_json(ref: str):
    path = Path(ref) if Path(ref).is_absolute() else REPO / ref
    return json.loads(path.read_text())


def trade_problems(t: dict, i: int, ev: dict, sids: set | None = None) -> list[str]:
    p, out, tag = t.get("proposal") or {}, [], f"trades[{i}]"
    try:
        side, e, sl, tp = p["side"], float(p["entry"]["level"]), float(p["stop"]["level"]), float(p["tp"]["level"])
        p_hit = float(p["tp"]["p_hit"])
    except (KeyError, TypeError, ValueError):
        return [f"{tag}: proposal needs side, entry.level, stop.level, tp.level, tp.p_hit"]
    e_sym = ev.get(p.get("symbol"))
    if not e_sym or not e_sym["bars"]:
        out.append(f"{tag}: no measured daily bars for {p.get('symbol')!r} in the packet or a listed fetch file "
                   "(run desk_macro_packet.py fetch --packet P SYMBOL, and list the file in fetch_paths)")
    else:
        ok, basis = is_tradable(e_sym["trad"], str(p.get("venue_class")))
        if not ok:
            out.append(f"{tag}: {p.get('symbol')} is not confirmed tradable as venue_class {p.get('venue_class')!r}: {basis}")
    out += management_problems(t.get("management"), tag, sids or set())
    out += review_problems(t, tag, sids or set())
    if p.get("timeframe") != "1d":
        out.append(f"{tag}: timeframe must be 1d (a macro brief trades daily bars)")
    if not isinstance(p.get("horizon_bars"), int) or p["horizon_bars"] < 1:
        out.append(f"{tag}: horizon_bars must be a positive integer (days)")
    long_ = side == "long"
    if side not in ("long", "short") or not ((sl < e < tp) if long_ else (tp < e < sl)):
        out.append(f"{tag}: geometry: a {side} needs {'stop < entry < tp' if long_ else 'tp < entry < stop'}")
        return out
    tp_r = abs(tp - e) / abs(e - sl)
    if tp_r >= SENTINEL_R_FLOOR:
        out.append(f"{tag}: TP doctrine: tp is {tp_r:.1f} R (>= {SENTINEL_R_FLOOR:g} R is the sentinel, not a prediction)")
    if abs(tp - e) / e >= TP_VENUE_CAP_PCT:
        out.append(f"{tag}: TP doctrine: tp sits at or beyond the venue cap ({TP_VENUE_CAP_PCT:.1%} from entry)")
    if not REACH_FLOOR <= p_hit < 1:
        out.append(f"{tag}: TP doctrine: tp.p_hit must be in [{REACH_FLOOR}, 1)")
    if not p["tp"].get("basis") or not p["stop"].get("basis"):
        out.append(f"{tag}: stop.basis and tp.basis are required")
    er = p.get("expected_r_net")
    if er is None or not float(er) < tp_r:
        out.append(f"{tag}: expected_r_net is required and must be below the proposal's own tp R ({tp_r:.2f})")
    if t.get("judge_prior") is None or not 0 <= float(t["judge_prior"]) <= 1:
        out.append(f"{tag}: judge_prior (P(TP before SL)) in [0, 1] is required")
    if not t.get("invalidation"):
        out.append(f"{tag}: invalidation (a falsifiable condition beyond the stop) is required")
    if not t.get("catalyst"):
        out.append(f"{tag}: catalyst (event_key | event_id | regime) is required")
    return out


def load_packet(b: dict) -> tuple[dict | None, str | None]:
    """The packet the brief names, or (None, why)."""
    ref = b.get("packet_path")
    if not ref:
        return None, "packet_path is required (run scripts/ops/desk_macro_packet.py first and draft from it)"
    path = Path(ref) if Path(ref).is_absolute() else REPO / ref
    try:
        return json.loads(path.read_text()), None
    except (OSError, ValueError) as e:
        return None, f"packet_path {ref}: cannot read ({type(e).__name__})"


def packet_problems(b: dict, pkt: dict | None, why: str | None) -> list[str]:
    if pkt is None:
        return [why or "packet missing"]
    out = []
    if not sha_ok(pkt):
        out.append("packet: its packet_sha does not match its body (edited after build?)")
    if b.get("packet_sha") != pkt.get("packet_sha"):
        out.append("packet_sha does not match the packet at packet_path")
    try:
        if _ts(pkt["built_at"]) > _ts(b["judged_at"]):
            out.append("packet built_at is after judged_at")
    except (KeyError, ValueError):
        out.append("packet built_at missing or not ISO")
    if not b["trades"]:
        if not prices_could_not_look(pkt):
            out.append("trades == [] is refused: the packet shows prices were read, so list the best-ranked candidate trades "
                       "(each with judge_prior); an empty list is allowed only when packet prices are could_not_look")
        elif not b.get("no_trade_reason"):
            out.append("no_trade_reason is required when trades == []")
    return out


def problems(b: dict, universe: set | None = None, legs: set | None = None, packet: dict | None = None,  # inert: universe — retired 2026-11-26, kept positional for callers
             fetches: list[dict] | None = None, analyses: list[dict] | None = None) -> list[str]:
    """``universe`` is retired (any venue-tradable symbol with data); kept positional for callers. ``fetches`` overrides
    reading ``b['fetch_paths']``."""
    if legs is None:
        legs = desk_universe()[1]
    out = [f"missing key {k}" for k in REQUIRED if k not in b]
    if out:
        return out
    if b["schema"] != SCHEMA:
        out.append(f"schema must be {SCHEMA}")
    try:
        jt, ct = _ts(b["judged_at"]), _ts(b["info_cutoff_at"])
    except ValueError:
        return out + ["judged_at / info_cutoff_at must be ISO timestamps"]
    if ct > jt:
        out.append("info_cutoff_at is after judged_at")
    if jt > datetime.now(timezone.utc) + timedelta(seconds=JUDGED_AT_SKEW_S):
        out.append(f"judged_at {b['judged_at']} is ahead of the wall clock by more than {JUDGED_AT_SKEW_S}s "
                   "(stamp it from the clock: date -u)")
    if b["brief_id"] != f"DMB-{jt.strftime('%Y%m%dT%H%MZ')}":
        out.append(f"brief_id must be DMB-{jt.strftime('%Y%m%dT%H%MZ')} (from judged_at)")
    sup = b.get("supersedes")
    if sup is not None and (not re.fullmatch(r"DMB-\d{8}T\d{4}Z", str(sup)) or str(sup) >= str(b["brief_id"])):
        out.append("supersedes must be an EARLIER brief_id (DMB-YYYYMMDDTHHMMZ)")
    if not re.fullmatch(r"[a-z]+-tier", str(b["model"])):
        out.append("model must be a TIER like 'opus-tier', never a model identifier (desk rule 6)")
    sids = set()
    for i, s in enumerate(b["sources"]):
        sids.add(s.get("source_id"))
        if not s.get("content_sha256") or not s.get("retrieved_at"):
            out.append(f"sources[{i}]: content_sha256 and retrieved_at are required")
        elif _ts(s["retrieved_at"]) > jt:
            out.append(f"sources[{i}]: retrieved_at {s['retrieved_at']} is after judged_at (the desk timestamp rule)")

    def cites(obj, tag):
        ids = obj.get("source_ids") or re.findall(r"\bS\d+\b", str(obj.get("basis", "")))
        if not ids:
            out.append(f"{tag}: cites no source_id")
        elif not set(ids) <= sids:
            out.append(f"{tag}: cites unknown source_id(s) {sorted(set(ids) - sids)}")
    cites(b["regime"], "regime")
    for i, x in enumerate(b["tilts"]):
        cites(x, f"tilts[{i}]")
    for i, x in enumerate(b["calendar"]):
        cites(x, f"calendar[{i}]")
        if x.get("class") not in CLASSES:
            out.append(f"calendar[{i}]: class {x.get('class')!r} not in the v1 taxonomy")
    for i, x in enumerate(b["events"]):
        cites(x, f"events[{i}]")
        if x.get("class") not in CLASSES:
            out.append(f"events[{i}]: class {x.get('class')!r} not in the v1 taxonomy")
        if x.get("published_at") and _ts(x["published_at"]) > jt:
            out.append(f"events[{i}]: published_at is after judged_at")
    pkt, why = (packet, None) if packet is not None else load_packet(b)
    out += packet_problems(b, pkt, why)
    if fetches is None:
        fetches = []
        for ref in b.get("fetch_paths") or []:
            try:
                fetches.append(_load_json(ref))
            except (OSError, ValueError) as e:
                out.append(f"fetch_paths {ref}: cannot read ({type(e).__name__})")
    ev, fprobs = evidence(pkt, fetches, jt)
    out += fprobs
    if analyses is None:
        analyses = []
        for ref in b.get("analysis_paths") or []:
            try:
                analyses.append(_load_json(ref))
            except (OSError, ValueError) as e:
                out.append(f"analysis_paths {ref}: cannot read ({type(e).__name__})")
    aids, aprobs = analyses_ok(analyses, pkt, jt)
    out += aprobs
    fids, fcprobs = forecast_problems(b.get("forecasts"), sids, aids, jt)
    out += fcprobs
    for i, t in enumerate(b["trades"]):
        out += trade_problems(t, i, ev, sids)
        bad = set(t.get("forecast_ids") or []) - fids
        if bad:
            out.append(f"trades[{i}]: forecast_ids {sorted(bad)} are not in forecasts[]")
    for i, f in enumerate(b["informs"]):
        if f.get("leg") not in legs:
            out.append(f"informs[{i}]: leg {f.get('leg')!r} is not in config/strategies.yaml")
        if f.get("action") not in ("avoid_new", "size_down", "note"):
            out.append(f"informs[{i}]: action must be avoid_new | size_down | note")
        if not f.get("until") or _ts(f["until"]) <= jt:
            out.append(f"informs[{i}]: until must be after judged_at")
    out += [f"size-shaped key {k} (desk rule 2: no size, ever)" for k in _size_keys(b)]
    tr = b["training"]
    if tr.get("gate_eligible") is not False:
        out.append("training.gate_eligible must be false (advice-only until its own test passes)")
    if not tr.get("label_clean_from"):
        out.append("training.label_clean_from is required (label hygiene: pre-cutoff judgements are not clean teacher labels)")
    return out


def render(b: dict) -> str:
    L = [f"# Desk macro brief {b['brief_id']}", "", f"judged {b['judged_at']} · info cutoff {b['info_cutoff_at']} · {b['model']}", "",
         f"## Regime: {b['regime'].get('call')} (confidence {b['regime'].get('confidence')})", "", str(b["regime"].get("basis", "")), ""]
    if b["trades"]:
        L += ["## Trades (shadow, advice-only)", "", "| symbol | side | entry | stop | tp (p_hit) | horizon | class | expected | review on | catalyst |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for t in b["trades"]:
            p, tx = t["proposal"], taxonomy(t)
            L.append(f"| {p['symbol']} | {p['side']} | {p['entry']['level']} | {p['stop']['level']} | {p['tp']['level']} ({p['tp']['p_hit']}) | "
                     f"{p['horizon_bars']}d | {tx['horizon_class']} | {tx['expected_bars']['lo']}-{tx['expected_bars']['hi']} bars | "
                     f"{tx['review_baseline']} | {t['catalyst']} |")
        for t in b["trades"]:
            m = t.get("management") or {}
            L += ["", f"### {t['proposal']['symbol']} {t['proposal']['side']}: management handoff (for live-trade-review)", "",
                  f"- design: {m.get('design')}", f"- expected path: {m.get('expected_path')}"]
            for k in ("watch_for", "tighten_if", "exit_early_if"):
                for it in m.get(k) or []:
                    ck = it.get("check")
                    L.append(f"- {k}: {it.get('signal')}" + (f" [check {ck['kind']} {ck['level']}]" if ck else ""))
            L += [f"- catalyst timing: {x}" for x in m.get("catalyst_timing") or []]
            L += [f"- do not: {x}" for x in m.get("do_not") or []]
            L.append(f"- thesis invalidated by: {m.get('thesis_invalidated_by')}")
            for it in taxonomy(t)["entry_conditions"]:
                ck = it.get("check")
                L.append(f"- entry condition (still holds?): {it.get('signal')}" + (f" [check {ck['kind']} {ck['level']}]" if ck else ""))
    else:
        L += ["## Trades: none", "", str(b.get("no_trade_reason", ""))]
    if b.get("forecasts"):
        L += ["", "## Own forecasts", "", "| id | target | own (interval) | consensus | own - consensus | method |", "|---|---|---|---|---|---|"]
        for f in b["forecasts"]:
            iv = f.get("interval") or {}
            L.append(f"| {f.get('forecast_id')} | {(f.get('target') or {}).get('kind')}: {(f.get('target') or {}).get('key')} | "
                     f"{f.get('own_point')} ({iv.get('lo')} .. {iv.get('hi')}, {iv.get('level')}) | {f.get('consensus')} | "
                     f"{f.get('own_minus_consensus')} | {f.get('method')} |")
    for name in ("informs", "calendar", "events", "tilts"):
        if b[name]:
            L += ["", f"## {name.capitalize()}", ""] + [f"- {json.dumps(x, sort_keys=True)}" for x in b[name]]
    L += ["", f"Sources: {len(b['sources'])} (see the JSON record; every judgement cites them)."]
    return "\n".join(L) + "\n"


def write(b: dict, out_dir: Path = OUT_DIR, universe: set | None = None, legs: set | None = None,
          packet: dict | None = None, fetches: list[dict] | None = None, analyses: list[dict] | None = None) -> Path:
    probs = problems(b, universe, legs, packet, fetches, analyses)
    if probs:
        raise ValueError("refused:\n  " + "\n  ".join(probs))
    day = _ts(b["judged_at"]).strftime("%Y-%m-%d")
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{day}.json"
    if p.exists():
        head = day_head(out_dir, day)
        if b.get("supersedes") is None or b["supersedes"] != head:
            raise FileExistsError(f"{p} exists: a brief is written once; a same-day correction must carry "
                                  f"`supersedes` = the day's current head brief_id ({head})")
        p = out_dir / f"{day}_{b['brief_id']}.json"
        if p.exists():
            raise FileExistsError(f"{p} exists: a brief is written once")
    body = json.dumps(b, indent=1, sort_keys=False) + "\n"
    p.write_text(body)
    p.with_suffix(".md").write_text(render(b))
    return p


def day_head(out_dir: Path, day: str) -> str | None:
    """The brief_id of the day's CURRENT head: the one brief of that day no other brief of that day supersedes."""
    ids, sup = [], set()
    for f in sorted(out_dir.glob(f"{day}*.json")):
        try:
            x = json.loads(f.read_text())
        except (OSError, ValueError):  # allow-silent: an unreadable file is not a brief
            continue
        if isinstance(x, dict) and x.get("schema") == SCHEMA:
            ids.append(x.get("brief_id"))
            if x.get("supersedes"):
                sup.add(x["supersedes"])
    heads = [i for i in ids if i not in sup]
    return max(heads) if heads else None


# ---- self-test ------------------------------------------------------------------------------------------------------------
GOOD = {
    "schema": SCHEMA, "brief_id": "DMB-20261126T1307Z", "judged_at": "2026-11-26T13:07:00Z", "info_cutoff_at": "2026-11-26T13:00:00Z",
    "model": "opus-tier", "skill_sha": "x", "packet_sha": None, "packet_path": "PKT",
    "sources": [{"source_id": "S1", "kind": "econ_calendar", "ref": "comms/macro/econ_calendar_upcoming.json",
                 "retrieved_at": "2026-11-26T13:01:00Z", "content_sha256": hashlib.sha256(b"x").hexdigest(), "influence": "decisive"}],
    "regime": {"call": "neutral", "axes": {"growth": 0, "inflation": 0, "liquidity": 0, "vol": 0}, "confidence": 0.5, "basis": "S1 shows a quiet week"},
    "tilts": [{"asset": "TLT", "tilt": 1, "horizon_days": 20, "confidence": 0.4, "basis": "S1"}],
    "calendar": [{"event_key": "US_CPI_2026-12-10", "at": "2026-12-10T13:30:00Z", "class": "scheduled.macro.cpi", "source_ids": ["S1"]}],
    "events": [],
    "trades": [{"proposal": {"symbol": "TLT", "venue_class": "etf", "side": "long", "timeframe": "1d", "horizon_bars": 10,
                             "entry": {"type": "limit", "level": 90.0, "good_till_bars": 2}, "stop": {"level": 88.0, "basis": "swing_low"},
                             "tp": {"level": 94.0, "basis": "prior_range_high", "p_hit": 0.35}, "expected_r_net": 0.1, "thesis": "x",
                             "novelty": "unverifiable", "onboarding": "onboarded"},
                "judge_prior": 0.35, "catalyst": "US_CPI_2026-12-10", "invalidation": "10y yield closes above 4.8%",
                "management": {"design": "buy a pullback into a rising SMA20; TP at the prior range high", "expected_path": "toward TP in 3-6 sessions",
                               "watch_for": [{"signal": "CPI 12-10 13:30Z: core > 0.3% m/m weakens the thesis", "source_ids": ["S1"]}],
                               "catalyst_timing": ["2026-12-10T13:30:00Z CPI"], "tighten_if": [],
                               "exit_early_if": [{"signal": "daily close below 88.5", "check": {"kind": "close_below", "level": 88.5}}],
                               "do_not": ["do not trail inside 1 ATR before CPI"], "thesis_invalidated_by": "10y yield closes above 4.8%"}}],
    "forecasts": [{"forecast_id": "F1", "target": {"kind": "release", "key": "US_CPI_2026-12-10", "resolves_at": "2026-12-10T13:30:00Z"},
                   "own_point": 0.28, "interval": {"lo": 0.18, "hi": 0.38, "level": 0.8}, "method": "seasonal_ar_ols_v1 on CPILFESL",
                   "inputs": {"source_ids": ["S1"]}, "consensus": 0.3, "own_minus_consensus": -0.02,
                   "consensus_read_state": "measured", "consensus_source": "S1", "gap_z": -0.02 / (0.2 / (2 * 1.2815515655446004))}],
    "informs": [], "no_trade_reason": None,
    "training": {"train_eligible": True, "gate_eligible": False, "label_clean_from": "2026-06-01"},
}


def _pkt(prices_state: str = "measured", built_at: str = "2026-11-26T13:00:00Z") -> dict:
    syms = {} if prices_state == "could_not_look" else {"TLT": {"read_state": "measured"}, "NVDA": {"read_state": "measured"}}
    trad = {"TLT": {"rostered_on": ["alpaca"], "venue": None},
            "NVDA": {"rostered_on": [], "venue": {"read_state": "measured", "exchange": "alpaca", "tradable": False}}}
    p = {"schema": "desk_macro_packet/1", "packet_id": "DMP-x", "built_at": built_at,
         "parts": {"prices": {"read_state": prices_state, "symbols": syms}, "tradability": {"symbols": trad}}}
    p["packet_sha"] = hashlib.sha256(json.dumps(p, sort_keys=True, default=str).encode()).hexdigest()
    return p


def self_test() -> int:
    uni, legs = {"TLT", "SPY", "BTCUSDT"}, {"claude_desk", "trend_donchian"}
    ok = True
    PKT = _pkt()
    GOOD["packet_sha"] = PKT["packet_sha"]

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("  ok   " if cond else "  FAIL ") + name)

    def bad(fn, pkt=None):
        b = copy.deepcopy(GOOD)
        fn(b)
        return problems(b, uni, legs, pkt or PKT)
    check("a good brief passes", problems(GOOD, uni, legs, PKT) == [])
    _fut = (datetime.now(timezone.utc) + timedelta(seconds=JUDGED_AT_SKEW_S + 600)).strftime("%Y-%m-%dT%H:%M:%SZ")
    check("a judged_at ahead of the wall clock (beyond skew) is refused",
          any("ahead of the wall clock" in x for x in bad(lambda b: b.update(judged_at=_fut, info_cutoff_at="2026-11-26T13:00:00Z"))))
    _near = (datetime.now(timezone.utc) + timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    check("a judged_at within the skew is not refused for the clock",
          not any("ahead of the wall clock" in x for x in bad(lambda b: b.update(judged_at=_near, info_cutoff_at="2026-11-26T13:00:00Z"))))
    check("retrieved_at after judged_at is refused", bad(lambda b: b["sources"][0].update(retrieved_at="2026-11-26T13:30:00Z")))
    check("a model id instead of a tier is refused", bad(lambda b: b.update(model="claude-x-1")))
    check("wrong geometry is refused", bad(lambda b: b["trades"][0]["proposal"]["tp"].update(level=87.0)))
    check("tp beyond the venue cap is refused", bad(lambda b: b["trades"][0]["proposal"]["tp"].update(level=99.5)))
    check("p_hit below the reach floor is refused", bad(lambda b: b["trades"][0]["proposal"]["tp"].update(p_hit=0.05)))
    check("an untradable symbol is refused (venue says not tradable)", bad(lambda b: b["trades"][0]["proposal"].update(symbol="NVDA")))
    check("a symbol with no bars in the packet or a fetch file is refused", bad(lambda b: b["trades"][0]["proposal"].update(symbol="AAPL")))
    check("the wrong venue_class for a rostered symbol is refused", bad(lambda b: b["trades"][0]["proposal"].update(venue_class="perp")))
    fb = {"schema": "desk_macro_fetch/1", "fetch_id": "DMF-x", "retrieved_at": "2026-11-26T13:05:00Z", "packet_sha": PKT["packet_sha"],
          "prices": {"symbols": {"AAPL": {"read_state": "measured"}}},
          "tradability": {"symbols": {"AAPL": {"rostered_on": [], "venue": {"read_state": "measured", "exchange": "alpaca", "tradable": True}}}}}
    fb["fetch_sha"] = hashlib.sha256(json.dumps(fb, sort_keys=True, default=str).encode()).hexdigest()

    def with_fetch(fn, f):
        b = copy.deepcopy(GOOD)
        fn(b)
        return problems(b, uni, legs, PKT, [f])
    check("ANY symbol passes once fetched in-run with bars + a venue 'tradable'",
          with_fetch(lambda b: b["trades"][0]["proposal"].update(symbol="AAPL"), fb) == [])
    late_f = dict(fb, retrieved_at="2026-11-26T13:30:00Z")
    late_f["fetch_sha"] = hashlib.sha256(json.dumps({k: v for k, v in late_f.items() if k != "fetch_sha"}, sort_keys=True, default=str).encode()).hexdigest()
    check("a fetch retrieved after judged_at is refused", with_fetch(lambda b: b["trades"][0]["proposal"].update(symbol="AAPL"), late_f))
    check("a tampered fetch file is refused", with_fetch(lambda b: b["trades"][0]["proposal"].update(symbol="AAPL"), dict(fb, retrieved_at="2026-11-26T13:01:00Z")))
    check("a trade without a management block is refused", bad(lambda b: b["trades"][0].pop("management")))
    check("management without a watch_for item is refused", bad(lambda b: b["trades"][0]["management"].update(watch_for=[])))
    check("an empty exit_early_if list is allowed", not bad(lambda b: b["trades"][0]["management"].update(exit_early_if=[])))
    check("a malformed machine check is refused", bad(lambda b: b["trades"][0]["management"]["exit_early_if"][0].update(check={"kind": "vibes", "level": 1})))
    check("a brief with no own forecast is refused", bad(lambda b: b.update(forecasts=[])))
    check("a forecast resolving before judged_at is refused", bad(lambda b: b["forecasts"][0]["target"].update(resolves_at="2026-11-01T00:00:00Z")))
    check("a point outside its interval is refused", bad(lambda b: b["forecasts"][0].update(own_point=0.5)))
    check("a forecast with no consensus_read_state is refused", bad(lambda b: b["forecasts"][0].pop("consensus_read_state")))
    check("could_not_look consensus needs a reason and nulls", bad(lambda b: b["forecasts"][0].update(consensus_read_state="could_not_look")))
    check("could_not_look consensus with nulls + reason passes", not bad(lambda b: b["forecasts"][0].update(
        consensus_read_state="could_not_look", consensus=None, own_minus_consensus=None, gap_z=None, consensus_reason="searched S1; none published")))
    check("a measured consensus without its source is refused", bad(lambda b: b["forecasts"][0].pop("consensus_source")))
    check("a wrong gap_z is refused", bad(lambda b: b["forecasts"][0].update(gap_z=5.0)))
    check("a wrong own_minus_consensus is refused", bad(lambda b: b["forecasts"][0].update(own_minus_consensus=0.1)))
    check("a forecast citing an unlisted analysis is refused", bad(lambda b: b["forecasts"][0]["inputs"].update(analysis_ref="DMA-x")))
    check("a trade citing an unknown forecast is refused", bad(lambda b: b["trades"][0].update(forecast_ids=["F9"])))
    an = {"schema": "desk_macro_analysis/1", "analysis_id": "DMA-ok", "computed_at": "2026-11-26T13:04:00Z", "packet_sha": PKT["packet_sha"]}
    an["analysis_sha"] = hashlib.sha256(json.dumps(an, sort_keys=True, default=str).encode()).hexdigest()
    b2 = copy.deepcopy(GOOD)
    b2["forecasts"][0]["inputs"] = {"analysis_ref": "DMA-ok"}
    b2["trades"][0]["forecast_ids"] = ["F1"]
    check("a forecast resting on a valid analysis file, cited by its trade, passes", problems(b2, uni, legs, PKT, [], [an]) == [])
    check("a management item citing an unknown source is refused", bad(lambda b: b["trades"][0]["management"]["watch_for"][0].update(source_ids=["S9"])))
    check("a size key is refused", bad(lambda b: b["trades"][0]["proposal"].update(qty=10)))
    check("an uncited judgement is refused", bad(lambda b: b["tilts"][0].update(basis="no citation")))
    check("an unknown taxonomy class is refused", bad(lambda b: b["calendar"][0].update(**{"class": "scheduled.macro.vibes"})))
    check("no trades is refused when the packet read prices, even WITH a reason",
          bad(lambda b: b.update(trades=[], no_trade_reason="quiet day")))
    dead = _pkt("could_not_look")
    check("no trades + reason passes only when packet prices are could_not_look",
          bad(lambda b: b.update(trades=[], no_trade_reason="price API down", packet_sha=dead["packet_sha"]), dead) == [])
    check("no trades without a reason is refused even then",
          bad(lambda b: b.update(trades=[], packet_sha=dead["packet_sha"]), dead))
    check("a packet_sha that does not match the packet is refused", bad(lambda b: b.update(packet_sha="0" * 64)))
    tampered = dict(PKT, parts={"prices": {"read_state": "could_not_look"}})
    check("a packet edited after build is refused", bad(lambda b: None, tampered))
    late = _pkt(built_at="2026-11-26T14:00:00Z")
    check("a packet built after judged_at is refused", bad(lambda b: b.update(packet_sha=late["packet_sha"]), late))
    check("a brief naming no packet is refused", problems(dict(GOOD, packet_path=None), uni, legs))
    check("an unknown leg in informs is refused", bad(lambda b: b["informs"].append({"leg": "nope", "action": "note", "until": "2026-11-27T00:00:00Z"})))
    check("gate_eligible true is refused", bad(lambda b: b["training"].update(gate_eligible=True)))
    with tempfile.TemporaryDirectory() as td:
        p = write(copy.deepcopy(GOOD), Path(td), uni, legs, PKT)
        check("write creates json + md", p.exists() and (Path(td) / "2026-11-26.md").exists())
        try:
            write(copy.deepcopy(GOOD), Path(td), uni, legs, PKT)
            check("write-once: a second write is refused", False)
        except FileExistsError:
            check("write-once: a second write is refused", True)
        fix = copy.deepcopy(GOOD)
        fix.update(brief_id="DMB-20261126T1407Z", judged_at="2026-11-26T14:07:00Z", supersedes="DMB-20261126T1307Z")
        p2 = write(fix, Path(td), uni, legs, PKT)
        check("a same-day correction superseding the head is written beside it",
              p2.name == "2026-11-26_DMB-20261126T1407Z.json" and day_head(Path(td), "2026-11-26") == "DMB-20261126T1407Z")
        stale = copy.deepcopy(GOOD)
        stale.update(brief_id="DMB-20261126T1507Z", judged_at="2026-11-26T15:07:00Z", supersedes="DMB-20261126T1307Z")
        try:
            write(stale, Path(td), uni, legs, PKT)
            check("a correction superseding a NON-head brief is refused", False)
        except FileExistsError:
            check("a correction superseding a NON-head brief is refused", True)
    tx = taxonomy(GOOD["trades"][0])
    check("taxonomy: a 10-bar trade is a swing, reviewed on 1d", tx["horizon_class"] == "swing" and tx["review_baseline"] == "1d")
    check("taxonomy: tactical <= 3 bars on 4h, position >= 11 with a weekly re-read",
          taxonomy({"proposal": {"horizon_bars": 2}})["review_baseline"] == "4h"
          and taxonomy({"proposal": {"horizon_bars": 20}})["thesis_reread"] == "1w")
    check("a valid review block is accepted", not bad(lambda b: b["trades"][0].update(review={
        "baseline_timeframe": "1w", "expected_bars": {"lo": 2, "hi": 8},
        "entry_conditions": [{"signal": "close above SMA20", "check": {"kind": "close_above", "level": 90}}]})))
    check("review.expected_bars beyond good_till + horizon is refused",
          bad(lambda b: b["trades"][0].update(review={"expected_bars": {"lo": 1, "hi": 999}})))
    check("a review baseline finer than the class's is refused",
          bad(lambda b: b["trades"][0].update(review={"baseline_timeframe": "4h"})))
    real_legs = desk_universe()[1]
    check("the real roster loads (informs[] legs)", "claude_desk" in real_legs)
    print("SELF-TEST " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


#: DESK-DIRECT-DISPATCH (operator 2026-12-06: "no trade from the desk ops should be pushed through the repo"): ``write --direct``
#: POSTs the brief to the ops channel's ``desk-dispatch`` action instead of writing comms/desk/macro for a PR. The env proxy
#: injects X-Work-Store-Token on every request to this host. The VM re-validates with problems() and the live trader runs
#: desk_intake on it within seconds (src/runtime/desk_direct.py). The repo copy is then a LOG only (commit it later).
OPS_URL = "https://ict-bot.duckdns.org/api/bot/ops/actions"


def direct_body(b: dict, session: str) -> dict:
    """The ops-channel call for one brief: the brief plus every file it cites (packet, fetches, analyses), read locally."""
    refs = [b.get("packet_path")] + list(b.get("fetch_paths") or []) + list(b.get("analysis_paths") or [])
    files = {str(r): _load_json(str(r)) for r in refs if r}
    return {"action": "desk-dispatch", "session": session,
            "reason": f"desk macro brief {b.get('brief_id')} dispatched direct to the VM (DESK-DIRECT-DISPATCH)",
            "params": {"kind": "macro_brief", "brief": b, "files": files}}


def post_direct(body: dict, url: str = OPS_URL, timeout: int = 60) -> dict:
    """POST one call to the ops channel; the answer (job record or the refusal) as a dict. Never raises on HTTP errors."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"status": r.status, **json.loads(r.read().decode() or "{}")}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "detail": e.read().decode()[:2000]}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"status": None, "detail": f"{type(e).__name__}: {e}"[:400]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", choices=("validate", "write"))
    ap.add_argument("brief", nargs="?")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--direct", action="store_true",
                    help="dispatch straight to the VM through the ops channel (no repo in the trade path); "
                         "the local comms/desk/macro copy is still written, as the log to commit later")
    ap.add_argument("--session", default="desk-ops", help="who is calling (the ops channel records it)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not (a.cmd and a.brief):
        ap.error("validate|write BRIEF.json, or --self-test")
    b = json.loads(Path(a.brief).read_text())
    if a.cmd == "validate":
        probs = problems(b)
        print("OK" if not probs else "REFUSED:\n  " + "\n  ".join(probs))
        return 0 if not probs else 1
    try:
        print(write(b, Path(a.out_dir)))
    except (ValueError, FileExistsError) as e:
        print(e)
        return 1
    if a.direct:
        res = post_direct(direct_body(b, a.session))
        print(json.dumps(res, default=str))
        if res.get("status") not in (200, 202) or not res.get("job_id"):
            print("DIRECT DISPATCH FAILED: the brief is written locally but has NOT reached the VM. Retry --direct "
                  "(idempotent per brief_id), or commit the brief for the repo path as the fallback.")
            return 1
        print(f"dispatched: ops job {res['job_id']} -- read it: GET https://ict-bot.duckdns.org/api/bot/ops/jobs/{res['job_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
