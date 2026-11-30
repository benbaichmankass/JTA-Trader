#!/usr/bin/env python3
# wiring: manual-only - RESEARCH-EDGE unit RQ-20261101-58e4-06 (direction-agnostic movement capture). Reuses edge_portfolio_discovery metrics and regime_robustness.
"""Predict the SIZE of the next day's move, trade it BOTH ways (two-sided stop brackets around the predicted range). No direction view.

Forecast : R_hat(D) = EWMA(lambda 0.94) of the realised daily range r=(H-L)/O over days < D (causal). It is the baseline any ML vol head must beat.
           Predictability is REPORTED per calendar year (Spearman of R_hat vs realised range, pooled over symbol-days).
Levels   : at 00:00 UTC of day D, U = O(1+a*R_hat), L = O(1-a*R_hat). First touch opens the trade, the other side is cancelled. One trade per symbol-day.
  breakout: trade WITH the touch (long at U, short at L). fade: trade AGAINST it (short at U, long at L).
  TP = entry +/- b*R_hat*O (a real predicted-range target), SL = entry -/+ c*R_hat*O, otherwise exit at the day's last close.
Fills   : 1h bars. Entry bar: stop checked first, TP not credited (pessimistic). Both levels touched in one bar: counted as a stop loss (-c*R_hat), split evenly across sides.
Costs   : round trip 11 bps fee + 3 bps slippage = 14 bps per trade, all taker (stress 2x). Fixed notional 1/N per symbol (NO sizing work); returns are fractions of capital.
Selection: the config with the highest net Sharpe among the 8 is the only one graded, deflated at N=8.
"""

import argparse
import json
import pickle
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import edge_portfolio_discovery as D
import regime_robustness as RR


def spearmanr(x, y):
    return (pd.Series(np.asarray(x)).rank().corr(pd.Series(np.asarray(y)).rank()),)


UNIVERSE = [
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "ADAUSDT",
    "DOGEUSDT",
    "LTCUSDT",
    "LINKUSDT",
    "BCHUSDT",
    "SOLUSDT",
]
CFG = {
    "BO1": dict(mode="bo", a=0.4, b=0.6, c=0.4),
    "BO2": dict(mode="bo", a=0.6, b=0.8, c=0.5),
    "BO3": dict(mode="bo", a=0.4, b=1.0, c=0.5),
    "FD1": dict(mode="fd", a=0.5, b=0.5, c=0.5),
    "FD2": dict(mode="fd", a=0.7, b=0.7, c=0.5),
    "FD3": dict(mode="fd", a=0.35, b=0.35, c=0.35),
    "BO1g": dict(mode="bo", a=0.4, b=0.6, c=0.4, gate=True),
    "FD1g": dict(mode="fd", a=0.5, b=0.5, c=0.5, gate=True),
}
#: ATTEMPT-3 grid (lane orphans-legs 2026-11-13, unit RQ-20261113-62e3-04), picked by --grid time_exit. ONE factor: the exit. Same
#: entries as BO1 / FD1 / BO1g / FD1g (same a, same range gate), NO target and NO stop: hold from the first touch to the day's last
#: close. It measures the post-touch drift itself, which the TP/SL geometry can only monetise if it exists. Both levels touched in one
#: bar: the WORSE of the two directions' time-exit returns (pessimistic). The default grid is CFG, unchanged.
CFG_TIME = {
    "BO1t": dict(mode="bo", a=0.4, exit="time"),
    "FD1t": dict(mode="fd", a=0.5, exit="time"),
    "BO1gt": dict(mode="bo", a=0.4, exit="time", gate=True),
    "FD1gt": dict(mode="fd", a=0.5, exit="time", gate=True),
}
#: ATTEMPT-4 grid (lane ML-PRIMARY 2026-11-28, unit RQ-20261128-f1a5-03), picked by --grid session. ONE factor vs CFG_TIME: the
#: ANCHOR. The bracket is set at the open of the 13:00 UTC bar (the US-open window where crypto volume and volatility peak and
#: intraday momentum is reported) instead of 00:00 UTC, scanned over bars 13..23, with the predicted daily range scaled to the
#: 11 remaining hours (rh * sqrt(11/24)) so `a` keeps the same meaning. Exit, entries, cost and gate as CFG_TIME.
CFG_SESSION = {
    "BO1s": dict(mode="bo", a=0.4, exit="time", anchor_hour=13),
    "FD1s": dict(mode="fd", a=0.5, exit="time", anchor_hour=13),
}
GRIDS = {"base": CFG, "time_exit": CFG_TIME, "session": CFG_SESSION}
LAM, RT_BPS = 0.94, 14.0


