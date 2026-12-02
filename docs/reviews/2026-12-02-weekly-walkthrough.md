# Weekly walkthrough 2026-12-02

> **Doc status:** `unknown` · category `unknown` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

> Three lanes write this one brief: **PERFORMANCE** (lane `PERF-REVIEW-PREP`), **ML + FRONTIER** (lane `ML-FRONTIER-PREP`) and
> **PRACTICE REFRESH**. A section another lane has not landed yet is simply absent. On a collision, the later lane merges `main` first.

<!-- PERF-REVIEW-PREP:START -->
# PERFORMANCE — /performance-review 2026-12-02: real money lost 15.6 R this week with no take-profit hit in 42 closes. `ml_entry` is now below its own backtest band, and the live-review closes that offset its losses last month stopped doing so. `tlt_pullback_1h` loses to its measured cost and needs its next cost lever this week

> Skill: `.claude/skills/performance-review/SKILL.md`. This run covers the scoreboard, Layer 0, CHECKS C1–C14, ANALYSIS and decisions.
> **C12 (backlog drain) was only partly done. C8, C9-cohort and C11 were not run.** See §4. **`/perf-followup` was not run.** It takes §3 as input.
> Windows: **7 d** (rolling, since 2026-11-25T18:12Z), **30 d**, **90 d**, lifetime.
>
> **Merged, deployed and observed are reported separately.** All trade figures are **OBSERVED** on the live read-only API (`/api/bot/performance`
> windows 7d/30d/all, read 2026-12-02 18:12Z; the route has no 90d window) and the diag journal (`journal?table=trades`, 4,000 rows, ids 4926–8925,
> back to 2026-08-22). Config facts are **OBSERVED on repo `main`** at `0b636b58b`, not on the VM. This PR changes this document, one review record
> and one checklist row. **It changes no config and no code.** Public repo: no balances. The $ figures are P&L only.
> The API returned HTTP 502 once at ~18:28Z and was back by 18:29Z (transient; noted for health-review, no action).

## S. Scoreboard

| book | 7d | 30d | lifetime | source |
|---|---|---|---|---|
| **real money** (`bybit_2` + `alpaca_live`) | **−15.63 R** / 42 (expR −0.37, WR 23.8%) · $ −27.76 (cov 0.98) · PF 0.20 · **0 TP reached** (20 SL, 22 mid-bracket) | −25.82 R / 111 (expR −0.23) · $ −54.43 (cov 0.99) · TP 2 | −182.0 R / 584 · $ −196.92 (cov 0.82) | `/api/bot/performance`, R basis `declaredInitial` 42/42 |
| **mirror** (`*_portfolio`) | −15.31 R / 44 · $ −10,282 (cov 0.93) | +18.37 R / 126 · $ −14,760. **The R is the slv fragment artefact again** (slv_trend_1h 10 rows +43.23 R; PI-20261125-PREP1125-0005 still open) | −18.76 R / 281 · $ −50,257 (cov 0.72) | same, `paperPortfolio` |
| **paper** (API `paper`, includes the mirrors) | −39.56 R / 119 (expR −0.33) · $ −42,051 (cov 0.93) · TP 7 | +36.21 R / 489 | −118.3 R / 2,170 (cov 0.51) | same, `paper` |

**Real money this week, by leg** (route 7d; how each trade closed comes from the journal):

| leg | n | R | $ | closes |
|---|---|---|---|---|
| `ml_entry` (`bybit_2`) | 35 (33 entry bars) | **−9.27** | −19.91 | sl 18 · live_review_close 17 · tp 0 |
| `tlt_pullback_1h` (`alpaca_live`) | 2 | **−3.11** | −1.81 | live_review_close 1 · **sl_cross 1, filled pre-market 0.69 below the stop** (trade 8774) |
| `ada_pullback_2h` | 2 | −2.18 | −3.65 | sl 1 · live_review_close 1 |
| `trend_donchian_sol_prop` | 1 | −0.92 | −2.26 | sl |
| `claude_desk_macro` | 1 | −0.14 | −0.10 | live_review_close (first real-money trade) |
| `ict_scalp_sol_15m` | 1 | −0.02 | −0.03 | sl at a tightened stop (first real-money trade after the 11-29 promotion) |

