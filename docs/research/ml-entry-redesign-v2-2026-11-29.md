# ml_entry (D3) redesign v2: abstain first, then family, then hedged target. Registered design (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · registered before any run · Gates this adds or changes: none.
> Operator 2026-11-29 (popup, verbatim option): *"Keep, speed redesign (Recommended)"*. Supersedes nothing in
> [`ml-entry-redesign-2026-11-28.md`](ml-entry-redesign-2026-11-28.md) (v1: R1 linear meta CLOSED, R2 xs-ridge FAIL); v2 changes what v1 did not.
> Row: `ML-ENTRY-REDESIGN`. Programme subject `ml-entry`.

## 1. What v1 left standing (read from the row note; not re-measured here)
- Base recipe +0.0030 R/decision (n 71,334, 8 dev folds); 33 levers, 0 PASS; side follows regime (corr 0.89 over 13 folds).
- v1 R1 linear meta: n 349, INDETERMINATE (arm n < 3000); R1 threshold-at-prevalence delta +0.0050 t 0.56. v1 R2 xs ridge FAIL (+0.0022, se 0.0024).
- Live bybit_2, 74 closes 11-02..11-28: actual -15.45 R; bracket-only replay about -26.1 R; desk closes about +11.6 R. **The bar a redesign must beat is the bracket-only counterfactual, not the desk-assisted number.** Since 11-18: -0.50 R/trade (n 38, t -3.96, exploratory date).

## 2. Why v2 differs from v1
v1 changed the *side* (rule-picks-side) and the *book* (cross-section). Neither touched the two things the live data points at: the recipe earns only in some market states, and the loss is regime-timed beta. v2 therefore (A) stops trying to pick winners per decision and learns **when the recipe should be silent**, (B) isolates the **family** change from the target change, (C) tests a **beta-hedged** target as a paired trade.

## 3. Arms (3 graded; everything else descriptive). Fastest first; each unit runs free compute.
| Arm | Definition (fixed now) | New thing | Baselines | Needs |
|---|---|---|---|---|
| **V2-A `abstain_state`** (AMENDED 2026-11-29 before any run) | A fixed rule picks the side (sign of `ret_168`) and the registered bracket applies. A ridge on MARKET-STATE features only (btc_ret24, btc_vol24, btc_ret168, btc_vol_pct90d, breadth_up24; one value per decision bar, same for every symbol) predicts that bar's mean rule-side net R; the rule trades on the bar only when the prediction > 0. Label = per train bar, mean over its rows of the rule-side net R (labels only, so no in-sample model leakage; the recipe's own model scores are NOT used). | abstention target; family linear | take the rule side every time (`rule_always`); random abstain at the same take rate (100 seeded draws) | harness arm `abstain_state` (built, merged), unit RQ-20261129-e7a1-01 |
| **V2-B `mlp_rank`** | Shallow MLP (2 x 64, weight decay, early stop on an inner time split) on per-bar rank-gaussianised features, same per-side bracket-R label, same tau policy as the recipe. | family only (non-gbdt, non-linear); target UNCHANGED | the registered recipe refit per fold; gbdt twin reported | harness arm `mlp_rank` (built), unit RQ-20261129-e7a2-01; control = the same MLP on shuffled train labels (placebo) |
| **V2-C `resid_pair`** | Target = 24 h forward return of the coin minus beta x BTC forward return (beta from the train span, 30 d rolling), in ATR units; ridge. Trade = coin leg + opposite BTC hedge leg when \|pred\| > tau fixed on the train span; both legs pay the full cost stack. | beta-hedged target and paired execution | recipe; matched-random side on the same entries | harness arm `resid_pair`; BTC leg series |

## 4. Rules (registered before any run; never changed after a result)
Population: the 60-perp frozen universe, 8 dev folds, net of fee 11 bps rt + slippage 3 bps + funding 1 bps/8 h, week-clustered se. Šidák over k = 3 graded arms => t >= 2.39.
- **PASS** iff n >= 3000 decisions (A: >= 120 traded days) AND delta vs the recipe >= +0.010 R/decision AND delta vs its matched-random control >= +0.010 AND t >= 2.39 AND positive in >= 6 of 8 folds AND >= 3 of 4 years.
- **FAIL** iff n at floor AND delta + 2.39 se < +0.010. **INDETERMINATE** otherwise (a live outcome, stated now).
- PBO over all v1 + v2 arms is reported (`pbo_cscv.py`, 16 ISO-week blocks); >= 0.5 is stated beside any PASS, not a gate.
- A dev PASS opens ONE confirming read on 2025-10-01..2026-11-20 at `holdout_lock.bar_for(N)` (32 overlapping reads already ledgered, so M13 bar at N >= 33). A number measured only over the grading window never promotes.
- **Replacement bar:** a PASS becomes a Tier-3 challenger packet only if, replayed on the 74 live closes' window, it beats the bracket-only counterfactual (-26.1 R gross, same basis), stated with its own population.
- The live ml_entry stays on bybit_2 at current size until a tested replacement beats it (operator 2026-11-29; no demotion into an empty slot).

## 5. Dependencies and order (no waiting on data)
V2-A first (no new model plumbing, answers "is there any state in which the recipe earns"). V2-B and V2-C are independent of A and of each other. d3e1-01 (long_trend_gate, INDETERMINATE +0.0193 t 1.74) is the trend-rule baseline inside A, not a separate dependency. Harness builds are one row each under `ML-ENTRY-REDESIGN`; unit YAMLs (id band RQ-20261129-e7a?-NN) are authored the day each arm lands, each citing this doc as its registered rule.

## 6. Calls (graded at the next weekly ML review)
V2-A PASS dev (p 0.15); V2-B PASS (p 0.10); V2-C PASS (p 0.10); at least one (p 0.30); PBO < 0.5 (p 0.5).
