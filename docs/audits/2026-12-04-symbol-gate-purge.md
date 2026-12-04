# Symbol-gate purge: every account/executor symbol list that can stop a rostered leg (2026-12-04)

> **Doc status:** `live` · category `evidence` · last verified `2026-12-04` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

**Gates this adds or changes:** no-account-symbol-gate, blocking (CI only; it refuses a PR, never an order). Operator 2026-12-04 ~06:25Z, verbatim: *"Blocking (Recommended)"*.
The trade path loses one gate: the coordinator's `symbol_exchange_routing` drop now keys on venue capability instead of the
instrument profile's home exchange.

Row `SYMBOL-GATE-PURGE` (tier 3). Lane session `session_01AFoLuKpTPxEQmspdX3aoST`, dispatched by Manager Session 2026-12-04a.
The operator, 2026-12-04 ~05:40Z, verbatim: *"I really can't believe we still have allowed symbols lists at the account
level, that was supposed to be fixed weeks ago - accounts only configure strategies, not symbols - we need to do an audit
to make sure this gate is purged completely"*. The rule is [`docs/CLAUDE-RULES-CANONICAL.md`](../CLAUDE-RULES-CANONICAL.md)
§ "An account configures strategies, never symbols" (2026-11-04, binding).

## Population and method (the denominator)

| surface | population | how |
|---|---|---|
| repo config | all **59** `config/**/*.yaml` files, every mapping key | key-name pattern (`scripts/ci/check_no_account_symbol_gate.py::PATTERN`), plus a structural walk for any account-keyed subtree carrying a symbol list (16 accounts in `accounts.yaml`, 4 prop accounts, 1 phone account) |
| repo runtime code | all **998** `.py` files under `src/`, `scripts/prop/`, `scripts/ops/` | AST scan of identifiers, attributes, args, def names, short non-docstring strings (env-var reads are strings); plus grep for refusals (`symbol … not in`, `symbol_not_*`, `*_SYMBOLS`) and every `symbols` read on the order path |
| live VM overlay | all **7** files in `/home/ubuntu/ict-runtime-config/overlay/config/` | ops jobs `OPS-20261204T054619Z-exec-b46332`, `…054827Z-exec-e433c8`, `…054921Z-exec-3fa787` (read-only) |
| live env | `.env`; the `ict-trader-live` + `ict-web-api` process environments; both `ict-prop-executor@*` units | ops jobs above + `OPS-20261204T055601Z-exec-350b70` |
| live bites | trader + prop executor journals, last 3 days; `runtime_logs/*.jsonl` | same jobs |

**Positive control.** The method finds the known gate: `enabled_venue_symbols` on 3 prop accounts in the repo and in the VM
overlay, and `symbol_not_enabled` skips in the velotrade_1 journal. Run against a planted tree, the guard's self-test also
finds every pattern spelling and ignores the pull list, contract specs and prose.

## Inventory

Classes: **(a)** a gate to purge · **(b)** a venue-capability fact (the venue or our connector cannot place it) · **(c)** a
data-pull list that never filters orders · **(—)** not account-level / not a gate.

