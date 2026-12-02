# Execution, risk and sizing audit — 2026-12-02

> **Doc status:** `unknown` · category `evidence` · last verified `2026-12-02` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane `EXECUTION-RISK-SIZING-AUDIT`, dispatched by Manager Session 2026-12-02a

**Gates this adds or changes:** none. This review measures and proposes. Every sizing or risk change below is a **Tier-3 proposal**, and evidence decides it. No config was edited, and no order was placed or modified.

**What the operator asked for** (2026-11-29, verbatim on row `EXECUTION-RISK-SIZING-AUDIT`): *"…making sure that our process of taking order packages and executing them and turning them into trades that are executed on brokers is optimized for capital utilization, for fees, for risk management…"*

## 0. Population, basis, and how to rerun

- **Population.** `trades` rows **opened** from 2026-11-02T00:00Z to 2026-12-02T18:17Z, with `is_backtest = 0`. That is **n = 2,108 rows** (ids 6818–8925), across all accounts.
- **Source.** Pulled through `/api/diag/journal` (`trades`, `order_packages`, `balance_snapshots`), paged with `limit=1000&offset=…`. Hourly utilisation covers the span the balance snapshots reach: 2026-11-10T18Z to 2026-12-02T18Z, **528 hours**.
- **Rerun.** `python3 scripts/research/execution_risk_audit.py --since 2026-11-02` (added in this PR). It prints ratios only and never a balance.
- **R basis: signal-time risk.** R is `order_packages.meta.risk_per_unit × qty × contract value`. ⚠️ `trades.stop_loss` and `order_packages.sl` are **overwritten as stops trail or ratchet**, so R built on them is wrong. Of the 12 largest-|R| bybit_1 closes on that basis, **9 shrink more than 10×** when re-based. For example, trade 7185 reads +53.0R on the journal stop and +2.4R on signal-time risk. **70 of 298** closed bybit_1 rows already carry a stop on the profit side of entry. This is row `ERSA-SIGNAL-TIME-RISK-FIELD`.
- **Provenance.** Every number here is `MEASURED` from the rows named. "—" means not measurable (for example, no fee field or no venue-net basis).
- **Not covered.** Positions opened before 2026-11-02 that were still open in the window are not counted in utilisation. The audit reads the journal, not a venue position history. Prop accounts had **0 closed trades** in the window: `tradeify_1` shows 10 rows, all `account_mode_dry_run`.

## 1. Measured audit, per account

### 1a. Outcome, fees, sizing (closed trades, signal-time R)

| account | class | closed n | ΣR | mean R (SE) | p10 R | fee R / trade | maker share of fees | gross → net R (venue-net n) | sizing efficiency median (p10) |
|---|---|---|---|---|---|---|---|---|---|
| bybit_2 | real money | 108 | −22.60 | −0.209 (0.080) | −1.05 | 0.052 | **0%** | −0.161 → −0.212 (102) | 0.955 (0.50) |
| bybit_portfolio | mirror (paper) | 110 | −21.56 | −0.196 (0.079) | −1.06 | 0.051 | **0%** | −0.171 → −0.222 (102) | 0.999 (0.40) |
| bybit_1 | demo floor | 298 | +20.21 | +0.068 (0.078) | −1.10 | 0.076 | **0%** | +0.138 → +0.064 (250) | **0.504** (0.05) |
| alpaca_live | real money | 3 | −3.22 | −1.07 (0.67) | — | 0 (commission-free) | — | — | **0.289** |
| alpaca_portfolio | mirror (paper) | 16 | +39.93 | +2.50 (0.87) | −1.28 | 0 | — | — | 0.245 |
| alpaca_paper | demo floor | 58 | −12.30 | −0.212 (0.145) | −1.07 | 0 | — | — | **0.106** |
| ib_paper | demo floor | 10 | +11.99 | +1.20 (1.79) | −4.55 | 0.020 | 0% | — | 0.129 |

