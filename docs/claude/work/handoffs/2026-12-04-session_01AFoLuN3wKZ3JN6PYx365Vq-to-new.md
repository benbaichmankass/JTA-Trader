# Manager handoff — Manager Session 2026-12-03d → next

Written 2026-12-04 ~03:20Z by session_01AFoLuN3wKZ3JN6PYx365Vq (context ~650k). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves the triggers.

## Capacity
Last operator reading: 35% weekly at 12-03 21:18Z (pushed to `records`, USAGE-READINGS.jsonl). Reset Wed 12-09 18:00Z. Net ~8.7 pp/day after a 14.1 pp live-review reserve. Operator popup ~21:35Z, verbatim: "Keep it (Recommended)", so ML-PRIMARY stays quiet to the reset, BACKLOG-DRAIN works one item at a time, and the desk lanes run full. Ask for a fresh reading in the morning.

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | Long context; asked to be replaced before the 12-04 13:00Z macro brief. Next wake 05:54Z. Open real money: bybit_2 SOL ml_entry long (SL 67.8 / TP 71.36); alpaca_live SLV 1 / XLU 3 (+ mirror SLV/XLU/GLD); BTC macro limit 50,500 unfilled (leg-held to ~12-05 14:00Z). |
| BACKLOG-DRAIN-W49 | session_01AFoLuKbxpPEgzXkCH1mDrP | Idle after #31419. Holds the backfill + GDX ops jobs until the operator gives a verbatim OK. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | Quiet. Authored RQ-20261204-5e2a-01 (ml_entry entry-quality vs placebo, spec only) in self-landing PR #31421. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle |
Archived tonight: DESK-SCAN-ZERO-PROPOSALS-DIAG, UI-GEMINI-PILOT, DESK-MERGED-SETUP-BUILD, TRADER-STALL-20261204-IB-THREAD, 9 desk wakes.

## Merged tonight (merged; deploy and observation as noted)
#31337, #31305 (desk decisions feed: LIVE; backfill pending the operator), #31358 (paper GDX mleg; correction scripts pending the operator), #31374 (Telegram batch digest: live on the bot since 23:05Z; first multi-move batch not yet observed), #31376, #31377 (apply resets LTR cadence), #31378, #31383, #31387, #31389 (options orphans), #31380, #31399, #31394 (trader IB-stall fix: DEPLOYED 01:29Z and steady; landed_unproven until the next IB stall), #31415, #31401 (ml served scores: deploy at the 03:05Z restart not yet verified). Dashboard: #285/#286/#287 (Gemini workflow).

## Incident (12-04 00:00-00:41Z)
The IB Gateway stopped answering historical-data requests at 00:00:19, so the trader's first tick never finished and the watchdog restart-looped it 4x. Fixed by a Gateway restart (#31396 vm-ib-gateway-recover, 00:39). #31394 hardens the trader. Row IB-GATEWAY-HISTDATA-20261204 holds 3 gaps. Gap 1 = HELD PR #31419 (watchdog hist probe with a proven-encoding latch; green). My merge was refused by the auto-mode classifier at 02:47Z; merge it in daylight with a lane watching the first gateway-watchdog ticks, or ask the operator to approve.

## Open PRs for the manager
- #31419 (above).
- #31425: docs-only cost-claim correction (DESK-MERGED-SETUP-BUILD handoff). Merge when green. A send_later at 03:53Z covers it plus the 3b deploy check.

## Pending operator questions (trig_01VaZbr7QxZB8w7axPDEcEVk fires 11:30Z with the popup)
1. Macro prior is anti-calibrated (d35c-03): stop counting the prior's E[R] in the EV>0 auto-release? Recommend yes.
2. Gemini: free-tier quota blocks every run; billing / drop / pause?
3. Ops-channel quote for the backfill + GDX corrections.
4. Desk cadence to every 6h. NOTE wakes fired at 22:00 and 02:00Z, so check the live scan_wake_every_h first.
Also in the morning message: the approval-card cut proposal (ALERT-ROUTING-TRIAGE, ~21/34 cards), and dashboard branch protection (the operator does it in GitHub Settings).

## Rows filed tonight
TELEGRAM-BATCH-DIGEST, LTR-CLI-APPLY-ROW-WRITEBACK, TRADER-STALL-20261204-IB-THREAD, IB-GATEWAY-HISTDATA-20261204, DIAG-AUDIT-QUERY-500, MACRO-FOLLOWTHROUGH-OPEN-POSITION-ONLY, API-READ-GAPS-IBPAPER-20261204, DIAG-VERSION-TELEGRAM-BOT-SHA, DIGEST-CLASSIFIER-HIDES-BLOCKER-TEXT, DESK-MERGED-SETUP-BUILD (landed_unproven).

## Triggers bound to 12-03d (move, then disable)
Recurring: trig_01U35UBEbtBS815Q2kxMUULx (check-in), trig_01W1EknqQUBQGpCQ69KxSGjc (review 05:52Z), trig_01XsMwV1PYoWuvvYPkBkB6vk (research-ops), trig_014HhmgJeZGQH2dtAqTw5HCv (macro 13:07Z), trig_01A2iY514SB1HBZvSPioBe8P (reset Wed), trig_01VxXKEdB54ac6GC7pUt3ZQ4 (Thursday). One-shots: trig_01TitTV44afD5z7bE2vHuo18 (FRACTIONAL 12-04 14:45Z), trig_01VaZbr7QxZB8w7axPDEcEVk (11:30Z questions + DESK-OPS rotation), trig_01MYc9ZMthFrD5Qqda4LtmQW (03:53Z #31425 + 3b check). Old undeletable: trig_01FeNntfuwCnHazZYGRYoUgq (disabled; delete refused).

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; last task T097 (acked: NT8 live connected, Sim101 + 1753042 flat). Post T098 naming the successor.

## Lessons
- The liveness watchdog restarts a live trader mid-tick when one tick exceeds 5 min; fixed by the mid-tick heartbeat (#31394).
- The gateway watchdog was blind to historical-data wedges (#31419).
- Hold an order-path merge while an incident fix is being observed (I batched merges for 30 min after #31394).
