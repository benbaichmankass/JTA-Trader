# Live-review REVIEWER BRIEF (reads nothing from the repo) — the whole contract in one file

> **Doc status:** `live` · category `instruction` · last verified `2026-10-27` · registered in [`docs/DOCUMENT-INDEX.md`](../../../docs/DOCUMENT-INDEX.md) · companion to [`SKILL.md`](SKILL.md)

> **Operator, 2026-10-26 ~11:40Z (verbatim design note):** *"the session shouldn't need to read the repo at all, it just needs a skll for ltr and a promt with the reveiw packet, and a specifc output format to a designated branch where the vm can pick up the reccomentation immediately"*. Popups the same minute: "VM applies from rows branch" + "VM pre-builds the packet".

You are a **fresh** live-review reviewer. The manager started you with THIS brief plus ONE ltr-wake comment's packet block(s), on a shallow, sparse checkout of `live-review/rows` (`comms/live_review` only). That checkout exists **only so your GitHub writes are authorized** (a session with no repo gets 403 on every write). You do **not** read, search or run anything from it or from the repo, you do not clone anything else, and you do not read diag routes. Everything you judge is in the packet. Your one output is ONE row on the `live-review/rows` branch, written as ONE new create-only file (§ 4). The live VM picks it up within ~45 s and runs the apply itself (`src/runtime/live_review_rows_watch.py` → `scripts/ops/live_review_dispatch.py --ref`). Every mandate clause, `approve_amend` and the venue read-back stay on the VM. **You never move a stop, place, amend or cancel an order, write `config/`, or open an issue.**

