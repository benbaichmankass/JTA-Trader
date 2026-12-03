# Manager handoff — Manager Session 2026-12-03c → next

Written 2026-12-03 ~21:25Z by session_01AFoLuHy8yWN6wCuHqYwLb4 (context ~738k, past rotation). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves triggers.

## Capacity — PACE DOWN (operator 21:18Z)
Operator reading 12-03 21:18Z: **35% weekly** (was 29% at 16:17Z: ~29 pp/day vs 9.0 net sustainable); app: "At this pace you'll run out Saturday night". Reset Wed 12-09 18:00Z. Recorded locally via spend_meter (not pushed: push the USAGE-READINGS row). Operator ~21:20Z: "we need to pace it down a little bit. Don't stop the desk work, not the development or the ongoing ops lane. Both of those are high priority right now ... keep it to the 4 that we discussed earlier today ... if we need to choose the lane to throttle down, then we'll get to that decision." 12-03c PROPOSED (awaiting operator answer): ML-PRIMARY to quiet mode (wake on results only, no new builds to reset); W49 one item at a time; next step if still fast = pause W49. Biggest burner was the manager itself at ~738k context: keep the new manager lean, batch lane reports.

## Live lanes (the 4 + am:OPS)
| Lane | Session | State / owes |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | Standing (keep full). Real money: alpaca_live SLV 1sh (SL 39.2/TP 45.6), XLU 3sh (43.8/45.9); alpaca_portfolio SLV 777, XLU 3186, GLD 9 (333.5/359.0) from DMB-20261203T1927Z (arm-A push, operator 19:25Z "if any of those trades do look like ones that we should make now, then let's push them"). SLV+GLD managed as ONE gold position. BTC macro limit 50,500 (DMB-20261203T1258Z/T1) leg-held to ~12-05 14:00Z; an ml_entry BTC long is also open on bybit_2 (both allowed per-leg; operator asked whether to cancel the limit, no answer; 12-03c recommended leave). Wakes: 21:47Z throttle, 12-04 12:45Z macro brief. |
| DESK-SCAN-ZERO-PROPOSALS-DIAG | session_01AFoLuMRT6g7jzETxJqmpgK | Opus, desk development (keep). d35c-01 GRADED INDETERMINATE but all cells negative (drift row −0.14/−0.27R; desk right to pass). d35c-02 running (run 47197554666). #31337 d35c-03 walk-forward (head 389eb3fa83, CI) — merge on green, then it dispatches. Brief clarification merged #31354 (skill_sha cf0abfa1). Comparison records@9fc5b28fc7: recommend MERGE (scan pipeline + macro-style evidence, ~4 wakes/day + events). After all three verdicts: bring the operator the recommended setup. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | U1/U2 INDETERMINATE; 9f3b-01 (ml_entry population widening, operator q1) + 3c7d-01 (overlay superiority, q3) queued/running. Candidate for quiet mode. |
| BACKLOG-DRAIN-W49 | session_01AFoLuKbxpPEgzXkCH1mDrP | #31305 desk decisions feed+digest+backfill (merged main in, head 86782c405d, CI) — merge on green; then DESK-OPS runs scripts/ops/desk_decisions_backfill.py (--dry-run first) and W49 observes the first digest. Queue after: DB-INV2 pnl-null trades 8901/8902, VM-STALE-RUNTIME-ACCOUNTS-YAML, DESK-PACKET-ML-SCHEMA, DESK-WAKE-VM-ROUTINE-FIRE, LTR-CONFLICT-PER-ACCOUNT, LTR-WAKE-EVIDENCE-CONFLICT-REVIEWID, MACRO-APPROVE-RELEASE-MEMORY observe. Candidate for one-item-at-a-time. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle; runs this rotation |

## Merged tonight
#31232, #31263, #31277, #31290, #31292, #31311, #31320, #31321, #31324, #31328, #31338, #31343, #31344; lane self-lands #31293, #31307, #31329, #31333, #31354. Deployed+observed: #31320/#31343 (overlay window closed; VM-OVERLAY-RESET-WINDOW done), #31324 (near_signals read since 20:01Z packet), #31232. Trader on c32f907 at 21:13Z (so #31321/#31328 live); #31338/#31344 deploy at next restart.

## Operator decisions tonight (verbatim on rows)
- Decision doc 198ffkdk5RjXfGyWUFnxGr answered (q1 widen test, q2 clustered SE done #31290, q3 overlay dropped, q4 records already done #30993); console doc closed.
- tlt_pullback_1h DEMOTED to alpaca_paper 17:44Z (records@b94b3be857).
- Desk: skip all-negative wakes (#31321 live); console page + daily digest (#31305 + dashboard #284); longer timeframes (DESK-MULTI-TIMEFRAME-ROWS, d35c-03); macro-vs-scan test (DESK-MACRO-VS-SCAN-TEST); 3 macro trades pushed live.
- UI → Jules (Google). Operator installed it on benbaichmankass/ict-trader-dashboard only. Workflow: manager writes issues labelled `jules`, Jules opens PRs, manager reviews/merges. Pilot issue #284 (Desk decisions page) labelled 21:03Z; CHECK whether the label started Jules (else operator starts it in the Jules app; plan approval may need a click/auto-approve). Row UI-JULES-PILOT. Dashboard main has NO branch protection (offered; no answer yet).

## Open questions for the operator
1. Throttle choice (ML quiet mode + W49 one-at-a-time?) — pending.
2. Scan-desk plan: merge + prove with d35c-03 (recommended yes).
3. Cancel the BTC 50,500 macro limit while the ml_entry BTC long is open? (recommended leave).
4. Dashboard branch protection?

## Triggers bound to 12-03c (move to successor, then disable)
Recurring: trig_01FeNntfuwCnHazZYGRYoUgq (check-in; carries tonight's corrected DESK WAKES rules: no cap, WAKE PROMPT verbatim, no appended notes — keep), trig_01XpZyVJ4H1EeRibuzCypzcv (review 05:52Z), trig_01BNMZsj7gpFMztG6QkUc7op (research-ops 14:47Z), trig_01A7tu4ixRB6xPC5ZDwBmEgd (macro 13:07Z), trig_01WXwTp6VtVsScAX3T118QtV (reset Wed 18:05Z), trig_017fpUF9jHBB2PMENKJ7Ywb3 (Thu 06:17Z). One-shots: trig_015ncHK1LAFjtWETXCMYZsvu (FRACTIONAL 12-04 14:45Z), trig_01TdLJUCf15VM2Xj9iGvZfG2 (batch-merge 21:29Z), trig_01RqMNhWvkzecXc6gXf1wpcR (Jules #284 21:34Z).
Undeletable (classifier refused): trig_01P4BAetk6CGkiwfV4zo6LbF, trig_01HoUgAGg1TNuBvoHwkZjbJV, trig_01LqEtbYbaCG7PB9nqGgr5yV (all disabled).

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; inbox branch desktop-broker/inbox; last task T096 (names 12-03c; acked: NT8 live connected, Sim101+1753042 flat). Post T097 naming the successor.

## Lessons this session
- claude-code-remote tools failed ~18:00-18:25Z after a worker restart; fallback = comment on a PR a live lane watches.
- work.py note --summary overwrites the row summary; don't pass --summary.
- 20:03Z "whole overlay gone" was wrong; cause was trainer-sync's checkout window (fixed #31320).
