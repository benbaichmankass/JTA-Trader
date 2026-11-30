#!/usr/bin/env python3
# wiring: tooling for research authoring and grading (row REFOCUS-POOLED-GRADER); run by hand or from a unit's `run.commands`; no workflow of its own.
"""POOLED population grader (RESEARCH-REFOCUS W3, row REFOCUS-POOLED-GRADER; operator Q2 "Pooled + bootstrap", ADVICE ONLY, no new gate).

WHY. 195 of 323 trading units authored 2026-11-22..29 were config-exact SYMBOL TWINS graded one at a time: the same question on ADA, then XRP,
then ... each with n of a few hundred and a dev rule that states P(PASS | real effect) of 7-23%. The default grading for a question asked over
symbol twins is ONE pooled population test: the twins' paired per-decision differences pooled into one population, resampled in week clusters.
Per-symbol results are REPORTED, never gating (CLAUDE.md "An account configures strategies, never symbols").

WHAT IT GRADES. Members are (label, baseline trades.jsonl, candidate trades.jsonl). Within a member the two books are paired by
(entry_time, direction) -- the convention of ``exit_lever_ablation.grade_paired`` -- and dR_i = candidate net_r_i - baseline net_r_i, net of the
full cost stack (the files carry net_r). All members' pairs form ONE population. The statistic is the mean dR; its standard error is a CLUSTER
bootstrap over ISO weeks of the entry (decisions of different symbols in the same week share the market, so they are not independent), which
is what makes the pooled t honest. Verdict (mirrors grade_paired): PASS iff mean dR > mean_bar AND t_boot >= t_bar AND the candidate out-earns the
baseline in >= fold_majority of 4 chronological pooled folds; the mirrored rule is a FAIL for the incumbent; anything else is a TIE that keeps the
incumbent. It NEVER REFUSES a unit: too few pairs, diverging entries or no members come back as ``indeterminate`` with the reason.

P(PASS), ADVICE ONLY. ``advice`` prints, at AUTHORING time, the probability this rule passes if the true effect is at the bar and if it is zero,
and the n for 80% power -- so an underpowered question is seen before it is run. It gates nothing (no unit is refused for a low number).

    python3 scripts/research/pooled_grade.py grade --member ADA BASE.jsonl CAND.jsonl --member XRP BASE.jsonl CAND.jsonl --mean-bar 0.0 --t-bar 2.0
    python3 scripts/research/pooled_grade.py arms --base B --arms-dir ADA=comms/research/<unit>/<run>/arms --arms-dir XRP=... [--sidak-k 19]
    python3 scripts/research/pooled_grade.py advice --n 300 --sd 1.0 --mean-bar 0.05 --t-bar 2.0 [--weeks 150]
    python3 scripts/research/pooled_grade.py --self-test
Tier-1 research tooling; reads committed files only, writes nothing unless --out is given.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

SEED = 20261130
DRAWS = 5000
N_FOLDS = 4


# ------------------------------------------------------------------------------------------------ data
def read_trades(path: str | Path) -> list[dict[str, Any]]:
    """One JSON object per line (``backtest_*.py --emit-trades``); needs entry_time, direction and net_r."""
    out = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _key(t: dict[str, Any]) -> tuple[str, str]:
    return (str(pd.Timestamp(t["entry_time"])), str(t.get("direction") or t.get("side") or ""))


def pair_member(label: str, base: list[dict[str, Any]], cand: list[dict[str, Any]]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Inner join of the two books on (entry_time, direction): one row per paired decision with dR = cand - base."""
    bk = {_key(t): float(t.get("net_r") or 0.0) for t in base}
    ck = {_key(t): float(t.get("net_r") or 0.0) for t in cand}
    both = sorted(set(bk) & set(ck))
    df = pd.DataFrame({"member": label, "entry_time": pd.to_datetime([k[0] for k in both], utc=True),
                       "direction": [k[1] for k in both], "base_r": [bk[k] for k in both], "cand_r": [ck[k] for k in both]})
    df["d"] = df["cand_r"] - df["base_r"]
    return df, {"n_base": len(bk), "n_cand": len(ck), "n_paired": len(both)}


