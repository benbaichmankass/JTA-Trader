#!/usr/bin/env python3
"""Every heavy trainer entrypoint must acquire the shared heavy-job queue.

`BL-20260815-RESEARCH-TRAINERS-BYPASS-THE-HEAVY-JOB-QUEUE`, criterion (b).
`docs/claude/trainer-resource-protocol.md` § Rule 1 is binding, and it had two
enforcement halves — the shell timer wrappers, and `ml/cli.py` for
`python -m ml train|build-dataset`. A **research** script shelling out to
another research script is neither, so the protocol read as enforced while a
whole family of ~5 GB jobs was exempt. Measured 2026-08-15: 6 of 7 in-scope
scripts bypassed it, and the one 4.08 GB unqueued job that collided with a
screen tripled its arm times (7.9 → 25.8 min on work that cannot differ in
duration).

WHAT THIS CHECKS, and why it is the entrypoints rather than the callers.
`train_exit_head.py` alone has five in-repo callers plus every ad-hoc relay
invocation, and the direct `python scripts/ml/train_exit_head.py …` path is how
most relays run it — so locking callers leaves the common path open and must be
redone for the next caller. Locking the entrypoint covers all of them at once.
The guard therefore asserts: **every entrypoint in `HEAVY_ENTRYPOINTS` contains
a resolved call to the queue helper.**

⚠️ NOT A PRESENCE-ONLY MARKER CHECK. The direct lesson from
`new-table-wiring-guard`, whose `# data-wiring:` marker made the cheapest way to
silence a real finding *naming a table that does not exist*: a guard cheaper to
lie to than to satisfy is worse than no guard. So this resolves an actual
**call node** via AST — `take_heavy_queue(...)` or `acquire_heavy_lock(...)` —
inside a function body. A comment saying the file locks, a string mentioning the
helper, or a bare import all FAIL.

DRIFT — the enumeration must not silently go stale. A guard over a hand-written
list answers "are the listed ones locked", never "is the list complete", and an
unasserted denominator is exactly the sub-class C defect CLAUDE.md names. So the
second pass CLASSIFIES every `__main__` script under `scripts/ml/` and
`scripts/research/`: anything that imports a heavy ML library (lightgbm /
xgboost / sklearn / torch) must appear in `HEAVY_ENTRYPOINTS` **or** in
`DECLARED_LIGHT` with a stated reason. A new heavy trainer added tomorrow fails
this guard until someone classifies it.

Exit 0 clean, 1 on any gap. `--self-test` proves the failure path fires.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# The queue helpers. A resolved call to either satisfies the guard.
_LOCK_CALLS = {"take_heavy_queue", "acquire_heavy_lock"}

# Heavy trainer entrypoints: memory-heavy jobs that run on the 6 GB trainer and
# are invoked DIRECTLY (not through `python -m ml`, which ml/cli.py already
# locks, and not through a shell timer wrapper, which takes the flock itself).
HEAVY_ENTRYPOINTS = [
    "scripts/ml/train_exit_head.py",
    "scripts/ml/train_entry_head.py",
    "scripts/ml/build_exit_head_dataset.py",
    # Found by THIS GUARD's drift pass, not by the hand enumeration that
    # preceded it — the backlog row's "7 scripts in scope" missed it. It runs
    # three `lgb.train` arms, so it fits models and is heavy by the protocol's
    # own definition. Recorded here because it is the direct evidence that a
    # hand-written list needs a completeness pass behind it.
    "scripts/ml/spike_a_pooled_labels.py",
    # D2 option A (RQ-20261119-a10d-01): a stride-1 Chronos forecast rebuild, a market_features build and two
    # LightGBM head retrains in one process; it takes the queue once and its `python -m ml` children inherit it.
    "scripts/research/fc_stride1_rebuild.py",
    # D8 A+B serving prerequisite (RQ-20261128-d8e1-01): --export-head fits one LightGBM head on ~335k rows on the trainer; the lock is taken
    # inside export_head() (the bake-off/replay modes of this script run off the trainer and never reach it).
    "scripts/research/exit_head_kaggle_bakeoff.py",
]

# Scripts that import a heavy ML library but are NOT heavy trainer jobs. Each
# needs a reason, so "not heavy" is a stated claim rather than an omission.
#
# THE LINE IS "DOES IT FIT", checked by reading the code rather than by the
# filename. Both entries below load an already-trained booster and call
# `.predict()`; neither allocates a training matrix. That is a real distinction
# on a 6 GB box — but it is a claim about today's code, so if either grows a
# `.fit(`/`lgb.train(` it belongs above, and the reason recorded here is what
# makes that reviewable.
DECLARED_LIGHT = {
    "scripts/research/am_policy_arm.py":
        "AM-V2 stage B (RQ-20261124-b5a1-01..05): SCORES saved LightGBM boosters (am_heads_fit.py dump output) with booster.predict() and replays brackets in "
        "pure Python over keyless Binance Vision bars; fits nothing. Runs sharded on GitHub runners (am-policy-arm.yml), never trainer-resident data, no GPU.",
    "scripts/research/am_action_value.py":
        "AM-V2 iteration 2 (RQ-20261124-c7e3-01..04): bounded CPU LightGBM regressors, <= 300k rows per fit, n_jobs 4, one runner per fold "
        "(am-action-value.yml), on labels it replays itself from the committed backtest corpus + public Binance Vision klines; Actions artifacts only, "
        "never trainer-resident data, no GPU, never routed to the trainer VM; no served model.",
    "scripts/research/am_heads_fit.py":
        "AM-V2 stage A (RQ-20261123-a9d1-01): bounded CPU LightGBM, <= 400k rows per fit, n_jobs 4, 8 heads x 9 folds (about an hour of wall "
        "time), on the cf_bar_labels corpus derived from the committed backtest trade corpus + public Binance Vision klines; the labels are "
        "Actions artifacts / a lane container copy, never trainer-resident data (needs_trainer_resident_data false), no GPU, never routed to the "
        "trainer VM; it writes a result row and a holdout claim, no served model.",
    "scripts/research/ml_overlay_noninferior.py":
        "ML-PRIMARY-8 D4 monotone GBM arm (RQ-20261119-e8a1-03, --cpcv-challenger mlgbm): a 200-tree, 7-leaf LGBMClassifier refit "
        "per CPCV split on ~2-3k TD trades of public Binance Vision candles (lightgbm is imported lazily, only for that arm); "
        "seconds per split on a GitHub runner (compute cpu_light), never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_served_forward.py":
        "ML-PRIMARY-9 forward read of the served ENTRY refit (RQ-20261119-b9d0-02): loads two committed boosters and predicts on a few "
        "weeks of 1h rows; no fit. Runner-only (research-script-run.yml, public klines), never the trainer.",
    "scripts/research/ml_entry_samebar_cap.py":
        "ML-PRIMARY-7 same-bar cap (RQ-20261118-f7c1-01 / -08): inference only -- loads the committed frozen ENTRY v1 boosters "
        "(comms/research/RQ-20261101-c692-06/41324826751/model) and scores public Binance Vision 1h rows (no training); ~25 s of CPU "
        "locally or on a GitHub runner (compute cpu_light), never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_v1_filters_read.py":
        "ML-BAR-ONE-READ (RQ-20261115-a474-04): inference only -- loads the committed served ENTRY v1 boosters and scores one "
        "held-out year of public Binance Vision 1h rows (no training); minutes of CPU on a GitHub runner, never needs_vm_data, "
        "never routed to the trainer.",
    "scripts/research/ml_entry_futures.py":
        "ML-ENTRY-NT8-FUTURES (unit RQ-20261202-8839-01): 13 public Yahoo daily futures series (~100k rows) and 16 small LightGBM fits "
        "plus one refit; ~30 min of CPU on a GitHub runner (compute cpu_long), never needs_vm_data, never routed to the trainer.",
    "scripts/research/tradeify_futures_fit.py":
        "TRADEIFY-FUTURES-FRONTIER (units RQ-20261112-09d2-01..03): an ORB backtest, a survival Monte-Carlo and one scikit-learn "
        "HistGradientBoosting meta-label fit on ~11.6k ledger rows of public Dukascopy 5m proxies; minutes of CPU in a lane container or "
        "a GitHub runner, never needs_vm_data, never routed to the trainer.",
    "scripts/research/feature_impact.py":
        "FEATURE-IMPACT-MAP v0: loads 7 committed LightGBM model texts to read their split/gain importances (no training, no data), "
        "seconds of CPU on a GitHub runner (feature-impact.yml), never needs_vm_data, never routed to the trainer.",
    "scripts/research/donchian_meta_filter.py":
        "PROP-BASELINE-AND-ML meta-label filter (unit RQ-20261105-d256-02): a scikit-learn logistic regression on ~250 committed ledger rows, seconds of CPU "
        "in a lane container or a GitHub runner, never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_equity.py":
        "ML-ENTRY-EQUITY-NATIVE equity-native ENTRY model (units RQ-20261105-e9a1-01 dev, RQ-20261105-e9a1-02 confirm): fits ~15 LightGBM regressors on ~0.3M rows built "
        "from read-only Alpaca ETF bars (research-script-run.yml, 4 vCPU, 16 GB; needs the internet and the paper data key, so compute cpu_long, github_runner), never "
        "needs_vm_data, never routed to the trainer.",
    "scripts/research/prop_ml_leg.py":
        "TRADEIFY-OWN-LEG-DRIVER prop ML entry leg (units RQ-20261105-fd68-01, -fd68-02): fits LightGBM on public Binance Vision klines/funding/metrics and FRED "
        "on a GitHub runner (research-script-run.yml, 4 vCPU, 16 GB, 6 h; the units need internet, so compute cpu_long with why_runner), never needs_vm_data, "
        "never routed to the trainer.",
    "scripts/research/tsfm_cov_forecast.py":
        "MLP-F-COVARIATE-TSFM point-in-time forecast table builder (unit RQ-20261130-c2f1-01): INFERENCE only -- zero-shot amazon/chronos-2 (119.5M params, no fit) with "
        "past covariates, ~0.1 s per origin on CPU (measured 2026-11-30), on public Binance Vision klines/funding/metrics, on a GitHub runner (research-script-run.yml, "
        "4 vCPU, 16 GB; the unit needs the internet and HF Hub weights, so compute cpu_long with why_runner), never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_levers.py":
        "ML-LEVER-HARNESS ENTRY one-factor lever tests (units RQ-20261101-b601-01, -b602-01, -b604-01, -a508-01): fits LightGBM on the public Binance Vision "
        "klines table in a lane container or a GitHub runner (compute cpu_long, github_runner), never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_timeframe.py":
        "ML-TIMEFRAME ENTRY timeframe-scaling harness (units RQ-20261101-b620-01 .. -b626-01): fits LightGBM on public Binance Vision klines at 5m/15m/1h/4h "
        "on a GitHub runner (compute cpu_long, backend github_runner: 4 vCPU, 16 GB, 6 h), never needs_vm_data, never routed to the trainer; the 5m bar-count arm "
        "(~8M rows) would not fit the 6 GB trainer, which is why the units say github_runner.",
    "scripts/research/ml_entry_recipe.py":
        "ML-RECIPE ENTRY recipe/target harness (units RQ-20261101-fs05-01, -fs06-01): fits LightGBM on the public Binance Vision table "
        "of ml_entry_v2.py in a lane container or a GitHub runner (compute cpu_long, github_runner), never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_alpaca_score.py":
        "ALPACA-LIVE-ACTIVITY-ML B1 scorer: loads the already-trained ml-decision-entry-v1 booster and calls "
        "`.predict()` on ~5k rows of public Yahoo + Binance Vision bars; no `.fit(`. Unit RQ-20261101-bdc2-01 "
        "declares compute cpu_light (github_runner), never needs_vm_data, so it is never routed to the trainer.",
    "scripts/research/ml_entry_fix_arms.py":
        "ML-PRIMARY ml_entry fix arms (units RQ-20261124-f1a0-01..08): same data and route as ml_decision_entry.py, LightGBM refits on "
        "the public Binance Vision table on a GitHub runner (research-script-run.yml), never on the trainer VM",
    "scripts/research/ml_decision_entry.py":
        "ML-DECISION-MODELS ENTRY harness: fits LightGBM on public Binance Vision 1h klines in a lane container or a "
        "GitHub runner. Its queue units (RQ-20261101-c692-01/-04/-06) declare compute cpu_long (backend github_runner), "
        "never needs_vm_data, so it is never routed to the 6 GB trainer.",
    "scripts/research/ml_entry_population_test.py":
        "ML-ENTRY population harness (2e3b-01, c21d-02) and its D6 quantile-TP arm (RQ-20261118-04a5-02, --tp-model quantile): "
        "fits two LightGBM quantile heads on the public Binance Vision table of ml_decision_entry.py on a GitHub runner (compute "
        "cpu_long, github_runner); never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_decision_brackets.py":
        "ML-DECISION-MODELS BRACKETS harness: same data and route as ml_decision_entry.py (unit RQ-20261101-c692-02, "
        "compute cpu_long, github_runner); never routed to the trainer.",
    "scripts/research/ml_decision_manage.py":
        "ML-DECISION-MODELS MANAGE / dynamic-SL harness: same data and route as ml_decision_entry.py (units RQ-20261101-c692-03 and "
        "RQ-20261105-c692-08..11, compute cpu_long, github_runner); never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_tp_revision.py":
        "ML-ENTRY-TP-REVISION moving-TP harness: same data and route as ml_decision_entry.py (units RQ-20261101-383f-01/"
        "-03, compute cpu_long, github_runner); fits LightGBM in a lane container or a runner, never routed to the trainer.",
    "scripts/research/ml_entry_v2_symholdout.py":
        "ML-DECISION-MODELS b610-01 symbol-holdout read: scores the committed frozen ENTRY v2 / v1 boosters (no fit) on public "
        "Binance Vision klines (unit RQ-20261101-b610-01, compute cpu_long, github_runner or a lane container); never routed to the trainer.",
    "scripts/research/ml_entry_residual.py":
        "FRONTIER-Q-RESID-ENTRY market-residual target harness: same data and route as ml_decision_entry.py (unit "
        "RQ-20261112-4654-01, compute cpu_long, research-script-run.yml github_runner); fits LightGBM on public Binance Vision "
        "klines, never needs_vm_data, never routed to the trainer.",
    "scripts/research/ml_entry_maker_replay.py":
        "ML-DECISION-MODELS maker-entry replay: scores the committed frozen ENTRY v1 booster on public Binance Vision klines "
        "(unit RQ-20261112-1c4e-01, compute cpu_long, github_runner or a lane container); never routed to the trainer. Corrected "
        "2026-11-19 (ML-PRIMARY-9): it is not fit-free -- `exit --population dev_oof` refits the c692-01 recipe per dev fold (8 small "
        "LightGBM fits, e8a1-01) and `exit-gate` adds one 200-tree P(fill) classifier (b9d0-03); still runner-only, never the trainer.",
    "scripts/research/ml_entry_cost_levers.py":
        "ML-LEVER-PLAN ENTRY cost levers (units RQ-20261112-4654-02/-03): same data and route as ml_decision_entry.py, LightGBM refits on "
        "public Binance Vision klines on a GitHub runner (compute cpu_long, github_runner); never needs_vm_data, never routed to the trainer.",
    "scripts/research/compute_smoke.py":
        "RESEARCH-ROUTER plumbing smoke: one 4096x4096 fp16 matmul loop (GPU, on a Kaggle kernel) or one "
        "1024x1024 fp32 numpy loop (CPU, on a runner) for a few seconds. It is never routed to the trainer "
        "(compute: gpu -> Kaggle, cpu_light -> runner) and holds no training matrix.",
    "scripts/research/desk_edge_ceiling.py":
        "DESK-EDGE-PROGRAM research harness: fits sklearn/LightGBM on public Binance Vision candles in a "
        "lane container or a GitHub runner. Its queue units declare compute cpu_light / cpu_long (backend "
        "github_runner only, scripts/research/research_compute.yaml), never needs_vm_data, so it is never "
        "routed to the 6 GB trainer and never shares memory with a trainer job.",
    "scripts/research/rostered_leg_replay.py":
        "REGIME-PROGRAM rostered-leg replay (units RQ-20261125-f1a0-24..28): --mode metastate fits five small LightGBM regressors (200 trees, "
        "15 leaves, one per calendar test year) on a few thousand replayed harness trades with public Binance Vision candles, on a GitHub "
        "runner (research-script-run.yml, compute cpu_light); never on the trainer VM.",
    "scripts/research/pooled_grade.py":
        "REFOCUS W3 pooled population grader: reads committed per-arm trades.jsonl files and bootstraps a few thousand paired differences "
        "in numpy (seconds, no model fit, no network), on a GitHub runner or by hand; never on the trainer VM.",
    "scripts/research/ltr_policy_s0.py":
        "LTR-TIGHTEN v2 learned per-bar tighten policy (units RQ-20261129-e8b1-01/-02): fits four small scikit-learn RidgeCV models "
        "(one per stop level) per calendar fold on tens of thousands of state rows replayed from the committed Stage-0 corpora and "
        "committed candles, on a GitHub runner (research-script-run.yml, compute cpu_light, seconds per leg); never on the trainer VM.",
    "scripts/research/tm_bench.py":
        "TM-BENCH trade-management bench: fits LightGBM / logit action-value heads on harness paths replayed from "
        "public Binance Vision candles in a lane container or a GitHub runner. Its queue units declare compute "
        "cpu_long (backend github_runner), never needs_vm_data, so it is never routed to the 6 GB trainer.",
    "scripts/research/exit_holdbias.py":
        "ML-HOLDBIAS-EXIT-MODEL exit-holdbias-v1 harness (RQ-20261101-78fc-05): fits 13 LightGBM value heads x 6 "
        "folds on the committed action-grid labels (~118k check-ins) on a GitHub runner (research-script-run.yml, "
        "compute cpu_long, needs_trainer_resident_data false); never needs_vm_data, never routed to the trainer.",
    "scripts/ml/export_exit_head.py":
        "reads a trained model and writes an artifact; fits nothing. Its heavy "
        "work happens inside train_exit_head.py, which locks.",
    "scripts/ml/exit_head_replay.py":
        "SCORING, not fitting: loads the published exit-head artifact via "
        "lgb.Booster(model_str=...) and calls booster.predict() per trade. Its "
        "footprint is one booster plus a trade frame, not a training matrix.",
}

_HEAVY_LIBS = {"lightgbm", "xgboost", "sklearn", "torch"}


def _module_root(name: str | None) -> str:
    return (name or "").split(".")[0]


def imports_heavy_lib(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_module_root(a.name) in _HEAVY_LIBS for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if _module_root(node.module) in _HEAVY_LIBS:
                return True
    return False


def is_main_script(tree: ast.AST) -> bool:
    """Has an `if __name__ == "__main__":` guard — i.e. it is run, not imported."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        for sub in ast.walk(node.test):
            if isinstance(sub, ast.Name) and sub.id == "__name__":
                return True
    return False


