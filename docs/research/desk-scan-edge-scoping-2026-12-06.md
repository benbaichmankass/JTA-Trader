# Desk scan edge tables: scoping (A, with C inside it)

> **Doc status:** `live` · category `research` · written `2026-12-06` by lane ML-PRIMARY (session_01AFoLuHrhXm2523jDM9k4Pm) for Manager Session 2026-12-06a · row `DESK-SCAN-EDGE-TABLES` · **scoping only, nothing built** · Gates this adds or changes: none.

**Operator, verbatim (2026-12-06 ~10:45Z, relayed by manager 06a):** *"I want to go with a combination of A and C ... A, for sure we should do at least a small scoping out and see if there's anything we can do within the amount of usage we have left. I'd rather not wait for everything until Wednesday evening, but so let's scope it out and see if there's any at least minor tweaks that we can start working on. And for C, it should also be able, C is really part of the active management, right? So if a trade is going well, and there's more evidence that it's going to continue going well, then maybe it is worth increasing the position. So definitely A, and let's look at C as part of A, but mostly A."*

**Provenance.** MEASURED = I computed or read it from a committed file on `origin/main` @ ~10:50Z (source named). RELAYED = the manager's own measurement, not re-read by me. INFERRED = my reading, flagged. Every number names its population.

## 0. The answer in five lines

1. The desk's lack of positive net-of-cost evidence is **mostly real, not a missing table**. Every trigger family has already been read on 5m crypto against a matched random entry, and although each beats random by +0.04 to +0.09 R, the **absolute** net R is about −0.45 to −0.54 R per firing at the registered bracket and −0.15 to −0.19 R at the best cost-aware geometry, because a 5m round trip costs a median 0.155 R (section 1).
2. So a trigger x symbol x direction table built at 5m horizons will mostly confirm "negative net of cost" more precisely. It lets the desk say no with a number; it will not let it say yes.
3. **CORRECTION (2026-12-06 ~11:05Z, MEASURED from `RQ-20261203-d35c-02` cells, n 38,024 to 40,378 each):** my first draft said a positive cell could only live at longer holds because cost falls with horizon. The d35c-02 cells say the gross edge is already about zero: absolute net R is -0.13 to -0.20 R with median cost 0.12 to 0.16 R, so net + cost = **gross about -0.04 to -0.01 R**, and going from 48 to 96 bars (SL 3-4 ATR) does not improve it (best cell level_break_break:continuation:sl4:h96 -0.129 R). The losses are not mainly a cost problem for level_break; they are no gross edge. Longer holds help only if the gross edge grows with horizon, which these cells do not show. What is NOT yet read at long holds: atr_burst, momentum_burst, sweep continuation, per-symbol cells (AVAX S3 was +0.12 R in d7c3-01/-03), holds of 288 bars (24 h), and the 2022-2024 window. QW1 is therefore a **narrow extension of the existing d35c-02 harness** (about 2-3 hours, not a day), and my prior that a net-positive cell exists is low.
4. Three quick wins fit about one lane-day each and need no trainer/Kaggle time (section 2). The expected effect on proposals is small and I state that now.
5. C (add to a winner) needs one new action in the existing replay harness; a pre-registered spec is in section 4. It stays advice-only; a live add path is Tier 3 and sizing stays RiskManager's.

## 1. What exists already (MEASURED unless marked)

