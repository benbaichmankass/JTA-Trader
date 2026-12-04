# Operating plan — decide offline, prove on the book

> **Doc status:** `unknown` · category `plan` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../../docs/DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**
> **Supersedes:** the operating-layer model of 2026-09-01 (design phases A–H) in full.
> **Carrier chain:** [`CLAUDE.md`](../../CLAUDE.md) → this file → rows in
> [`docs/claude/work/MANAGER-CHECKLIST.json`](../claude/work/MANAGER-CHECKLIST.json)
> → the Workflow page on the SPA.
> A plan that no checklist row points at is a memo. Every item below has a row.

Companion page (same content, rendered):
<https://claude.ai/artifact/Fki6cnA5dbyHXSsdSKcVLv>

---

## 1. What this is fixing

Four measured facts, each with its population stated.

| figure | what it is |
|---|---|
| **−0.3231R** | lifetime expectancy, real money. `/api/bot/performance` `realMoney` all-window, 2026-09-21: n=431, 27.1% win, totalPnl −$88.64, profitFactor 0.68. 430 of 431 trades crypto; `vwap` alone is 318 of them at −0.4586R. |
| **0** | actionable verdicts from the daily strategy review. `comms/strategy_reviews/2026-09-20/INDEX.json`: 52 legs graded, 71 closes in the window, floor `min_closed_for_action: 20`, `by_action {"hold": 41, "no_offline_evidence": 11}`. Its own `days_to_grade_all_reachable_point: 140.0`, with `unbounded_no_closes: 23`. |
| **7.1 : 1** | commits to `docs/claude/work/` vs commits to `src/`, over 30 days: 1,005 against 141. `config/strategies.yaml` got 9. |
| **1** | research dispositions ever marked `actioned`, of 117. 404 research memos exist, 106 of them this month. None actioned since 2026-08-31. |

**Three things are true at once, and only the third is a process problem.**

1. **The fleet cannot grade itself.** 55 strategies across 11 accounts produce
   ~71 closes a week against a 20-per-leg floor. The review machinery is
   correct and structurally incapable of emitting a decision.
2. **Research terminates in a memo.** The memos are rigorous and honest. They
   end with "PROPOSE ONLY" and wait for a Tier-3 decision that arrives at a
   rate of roughly one per 117.
3. **The manager had nothing decidable to manage.** It was given eight
   registers — work store, lease, checklist, merge queue, session registry,
   coordination board, due-list, constraint readout — and forbidden from doing
   items. Register maintenance was the only output available to it.

### The one mechanical fact that explains the drift

`scripts/check_dry_run_in_diff.py` fails any PR that sets a strategy to
`execution: shadow` or an account to `mode: dry_run` without an inline operator
marker. Across all 78 guards there is **no counterpart**: nothing blocks adding
`execution: live`, and nothing requires evidence before a leg reaches a
real-money roster.

CI makes switching a strategy **off** need the operator's signature and
switching one **on** free. That is why the roster went 36 → 55 while every memo
said cut.

⚠️ **REFINED 2026-09-21, and the refinement changes what B1 must key on.** There
are **two** ways to take a leg off a book and the guard only sees one of them.
`check_dry_run_in_diff.py` matches on added `mode: dry_run` and
`execution: shadow` **lines** — so setting a leg to `shadow` is guarded, while
**removing it from an account's `strategies:` roster is not.** Verified by
running the guard against the A6 diff, which removes two legs from
`alpaca_live`: it reports `clean`.

So the asymmetry is sharper than "off is guarded, on is free". It is: **one
spelling of *off* is guarded, the other spelling of *off* is free, and *on* is
free by both spellings.** B1 must therefore key on **roster membership**, not on
the `mode`/`execution` fields — a guard that watches only the fields can be
walked around by editing the list, in either direction.

The rule this plan enforces already exists, in
[`docs/CLAUDE-RULES-CANONICAL.md`](../CLAUDE-RULES-CANONICAL.md) § "Promotion
evidence — offline edge, live mechanics". It is correct and it keeps losing,
because it is prose and the counter-pressure is CI.

> **Design principle for everything below:** the rules that matter are the ones
> CI enforces, and there must be very few of them.

---

## 2. The ladder

Three stages, two gates, one continuous falsifier. Each stage answers exactly
one question, and a leg moves only when that question is answered on evidence.

**The objective every decision rule serves: absolute net P&L first, in $ and % return per account and book; risk reduction is
the tie-breaker** (operator, 2026-10-29). R stays the per-trade unit. A large risk cut for a small P&L cost wins. Risk-adjusted
ratios are not the objective. It is stated once, with the
operator's words, in [`docs/ARCHITECTURE-CANONICAL.md`](../ARCHITECTURE-CANONICAL.md) § "Active management". Its
in-trade form is `RULE-AM-RISK-ADJUSTED-V1`. Point at it; never restate it.

```
  STAGE 0   Backtest                     offline harness
            Is there an edge, net of the full cost stack?
            Leaves when — the result clears the rule REGISTERED BEFORE THE RUN,
            at the declared power. Nothing reaches a book without a committed
            evidence record.
                              ▼  GATE 1  ▼
  STAGE 1   Soak                         bybit_1 · alpaca_paper
            Do the MECHANICS work? (edge was already proven at Stage 0)
            NOT a step to real money (2026-11-12, § "The soak is MECHANICAL"):
            a Stage-0 pass goes to Gate 2 directly. Stage 1 is the demo floor
            for TESTING legs and for DEMOTED legs soaking for data.
            Passes when — the first 1–2 CLEAN trades: the signal fires, the
            order is placed with the right size and side, a real SL and TP
            rest at the venue, management (trail/amend) works, the exit is
            journaled with a reason, and the fill and fees are recorded.
            Fails when — a mechanical fault; it is fixed, then re-soaked.
            It never waits on a sample size and has no calendar: a leg with
            no signal yet is "awaiting first trade", not failing.
            Realized cost and live-vs-backtest are ONGOING MONITORING here
            (the Gate-2 demotion signal, the underperformer first step) —
            NOT exit criteria.
            This stage may be WIDE. It is an instrument, not a decision surface.
                              ▼  GATE 2  ▼
  STAGE 2   Live + mirror   bybit_2 + bybit_portfolio · alpaca_live + alpaca_portfolio
            Real money. The mirror carries the IDENTICAL roster and the
            IDENTICAL trades, at honest size.
            Demotes when — the mirror goes net-negative net-of-cost over a
            declared window.
```

### The HOLDOUT governs real money; DSR is a probation metric (operator, 2026-11-06, binding)

Operator, 2026-11-06 ~19:35Z (Manager Session 2026-11-06a, popup "Holdout governs; promote" after the holdout vs DSR trade-off was explained), verbatim: *"3, but we need to use DSR as a metric ongoing performance review and iteration - non-dsr passing legs can trade live, but are sort of on probation with the goal of iterating u til we have a DSR proof version of the strategy/ml. The legs demotes today should stay in the iterative loop so we can rebase them, but don't need to pass DSR to go back on the roster"*.

1. **The bar for real money is the holdout pass**: the chosen configuration clears its registered rule on held-out data, net of the full cost stack, in a committed evidence record (fee-only harnesses stay excluded).
2. **DSR (deflated Sharpe) is reported, never refused on**: `mandate_resolver` shows it on every S1->S2 decision and no guard or resolver clause gates promotion on it.
3. **A live leg with DSR below 0.95 is on PROBATION**: it keeps a live iteration unit whose goal is a DSR-proof version, and the performance review (C13) and ML review (C10) list every probation leg with its unit (`scripts/research/dsr_probation.py`).
4. **This supersedes PROD-LEGS-DSR-DECISION (2026-11-06 ~00:30Z) as a demotion rule**: a leg is not removed from real money for failing DSR alone; demotion stays on the mirror's net-of-cost window and the live monitors.

Gates this adds or changes: removes DSR as a promotion gate (operator decision above); adds none.

### A number measured only over the grading window never promotes (operator, 2026-11-23, reconfirmed 2026-11-25, binding)

<!-- GRADE-WINDOW-RULE-CANONICAL: the ONE statement of this rule. Other docs point here. -->

**Gates this adds or changes:** none new. This states the operator's decision as a property every existing promotion bar must have: the holdout bar above, the live bar below, the ENTRY replacement rule (`RULE-ENTRY-PROMOTE-20261106`, Amendment 4) and every Stage-0 record. It changes which data a bar's number may come from. It adds no bar, threshold, floor or step, and changes no threshold. Row `PROMOTION-RULE-GRADE-WINDOW`.

Operator, 2026-11-23, reconfirmed 2026-11-25, verbatim (relayed by Manager Session 2026-11-25a): *"Promotion-rule fix THIS WEEK: a number measured only over the grading window must not promote. Then re-grade ml_entry under the fixed rule; any promotion or demotion proposal goes to the operator."*

1. **The rule.** A promotion or replacement is decided by a bar. The number that clears the bar must come from data **disjoint** from the window used to **choose** (select, tune, compare or grade) the thing being promoted. Three kinds of data qualify: a held-out span, an out-of-time span that comes after the choosing window, or live trades that come after the decision. A number measured only over the window that did the choosing may **choose**, but it never **promotes**. The record names both populations: the window that chose and the window that cleared the bar, each with its n and dates.
2. **What it covers.** Choosing includes: picking params, tau, a lever arm or a symbol subset; comparing a candidate with the served artifact; and picking the better of several variants (the swap rule). The disjoint number is held to the same bar that path already has. The holdout pass, the live bar and "at least as good as served" each keep their own threshold.
3. **Where it bites today** (inventory and re-grade: [`docs/research/promotion-rule-grade-window-2026-11-25.md`](../research/promotion-rule-grade-window-2026-11-25.md)):
   - **The ENTRY replacement read** chose the candidate and promoted it on the same 14-day window. Fix: the candidate is chosen on the first half and must clear "at least as good as served" again on the second half, which is disjoint (`RULE-ENTRY-PROMOTE-20261106` Amendment 4, `scripts/research/ml_entry_candidate_grade.py`).
   - **The swap rule** (live path, item 3) picks the better of two variants on the same live trades. The winner's live-bar pass must come from trades after that comparison, or from trades the comparison did not use.
   - **Stage-0 records whose `param_selection_provenance` reads `not_established`** cannot show that their window is disjoint from the window the params were chosen on. A new promotion on such a record needs a disjoint re-measure, such as the leg's harness run on data after its params were last changed. Legs already on a real-money roster are not moved by this rule on its own. Each one gets a re-measure, and any demotion that follows goes to the operator.
4. **Already compliant, unchanged.** TEMPLATE-cell discoveries confirm on a fresh window or a pre-registered holdout (`queue_grade.py`, operator 2026-10-16). Purged walk-forward folds with a sealed holdout that is read once under a ledger claim (`holdout_lock`) also qualify.

### Live-performance promotion path (operator, 2026-11-17, binding)

**Gates this adds or changes: none. It adds a promotion path and removes friction.** The backtest path above (holdout pass on held-out data, net of the full cost stack, committed record) stays the primary, fast path and needs nothing from live. This is a SECOND way up.

Operator, 2026-11-17 ~16:26Z, verbatim: *"we might need to add like that some level of performance can push a strategy or an ML up the promotion ladder, even if the backtest results, like we need to take into account live performance. That's the whole point of having them do live trades and not just rely only on our backtest. The backtesting is the main key because we need to be able to iterate fast, but that doesn't mean we should be ignoring live performance, right?"*

Popup answers, 2026-11-17, verbatim:
- live bar: *"20+ trades, clearly positive (Recommended)"*;
- conflict: *"Live wins + fix backtest (Recommended)"*;
- scope: *"Both strategies and MLs (Recommended)"*.

