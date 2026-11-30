# Research refocus 2026-11-29: what changes, this week's plan, and the 2-week plan after the reset

> **Doc status:** `live` · category `evidence` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

**Gates this adds or changes:** none. Test design changes (§ 3, Q2) are the operator's "advice only" choice: P(PASS) is printed at authoring and
nothing is refused. The stop list (§ 3, E) is an authoring rule for this plan's lanes, not a guard.

Lane RESEARCH-REFOCUS-20261129, dispatched by Manager 2026-11-29d (session_01AFoLuN8qzQuP9v4G1ELUnP). Row
`RESEARCH-REFOCUS-20261129` holds the operator's 14:50Z directive verbatim. This doc replaces the partial memo paused at 15:00Z (`c9ecde8e4`,
on a branch that predates the main rewrite of 2026-11-29). Every number was re-read on `main@3b676b7c6`, 2026-11-29 22:05-23:00Z, unless a
line says otherwise. The operator's goal (14:50Z): *"we want to get live MLs on every stage of the decision ladder, and we need to make sure
that we have 2 weeks of iterative planning for improvements. Like once everything is live, then the next goal is obviously to prove
everything has an edge, and then from there keep improving until each decision is combining to make real money."*

## 1. Where we are, per decision step

Strategy status (`scripts/ops/strategy_status.py`): 66 legs in `config/strategies.yaml`, 11 production, 52 testing, 3 inactive.

