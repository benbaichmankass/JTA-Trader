# D8 neg25 exit-now head on trend_donchian_eth_4h: data-backed Tier-3 candidate packet (2026-11-28)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane ML-PRIMARY (session_01AFoLuKc51cceFaRxxYcwzc) · rows `ML-D8-EXITHEAD-HPN25-DOWNSTREAM`, `ML-AM-NEXT-LIVE`

**Gates this adds or changes:** none. This is a candidate packet. A lane never applies it; the manager or the operator decides.

## 1. What is proposed

Apply the `holding_pays_neg25` exit-now head (close an open `trend_donchian_eth_4h` trade early when the head fires, by the live `below_half_r` predicate at tau 0.10) to the **trend_donchian_eth_4h recipe**, **demo floor first**.

**There is no demo-floor leg that carries this recipe.** The evidence was measured on the params of `trend_donchian_eth_4h` (stop 1.0 ATR, trail 6.0, `tp_r` 4.0 with the donchian measured-move TP revision, closed-bar decisions). The four 4h testing legs on `bybit_1` (`trend_donchian_ada_4h`, `_avax_4h`, `_sol_4h`, `_xrp_adx25`) differ on stop multiple, trail multiple, `tp_r` / `tp_intent` and filters (re-parsed from `config/strategies.yaml` today). The evidence does **not** transfer to them by construction. `trend_donchian_eth_4h` itself is production (`bybit_2` + `bybit_portfolio`, plus the `tradeify_1` and `velotrade_1` prop legs).

| Option | What changes | Tier | Risk |
|---|---|---|---|
| **A. Annotate on the production leg** | Serve the head on `trend_donchian_eth_4h` with `exit_head_action: annotate` (scored and logged every closed bar, never applied) | 2 (served model) + config | No order change; collects the live comparison |
| **B. Testing twin on the demo floor (recommended with A)** | A new leg `trend_donchian_eth_4h_hd` on `bybit_1`: identical params to `trend_donchian_eth_4h`, `exit_head_action: close` | 3 (adds a leg) | Demo money only; the live-vs-backtest read is the demotion signal |
| C. `close` on the production leg | `exit_head_action: close` on `trend_donchian_eth_4h` | 3 | Real money on an estimate-charged margin of +0.0022 R: **not recommended now** |

**Prerequisite for any option (Tier-2):** no served 4h neg25 model exists. The only served head is `exit-head-donchian-1h-v1` (1h, `annotate` on `trend_donchian`, `_sol`, `_eth`, FAILED its keep rule 2026-10-29). A served head must be trained and exported from the registered recipe (`scripts/ml/train_exit_head.py --target holding_pays_neg25`, hyper-parameters as cf48-04) on a 4h corpus. Training on the trainer VM is a data-mutating job.

## 2. Evidence (committed records)

Population (every number below): backtest-source trades of the `trend_donchian_eth_4h` recipe run as twins on `bp2_third60` (perps ranked 121-180 by the frozen listing rule, disjoint from `bp2` and `bp2_next60`), 4h Binance USD-M candles from 2020-06-01, 5 pooled folds with a 7-day embargo, **n_oos 6,300**. Cost stack: fee 7.5 + slippage 3 bps round trip, funding 1 bps / 8 h on each arm's own hold, plus **5 bps on every early close (ESTIMATE: Bybit taker - maker 3.5 + one slippage side 1.5)**, charged to the head and to the random control alike.

| | f4d8-01 (registered rule, run 46148789195) | f4d8-02 (descriptive re-run, run 46163474642) |
|---|---|---|
| Net mean dR / trade vs declared exit | **+0.0522** (bar +0.05) | **+0.05218**, identical (deterministic) |
| Causal random control, net q0.95 / q0.975 / q0.99 | +0.0080 / +0.0127 / +0.0183 | same |
| Net folds positive | 4 of 5 | 4 of 5 |
| Head fire share | 43.7% | 43.7% |
| Gross mean dR / trade | +0.0774 (CI [0.041, 0.113]) | +0.0774 |
| Mean cost, head vs declared | 0.735 R vs 0.710 R | same |

**Rule:** `RULE-RQ20261128-f4d8-01-D8-NEG25-THIRD-NET`, registered before any read of this population: PASS iff n_oos >= 3000 AND net mean >= +0.05 R AND above the net control p95. **Verdict: PASS.** f4d8-02 decides nothing; it reproduces the number and adds the shape of the distribution.