def _week(ts: pd.Series) -> pd.Series:
    iso = ts.dt.isocalendar()
    return iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)


# ------------------------------------------------------------------------------------------------ statistics
def cluster_bootstrap(d: np.ndarray, cluster: np.ndarray, draws: int = DRAWS, seed: int = SEED) -> np.ndarray:
    """Bootstrap distribution of the pooled mean dR, resampling whole clusters (ISO weeks) with replacement."""
    _, inv = np.unique(cluster, return_inverse=True)
    w = inv.max() + 1
    s = np.bincount(inv, weights=d, minlength=w)
    c = np.bincount(inv, minlength=w).astype(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, w, size=(draws, w))
    return s[idx].sum(axis=1) / c[idx].sum(axis=1)


def fold_edges(entry_time: pd.Series, k: int = N_FOLDS) -> np.ndarray:
    return entry_time.sort_values().quantile(np.linspace(0, 1, k + 1)).to_numpy()


def fold_sums(df: pd.DataFrame, k: int = N_FOLDS) -> list[float]:
    edges = fold_edges(df["entry_time"], k)
    out = []
    for i in range(k):
        hi = df["entry_time"] <= edges[i + 1] if i == k - 1 else df["entry_time"] < edges[i + 1]
        out.append(float(df.loc[(df["entry_time"] >= edges[i]) & hi, "d"].sum()))
    return out


def grade_pool(members: list[tuple[str, list[dict[str, Any]], list[dict[str, Any]]]], *, mean_bar: float = 0.0, t_bar: float = 2.0,
               fold_majority: int = 3, n_floor: int = 100, min_match: float = 0.5, draws: int = DRAWS, seed: int = SEED) -> dict[str, Any]:
    """ONE pooled paired test over the members. Never raises on thin or diverging data: returns ``indeterminate`` and says why."""
    frames, per = [], {}
    for label, base, cand in members:
        df, counts = pair_member(label, base, cand)
        frames.append(df)
        n = len(df)
        mean = float(df["d"].mean()) if n else None
        sd = float(df["d"].std(ddof=1)) if n > 1 else None
        per[label] = counts | {"mean_dR": None if mean is None else round(mean, 4),
                               "t_iid": None if not n or not sd else round(mean / (sd / math.sqrt(n)), 3),
                               "match_share": round(n / max(1, min(counts["n_base"], counts["n_cand"])), 4)}
    if not frames or sum(len(f) for f in frames) == 0:
        return {"verdict": "indeterminate", "label": "no_pairs", "why": "no member paired a single decision", "members": per}
    pool = pd.concat(frames, ignore_index=True)
    n = len(pool)
    nb, nc = sum(v["n_base"] for v in per.values()), sum(v["n_cand"] for v in per.values())
    match = n / max(1, min(nb, nc))
    d = pool["d"].to_numpy(float)
    boot = cluster_bootstrap(d, _week(pool["entry_time"]).to_numpy(), draws, seed)
    mean, se = float(d.mean()), float(boot.std(ddof=1))
    t = mean / se if se > 0 else None
    lo, hi = float(np.quantile(boot, 0.10)), float(np.quantile(boot, 0.90))
    fs = fold_sums(pool)
    wins_c, wins_b = sum(1 for x in fs if x > 0), sum(1 for x in fs if x < 0)
    m = {"n_paired": n, "n_members": len(per), "match_share": round(match, 4), "mean_dR": round(mean, 4), "se_cluster": round(se, 4),
         "t_boot": None if t is None else round(t, 3), "ci80": [round(lo, 4), round(hi, 4)], "fold_sums": [round(x, 3) for x in fs],
         "fold_wins_candidate": wins_c, "fold_wins_baseline": wins_b, "mean_bar": mean_bar, "t_bar": t_bar, "fold_majority": fold_majority,
         "n_floor": n_floor, "min_match": min_match, "draws": draws, "cluster": "iso_week", "members": per}
    if n < n_floor:
        return {"verdict": "indeterminate", "label": "underpowered", **m, "why": f"pooled n_paired {n} < n_floor {n_floor}"}
    if match < min_match:
        return {"verdict": "indeterminate", "label": "entries_diverge", **m,
                "why": f"only {match:.2f} of the smaller side's decisions pair (< {min_match}): the books no longer share entries"}
    if mean > mean_bar and t is not None and t >= t_bar and wins_c >= fold_majority:
        return {"verdict": "pass", "label": "candidate_beats_incumbent", **m,
                "why": f"pooled dR {m['mean_dR']} (t_boot {m['t_boot']}, n {n}, {len(per)} members) and the candidate out-earns in {wins_c}/{N_FOLDS} folds"}
    if mean < -mean_bar and t is not None and t <= -t_bar and wins_b >= fold_majority:
        return {"verdict": "fail", "label": "incumbent_beats_candidate", **m,
                "why": f"pooled dR {m['mean_dR']} (t_boot {m['t_boot']}, n {n}) and the incumbent out-earns in {wins_b}/{N_FOLDS} folds"}
    return {"verdict": "fail", "label": "tie_keep_incumbent", **m,
            "why": f"neither side clears (pooled dR {m['mean_dR']}, t_boot {m['t_boot']}, n {n}, fold wins {wins_c} vs {wins_b})"}


