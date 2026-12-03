# Why the scan desk has proposed nothing since 2026-11-20 (DESK-SCAN-ZERO-PROPOSALS-DIAG)

Doc status: live · measured 2026-12-03 ~18:30-19:30Z by lane DESK-SCAN-ZERO-PROPOSALS-DIAG (session_01AFoLuMRT6g7jzETxJqmpgK), dispatched by Manager Session 2026-12-03c · Tier 1 (diagnosis and design; no live, config, brief or roster change).

Gates this adds or changes: none.

## The question

Operator, 2026-12-03 ~18:10Z (verbatim): *"it seems a little strange that it wouldn't have found anything across any symbols. So I think we might need to like, I just want to understand why exactly, and like we need to make sure that it's optimized and can actually trade well."*

## Short answer

Four causes stack up. Only the first explains why the count is exactly **zero**:

1. **The desk's only positive evidence is a row it is told to distrust, so whether it trades depends on how each wake reads the row, not on the data.** From 11-20 every wake read the same kind of row as "drift, not timing". Before 11-20, the same brief, prompt and model, given the same inputs, proposed on 31% of scan wakes. The inputs did not change; the call did.
2. **About 70% of scheduled scan wakes never ran** (no session was spawned), so there were only 24 scan decisions in 14 days.
3. **Every 5m/15m event packet is negative by construction.** R = 1 × ATR of a 5m or 15m bar, and the round trip costs 0.42-0.62 R. This drives most of today's "18 decisions, all no_trade": 16 of today's 22 rows are event or area wakes.
4. **Since 12-02/03, two more pushes toward no_trade.** The shadow lane, which produced 12 of the 32 historical proposals, no longer exists for any desk symbol (#31015). The 12-03 wake prompt adds "when in doubt, no_trade".

The market did not cause it. On the measured inputs, the packets after 11-20 offered at least as many candidates as before.

## Data and populations

| source | population | read |
|---|---|---|
| `comms/desk/decisions.jsonl` @ `origin/desk/decisions` (GitHub contents API, 2026-12-03 ~18:35Z) | 280 rows, judged 2026-10-26T13:50Z .. 2026-12-03T18:26Z | MEASURED |
| 1h scan packets `comms/desk/packets/<packet_id>.json` @ `desk/decisions` | the 101 1h packets that have a decision row, 2026-10-31 .. 2026-12-03 | MEASURED |
| event/area packets @ `desk/decisions` | the 16 5m/15m packets with a row, 2026-12-02 .. 12-03 (116 history rows) | MEASURED |
| `comms/desk/outcomes.jsonl` @ `main` | 275 outcomes: 26 `replayed`, 249 `not_computable` | MEASURED |
| ops-flags PR comments #17895 and #31148 (since 2026-11-19) | 78 distinct `desk-wake ... scan-1h` markers | MEASURED |
| wake sessions (`get_session`, `list_events`) | 3 wakes sampled: 11-19 12:00Z, 12-02 20:00Z, 12-03 00:00Z | MEASURED (n = 3) |
| 1h candles `GET /api/bot/candles` (VM, public route) | 6 USDT perps, 1000 bars from 2026-10-22 | MEASURED inputs; the counterfactual in § 3 is ESTIMATED |
| git history of `.claude/skills/trading-desk/`, `config/desk_triggers.yaml`, `config/desk_areas.yaml`, `scripts/ops/desk_scan_packet.py` (GitHub commits API) | 2026-11-01 .. 12-03 | MEASURED |

## 1. What the record shows

| period | 1h scan rows | propose_entry | rate |
|---|---|---|---|
| 10-26 .. 11-19 | 165 | 32 | 19.4% |
| 10-31 04Z .. 11-19 (brief sha `ee7e37cba2`) | 74 | 22 | 29.7% |
| 11-12 .. 11-19 | 49 | 15 | 30.6% |
| **11-20 .. 12-03** | **25** | **0** | **0%** |

- **No event wake has ever proposed.** 89 event-triggered rows (atr_burst 32, liquidity_sweep 33, level_break 15, momentum_burst 9), 0 proposals. All 32 proposals came from 1h scans. MEASURED.
- **Every non-probe proposal was priced on a positive base-rate row and traded with it.** 29 non-probe proposals; the row priced for each had mean_r +0.115 to +1.89 R; 26 of the 29 were shorts. The other 3 are the 10-27/10-29 mechanics probes (`anecdote`, negative rows). MEASURED.
- **Lanes:** 20 live-lane (17 non-probe) and 12 shadow-lane proposals (SLV 5, USO 3, IEF, GDX, IAUM, QLD). MEASURED.
- **Outcomes:** 26 proposals replayed, mean **+0.47 R** net (sd 1.27, 58% win). Clustered by day: 13 days, mean +0.47, se 0.33, so t ≈ 1.4. The 17 live crypto replays averaged +0.46 R. MEASURED. This is not edge evidence: same-day clusters, nearly all shorts on a falling tape, and the window that chose them (OPERATING-PLAN § 2, "a number measured only over the grading window never promotes").
- Chance does not explain 0 of 25 at a 30.6% rate: P = 0.69^25 ≈ 1.1e-4 with wakes treated as independent. By day: 7 of 8 days had a proposal before 11-20, 0 of 7 after. MEASURED rates; the independence is an assumption.

## 2. The causes, one by one

### C1. An undecidable call on a drift row (manager's H1 + H3). Share of blame for "zero": ~55%. MEASURED mechanism; the trigger of the 11-20 flip is UNVERIFIED.

**The packet carries no evidence that can settle the call.** `history.rows` are unconditional random-entry base rates: per symbol × side × horizon, over the trailing **999** closed 1h bars, net of the full cost stack. `base_rates` nominally looks back 3,000 bars, but the live builder reads `/api/bot/candles?limit=1000`, so the row covers about 41 days (MEASURED: n = 984 / 973 / 937 at h = 1 / 12 / 48 on every live packet; the 12-03 18:26Z rationale's "3000-bar window" is wrong). Nothing else in the packet is conditioned on a setup:
- `ml: []` in **101 of 101** 1h packets. The builder writes `_missing_block("ml", "served heads are not read by the scan builder yet")` (`scripts/ops/desk_scan_packet.py:450`).
- `near_signals_read_state: could_not_look` in **101 of 101**, so every proposal's novelty is `unverifiable`.
- `funding`, `spread`, `calendar` and `regime_cell` are `could_not_look` for every crypto symbol (`meta.missing_inputs`).

The brief's live lane (DESK-BRIEF § 3 step 2) says: price the hold on its row, then "argue why **this** timing beats that row" from `swing`, `htf_trend` and `session`. The only positive rows are 12- and 48-bar shorts. In 150 crypto symbol-packets after 11-20, **100%** of the 12-bar short rows were positive (mean +0.33 R), and every long row was negative. The brief's shadow-lane text calls those rows drift ("the judged-1 replay found drift, not timing", PR #20626). So each wake either argues structure past a drift row or passes, and the packet has no data to tell it which is right.

**The inputs did not change at 11-20; the reading did.** Crypto 12-bar short rows, 11-12..11-19 vs 11-20..12-03 (MEASURED from the packets):

| read | before (294 symbol-packets) | after (150) |
|---|---|---|
| mean 12-bar short row | +0.343 R | +0.330 R |
| share of those rows > 0 | 98% | 100% |
| share not already held short by a strategy | 39% | 55% |
| median distance to swing high (ATR) | 2.20 | 2.11 |
| share within 0.6 ATR of the swing high (a "fade" location) | 8% | 9% |
| htf_trend chop / transitional / trending | 131 / 34 / 123 | 60 / 40 / 50 |

Across all open universe rows, by a "good-geometry" proxy (a positive 12-bar row, not held by a strategy, ≤ 0.6 ATR from the swing extreme on the entry side, ≥ 1.5 ATR of room to the other), 16% of packets had such a candidate before 11-20 and **44%** after. The market offered more, not less.

**Brief, prompt and model were all the same.** Brief blob `ee7e37cba2` covered 10-31 04Z through 11-26 20Z: 22 proposals before 11-20 and 0 after, on the same text. The wake prompt is word for word the same on 11-19 12:00Z and 12-02 20:00Z. Both wakes served `claude-sonnet-5-5`. MEASURED (n = 3 sessions).

What did differ: the after-11-20 rationales call the positive rows "drift" (24 of 25 1h no_trade rows; a keyword count). Before 11-20, all 29 non-probe proposals carried a structure word (swing / range / fade / support / resistance) in their thesis or rationale, e.g. "price pressed against the recent 1h swing high; fade it toward the range low". Before-11-20 no_trade rows cited drift too, so the reading existed throughout; what changed is that no after-11-20 wake argued past it. The Claude Code container version changed (2.1.328 on 11-19, 2.1.335 on 12-03). Checked and ruled out (manager's follow-up, 2026-12-03 ~19:00Z): `near_signals_read_state: could_not_look` and `ml: []` hold in all 101 packets from 10-31, both before and after 11-20, so neither started or worsened then. Wakes are started by the manager's `create_session` per marker, not by a stored scheduled task, so there is no trigger prompt history to diff; the two sampled prompts (11-19, 12-02) are identical. Whether the container version, or sampling, tipped the reading is **UNVERIFIED**, and this record does not claim a trigger. The design flaw is MEASURED either way: a call with no evidence to decide it flips with the reading, and from 11-20 the reading flipped to 0.

**Was passing right?** On the desk's own window, a close-to-close 12-bar short taken on every crypto symbol with a positive 12-bar short row, net of that row's `mean_cost_r` (ESTIMATED: no brackets, overlapping windows, the grading window, cannot promote):

| period | all such shorts | not system-held | by-day mean (se) |
|---|---|---|---|
| 10-31 .. 11-19 | +0.60 R (n 398) | +0.85 R (n 146) | +0.32 (0.40), 13 days |
| 11-20 .. 12-03 | +0.86 R (n 132) | +0.34 R (n 79) | +1.60 (1.31), 7 days |

On this one falling tape, the passes probably forwent positive R, but no figure clears its own clustered noise. Whether drift persists is exactly the question that needs disjoint data: unit RQ-20261203-d35c-01 (§ 4).

### C2. Missed wakes (manager's H5). Share: ~25% (volume, not the zero). MEASURED.

At `scan_wake_every_h: 4` there are about **83** scheduled scan bars from 11-20 00Z to 12-03 18Z; **24** got a row (71% missed).
- **48 of 72 posted markers (67%) had no session.** All 6 per day on 11-21..11-24 and 12-01, 5 of 6 on 11-20, 11-25 and 12-02, and 3 of 8 on 12-03 (the 12/14/16Z wakes the manager names). The manager spawns wakes, so these are manager-side; the W48 desk plan attributes 11-20..11-25 to a throttled manager handling real-money reviews only.
- **About 11 bars had no marker at all** (11-27 after 08Z, 11-28, 11-29). The cause, poster down or `scan_wake_min_move_atr: 0.5` → `skipped_nothing_new`, is UNVERIFIED: read the receipt states on the VM.
- At the 11-12..11-19 rate, the 59 missing decisions would have carried about 18 proposals. They do not explain the zero: the 24 wakes that ran made none.

### C3. 5m/15m event and area packets are negative by construction (manager's H2). Share: ~15% (73% of today's 22 rows). MEASURED.

The 16 event/area packets of 12-02..12-03 (116 history rows):

| timeframe × horizon | rows | median cost (R) | median mean_r | share > 0 |
|---|---|---|---|---|
| 5m × 3 / 6 / 12 bars | 20 each | 0.62 | −0.60 | 0% |
| 15m × 2 / 4 / 8 / 26 bars | 14 each | 0.42 | −0.42 to −0.60 | 0-14% |

The cost in R does not shrink with the hold: R is fixed at 1 × ATR of the *entry* bar, while a 12-bar hold moves about √12 ≈ 3.5 ATR. A 1-ATR unit is stopped almost every time, so mean_r ≈ −cost. For comparison, 1h crypto rows cost a median 0.18-0.26 R. The trigger replay already measured this offline (row DESK-ENTRY-REVIEW-REDESIGN; RQ-20261119-d7c3-01..04, DEV 2025-11-01..2026-09-15): every family is negative in absolute net R (best −0.45 R/trade vs a random baseline of −0.53). The three level-break cells do beat random by +0.057..+0.088 R (Holm-significant), but that is less negative, not profit. These wakes cannot produce a proposal under the brief, and the desk correctly passes.

Side finding, resolved (MEASURED by DESK-OPS-W49, ops read OPS-20261203T184435Z-exec-0beae9, relayed by the manager): `config/desk_triggers.yaml` on `main` marks atr_burst / momentum_burst / level_break `wake: false` (operator D8, #27048, 2026-11-19), yet 9 crypto event wakes ran on 12-02/03. The VM overlay `config/desk_triggers.yaml` (written 2026-12-02 23:35Z) sets `wake: __delete__` on those three detectors, plus `scan_wake_every_h: 2` and `max_per_day: 8`. The field-level merge deletes the key, and `src/runtime/desk_event_trigger.py:505` reads a missing `wake` as true, so the overlay re-enabled the label-only detectors. A git-sync reset window can flip the effective value (row VM-OVERLAY-RESET-WINDOW, owned by the manager). Whether re-enabling was intended is the manager's question; the d7c3 result has not changed.

### C4. Since 12-02: no shadow lane and a stricter prompt (manager's H4). Share: ~5% of the window, larger going forward. MEASURED.

- #31015 / #31018 (12-02 23:26Z) put the expanded universe into `claude_desk.symbols`, so every desk symbol is live lane. The shadow-lane rule ("propose when a row with n ≥ n_floor has mean_r > 0") produced **12 of 32 proposals (37.5%)**. It no longer applies to any desk symbol.
- The 12-03 wake prompt adds a paragraph that is in no repo file: Manager Session 2026-12-02c (session_01AFoLuMkbmWq1xxUSCDkuZy) appended it to its `create_session` prompt, seen verbatim in desk-wake session_01AFoLuLs2Ca4kC3Usbfga5Z (2026-12-03T00:00Z), and later wakes carry it forward. It reads: *"hold yourself to the brief's evidence bar strictly; when in doubt, no_trade."* That bar is stricter than the brief, which says no_trade "is a real answer, not the default". It affects only the 6 scan wakes of 12-03, but it is a de facto gate, so it falls under the "No new gates" rule.

### Hypotheses tested, summarised

| # | manager's hypothesis | verdict |
|---|---|---|
| H1 | the only evidence is unconditional base rates | **confirmed**, plus ML and near-signals are never read (101 of 101) |
| H2 | 5m/15m R units make every row negative | **confirmed** (0/60 5m rows positive; trigger replay agrees offline) |
| H3 | positive 12/48-bar short rows dismissed as drift | **confirmed as the proximate reason** (24 of 25 rationales); the inputs were unchanged |
| H4 | #31015 removed the shadow-lane path | **confirmed from 12-02**; does not explain 11-20..12-02 (shadow-lane symbols proposed nothing then either) |
| H5 | missed wakes | **confirmed**: 48 of 72 markers (67%) unspawned plus about 11 bars with no marker |
| — | market regime changed | **falsified** on the measured inputs (table in C1) |
| — | brief, prompt or model changed at 11-20 | **falsified** for brief and model; prompt identical in both sampled wakes |

## 3. Redesign, ranked by expected net R per decision

Each figure is ESTIMATED: a planning stand-in, not a measurement. Every lever that would change what trades is behind a pre-registered unit (§ 4) and changes nothing until that unit passes.

| rank | lever | expected effect | what it needs |
|---|---|---|---|
| 1 | **Give the desk a measured answer to "is this drift tradable?"** Test whether the packet's own positive base-rate row, alone and with the location filter the desk actually argues (near the swing extreme, room to the other side), predicts the next 12/48 bars net of cost on disjoint data | if it passes: about +0.1..+0.3 R per scan decision on the ~30-45% of packets with a qualifying row; P(pass) about 0.25 → EV about +0.03..+0.08 R per decision. On a PASS the brief can admit the row as evidence; on a FAIL the brief stops showing it as a candidate. Either way the call stops flipping | unit **RQ-20261203-d35c-01** (4 cells, Holm) + harness |
| 2 | **Hold-scaled geometry for 5m triggers**: a wider stop (3-4 × ATR5m) and a longer hold (4-8 h), so cost falls under about 0.2 R, on the three level-break cells that do beat random | P(pass) about 0.1-0.15; on a pass, about +0.05..+0.15 R per firing | unit **RQ-20261203-d35c-02** (12 cells, Holm), out-of-sample against the d7c3 DEV + harness |
| 3 | **Stop waking a fresh session on packets that cannot produce a proposal** (5m/15m event/area wakes whose every row is negative), until #2 passes | 0 R per decision; saves about $0.3-0.6 per wake and removes 73% of today's no_trade noise; the in-trade notes those wakes write belong to the live review | Tier-2 config, **operator decision**: Q5 of 12-02 said area wakes are uncapped. Propose, do not apply |
| 4 | **Spawn reliability**: every posted marker gets a wake (DESK-V1-SPAWN) | 0 R per decision, about 3× decisions | existing row DESK-V1-SPAWN; the manager says the cap is removed (verify on the next 6 markers) |
| 5 | **Read the served ML heads into the packet** (`ml[]`, 0 of 101 today) | small per decision: ML legs already trade their own signals, so a desk copy is a duplicate. Value as a veto/confirmation is unmeasured | build row; measure as an overlay arm once #1's harness exists |
| 6 | **Drop "when in doubt, no_trade" from the wake prompt** | restores the brief's own bar | manager prompt edit (not a brief edit); arguably required by "No new gates" |

**Not recommended:** relaxing the drift rule in the brief before unit #1 runs, or re-admitting the shadow-lane "mean_r > 0 ⇒ propose" rule for real-money symbols. Both would trade the grading-window figure in § 2 C1, which cannot promote.

## 4. Pre-registered units (landed in ONE Tier-1 PR, held for the manager; `status: blocked` until their harness lands)

- **RQ-20261203-d35c-01**: DESK DRIFT PERSISTENCE. 1h bars, 6 USDT perps, 4-hourly cutoffs. Arms: A1 = trade the side whose live (999-bar) h-bar base-rate row (computed exactly as `desk_scan_packet.base_rates`) has mean_r > 0 and n ≥ 100; A2 = A1 plus the location filter. Horizons 12 and 48. Outcome: realised forward h-bar net R in the row's own R unit. **PASS** iff absolute mean ≥ +0.10 R (h = 12) / ≥ +0.20 R (h = 48), with the weekly-cluster one-sided lower bound > 0 at 0.05/4 (Holm, 4 cells), on n ≥ 100 non-overlapping decisions, the controls holding, and a confirming out-of-time read on 2026-09-16..2026-10-25. DEV 2021-07-01..2026-09-15 is disjoint from the desk's 10-26..12-03 window, which chose the hypothesis, and that window is never read.
- **RQ-20261203-d35c-02**: DESK 5m TRIGGER, COST-AWARE GEOMETRY. Families level_break_break (fade, continuation) and level_break_sweep (fade), the three cells with a Holm-significant relative edge in d7c3. SL 3 or 4 × ATR14(5m), TP 2 × SL, time stop 48 or 96 bars. **PASS** iff absolute mean net R ≥ +0.10 R AND S3 ≥ +0.05 R AND the Holm (m = 12) weekly-cluster lower bound > 0, with median cost ≤ 0.20 R, n ≥ 100 firings and the controls holding. DEV = 2024-11-01..2025-10-25 (the d7c3 holdout, unread because d7c3 failed), so the cells are chosen on d7c3 DEV and tested on disjoint data; confirmation on 2026-09-16..2026-11-30.

Both harnesses landed in PR #31311 (head bb72705022), and both units are `queued` (work row DESK-SCAN-REDESIGN-HARNESSES). Two registration corrections were made before any runner run and are disclosed in the unit headers: (a) the d35c-01 row window is 999 bars (the live read), not 3,000; (b) the d35c-02 random baseline excludes cutoffs within 12 bars of a firing (as d7c3), because "> h bars" left no cutoff at all (40,378 level_break_break firings in DEV, n = 0 on a timing run).

### First read of d35c-01 (local DEV-only run, 2026-12-03 ~19:40Z, made to time the harness; no OOT read; the runner run is the record)

MEASURED on 4-hourly cutoffs 2021-07-01..2026-09-15, six USDT perps; weekly-cluster bootstrap over about 272 weeks. All controls held: the prefix rows matched `base_rates` on 72 spot rows and on truncated history.

| cell | decisions (non-overlapping) | mean net R | se | random side | time-shuffled | registered verdict |
|---|---|---|---|---|---|---|
| A1-h12 | 41,792 (14,172) | **−0.137** | 0.039 | −0.150 | −0.150 | INDETERMINATE (MDE 0.121 > 0.10) |
| A1-h48 | 59,645 (5,162) | **−0.270** | 0.138 | −0.216 | −0.211 | INDETERMINATE (MDE 0.43 > 0.20) |
| A2-h12 | 3,966 (2,928) | **−0.173** | 0.074 | −0.147 | −0.172 | INDETERMINATE (MDE 0.23) |
| A2-h48 | 5,656 (2,601) | **−0.409** | 0.175 | −0.203 | −0.232 | INDETERMINATE (MDE 0.54) |

The registered verdict is INDETERMINATE: the cluster MDE clause trips, because crypto co-moves inside a week. The direction is not in doubt, though. Every point estimate is negative, and A1-h12's one-sided p of a positive mean is 0.9997. Following the positive drift row earns about the cost of the trade, no better than a random side; at the "fade" location (A2) it is worse. **On five years of disjoint data, the desk's "drift, not timing" reading is right**: the row is not a timing signal, and the 2026-11 positive figures (§ 2 C1) were the trailing window, not a forecast. Consequence for the redesign: rank 1 delivers its FAIL-side action. The brief should stop presenting positive drift rows as candidates; a proposal-generation path must come from conditional evidence (d35c-02, ML heads), not from the unconditional row.

## 5. Not verified here

- What tipped the reading at 11-20 (sampling, the container/harness version, or something unseen); 3 sessions were sampled.
- The 11 scan bars with no marker (11-27..11-29): poster down or `skipped_nothing_new`.
- Why crypto detectors marked `wake: false` on `main` woke on 12-02/03.
- The § 2 C1 counterfactual is close-to-close with no brackets: ESTIMATED, grading window only.

## 6. Graded results of the three registered units (runner runs, 2026-12-03)

All three were run by `research-script-run.yml` on `main` after the harnesses merged (#31311 3b9630b1e9, #31337 6a807a7ea6). MEASURED. No OOT window was read, because no cell passed DEV.

| unit | run | verdict | what it measured (DEV) |
|---|---|---|---|
| **d35c-01** drift persistence (1h, 6 perps, 2021-07..2026-09-15) | 47197550430 | **INDETERMINATE** (registered cluster-MDE clause) | every cell negative: A1-h12 −0.137 R (se 0.039, n 41,792), A1-h48 −0.270, A2 −0.173 / −0.409; random side −0.15 / −0.22; all controls held |
| **d35c-02** 5m level-break, cost-aware geometry (DEV 2024-11..2025-10) | 47197554666 | **FAIL** (NOT_CLEARED / INDETERMINATE per cell, no pass) | all 12 cells negative in absolute net R, **−0.13 to −0.20 R** per firing (n 38,024-40,378), even with median cost cut to 0.12-0.16 R; S3 ≤ +0.026 R vs the +0.05 bar (the d7c3 relative edge of +0.06..+0.09 R does not survive longer holds); controls held, no lookahead |
| **d35c-03** macro geometry-prior walk-forward (daily, 18 symbols, weekly cutoffs 2021-07..2026-09-15) | 47207099985 | **INDETERMINATE** (control failed: calibration slope) | the prior's +EV picks lost **−0.036 R** (h5, se 0.018, n 3,197) and **−0.056 R** (h10, se 0.023, n 3,219) per decision, both one-sided significantly below 0 (p 0.98 / 0.99) and below the random side (−0.023 / −0.034); the **calibration slope of realised on predicted EV is NEGATIVE** (−0.28 / −0.17): the higher the prior rates a trade, the worse it does. By symbol (h5): GLD +0.12, USO +0.06 … SLV −0.11, SPY −0.10, ADA −0.13 (each n 124-230, noise-level) |

**What this settles.**
1. None of the three candidate evidence sources for the scan desk is a tradable signal on disjoint data: the unconditional 1h row (d35c-01), 5m event triggers at any tested geometry (d35c-02), and the macro desk's in-sample geometry prior (d35c-03).
2. **d35c-03 matters beyond the scan desk.** The macro desk's live release rule (expected net R > 0, #31216, mandate MD-MACRO-BRIEF-ENTRY) rests on this kind of prior plus a judgement overlay. Walked forward, the prior's EV is **anti-calibrated**. ARM A's real-money releases today (SLV/GLD/XLU, PR #31333) were priced on it: SLV −0.11 / −0.18 R and XLU −0.02 / −0.06 R per decision, GLD +0.12 / +0.10 R (noise-level). This is a flag for the manager and the operator (Tier 3, not this lane's call). The macro desk's **judgement** (catalysts, consensus gaps, the overlay) is not what was tested. Only the numeric prior was, and that prior should not be read as an EV estimate.
3. **Merged-desk build (DESK-MERGED-SETUP-BUILD, operator "Merge + prove (Recommended)").** The "prove" half came back negative for the prior. Under the unit's fail_action, the merged desk does not price real-money multi-day holds on the geometry prior. The build can still deliver the plumbing (multi-timeframe rows, ML and near-signals in the packet, today-so-far, cadence). What it can trade on now has to come from evidence that has passed: the served ML heads, which carry their own Stage-0 evidence (live ml_entry v1 is n 103, −0.31 R), or the strategies' near-signals.
4. **Plain answer to the operator's question.** The scan desk found nothing because, on everything tested, there was nothing in its evidence to find. The desk's restraint was correct. Making it "trade well" requires new conditional evidence that passes a pre-registered test, not loosening its bar.
