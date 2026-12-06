# Manager handoff: Manager Session 2026-12-06a -> next

Written 2026-12-06 ~11:55Z by session_01AFoLuMbDDomaX8dPDnozJF (context ~608k, rotating at a natural boundary). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and rewires the triggers bound to 06a.

## Capacity / pace
- Readings (operator screenshots, recorded on `records` USAGE-READINGS.jsonl): 69% at 07:06Z, 71% at 10:43Z, **72% at 11:52Z = BASELINE for hourly desk wakes** (started 11:07Z). Reset Wed 12-09 18:00Z. Headroom ~8.7 pp/day; STEADY, 2 lanes.
- Operator 12-06: ignore the app's "run out tomorrow night" warning ("we've been pacing ourselves, so we're really okay right now"). Ask for a fresh reading after ~15:50Z to measure the hourly-wake cost; tone wakes down if it is too expensive (operator: "if we realize that it's going to cost us too much usage, then we can tone it down afterwards").
- PACE: desk + slow ML, plus the operator-approved desk-edge work below (in ML-PRIMARY's lane, NO new lane: operator "it shouldn't open another lane. It should be part of that lane").

## Triggers bound to 06a (recreate on the successor, then disable these)
check-in trig_01HJpxdM9J7rwCeAAd1jZEA8 (17 */3 * * *) · macro trig_019F8tpTFM148nHFb8VxZiUJ (7 13 * * *) · FRACTIONAL one-shot trig_019rkaoKjKi5qkg45A9WfMMz (12-07 14:45Z) · review trig_019TTfinyVQaJExFKxwQkgSd (52 5 * * *) · research-ops trig_01JdvsjvxqXoYfG5FXdxL8ch (47 14 * * *) · RESET trig_01NSbyBHEgjfBhtJFuNJkBH9 (5 18 * * 3; prompt says restart config-sync timer after reset: NOTE the audit timer is already running again, operator chose to leave it running 12-06) · Thursday trig_014G6ARXKihTiDHpkrWwGUwM (17 6 * * 4). Pending one-shot: trig_01CeS4JYqbYLaiUF289yASnh (12:21Z, land #32094/#32097).

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya | All desk/LTR/ml-entry-shadow wakes forwarded by send_message. Next wake 12:55Z. Hourly multi-timeframe scans in its prompt. |
| ML-PRIMARY (Sonnet) | session_01AFoLuHrhXm2523jDM9k4Pm | Working DESK-SCAN-EDGE-TABLES (below). Exec POSTs refused: the manager runs ops execs. Mon 12-07 15:30Z Alpaca sizing check. |
| am:DESKTOP broker | session_01AFoLuMN1yNmBJpYxyBL5D5 | T110 acked to 06a; next inbox id T111: post one naming the successor. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | creates the successor |

## Real-money / prop book (~11:30Z)
- bybit_2 + bybit_portfolio: BTC ml_entry long pkg-b02c (+1.05R, SL breakeven 42255, TP 46598; HOLD toward TP, P(new peak) 0.74); ADA ml_entry long pkg-26f58 (SL BE 0.116) + ADA ada_pullback_2h short pkg-7330 (kept both, hedge mode).
- velotrade_1: XRP 20 (SL BE) + BTC 0.017; all-stops cushion ~$81. ETH SL was tightened velotrade-only to 1369 (09:56Z) then ETH/SOL closed 10:23Z.
- alpaca_live XLU 3 sh SL 43.8 / TP 45.9.
- Closed today by DESK-OPS: ETH/SOL/XRP ml_entry longs at bars 2 (age-matched close > hold), demo ADA donchian short, demo ETH pullback (x2).
- velotrade ADAUSD tickets keep lapsing (no venue spec, PROP-VELOTRADE-ADAUSD-SPEC): operator-default let them lapse.

## Done / decided today (all merged + observed unless noted)
- LTR continuation block (#32040) and age-matched pricing fix (#32053): OBSERVED live (LR-20261206T0938Z-pkg-923b age_matched true n 43). Bars 0-1 hold rule LIFTED 10:10Z. Rows LTR-THIN-WINDOW-AGE-MISMATCH done; LTR-TABLE-CF-ENRICH (a) observed, (b) move_tp forward replay + (c) CF live replays after reset.
- 15 ML PRs merged (orphans 0; overdue cleared/redated; session debt 38->19). ltr-tighten-sl NOT retired (operator 11-29 ruling, row LTR-TIGHTEN-REDESIGN); redesign iter 8 queued.
- Scan desk: hourly wake LIVE (ops job OPS-20261206T110717Z-exec-c533d1: desk_triggers overlay scan_wake_every_h 6->1, scan_wake_min_move_atr deleted).
- Config-sync audit timer: re-enabled by deploys (install_systemd_units.sh auto-enables timers; disable does not persist). Operator: leave it running; file fixes (CFG-SYNC-AUDIT-GIT-HANG, PARKED-TIMER-RE-ENABLED-BY-DEPLOY, VM-GIT-SYNC-FETCH-FAILURES), being filed by ML-PRIMARY.

## In flight: DESK-SCAN-EDGE-TABLES (operator's priority, ML-PRIMARY lane)
Diagnosis (measured): scan desk 0 proposals since 11-19 (187 decisions); triggered packets price only 15-60 min holds from a RANDOM-entry base rate, so every option is net-negative by construction; hourly packet has only unconditional 1h/4h/1d rows. Operator goal (verbatim 12-06 ~11:20Z): "high frequency checks on the VM for when it's worth opening a desk scan, and then that desk scan needs to have ... structured data and prompts, but also a wide variety of options for how it can structure trades and not be limited to things that are going to obviously end up being no's." Scoping doc: records `docs/research/desk-scan-edge-scoping-2026-12-06.md` (§8 = goal + now/after split).
- QW1 trigger-conditional tables #32091 MERGED e63d132ca, run RQ-20261206-5384-10 dispatching (verdict in hours; prior: no cell survives).
- QW3 coverage #32094 (conflicts, being fixed) · C add_to_winner #32097 (units -11/-12; in CI).
- APPROVED NOW (in ML-PRIMARY's lane): packet+prompt (longer horizons on triggered packets - config part goes direct on VM via ops exec; 15m/30m/2h rows, candidate_menu, last-12 bars, prompt line), evidence-wake offline pieces (cells file contract, wake simulator, bar-close->marker latency). AFTER RESET: desk_auto_skip cell read (Tier 2), 41-symbol rows, trailing/structure entries, move_tp forward replay.
- Hourly wakes may be dialled back to 4h once the evidence-wake works.

## Filed today (after reset)
BYBIT1-ONE-WAY-OPPOSITE-SLICE (Tier 2; bybit_2 hedge-mode precedent) · FC-PUBLISHER-FETCH-RETRY · LTR-PACKET-READ-REACH note (skipped prop ticket ≠ unreachable) · ml_entry red-at-bar-2 early-exit candidate (Thursday) · ML-DECISION-MODELS re-dated 12-10 (Thursday split) · ML-ENTRY-W1-READ-DECISION (Tier 2, sealed window read).

## Open operator questions
- velotrade exit-price RED FLAG pull-forward (default: after reset) - no answer.

## Lessons
- Read the row before approving a lane's plan (06a approved a retirement that contradicted an operator ruling; the lane caught it).
- Packet cells must match the reviewed STATE incl. age: verify the population, not the number.
- A `systemctl disable` is undone by the next deploy; use mask.
