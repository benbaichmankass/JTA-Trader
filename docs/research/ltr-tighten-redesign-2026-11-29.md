# Stop-tightening redesign: learn the decision from the give-back it avoids. Registered design (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · registered before any run · Gates this adds or changes: none.
> Operator ruling 2026-11-29 08:40Z (verbatim on row `LTR-TIGHTEN-REDESIGN`): stop-tightening is a required decision step, never retired, not
> "one more cycle with another lever"; total redesign allowed; the best current method stays in use until a tested replacement beats it.
> Supersedes the "retired as a standalone lever" disposition of `LTR-TIGHTEN-OPTIMIZE`. Row `LTR-TIGHTEN-REDESIGN`.

## 1. What the graded record says (read from `ltr-tighten-sl-family-review-2026-11-28.md`; not re-measured here)
- 8 Stage-0 corpora, 3,921 of 4,076 trades priced, 370 weeks, full cost stack. Every price-event tighten (BE+0.25 R at r_milestone / giveback / momentum_flip / near_target / structure_break; -0.5/-0.75/0.0 R at r_milestone; age and vol_expansion in f1a5-01..03) FAILED; mean delta vs hold -0.001..-0.31 R/trade, 0/6 folds held.
- The family review's own finding: every trigger fires only on trades that already moved, but the drawdown is full -1 R losers that never reached a trigger. The question "can a tighten cut this book's risk" was asked of the subset least able to answer it.
- The same harness has graded PASSes for sibling actions (`sl_to_structure`, `tp_pull_in`), so the harness can see a beneficial in-trade action.
- Outside evidence: stops help only under serial correlation / regime (Kaminski & Lo 2014; Lo & Remorov 2017), so the decision has to be state-dependent, not a fixed rule on one price event.

## 2. The redesign: change what is decided, on what, and by what family
v1 asked "at event E, move the stop to level L" with E and L chosen by us. v2 decides **at every bar of every open trade** whether and where to tighten, from the trade's state, and learns the rule.

1. **Target (new):** per (trade, bar k) the **give-back-avoided R** of the best admissible stop level L in a small fixed grid {BE, BE+0.25, 50% of peak, 0.75 R behind price, 1 ATR behind structure}: `GBA(k,L) = R_exit_with_stop(L from k) - R_hold(k)`, net of the full cost stack incl. the stop-out re-entry loss, priced on the committed path data by `ltr_action_trigger_s0.py` pricers. Regression target, one head per L, plus the "do nothing" arm at 0.
2. **State (new):** bars-since-entry, open R, peak R and give-back-from-peak in R, ATR ratio vs entry, distance to next structure in ATR, realised vol percentile, leg/timeframe/symbol-class, market-state (btc_vol24, btc_ret24), funding. No look-ahead: only data up to bar k's close.
3. **Family (new, non-gbdt first):** (a) ridge on rank-gaussianised state per L (linear policy); (b) a contextual-bandit style **policy by per-L regression + argmax with a margin tau** fixed on the train span; (c) gbdt per-L twin reported, not graded. No trigger is hand-written.
4. **Applies to every open trade bar, including the full -1 R losers** that never reach a price event: the flaw in §1 is removed by construction.

## 3. Grading (registered; never changed after a result)
Population: the same 8 committed corpora, 6 calendar folds, walk-forward by fold (fit on earlier folds only), net of the full cost stack. Controls: **200 matched random interventions** (same trades, same number and bar-distribution of tightens, random bar and random L from the grid), and the always-hold book; the incumbent method is the best current live behaviour (hold to bracket + the live reviewer's tighten policy, which stays in use).
- **PASS** iff the learned policy cuts maxDD or weekly CVaR5 by >= 15% at <= 0.05 R/trade net give-up (RULE-AM-RISK-ADJUSTED-V1 as the family used) AND mean delta vs hold >= 0 with 95% CI lower bound > -0.02 AND beats the matched random-intervention book on mean net R (CI lower bound > 0) AND holds in >= 4 of 6 folds AND the number of intervened trades >= 300 (names the population).
- **FAIL** iff n intervened >= 300 and the 95% CI upper bound on the risk cut < 15%. **INDETERMINATE** otherwise.
- A PASS opens ONE disjoint confirmation (held-out legs or out-of-time months), both populations named; a number read only over the grading window never promotes. PBO over the arm set is reported.
- A PASS replaces the incumbent only through the data-backed Tier-3 path with the replay of its decisions against the live review's `reviews.jsonl` (what it would have done on the open packages).

## 4. Units (authored the day the harness arm lands; ids RQ-20261129-e8b?-NN; free compute)
| # | Unit | Depends on | Notes |
|---|---|---|---|
| 1 | build: `ltr_policy_s0.py` (state table + GBA targets from the corpora, fold-wise ridge/argmax, matched random-intervention control, `--emit-series`, planted-positive/negative self-test) | none | one row under `LTR-TIGHTEN-REDESIGN` |
| 2 | RQ e8b?-01: linear per-L policy, all bars | 1 | graded arm |
| 3 | RQ e8b?-02: same policy restricted to trades NOT yet past +1 R at bar k (the loser-side question the old triggers could not ask) | 1 | graded arm, k = 2 so Sidak t 2.24 on mean-R claims |
| 4 | RQ e8b?-03: gbdt twin, descriptive | 1 | not graded |
| 5 | confirmation on disjoint legs/months | a PASS in 2 or 3 | one read |

## 5. Calls (graded at the next weekly review)
Unit 1 lands by 2026-12-05 (p 0.6); arm 2 or 3 PASSES (p 0.15); at least one arm beats the matched random control on mean R (p 0.35).
