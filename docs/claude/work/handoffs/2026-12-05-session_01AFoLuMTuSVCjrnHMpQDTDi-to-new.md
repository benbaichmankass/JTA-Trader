# Manager handoff: Manager Session 2026-12-05a -> next

Written 2026-12-05 ~14:45Z by session_01AFoLuMTuSVCjrnHMpQDTDi (context ~725k, past the 650k rotation point). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and rewires the triggers.

## Capacity / pace (operator, verbatim)
- Usage 63% at 14:40Z 12-05 (60% at 10:16Z, 57% at 00:29Z). The app warns of run-out Monday morning; reset Wed 12-09 18:00Z.
- Popup ~14:42Z: "Keep building at this pace". Then ~14:44Z: "once we finish those builds, we're going to go back down. We need to keep the pace. We can't run up for Wednesday, but once we finish these builds, we'll go back to the slow pace so that we can keep just the desk and ML running slowly until the reset."
- => Finish the APPROVED builds listed below, then return to "Desk + slow ML only" until the reset. Start nothing new beyond them.

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya | All desk, LTR, ml-entry-review and macro wakes are forwarded to it. Compacted ~12:15Z (~265k). |
| ML-PRIMARY (Sonnet) | session_01AFoLuHrhXm2523jDM9k4Pm | Build queue below. Its exec POSTs are refused, so the manager runs exec jobs (exec-readonly CAN read journals by unit name). |
| UI-LAST-LTR-REVIEW (Sonnet) | session_01AFoLuLz4dR3derVFdmHkQx | DONE (both features observed); closing itself. Archive it if still open. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle, ~760k |
| am:DESKTOP broker | session_01AFoLuMN1yNmBJpYxyBL5D5 | inbox at T107 done; next T108 (post one naming the successor) |

## Open real-money positions (14:40Z)
- bybit_2 ETH short pkg-e2784b: runner 0.03 (half banked at ~+2R, 13:11Z); SL at breakeven 1413.84, TP ~1200. r_milestone review 14:36Z: HOLD.
- bybit_2 XRP short pkg-3d4d: HOLD, SL 0.7935 / TP 0.6621. Revisit near +1R.
- alpaca_live XLU 3 sh: SL 43.8 / TP 45.9, held over the weekend.
- velotrade_1 is flat: balance 4,695.11, $45 above the $4,650 floor, safety_margin_usd 15 (operator 02:40Z).

## Operator decisions today (recorded on rows)
- velotrade margin $15 (applied, observed shrinking a ticket 12:08Z).
- breakout_2 off and retired (#31815 merged, observed).
- tradeify_1 dead: VM timers disabled (OPS-20261205T125449Z-exec-9f6ddb); repo retirement PR #31852 in CI (TRADEIFY1-RETIRE).
- NT8 Ensure 25 s debounce (T106, observed working). Ethernet/Wi-Fi deferred to Tue evening.
- TP re-target pings: keep every move.
- Fixes approved: velotrade both fixes; paper all-fail -> ledger; profit-trigger cooldown exempt; F2 option grid + H decision dataset; config sync (G). Decisions go as POPUPS (operator asked for that).

## Merged today (manager)
#31815, #31839, #31840, #31845 (+ the 13:55Z web-api restart for a stale import), #31857 (first r_milestone wake observed 14:34Z), #31860, #31863, #31865 (XLU mark price, observed). Dashboard #302 and #303 merged by the lane.

## PRs in flight (ML-PRIMARY; land via ccr/ready_for_review + label manager-merged + squash with sha)
- #31852 tradeify_1 retired: Tier 3, operator quote in it.
- #31864 LTF chart: conflict resolved, CI re-running.
- #31868 partial-close options: Tier 1.
- Next builds, in order: (G) config sync PR1 job + PR2 hook; (E) LTR-BANK-R-POLICY research unit; LTR-DATA-AT-OPEN-EXTEND (TP-extension replay fix, target Mon 12-07); F2 option grid (i)-(iii); H ltr_decision_v1 log.
- After those: SLOW PACE (see above).

## Rows filed or updated today (owner manager unless noted)
BREAKOUT2-BREACH-CONFIRM (done), TRADEIFY1-RETIRE, PROP-VELOTRADE-TP-MISMATCH (landed_unproven: needs a velotrade ticket to observe a TP amend), LTR-PROFIT-TRIGGER-COOLDOWN, LTR-BANK-R-POLICY, LTR-DATA-AT-OPEN (+ -EXTEND), LTR-DECISION-DATASET, CONFIG-SOURCE-OF-TRUTH (in_flight), SECURITY-WATCH-SNAP-MOUNT-NOISE, DESK-MACRO-CLAIMS-UNITS, DIAG-EXCHANGE-POSITIONS-SLOW (reopened), GIT-SYNC-RESTART-BEFORE-CHECKOUT, LTR-GRADE-ALARM-HOLD-ONLY-CLOSES, NETTED-SLICES notes (bybit_1 qty-mismatch pattern), NT8-UNATTENDED-EXECUTION notes.

## Not done
- archive_session of 12-04d (session_01AFoLuJuNnSSHLTgLY2Atj2) was refused by the classifier; the operator was told.
- Daily-review steps 4c/4d (orphans, idle compute) were skipped at the 05:52Z review (weekend pace).

## Lessons
- After any merge touching src/web, check /api/diag/version: git_sha == git_sha_on_disk. A restart before checkout serves stale code silently.
- LTR packets were could_not_price for young trades (fixed in #31863); check that young-trade packets now price.
- Duplicate LTR wakes for already-closed packages: do not forward.