**Sizing efficiency** is signal-time risk divided by the account's `risk_pct × balance at entry`, which is the risk the account config intends per trade. A value of 1.0 means the trade carried exactly its intended risk.

### 1b. Capital utilisation and concentration (hourly, 528 h)

| account | flat hours | open risk, % of equity: median / p90 / max | gross notional ÷ equity: median / p90 | directional share, median |
|---|---|---|---|---|
| bybit_2 | 125 | 1.50 / **4.71** / **7.37** | 0.45 / 1.76 | **1.00** |
| bybit_1 | 0 | 3.77 / 5.25 / 6.29 | 1.22 / 1.84 | 0.60 |
| alpaca_live | **415** | 0.00 / 0.58 / 1.55 | 0.00 / 0.84 | 1.00 |
| alpaca_paper | 0 | 3.66 / 5.46 / 6.12 | **1.87 / 2.01** | 0.45 |
| ib_paper | 0 | 1.04 / 2.41 / 2.69 | 0.50 / 1.46 | 1.00 |

**Directional share** is |Σ signed risk| ÷ Σ risk. A value of 1.0 means every open position points the same way. My earlier pass over 546 hours (2026-11-10T00Z to 2026-12-02T18Z, filed on the row note) gives bybit_2 p90 4.54%. The difference is the window edge only.

### 1c. Refusals: approved packages that did not become trades (rejected / exchange_rejected rows)

| account | refusals | top reasons |
|---|---|---|
| bybit_1 | **992** | `slice_budget_exhausted` 847 · `opposite_slice_one_way_book` 123 · `slice_ledger_divergent` 15 |
| ib_paper | 197 | IBKR parent `status=Inactive` (MGC) 73 · `flip_suppressed_hold_policy` 69 · `risk_refused` 33 · `hold_to_bracket_reduce_non_derivative` 21 |
| alpaca_paper | 75 | `symbol_held_by_ml_entry_leg` 27 · `risk_refused` 33 · `ml_entry_symbol_held` 11 |
| alpaca_options_paper | 75 | `no_selection:fewer_than_two_quotable_strikes` 72 |
| alpaca_live | 34 | `risk_refused sized_qty=0` 23 · `dry_run_no_order_placed` 11 |
| bybit_2 / bybit_portfolio | 22 / 22 | `slice_budget_exhausted` 12 · `DAILY_DD_SWITCH` 4 · `ab not enough` 3 |

### 1d. Findings

1. **The real-money crypto book is effectively one leg.** `ml_entry` accounts for 93 of 108 closed bybit_2 trades, ΣR −20.2 at mean −0.217R. The other 15 trades net −2.4R. Stops: 55 exits averaging −0.64R. Targets: **7 of 108** exits averaging +1.93R. Live-review closes: 39 exits averaging −0.01R.
2. **Correlated open risk exceeds the daily drawdown switch.** When bybit_2 is open it points one way: directional share median 1.00. Its p90 open risk is 4.71% of equity and its max is 7.37%, against the **armed 3% daily DD switch**. A single correlated stop-out can therefore take more than a day's allowance. The switch did fire, refusing 4 bybit_2 entries on 2026-11-05 and 2026-11-12, and it worked as designed (keep open, block new). The largest same-direction stack at entry was 5 positions, at 2026-11-30 12:03Z: ADA ×2, ETH, BTC and XRP.
3. **Fees: 0 maker fills in 516 closed Bybit trades** across bybit_1, bybit_2 and bybit_portfolio. Every entry and every exit pays taker fees.
   - On bybit_2, fees are 0.052R per trade, about **25%** of the net loss.
   - On bybit_1, fees **cut the gross edge roughly in half**: +0.138R gross becomes +0.064R net (n = 250 venue-net rows).
   - The recorded fee also understates the true cost. The registered markout result (T3, `RQ-20261118-a5b3-03`) adds about +3.8 bps per fill on top.
