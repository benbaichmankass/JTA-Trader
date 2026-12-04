# Manager handoff — Manager Session 2026-12-04a → next

Written 2026-12-04 ~07:10Z by session_01AFoLuMbBVRSvGteeoHzprY (context ~634k). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves the triggers.

## Capacity (THROTTLE)
Operator reading 43% weekly at 07:02Z 12-04 (app: "run out Sunday morning at this pace"). Reset Wed 12-09 18:00Z (20:00 local). Headroom ~10.4 pp/day, but the morning burn was ~4 pp in under 4 h. After the open PRs land: archive PROP-PARITY-FIX + SYMBOL-GATE-PURGE, pause UI-BACKLOG-CLAUDE after the reorder PR, BACKLOG-DRAIN one item at a time, ML-PRIMARY quiet. DESK-OPS is never cut. (Reading recorded via spend_meter locally only; push it to records/USAGE-READINGS.jsonl if missing.)

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | Long context. Rotate at 11:30Z (trig_016b6tcJ4jev1pugcwRGG4AX). 09:05Z gold decision: read a REAL Alpaca premarket quote for SLV/GLD; close both (live alpaca_live + mirror alpaca_portfolio) only if SLV < 39.2 or GLD < 333.5 (packet px are stale prior-session closes). bybit_2 flat after SOL stop +$0.68, BTC close −$0.32, XRP close −$1.61. BTC macro limit 50,500 unfilled. |
| BACKLOG-DRAIN-W49 | session_01AFoLuKbxpPEgzXkCH1mDrP | Telegram/alert work. Open held PRs #31451 (desk outcomes), #31460 (deploy-window record-only + paired recoveries). Next: paper "Trade action needs you" asks → record-only; work-store-export retry. |
| PROP-PARITY-FIX | session_01AFoLuJAy8FYeZ3f47ZXN35 | PR #31463 (Tier 3 operator-decided): removes prop_population narrowing + enabled_venue_symbols as a gate, adds BTCUSDT routing to velotrade. Merge before the ~08:02Z ml_entry cadence if green. Observation: next ml_entry BTC/XRP package shows velotrade_1 sized or excluded with a reason. VM overlay key enabled_venue_symbols stays inert (optional tidy later). |
| SYMBOL-GATE-PURGE | session_01AFoLuKpTPxEQmspdX3aoST | PR #31471: one routing mechanism (venue_can_trade) + guard no-account-symbol-gate, which the operator approved BLOCKING (popup "Blocking (Recommended)", ~06:25Z). CONFIRM it is blocking (it was briefly report-only) before merging. |
| UI-BACKLOG-CLAUDE | session_01AFoLuM7wtkXV5tRy2fF8Ek | Doing the operator's 07:05Z reorder PR (Overview: open → closed → desk sessions → pending → work queue; closed table: "closed ago" column near the front, long notes/close-reason column last). Merge on local evidence (dashboard CI backlog), then pause. |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | quiet; RQ-20261204-5e2a-01 covers ml_entry entry quality (3 weak BTC longs tonight). |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle |

## Merged today (merged; deploy/observation noted)
#31425, #31447 (affordability ping record-only; observed), #31450 (drainer policy; observed), #31445, #31448, #31449 (routes live), #31453 (NT8 futures routing; packet shows nt8 executable; observation owed: 13:00Z brief + first nt8 futures package), #31455 (exec-readonly; observed, no card), #31459 (lean prop build; /positions 0.2 s; observed), #31461 (manager-merged label). Dashboard: #288–#296 all merged; the live bundle shows all four Overview items.
Manager's own open PR: #31479 (retire prop-roster-gate-guard; the operator took the manager out of auto mode ~06:45Z for it; subscribed). Merge when green, with the manager-merged label.

## Operator decisions today (verbatim)
- "Stop counting the prior (Recommended)" (macro); "Approve all three (Recommended)"; "Every 6 hours (Recommended)" (cadence confirmed live).
- UI: only the four Overview items, then the reorder above; "hold off" on AI Studio.
- Telegram: "I just don't want to keep getting alerts about valid expected behavior ... Especially for paper testing accounts ... Just do it".
- System behaviour (bybit_1 margin full) is fine: do not change sizing.
- Prop: "prop accounts run the same strategies as the regular crypto accounts"; "We removed the prop gate, to be replaced with possible higher confidence thresholds for trades if backtesting supports it".
- "accounts only configure strategies, not symbols - ... make sure this gate is purged completely"; guard "Blocking (Recommended)".
- Min 1 contract sizing already in code (MIN-ONE-UNIT); nt8_live ~ $190.

## Triggers on 12-04a (recreate on the successor, disable the old)
Recurring: trig_015bsDCPgvMaGkrugLNSrcE4 (check-in), trig_01H1fAf3N7eGB54mj3BctGKg (review), trig_01Fa6psGcA3XdfjwxZNNDSZZ (research-ops), trig_01PK42hkmTJtjKkHTJvjb5tD (macro 13:07Z; has the futures-per-symbol clause), trig_01RYT7vfbnn2EfqLfcfowrb7 (reset), trig_01HYfZ618SyXH3LH2ZzWE5PQ (Thursday). One-shots: trig_016b6tcJ4jev1pugcwRGG4AX (11:30Z DESK-OPS rotation), trig_01TCGivEpAhgALiNgiYwrG9b (FRACTIONAL 14:45Z), trig_01XoEzPPk5ujCyvGDR8JKezP (07:23Z merge round 5).
12-03d's 9 disabled triggers still exist (delete_trigger refused by the classifier; needs an operator allow rule).

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; last task T098 (acked). Post T099 naming the successor.

## Lessons
- Dashboard CI runners queued for 2 h: merge frontend PRs on local evidence when the operator is waiting.
- Desk packet universe px are stale off-hours (no as-of): never act on them; noted on DESK-MERGED-SETUP-BUILD.
- A blocking guard needs the operator's explicit OK (asked by popup).