**Shape (f4d8-02, descriptive, never gating):**
- Median per-trade net dR is **0.0**: the head does not fire on 56.3% of trades, so the declared exit stands there. This is not evidence of no effect; the median is uninformative for a mostly-silent intervention.
- Fired trades only (n 2,752): mean net dR **+0.1195**.
- Trades improved 39.4%, worsened 4.3%, unchanged 56.3%.
- Robust means are *higher* than the mean: 1%-winsorised **+0.0849**, 5%-trimmed **+0.2342**. The plain mean is the conservative one.
- The top 1% of trades by |dR| sum to **-2.22x the total**. **Traced to one symbol (from the persisted per-trade records, `records.jsonl.gz`, population = the same 6,300 trades):** the 63 trades with a stop distance <= 0.7 bps (1% of n) are all `USDCUSDT`, a stablecoin pair priced near 1.0000 that the universe listing rule admitted. Their cost in R averages 48 R (cost in R = cost bps / risk bps) and their mean net dR is **-1.75 R**, **-34%** of the total. Excluding them the net mean dR is **+0.0704** (n 6,237); excluding the lowest 5% by risk (risk <= 147.8 bps, n 5,986) it is **+0.0753**. Trades with risk 5-50th percentile: +0.0606 mean; top half by risk: +0.0886. So the registered PASS (+0.0522) is the *conservative* read; it carries an untradable-pair artifact. This is a sensitivity cut, not a re-grade: the registered rule and its verdict stand as read.

## 3. What this does not establish (read before deciding)

1. **The margin is thin as registered: +0.0522 vs bar +0.05 (+0.0022 R).** The unit's declared MDE at n 6,300 is about 0.035 R, so a pass at +0.0022 above the bar is weak evidence on its own. Much of the thinness is the `USDCUSDT` artifact (section 2): without its 63 trades the same head reads +0.0704. That is a post-hoc cut on a graded population and does not itself promote; it says the registered number understates, not that the margin is safe.
2. **One pre-registered pass, two post-hoc priors that disagree.** neg25 on `bp2` read +0.061 gross and on `bp2_next60` +0.048 gross, both as *context arms* on graded windows (post-hoc, they never promote). The registered champion head on `bp2_next60` FAILED its gross bar (+0.0422, RQ-20261126-1e75-01).
3. **The 5 bps early-close charge is an ESTIMATE**, not a measured fill. Mean cost is 0.71 R per trade, heavy-tailed because cost in R scales as 1 / risk. A real taker + slippage cost above the estimate lowers the net directly.
4. **Backtest-source twins, not live trades.** Params are `trend_donchian_eth_4h`'s applied to other perps. No live trade has run under this head.
5. **Disjointness:** third60 is disjoint from the populations where neg25 was chosen (`bp2`, `bp2_next60`), so OPERATING-PLAN § 2 ("a number measured only over the grading window never promotes") is satisfied on this axis. The read ledger counts the population as read three times (f4d8-01, f4d8-02, and 7d3a-03 reads the same trades with a different action); f4d8-02 and 7d3a-03 were disclosed in their units.
6. **Same-trade overlap with D7 partial50:** the 7d3a-03 read (partial50, net +0.0255, 4/5 folds, PASS, same 6,300 trades) and this head are two different interventions on the same trades; they are **not** independent evidence and cannot be stacked.

## 4. Recommendation

**B (+A):** serve the head on `trend_donchian_eth_4h` as `annotate` (A, zero order effect, builds the live comparison on the real leg) and run a `bybit_1` testing twin with `close` (B), under the demo-floor rule. Real money (C) waits for the live bar (>= 20 live trades with R on the declared signal-time risk, sum R > 0, ~80% lower bound > 0; OPERATING-PLAN § 2) or a second registered disjoint net pass.
**If no answer:** nothing changes; the head stays research-only. **Revert:** config revert of the leg and the model id; no data is lost.

## 5. Open items for whoever applies it

- Train + export the 4h neg25 model (Tier-2) and register its id; the threshold is the replay's tau 0.10 on `below_half_r`.
- Confirm the twin leg's params equal `trend_donchian_eth_4h`'s at apply time (this packet's claim is as of 2026-11-28 `config/strategies.yaml`).
- **Universe defect to fix before the next read on bp2_third60:** the listing rule admits a stablecoin pair (`USDCUSDT`); a recipe that trades trends cannot trade it. Either exclude stable-quoted / stable-base pairs from `universe_legs` (a filter fixed before the run) or report the cut. The same 63 trades sit in the 7d3a-03 read.
- Writeback: the checklist row `ML-D8-EXITHEAD-HPN25-DOWNSTREAM` closes on this packet's decision.
