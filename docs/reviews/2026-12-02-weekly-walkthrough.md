# Weekly walkthrough 2026-12-02

> **Doc status:** `unknown` · category `unknown` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

> Several lanes write this one brief: **PERFORMANCE** (lane `PERF-REVIEW-PREP`), **ML + FRONTIER** (lane `ML-FRONTIER-PREP`) and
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