| step | live ML on real money? | state (evidence) |
|---|---|---|
| D1 universe | no (a rule) | kept as a rule through the 2 weeks |
| D2 regime gate | **MEASURED 2026-11-30 (W4, row REFOCUS-D2-D4-LIVE-VERIFY)**: the ML vol label drives the live gate decision (`use` behaviour; the env var itself is not readable through any diag route, so this is read from behaviour: `vol_label_source: "ml"` on 1000 of 1000 newest `regime_hard_gate` rows, 2026-11-24 00:58Z..11-30 00:29Z; `src/runtime/intents.py:1314,1367` write `ml` only when the mode is `use` AND the head returned a concrete label, so the rows establish the mode). Advisory vol heads exist for BTC (`btc-regime-15m-lgbm-fc-pcv-v2`) and SOL 15m only; ETH, AVAX, ADA, XRP read `unavailable:no_advisory_head` (437 `regime_ml_vol_shadow` rows, 6 h to 11-30 00:45Z). The ML vol axis actually dropped an intent on **23 of those 1000 rows, all `trend_donchian` on BTCUSDT**; the other 977 are the ML-independent ADX trend axis on `htf_pullback_trend_2h`. So the claim holds for BTC and SOL-15m only, and its enforced effect is small. | RQ-20261126-c4f2-01 FAIL: the live regime_hard_gate drops 09-01..11-26 did not save money |
| D3 entry | **yes**: `ml_entry` (bybit_2, bybit_portfolio, tradeify_1, velotrade_1, + alpaca_paper) and `ml_entry_eq_struct` (alpaca_live + mirror) | ml_entry is **losing** (§ 2.1). eq_struct: live n 5, -0.25 R, too short to read |
| D4 signal filter | **config claim MEASURED, per-trade persistence PARTLY**: `config/overlay_policy.yaml` lists `reduce` on `trend_donchian_xrp_4h` and `trend_donchian_eth_prop`. `runtime_logs/overlay_shadow.jsonl` (132 rows, 2026-10-29..11-29, all with `order_package_id` + `account`) persists the SHADOW score and `would_be_multiplier` per package per account, but its `action` is `annotate` on all 132 rows (it is the shadow log, even for a `reduce` leg); the APPLIED multiplier is not a persisted field (`apply_overlay_reduce` writes only a logger line without the package id, and the qty change). In the window `would_be_multiplier` was 0.5 on 88 rows and 1.0 on 44; on real money xrp_4h scored 3 packages, one below tau (pkg-a7b186d4ab9440e7, 11-15 00:03Z, p 0.3296 vs tau 0.3369). | its read RQ-20261112-0f87-02 stays blocked until the applied multiplier is derivable per trade (qty ratio against the unreduced sizing, or a persisted field) |
| D5 aggregation | no | 0104-08 PASS dev, 0838-01 and d5f1-01 FAIL confirm: closed (stop list) |
| D6 bracket | no ML; static ETH-donchian 1.0 ATR stop **merged** (#29651) | no ML head exists for D6 |
| D7 in-trade | **yes**: tp_revision extend-only on ml_entry | forward +0.0081 R/trade, CI spans 0; read 0f87-03 blocked on accrual (>= 300 closed ml_entry trades after 11-12; checked: research/queue/blocked/RQ-20261112-0f87-03.yaml, and scripts/research/ml_entry_tp_revision.py has no date-window flag to replay instead) |
| D8 exit now | no on real money; exit-head twins `ada_pullback_2h_hd` (#30221) and `trend_donchian_eth_4h_hd` (#30266) **merged** to the bybit_1 demo floor | best research line: 13 units, 7 PASS incl. disjoint confirms (cf48-04, f4d8-01, a4b1-01 + a4c1-01), one disjoint FAIL (1e75-01) |
| D9 execution | no | limit entry through the fill model FAIL (6602-03) |
| D10 review | no | parked |

So live ML touches real money on D3 and D7 for sure, D2 and D4 by claim; none has a positive live read.

## 2. Why research is not producing edge (measured)

### 2.1 The largest real-money ML is negative; in November the loss sat on longs (same window, regime-confounded: § 3.1)

- **Live bar** (`comms/live_bar/latest.json`, generated 2026-11-29 14:36Z; confirmed-R trades, demo + real money pooled): ml_entry n 185
  (80 real money, 105 paper), sum -37.37 R, mean -0.202 R, LCB80 -0.252; venue-measured subset n 180, -38.46 R.
- **By side, live** (this lane, diag journal read ~22:20Z, 8,720 trades read, the same confirmed-R rule as `scripts/research/live_bar.py`,
  ml_entry closes 2026-11-03..11-29): LONG n 115, -41.07 R, mean -0.357, LCB80 -0.405 (real money n 49, -20.85 R); SHORT n 70, +3.71 R, mean
  +0.053, LCB80 -0.048 (real money n 31, +1.07 R).
- **Replay** (RQ-20261127-c4e2-01, served v1 on 2026-11-01..11-26): n 867 decisions over 49 symbols, -0.085 R per decision net (bootstrap CI95
  -0.161..-0.014); LONG -0.462 (n 381), SHORT +0.211 (n 486).
- Both reads are the November window, on which 26 ml_entry variants were graded, so neither can promote or justify a fix. November was largely a down market, so the side split is confounded with regime; the operator's reading (§ 3.1) is that this is D2's job. ml_entry_v2 (bybit_1)
  is negative too: n 24, -8.59 R.

### 2.2 The test design cannot pass a real effect at our size

ml_entry + REGIME lever units (62): 44 INDETERMINATE, 14 FAIL, 2 PASS (partial memo count, 2026-11-29 14:50Z). The dev rule is a t-test on 8
fold deltas (df 7) against a +0.010 R bar while fold sd is 0.02-0.05 R; the units state P(PASS | real effect) of 7-23% (e.g.
RQ-20261127-26ac-02). Programme checks packet (`research_ops_checks.py --kind programme_review --since 7d`, 1,265 result rows,
as_of 22:08Z): 408 units carry an uninformative power label; MODEL track 7d: 36 PASS / 62 FAIL / 56 IND.

### 2.3 Effort goes to repeats, and twins are graded one at a time

AM v2 state-block tighten: 14 FAIL of 19. GRU: 4 of 5 FAIL. D6 ceilings: the same question 4 times per leg (ETH-donchian 4 PASS, XRP-pullback
4 FAIL). Trading units with id date 2026-11-22..29: 195 of 323 are config-exact symbol twins graded one at a time with no pooled decision.

### 2.4 Live winners were not acted on, and the mandate to act already exists

The live-bar path is **granted** (`config/mandates.yaml` MD-PROMOTE-S1-S2 `live_bar_path: true`, operator 2026-11-28 ~09:00Z). The partial memo
and this lane's stage-1 note said otherwise; that was stale. The resolver now (`scripts/ops/mandate_resolver.py --leg X --from S1 --to S2
--account bybit_2`, 2026-11-29 ~22:40Z):

| leg | resolver | live bar (n, sum R, LCB80) | venue-measured subset | pool |
|---|---|---|---|---|
| ict_scalp_sol_15m | **FIRE** (live-bar path) | 56, +12.39, +0.038 | pass, n 25, +7.64 | bybit_1 only |
| trend_donchian | **FIRE** (live-bar path) | 46, +40.84, +0.514 | pass, n 30, +11.40 | bybit_1 + 14 real-money rows |
| trend_donchian_ada_4h | REFUSE (R-B1-C4) | 37, +13.60, +0.213 | n_short (15) | bybit_1 only |
| trend_donchian_sol_4h | NEEDS-DATA (holdout) | 28, +9.50, +0.105 | n_short (12) | bybit_1 only |
| e4_oi_shock_1h | NEEDS-DATA (no record) | 57, +11.42, +0.045 | **fail**, n 51, LCB80 -0.004 | bybit_1 only |

Two legs are FIRE-ready and unexecuted. The de-dup issue (row LIVE-BAR-KEY-BY-CONFIG) only touches trend_donchian.

### 2.5 PASSes rarely become real-money changes

TRADING 7d: 161 PASS result rows. Real-money changes this week: index_capitulation_1x promoted, FB/INFO dropped from the eq pool, the D6 ETH
stop 1.5 -> 1.0 ATR (#29651). The D8 exit heads went to the demo floor, not to the production legs they were tested on.

### 2.6 Live ML reads wait on accrual

D4 (0f87-02) and D7 (0f87-03) have been blocked since 11-12; meanwhile dev-fold lever units ran.

### 2.7 The iteration loop is behind

Programme packet `iteration`: strategy legs 58 subjects, 23 overdue, 4 orphan; ML models 13, 5 overdue, 1 orphan; live-review classes 7, 2
overdue, 3 orphan. Pipeline: 31 runnable vs floor 80, 270 queued, 100 fired in 24 h.

## 3. What changes (operator decisions 2026-11-29 ~22:12Z, popup to Manager 29d, verbatim labels)

| Q | decision (verbatim label) | what it means for the plan |
|---|---|---|
| Q1 ml_entry | **"Leave as is"** (FINAL, re-confirmed ~22:20Z after seeing the live long/short split, § 3.1) | both sides keep trading until a tested replacement beats it. The rescue is graded on December data only and tests REGIME-conditioned behaviour, not side (unit RQ-20261129-a5f1-01, not before 12-15; D2 in § 6). ML-PRIMARY keeps the rescue. |
| Q2 test design | **"Pooled + bootstrap (Recommended)"** | default grading for a question asked over symbol twins is ONE pooled population test with a paired bootstrap on decisions; P(PASS) is printed at authoring as advice only. No new gate. Row REFOCUS-POOLED-GRADER. |
| Q3 2-week focus | **"Coverage first (Recommended)"** | live ML on D2, D6, D7, D8 from lines that already passed disjoint confirms, plus the D3 rescue; D1, D5, D9, D10 stay rule-based. § 6. |
| Q4 live winners | **"Fix + auto-promote (Recommended)"** | fix LIVE-BAR-KEY-BY-CONFIG this week. The live_bar_path mandate is already granted (§ 2.4), so no mandate text is needed; the FIRE-ready promotions are executed under it (row REFOCUS-LIVE-BAR-FIRE). |
| E stop list | applied (operator did not object) | below |

### 3.1 Principle: no side-cuts on a same-window, regime-confounded read (operator, 2026-11-29, binding for this plan)

Operator ~22:20Z (relayed by Manager 29d), verbatim: *"we definitely don't have enough to go on to close off longs. I mean, it could just be
market conditions from when things have been trading. We definitely don't have enough data to make a decision like that, and that's also not
part of the plan ... every decision needs to have a live ML, and that's what we have until we find something better, that applies to shorts as
well, as long as we're not giving up on half of the market just because we haven't might have been lucky on some trades and less lucky on
some."* And ~22:22Z: *"in general, we've been trading through a lot of down markets, and then it just makes it more likely that when we bet
against the market, that it's going to be a loss instead of a win. And that is what the regime classifier is supposed to be handling, which is
also something, it's really just another decision that we haven't pinned down with good amount yet, but like that's also part of the work
plan."*

So: (1) no side of a live ML is cut on a read from the same window it was selected on, or one confounded with the market regime of that
window; (2) ml_entry stays live on both sides until a tested replacement beats it; (3) the long-side loss in § 2.1 is a HYPOTHESIS attributed
to the down-market regime of November, and its fix belongs to the REGIME decision (D2), not to cutting a side of D3; (4) the D3 rescue is
graded on December data and tests regime-conditioned behaviour. D2 is first-class in § 6.

**Stop list (authoring rule for this plan's lanes, not a guard).** No new units on: the AM v2 STATE-BLOCK tighten (the model-free tighten and
the operator's W48 Q10 re-scope, c7e3-05/-08 and c7e5-01/-02, are different designs and stay), ml_entry price/derivatives feature levers, the
GRU beyond the one fair re-open 9e72-01 (FAIL closes the family on these features), and D5 aggregation. One question gets one unit: dedupe
before authoring. Checked: no QUEUED unit falls in a stopped family (8 keyword hits, all outside it), so nothing is retired by this doc.

## 4. Non-code changes stay off the code PR queue

Operator tonight (row NONCODE-PR-AUDIT, work store, queued): non-code changes should not ride the code PR queue. This plan adds no PR-heavy research plumbing:
one Tier-1 PR lands this doc, one unit and the rows; the pooled grader is one tooling PR; promotions ride the existing mandate path.

## 5. This week (2026-11-30 .. reset Wed 2026-12-02 18:00Z): lean, usage ~75%

Research only, plus NinjaTrader go-live and trading-pipeline bugs (operator 14:50Z). ML-PRIMARY (session_01AFoLuKYxydjzYGjMu6EgbN) stays
lean and owns ml_entry; nothing here collides with its units.

| # | item | row | tier | est. effort | done when |
|---|---|---|---|---|---|
| W1 | execute the FIRE-ready live-bar promotion of ict_scalp_sol_15m (bybit_2 + bybit_portfolio), fidelity-check unit in the same PR | REFOCUS-LIVE-BAR-FIRE | 3, data-backed under MD-PROMOTE-S1-S2 | 1 lane-hour | merged + deployed + first real-money order observed |
| W2 | fix live-bar keying (pool by config, count a mirror copy once); re-run the resolver for trend_donchian, then W1 for it if it still fires | LIVE-BAR-KEY-BY-CONFIG | 1 | 2 lane-hours | latest.json regenerated with the new key, resolver re-read |
| W3 | pooled population grader with paired bootstrap; P(PASS) printed in authoring | REFOCUS-POOLED-GRADER | 1 | 3-4 lane-hours | one twin family re-graded pooled from existing rows |
| W4 | verify D2 and D4 are live as claimed (VM env for `REGIME_ML_VERDICT_MODE`; overlay multiplier persisted per trade) | REFOCUS-D2-D4-LIVE-VERIFY | 1 (read) | 1 lane-hour | each claim reads MEASURED or is corrected on the D-slot table |
| W5 | keep the pipeline running; no floor-fillers | — | — | — | — |

## 6. The 2 weeks after the reset (2026-12-02 18:00Z .. 2026-12-16), per decision step

Backend hours are ESTIMATES (runner / Kaggle / trainer), basis the nearest measured unit named.

| step | current iteration | next experiments (in order) | depends on | backend h | live ML by 12-16? |
|---|---|---|---|---|---|
| D1 universe | rule | none (rule-based) | — | 0 | no, by decision |
| **D2 regime (first-class)** | BTC vol verdict claimed live; live gate drops did not save money (c4f2-01); the November long-side loss is hypothesised to be regime (§ 3.1) | (1) W4 verify what is live (VM env, heads per symbol, which cells gate which legs); (2) the pre-registered regime-conditioning test in § 6.1 (row REFOCUS-D2-REGIME-CONDITION); (3) if it passes, a Tier-3 proposal to condition ml_entry entries on the regime verdict (an ML on D2 consumed by D3) | W4, W3 | 3 runner | yes if W4 confirms; the conditioning goes live only on a disjoint pass |
| D3 entry | ml_entry negative (§ 2.1); ML-PRIMARY rescue in progress | (1) RQ-20261129-a5f1-01: December disjoint read, graded on overall net R, with the side gap read against the window's market direction (a regime diagnostic, never a side-cut input); (2) ML-PRIMARY challengers graded on >= 12-01 data only; (3) the NinjaTrader ML entry, ML-ENTRY-NT8-FUTURES (parallel, operator 16:31Z; work-store row, queued) | Dec data from 12-15 | 1 runner + ML-PRIMARY's own | yes (already live); the target is a challenger with a disjoint pass |
| D4 filter | overlay-td-v1 reduce claimed; read blocked | (1) W4 verify the multiplier is persisted; (2) unblock 0f87-02 or replace it with a twin-corpus replay | W4 | 1 runner | yes if verified |
| D5 aggregation | closed | none (stop list) | — | 0 | no, by decision |
| D6 bracket | static 1.0 ATR merged; no ML head | (1) author a bracket-width head unit: per-entry stop multiple chosen by a model vs the static 1.0, pooled over the donchian legs, graded on the disjoint latest 25%; (2) if PASS, Tier-3 proposal | W3 | 4 runner / 2 Kaggle | stretch: unit graded; live only if it passes |
| D7 in-trade | tp_revision extend-only live, +0.0081 R, CI spans 0; partial50-on-exit-head PASS + disjoint confirm (7d3a-01/-03) | (1) Tier-3 data-backed proposal: partial50 on trend_donchian_eth_4h (production) from 7d3a-01/-03; (2) replace 0f87-03's accrual wait with a replay on 11-13..12-14 | evidence on main | 1 runner | yes (two heads) |
| D8 exit now | 7 PASS incl. disjoint confirms; twins merged to demo 2026-11-29 14:10-14:29Z | (1) Tier-3 data-backed proposal: exit-now head on ada_pullback_2h and trend_donchian_eth_4h production from cf48-04, f4d8-01, a4b1-01/a4c1-01 (Stage-0 pass goes to real money, no soak step); (2) the twins' first 1-2 clean demo trades check mechanics only | the HD twins' first trades | 0 | yes |
| D9 execution | limit entry FAIL | none in the 2 weeks | — | 0 | no, by decision |
| D10 review | parked | none | — | 0 | no, by decision |

**Coverage at 12-16 if everything lands:** D2, D3, D4, D7, D8 live with real-money consumers, D6 graded. That is 5-6 of 10, with D1, D5, D9
and D10 rule-based by decision. **Then the edge phase:** each live slot gets a pooled, disjoint, net-of-cost read on its own consumer's trades
(the D-slot baselines of ML-SLOT-BASELINES-DECLARE), and a slot with a negative read is iterated, not left alone.

### 6.1 D2 regime-conditioning test (registered here 2026-11-29, before any run; the unit is authored with this rule verbatim once the join exists)

- **Question.** On ml_entry decisions from 2026-12-01 onward (disjoint from November), would skipping entries AGAINST the regime classifier's
  trend label at decision time (longs in a down label, shorts in an up label) have raised mean net R per decision, net of the harness cost stack?
- **Population.** The served ml-decision-entry-v1 decisions on the 60-perp universe, 2026-12-01..2026-12-21 (replay), each joined to the
  regime label the router would have read at that bar (the advisory head where one exists, else the frozen label; which one is recorded per row).
- **Statistic.** Paired: conditioned book (counter-label entries removed) minus take-all book, mean net R per decision over all decisions
  (removed ones count 0), paired block bootstrap by day, 2,000 draws.
- **Rule.** PASS iff the conditioned-minus-take-all delta >= +0.02 R per decision AND its one-sided 95% bootstrap bound > 0 AND n >= 300
  decisions AND >= 20% of decisions carry a non-neutral label. FAIL iff n >= 300 and the delta <= 0. INDETERMINATE otherwise. Also reported, not
  graded: the same delta on November (the selection window, never a promotion input) and by side.
- **What a PASS does.** A Tier-3 proposal to condition ml_entry on the D2 verdict (data-backed if the record settles it). Changes nothing itself.
- **P(PASS), advice only.** UNKNOWN until the join exists; the authoring lane prints it from the November label mix.

## 7. What this doc files

- Unit `RQ-20261129-a5f1-01` (D3 December disjoint read: overall net R graded, side gap as a regime diagnostic; not before 2026-12-15).
- REFOCUS-LIVE-BAR-FIRE is executed by lane LIVE-BAR-PROMOTIONS-20261129 (dispatched by Manager 29d ~22:17Z).
- Rows: REFOCUS-D2-REGIME-CONDITION (§ 6.1), REFOCUS-LIVE-BAR-FIRE, REFOCUS-POOLED-GRADER, REFOCUS-D2-D4-LIVE-VERIFY, REFOCUS-D7-D8-REAL-MONEY, REFOCUS-D6-ML-HEAD. Note on
  LIVE-BAR-KEY-BY-CONFIG (rank raised, the trend_donchian resolver FIRE recorded).

## 8. Corrections to this lane's own stage-1 note (sent to the manager 2026-11-29 ~22:10Z)

1. "Mirror copies inflate the live-bar n of the 5 passing legs": only trend_donchian pools mirror/real-money rows; the other four are bybit_1 only.
2. "The D6 bracket and the two D8 twins are HELD": all three were merged.
3. "The live_bar_path mandate is not granted": it was granted 2026-11-28.
