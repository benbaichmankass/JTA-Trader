# Weekly walkthrough 2026-12-02

> **Doc status:** `unknown` · category `unknown` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

> Several lanes write this one brief: **PERFORMANCE** (lane `PERF-REVIEW-PREP`), **ML + FRONTIER** (lane `ML-FRONTIER-PREP`) and
> **PRACTICE REFRESH**. A section another lane has not landed yet is simply absent. On a collision, the later lane merges `main` first.

<!-- ML-FRONTIER-PREP:START -->
# MODEL track — /ml-review 2026-12-02: the frozen `ml_entry` booster the operator reverted to on 11-25 lost 9.3 R over its first 35 real-money trades, and half its closes were cut by the live trade review with none reaching TP, so this week's plan attacks the exit side and the regime term (U1–U5)

Lane `ML-FRONTIER-PREP-20261202` (dispatched by Manager Session 2026-12-02a). It runs `/ml-review` and `/frontier-research` in full.
Records: `comms/reviews/ml-review-20261202-193000.json` · `comms/ml-plan/20261202T1930Z-ML-FRONTIER-PREP.json` ·
[`docs/research/frontier-scan-2026-12-02.md`](../research/frontier-scan-2026-12-02.md) ·
[`docs/research/practice-review-2026-12-02.md`](../research/practice-review-2026-12-02.md).
Gates this adds or changes: none. This lane queued no unit and edited no config. Every proposal below is labelled MODEL or TRADING and maps to a row or a proposed unit with a run date (§ 5).

**Assessment: `investigate`.** For the second week running the trainer cannot gate-check any of the 9 served models with a consumer ("no registry entry"), so there is no gate packet for any order-changing model (C1). Serve parity for the real-money ML legs is still unread (C5). Overlay C11 could not be read: the relay rejected the batch (§ 4).

## S. Scoreboard

Source: `GET /api/bot/performance?window=7d|30d|all`, read ~18:35Z 12-02. R is on the declared signal-time risk; `rCoverage` is 1.0 on every block. The PERFORMANCE section owns the $ scoreboard.

| book | 7d trades · ΣR | 30d trades · ΣR | lifetime trades · ΣR |
|---|---|---|---|
| real money | 42 · **−15.63** | 111 · −25.82 | 584 · −182.00 |
| mirror (`paperPortfolio`) | 44 · −15.31 | 126 · +18.37 | 281 · −18.76 |
| paper (all) | 116 · −39.86 | 489 · +36.21 | 2,170 · −118.28 |

| ML leg | book | trades · ΣR · R/trade | would a sceptical quant believe this leg has edge? |
|---|---|---|---|
| `ml_entry` (Foxhound-1, frozen `ml_decision_entry_v1` since 11-25 ~19:10Z; D3 + Labrador-1b TP revision D7) | real money (`bybit_2`) | 7d **35 · −9.27** · −0.265; 30d 93 · −20.17; lifetime 94 · −19.11 | **No.** The Stage-0 record is +0.0371 R/decision over n 907 with t ≈ 1.03, on a year that has now been read 27+ times. The recipe's out-of-time edge is +0.003 ± 0.033. All three post-training reads of the frozen booster are negative: −0.092 (n 342), −0.058 (n 118), and now −0.265 live (n 35). |
| `ml_entry` | mirror | 7d 35 · −9.19 | same decisions as above |
| `ml_entry_eq_struct` (Foxhound-4) | real money (`alpaca_live`) | lifetime 1 · −0.11 | **Marginal, improving.** The dev-window record is +0.492 R/trade (n 207, clustered t 2.06). This week a SYMBOL-HOLDOUT read passed on disjoint symbols: +0.354 R, se 0.073, n 244 (RQ-20261129-c5a1-03). The out-of-time read is still at n 6 (c5a1-02, INDETERMINATE). |
| `ml_entry_v2` (Foxhound-2) | paper (`bybit_1`) | 30d 24 · −8.59 | No. It failed W1. |
| `ml_entry_eq` (Foxhound-3) | paper (`alpaca_paper`) | 30d 6 · −4.77 | No. The struct model beat it. |