def sim_day(o, h, lo, c, rh, cfg):
    k = cfg.get("anchor_hour")
    if k:  # attempt-4 opt-in: start the day at bar k (hourly bars, index = UTC hour); range scaled to the hours left
        o, h, lo, c = o[k:], h[k:], lo[k:], c[k:]
        if not len(o):
            return None
        rh = rh * float(np.sqrt(len(o) / 24.0))
    px0 = o[0]
    U, Lv = px0 * (1 + cfg["a"] * rh), px0 * (1 - cfg["a"] * rh)
    for i in range(len(o)):
        up, dn = h[i] >= U, lo[i] <= Lv
        if not up and not dn:
            continue
        if cfg.get("exit") == "time":  # attempt-3 opt-in: no TP/SL, exit at the day's last close
            sgn = 1 if cfg["mode"] == "bo" else -1
            r_up, r_dn = sgn * (c[-1] / U - 1), -sgn * (c[-1] / Lv - 1)
            if up and dn:
                return min(r_up, r_dn), 0, "amb"
            return (r_up, sgn, "time") if up else (r_dn, -sgn, "time")
        if up and dn:
            return -cfg["c"] * rh, 0, "amb"
        touch = 1 if up else -1
        d = touch if cfg["mode"] == "bo" else -touch
        E = U if up else Lv
        tp, sl = E * (1 + d * cfg["b"] * rh), E * (1 - d * cfg["c"] * rh)

        def hit_sl(j):
            return (lo[j] <= sl) if d > 0 else (h[j] >= sl)

        def hit_tp(j):
            return (h[j] >= tp) if d > 0 else (lo[j] <= tp)

        if hit_sl(i):
            return d * (sl / E - 1), d, "sl"
        for j in range(i + 1, len(o)):
            if hit_sl(j):
                return d * (sl / E - 1), d, "sl"
            if hit_tp(j):
                return d * (tp / E - 1), d, "tp"
        return d * (c[-1] / E - 1), d, "time"
    return None


def universe_wide():
    """ATTEMPT-5 symbol-set arm (lane ML-PRIMARY 2026-11-30): the frozen 60-perp universe of the ML entry harness (ml_decision_entry.universe(),
    BTCUSDT included), instead of the 10 liquid perps. A symbol listed after 2020 contributes only from its first complete day."""
    import ml_decision_entry as M

    return sorted(M.universe())