| # | where | what it blocks | live? | bite | class | disposition |
|---|---|---|---|---|---|---|
| 1 | `config/prop_platforms.yaml` `accounts.{breakout_1,tradeify_1,velotrade_1}.executor.enabled_venue_symbols`; VM overlay `prop_platforms.yaml` L4; enforced `src/prop/prop_executor.py` (~L1355–1373, ~L1733), `src/prop/prop_trail.py` ~L521, `scripts/prop/prop_executor_tick.py` | a prop ticket whose venue symbol is not listed is skipped, `symbol_not_enabled` | **yes**. Live values: breakout_1 `[SOLUSD, ETHUSD]`, tradeify_1 `[ETHUSD, SOLUSD, XRPUSD]`, velotrade_1 `[ETHUSD, SOLUSD, XRPUSD, BTCUSD]` | velotrade_1 2026-12-03 08:08:33Z `skipped … reason symbol_not_enabled venue XRPUSD`; 12:08:13Z `unattempted_expiry … XRPUSD not in …`; PROP-PARITY-DIAG 05:35Z BTC/XRP | **a** | **PROP-PARITY-FIX** (code + overlay key); guard `PENDING` ratchet |
| 2 | `PROP_EXECUTOR_SYMBOLS[_<ACCT>]` env override, `src/prop/prop_executor.py:143–160` | same as #1, from env | **not set** (`.env`, both prop units, trader env) | — | **a** (dormant) | **PROP-PARITY-FIX**; ratchet |
| 3 | `src/config/symbol_sets.py::prop_population` → coordinator `_leg_account_scope` on prop accounts | a leg on a prop account is narrowed to `comms/prop_survival/<leg>.json::symbols` | **yes** | trader journal, 3 days: `leg_account_scope: ml_entry trades ['ETHUSDT', 'SOLUSDT'] on breakout_2 / tradeify_1 / velotrade_1` | **a** | **PROP-PARITY-FIX** |
| 4 | `config/prop_platforms.yaml` `phone_accounts.breakout_2.instruments` (`ETHUSDT`, `SOLUSDT`); `src/prop/phone_executor.py:639–642`, `src/prop/exec_test_trades.py:211–213` | the phone path refuses a symbol with no entry (`not in phone_accounts.<acct>.instruments`) | breakout_2 is `dry_run` | none observed | **b**, but keyed per ACCOUNT (venue name + qty/price steps, marked UNMEASURED) | sent to PROP-PARITY-FIX: key the spec by venue, not account |
| 5 | `src/core/coordinator.py::_dispatch_exclusion_reason` `symbol_exchange_routing` | a package whose instrument profile homes on another exchange was dropped on an IB-involved account even when that venue can trade it | **yes** | 3 days: 346 `MGC routes to interactive_brokers, account is ninjatrader` (leg `mgc_pullback_1d`, not rostered there). Latent for `claude_desk_macro` on `nt8_sim`/`nt8_live` (VM overlay rosters it; its repo `symbols:` holds no NT8-tradable future today) | **a** | **PURGED in this PR**: dropped only when `venue_capability.venue_can_trade` is false; same named reason |
| 6 | `src/config/venue_capability.py` `VENUE_ASSET_CLASSES` + the non-prop half of `_leg_account_scope` | crypto off IB/alpaca/NT8, futures off alpaca/bybit, equities off bybit/NT8 | yes | `leg_account_scope … on bybit_portfolio, not SLV` | **b** | keep |
| 7 | `config/instruments.yaml` `ib:` blocks (+ VM overlay `instruments.yaml`) via `ib_instruments.ib_instrument_spec` | IB/NT8 place only symbols with an IB contract spec | yes | 2× `XLU routes to alpaca, account is interactive_brokers` (claude_desk on ib_paper; XLU has no `ib:` block) | **b** (no contract spec) | keep. Generic STK specs (SMART/USD) would widen IB; that is a venue-wiring task, not a gate |
| 8 | `src/units/accounts/nt8/client.py:45` | NT8 refuses a non-FUT symbol | yes | — | **b** | keep |
| 9 | `config/accounts.yaml::<acct>.symbols` (14 accounts); VM overlay `accounts.yaml` (3 `symbols:` keys) | nothing. The tick fetches UNION(roster, pull list) (`src/main.py::_resolve_tick_symbols`, mode `UNION` since #12736); readers routed through `symbol_sets.resolve_symbols` | yes | — | **c** | keep; `symbol-resolver-guard` + `roster-symbol-reachability` own it |
| 10 | `src/runtime/intents.py::supported_symbols()` | an intent whose symbol is in no pull list and no rostered leg's `symbols:` raises | yes | none | **—** (global, widened by the roster; not account-level) | Latent: an ML's passed population is not unioned. 0 symbols today (`ml_entry`: all 5 passed are among its 18 declared) |
| 11 | `src/runtime/intent_multiplexer.py::_strategy_symbol_scope` | a strategy is skipped on a symbol it does not declare | yes | — | **—** (strategy-level, rule 2) | same latent ML-population note as #10 |
| 12 | env `BYBIT_HEDGE_MODE_SYMBOLS` (12 `account:symbol` pairs) | nothing. It mirrors the venue's per-symbol position mode (`positionIdx`); an unlisted symbol trades one-way | yes | — | **b** (venue state) | keep |
| 13 | env `SYMBOL=BTCUSDT`, `SYMBOLS=BTCUSDT,MES`, `MULTI_SYMBOL_ENABLED=true` (`.env` L4, L37–38) | `SYMBOL` only ADDS the primary symbol to the tick set; `SYMBOLS` and `MULTI_SYMBOL_ENABLED` have **no reader** in `src/` or `scripts/` | set, inert | — | **—** | dead env lines; not gates |
| 14 | `strategies.yaml::<leg>.account_symbols` | — | removed 2026-11-26 (ML-UNIVERSE-RULE); only comments and a tripwire constant remain | — | **—** | guard refuses its return |
| 15 | `config/venue_wedged_orders.yaml` | nothing (it changes how resting orders are displayed) | yes | — | **—** | keep |

## What changed

* **Code (PR, this branch):** #5. `src/core/coordinator.py` asks `venue_capability.venue_can_trade(symbol, account venue)`
  in place of "is this an IB STK symbol". Tests: `tests/test_symbol_gate_purge.py` covers one account per non-prop venue
  (bybit, alpaca, interactive_brokers, ninjatrader) with a deliberately wrong pull list. A rostered symbol reaches sizing
  wherever the venue can trade it. A venue-incapable symbol is dropped with a named reason. The MGC→`nt8_sim` case fails
  on the old code. The existing `tests/test_ib_paper_etf_dispatch.py` still passes.
* **Guard:** `scripts/ci/check_no_account_symbol_gate.py`, registered as `no-account-symbol-gate` in `scripts/ci/run_guards.py`
  (blocking; operator 2026-12-04 "Blocking (Recommended)"). It extends the existing guards rather than duplicating them: `symbol-resolver-guard` and
  `roster-symbol-reachability` own the pull list's readers and the roster's reachability; this one refuses the
  allowlist NAME anywhere in config or runtime code. Its `PENDING` ratchet lists the six #1/#2 hits PROP-PARITY-FIX is
  removing. A stale entry fails, so the list must be emptied when that PR lands.
* **VM overlay:** nothing removed by this lane. The only gate key in the overlay is #1's `enabled_venue_symbols`, which
  PROP-PARITY-FIX owns. Removing the key while the executor still reads it would skip **every** ticket, so it has to
  go in the same change as the code.
* **Docs:** `docs/ARCHITECTURE-CANONICAL.md` (the routing sentence). The prop wording in canonical rule 3 and
  `venue_capability.py`'s docstring ("a prop account additionally trades only the population its prop superset gate
  scored") belongs to PROP-PARITY-FIX's change.

## Update 2026-12-04 ~07:50Z

PROP-PARITY-FIX (#31463, merged 25785afdf2) removed #1's config key and stopped reading it, along with the `PROP_EXECUTOR_SYMBOLS*`
env (#2) and the `prop_population` narrowing (#3). The executor's tradable set is now derived from the account's
`executor.lots` keys, which are measured venue specs (class b). The guard's `PENDING` entry for the config key was pruned. The surviving names (a derived field
called `enabled_venue_symbols`, dead `SYMBOLS_ENV`, the `symbol_not_enabled` reason token) are renamed under row
`SYMBOL-GATE-RATCHET-PRUNE`.
