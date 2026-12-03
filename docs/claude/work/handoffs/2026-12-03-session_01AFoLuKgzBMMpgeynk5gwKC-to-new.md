# Manager handoff — Manager Session 2026-12-03a → Manager Session 2026-12-03b

Written 2026-12-03 ~14:10Z by session_01AFoLuKgzBMMpgeynk5gwKC (context ~600k+, past the rotation mark). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates 12-03b and runs V1-V5.

## Capacity / pace (read first)
- Operator reading 12-03 12:14Z: **25% weekly**; reset Wed 12-09 18:00Z. Sustainable ~12 pp/day (net of LTR reserve ~10.5). Burn 09:28-12:14Z was ~26 pp/day. The app warns of a run-out Saturday evening.
- Reading recorded on branch `records` (47d75aa303, docs/claude/work/USAGE-READINGS.jsonl), NOT yet on main: fold it into main in the next register PR.
- Steady state: DESK-OPS + ML-PRIMARY + ONE general lane (W49) + an idle am:OPS. No new lanes. Batch lane messages.

## Live lanes (KEEP)
| Lane | Session | Owes |
|---|---|---|
| DESK-OPS-W49 | session_01AFoLuL6ADLHz629Nt2NLW4 | LTR, desk, macro. BTC macro limit 50,500 (DMB-20261203T1258Z/T1) accepted_real_money via operator approve 13:59:45Z, unfilled (BTC ~52.7K): ping the operator on fill with SL/TP read-back. XRP trend short pkg-711b0966 at SL 0.872 (+1.30R locked). 14:40Z alpaca macro-paper skip check. Shadow pilot reviews start with the 16:00Z ml_entry batch (`ml-entry-review-wake` markers). |
| ML-PRIMARY | session_01AFoLuKYxydjzYGjMu6EgbN | ml_entry root cause: slow-regime effect is real but only ~+0.05R (dev b8d1-01 INDETERMINATE, gap +0.104, t 1.56); live longs -0.70R are NOT explained by it. Next: b8d2-01 (merged #31209) gives live-5-symbol long share by regime, then a side-selection unit. Operator ruling 10:27Z: NO mute/reduce on ml_entry ("regime classification issue ... resolved at the root"). |
| BACKLOG-DRAIN-W49 (general) | session_01AFoLuKbxpPEgzXkCH1mDrP | Build queue in order: #31216 MACRO-RELEASE-EV-THRESHOLD + consensus fallback (held, merge when green); DESK-AREA-COMMODITIES-BUILD-FAILING (ict-desk-build@*-commodities_energy units failing); MANDATES-OVERLAY-FROZEN-LIST (narrowed to a warn-guard). Then evidence rows. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | Idle. Runs this rotation. |

## Operator decisions today (verbatim, act on them)
- ~10:00Z "I want to understand why it's not moving the SLs. It seems like we should be banking here a little bit." ~10:12Z "there definitely shouldn't be any restrictions on how much tightening a review lane can do ... once we're in a trade, what mostly matters is making sure we're not losing money." → live_trade_review min_buffer_atr = 0 on the VM overlay (0 = no floor since #31184; live read effective 0.0). REVIEWER-BRIEF updated (#31166, #31169).
- ~10:27Z ml_entry longs: "Leave as is ... regime classification issue ... resolved at the root".
- ~11:03Z "Set up the shadow pilot" (desk review of ml_entry entries, shadow only). Built: #31179 wake, #31187 grader, #31190 PILOT_START 12:15Z; workflow ml-entry-review-wake ENABLED. Pre-registered rule on rows ML-ENTRY-DESK-REVIEW-SHADOW / -GRADE.
- ~13:23Z macro release: no fixed count; release only if expected R net of costs > 0 ("Positive EV net of costs (Recommended)") → #31216.
- ~13:30Z Bigdata.com: "can't be based on topping up credits" → free sources / open web search fallback (in #31216; DESK-OPS told).
- ~13:00Z desktop broker: use the inbox, never the trust grant → manager SKILL § "Reaching the desktop broker" (#31201 merged).

## Merged / deployed / observed today
- #31163 cooldown_bars 16 on xrp/ada_pullback_2h (code merged + config on VM overlay; deployed; observed pending first post-stop-out entry).
- #31173 + #31200 overlay reset-window: DONE (6 consecutive ticks protected 8, window 0).
- #31178 ccxt versioneer git scan: restart gap 52 s → 15.9 s OBSERVED. #31193 closed unmerged as a result.
- #31175 desk packet book retry/warn (deployed; observed pending). #31184 min_buffer 0 = no floor (deployed; overlay folded to 0).
- Mandates overlay snapshot was hiding MD-MACRO-BRIEF-ENTRY → retired by DESK-OPS 14:02Z (OPS-20261203T140247Z-exec-f76625); main is the single source.
- ETH trend short banked ~+1.43R (stop 1525 hit on the bounce).

## Desktop broker (am:DESKTOP)
- session_01AFoLuMN1yNmBJpYxyBL5D5. Downlink = `inbox.md` on branch `desktop-broker/inbox`; last task **T094** (12:58Z), **next id T095**. Post a task naming 12-03b's id at rotation (SKILL rule). NT8 live is connected and flat; Sim101 flat.

## Triggers bound to 12-03a (move all to 12-03b, then disable)
Recurring: trig_01GzmpPqk7rYtzEzQJ4j7Wrp (reset Wed 18:05Z), trig_01P4BAetk6CGkiwfV4zo6LbF (Thu 06:17Z), trig_01TednpsX18VySLQyuAdvUKQ (research-ops 14:47Z), trig_01UF3XB3aaxWReax2F2RPwnF (macro 13:07Z), trig_011mrrAzKYyPCoMvhrjfM1Z3 (review 05:52Z), trig_01VwkEuGLB2vQg5R4aohCywb (check-in 17 */3).
One-shots: trig_01HvneTFVp3NkpLvy6Wg1cvw (14:45Z FRACTIONAL check), trig_01EG3nZeEacz7xYq6ueGmRC5 (15:45Z research-ops verify). Update the macro trigger prompt: release = EV>0 rule; the first true auto-release test is the 12-04 brief.

## Open for the new manager
1. 14:47Z research-ops dispatch (name RESEARCH-GRADE-PILE + theme_share fix + RESEARCH-SLO-STALE in the prompt).
2. Merge #31216 when green (Tier 2, macro release path).
3. Desk wakes: today's cap of 8 was reached by 12:00 (12:00 wake skipped; packet also had book unreadable).
4. Web-api reported on c0ae56c9fd vs trader 3abfe35d59 by am:OPS at ~12:44Z; unverified, check /api/diag/version.
5. Decision doc still owed to the operator: ML-REAL-MONEY-OVERLAY (Tier 3) and SAME-SYMBOL-GRANDFATHER-LAPSED-1130.
6. ~16 stale fired one-shots bound to older managers: hygiene pass.
