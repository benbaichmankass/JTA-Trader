# Frontier scan 2026-12-02

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane `ML-FRONTIER-PREP-20261202`

Skill: `.claude/skills/frontier-research/SKILL.md` (Steps 0–5, the strategy half and the practice refresh). The dispatch for this
lane says **queue no new units, propose them**. So every kept idea below is a *proposed* unit with a run date, carried in the walk-through's
§ 5 (`docs/reviews/2026-12-02-weekly-walkthrough.md`). Gates this adds or changes: none.

## Step 0: last scan's calls

Graded in the walk-through's § 0: 2 hit, 1 miss, 2 unresolved, plus the D2-TSFM drop (hit).

**What changes in this week's triage:**
- Learner-swap ideas for D3 are discounted. Four families tied or lost against LightGBM, and PBO is 0.484 for the arm selection (RQ-20261128-b0f1-01).
- Ideas are weighted toward the exit-now heads, the one ML line passing on disjoint data.

**F4 lever rows still standing:**
- `FRONTIER-LEVER-TABULAR` was dropped 10-23. The TabICL capped-n probe RQ-20261127-7ab1-01 PASSED on a Kaggle T4, so the lever no longer blocks anything.
- `MEASURE-READ-LEDGER-PBO` is queued and was re-dispatched later by the 12-02 reset sweep. **Raised to the manager:** queued across 2 scans. The cost to clear is one Sonnet lane (~$5) to fill the `trial_ledger` PBO column from `pbo.json`.

## Step 0b: standing scoping questions

`pipeline.py --due` was not filtered for M41 this run. **Not done**, carried to next week.

## Step 1: diversity (F2)

`ml_plan_status.py --diversity`:
- **CONCENTRATION:** gbdt holds 14 of 19 open family-tagged items (74%).
- **MANIFEST-CONCENTRATION:** 79 of 109.
- **UNMAPPED-TRAINER:** 9 served models.
- **Untested families with 0 open items:** `rl_bandit` (no history), `ts_foundation_model` (history INDETERMINATE, FAIL; 0 manifests), `deep_tabular`, `conformal_calibration`, `ensemble_stack`.

## Step 2: sources checked (F3)

| source | state | what |
|---|---|---|
| Hugging Face Hub | checked | `hf://models` search "time series forecasting"; `NX-AI/TiRex-2` model card (**licence apache-2.0 on the Hub**, ONNX + safetensors, 38.4M/+44.1M active params, covariates, updated 2026-11-13); `jingang/TabICL` card (**bsd-3-clause**, TabICLv2); `Datadog/Toto-2.0-*` (updated 2026-06-04); `amazon/chronos-2` (updated 2026-06-05); `hf://papers/trending` (no time-series or finance paper in the top 20) |
| arXiv / methods | checked | 2605.04004 (MNQ intraday OHLCV momentum, net of cost, walk-forward 2021–25: **null result**; abstract via search); 2601.05975 DeePM (50 futures, cost-aware objective; secondary snippet); 2611.14539 in-loop deflation (only the reference list was surfaced: **not used**) |
| Lab releases | checked (secondary) | TimesFM-3 (research-only licence), Toto 2.0, TiRex-2, t0-gamma, Timestral (revenue-threshold licence). The roundup is secondary; only the TiRex-2 and TabICLv2 licences were read on the Hub (primary) |
| Quant practitioner | checked | preprints.org 202610.1262 (search width: the net-of-cost winner of a wider search trades less; **unreviewed**, snippet); CXO summary of stop-loss evidence in futures trend (2013) |
| GitHub | not checked this week | allowed: checked 11-25 (every-other-week row) |
| Competitions | not checked this week | allowed: checked 11-25 |

The required rows (HF, arXiv, labs, practitioner) were all checked: **4/4**.

## Step 3–4: triage and ranking

| # | candidate | family | licence (source) | gates | business question | power | p_pass | kept? |
|---|---|---|---|---|---|---|---|---|
| 1 | **TiRex-2 covariate forecasts as features for the pullback CLOSE exit head** | ts_foundation_model | Apache-2.0 (primary, Hub card) | data ✓ (c2f1-01 point-in-time table pattern); compute ✓ CPU; latency ✓ (ONNX, no torch on the money box, mirror-publish); leakage: hold out bars after 2026-07 (the paper date) | D8 exit-now on `ada_pullback_2h` / `trend_donchian_eth_4h`: does it raise the +0.049 R/trade head? | unit = folds; a4c1 had 5 folds with all 5 positive; MDE +0.01 R/trade needs ≥ 8 folds → **redesign to ≥ 8 purged folds before filing** | 0.20 | **kept → P-6** |
| 2 | TabICLv2 as a D3 learner | tabular_foundation_model | BSD-3 (primary) | all pass (7ab1-01 feasibility PASS) | D3 entry | — | 0.05 | **dropped: business gate.** The D3 learner is not the binding constraint (walk-through Q2: CatBoost, FTT, MLP and ensemble all lost; out-of-time recipe edge +0.003 ± 0.033). |
| 3 | TimesFM-3 | ts_foundation_model | research-only (secondary) | licence: serving is an operator decision | D2/D3 | — | — | dropped: licence (offline only), and #1 covers the family |
| 4 | Timestral | ts_foundation_model | revenue-threshold (secondary) | licence | — | — | — | dropped: licence |
| 5 | DeePM-style cost-in-objective training | deep_sequence | paper only | compute: no implementation | NT8 / futures entry | — | — | dropped for now: no code. Its *idea* (cost in the objective) is passed to the NT8 lane as a design note (P-5) |
| 6 | Intraday OHLCV momentum on micro futures | rule_baseline | — | business: a documented null net of cost (2605.04004) | NT8 entry horizon | — | — | **dropped, and the null passed to the NT8 lane** as a horizon constraint (P-5) |

**Kill criterion for #1:** the TiRex-2 arm's paired delta vs the head without it is ≤ 0 R/trade, or its CI includes 0, at ≥ 8 folds. A fail closes *this* configuration only: TiRex-2, these covariates, this head, this horizon.

## Strategy half

**None this week, because** `perf-followup` Track 3 owns it when a performance review ran. The PERFORMANCE lane runs this evening.
One gap is noted for that lane: no **futures-native** strategy is on the NT8 roster. Every NT8 leg so far is a transfer.

## Run record

The `frontier` block of `comms/ml-plan/20261202T1930Z-ML-FRONTIER-PREP.json`.
