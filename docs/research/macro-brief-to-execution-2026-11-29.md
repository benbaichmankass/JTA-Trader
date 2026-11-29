# Macro brief → operator email → decisions → execution (design)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

> Lane MACRO-BRIEF-TO-EXECUTION · 2026-11-29 · row `MACRO-BRIEF-TO-EXECUTION` · dispatched by Manager Session 2026-11-29c.
> A design for the operator's answers in § 10. The Tier-1 parts in § 9 are built; nothing here grants a mandate.

**Gates this adds or changes:** ONE gate, the one the operator asked for (2026-11-29: *"some of them probably need my approval"*):
a **real-money** macro-brief entry needs either the operator's recorded approval, or the § 3 auto rule under the PROPOSED
mandate `MD-MACRO-BRIEF-ENTRY` (§ 6), which only the operator grants. **The demo floor gets no new gate.** Every routable brief trade
keeps going to paper automatically, as it has since 2026-11-27 (DESK-MACRO v2). This design adds nothing to the paper path.

## 1. What already exists (measured 2026-11-29 ~15:00Z)

| piece | state | evidence |
|---|---|---|
| Daily brief | written daily at ~13:20Z by the DESK-MACRO-DAILY lane (`desk_macro_write.py`, refuses rule-breaking briefs) | `comms/desk/macro/2026-11-2{6,7,8,9}.json` |
| Trade fields | entry (type, level, good_till_bars), stop + basis, a real predictive TP + `p_hit`, `expected_r_net`, `judge_prior`, `horizon_bars` (1d bars), a `management` block for the live reviewer | today's brief, 3 trades |
| Brief → paper orders | **OBSERVED.** `desk_intake.py --macro` (VM rows watcher) queues every head-brief trade for the `claude_desk` leg on the demo floor (bybit_1 · alpaca_paper · ib_paper) under `MD-TRADE-DESK.entry_generation` (`live_demo`) | VM `desk_intake` log: 12 trades `accepted` 11-27..11-29 |
| Paper orders reaching a venue | **OBSERVED working.** DMB-20261127T1350Z/T2 (BTCUSDT long) filled on bybit_1 on 11-27 14:38Z (`pkg-e9983a4846504cb6`, 0.123 BTC at 60,416, venue SL 57,500 and TP 65,000 orders). The 11-28 BTC long (`pkg-427cf3227f0041e1`) was refused **correctly**: the per-account anti-stacking gate saw bybit_1 still holding the 11-27 BTC package (audit `open_package_scoped` 08:23:04Z), and the remaining scope (alpaca_paper, ib_paper) cannot trade BTC. A same-symbol re-proposal while one is open is an add-to-position, so it is an allocation decision (§ 3). **Gap found:** brief proposals carried no `max_hold_min`, so the leg had **no time exit** for macro trades; fixed in a Tier-2 PR (row DESK-MACRO-DISPATCH-SCOPE-DROP, re-scoped) | journal `order_packages` / `trades`; diag `audit_query` |
| Calibration record | **empty**: `comms/desk/macro/outcomes.jsonl` does not exist yet (no brief trade has run its full horizon; the earliest, 11-26's, runs out ~12-04) | `desk_macro_outcomes.py --summary`: `n_replayed 0` |
| One-tap approval | exists for live-review actions: Telegram Approve/Reject buttons (`src/runtime/trade_approvals.py`, kinds `directed_action` and `ops_job`) | TRADE-ACTION-DIRECT-PATH |
| Console decisions | the console's `decisions` collection ("Decision docs waiting on you") | manager SKILL § "Decision docs" |
| Email | **no sender on the VM** (no SMTP/Gmail client in `src/`); the manager has the Gmail connector | grep of `src/` and `scripts/` for smtp/sendmail/gmail: no sender |
| NinjaTrader | no `exchange: ninjatrader` account; bridge being built (rows NT8-VM-BRIDGE-AND-GOLIVE-LIST, FUTURES-NINJATRADER-LAPTOP-REOPEN) | `config/accounts.yaml` |

## 2. Trade taxonomy

Every brief trade is on **daily bars** (`timeframe: 1d`, enforced by the writer). The class depends only on `horizon_bars`,
the number of daily bars the trade may stay open after it fills. `desk_macro_write.taxonomy()` works it out; the
brief may override it with a `review` block, which the writer validates.

### 2.1 Horizon classes

| class | horizon_bars | what it is | review baseline (the bar the reviewer re-checks entry conditions on) | thesis re-read |
|---|---|---|---|---|
| **tactical** | 1–3 | catalyst trade (a release, a meeting, a weekend gap) | every closed **4h** bar | — |
| **swing** | 4–10 | multi-day positioning or regime move | every **daily** close | — |
| **position** | 11+ | macro position (valuation, a cycle, policy) | every **daily** close | every **weekly** close |

A brief may set a **coarser** baseline (`review.baseline_timeframe`, e.g. `1w` on a swing), never a finer one: a daily-bar
trade judged on 1h noise would be managed on information it was not designed on.

### 2.2 Brackets (all already enforced by the writer; restated here as the definition)

- **Entry:** `limit` / `stop` / `market` at a level from the packet's ATR levels; it is valid for `good_till_bars` daily bars, and
  is cancelled unfilled after that (graded `expired_unfilled`, never 0 R).
- **Stop:** a structural level (swing low/high, 20-day extreme) stated in ATR from entry, with `stop.basis`.
- **Take-profit (TP doctrine):** a **real predictive** level with `tp.p_hit` = the empirical TP-before-SL rate of that exact ATR
  geometry on the symbol's own daily history (`desk_macro_analysis.py --candidates`), with `p_hit ≥ 0.10`, inside the venue cap, below the sentinel R.
- **Time exit:** if neither bracket is hit, the trade closes at the end of bar `horizon_bars` after the fill.
- **Both brackets always** (operator 2026-10-26); the desk may move them later, under MD-TRADE-DESK, but never remove them.

### 2.3 Expected time range

`expected_bars = {lo, hi}` in daily bars. By default it is `{1, good_till_bars + horizon_bars}`, the outer limit
(fill on the last valid bar, then the full horizon). The lane should narrow it with `review.expected_bars` when its analysis
gives a typical bars-to-exit. The writer refuses `hi` beyond the outer limit.

### 2.4 What the live reviewer checks

On each bar of the review baseline, the live-trade-review session (MD-TRADE-DESK in-trade function) checks, in order:
1. **Entry conditions still hold**: `review.entry_conditions[]` (new; each `{signal, source_ids?, check?}`, where a
   `check` is a machine price test like `close_above 90`). These are the conditions that justified the entry: "price
   still below SMA20", "funding still negative", "OPEC+ held quotas".
2. **Invalidation**: `invalidation` / `management.thesis_invalidated_by` / `exit_early_if[]` (exit if any one fires).
3. **Management**: `tighten_if[]`, `watch_for[]`, `catalyst_timing[]`, `do_not[]`.
4. **Clock**: bars used vs `expected_bars`. Past `hi` without progress means the thesis is late, so close it at the time exit.

## 3. Auto vs operator approval (precise)

**Paper (demo floor): automatic, unchanged.** It is Stage 1, and every testing leg trades there (OPERATING-PLAN § 2). These trades are
also how the calibration record in § 3.1 accrues real fills.

**Real money: `auto` only when ALL four hold** (`desk_macro_decisions.plan()`); anything else is an operator decision:

1. **Mandate granted.** `MD-MACRO-BRIEF-ENTRY` is in `config/mandates.yaml` `mandates:` with `granted_by` set (§ 6).
2. **The record is calibrated.** `desk_macro_outcomes` has `n_replayed ≥ 30` brief trades, and the Brier score of `judge_prior` is
   ≤ **0.9 ×** the base-rate Brier (`hit_rate × (1 − hit_rate)`). In plain terms, the desk's probabilities beat always guessing
   the average hit rate by 10%. Today: **n = 0, not calibrated**, so nothing is auto.
3. **High confidence.** `judge_prior ≥ 0.55` **and** `expected_r_net ≥ +0.10 R`. These are proposed numbers. The 0.55 floor sits
   just above a coin-flip TP rate; today's trades have priors of 0.27–0.31.
4. **No capital-allocation decision.** The book holds no open macro trade on the same symbol (a re-proposal is an add-to-position), and the trade is alone in its **competition group**: no other trade in the brief shares
   its `forecast_id`, its `catalyst`, or its asset group (all crypto perps are one group, whichever side). Two or more trades in
   one group compete for one risk budget, so a person (later a rule) must split it. Size beyond each account's default risk is never the
   brief's to set (the writer refuses any size key), so a "bigger" trade is always an allocation decision.

## 4. Allocation mechanism

- **Now: the operator.** Each competition group becomes ONE question: *"These trades compete for the same risk budget:
  T2 BTC long, T3 ETH short. Which get real-money capital?"* Options: all at equal risk / highest expected R only / each one
  alone / none.
- **Later: a rule, then a model.** That is a research item, not a build: once ≥ 30 brief trades are replayed, compare equal-risk,
  best-expected-R-only and inverse-volatility splits on the replayed groups, net of the full cost stack, under a rule registered
  before the run. Every operator answer is logged (`approvals.jsonl`), so the rule can also be scored against the operator's own choices.
  File this when the record reaches n ≥ 30 (pipeline item, `due_when` = n_replayed ≥ 30).

## 5. The decision round trip

```
13:20Z brief written (desk_macro_write.py)                      ── logged on main, as today
   │
   ├─ paper: VM desk_intake --macro → claude_desk on the demo floor   (automatic, no answer needed)
   │
   └─ desk_macro_decisions.py email   → comms/desk/macro/<day>.email.md (logged)  → Gmail connector sends it to the
      desk_macro_decisions.py console-doc → console `decisions` entry "Macro brief <day>: N decisions"  (operator's own inbox)
   │
operator answers: the console decision doc (recommended) · a reply to the email · a popup · chat
   │
manager records it: desk_macro_decisions.py answer … --quote "<verbatim>"
   → comms/desk/macro/approvals.jsonl (append-only, every answer)
   → on approve: comms/desk/macro/execution_requests.jsonl, state `awaiting_route`
   │
real-money executor (NOT BUILT; row MACRO-REAL-MONEY-ROUTE): reads execution_requests at a pinned commit, re-checks the
   entry is still valid (good_till_bars, entry conditions), queues it for the claude_desk leg on the real-money account
   (or NT8 for futures once its bridge exists), each account's own RiskManager sizes it → venue read-back
   │
confirmation: the existing trade ping + the next day's email "what happened to yesterday's approvals"
```

Why the console and email, not Telegram buttons, for now: an allocation question has 3–5 options and needs the
trade context, and a 15-minute button expiry suits in-trade actions, not a daily entry decision. Phase 2 may add a
`macro_entry` kind to `trade_approvals.py`, using the same store, buttons and state machine, for single approve/reject asks.

**Built 2026-11-29 (row MACRO-APPROVAL-DIRECT-PATH; operator ~21:41Z, verbatim: "We cannot be merging a PR for every one of
those trade decisions. We need to use the other sanction paths that we already designed").** Every real-money hold now gets
ONE `macro_entry` ask (Telegram buttons + the SPA approvals page), expiring at the trade's own entry window (not 15 min);
a group is offered trade by trade. An email / console / chat answer is relayed by the manager through the ops channel's
`macro-approval` action. Answers are recorded on the VM (`runtime_logs/trade_approvals/macro_decisions.jsonl`), not in
git; `approvals.jsonl` is read only as a backward-compatible source for answers merged before the change.

## 6. Accounts, and the proposed mandate

- **Demo floor (now):** bybit_1 (crypto), alpaca_paper (ETFs), ib_paper (CME micros). Already granted under MD-TRADE-DESK.
- **Real money:** no account rosters `claude_desk`, and the desk's entry gate (`desk_intake.entry_gate`) closes the floor if one does.
  A real-money macro route therefore needs its own leg or account scope (row MACRO-REAL-MONEY-ROUTE, Tier 3) **and** this mandate.

**PROPOSED mandate text (only the operator grants it; nothing is written to `config/mandates.yaml`):**

```yaml
  - id: MD-MACRO-BRIEF-ENTRY
    grants: real-money entries from the daily macro brief's trades
    direction: add_risk
    fires_when:
      - an execution request in comms/desk/macro/execution_requests.jsonl carrying the operator's recorded approval
        (approvals.jsonl, verbatim quote), OR a brief trade that desk_macro_decisions.plan() marks real_money.decision == auto
        (record calibrated at n_replayed >= 30 and Brier <= 0.9 x base rate; judge_prior >= 0.55; expected_r_net >= 0.10;
        alone in its competition group)
      - the entry is still valid at execution (within good_till_bars; no entry condition or invalidation has fired)
    never:
      - size set by the brief (each account's RiskManager sizes)
      - a trade without both brackets or without a predictive TP
      - auto-execution of a trade in a competition group
    scope: the real-money account(s) named at grant time, one leg, each account's own RiskManager
    revert: delete this entry; approved-but-unfilled requests expire at good_till_bars
```

## 7. Failure handling (no halting)

- Email cannot be sent (connector down): the rendering is still committed (`<day>.email.md`), the console entry still posts,
  and the lane reports one line. It is retried at the next check-in, never skipped silently.
- Calibration unreadable: `calibration()` returns `could_not_look`, which only ever blocks **auto**. Those trades go to the operator.
- An answer arrives after the entry window: it is recorded, and the request expires at `good_till_bars` (graded `expired_unfilled`).
- Executor failure on an approved request: contained per request and retried with diagnosis. If it keeps failing, ONE red flag
  goes to the operator, and the other requests continue.

## 8. NinjaTrader futures in the universe

`venue_class: futures_nt8` now exists in the packet (`VENUE_EXCHANGES["futures_nt8"] = ("ninjatrader",)`). The NT8 micros (MES, MGC, MHG,
the list from the first-pass memo's § 2, a **claim** until proof P2) are always in the packet's panel, and each tradability row
carries an `nt8` answer `{listed, executable}`. **Read-only:** `is_tradable(row, "futures_nt8")` stays False until an
accounts.yaml account with `exchange: ninjatrader` rosters the symbol, so the writer refuses a `futures_nt8` proposal today. The
brief can still propose MES/MGC/MHG as `venue_class: future` (ib_paper, rostered). When the NT8 lane adds the account, the
symbols become routable with no change here. Coordination: the NT8 lane (session_01AFoLuMnKxWQUdL21KYiezU) owns the bridge.

## 9. Built in this lane, and what is next

| part | state |
|---|---|
| Taxonomy + optional `review` block in `desk_macro_write.py` (derive, validate, render) | built, self-tested |
| `futures_nt8` venue class + NT8 panel symbols in `desk_macro_packet.py` (read-only) | built, self-tested |
| `scripts/ops/desk_macro_decisions.py`: `plan` / `email` / `console-doc` / `answer` | built, self-tested; email rendered from the real 11-29 brief |
| Routine step: render + send the email, post the console entry | wording in `docs/research/desk-macro-samples/ROUTINE-PROMPT-1300Z.md` step 7 and the trading-desk skill § 7b (the manager owns the trigger) |
| Fix: macro trades had no time exit (`horizon_bars` was never turned into the leg's `max_hold_min`) | Tier-2 PR (`landing: hold`), row DESK-MACRO-DISPATCH-SCOPE-DROP (re-scoped: the `outside_account_scope` refusal was correct anti-stacking) |
| Real-money route for approved requests (+ NT8 once bridged) | row **MACRO-REAL-MONEY-ROUTE** (Tier 3; after the operator's answers and the mandate) |
| Allocation rule research | pipeline item, due when n_replayed ≥ 30 |

## 10. Operator answers (popup ~15:36Z 2026-11-29, relayed by Manager Session 2026-11-29c; verbatim on row MACRO-BRIEF-TO-EXECUTION)

- **Q1 (paper):** *"Keep paper fully automatic (Recommended)"*. Paper stays automatic and unchanged.
- **Q2 (decisions before real money exists):** *"2, but we're doing that now, I don't see where the gap here is"*. No decision
  emails until real-money execution exists, and the real-money route is to be built now.
- **Q3 (high confidence):** *"Use 0.55 and +0.10 R (Recommended)"*. Thresholds adopted as in § 3. The `MD-MACRO-BRIEF-ENTRY`
  grant itself waits for the ≥ 30-trade calibration and the operator.
- **Q4 (where to answer):** *"Console page; email replies OK too (Recommended)"*.

**Route redefined (operator 15:42Z, verbatim):** *"I don't really understand why we need to build more executors here for the
desk. We already have pathways from the desk to the VM, from the VM to the brokers, from the desk to the brokers ... We're not
working correctly and not using what we have correctly."* There is NO new executor and NO separate `execution_requests` consumer.
The route is: brief trade → `desk_intake --macro` (with an approval hold for trades that need the operator) → a `claude_desk`
order package → the coordinator → the account's existing broker integration. NT8 joins once its bridge (PR #30293) deploys.
The § 5 `execution_requests.jsonl` ledger is to be collapsed into the intake call. Operator 15:45Z, verbatim: *"I already
approved you to make the config change when I asked you to do this. I don't know why you need so many layers of approval. Just
get it done."*

**Two binding rules the roster change must clear (found 2026-11-29 ~16:00Z; the manager decides the resolution):**
1. `strategy-status-guard` R-DUAL-BOOK (operator 2026-10-28, three statuses): a leg is on general paper **or** on real money +
   mirror, never both. `claude_desk` stays on bybit_1 / alpaca_paper / ib_paper (Q1), so it cannot also join bybit_2 /
   alpaca_live. The clean shape is a production alias leg (e.g. `claude_desk_macro`, the same builder and module, reading only
   operator-approved real-money queue rows), rostered on bybit_2 + bybit_portfolio and alpaca_live + alpaca_portfolio.
2. `roster-promotion-evidence-guard`: every risk-bearing roster slot needs a committed five-clause evidence record, net of the
   full cost stack. A discretionary, per-trade-approved desk leg has no backtest record by nature. It needs an explicit,
   operator-recorded exception in that guard (by leg name, with the verbatim decision), or an operator decision that it waits
   for the calibration record.