| asset | what it is | what it is NOT |
|---|---|---|
| `src/runtime/desk_event_trigger.py::detect`, `config/desk_triggers.yaml` | the live trigger detectors: `atr_burst` (last closed bar range >= 2.0 x ATR14), `momentum_burst` (3-bar move >= 2.5 x ATR14), `level_break` (break and sweep of the prior 48-bar high/low), `near_signal`, `calendar` | `near_signal` and `calendar` read the hourly packet and are **not reconstructable point-in-time from history** (stated in `desk_trigger_replay.py`) |
| `scripts/research/desk_trigger_replay.py` | the four reconstructable detectors re-implemented vectorised and checked bar by bar against `detect`; scores continuation and fade vs a same-symbol, same-ATR-decile random entry, SL 1.5 / TP 3.0 ATR, 12-bar stop | a table: it gives one S3 per family, not outcomes per symbol x direction x horizon |
| results `RQ-20261119-d7c3-01..04`, `f2a4-01/-02` (5m, six USDT perps, 2025-11-01..2026-09-15, n 12,835 to 30,175 firings per family) | **S3 (vs random) +0.044 R (atr_burst continuation) to +0.088 R (level_break_break fade); absolute mean net R -0.46 to -0.54 R**; all graded FAIL against the +0.15 R bar | positive net-of-cost evidence |
| `RQ-20261203-d35c-02` (`desk_trigger_geometry.py`, 2024-11-01..2025-10-25, n 40,378, 12 cells SL 3/4 ATR x 48/96 bars) | cost-aware geometry: best absolute cells still **-0.15 to -0.19 R**, median cost 0.155 R per trade; graded FAIL | |
| `RQ-20261203-d35c-01` (`desk_drift_persistence.py`, n 41,792 4-hourly cutoffs 2021-07..2026-09) | does the packet's positive trailing base-rate predict the next 12 / 48 1h bars: all four cells INDETERMINATE (cluster MDE above the bar) | |
| `scripts/ops/desk_scan_packet.py::base_rates` | the packet's alternatives source: forward-R per **symbol x timeframe x side x horizon**, net of the full cost stack, point in time, **unconditional on any trigger** | trigger-conditional |
| `comms/desk/decisions.jsonl` (422 rows) | 390 `no_trade`, 32 `propose_entry`; trigger kinds: bar_close 204, liquidity_sweep 84, atr_burst 52, level_break 39, near_signal 22, momentum_burst 16, brief_condition 4, calendar_class 1; alternatives: 1,170 `base_rate`, 92 `not_priced` | |
| `comms/desk/outcomes.jsonl` (791 rows) | 397 `not_computable` (390 say "no_trade label is the best baseline bracket ... priced by DESK-20 ... not built yet"), 394 `replayed` (net_r mean +0.93 R, 29% positive; 368 on no_trade decisions, 26 on proposals, close reasons mostly `baseline_flat`/`baseline_h12`) | **evidence of edge**: the no_trade replayed rows are labels of "the best baseline bracket from the packet" (design 8.1), i.e. a best-of-N pick **(INFERRED from the reason text: I did not open the design doc)**; their +0.965 R is selection-biased upward and must not be read as an expectation. The 26 proposal-linked rows average +0.47 R |
| `scripts/research/live_review_outcomes.py` | the state-conditional replay engine for open trades (hold / tighten / close / partial), now with the `continuation` block (P(new peak), further-MFE) and age-matching | a desk tool today; it prices OPEN trades from a leg's Stage-0 corpus |
| CF grader / `cf_*.py`, `counterfactual_grader.py`, `cf_bar_labels.py` | the counterfactual replay stack; closed live/paper replays are the second population of LTR-TABLE-CF-ENRICH item (c) | |
| `comms/strategy_evidence/ltr_corpus/` | 8 legs, 4,076 Stage-0 trades with per-bar paths | desk trigger outcomes |

**RELAYED (manager 06a, desk/decisions):** since 11-20 there were 187 decisions and 0 proposals; the last `propose_entry` was 2026-11-19. Rationale themes: about 120 "negative net of cost" (mostly 5m/15m), 63 "prior not counted" (operator 12-04), 84 "symbol already held" (one position per symbol; ml_entry holds the crypto).

**Reading.** The first theme is measured above as true on the trigger populations. The third is not an evidence problem: a held symbol cannot take a second leg, which is the same class as row `BYBIT1-ONE-WAY-OPPOSITE-SLICE` and sits with C.

## 2. Quick wins buildable inside about one lane-day each

