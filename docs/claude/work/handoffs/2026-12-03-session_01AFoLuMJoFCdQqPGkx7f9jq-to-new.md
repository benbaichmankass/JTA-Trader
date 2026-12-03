# Manager handoff — Manager Session 2026-12-03b → 2026-12-03c

Written 2026-12-03 ~17:12Z by session_01AFoLuMJoFCdQqPGkx7f9jq (context ~615k, past the rotation mark). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates 12-03c and runs V1-V5.

## Capacity / pace
- Operator reading 12-03 16:17Z: **29% weekly**, reset Wed 12-09 18:00Z; app warns run-out Saturday night. On main via #31260. `spend_meter.py --capacity --live-open 11`: 11.7 pp/day gross, 9.7 net. Burn 12:14-16:17Z ~16 pp/day (too fast).
- Steady state: DESK-OPS + ML-PRIMARY + ONE general lane (W49) + idle am:OPS; short single-purpose passes only when they replace a finished one. Operator said "Consolidate".

## Live lanes (KEEP)
| Lane | Session | Owes |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | LTR + desk + macro. Real money: bybit_2 ml_entry ADA long pkg-d8e199b4 (~-0.68R, SL 0.14067) and ETH long pkg-fc125f84 (~0R) on HOLD-to-stop (packets could_not_price at bars_held 0). BTC macro limit 50,500 held VM-side by the leg (probe OPS-20261203T144404Z-exec-959ac7: row present, eligible); ping operator on fill with SL/TP read-back. Desk wake cap (8/day) was reached by 12:00Z; area wakes have no cap. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | ml_entry root cause CLOSED (ML-ENTRY-WIN-W49 done: no recipe lever; live long loss in 1.2% tail; live-5 symbols weak on dev). Now ML-ENTRY-REDESIGN: PR #31276 (U1 ev_lcb RQ-20261203-f2a1-01, U2 cost_sym f2a2-01; self-land) — odds ~0.10 each. Observing #31262 (monitor current read). |
| BACKLOG-DRAIN-W49 (general) | session_01AFoLuKbxpPEgzXkCH1mDrP | Queue: #31232 HELD (limit-wait status) — I asked for a fix: note_limit_wait catches only OSError, on the real-money limit path; must catch Exception + guard the call site + test. Merge only after that. #31263 (us_etf pull-list symbols, Tier 2, held). HARNESS-PULLBACK-GAPFILL (#31261 self-land; then re-run Stage-0 tlt_pullback_1h on alpaca_live FIRST, then ada_pullback_2h; any real-money leg below its bar = demotion candidate to manager). Then M20-HOLDOUT-CLIP-FOLD-NONE, DESK-AREA-BUILD-INTERRUPTED-ALERT, SERVED-MODELS-YAML-STALE, ALPACA/LTR rows. It has NO ops-exec route: relay VM reads via DESK-OPS. |
| RESEARCH-AUTHOR-20261203 | session_01AFoLuKtwGqh3SFm5v67sAd | PR #31277 HELD (unvouchable_paths). I asked: add LTR-TABLE-CALL-GRADE unit; justify 45 iteration re-dates to 12-17 with named dependencies (redate-loop risk); owner of overdue ML-VOL-LABEL-LIVE-VERIFY. Land after that, then archive it. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | Idle. Runs this rotation. |