The other real-money legs (`trend_donchian_xrp_4h`, `trend_donchian_eth_4h`, `slv_trend_1h`, `tqqq_trend_long_1d`, `ml_entry_eq_struct`,
`index_capitulation_1x`) had **0 real-money closes** this week. Roster read from `config/accounts.yaml`: `bybit_2` 7 legs, `alpaca_live` 6 legs.
Two legs joined since last week: `ict_scalp_sol_15m` (live-bar path, #30385, 11-29) and `claude_desk_macro` (operator-approved desk route, #30307, 11-29).
`index_capitulation_1x` was wired on 11-25 (#28869).

**Would a sceptical quant believe each real-money leg has edge?** From the offline record net of the full cost stack, with C13 DSR and the live bar
(now counted once per decision) beside it.

| leg | offline record | DSR | live bar (decisions / rows, ΣR, lcb80) | sceptic |
|---|---|---|---|---|
| `ml_entry` | +0.037 R/trade, n 907, clustered | not computed | **FAIL** 120 / 213, −18.54, −0.22 | **No.** Live is now below the i.i.d. band (C2) |
| `ada_pullback_2h` | +0.40, n 67 | 0.254 | FAIL 51 / 86, +3.38, −0.09 | No. Plausible, not shown |
| `ict_scalp_sol_15m` | n 87 (C2 band) | **0.003** | **PASS** 50 / 58, +15.69, **+0.11** (pnl-measured subset PASS) | **Partly.** The live record is out-of-sample and clears the bar. The offline record does not |
| `trend_donchian_sol_prop` | +0.093, n 538 | 0.332 | n_short 7 / 17, −5.31 | No |
| `trend_donchian_xrp_4h` | +0.076, n 46 | 0.023 | n_short 14 / 26, +4.35, +0.07 | No |
| `trend_donchian_eth_4h` | +0.229, n 135 | 0.286 | FAIL 30 / 59, +1.02, −0.17 | No |
| `slv_trend_1h` | S26 reprice FAIL (2/4 folds) | 0.581 | FAIL 24 / 37, +1.37, −0.31 | No |
| `tlt_pullback_1h` | **S26 FAIL −26.24 R, 0/4 folds; limit-entry lever FAIL** | **0.005** | n_short 15 / 20, −5.02, −0.66 | **No** |
| `tqqq_trend_long_1d` | +0.236, n 54 | 0.533 | n_short 1 | No (mechanics probe) |
| `ml_entry_eq_struct` | +0.49, n 207 | not computed | n_short 4 / 5, −0.14 | No |
| `index_capitulation_1x` | **no record at `comms/strategy_evidence/`** (research verdict under `comms/research/RQ-20261014-470a-11/`) | not in ledger | 0 trades | No record the tools can read |
| `claude_desk_macro` | **no record** (desk path) | not in ledger | n_short 2 / 4, −0.01 | No record |

`ict_scalp_sol_15m` is the only real-money leg whose own record clears a bar, and it cleared the live bar, not Stage 0.

---

## 0. Prior calls (Layer 0)

`comms/reviews/` has no JSON for 2026-11-25. These calls are graded from the 11-25 walkthrough §3.

| # | call (p) | check re-run now | result | did the action happen? |
|---|---|---|---|---|
| D1 | `ml_entry` has no working demotion trigger (0.85) | the trigger is recorded; the per-bar live bar is re-run | **hit.** Operator 11-27: *"Don't grant, stop asking, get it working"*. Rule refused; the fix goes to ML-PRIMARY / drift remediation. Live bar (decisions) FAIL n120 −18.54 R | yes (decision recorded; PI-…-0003 closed by the operator) |
| D2 | `tlt_pullback_1h` fails at S26 on the 8-year window (0.6) | look for the e11f-02 S26/S53 re-run under `research/results/` | **unresolved.** It did not run. Nearby evidence: RQ-20261126-11d7-16 (limit entry at S26) **FAIL** | **No.** Re-noted on PI-20261125-PREP1125-0002. Its next levers are now filed as iteration units (§3 D2) |
| D3 | the live bar counts accounts and fragments as decisions (0.9) | `live_bar.py --json` | **hit.** It prints `n` (decisions) beside `n_rows`. `slv_trend_1h` FAIL n24 ≤ 25 | yes (LIVE-BAR-KEY-BY-CONFIG). PI-20261125-PREP1125-0001 **closed done** this run |
| D4 | the `ml_entry` silence since 11-24 has a nameable cause (0.7) | a decision-log read naming the cause | **void.** The item was dropped on "resumed" (rows again from 11-26). The decision log was never read, so the cause stays unnamed | partly (dropped on resume, not on explanation) |
| D5 | `/performance` and C2 sum repeated-entry fragments (0.95) | route 30d mirror; C2 `slv_trend_1h` | **hit.** It still does: mirror `slv_trend_1h` 10 rows, +43.23 R, $ +3,018. C2 ABOVE_BACKTEST pct 100 from the same rows | **No.** PI-20261125-PREP1125-0005 re-noted |
| G1 (carried) | the per-bar cap reads forward at ≥ 30 bars | f7c1-08 | unresolved (forward bars still < 30) | — |
| G6 (carried) | `hold_vs_close` denominator | `live_review_grade.py --live --json` | unresolved. Whole-history hold_vs_close is n499, mean +0.063 (ESTIMATED). No windowed re-read this run | — |

`review_followthrough.py --source performance-review --window-days 7`: 22 filed in the last 7 d, 4 done, 2 killed, 16 open (27% closed within 7 d).
Backlog: **36 open, 47% due, median age 14 d, 6 with no owner** (oldest: SRQ-20260715-REALMONEY-ALLOC-BENCHMARK, 140 d).
*Footer (housekeeping, not a health measure):* 5 new calls · hit 3 (D1, D3, D5) · void 1 (D4) · unresolved 1 (D2) · miss 0. Brier over the 3 resolved
is 0.012, **INDETERMINATE** (< 10 resolved). Series of resolved calls: 10-28 1 · 11-04 1 · 11-11 2 · 11-18 5 · 11-25 5 · 12-02 3.

---

## 1. CHECKS (numbers only)

**C1 — per-leg scorecard, four windows.** Real money. R and $ for 7 d, 30 d and lifetime come from `/api/bot/performance` (declared-initial R). The route
has no 90d window, so **90 d is from the journal**: n, $, and R against the *stored* stop (ESTIMATED; stored stops can be tightened, which inflates |R|).

| leg | 7d n / R / $ | 30d n / R / $ | 90d n / $ / stored-stop R (journal) | lifetime n / R / $ (cov) |
|---|---|---|---|---|
| `ml_entry` | 35 / **−9.27** / −19.91 | 93 / −20.17 / −50.94 | 94 / −47.40 / −19.5 | 94 / −19.11 / −47.40 (0.99) |
| `tlt_pullback_1h` | 2 / −3.11 / −1.81 | 2 / −3.11 / −1.81 | 3 / −1.26 / −3.1 | 3 / −1.81 / −1.26 (0.67) |
| `ada_pullback_2h` | 2 / −2.18 / −3.65 | 5 / +1.73 / +7.84 | 17 / +2.60 / +3.0 | 23 / −1.71 / −9.65 (1.00) |
| `trend_donchian_sol_prop` | 1 / −0.92 / −2.26 | 4 / −2.58 / −6.59 | 7 / −15.35 / −6.7 | 7 / −5.51 / −15.35 (1.00) |
| `trend_donchian_xrp_4h` | 0 | 2 / +0.60 / +1.80 | 4 / −1.84 / −1.2 | 10 / −0.54 / −6.73 (0.70) |
| `trend_donchian_eth_4h` | 0 | 1 / −1.04 / −2.84 | 11 / −24.26 / −7.8 | 19 / +4.66 / +4.71 (0.68) |
| `claude_desk_macro` | 1 / −0.14 / −0.10 | 1 | 1 | 1 |
| `ict_scalp_sol_15m` | 1 / −0.02 / −0.03 | 1 | 1 | 1 |
| `ml_entry_eq_struct` | 0 | 1 / −0.11 / −0.34 | 1 | 1 |
| `slv_trend_1h`, `tqqq_trend_long_1d`, `index_capitulation_1x` | 0 | 0 | 0 | 0 real-money closes |

p10/p25 and max DD in R per leg: **not computed this run** (§4).

**R per capital-day and giveback** (operator headline measures). Source: `giveback_census.py` on real-money journal rows filtered by `closed_at`, with
the position-telemetry dump (newest 1,000 positions). Lifetime is `could_not_look` because telemetry covers only the newest 1,000 positions.
⚠️ The census's realised R does not match the route's (see Surprises; PI-20261202-PREP1202-0004). Read these as ESTIMATED.

| window | real-money pooled n (of journal n) | net R / capital-day | peak R p50 | realised R mean | giveback R mean | giveback ÷ peak |
|---|---|---|---|---|---|---|
| 7 d | 33 (of 42) | **−0.369** | 0.35 | −0.12 | 0.64 | 1.21 |
| 30 d | 100 (of 111) | −0.198 | 0.43 | −0.08 | 0.77 | 1.11 |
| 90 d | 134 (of 159) | −0.169 | 0.46 | −0.11 | 0.91 | 1.13 |

Per leg, 30 d: `ml_entry` n85, −0.387 R/cap-day, giveback share 1.13 · `ada_pullback_2h` n5, **+0.197** (share 0.66) · `trend_donchian_sol_prop` n4, −1.444 ·
`tlt_pullback_1h` n2, −0.260 (share 2.01). Giveback ÷ peak above 1 means trades went green and then, on average, gave back more than their peak.

**C2 — expected vs realised** (`live_vs_backtest.py`; cuts set with `--since` to last week's cut per leg, plus each new leg's wiring commit, because
the default cut is reset by the no-op refactor bd0c301419: row LVB-FINGERPRINT-NOOP-CUT):

| leg | real money | mirror | cut |
|---|---|---|---|
| `ml_entry` | **BELOW_BACKTEST** n62 −15.78 R pct 1.9 (i.i.d.) · **block band CONSISTENT pct 8.3**, p5 −18.81 | BELOW_BACKTEST n62 −15.89 pct 1.9 | 11-15T13:21Z |
| `ada_pullback_2h` | CONSISTENT n5 +1.73 pct 47.3 | same | 11-06 |
| `trend_donchian_xrp_4h` | INSUFFICIENT_N n2 +0.60 | same | 11-06 |
| `trend_donchian_sol_prop` | INSUFFICIENT_N n3 −2.17 pct 22.9 | same | 11-06 |
| `tlt_pullback_1h` | INSUFFICIENT_N n2 **−3.11 pct 0.0** | n2 −3.16 pct 0.0 | 11-15 |
| `ict_scalp_sol_15m` | INSUFFICIENT_N n1 −0.02 | same | 11-29T23:17Z |
| `ml_entry_eq_struct` | INSUFFICIENT_N n1 −0.11 | n4 −0.14 pct 16.7 | 11-17 |
| `slv_trend_1h` | NO_LIVE_TRADES | ABOVE_BACKTEST n10 +43.23 pct 100 (**fragment artefact**, D5) | 11-12 |
| `index_capitulation_1x`, `claude_desk_macro` | **NO_BACKTEST** (no `comms/strategy_evidence/<leg>.json`) | same | 11-25 / 11-29 |
| `trend_donchian_eth_4h`, `tqqq_trend_long_1d` | NO_LIVE_TRADES | NO_LIVE_TRADES | 11-13 / 11-15 |

**C3 — decay (interim; no sequential instrument, row `PERF-CHECKS-SCORECARD`).** Real-money expR: 7 d −0.37, 30 d −0.23, lifetime −0.31. `ml_entry`
route expR: 7 d −0.265, 30 d −0.217, lifetime −0.203. Its offline mean is +0.037. Every other real-money leg has ≤ 5 closes since its cut.

**C4 — attribution.** Real-money closes in the 7 d window (journal, n=42): **sl 21 (one sl_cross), live_review_close 21, tp 0.** No reconciler, operator
or watchdog closes. For `ml_entry`, stored-stop R by close type: **this week** SL 18 closes −12.5 R, live-review 17 closes −0.07 R, TP 0. **Prior 23 days:**
SL 27 −25.35 R, live-review 19 **+5.51 R**, TP 5 +12.32 R, max_hold 6 +0.18 R. By side this week: longs 14 −5.77 R, shorts 21 −6.81 R. Last month, shorts
were the profitable side (+14.39 R over 20).
`real_money_close_attribution.py` and `live_bt_trade_join.py` were not run (§4).

**C5 — cost drift.** `realized_slippage.py` needs a `pull` step first and was **not run** (§4). The cost question for `tlt_pullback_1h` is answered by the
S26 reprice and the 11d7-16 result (§2 Q2).

**C6 — baselines.**
- **Live review** (`live_review_grade.py --live --json`, whole history): 870 reviews on 218 packages, 122 altering calls, 57 priced, 65 could not be priced
  (candles start after the review 31, replay mismatch 19, no trade row 12). Applied **close: n41, mean dR +0.39, hit 0.88, worst −2.30**. Applied alarm:
  net dR **+16.05** over 41 priced applies (rule: < 0 over ≥ 20 → propose recommend mode; it does not fire). hold_vs_close (ESTIMATED, uncharged close cost):
  n499, mean +0.063. Close calibration: UNDERCONFIDENT (n37, hit 0.92 at mean confidence 0.60). tighten_sl use rule: HOLD_SCOPE (5 packages < 20).
- **Desk** (`desk_grade.py --live --json`): 254 decisions (32 propose_entry, 222 no_trade), 26 priced. Absolute mean +0.47 R [−0.04, +0.99]. Desk minus random
  −0.25 [−0.79, +0.29]. Desk minus system +0.72 [+0.02, +1.42] against 228 system closes (mean −0.25). All **INDETERMINATE (n=26 < 30)**. Promotion gate NOT_YET.
- **Per role** (`claude_role_grade.py --live`): in-trade **close: graded 36, PROPOSE_WIDEN**. no_trade counterfactual: 32 independent, −0.21 R [−0.87, +0.45],
  INDETERMINATE. Every other class is insufficient_n or no_data.

**C6b — LTR grade freshness.** `attention_watch.py` printed the digest only. The `ltr_grade` probe line did not appear in its output, so this is
**could_not_look on the probe**. The grader itself ran (C6: 41 applied closes priced).

**C7 — TP doctrine** (`check_tp_doctrine.py`, re-run): 94 routings / 63 distinct legs. Compliant: **real money 2/13** (`ml_entry`, `trend_donchian_eth_4h`),
prop 4/6, mirror 2/13, paper 5/62. On real money, `claude_desk_macro` has no target (FAIL entry_tp + tp_revision) on both books. `trend_donchian_sol_prop`
has an unreachable target (6 R, reach 0.019). The other 8 fail tp_revision. TP-REACH floor: 4 below, 9 reachable, 50 unmeasured of 63. Baselined debt 81.
Separately, the first real-money `ict_scalp_sol_15m` bracket carried a **25 R sentinel TP at the venue** (PI-20261130-CSINTAKE-0001/0002, open).

**C8 — data coverage.** `classify_paper_records.py` was **not run** (§4). `journalTrust` read: `accountsKnownDivergent ['bybit_2']`,
**`accountsUnrecorded ['alpaca_live']`**. Last week this had cleared; it is back. R basis 7 d: declaredInitial 42/42. rProvenance: unverified 37,
tightenedVsDeclared 10, contaminated 4, confirmedInitial 1.

**C9 — grading.** Fresh: newest `reviewed_at` 2026-12-02T03:41Z, 0.6 d old against a 3 d limit, over 5,009 rows. The grade-vs-outcome cohort table was
**not recomputed** (§4).

**C10 — research pipeline** (`research_disposition.py --unread-only`): dispositioned 153, **unread 21** (last week 21), superseded_unread 308,
corpus_unreadable 0. All 21 are e35 results, mostly `accruing`. `ada_pullback_2h`, `trend_donchian_eth_4h` and `trend_donchian_xrp_4h` read `infeasible`
power. Research-ops owns these.

**C11 — books.** Paper-book tracker: **not appended** (§4). Real-money allocation benchmark: not computable (SRQ-20260715, 140 d, no owner). Prop trade
quality: not run.

**C12 — backlog gate.** 36 open performance-review records. **3 were re-checked** this run: the 5 PREP1125 items minus the two the operator and health
had already closed (PREP1125-0001 closed done; 0002 and 0005 re-noted with this run's observation). **count_untriaged = 33. C12 is INCOMPLETE** (§4).

**C13 — DSR probation** (`dsr_probation.py`): 12 production legs. 8 on probation (DSR ≤ 0.95), 2 not computed (`ml_entry`, `ml_entry_eq_struct`),
**2 not in the ledger with NO LIVE UNIT: `claude_desk_macro`, `index_capitulation_1x`** (iteration orphans, PI-20261202-PREP1202-0003).
`tlt_pullback_1h` now lists a unit (RQ-20261126-174), so last week's orphan is cleared. `ict_scalp_sol_15m` is on probation at DSR 0.003.

**C14 — counterfactual CHECK table** (`cf_bulk_live.py run --paths` + `cf_check_table.py`): 1,131 of 2,903 closed packages graded. Not graded: pairs 716,
no_filled_leg 646, non-crypto 224, legs_not_closed 125, horizon 61. **Fidelity FAIL overall: 33.7% within 0.1 R** (n 1,126; median abs gap 0.265 R). Every leg
is `ESTIMATED_LOW_FIDELITY`, so **no counterfactual arm is read as a result.** For real-money legs: `ml_entry` (n74, fidelity 52.7%) actual −0.192 vs replay
−0.408 R/package, which is consistent with management helping over the whole history; its best arm alt_sl0.75x_tp6R is +0.172 [−0.157, +0.555], best of 27.
`ict_scalp_sol_15m` (n50, fidelity 26%) actual +0.287 vs replay −0.100. `ada_pullback_2h` (n50) +0.141 vs +0.134.

---

## 2. ANALYSIS

### Q1 — Is `ml_entry` now outside what its backtest allows, and why did live review stop rescuing it? *(real money; −9.27 R of the book's −15.63 R this week)*

The operator closed the demotion question on 11-27 and again on 12-02 (relayed by Manager 12-02a, verbatim: *"don't bother coming to me with a demotion call for ML entry. We just need to figure out what we're doing this week to make it a winning ML instead of a losing one"*). So this question asks only what the fix needs to know this week.

- **H-noise.** The model has a thin edge (+0.037 R/trade) and this is a bad draw. *Predicts:* live R stays inside the clustered band, and the side and
  close-type mix looks like the record. *Test:* C2 block band → **pct 8.3, CONSISTENT**. The i.i.d. band says pct 1.9, but the i.i.d. band is too narrow for a
  leg that enters 2–5 trades per bar (G3, 11-25). **Survives, weakly.** At the current rate (≈ −0.26 R/trade, ~35 trades/week), the block band's p5 (−18.8 R)
  is crossed within about a week.
- **H-decay / regime.** The edge was in the short side last month (+14.39 R over 20 shorts in the prior 23 d) and is gone this week (21 shorts −6.81 R).
  *Predicts:* the loss is common across served models and lines up with a market change, not a model change. Existing evidence: PI-20261129-RXXYCWZC-0001
  ("post-11-18 −0.50 R/trade, common across served models", exploratory). **Not eliminated.**
- **H-management.** Live review added value last month and stopped. *Test:* stored-stop R of live-review closes: +5.51 over 19 (prior 23 d) → **−0.07 over 17
  (this week)**. Whole-history applied closes still grade +0.39 R vs hold (C6, n41). **Survives as a description.** The live-review close still beats holding to
  the stop. But it is now closing trades near flat, not near profit, because trades no longer reach profit: 0 of 35 hit the 1.5 R TP, and peak R p50 is 0.34.
- **H-measurement.** The route's R is inflated by fragments or tightened stops. *Test:* 33 distinct entry bars for 35 trades, so clustering is low this week.
  rProvenance shows 10 tightenedVsDeclared, which makes the stored-stop R *more* negative than declared R, not less. **Eliminated as the main cause.**

**What survived:** noise (weakly) and regime/decay. The signal stage loses, and management no longer has profit to bank. **p = 0.6** that by next review the
real-money loss since 11-15 is below the block band's p5. **Money at stake:** about −9 R/week on real money (~$20/week at this account's size), plus the
same R on the mirror. **Decision:** no new row. The fix path is the operator's chosen one (ML-ENTRY-REDESIGN, in flight, due 12-03). The facts above are
noted on it and on ML-ENTRY-DYNAMIC-SL. Count of comparisons: 4 hypotheses on one leg; the side split is one of 2 splits looked at.

**Levers for this week, ranked by what the evidence above points at** (each is an iteration target, not a verdict):
1. **Exit geometry** (ML-ENTRY-DYNAMIC-SL): 0 of 35 trades reached the 1.5 R TP and peak R p50 is 0.34, so the TP sits beyond where trades peak. A nearer TP or
   a break-even / trailing step is the most direct lever. The C14 lead (alt_sl0.75x_tp6R, +0.17 R, best of 27, low fidelity) needs a pre-registered test.
2. **Side / regime conditioning**: last month the shorts made +14.4 R and this week they lost −6.8 R. Test whether a regime input (the trend/vol cell) separates
   the two periods on the Stage-0 record (ML-ENTRY-REDESIGN, side-neutral design).
3. **Per-bar cap** (G1, f7c1-08): it reads at ≥ 30 forward bars. Clustering is low this week (33 bars, 35 trades), so this lever matters less now.

### Q2 — What is `tlt_pullback_1h`'s next lever? *(real money; DSR 0.005; an iteration target per the operator's 12-02 direction)*

- **H-cost.** The edge is smaller than the measured 26 bps round trip. *Evidence:* S26 reprice net −26.24 R, 0/4 folds (f2a4). The cost lever (post-only
  limit entry, rest 1–3 bars; RQ-20261126-11d7-16) **FAILS**. **Survives.**
- **H-noise.** Two live trades say nothing. True: live n2 is not evidence either way, and C2 says INSUFFICIENT_N. But the case does not rest on live R. It rests
  on the offline reprice. **Not decisive.**
- **H-execution (new).** Trade 8774's stop was 81.03. It exited by `sl_cross` at 80.34 at 13:02Z (08:02 ET, pre-market), losing about 3.4× its stored-stop risk.
  A 1 h equity leg that holds overnight can lose several R past its stop if the stop only acts at the next print. Stage 0 does not model that. **Survives**
  as a second, independent cost. Filed to health-review (PI-20261202-PREP1202-0002).

**Diagnosis block** (skill § Underperformance → diagnose, don't demote): cause = **cost** (measured, S26) plus **overnight stop overshoot** (one observation).
Levers tried: limit entry (FAIL). One lever is not tried: the 8-year S26/S53 re-run (PI-20261125-PREP1125-0002; it can only *confirm* the failure, since the
recent window already fails). **No demotion is proposed** (operator 12-02: underperformers are iteration targets). **Next levers, in order:** (a) cut the cost
per unit of edge: trade fewer, larger-edge signals (a stricter pullback depth or a higher-timeframe filter) so the 26 bps is a smaller share of each trade;
(b) stop the overnight overshoot: flatten before the close or hold only in RTH, once PI-20261202-PREP1202-0002 names the stop mechanism; (c) the 8-year
S26/S53 re-run, to know whether the edge was ever larger than the cost. **p = 0.75** that the 8-year re-run also fails S26. **Premortem:** if the levers are
authored but none passes, the leg keeps losing about one cost per trade on real money. That is small in $ at this account size, and it is visible every week
in C2 and the live bar. **Money:** negative by construction at 0/4 folds until a lever passes.

### Q3 — Does `ict_scalp_sol_15m` deserve its new real-money slot? *(promoted 11-29 on the live-bar path)*

- **H-real edge.** The live bar is out-of-sample (trades after the leg's offline decision) and passes when counted per decision: n50 decisions, +15.69 R,
  lcb80 +0.11. The pnl-measured subset also passes. C14 has actual +0.287 vs replay −0.100 R/package. **Survives.**
- **H-luck / multiple testing.** `live_bar.py` reads 61 legs. 26 have n ≥ 20, and **5 of those 26 pass**. At an 80% one-sided bound, about 5 of 26
  (20%) would pass by chance if every leg had zero edge. So the pass count is what chance alone gives, a single PASS is weak, and DSR 0.003 says the
  offline record does not support it. **Survives.** This is the sceptic's case.

**What survived:** both. The promotion followed the operator's 11-17 rule (live results that clear the live bar promote), so it is valid as process. The
sceptical answer is "partly". **p = 0.55** that its live bar still reads PASS at next review. **Decision:** no action, because the rule was applied as written
and the leg has 1 real-money trade. The mechanics fault on that trade (25 R sentinel TP at the venue) is already filed (PI-20261130-CSINTAKE-0002).

### Q4 — Why did real money hit zero take-profits this week? *(cross-leg; operator headline measure)*

0 TP in 42 real-money closes (30 d: 2 in 111). Giveback ÷ peak is above 1 in every window (1.21 / 1.11 / 1.13). Peak R p50 is 0.35–0.46. TP doctrine has
11 of 13 real-money routings failing tp_revision. **H-noise** is unlikely to explain all of it, because the 30 d window has the same shape. **H-structural:** the
declared targets (1.5 R for `ml_entry`, 3.5–8 R for the trend and pullback legs) sit far beyond where these trades peak, and nothing revises them during the trade.
The C14 best arms for `ml_entry` and `trend_donchian_xrp_4h` point the same way (a nearer TP or a tighter SL), but they are low-fidelity, in-sample leads.
**This is one mechanism across legs (A5), not N leg findings.** It is already owned: TP-PREDICT-HEAD (tp_revision) and ML-ENTRY-DYNAMIC-SL. **Decision:** no new
row. The numbers are noted on ML-ENTRY-DYNAMIC-SL.

### Surprises (A4)

1. **The giveback census and the route disagree on realised R** for the same leg and week (`ml_entry` −0.034 vs −0.265 R/trade). The census reads the
   telemetry's final open R. The route reads declared-initial R. Net R per capital-day is an operator headline measure, so this matters. Filed
   PI-20261202-PREP1202-0004.
2. **Two real-money legs have no evidence record the tools can read** (`index_capitulation_1x`, `claude_desk_macro`). For the first, a research verdict exists
   under `comms/research/RQ-20261014-470a-11/` but not at `comms/strategy_evidence/`. Filed PI-20261202-PREP1202-0003.
3. **`alpaca_live` is unrecorded in journalTrust again** after clearing last week. This is for health-review. Noted, not filed separately, because health-review
   reads journalTrust directly.
4. **The live-review close's contribution to `ml_entry` went from +5.5 R to ≈ 0** with no change in the close class's whole-history grade. See Q1.
5. Paper lost −39.6 R this week, with 0 winners in 13 trend-family trades across 6 sibling legs. Siblings moving together points to a common market factor,
   not decay in one leg. 30 d paper is +36.2 R. **Not material** at one week. No action.

---

## 3. Decisions (ranked by money; each carries a pre-registered check)

| # | call (p) | decision · tier | pre-registered check | ending · due_by |
|---|---|---|---|---|
| **D1** | the real-money `ml_entry` loss since 11-15 falls below the block band's p5 by next review (0.6) | no new row. Inputs noted on the operator's fix path · T1 | `live_vs_backtest.py --leg ml_entry --since ml_entry=2026-11-15T13:21:00Z --block-by-entry-bar`: hit iff real-money verdict BELOW_BACKTEST | **ML-ENTRY-REDESIGN** (in flight) · due **2026-12-03** · L-ML-LIVE |
| **D2** | none of `tlt_pullback_1h`'s tried cost levers passes; the 8-year S26 re-run also fails (0.75) | **iteration**: author the next cost / overnight levers (§2 Q2) as pre-registered units; no demotion · T1 | each unit: PASS iff S26 net R > 0 and ≥ 3/4 folds, n ≥ 39 | **PI-20261202-PREP1202-0001** (iteration units) · due **2026-12-09** · L-LADDER; unit **PI-20261125-PREP1125-0002** · due 2026-12-09 |
| **D3** | an equity leg held overnight can exit far past its stop (one observation: 3.4× risk) (0.6) | health read of the stop mechanism · T1 read | the stop mechanism is named (venue resting RTH-only vs software cross), and Stage 0 either models it or it is prevented | **PI-20261202-PREP1202-0002** → health-review · due **2026-12-09** · L-LADDER |
| **D4** | the giveback census understates the magnitude of real-money R/capital-day (0.7) | tooling fix · T1 · adds no gate | census realised R mean within 0.05 R of the route's expR on the same closed set, or it prints why not | **PI-20261202-PREP1202-0004** · due **2026-12-09** · L-LADDER |
| **D5** | two real-money legs cannot be read by C2 / C13 for lack of an evidence record (0.95) | write the record or a recorded by-design exemption; register a live unit · T1 | C2 verdict ≠ NO_BACKTEST for `index_capitulation_1x`; C13 lists a unit or exemption for both | **PI-20261202-PREP1202-0003** · due **2026-12-09** · L-LADDER |
| **D6** | `ict_scalp_sol_15m` still clears the live bar at next review (0.55) | no action, because the promotion followed the 11-17 rule and the leg has 1 real-money trade | `live_bar.py --json`: hit iff verdict pass | — (monitor). TP sentinel: PI-20261130-CSINTAKE-0002 |
| **D7** | the route and C2 still sum fragments (carried D5) | no new call. Still open | as filed | **PI-20261125-PREP1125-0005** · re-noted |
| — | real-money TP reach (Q4) | no action, because it is one mechanism already owned | — | TP-PREDICT-HEAD, ML-ENTRY-DYNAMIC-SL (noted) |

**No Tier-3 change is enacted or proposed.** **Premortem on D2:** see §2 Q2. **Premortem on D4:** if the fix switched the census to declared R where declared R itself is contaminated (4 rows this week), the
headline would get worse, not better. That is why the check also asks the census to print its provenance split.

`/perf-followup` hand-off: D2's unit (PREP1125-0002) is a Track 1 input. Q1's open hypothesis (regime vs decay on the short side) is a Track 1 / ml-review input.
Q4 is a Track 2 lesson (targets sit beyond where trades peak).

**Proposal → row/unit → due_by**

| proposal | row / unit / decision | due_by |
|---|---|---|
| `tlt_pullback_1h` next cost / overnight levers as units | PI-20261202-PREP1202-0001 → perf-followup Track 1 | 2026-12-09 |
| `tlt_pullback_1h` 8-year S26/S53 re-run | PI-20261125-PREP1125-0002 → perf-followup unit | 2026-12-09 |
| `ml_entry` block-band check feeds the redesign | ML-ENTRY-REDESIGN (note) | 2026-12-03 |
| overnight stop overshoot on alpaca equity legs | PI-20261202-PREP1202-0002 (health-review) | 2026-12-09 |
| giveback census realised-R basis | PI-20261202-PREP1202-0004 | 2026-12-09 |
| evidence records for `index_capitulation_1x` and `claude_desk_macro` | PI-20261202-PREP1202-0003 | 2026-12-09 |
| route and C2 fragment handling (carried) | PI-20261125-PREP1125-0005 | 2026-12-02 (due; manager to assign) |
| real-money TP reach | ML-ENTRY-DYNAMIC-SL (note); TP-PREDICT-HEAD | 2026-12-02 (due; existing rows) |

## 4. Not done

- **C12 backlog drain is incomplete:** 33 of 36 open records were not re-checked this run.
- **C5** `realized_slippage.py` (needs a `pull` step), **C8** `classify_paper_records.py`, the **C9** grade-vs-outcome cohort table, the **C11** paper-book
  tracker append and prop trade quality were not run. **C4** `real_money_close_attribution.py` and `live_bt_trade_join.py` were not run. The budget went to
  Q1–Q4 and C14.
- **C1** p10/p25 and max DD in R per leg were not computed. **90 d R** comes only from the journal's stored stop (ESTIMATED).
- **C6b**: the `ltr_grade` probe line did not appear in `attention_watch.py`'s output. Recorded as could_not_look.
- Prop trade quality not run. Scope note from the manager (12-02): prop is now only `velotrade_1`, which trades the `bybit_2` roster; `breakout_2` and
  `tradeify_1` are dry run.
- No blind-then-reveal grades, no M13 insights cross-check, no Claude-channel ping. The manager is the reporting path.
- The machine record is `comms/reviews/performance-review-20261202-190000.json` (calls and scorecard only, so the next Layer 0 can grade them).
<!-- PERF-REVIEW-PREP:END -->
