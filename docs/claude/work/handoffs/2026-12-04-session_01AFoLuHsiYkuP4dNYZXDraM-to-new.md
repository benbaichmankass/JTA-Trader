# Manager handoff: Manager Session 2026-12-04c -> next

Written 2026-12-04 ~17:45Z by session_01AFoLuHsiYkuP4dNYZXDraM (context ~758k, past the 650k rotation line). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and moves the triggers.

## Capacity (THROTTLE)
Reading 55% at 17:42Z (reset Wed 12-09 18:00Z; app warns run-out Sunday morning). spend_meter STEADY: 9.0 pp/day gross, 6.0 net -> ~2 build lanes; burning faster than headroom. Operator order: 1 desk ops, 2 ML primary, 3 general lane. Research-ops 14:47Z SKIPPED today by operator ("We can skip it if it's covered by the ml primary work").

## Operator rules set today (verbatim on rows)
- LANE != SESSION (13:18Z): each task gets its own fresh session unless it benefits from prior context. Look up lane session ids on rows.
- Telegram: cut noise (13:25Z); VM-write receipts "Log only"; real-money trade events "Keep as is" (one per event, Action line). 17:22Z: "The problem here is not the escalation ... You don't need to change the Telegram notifications. Just ... tell me what the problem is and let's try and get it fixed." -> fix systems, don't mute.
- Velotrade (prop) active management: tight floor-driven ratchet; non-prop: breakeven once up enough (15:06Z).
- Config changes go direct on the VM (ops exec), never PRs. Apply label manager-merged AT MERGE TIME.

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya (fresh 15:02Z) | holds macro BTC long bybit_2+bybit_portfolio SL 49,500 / TP 55,200 (entry 50,422; BE+costs 50,550 once >=53,144 or 4h close >52,736; 60s watch: 1h close <50,000 or px <49,700 -> close both legs via LTR). XLU long alpaca_live+portfolio SL 43.8/TP 45.9 (tighten_if daily close >45.29). Watches: first nt8_live fill (tell operator), velotrade ADA/AVAX/BNB ticket. velotrade_1 flat (+17.64 banked 14:48Z). Gold SLV/GLD closed 13:12Z (~-1R). |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | LONG-LIVED: roll to a fresh session at next break (operator rule). Now: hourly scan packets could_not_look since 15:03Z (near-signals 0/53, 41 dailies) + trigger packet SLV/USO empty 17:37Z; route works on VM repro (82/82, cold 11-13 s); #31670 (logging, held, CI running) names the cause; compare 18:11Z vs 17:11Z (cold-cache test). Then: ml_entry re-plan entry week 12-10 (#31657), third-window units RQ-20261204-7b1d-01/-02 (#31655) for REGIME-C04-SOL-VH90-FLIP. |
| UI-RESEARCH-PIPELINE-VIEW | session_01AFoLuM54kVrACZm4REC6JE | #31638 merged d7da21936a; manager gave "go merge ict-trader-dashboard#301" (operator authority recorded on row); verifying live route + card + first dispatch "operator queue order applied". Then archive. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | idle |

## Merged today (this manager) and state
#31568 #31581 #31582 #31589 #31590 #31592 #31611 #31621 #31623 #31631 #31638 #31588 — all deployed by 17:02Z deploy except #31638 (pending tick). Observed: #31590 venue stop moved; #31592 recorded_pending_venue; #31611 MES 1d bars; #31623 area symbol list. Not yet observed: #31623 own-position gate (needs a macro_followthrough wake), #31631 (next daily econ-calendar emit), #31589 effect (hourly scan still failing, see ML).
VM overlay changes today (ops exec, operator quotes): MNQ/MYM/M2K on claude_desk (OPS-20261204T134320Z-exec-eca16f); Telegram rules (OPS-20261204T150517Z-exec-d1555a, then OPS-20261204T170621Z-exec-dfa38b: 6 paper/system noise rules; the 2 #31621 duplicates removed).

## Open / owed
- HELD for manager merge: #31651 (stale authoring nodes, CI), #31670 (candle logging, CI).
- Rows: TELEGRAM-ESCALATION-KEY-TOO-COARSE (queued, general lane fresh session next: escalation "first seen" keyed too coarsely -> false "STILL FAILING ~120 min"); TELEGRAM-NOISE-CUT landed_unproven (observe a VM-action receipt + paper symbol_held_by_ all-failed suppressed); REGIME-C04-SOL-VH90-FLIP blocked on RQ-20261204-7b1d-01/-02; DESK-22-SCORECARD built (#31661), reporting homes not wired; DESK-21 close needs live_review H3 >0; FRACTIONAL-ETF re-check 12-07 14:45Z (trig_01R4dGpy8KiXKYVW4uLmxLWh).
- ict-git-sync failed 16:41-16:56Z (fetch), self-recovered 17:02Z; script swallows fetch stderr (file if it recurs).
- Calendar: FOMC Jan 26-27 not yet in horizon; other classes (PCE/GDP/ISM/ADP/claims/retail) unverified.

## Triggers on 12-04c (recreate on successor, disable old)
Recurring: trig_01Xe5YFqiBPxHA44nyZe1bPK (check-in, prompt updated 15:18Z), trig_017x199mnsaSjW3xqo4n23de (review 05:52Z), trig_01CxPkPxfihETL2Jh7U6hmBC (research-ops 14:47Z), trig_01JCTw3beWX3G1Tso49oDiza (macro 13:07Z), trig_01RCXPfSzy86KD8xURxu4tSo (reset Wed 18:05Z), trig_014xvyN8bQoEVhvVeA6HBnyg (Thursday). One-shot pending: trig_01R4dGpy8KiXKYVW4uLmxLWh (FRACTIONAL 12-07 14:45Z).

## Broker
am:DESKTOP session_01AFoLuMN1yNmBJpYxyBL5D5; last task T102 (acked). Post T103 naming the successor (inbox.md on desktop-broker/inbox; push via git, not the contents API).

## Lessons
- Merge held PRs with the manager-merged label in the same step, or the hold-merge alarm pages the operator.
- Don't call a Tier-3 "data-settled" from a stale note: the regime "both windows pass" was the demo sibling, not the money leg.
- The operator asked for fixes, not muting: investigate the system before touching Telegram routing.
- exec-readonly cannot read mode-600 overlay/config files; use the ops ledger for what was changed.