1. **The live bar.**
   - A leg (strategy or ML) clears it with **≥ 20 closed live trades with R on the declared signal-time risk (`declared_initial`)**, net of real costs, with venue-measured P&L where available.
   - Total R must be positive, AND the mean trade's **one-sided ~80% lower confidence bound** must be above zero (mean − 0.84 × sd/√n > 0).
   - Demo-floor and real-money trades of the SAME leg configuration pool, and the record says so.
   - Trades with no declared risk never count; the n is always stated. (The stored-stop `confirmedInitial` grade keeps only trades whose stop never moved and is biased toward losses, measured 2026-11-18, so it is reported but is not the bar.)
2. **A live-bar pass promotes**, even when Stage 0 failed or is missing.
   - **Conflict rule:** live wins, and a fidelity-check unit runs in parallel to find why the backtest disagreed. That unit is drafted with the promotion, never after it.
   - A real-money roster change is still a Tier-3 act. It promotes on this record under the standing data-backed rule, with the operator notified at once.
3. **The swap rule.** Operator ~16:29Z, verbatim: *"if, for example, it's a thing where like the ADA was on paper because it was 2 hours and we were keeping the 4 hours, but the 2 hours outperforming the 4 hours, then let the 2 hours take over instead of the 4 hours."*
   - When a demo-floor variant on the same symbol clears the live bar and beats the real-money variant on the same bar, the better variant **takes the slot**. It is a swap, not an add: the live one moves to the demo floor.
   - The comparison chooses. The winner's live-bar pass must come from trades disjoint from the comparison (§ "A number measured only over the grading window never promotes", 2026-11-23).
   - The same-symbol and non-slice rules still apply.
4. **This is not a soak and never a precondition.**
   - The soak stays MECHANICAL (1–2 clean trades, § "The soak is MECHANICAL").
   - No leg waits for 20 live trades before the backtest path may promote it.
   - Live results only ADD a way up; they are also what the demotion signal reads.
5. **Tooling:** a live-bar check script feeds the ladder automatically (pipeline item filed with this section).

### Each decision keeps its tested incumbent until a better one passes (operator, 2026-11-28, binding)

**Gates this adds or changes: none added.** It removes a demotion route for ML decision steps (D1–D10) that leaves a decision with nothing live. It also removes waiting on data accrual as a reason a research unit may not run.

**Incumbent rule.** Operator, 2026-11-28 ~09:50Z, relayed by Manager 2026-11-28b, verbatim on rows `WEEKLY-PLANNING` and `ML-ENTRY-REDESIGN`: *"always feel free to propose a redesign. You don't even need my permission for that ... we go live with something that's passed in testing, and then we have to have something live for each decision. So if there's not a better option yet, then we don't demote ... We find one thing that passes test for each decision, and that basically runs until we can switch it out for something better."*
- For each ML decision step, the incumbent is the last thing that passed testing. It stays live until a tested replacement beats it.
- A weak live read, such as ml_entry's first-20-closes check, starts a **replacement search**. It is never a demotion into an empty slot.
- A session redesigns, rather than adding more levers, whenever its diagnosis says so. It does not ask first.

**No research waits on data accrual; only live-record reads may.** Operator, 2026-11-28 ~09:55Z, relayed by Manager 2026-11-28b, verbatim on row `RESEARCH-NO-WAIT-FOR-DATA`: *"if we're getting stuck in a place where, like, we run out of data and we need to wait months in order to retest something, then we're doing something wrong ... There's tons of free data ... Eventually, we're going to have to retrain models on the same data. That's fine. We just need to figure out how to redesign and retest them in ways that can use the data available ... there's no question where the answer is we need to wait months for more data, except for live trading records"*.
- A unit blocked on future data is redesigned to run on data available now: longer free history, pooled sibling symbols, venues or timeframes, a holdout re-run inside one run, an upstream labeller retrained on a disjoint span, or a deflated re-read.
- Every re-read of the same data is recorded and graded against the deflated bar (principle M13; `scripts/research/read_ledger.py`).
- Only reads whose population is live trading records may wait for those records to accrue.

**Scope.** This applies to ML decision steps and research units. Demotion of a strategy leg on its mirror-window signal (`MD-DEMOTE-S2-S1`) is not changed by this paragraph. Where the two meet (an ML leg that is the only tested incumbent for its decision), the operator decides.

### Three strategy statuses: testing, production, inactive (operator, 2026-10-28, binding; merged 97dde7e5 #21038)

<!-- STRATEGY-STATUS-CANONICAL: the ONE statement of the status model. Other docs point here. -->

**The rule.** Operator decision *"Adopt; build it this week"* (2026-10-28 ~21:05Z, relayed by the manager), in the operator's words:
*"All the real money strategies are trading on paper portfolio. Everything is trading on the general paper account. The idea is that
even poor strategies are generating data for us to learn from. But everything on real money is logging trades anyway, so we can take
them off of the general paper account."* and *"strategies have 3 statuses - in testing (live on general paper), in production (live on
real money and paper portfolio), and inactive (if several rounds of research had proven it's not worth pursuing). I think this will
help by cleaning up duplicate trades in the books and creating a more integrated status structure."*

| status | where the leg trades | ladder | how it is recorded |
|---|---|---|---|
| **testing** | general paper: `bybit_1` (crypto) · `alpaca_paper` / `ib_paper` (equities, futures) | Stage 1 | on a general paper roster |
| **production** | real money + its paper-portfolio mirror (`bybit_2` + `bybit_portfolio` · `alpaca_live` + `alpaca_portfolio`), **not** general paper | Stage 2 | on a real-money roster (the mirror equality tests pin the mirror) |
| **inactive** | nowhere | retired | a retirement record: `enabled: false` in `config/strategies.yaml` with the reason; on no roster |

- **The status is DERIVED, never declared** (`scripts/ops/strategy_status.py`): inactive = retired by record; production = on a real-money
  roster; testing = otherwise. A `status:` field would be a third gate (CLAUDE.md § "The two execution gates") and a second copy of the
  roster, free to drift from it.
- **Promotion MOVES a leg** (since 2026-11-12 every Stage-0 pass MOVES straight to real money with no paper step — § "The soak is MECHANICAL"). Gate 2 (`MD-PROMOTE-S1-S2`, manager-merged PR on the data-backed rule, CLAUDE-RULES-CANONICAL § "Data-backed Tier-2/3 decisions"; no operator merge, 2026-11-03) adds it to real money **and** the mirror and removes it from its
  general paper account in the same PR (`mandate_resolver._delta` proposes all three edits). Production legs keep logging every trade on
  real money and the mirror, so general paper loses no record a production leg would have made — except where real money cannot size a
  trade the paper book would (measured below).
- **Demotion MOVES it back.** `MD-DEMOTE-S2-S1` removes it from real money + mirror and puts it back on its general paper account
  (unchanged: `_delta` already adds the soak account). **Demotion still stops at the floor:** a leg leaves the books only by a retirement
  record (`R-DEMO-FLOOR` stands for S1 -> OFF).
- **Inactive = several rounds of research say stop.** Retirement is a decision on a committed research record, never a demotion's side
  effect. **Inactive legs do NOT run in shadow** (operator, 2026-10-28, Q5 below): the retirement already
  concluded the question, the leg's inputs (candles, funding, news) keep being collected for the live legs on the same symbols, and any
  re-test regenerates the leg's signals offline from that data at zero runtime cost. A shadow leg would cost a tick slot, and would add
  journal rows with no decision attached. The off-trade-path rule (canonical § "Off the trade path is not off the data path") binds
  **features** taken off a trade path that is still being pursued. It does not bind a retired strategy. So the retirement record must
  name (a) the research it rests on and (b) the re-entry test that would revive the leg. A leg kept for its *data* is not inactive: it
  stays testing.
- **Enforced** by `strategy-status-guard` (`scripts/ci/check_strategy_status.py`, whole tree, roster-membership keyed — CI does not
  otherwise guard a roster REMOVAL): `R-DUAL-BOOK` (production leg also on general paper) · `R-NO-MIRROR` (production leg its mirror lacks,
  minus the declared affordability carve-out; or real money with no mirror account) · `R-INACTIVE-ROSTERED` (retired leg on any roster) ·
  `R-UNHOMED` (non-retired leg on neither book, unless named with its reason).
- **Measured effect** (`docs/research/strategy-status-model-2026-10-28.md`, journal `trades` table via the diag relay, 28 days to
  2026-10-28 21:00Z): 23 duplicate production-leg trades on general paper (22 on `bybit_1`, 1 on `alpaca_paper`). The move removes the
  22 (≈ 5.5/week); the `alpaca_paper` one stays by the Q2 exception. 2 of the 22 had no real-money sibling in their order package (the
  data the move loses).

**Decided — operator popup answers, 2026-10-28 ~22:35Z, relayed by the manager (verbatim option labels):**
1. **Prop legs** — *"Stay 'testing' on bybit_1 (Recommended)"*. Prop membership sets no status. A prop-only leg
   (`trend_donchian_eth_prop`) stays testing on `bybit_1`, its only paper read. A leg on prop and real money is production.
2. **`alpaca_live` affordability proxy** — *"Keep on alpaca_paper as exception (Recommended)"*. The mirror excludes `iaum_pullback_1d`
   by the proxy carve-out, so the leg keeps a paper record on `alpaca_paper` beside real money until it has a mirror. It is the one named
   exception (`DUAL_BOOK_EXCEPTIONS` in the guard, per account). The guard refuses the entry once it no longer applies.
3. **`ib_live`** — *"Yes, mirror when it gets a leg (Recommended)"*. An `ib_portfolio` mirror arrives in the same PR as `ib_live`'s
   first leg. The guard refuses an `ib_live` leg without one.
4. **Unhomed legs** — *"Retire gld, re-home 3 later (Recommended)"*, consistent with the same day's GLD decision *"GLD: kill and
   exclude"* (commit `75fa182dd`, #21009). `gld_pullback_1h` is retired by record (`enabled: false`; the record
   and its re-entry test are in its `config/strategies.yaml` comment). `spy_pullback_1h`, `qqq_pullback_1h` and `tlt_pullback_1h` go back
   on `alpaca_paper` once it takes slices for them (a 1d leg trades the same symbols there). Until then they are named in the guard's
   `UNHOMED` and owned by row `ALPACA-SLICES-REHOME-1H`, so none is silently unhomed.
5. **Inactive legs** — *"No shadow logging (Recommended)"*. Market-data collection continues under "Off the trade path is not off the
   data path".

#### Open positions on a book move (row `STATUS-MOVE-OPEN-POSITIONS`, 2026-11-12)

**Gates this adds or changes:** none. A status move changes what OPENS. This rule says what happens to positions that are
ALREADY open. It decides no entry, and it adds no switch.

The operator's words, which this applies. 2026-10-29, on ADA trade 6734, left open on `bybit_1` after #21038 promoted
`ada_pullback_2h`: *"There shouldn't be three versions of this trade. There should be at most two."* 2026-11-12, planning page p3:
*"We already said that things get promoted to real money based on backtesting, shadow on paper is only for something that is demoted and
in iteration, not a step on the way to real money"*.

