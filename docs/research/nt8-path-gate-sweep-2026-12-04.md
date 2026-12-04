# NinjaTrader path gate sweep: every gate between a futures decision and a fill on nt8_live (2026-12-04)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-12-04` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

> Lane `BACKLOG-DRAIN-W49`, sub-agent sweep. Operator order (via the manager, verbatim): "when I say the Ninja Trader wiring, I mean everything... Getting Ninja Trader trading live without any of the blockers that were never asked for that need to get purged, all of that happens now." Tier-1 evidence read; it changes no code, config, roster or mode. **Gates this adds or changes: none.**

## Population and method

Read in full or in the relevant ranges: `scripts/ops/desk_intake.py`, `desk_macro_decisions.py`, `desk_macro_packet.py`, `desk_macro_write.py` (gate lines), `src/units/strategies/claude_desk.py`, `src/runtime/strategy_signal_builders.py` (`_claude_desk_build`), `src/units/accounts/execute.py` (the four `ninjatrader` branches), `src/units/accounts/nt8/{client,bridge_store}.py`, `src/units/accounts/integrator.py`, `clients.py` (caps), `src/config/{venue_capability,symbol_sets}.py`, `config/instruments.yaml` (6 `sec_type: FUT` blocks, counted), `config/strategies.yaml` (`claude_desk`, `claude_desk_macro`), `config/accounts.yaml` (`nt8_sim`, `nt8_live`), `config/mandates.yaml` (`entry_generation`), `src/web/api/routers/nt8_bridge.py`, `src/units/accounts/risk.py` (sizing), `src/runtime/market_hours.py`, `src/units/ui/data_loaders.py` (NT8 balance), `src/core/coordinator.py` (read only: routing 1360-1440, balance 1150-1290, exclusivity 2740-2860), `scripts/ci/check_roster_promotion_evidence.py`, `deploy/laptop/nt8/ninja/*` (allow-list). `grep NT8_|nt8|ninjatrader` over `src/` and `scripts/` (all hits classified). Live state: `GET /api/bot/config` (2026-12-04 08:12Z) and the diag `desk_intake` / `desk_intake_macro_status` logs.

**Proven** = read in code/config or measured live. **Inferred** = marked. Provenance came from comments/row notes and `git log -S`; the pickaxe was too slow on this clone for three constants (marked "no record found, not exhaustively searched").