def build_klines_1h(root, symbols=None, ms=None, name="klines_1h.pkl"):
    """<root>/<name> = (series, manifest) for the 10-symbol UNIVERSE (or the given symbols) from the public archive (HOLDOUT-LOCK: edge_data caps at 2024-06)."""
    import edge_data as E

    root.mkdir(parents=True, exist_ok=True)
    ser, man = E.assemble(E.fetch(symbols or UNIVERSE, root, kinds=("k",), ms=ms, interval="1h"), "k")
    pickle.dump((ser, man), open(root / name, "wb"))
    return root / name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rt-bps", type=float, default=RT_BPS,
                    help="round-trip cost in bps (default 14 = 11 taker fee + 3 slippage). 4 = the MAKER-FILL CEILING arm: 100%% fill, "
                         "no adverse selection, 2 bps/side -- an upper bound on what a limit-entry cost lever can recover.")
    ap.add_argument("--dsr-trials", type=int, default=len(CFG),
                    help="N for the deflated Sharpe (default = this grid). The cost-ceiling iteration passes the CUMULATIVE count.")
    ap.add_argument("--build-data", action="store_true",
                    help="if <data-root>/klines_1h.pkl is absent, build it from the public Binance Vision 1h archive first")
    ap.add_argument("--grid", choices=sorted(GRIDS), default="base",
                    help="config grid (default base = the committed 8-config CFG; time_exit = the attempt-3 no-TP/SL exit grid)")
    ap.add_argument("--universe", choices=["core", "wide"], default="core",
                    help="symbol set (default core = the committed 10 liquid perps; wide = the frozen 60-perp ML-entry universe, attempt 5)")
    a = ap.parse_args()
    grid = GRIDS[a.grid]
    uni = UNIVERSE if a.universe == "core" else universe_wide()
    pkl = "klines_1h.pkl" if a.universe == "core" else "klines_1h_wide.pkl"
    if a.build_data and not (Path(a.data_root) / pkl).is_file():
        build_klines_1h(Path(a.data_root), None if a.universe == "core" else uni, name=pkl)
    ser, _ = pickle.load(open(Path(a.data_root) / pkl, "rb"))
    missing = [x for x in uni if x not in ser] if a.universe == "wide" else []   # the core set keeps its old hard KeyError on a gap
    uni = [x for x in uni if x not in missing]
    out = {"universe": uni, "universe_missing": missing, "configs": {}, "n_trials": a.dsr_trials}
    if a.grid != "base":
        out["grid"] = a.grid
    recs = {}
    pred_rows = []
    for s in uni:
        df = ser[s]
        df = df[
            df.index <= D.END_DISCOVERY + pd.Timedelta(days=1) - pd.Timedelta(hours=1)
        ]
        g = df.groupby(df.index.normalize())
        dd = pd.DataFrame(
            {
                "o": g["open"].first(),
                "h": g["high"].max(),
                "l": g["low"].min(),
                "n": g["open"].size(),
            }
        )
        dd = dd[dd.n == 24]
        r = (dd.h - dd.l) / dd.o
        ew = pd.Series(np.nan, index=r.index)
        v = None
        for i, (t, x) in enumerate(r.items()):
            ew.iloc[i] = np.nan if v is None or i < 30 else v
            v = x if v is None else LAM * v + (1 - LAM) * x
        dd["rh"] = ew
        dd["r"] = r
        recs[s] = (df, dd)
        for t, row in dd.dropna().iterrows():
            pred_rows.append((s, t, row.rh, row.r))
    pr = pd.DataFrame(pred_rows, columns=["s", "t", "rh", "r"])
    pr = pr[pr.t >= D.EVAL_START]
    out["vol_predictability_spearman_by_year"] = {
        int(y): round(float(spearmanr(g.rh, g.r)[0]), 3)
        for y, g in pr.groupby(pr.t.dt.year)
    }
    naive = pr.assign(
        n=pr.groupby("s").r.transform(lambda x: x.rolling(22).mean().shift(1))
    ).dropna()
    out["corr_ewma_vs_trailing22_mean"] = round(
        float(spearmanr(naive.rh, naive.n)[0]), 3
    )
    idx = pd.date_range(D.EVAL_START, D.END_DISCOVERY, freq="D", tz="UTC")
    for cid, cfg in grid.items():
        res = {}
        for tag, mult in (("primary", 1.0), ("stress", 2.0)):
            net = pd.Series(0.0, index=idx)
            ln = net.copy()
            sn = net.copy()
            cnt = net.copy()
            outc = {"tp": 0, "sl": 0, "time": 0, "amb": 0}
            for s in uni:
                df, dd = recs[s]
                med = dd.rh.rolling(60).median().shift(1)
                bars = {t: g for t, g in df.groupby(df.index.normalize())}
                for t, row in dd.iterrows():
                    if t < D.EVAL_START or not np.isfinite(row.rh):
                        continue
                    if cfg.get("gate") and not (
                        np.isfinite(med[t]) and row.rh >= med[t]
                    ):
                        continue
                    gb = bars[t]
                    sim = sim_day(
                        gb.open.to_numpy(),
                        gb.high.to_numpy(),
                        gb.low.to_numpy(),
                        gb.close.to_numpy(),
                        row.rh,
                        cfg,
                    )
                    if sim is None:
                        continue
                    ret, d, why = sim
                    ret = (ret - a.rt_bps * mult / 1e4) / len(uni)
                    net[t] += ret
                    cnt[t] += 1 / len(uni)
                    outc[why] += 1
                    if d > 0:
                        ln[t] += ret
                    elif d < 0:
                        sn[t] += ret
                    else:
                        ln[t] += ret / 2
                        sn[t] += ret / 2
            m = D.metrics(net, cnt, a.dsr_trials)
            res[tag] = m
            if tag == "primary":
                res["outcomes"] = outc
                res["series"] = (net, ln, sn)
        out["configs"][cid] = res
    best = max(
        out["configs"], key=lambda k: out["configs"][k]["primary"].get("sharpe_net", -9)
    )
    net, ln, sn = out["configs"][best]["series"]
    cl = RR.clause(net, ln, sn, two_sided=True)
    p, st = out["configs"][best]["primary"], out["configs"][best]["stress"]
    chk = {
        "sharpe>=0.5": p["sharpe_net"] >= 0.5,
        "stress_sharpe>0": st.get("sharpe_net", -9) > 0,
        "both_halves>0": p["sharpe_h1"] > 0 and p["sharpe_h2"] > 0,
        "boot_p05>0": p["boot_ann_mean_p05"] > 0,
        "dsr>0.95": (p["dsr"] or 0) > 0.95,
        "clause:years": cl["years_ok"],
        "clause:concentration": cl["concentration_ok"],
        "clause:sides": bool(cl["sides_ok"]),
        "clause:subperiods": cl["subperiods_ok"],
    }
    out["selected"] = best
    out["clause"] = cl
    out["verdict"] = {"verdict": "pass" if all(chk.values()) else "fail", "checks": chk}
    for c in out["configs"].values():
        c.pop("series", None)
    Path(a.out).write_text(json.dumps(out, indent=1, default=str))
    print(
        json.dumps(out["verdict"]),
        "selected",
        best,
        "\npredictability",
        out["vol_predictability_spearman_by_year"],
    )
    for cid, c in out["configs"].items():
        q = c["primary"]
        print(
            cid,
            "sharpe",
            q.get("sharpe_net"),
            "ann",
            q.get("ann_return_net"),
            "stress",
            c["stress"].get("sharpe_net"),
            c["outcomes"],
        )
    print(
        {
            k: cl[k]
            for k in (
                "years_positive",
                "top_year_share_of_total",
                "long_net_sum",
                "short_net_sum",
                "subperiod_sums",
            )
        },
        cl["per_year"],
    )


