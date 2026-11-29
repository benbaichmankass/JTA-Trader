#!/usr/bin/env python3
# wiring: research/queue/RQ-20261129-6602-03.yaml (run.command, via research-script-run.yml); --self-test in CI-free use. Row ML-BUILD-RUNNER-ARMS-20261129 (lane of Manager Session 2026-11-28f).
"""D9 (Whippet) LIMIT ENTRY THROUGH THE FILL MODEL -- Tier-1 research tooling; no order, no config, no served model.

Plan node P2-PR1125-D9-limit-entry-through-fill-model: f1a0-21 (lim_paired) graded a post-only limit 0.5 ATR / 4 h against market entry on
EXACTLY the refit's market-entry decisions, with the fill decided from 1h kline bars (a bar must trade 1 bp THROUGH the limit). Four such reads
were INDETERMINATE because the answer depends on the queue ahead of the order, which bars cannot show. ``fill_model.py`` (row MLP-D9-WHIPPET)
decides a resting order's fill from Bybit's own trade prints with ONE parameter, kappa = queue ahead in units of u (the median per-minute
volume of the aggressor side that hits the order over the prior 60 minutes). This module re-runs the SAME paired design with that fill rule.

What it reuses and what it adds:
  * the market-entry decisions: ``ml_entry_fix_arms.run_arm(..., "lim_paired")`` is run unchanged; a module-level sink (``DECISION_SINK``,
    default None, so the existing arm is byte-identical) hands this module the market arm's taken rows per fold;
  * per decision and per kappa: the limit L = bar t+1 open -/+ LIM_K x ATR14, resting LIM_W hours from that open; the fill time comes from
    ``fill_model.first_fill_q`` on the symbol-day prints (kappa = 0 optimistic .. inf strict); the fill bar is the 1h bar containing the fill
    time, and the outcome is the fix-arms lim_labels bracket arithmetic (SL / TP from the limit, the fill bar's target side never counts, maker fee
    on entry, taker + half slippage on exit, funding by window) -- the same formulas, so kappa = inf reproduces the bar-based strict read up to
    the fill rule;
  * an UNFILLED order is 0 R (the missed-fill cost is counted: the decision stays in the denominator), as in lim_paired;
  * decisions whose prints cannot be read (a day file missing, no hitting-side volume to set u) are reported as UNREADABLE and dropped from
    BOTH arms; they are never scored 0 R. A symbol-day is fetched, used and deleted, never kept.

REGISTERED RULE (research/queue unit; fixed before any run). Per kappa on the readable decisions: arm vs market, paired, ``M.arm_diff`` (week-clustered
se). holds(k) iff n >= MIN_N AND delta >= MIN_DELTA_R AND t >= MIN_T, AND the same bar holds against the matched-random control (the market outcomes thinned at random to the arm's fill rate, 100 draws). PASS iff holds at EVERY grid kappa (robust: the claim survives any queue);
FAIL iff at kappa = 0 (the optimistic end) n >= MIN_N and delta + MIN_T x se < MIN_DELTA_R (no queue assumption rescues it); otherwise INDETERMINATE
and the verdict names kappa* (the largest grid kappa before the first failure), the one measurement (our real queue position) that would settle it.

    python3 scripts/research/ml_entry_limit_fillmodel.py --fetch --cache /tmp/ml_entry_klines --prints-cache /tmp/bybit_prints --unit U --out OUT
    python3 scripts/research/ml_entry_limit_fillmodel.py --self-test
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "research")]
import desk_maker_fills as DMF  # noqa: E402
import fill_model as FM  # noqa: E402
import ml_decision_entry as M  # noqa: E402
import ml_entry_fix_arms as FA  # noqa: E402

RULE_ID = "RULE-ML-ENTRY-FILLMODEL-20261129"
KAPPAS = FM.KAPPAS
MIN_N, MIN_DELTA_R, MIN_T = 3000, 0.02, 2.0
DRAWS = 100          # matched-random thinning draws (research-queue-design-fields-guard minimum)
CONTROL_SEED = 20261129
MAX_DAY_CACHE = 4
SAMPLE_SEED = 20261129
SAMPLE_N = 5000   # registered uniform random sample of the refit's market decisions (a full read is ~70,000 decisions = most symbol-days of 60 perps x 5 years)


def parse_sized_fast(raw_csv: bytes) -> FM.SizedPrints:
    """``fill_model.parse_sized`` with pandas (a busy day is > 1M prints; the python line loop would not fit the runner's time cap).
    Same fields, same RPI drop, same stable sort by time -- asserted equal on a synthetic day in --self-test."""
    import io
    d = pd.read_csv(io.BytesIO(raw_csv), usecols=lambda c: c in ("timestamp", "side", "price", "size", "RPI"))
    n_rpi = 0
    if "RPI" in d.columns:
        keep = d["RPI"].astype(str).str.strip().isin(["", "0", "nan", "0.0"]) | d["RPI"].isna()
        n_rpi = int((~keep).sum())
        d = d[keep]
    ts = d["timestamp"].to_numpy(float)
    o = np.argsort(ts, kind="stable")
    return FM.SizedPrints(ts[o], d["price"].to_numpy(float)[o], (d["side"].to_numpy() == "Buy")[o], d["size"].to_numpy(float)[o], n_rpi)


def _kline_arrays(cache: Path, sym: str) -> dict:
    """One symbol's regridded 1h arrays and ATR14, built exactly as ``ml_entry_fix_arms.lim_labels`` builds them."""
    df = M.regrid_hourly(pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True))
    o, h, lo, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
    atr = pd.Series(tr).rolling(M.ATR_N, min_periods=M.ATR_N).mean().to_numpy()
    t_ns = df["ts"].to_numpy().astype("datetime64[ns]").astype("int64")
    return {"o": o, "h": h, "lo": lo, "c": c, "atr": atr, "t_ns": t_ns, "index": pd.Index(t_ns)}