Ranked by (chance the table moves a desk decision) / effort. Windows: three disjoint ones exist in public Binance Vision data. **SELECT** 2022-01-01..2024-10-31 (never read by any trigger unit), **CONFIRM-B** 2024-11-01..2025-10-25 (read at the family level by d35c-02), **CONFIRM-C** 2025-11-01..2026-09-15 (read at the family level by d7c3/f2a4). B and C were seen per family, not per cell, so each is a held-out read for a cell chosen on SELECT but not a virgin window; the unit must say so and release a cell only if it clears on B and C, each through a `holdout_lock.claim_read` made before any outcome (OPERATING-PLAN section 2: a number measured only over the grading window never promotes).

**QW1 (rank 1). Trigger-conditional outcome table at 1h to 1-day horizons.** Re-use the `desk_trigger_replay` detectors and the `base_rates` cost model: for each trigger kind (liquidity_sweep / level_break_break, atr_burst, momentum_burst) x symbol x side x horizon in {12, 48, 96, 288} 5m-bar holds (1h to 24h), the forward R net of the full cost stack, plus n, SE (weekly-cluster bootstrap) and the matched-random delta, with an explicit read_state per cell (`measured` / `insufficient_n` / `not_confirmed`). Effort revised to about 2-3 hours: it reuses `desk_trigger_geometry.py` (cells, Holm, controls, holdout_lock) with a wider cell list, CPU only, GitHub runner. Expected effect: see the CORRECTION in section 0: level_break gross edge is about zero at 4-8 h holds, so **my prior is that no cell survives the three-window rule; I state that now.** The read decides, and a negative table is still useful: it lets the desk cite a measured per-cell number for 'no'.

