# Monthly deep audit 2026-12-02: real money is down a further 11 points of inception % in a week, and the roster that trades on 5 accounts (all 3 live prop, both NT8) exists only on the VM overlay, where no repo guard looks

> **Doc status:** `unknown` · category `evidence` · last verified `2026-12-02` · lane `DEEP-AUDIT-20261202` (session_01AFoLuLuoPxhKpmLgf28QKh, dispatched by Manager Session 2026-12-02a, session_01AFoLuN9qGryV1otxEjyEGH; job `deep-audit`, config/reset_protocol.yaml) · window 2026-11-25T18:45Z → 2026-12-02T18:45Z · **all four passes** (monthly; supersedes this week's weekly-audit). Passes 0–1 ran in full. Passes 2–3 ran at reduced depth: one read-only subagent each, whose claims I spot-checked (R definitions at 3 file:lines, `build_exit_panel.py` predicates, protection_reassert defaults) · live reads 18:17–18:45Z: `/api/bot/*` and `/api/diag/*` direct; trades journal 1,000 rows = 11-18…12-02 (the 7-day window is complete)

## S. Scoreboard (`GET /api/bot/work/scoreboard`, 18:20Z, read_state `read`, 8,925 rows; public repo, so % and PF only)

| book | inception: n · net % · PF · measured share | trailing 30 d: n · net % · PF · measured share | 11-25 inception % |
|---|---|---|---|
| real money | 608 · **−61.29 %** · 0.62 · 82 % | 111 · **−13.79 %** · 0.52 · 99 % | −50.26 % |
| prop (2 of 3 accounts read) | — · −5.7 % (equity vs declared size) · — | 57 · −2.37 % · 0.50 (55 of 57 fills unverified) | −3.78 % |
| mirror | 281 · −25.14 % · 0.61 · 72 % | 126 · −9.96 % · 0.65 · 92 % | −19.90 % |
| paper | 2,045 · +0.29 % **(all priced) / measured $ negative** · 0.99 · 48 % | 378 · +1.12 % · 1.05 · 91 % | +2.51 % |

- **Every real-money and mirror number moved the wrong way in 7 days.** Real money lost 11.0 points of inception %, and its 30-day PF is 0.52 on 99 % measured rows.
- **The % column still folded estimated P&L** after the $ headline moved to measured on 11-26. Paper showed a negative measured $ beside **+0.29 %**. Fixed in this PR: `pct_measured`, the measured numerator over the same equity denominator, plus a test. AUD-20261202-SCOREBOARD-PCT-FOLDED.
- **Would a sceptical quant believe the production legs have edge? No, with one possible exception.** The trial ledger (11-27, 58 evidence records) has 5,189 configs tried, 32 Stage-0 passes and **1 survivor** (DSR > 0.95 and BHY > 0). That is the same single survivor as 11-25, while configs tried rose by 757. Ten legs are rostered for real money.

## 0. Prior calls (20 open AUD rows from 10-19 … 11-26, each read from the work store)

- **The stall class recurred for the third time.**
  - **15 of 20 open AUD rows have `lane` null** and only re-date notes since 11-25/26 (BACKLOG-DRAIN 11-26, 11-30).
  - **HANDOFF-TO-DYING-LANE's own pre-registered check failed.** Its check reads "0 of 15 untouched at the 12-02 audit", and all 15 are untouched.
  - The history: AUDIT-ROWS-NOT-LANED was closed `done` on 11-12 once owners were assigned, and the class came back on 11-25 and again now.
  - **Why it is not closing:** "owner: manager" is not a lane, and a drain's only move on an overdue row is to re-date it (p 0.8, INFERRED).
  - **Decision put to 12-03 planning:** one AUD drain lane this week, or kill each row with a reason. Plus a report-only re-date counter (AUD-ROW-REDATE-LOOP; no gate).
- **Graded:**
  - **OPTIONS-CLOSE-LEAVES-LEGS → miss.** #28937 is in the running trader (c76e5f6c6), yet today gdx_pullback_1d 8852 closed `tp` at 16:44Z. Both GDX call legs were orphan-adopted (8901/8902) and flattened 2 min later. Back to `queued`.
  - **READSTATE-OK-ON-NULL → hit, and worse:** 8 of 16 accounts read `ok` with positions null, up from 2 of 14.
  - **INV-ALPACA-PROTECT-BLIND → reproduces.**
  - **AMENDMENTS-UNLOGGED → closing:** 43 unlogged amendments → **3**, on a full unshallow.
  - **RESEARCH-OPS-CADENCE → void this week.** `research_ops_age_h` is 120 h because the operator paused the routine on 11-26 for usage until the reset. It is not a defect.
  - Re-measured in pass 2, still open: TICK-SIZE-OWNERS (6 homes), PREDICATE-FALLBACK-DRIFT (wider: `build_exit_panel.py` too), SIZE-UP-AT-CALLERS (3 non-opting callers, one new).
  - The other 9 were not re-run (§ 4).
- **State lie:** GATE-AUDIT is `queued` while its note says "0 open gate decisions remain". The fix is noted on the row.
- Footer: hit 6 · miss 1 · void 1 · unresolved 12. Closed with a detector since 11-25: 2 (SCOREBOARD-SIGN-ON-ESTIMATED, CADENCE-CONTRADICTION). SIGN's class sweep found the % residual (§ 2b). Cumulative closure 7/53. Brier INDETERMINATE (< 10 resolved calls with a stated p). review_followthrough was not run (§ 4).

## 1. CHECKS (self-tests 7/7 green; "prior" = 11-25)

| id | status | value · population | prior | positive control |
|---|---|---|---|---|
| C1 | **FAIL** | `system_invariants` over 7 payloads: **1 FAIL / 4 NM / 7 pass**. FAIL INV-PROTECT-STOP: ib_paper GLD 8757 holds 3,225 sh with only a TP LMT (OCA 453146442) and no STP, re-derived from the raw order rows; open since 11-30, already a carry-in. INV-EXIT-INTERVAL passes (max 40.9 s, n 3,543). Journal⇄venue: 24 pairs equal; 8 accounts unreadable. Prop + order_packages payloads absent (NM). **Trace (demo, refused/close path):** gdx_pullback_1d 8852 entry → TP fill 16:44Z, then the legs were left at the venue and the reconciler closed them. **It died at close.** | 1 FAIL / 4 NM | self-test 72/72; GLD is my own raw-row recompute |
| C2 | **fail (worse)** | 13 of 94 compliant (real money 2/13, prop 4/6, mirror 2/13, paper 5/62); **baseline 73 → 81**, with 4 new real-money routings | 12/85 · 73 | `--strict` rc 1 |
| C3 | pass | 15 passed, 1 skipped | 15 | not re-run (11-25's drop-a-leg control); the guard reads the REPO roster (see Q2) |
| C4 | pass (narrow) | single-owner clean (5 registered, 0 drifted), **but the guard is name-only**: 1 unregistered 7.5 fee plus ≥ 6 TAKER/MAKER/SLIPPAGE literals (pass 2) | clean | guard self-test 10/10 |
| C5 | pass | this report via `check_stated_population.py` (PR body) | fixed | — |
| C6 | fail | due 863 · open 1,153 of 3,303 · **unrouted 140 → 63** · oldest unrouted 21 → 9 d (PI-20261123-NEIELEFR-0003); alarm still breached | 868 / 140 / 21 d | alarm rule |
| C7 | could_not_look | `--capacity`: the latest reading (11-30) predates the 12-02 reset | cnl | — |
| C8 | 2 agree | 11-25 **H2** (0 src/config files 779dc01..main@window_end): re-derived → 0 files. **H3**: it names the prop/ib_live/oanda accounts `could_not_look`, which is honest; today's raw read shows 8 accounts `ok` + null (the reducer is in the route, not in H3) | 1 agree / 1 qualified | raw `git diff`; `/api/diag/exchange_positions` |
| C9 | **fail (worse)** | breaches 4,4,6,5,5,6,**7** (7/7 days present). New: fires_24h 18/24 and collector_age_h 8.4/6 h. runnable_floor 6/25 · undispositioned 36 · blocked_over_age 31 · theme_share 0. research_ops_age_h 120 h is the usage pause | 3–6 | — |
| C10 | pass | 21 registry entries; 1 shadow leg | 21 / 1 | self-test 7/7 |
| C11 | **fail** | **cot_snapshots stale 306 h > 240 h**; news_decisions could_not_look (6th week) | watch | the liveness FAIL itself |
| C12 | fail (better) | unlogged amendments **3** (43 at 11-25); ltr_graded missing **4** (1 at 11-25); desk + role_grade pass | 43 / 1 | self-test 12/12 |
| C13 | partial | (a) floor rosters (repo config): bybit_1 30 · alpaca_paper 18 · ib_paper 11 = 59 legs. **25 left no journal row in 7 d** (7 / 11 / 7). (b) learning chain not_reached (4th week). (c) research-ops: 0 pass records 11-28…12-02 (paused by the operator); the recurring routines were all re-created at 18:07Z by the reset, so `last_run` is blank | 27 / 58 | — |
| C14 | **watch (worse)** | 499 units in 7 d: 93.6 % cite a parent or map (79.4 %); **structured designs 37.6 % → 15.2 %** (falling for 2 audits); orphans legs 2 · ML 1 · LTR 3. Sample of 5 (seed 20261202): 5/5 declare a rule, a lever and a baseline; 0/5 carry an `arms`/`variants` list | 79.4 / 37.6 % | — |
| C15 | pass | roadmap_map ok (36, 0 orphans); document index OK. Pipeline map not regenerated (§ 4) | fixed + filed | — |

## 2. ANALYSIS

**Trend (6 audits, 10-28 → 12-02):**
- Real-money inception: −43.9 → … → −50.3 → **−61.3 %**.
- TP baseline: 77 → 75 → 74 → 73 → **81**. Its first reversal; the growth comes from promotions.
- Research SLO breaches on the last run: 3 → 4 → **7**.
- Structured units: 48 → 37.6 → **15.2 %**.
- Unrouted: 311 → 35 → 140 → **63**. Amendments: 41 → 43 → **3**. Two series improved.
- If nothing changes, every new real-money routing arrives without a predictive TP, and the research queue keeps getting less structured as it grows.

**Q1. Why is real money down 11 points in a week?**
- H0 (noise): 30-day PF 0.52 on n 111 is within what a no-edge book does. H1: a specific leg or route drives it.
- Not tested here; this is the performance review's job (§ 4).
- What the audit can say: the measured share is 99 %, so the loss is real and not an artefact. The one survivor in 5,189 configs means the prior on edge is low for every other rostered leg.

**Q2. Do the roster guards see the roster that trades?**
- H0 (expected): the repo is the roster and the overlay mirrors it. H1: the overlay diverges.
- Test: diff `/api/bot/config` `accounts[*].strategies` against `config/accounts.yaml`.
- Result: **5 accounts differ, all of them live-only additions**: breakout_2 +6 legs, tradeify_1 +5, velotrade_1 +5, nt8_live +1, nt8_sim +6.
- Of the prop legs, ada_pullback_2h, ict_scalp_sol_15m, trend_donchian_xrp_4h and claude_desk_macro have **no `comms/prop_survival` record**. Positive control: 6 other leg records exist.
- **H1 survives (p 0.9 MEASURED for the divergence; p 0.5 that any prop leg skipped the superset gate. I did not find an operator record either way.)**
- Mechanism: by operator rule, config changes go to the VM overlay and not through PRs. Every roster guard (prop-roster-gate, TP doctrine, mirror equality, strategy_status) parses the repo file, so they grade a roster that is not the live one.

**Q3. Did last week's money-path fixes hold?**
- ALPACA flat-close: held. 0 false-flat closes this week; the exit-reason census has none.
- OPTIONS-CLOSE: **did not**. The fix covers the options-expression close and not a TP fill (C1 trace).
- GLD: the IB re-arm path did not restore the missing stop in 52 h.

**Recurrence (2b):**
- SIGN-ON-ESTIMATED's class sweep found its residual in the % column (fixed here).
- OPTIONS-CLOSE's class: 5 `orphan_adopt` rows in 7 d. 4 are option legs (2 SLV on 11-25, before the fix; **2 GDX on 12-02, after it**) and 1 is SH. 0 are real money.
- The re-date class: 15 rows.

**Deep pass 0 — OUTCOME + INDEPENDENCE.**
- *Outcome:*
  1. OPTIONS-CLOSE fix #28937 (promise: legs close with the row): **no measurable effect on the TP path**. n = 1 post-fix TP close, and it failed.
  2. Scoreboard measured headline (promise: provenance never folded): **delivered for $, harmed for %** until this PR.
  3. AMENDMENTS logging: **delivered**, 43 → 3.
- *Independence (reducer hunt):*
  1. `exchange_positions.read_state = ok` over null positions now covers 8 of 16 accounts, including real-money NT8.
  2. `check_producer_liveness` still prints a per-row could_not_look under an overall FAIL/OK line.
  3. The roster guards read the repo while the trader reads the overlay (Q2). This is the largest independence gap found: the producer, the overlay, is untouchable by its verifier.

**Deep pass 1 — CONSISTENCY + LIVENESS.**
- *Consistency:*
  - Q2.
  - CLAUDE.md names `docs/claude/work/PIPELINE.jsonl` as the intake, and **that file does not exist**. The store is the work API, exported to `docs/claude/work/pipeline/` (9,343 files). A doc-currency defect in the top instruction file; filed with the row on the re-date loop for the manager (canonical-doc edits are the manager's).
  - The GATE-AUDIT state vs its note.
- *Liveness:*
  - The COT producer is dead (306 h).
  - Research-ops paused by decision.
  - `PROTECTION_REASSERT` is armed on ib_paper per env-vars.md (exercised 09-08). Yet GLD went 52 h without a stop, so the reassert path is either not reached for a missing leg or refused at the venue. That is an inference; the venue-reject row is IB-STOP-CHILD-REJECTED-EXCESS-EQUITY, which the operator answered "Leave it".
  - **Not reached:** the EXCHANGE_MAP / `_CANONICAL_UNITS` / workflow zombie sweep (§ 4).

**Deep pass 2 — MODULARITY (reduced depth: subagent, 3 claims spot-verified).**
- Last two ≥ 4-file code merges: #30685 (the macro re-issue id grammar is defined in 3 places: desk_intake:581, trade_approvals:453, ops_actions:344) and #30698 (a new feature; 2 registries per command).
- Definitions per concept:
  - **R denominator 7** (no owner; feeds promotion statistics).
  - **Tick size 6** (owner `profile_loader.tick_size_for`, no guard).
  - **Round-trip fee 7** (guard name-only).
  - **OPTION_MULTIPLIER 4**.
  - Provenance `exclude_*` fallbacks 3 files (2 drift from canonical).
  - DB path: 7 research `--db` defaults plus 2 absolute VM paths outside `src.utils.paths` (the guard covers only scripts/ops + shell).
  - Size-up policy: 3 of 7 callers do not opt in.

**Deep pass 3 — DESIGN CRITICISM (reduced depth: subagent).**
- **Subjects:** the protective-order lifecycle (the most incidents: GLD, OPTIONS-CLOSE, ALPACA-BLIND) and the work/register machinery (the most recurrence: three rounds of the stall class).
- **Protection:**
  - Three per-venue naked sweeps in one 19.8k-line `order_monitor.py`, with coverage graded in ≥ 5 modules and again, independently, in `system_invariants`.
  - IB over-cover and target-naked are "detect-only".
  - Nothing persists sweep outcomes, so **time-naked is not measured at all**.
  - What we would build today: one desired-protection record per position, one reconcile loop and a 4-verb venue adapter, repairing **stop first**.
- **Register:** stable code and bad policy. A queue without a consumer: free-text `owner`/`lane`, and "re-date" as the only overdue action.

**Surprises:**
1. ib_paper's GLD position is 3,225 sh (≈ $1M paper notional) from one desk package.
2. Unrealized P&L read `timed_out` on 16 of 32 rows in `/api/bot/positions?include_paper=true` at 18:17Z: Bybit 12 of 20, Alpaca 4 of 8, IB 0 of 4. Filed under READSTATE-OK-ON-NULL's class in § 4; not root-caused.

## 3. Decisions (ranked by money at risk; every id resolves via `work.py get`)

| # | id | class · tier | p | detector | ending · due_by |
|---|---|---|---|---|---|
| 1 | AUD-20261202-OVERLAY-ROSTERS-UNGUARDED | real money + prop · T1 (operator question on 4 prop legs) | 0.9 M | report-only live-vs-repo roster diff running prop-superset + TP on the live roster | row · 12-04 |
| 2 | AUD-20261202-TP-DEBT-GROWS-ON-PROMOTION | real money · T1 | 0.95 M | `check_tp_doctrine --strict` baseline count | row (an exit-refinement unit per new real-money routing) · 12-09 |
| 3 | AUD-20261125-OPTIONS-CLOSE-LEAVES-LEGS | demo floor (production leg overlay) · T2 | 0.8 M | 0 `orphan_adopt` option rows in 7 d | **reopened** → queued |
| 4 | AUD-20261202-STOP-FIRST-REPAIR | demo floor (GLD 8757) · **T2, ask_operator** | 0.7 I | INV-PROTECT-STOP | row · 12-09 |
| 5 | AUD-20261125-READSTATE-OK-ON-NULL | real money (nt8_live) + prop · T1 | 0.9 M | no account `ok` with positions null | row re-measured (8/16) · open |
| 6 | AUD-20261202-SCOREBOARD-PCT-FOLDED | all books · T1 | 0.95 M | `test_pct_measured_uses_only_measured_pnl_over_the_same_equity` | **fixed in this PR** (merged ≠ deployed: web-api restart); SPA follow-up on the row · 12-03 |
| 7 | AUD-20261202-R-DENOMINATOR-ONE | promotion statistics · T1 | 0.9 M | single-owner guard on the R formula | row · 12-16 |
| 8 | AUD-20261202-AUD-ROW-REDATE-LOOP | follow-through · T1 | 0.8 I | re-date counter in review_followthrough (report-only) | row; **decision at 12-03 planning** · 12-03 |
| 9 | AUD-20261202-COT-PRODUCER-STALE | research data · T1 | 0.9 M | check_producer_liveness | row · 12-04 |
| 10 | AUD-20261202-COST-GUARD-NAME-ONLY | cost stack · T1 | 0.9 M | widened single-owner regex | row · 12-16 |
| 11 | AUD-20261202-TIME-NAKED-METRIC | observability · T1 | 0.7 I | per-venue sweep log | row · 12-16 |
| — | TICK-SIZE-OWNERS · PREDICATE-FALLBACK-DRIFT · SIZE-UP-AT-CALLERS · INV-ALPACA-PROTECT-BLIND · HANDOFF · GATE-AUDIT | — | — | own | re-measured; notes added on each row |

Each new row's note carries its `check` {command, rule, resolves_when}. **Premortem #4:** a stop-only order for the gap could duplicate a stop the venue has just rejected for margin. Log the reject and alert once, never retry every sweep.

**Queued audit rows (judged by fields, not title) → recommendation for planning:**

| row | state · fields | recommendation |
|---|---|---|
| GATE-AUDIT | queued · note says closed (202 decisions, 0 open) · prs [25300] | **close** (state lie); implementation lives on GATE-DECISIONS-20261115-IMPLEMENT |
| SECURITY-HARDENING-AUDIT | queued · `next_action dispatch_lane` · 5 PRs earlier · due 11-30 (overdue) | **run** as its own Fable/Opus lane: VM exposure and the public repo are not covered by this audit |
| SYSTEM-CONFORMANCE-AUDIT | landed_unproven · #21197 merged · due 12-09 · lane none | **fold into this audit**: pass 1 covered it. Close with this report as the observation, or name the one unproven subsystem |
| SYSTEM-AUDIT-INTEGRATION · SYSTEM-AUDIT-REPO-FLOWS | done (11-05, 11-12) | none: already closed |
| RISK-OBJECTIVE-AUDIT | queued · tier 3 · prs [25290] · re-dated 11-19 → 11-30 with "no substantive progress" | **run** (one lane, Tier-3 proposals only): it feeds EXECUTION-RISK-SIZING-AUDIT; or fold into that in-flight lane |
| TRAIL-RATCHET-AUDIT | done 11-15 | none |
| LTR-FUNCTION-CORRECTNESS-AUDIT | in_flight · lane `ML-PRIMARY` (a label, not a session) · due 12-03 · note "no evidence of an owner" | **set the true state**: queued, or a named session. Checks 2–3 wait on LTR-GRADER-COVERAGE |
| ML-DEEP-AUDIT-FABLE | done 11-12 (#25236) | none; a re-run belongs to /ml-review |
| EXECUTION-RISK-SIZING-AUDIT · NONCODE-PR-AUDIT | in_flight · due 12-04 / 12-03 | keep: carry-ins for planning |
| AUD-20261111-AUDIT-ROWS-NOT-LANED | done 11-12 · class recurred twice | superseded by #8 (REDATE-LOOP) |

## 4. Not done

- **Not reached** (each covered by a row or here):
  - C13(b), the learning chain (4th week; /ml-review's).
  - C7, capacity (needs a usage reading).
  - Pass-1 zombie sweep of EXCHANGE_MAP / units / workflows / `*_ENABLED`.
  - Re-runs of 9 stalled calls.
  - Prop invariants (payload absent).
  - A real-money trace (this week's was demo).
  - review_followthrough.
  - Pipeline-map regeneration (C15).
  - Q1 attribution (performance review).
  - Passes 2–3 at reduced depth (subagents; 3 claims verified by me).
- **Checks done:**
  - Behavioural, 12: C1 recompute, the GLD raw-row re-derivation, the trace, live-vs-repo roster diff, the prop-survival positive control, deploy ancestry of #28937, the C8 re-derivation ×2, C13(a) per-leg count, the C14 sample, the scoreboard % fix + test, the C12 unshallowed run.
  - Reading, 9.
- **This was not a whole-system audit.**

**For the operator:**
- **#1:** were ada_pullback_2h, ict_scalp_sol_15m, trend_donchian_xrp_4h and claude_desk_macro put on the prop books (VM overlay) with a decision covering the prop survival gate? No `comms/prop_survival` record exists for them.
- **#4 (Tier 2):** approve stop-first repair for TP-only IB books?
- Record a usage reading (C7).