def sidak_z(k: int, alpha: float = 0.05) -> float:
    """Two-sided Sidak critical z for k comparisons (k=3, alpha 0.05 -> 2.39, the v2 ml_entry bar)."""
    from statistics import NormalDist
    a = 1.0 - (1.0 - alpha) ** (1.0 / max(1, k))
    return NormalDist().inv_cdf(1.0 - a / 2.0)


# ------------------------------------------------------------------------------------------------ advice (authoring time)
def p_pass(n: float, sd: float, mean_bar: float, t_bar: float, true_mean: float) -> float:
    """P(mean > mean_bar AND mean/se >= t_bar) for n independent-equivalent decisions with sd ``sd`` when the true mean is ``true_mean``
    (normal approximation; fold-majority is ignored, so this is an UPPER bound on P(PASS))."""
    from statistics import NormalDist
    se = sd / math.sqrt(max(n, 1.0))
    thr = max(mean_bar, t_bar * se)
    return float(1.0 - NormalDist().cdf((thr - true_mean) / se))


def n_for_power(sd: float, mean_bar: float, t_bar: float, effect: float, power: float = 0.8) -> int | None:
    """Smallest n whose P(PASS | true mean = effect) >= power (None when effect <= mean_bar: no n suffices)."""
    if effect <= mean_bar:
        return None
    lo, hi = 2, 1
    while p_pass(hi, sd, mean_bar, t_bar, effect) < power and hi < 10_000_000:
        hi *= 2
    lo = max(2, hi // 2)
    while lo < hi:
        mid = (lo + hi) // 2
        if p_pass(mid, sd, mean_bar, t_bar, effect) >= power:
            hi = mid
        else:
            lo = mid + 1
    return hi


def advice(n: float, sd: float, mean_bar: float, t_bar: float, effect: float | None = None, weeks: int | None = None) -> dict[str, Any]:
    """The authoring-time printout. ``effect`` defaults to ``mean_bar`` + 1 se (a modest real effect). ADVICE ONLY: nothing refuses on it."""
    se = sd / math.sqrt(max(n, 1.0))
    eff = effect if effect is not None else mean_bar + se
    out = {"n": n, "sd": sd, "se": round(se, 5), "mean_bar": mean_bar, "t_bar": t_bar, "assumed_effect": round(eff, 5),
           "p_pass_if_null": round(p_pass(n, sd, mean_bar, t_bar, 0.0), 4),
           "p_pass_if_effect_at_bar": round(p_pass(n, sd, mean_bar, t_bar, max(mean_bar, 1e-12) if mean_bar > 0 else se), 4),
           "p_pass_if_assumed_effect": round(p_pass(n, sd, mean_bar, t_bar, eff), 4),
           "n_for_80pct_power_at_assumed_effect": n_for_power(sd, mean_bar, t_bar, eff),
           "gate": "none: advice only (operator Q2, 2026-11-29); an upper bound, fold majority not modelled"}
    if weeks:
        out["note_cluster"] = f"{weeks} weekly clusters: the bootstrap se is wider than sd/sqrt(n) when same-week decisions correlate, so read this as optimistic"
    return out


# ------------------------------------------------------------------------------------------------ multi-arm helper
def grade_arms(arms_dirs: dict[str, str], base: str, *, sidak_k: int | None = None, mean_bar: float = 0.0, t_bar: float = 2.0, **kw) -> dict[str, Any]:
    """Pool every non-base arm against ``base`` across the members' arms directories (files ``<ARM>__trades.jsonl``). With ``sidak_k`` the
    t bar is the two-sided Sidak z for that many comparisons, so the BEST arm is not read as if it were the only one tried."""
    names = None
    for p in arms_dirs.values():
        have = {f.name[: -len("__trades.jsonl")] for f in Path(p).glob("*__trades.jsonl")}
        names = have if names is None else names & have
    names = sorted((names or set()) - {base})
    z = sidak_z(sidak_k) if sidak_k else t_bar
    rows = {}
    for arm in names:
        mem = [(lab, read_trades(Path(p) / f"{base}__trades.jsonl"), read_trades(Path(p) / f"{arm}__trades.jsonl")) for lab, p in arms_dirs.items()]
        r = grade_pool(mem, mean_bar=mean_bar, t_bar=z, **kw)
        rows[arm] = {k: r.get(k) for k in ("verdict", "label", "n_paired", "match_share", "mean_dR", "t_boot", "ci80", "fold_sums")} | {
            "members": {lab: v["mean_dR"] for lab, v in r.get("members", {}).items()}}
    best = max(rows, key=lambda a: (rows[a]["t_boot"] if rows[a]["t_boot"] is not None else -1e9)) if rows else None
    return {"base": base, "arms": rows, "n_arms": len(rows), "t_bar_used": round(z, 3), "sidak_k": sidak_k, "best_by_t": best,
            "passes": sorted(a for a, r in rows.items() if r["verdict"] == "pass")}


# ------------------------------------------------------------------------------------------------ CLI
def _self_test() -> None:
    rng = np.random.default_rng(7)

    def book(n: int, shift: float, seed: int, label: str):
        r = np.random.default_rng(seed)
        ts = pd.date_range("2021-01-01", periods=n, freq="53h", tz="UTC")
        base = [{"entry_time": str(t), "direction": "long" if i % 2 else "short", "net_r": float(x)} for i, (t, x) in enumerate(zip(ts, r.normal(0, 1, n)))]
        cand = [dict(b, net_r=b["net_r"] + shift + float(r.normal(0, 1.5))) for b in base]
        return label, base, cand

    # planted positive: each member alone is below the bar, the pooled population clears it
    mem = [book(110, 0.22, s, f"M{s}") for s in range(4)]
    alone = [grade_pool([m], t_bar=2.39, n_floor=50, draws=800)["verdict"] for m in mem]
    pooled = grade_pool(mem, t_bar=2.39, n_floor=50, draws=2000)
    assert pooled["verdict"] == "pass" and pooled["t_boot"] >= 2.39, pooled
    assert alone.count("pass") < 4, alone                                          # pooling is what adds the power
    # planted null: never a pass
    null = grade_pool([book(110, 0.0, 100 + s, f"N{s}") for s in range(4)], t_bar=2.39, n_floor=50, draws=2000)
    assert null["verdict"] != "pass", null
    # planted negative: the incumbent wins
    neg = grade_pool([book(110, -0.2, 200 + s, f"G{s}") for s in range(4)], t_bar=2.39, n_floor=50, draws=2000)
    assert neg["label"] == "incumbent_beats_candidate", neg
    # never refuses: thin and empty come back as indeterminate with a reason
    assert grade_pool([book(10, 0.5, 1, "T")], n_floor=100)["label"] == "underpowered"
    assert grade_pool([])["label"] == "no_pairs"
    # diverging entries are named, not read
    lab, b, c = book(120, 0.2, 5, "D")
    shifted = [dict(x, entry_time=str(pd.Timestamp(x["entry_time"]) + pd.Timedelta(hours=1))) for x in c]
    assert grade_pool([(lab, b, shifted[:30] + [])], n_floor=1)["label"] in {"no_pairs", "entries_diverge", "underpowered"}
    # cluster bootstrap: duplicating decisions inside a week must NOT shrink the se as iid would
    d = rng.normal(0.0, 1.0, 400)
    wk = np.repeat(np.arange(100), 4)
    se_cluster = cluster_bootstrap(np.repeat(d[::4], 4), wk, 2000, 1).std(ddof=1)
    assert se_cluster > 1.6 * (1.0 / math.sqrt(400))
    # Sidak and advice
    assert abs(sidak_z(3) - 2.39) < 0.01, sidak_z(3)
    a = advice(n=300, sd=1.0, mean_bar=0.05, t_bar=2.0)
    assert 0.0 <= a["p_pass_if_null"] < 0.03 and a["n_for_80pct_power_at_assumed_effect"] and a["gate"].startswith("none")
    assert p_pass(100, 1.0, 0.0, 2.0, 0.3) > p_pass(100, 1.0, 0.0, 2.0, 0.1) > p_pass(100, 1.0, 0.0, 2.0, 0.0)
    assert n_for_power(1.0, 0.05, 2.0, 0.05) is None
    print("pooled_grade self-test OK")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    g = sub.add_parser("grade")
    g.add_argument("--member", nargs=3, action="append", metavar=("LABEL", "BASE", "CAND"), required=True)
    a = sub.add_parser("arms")
    a.add_argument("--arms-dir", action="append", required=True, metavar="LABEL=DIR")
    a.add_argument("--base", default="B")
    a.add_argument("--sidak-k", type=int, default=None)
    v = sub.add_parser("advice")
    v.add_argument("--n", type=float, required=True)
    v.add_argument("--sd", type=float, required=True)
    v.add_argument("--effect", type=float, default=None)
    v.add_argument("--weeks", type=int, default=None)
    for p in (g, a, v):
        p.add_argument("--mean-bar", type=float, default=0.0)
        p.add_argument("--t-bar", type=float, default=2.0)
    for p in (g, a):
        p.add_argument("--fold-majority", type=int, default=3)
        p.add_argument("--n-floor", type=int, default=100)
        p.add_argument("--min-match", type=float, default=0.5)
        p.add_argument("--draws", type=int, default=DRAWS)
        p.add_argument("--seed", type=int, default=SEED)
        p.add_argument("--out", default=None)
    ns = ap.parse_args(argv)
    if ns.self_test:
        _self_test()
        return 0
    if ns.cmd == "advice":
        res = advice(ns.n, ns.sd, ns.mean_bar, ns.t_bar, ns.effect, ns.weeks)
    else:
        kw = dict(mean_bar=ns.mean_bar, t_bar=ns.t_bar, fold_majority=ns.fold_majority, n_floor=ns.n_floor, min_match=ns.min_match,
                  draws=ns.draws, seed=ns.seed)
        if ns.cmd == "grade":
            res = grade_pool([(lab, read_trades(b), read_trades(c)) for lab, b, c in ns.member], **kw)
        elif ns.cmd == "arms":
            dirs = dict(x.split("=", 1) for x in ns.arms_dir)
            kw.pop("t_bar")
            res = grade_arms(dirs, ns.base, sidak_k=ns.sidak_k, t_bar=ns.t_bar, **kw)
        else:
            ap.error("a subcommand or --self-test is required")
    print(json.dumps(res, indent=1, default=str))
    if getattr(ns, "out", None):
        Path(ns.out).write_text(json.dumps(res, indent=1, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