def _merge_prints(parts: list) -> FM.SizedPrints:
    return FM.SizedPrints(np.concatenate([p.ts for p in parts]), np.concatenate([p.price for p in parts]),
                          np.concatenate([p.is_buy for p in parts]), np.concatenate([p.size for p in parts]), sum(p.n_rpi_dropped for p in parts))


class PrintStore:
    """Symbol-day prints, fetched on demand with a tiny LRU (decisions are processed in (symbol, ts) order); a day that cannot be read raises."""

    def __init__(self, cache: Path | None, fetch=DMF.fetch_day):
        self.cache, self.fetch, self.lru, self.fetched, self.failed = cache, fetch, {}, 0, {}

    def day(self, sym: str, d: date) -> FM.SizedPrints:
        k = (sym, d)
        if k in self.failed:
            raise RuntimeError(self.failed[k])
        if k not in self.lru:
            try:
                self.lru[k] = parse_sized_fast(self.fetch(sym, d, self.cache))
                self.fetched += 1
            except Exception as exc:  # noqa: BLE001 -- recorded and re-raised per decision as unreadable  # allow-silent: counted in n_unreadable with the cell error
                self.failed[k] = str(exc)[:200]
                raise RuntimeError(self.failed[k]) from exc
            finally:
                if self.cache is not None:
                    fp = Path(self.cache) / f"{sym}{d.isoformat()}.csv.gz"
                    if fp.exists():
                        fp.unlink()
            while len(self.lru) > MAX_DAY_CACHE:
                self.lru.pop(next(iter(self.lru)))
        return self.lru[k]

    def window(self, sym: str, t0: float, t1: float, lookback: float = FM.LOOKBACK_S) -> FM.SizedPrints:
        d0 = datetime.fromtimestamp(t0 - lookback, tz=timezone.utc).date()
        d1 = datetime.fromtimestamp(t1, tz=timezone.utc).date()
        parts, d = [], d0
        while d <= d1:
            parts.append(self.day(sym, d))
            d += timedelta(days=1)
        return _merge_prints(parts) if len(parts) > 1 else parts[0]