**Not touched, by instruction:** `src/core/coordinator.py` (PR #31471 owns routing), `scripts/ops/desk_scan_packet.py` (`tradable_by`), and `desk_macro_decisions.real_money_symbols` / `desk_intake._real_money_symbols` (the lane is rewriting real-money eligibility).

## The path, as it stands

1. Brief writer: `desk_macro_write` requires `desk_macro_packet.is_tradable(...)` true for the proposal's `venue_class`. For `futures_nt8` that is true when an `exchange: ninjatrader` account rosters the symbol, read from the LIVE overlay-merged `/api/bot/config` (#31453).
2. `desk_intake` (VM): holds each brief trade for the real-money book, auto-releases under mandate `MD-MACRO-BRIEF-ENTRY` (granted 2026-12-03) when symbol is on the `claude_desk_macro` list, EV > 0, one position per symbol.
3. `claude_desk_macro` builder (`_claude_desk_build`): market-hours check, limit-hold, package.
4. Coordinator: roster, `symbol_exchange_routing` (relaxed for NT8 in #31453), exclusivity, sizing (`MIN_ONE_UNIT`), balance read, daily DD switch.
5. `execute_pkg` -> `_submit_order` `ninjatrader` branch -> `NT8BridgeClient.place` -> `BridgeStore.enqueue_bracket` (entry + STOPMARKET + LIMIT, one OCO).
6. Laptop pulls, allow-list check, OIF to NT8; RESULT lines come back.

## Key measured fact: the repo is not the live roster

`/api/bot/config` on 2026-12-04 08:12Z (VM overlay merged): `nt8_live` has `yaml_mode: live`, `account_class: real_money`, roster `[claude_desk_macro]`, `daily_dd_switch` armed at 6% ($11.44 on day-start equity $190.61, read_state ok); `nt8_sim` the same on paper. `claude_desk_macro.symbols` has 189 entries including MES MNQ MYM M2K MGC MHG. The repo `config/accounts.yaml` (lines 1256-1284) still says `mode: dry_run`, `strategies: []`, and the repo `config/strategies.yaml:3705` list has 11 symbols and no futures. So the account is live on the VM today through the overlay; every repo-side reader (the cloud routine's `desk_macro_decisions`, CI guards, `mandate_resolver`) sees a different roster than the trader.

## Inventory

Legend: KEEP = the operator's own rule; PURGE = unrequested; BUILD = a missing capability, not a gate.

| # | Item (file:line) | What it blocks | Who asked | Verdict |
|---|---|---|---|---|
| 1 | `desk_macro_decisions.py:127,181,209,341` `real_money_symbols` -> `paper_only` | Futures trades in the cloud routine's plan/email read repo symbols (no futures), so are labelled `paper_only`, get no question, and `answer --decision approve` raises | No record of a request for futures; operator called the paper-only label an unrequested gate | PURGE (lane owns, not touched) |
| 2 | `desk_intake.py:974` `_real_money_symbols`, `:1020`, `:723` (`sym not in symbols`) | VM-side hold/release drops or refuses an off-list symbol | Introduced with MACRO-REAL-MONEY-ROUTE (#30307); operator quote there is about per-trade approval, not a symbol list | PURGE (lane owns, not touched). Note: on the VM the overlay list already contains the six futures, so this is not what stops a futures trade today |
| 3 | `config/strategies.yaml:3705` `claude_desk_macro.symbols` (repo: 11, no futures; comment at ~3700 "no CME micros (no real-money futures account; NT8 joins via its bridge)" now false) | Repo-side readers see no futures; a new session reading main will think futures cannot trade | Narrowed by lane MACRO-REAL-MONEY-ROUTE-CI-FIX to pass CI tests (fossil, affordability, contested symbols), not at operator request | Tier 3: recommend adding MES MNQ MYM M2K MGC MHG to main (or deleting `symbols:` per the ML-universe rule) so repo == VM; manager |
| 4 | `config/accounts.yaml:1271-1282` `nt8_live` `mode: dry_run`, `strategies: []` vs VM overlay `live` + roster | Nothing on the VM (overlay wins); repo drift only | `mode` is the operator's account-level gate: KEEP. Roster drift: no record | KEEP mode (never touch). Roster: Tier 3, fold into main with #5 |
| 5 | `check_roster_promotion_evidence.py:257` `OPERATOR_PER_TRADE_APPROVAL`, comment "these four slots only"; `check_tp_doctrine.py:384-387` baseline lists the same four | The day the nt8 roster moves into main, CI fails (`nt8_live`/`nt8_sim` x `claude_desk_macro` not admitted). The overlay bypasses it today | Four-slot scope set by the manager 2026-11-29 under the operator's popup | Recommend admit both nt8 slots citing this operator order; Tier 1 CI file but a policy line, so left to the manager |
| 6 | `desk_intake.py:145` `entry_gate` + `mandates.yaml:1342-1352` `demo_accounts` / DESK-13 `blocked_until` | Desk SCAN decisions (`propose_entry`) only ever reach the paper `claude_desk` leg on bybit_1 / alpaca_paper / ib_paper. They have NO real-money route at all; only macro briefs get the `real_money` book. nt8_live cannot receive a scan decision | DESK-13 "Beat random entries only" is the operator's verbatim rule for the paper leg: KEEP for `claude_desk`. The missing real-money path for scan rows: no record of a request to exclude it | BUILD (lane): reuse `run_real_money_holds` for scan `propose_entry` rows. Tier 2/3. Measured: the 12-04 05:13-08:05Z scan rows on MES/MHG/MGC were `no_trade` and `not_dispatchable label_source_shadow` |
| 7 | `desk_scan_packet.py:458` `tradable_by` / `label_source: shadow` | Scan decisions labelled shadow are never dispatched (`desk_intake.py:200`) | Operator called it unrequested | Lane owns (not touched) |
| 8 | `desk_macro_decisions.py:78,200` `PAPER_CLASSES` lacks `futures_nt8` | The plan/email says paper route `not_routable: read-only (no executor yet)`. False: `desk_intake.macro_classify` has no `venue_class` check, and `venue_class: future` MES already routes on ib_paper | No record | PURGE (one-word label fix). Left to the lane: same file as its rewrite, `plan()` is where it lands |
| 9 | `desk_macro_packet.py:71` `VENUE_EXCHANGES["future"]` is IB only; `:82` `NT8_FUTURES` static 6; `:541` `nt8_answer` text "read-only", `NT8_LISTING_BASIS` "claim; proof P2 pending" | Nothing now: the `future` class passes on the IB venue answer (`candles.py:278` returns tradable True for any profiled future) and `futures_nt8` passes on the live roster. Text is stale | Operator 2026-11-29 asked that the desk see the Ninja futures | KEEP; text fix only, low value |
| 10 | `config/instruments.yaml` has exactly 6 `sec_type: FUT` blocks (MES MNQ MYM M2K MGC MHG); `nt8/client.py:45` `nt8_contract_name` raises for any symbol without one; `venue_capability.py:114` | De-facto per-symbol enable list: no other future (energy, rates, FX, crypto micros) can reach NT8 or be named in a brief | Operator 2026-11-26 verbatim "they should be able to accept any symbols on the broker"; no record anyone asked for six | PURGE candidate, not done: needs each contract's month cycle and roll rule verified against NT8's instrument list (proof P2 is still pending), and new profiles feed IB routing too. Manager picks the list |
| 11 | `strategy_signal_builders.py:6846-6852` market-hours wait; `market_hours.py` `cme_futures` (Sun 18:00-Fri 17:00 ET, 17-18 ET break); `desk_scan_packet.py:467`; `desk_event_trigger.py:845` | A MARKET proposal waits (not consumed) while CME is closed; wake deferred | DESK-PAPER-ACCOUNTS design; venue fact, not a policy | KEEP. No CME holiday calendar (fails open on holidays). The unknown-class default is open |
| 12 | `data_loaders.py:773,807` `NT8_EQUITY_MAX_AGE_S = 600` -> balance None -> `coordinator.py:1265-1283` raises `balance_none_refusal` | **Every NT8 trade is refused when the laptop's equity report is stale or absent**, even though sizing is 1 lot with no cap and futures skip the margin clamp (`risk.py:1480-1485`), so the balance cannot change the size | NT8-VM-BALANCE-READER (no operator quote found for the 600 s bound). Operator 2026-11-30 16:30Z: "make sure that the trader will run even if it's not signed in ... do the trades without it" | **Highest-value PURGE.** Not done: sizing basis is Tier 3 and the refusal site is in `coordinator.py` (#31471). Fresh today (read_state ok); bites when the laptop or NT8 sign-in drops. Recommendation: for `ninjatrader`, a could_not_look balance sizes via `MIN_ONE_UNIT` with the venue arbitrating, plus one ping, never a refusal |
| 13 | **Journaling not wired.** Zero `ninjatrader`/`nt8` hits in `order_monitor.py`; `BridgeStore` is read only by data_loaders, clients, the router and the client. Row `NT8-JOURNAL-RECONCILE` is `queued`, tier 2, due 2026-12-03 (overdue) | Entry fill price, SL/TP fills and rejects never reach the journal; the trade row stays open; `desk_symbol_held` then blocks that symbol until the max-hold close; `needs_attention` has no poster | The operator's goal ("FILLED, PROTECTED, JOURNALED") | BUILD, Tier 2, not small. Rank first for "journaled". Safe meanwhile: `bridge_store.py:658` skips the flatten market order when an exit leg already filled (no reversal) |
| 14 | `bridge_store.py:75` `DEFAULT_ENTRY_TTL_S = 120` | A MARKET entry the laptop does not pull within 120 s expires | Design (comment at `:66`: "a deploy can never fire an old SELL") | KEEP |
| 15 | `deploy/laptop/nt8/ninja/nt8-accounts.json`: allow-list `Sim101`, `1753042`, `{}` limits | Any other account | Operator 2026-11-30: "All actions are allowed under my standing mandate, no unrequited gates!" -> allow-list only | KEEP. Already purged of instrument/qty/type limits |
| 16 | `nt8_bridge.py:46-58` `X-NT8-Bridge-Token` | Unauthenticated callers | Security boundary | KEEP |
| 17 | `risk.py:144` `MIN_ONE_UNIT` (no per-trade cap, 1 lot, affordability only) | Nothing: it is the operator's rule | Operator 2026-12-02 verbatim (in the comment, `nt8_live` popup "No cap: any affordable 1 lot") | KEEP |
| 18 | `accounts.yaml:1266,1281` `daily_dd_switch.armed: true` on nt8_* (VM: 6%) | New entries after a 6% day loss. 6% of $190.61 is $11.44, less than one MES stop, so one loss ends the day | Operator's one sanctioned exception, armed per account in YAML; who armed nt8 is the go-live PR (#30293), operator quote not found | KEEP (risk cap, never edit). Flag to the operator: one stop disables the day |
| 19 | `claude_desk.py:460` exclusivity, `desk_intake.py:659,741` one position per symbol | A second entry on a held symbol | Operator popup 2026-11-30 "Same trade, manage it" | KEEP |
| 20 | EV > 0 release rule (`desk_macro_decisions.py:167`, `desk_intake` `ev_release_check`) | Releases with `expected_r_net <= 0` | Operator 2026-12-03 | KEEP |
| 21 | Both brackets / TP doctrine (`bridge_store.py:249`, `claude_desk.py` `proposal_problem`, TP venue cap) | Entries with no real SL/TP | Operator TP doctrine | KEEP |
| 22 | `desk_intake.py:498` `MACRO_STALE_S = 6h` | A trade first seen > 6 h after its brief was judged | Introduced in #29307 paper routing; no operator quote found (not exhaustively searched) | KEEP, low impact; ambiguous |
| 23 | `coordinator.py:214,1390-1410` NT8 routing relaxation | Was B1; already relaxed in #31453 | Operator 2026-12-04 04:45Z | Done. Remaining `symbol_exchange_routing` for other venues is #31471's |
| 24 | `execute.py:612,1454,3627,4405`, `integrator.py:196`, `clients.py:773` | None. No NT8-specific refusal exists in execute | n/a | Clean |
| 25 | Env vars: `NT8_BRIDGE_TOKEN`, `NT8_BRIDGE_DB` (path) only | None are allowlists or default-off flags. No `NT8_*` enable flag exists | n/a | Clean |

## What this sweep did NOT find

No default-off `*_ENABLED` flag, no hard-coded account number in `src/` (the number lives in `accounts.yaml` and the laptop allow-list), no per-symbol enable map other than item 10, and no NT8-only market-hours filter.

## Not verified

* The futures price feed for `limit_touch` and the builder tick (MNQ/MYM/M2K) goes through the IB gateway; I did not measure that data flowing for those three symbols.
* `/api/diag/nt8_queue` is not deployed (404 on 2026-12-04 08:1xZ), so the bridge queue was not read.
* Whether the NT8 contract names for MNQ/MYM/M2K match NT8's instrument list (proof P2 pending).

## Purges implemented

None in code. Every remaining purge candidate is either owned by the lane (1, 2, 7, 8), owned by PR #31471 (12 at its refusal site), Tier 3 (3, 4, 10, 12), or a build (6, 13). Item 5 is a policy line for the manager.

## Recommended order

1. Item 13 (journal reconcile) and item 12 (balance-unreadable must not refuse a 1-lot NT8 entry): both are real blockers to a protected, journaled fill.
2. Item 6 (a real-money release for scan decisions), items 1, 2, 8 (lane).
3. Items 3, 4, 5 together: repo == VM roster, so main stops contradicting the trader.
4. Item 10: widen the NT8 symbol set once P2 confirms names.