def _self_test() -> int:
    ok = True

    def chk(label, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + label)
        ok = ok and bool(cond)
    rh = 0.05
    o = np.array([100.0, 100.0, 101.0, 102.0])
    h = np.array([100.5, 102.5, 103.0, 102.5])     # bar 1 touches U = 102 (a=0.4)
    lo = np.array([99.5, 99.8, 100.5, 101.0])
    c = np.array([100.0, 101.0, 102.0, 101.5])
    r, d, why = sim_day(o, h, lo, c, rh, CFG_TIME["BO1t"])
    chk("time exit: breakout long from U held to the last close", why == "time" and d == 1 and abs(r - (101.5 / 102.0 - 1)) < 1e-12)
    r2, d2, _ = sim_day(o, h, lo, c, rh, dict(CFG_TIME["BO1t"], mode="fd"))
    chk("time exit: the fade is the exact mirror of the breakout", d2 == -1 and abs(r2 + r) < 1e-12)
    rb, _, whyb = sim_day(o, h, lo, c, rh, CFG["BO1"])
    chk("base geometry unchanged: the same day with TP/SL takes the stop (bar 3 low 101.0 <= 102*(1-0.4*0.05))", whyb == "sl"
        and abs(rb - (102.0 * (1 - 0.4 * rh) / 102.0 - 1)) < 1e-12)
    h2, lo2 = h.copy(), lo.copy()
    h2[1], lo2[1] = 102.5, 97.0                    # one bar touches both U=102 and L=98
    ra, da, whya = sim_day(o, h2, lo2, c, rh, CFG_TIME["BO1t"])
    chk("time exit: an ambiguous bar takes the WORSE direction", whya == "amb" and da == 0
        and abs(ra - min(101.5 / 102.0 - 1, -(101.5 / 98.0 - 1))) < 1e-12)
    chk("no touch: no trade", sim_day(o, np.full(4, 101.0), np.full(4, 99.0), c, rh, CFG_TIME["FD1t"]) is None)
    # attempt-4 session anchor: a touch before 13:00 is ignored; the anchor price is bar 13's open; range scaled by sqrt(11/24)
    o24, c24 = np.full(24, 100.0), np.full(24, 100.0)
    h24, l24 = np.full(24, 100.5), np.full(24, 99.5)
    h24[2] = 120.0                                    # a big up-touch at 02:00 must not count for the anchored arm
    chk("session: a pre-anchor touch is ignored", sim_day(o24, h24, l24, c24, 0.05, CFG_SESSION["BO1s"]) is None)
    chk("session: the same day trades on the unanchored arm", sim_day(o24, h24, l24, c24, 0.05, CFG_TIME["BO1t"]) is not None)
    h24b = h24.copy()
    h24b[15] = 100.0 * (1 + 0.4 * 0.05 * np.sqrt(11 / 24)) + 1e-6   # just above the SCALED level (below the unscaled one)
    rs = sim_day(o24, h24b, l24, c24, 0.05, CFG_SESSION["BO1s"])
    chk("session: the level uses rh*sqrt(11/24) from bar 13's open", rs is not None and rs[1] == 1)
    chk("grids: default is the committed CFG; the time grid re-uses BO1/FD1 entry distances",
        GRIDS["base"] is CFG and CFG_TIME["BO1t"]["a"] == CFG["BO1"]["a"] and CFG_TIME["FD1t"]["a"] == CFG["FD1"]["a"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_self_test() if "--self-test" in sys.argv else (main() or 0))