**`ml_entry` lost 9.27 R of the real-money book's 15.63 R this week (59%).** All 35 of its 7-day trades were frozen-v1 decisions: the first of these closes opened 2026-11-26T16:04Z, after the repoint (`/trades/closed?account_id=bybit_2&since=2026-11-25T19:10Z`, 36 ml_entry rows, 11 winners, mean −0.41%/trade, 22 shorts / 14 longs).

## 0. Prior calls (Layer 0)

`review_followthrough.py` read 3,303 pipeline items and 2,304 checklist rows. **ml-review:** 7 filed in the 7-day cohort, 1 done; backlog 13 open, 85% due, median age 52 d, 0 with no owner. **frontier:** 23 filed, 2 done, 1 killed; backlog 45 open, 78% due, median age 14 d, **5 with no owner**.

| call (2026-11-25) | p | check, re-run as written | grade | action happened? |
|---|---|---|---|---|
| 1. The P-2 fresh-window read of frozen v1 PASSES | 0.25 | RQ-20261119-b9d0-02: **indeterminate**, 46 fresh decisions < 60. Re-read RQ-20261130-b9d3-01 is queued | **miss** (rule: indeterminate = miss) | yes, ran |
| 2. `ml_entry` real-money lifetime ΣR stays < 0 | 0.70 | `/performance?window=all`: −19.11 R, n 94 | **hit** | — |
| 3. `live_decay_cusum` does not trip on `ml_entry` | 0.85 | **pass**: S 4.45, peak **7.24**, h 8.02, n 95 | **hit** (peak is 90% of h) | — |
| 4. BTC fc-pcv-v2 `/shadow/drift` KS ≥ 0.20 | 0.65 | **KS 0.186**, PSI 0.033, verdict `moderate`, ref n 3,321 / cur n 707 | **miss** | the stage-guard no longer demotes it either |
| 5. A D7 and a D8 iteration unit are queued by 12-02 | 0.50 | D8: 13 units ran this week, so D8 is covered. D7 (`ml-entry-tp-revision`): **0**, and its only unit, RQ-20261112-0f87-03, is overdue | **miss** (both slots required) | D8 yes, D7 no |
| 6. The promotion-rule re-grade classifies `ml_entry` as not qualifying | 0.85 | `docs/research/promotion-rule-grade-window-2026-11-25.md` § 2c: **the leg keeps its record**; the *served refit* had no disjoint number. Operator: "Keep live, revert model" | **miss** | yes: repointed to frozen v1 (#28890) |

**Frontier calls (11-25 scan):**
- **Read ledger:** hit. The `holdout_reads.jsonl` read count is cited in the re-grade.
- **PBO/CSCV:** hit. RQ-20261128-b0f1-01 found PBO **0.484** over 12,870 splits for the 13 f1a0 arm configurations, so arm selection was no better than a coin.
- **Fresh-window confirmation:** miss. It is underpowered at n 46.
- **Dropped D2 TSFM:** hit; D2 parity is still open.
- **Dropped triple-barrier libs:** hit.
- **TabAbax drop and exit-policy replay drop:** unresolved.

Footer: 2 hit · 4 miss. Brier over these 6 resolved calls is 0.26 (`INDETERMINATE`, < 10 resolved). Last week's p's were overconfident on the rule-shaped calls (4 and 6).

## 1. CHECKS (numbers only)

**Headline numbers:** ML changes **14 of 94** rostered account-legs and **4 of 16** real-money account-legs. The four are `bybit_2` `ml_entry`, `bybit_2` `trend_donchian_xrp_4h` under the D4 reduce, `alpaca_live` `ml_entry_eq_struct` and `velotrade_1` `ml_entry`. Source: `config/accounts.yaml` × feed consumers × `config/overlay_policy.yaml`, re-parsed today; `tradeify_1` is `dry_run` and is not counted. **First broken C4 hop:** desk decisions **H1 15 → H2 0** (recorded but never learned from).

| # | state | numbers (population) |
|---|---|---|
| C1 trainer + registry | **finding** | trainer-vm-diag [#30960](https://github.com/benbaichmankass/JTA-Trader/issues/30960). The service is idle between runs and the timer is active. Cycle 12-02T01:46–01:55Z trained **24**, skipped 1 (`mes-execution-quality`, empty dataset, by design), failed 0, rc 0. The 08:11Z cycle resumed with everything done. 0 `manifest_oom_red_flag`. Builds rc 0. Stage-guard: **demote [] · hold 100 of 100** (BTC fc-pcv-v2 is no longer proposed). **`gate-check` returns "no registry entry" for all 9 models with a consumer, for the 2nd week** (row `ML-REGISTRY-SERVED-MODELS-NO-STAGE`, queued, due today). Disk 77% (75 of 97 G), down from 86%. The registry tail printed JSON, not the table; stage counts come from `--plumbing`. |
| C2 freshness | finding | `ml_plan_status.py --plumbing` rc 1: **131 flags** over 85 plan items (114 UNPLANNED, 11 CLOSED-OPEN, 5 STALE, 1 OPEN-DONE). **This run resolved 16** (§ 3, now 115). `TRAINING-STALENESS`: 0 stale and 0 never-trained of 25 scanned; 1 `awaiting_source`. `REGISTRY-STAGES-CHANGED`: advisory 3 / shadow 16 / candidate 80 / research_only 1, against a plan of 3/21/72/1 (unchanged 4 weeks). **ADVISORY-SILENT (untracked): Labrador-3 `exit-head-pullback-2h-v1`, last row 11-30T22:00Z.** |
| C3 business use | ok (lines below) | `ml_order_changers.py`: 10 feed rows with a consumer (9 distinct ids). Foxhound-1 0.0371, n 907, t 1.03, 3,453 trades to confirm. Foxhound-4 0.492, n 207, cse 0.239, 196 trades to confirm. Labrador-1b 0.0081, n 868, se —. Beagle-1 n 1,830, mean —. Labrador-2 changes no order. **Labrador-3 and Labrador-4 have NO POWER RECORD.** Foxhound-2 −0.116. Foxhound-3 0.039. |
| C4 learning chain | finding | `ml_learning_ledger.py` (7 d to 18:14Z). H1: desk 15 / live-review 35. H2: **0** / 43. H3: — / — (no consumed-ids ledger). H5 scored 198. H6 promoted 0. H7 order-changing legs 6 (3 real-money/prop; ESTIMATED). `trade_closes` and `paths_corpus` H1–H3 are `could_not_look`. |
| C5 serve parity | **could-not-look** | There is no registry entry, so gate-check `live_parity` cannot run. Owner row `ML-LIVE-PARITY-ML-LEGS` is queued, due today, and carries 6 pipeline items. |
| C6 champion/challenger | finding | No trainer gate-check is possible (C1). In-unit comparisons this week shared folds, rows and costs. **Exit-now heads:** pullback CLOSE a4b1-01 PASS, then confirmation **a4c1-01 PASS: +0.0494 R/trade, 5/5 folds, above the control q0.99**; donchian neg25 on a third disjoint universe, **f4d8-01 PASS +0.0522**; D7 partial50 7d3a-01/03 PASS. **D3 learner swaps:** FT-Transformer fc31-01 FAIL, MLP e7a2-01 FAIL, pair/residual c7d1/d7a1 FAIL, cross-section a1e0-02 FAIL. |
| C7 drift | watch | (a) Plan-only scan: success, 19 rows, **0 drifted**. `/shadow/drift` BTC fc-pcv-v2 **KS 0.186 / PSI 0.033** (`moderate`), after 3 weeks at ~0.50. The two instruments now agree. (b) `live_decay_cusum`: `ml_entry` no trip, **S 4.45, peak 7.24, h 8.02, n 95**; `ml_entry_eq_struct` n 1, indeterminate. |
| C8 concentration | finding | `--diversity`: **CONCENTRATION gbdt 14 of 19 open family-tagged items (74%)**; manifests 79 of 109; 9 served models `UNMAPPED`. `ts_foundation_model` and `tabular_foundation_model` have 0 manifests, and `rl_bandit` has no history at all. |
| C9 research landed | ok | 123 ML-tagged results since 11-25T20Z (units with `iteration.subject_kind: ml_model`, `ml_bakeoff` or `ml_consumer`; dated by record `generated_at`): fail 60 · indeterminate 27 · pass 28 · not_applicable 7 · no_action 1. **`ml_entry` subject: 24 results, 0 PASS** (10 indeterminate, 9 fail). |
| C10 DSR | finding | `dsr_probation.py`: `ml_entry` and `ml_entry_eq_struct` are **`not_computed`**; 8 of 12 production legs are on probation. |
| C11 overlay CUSUM | **could-not-look** | The vm-diag batch was rejected at validation: an auto-appended footer line was parsed as a path (run 46939832733). Chased once; filed in § 4. |
| live vs backtest | **finding** | `live_vs_backtest.py --leg ml_entry` (config cut applied at 2026-11-03T20:44Z, clone deepened): **BELOW_BACKTEST** on realMoney, n 91, live −20.36 R vs band p5 −14.34 / p50 +3.14, **percentile 1.3**. Mirror: n 90, −20.27 R, percentile 1.2. Fidelity check `faithful`. The script's own routing is "fidelity/regime investigation unit". **None is queued.** `ml_entry_eq_struct`: INSUFFICIENT_N (1 real / 4 mirror). |

**Weekly progress lines:**
1. Data coverage: `could_not_look`, 2nd consecutive week. No per-family share instrument exists (P-11).
2. Features in use: `could_not_look`, 2nd week.
3. Retrain freshness: the served ENTRY artifact is frozen `ml_decision_entry_v1`, **deliberately not retrained** (operator 11-25 revert). The weekly-cadence red line does not apply while the revert stands. This is INFERRED from `ml/served/ENTRY_SERVED.json`.
4. Live vs held-out: frozen v1 live **−0.265 R/decision** (n 35, 5 symbols, 7 d), against its held-out +0.0371.

## 2. ANALYSIS

### Q1. `ml_entry`: why it loses, and this week's plan to make it win *(real money; MODEL + TRADING)*

> **Operator direction, 12-02 ~18:35Z (relayed by Manager 12-02a), verbatim:** *"don't bother coming to me with a demotion call for ML entry. We just need to figure out what we're doing this week to make it a winning ML instead of a losing one."* This section is therefore a diagnosis and an iteration plan. It makes no demotion proposal.

**Diagnosis (MEASURED).**
- **The size of the problem:** live real money is 94 · −19.11 R. `live_vs_backtest` reads BELOW_BACKTEST at percentile 1.3 (n 91, config cut 11-03).
- **The exits:** the frozen-v1 closes since the 11-25 revert (`/trades/closed?account_id=bybit_2&since=2026-11-25T19:10Z`, n 36) break down as:

| exit | n | Σ pnl% | mean pnl% | winners |
|---|---|---|---|---|
| **closed by live trade review** (`live_review_close`) | 18 | −1.44 | −0.08 | 8 |
| stop loss (incl. structure-trailed SL) | 18 | −13.42 | −0.75 | 3 |
| **take profit** | **0** | — | — | — |

- **By side:** shorts 22 · mean −0.43%; longs 14 · −0.39%. Side is not the split.
- **By symbol** (mean pnl%): ADA −0.09 (n 8), SOL −0.37 (5), BTC −0.44 (7), XRP −0.57 (7), ETH −0.58 (9). Small n: no symbol filter is justified (and per-symbol results never gate, ML-UNIVERSE-RULE).
- **Cost per R:** `could_not_look`. The closed-trades payload carries no stop distance. ML-PRIMARY's cd01-01 says **cost is not the driver** (R1 COST-NOT-DRIVER).
- **The decomposition already measured** (ML-PRIMARY, cd01-01): the served gap of −0.13 R is about **regime −0.200 + selection −0.011**.
- **What this adds: the live book is not the backtested exit policy.**
  - The Stage-0 band is `ml_entry`'s live bracket: SL 2×ATR14, TP 1.5 R, structure trail `pivot=5;sl_only`, and the TP revision `ml_first_passage, extend_only`.
  - Live, half the trades are cut by the trade desk before either barrier. No trade reached TP: the desk cut the potential winners, and `extend_only` moved TP further out.
  - RQ-20261127-cb1a-01 (113 packages) reads **hold +0.10 R vs close-at-bar-1 −0.04 R** (INDETERMINATE). Its direction says early closing costs money.
  - Hypothesis (c), fidelity, is therefore **live through the desk**, not through fills. Regime (b) remains the bigger measured term.

**This week's ranked plan.** All in-hand data, free compute. None repeats a family ML-PRIMARY has already read: features v2, breadth, ensemble, conformal, residual, ridge, selectivity, GRU/TSFM/TabPFN, learner swaps.

| rank | unit (proposed; ML-PRIMARY authors) | question | decision it changes | run |
|---|---|---|---|---|
| **U4** (first) | **Structure trail vs fixed SL**: on frozen-v1 crypto decisions, `pivot=5;sl_only` against a fixed SL, paired, net of cost. ML-PRIMARY found no crypto read (the equity one is ML-ENTRY-EQ-STRUCTURE-RETEST). 15 of 18 live SL exits were losers. | Is the trail cutting trades that would have reached TP? | trail setting on ml_entry | ML-PRIMARY authors; ~12-04 (harness `ml_entry_tp_revision.py`) |
| **U1** | **Desk-close effect on ml_entry**, run as a **filter** (`--strategy ml_entry`, real money) on the existing `ltr_close_class_noc.py` (RQ-20261112-c1a5-01), not a new harness | Does the desk's close help or hurt *ml_entry* trades? Across all classes, c1a5-01 reads close vs hold **+0.361 R/package** (CI [+0.130, +0.559], 21 priced < 30, INDETERMINATE; +0.071 without W48), i.e. the desk *helped*. This is the opposite sign to the hold-minus-desk framing here. | the desk's treatment of ml_entry | re-runs when priced ≥ 30 (~mid-Dec at ~0.7/day) |
| **U3** | **Regime gate**: routed to **W1/W3 (PR #30978**, long gates on frozen v1 out-of-time 2025-10..2026-10). The 2021 window would sit inside v1's training era. | regime term (−0.200) | a regime OFF-cell (regime-selectivity rules) | per #30978 |
| **U5** | **Taker-flow** columns, once `ML-FS-STORE` confirms point-in-time | new information | entry inputs | ML-PRIMARY checks 12-05 |
| ~~U2~~ | **Spent**: RQ-20261101-383f-02 already graded `extend_only` vs fixed on the sealed year: Δ −0.0029 R/trade, se 0.0053, n 11,240 (no edge, no harm; kept for TP-doctrine clause 2). The live-since-11-25 slice is too small to read. | — | — | dropped |

Order agreed with ML-PRIMARY: **U4, then U3 (via #30978), then U1 as a filter.** The diagnosis still stands: no TP fills live, and half the closes are desk closes. But the existing evidence says the desk *saves* R on average (c1a5-01). So the loss sits in the 18 SL exits (Σ −13.4%), which is U4's question, and in the regime term.

**CUSUM.** It has not tripped (peak 7.24 vs h 8.02). A trip is an **iteration input** (drift-remediation § "A live model is the baseline"). It moves U3 to the top. It is not a demotion proposal.

**The cb1a-01 sign conflict** (+0.10 R held vs the journal's −0.2 R/trade): cb1a pools paper books and uses its own R basis. U1 is restricted to real money and the declared signal-time R, so it settles the question.

**Other MLs in the iterative stage (same direction):**
- **`ml_entry_eq_struct` (Foxhound-4):** the symbol-holdout read passed (c5a1-03 +0.354 R). Next is the out-of-time read c5a1-02 (n 6, accruing on live dates) and the CPI-calendar arm 6602-02 (queued, read `not_applicable`; re-check its route). No new unit.
- **Exit-now heads (Labrador-3/4):** P-4 and P-6.
- **Labrador-1b TP revision:** its sealed-year read is spent (383f-02, Δ −0.0029 R). The D7 orphan (0f87-03) stays a P-2 question for the live slice.
- **Beagle-1 overlay:** its iteration RQ-20261112-0f87-02 is overdue. Re-run or re-author (iteration-orphans).
- **`ml_entry_v2` (paper):** no new unit; it shares U1–U4's findings.

### Q2. Why every D3 lever fails *(MODEL; capacity)*

- **The pattern:** 24 `ml_entry` results this week, 0 PASS. Four learner families (CatBoost, FTT, MLP, ensemble) all fail against LightGBM. Feature arms (derivatives, IV, funding, positioning, macro) are all INDETERMINATE or FAIL.
- **PBO 0.484** (b0f1-01) says arm *selection* is a coin flip.
- **Competing explanations:**
  - (i) The learner is the bottleneck. Eliminated: four families tied or lost.
  - (ii) Feature gaps. Weakened: 6 feature families, none passed.
  - (iii) The target/decision has ~no edge at this horizon and cost: the out-of-time +0.003 points here.
  - (iv) The tests are underpowered. Partly true: several INDETERMINATEs are n-limited (a1e0-01 n 349 < 3,000).
- **Implication:** another learner or feature variant on D3 crypto has low expected value per dollar. The frontier scan therefore **drops TabICLv2-for-D3** despite a clean BSD-3 licence and a passed feasibility probe (7ab1-01).
- **Rejected alternative:** re-queue dbf8-02. It would test (i), which is already eliminated.

### Q3. Exit-now heads are the one ML line passing on disjoint data *(TRADING; D7/D8)*

- **The record:** CLOSE on pullback twins passed, then confirmed on a disjoint set: a4c1-01 +0.049 R/trade, 5/5 folds. The neg25 donchian head passed on a third disjoint universe (f4d8-01 +0.052). Partial50 passed twice (7d3a-01/03). All are net of cost, on twin corpora, not the money legs' own trades.
- **Where they act:** they serve only on the `_hd` twins on the `bybit_1` demo floor (Labrador-3/4), with no power record. Labrador-3 has been silent since 11-30 22:00Z.
- **Hypotheses for the silence:** (a) no open `ada_pullback_2h_hd` position (expected); (b) an emit fault. Checked: the plumbing reports `last_seen` only, so this is unresolved.
- **So:** the next decision is whether the twin-corpus evidence is enough for a real-money proposal on `trend_donchian_eth_4h` / `ada_pullback_2h`. Under OPERATING-PLAN § 2 a Stage-0 pass goes straight to real money. The open question is whether a twin corpus *is* the leg's Stage-0 (P-4, routed to `ML-EXITHEAD-VALUE`, landed_unproven, due today).
- **Rejected alternative:** soak first. That is retired.

### Q4. NinjaTrader futures account *(MODEL + TRADING; input to `ML-ENTRY-NT8-FUTURES`, not a duplicate)*

- **Account state:** the row is `in_flight` (lane session_01AFoLuLRvbm9QN8LFde1vQz, priority 1). `nt8_sim` and `nt8_live` are `dry_run` with empty rosters. The 11-29 R2b round trip records NT8 rejecting NTBRT2 for **no CME market-data entitlement**.
- **Three inputs this review can give that lane:**
  1. **Horizon and cost.** An OHLCV-only intraday momentum test on MNQ, walk-forward 2021–25 net of costs, is a documented **null** (arXiv 2605.04004, primary, abstract read). Register the NT8 pooled entry at a decision horizon of hours to days, with ≥ 2 ticks + commission per side in the filter fixed before the run.
  2. **The ml_entry lesson.** Serve a frozen booster whose promoting number is disjoint, and read it out-of-time before real money. Never use refit-and-repoint on a grading window.
  3. **Data.** Training history cannot come from NT8 until the entitlement exists. Use a non-NT8 futures history with a declared parity check against NT8 fills.
- These go on the row as a note (P-5). The lane decides the design.

### Q5. Concentration and frontier *(MODEL)*

- gbdt holds 74% of open items. The scan keeps **one** genuinely different family: **TiRex-2** (Apache-2.0, ONNX weights that run on numpy + onnxruntime with no torch, native past/future covariates). It is proposed as a forecast-feature source, gated on the `MLP-F-COVARIATE-TSFM` table that passed this week (c2f1-01).
- Its business question is the D8/D7 exit decision, not D3. Q2 says D3 is not learner- or feature-bound. So the value is higher where a head already passes.
- **p_pass 0.20.** Details: [`frontier-scan-2026-12-02.md`](../research/frontier-scan-2026-12-02.md).

## 3. Decisions (calls, each with a pre-registered check)

| id | call | p | check (command · rule · resolves) |
|---|---|---|---|
| ML-20261202-1 | `ml_entry` real-money lifetime ΣR < 0 at the 12-09 read | 0.80 | `/performance?window=all` real-money `perStrategy.ml_entry.totalR` · hit if < 0 · 12-09 |
| ML-20261202-2 | `live_decay_cusum --leg ml_entry` trips (S ≥ h) by 12-09 | 0.35 | `python3 scripts/research/live_decay_cusum.py --leg ml_entry --out <dir>` · hit if verdict ≠ pass · 12-09. A trip is an **iteration input** (U3 moves to the top), not a demotion proposal (operator 12-02). |
| ML-20261202-3 | U4 shows the `pivot=5;sl_only` trail loses R vs a fixed SL on frozen-v1 crypto decisions (paired Δ < 0 net of cost) | 0.40 | U4 result record · hit if trail − fixed < 0 · void if not graded by 12-09 |
| ML-20261202-4 | RQ-20261130-b9d3-01 (fresh-window re-read) reads PASS | 0.15 | `research/results/RQ-20261130-b9d3-01/*.jsonl` verdict · hit if pass · on grade |
| ML-20261202-5 | No D3 crypto result graded 12-02..12-09 PASSES | 0.80 | C9 filter, subject `ml-entry` · hit if 0 pass · 12-09 |
| ML-20261202-6 | BTC fc-pcv-v2 KS < 0.20 again on 12-09 | 0.65 | `/shadow/drift?model_id=btc-regime-15m-lgbm-fc-pcv-v2` · hit if ks < 0.20 · 12-09 |

**Plan loop write-backs this run:** `docs/plans/ml-plan-items.yaml`:
- 11 CLOSED-OPEN items set to `done` with their ref state (ML-R7, P1, D4, F5, F6, M4, F29, F33, F34, V5, V6).
- 5 STALE items set to `parked`, because the ref row was dropped (ML-R5, R6, N1J, X3, M6). X3 is superseded by a4b1/a4c1.
- Flags 131 → 115. Left: ML-D6 OPEN-DONE (the owner row `ML-SHARD-TRUNCATED` is `landed_unproven`; its owner closes it) and 114 UNPLANNED (P-10).

**Backlog drain (hard gate):** 62 open ML items. Population: origin `ml-review`, `routed_to` ML*, or `[ml]`/`[refinement]`. All 62 were triaged against their owner row's live state:
- **kept_open 56**: the owner row is live (42 queued, 12 landed_unproven, 2 in_flight).
- **kept_open_reroute 6**: the owner is gone or unnamed. These are PI-20261111-TX7TX2ZN-0002 (DRIFT-REMEDIATE, now drift-clean → P-8), PI-20261117-ZZUFKM1F-0002 (ML-PRIMARY-6 session ended) and PI-20261118-EUWZZMDP-0001..0004 (no owner since 11-18).
- `count_untriaged` 0; resolved 0; fixed_now 0. The triage lives in the record only: no store writes this run (§ 4).

## 4. Not done

- **C5 and C11 could not look.** C11 was chased once. The relay failure is itself a finding (P-9).
- **Live-API degradation, ~18:15–19:00Z:** `/shadow/drift` returned 500 after 52 s, `/performance/trade-series` 502, and the work store 502 once. All recovered by ~19:00Z with 24–61 s latency. **This is handed to the HEALTH lane**, not diagnosed here.
- Backlog triage was not written back item by item (no `--redate` calls). The disposition table is in the review JSON.
- The registry table could not be read (`list-models` printed JSON). Stage counts come from `--plumbing`.
- No practice principle was revised. The new sources this week are unreviewed preprints read at abstract or snippet level ([practice-review-2026-12-02.md](../research/practice-review-2026-12-02.md)).

## 5. Proposals → row / unit → due_by (audit-outcome contract)

| P | proposal | track | row (owner) or proposed unit (run date) | due_by |
|---|---|---|---|---|
| P-1 | **ml_entry this-week iteration plan U1–U5** (Q1): agreed with ML-PRIMARY after an overlap check: U4 structure trail vs fixed SL (new), U3 regime gate via W1/W3 (#30978), U1 as an ml_entry filter on c1a5-01 (re-run at priced ≥ 30), U5 taker-flow after the ML-FS-STORE check; U2 dropped as spent (383f-02). | MODEL + TRADING (U1) | **proposed units**, subject `ml-entry`; author ML-PRIMARY; U4 ~12-04, U5 check 12-05, U1 at priced ≥ 30; roadmap L-ML-LIVE | 2026-12-09 |
| P-2 | **D7 TP revision has had no iteration for 2 reviews** (orphan-overdue RQ-20261112-0f87-03). Propose a paired unit: revised TP vs original TP on the same frozen-v1 trades (sealed year + live since 11-25), net of cost, decided on the left tail and the mean. | MODEL | **proposed unit**, subject `ml-entry-tp-revision`, run 2026-12-05; row `ML-ENTRY-TP-REVISION` (landed_unproven, L-ML-LIVE) | 2026-12-06 |
| P-3 | **Served models have no trainer registry entry (2nd week)**, so no gate-check, parity or cost gate for any order-changer. Raise priority. | MODEL | row `ML-REGISTRY-SERVED-MODELS-NO-STAGE` (manager; map roadmap → L-ML-LIVE) | 2026-12-09 |
| P-4 | **Exit-now heads to real money?** Decide whether the twin-corpus passes (a4c1-01, f4d8-01, 7d3a-03) count as the Stage-0 of `ada_pullback_2h` / `trend_donchian_eth_4h`. If yes, a data-backed Tier-3 proposal. Add power records for Labrador-3/4, and add Labrador-3's silence to `plumbing.tracked`. | TRADING | row `ML-EXITHEAD-VALUE` (landed_unproven, M25) | 2026-12-05 |
| P-5 | **NT8 ML entry design inputs** (Q4: horizon ≥ hours with a ≥ 2-tick cost filter; frozen disjoint artifact; non-NT8 history plus a parity check). A note only, so the build is not duplicated. | MODEL | note on row `ML-ENTRY-NT8-FUTURES` (in_flight) — written this run | 2026-12-04 |
| P-6 | **TiRex-2 covariate forecasts as exit-head features** (D8): add TiRex-2 forecast columns from the c2f1-01 point-in-time table to the pullback CLOSE head; paired vs the head without them on the a4c1 folds, net of cost. | MODEL | **proposed unit**, subject `ml-exit-head-pullback-2h`, family `ts_foundation_model`, run 2026-12-08 | 2026-12-10 |
| P-7 | **Point this week's ml_entry capacity at U4 and the regime term (#30978)**, not at further entry learner or feature variants (Q2). | MODEL | manager (Thursday planning); row `ML-PRIMARY-NEXT-UNIT-CANDIDATES-1129` | 2026-12-03 |
| P-8 | **Close `DRIFT-REMEDIATE-btc-regime-15m-lgbm-fc-pcv-v2`**: KS 0.186, stage-guard hold, the instruments agree. Close PI-20261111-TX7TX2ZN-0002 with it. | MODEL | row `DRIFT-REMEDIATE-btc-regime-15m-lgbm-fc-pcv-v2` (manager) | 2026-12-04 |
| P-9 | **vm-diag relay rejects batch bodies with an auto-appended footer.** Make the body parser skip lines starting `_` or `---`. Also re-owner the 5 PI items that have no owner (PI-20261117-ZZUFKM1F-0002, PI-20261118-EUWZZMDP-0001..0004). | MODEL | new row proposed `VM-DIAG-BODY-FOOTER` (manager, L-OPS); re-route under `WEEKLY-PLANNING` | 2026-12-05 |
| P-10 | **114 UNPLANNED ML rows**: fold them into the plan with one rule (ML-ENTRY-* → track D3 item, EXIT-HEAD-* → track X) or kill them. | MODEL | manager, row `ML-PROGRAMME-CONSOLIDATION` (queued) | 2026-12-09 |
| P-11 | **Weekly progress lines 1–2 have no instrument (2nd week):** build the per-family data-coverage and features-in-use readout. | MODEL | row `ML-WEEKLY-REVIEW-LINES` (landed_unproven: its landed instrument is not producing lines 1–2) | 2026-12-09 |
<!-- ML-FRONTIER-PREP:END -->