def limit_outcome(ka: dict, idx: int, side: int, lim: float, jf: int, slip_bps: float, fund_bps: float) -> tuple[float, float, float, int]:
    """The filled branch of ``lim_labels`` for ONE decision: limit ``lim`` filled on bar idx+jf. Returns (net, gross, cost, reason)."""
    H = M.HORIZON_H
    fb = idx + jf
    win = fb + np.arange(0, H)
    if win[-1] >= len(ka["o"]):
        raise IndexError("outcome window runs past the klines")
    Ob, Hh, Lb, Cb = (ka[k][win][None, :].copy() for k in ("o", "h", "lo", "c"))
    Ob[0, 0] = lim
    if side > 0:
        Hh[0, 0] = lim            # no target credit on the fill bar
    else:
        Lb[0, 0] = lim
    a = ka["atr"][idx]
    px, j, rs = M.bracket_outcome(Ob, Hh, Lb, Cb, np.array([lim]), np.array([a]), side, sl_atr=FA.SL_XWIDE, tp_atr=FA.TP_XWIDE)
    risk = FA.SL_XWIDE * a
    g = float(side * (px[0] - lim) / risk)
    per_r = ((abs(lim) + abs(px[0])) / 2.0) / risk
    from src.runtime.execution_costs import FUNDING_WINDOW_HOURS
    w = FUNDING_WINDOW_HOURS * 3600.0
    t_in, t_out = ka["t_ns"][fb] / 1e9, ka["t_ns"][fb + int(j[0]) - 1] / 1e9 + 3600.0
    nwin = np.floor(t_out / w) - np.floor(t_in / w)
    cst = float(per_r * (FA.MAKER_BPS + FA.TAKER_BPS + slip_bps / 2.0 + fund_bps * nwin) / 1e4)
    return g - cst, g, cst, int(rs[0])


def replay_decision(ka: dict, prints_for, idx: int, side: int, kappas=KAPPAS, k_atr: float = FA.LIM_K, lw: int = FA.LIM_W,
                    slip_bps: float = 3.0, fund_bps: float = 1.0) -> dict | None:
    """Per kappa net R of a post-only limit on the decision at kline index ``idx``; None when unreadable (no prints / no hitting-side volume).

    The order rests from bar idx+1's open T for ``lw`` hours; limit = bar idx+1 open -/+ k x ATR14; the fill time is first_fill_q over (T, T+lw h]."""
    a = ka["atr"][idx]
    T = ka["t_ns"][idx + 1] / 1e9
    p0 = ka["o"][idx + 1]
    lim = p0 - side * k_atr * a
    p = prints_for(T, T + lw * 3600.0)
    tick = DMF.infer_tick(p.price)
    u = FM.unit_volume(p, T, side > 0)
    if u is None:
        return None
    out = {}
    for kap in kappas:
        tf = FM.first_fill_q(p, T, T + lw * 3600.0, lim, tick, side > 0, kap * u if np.isfinite(kap) else float("inf"))
        if tf is None:
            out[kap] = {"filled": False, "net": 0.0}
            continue
        jf = int(min(lw, max(1, np.floor((tf - T) / 3600.0) + 1)))
        net, g, c, rs = limit_outcome(ka, idx, side, lim, jf, slip_bps, fund_bps)
        out[kap] = {"filled": True, "net": net, "reason": rs}
    return out


def grade(rows: pd.DataFrame, kappas=KAPPAS) -> dict:
    """The registered rule on a frame of readable decisions: columns ts, market (net R), and net_<kappa> per grid kappa."""
    per = []
    for kap in kappas:
        key = "inf" if not np.isfinite(kap) else str(kap)
        arm = pd.DataFrame({"net_r": rows[f"net_{key}"].to_numpy(), "ts": rows["ts"].to_numpy()})
        mk = pd.DataFrame({"net_r": rows["market"].to_numpy(), "ts": rows["ts"].to_numpy()})
        d = M.arm_diff(arm, mk)
        d["kappa"], d["fill_rate"] = key, float(rows[f"filled_{key}"].mean()) if len(rows) else None
        # matched-random control (as f1a0-21): the same decisions' MARKET outcomes thinned at random to the arm's fill rate, DRAWS draws
        rng = np.random.default_rng(CONTROL_SEED)
        fill = d["fill_rate"] or 0.0
        ctl = pd.concat([mk.assign(net_r=np.where(rng.random(len(mk)) < fill, mk["net_r"].to_numpy(), 0.0)) for _ in range(DRAWS)], ignore_index=True)
        # the arm is repeated DRAWS times so both sides carry the same weight in the week-clustered se
        vc = M.arm_diff(pd.concat([arm] * DRAWS, ignore_index=True), ctl)
        d["vs_random"] = {"delta": vc["delta"], "t": vc["t"], "draws": DRAWS}
        d["holds"] = bool(d["delta"] is not None and d["n_a"] >= MIN_N and d["delta"] >= MIN_DELTA_R and (d["t"] or 0) >= MIN_T
                          and vc["delta"] is not None and vc["delta"] >= MIN_DELTA_R and (vc["t"] or 0) >= MIN_T)
        per.append(d)
    p0 = per[0]
    if per and all(x["holds"] for x in per):
        return {"verdict": "pass", "kappa_star": "inf", "per_kappa": per,
                "why": f"limit entry beats market by >= {MIN_DELTA_R} R (t >= {MIN_T}) at EVERY queue assumption, strict included"}
    if p0["delta"] is not None and p0["n_a"] >= MIN_N and p0["se_week_clustered"] is not None and p0["delta"] + MIN_T * p0["se_week_clustered"] < MIN_DELTA_R:
        return {"verdict": "fail", "kappa_star": None, "per_kappa": per,
                "why": f"even with an empty queue (kappa 0) delta {p0['delta']:+.4f} R + {MIN_T} se < {MIN_DELTA_R}: no queue assumption rescues the limit entry"}
    star = None
    if p0["holds"]:
        for x in per:
            if not x["holds"]:
                break
            star = x["kappa"]
    n0 = p0["n_a"]
    why = (f"queue-dependent: holds up to kappa {star} (in u), fails beyond; the real queue position of our first post-only fills settles it" if star is not None
           else f"indeterminate: n {n0} (< {MIN_N}) or the kappa-0 interval straddles the bar")
    return {"verdict": "indeterminate", "kappa_star": star, "per_kappa": per, "why": why}