4. **The demo floor is budget-starved.** bybit_1 refused 847 approved packages `slice_budget_exhausted` and 123 `opposite_slice_one_way_book` (one-way book) in 30 days. By symbol: SOL 384, ETH 232, BTC 208. `squeeze_breakout_4h` was refused 100 times with **0 fills**. That leg cannot complete its 1–2 trade mechanics check, which conflicts with "every TESTING leg trades on the demo floor" (OPERATING-PLAN § 2).
   - Of the trades that did fill, sizing efficiency has a **median of 0.50**. Two causes explain most of the shortfall:
     - **82 of 304** fills were shrunk by other slices' held risk (`remaining < budget`).
     - **76 of 304** were declared slices with a 0.5 budget, smaller by design.
   - Same-signal aliases split one budget between them. For example, `trend_donchian_eth` and `trend_donchian_eth_prop` each received weight 0.506 on one ETH budget.
5. **alpaca_live has no allocator for a burst of signals.** On 2026-11-16 between 20:07 and 20:10Z, `ml_entry_eq_struct` emitted **19 correlated ETF longs** (QQQ, SPYG, VUG, UPRO, SPXL and others).
   - The first fill, USO at 20:04Z (gross notional 0.84 of equity), left available cash at 0.28 of balance, and **every other signal was refused** with `sized_qty=0`.
   - Over the window, that leg had 22 refusals against 1 fill, and the account was flat for **415 of 528 hours**.
   - Which signal got the cash was decided by arrival order, not by rank, and the 19 were one bet on US equity beta.
6. **Alpaca demo books are bound by buying power, not risk.** On alpaca_paper, gross notional sits at **about 2× equity** (median 1.87, p90 2.01), which is the Reg-T ceiling. Meanwhile open risk is only 3.7% of equity and sizing efficiency has a median of 0.11. Low-volatility ETFs with risk-based stops ask for more notional than the account can hold, so capital, not risk, is what binds. Related row: `ALPACA-PAPER-1M-SIZING-BASIS`.
7. **Mirror versus live.**
   - **Bybit:** bybit_2 and bybit_portfolio carry the same package set, **115 = 115**, with 0 on one side only. Strict equality holds.
   - **Alpaca:** alpaca_live has 3 packages and alpaca_portfolio has 17, a superset with 14 on the mirror only. That is consistent with the 2026-11-01 superset rule. Funding is recorded on 99 of 108 bybit_2 closes.
8. **Entry slippage is not a cost driver.** Fill against package entry averages −0.019R on bybit_2 (n = 75) and −0.005R on bybit_1 (n = 173). The negative sign means fills were slightly *better* than the package entry. Slippage on stop exits is small: +0.017R on bybit_2.

## 2. Best-practice benchmark

Sources are tagged **ACAD** (peer-reviewed or preprint), **PRAC** (practitioner) or **VEND** (vendor). `[S#]` refers to `docs/reference/trading-and-model-practice-principles.md`. New sources are numbered B1–B9 here.

