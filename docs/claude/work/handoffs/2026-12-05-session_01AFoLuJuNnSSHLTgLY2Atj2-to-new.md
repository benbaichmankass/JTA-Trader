# Manager handoff: Manager Session 2026-12-04d -> 2026-12-05a

Written 2026-12-05 ~02:27Z by session_01AFoLuJuNnSSHLTgLY2Atj2 (context ~600k). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves the triggers.

## Capacity / pace
Reading 57% at 00:29Z 12-05 (reset Wed 12-09 18:00Z; app warns run-out "tomorrow evening"). spend_meter STEADY 9.1 pp/day gross, 5.9 net. OPERATOR (popup ~00:35Z, verbatim): "Desk + slow ML only (Recommended)" for the weekend; no general-lane backlog until a reading shows headroom.

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya | all desk/area/LTR/ml-entry-review wakes are FORWARDED to it by send_message (cheaper than spawning). XLU long alpaca_live 3 + alpaca_portfolio 3186 held over weekend, SL 43.8 / TP 45.9 resting. |
| ML-PRIMARY (Sonnet, fresh 19:01Z) | session_01AFoLuHrhXm2523jDM9k4Pm | handoff row ML-PRIMARY-NEXT-UNIT-CANDIDATES-1129 (lane field updated). Its exec POSTs are refused by its classifier: the manager runs ops exec jobs. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle |

## Done this session (merged; deploys confirmed via diag version unless noted)
#31651, #31670 (candle logging), #31673 (CI otel pin), #31676 (Telegram escalation per-trade clock; deployed, landed_unproven), #31692 (prop write-back 60 s timeout; deployed), #31700 (desk build stderr kept), #31706 + #31737 (velotrade open_risk stop_unknown fix: positions + resting brackets; #31706 verified live 00:18/00:23Z placements, #31737 verify pending), #31738 (opt-in per-trade notional cap risk.max_strategy_notional_pct). Ops exec OPS-20261205T015305Z-exec-ed9d86: alpaca_paper max_strategy_notional_pct=0.10 applied + restart (operator quote "Code cap at 0.1x equity (Recommended)"); ML-PRIMARY verifying next alpaca_paper sizing > 0.
Rows filed: CI-FASTAPI-OTEL-PIN (done), LIVE-REVIEW-H4-NEVER-TRAINED, PROP-WRITEBACK-TIMEOUT-1204 (latency half open, Tier-2 timing log queued), PROP-OPEN-RISK-UNREADABLE (landed_unproven), ALPACA-PAPER-CASH-SATURATED (in_flight ML), CLOSE-PNL-NULL-WRITE-PATH (rank 3; every LTR close journals pnl null: live_review_apply close path suspect), GIT-SYNC-INTERMITTENT-FAIL (rank 8), DESK-MIRROR-OUTCOMES-CONFLICT (ML filed). Dropped REGIME-C04-SOL-VH90-FLIP (third window FAIL, evidence on row). DESK-21 closed done.

## OPEN DECISION for the operator (popup interrupted twice by worker restart; re-ask)
velotrade_1 ~$30 above its $4,650 static floor (equity 4,685.03 at 02:08Z; one ETH short 0.13 @1413.91 SL 1488.2 + one resting entry). Placement guard PROP-OPEN-RISK-GUARD IS enforced (breach_guards default 'enforce'; fit_to_floor shrinks/refuses; safety_margin 5 USD) but has never fired live; the cushion text in tickets is report-only (Layer A, operator 11-12). Options: raise margin to $15 (Recommended) / keep $5 / pause velotrade new entries until cushion > ~$100.

## Trades tonight
BTC macro long stopped 18:02Z (bybit_2 -$1.05; mirror -$479.86). bybit_portfolio DD switch tripped 18:08Z (operator overrode 18:11Z); bybit_2 tripped 20:03Z; both reset 00:00Z. LTR closes (mandates): ml_entry BTC 22:05Z (bybit_2 -$0.24), XRP 22:08Z (+$0.35), ml_entry BTC 01:46Z (bybit_2 45,299.7->43,608.19, pnl null), velotrade BTC closes -$1.82 and -$15.81. BTC ~44-45k (down from 50k), crypto selloff. No nt8_live fill yet.

## Triggers (bound to 12-04d; recreate on successor)
check-in trig_01WHc3xVu77CM6vSmd1vemZ8, macro trig_01LHJJr2DvwTqaSuPWyYVcSB, FRACTIONAL trig_01Uuypd6tXHUM9ge1oLGZiPL (12-07 14:45Z), review trig_014cJUuLqBvaPhxx7XUKwTVS, research-ops trig_012yNCs9cr42G9AXJMM6JZru, reset trig_016ZLdzZSiTxYTkXwcj91jZh, Thursday trig_01GuAp828mWvJNfhn2gV578d.

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; T103 acked; next T104 (post one naming the successor).

## Lessons
- Merge held PRs via ccr/ready_for_review first (PATCH draft=false does nothing), label manager-merged in the same step.
- Main is protected: records/usage readings go to branch records.
- Duplicate LTR wakes (VM + backup poster) for one package: forward once.
