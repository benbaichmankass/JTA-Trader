# Manager handoff: Manager Session 2026-12-06b -> next

Written 2026-12-06 ~15:57Z by session_01AFoLuJEzU3twcUsrirprRU (context ~620k). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and rewires triggers.

## Capacity
76% weekly at 15:53Z (operator screenshot; recorded on records). Reset Wed 12-09 18:00Z. Headroom ~7.8 pp/day = STEADY 1 lane. Afternoon burn ~24 pp/day (operator-directed NT8 + evidence push). AFTER TONIGHT: archive NT8-LIVE-RELEASE-NOW lane once #32164/#32155 land; ML-PRIMARY back to slow; desk stays (hourly wakes). New reading tomorrow morning.

## Operator rulings today (verbatim on rows; obey)
- EVIDENCE RULE STAYS: release to real money needs expected_r_net > 0 with named evidence. #32144 (NT8 EV exemption) NOT merged; lane told to close it.
- Two questions only: desk = is it a good trade (evidence); account RiskManager = can we afford >= 1 unit (NT8: cash for 1 contract only; other accounts keep their RM rules). Purge gates that are neither evidence nor affordability; KEEP one-position-per-symbol (op 11-30) and EV>0.
- NO REPO IN THE TRADE PATH, EFFECTIVE NOW: every desk decision (scan + macro) goes to the VM via ops exec (DESK-OPS deliver_scan.py: VM-local commit + desk_intake.py --ref <c> --apply; macro: write comms/desk/macro/<id>.json + desk_intake.py --macro --apply). Repo = log only. Scan PACKETS still built by GitHub workflow (VM packet build = DESK-SCAN-FULL-UNIVERSE after reset).
- NO 6-SYMBOL LIMIT: NT8 universe = everything NinjaTrader lists (161 symbols; research set 38 CME-group roots, config/futures_universe.yaml in #32158). Desk 23:05Z run covers every root with data.
- Evidence n floor 100 -> 30 (merged #32152/#32154); evidence grades held_out | oos_folds (admissible, lighter) | in_sample. 17 admissible records live in packet (only futures one: mgc_trend_1h MGC n118 +0.217R).
- Data: free only (no card that can be charged). Desktop broker = first stop for free accounts; operator must confirm the blanket grant in the broker's own chat (T118 posted; broker accepted T115/T116 only so far).
- Future (after reset): VM wake threshold may include a per-account affordability pre-filter (RM rules); not now.
- Scan desk uncapped, threshold-in: overlay max_per_hour null, max_per_day null, wake_score.min_t_eff 2.0 (applied via ops exec).

## Done + observed today
- DESK-DEMO-FLOOR-RESTORE done: overlay had swapped paper leg claude_desk onto real accounts (12-02 exec) -> DESK-13 refused every desk row since 12-03. Fixed 14:08Z; BTC demo short filled 46,129 (bybit_1).
- tradeify_1 + breakout_2 retired rosters emptied in overlay (OVERLAY-RETIRE-APPEND-MASK filed by am:OPS).
- Merged: #32091 #32094 #32097 #32099 #32100 #32104 #32107 #32113 #32116 #32125 #32136 #32146 #32152 #32154.

## In flight (tonight: CME open Sun 23:00Z)
- NT8-LIVE-RELEASE-NOW lane session_01AFoLuJAohtvKvyzrbPZWgW (Opus, row NT8-LIVE-RELEASE-NOW): #32164 desk-dispatch ops action (tidy permanent form; after merge: git-sync + restart ict-web-api + ict-trader-live); #32155 rework on main (keep EV + one-position; NT8 sizing-multiplier skip; venue-capability universe; entry-window staleness; full-universe instruments.yaml specs as VM overlay + in PR). Merge each when green (Tier 3 hold; operator approved in chat).
- ML-PRIMARY session_01AFoLuHrhXm2523jDM9k4Pm (row DESK-EVIDENCE-TABLES-TONIGHT): research units RQ-20261206-5384-20 (6 micros daily; dispatch run 47669163843 pending behind -21) / -21 (crypto daily, script run 47669787830) / -22 (crypto 4h: NOT yet re-fired; fire after -20's script run starts) / -23 (full universe daily, in #32158, stacked on #32156). research-queue-dispatch takes ONE fire at a time (concurrency cancels). CONFIRMED cells -> conditional_cells release PR (held, merge).
- Data: #32156 IB history script (all tfs, 52 roots): after merge run probe then jobs on the VM via exec (commands in ML-PRIMARY msg); #32162 Databento script; operator gave a Databento KEY (in chat to ML-PRIMARY; db- + 32 chars) - FREE CREDITS ONLY, plan first, $40 cap; show the operator the estimate. Broker T117 (NT8 market replay download) in progress; NT8 Download button is dead (HDS connection flapping).
- Operator site list for free keys sent: Databento (done), QuantConnect (user id + token), Massive, Barchart.
- DESK-OPS-W49 session_01AFoLuL7TqaTkeSTL4pq2Ya: next sweep 16:15Z; 23:05Z futures run (trig_012PxA7nHqyqkvm7tSWxxadq) = full NT8 universe, evidence-only real money, direct to VM.
- 22:30Z readiness reminder trig_0139osNbVQhMLiXCsmknMzsA bound to 06b: recreate on successor.
- Tell the operator in chat on the FIRST nt8_live fill.

## Book
bybit_2: ml_entry SOL long pkg-88f6 (SL 60.94 locked), donchian SOL long pkg-cb56. ADA short pkg-7330 stopped out 15:25Z. ADA/BTC/XRP ml_entry longs hit TP 12:31-12:37Z. velotrade flat (cushion $156). alpaca_live XLU 3 sh SL 43.8/TP 45.9. ml_entry demotion check: CONSISTENT x2, R4 hold (no demotion).

## Inbox
Next desktop-broker id T119 (T112-T118 posted today).

## Lessons
- Read the effective config (/api/bot/config, overlay) before claiming what the system does; I twice reported main-file facts (nt8 roster, futures path) that the overlay contradicted.
- Never fire research-queue-dispatch twice in a row: the concurrency group cancels.
- An operator order can reverse within the hour: re-read the latest ruling before dispatching a lane build (the NT8 lane built against a superseded scope).