def run(a) -> int:
    from datetime import date as _d

    import ml_entry_retrain as R
    cache, out = Path(a.cache), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    fetch_report = R.fetch_through(cache, M.universe(), R.plan(_d.fromisoformat(a.run_date))) if a.fetch else None
    data_fp = FA.cache_fingerprint(cache, M.universe(), fetch_report)
    tab, alt = FA.build(cache, "lim_paired")
    FA.DECISION_SINK = []
    FA.run_arm(tab, "lim_paired", alt, folds_lim=a.folds)
    mk = pd.concat(FA.DECISION_SINK, ignore_index=True)
    FA.DECISION_SINK = None
    mk["ts"] = pd.to_datetime(mk["ts"], utc=True)
    n_population = len(mk)
    if a.sample:
        mk = mk.sample(n=min(a.sample, len(mk)), random_state=SAMPLE_SEED).sort_values(["symbol", "ts"])
    if a.max_decisions:
        mk = mk.sort_values(["symbol", "ts"]).iloc[:: max(1, len(mk) // a.max_decisions)].head(a.max_decisions)
    from src.runtime.execution_costs import resolve_cost_policy
    slip_bps, fund_bps = resolve_cost_policy("BTCUSDT")
    store = PrintStore(Path(a.prints_cache) if a.prints_cache else None)
    recs, unreadable, ka_by = [], [], {}
    for sym, g in mk.sort_values(["symbol", "ts"]).groupby("symbol", sort=True):
        try:
            ka = ka_by.setdefault(sym, _kline_arrays(cache, sym))
        except Exception as exc:  # noqa: BLE001 -- recorded as unreadable  # allow-silent: counted in n_unreadable with the error text
            unreadable += [{"symbol": sym, "ts": str(t), "why": f"klines: {str(exc)[:80]}"} for t in g.ts]
            continue
        for r in g.itertuples(index=False):
            try:
                ix = int(ka["index"].get_loc(int(pd.Timestamp(r.ts).value)))
                side = 1 if r.side == "long" else -1
                res = replay_decision(ka, lambda t0_, t1_, s=sym: store.window(s, t0_, t1_), ix, side, KAPPAS, slip_bps=slip_bps, fund_bps=fund_bps)
            except Exception as exc:  # noqa: BLE001 -- recorded as unreadable, never scored 0 R  # allow-silent: counted in n_unreadable with the error text
                unreadable.append({"symbol": sym, "ts": str(r.ts), "why": str(exc)[:80]})
                continue
            if res is None:
                unreadable.append({"symbol": sym, "ts": str(r.ts), "why": "no hitting-side volume in the prior 60 min"})
                continue
            row = {"symbol": sym, "ts": r.ts, "market": float(r.net_r)}
            for kap, v in res.items():
                key = "inf" if not np.isfinite(kap) else str(kap)
                row[f"net_{key}"], row[f"filled_{key}"] = v["net"], v["filled"]
            recs.append(row)
        print(f"[fillmodel] {sym}: {len(g)} decisions, readable so far {len(recs)}, unreadable {len(unreadable)}, days fetched {store.fetched}", flush=True)
    rows = pd.DataFrame(recs)
    if rows.empty:
        res = {"verdict": "indeterminate", "kappa_star": None, "per_kappa": [], "why": "no readable decision (all unreadable)"}
    else:
        res = grade(rows)
    state = "measured" if len(rows) else "producer_failed"
    pop = (f"the registered recipe's market-entry decisions (ml_entry_fix_arms lim_paired, per dev fold {M.DEV_FOLDS[0]}..{M.HOLDOUT_START}, 60-perp frozen "
           f"universe), {n_population} decisions" + (f", a uniform random sample of {len(mk)} (seed {SAMPLE_SEED})" if a.sample else "") + f", of which {len(rows)} readable on Bybit prints ({len(unreadable)} unreadable, dropped from both arms); limit "
           f"{FA.LIM_K} ATR14 / {FA.LIM_W} h, SL {FA.SL_XWIDE} / TP {FA.TP_XWIDE}, maker entry fee; fill by fill_model.first_fill_q over kappa grid {list(KAPPAS)}"
           + (f"; DIAGNOSTIC first {a.folds} folds only" if a.folds else "") + (f"; DIAGNOSTIC subsample {a.max_decisions}" if a.max_decisions else ""))
    diag = bool(a.folds or a.max_decisions)
    verdict = "indeterminate" if diag else res["verdict"]
    meas = {"kappa_star": res["kappa_star"], "per_kappa": res["per_kappa"], "n_population": int(n_population), "n_decisions": int(len(mk)), "n_readable": int(len(rows)),
            "n_unreadable": len(unreadable), "unreadable_head": unreadable[:20], "days_fetched": store.fetched, "days_failed": len(store.failed)}
    (out / "summary.json").write_text(json.dumps({"schema": "ml_entry_limit_fillmodel/1", "unit": a.unit, "rule_id": RULE_ID, "population": pop,
                                                 "elapsed_s": round(time.time() - t0), "git_sha": M._git_sha()} | meas | {"verdict": res["verdict"], "why": res["why"]},
                                                indent=1, default=str) + "\n")
    vj = {"verdict": verdict, "read_state": state, "n": int(len(rows)), "note": res["why"], "population": pop, "rule_id": RULE_ID,
          "rule": {"min_n": MIN_N, "min_delta_r": MIN_DELTA_R, "min_t": MIN_T, "kappas": [("inf" if not np.isfinite(k) else k) for k in KAPPAS]},
          "data_window": {"klines_cache_sha256": data_fp["sha256"], "n_symbols": data_fp["n_symbols"], "missing_archives": data_fp["missing_archives"]},
          "measurement": meas}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": verdict, "why": res["why"]}), flush=True)
    return 0


def _self_test() -> int:
    fails = []

    def check(name, cond):
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    # grade(): robust -> pass; dead at kappa 0 -> fail; queue-dependent -> indeterminate with kappa*; thin -> indeterminate
    rng = np.random.default_rng(0)
    n = 4000
    ts = pd.Timestamp("2022-01-03", tz="UTC") + pd.to_timedelta(rng.integers(0, 3 * 365 * 24, n), unit="h")
    mkt = rng.normal(0.0, 1.0, n)

    def frame(gain_by_kappa):
        d = {"ts": ts, "market": mkt}
        for kap in KAPPAS:
            key = "inf" if not np.isfinite(kap) else str(kap)
            d[f"net_{key}"] = mkt + gain_by_kappa(kap) + rng.normal(0, 0.02, n)
            d[f"filled_{key}"] = rng.random(n) < 0.5
        return pd.DataFrame(d)
    check("grade: a uniform +0.1 R gain at every kappa is a PASS", grade(frame(lambda k: 0.1))["verdict"] == "pass")
    check("grade: a loss at every kappa is a FAIL (kappa 0 interval below the bar)", grade(frame(lambda k: -0.1))["verdict"] == "fail")
    g = grade(frame(lambda k: 0.1 if (np.isfinite(k) and k <= 0.25) else -0.1))
    check("grade: a gain only up to kappa 0.25 is INDETERMINATE naming kappa* 0.25", g["verdict"] == "indeterminate" and g["kappa_star"] == "0.25")
    thin = frame(lambda k: 0.1).head(500)
    check("grade: under MIN_N is never a pass", grade(thin)["verdict"] != "pass")
    # limit_outcome(): a long filled at the limit that never reaches the stop or target ends on the time exit with the maker fee priced in
    N = 200
    px = np.full(N, 100.0)
    ka = {"o": px.copy(), "h": px + 0.1, "lo": px - 0.1, "c": px.copy(), "atr": np.full(N, 1.0), "t_ns": (np.arange(N) * 3600 * 10**9).astype("int64")}
    net, gross, cst, rs = limit_outcome(ka, 10, 1, 99.5, 1, 3.0, 1.0)
    check("limit_outcome: flat path ends on the time exit (reason 0), gross = (100 - 99.5) / (SL x ATR) and cost > 0",
          rs == 0 and abs(gross - 0.5 / FA.SL_XWIDE) < 1e-9 and cst > 0 and abs(net - (gross - cst)) < 1e-12)
    # parse_sized_fast == parse_sized on a day with an RPI print and unsorted rows
    raw = (b"timestamp,symbol,side,size,price,tickDirection,trdMatchID,grossValue,homeNotional,foreignNotional,RPI\n"
           b"1700000002.5,X,Sell,2.0,100.1,ZeroMinusTick,a,1,1,1,0\n1700000001.0,X,Buy,1.0,100.0,PlusTick,b,1,1,1,0\n1700000003.0,X,Buy,9.0,99.0,PlusTick,c,1,1,1,1\n")
    pa, pb = FM.parse_sized(raw), parse_sized_fast(raw)
    check("parse_sized_fast matches parse_sized (order, side, size, price, RPI dropped)",
          np.array_equal(pa.ts, pb.ts) and np.array_equal(pa.price, pb.price) and np.array_equal(pa.is_buy, pb.is_buy) and np.array_equal(pa.size, pb.size)
          and pa.n_rpi_dropped == pb.n_rpi_dropped == 1)
    # PrintStore: a missing day is an error (-> unreadable), never an empty print set; the cache file is removed
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        def fake(*_args):
            raise RuntimeError("404")
        st = PrintStore(Path(td), fetch=fake)
        try:
            st.day("X", date(2025, 1, 1))
            ok = False
        except RuntimeError:
            ok = True
        check("PrintStore: a missing day raises (unreadable), it is not an empty set", ok and st.fetched == 0)
    # replay_decision on synthetic prints: kappa 0 fills no later than kappa inf, fill is monotone non-increasing in kappa
    sp = FM._synthetic(1, n=60000)
    base_ts = datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp()
    sp.ts = sp.ts + base_ts
    ka2 = {"o": px.copy(), "h": px + 0.1, "lo": px - 0.1, "c": px.copy(), "atr": np.full(N, 0.02), "t_ns": ((base_ts + np.arange(N) * 3600) * 1e9).astype("int64")}
    ka2["o"][:] = float(sp.price[int(60000 * 0.2)])
    res = replay_decision(ka2, lambda a_, b_: sp, 5, 1, KAPPAS, slip_bps=3.0, fund_bps=1.0)
    check("replay_decision: returns one entry per kappa", res is not None and set(res) == set(KAPPAS))
    if res is not None:
        fl = [res[k]["filled"] for k in KAPPAS]
        check("replay_decision: fill is monotone non-increasing in kappa", all(fl[i] >= fl[i + 1] for i in range(len(fl) - 1)))
    print(f"{len(fails)} failure(s)" if fails else "self-test ok")
    return 1 if fails else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="/tmp/ml_entry_klines")
    ap.add_argument("--prints-cache", default="/tmp/bybit_prints")
    ap.add_argument("--out", default="/tmp/ml_entry_limit_fillmodel")
    ap.add_argument("--unit", default="")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--run-date", default="2026-11-22")
    ap.add_argument("--folds", type=int, default=None, help="diagnostic only: first N dev folds (verdict forced to indeterminate)")
    ap.add_argument("--sample", type=int, default=0, help=f"REGISTERED: uniform random sample of N market decisions (seed {SAMPLE_SEED}; the unit uses {SAMPLE_N})")
    ap.add_argument("--max-decisions", dest="max_decisions", type=int, default=0, help="diagnostic only: evenly subsample N decisions (verdict forced to indeterminate)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