Archive when done: RESEARCH-OPS-20261203-1447 session_01AFoLuMJ7p7j8WWhg1am4wi (PR #31239 merged; it closes out itself), LIVE-REVIEW paper-cadence session_01AFoLuHv7Qrf2tr7DFAwPbQ (done).

## Merged today by 12-03b (all evidence-backed Tier 2 merges notified to the operator; pr-landing-hold-merge-alarm fires on each — lanes may not write their own recorded_decision)
- #31224 fe9dc35f (desk near-signals parallel reads) · #31225 a5c188f4 (overlay hides warning; positive read: all 7 overlay files hides=[]) · #31229 641b289d (ml_entry monitor pnl_basis; -0.301 not -0.409; deployed in ab80ee3e) · #31255 4d019d4f (desk_build_job accepts "_": THE area-build root cause; OBSERVED: macro_followthrough 16:05Z, us_etf 16:15Z, commodities 16:17:50Z all posted) · #31262 5259d824 (monitor current read; observe pending) · #31239 0c808a03 (research-ops record + grader/SLO fixes) · #31242/#31260 usage readings.

## Operator asks this session (act on them)
- 16:18Z: "what the desk said about the current ml entries on bybit 2" → answered (see DESK-OPS row above; the three closes: BTC +0.78R table, ETH -0.82R table, XRP flat book-conflict).
- ~16:50Z: wants all MLs to decide like the review desk's priced tables (EV per option, net of cost, with uncertainty). Investigation (read-only, committed files): table-backed LTR closes graded **+0.004R vs predicted +0.29R, n=29**, 25/29 replays unvalidated; judgement closes +0.52R n=36. ml_entry already EV-shaped but no SE, uncalibrated. Rows filed: LTR-TABLE-CALL-GRADE (rank 2), ML-AM-STAGE0-ACTION-CORPUS (blocked on it), SERVED-MODELS-YAML-STALE. Redesign U1/U2 cover ml_entry.

## Decision doc (open)
https://claude.ai/artifact/198ffkdk5RjXfGyWUFnxGr — 4 questions (ml_entry longs; monitor SE; ML reduce overlay; same-symbol exemption). Registered on console decisions/decisions-1203b-20261203. Recommended options assumed until answered. Read collection `answers` each check-in; record verbatim on rows; act. (The page file lives at docs/claude/work/decisions-20261203.html in 12-03b's container only; republish from a new session with `url`.)

## Rows filed today by 12-03b
MACRO-LIMIT-WAIT-VISIBILITY, EQUITY-GAP-THROUGH-STOP-FIDELITY (done by W49: record docs/research/equity-gap-through-stop-2026-12-03.md on records), HARNESS-PULLBACK-GAPFILL (W49 filed), ALPACA-PAPER-SLV-STOP-LAG-1203 (done), M20-HOLDOUT-CLIP-FOLD-NONE, RESEARCH-AUTHOR-20261203, LTR-TABLE-CALL-GRADE, ML-AM-STAGE0-ACTION-CORPUS, SERVED-MODELS-YAML-STALE. Notes added: IB-PAPER-INTRADE-EXECUTOR (ib_paper has no LTR apply path → divergent sibling stops), LTR-GRADER-COVERAGE (packet defects; ml_entry unpriceable at bars_held 0), DESK-EXPANSION-BUILD (macro_followthrough open-book rule matches symbol not the brief's package).

## Triggers bound to 12-03b (move all to 12-03c, then disable)
Recurring: trig_011QMB1eQsJ7WbX1Z2tWfDpF (reset Wed 18:05Z), trig_017pe2VkUoCu1Cmsq8nAMJaC (Thu 06:17Z), trig_017C68A5vdvM35iXzX5foQZU (research-ops 14:47Z), trig_01HoUgAGg1TNuBvoHwkZjbJV (macro 13:07Z, has EV>0 rule), trig_01VbW9wpepUDzVPVPLegrFBa (review 05:52Z), trig_01MdgDR4bwFksqePhuPSzCp4 (check-in 17 */3; prompt updated 15:19Z).
One-shot: trig_01HSbGq8t7xtHXW1Bs1zwqw3 (FRACTIONAL-ETF check 12-04 14:45Z). Disabled: trig_017TxR8PZYhdYhoFem68hapY (delete was classifier-refused). 12-03a's 8 old triggers are disabled, not deleted.

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; inbox branch desktop-broker/inbox; last task **T095**, next **T096**. NT8 live connected, 1753042 flat, Sim101 flat (12-03 ~14:20Z). Post T096 naming 12-03c.

## Open for the new manager
1. Merge #31232 only after the exception-handling fix; merge #31263, #31277 (after the asks), watch #31261/#31276 self-land.
2. HARNESS-PULLBACK-GAPFILL Stage-0 re-runs: a real-money leg below its bar is a data-backed demotion candidate (Tier 3) — tell the operator.
3. Decision doc answers.
4. ml_entry real-money longs on bybit_2 hold to stop; nothing to do unless the table appears.
5. /api/diag/version flaky (answered 6 s at 16:22Z with git_sha_on_disk unknown, restart_pending null; ML-PRIMARY saw 10/40 s timeouts). Not yet a row.
6. 12-03b's own error: one message to ML-PRIMARY used "he" for the operator; use they/them.