| move | positions open at the merge | what happens |
|---|---|---|
| **promotion** (testing → production) | the leg's general-paper copy, where the same trade is also open on real money or the mirror | **closed on the paper book.** It is the third version, and the mirror already carries the same trade, so no record is lost. Use the paper account's `flatten-<venue>-position` system-action, then `mark-operator-flattened` so exit analyses exclude it. If another open position shares that account and symbol, a whole-symbol flatten would close it too, so the close is per row instead. |
| promotion | a general-paper copy with no real-money or mirror sibling | **runs to its own exit.** It is the only copy of that trade. Closing it would cut a record short, and a status change is not a market signal. |
| **demotion** (production → testing) | the real-money and mirror copies | **run to their own exits.** They keep open, block new: SL/TP stay resting and the exit monitor keeps managing them (E21, `order_monitor.exit_population`). New entries go to the floor only: new real-money entries stop because the leg leaves the real-money roster (`Coordinator.multi_account_execute` drops a package for an account whose roster does not list the leg, `strategy_not_assigned`), not through a new flag. The trade desk can still act on any of them on its own merits (`MD-TRADE-DESK`). A status change does not choose an exit time on real money. Operator decision, 2026-11-12 decisions page x3, verbatim: *"Let them run to their own exits; block new real-money entries"*. |
| **retirement** (→ inactive) | any copy | **runs to its own exit** (E21). |

That is at most two copies of any trade on the judged books (general paper, real money, mirror). Prop and options accounts sit outside
the status model and are reported, not judged.

