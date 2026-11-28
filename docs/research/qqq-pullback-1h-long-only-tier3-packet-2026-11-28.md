# qqq_pullback_1h long-only side filter: data-backed Tier-3 candidate packet (2026-11-28)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane ML-PRIMARY (session_01AFoLuKc51cceFaRxxYcwzc) · row `ML-AM-NEXT-LIVE`

**Gates this adds or changes:** none. A candidate packet; a lane never applies it.

## 0. Lead: both windows are mostly a rising index

Read this first. `qqq_pullback_1h` buys pullbacks in an uptrend and the candidate removes the **short** side. QQQ rose across most of both windows (2017-2018 until the late-2018 sell-off; 2019-2026 with one down year, 2022). On a rising index, a "long only" filter removes a side that loses by construction, so the passes below are partly the index drifting up, not an independent edge in the rule. The one bear sample inside the data (fold 3, 2021-08-06..2022-11-23) is **consistent in sign but small**: incumbent -4.60 R, long-only -2.95 R (+1.65 R better; both lose). There is no longer or deeper bear sample in the data used.

## 1. Which book (re-parsed from `config/strategies.yaml` and `config/accounts.yaml` today)

- `qqq_pullback_1h` (QQQ, 1h): `execution: live`, `tp_intent: none` (trail is the profit exit), `atr_stop_mult 2.5`, `trail_mult 5.0`, **no `side_filter` today** (trades both sides).
- It is on **`alpaca_paper` only** (account class `paper`). It is on **no real-money account and no `*_portfolio` mirror**. So it is a **TESTING leg on the demo floor** (OPERATING-PLAN § 2 "Three strategy statuses"). The proposed change touches paper money only.

## 2. The proposed change (one line, Tier-3 config, revertible)

`config/strategies.yaml::qqq_pullback_1h`: add `side_filter: long` (the key the signal builder already honours: `_resolve_side_filter`, `src/runtime/strategy_signal_builders.py`; `trend_donchian_xrp_4h` already uses `side_filter: short`). **Revert:** delete the key. No order path, sizing, bracket or TP change.

## 3. Evidence (committed records; the harness arm is `--side-filter long`, everything else equal)

| | Discovery bd30-02 | Confirmation 0838-05 |
|---|---|---|
| Window | 2019-01-01..2026-10-15 (6 folds), the window that chose the arm | **2017-03-15..2018-12-31** (6 folds), never seen by the discovery |
| Incumbent (both sides) net R | +54.04 (n 256) | **-6.37** (n 63) |
| Long-only net R | +65.20 (n 162) | **+12.13** (n 35) |
| Delta | **+11.17 R** (bar 0.02 R x n = 5.12) | **+18.50 R** (bar 1.26) |
| Folds long-only >= incumbent | 4 of 6 (below in folds 1 and 5; fold 5 is 11.23 vs 11.26) | 5 of 6 |
| Max drawdown (long-only; cap 1.35x incumbent) | 12.48 R (cap 16.40) | 4.55 R (cap 20.39) |

Registered rules: bd30-02 and 0838-05 (same statistic and bars, window only changed in the second; registered 2026-11-25 before any run). Both **PASS** `candidate_replaces_incumbent`.

What removing the short side changed (arm difference: incumbent n - long-only n trades; not exactly the shorts' own P&L, because dropping a short can change which later long is taken): **94 fewer trades and +11.17 R** in 2019-2026 (about -0.119 R per removed trade); **28 fewer trades and +18.50 R** in 2017-2018 (about -0.66 R per removed trade). The removed trades lost in both windows, in different regimes (a secular climb and a sell-off-bounded climb), and by less in the bear fold than a pure drift story predicts. That is the reason this is a candidate at all.

Cost stack: fee 0 bps round trip (Alpaca equities), slippage 5 bps round trip, funding 0 (`cost_stack` in the 0838-05 record). The bd30-02 window uses the harness's declared equity cost policy.

## 4. What this does not establish

1. **The rising-index point in section 0.** Neither window contains a sustained bear market; the one down year is a single fold.
2. **Sample size.** 35 long-only trades in the confirmation window; 162 over 2019-2026. The registered bars are met; the intervals are wide.
3. **The two reads are not independent in method** (same harness and recipe; disjoint in time: 2017-2018 vs 2019-2026).
4. **TP doctrine is untouched and stays non-compliant by its own rule** (`tp_r 50 / tp_intent none`; reach P(mfe_r >= 6) is 3.7% on the long-only arm). This packet does not fix or worsen it.
5. **Paper only.** No live fills have been measured for this leg under either side setting.

## 5. Recommendation

Apply `side_filter: long` to `qqq_pullback_1h` on the demo floor (one line, paper money, revertible), and treat the live-vs-backtest read on `alpaca_paper` as the test of the rising-index worry: a leg that keeps its edge with the short side removed through a down tape is the evidence that is missing. **spy_pullback_1h long-only is not proposed**: its confirmation (0838-06) has fold 1 carrying 136% of its delta and long-only is below the incumbent in fold 3.
**If no answer:** the leg keeps trading both sides on paper. **Held for the manager.**
