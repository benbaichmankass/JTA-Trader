---
name: live-trade-review
description: The binding procedure for reviewing OPEN order packages against the market in real time. Mechanics first, then make the BEST TRADING DECISION NOW (operator 2026-10-27; not fidelity to the strategy), with every option priced from the leg's own Stage-0 history by scripts/research/live_review_outcomes.py as evidence, then overlay what the backtest could not see, then record ONE package-level recommendation per package in comms/live_review/reviews.jsonl. Each account carrying the package gets its own would-apply / refused / unknown read. The review works at the ORDER-PACKAGE level and never does per-account risk management. Scope: every account, paper included (operator 2026-10-26 "All accounts now", superseding Q2's paper record-only rule under MD-TRADE-DESK). Pings (Q3): applies and asks only. Use when the manager dispatches a live-review lane, when the LTR-4 routine spawns a reviewer, or the operator says "review the open trades", "/live-trade-review", "should we tighten X". NOT for closed-trade grading (/performance-review), NOT for designing exit rules (exit-refinement), and NOT itself an apply path (applies go through scripts/ops/live_review_apply.py under MD-TRADE-DESK, the one trade-desk mandate (this review is the desk's in-trade function; MD-LIVE-TIGHTEN-SL is its superseded alias for a tighten), since 2026-10-26; a thin LTR-0 cell is decided by the reviewer's judgement, basis judgement).
---

> **Doc status:** `live` · category `instruction` · last verified `2026-10-26` · registered in [`docs/DOCUMENT-INDEX.md`](../../../docs/DOCUMENT-INDEX.md)

> **The research loop (binding, 2026-11-01):** [`docs/plans/OPERATING-PLAN-2026-09-21.md`](../../../docs/plans/OPERATING-PLAN-2026-09-21.md) § 2 "What does not pass goes back into research — THE research workflow" -- a live-review action CLASS is designed parameterised: declare its levers (trigger, timing, action bounds) in `research/levers/<class>.yaml` and grade it by one-factor variation of those levers against hold and a matched random control.

# /live-trade-review — review open packages against the market

> **Practice principles (pointer):** the design and evaluation choices this skill makes follow [`docs/reference/trading-and-model-practice-principles.md`](../../../docs/reference/trading-and-model-practice-principles.md) (TRADING T1–T10 · MODEL M1–M10 · RESEARCH-OPS R1–R6), refreshed weekly by `frontier-research`; a principle never overrides a binding rule.


> **The question is the BEST TRADING DECISION NOW** (operator 2026-10-27 ~07:05Z, relayed by the manager; supersedes "price every option from the leg's own Stage-0 history" as the frame): keep holding, let go, change the brackets, partial close, add quantity? In-trade management is **not** judged by fidelity to the strategy. The leg's outcome tables (`live_review_outcomes.py`) stay as EVIDENCE, quoted with their n, never as a constraint on the call. Rows `LTR-BEST-DECISION-FRAMING`, `DESK-SHORT-HOLD-LANE`.

> **Operator, 2026-10-25 (verbatim, row `LIVE-TRADE-REVIEW-DESIGN`):** *"I want a routine that checks live trades to check the strategies real time performance against market conditions so that we can improve performance - it seems like we're somewhat limited in that we only review results and not real-time performance, which could be a strong lever for improving strategy and ml performance."*

Design of record: [`docs/plans/live-trade-review-DESIGN.md`](../../../docs/plans/live-trade-review-DESIGN.md) (merged c5d8d225, operator-approved 2026-10-25). This skill is its § 3 procedure, made binding. Checklist row `LTR-3-SKILL`, roadmap `L-ATM`. The precedent is `ADA-LIVE-EXIT-REVIEW-1024` ([`docs/research/ada-live-exit-review-2026-10-24.md`](../../../docs/research/ada-live-exit-review-2026-10-24.md)).

**A live review is a pricing exercise, not a hunch.** Its core question is: *"what did this leg's own history do from this exact state?"* A tool answers it. Your judgment is the overlay and the classification.

---

## 0. Binding limits of this skill (read first)

### 0.0 Advice-only ENDED 2026-11-14: every reviewed in-trade action is APPLIED (operator directive, binding)

> **Operator, 2026-11-14 ~09:25Z, manager chat (verbatim, relayed by Manager Session 2026-11-13a):** *"anything that's advice on, that should, you know what, let's just turn it on. Really, we're dragging our feet here. There's no reason. Just turn on, like, no advice only. All those decisions should be implemented. And I should just get a ping when those changes are implemented based on LTR lane"*.
>
> **The rule now.** A `route: recommended` row of ANY in-trade class (`tighten_sl`, `widen_sl`, `move_tp`, `partial_close`, `close`, `change_size`, `add_entry`) with mechanics `match` is APPLIED under `MD-TRADE-DESK` through the existing path: the VM rows watcher (or desk intake) → `live_review_dispatch.py` → `live_review_apply.py` → each account's own `RiskManager.approve_amend` / `approve_action` → venue read-back, on every account carrying the package (real money, mirrors, prop and paper), each account deciding through its own risk layer. **One trade-update ping per applied leg**, tagged with the mandate and the review_id. `src/runtime/live_review_rows.py::ADVICE_ONLY_ACTIONS` and `MD-TRADE-DESK.functions.in_trade.advice_only` are both empty; `tests/test_tighten_advice_only.py` pins that. So **write every row as an order**: a `recommended` row will be executed. Use `operator_ask` only where this skill says the operator decides; `hold` / `no_recommendation` route `none`.
>
> **History (kept for the record, no longer binding):** from 2026-10-28 to 2026-11-14 every in-trade class was advice only. The text below this point in § 0.0 describes that regime, the per-package and per-account `ltr_auto_apply` exceptions (now no-op lifts), and the evidence behind it. Each class is still GRADED per class (`RULE-AM-RISK-ADJUSTED-V1`, ARCHITECTURE § "Active management" clause 4); putting a class back is one line in each list.

#### The 2026-10-28 regime this replaced

> **Operator, 2026-10-28 ~21:07Z, popup to ask A1 (verbatim, relayed by Manager session_01AFoLuJi1vLTnYv9LbP6539):** *"Advice-only until tested"*. Every in-trade class (`tighten_sl`, `widen_sl`, `move_tp`, `partial_close`, `close`, `change_size`, `add_entry`) is recorded and graded but NOT executed, on every route and every account, until THAT class passes its own registered test under the risk-adjusted graduation rule `RULE-AM-RISK-ADJUSTED-V1` (operator 2026-10-29; the rule, its parameters and the objective it serves are stated once in [`docs/ARCHITECTURE-CANONICAL.md`](../../../docs/ARCHITECTURE-CANONICAL.md) § "Active management" clause 4 — point at it, never restate it). Evidence: DESK-LIFECYCLE-S0 (#20967), where Claude's whole-trade management lost −0.159 R (Claude entries) and −0.124 R (random entries) per trade against hold. Operator principle ~21:08Z: *"SL tightening is just one lever"*, so recommend ANY bracket move the market data supports; each recommendation is a graded label.
>
> **Graduation.** One PR removes ONE class from `src/runtime/live_review_rows.py::ADVICE_ONLY_ACTIONS` AND from `config/mandates.yaml` `MD-TRADE-DESK.functions.in_trade.advice_only`. The PR cites that class's committed passed-test record, and `tests/test_tighten_advice_only.py` pins the two lists equal. Record it in `AMENDMENTS.md`. Nothing else graduates a class.

#### The tighten decision this extends

> **Operator, 2026-10-28 ~20:35Z, popup (verbatim, relayed by the manager):** *"Advice-only tightens (Recommended)"*. Evidence: [`comms/research/ltr_tighten_optimize/verdict.json`](../../../comms/research/ltr_tighten_optimize/verdict.json) (doc `docs/research/ltr-tighten-optimize-2026-10-28.md`) over the DESK-LIFECYCLE-S0 full run (PR #20967). Population: 981 Claude stop-tightens. All of them averaged −0.097 R [−0.140, −0.047] net of the full cost stack, and 0 of 79 cells had a CI above 0. Of the 61 registered tighten rules, none beat holding to the bracket on the held-out or fresh window.

- **You may still RECOMMEND a `tighten_sl`**, with its level, basis, confidence and reason exactly as below. It is recorded and graded like any call.
- **Nothing executes it.** On every route, the VM rows watcher, `live_review_dispatch.py` and desk intake log it as `advice_only` and send nothing (`src/runtime/live_review_rows.py::ADVICE_ONLY_ACTIONS`).
- **Do not file `live-review-apply` for an advice-only class.** The dispatcher refuses it as `advice_only` (exit 2, no ping).
- **Since ~21:07Z the same holds for every other trade action** (close, partial_close, move_tp, widen_sl, change_size, add_entry) until each graduates (above).
- **Scheduled slots are trigger-first** (operator 2026-10-31, row `TRIGGER-FIRST-REVIEWS`): `judgement_cadence` and `daily_floor` never fire for a package whose market is closed, and `judgement_cadence` fires only when something is new since the package's last review (a closed bar of its timeframe AND a move >= `min_move_atr` x ATR). A withheld slot appears in the due check's `skipped_slots` with `skipped_closed_market` / `skipped_nothing_new`; it is not a review and is never to be read as one. Event triggers are unchanged. Contract: `docs/plans/live-trade-review-DESIGN.md` § 2.
- **ONE exception, per package: a granted auto-apply mandate** (operator 2026-10-29, MD-LTR-ADA-AUTO, verbatim *"I want to put a standing mandate for ltr lanes recommendations on this trade to be applied automatically"*; popups "Every action", "VM applies it directly"). A `kind: ltr_auto_apply` entry under `mandates:` in `config/mandates.yaml` names ONE `order_package_id`; on THAT package a `recommended` row of any class in its `package_scope.actions` is executed by the VM rows watcher (`src/runtime/ltr_auto_mandate.py`; `--mandate <its id>`), within its bounds: both brackets after every action, a widen never beyond −1R, the TP a live target, a review_id applied at most once (no per-bar action cap [removed 2026-10-29, operator, row REMOVE-PER-BAR-CAP]), venue read-back on every leg, ONE ping per action. Every other package stays advice-only. Its review cadence is a VM-side due event, `mandate_cadence` (level = the slot start), so the packet is committed by the wake poster before the wake and the reviewer only writes its row. **A manager never runs its own scheduled watch for such a package** and never dispatches a reviewer without an `ltr-wake` marker for it (that is the `evidence_missing` failure, row LTR-ADA-WATCH).
- **The paper exception, per ACCOUNT: MD-LTR-PAPER-AUTO** (operator 2026-11-01, popup *"Auto-apply on bybit_1 (Rec.)"*, widened the same day, verbatim *"In general, we should let those decisions, I think, be auto-applied on paper so that we can actually see how they perform. Like the rest of the promotions, shadowing means live paper testing, and if it proves itself, then it goes live also on real money and paper portfolio."*). An `ltr_auto_apply` entry with `account_scope` instead of `package_scope` covers every package whose row's `accounts` names a scoped account: the Stage-1 demo floor `bybit_1`, `alpaca_paper`, `ib_paper`. A `recommended` row of any in-trade class is executed by the VM **on those accounts' legs only**, within the same bounds as above. Every other account carrying the package stays advice-only and is not touched: real money, the mirrors `bybit_portfolio` / `alpaca_portfolio` (account_class paper, paper_role portfolio) and prop. The shared package stop is never moved. Write your call exactly as you would anyway, for the package; the scope is the apply's job, never yours. An account with no executor for the action refuses it as `no_action_path:<action>` (ib_paper has none at grant time).
  - **Promotion path** (the entry's `promotion_path`). Each action class is graded on its APPLIED paper calls, net of the full cost stack, under MD-TRADE-DESK's per-class grading (`scripts/ops/live_review_grade.py` use_rules; RULE-AM-RISK-ADJUSTED-V1) at n >= 20 priced calls, 95% CI. A class that passes: the manager PROPOSES applying it on real money AND its mirror together (Stage-2 equality) as a Tier-3 item for the operator. That is the Graduation PR above. A class that fails stays paper-only and is diagnosed with a research/queue unit. There is no calendar wait (OPERATING-PLAN § 2). A reviewer never promotes a class.
- *(2026-10-28 regime)* The tighten-apply text below (§ 3 Step 5 "Under apply_mode apply", Step 7) was kept for a revert; since 2026-11-14 it runs again.
- **Narrow, by design:** the evidence covers TIGHTENING only. It says nothing against widening, moving a stop to structure, moving or extending a TP, or closing. Judge those on their merits (the § 3 principle); this rule must not tilt a call toward hold.

### 0.1 The reviewer never acts by hand

`config/live_trade_review.yaml::apply_mode` reads `apply` since 2026-10-25 (row `LTR-6R-APPLY-PATH`), and `MD-LIVE-TIGHTEN-SL` is granted. **Since 2026-11-14 a recommended tighten is APPLIED again (§ 0.0; it was advice only 2026-10-28 → 2026-11-14).** It is applied ONLY by `scripts/ops/live_review_apply.py --apply` under that mandate, through each account's own `RiskManager.approve_amend`. The reviewer itself:

- **never** moves a stop;
- **never** places, amends or cancels an order;
- **never** writes `config/` (no `mode:`, no `execution:`, no roster);
- **never** opens a `system-action` issue, with ONE exception: `live-review-apply` for its own landed `tighten_sl` row, or (since 2026-10-26, § 3b) its own landed trade-action row (§ 3 Step 7). That is the only way a reviewed action reaches a venue.

It reads, prices, records and reports. That holds even when the recommendation is obviously right and the data is unambiguous. When apply arrives, it comes only through the mandate's own clauses (design § 4), never through this skill's prose.

### 0.2 The review is PACKAGE-level; risk is ACCOUNT-level (operator structural directive, 2026-10-25, binding)

The operator, relayed by the manager on 2026-10-25 at about 16:15Z, said that the review works at the **strategy ticket / order package** level: the trade itself and the market conditions around it. **It never does per-account risk management.**

1. **The output is a package-level intent.** One recommendation per `order_package_id` (hold / tighten_sl(level) / tp_revise / …), argued from the trade and the market, never from one account's balance, drawdown or rules.
2. **Each account applies the intent only through its own risk layer and executor, within its own bounds.** That covers bybit_2, the bybit_portfolio mirror, each prop account, the soak books, and any account that carries the package. Each account checks its own drawdown limits and prop rules. **Each prop account can therefore reach its own decision** on the same package intent. A reviewer never resolves that decision for them, and never sizes, filters or skips a recommendation because of one account's state.
3. **The review row records the package intent plus a per-account read** (`account_reads`, § 4). For every account carrying the package it records one of these states:

   | read | meaning |
   |---|---|
   | `would_apply` | this account has an apply path for this action, and nothing you can read refuses it |
   | `refused_by_account_risk` | a read-only check of this account's own rules refuses it (e.g. the new stop is beyond a prop daily-loss distance, or the executor refused the amend) |
   | `unknown` | we could not look, or the account has no apply path for this action yet. **Prop accounts HAVE a tighten path** (VM: `meta.sl_floor`, which the executor's trail steps the venue stop to; phone: the amend channel), including a prop-only package whose status is `emitted` (PHONE-LIVE-ACCOUNT-FEED, 2026-11-11). Read it with `python3 scripts/ops/live_review_apply.py --package <id> --new-sl <level> --dry-run`, never from this table; the matrix of other actions is `ACTION_PATHS` in that script |
   | `no_action` | the package intent changes nothing (hold / no_recommendation), so there is nothing to apply |

   Compute it read-only, or write `unknown` and say why. Never fabricate `would_apply`.
4. **Known gap. Do not paper over it.** The design's § 4 apply path, `scripts/ops/amend_position_sl.py`, moves the shared package SL on **every** leg at once. It does **not** go through `RiskManager`. `RiskManager.approve()` (`src/units/accounts/risk.py`, `def approve`) evaluates **new** packages only. So today nothing applies an open-trade amend per account through its own risk layer. That is a finding for `LTR-6` / `LTR-8` / `LTR-9`, recorded on row `LTR-6-APPLY-PATH`. Until it is closed, a per-account read of `would_apply` on Bybit means "the shared amend would reach this leg". It does **not** mean "this account's risk layer approved it", and the row's evidence string says so.

### 0.3 Scope by account class (operator Q2) and pings (Q3)

| book | what the reviewer does |
|---|---|
| **real money** (`account_class: real_money`) and **prop** | full review → recommendation → `route` per § 3 step 5 |
| **paper / soak** (`bybit_1`, `alpaca_paper`, `ib_paper`, mirrors with no real-money twin) | **full review → call → `route`, the same as real money, since 2026-10-26** (Operator 2026-10-26 ~18:56-19:00Z, popup answer to the manager, verbatim: "All accounts now" (option text: "Real-money, prop and paper at once"); this supersedes Q2's paper record-only rule for `MD-TRADE-DESK`). Never escalated to the operator: a paper refusal or apply goes in the brief, not a ping. `basis: record_only` stays valid for a paper package you could not price or judge |

A package that sits on a real-money account **and** paper accounts (e.g. bybit_2 + bybit_portfolio + bybit_1) is reviewed **once**, at the real-money scope. The paper legs appear in `account_reads`.

**Pings (Q3):** only an **apply** (after LTR-6/7) and an **operator ask** reach the operator in real time. Everything else goes in the next brief: recommended-not-applied in section 3, applied in section 1. A `flag_mechanics` on a real-money or prop package is an operator ask: wake the manager, and the manager decides the popup.

---

## 1. Population: which packages to review

**Name the population and prove the read could see a positive.** "Nothing open" is a claim. It needs the reads below, each with a non-error response.

| read (all `scripts/ops/diag_fetch.sh '<path>'`, relay fallback per `diag-data`) | gives |
|---|---|
| `position_telemetry?limit=300` | open rows (`lifecycle: open`) with `open_r`, `peak_r`, `giveback_r`, `bars_held`, `r_to_stop`, `r_to_target` |
| `journal?table=order_packages&limit=150` | package `entry/sl/tp`, `status`, `meta` (atr, trail_mult, regime cell at entry), `exit_plan_state` |
| `journal?table=trades&limit=1000` (+ `&offset=1000…` for older opens) | every open `trades` row per account, joined on `order_package_id` |
| `bybit_open_orders`, `exchange_positions`, `alpaca_open_orders`, `ib_open_orders` | venue truth: positions and resting SL/TP per account |
| `https://ict-bot.duckdns.org/api/bot/prop/tickets` and `/api/bot/prop/status?account_id=<acct>` | prop tickets (status, `phone_trail` amend state) and each prop account's reported positions |
| `config/accounts.yaml` (`account_class`, rosters) and `config/strategies.yaml` (leg params) | scope and leg geometry |

Union **telemetry-open ∪ journal-open ∪ venue-open ∪ prop-reported-open**. Then reconcile them. **A package that appears in one source and not another is itself a finding:**

- open at the venue, but the package is closed or the trade row is missing → `flag_mechanics` (an orphan, or a strategy exit that never reached the account);
- open in the journal, but no telemetry row → coverage gap. Telemetry covers the donchian/pullback family (design § 9). Record it with `mechanics.verdict: could_not_look` and say "not covered". **Never treat it as "nothing to review".**
- a prop account whose status carries no `positions` field → its positions are `unknown`, **not** flat.

> **STOPGAP (manager, 2026-10-26; drop this note once the gate surfaces telemetry-less open packages as their own state, pipeline item `PI-20261026-2U1HUCXC-0002`):** the due gate (`live_review_due.py`) skips open packages that have no telemetry. For any open package the gate skipped, build its packet anyway and judge it per this skill (paper packages are record-only). Found 2026-10-26 11:18Z: the gate said 7 open, the packet listing had 8; the missing one was the paper package `gld_pullback_1h`.

If the union is empty, write that with the reads' timestamps and row counts ("we looked: telemetry 300 rows, 0 open; …"). Then run the procedure on the most recent closed package as a **dry rehearsal**, labelled `trigger.event: dry_rehearsal`.

---

## 1b. The decision packet: the repo builds the context, Claude judges (operator, 2026-10-25, binding)

The operator, relayed by the manager on 2026-10-25 at about 16:20Z: the **repo**, not Claude, should build the context for each decision. Claude spends its usage only on the judgment. The context comes out in a fixed shape, so every decision lands in the datasets the models train on.

**The decision packet is the one input contract.** It has one packet per package per review, stored at `comms/live_review/packets/<review_id>.json`, with these fields:

| field | content |
|---|---|
| `state` | open_r, peak_r (+ provenance), giveback_r, bars_held, sl, tp, atr_now_over_entry, regime cells |
| `features_at_review` | the numeric features the ML datasets join on |
| `priced_options` | the LTR-0 table: source path, read_state, population, corpus, n_floor, options, biases |
| `regime` | the `(trend, vol)` cell at entry and now, and the ATR ratio |
| `mechanics` | venue vs journal vs package for every account, with a verdict and evidence |
| `cost` | the cost basis behind the priced options |
| `account_bounds` | the per-account read (§ 0.2) |
| `info_cutoff_at` | when the newest input was read |
| `context_v3` | (packet v3, DESK-AM-REFOCUS 2026-10-30) `chart` (recent bars, swings, since-entry range), `htf` (the next timeframe up), `book` (every other open package), `exit_plan` (what HOLD does), `live_vs_backtest`; the discretionary context the judgement in REVIEWER-BRIEF § 2b reads |

- **The reviewer reads the packet and judges. It does not go and research.** The row carries `packet_sha`, the sha256 of the packet's canonical JSON (`sort_keys`, compact separators, **ASCII-escaped**: `hashlib.sha256(json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()).hexdigest()`, the default `ensure_ascii=True`). **Copy it from the block, never compute it**; if you must (no block), use exactly that line: `ensure_ascii=False` hashes any packet holding a non-ASCII character (e.g. `…`) differently, and LR-20261114T1801Z-pkg-08872ab1f9174ad1 was refused for it (2026-11-14). The validator refuses a `packet_sha` that does not match the committed packet. That makes every decision joinable to exactly what was seen.
- **Until the generator `scripts/ops/live_review_packet.py` exists**, the reviewer assembles the packet by hand from the § 1 reads and § 2 inputs, in this exact shape, and writes `assembled_by: hand`.
- A field it could not fill is `null`, with the reason in `mechanics.evidence` or `context_flags`. It is never guessed. When the generator lands, the reviewer stops reading diag routes itself.

---

## 2. Inputs per package

| input | source |
|---|---|
| entry, risk per unit, package SL/TP, trail state, declared levers | `order_packages` (+ `meta`, `exit_plan_state`), `config/strategies.yaml` |
| `open_r`, `peak_r` (**ESTIMATED** from bar extremes, a lower bound), `giveback_r`, `bars_held`, `bars_since_peak`, `r_to_stop`, `r_to_target` | `position_telemetry` |
| resting SL/TP, size and side on **every** account carrying the package | the venue reads above |
| ATR now vs at entry, the `(trend, vol)` cell now vs at entry | candles, `meta.regime`/`vol_regime`, `config/regime_policy.yaml` |
| **the conditional outcome table** | `python3 scripts/research/live_review_outcomes.py --leg <leg> --side <long\|short> --open-r <x> --peak-r <y> --bars-held <n> --atr-stop-mult <leg atr_stop_mult> --json` |
| correlated open exposure | every other open package: same direction, correlated symbols (e.g. ADA + XRP both short is one crypto-beta bet) |
| the previous review of this package | `comms/live_review/reviews.jsonl` |

---

## 3. The procedure (in order; do not skip or reorder)

> **Active management is the WHOLE action space, not tightening** (operator 2026-10-28 ~21:08Z, relayed by the manager, verbatim: *"active management isn't only tightening - it can be any movement in either bracket triggered by developments in the live market data"* ... *"SL tightening is just one lever"*). Judge every lever against what the live market has done since entry: structure (a level broken or reclaimed), volatility / ATR, momentum, regime, events, and liquidity levels. The levers are:
> - **SL**: tighten, widen, or move to structure;
> - **TP**: extend, pull in, or revise (`move_tp`);
> - **partial close** or **full close**.
>
> Both brackets always stay. Since 2026-11-14 no class is advice only (§ 0.0): every lever a `recommended` row names is applied. **Do not read the old tightening evidence as "prefer hold".** Every lever is judged on its own merits.

> **The judgement, not the table (DESK-AM-REFOCUS, 2026-10-30).** Steps 2 to 5 are evidence and bookkeeping. The call itself is the discretionary trader's view of THIS trade from the `context_v3` packet, with a falsifiable `forecast` that the validator requires on judged rows from 2026-10-31. Procedure: [`REVIEWER-BRIEF.md`](REVIEWER-BRIEF.md) § 2b. Diagnosis and the pre-registered grade `RULE-DESK-AM-JUDGEMENT-V1`: [`docs/research/desk-am-refocus-diagnosis-2026-10-30.md`](../../../docs/research/desk-am-refocus-diagnosis-2026-10-30.md).

### Step 1. Mechanics first

Check three things:

- Does the venue SL/TP on **every** account equal the package's SL/TP (to the tick)?
- Does the leg's own trail geometry explain the current stop?
- Do venue, journal, telemetry and prop tickets agree that the trade is open?

**`match` means a level was compared** (SHARED-BRACKET-FIX, 2026-11-04: the 02:44Z BTC packet read `match` with the evidence "levels not compared"). The generator compares each package level with the leg carrying the package's own order id. When no resting leg carries it (an ambiguous Bybit read), the level is compared with every resting leg on the package's book: absent is `mismatch`, present is evidence only. A Bybit position with no resting SL or TP leg is `mismatch`. An account where no level could be compared counts as `could_not_look`, never `match`. ⚠️ A sibling's leg vanishing in the minutes after its own TP or SL fills is the normal Partial-bracket lifecycle, not a shared bracket. Before calling a bracket "replaced", read the venue's order history (`/api/diag/bybit_raw_order_history`, `cancel_type`).

If any of these fails (`mechanics.verdict: mismatch`) on an account, **the exit decision is still made** (operator 2026-11-16, LTR-MECHANICS-ROW-BLOCKS-DECISION: *"even there is a legitimate reason to not apply on one account, it shouldn't prevent the decision from being applied on other accounts holding the same trade"*). Mechanics is judged per ACCOUNT (`mechanics.per_account`, from the packet); a difference known and by design (an `sl_only` prop leg's TP that did not follow the package TP revision, #26220) is `match` with a `by_design` note, not a mismatch. The mismatched account goes in `context_flags` with its evidence and is skipped and flagged by the VM; the decision applies on every account whose mechanics match. `flag_mechanics` (basis `mechanics`, route `operator_ask`) is written only when NO account's mechanics match. A mechanics flag is a bug for the order-path owner (through the manager); it never replaces the exit call. **A `close` / `partial_close` is routed by `mechanics.close_verdict`** (LTR-STALE-RECORD-BLOCKS-APPLY, 2026-12-02; operator 2026-12-01 verbatim: *"I want pinged but close the trade, in any case I don't understand why this decision was put to me instead of being implemented automatically."*): a close does not depend on a bracket level, so an account whose only mismatch is a venue SL/TP LEVEL with its own leg resting at the venue (`per_account[a].close_verdict: match`, generated by the packet) takes the close; a missing position, a missing or wrong-side protective order stays `mismatch`. `close_verdict: match` → `route: recommended`, never `operator_ask`. Every other action keeps the strict `verdict`. A bracket-moving apply (`move_tp`, `widen_sl`) now writes the package record back, so a stale package level should be rare; and every `operator_ask` row pings the operator (a mismatch ask shows its evidence in the ping).

**A failed read is not a broken trade** (DESK-HANDOFF-PROTOCOL step 0, 2026-10-31). When a check could not be made (`mechanics.verdict: could_not_look`, e.g. the venue order read timed out), the trade still gets its judgement and its `forecast`: record the verdict as given, flag it in `context_flags`, and route any non-`hold` action `operator_ask` (a `hold` routes `none`). The VM dispatches only `mechanics: match` rows, so nothing auto-applies on an unread trade, and the position keeps its venue SL/TP. MEASURED: the 2026-10-31 00:00Z book review gave BTC/ETH/SOL on bybit_1 no judgement because `bybit_open_orders` timed out, while all three held full-size venue SL and TP (manager, 00:24Z).

### Step 2. Price the options from history: quote the tool, never a hand calculation

Run `live_review_outcomes.py` for the leg at the live state, and copy its numbers into `options` as they are, with the tool's own `n`, `mean_r`, `sd_r`, `worst_r` and `p05_r` (the left tail beside the mean, row VERDICT-LEFT-TAIL; copied from the tool, never computed by hand; reporting only, the decision rules below are unchanged).

- **A table you priced yourself is committed with the row, or it is not evidence** (2026-11-14, `LR-20261114T1600Z-pkg-d8838f396234477c`: the packet could not price a prop-only package, the lane ran the tool itself, quoted n=54 in the row, wrote `evidence_source: table` with `outcome_table_source: null`, and the VM refused it `evidence_not_committed`, for good). When the packet has no `table_path` and you price the options yourself, run the tool with `--out comms/live_review/tables/<review_id>.json`, commit that file **in the same push as the row**, and set `outcome_table_source` to that path. The dispatcher reads the table at the row's commit. A reviewer that cannot write `tables/` (repo-less) cannot cite a table it did not commit: make the call `basis: judgement` / `evidence_source: judgement` (the packet is its evidence) and quote the numbers in `context_flags`.

- **Quote the pricing tool, never the design's or a precedent's hand calculations.** This was settled on 2026-10-25 (row `LTR-0-CONDITIONAL-OUTCOMES`, PR #20114). The tool reproduces the ADA HOLD case (n=32, mean +3.19 R), but the design's original "tighten +2.96 R, worst +2.32 R" was an unreproducible hand calculation. At that level the tool gives `atr:1.5` = +2.87 and `r:2.5` = +2.94, worst +1.31. A number you did not get from the tool this session does not go in a row.
- **A thin cell is decided by judgement, never by a default "hold"** (operator, 2026-10-26, popup verbatim *"Claude's judgement applies (Recommended)"* — *"Drop the n>=20 clause. When the table is thin, Claude's call applies, logged as 'judgement' with a confidence; the table is used when it's there. Every call is graded against the actual outcome so models can learn how much weight to give Claude."*; row `LTR-JUDGEMENT-APPLY`). If the HOLD cell or the candidate cell is below the n floor (default 20), make the call from the packet and the overlay: `basis: judgement`, `evidence_source: judgement`, `judgement_confidence` in [0, 1] (your calibrated probability the call beats holding) and a one-line `reason`. Quote whatever the thin cells show (n, mean) in `context_flags`; never present them as measured. **A real-money or prop package with mechanics `match` ALWAYS gets a call** (manager 2026-10-26 ~12:37Z, closing the escape found in #20322: every real-money review that day ended `no_recommendation` + `insufficient_n`, so the operator's 06:30Z "Claude's judgement applies" produced no graded calls at all). On a thin cell record `hold` **or** `tighten_sl`, each with `basis: judgement`, `evidence_source: judgement`, a `judgement_confidence` in [0, 1] and a one-line `reason`. `hold` + `judgement` is a legitimate graded call; only the SILENT collapse (a hold with no confidence and reason) stays banned. `no_recommendation` on a real-money/prop package is allowed only with `basis: could_not_look` and a `reason` (the packet could not be read, a required input is null); `insufficient_n` and `default_hold` are refused there by the validator for rows reviewed from 2026-10-26T12:40Z. Paper-only packages get the same calls since 2026-10-26 (§ 0.3); `record_only` remains allowed there. Every trade action applies under `MD-TRADE-DESK` (§ 3b; a tighten's gates unchanged). A null cell is "could not look"; never write it as 0. The n floor is no longer an apply gate: it decides only whether the basis is `table` or `judgement`.
- Read `population` (comparable / never_reached_peak / no_candles) and the tool's `biases` list. A tighten is flattered: stops fill at the stop price. Say so in `context_flags` when a tighten is in play.

### Step 3. Overlay what the backtest could not see

Each overlay item needs evidence:

- a regime or vol cell change since entry;
- an ATR ratio of ≥ 1.5 or ≤ 0.67;
- funding beyond the leg's assumption;
- a high-impact calendar event within the next bar;
- correlated open exposure;
- a live-vs-backtest verdict showing this leg's live exits differ from the harness.

Each one goes in `context_flags` as `"<kind>: <evidence>"`. An overlay may **downgrade** confidence or turn a tighten into an operator ask. It never manufactures a tighten the table does not support.

**A package that came from a macro-brief trade carries its designer's handoff** (operator 2026-11-26, verbatim: *"if it does recommend a [trade], it should come with, if it has any specific instructions for the LTR sessions that are going to be managing the trade, like anything that specific that they should look out for or be aware of, and how the trade was designed to, to improve their management of it."*). The trade's `management` block is in its brief (`comms/desk/macro/<date>.json`, `trades[i].management`; validated by `scripts/ops/desk_macro_write.py`): `design`, `expected_path`, `watch_for[]`, `catalyst_timing[]`, `tighten_if[]`, `exit_early_if[]`, `do_not[]`, `thesis_invalidated_by`. Read it before Step 4 and weigh it as **evidence alongside the Stage-0 pricing**, never instead of it (a `do_not` does not outrank a priced, mechanics-matched action; it is a reason you must answer in `rationale`). Record each item you checked in `context_flags` as `"macro_handoff:<group>[<i>]: fired|not_fired|not_checkable — <evidence>"`, so grading can tell whether the handoffs helped. The same block is graded on the shadow replay by `scripts/ops/desk_macro_outcomes.py` (each item's machine `check` → fired / not fired, per trade), so the read path already works while the trades are shadow-only; nothing changes when one later trades.

### Step 4. Classify, at the PACKAGE level

The actions are `hold` · `tighten_sl(level)` · `tp_revise(level)` (Tier 3, the TP-doctrine path) · `partial_close` / `close` (applied under `MD-TRADE-DESK` like every trade action, § 0.0; operator_ask only while `apply_mode` is recommend) · `flag_mechanics` · `file_hypothesis` · `no_recommendation`.

- `hold` on a **measured** HOLD cell (n ≥ floor) whose EV is at least that of every measured alternative: `basis: ev_positive`. On a thin cell, `hold` is a judgement call (`basis: judgement` + confidence + reason), never a default.
- `tighten_sl` states `evidence_source` and `level` as a price and as `level_atr`, and then either:
  - **table** (measured cell): `ev_delta_r` = tighten mean − hold mean (negative is a cost) and `worst_case_delta_r` = tighten worst − hold worst; or
  - **judgement** (thin cell): `basis: judgement`, `judgement_confidence`, `reason`; `ev_delta_r` / `worst_case_delta_r` and both policies' `tighten_r` are `null` (there is no table EV to bound).
- The guardrails do not move with the basis: tighten-only, the `min_buffer_atr` (1× ATR) noise floor, a review_id applied at most once (there is NO per-bar or time-window action cap [removed 2026-10-29, operator, row REMOVE-PER-BAR-CAP]), `mechanics.verdict == match`, each account's own `approve_amend`, and `could_not_look` never applies. A tighten never widens, moves a TP, resizes, closes or adds an entry; those are the separate trade actions of § 3b, each its own call.
- `close` · `partial_close` · `move_tp` · `widen_sl` · `change_size` · `add_entry`: § 3b.
- **Tail tie-break: a near-tie on the mean goes to the better worst case** (operator 2026-11-14 08:53Z, on ADA, verbatim *"there's no way that we can leave this much R on the table"*; manager relay). When HOLD's mean beats a bracket-move option's mean by **less than one standard error of the difference** (SE = sqrt(sd_hold²/n_hold + sd_opt²/n_opt) from the tool's own `n` / `sd_r`), AND that option's `worst_r` is better than HOLD's by **at least 1 R**, recommend the option, `basis: table`, and say so in `reason` with the three numbers. Pick the max mean only when the means do NOT tie or the tail gain is under 1 R. Worked case, ADA 2026-11-14 08:10Z: hold +2.82 R vs `r:2` +2.69 R, SE of the difference ≈ 0.26 (gap 0.13 < 1 SE), worst −0.52 R vs +1.29 R (+1.81 R) → `tighten_sl` at `r:2`. This is a stated operator preference, not a per-trade variance call (Step 5).

### Step 5. Separate EV from preference, and set the route

> ⚠️ **`route: recommended` is DISPATCHED, not advice** (manager, 2026-10-28, after LR-20261028T1018Z-pkg-5277d9b977994968's `recommended` close executed on bybit_1). Under `apply_mode: apply` the VM rows watcher (`src/runtime/live_review_rows_watch.py::DISPATCHABLE_ROUTES` = `recommended`, `auto_applied`) EXECUTES every `recommended` row under `MD-TRADE-DESK` / `MD-LIVE-TIGHTEN-SL` on EVERY account carrying the package, real money and prop included; each account's own risk manager still decides. **Advice only = `route: none` or `route: operator_ask`.** The enum value is not renamed in code (a schema change; proposed on row `LTR-PRACTICE-REDESIGN`).

- **Apply bound (operator Q1):** a tighten whose EV cost is ≤ **0.25 R**, with the worst case improving, is `within_bound` on `apply_policy`. Record the **shadow 0.5 R arm** on `shadow_policy` on **every** review, so the two policies can be compared.
- **Under apply_mode apply:** *(applies again since 2026-11-14, § 0.0; it was advice only 2026-10-28 → 2026-11-14)* a `tighten_sl` with mechanics `match` that is table-backed within the bound, or judgement-backed with a confidence and reason, is applied by `live_review_apply.py --apply --mandate MD-LIVE-TIGHTEN-SL --mechanics match --basis table|judgement` (`--expected-cost-r` / `--worst-case-delta-r` for table; `--confidence` / `--reason` for judgement); its row is `route: auto_applied`, `applied: true`, with the per-account reads from the apply output. Anything else follows the recommend routes below.
- **While apply_mode is recommend:**
  - a within-bound tighten is `route: recommended`;
  - an out-of-bound tighten, a `tp_revise`, a `close` and a `flag_mechanics` are `route: operator_ask`;
  - `hold` and `no_recommendation` are `route: none` (a paper row routes like any other since 2026-10-26).

  `applied` is always `false`.
- An operator ask carries the priced options table in the ADA format: *"−0.23 R expected, worst case +0.28 → +2.32 R"*, with the tool's numbers. **Never decide, trade by trade, that variance matters more than EV.** That preference is the operator's, stated in Q1 and in the Step 4 tail tie-break (2026-11-14), and nowhere else.

### Step 6. Record, validate, report

1. **The packet and its outcome table are written by machine, never by you** (LTR-PACKET-ECHO, 2026-10-27: a reviewer re-typed a 5,316 B packet, dropped `"sd_r":null`, and the mirror refused the row on `packet_sha`). From an `ltr-wake` marker they are already on `live-review/rows`, committed byte-exact by the wake poster (`evidence_state` `committed` / `exists`): write only the row, carrying the block's `packet_sha`. With no marker (a repo lane), generate them with `python3 scripts/ops/live_review_packet.py <pkg> --write` **from a checkout of `origin/main`** and commit those generated files unchanged. ⚠️ **Never run the generator from a checkout of `live-review/rows`**: that data branch's `scripts/` froze at 2026-10-25 (packet v2, no `context_v3`, symbol-matched venue orders), and the 2026-11-01 14:32Z lane built seven v2 packets and a false MGC mismatch that way (LTR-PACKET-FIXES C). Build on main, then copy the generated `packets/` and `tables/` files onto the rows branch (e.g. a `git worktree add <dir> origin/live-review/rows`). Every packet carries `generator.state` (`current` / `stale_vs_origin_main` / `could_not_look`; a stale build is also named in `missing_inputs`), so a stale build is visible in the record; never type, paste or re-serialise a packet or table. Then append one row per package, carrying its `packet_sha`, to `comms/live_review/reviews.jsonl` (schema `comms/schema/live_review.schema.json`).
2. Run `python3 scripts/ci/check_live_review_records.py --only-new` (it validates only the rows you added: rows already on `origin/live-review/rows` are skipped, so an old off-schema row you did not write cannot block yours; if the base ref cannot be read it validates every row and says so; the full check without the flag is what CI and the manager run). It must exit 0 **on the real rows**. This is the gate before the rows-branch push in step 3: a row that fails must never be pushed (the branch is append-only). `live_review_rows_mirror.py` re-runs the same rules and skips a failing row as `schema: …`.
3. **Land the rows on the rows branch, not through a main PR** (operator 2026-10-26, popup verbatim *"Approve: rows branch + pinned commit (Recommended)"*). Commit the new rows **plus every cited file not already on the branch** (from a wake marker the packet and table are already there; a repo lane commits the generator's own files from step 1). A repo-less reviewer writes ONLY its row, as ONE create-only file `comms/live_review/rows/<review_id>.json`, after reading that its packet exists on the branch, and never writes `packets/` or `tables/` (REVIEWER-BRIEF.md § 4, LTR-ROWS-SWAP-TRUNCATION, LTR-PACKET-ECHO); a scripted git append to `reviews.jsonl` stays valid because it never re-generates the file, and every reader reads both. Never re-send the whole `reviews.jsonl`: a tip on which it lost a row is refused by the VM watcher and the mirror (the packet, and the outcome table named in `outcome_table_source`) on top of `origin/live-review/rows` and push straight to it; it is protected append-only (no force-push, no deletion) with no PR or check gate. Record the pushed commit's full 40-hex sha: it is the `ref` for Step 7. A mirror PR later copies the rows onto `main`'s `reviews.jsonl` by review_id, so `main` keeps the full record. **Fallback:** if the push is refused, or the branch does not exist yet, land the rows in a self-landing PR to `main` as before (automerge file + merge-slot claim) and use Step 7 without `ref`.
4. Report to the manager. For each package give:
   - leg, accounts, state;
   - the recommendation, with its priced options (n, mean, worst);
   - the per-account read;
   - **`BOOK FLAGS: <pkg — reason; ...>` or `BOOK FLAGS: none`, a required line on EVERY report** (operator 2026-12-01; REVIEWER-BRIEF § 2b step 4, § 2d): other open packages in the book that look like they need a review now. Context only; you never review or act on them.
   - **`PACKET DEFECTS:`, a required line on EVERY report** (PACKET-HEALTH, operator 2026-11-05 ~08:25Z, verbatim: *"we need to make sure the lanes know how to report when something is wrong with the review packet, like missing live data"*). Read `packet.packet_health` (computed by the generator; `status` `ok` / `degraded` / `could_not_look`, `defects[]` of `field`, `reason`, `count`, `denominator`). List each defect as `<field> — <reason> — n/denominator` (e.g. `priced_options.candles — candles_missing — 3/5`), or write `PACKET DEFECTS: none` explicitly. A packet with no `packet_health` block was built by an older generator: say `packet_health absent (older generator)`, never `none`. Also record the same defects on the row (`packet_defects`, or a `context_flags` entry `packet_defect: <field> <reason> n/d`; the validator requires it for a non-`ok` packet on rows reviewed from 2026-11-05T12:00Z). **A defect never blocks the call**: the judgement is still made (§ 3 Step 1, "A failed read is not a broken trade"), and a data gap is not `flag_mechanics`.
   - **File each defect once, in its one owning home** (check the row's note first; never open a duplicate and never a new row): a pricing gap (`candles_missing`, `all_options_unpriced:*`, `evidence_missing`, `could_not_price`) → append a note to row `LTR-GRADER-COVERAGE`; a venue or order read (`venue_read_unreachable`) → row `LTR-PACKET-READ-REACH`; a stale generator → rebuild from `origin/main` (Step 6.1), no filing; any other defect, or one no row owns → a `docs/claude/work/PIPELINE.jsonl` item via `scripts/ops/pipeline.py` (`due_when`, `origin.rerun`). Use `scripts/ops/checklist.py note <ROW> --append "<date> <review_id>: <field> <reason> n/d"`, one line per distinct (field, reason) per day. A repo-less reviewer cannot edit the checklist: its `PACKET DEFECTS` line is the report, and the manager files it. **Precedent failure:** `LR-20261105T0700Z-pkg-b76b0655d305485e` (ETH, bybit_1) had every tighten option unpriced (atr levels `no_candles`, r levels `invalid_level`); the lane recorded `hold`, reported "no apply issue filed; close-out: no checklist or pipeline changes", and never said the packet lacked live candle data. A separate lane found the cause later (since the 11-02 sparse checkout the VM drops the candle files; 213 of 520 tighten options in a week were `no_candles`) after nobody had reported it.

   Wake the manager **at once** for any operator ask or mechanics flag on real money or prop. Do not batch it.

### Step 7. Dispatch the apply (LTR-APPLY-DISPATCH, operator 2026-10-26)

> **Operator, 2026-10-26 ~07:12Z, popup (verbatim):** *"Yes, top of the queue (Recommended)"*. The option text was: *"A Tier-2 lane wires the reviewed tighten_sl decisions into an apply run (an apply system-action or the review routine itself), with a VM check."* Row `LTR-APPLY-DISPATCH`.

> **Since LTR C1 (operator 2026-10-26 ~11:40Z, "VM applies from rows branch"):** a row pushed to `live-review/rows` is applied by the live trader's watcher (`src/runtime/live_review_rows_watch.py`, ~45 s) with `--ref <tip>`. The steps below are the **manual fallback**: file them only when the watcher's receipt (`log_file?name=live_review_rows_watch`) shows the row was not taken, or the row landed on `main` instead. A repo-less reviewer follows [`REVIEWER-BRIEF.md`](REVIEWER-BRIEF.md) instead of this skill.

> ⚠️ **Tightens: applied again since 2026-11-14 (§ 0.0; advice only 2026-10-28 → 2026-11-14).** These steps apply to a `tighten_sl` row and to the § 3b trade actions alike.

`apply_mode: apply` and a granted `MD-LIVE-TIGHTEN-SL` do nothing on their own. A reviewed tighten reaches a venue only when the reviewer **files the `live-review-apply` system-action** for it.

1. **Which rows qualify.** Every row you landed in Step 6 where all of these hold:
   - `recommendation.action == tighten_sl`;
   - `mechanics.verdict == match`;
   - `disposition.route` is `recommended` or `auto_applied`;
   - the basis is either `table` (a measured cell, within the 0.25 R bound, worst case improved) or `judgement` (a confidence and a reason).

   Never file it for `hold`, `no_recommendation`, `flag_mechanics`, an `operator_ask`, or a `record_only` row.
2. **When.** **Immediately after the rows-branch push** (Step 6.3), with `ref: <that sha>`. The dispatcher fetches `main` and `live-review/rows` itself and reads the row and its outcome table with `git show <sha>:path`, so nothing waits for a main PR or for ict-git-sync. A sha reachable from neither branch is refused (exit 2); a row missing at the sha is exit 3. This path is valid under `MD-LIVE-TIGHTEN-SL` once its `fires_when` admits a pinned rows-branch commit (manager PR #20299); until that merges, use the fallback. **Fallback (row landed on `main` instead):** file only after the PR has merged, without `ref`; the VM reads its committed `main`, and a row not there yet is exit 3 (git-sync lags ~5 min), so re-file once after a few minutes.
3. **How.** One issue per row, labelled `system-action`, with this body:
   ```
   action: live-review-apply
   review_id: LR-…
   ref: <40-hex sha of the rows-branch commit>
   apply: true
   reason: live-review <review_id> tighten_sl under MD-LIVE-TIGHTEN-SL (<leg>, <basis>)
   ```
   Then write the issue number into the next row you append for the package (`disposition.action_issue`). Rows are append-only, so never edit the landed row.
4. **What you do not do.** You never pass a level, an account or a flag by hand. The VM side does all of that:
   - `scripts/ops/live_review_dispatch.py` re-checks the mandate's package-level clauses on the committed row;
   - `scripts/ops/live_review_apply.py` decides EACH account through its own `RiskManager.approve_amend` and executor, then reads the venue back;
   - the apply pings every applied leg, and sends ONE ping per refusal on a real-money or prop account.

   The dispatch is idempotent per `review_id`: a review_id whose apply sent anything is refused as a duplicate. A new decision needs a new review row.
5. **Report.** Read the issue's result comment and pass the per-account verdicts and the venue read-back to the manager:
   - exit 0: applied, or a dry run;
   - exit 1: `apply_failed` (the venue did not read back). Wake the manager at once;
   - exit 2: refused, with the clause named;
   - exit 3: could not look. Re-file once.

   An applied tighten belongs in the next brief's section 1, with the review row and the table path.

---

## 3b. Trade actions beyond a tighten (MD-TRADE-DESK, operator 2026-10-26)

> **Operator, 2026-10-26 ~18:56-19:00Z (popup answers to the manager, verbatim):** *"we also need to expand the desks mandate so include all trade actions, as long as they have reasoning and confidence attached"*. Actions: *"Close / partial-close", "Move take-profit", "Widen a stop", "Change size / add entry"*. Accounts: *"All accounts now"*. Row `LTR-ALL-ACTIONS`; mandate `MD-TRADE-DESK` in `config/mandates.yaml` (read it, not this paragraph, for what is granted).

**This review is the trade desk's in-trade function** (operator 2026-10-26, verbatim: *also, the desk is just a more advanced version of the ltr, they should both rely on the same mandate - ltr is just one funciton of the trade desk*). One mandate (`MD-TRADE-DESK`), one schema, one apply path, one grading (per action class and per function) with the desk's entry generation (`.claude/skills/trading-desk/SKILL.md`).

**Both brackets, always** (operator 2026-10-26, verbatim: *in general, every trade always must have BOTH brackets, not related to this skill. Claude can move the brackets, but nothing is supposed to remove brackets*). `move_tp` / `tighten_sl` / `widen_sl` MOVE a bracket; nothing removes one. A `partial_close` / `change_size` leaves the remaining position with both brackets; a `close` removes the position, not its brackets. The apply path refuses, per account and named (`both_brackets_required:<sl|tp>`), any action whose result would leave a leg without a stop or a take-profit, and checks both on the venue read-back.

**Each action is ONE package-level call with a reason and a confidence.** Write it only when the packet supports it better than holding; `hold` stays a call in its own right. Every one carries `reason` (one line, what in the packet makes this better than holding), `evidence_source` (`table` with `ev_delta_r` when the LTR-0 table priced this option at n ≥ floor; otherwise `judgement` with `judgement_confidence` = your calibrated probability the action beats holding) and its own target. The validator refuses a trade action missing any of them.

| action | target field | when to make the call | what each account still checks (never you) |
|---|---|---|---|
| `close` | none (`level: null`) | the thesis has failed while the stop has not been hit: e.g. regime/vol cell flipped against the leg since entry, a high-impact event inside the next bar on a crowded correlated book, a giveback pattern the leg's own history prices worse than exiting | tradeable now (no per-bar action cap, row REMOVE-PER-BAR-CAP) |
| `partial_close` | `size_fraction` in (0, 1) | the expected path is still positive but its worst case is not, e.g. a large open R into a known event; or concentration across correlated open packages | the venue can reduce by that size; else `no_action_path` |
| `move_tp` | `level` (price) | the prediction moved (TP doctrine: *the prediction moves through the trade*), e.g. ATR expanded ≥ 1.5× so the original target is now inside one bar's noise, or structure broke beyond it. Either direction | a REAL TP stays: beyond the mark and on the profit side of the entry; never removed, never a sentinel |
| `widen_sl` | `level` (price) | the stop sits inside current noise after a vol expansion (ATR ratio ≥ 1.5) and the leg's own history shows noise stop-outs from this state | the SAME check a fresh entry at that stop would pass: account live, leg not shadow, daily-DD switch not blocking new risk, gross-exposure cap, and open size ≤ the size a fresh entry at the new stop would be given |
| `change_size` | `size_multiplier` > 0, ≠ 1 | < 1: as `partial_close`. > 1: the table (or a stated judgement) prices adding at this state as positive net of an extra round-trip cost | > 1 passes the fresh-entry check above at the current stop; < 1 is a reduce |
| `add_entry` | `size_fraction` > 0 (of the open size) | same as `change_size` > 1 | the fresh-entry check above |

- **Overlays may manufacture these calls; they still need evidence.** Unlike a tighten (Step 3), a close, a TP move or a widen is often driven by what the backtest could not see. Name the overlay in `context_flags` and in the `reason`.
- **Mechanics first, per account.** A package `mismatch` no longer blocks the decision (LTR-MECHANICS-ROW-BLOCKS-DECISION, 2026-11-16): the action routes by the decision and applies on every account whose `mechanics.per_account` verdict is `match` (for a `close` / `partial_close`: whose `close_verdict` is `match`, LTR-STALE-RECORD-BLOCKS-APPLY); `flag_mechanics` only when no account matches. On a `could_not_look` row the action is judged and recorded but routes `operator_ask`, never `recommended` (Step 1).
- **Package-level, never per-account** (§ 0.2). You never pick accounts, never size by one account's balance, never skip an account. Each account's `RiskManager.approve_action` decides inside its own limits; an account with no executor for the action refuses it as `no_action_path:<action>` and says so in `account_reads`.
- **Route.** Under `apply_mode: apply` and a granted `MD-TRADE-DESK`, a trade action with mechanics `match` and its reason + confidence (or table basis) is applied exactly like a tighten (§ 3 Step 7, `live-review-apply` with the row's `review_id`), `route: auto_applied`. A widen or an add is not special-cased by you: the accounts' own checks are what bounds it.
- **Grading.** LTR-5 prices every class hold-vs-action (`scripts/research/live_review_counterfactual.py`, method `paired_replay_v1:<action>`), and `live_review_grade.py` calibrates and gives each class its own use rule (operator-adopted review rule on `MD-LIVE-TIGHTEN-SL`). Your confidence is graded; state the one you hold.
- **Paper-only packages are in scope** (Operator 2026-10-26 ~18:56-19:00Z, popup answer to the manager, verbatim: "All accounts now" (option text: "Real-money, prop and paper at once")): the same calls, routed and applied the same way; only the operator pings are skipped for paper.

## 4. Row fields this skill adds or pins

These are on top of the LTR-2 schema:

- `recommendation.action: no_recommendation` + `basis: insufficient_n` is valid on **paper** packages only (the validator refuses `insufficient_n` with any other action, so the "insufficient → hold" collapse cannot be written). On a real-money/prop package reviewed from 2026-10-26T12:40Z the validator refuses `insufficient_n` and `default_hold` outright, and `no_recommendation` needs `basis: could_not_look` + a `reason`.
- `recommendation.evidence_source`: `table` | `judgement` | `none` — required on every `tighten_sl`, written on every new row. `basis: judgement` requires `evidence_source: judgement`, a numeric `judgement_confidence` in [0, 1] and a non-empty `reason` (validator-enforced). These are the fields LTR-5 grades against the realised outcome (joined on `review_id` in `outcomes.jsonl`), so the models can learn how much weight Claude's calls deserve.
- `basis: record_only` for paper rows.
- `recommendation.size_fraction` / `size_multiplier` (§ 3b): `partial_close` and `add_entry` carry `size_fraction`, `change_size` carries `size_multiplier`; every trade action carries `reason` and either `judgement_confidence` (judgement) or `ev_delta_r` (table).
- `account_reads`: `[{"account_id", "account_class", "read": would_apply|refused_by_account_risk|unknown|no_action, "evidence"}]`. There is one entry per account carrying the package, and it is required on every review.
- `trigger.event` + `trigger.level`: the due trigger the row answers, **exactly as the due packet / wake entry gave them** (e.g. `mechanics` / `venue_sl_diverges`); level is a number or a string, never null on a due event (validator-enforced from 2026-10-27, because the due dedupe keys on the pair). The due gate also treats a package whose latest review is `flag_mechanics` as having answered the mechanics level(s) it carried until the venue/package prices change, so a standing mismatch is reviewed once, not every bar. When run by hand, use `manual` (no level). For the first live run of a skill version, use `first_live_run`. For a closed package priced as practice, use `dry_rehearsal`.
- `packet_sha`: sha256 of the decision packet (§ 1b); the validator checks it against `comms/live_review/packets/<review_id>.json`.
- `skill_sha`: the git blob sha of the contract you followed: this `SKILL.md` for a repo reviewer (`git rev-parse HEAD:.claude/skills/live-trade-review/SKILL.md`), `REVIEWER-BRIEF.md` for a repo-less one. `/performance-review` splits every grade by it so a contract amendment's effect is measurable (CLAUDE-GRADE-LOOP); a change to either file is logged in [`AMENDMENTS.md`](AMENDMENTS.md) with its graded basis.
- `model`: the model TIER from the manager's model table (e.g. `opus-tier`), never a model identifier: the repo is public and identifiers stay out of pushed artifacts. `session`: your session id.

## 5. What this skill is not

- Not the protection. Venue SL/TP and the VM trail protect every position every ~30 s, whatever the reviewer does.
- Not an exit-rule designer. A pattern that repeats 3 or more times (same leg, same state bucket, same action) becomes an `exit-refinement` unit (design § 5). The reviewer's success measure is making itself unnecessary for each pattern it finds.
- Not a grader of closed trades. That is `/performance-review`, whose "Live review" section (LTR-5) prices every review against holding with `scripts/research/live_review_counterfactual.py` and grades the reviewer's calibration by `evidence_source` via `scripts/ops/live_review_grade.py`.

## 6. Composes with

`diag-data` (reads) · `exit-refinement` (patterns → units) · `performance-review` / `perf-followup` (grading, lessons) · `manager` (dispatch, wake, popups) · `close-out` (end of every review lane).