**QW2 (rank 2). Wire released cells into the packet as a new alternatives source.** `desk_scan_packet.py` gets a `conditional_base_rate` source keyed by the firing trigger kind, symbol, side, horizon; it appears only for cells with `read_state: confirmed` and carries n and the windows that confirmed it; otherwise the alternative stays the unconditional `base_rate` (or `not_priced`) and says why. Effort about 0.5 day after QW1; read-only packet content, advisory, Tier 1 (it adds no gate, changes no config; desk judgement stays the desk's). Expected effect: the 92 `not_priced` alternatives and the trigger-blind base-rates get a trigger-specific number where one is confirmed and a stated absence where not; a proposal needs a confirmed positive cell, so **proposals resume only if QW1 finds one**.

**QW3 (rank 3, about 2 hours). Coverage audit of the 424 labelled decisions against QW1's cells.** Read-only: for each decision's trigger kind, symbol and chosen horizon, which cell would have priced it, how many would have been `confirmed`, and how many `no_trade` rationales cite "negative net of cost" on a cell QW1 shows is negative at THAT horizon. Gives the manager the expected effect of QW2 before it is built, and corrects the `replayed` label use (section 1, outcomes row).

**QW4 (optional, about 1 hour, a data-collection start).** Archive the hourly packet's `system_book` and the economic-calendar block per bar so `near_signal` and `calendar` become reconstructable in future (nothing about them can be tested point-in-time today). No value for months; cheap now, impossible to backfill. Flagged as a candidate, not recommended ahead of QW1.

## 3. What waits for the reset (Wed 2026-12-09 18:00Z) and why

- **Forward replay past the recorded exit** (LTR-TABLE-CF-ENRICH items b and c: the move_tp pricing and the CF closed-trade population): a new harness mode and a new population; building it competes with the slow-ML order and has no effect on QW1/QW2.
- **A per-trigger 1m resolution table** (sweeps and wicks resolve below 5m): needs the 1m archive pull; heavy and not needed until QW1 shows a cell worth refining.
- **The add path itself (C)**: the harness action (section 4) is Tier 1 research and can start; anything that places a second order is Tier 3 and needs the operator.
- **Any trainer or Kaggle sweep** (the runnable floor shows both idle): the work above is CPU-light and fits the GitHub runner; there is no reason to wait on them.

## 4. C: a pre-registered unit spec, add to a winner vs hold

**Question.** On trades that are up at a review bar, does ADDING to the position beat HOLDING, net of the full cost stack, when the continuation evidence says the trade tends to keep going?

**Population and corpus.** The committed Stage-0 per-trade corpora in `comms/strategy_evidence/ltr_corpus/` (8 legs, 4,076 trades, 3,921 priced), the same population as RQ-20261206-5384-01/-08 so the result is comparable to the partial-close arms.

**Firing (pre-declared).** At the first closed bar where `open_r >= +1.0 R` AND the continuation signal holds, where the signal is P(new peak) >= 0.60 from `live_review_outcomes.continuation_stats` computed on the **other** calendar folds only (leave-one-fold-out over the corpus's 6 folds; a trade's own fold never prices itself). One firing per trade.

**Action (one arm).** Add 0.5 of the original risk at the open of the next bar; the add shares the trade's recorded exit (stop and target as the replay already models them) and pays its own fee, slippage and the funding for the remaining hold. Total risk after the add is 1.5 x the original; the unit reports R per ORIGINAL unit risk.

**Statistic.** Per trade, `book(add) - book(hold)` net of the full cost stack, paired by trade; weekly-cluster bootstrap; matched random control = the same add at a random bar of the same trade after it first reached +1.0 R (200 draws, same-cell).

**Rule (to be registered before any run).** PASS iff all of: (R1) mean delta >= +0.05 R per fired trade with 97.5% lower bound > 0 and n fired >= 100; (R2) beats 95% of the 200 random-add books; (R3) delta > 0 in >= 4 of 6 calendar folds; (R4) the book's max drawdown does not rise by more than 15% AND the worst single-trade R does not worsen by more than 0.5 R (adding risk must not buy its gain with tail); (L1) the result survives dropping the leg with the largest favourable contribution. FAIL if R1 or R4 fails at n >= 100 or R2 fails. INDETERMINATE if n < 100, carried by one leg, or no path priced. Held-out: SELECT the 0.60 threshold and +1.0 R trigger once, on the oldest half of the corpus, read the rest once; thresholds are not changed after any result. Advice-only: a PASS is a SCREEN pass (per-trade R books, not the real sizer) and a Tier 3 proposal input for the active-management class, never an apply.

**Build needed.** One new action (`add_to_winner`) in `scripts/research/ltr_action_trigger_s0.py` next to `partial_close` (that harness already replays the paths, the costs and the matched random books); the continuation block is reused unchanged. Effort about 0.5 day, CPU-light, runner. **Pre-mortem, stated now:** the likeliest outcome is FAIL on R4 or R1: the partial-close arms showed that the corpus's winners are not reliably continuing (RQ-20261206-5384-01 and RQ-20261113-ed2b-01 both failed their risk clauses, and the fixed-R banks lost 33 to 50 R on trend_donchian_eth_4h in RQ-20261205-e5b1-01), and an add doubles down on exactly the trades those reads call unreliable.

## 5. Recommendation to the manager

Start QW1 now (the only quick win that can change the answer), QW3 in parallel (2 hours, tells you what QW2 would buy), and author C's spec as a queued unit gated on `add_to_winner` (about 0.5 day) only if you want the active-management class tested before the reset. QW2 waits on QW1's read. Do not wire anything into the packet that has not cleared the three-window rule. Nothing here changes a gate, a config or an order path.

## 6. Caveats

- Section 1 numbers are copied from committed result rows (population named in each row); I did not re-run any unit.
- The three windows are public-data windows; a 2022-2024 SELECT window predates the regime the desk trades now, which is a reason a cell may not confirm, and a stated limitation.
- 5m detectors are evaluated on bar closes with entry at the next bar open, as in the live detector; wick-resolution effects below 5m are not modelled (that is the reset-dependent 1m item).

## 7. QW3 result (MEASURED 2026-12-06 ~11:30Z, `scripts/research/desk_decision_coverage.py` over `comms/desk/decisions.jsonl`, 423 decisions)

- **Coverable by a QW1 cell: 136 of 423 (32.2%)**: the trigger kind maps to a QW1 family (liquidity_sweep -> level_break_sweep 84, level_break -> level_break_break 40, atr_burst 52, momentum_burst 16) AND the symbol is one of the six USDT perps. **All 136 are `no_trade`.**
- **No QW1 family: 231 (54.6%)**: bar_close 204, near_signal 22, brief_condition 4, calendar_class 1. These are the hourly scan decisions priced from the unconditional base rate; QW1 cannot price them, and `near_signal` / `calendar` are not reconstructable point-in-time (QW4).
- Symbol outside the six perps or unresolved: 56 (equities, metals and decisions with no symbol in the alternatives or text; 36 unresolved).
- Alternatives priced from: base_rate 1,170, not_priced 93.
- Rationale themes by KEYWORD MATCH (a classification of text, not a measurement of the reason; my regex is broader than the manager's 12-06 read of about 120): negative-net-of-cost 243 (72 among the coverable), symbol-already-held 143 (58 among the coverable), prior-not-counted 6.

**What it means for QW2:** at most about a third of decisions could ever be priced by a trigger cell, and every one of them was a no_trade; a cell that is not CONFIRMED prices nothing. The other 55% (the hourly bar_close scans) are a different question (the unconditional base rate at 1h-1 day horizons, already priced, already negative net of cost per the d35c-01 and d7c3 reads).

## 8. THE OPERATOR'S GOAL (2026-12-06 ~11:20Z, verbatim, relayed by manager 06a) and the multi-timeframe audit

**Operator (verbatim):** *"more important than the frequency is knowing that the data and the prompt are structured correctly. If everything is structured correctly, then maybe we can do an even more than an hourly frequent scan on the VM to decide when there's evidence pushing to a desk scanner load, but it just needs to be with low latency so that as soon as we do recognize that there's a good opportunity, it gets sent ... it's less important to me that the desk lane itself be looking at every hour, and more important that we know how to trigger the desk when there's any potential ... high frequency checks on the VM for when it's worth opening a desk scan, and then that desk scan needs to have, on the one hand, structured data and prompts, but also a wide variety of options for how it can structure trades and not be limited to things that are going to obviously end up being no's. Otherwise, there's no point in having the desk scan at all."* And earlier: the scan desk should look at *"anything between 5 minutes and 1 day long bars ... so that it can structure trades at different time frames"*, and *"make sure that the structure and the prompt and the data that it's being given are correct, not just the frequency."*

### 8.1 Audit: what the packet and prompt support for multiple timeframes (MEASURED from files on `origin/main` ~11:50Z unless marked)

| item | finding | source |
|---|---|---|
| packet history timeframes | base-rate rows on **1h** (horizons 1/4/12/48 bars), **4h** (3/6/12/30) and **1d** (1/2/5) only; `TF_SECONDS` already knows 5m/15m/30m/2h but no row is built on them for the hourly scan | `scripts/ops/desk_scan_packet.py` L80-89 (`DEFAULT_HORIZONS`, `EXTRA_TIMEFRAMES`); the manager's DP-20261206T1001Z read: 902 rows, 41 symbols |
| TRIGGERED packet horizons | **3/6/12 bars of 5m = 15 min to 1 h** only, commented 'the short-hold cap' | `config/desk_triggers.yaml` L26-27 |
| why that is a structural no | at 5m the round trip costs a median 0.155 R even at SL 3-4 ATR and about 0.5-0.6 R at SL 1.5 ATR / 12 bars (d35c-02 / d7c3 headers), and the row's `mean_r` is a RANDOM entry's net R, so **every candidate priced on a triggered packet is net-negative by construction**, and `desk_auto_skip` then (correctly, by its rule) auto-writes `no_trade` without a wake | `src/runtime/desk_auto_skip.py` (REASON 'all rows negative net of cost'; TRIGGER_REASON 'no trigger-symbol row at the trigger timeframe is net-positive') |
| evidence the desk is told to price against | DESK-BRIEF rule 2: 'Price against the base rate, at the horizon you will actually hold ... `mean_r` is what a random entry earned net of cost'. There is **no setup-conditional source**; the only conditional-ish block is `history.geometry_prior` (1d only, stop 1.5 / TP 2.0 ATR, 5-day horizon), which the operator ruled (12-04) is not EV evidence ('prior not counted', 63 rationales) | `.claude/skills/trading-desk/DESK-BRIEF.md` L26-38; the manager's measured theme counts |
| recent bars per timeframe | the universe row carries `last_close`, `atr`, `htf_trend`, `swing` and `history.today_so_far` (move vs prior 1d close in 1d ATR); **no recent OHLC bars per timeframe**, so the desk cannot see the shape of a 15m/2h structure it is asked to trade | DESK-BRIEF L23-28 |
| the structure the desk may propose | `proposal` takes `horizon_bars` on the universe timeframe and an optional `max_hold_min` with **no upper cap**; entry `market`/`limit`/`stop`; the desk picks SL/TP itself and the packet prices only the horizon row, **not the geometry** (a wide stop, a trail, a structure stop get no price) | DESK-BRIEF L39-47, L72-77 |
| prompt wording | the wake prompt is neutral on horizon; the bias is in the DATA (what is priced) and in the packet comment 'short-hold cap' (stale: the live lane has no max-hold cap now). INFERRED, not proven: with only 15 min-1 h priced on trigger wakes and 1h-2d on scans, a desk told 'choose the hold the thesis needs' can only ever find a priced row at those horizons | SKILL L137-146; DESK-BRIEF L39 |
| packet size | RELAYED: 296 KB today. 15m/30m/2h rows for **all 41 symbols** would roughly double the history block; **for the six tradable perps only** it is 6 symbols x 2 sides x 4 horizons x 3 timeframes = 144 rows (about +15-25 KB, ESTIMATED at about 100-170 bytes per row, not measured) | |

**Reading (the answer to 'the data and the prompt are structured correctly'):** they are not, in a specific way. The desk is asked to find a positive trade, is shown only random-entry base rates at horizons where cost exceeds the move, and has no conditional evidence or geometry prices to choose among. The gap is evidence and menu, not frequency.

### 8.2 The three pieces: NOW vs AFTER RESET (Tier and dependency on QW1's verdict)

Convention: NOW = within about 1 lane-day at the slow pace, CPU only, GitHub runner or offline. AFTER = needs the 12-09 18:00Z reset (usage) or a Tier 2 operator OK, stated per row. **Nothing below is built.**

**(1) EVIDENCE-WAKE (the VM scores a menu of candidate structures every 5 m against confirmed tables and wakes the desk within one bar when any candidate's expected net R > theta).**
- What exists: `desk_event_trigger.py` runs on 5m closed bars for six perps, `wake_score` (theta_net_r 0.0, canary every 20) via `desk_auto_skip`; it scores **unconditional** rows. Architecture right, evidence wrong.
- NOW (Tier 1, offline, about 0.5 day): (a) a **cell-file contract**: `comms/desk/conditional_cells.json` (schema: trigger kind, symbol, side, horizon bars, SL/TP geometry, n, absolute net R, CI, windows that confirmed it, provenance); an EMPTY file is valid and changes nothing; (b) an offline **wake simulator** that replays `desk_trigger_replay` detectors over the last year and reports, per candidate cell set, how many wakes per day the theta rule would have produced and the hit rate of those wakes net of cost, so the wake rate is MEASURED before anyone turns it on. Neither touches the VM.
- AFTER (Tier 2, operator OK; runtime change in the wake path): make `desk_auto_skip.prepare` read the cell file and score a trigger packet against it. Depends on **QW1 confirming at least one cell**; with none, the correct behaviour is the current one (skip) and nothing is built.
- LATENCY: not measured by me. The hops exist (`scripts/ops/desk_latency_hops.py --last N`: judged, pickup, package, submit, fill, journal) but cover proposal to fill; **bar close to wake marker is unmeasured**. First NOW item: run `--last` over the 26 proposals and read the receipt timestamps (`comms/desk/consumed.jsonl`, `desk_wake_marker`) for bar-close-to-marker, then state the number. Floor: one 5m bar close plus the scorer's pass time plus the manager spawn.

**(2) STRUCTURED PACKET + PROMPT (candidate menu with each option's evidence across 5m-1d; the prompt asks the desk to choose and structure among them).**
- NOW (Tier 1, `desk_scan_packet.py` is a script; a packet or brief edit changes `skill_sha`, recorded, no Stage 0 re-run per SKILL section 7; **the manager decides because the scan desk can trade real money on `DESK-SCAN-RM-ROUTE`**): (a) rows on **15m, 30m, 2h** for the six tradable perps only (about +15-25 KB), same cost model; (b) a `candidate_menu` block built from existing machinery: for each of the six perps x side x horizon x geometry (SL k in {1.5, 3, 4} x TP 2k, time stop), the **unconditional** net R from `base_rates` generalised to the d35c geometry, plus the QW1 cell rows when any are CONFIRMED (empty block otherwise, with its read_state); (c) **recent bars** (last 12 closed bars per timeframe 15m/1h/4h) for the symbols that fired, so a structure can be seen; (d) one prompt line: *price a structure at ANY horizon from 5 m to 1 d from the menu; `no_trade` only when no menu row and no thesis-specific evidence is positive*, and correct the stale 'short-hold cap' comment in `desk_triggers.yaml`.
- AFTER: anything that raises packet size past what a wake can read at the measured $/wake (the cost lines in SKILL section 6b), the full 41-symbol multi-timeframe rows, and an evidence-conditioned prompt that changes WHICH menu rows are shown per wake (needs QW1).
- HONEST CAVEAT: (b) will show most structures as net-negative, because they are (section 0 and d35c-02). A menu that is 'not limited to things that are obviously no' needs rows where gross edge exceeds cost, and today none is demonstrated; it is QW1 (and the families it does not yet cover) that decides whether the menu can ever contain a yes.

**(3) WIDE OPTION MENU (which geometries and horizons already have harness support; which need building).**
| structure | harness support today | status |
|---|---|---|
| trigger-fired entry, SL 1.5 ATR / TP 3 / 12 bars | `desk_trigger_replay.py` (d7c3) | measured, all FAIL |
| SL 3-4 ATR / TP 2k / 48-96 bars (level_break) | `desk_trigger_geometry.py` (d35c-02) | measured, all FAIL (gross about 0) |
| SL 3-4 / h 48-96-288, atr_burst, momentum_burst, both side rules | `desk_trigger_table.py` (QW1, PR 32091) | built, unrun |
| market vs limit/stop entry with offset, good_till | `desk_gen_replay_driver` GEOM (`etype`, `offset_atr`, `good_till`); fill model `ml_entry_limit_fillmodel.py` | limit 0.5 ATR for ml_entry measured FAIL (6602-03); not for desk triggers |
| open-trade management: hold / tighten / close / partial / continuation | `live_review_outcomes.py` | built; move_tp not priced (needs forward replay, after reset) |
| open-trade actions as arms: partial_close, tp_pull_in, sl_to_structure, tighten_be, add_to_winner | `ltr_action_trigger_s0.py` | built (add_to_winner PR 32097, unrun) |
| trailing / giveback-stop entries as structures | none for NEW entries | needs building (about 1 day, after QW1) |
| structure SL/TP (swing-based) for NEW entries | `structure_level` exists only inside the open-trade action | needs a small port (about 0.5 day) |
| time-of-day / session structures | `edge_movement_capture.py` session grid for the legs | not wired to the desk |
- NOW: wire what is built into the menu's `geometry` axis (item 2b) and run QW1; nothing new to build before QW1's verdict. AFTER RESET: the trailing and structure-stop entry structures, the 1m resolution table, move_tp forward replay (LTR-TABLE-CF-ENRICH b/c).

### 8.3 Order of work I propose (pending the manager's decision)
1. QW1 runs (PR 32091); QW3 done (PR 32094); C runs (PR 32097). 2. NOW offline: the cell-file contract + wake simulator + the bar-close-to-marker latency read (0.5-1 day, Tier 1). 3. Manager decides on packet/prompt edits (2a-2d) because the desk can trade real money. 4. Everything that changes the VM wake path or the live desk waits for QW1's verdict and a Tier 2 OK.
