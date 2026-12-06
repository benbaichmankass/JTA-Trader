# Manager handoff: Manager Session 2026-12-05c -> next

Written 2026-12-06 ~06:05Z by session_01AFoLuKTBDpFwWHA6Z7bBhi (context ~632k, at the 650k rotation point). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and rewires the triggers bound to 12-05c.

## Capacity / pace
- Last operator Settings > Usage reading: weekly 66% at ~19:55Z 12-05 (run-out warning for Monday). Reset Wed 12-09 18:00Z. A fresh reading is due after ~07:55Z (12 h rule): ask the operator.
- PACE (operator 12-05 14:44Z): desk + slow ML only until the reset; start nothing new.

## Triggers bound to 12-05c (recreate on the successor, then disable these)
check-in trig_015geCwuuNVpQ7r73v127SJg (17 */3 * * *) · macro trig_01UBXYj3iMNfvdAUdC5arawo (7 13 * * *) · FRACTIONAL one-shot trig_019t41nWm5BFLUHYPDtQpQky (12-07 14:45Z) · daily review trig_01EtWJv2cV15bzTXRJjPHHjQ (52 5 * * *) · research-ops trig_01SNrZ7AnqZnGYEc9PdJkCR7 (47 14 * * *) · RESET trig_01QzjkKjtVuCNybXWzooCCRy (5 18 * * 3; prompt carries "restart config-sync timer after the reset") · Thursday trig_01QxQouN987koya9eYzrwPCY (17 6 * * 4).

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya | All desk/LTR/ml-entry-shadow wakes from ops-flags #31148 are forwarded to it by send_message. Next self-wake 06:15Z (trig_01PhCGCyHY7BQHBrU98Q33yn). |
| ML-PRIMARY (Sonnet) | session_01AFoLuHrhXm2523jDM9k4Pm | Given at 06:00Z: author iteration units for 4 orphans (2 strategy legs, ltr-tighten-sl, ltr-partial-close), triage 17 overdue, grade the 37 session-debt units. Mon 12-07 15:30Z Alpaca sizing. Its exec POSTs are refused: the manager runs ops execs for it. |
| am:DESKTOP broker | session_01AFoLuMN1yNmBJpYxyBL5D5 | T109 acked (reports to 12-05c). Next inbox id T110: post one naming the successor. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle; creates the successor |

## Real-money / prop book (~05:00Z)
- bybit_2: ADA long pkg-26f58 (634, SL breakeven 0.116); BTC long pkg-b02c (SL breakeven 42255). Everything else closed tonight (below).
- velotrade_1: XRP 20 pkg-7c2b (SL breakeven 0.7096), BTC 0.017 (SL 42255). Equity cushion ~$103 above the $4,650 floor.
- alpaca_live XLU 3 sh: SL 43.8 / TP 45.9 (weekend).
- Closed since 20:00Z 12-05 (DESK-OPS under MD-TRADE-DESK unless noted): XRP donchian short 3d4d (-0.04R), ETH ml_entry long 85d50 (~flat, incl. velotrade 0.46), SOL ml_entry long feeea hit TP 58.89 on all 3 accounts (bybit_2 +$3.32), ETH donchian runner e2784b (+0.34R on the half; first half +2R earlier), XRP ml_entry long aac06 on stall (+0.24R). velotrade ADA ticket prop-manual-fa901c49374f lapsed by manager decision (no ADAUSD spec; buffer).

## Done / decided this session
- #31860 (duplicate close pings): observed on the 02:01Z SOL TP exit (1 ping, 0 duplicates); note on TELEGRAM-NOISE-CUT (landed_unproven, wider scope); policy-rule path unexercised.
- Operator ordered backfill of NULL pnl on bybit_2 trade 10380: ops exec OPS-20261206T051540Z-exec-cae1e1 wrote exit 1385.65 (venue fill) + pnl; the live sweep then re-priced it to +0.7421 bybit_closed_pnl (measured). Root cause (ML-PRIMARY hypothesis): a bot-initiated market close's order id is not a row leg, so closed-pnl matching falls to heuristics; plus a 6 h local-pnl defer. Filed on PARTIAL-CLOSE-PNL-NOT-JOURNALED (fix after reset: persist close order id on the row).

## Filed tonight (all after the reset, no builds now)
PROP-VELOTRADE-EXIT-PRICE-READ (velotrade terminal-side exit price unread; the executor re-alerts "close exit still unread" + RED FLAG to Telegram every ~30 min; operator was offered a pull-forward, no answer yet) · PROP-VELOTRADE-ADAUSD-SPEC · ML-ENTRY-SHADOW-REPOST-OVERWRITES-PACKETS (re-post of batch 19:00Z#1 rebuilt packets with new shas; 5 shadow verdicts fall out of grading) · Tier-3 question for the post-reset review: apply the 9.9% TP venue cap at velotrade or not (velotrade accepted a 10.87% entry TP).

## Daily review 06:00Z (WR-20261206-0530Z)
present, no errored sections. Alarms breached: ltr_grade (7/72 ungraded >24h), inflight (6 stale in_flight rows), report size 70 KB, desk_wake_post could_not_build (builder 420 s timeout, CPU saturation), live_review_due_stale (live-review/rows mirror stuck: 10 rows not on main). due 989 / unrouted 29 / ask_operator 6. No new ideas in the inbox. last_review recorded to the work store. Reset timer verified bound to 12-05c.

## Known noise / watch
- ict-git-sync failed twice (20:02Z, 04:51Z 12-06); the first self-healed. Check that the 04:51Z one did too (journalctl -u ict-git-sync); if still failing, merges are not reaching the VM.
- ib_paper MGC "MONITOR BLIND": weekend futures, paper; re-check Sunday night.
- ~20 automation data-commit PRs stuck dirty: row AUTOMATION-DATACOMMIT-CONFLICT (due 12-09).

## Lessons
- Verify a lane's "harmless duplicate" before calling it so: the ml-entry re-post cost 5 graded verdicts.
- When reading a "positions" feed right after a close, re-read once before reporting a discrepancy.