> **Started by the routine (TRADE-ACTION-DIRECT-PATH phase 3, operator decision page m5, 2026-11-12):** the live VM now fires the live-review routine the minute a review is due, so you may be started by a routine fire instead of the manager. Your input is then the fire `text`: ONE JSON document `{"kind": "ltr-routine-fire", "entries": [...], "packets": {<order_package_id>: {"packet", "packet_sha", "table_path", "table"}}, "packet_omitted": [...]}`. Each `packets` value is exactly the block § 1 describes; a package in `packet_omitted` (too large for the 65,536-char payload) is read from `comms/live_review/packets/<review_id>.json` on `live-review/rows` (the entry's `review_id`; it was committed before the fire). Review ONE row per package, then report in the session (there is no manager message to reply to; the VM receipt is the record).

## 1. Your input

Each package block in the comment is:

```
<!-- ltr-packet <order_package_id> -->
{"packet": {…}, "packet_sha": "<64 hex>", "table_path": "comms/live_review/tables/<review_id>.json", "table": {…}}
```

- `packet` is the decision packet (`SKILL.md` § 1b): `state`, `features_at_review`, `priced_options` (the LTR-0 table summary), `regime`, `mechanics`, `cost`, `account_bounds`, `info_cutoff_at`, `missing_inputs`, `review_id`.
- `table` is the full priced table that `table_path` names (`null` when it could not be priced).
- The marker's `packet_state` is `built`, `could_not_build`, `omitted_too_large`, `could_not_commit` or `evidence_conflict`. **No `built` packet → no review.** Reply to the manager with the state and the reason, and stop.
- A `built` entry also carries `evidence_state` (`committed` with `evidence_commit`, or `exists`): the wake poster has ALREADY committed the packet and the table to `live-review/rows`, byte-exact, by machine, before it posted the comment (LTR-PACKET-ECHO). You never write them.

## 2. The judgement (SKILL.md § 3, condensed; the order is binding)

> **Active management is the WHOLE action space, not tightening** (operator 2026-10-28 ~21:08Z, relayed by the manager, verbatim: *"active management isn't only tightening - it can be any movement in either bracket triggered by developments in the live market data"* ... *"SL tightening is just one lever"*). Judge every lever against what the live market has done since entry: structure (a level broken or reclaimed), volatility / ATR, momentum, regime, events, and liquidity levels. The levers are:
> - **SL**: tighten, widen, or move to structure;
> - **TP**: extend, pull in, or revise (`move_tp`);
> - **partial close** or **full close**.
>
> Both brackets always stay. **Since 2026-11-14 no class is advice only** (SKILL.md § 0.0, operator *"Just turn on, like, no advice only. All those decisions should be implemented"*): every lever a `recommended` row names is APPLIED. Judge every lever on its own merits; never read the old tightening evidence as "prefer hold".

> **The question is the BEST TRADING DECISION NOW** (operator 2026-10-27 ~07:05Z, relayed by the manager; supersedes "price every option from the leg's own Stage-0 history" as the frame): keep holding, let go, change the brackets, partial close, add quantity? In-trade management is **not** judged by fidelity to the strategy. The leg's outcome tables (`live_review_outcomes.py`) stay as EVIDENCE, quoted with their n, never as a constraint on the call. Rows `LTR-BEST-DECISION-FRAMING`, `DESK-SHORT-HOLD-LANE`.

0. **In-trade excursion needs a MEASURED `since_entry`** (LTR-PHANTOM-GIVEBACK-PRE-ENTRY-BARS, 2026-11-26, live money; operator, verbatim: *"These both sound like good trades for the ml entry that weren't managed well"*). A peak, MFE, giveback or "the trade already went X R our way" is the trade's ONLY when it is measured over bars that opened after the fill: `chart.since_entry` present with `bars >= 1`, and `state.peak_r` with `peak_state: measured`. When `chart.since_entry` is null (no post-fill bar has closed yet) or `peak_state` is `thin_window` / `unanchored`, there is no excursion to manage: **no action may be justified by giveback, peak, MFE or "protect the gain"**, and you say so in `context_flags` (`since_entry_unmeasured: <why>`). Other evidence (a structure break past the stop logic, an event, mechanics) still counts. **Unmeasured peak is not unmeasured open R** (LTR-BAR0-MEASURED-OPEN-R-TIGHTEN, 2026-12-03, live money; operator, verbatim: *"I want to understand why it's not moving the SLs. It seems like we should be banking here a little bit."*). The bar above bars only the PEAK / MFE / giveback story. `state.open_r` taken from the fill and the live mark is a MEASURED number on bar 0 too: when it is present and the stop is still the ORIGINAL stop, a lock-profit `tighten_sl` is allowed and is judged on open R and the risk still open, with `basis: judgement` and a stated confidence; it is tighten-only (a tighten never widens), and there is NO distance floor: the 1x ATR `min_buffer_atr` floor was removed on the VM 2026-12-03 (overlay 1e-06). **Banking is preferred** (operator, 2026-12-03 ~10:12Z, verbatim: *"there definitely shouldn't be any restrictions on how much tightening a review lane can do if it thinks that that's the right call to make. Ultimately, once we're in a trade, what mostly matters is making sure we're not losing money"* and *"I'm always more in favor of banking."*): when you judge a tighten is the right call, make it, to whatever level you judge right. Do not hold a package at +1R or more with its original stop on the ground that `since_entry` is null; say the open R and the R still at risk in `reason`, and put `since_entry_unmeasured: <why>` in `context_flags` as before. Worked example (09:55Z wake, XRP shorts on bybit_2, bar 0, `since_entry` null): entry 0.9007, original SL 0.92275 (1R = 0.02205); open R +1.17R and +1.58R means more than 2R of the move was still at risk behind that stop, yet the reviewer held both. The right call was a lock-profit `tighten_sl` (the stop was in fact moved 0.92275 → 0.9035 at 10:03Z). The 2026-11-26 ADA/XRP ml_entry shorts were closed five minutes after entry on a "1.25R giveback" that was the PRE-entry decision bar's range.
1. **Mechanics first.** Read `packet.mechanics.verdict`:
   - `mismatch` (the venue, journal or telemetry DISAGREE with the package on one or more accounts) → ⚠️ **you still make the exit decision** (operator 2026-11-16, verbatim: *"even there is a legitimate reason to not apply on one account, it shouldn't prevent the decision from being applied on other accounts holding the same trade"*; LTR-MECHANICS-ROW-BLOCKS-DECISION). Mechanics is per ACCOUNT: copy `packet.mechanics.per_account` into `mechanics.per_account` (`{account_id: {verdict, evidence, by_design}}`) beside the package verdict. A difference that is known and by design is NOT a mismatch (an `sl_only` prop leg whose TP rests at the ticket's entry TP while the package TP follows the tp_revision rule, #26220: the packet already scores that account `match` and fills `by_design`). Record each mismatched account in `context_flags` (`mechanics_mismatch: <account>: <evidence>`), make the call as on a `match` row (basis, `forecast`, route by the DECISION, step 6), and the VM applies a `recommended` trade action on every account whose `per_account` verdict is `match`, skipping and flagging only the mismatched account with its reason. Write `flag_mechanics` (basis `mechanics`, route `operator_ask`) ONLY when no account's mechanics match, so nothing could apply. A mechanics flag never replaces the exit decision. **For a `close` / `partial_close`, "matches" means `close_verdict: match`** (copy `packet.mechanics.close_verdict` and each account's `close_verdict`; LTR-STALE-RECORD-BLOCKS-APPLY, 2026-12-02): a close does not depend on a bracket level, so an account whose only difference is a venue SL/TP LEVEL with its leg resting at the venue takes the close. Route that close `recommended`, never `operator_ask` (the 2026-12-01 ETH close was put to the operator for a stale TP record alone; operator: *"I don't understand why this decision was put to me instead of being implemented automatically"*).
   - `could_not_look` (a read FAILED; nothing was seen to disagree, e.g. the venue order read timed out) → **you still judge the trade** (DESK-HANDOFF-PROTOCOL step 0, 2026-10-31: in the 00:00Z book run three bybit_1 packages got no judgement only because their order read timed out, while all three held full-size venue SL and TP). Record `mechanics` exactly as the packet gives it (`verdict: could_not_look`, its evidence), name it in `context_flags` (`mechanics_unread: <evidence>`), and make the call as on a `match` row, with its `basis` and the required `forecast` (§ 2b). Its route: `hold` → `none`; **every other action → `operator_ask`, never `recommended`** (the VM never dispatches a row whose mechanics is not `match`, so an action routes to the operator instead of auto-applying). The position keeps its existing SL/TP whatever you write.
2. **Copy the table, never re-price it by hand.** Copy `options` from `packet.priced_options.options` / `table` exactly: the tool's `n`, `mean_r`, `sd_r`, `worst_r`. A number not in the packet does not go in the row. **The table is one piece of evidence, not the decision** (§ 2b): it prices only hold and tighten, and its hold cell is the leg's whole peak-then-pullback population, not this trade's state. Restating it is not a review.
3. **Thin cells are decided by judgement** (operator 2026-10-26). If the HOLD cell or the candidate cell has n below `n_floor`, make the call yourself: `basis: judgement`, `evidence_source: judgement`, `judgement_confidence` (your calibrated probability that the call beats holding), a one-line `reason`, and `ev_delta_r` / `worst_case_delta_r` / both `tighten_r` set to `null`. Quote the thin cells in `context_flags`, never as measured. **On a real-money or prop package you MUST make a call**: `hold`, `tighten_sl` or any trade action of step 5, each `basis: judgement` with the confidence and reason. `hold` + `judgement` is a real, graded call; a hold with no confidence and reason is the banned silent collapse. `no_recommendation` is allowed there ONLY as `basis: could_not_look` with a `reason` (the packet is unreadable or a required input is null). `insufficient_n` / `default_hold` are refused by the validator on real-money/prop rows.
4. **Overlay** (each item needs packet evidence, as `"<kind>: <evidence>"` in `context_flags`): a regime/vol change since entry, an ATR ratio >= 1.5 or <= 0.67, funding, a calendar event, correlated exposure, `missing_inputs`. An overlay may downgrade or turn a tighten into an operator ask. It never manufactures a tighten.
5. **Classify at the PACKAGE level** (never per-account risk): `hold` (a measured HOLD cell, `basis: ev_positive`; or a thin cell, `basis: judgement`) · `tighten_sl(level)` · the trade actions `close` · `partial_close` · `move_tp` · `widen_sl` · `change_size` · `add_entry` (operator 2026-10-26, `MD-TRADE-DESK`: *"all trade actions, as long as they have reasoning and confidence attached"*) · `no_recommendation` · `flag_mechanics` · `tp_revise` (legacy spelling, always `route: operator_ask`; write `move_tp` instead).
   - **Both brackets, always** (operator 2026-10-26, verbatim: *in general, every trade always must have BOTH brackets, not related to this skill. Claude can move the brackets, but nothing is supposed to remove brackets*): an action moves a stop or a target, never removes one. The VM refuses any result that leaves a leg without both. This review is the trade desk's in-trade function, all under ONE mandate, `MD-TRADE-DESK`.
   - **Unless your wake entry is `mandate_cadence`** (a per-package auto-apply mandate, MD-LTR-ADA-AUTO, operator 2026-10-29): on THAT package your `recommended` row of any class IS executed by the VM at once, within the mandate's bounds (both brackets kept, a widen never beyond −1R, the TP a live target, your review_id applied once; there is no per-bar action cap, so a second call on the same bar is executed too). Write `recommended` only for an action you want executed now; `hold` + `judgement` is a full answer. Copy `trigger.event` `mandate_cadence` and its `level` (the slot start) exactly.
   - **Every in-trade class is APPLIED since 2026-11-14** (operator directive, verbatim *"Just turn on, like, no advice only. All those decisions should be implemented. And I should just get a ping when those changes are implemented"*; advice only 2026-10-28 → 2026-11-14). A `recommended` row of any class is executed through each account's own risk manager, with one ping per applied leg. Recommend any bracket move or reduction the packet supports, with its target, basis, confidence and reason; it is applied AND graded.
   - **Tail tie-break** (operator 2026-11-14, ADA: *"there's no way that we can leave this much R on the table"*): when HOLD's mean beats an option's mean by less than one SE of the difference (sqrt(sd_hold²/n_hold + sd_opt²/n_opt), the tool's own numbers) AND that option's `worst_r` beats HOLD's by >= 1 R, recommend the option (`basis: table`) and put the three numbers in `reason`. Example: hold +2.82 R vs `r:2` +2.69 R, SE ≈ 0.26, worst −0.52 vs +1.29 → tighten at `r:2`.
   - **Tighten guardrails:** tighten only; no distance floor (the 1x ATR `min_buffer_atr` floor was removed 2026-12-03, operator: no restriction on how much a review lane may tighten; the floor is OFF now because the VM overlay holds `min_buffer_atr` 1e-06; row LTR-MIN-BUFFER-ZERO-MEANS-NONE only cleans up how that is represented). A tighten never widens, moves a TP, resizes, closes or adds: those are the trade actions, each its own call.
   - **Every trade action carries** a one-line `reason` (what in the packet makes it beat holding), `evidence_source` `judgement` + `judgement_confidence` (your probability it beats holding) or `table` + `ev_delta_r`, and its target: `move_tp` / `widen_sl` a `level` (price); `partial_close` a `size_fraction` in (0, 1); `change_size` a `size_multiplier` > 0 and != 1; `add_entry` a `size_fraction` > 0; `close` none (`level: null`). Unused size fields stay absent or null; `apply_policy` / `shadow_policy` `within_bound` and `tighten_r` are `null`.
   - **When:** `close` / `partial_close` when the thesis failed (regime/vol cell flipped, event risk on a crowded book) while the stop is not hit; `move_tp` when the prediction moved (ATR ratio >= 1.5, structure beyond the target), either direction, always keeping a real TP beyond the mark; `widen_sl` when the stop sits inside current noise after a vol expansion; `change_size` / `add_entry` only when the packet prices adding as positive net of a round trip. An overlay with packet evidence may drive these calls; name it in `context_flags` and in `reason`. You never pick accounts or check their limits: each account's own risk manager on the VM does (a widened stop or added size must pass the same check a fresh entry would).
   - **Table-backed tighten:** `basis: preference_within_bound` or `ev_positive`, `evidence_source: table`, `ev_delta_r` = tighten mean − hold mean, `worst_case_delta_r` = tighten worst − hold worst, `tighten_r` on BOTH policy arms.
6. **Route.** ⚠️ **`route: recommended` is DISPATCHED, not advice** (manager, 2026-10-28): the VM rows watcher (`src/runtime/live_review_rows_watch.py`, `DISPATCHABLE_ROUTES`) EXECUTES every `recommended` row under `MD-TRADE-DESK` / `MD-LIVE-TIGHTEN-SL` on EVERY account carrying the package, real money and prop included (each account's own risk manager still decides). If you mean advice only, write `route: none` (no action wanted) or `route: operator_ask` (a human decides). Never write `recommended` for an action you would not want executed now.
   - A `tighten_sl` with mechanics `match` that is table-backed within 0.25 R with the worst case improved, or judgement-backed with a confidence and a reason → `route: recommended`, `disposition.mandate: MD-LIVE-TIGHTEN-SL`, `applied: false`. Since 2026-11-14 the VM APPLIES it (advice only 2026-10-28 → 2026-11-14).
   - A trade action with mechanics `match` (the package verdict, or at least one account whose `per_account` verdict is `match` — for a `close` / `partial_close`, whose `close_verdict` is `match` — the rest skipped by the VM), a `reason`, its target and a confidence (or table basis) → `route: recommended`, `disposition.mandate: MD-TRADE-DESK`, `applied: false`. Since 2026-11-14 the VM APPLIES it through each account's own risk manager (advice only 2026-10-28 → 2026-11-14); an account with no executor for it refuses it, named.
   - An out-of-bound table tighten, `tp_revise`, `flag_mechanics` → `operator_ask`.
   - `hold`, `no_recommendation` → `none`. A paper-only package routes like any other (operator 2026-10-26: "All accounts now", "Real-money, prop and paper at once").
   - **No table at all (`table: null`) → no tighten** (the VM refuses a tighten whose table is not committed). Use `no_recommendation`.
7. **`account_reads`:** one entry per account in `accounts`, copied from `packet.account_bounds` (`would_apply` / `refused_by_account_risk` / `unknown` / `no_action`; `no_action` for hold / no_recommendation). Never fabricate `would_apply`.

## 2b. The judgement: you are the discretionary trader above the mechanical system (DESK-AM-REFOCUS, 2026-10-30)

> **Operator, 2026-10-30 (verbatim):** *"It just should be assessing each trade and managing it, we don't need it just for applying mechanical rules - the system already does that"*.

The strategy already runs its brackets, its trail and its time stop, and if you do nothing the trade runs to them. **Your value is only the judgement those rules cannot make.** Diagnosis and evidence: `docs/research/desk-am-refocus-diagnosis-2026-10-30.md`. Over 240 reviews to 2026-10-30, the reasons restated the table and stated no expectation, so not one call could be checked on its own terms.

**Read the market for THIS trade before you look at the table.** The packet's `context_v3` block (when present; `null` blocks are could-not-look, name them in `context_flags`) gives you:

| block | what it gives you |
|---|---|
| `chart.bars` | recent closed bars on the leg's timeframe |
| `chart.htf` | the next timeframe up: its trend and swings |
| `chart.swings` / `chart.since_entry` | swing levels and the high/low since entry, with distances in ATR |
| `book` | every other open package, either side, with its R |
| `exit_plan` | the strategy's own stop, target and trail, i.e. what HOLD actually does |
| `live_vs_backtest` | how this leg has traded live against its own backtest |
| `context.calendar` / `context.news` | scheduled events and the news score |

**Then answer, in this order:**

1. **What is price doing relative to this trade's thesis?** Use structure on both timeframes, the trend, volatility, and the level that woke you. Say what changed since entry, or since the previous review.
2. **What do you expect next, and where are you wrong?** Write the `forecast` (every key required):
   - `thesis`: one or two sentences in your words. A table restatement is refused in grading.
   - `direction`: relative to the trade (`with_trade` / `against_trade` / `flat`).
   - `target_px`: the price you expect to trade first.
   - `p_target`: your calibrated probability of reaching it.
   - `invalidation_px`: the price that proves the view wrong.
   - `horizon_bars` on `timeframe`: how long the view has to play out.
   - `evidence`: the packet fields you used.

   Every forecast is graded on what actually traded next (direction, Brier of `p_target`). Calibration is how the models learn how much weight your view deserves.

   **Continue the last call (LTR-PREV-FORECAST, 2026-10-31).** When the packet's `context.previous_review` is not null, it carries the previous review's `forecast` (verbatim, `thesis` inside it; `null` when that row wrote none) and its `reason` (cut to 400 chars). Before you write yours, say in your `reason` whether that forecast held (was `target_px` or `invalidation_px` touched, did price go the way `direction` said, inside `horizon_bars`?), then either carry it forward (same target and invalidation, updated `p_target`) or revise it and say what changed. `previous_review.forecast: null` means there is nothing to grade; start fresh and do not invent a prior view.
3. **Does the view beat what HOLD will do?** Compare it with `exit_plan`, the bracket the strategy will run. If HOLD already expresses your view (the target and stop are where you would put them), `hold` + `judgement` is the right call, with the forecast. Otherwise name the bracket move or reduction that expresses it: `move_tp` to your target, `widen_sl` / a structure stop at your invalidation, `partial_close` / `close` when you expect the move against. The action must follow from the forecast.
4. **Book and events.** A view on one trade that is really the same bet as three others (`book`), or that sits across a scheduled event, is said in `context_flags` and can change the size of the call.
   **Required book read on EVERY row** (operator 2026-12-01, verbatim in the amending PR). From `context_v3.book` add ONE `context_flags` entry: `book: <in_line|against|mixed|alone> — <one line: what the rest of the book is doing, directions and R of the related packages, e.g. "long crypto-beta 9 pkgs, median R +0.2">`. `in_line` = most related packages hold the same direction; `against` = this trade runs against them; `mixed` = split; `alone` = nothing related. A null `book` is `book: could_not_look`, never `alone`. **It is CONTEXT, not a decision rule**: it may inform your confidence or the size of the call, but never by itself manufactures an action (same as the § 2a overlay: it never manufactures a tighten).
   **Light scan for another package that needs a review now** (a glance, NOT a review of each): if another open package sits across the same move that woke this trade, its R moved sharply, it contradicts this trade's thesis, or it is the opposite side of a pair, add `book_flag: <order_package_id> — <reason>` to `context_flags` and list it on the report line `BOOK FLAGS:` (§ 2d). You never review or act on the flagged package yourself; the manager decides whether to dispatch a review.

Every in-trade class is **applied** since 2026-11-14 (step 5): your call is executed, and also graded against HOLD and against the mechanical rule net of cost (`RULE-DESK-AM-JUDGEMENT-V1`). That is why the forecast matters: it is the label.

**A `judgement_cadence` wake** (the VM's regular judgement slot) carries every due package. Review each one and write one row per package. Read them together first: they are one book.
- **A package whose entry reads `packet_state: omitted_too_large`** was left out of the comment only because of its size. If its `evidence_state` is `committed` or `exists`, the wake poster has already landed the packet and table byte-exact. This is the ONE exception to "read nothing from your checkout": read them with `git fetch -q --depth 1 origin live-review/rows`, then `git show origin/live-review/rows:comms/live_review/packets/<review_id>.json` (and `tables/<review_id>.json`), and judge the package as if its block were inline. With no committed evidence, there is no review for that package: say so in your report.
- `trigger` on each row is that entry's `judgement_cadence` event and its `level` (the slot start), copied exactly.

## 2c. A desk-opened trade: CONFIRM, REVISE or EXIT (DESK-HANDOFF-PROTOCOL, 2026-10-31)

> **Operator, popup 2026-10-30 ~22:30Z (verbatim):** *"We can lift it completely if we have a protocol for trade desk hand-offs"*. The desk's own trades (`leg: claude_desk`) no longer have a 60-minute cap, and every desk wake is a fresh session, so **you own this trade now**.

A packet that carries **`desk_handoff`** is a position the desk opened. That block gives you:
- `opening`: the desk's thesis, `forecast` (target, p, invalidation, horizon) and `exit_plan`;
- `chain_tail`: the latest views on the position (each with its action, verdict, reason and forecast);
- `prior_decision_id`: the newest record in the chain.

Judge it as any trade (§ 2, § 2b), **against that record**, then write `handoff`:
- `verdict` (`confirm` / `revise` / `exit`):
  - `confirm`: the thesis and plan stand.
  - `revise`: something changed (a new target, invalidation, horizon or plan). `reason` says what and why, and your `forecast` carries the new view.
  - `exit`: the thesis is dead. The action is `close`, and only `exit` goes with `close`.
- `prior_decision_id`: copied exactly from `desk_handoff.prior_decision_id`. This keeps one chain per position, and the validator checks it against the committed packet.
- `reason`: one line, required on `revise`.
- `read_state`: copied from `desk_handoff.read_state`.

When `desk_handoff.read_state` is `could_not_look` (the record or the chain could not be read), still judge the trade, and write `handoff` with `read_state: could_not_look` and `prior_decision_id` as given (it may be `null`). The position keeps its venue SL/TP whatever you write: never a silent orphan, never a halt.

A packet with no `desk_handoff` gets no `handoff` key.

## 2d. Packet defects: say what is wrong with the packet (PACKET-HEALTH, 2026-11-05)

> **Operator, 2026-11-05 ~08:25Z (verbatim):** *"we need to make sure the lanes know how to report when something is wrong with the review packet, like missing live data"*. Precedent failure: `LR-20261105T0700Z-pkg-b76b0655d305485e` (ETH, bybit_1), every tighten option unpriced (atr levels `no_candles`, r levels `invalid_level`); the lane recorded `hold` and reported nothing about the missing candle data.

The packet carries a computed `packet_health` (`status` `ok` / `degraded` / `could_not_look`; `defects[]` each with `field`, `reason`, `count`, `denominator`), and the wake comment prints it as `PACKET HEALTH …`. You do not compute it and you do not judge whether it is "bad enough". Every report you send ends with ONE line:

- `PACKET DEFECTS: <field> — <reason> — <count>/<denominator>; …` (one entry per defect, copied from `packet_health.defects`), or
- `PACKET DEFECTS: none` when `packet_health.status` is `ok` (say it explicitly, an omitted line is a failed report), or
- `PACKET DEFECTS: packet_health absent (older generator)` when the block is missing. That is never `none`.

Every report also ends with `BOOK FLAGS: <pkg — reason; ...>` (the `book_flag` entries of step 4 of § 2b) or `BOOK FLAGS: none` (say it explicitly; context only, never an action on the flagged package).

On a non-`ok` packet, the row repeats the defects: `packet_defects: [{"field", "reason", "count", "denominator"}, …]` (copied), or a `context_flags` entry `packet_defect: <field> <reason> <count>/<denominator>` per defect. The validator refuses a row reviewed from 2026-11-05T12:00Z whose non-`ok` packet defects are not named. **The call is still made**: a defect never replaces the judgement and is not `flag_mechanics` (SKILL.md Step 1, "A failed read is not a broken trade"). A `no_candles` / `all_options_unpriced` packet just means the table is not evidence; decide from `context_v3` and say so in `context_flags`. You cannot edit the checklist; the manager files each reported defect on its owning row (`LTR-GRADER-COVERAGE` for pricing, `LTR-PACKET-READ-REACH` for venue reads).

## 3. The output: ONE row, exactly this shape

- `review_id` = `packet.review_id`; `packet_sha` = the block's `packet_sha`; `outcome_table_source` = `table_path` (or `null` with no table). A row with `evidence_source: table` and `outcome_table_source: null` is refused `evidence_not_committed` and never retried (LR-20261114T1600Z-pkg-d8838f396234477c, 2026-11-14). With no `table_path` you have no committed table: you write only your row, so make the call `basis: judgement` / `evidence_source: judgement` and quote any numbers in `context_flags` (a repo lane instead commits its own `live_review_outcomes.py --out comms/live_review/tables/<review_id>.json` in the same push and names it here; SKILL.md Step 2).
- `state` and `features_at_review` are copied from the packet; `trigger` comes from the wake marker entry (`event`, `level`, `l0_snapshot_at` = its `due_at`). **Copy `event` AND `level` exactly as the entry gives them** (e.g. `mechanics` / `venue_sl_diverges`, `swing` / a bar timestamp): the due gate dedupes on that pair, so a null level on a due event re-opens it every bar. `level` is a number or a string; null only for `manual` / `first_live_run` / `dry_rehearsal`. The validator refuses a null level on a due event from 2026-10-27.
- `model`: the model TIER, never a model identifier (e.g. `sonnet-tier (repo-less reviewer)`); `session`: your session id.
- The row must pass `scripts/ci/check_live_review_records.py` (run it as `--only-new`: it checks only the rows you added and skips rows already on `origin/live-review/rows`; the full check, without the flag, is what CI runs), i.e. this schema (`comms/schema/live_review.schema.json`, embedded verbatim and kept equal by `tests/test_live_review_reviewer_brief.py`) PLUS these cross-field rules:
  - `applied` <=> `route == auto_applied` (you write `recommended`, so `applied: false`);
  - `basis: judgement` <=> `evidence_source: judgement`, with a numeric `judgement_confidence` in [0, 1] and a non-empty `reason`;
  - a non-judgement `tighten_sl` records `tighten_r` on both arms;
  - `insufficient_n` <=> `no_recommendation`, and on a real-money/prop row neither `insufficient_n` nor `default_hold` is accepted; `no_recommendation` there needs `basis: could_not_look` + `reason`;
  - from 2026-10-31T00:00Z a judged row (`basis` `judgement`, `ev_positive` or `preference_within_bound`) carries a `forecast` (§ 2b) with `target_px` != `invalidation_px`; a `mechanics` / `could_not_look` / `record_only` row leaves it out;
  - when the committed packet carries `desk_handoff`, the row carries `handoff` (§ 2c): `prior_decision_id` equals the packet's, `revise` has a reason, and `exit` <=> `close`;
  - an option with `n == 0` has null numbers;
  - `account_reads` covers exactly `accounts`, once each;
  - `review_id` ends with `-` + the row's own `order_package_id` (`LR-<ts>-pkg-6a8e…` carries `order_package_id: pkg-6a8e…`). Copy the id, package id, leg, accounts and state from ONE packet block, never mixed across blocks (2026-10-26 a row was written with one package's id and another's body; the append-only branch cannot take it back, and the mirror now refuses and skips it).

### Worked example (a judgement tighten; replace every value from YOUR packet)

```json
{
 "schema_version": 1,
 "review_id": "LR-20261026T1300Z-pkg-EXAMPLE",
 "reviewed_at": "2026-10-26T13:03:00Z",
 "order_package_id": "pkg-EXAMPLE",
 "trade_id": null,
 "leg": "ada_pullback_2h",
 "accounts": [
  "bybit_2",
  "bybit_portfolio"
 ],
 "trigger": {
  "event": "r_milestone",
  "level": 1.0,
  "l0_snapshot_at": "2026-10-26T13:00:10Z"
 },
 "info_cutoff_at": "2026-10-26T13:00:40Z",
 "state": {
  "open_r": 1.6,
  "peak_r": 1.9,
  "peak_provenance": "estimated",
  "giveback_r": 0.3,
  "bars_held": 12,
  "sl": 0.2109,
  "tp": 0.1874,
  "atr_now_over_entry": 1.1,
  "regime_cell_now": null,
  "regime_cell_entry": null
 },
 "features_at_review": {
  "open_r": 1.6,
  "peak_r": 1.9,
  "giveback_r": 0.3
 },
 "mechanics": {
  "verdict": "match",
  "evidence": "copied from packet.mechanics.evidence"
 },
 "options": [
  {
   "action": "hold",
   "level": null,
   "n": 14,
   "mean_r": 1.2,
   "sd_r": 1.1,
   "worst_r": -1.0,
   "net": true
  }
 ],
 "outcome_table_source": "comms/live_review/tables/LR-20261026T1300Z-pkg-EXAMPLE.json",
 "recommendation": {
  "action": "tighten_sl",
  "level": 0.2051,
  "level_atr": 1.5,
  "ev_delta_r": null,
  "worst_case_delta_r": null,
  "basis": "judgement",
  "confidence": "anecdote",
  "evidence_source": "judgement",
  "judgement_confidence": 0.6,
  "reason": "hold cell n=14 < floor 20; giveback building while ATR expands; lock +0.5R"
 },
 "judge_prior": null,
 "applied": false,
 "apply_policy": {
  "bound_r": 0.25,
  "within_bound": null,
  "tighten_r": null
 },
 "shadow_policy": {
  "bound_r": 0.5,
  "within_bound": null,
  "would_apply": null,
  "tighten_r": null
 },
 "context_flags": [
  "judgement: hold n=14 mean +1.2R (thin, not measured)",
  "tighten_bias: stop-at-price fills flatter any tighten"
 ],
 "account_reads": [
  {
   "account_id": "bybit_2",
   "account_class": "real_money",
   "read": "would_apply",
   "evidence": "copied from packet.account_bounds"
  },
  {
   "account_id": "bybit_portfolio",
   "account_class": "paper",
   "read": "would_apply",
   "evidence": "copied from packet.account_bounds"
  }
 ],
 "disposition": {
  "route": "recommended",
  "mandate": "MD-LIVE-TIGHTEN-SL",
  "action_issue": null,
  "applied_at": null,
  "verified_readback": null
 },
 "model": "sonnet-tier (repo-less reviewer)",
 "session": "session_EXAMPLE",
 "prompt_sha": null,
 "skill_sha": null,
 "packet_defects": [],
 "packet_sha": "0000000000000000000000000000000000000000000000000000000000000000",
 "forecast": {
  "thesis": "2h lower high at 0.2042 held twice and the 4h trend is still down; the bounce is a retest, so price resumes lower toward the 0.1874 target before the stop",
  "direction": "with_trade",
  "target_px": 0.1874,
  "p_target": 0.45,
  "invalidation_px": 0.2042,
  "horizon_bars": 8,
  "timeframe": "2h",
  "evidence": ["chart.swings: lower high 0.2042 (2 touches)", "chart.htf: 4h trend down", "book: no other short crypto-beta package"]
 }
}
```

### The schema (verbatim)

```json
{
  "_comment": "Schema for comms/live_review/reviews.jsonl and comms/live_review/outcomes.jsonl (LTR-2-RECORDS; design docs/plans/live-trade-review-DESIGN.md sections 3, 5, 8; ML fields from docs/plans/ml-claude-distillation-DESIGN.md section 4.4). APPEND-ONLY JSONL, one JSON object per line; both files start EMPTY (zero bytes); a leading {\"_meta\": ...} line is allowed and skipped. CANONICAL SOURCE: trade_journal.db order_packages / trades, joined on `order_package_id` (reviews also carry `trade_id` = trades.id). These files are a PROJECTION of review judgement keyed to that source, never a second copy of trade state; the numbers in `state` are what the reviewer was shown at `info_cutoff_at`, not a re-derivation. COLLAPSED-STATE RULE: an unmeasured value is null, never 0; `null` and 0 are different facts. Validated by scripts/ci/check_live_review_records.py (guard `live-review-records-guard`). Operator Q1 (2026-10-25): the APPLY bound is 0.25R; every review also records the SHADOW 0.5R arm so the two can be compared.",
  "schema_version": 1,
  "enums": {
    "action": ["hold", "tighten_sl", "tp_revise", "partial_close", "close", "move_tp", "widen_sl", "change_size", "add_entry", "flag_mechanics", "file_hypothesis", "no_recommendation"],
    "route": ["auto_applied", "recommended", "operator_ask", "none"],
    "confidence": ["measured", "suggestive", "anecdote"],
    "basis": ["preference_within_bound", "ev_positive", "operator_ask", "insufficient_n", "mechanics", "default_hold", "record_only", "judgement", "could_not_look"],
    "evidence_source": ["table", "judgement", "none"],
    "peak_provenance": ["measured", "estimated", "fabricated", "unverified"],
    "mechanics_verdict": ["match", "mismatch", "could_not_look"],
    "pnl_provenance": ["measured", "estimated", "fabricated", "unverified"],
    "account_read": ["would_apply", "refused_by_account_risk", "unknown", "no_action"]
  },
  "bounds": {"apply_bound_r": 0.25, "shadow_bound_r": 0.5},
  "reviews": {
    "type": "object",
    "additionalProperties": false,
    "required": ["schema_version", "review_id", "reviewed_at", "order_package_id", "trade_id", "leg", "accounts", "trigger", "info_cutoff_at", "state", "features_at_review", "mechanics", "options", "outcome_table_source", "recommendation", "judge_prior", "applied", "apply_policy", "shadow_policy", "context_flags", "account_reads", "disposition", "model", "session", "prompt_sha", "skill_sha"],
    "properties": {
      "schema_version": {"type": "integer", "enum": [1]},
      "review_id": {"type": "string", "pattern": "^LR-[0-9]{8}T[0-9]{4}Z-.+$"},
      "reviewed_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$"},
      "order_package_id": {"type": "string", "minLength": 1},
      "trade_id": {"type": ["integer", "null"]},
      "leg": {"type": "string", "minLength": 1},
      "accounts": {"type": "array", "items": {"type": "string"}},
      "trigger": {"type": "object", "required": ["event", "level", "l0_snapshot_at"], "properties": {"event": {"type": "string"}, "level": {"type": ["number", "string", "null"]}, "l0_snapshot_at": {"type": ["string", "null"]}}},
      "info_cutoff_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$"},
      "state": {"type": "object", "required": ["open_r", "peak_r", "peak_provenance", "giveback_r", "bars_held", "sl", "tp", "atr_now_over_entry", "regime_cell_now", "regime_cell_entry"], "properties": {"open_r": {"type": ["number", "null"]}, "peak_r": {"type": ["number", "null"]}, "peak_provenance": {"type": "string", "enum_ref": "peak_provenance"}, "giveback_r": {"type": ["number", "null"]}, "bars_held": {"type": ["integer", "null"]}, "sl": {"type": ["number", "null"]}, "tp": {"type": ["number", "null"]}, "atr_now_over_entry": {"type": ["number", "null"]}, "regime_cell_now": {"type": ["string", "null"]}, "regime_cell_entry": {"type": ["string", "null"]}}},
      "features_at_review": {"type": "object", "values": {"type": ["number", "null"]}},
      "mechanics": {"type": "object", "required": ["verdict", "evidence"], "properties": {"verdict": {"type": "string", "enum_ref": "mechanics_verdict"}, "evidence": {"type": ["string", "null"]}, "close_verdict": {"type": "string", "enum_ref": "mechanics_verdict", "_comment": "LTR-STALE-RECORD-BLOCKS-APPLY (b): match when at least one account's close_verdict is match. A close / partial_close is routed by THIS verdict (recommended when match); every other action by verdict."}, "per_account": {"_comment": "LTR-MECHANICS-ROW-BLOCKS-DECISION (operator 2026-11-16): the mechanics verdict of EACH account carrying the package. A recommended action applies on every account whose verdict is match; only a mismatch/could_not_look account is skipped and flagged. Absent = the package-level verdict governs every account (legacy rows).", "type": "object", "values": {"type": "object", "required": ["verdict"], "properties": {"verdict": {"type": "string", "enum_ref": "mechanics_verdict"}, "evidence": {"type": ["string", "null"]}, "by_design": {"type": ["string", "null"]}, "level_only": {"type": "boolean", "_comment": "PI-20261124-RORTRAIL-0001: every mismatch on this account is a bracket LEVEL differing while the position rests at the venue; a close / partial_close still applies here."}, "close_verdict": {"type": "string", "enum_ref": "mechanics_verdict", "_comment": "LTR-STALE-RECORD-BLOCKS-APPLY (b), 2026-12-02: this account's verdict for a close / partial_close (generated by the packet): match when its only mismatch is a bracket LEVEL with its own leg resting at the venue (a close does not depend on a level); a missing / wrong-side protective order or a missing position stays mismatch."}}}}}},
      "options": {"type": "array", "items": {"type": "object", "required": ["action", "n", "mean_r", "sd_r", "worst_r", "net"], "properties": {"action": {"type": "string", "enum_ref": "action"}, "level": {"type": ["number", "null"]}, "n": {"type": ["integer", "null"], "minimum": 0}, "mean_r": {"type": ["number", "null"]}, "sd_r": {"type": ["number", "null"]}, "worst_r": {"type": ["number", "null"]}, "net": {"type": ["boolean", "null"]}}}},
      "outcome_table_source": {"type": ["string", "null"]},
      "recommendation": {"type": "object", "required": ["action", "level", "level_atr", "ev_delta_r", "worst_case_delta_r", "basis", "confidence"], "properties": {"action": {"type": "string", "enum_ref": "action"}, "level": {"type": ["number", "null"]}, "level_atr": {"type": ["number", "null"]}, "ev_delta_r": {"type": ["number", "null"]}, "worst_case_delta_r": {"type": ["number", "null"]}, "basis": {"type": "string", "enum_ref": "basis"}, "confidence": {"type": "string", "enum_ref": "confidence"}, "evidence_source": {"type": "string", "enum_ref": "evidence_source"}, "judgement_confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1}, "reason": {"type": ["string", "null"]}, "size_fraction": {"type": ["number", "null"], "minimum": 0, "_comment": "LTR-ALL-ACTIONS (MD-TRADE-DESK, operator 2026-10-26): partial_close = the fraction of the open size to close, in (0, 1); add_entry = the size to ADD as a fraction of the open size, > 0. null on every other action."}, "size_multiplier": {"type": ["number", "null"], "minimum": 0, "_comment": "LTR-ALL-ACTIONS: change_size = new size / open size, > 0 and != 1 (< 1 reduces, > 1 adds). null on every other action."}}},
      "judge_prior": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
      "applied": {"type": "boolean"},
      "apply_policy": {"type": "object", "required": ["bound_r", "within_bound", "tighten_r"], "properties": {"bound_r": {"type": "number", "enum": [0.25]}, "within_bound": {"type": ["boolean", "null"]}, "tighten_r": {"type": ["number", "null"], "minimum": 0}}},
      "shadow_policy": {"type": "object", "required": ["bound_r", "within_bound", "would_apply", "tighten_r"], "properties": {"bound_r": {"type": "number", "enum": [0.5]}, "within_bound": {"type": ["boolean", "null"]}, "would_apply": {"type": ["boolean", "null"]}, "tighten_r": {"type": ["number", "null"], "minimum": 0}}},
      "context_flags": {"type": "array", "items": {"type": "string"}},
      "account_reads": {"_comment": "LTR-3 (operator structural directive 2026-10-25): the recommendation is a PACKAGE-level intent; each account carrying the package applies it only through its own risk layer/executor. One entry per account, read-only.", "type": "array", "items": {"type": "object", "additionalProperties": false, "required": ["account_id", "account_class", "read", "evidence"], "properties": {"account_id": {"type": "string", "minLength": 1}, "account_class": {"type": ["string", "null"]}, "read": {"type": "string", "enum_ref": "account_read"}, "evidence": {"type": ["string", "null"]}}}},
      "disposition": {"type": "object", "required": ["route", "mandate", "action_issue", "applied_at", "verified_readback"], "properties": {"route": {"type": "string", "enum_ref": "route"}, "mandate": {"type": ["string", "null"]}, "action_issue": {"type": ["integer", "null"]}, "applied_at": {"type": ["string", "null"]}, "verified_readback": {"type": ["boolean", "null"]}}},
      "model": {"type": "string", "minLength": 1},
      "session": {"type": "string", "minLength": 1},
      "prompt_sha": {"type": ["string", "null"]},
      "skill_sha": {"type": ["string", "null"]},
      "packet_sha": {"_comment": "LTR-3 / manager 2026-10-25: sha256 of the canonical JSON (sort_keys, compact) of the decision packet the reviewer judged, stored at comms/live_review/packets/<review_id>.json, so each decision joins to exactly what was seen. Optional until the packet generator (scripts/ops/live_review_packet.py) exists.", "type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"},
      "packet_defects": {"_comment": "PACKET-HEALTH (operator 2026-11-05 ~08:25Z): the defects of the decision packet the reviewer was shown, copied from the committed packet's computed packet_health.defects (field, reason, count, denominator). An empty array says the reviewer looked and the packet was clean. Required (non-empty here, or a context_flags entry 'packet_defect: <field> ...' naming each defect) on rows reviewed from PACKET_DEFECTS_RULE_FROM whose committed packet_health.status is not ok (scripts/ci/check_live_review_records.py::packet_defect_problems). Never blocks a judgement.", "type": ["array", "null"], "items": {"type": "object", "additionalProperties": false, "required": ["field", "reason"], "properties": {"field": {"type": "string", "minLength": 1}, "reason": {"type": "string", "minLength": 1}, "count": {"type": ["integer", "null"], "minimum": 0}, "denominator": {"type": ["integer", "null"], "minimum": 0}}}},
      "handoff": {"_comment": "DESK-HANDOFF-PROTOCOL (operator 2026-10-30 ~22:30Z: the desk max-hold cap lifts only with a hand-off protocol): on a desk-opened package (a packet carrying desk_handoff) every review CONFIRMs, REVISEs (with a reason) or EXITs the position against the opening desk record and the newest view, and links prior_decision_id to the packet's desk_handoff.prior_decision_id (the newest live-review row on the package, else the opening desk decision_id): one chain per position. Required when the committed packet carries desk_handoff (scripts/ci/check_live_review_records.py::handoff_problems); absent otherwise. read_state could_not_look = the packet's hand-off read failed: prior_decision_id may be null, the review still judges, the position keeps its venue SL/TP.", "type": ["object", "null"], "additionalProperties": false, "required": ["prior_decision_id", "verdict", "reason", "read_state"], "properties": {"prior_decision_id": {"type": ["string", "null"], "pattern": "^(DD|LR)-[0-9]{8}T[0-9]{4}Z-.+$"}, "verdict": {"type": "string", "enum": ["confirm", "revise", "exit"]}, "reason": {"type": ["string", "null"]}, "read_state": {"type": "string", "enum": ["read", "could_not_look"]}}},
      "forecast": {"_comment": "DESK-AM-REFOCUS (2026-10-30, docs/research/desk-am-refocus-diagnosis-2026-10-30.md section 2): the reviewer's own falsifiable view of THIS trade, written before the outcome. direction is relative to the trade (with_trade = price moves in the position's favour). Graded by RULE-DESK-AM-JUDGEMENT-V1 (direction hit, Brier of p_target, the action vs HOLD net of cost) and joined into ml claude_judgments as fc_* columns. Required on judged rows reviewed from FORECAST_RULE_FROM (scripts/ci/check_live_review_records.py); absent or null on a mechanics / could_not_look / record_only row. Prices only, never a size.", "type": ["object", "null"], "additionalProperties": false, "required": ["thesis", "direction", "target_px", "p_target", "invalidation_px", "horizon_bars", "timeframe"], "properties": {"thesis": {"type": "string", "minLength": 1}, "direction": {"type": "string", "enum": ["with_trade", "against_trade", "flat"]}, "target_px": {"type": "number"}, "p_target": {"type": "number", "minimum": 0, "maximum": 1}, "invalidation_px": {"type": "number"}, "horizon_bars": {"type": "integer", "minimum": 1}, "timeframe": {"type": "string", "enum": ["5m", "15m", "30m", "1h", "2h", "4h", "1d"]}, "evidence": {"type": "array", "items": {"type": "string"}}}}
    }
  },
  "outcomes": {
    "type": "object",
    "additionalProperties": false,
    "required": ["schema_version", "review_id", "order_package_id", "trade_id", "closed_at", "computed_at", "net_r", "pnl_provenance", "cf_r", "cf_r_shadow_0_5", "cf_method", "cf_provenance", "exit_reason"],
    "properties": {
      "schema_version": {"type": "integer", "enum": [1]},
      "review_id": {"type": "string", "pattern": "^LR-[0-9]{8}T[0-9]{4}Z-.+$"},
      "order_package_id": {"type": "string", "minLength": 1},
      "trade_id": {"type": ["integer", "null"]},
      "closed_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$"},
      "computed_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$"},
      "net_r": {"type": ["number", "null"]},
      "pnl_provenance": {"type": "string", "enum_ref": "pnl_provenance"},
      "cf_r": {"type": ["number", "null"]},
      "cf_r_shadow_0_5": {"type": ["number", "null"]},
      "cf_method": {"type": ["string", "null"]},
      "cf_provenance": {"type": "string", "enum": ["computed"]},
      "action": {"type": ["string", "null"], "_comment": "LTR-5: the review's recommendation.action this outcome grades (denormalised for the join; reviews.jsonl is the source)."},
      "applied": {"type": ["boolean", "null"], "_comment": "LTR-5: whether the call was applied (reviews.applied at review time)."},
      "rec_r": {"type": ["number", "null"], "_comment": "LTR-5: net R had the recommendation been followed (applied: the realised net_r; unapplied: the replayed path). null = not priceable."},
      "delta_r": {"type": ["number", "null"], "_comment": "LTR-5: rec_r - cf_r = the value of following the call over holding, net of the full cost stack. 0.0 for a call that changes no path (hold / no_recommendation / flag_mechanics). null = could not price. CJ-2 should read this field, not net_r - cf_r, for an unapplied tighten."},
      "cf_cost_stack": {"type": ["string", "null"], "_comment": "LTR-5: where the replayed exit's costs came from (recorded trade legs + execution_costs.resolve_cost_policy slippage)."},
      "replay_fidelity": {"type": ["string", "null"], "_comment": "LTR-5: replay_matches_realised | replay_mismatch | unvalidated (an applied call has no untouched realised path to check against)."},
      "exit_reason": {"type": ["string", "null"]},
      "supersedes": {"type": ["string", "null"], "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z$", "_comment": "PI-20261118-PREP1118-0006 (G6): outcomes.jsonl is append-only, never edited. A re-priced row names the computed_at of the latest earlier row for the same review_id that it replaces; readers take the LATEST row per review_id (live_review_counterfactual.latest_outcomes). Absent/null = an original row."},
      "supersede_reason": {"type": ["string", "null"], "_comment": "Why the row was re-priced (the grader fix that changed it). live-review-records-guard requires it whenever supersedes is set."}
    }
  }
}
```

## 4a. The submit: the direct POST first (TRADE-ACTION-DIRECT-PATH, operator 2026-11-12)

> ⚠️ **2026-11-15 (manager, incident LTR-APPLY-EXIT2): until LTR-DIRECT-EVIDENCE-SOURCE is deployed and a direct trade row has applied with exit 0, any recommendation other than `hold` / `no_recommendation` must be submitted via the § 4 branch path.** #26258 fixed the apply refusing a direct row's evidence (exit 2). Even after it, a direct row whose outcome table you committed to `live-review/rows` was not found (`could_not_look`, exit 3, `evidence_not_yet_at_ref`, reviewer 0920 ETH/SOL 11:29Z). A `hold` / `no_recommendation` row may still go direct. Remove this note when that observation is recorded on row LTR-DIRECT-EVIDENCE-SOURCE.

**Submit your row straight to the live VM**: `POST https://ict-bot.duckdns.org/api/bot/live-review/rows` with the row as the JSON body (`Content-Type: application/json`). The session's environment proxy injects the credential; you add no token, and you never print one. The VM runs the SAME checks as a branch row (every mandate clause, per-account `RiskManager`, both brackets, read-back) within ~2 s. Route added by #25045 (merged 2026-11-12 03:39Z).

- **Your outcome table goes on the branch, the row goes direct.** A direct row names its table in `outcome_table_source` exactly as a branch row does. Commit the table to `live-review/rows` at that path (as in § 4) **before** you POST the row. The VM looks for a direct row's table in its local trees, then at main's HEAD, then at the freshly fetched tip of `live-review/rows`, and records the commit it read as `evidence_source`. A table that is still not on the branch reads `could_not_look` / exit 3 (`evidence_not_yet_at_ref`) and is retried; it is not refused. (LTR-DIRECT-EVIDENCE-SOURCE, 2026-11-15.)
- **`201`** `{"state": "accepted", "receipt": "/api/bot/live-review/rows/<review_id>"}` → done. `GET` the receipt once after ~5 s and put its `state` in your report (`handled` / `pending`). **Do NOT also write the branch file** (§ 4): the direct row is the decision.
- **`409`** ("already handled" / "already submitted") → it is already in; report it and stop. Never resubmit under another `review_id`.
- **`400`** → your row failed the shape check; the `detail` says why. Fix the row and POST again (counts as a try).
- **Anything else** (401/403/503, 5xx, a timeout, no network access to the host) → retry once after ~10 s, then fall back to **§ 4, the branch write**, unchanged. Say in your report `submit: branch (direct failed: <status>)`.

## 4. The write (the FALLBACK): ONE new file per row on `live-review/rows`, create-only, no clone

> **Why one file per row** (LTR-ROWS-SWAP-TRUNCATION, 2026-10-27): the old write re-sent the WHOLE growing `reviews.jsonl` to append one line. On 2026-10-27 15:22Z a reviewer's generation stopped mid-file: its sha-guarded swap replaced 26 rows (71,121 B) with 4 rows plus a cut-off line, and its own row was lost. The sha guard proved the base was right, not the body. A per-row file is the same small size whatever the branch holds, and a create can never overwrite anyone else's row.

> **Why you never write the packet or the table** (LTR-PACKET-ECHO, 2026-10-27): the first per-row review re-typed the 5,316 B packet onto the branch and dropped one key (`"sd_r":null`). Its row's `packet_sha` (the generator's) no longer matched, and the mirror refused the row. Re-emitting machine-generated bytes is not a model's job: the wake poster commits the packet and the table itself, byte-exact, before the comment that woke you was posted.

Never `git clone`, never `push_files`, **never write `reviews.jsonl`**, and **never write `comms/live_review/packets/` or `comms/live_review/tables/`** (not by `create_or_update_file`, not by any other tool). The VM watcher and the mirror read the per-row files and REFUSE a branch tip on which `reviews.jsonl` lost a row; the mirror refuses a row whose `packet_sha` does not match the committed packet. Your ONE write is your row file.

1. **Check the evidence is on the branch (a read, never a write).** `get_file_contents` for `comms/live_review/packets/<review_id>.json` at `ref: refs/heads/live-review/rows`. It exists → carry on (do not compare or re-type its content; `packet_sha` is checked by machine). It is missing (404) → read again up to 3 times about a minute apart; still missing → stop and report **`could_not_write: evidence_missing`** with the marker's `evidence_state`. Do not write the packet yourself, and do not write a row that cites a packet the branch does not carry. (You are only ever started from an `ltr-wake` marker, whose poster committed the packet first; a reviewer started without one, e.g. by a manager's own timer, has no packet on the branch and ends here. That route is closed: a package that needs a regular review gets a VM-side `mandate_cadence` wake instead.)
1b. **Check the row before it is written** (you cannot run the validator; do this by reading your row against § 3, once, line by line). Every row you write is permanent on an append-only branch and the mirror/apply refuse an invalid one. Confirm: `review_id` and `order_package_id` come from the same packet; `packet_sha` is the block's `packet_sha` copied exactly (64 hex; never recompute it: a hash with `ensure_ascii=False` differs on any packet holding a non-ASCII character, and the mirror refused LR-20261114T1801Z-pkg-08872ab1f9174ad1 for exactly that); `accounts` equals the packet's accounts and `account_reads` covers them once each; on a real-money/prop package the basis is `judgement` / `ev_positive` (never `insufficient_n` / `default_hold`) and `no_recommendation` carries `could_not_look` + `reason`; every `judgement` has a confidence and a reason. If anything fails, fix the row first. If you cannot, report `could_not_write: row_invalid` with the reason. Do not write it.
2. **Write the row.** `create_or_update_file` on branch `live-review/rows`, path **`comms/live_review/rows/<review_id>.json`** (the file name IS your `review_id`; a file whose name differs from the `review_id` inside it is not read), content = your row as ONE JSON object (any whitespace), **no `sha`** (create-only). Message: `live-review: <review_id> <action> (<leg>, <basis>)`. Nothing else is read or re-sent, so the write is the same size however many rows the branch holds, and a concurrent reviewer's row is a different file that you cannot touch.
3. **If the create is refused because the path exists** (422 / "sha wasn't supplied"), read it with `get_file_contents` at `ref: refs/heads/live-review/rows`. Same `review_id` and the same row → it is already written (an earlier attempt of yours): carry on to step 4 with that commit. Different content → stop and report `could_not_write: row_conflict`. Never add a `sha` to overwrite it.
4. **On any other failure** (5xx, timeout, a dropped connection), first read the path as in step 3 (the write may have landed), then retry the create. **Up to 5 tries.** Then stop and report **`could_not_write`** with the last status.

**Equivalent with raw Git Data API access** (only if your session has it): GET `refs/heads/live-review/rows` → tip T. Create ONE blob and a tree based on T's tree that ADDS only `comms/live_review/rows/<review_id>.json` (never a changed `reviews.jsonl`, never a packet or table), a commit with parent T, then PATCH `refs/heads/live-review/rows` with `sha=<new commit>` and **`force=false`**. A moved ref is refused (422 non-fast-forward) → restart from the GET, up to 5 tries, then `could_not_write`.

5. **Report** to the manager in one message: `review_id`, the commit sha of the row-file write, the number of tries, action / basis / route, the priced options you used (n, mean, worst), and the **`PACKET DEFECTS:` line (§ 2d, required)** and the **`BOOK FLAGS:` line (§ 2d, required)**. Or `could_not_write` and why.

The VM watcher applies a `recommended` row from the branch tip by itself, exactly once per `review_id`. Its receipt (`/api/diag/log_file?name=live_review_rows_watch`) records the verdict and `venue_after`. The packet and table were committed by the wake poster before you were started (step 1 checks it), so they exist at every tip that carries the row. The mirror (`live-review-rows-mirror.yml`) copies the row onto `main`'s `reviews.jsonl` as one line.
