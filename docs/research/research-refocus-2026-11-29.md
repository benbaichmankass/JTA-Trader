# Research refocus: where we are and what to change (PARTIAL, paused 2026-11-29)

> **Doc status:** `draft` · category `evidence` · last verified `2026-11-29` · NOT yet registered in `docs/DOCUMENT-INDEX.md` (partial; the resuming lane registers it) · lane RESEARCH-REFOCUS-20261129 for Manager 2026-11-29c · PAUSED by the manager at ~15:00Z (operator: NinjaTrader + macro desk first)

**Gates this adds or changes:** none.

Status: findings measured, plan and decision doc NOT written. Every number below was read 2026-11-29 ~14:50Z on `main@f79d2742c`.

## 1. Where we are, per decision step (config read on main@f79d2742c; strategy_status.py: 65 legs = 10 production / 52 testing / 3 inactive)

| step | ML on real money? | evidence |
|---|---|---|
| D1 universe | none (kept as a rule) | ml-dev-plan |
| D2 regime gate | advisory heads, no real-money consumer confirmed (REGIME_ML_VERDICT_MODE on VM UNVERIFIED since 10-28) | RQ-20261126-c4f2-01 FAIL: the LIVE regime_hard_gate drops 09-01..11-26 did not save money |
| D3 entry | YES: `ml_entry` (ml-decision-entry-v1, bybit_2) and `ml_entry_eq_struct` (ens5-v1, alpaca_live) | **ml_entry is losing**: live-bar n 185 (80 real-money incl. mirror copies) sum -37.37 R, mean -0.202 R, LCB80 -0.25 (comms/live_bar/latest.json 14:36Z). OOT replay Nov 1-26 (RQ-20261127-c4e2-01): n 867 decisions / 49 symbols, mean -0.085 R net (bootstrap CI95 -0.161..-0.014), cost 0.063 R/decision, LONG -0.462 (n 381) vs SHORT +0.211 (n 486). The Nov window has 26 variants on it (holdout ledger) — it cannot promote any fix. eq_struct: n 5 live, symbol-holdout PASS (c5a1-03), OOT IND (c5a1-02). |
| D4 signal filter | YES: overlay-td-v1 `reduce` on trend_donchian_xrp_4h (config/overlay_policy.yaml) | its live read RQ-20261112-0f87-02 blocked on accrual (n_reduced >= 30) since 11-12 — OVERDUE |
| D5 aggregation | none | 0104-08 PASS dev, 0838-01 and d5f1-01 FAIL confirm: dead |
| D6 bracket | none ML; static ETH-donchian bracket 1.0 ATR passed ceiling + confirm (e4c1-01), PR #29651 HELD on an operator scoping question | the same ceiling was asked 3-4 times per leg this week (11 units on 3 legs) |
| D7 in-trade | YES: tp_revision ml_first_passage extend-only on ml_entry | forward +0.0081 R/trade, CI spans 0; read 0f87-03 blocked on accrual — OVERDUE. Tighten line (AM v2): 19 units this week, 14 FAIL, 2 PASS (head quality only). partial50-on-exit-head PASS + disjoint confirm on donchian twins (7d3a-01/-03) |
| D8 exit now | none on real money; demo twins `ada_pullback_2h_hd` (#30221) and `trend_donchian_eth_4h_hd` (#30266) HELD | the best line this week: 13 units, 7 PASS incl. disjoint confirms (cf48-04, f4d8-01, a4b1-01 + a4c1-01); one disjoint FAIL (1e75-01) |
| D9 execution | none | limit entry through fill model FAIL (6602-03) |
| D10 review | none | parked |

So: real-money ML on 3 of 10 steps (D3, D4, D7); none has a measured positive live edge; the largest (ml_entry) is measurably negative.

## 2. What is not working (population: units with id date 2026-11-22..29 = 564; graded 436 = 136 PASS / 188 FAIL / 112 IND; checks packet `research_ops_checks.py --kind programme_review --since 7d`)

1. **Power, by design.** ml_entry + REGIME-PROGRAM levers: 62 units, 44 IND, 14 FAIL, 2 PASS. The dev-fold rule is a t-test on 8 fold deltas (df 7) against a +0.010 R bar while fold sd is 0.02-0.05 R; units state P(PASS | real effect) of 7-23% (e.g. RQ-20261127-26ac-02). IND is the expected outcome, not news.
2. **Repeating a failed family.** AM v2 tighten: 14 FAIL of 19 on the same state block (seven earlier negatives on the plan line). GRU: 4 of 5 FAIL.
3. **Duplicates.** D6 ceilings: ETH-donchian asked 4 times (all PASS), XRP-pullback 4 times (all FAIL).
4. **Sweeps graded one at a time.** TRADING: 195 of 323 units are config-exact symbol twins (82 PASS / 65 FAIL / 48 IND) — a multiple-comparison sweep with no pooled decision attached.
5. **PASS → decision conversion is low.** This week's research-driven config changes touching real money: FB/INFO dropped from the eq pool (landed); index_capitulation_1x on alpaca_live, D6 ETH bracket, two exit-head demo twins (all HELD). ~1 landed real-money change from 136 PASSes.
6. **Live-bar path stalled.** 5 TESTING legs read PASS on the live bar (e4_oi_shock_1h +11.4 R n 57; ict_scalp_sol_15m +12.4 n 56; trend_donchian +40.8 n 46; trend_donchian_ada_4h +13.6 n 37; trend_donchian_sol_4h +9.5 n 28) but n is inflated by mirror/prop copies (row LIVE-BAR-KEY-BY-CONFIG, queued since 11-25) and the `live_bar_path` mandate is not granted (row LIVE-BAR-LADDER-FEED note).
7. **Monitoring of live ML waits on accrual** (D4, D7 reads overdue since 11-12) while dev-fold levers ran.
8. **Idle compute.** runnable_hours.py: 68 runnable units ~76 h (github 36 / kaggle 16 / trainer 4 / unmanaged 12) — trainer nearly idle.

## 3. Draft changes (ranked; not yet agreed)
1. Rescue or replace D3 ml_entry first (long side drives the loss; any fix must be graded on data disjoint from the 26-variant Nov window).
2. Power check at authoring (refuse P(PASS|bar) < ~50%; move dev reads to monthly folds / pooled paired bootstrap) — a NEW GATE: needs operator permission.
3. Stop ml_entry price/derivatives feature levers and the AM v2 state-block tighten; redesign tighten through the exit-now head's actions.
4. One question, one unit (dedupe before authoring); twins feed pooled population tests only.
5. Fix live-bar de-dup, then ask for the `live_bar_path` mandate.
6. Replace accrual waits for live-ML reads with twin-corpus replays.
7. Fastest new live ML: D8 exit-now (CLOSE) on ada_pullback_2h (production) and D7 partial50 on trend_donchian_eth_4h.

## 4. Remaining (for the resuming lane)
Week plan + 2-week post-reset plan per step; decision doc (Artifact, db `answers`); register in DOCUMENT-INDEX; Tier-1 self-land PR.