| topic | what practice does | evidence |
|---|---|---|
| **Portfolio risk budgeting** | Set a target for total book risk, allocate it across strategies by their diversification contribution, and track the gap between achieved and budgeted risk (correlation drift is the main cause). | B1 Amundi blue paper (PRAC) · B2 Jiang, Litterman & Rosengarten, *Risk.net* (PRAC) |
| **Volatility targeting** | Scale exposure inversely to forecast volatility. This reliably thins the left tail and reduces vol-of-vol across 60+ assets. It raises Sharpe mainly for risk assets. | [S56] Harvey et al., JPM 2018 (ACAD/PRAC) · B3 Moreira & Muir, JF 2017 (ACAD), with mixed replications |
| **Correlation-aware sizing** | Haircut trades that share a driver as one bet. Use a diversification multiplier at book level. Estimate correlations over long windows with shrinkage, because short windows are noisy and correlations rise in stress. | B4 Carver, *Systematic Trading* (PRAC, secondary summaries) · B5 Convexta macro sizing primer (PRAC) · [S79–S81] / T15 |
| **Robust allocation** | Hierarchical risk parity, or plain equal risk, beats optimisers that invert a covariance matrix out of sample. Equal weighting is a strong baseline. | B6 López de Prado 2016 (ACAD, author simulations) |
| **Fractional Kelly** | Size to a fraction of Kelly, typically half, because estimation error in the mean causes over-betting. Half Kelly keeps about 75% of growth at about 25% of variance (continuous approximation). Shrink the edge estimate first. | B7 MacLean, Thorp & Ziemba (ACAD) · T3 (pooled-shrink edge, [S65]) |
| **Fee-aware execution** | Maker orders cost less than taker orders but carry adverse selection, so measure the markout. Fees are the main wealth transfer on perpetuals, and aggressive orders that ignore depth pay the most. | B8 Albers et al., arXiv 2502.18625 (ACAD) · [S74] Hyperliquid, AFT 2026 (ACAD) · our `RQ-20261027-a3f1-01` (+2.03 bps per maker entry, PASS) |
| **No-trade buffers and capital efficiency** | Trade only when the target clears a buffer, choose the buffer on after-cost results, and rank competing signals instead of filling first-come. | [S57] (PRAC/VEND) · B4 (the 10% drift buffer) |
| **Account-level loss limits** | Put giveback and drawdown limits at day or account level. | T7 [S16] |

