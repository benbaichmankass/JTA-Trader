# Manager handoff — Manager Session 2026-12-02c → Manager Session 2026-12-03a

Written 2026-12-03 ~09:45Z by session_01AFoLuMkbmWq1xxUSCDkuZy. The rotation was approved by the operator on 12-03 ~09:35Z (popup answer "Consolidate (Recommended)"): this context was ~600k and every wake re-reads it.

## Capacity / pace (read first)
- Operator reading 12-03 09:28Z: **22% weekly**. It resets Wed 12-09 18:00Z (20:00 local).
- 17% at 05:23Z → 22% at 09:28Z works out to about 30 pp/day. The sustainable rate is about 12 pp/day.
- Operator, verbatim: "we're still burning a little too fast ... I don't want to stop anything ... when one lane finishes, maybe close it down and then combine the rest of its work queue with a different lane ... The most important lanes that we cannot turn off are, first of all, the trading desk, and second of all, the ML research ... If we need to, we can fill up the research queue and then throttle down the ML lane, but that's later in the week. That's not happening today."
- **Steady state: DESK-OPS + ML-PRIMARY + ONE general lane + am:OPS idle. Spawn no new lanes.**

## Live lanes (KEEP, with reason)
| Lane | Session | Row | Owes |
|---|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | DESK-OPS-W49 | Scan desk, macro desk, LTR, desk wakes. Never cut. 12:50Z: macro brief prep. 14:40Z: Alpaca open check. Watch the FIRST macro auto-release (MD-MACRO-BRIEF-ENTRY, #31129, deployed 08:26:40Z) and ping the operator with the SL/TP read back. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | ML-PRIMARY | W2 follow-up design: 2-3 pre-registered units in one PR, no floor-fillers. Never cut today. |
| BACKLOG-DRAIN-W49 (now "BACKLOG + build queue, consolidated 12-03") | session_01AFoLuKbxpPEgzXkCH1mDrP | BACKLOG-DRAIN-W49 | Chunk 7 apply, chunk 8 done narrowly with no sub-agents. Then builds one at a time, AFTER STRAT-COOLDOWN16 lands: DESK-PACKET-OPEN-POSITIONS-NULL (retry + warn + alert, NO gate — operator), then PROP-DAILY-HEADROOM-SIZING, POSITIONS-UPNL-MARK-MISMATCH-BYBIT2, VM-OVERLAY-RESET-WINDOW. Cumulative chunks 1-6: 210 rows, 83 done, 7 dropped, 120 kept. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | — | Idle after #31152 merges (it restarts ict-web-api; fine now). No new infra this week. Boot-phase readout (RESTART-GAP-EXIT-FIRST) only from a natural restart. |
| STRAT-COOLDOWN16-LIVE-IMPL | session_01AFoLuKjPYEPZtFCBkwMtJc | STRAT-COOLDOWN16-LIVE-IMPL | PR #31163, held, tier 3, order path (ada = bybit_2 real money). Evidence: RQ-20261124-bd30-04 / RQ-20261128-bd30-06 plus operator D4 "Apply after cost check". **You merge it when green**, batched with any other runtime merge (git-sync restarts the trader on deploy). Then apply `cooldown_bars: 16` on xrp_pullback_2h + ada_pullback_2h via VM ops exec (taking .git/jta-sync.lock), not a PR. Then close the lane. |
| NT8 lane | session_01AFoLuK2cbtt7fpXsxFQGZz | NT8-GOLIVE-EVIDENCE | Committing the E2E run output to 'records'. Archive it after it acks. |

Archived by 12-02c today: the MACRO-DESK-AUTO-RELEASE lane, BYBIT2-MARGIN-PREFLIGHT lane, and 9 desk-wake sessions. Every cited decision commit was verified on desk/decisions.

## Done / observed today (12-03)
- **NT8 fully live end to end** (operator ask: "let me know when the tests pass, and we can say that we're fully live on NinjaTrader end-to-end"). Job OPS-20261203T092642Z-exec-f1e995, SIM_EXIT 0 and LIVE_EXIT 0. Live MES: 7389.75 → 7392.75, bracket CHANGE confirmed, time flatten, flat 09:35:10Z. Recorded on NT8-E2E-LIVE-ROUNDTRIP (done) and NT8-GOLIVE-EVIDENCE. The operator has been told.
- Ops-flags PR #17895 hit the 2,500-comment cap. Successor **#31148** ("ops-flags (do not merge)") is live; posts landed 09:00Z. #31149 repointed research_watchdog.yaml. #31153 rollover guard merged and observed (rollover job green 09:29Z). **The new manager must subscribe_pr_activity to #31148.**
- Merged and deployed earlier: #31068, #30987, #31099, #31136 (NT8 held-close release), #31129 (macro auto-release + mandate), #31121 (boot-phase timing). claude_desk was re-added to alpaca_live/alpaca_portfolio at 06:06Z.

## Decisions / items for the operator (popups, never a chat wall)
1. **ML-REAL-MONEY-OVERLAY** (Tier 3). The overlay has never cut a live order: 88 would-be 0.5× multipliers, all annotate-only, and no overlay_policy is set on any trend_donchian leg. Ask: arm reduce mode, or leave it advisory? Bring the evidence record.
2. NT8 "Disable order confirmation" is ticked globally. The popup was interrupted and no answer was recorded; treat it as staying ticked unless told otherwise.

## Open rows the new manager owns
- RESEARCH-OPS-DISPATCH-GAP (rank 3, due 12-04): no RESEARCH-OPS row since 11-24; research_ops_age 136h. Close it when today's 14:47Z pass lands a PR and the health file shows age < 24h.
- Research health (ML-PRIMARY's read, 07:15Z): runnable_floor 5 vs 25, blocked_over_age 33, undispositioned 37, regime/new_strategy_prop themes starved. The supply path is PROGRAMME-REVIEW plus research-ops, not ML-PRIMARY.

## Triggers to move to the new manager (create first, then disable the old one)
Recurring: trig_011q5FT3JTCHt5mQwSwu4vD2 (reset Wed 18:05Z), trig_018W1LHizYcvmXfqqC9y3qBa (Thu 06:17Z follow-up), trig_01CPPxrGYaDsQuVfihUMpeQr (research-ops 14:47Z), trig_01MNAMQPpQFWTpkSrmrYXsV4 (macro 13:07Z; prompt updated for auto-release), trig_01KbWNudvYu4rrC11WsLQS5w (review 05:52Z), trig_01SYTtVgMpCD7M3BH2xXtjR3 (check-in every 3h; prompt carries the consolidated pace).
One-shots bound to 12-02c: trig_01N4am5AJnbZ9jb7oX2VHVuY (14:45Z FRACTIONAL-ETF first alpaca fractional row check) and trig_014YdZjBM2VY4LhaUKTa7VpS (15:45Z verify research-ops recorded). Stale and harmless: trig_01BZ4XSMxWa1PDNkL54TxDAp (NT8 check, already resolved).

## Standing constraints (verbatim carry)
- Never call confirm_repository_trust. Nothing spends Anthropic API credits. No new gates without the operator's permission.
- Config changes go through VM ops exec, never a PR. PRs are for code only; reviews/reports go to branch 'records'.
- Bugs get retry + warning + alert + a workaround lane, never a gate (operator 12-03). No approval tap in any runtime path (operator 12-03).
- Desk decisions are fully automated, ping only (operator 12-03). The macro desk takes one position per symbol; never re-arm the rejected 1,700 ETH limit.
- Never put the operator's email in the repo.

## First actions for 12-03a
1. subscribe_pr_activity #31148.
2. Check for PR #31163 green → merge it batched, then the cooldown config exec.
3. Watch the 13:07Z macro brief: first auto-release.
4. 14:47Z research-ops dispatch, then the 15:45Z verify.
5. Bring the ML-REAL-MONEY-OVERLAY popup to the operator.

## V1-V5
Per manager SKILL § "Manager handover (rotation)": the new manager reads this doc in full, re-lists the triggers bound to it, confirms each lane above is alive, confirms the #31148 subscription, and sends one line to the operator.
