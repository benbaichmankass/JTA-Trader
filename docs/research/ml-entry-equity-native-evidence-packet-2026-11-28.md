# ML-ENTRY-EQUITY-NATIVE: what the 7e69-05 symbol-holdout read does and does not show (2026-11-28)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane ML-PRIMARY (session_01AFoLuKc51cceFaRxxYcwzc) · rows `ML-ENTRY-EQUITY-NATIVE`, `ML-AM-NEXT-LIVE`

**Gates this adds or changes:** none. This is an evidence packet; it applies nothing and proposes no config change.

## 0. Lead: the pass is concentrated in two months

`RQ-20261128-7e69-05` (the frozen 5-seed structure ensemble, tau 0.25, scored on liquid ETFs OUTSIDE its 173-ETF training pool, window 2025-07-15..2026-10-31) **PASSED** its registered rule: mean net **+0.3537 R**/trade, n 244 trades on 118 symbols, iid se 0.0731, dev OOF mean +0.1323, deflated point bar t_min 1.459 at N=8.

**But March + April 2026 carry 162 of the 244 trades** (94 at +0.7039 R, 68 at +0.6362 R). The other 82 trades (the other ten months) have a mean of about **-0.28 R** (computed from `measurement.by_month`: total +86.3 R, March/April +109.5 R, remainder -23.2 R over 82 trades). Of the 12 months with any trade, **8 are negative** (Jul, Aug, Dec 2025; Jan, Feb, May, Jun, Jul 2026), Oct 2025 is +0.65 (n 7) and Nov 2025 is ~0 (+0.03, n 28).

The registered rule uses the **iid se** (t = 4.84). The run itself reports a **month-clustered se of 0.326**, which gives **t = 1.08**. The pass clears the registered bar; it does not clear a month-clustered one. Registered rule + thresholds were fixed before the run and stand as read; this is a description of how much weight the pass can bear.

## 1. What the same window has already said (ledger: 8 reads of 2025-07-15..2026-10-31, family ENTRY-EQ)

| Read | What | Mean net R | n | Note |
|---|---|---|---|---|
| e9a1-02 | single model, config B tau 0.20, pool symbols | +0.0392 | 858 | iid t 0.9, month-clustered t 0.3; dev +0.107 shrank to +0.039 |
| 98e3-06 | ensemble tau 0.25, pool symbols | +0.4922 | 207 | PASS |
| 7c11-02 / 8d20-02 / a10d-04 / a10d-09 | secondary keys, htf split, live-book, slot policy | (see units) | | each is another read of the same dates |
| **7e69-05** | ensemble tau 0.25, symbols outside the pool | **+0.3537** | 244 | PASS, concentrated (section 0) |

All eight reads share **the same dates**. A symbol-disjoint read removes selection on symbols; it does **not** remove a common market-regime effect across ETFs in the same months, and March/April 2026 is exactly that kind of shared window. Under OPERATING-PLAN § 2 ("a number measured only over the grading window never promotes"), no read of this window is disjoint **in time** from the window that chose the config. There is no out-of-time read: the window ends 2026-10-31 and nothing after it has been scored.

## 2. Current state (re-parsed today; the premise "propose a Stage-1 leg" is stale)

- `ml_entry_eq_struct` is **already live on `alpaca_live` and `alpaca_portfolio`** (since 2026-11-08, Tier-3, operator, verbatim: "If it passed it's backtest why isn't it going to real money?", popup "Build now"). `alpaca_paper` carries the older `ml_entry_eq` (single model v1).
- **Live record is far below the live bar.** In the diag journal sample (the latest 1,000 trades, 2026-11-17 to 2026-11-28; this is the population, not the lifetime), `ml_entry_eq_struct` has **3 closed trades on `alpaca_portfolio`** (+$569.04 total: IWF +$536.89, IVW +$74.14, TZA -$41.99), **3 rejected on `alpaca_live`**, 0 closed there; `ml_entry_eq` on `alpaca_paper` has 2 rejected. The live bar needs >= 20 live trades with R on the declared signal-time risk; none of this is R-denominated or near n 20.

## 3. Recommendation

1. **Do not read 7e69-05 as a confirmation that justifies a change in either direction.** It is a pass of the registered rule on a concentrated sample; it neither adds real-money weight nor triggers demotion. The mirror's net-of-cost window (OPERATING-PLAN § 2) remains the demotion signal and it is far from sample.
2. **Treat the out-of-time read as the missing evidence**: the first dates after 2026-10-31. The live mirror is accruing exactly that data; file a forward-read unit gated on accrual (n >= 100 decisions after 2026-10-31, graded with the month-clustered se alongside the iid se) rather than another read of the old window. The per-month sign flips (section 0) mean the month-clustered se is the honest one for planning.
3. **Cost of waiting is zero**: nothing in this packet changes an order path.

**If no answer:** nothing changes. **Open items:** the forward-read unit needs a stated accrual rate (decisions per week from the live mirror) before it can be dispatched; I have not authored it because that rate is not in the committed records and I did not measure it here.