Sources (B#):
- B1: [Amundi research](https://research-center.amundi.com/files/nuxeo/dl/6cfe480a-9644-4951-9f45-2ef33515394a)
- B2: [Risk.net](https://www.risk.net/risk-management/1530320/understanding-variations-in-the-risk-of-multi-strategy-portfolios)
- B3: [NBER w22208](https://www.nber.org/papers/w22208) and [Harvey et al.](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf)
- B4: [CXO summary](https://www.cxoadvisory.com/big-ideas/a-few-notes-on-systematic-trading)
- B5: [Convexta](https://convexta.substack.com/p/risk-management-in-directional-macro)
- B6: [SSRN 2708678](https://papers.ssrn.com/abstract=2708678)
- B7: [MacLean, Thorp & Ziemba](https://escholarship.org/content/qt5mr5k8qj/qt5mr5k8qj.pdf)
- B8: [arXiv 2502.18625](https://arxiv.org/abs/2502.18625v1)
- B9 (LuxAlgo portfolio-aware sizing, VEND): [LuxAlgo](https://www.luxalgo.com/library/concept/portfolio-aware-sizing.md). Concept only; not relied on.

Read depth: the Moreira–Muir, Harvey, López de Prado and MacLean et al. claims above were taken from abstracts and search summaries, not full texts. Specific figures should be re-read in the originals before any of them anchors a pre-registered threshold.

## 3. Gap table

| # | gap: practice vs. us | measured size (§ 1) | where it costs money |
|---|---|---|---|
| G1 | No per-leg risk budget on an account: one leg makes up the real-money crypto book | ml_entry is 93 of 108 bybit_2 trades, −20.2R | real money, now |
| G2 | No book-level correlated-risk budget; correlated stacks run past the DD switch | p90 open risk 4.71% vs the 3% switch; directional share 1.00 | real money tail |
| G3 | Taker-only execution; maker fills fenced to one demo leg | 0 of 516 maker; fees 0.052R per trade (bybit_2), half the gross edge (bybit_1) | every trade |
| G4 | Demo-floor budget of 1 trade per symbol, shared by up to 30 legs, plus a one-way book | 970 refusals in 30d; squeeze_breakout_4h 0 fills | soak throughput, which delays promotion |
| G5 | No ranking or allocation inside a burst of signals; a cash account fills first-come | 1 fill / 22 refused; flat 415 of 528 h | real money idle capital |
| G6 | Flat `risk_pct` per account, blind to leg edge and volatility | sizing ignores c_bt/c_live except inside the slice split | expectancy and tail |
| G7 | No fractional-Kelly or shrunk-edge risk per leg | — (no instrument) | expectancy |
| G8 | Sizing efficiency and utilisation are not observable | 0.50 / 0.11 / 0.29 medians, invisible today | blind spot |
| G9 | No immutable signal-time stop; R consumers read a mutated stop | 9 of 12 top-R rows wrong by more than 10× | every R-based decision |
| G10 | Integration rejects outside the sizing scope | IB MGC 73 `Inactive`; options 72 no strikes | demo soak |

## 4. Proposed work items (filed; ranked by money)

All rows have owner `manager`, are roadmap `unmapped` (to be mapped at Thursday planning), and are in the work store.

| rank | row | tier | due | what |
|---|---|---|---|---|
| 1 | `ERSA-BYBIT2-ONE-LEG-CONCENTRATION` | 3 (proposal) | 2026-12-09 | Per-leg risk budget per account. Run the mirror net-of-cost demotion read for ml_entry under OPERATING-PLAN § 2. |
| 2 | `ERSA-MAKER-ENTRY-WIDEN` | 3 (proposal) | 2026-12-09 | Widen `post_only_touch` entry to every bybit_1 leg as demo mechanics; propose for real money once the fill rate and maker fee are measured. Builds on `DESK-MAKER-FILLS` and `D9-MAKER-EXIT-BUILD`. |
| 3 | `ERSA-ALPACA-LIVE-BURST-ALLOCATION` | 3 (proposal) + 1 (replay) | 2026-12-09 | Rank a same-tick burst and cap per-position notional at equity/N. Replay 2026-11-16 first. |
| 4 | `ERSA-SLICE-BUDGET-STARVATION` | 3 (proposal) | 2026-12-09 | Demo-floor slice budget or hedge mode, so every testing leg can get its 1–2 trades. Collapse same-signal alias splits. |
| — | `CRYPTO-CORRELATED-EXPOSURE-RESEARCH` (existing, queued) | 1→3 | — | G2 measurements added as a note. This is the right home for the book-level correlated cap. |
| 5 | `ERSA-PORTFOLIO-RISK-BUDGET-STAGE0` | 1 (research) | 2026-12-11 | Pre-register a Stage-0 test of (a) inverse-vol sizing with a diversification multiplier and (b) shrunk-edge fractional Kelly per leg, against flat `risk_pct`, net of the full cost stack. Report the tail beside the mean (T14). Complements `IR-VOL-TARGET-SIZING-STAGE0`. |
| 6 | `ERSA-SIZING-EFFICIENCY-METRIC` | 1 | 2026-12-11 | Put sizing efficiency and hourly open-risk % on a read path. The script in this PR is the first instrument. |
| 7 | `ERSA-SIGNAL-TIME-RISK-FIELD` | 2 | 2026-12-11 | Persist an immutable `initial_stop`; point R consumers at it. |
| 8 | `ERSA-IB-MGC-INACTIVE-REJECTS` | 1 | 2026-12-09 | Diagnose the IB MGC `Inactive` rejects and the options "no strikes" refusals. |

## 5. Limits of this audit

- n is small everywhere except bybit_1. At bybit_2's SE of 0.08R, its −0.21R mean is about 2.6 SE below zero. That is a demotion-signal input, not a verdict; OPERATING-PLAN § 2 decides.
- The R figures are journal P&L over signal-time risk. On Bybit, `pnl_basis` is mostly `venue_net`; on Alpaca it is mostly `venue_fills_net` or `computed_estimate`.
- Hourly utilisation counts only trades opened inside the window.
- Funding is recorded on most bybit_2 rows. Its R share was not separated beyond the gross column.