def calls_the_queue(tree: ast.AST) -> bool:
    """A RESOLVED call node, not a mention.

    Deliberately requires `ast.Call` — a string, a comment, or an import of the
    helper without calling it does not count.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = (fn.id if isinstance(fn, ast.Name)
                else fn.attr if isinstance(fn, ast.Attribute) else None)
        if name in _LOCK_CALLS:
            return True
    return False


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None


def scan() -> list[str]:
    gaps: list[str] = []

    # Pass 1 — every declared heavy entrypoint actually locks.
    for rel in HEAVY_ENTRYPOINTS:
        path = REPO / rel
        if not path.is_file():
            gaps.append(f"{rel}: declared a heavy entrypoint but the file does "
                        f"not exist — fix the list rather than deleting the check")
            continue
        tree = _parse(path)
        if tree is None:
            gaps.append(f"{rel}: could not be parsed, so the guard could not "
                        f"look — this is NOT a pass")
            continue
        if not calls_the_queue(tree):
            gaps.append(
                f"{rel}: heavy trainer entrypoint with no resolved call to "
                f"{' / '.join(sorted(_LOCK_CALLS))}. It can collide with a "
                f"training cycle on the 6 GB box. Add "
                f"`take_heavy_queue(\"<label>\")` right after parse_args and "
                f"BIND the result (the flock releases when the fd closes). See "
                f"scripts/ml/_heavy_queue.py.")

    # Pass 2 — the enumeration is complete. A list nobody re-derives goes stale,
    # and a guard over a stale list reports a denominator it never measured.
    declared = set(HEAVY_ENTRYPOINTS) | set(DECLARED_LIGHT)
    for d in ("scripts/ml", "scripts/research"):
        for path in sorted((REPO / d).rglob("*.py")):
            rel = str(path.relative_to(REPO))
            if rel in declared or path.name.startswith("_"):
                continue
            tree = _parse(path)
            if tree is None or not is_main_script(tree):
                continue
            if imports_heavy_lib(tree) and not calls_the_queue(tree):
                gaps.append(
                    f"{rel}: runnable script importing a heavy ML library, "
                    f"classified as NEITHER a heavy entrypoint nor declared "
                    f"light, and it does not take the queue. Add it to "
                    f"HEAVY_ENTRYPOINTS (and lock it) or to DECLARED_LIGHT "
                    f"WITH A REASON — silence here is what let 6 of 7 scripts "
                    f"bypass the protocol unnoticed.")
    return gaps


def _self_test() -> int:
    """Plant the defect this guard exists to catch and require it to fire."""
    import tempfile
    import textwrap

    with tempfile.TemporaryDirectory() as td:
        good = Path(td) / "good.py"
        good.write_text(textwrap.dedent("""
            import lightgbm
            def main():
                _h = take_heavy_queue("x")
            if __name__ == "__main__":
                main()
        """))
        bad = Path(td) / "bad.py"
        bad.write_text(textwrap.dedent("""
            import lightgbm
            # this file totally take_heavy_queue()s, honest
            HELP = "call take_heavy_queue first"
            def main():
                pass
            if __name__ == "__main__":
                main()
        """))
        g, b = _parse(good), _parse(bad)
        if not calls_the_queue(g):
            print("::error::self-test FAILED — a real call was not resolved",
                  file=sys.stderr)
            return 1
        if calls_the_queue(b):
            print("::error::self-test FAILED — a COMMENT and a STRING mentioning "
                  "the helper satisfied the guard. That is the presence-only "
                  "marker failure this guard was written to avoid.",
                  file=sys.stderr)
            return 1
        if not (imports_heavy_lib(b) and is_main_script(b)):
            print("::error::self-test FAILED — the drift classifier would not "
                  "even consider this file", file=sys.stderr)
            return 1
    print("self-test OK — a mention does not pass; only a resolved call does.")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--list", action="store_true",
                    help="print what is covered, then check")
    a = ap.parse_args(argv[1:])

    if a.self_test:
        return _self_test()

    if a.list:
        print(f"heavy entrypoints ({len(HEAVY_ENTRYPOINTS)}):")
        for rel in HEAVY_ENTRYPOINTS:
            print(f"  {rel}")
        print(f"declared light ({len(DECLARED_LIGHT)}):")
        for rel, why in sorted(DECLARED_LIGHT.items()):
            print(f"  {rel} — {why}")

    gaps = scan()
    if gaps:
        for g in gaps:
            print(f"::error::trainer-heavy-lock-guard: {g}", file=sys.stderr)
        print(f"\n{len(gaps)} gap(s). Protocol: "
              f"docs/claude/trainer-resource-protocol.md § Rule 1.",
              file=sys.stderr)
        return 1
    print(f"trainer-heavy-lock guard: OK — {len(HEAVY_ENTRYPOINTS)} heavy "
          f"entrypoint(s) all take the queue, and no unclassified heavy script "
          f"under scripts/{{ml,research}}/ bypasses it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