**The positions read** is `python3 scripts/ops/status_move_positions.py`, logic in `scripts/ops/status_move.py`. It is the runtime half of
`strategy-status-guard`: the guard reads rosters in CI, where positions cannot be read. It classifies every open position as `on_book` ·
`not_judged` · `close_duplicate` · `close_netted` · `run_out` · `unexplained`, and it lists any trade open more than twice. It reads
`/api/bot/positions?include_paper=true`, whose rows carry `orderPackageId` since 2026-11-14 (#25993, row POSITIONS-API-ORDER-PACKAGE-ID),
so siblings are matched by package (MEASURED); a row without one falls back to leg + symbol + side, labelled ESTIMATED. **Whoever merges a roster PR runs it after the
merge** and handles each `close_*` row as in the table. Since STATUS-MOVE-AUTO-PAPER-CLOSE (2026-11-14) the deploy does the promotion
close itself: a sync that changes `config/accounts.yaml` runs `scripts/ops/status_move_apply.py --apply`, which closes each MEASURED
`close_*` row per trade on its general-paper account only (never real money or a mirror), through the directed-action ->
`live_review_apply` path (the account's own risk manager, venue read-back, one ping), then marks it operator-flattened. A row it
refuses (ESTIMATED match, non-paper target) is printed and stays for the merger.

### Stage 1 is the DEMO FLOOR: every non-retired leg trades there (operator, 2026-10-27, binding)

⚠️ **AMENDED 2026-10-28 by "Three strategy statuses" above:** the floor is the home of every TESTING leg. A PRODUCTION leg
trades on real money + the mirror INSTEAD of the floor, and returns to the floor on demotion. Everything else below stands.

**The rule.** The operator confirmed it in a popup in manager session `session_01C1ooo4kqBbng7vytdG1UVs`,
2026-10-27 ~07:10Z; the answer, verbatim, was *"Yes, that's the rule"*:

> Every strategy and ML-driven leg that isn't fully retired TRADES on the demo floor: bybit_1 for crypto,
> alpaca_paper / ib_paper for equities and futures. Shadow (logging only, no orders) is not used for
> non-retired legs. The mirror is the portfolio test; real money is promotion only.

The operator's own words, from chat: *"the lowest level of anything, of any strategy or ML, is trading on Bybit 1 ... so that
it can generate data about all of the things that we're running. The mirror account is where we do ...
the testing of the portfolio level ... Nothing should be just watching, and especially all of these
mechanisms that we're in the process of building need to be on Bybit 1 already, so that we can catch
mechanical bugs while we're still improving the actual function."*

**What follows from it:**
- **The floor is the default home.** A leg trades on its demo floor from the moment it exists until a retirement record removes it. A missing Stage-0 pass does not keep a leg off the floor. It keeps the leg off **real money and the mirror** (Gate 2), and nothing else.
- **`execution: shadow` is not a holding stage.** Shadow is no longer used for non-retired legs. A mechanism still being built (the desk leg, the short-hold lane, a new ML head) goes on the floor early, so mechanical bugs show up while the function is still improving.
- **Demotion stops at the floor** (and, since 2026-10-28, a demoted production leg is put back ON it). The operator's popup answer, 2026-10-27, verbatim, was *"Demote stops at the floor (Recommended)"*. A leg that fails Stage 0 or underperforms is demoted out of real money and the mirror and stays on its demo floor. `MD-S1-CUT-ON-STAGE0-FAIL` and `MD-DEMOTE-S1-OFF` are rewritten to match. **Only an explicit retirement record removes a leg from its floor.**
- **Real money is promotion only.** Gate 2 (`MD-PROMOTE-S1-S2`, manager-merged PR on the data-backed rule, CLAUDE-RULES-CANONICAL § "Data-backed Tier-2/3 decisions"; no operator merge, 2026-11-03) and the prop superset gate are unchanged.
- **Shadow is not a step on the way to real money — for strategies, ML heads and features alike** (operator, 2026-11-12, decisions page p3, verbatim): *"We already said that things get promoted to real money based on backtesting, shadow on paper is only for something that is demoted and in iteration, not a step on the way to real money "*. A Stage-0 pass on a registered rule, net of the full cost stack, is what promotes. A paper or shadow run is for a demoted leg or model while it iterates; it is never a stage a passing candidate must clear first. Record: [`thursday-planning-2026-11-12-answers.md`](thursday-planning-2026-11-12-answers.md).
- **Exceptions are named, never silent.** A leg no demo venue can serve (e.g. `xauusd_trend_1h`: OANDA practice is `dry_run` and OANDA US cannot trade XAU_USD) or one blocked by a guard (same-symbol allocation without slices on alpaca_paper) is listed with the reason on its checklist row until the blocker is fixed.

### The soak is MECHANICAL — and there is no soak step before real money (operator, 2026-10-15, 2026-11-01 and 2026-11-12, binding)

<!-- SOAK-RULE-CANONICAL: the ONE statement of the soak rule. Every other doc points here
     (soak-doctrine-guard CHECK E refuses a live doc or skill that restates a long soak). -->

**Gates this adds or changes:** it REMOVES one — Gate 2 requires no paper soak at all (2026-11-12; before that, only legs with
proven mechanics skipped it). It adds none.

⚠️ **2026-11-12 — NO STEP between Stage 0 and real money.** Operator, chat to Manager Session 2026-11-11a ~16:35Z, verbatim: *"you're going to retire the step from the ML. Everything goes through the new flow, back testing, live money, and then if it gets demoted, it soaks to still generate data while we iterate on it. That is the only acceptable flow. There is nothing in between proving edge on back testing and real money. Absolutely no steps."*
Granted for the strategy ladder by popup ~21:10Z ("Grant it") as `MD-PROMOTE-S1-S2` `bar.soak_step: retired` (PRs #25401 / #25491).
What this means, and it SUPERSEDES rules 1–2 below wherever they disagree:
- A leg that clears Stage 0 goes to Stage 2 (live + mirror) on the Stage-0 record alone. No paper soak, no "one small trade" first,
  no `mechanics_proven` precondition — `mandate_resolver` still RECORDS `mechanics_proven` as evidence, and the first live trades are
  a named closing observation on the promoting PR (monitoring, never a gate).
- A soak now has ONE job: a leg DEMOTED from real money soaks on the demo floor (Stage 1) to keep generating data while it is iterated
  on. TESTING legs that have not cleared Stage 0 also trade there. Neither is a step a Stage-0 pass must clear.
- The same flow governs ML models (registry stage is a housekeeping label; offline evidence → `advisory` directly; demotion →
  `shadow` to soak for data) — ML-STAGE-RETIRE, PR #25400.

(History, kept: `config/mechanics_paths.yaml` was an evidence input to the 2026-11-01 rule below, not a switch on what trades.)

Verbatim (2026-10-15): *"A soak is a mechanical verification that was already proven in backtesting, and nothing
needs to soak for more than one or two trades."*

**2026-11-01 — mechanics proven means no paper soak.** Operator directive, verbatim (chat to Manager Session 2026-11-01a, ~07:55Z):
*"I also want us to, in general, we need to sort of update the process for promotion. Like, not everything really needs to be soaked,
because if the whole idea is that we're basing the decisions off of the quality of the testing, and we're not using the soaking for
performance, which we're not, and we shouldn't be, then, like, we don't need to prove everything on, a mechanical soak. If it's not
using a new training mechanism, then there's no reason, like, if it needs to, it can also be tested on, one very small trade, just to
make sure that everything works end-to-end, and then, it doesn't need to keep on soaking in paper. If it proved itself on the back test
and the mechanics are proven, for that, paper and real money are the same, so we can do, fake trade on paper money just to test the
mechanics and then move it to real money. There's no reason why we need to, watch it trade on paper first if we're confident enough in
the results, and that is the pipeline here, right? Good testing results, and then we're not, testing things in a real simulation for
weeks on end, because we just don't have that amount of time for the kind of data that we're generating."*

⚠️ **Confirmed reading:** "new training mechanism" means **new execution mechanism**. Operator confirmation, 2026-11-01 ~08:00Z (relayed by Manager Session 2026-11-01a), verbatim: "Yes, that is the correct interpretation."

**The rule, in order:**
1. **Mechanics already proven → straight to real money.** A leg that clears Stage 0 (committed, pre-registered evidence record, net of
   the full cost stack, holdout) goes to Stage 2 (live + mirror) with NO paper soak when `soak_state.mechanics_proven(leg)` is true.
   Its first 1–2 live trades are a **named closing observation** on the PR and checklist row (what executes, what it is compared to).
2. **New mechanics → ONE small end-to-end trade, then real money.** A leg with new code on the order path (new adapter, broker,
   bracket/management code) proves it with one clean small trade — on paper, or at minimum size on real money — then moves. No extended
   paper watching. That trade is a soak with `n_needed: 1`.
3. **Edge is never decided here.** Stage 0 decides edge. Realized cost and live-vs-backtest are monitoring (the mirror's net-of-cost
   window is the demotion signal). The prop superset below is unchanged. TESTING legs that have not cleared Stage 0 stay on the demo floor.
4. **2026-11-03: the two tracks are independent.** Mechanics (build if new + one small clean trade) and edge (Stage 0, iterated
   until it passes) run in parallel and in either order; a leg promotes the moment BOTH are green. Builds are still prioritised,
   not automatic. Operator, verbatim (chat to Manager Session 2026-11-03a, ~10:00Z): *"if we come up with a new strategy that
   needs new mechanics, then we can build and test those regardless of what happens on the backtesting side. At least if, like,
   we shouldn't necessarily build everything, but ... the backtesting should be its own separate path. That's not dependent on
   the mechanical trade, right? Like, that doesn't have to be chronological."*
5. **2026-11-03: promotion is manager-merged, not operator-merged.** A promotion with a committed Stage-0 evidence record and
   proven mechanics is decided, merged and deployed by the manager, which then notifies the operator (CLAUDE-RULES-CANONICAL
   § "Data-backed Tier-2/3 decisions"). Operator, verbatim (same session, ~10:05Z): *"promotion shouldn't need my merge at this
   point in the end. We've already established that if the data supports it, then that pipeline is supposed to run
   automatically and doesn't need me for tier 3 changes as long as there's data supporting the changes being made."* Popup
   ~10:06Z, same session: `autoland` is NOT added to `MD-PROMOTE-S1-S2` ("Manager merges (Recommended)"): a manager session
   verifies the evidence record before real money moves. **Gates this changes:** removes the operator merge; adds none.

**`mechanics_proven` is decided by a script from records, not prose** (`scripts/ops/soak_state.py::mechanics_proven`, read by
`mandate_resolver` when `MD-PROMOTE-S1-S2`'s `bar.mechanics_proven` is set). True when EITHER (own) the leg's own soak contract reads
`passed`, OR (path) the leg is registered `delta: none` in `config/mechanics_paths.yaml` and a *different* leg registered on the same
`path` and `exchange` has a `passed` soak (≥ 1 clean closed trade, graded by `grade_trade`). `delta: new_code` is never proven by a
path. The registry starts empty; the promoting PR adds the entry, and the resolver verifies it against SOAKS.json.

- **What a soak asks:** do the mechanics work for this leg? Edge was settled offline at Stage 0.
- **PASS** = the first `n_needed` (1 or 2) CLEAN trades. Clean = the signal fires · the order is placed
  with the right size and side · a real SL and a real TP rest at the venue · management (trail/amend)
  does not fault · the exit is journaled with a TP / SL / strategy reason and a price · the fill and
  fees are recorded.
- **FAIL** = a mechanical fault (a reconciler / watchdog / orphan close, a naked or unstamped bracket, a
  sentinel TP, an unrecorded fill or fee). Fix it, then re-soak; the next clean trades pass it.
- **No sample size, no calendar.** A soak has no end date, no duration, no expected rate and no power
  calculation. A leg with no trade yet is `awaiting_first_trade` — waiting, not failing.
- **Realized cost and live-vs-backtest are ONGOING MONITORING** (R3, R5, `live_vs_backtest.py`) — the
  Gate-2 demotion signal and the underperformer first step. They are never soak exit criteria.
- **Shadow** legs prove what shadow can (a complete package, sized and recorded dry on every rostered
  account); a passed shadow soak is not a Stage-1 soak. **Live prop trades count** as soak trades.
- **Where it lives:** contracts `docs/claude/work/SOAKS.json` (a mechanical `checklist`, `n_needed` ≤ 2);
  state `scripts/ops/soak_state.py::soak_states()` (`passed` · `mechanical_fail` · `in_progress` ·
  `awaiting_first_trade` · `unknown`) and `mechanics_proven()`; registry `config/mechanics_paths.yaml`; guards
  `soak-contract-guard` (the contracts and the registry's shape) and `soak-doctrine-guard` (the docs, skills and generators).
- **Landed:** the 2026-11-01 amendment (`bar.mechanics_proven`) landed; on 2026-11-12 `bar.soak_step: retired` (operator grant, PRs
  #25401 / #25491) removed the soak precondition entirely. The soak definition above now describes the DEMOTED-leg data soak and the
  first-live-trade closing observation, never a promotion step.

- **Exception — a config-only improvement to an existing, already-live strategy (operator, 2026-10-18,
  binding).** Verbatim: *"in general, yes, things need to pass a mechanical test on paper, but if it's an
  improvement like this to an existing strategy, and it's just configuration that's already based on, like,
  the theory that's proven itself, then we should move forward with that and just monitor the first trades
  to make sure that they execute correctly."* This is the `delta: none` case of the rule above, generalised from config-only to any proven path. So a change that is **configuration only** on a leg that is
  **already live**, backed by a **committed, pre-registered evidence record** (net of the full cost stack,
  clearing a rule registered before the run), goes live directly — no soak alias, no separate soak stage —
  and its **first 1–2 live trades are monitored** for correct execution. The monitoring is a named closing
  observation on the change's PR and checklist row (what executes, what it is compared against); a fault
  there is a mechanical fault like any other (fix it, or revert the config). **New strategies and new code
  paths still soak** as above; so does anything that needs code to run. This relaxes the *placement* of the
  mechanical check (live, watched), not the evidence bar, and it does not touch the prop superset below.

- **The Claude desk (`claude_desk`): one passed paper/demo soak covers later packet, brief and symbol changes
  (operator, chat 2026-10-27 ~16:00Z, binding).** Verbatim: *"once the demo soak is placed now, that on the paper
  accounts, that's good enough. That's the same as passing a soak once there's an edge, because the mechanics are
  the same. ... the format of the packets or the information or the symbols, like all those things don't matter. So
  once the paper soak passes, that part is ready."* So after `claude_desk` passes its soak on the paper/demo
  accounts, a later change to the scan packet (its format or the information in it), to the desk brief, or to the
  symbols it covers does not need a new soak: the order path those trades take is the same. It does not relax Stage 0:
  every such change still reaches a real-money book only on its own committed, pre-registered evidence record
  (`docs/research/desk-edge-program-2026-10-27.md`). Other docs point here and do not restate it.

**Stage 2 is one stage, not two.** The mirror and the live account carry the
same strategies and take the same trades at all times (operator, 2026-09-21).
The mirror is the honest-size read of the live book, not a separate rung.

⚠️ **Alpaca mirror = SUPERSET (operator, 2026-11-01, chat, verbatim):** *"The paper portfolio decision is wrong - it should mirror
the live account, as per the definition of paper mirror."* and *"The only difference with alpaca mirror is that it also has shorting
and includes the symbols we can't yet trade on alpaca live, but there's no excuse for that account having nothing/less than alpaca
live trading, that's a serious process flaw that is unacceptable"*. **Supersedes B2** (strict equality minus the affordability
proxies, "empty live ⇒ empty mirror"). `alpaca_portfolio` carries every `alpaca_live` leg (each proxy as its full-size underlying),
trades both sides, and may carry the symbols live cannot yet trade; `tests/test_paper_portfolio_accounts.py` fails on an empty or
smaller mirror. The Bybit pair stays strict equality.

**Consequence: R4 becomes a DEMOTION gate, not a promotion gate.** A mirror
that carries identical strategies only ever holds data for legs already live,
so it cannot gate entry. It gates exit. This is the falsifier the system has
never had — nothing currently demotes anything, and 21 retirement candidates
have produced zero retirements.

### What does not pass goes back into research — THE research workflow (operator, 2026-11-01, binding)

<!-- RESEARCH-LOOP-CANONICAL: the ONE statement of the research workflow. Skills and docs point here; they never restate it. -->

**Gates this adds or changes:** none on research work. Retirement gets HARDER: the count-based minimum in
`scripts/research/family_retirement_policy.yaml` (v2 `configs_tested: 3`) is replaced by lever exhaustion (v3). Every field below
is filled by default by the tools; nothing refuses a unit for lacking one.

**The operator, verbatim, 2026-11-01:**
1. ~12:59Z: *"first, these rules apply to MLs as well, not just strategies or live reviews. second, if the data doesn't pass, it
   goes back into research for improvments and testing. THere is no other pipeline for underperforming strategies/mls. I don' twant
   to keep finding strategies sitting arround on paper testing with no clear plan"*
2. ~13:01Z: *"its also not jsut that each one gets a plan as a one off - this is the only kosher workflow in the research side of
   the system, and it must be upheld going forward"*
3. ~14:00Z: *"Okay so not quite. First of all, I don't know why we decided one hypothesis sometimes like that's not necessarily a
   format that's going to be good across all the different things. So get rid of that like we need to think of how we're actually
   doing an iteration. Not just have like the one I hypothesis thing. That's ridiculous. Been through several operations and we
   really have dated to support the idea that there's no levers that we can pull to affect the outcome then we can. we can retire
   strategies ever. There's just like it cannot possibly be that a strategy that we haven't made a decision to retire a strategy and
   it isn't doesn't have an edge and we're not doing anything with it. That's what's unacceptable here. That's why we need to have
   iterations if we've integrated and we have actual not. We've done three random tests and those three tests didn't pass, so we're
   done. No, that's not how it works. Once we've proven conclusively that we cannot find an edge on a certain strategy, we can retire
   it, and until then it needs to be an iteration. We cannot have a situation where we either retire something because we tried once
   and it didn't work or we just leave. Things that aren't working is not working because we don't have a process for iterating.
   That is the problem that I still don't understand how we have, and that's the problem that we're fixing here. That's what needs
   to be in the process that we're building here"*
4. ~14:04Z: *"And yes, part of the iterative process is understanding why something is failing. It can't just be, oh, it didn't
   work, then let's try something else random. No, we have to have a process here by which we understand how to test the different
   levers so that we can understand how each lever affects the outcome, and based on that, decide if something has potential or not
   have potential. We can't just keep on doing this each time is a complete, guess of luck, and either it works or doesn't work.
   That's just not how, that's definitely not how trading firms work, and I don't understand how that's still the process that we're
   working by, considering how many times we've tried to go back and fix the process to be more like how actual trading firms work.
   So we need to make sure that our research process helps us understand the outcomes and not just test them and then randomly test
   something else."*
5. ~14:04Z: *"And that isn't just applied to things that aren't working right now. This is the workflow. It's building and
   designing in a way that allows us to test specific variables and then iterate based on those results, not just random crapshoots
   every time."*
6. ~14:09Z: *"And just in case it isn't explicitly clear, this is part of the mandate of the regular research operations skill and
   routine. But why would we, what are we doing with it if not using it in order to improve and figure out what we're doing? Like,
   this is just so, it's very frustrating, and we need to make sure that it's not, that we're not falling into these traps. We need
   to design correctly from the beginning, and I don't understand how many times we can audit and redesign the system and still be
   finding ourselves in fucking amateur hour. It's insane."*

**The workflow — for EVERYTHING, by design.** It covers every strategy leg, ML model or decision head, and live-review action
class: new ones, failing ones, and ones that pass and trade live. It is the research workflow, not a remediation path. Its centre is
**understanding how each lever moves the outcome**, never pass/fail alone.

1. **DESIGN PARAMETERISED FROM THE START.** A new strategy, model or class is built with its levers declared up front, in a lever
   manifest (`research/levers/<subject>.yaml` `declared:` — each lever, its range and its hypothesised effect). The harness can
   vary each lever independently. The first test is a **structured design**: one-factor sweeps or ablations of the declared levers,
   with the base as the control. It is never a single configuration. No unit type is exempt from declaring which variables it
   measures; an `origin: new_hypothesis` unit carries its manifest too.
2. **ATTRIBUTE EVERY RESULT FIRST**, before any next test is chosen. Net R is decomposed into:
   - entry quality: MFE, and the share of trades that reach 1 R;
   - exit capture: realised vs MFE, and losers that had reached 1 R;
   - filter effect (read from the filter lever's arms in the map);
   - cost share: gross vs net.
   
   Each component is split by year, direction, exit reason and regime / ADX bucket (by symbol and session too where a subject
   spans several; the tool does not compute those two splits yet). A shared tool computes it from
   the committed trade rows (`scripts/research/lever_map.py`, reusing the harness emits). The finding is written into the result's
   disposition.
3. **KEEP A LEVER RESPONSE MAP PER SUBJECT**, persistent and cumulative (`research/levers/<subject>.yaml`). For each lever family it
   records:
   - the values tested;
   - the measured response: n, net R and the delta vs baseline;
   - the shape: flat, monotone, peaked, noisy or single point;
   - fold and regime stability.
   
   Every result appends to it. It answers "how does each lever affect the outcome":
   - a **smooth, fold-stable** response on a lever is **potential**;
   - a **spiky single-point optimum** is **overfit**, not an edge;
   - a **flat or noisy** response on every material lever is evidence of **no edge**.
4. **CHOOSE THE NEXT TEST FROM THE MAP, NEVER AT RANDOM.** Each unit cites the attribution finding, the map entries it builds on,
   the lever it measures next, and why that lever, by expected information or value. The methods are a desk's:
   - one-factor sensitivity and ablation before combinations;
   - response surfaces where interactions are suspected;
   - every variant registered before the run and counted against multiple-testing correction;
   - walk-forward and regime splits;
   - ONE holdout read for a survivor.
5. **LIVE THINGS KEEP BEING MAPPED.** A leg or model that passed and trades live still has a map. Its levers are re-measured on new
   data on a standing cadence, so the demotion signal is mechanistic: we see **which lever's response decayed**, not only that P&L
   fell. Improvements to live legs come from the same map.

The lever families (`scripts/research/family_retirement_policy.yaml` v3 `lever_families`):
- **strategy leg:** entry rule / threshold, exits / brackets / TP / trailing, filters, regime gating, timeframe, symbol set,
  direction, session, sizing vs cost;
- **ML model:** features, labels / targets, recipe / learner, universe, horizon, decision threshold, calibration;
- **live-review class:** trigger, timing, action bounds.

**Exactly two states for anything that has not passed:** it is **ITERATING**, or it is **RETIRED by a lever-exhaustion record**.
Two states are forbidden, by name:
- **(a) retired after a few tries.** An attempt count, a number of failed tests or a date is never grounds for retirement.
- **(b) failing with no active iteration.**

**Potential vs retirement is read from the map.** A subject retires only when its map shows every material lever family flat or
noisy, at adequate declared power, net of the full cost stack, across regimes (disjoint windows or ≥ 4 folds).
- The record is a family review (`research/family_reviews/<family>.yaml`) whose `lever_map` lists each family and its evidence, or
  why that family does not apply. It also carries the six existing protocol items.
- `family-retirement-guard` checks the record.
- Until that record exists, the subject **iterates**.
- Practice basis: `docs/reference/trading-and-model-practice-principles.md` R7–R8 (and R5, reconciled: uncounted trial is the
  anti-metric, counted lever search is not; M4–M5 for selection control).

**Every result gets exactly one disposition, in the pass that reads it:**
- **pass** → holdout once → promotion proposal (Tier 3, through the ladder above);
- **next iteration** → chosen from the map and authored in the same pass;
- **retired** → only by a lever-exhaustion record.

**Worked example — `trend_donchian_eth_prop`** (the one leg on three prop books that fails Stage 0):
- **Attribution** (`research/levers/trend_donchian_eth_prop.yaml`, from its Stage-0 trades, n = 165):
  - +14.5 R gross against 14.7 R of total cost. The cost share is 1.02 of gross, so cost erases a real gross edge.
  - Shorts net +2.7 R; longs net −3.0 R.
  - Stops lose 43.9 R. 11 losers had reached 1 R of MFE first.
- **Map:** exit, filter, session and sizing have been tested. Entry, regime gating, timeframe, symbol set and **direction** have
  never been.
- **Next tests, from the map:**
  - entry selectivity (min_confidence 0.7 / 0.8) and an ADX ≥ 20 filter (`RQ-20261101-78fc-14`);
  - then direction (long vs short only), which the attribution points at;
  - then regime gating by vol cell.
  
  Each is a one-factor sweep against the declared leg. A smooth, fold-stable response goes to one holdout read and the prop gate.
- The ML and live-review loops work the same way: ENTRY's recipe and target levers (`fs05-01`, `fs06-01`) after the feature
  ablation read inside its noise floor; the tighten class's timing and bounds levers (`78fc-09`) after the early-cell loss.

**Every unit has its place in the loop**, recorded on the unit and filled by default by the tools (`queue_replenish.py` stamps
`origin`, `design` and `levers_declared`):
- `iteration:` — the subject; `from_result`; the diagnosis (the attribution finding); `search` (the lever families and grid this
  pass measures, and why); `map_entries` (the map readings it builds on); `levers`; `attempt`; and `due_by`. Or:
- `origin: new_hypothesis` — with `origin_reason` and its lever manifest. The template refill stamps `origin: standing_remeasure`.

**Visible every day, measured, not prose.** These numbers have a `could_not_look` state and are reported in the manager's daily
review (step 4c) and in every research-ops checks packet (`iteration` block):
- the **orphan count**: subjects failing with no live iteration. Target **0**.
- **lever coverage** per subject: families tested, live and remaining (`iteration_orphans.py --levers`, `lever_map.py --summary`).
- **workflow shares**, each with its population:
  - structured designs vs single configs;
  - units citing a parent result or map entry;
  - units declaring their levers;
  - results recorded in a lever map.

The weekly audit samples 5 units against this section (C14).

**Why the earlier redesigns did not stick (root cause, measured 2026-11-01):**
- **The rules lived in prose.** Since 2026-10-01, 14 commits changed the research rule docs and skills (research-ops,
  programme-review, PLANNING.md, this plan), against 5 for the generators (`research/templates/*`, `queue_replenish.py`).
- **The tools that generate work kept generating single configurations.** 4 of the 6 templates emit one configuration per unit
  (roster-walkforward, prop-fit, leg-corpus, macro-valuation); only m20 and e35 sweep a lever. Of the 1,580 units authored
  2026-10-02..11-01, **42%** were structured designs (a baseline arm plus variants, or a lever sweep), and **32%** varied one lever
  family against a baseline control.
- **Results were cited, but nothing was learned per lever.** 72% of those units cite a prior result in their text. Yet there was no
  per-subject record of how each lever moved the outcome. As a result, **93 of 495** lever families across the 55 rostered legs have
  ever had a graded test, and 23 of the 49 testing legs had none in any family.
- **Nothing measured whether a result informed the next test.** The 2026-10-28 checks packet counted FAILs with no next test named
  (`fails_without_next`), not whether the next test came from what the result taught.

This section fixes each one in the tools: the lever map and its backfill, the default design and lever stamps in the replenisher,
the workflow shares in the daily packet, and the C14 audit sample. Converting the 4 single-config templates into structured
designs is the remaining build (row `RESEARCH-TEMPLATES-STRUCTURED`).

**Superseded by this section:**
- authoring research to meet a runnable-queue floor, and tests that change no decision: STOP-GENERATED-AUTHORING (operator popup
  2026-11-01 *"Stop floor-driven units (Rec.)"*, #22107);
- volume targets: RESEARCH-SLO-YIELD (*"Replace with yield SLOs (Rec.)"*). The pipeline is measured by **understanding gained**
  (results attributed, map entries added, next tests chosen from the map), **iterations advanced and survivors found**, never by
  units authored;
- any retirement or forced decision keyed on a count of attempts;
- any "one hypothesis per variant" format.

**Where it is carried out (each points here):**
- research-ops — its CORE MANDATE every pass (`.claude/skills/research-ops/SKILL.md` § "THE CORE MANDATE");
- programme-review (weekly);
- the manager's daily review (4c) and research-ops dispatch;
- `/perf-followup` Track 1, `/ml-review` and `model-training`;
- `frontier-research` intake;
- `new-strategy`, `exit-refinement`, `live-trade-review` class design and `backtesting`;
- weekly-audit C14.

### Prop accounts trade what bybit_2 trades — the prop gate is RETIRED (operator, 2026-12-04, binding)

Operator, chat 2026-12-04, verbatim: ~05:30Z *"why aren't the trades on bybit 2 being placed on velotrade? We said prop accounts run the same strategies as the regular crypto accounts now"*; ~05:40Z *"We removed the prop gate, to be replaced with possible higher confidence thresholds for trades if backtesting supports it"*.

- A **prop** account (`account_class: prop`: breakout_2 · tradeify_1 · velotrade_1) runs the **same strategies as the
  regular crypto real-money account (`bybit_2`)**, each on the symbols that leg declares, limited only by what the prop
  venue can trade (`src/config/symbol_sets.py::leg_symbols`, exactly as for any account; § "An account configures
  strategies, never symbols"). The scan desk `claude_desk` stays off prop unless the operator says otherwise.
- **No prop EV/survival record is required.** The `comms/prop_survival/<leg>.json` records stay as **history**; nothing
  reads them as a gate or a symbol filter (row `PROP-PARITY-FIX`, which retired the population narrowing in
  `leg_symbols`). The diff-scoped `prop-roster-gate-guard` is retired by this decision; until its script is removed it
  can only refuse a roster ADD in a PR, and live prop rosters are set via the VM overlay (manager skill § "Config changes
  go direct on the VM — never a PR").
- **Future, not built:** higher confidence thresholds for prop trades, **only if backtesting supports them** — a research
  question for the queue, never a gate added without that evidence.
- Venue-side limits are facts, not gates: a symbol the prop platform has no instrument/lot entry for
  (`config/prop_platforms.yaml`) is not tradable there and is dropped with a visible reason
  (`meta.dispatch_exclusions_by_account`).

> **Superseded 2026-12-04** — the 2026-10-15 rule *"Prop legs clear a SUPERSET of the ladder"* (everything a real-money leg
> clears PLUS the prop EV/survival gate against the firm's DD limits, `comms/prop_survival/<leg>.json`; verbatim principle
> *"if anything, the prop accounts should have a higher bar to clear because of the DD limits"*), its grandfathered legs and
> row `PROP-GATE-PARITY`. History only.

**Amendment (operator, 2026-10-15): live prop trading counts as Stage-1 soak evidence.** *"If they've passed
a soak test trading live on the prop accounts, that should count as a pass and they can go live on bybit 2 as
well."* Under the mechanical soak (above) this is checkable per leg on its first 1–2 DISTINCT prop signals
(one per order package, however many prop accounts it filled on): a signal is clean when at least one
account's fill clears the prop checklist — order with side and size, a venue-read SL and TP, management,
an exit journaled with an sl/tp/strategy reason and a price (`soak_state.grade_prop_signal`; the prop journal
has no fee column, so the fee item is proven on the Bybit path). An operator's manual close is neither clean
nor a fault. **Live-vs-backtest (`scripts/research/live_vs_backtest.py`, PR #18382) and realized cost are
ongoing monitoring, not soak clauses** — a promotion to bybit_2 still checks cost against **Bybit's own
MEASURED cost for that symbol**, and today the granted `MD-PROMOTE-S1-S2` still asks for a PER-LEG R3
`consistent` verdict (see the proposed amendment above). A PASS feeds `MD-PROMOTE-S1-S2`:
a PR adding the leg to bybit_2 **and** bybit_portfolio together (mirror equality tests; the manager merges on the data-backed rule, not auto-land),
and the evidence record must first carry a **portfolio-overlap check** (e.g. `trend_donchian_eth_prop` 1h beside
`trend_donchian_eth_4h`: signal/return correlation and combined drawdown). The bybit_1 soak stays as a parallel
source; contracts carry both (`sources` in `SOAKS.json`). This PR promotes nothing.

### Two structural facts about the roster

- **The Bybit mirror invariant exists and is enforced** —
  `tests/test_paper_portfolio_accounts.py::test_bybit_portfolio_mirrors_bybit_2_exactly`
  pins the rosters together. `bybit_2`: 6 strategies, `bybit_portfolio`: 6.
- **The Alpaca mirror is a SUBSET invariant, not an equality one.**
  ⚠️ **SUPERSEDED 2026-11-01** (operator: the Alpaca mirror is a SUPERSET, § "Stage 2 is one stage"). History:
  ⚠️ **RESOLVED BY B2, 2026-09-21** — the operator chose strict equality and the
  invariant now reads
  `test_alpaca_portfolio_mirrors_alpaca_live_exactly_minus_proxies`. The
  diagnosis below stands as the record of why; the leg counts in it predate
  **A6** (#12673), which cut `alpaca_live` from 5 legs to 3 the same day, so the
  mirror surplus is **12**, not 9.
  ⚠️ **CORRECTED 2026-09-21, same day.** This row first read *"No invariant
  exists"* — **that is false, and I inferred it instead of grepping `tests/`,
  which is a RULE ONE failure in the exact shape RULE ONE names.**
  `tests/test_paper_portfolio_accounts.py::test_alpaca_portfolio_mirrors_alpaca_live_minus_proxies`
  exists and asserts `set(live legs − affordability proxies) ⊆ set(portfolio
  legs)`, in **every** state including the empty one.

  What is true is narrower and is still the problem: it guarantees the
  direction that **protects real money** — no live leg trades without a paper
  counterpart accruing beside it — and it **deliberately does not** assert the
  converse. The test says so in terms, with the reasoning: asserting equality
  during a staged go-live *"would force `alpaca_portfolio` down from 14 legs to
  1, destroying the paper research book that the eventual roster selection
  depends on."*

  Measured 2026-09-21: `alpaca_live` 5 legs, `alpaca_portfolio` 14. So the
  mirror is **not** a like-for-like honest-size read of the live book the way
  `bybit_portfolio` is, and **Gate 2's demotion signal cannot be read off its
  aggregate** — nine of its fourteen legs are not on the live book at all.

  → **B2, and B2's scope changes with this.** It is not "add an invariant."
  It is: decide what the Alpaca mirror is FOR, then make the invariant say
  that. The test's own argument against blind equality is good and must be
  answered, not overwritten.

---

## 3. The research loop

The fix for "propose only" is to **decide before you measure**. Every queued
question carries its decision rule up front, so the result **is** the decision
and the interpretation step — where everything currently dies — is removed.

```yaml
# research/queue/<id>.yaml — extends the schema that already exists
hypothesis:     one falsifiable sentence
population:     what data, minimum n, how power was computed
instrument:     which harness — and whether it runs the LIVE order path
decision_rule:  IF <result> THEN advance to stage N
                IF <result> THEN kill
cost:           runner-hours
tier:           approval the resulting change needs
```

The dispatcher already exists and fires daily at 06:20 UTC. It has had
**nothing due since 2026-08-31** — the queue holds five units, three on monthly
cadences. The machine is running against an empty input.

**What happens to a result**

- **Advance, Tier-1 or 2** → applies itself. No human in the path.
- **Advance, Tier-3** → arrives at the next daily sync as one line: the rule
  already agreed, and the number that met it.
- **Kill** → closes the question and lands in the ledger. A null is an asset,
  not a memo.

**Since 2026-11-01 the loop itself is stated once, in § 2 "What does not pass goes back into research — THE research workflow"; this section's queue schema and result routing serve it.**

⚠️ **The default is refinement, not a one-strike kill** (operator, 2026-09-27):
*"our default is never to just kill ideas because of one bad pass, we should
always strive for refinement/testing/more research. Only kill things when
we're certain they are no longer worth our time."*

**Shadowing is part of the loop, not a parking lot.** The soak book
(`bybit_1`, `alpaca_paper`) is where legs that have not passed make decisions
on real-time data so we can see the outcomes and learn how to tweak them.
Reviewing those legs is a standing research input (operator, 2026-09-21).

### The queue replaces the roadmap

`ROADMAP.md` is 668 KB, reads 191 ✅ to 24 📋, was last updated 23 days ago and
carries its own header: *"nobody has verified this document's status — do not
act on it as current."* Milestones measure construction. A question queue
measures learning, which is the thing that is not happening.

### Three mechanical faults stop results landing

1. **19 of 23 research workflows produce an artifact and an issue comment and
   nothing else** — no durable record anyone can query later. → **C2**
2. **`replay-pregate-nightly` has never landed a report on `main`, ever** —
   `runtime_logs/**` is not in `TIER1_SURFACE`, so `pr-landing-guard` R5
   rejects the commit. Separately the trainer is swap-thrashing, so 6 of 6
   nightly runs die at 10 of 22 heads and **no non-BTC head has ever been
   graded**. → **C3**
3. **9 of 13 backtest harnesses are wired to no workflow**, and the default
   candle file is a 5,001-row smoke fixture spanning 3.5 days. → **C4**

---

## 3b. The follow-through pipeline — why things get dropped

> Added 2026-09-21 on operator direction: *"there's too many things here that
> get just dropped halfway through, and that was definitely one of the problems
> we were trying to solve and that still doesn't seem to have been resolved…
> not just more CI guards or whatever, not just building up the CLAUDE.md —
> actually creating infra that has a pipeline that pulls things through to the
> finish."*

⚠️ **This is an honest gap in what § 1 and § 4 propose.** Archiving the
registers removes the place where work rotted; it does not build the thing that
pulls work through. **Until this section is built, follow-through is WORSE than
before the reset, not better** — the rows are in git history and nothing reads
them at all.

**What was archived, measured 2026-09-21:**

| register | rows | unresolved |
|---|---|---|
| `health-review-backlog.json` | 1,663 | 756 `open` + 195 `kept_open` |
| `performance-review-backlog.json` | 146 | 42 + 29 |
| `ml-review-backlog.json` | 111 | 7 + 20 |
| `research-review-backlog.json` | 22 | 16 + 0 |
| `OPEN-ITEMS.json` | **91** | all 91 — every one carries a `clears_when`, 76 marked `loud` |

**1,065 unresolved backlog rows and 91 live monitoring rows.** The health
backlog's own completion rate is **683 resolved against 951 still open** — 42%,
accumulated over months.

### Five reasons the old system dropped things

Stated so the replacement can be checked against them rather than hoped at.

1. **Filing was free; picking up was voluntary.** A row entered a backlog and
   nothing was obligated to read it.
2. **Most rows carried no due condition.** `OPEN-ITEMS.json` was the exception
   and got this RIGHT — 91 of 91 carry `clears_when`. That part is worth
   keeping.
3. **No link back to the generator.** A row from an audit could not re-run that
   audit to ask whether it still applied.
4. **No forced terminal state.** A row could sit at `open` indefinitely. Nothing
   made it either complete or die.
5. **The surface nobody read.** `DUE.md` was rendered, read by the `duty`
   skill, which a session had to *choose* to run. **A reminder is not a
   mechanism.** The operator never saw it.

### The replacement — one intake, a due condition, and an automatic pull

```jsonc
// docs/claude/work/PIPELINE.jsonl — APPEND-ONLY. A JSONL file, not a JSON
// array, because a shared array is what produced the register merge conflicts.
{
  "id": "PI-20260921-0001",
  "what": "one line",
  "origin": {                      // (3): it knows where it came from
    "kind": "audit|review|session|deploy|research|operator",
    "ref":  "the audit/PR/session that produced it",
    "rerun": "the command or workflow that REGENERATES this finding"
  },
  "due_when": {                    // (2): it knows when it needs attention
    "kind": "observation|date|event",
    "clears_when": "what would have to be TRUE — carried over from OPEN-ITEMS",
    "check_every_days": 7
  },
  "next_action": "dispatch_lane|check_observation|apply_mandate|ask_operator",
  "state": "queued|due|routed|done|killed",
  "routed_to": "checklist row id, lane id, or mandate id",
  "terminal_reason": null          // (4): required to leave the pipeline
}
```

**The pull is the part that matters, and it is not a guard.** A scheduled job
renders every `due` item into the daily brief as **section 0 — what came due**.
The manager must give each one a disposition the same day: dispatched to a lane,
applied under a mandate, killed with a reason, or escalated to the operator.

⚠️ **The forcing function is the OPERATOR'S OWN PAGE.** An unrouted due item
appears in the brief every day until it is routed, and the **count of unrouted
items is reported as a number in section 5.** That is the single structural
difference from `DUE.md`: the old due-list was read by machinery that was read
by nobody, so a backing-up queue was invisible to the one person who could
reprioritize it. A rising count on a page the operator opens daily cannot rot
quietly.

**Terminal states are forced, and `killed` is a first-class outcome.** An item
leaves the pipeline by being done or by being killed *with a stated reason*. It
may not simply stop being mentioned. Most of the 1,065 archived rows should be
killed, explicitly — a row nobody worked for months is dead, and recording that
is worth more than carrying it.

### Where the checklist, the queue and the pipeline meet

Three files, one flow — and the **transitions** are what the brief reports.

```
  generator (audit / review / deploy / session / operator)
        │
        ▼
  PIPELINE.jsonl          everything that will ever need a follow-up.
        │                 Carries origin + due condition. May be large.
        │  comes due  ──▶  section 0 of the brief  ──▶  MUST be routed
        ▼
   ┌────┴─────────────────┬──────────────────┬──────────────┐
   ▼                      ▼                  ▼              ▼
 MANAGER-CHECKLIST    research/queue/    a mandate fires   killed
 (a build, in flight) (a question)       (no human)        (with a reason)
```

**This does not reintroduce the eight registers, and the test of that is
specific:** in the old model an item could sit in a register forever without
anyone noticing — 951 rows prove it could. Here, coming due puts an item on the
operator's page and it stays there until it is routed. **If that property is
ever removed, this is the eight registers again.**

---

## 4. The manager, restructured

Keep it. The model was not wrong; the job description was.

**What the manager does**

1. Reads the queue and picks what runs next, against the cycle priority the
   operator set at the last sync.
2. Spawns lanes — fresh by default, correct model, **one question each**,
   scoped so they cannot sprawl.
3. Reads what comes back and applies the pre-registered outcome.
4. Kills or re-scopes a lane that is burning without producing.
5. Prepares the daily brief, and **pushes it before the sync**.

**What the manager may not do**

- Take an item. Unchanged, and already CI-enforced by
  `scripts/ci/check_manager_scope.py`.
- Maintain more than one register. **The checklist is the only one that
  survives.** The lease, work store, session registry, merge queue,
  coordination board, due-list and constraint readout are retired.
- Write narrative observations about its own state. Three timestamped
  `manager_observation_*` keys an hour apart on one row is the failure mode,
  not diligence.
- Exceed the sustainable rate (amended 2026-10-18, § "The budget decision") without saying so.

### Why one register and not eight

Measured over 30 days: 1,005 commits to `docs/claude/work/`, 697 to one backlog
file, 254 to `OPEN-ITEMS.json` — against 141 to the entire `src/` tree. Roughly
one register write per merged PR, across 2,010 merged PRs.

The build plan for that operating model warned, in writing, that *"August ran
45 governance sprints against 2 deployments"* and that a plan whose value
arrives in phase four would reproduce that ratio. It shipped 1 of its 8 phases
and reproduced it.

---

## 5. The daily sync, and standing authorizations

Once a day, same time. The manager pushes the brief **before** the sync, so the
Workflow page and the conversation never disagree.

> ⚠️ **CORRECTED TWICE ON 2026-09-21, both times by the operator.** The first
> draft capped the sync at 30 minutes and the operator at **three decisions**.
> The second draft made 30 minutes a floor instead. **Both are wrong and the
> time framing is now gone entirely** — see 5.1. The superseded text is kept at
> the end of this section, because a session reading a quietly-rewritten
> section cannot tell which version the machinery was built against.

### 5.1 The sync is not measured in time

Operator, 2026-09-21: *"The daily session shouldn't be measured in time. It
takes however long it takes to go through the work I need to do — I don't want
us tracking an arbitrary time limit to measure performance."*

**There is no target duration, no floor and no ceiling.** The sync runs until
the work in it is done. A clock is a proxy, and a proxy that gets tracked
becomes a thing to optimise: a manager measured on session length has a reason
to compress a real decision or pad a thin one, and neither serves anything.

What the manager owes is **the work being ready** — every item prepared to the
point where the operator can act on it without going and finding something.
Whether that takes eight minutes or ninety is an output of the work, not a
target.

### 5.2 The cap is removed, and standing authorizations replace it

Operator, 2026-09-21: *"We need to think of a better way to give more
decision-making power, more things automated — not create less decisions and
limit how much work we can actually do… how can I give blanket permissions up
front that allow for more decisions to be automated so that we can keep things
running."*

**The cap treated the operator's attention as the scarce resource and rationed
it. The actual scarce resource is throughput, and rationing decisions throttles
it.** The fix is not a bigger cap. It is to stop most decisions from needing a
person at all.

A **mandate** is an operator decision granted ONCE, in advance, that lets the
system act inside stated bounds without asking again. It is the pre-registered
`decision_rule` of § 3, lifted from the single question to the CLASS of
question. It is declared the way the execution gates are — visible in YAML,
bounded, revocable — and lives in `config/mandates.yaml`.

⚠️ **A mandate is NOT a third execution gate.** § "The two execution gates"
says in terms that there is no third gate, and that is untouched:
`accounts.yaml::mode` and `strategies.yaml::execution` remain the only two
things deciding whether a strategy trades, and neither is default-off. A
mandate sits on a **different axis** — it does not decide what RUNS, it decides
what may be **CHANGED without asking**.

Four properties stop one rotting into a forgotten blanket yes: **bounded**,
**evidence-conditional** (it fires on a stated rule, never on judgement),
**expiring**, and **attributed** (every action records which mandate authorized
it).

### 5.3 THE LADDER IS FULLY AUTOMATED — granted 2026-09-21

Operator, 2026-09-21, verbatim: *"All the ladder decisions can be automated —
that is a standing mandate. Strategies can be promoted to live money without
explicit operator approval if the evidence supports the decision. I should just
get a ping in realtime of the update and an evidence review in the next daily
briefing."*

**This is the strongest grant in the plan and it is recorded here as made.**
Every transition on the ladder — both gates, both directions — fires on
evidence without a human in the path.

| mandate | grants | direction |
|---|---|---|
| `MD-PROMOTE-S0-S1` | add a leg to the soak book (`bybit_1`, `alpaca_paper`) on a passing Stage-0 record — **since 2026-10-16 (operator, "Require holdout") the record must also carry a passing `holdout_confirmation`: the selected configuration tested once on a held-back latest span; `config/mandates.yaml` is the source** | `add_risk` (paper) |
| `MD-PROMOTE-S1-S2` | **add a leg to a REAL-MONEY roster** on a passing Stage-0 record plus Stage-1 cost fidelity — **plus the same holdout confirmation since 2026-10-16** | `add_risk` (real) |
| `MD-DEMOTE-S2-S1` | demote a Stage-2 leg when the mirror goes net-negative net-of-cost over the declared window — **since 2026-09-29 (operator, "Last 20 + strict test (Recommended)") the T3 ∧ net<0 rule: both of the last two 20-trade windows below the leg's Stage-0 p10 and below 0; `config/mandates.yaml` is the source** | `derisk_only` |
| `MD-DEMOTE-S1-OFF` | drop a Stage-1 leg whose realized cost diverges from its harness assumption | `derisk_only` |
| `MD-KILL-QUESTION` | close a research question that failed its own pre-registered rule | `derisk_only` |

**Reporting, as the grant specifies it** — a promotion to real money is not
silent:

1. **A realtime ping** when it fires, naming the leg, the direction, the
   mandate, and the number that met the rule.
2. **An evidence review in the next brief**, in section 1 — the record it fired
   on, shown so the operator can check the machine's reasoning after the fact
   rather than before it.

⚠️ **WHAT NOW CARRIES ALL THE WEIGHT IS THE PHRASE "IF THE EVIDENCE SUPPORTS
THE DECISION".** With no human in the path, the bar's *content* is the entire
safety property. It must be: a **committed evidence record**, produced by a
named harness, at a stated n, **net of the full cost stack**, clearing a rule
registered BEFORE the run. A claim in a PR body is not a record. **B1 is what
makes this checkable** — until the guard that requires an evidence record
exists, "the evidence supports it" cannot be enforced, only asserted.

⚠️ **AND THE PROMOTION MANDATE MUST NOT ARM UNTIL D1 LANDS. THIS IS NOT
CAUTION, IT IS ARITHMETIC.** The harnesses default slippage and funding to
`0.0`, so **every "passed the backtest" verdict in the corpus today is fee-only
and optimistic by an unknown amount** — measured once at **+0.57R** on the one
leg anyone checked. Arming auto-promotion against that corpus would
automatically route real money on numbers we already know are wrong in the
favourable direction. The grant stands; its arming is blocked on the instrument
being trustworthy. The `derisk_only` mandates carry no such block — they act on
live measurement, not on the backtest corpus, and their worst case removes
exposure.

### The bar and the cap — DECIDED 2026-09-21

**THE BAR.** A leg is auto-promoted to a real-money roster only on a **committed
evidence record** — named harness, stated population, rule registered before the
run — showing **all three**:

1. **Expectancy > 0 net of the FULL cost stack** at **n ≥ 30 closed**.
2. **Positive in a majority of walk-forward folds.**
3. **Stage-1 realized cost within a stated tolerance of the modelled cost.**

⚠️ **Clause 3 is a PROMOTION clause, not a soak exit** (§ 2 "The soak is
MECHANICAL"): a soak passes on 1–2 clean trades and never waits for a cost
sample. How clause 3 is measured — per leg (R3's fill floor, as granted) or
against the venue's measured cost for the symbol — is the proposed amendment
`MD-PROMOTE-S1-S2-SOAK-AMEND` in `config/mandates.yaml`, the operator's to grant.

**THE CAP.** Total declared risk across **auto-promoted** legs may not exceed
<!-- population-ok: a configured ceiling or threshold the operator chose, not a measurement -->
**25% of the account's configured risk budget**. That is the only ceiling:
**there is no rate limit** (operator decision — a leg-per-week cap was offered
and declined).

⚠️ **State the consequence plainly, because it was chosen knowingly:** if R1
promotes a batch, **several legs can arrive on the same day**, bounded only by
the 25% share. That is the intended behaviour — the bar is the gate, and a rate
limit would throttle a correct decision for no reason other than nerves. What
<!-- population-ok: a configured ceiling the operator chose, not a measurement -->
it means operationally is that **the 25% share is load-bearing on its own**,
with nothing behind it.
<!-- population-ok: a configured ceiling chosen by the operator, not a measurement -->

⚠️ **The cap counts AUTO-PROMOTED legs only.** A leg the operator put on a
roster by hand does not consume the mandate's budget — otherwise a manual
decision would silently shrink the automation's headroom, and the two would
become impossible to reason about separately.

### 5.4 What the brief contains

Five sections, fixed order. Section 1 is a **report**, not a request.

| # | Section | Contents |
|---|---|---|
| 0 | **What came due** | From the follow-through pipeline (§ 3b). Each must be routed. |
| 1 | **Taken under mandate** | What fired on its own, which mandate authorized it, and the evidence record it fired on. **No approval sought.** |
| 2 | **Decisions for you** | Only what no mandate covers. **No cap.** |
| 3 | **What moved** | Lanes completed, what they concluded, what was killed. |
| 4 | **What is running** | Live lanes, spend so far, expected completion, anything blocked and on what. |
| 5 | **Spend** | Yesterday, month-to-date, against budget, cost per unit delivered, and the unrouted-item count. |

**A decision that reaches the operator twice in the same shape is an agenda
item**: *should this become a mandate, and at what bounds?* That is how
section 2 shrinks and section 1 grows without anyone rationing anything.

**The metric that matters is the share of decisions taken under mandate, and it
should rise.** Flat month over month means the loop is not learning.

**Monthly, one question:** how many legs advanced a stage, how many were
killed, and what did we learn? If that is zero two months running, the answer
is not more process.

<details>
<summary>The two superseded versions, kept as the record of what was proposed</summary>

> **v1, rejected same day.** Four sections, hard cap of 3 decisions. *"If it
> does not fit in 30 minutes, the manager has failed to prepare… a fourth
> decision means the queue is producing faster than the operator can
> adjudicate."*
>
> **v2, rejected same day.** *"Thirty minutes is a FLOOR, not a ceiling. A
> short sync is the failure signal."*

v1 rationed the operator's attention, which throttles throughput. v2 fixed the
direction and kept the clock. The operator rejected the clock itself: *"I don't
want us tracking an arbitrary time limit to measure performance."*

</details>

---

## 6. Cost and model discipline

There is no cost ledger today. 263 session rows across ~90 keys carry **zero**
cost or token fields. The load-bearing measurement, from CLAUDE.md's own record
(2026-09-17, one resumed lane, ~10 minutes): `cache_read` 78,988,432 →
95,867,825 (+16.9M), `cost_usd` 53.38 → 65.26 (**+$11.88**) — almost entirely a
resumed session re-reading its own accumulated context every turn. A fresh
session starts near 40k.

### Model by task class

| Task | Model | Why |
|---|---|---|
| Manager | `opus` | Must hold the whole picture and judge what to spawn. |
| Research lane | `sonnet` | Well-specified question, mechanical execution, result checked against a rule it did not write. A weak model cannot fake a pass. |
| Build lane | `sonnet` | `opus` if it touches an order path. |
| Sweep dispatch, log reads, extraction | `haiku` | No judgement involved. |
| Anything on a real-money order path | `opus` | Recoverability is the criterion, not difficulty. |

`create_session`'s `model` parameter **defaults to the calling session's
model** — omit it and a lane silently inherits the manager's `opus`.

### Session hygiene

- **fresh by default** — resume only when the next unit needs context the
  previous session built *in its head*, never context that is on disk. Subject
  overlap is not benefit.
- **one question** — a lane that must answer two questions is two lanes. This
  is the context-overload control.
- **ceiling** — a per-lane dollar ceiling. On breach the manager *reads what
  the lane has produced*, then kills or re-scopes. Never interrupt blind: an
  interrupt forfeits everything not yet landed.
- **record the choice** — model and fresh/resume, with the reason, on the
  lane's checklist row.

**The meter's job is not accounting, it is scoping.** A number the manager must
report daily forces it to ask what a lane is worth before spawning it.

---

## 7. The work plan

Every item names the session that runs it and carries a row in
`MANAGER-CHECKLIST.json` with the same id. Phases A and B are almost entirely
deletion and rewiring; nothing new gets built until C.

### PHASE A — make the daily loop possible (week 1)

| id | item | who |
|---|---|---|
| **A1** | **Cost meter.** Capture cost and tokens per session into one register; render in the brief. Per-lane ceiling + a daily total. | build lane |
| **A2** | **Cut `CLAUDE.md` to ~15K tokens.** Was 547 KB ≈ 136K tokens, of which the generated SESSION BRIEF was 39.4% — 215 KB of overdue monitoring rows injected before every session's first tool call. Keep: orientation, the two execution gates, the tier table, the ladder, pointers. Everything else → `docs/reference/`, read on demand. | this session |
| **A3** | **Daily brief generator.** The four fixed sections, rendered from the queue + lane state + cost meter. Pushed before the sync, served on the existing Workflow page. | build lane |
| **A4** | **Manager contract.** One page: what it does, what it may not do, spawn rules, the model table, the budget. Replaces ~6,200 lines of process skills. | this session |
| **A5** | **Stand down the governance layer.** Disable the governance crons; archive the registers (951 open backlog rows); retire the lease, work store, session registry, merge queue, coordination board, and the `duty` / `backlog-drain` / `full-system-audit` skills. | this session + build lane |
| **A6** | **Pull the two negative-OOS Alpaca legs.** `tlt_pullback_1h` (−4.41R, n=94) and `tlt_pullback_1d` (−3.92R, n=8, 0 of 4 folds positive) off `alpaca_live`. One-line config change, reversible, does not wait on D1. **Tier-3 — needs explicit operator approval.** | operator |
| **A7** | **The follow-through pipeline** (§ 3b). `PIPELINE.jsonl` + the renderer that puts due items into the brief as section 0 + the required-disposition rule. **This is the unsolved problem the reset has so far only relocated** — until it lands, follow-through is worse than before, because the registers are archived and nothing reads them. Pairs with A3. | build lane |
| **A8** | **Rescue the 91 monitoring rows; triage the 1,065 backlog rows.** The 91 all carry a `clears_when` and are the live deployed-but-unproven state — import them. The 1,065 are NOT bulk-imported: each is promoted with a due condition or **killed with a reason**, one bounded pass. A row nobody worked for months is dead, and saying so beats carrying it. | build lane |

### PHASE B — make the ladder mechanical (week 1–2)

| id | item | who |
|---|---|---|
| **B1** | **Invert the execution-gate guard.** Demotion becomes free. A new guard blocks any leg reaching a Stage-2 roster without a fresh evidence record that clears its declared bar. **This is the load-bearing change.** | operator + build lane |
| **B2** | ⚠️ **SUPERSEDED 2026-11-01 (operator: Alpaca mirror is a superset of alpaca_live, two-sided).** **Decide what the Alpaca mirror is FOR, then make its invariant say that.** ⚠️ Re-scoped 2026-09-21: the first draft said *"extend the Bybit roster-sync test"* on the false premise that no invariant existed. One does — a deliberate SUBSET assertion (`test_alpaca_portfolio_mirrors_alpaca_live_minus_proxies`) that protects real money and does not make the mirror representative. Live 5 legs vs mirror 14, so Gate 2's demotion signal cannot be read off the mirror's aggregate. The test argues against blind equality during a staged go-live and that argument must be answered, not overwritten. | operator + build lane |
| **B3** | **R4 as the demotion gate.** Flip to enforcing, pointed at demotion rather than promotion. Recommended 2026-07-30, built, shipped observe-only, never armed. | operator + build lane |
| **B4** | **Re-scope the review packet.** Grade Stage 2 on money and Stage 1 on mechanics (§ 2 "The soak is MECHANICAL"; cost fidelity is monitoring). Without this it keeps grading 52 legs against a 20-trade floor and emitting nothing, forever. | build lane |
| **B5** | **The mandate mechanism** (`config/mandates.yaml` + a resolver + a guard). A standing authorization the operator grants ONCE that lets the system act inside stated bounds without asking again. `direction: derisk_only` mandates carry no rate ceiling because their worst case is trading less than we could; `add_risk` mandates carry a hard cap on total risk added, a per-leg size bound and a count. Every action records which mandate authorized it. **Pairs with B1** — the guard that requires evidence before a Stage-2 roster is the same guard that reads what is already authorized. | operator + build lane |

### PHASE C — unblock the research loop (week 2)

| id | item | who |
|---|---|---|
| **C1** | `decision_rule` in the queue schema, plus a guard that refuses a queued unit without one. | build lane |
| **C2** | Make the 19 artifact-only workflows commit to a corpus. A result nobody can query later is not evidence. | build lane |
| **C3** | Let `replay-pregate` land: add `runtime_logs/**` to `TIER1_SURFACE`; cut the head count to fit trainer memory or raise the memory. | build lane |
| **C4** | Wire the 9 orphan harnesses; replace the smoke fixture with a real corpus. | build lane |
| **C5** | **Write the first ten pre-registered questions.** The only item that builds nothing — and the only one that produces knowledge. | operator + manager |

### PHASE E — the research programme and its infra (runs alongside B/C)

Full statements: [`RESEARCH-PLAN-2026-09-21.md`](RESEARCH-PLAN-2026-09-21.md) ·
[`ENGINEERING-PLAN-2026-09-21.md`](ENGINEERING-PLAN-2026-09-21.md).

| id | item | who |
|---|---|---|
| **E3** | **Make the cost model reach every harness.** The highest-value engineering item in the repo: R1 depends on it, and R1 gates the arming of `MD-PROMOTE-S1-S2`. | build lane |
| **E4** | A real corpus; `--data` mandatory; a row-count floor. The 3.5-day fixture stays as a smoke path but stops being reachable by default. | build lane |
| **E5** | Every research workflow lands a durable, queryable result. **This is what makes the promotion mandate possible at all** — without it there is no evidence record to read. | build lane |
| **E6** | Unblock `replay-pregate`: the `TIER1_SURFACE` entry *and* the trainer memory. Fixing only the first grades a third of the fleet and looks green. | build lane |
| **E7** | Wire the 9 orphan harnesses. | build lane |
| **E8** | The testing queue. **Last on purpose** — a queue running against a fee-only corpus manufactures wrong answers faster. | build lane |
| **E9** | Retire the 67 orphaned guard scripts. Low priority; the reference sweep is the job. | build lane |
| **R1** | **Re-run the corpus with costs on.** Nothing real depends on anything else until this is done. | research lane |
| **R2** | Cut the fleet to what passes — an observation that `MD-DEMOTE-S1-OFF` fired correctly, not a separate decision. | manager |
| **R3** | Cost fidelity as a standing MONITOR of every Stage-1/2 book (feeds the demotion mandates). It is not a soak exit — § 2 "The soak is MECHANICAL". | build lane |
| **R4** | The first ten pre-registered questions. | operator + manager |
| **R5** | **Read the soak book on a cadence.** Operator-named, never built. | build lane |
| **R6** | Decide whether to trade at all right now. An empty live roster is an acceptable outcome. | operator |

### PHASE D — repair the evidence base (deferred, operator's call on timing)

| id | item | who |
|---|---|---|
| **D1** | **Flip the cost defaults on, and re-run.** `src/runtime/execution_costs.py` models fee + slippage + funding correctly; the harnesses set slippage and funding to `0.0` by default, deliberately, for backward compatibility. So every "passed the backtest" verdict in the corpus is fee-only and optimistic by an unknown amount — measured once at +0.57R on the one leg anyone checked. 6 of 13 harnesses have no cost terms at all, including the `vwap` harness. | research lane |
| **D2** | **Cut Stage 2 to what actually passes.** Depends on D1 — until the re-run we do not know which legs clear Stage 0. Today 3 of 44 meet the `live_money_ready` bar and none is on `bybit_2`. | operator + build lane |
| **D3** | **Cost-fidelity job.** Weekly: compare each Stage-1 leg's realized cost against its harness assumption — ongoing monitoring, not a soak exit (§ 2). Build only once D1 has given it something to compare to. | build lane |

> **What deferring Phase D costs, stated rather than buried:** until D2, real
> money keeps running legs that fail their current evidence bar. **A6 pulls the
> two worst without waiting for the re-run.**

---

## 7b. The work schedule — what happens when, on the Pages UI

> Operator-requested 2026-09-21: *"A work schedule, visible on the gitpages UI
> site — when different sessions need to happen, when decisions are due,
> monitoring items, etc."*
> Built as **A9**. Two halves in two repos.

**It renders what already exists. It is not a new register**, and that
constraint is the whole design — a schedule maintained by hand is the ninth
register wearing a calendar.

| row kind | where it comes from |
|---|---|
| **Cadenced sessions** | the daily sync; `/health-review`, `/performance-review`, `/ml-review` on their own cadences — **weekly reviews run first after the weekly reset, planning follows** (below) |
| **Decisions due** | pipeline rows whose `next_action` is `ask_operator` (§ 3b) |
| **Monitoring due** | pipeline `due_when.check_every_days` coming up |
| **Automated jobs** | cron cadences **read from the workflow files**, never retyped |
| **Lanes running** | the checklist's `in_flight` rows with their spend |

⚠️ **Weekly order: reviews right after the reset, planning Thursday morning** (operator, 2026-10-19, binding). Verbatim in substance: *"right after the reset, we kick off all of the weekly reviews — performance, ML, the audit, a regular system review — make sure especially the research and training pipelines are healthy, and then we go on to the planning session on Thursday morning based on those insights and knowing how much capacity we actually have left for the week."* The reset is Wed ~18:00Z; planning (Thursday morning) is built on the review outputs plus a post-review capacity reading (`spend_meter.py --capacity`). Contract and the trigger re-timing: [`.claude/skills/manager/SKILL.md`](../../.claude/skills/manager/SKILL.md) § "Weekly planning … and the weekly cycle".

⚠️ **The cron column is derived, not declared.** A schedule that states a
cadence a second time is free to drift from the workflow that actually carries
it, and this repo has already measured that exact failure: `work-digest`
declared `20 * * * *` and fired five times in a day, at :19, :10, :33 and :47.
**So the page shows the declared cadence beside the LAST OBSERVED FIRING**, and
where those disagree it says so rather than picking one.

⚠️ **If the schedule needs a fact nobody records, that is a finding about the
pipeline — not a reason to start typing it into a new file.**

**The two halves are in different repos and the second is the one that makes it
visible:** a route here (`GET /api/bot/work/schedule`, reading the VM's working
tree like the checklist route) and the render in
`benbaichmankass/ict-trader-dashboard`. The page is exactly as fresh as the last
push **to `main`** plus `ict-git-sync`'s ~5-minute pull.

---

## 8. Decisions — four taken 2026-09-21, the rest open

### Taken

| # | Question | **Decision** |
|---|---|---|
| **5** | What must an evidence record show to auto-promote to real money? | **Expectancy > 0 net of full costs at n ≥ 30, AND a majority of walk-forward folds positive, AND Stage-1 realized cost within tolerance of modelled cost.** All three. |
| **6** | What caps real-money exposure added without a human? | **25% of the account's configured risk budget across auto-promoted legs. No rate limit** — a leg-per-week cap was offered and declined, so a batch can land in one day. |
| **3** | The spend budget | **10% of the weekly plan allowance per day** — see below; this is a *fraction of an allowance*, not a dollar line, and it changes what A1 measures. |
| **3d** | Default disposition for the 1,065 archived backlog rows | **Kill by default, promote by exception.** No observation in 60 days and no named owner → killed with a stated reason. The 91 `OPEN-ITEMS` monitoring rows come across whole. |

#### The budget decision, and what it changes

Operator, 2026-09-21: *"We need to pace ourselves based on the weekly budget for
the $200 Max plan — I want the budget to be 10% of the weekly budget a day, so
that we leave ourselves a wide margin for error or unexpected needs."*

**10% per day × 7 days = 70% of the weekly allowance, leaving 30% margin.**
That is the rule, and it is deliberately a *share*, not a number of dollars.

⚠️ **Amended 2026-10-18 (operator):** *"We want to get as much work as possible out of our budget
without blowing through it before a reset."* The pace is now the **sustainable rate**, `(100 −
weekly%) / days to reset`, turned into 1–5 lanes by judgment with no hard cap. It is step 2 of the
manager skill's § "The operating loop" (`spend_meter.py --capacity`). The 10%-a-day share above is the
history, not the rule. It is still a share of the allowance, never dollars.

⚠️ **THIS CHANGES WHAT A1 MEASURES, and the change is not cosmetic.** A
subscription plan's constraint is a **weekly usage allowance**, not a dollar
spend. The `cost_usd` figures quoted throughout this plan — the $125 across two
resumed lanes, the $11.88 in ten minutes — are **API-equivalent pricing read off
session metadata**. They are the right signal for *comparing* lanes and the
wrong denominator for *pacing* against a plan. A1 must report **usage against
the weekly allowance** as the budget line, with the dollar figure kept beside it
as the per-lane comparison.

⚠️ **The denominator is not established and I did not invent one.** The exact
weekly allowance of the $200 Max plan is not readable from this repo, and
guessing it would put a fabricated number under a real rule. **A1's first job is
to establish it** — from whatever surface reports plan usage, or from the
operator — and to say `unknown` rather than substitute a figure until it has.

### Open

| # | Question | Recommendation |
|---|---|---|
| 1 | Does the soak book stay at 26 legs, or get curated? | **Keep it wide.** It is an instrument, not a decision surface, and R5's cadence read will say which legs are worth keeping — a measurement rather than a guess. |
| 2 | Cut real money now, or go flat during the transition? | **Cut rather than stop**, and R1 will do most of the cutting automatically. A6 already pulls the two worst. |
| 4 | How aggressive is the Phase-A deletion? | **Aggressive.** Partial removal leaves the treadmill running — which it has been, visibly: four cron commits landed on `main` during this PR, each recreating a register it archives. |

---

*Every figure on this page carries its population. Where a number could not be
established from the repo, it is absent rather than estimated. Live figures read
from `/api/bot/performance` and the committed registers on 2026-09-21.*
