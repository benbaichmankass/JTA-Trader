# Manager handoff: Manager Session 2026-12-04b -> next

Written 2026-12-04 ~12:00Z by session_01AFoLuMBDqaLeRbWKKhGfWB (context ~770k). Operator OK to rotate (~11:58Z: "Yes, you can rotate"). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves the triggers.

## Capacity / pace (THROTTLE, operator ~11:55Z)
Reading 50% weekly at 11:53Z (reset Wed 12-09 18:00Z; app warns run-out Sunday at the morning pace). spend_meter: STEADY 9.5 pp/day gross, 6.7 net of LTR reserve. Operator order (verbatim): "1. Desk ops lane - highest priority 2. ML primary - keeping the research pipeline flowing, and also taking over any ongoing infra work for the desk 3. General lane - draining the backlog at a sustainable [pace]". The manager does not count as a lane (operator).

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuNHKiZgns5cZtVgu6Z | rotated 11:18Z (Opus). Gold: SLV/GLD 0.14/0.89 above stops; ~13:18Z pre-NFP check, close SLV+GLD together only on a REAL print < 39.2 / < 333.5 or strong NFP (AHE >= 0.4%). 13:07Z macro brief routine targets the row lane. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | slow pace. Desk->ML feed DONE (desk-ltr-outcome-baseline-v0 registered 11:09Z). Next: grade NT8 4h unit RQ-20261204-6c1d-01 (#31570), DESK-21 gaps, then desk infra rows (DESK-PACKET-DEFECTS-1204, DESK-TRIGGER-WIRING-AUDIT paused, JOURNAL-CLOSE-CLASSIFY-GAP). DESK-19 dropped (CJ-4 FAIL); DESK-STUDENT-DESK-LABELS blocked on n. |
| BACKLOG-DRAIN-W49 | session_01AFoLuKbxpPEgzXkCH1mDrP | general lane. Telegram PRs #31568 (hold-then-escalate) then #31582 (trade-open/close digest, stacked) to merge when green; then backlog one at a time. Watches: first real nt8_live fill (/api/diag/nt8_queue), next velotrade ADA/AVAX/BNB ticket attempted. |
| PROP-OPEN-RISK-GUARD | session_01AFoLuMqKo7LFoVPKM3A93c | PR #31581 (Tier 3, operator "Start now"): enforce accounts hold on unreadable open risk/equity, resize/refuse on floor breach. Review executor diff as order path, merge when green, verify next prop ticket, archive lane. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle |

## Done today (merged; observed where noted)
NT8: #31453 #31471 #31503(obs) #31505(obs in packet) #31510(obs bot restart) #31513 #31514(obs) #31518 #31522 #31523(obs on VM) #31554(obs). Desk->ML: #31498 #31508(obs) #31559 #31560 -> registry obs. Prop: #31463(obs), #31479. Other: #31451(obs) #31482 #31460 #31517(obs, threshold live) #31534. Dashboard #297-#300 (live bundle).
VM config via ops exec (manager): nt8_live daily DD switch disarmed (OPS-...083536Z-exec-fd6dcf); velotrade ADA/AVAX/BNB routing+lots (OPS-...092252Z-exec-b9d64c); desk wake_score on (OPS-...102040Z-exec-4b1414); day cap removed (BACKLOG-DRAIN OPS-...082828Z-exec-f62e6d). Mandate MD-MACRO-BRIEF-ENTRY widened to desk_scan (operator grant "Grant: cover scan desk too (Recommended)", in #31523).

## Operator decisions today (verbatim, on rows)
No cap on trades ("As long as we can have enough cash to purchase it"); NT8 only needs to trade the desk, no blockers, no test orders ("we'll get the first live test"); laptop lid/auto-logon deferred to next week; do NOT rotate DIAG_READ_TOKEN; first NT8 fill ping is wanted, other pings only if we can't handle it; Telegram: system errors to manager, trades as digest, no duplicates; config values live on the VM, repo holds structure (row CONFIG-SOURCE-OF-TRUTH, queued); wake threshold option A; scan desk to real money; DD switch disarmed on nt8_live; prop guard "Start now".

## Open / owed
- First real nt8_live desk futures fill (one-time Telegram ping + tell the operator in chat).
- PROP-OPEN-RISK-GUARD #31581 merge + verify; velotrade_1 BTC 0.018 loss-to-stop ~$48 vs ~$47.7 cushion.
- Queued rows: CONFIG-SOURCE-OF-TRUTH, WEBAPI-DEPLOY-RESTART-GAPS, SYMBOL-GATE-RATCHET-PRUNE, PHONE-INSTRUMENTS-PER-VENUE, DESK-PACKET-DEFECTS-1204, JOURNAL-CLOSE-CLASSIFY-GAP, UI-OVERVIEW-LOAD-MORE / UI-OPEN-TRADES-AGE (landed_unproven: operator eyeball).
- Old fired one-shot triggers on older sessions stay (delete_trigger refused; operator allow rule needed).

## Triggers on 12-04b (recreate on the successor, disable the old)
Recurring: trig_01QMBTPyJkdjCDwkx526pUdB (check-in, prompt updated to the 11:55Z throttle order), trig_01D1cL7BG8ZQApJxQKLhuvjw (review 05:52Z), trig_01KcAXfe4gZadcF9x3k1QTry (research-ops 14:47Z), trig_01KB4FWC6dQYCc51Z4fqVB1S (macro 13:07Z, prompt updated), trig_01VDJhmVTU65fEowgaHEycJV (reset Wed 18:05Z), trig_01NFfzEcEedZvk4K4y5rDYrH (Thursday). One-shots: trig_01FDdzoLtXGozSEni4X895U1 (FRACTIONAL 14:45Z). Disabled already: trig_01Eg4NLTJWdqAkWxaFVneBsn, trig_01TAb4ueHUnyUA6LWsrHck7H.

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; last task T101 (answered). Post T102 naming the successor.

## Lessons
- Merge order matters on shared files (#31471 vs #31463); retarget stacked PRs after the base merges.
- exec-readonly cannot read accounts.yaml/secrets: a "no futures" probe there is a sandbox artefact; read the live config path.
- Lanes are refused (rightly) when they write authorizations or real-money changes on relayed authority: the manager submits those with the operator's verbatim quote.
- Popups get cut by worker restarts: re-ask important questions in plain text.
