# Architecture — Canonical (v2)

> **Doc status:** `live` · category `architecture` · last verified `2026-09-07` · registered in [`docs/DOCUMENT-INDEX.md`](../docs/DOCUMENT-INDEX.md)

> **Status:** Canonical. Adopted in sprint **S-CANON-1** (2026-05-10).
> **Project name:** JTA Trader (2026-10-28; runtime identifiers keep their old names — CLAUDE.md § Repo identity).
> **Repo:** `benbaichmankass/ict-trading-bot` — **renamed to `benbaichmankass/Metis-Insights`
> 2026-07-23** (the system is no longer ICT-only: ICT + pairs + macro/value +
> macro-events). The old name is redirect-safe and is deliberately KEPT as the
> GitHub-MCP scope string and in the VM clone paths (`/home/ubuntu/ict-trading-bot`,
> `/opt/ict-trading-bot`) — do NOT sweep those. See `CLAUDE.md` § "Repo identity"
> and `ROADMAP_MACRO.md` § 7.
> **Authority:** This document supersedes the older
> [`docs/architecture.md`](architecture.md) and the architecture
> sections of the root `CLAUDE.md`. When this doc and an older note
> disagree, this doc wins.
> **Companion:** [`CLAUDE-RULES-CANONICAL.md`](CLAUDE-RULES-CANONICAL.md)
> covers Claude's operating rules; this doc covers system design only.
> **AI scope:** AI-specific architecture (data → feature → model →
> orchestration → deterministic control) is documented in
> [`architecture/ai-model-platform.md`](architecture/ai-model-platform.md)
> and is owned by ROADMAP.md milestones M9 + M10. When that doc and
> this one overlap on AI scope, the AI-platform doc wins for AI-only
> design questions; this doc remains canonical for system-wide design.

## Purpose

Canonical description of how the ICT trading bot project is structured
and how the major systems work together. Process policy lives in the
rules doc; this doc is system design.

Update this doc whenever real repo architecture changes, when subsystems
are introduced or moved, or when a sprint discovers that the docs no
longer match the implementation.

## Architectural Principles

- Live trading stability takes precedence over feature growth.
- The trader runs 24/7 in YAML-declared mode; the system never
  switches itself off. (Operator-facing rule:
  [`CLAUDE-RULES-CANONICAL.md`](CLAUDE-RULES-CANONICAL.md) § Prime
  Directive. Code-level contract: § Mode Mutation Contract below.)
- Research, staging, and live trading must remain clearly separable.
- Operator communications must remain isolated from core trading logic.
- Deployment behavior must be explicit and documented.
- Every production-critical subsystem must have a clear owner file
  path, validation path, and logging path.
- Duplicate files, unclear canonical entrypoints, and undocumented side
  effects are architecture problems and are treated as such.

## Mode Mutation Contract (2026-05-12)

The per-account live/dry mode is governed by exactly one contract
from 2026-05-12 onward. See
[`CLAUDE-RULES-CANONICAL.md`](CLAUDE-RULES-CANONICAL.md) § Prime
Directive for the operator-facing rule; this section is the
system-design counterpart.

1. **Source of truth.** `config/accounts.yaml` `mode:` per account.
   `_resolve_mode(cfg, name)` in `src/units/accounts/__init__.py`
   reads it on every call.
2. **Only mutation path.** The `set-account-mode` operator action
   (`scripts/ops/set_account_mode.sh`, allowlisted in
   `.github/workflows/system-actions.yml`, landed in PR #978).
   Edits YAML, restarts the trader, Telegram-pings the operator with
   the diff via `scripts/ops/notify_run.sh`.
3. **No runtime override layer (deleted).** The `_DRY_RUN_OVERRIDES`
   dict and `set_account_dry_run()` function in
   `src/units/accounts/__init__.py` (+ the
   `Coordinator.set_account_dry_run()` wrapper) **were deleted** in the
   2026-06-10 dead-code cleanup — they had no remaining automatic or
   operator caller once the breaker auto-flip and the legacy Telegram
   `/accounts dry|live` writer (#1933) were retired and all mode flips
   routed through the sanctioned `set_account_mode.sh` (item 2). There
   is no in-memory override layer: `_resolve_mode()` reads
   `config/accounts.yaml` `mode:` directly on every call. A regression
   test asserts their absence
   (`tests/test_exchange_rejection_circuit_breaker.py` —
   `assert not hasattr(_acc, "set_account_dry_run")` /
   `_DRY_RUN_OVERRIDES`).
4. **No auto-flip (verified).** No code path inside `src/` flips a mode.
   The 2026-05-12 silent-flip incident drove this: the breaker auto-flip
   that lived in `src/core/coordinator.py` ("3 consecutive exchange
   rejections → set_account_dry_run(True)") **has been removed** — the
   consecutive-rejection path in `src/core/coordinator.py` (the
   `_EXCHANGE_REJECTION_COUNTS` alert branch in `multi_account_execute`,
   anchored on the symbol not a line number so it can't re-drift) now
   only pushes a critical Telegram alert ("Account stays live —
   investigate and use set-account-mode") and never mutates mode. The
   rejection counter remains as RiskManager input only.
5. **Transient issues route through RiskManager.** When exchange
   rejections cluster, data quality degrades, or risk signals
   trip, `RiskManager.approve()` returns
   `reject(reason=…, trade=…)` for an individual trade. The account
   mode is never touched. The next signal is evaluated fresh.
6. **Every rejection on a real-money, prop or portfolio-mirror account is its own
   Telegram ping; a testing-paper rejection is its own ledger row** (amended 2026-11-04,
   `TELEGRAM-TRIM`; canonical rules § Prime Directive rule 4 carries the operator quote). Per-trade:
   account, symbol, side, qty, reason, raw exchange error if any.
   Not aggregate. The operator sees each money-account refusal as it happens so
   they can intervene fast.
7. **Boot always starts the trader live (per YAML).** `src/main.py`
   reads `accounts.yaml`, resolves modes, and starts ticking. No
   refuse-to-start logic. If state is inconsistent vs. YAML, log
   loudly and Telegram-alert — but the trader runs.
8. **Mechanically enforced.** CI guards (`dry-run-guard.yml` plus the
   follow-on safeguards-PR rule) block new code from writing to
   account modes outside the sanctioned wire.

The operator's account-mode surface is the menu-driven kill switch in
`src/bot/telegram_query_bot.py` (the 2026-05 bot overhaul, #1933): a
confirmed flip persists by invoking `scripts/ops/set_account_mode.sh`
— the sanctioned writer — so there is exactly one on-disk mutation
surface. The legacy `/accounts dry|live <name>` command, which wrote
the in-memory `_DRY_RUN_OVERRIDES` dict, was removed in #1933; the
override dict + `set_account_dry_run()` themselves were subsequently
**deleted** in the 2026-06-10 dead-code cleanup (item 3 above; verified
still-absent 2026-07-09), leaving `_resolve_mode()` reading YAML directly.

## System Layers

### 1. Runtime trading layer
Market-driven execution behavior:
- market-data intake (`src/exchange/`, `src/runtime/market_data.py`),
- strategy evaluation (`src/units/strategies/`),
- runtime pipeline orchestration (`src/runtime/pipeline.py`,
  entrypoint via `src/main.py`),
- order construction and validation (`src/runtime/orders.py`,
  `src/runtime/validation.py`),
- per-account risk gating (`src/units/accounts/risk.py`,
  `src/units/accounts/prop_risk.py`,
  `src/runtime/risk_counters.py`),
- broker execution (`src/units/accounts/execute.py`),
- runtime logs and state outputs (`runtime_logs/`, `trade_journal.db`).

### 2. Research and validation layer
Idea generation, backtesting, dry-run qualification:
- `notebooks/`,
- `experiments/`,
- `src/backtest/`,
- `ml/` (model training, datasets, registry, manifests — see [`architecture/ai-model-platform.md`](architecture/ai-model-platform.md)),
- ~~backtest dispatch from `src/bot/test_strategy_consumer.py`~~ — **REMOVED
  2026-08-20.** The M5 `/test` consumer ran one hardcoded ICT engine
  regardless of the strategy named and wrote fabricated `0.0` metrics; it
  was default-off and had no consumer. Real backtests are the trainer
  sweeps, surfaced at `/api/bot/backtests/sweeps`.

### 3. Operator control and communication layer
Asynchronous Claude ↔ operator channel:
- repo-backed request artifacts (`comms/requests/`),
- archive (`comms/archive/`),
- schemas (`comms/schema/{request,response}.schema.json`),
- bot polling and writeback (`src/bot/comms_handler.py`,
  `src/bot/telegram_query_bot.py`,
  `src/comms/{models,state,store,templates,log}.py`).

### 4. Deployment and environment layer
Repo sync, services, timers, and runtime application of repo changes:
- systemd unit files in `deploy/`,
- deploy scripts in `scripts/` and `scripts/ops/`,
- environment scaffolding (`.env.example`,
  `scripts/render_env_from_master.py`,
  `config/master-secrets.template.yaml`),
- VM bootstrap (`scripts/vm_bootstrap.sh`),
- web API self-heal (`scripts/ops/restart_web_api.sh`,
  `.github/workflows/vm-web-api-recover.yml`).

### 5. Governance and documentation layer
Canonical docs, sprint logs, roadmap, audits, workflow docs, evidence
trails (`docs/`, `ROADMAP.md`, `CLAUDE.md` root pointer).

## End-to-End Trade Pipeline

The trade pipeline is implemented in `src/runtime/pipeline.py` and
driven from `src/main.py`. The intended sequence is summarised below;
the **canonical step-by-step map**, with files, inputs/outputs, and
failure modes for every stage, lives in
[`TRADE-PIPELINE.md`](TRADE-PIPELINE.md). The dashboard's **Trade
Process** tab fetches that document at runtime — keep it current.

### Step 1 — Market data intake
Exchange connectors (`src/exchange/bybit_connector.py`,
`src/exchange/alpaca_connector.py::AlpacaMarketData`,
`src/exchange/oanda_connector.py::OandaMarketData`,
`src/exchange/ib_connector.py::IBMarketData`) and the market-data helpers
in `src/runtime/market_data.py` produce candles and tick state. The bot is
**multi-symbol**: `connector_for_symbol(symbol)` routes each symbol to the
right data source by its `config/instruments.yaml` exchange — BTCUSDT →
Bybit; MES (CME) / MGC + MHG (COMEX) → Interactive Brokers (delayed
futures bars via `reqHistoricalData`, no paid real-time subscription).
See `docs/runbooks/ib-integration.md`. **There are exactly four live
connectors — Bybit, Alpaca, OANDA, IBKR.** This list previously named a
`src/exchange/binance_connector.py`; **no such file has ever existed on
disk** (corrected 2026-08-13, verified by `ls src/exchange/`). Binance
appears in this repo ONLY as an **offline research archive**
(`scripts/ops/fetch_binance_vision.py`, pulling monthly klines from
`data.binance.vision` for backtests because Bybit's REST is 403-blocked from
the sandbox). It is never in the live market-data path and never in
`EXCHANGE_MAP` — do not re-add it here on the strength of a `binance`
grep hit in `scripts/`.

### Step 2 — Strategy evaluation
Strategy modules in `src/units/strategies/` consume market data and emit
signals. **STATE THE POPULATION — the roster has two different counts and
they are not interchangeable:** `config/strategies.yaml` registers **55
strategy cells**, of which **52 carry `enabled: true`** (the legs the live
trader loads) and **3 are `enabled: false`** — `vwap`, `trend_donchian_1h`,
`xauusd_trend_1h`. (Counted from the file 2026-08-13; the previous "54
registered" was stale and also collapsed the two populations. Note
`xauusd_trend_1h` is `enabled: false` *with* `execution: live` — the two
gates are orthogonal and a leg is dark if EITHER excludes it, which is why
"registered" never implies "trading". A 2026-08-13 audit guard flagged that
leg as a defect; **the config was right and the guard was wrong** — do not
"fix" it.) The +6 over the 2026-07-09
count are the M27 15m scalp legs `ict_scalp_{sol,xrp,avax}_5m` +
`ict_scalp_{xrp,eth,sol}_15m`, paper-soak on `bybit_1`; grown from the 12-cell
2026-06-10 crypto+futures core through the multi-symbol crypto alts
(ETH/SOL/XRP/ADA/AVAX + prop variants), the OANDA/Alpaca/IBKR equity-ETF
sleeves, and the sub-$100 real-money proxy cells; see the change log).
Each declares a
`symbols:` list and is **scoped to it** by the per-strategy symbol gate
(`intent_multiplexer._collect_intents`, 2026-06-02): a strategy is skipped
on any tick symbol not in its `symbols:` — so a strategy no longer
"evaluates every configured symbol each tick" (the earlier MES-mirror
behaviour is intentionally retired). **Who decides the symbols** (operator
2026-11-04, binding; CLAUDE-RULES-CANONICAL § "An account configures
strategies, never symbols"): an account configures only its roster. A
non-ML leg's `symbols:` is the symbol its own evidence measured. An ML leg's
universe is the whole population its registered pooled test passed on (net
of each symbol's own costs, minus a cost/liquidity filter fixed before the
run), limited to what the venue can trade; per-symbol results never gate. The per-account symbol maps
(`account_symbols` on `ml_entry` and `claude_desk`) were REMOVED 2026-11-26 (ML-UNIVERSE-RULE): an account's set on a leg is
derived by `src/config/symbol_sets.py::leg_symbols` from the venue's asset classes (`src/config/venue_capability.py`) and the
ML population record -- a prop account exactly like any other (the prop-gate population narrowing was retired 2026-12-04, PROP-PARITY-FIX);
the 2026-11-04 inventory is `docs/audits/2026-11-04-per-symbol-config-inventory.md`. The coordinator's
`symbol_exchange_routing` drop also keys on venue capability, not on the instrument profile's home exchange
(SYMBOL-GATE-PURGE 2026-12-04): an IB-homed future reaches a NinjaTrader account, an alpaca-homed ETF IB resolves to
an STK contract reaches an IB account; a venue that cannot trade the symbol is dropped with that named reason. No account
or executor carries a symbol allowlist; CI guard `no-account-symbol-gate` (`scripts/ci/check_no_account_symbol_gate.py`)
refuses one. The 2026-12-04 audit is `docs/audits/2026-12-04-symbol-gate-purge.md`. **The authoritative per-cell
`execution:`/`enabled:`/`symbols:` matrix is `config/strategies.yaml`,
surfaced on `/api/bot/strategies` — it is deliberately NOT re-enumerated in
prose here** (an exhaustive per-cell list in this doc is exactly what drifted
the earlier "12-cell" snapshot). Current roster *shape*, by instrument family
(verified 2026-07-09):
- **Crypto** — BTCUSDT core (`trend_donchian`, `fvg_range_15m`,
  `htf_pullback_trend_2h` are live; `turtle_soup`/`ict_scalp_5m`/`fade_breakout_4h`
  shadow; `squeeze_breakout_4h` live — RE-PROMOTED 2026-06-23, operator-approved;
  `vwap`/`trend_donchian_1h` `enabled: false`) plus the multi-symbol alts
  ETH/SOL/XRP/ADA/AVAX (`trend_donchian_*`, `*_pullback_2h`, `*_4h` cells) and the
  `*_prop` shadow variants that feed the Breakout prop bridge.
- **Index/metals futures (IBKR `ib_paper`, paper money):** `mes_trend_long_1d`
  (MES), `mgc_pullback_1d` (MGC), `mhg_pullback_1d` (MHG) live; `mgc_trend_1h`
  shadow. Since the 2026-07-07 IBKR STK build, `ib_paper` ALSO trades the 4
  compat-matrix-approved equity ETFs SPY/QQQ/IWM/TLT — no longer futures-only;
  `IBClient._build_contract` resolves FUT vs STK per-symbol via `ib_instruments.py`.
- **Equity/ETF (Alpaca):** `alpaca_paper` (paper) runs the broad ETF sleeve
  (SPY/QQQ/GLD/IWM/TLT/IEF/SLV/USO/GDX + leveraged TQQQ/QLD + proxies
  SPLG/IAUM/SCHA); **`alpaca_live` is currently `mode: dry_run` — SHELVED to dry
  2026-07-15** (Tier-3, operator-directed; `config/accounts.yaml`), so it sends no
  real-money orders right now. It *ran* a real-money ETF subset 2026-06-25→07-14
  (operator-approved, incl. the sub-$100 proxies SPLG/IAUM at `risk_pct 0.02`); the
  re-arm is gated on the /performance-review portfolio-vs-bybit benchmark.
  `alpaca_options_paper` runs the defined-risk options overlay (SLV/GDX).
- **FX/metals (OANDA `oanda_practice`):** `xauusd_trend_1h` (currently
  `enabled: false`; account `mode: dry_run`).

Each strategy carries a per-strategy `execution: live | shadow` gate in
`config/strategies.yaml` (S9, 2026-05-24): `live` is eligible to execute;
`shadow` runs + LOGS order packages everywhere (data collection) but never
sends a live order. The separate per-strategy `enabled:` flag is the
"does it run at all" switch (an explicit operator decision when set
false). Strategy logic is kept separate from broker execution. The full
per-strategy gate/symbol matrix is sourced from `config/strategies.yaml`
and surfaced on `/api/bot/strategies`; the Change log below records each
promotion/demotion.

### Step 3 — Strategy output normalization & the decider (intent aggregation)
Signals are normalised to the internal order/intent representation used
by the runtime pipeline. The runtime audit logger
(`src/utils/signal_audit_logger.py`) writes
`runtime_logs/signal_audit.jsonl` for every decision.

The execution layer holds **one net position per symbol per account**,
and since **E35 (2026-09-25)** the election is literally per account: the
regime gate runs once per tick (`intents.gate_intents`), then EVERY account
elects from its own declared candidates
(`arbitration_fanout.plan_per_account_election` → `intents.elect_from_gated`)
and `pipeline._dispatch_rounds` routes each account its own winner. Before E35
one GLOBAL winner per symbol was elected across all accounts and a scoped
fan-out repaired the accounts it starved (see the Change log). So a single
account running several strategies routes every tick through a **decider** — today
crude: static priority (highest-priority strategy wins a conflict;
same-direction takes max `target_qty`). This is the **single-account
design** (operator direction 2026-05-24): one pot of capital used
maximally — NOT a per-strategy capital split — with the decider
concentrating the fund on the highest-probability trade each tick.
bybit_1 (paper) and bybit_2 (real money) share the decider + gate
machinery but are **no longer identical-roster mirrors** — bybit_2 was
narrowed to a winners-only real-money subset on 2026-06-02 (fewer
strategies than the bybit_1 paper book; the authoritative per-account
routing is `config/accounts.yaml`, surfaced on `/api/bot/config`). MES is a
separate IBKR book, not a redundant split of the crypto fund. **Decider-v2** (research) makes the selection smart
(regime-rule or selection-model, highest P(profit)) once ≥2 members are
live — a naive greedy decider lets the high-frequency 2h trend hog the
book and forfeits ~half the blend's return + diversification, so v2's job
is genuine selection. Design + single-account simulation:
[`docs/sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md`](sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md).
The decider remains research-stage — no live simulator script is wired
yet; research harnesses live under `scripts/research/`.

**Slice accounts (NETTED-SLICES, 2026-10-15, operator-ordered; Tier-2 hold
until merged).** An account declaring `position_model: slices` in
`config/accounts.yaml` (today: `bybit_1` only) does NOT elect one strategy per
symbol. Operator, verbatim: *"We can have different strategies working with
netted positions as long as we know how much of that position belongs to each
strategy, and each piece of that position has its own brackets."* Built on what
already existed, with no parallel allocator:
- **Ledger and admission** extend `src/runtime/positions.py` from Option A to
  per-slice. A slice is one open `trades` row (strategy, qty, entry, SL, TP,
  `sl_order_id`/`tp_order_id`). The venue net must equal the signed sum of the
  open slices (`reconcile`: reconciled / divergent / unreadable).
- **Allocation** extends `src/runtime/allocator_ev.py` with
  `intent_allocation_score`. It is the existing `conviction.compute_conviction`
  blend over the stamped c_strat/c_setup/c_wr/c_reg, plus two new inputs:
  c_bt (measured backtest expectancy) and c_live (live win rate). It also
  records the cost-aware EV_R. Weights live in `config/slice_allocation.yaml`
  and are Tier-3 to change.
- **Planning.** The planner (`arbitration_fanout.plan_per_account_election`)
  still runs `elect_from_gated` once to pick the tick's side. It then splits
  the per-symbol risk budget across the same-side candidates by
  `score / Σ score`, with one round per allocated strategy.
- **Admission** (`positions.admit_slice`) runs in the coordinator after the
  RiskManager sizes the trade. The delta basis is the strategy's OWN slice,
  and Option A's same-strategy guard is kept. It refuses, per trade, an add
  when:
  - the book is divergent or unreadable;
  - the book is non-flat and not in Partial TP/SL mode;
  - the slice is opposite to the book on a ONE-WAY book (it is admitted on a
    hedge book);
  - the symbol's budget is exhausted.
- **Brackets.** A slice is never resized or reversed by a later signal. It
  exits through its own qty-scoped Partial bracket or its strategy's
  per-trade close. Every other account is unchanged.

### Step 4 — Risk gating
Before any order reaches broker execution, risk controls decide whether
to allow the signal:
- `RiskManager.approve()` in `src/units/accounts/risk.py` (per-account
  gates: the account-level **daily-drawdown switch**
  `src/units/accounts/daily_dd_switch.py` — the ONE sanctioned automatic
  off, operator 2026-10-09, default DISARMED, refuses NEW entries with
  `DAILY_DD_SWITCH` until the day boundary when armed and the equity loss
  from the day start reaches 3% (non-prop) or 0.8 x the firm's daily limit
  (prop); and `GROSS_EXPOSURE_CAP`. `daily_usd` / `daily_loss_pct` /
  `max_dd_pct` are REPORTED figures only since 2026-10-09 — the
  DAILY_LOSS_CAP / INTRADAY_DRAWDOWN refusals and the daily-loss sizing
  clamp were folded into the switch; `pos_size` was removed 2026-06-24),
- prop-account logic in `src/units/accounts/prop_risk.py`,
- runtime counters in `src/runtime/risk_counters.py`,
- the kill-switch flag (`HALT_FLAG_PATH = /tmp/trader_halt.flag`,
  consumed in `pipeline.py`),
- news veto via `src/news/news_pipeline.py`.

Post-Mode-Mutation-Contract (2026-05-12, see § above): the
RiskManager is also the place that consumes runtime-distress signals
(exchange rejection clusters, etc.) and refuses individual trades for
cause. Account mode is never touched as a side effect of a rejection;
the trader stays live and the next signal is evaluated fresh.

### Step 5 — Runtime order validation
`src/runtime/orders.py::safe_place_order` validates quantities, sizing,
and execution prerequisites. Hard refusal paths exist for invalid or
disallowed orders. Closed-flat invariant lives in
`src/runtime/closed_flat_invariant.py`.

### Step 6 — Broker execution
Only after the steps above does the broker-specific executor send a
live order or simulate one in dry-run mode. `execute._submit_order`
dispatches per account exchange — Bybit (`pybit`) for BTCUSDT, the
`interactive_brokers` branch (`IBClient.place`, `src/units/accounts/ib_client.py`)
for IBKR futures AND equity/ETF orders (native bracket: market entry + TP limit
+ SL stop, prices snapped to the instrument's tick grid — the 0.25 MES-futures
grid, or the equity **penny** tick for the SPY/QQQ/IWM/TLT STK cells `ib_paper`
runs since 2026-07-07, resolved by `ib_instruments.tick_size_for`; IB uses no
API keys — auth is the Gateway login session). A symbol→exchange dispatch
gate in `src/core/coordinator.py` ensures a BTCUSDT signal can never
route to a futures account and vice-versa. Per-account dry/live mode
is set in `config/accounts.yaml` (`mode: live | dry_run`) and is the
only canonical execution gate; the **only** sanctioned mutation path
for that field is the `set-account-mode` operator action (§ Mode
Mutation Contract). The real-money `ib_live` account is held
`mode: dry_run`; the `ib_paper` account runs `mode: live` (paper
money) and went **live for MES on 2026-05-22**. **MES/MGC/MHG (and,
since 2026-07-07, the SPY/QQQ/IWM/TLT equity ETFs) execute live on
`ib_paper`** — the 2026-05-24 "IBKR offline pending new-user approval"
window is closed; the broker session is reached over the private subnet
from the isolated IB-Gateway VM (`10.0.0.251`), post the 2026-06-14
Ampere migration + gateway-isolation redesign (see the change log +
`docs/runbooks/ib-integration.md`). **IBKR is the futures
broker** (a Tradovate sleeve was evaluated and retired; its dead wiring
was purged 2026-06-10). **OANDA v20** joined as the FX/metals broker in
M15 Phase 2 (2026-06-10, S-M15-PHASE2-OANDA): an `oanda` branch in
`execute._submit_order` dispatches to
`src/units/accounts/oanda_client.py::OandaClient` (market order with
broker-side `stopLossOnFill`/`takeProfitOnFill`; one bearer token +
account id from env — `OANDA_API_TOKEN`/`OANDA_ACCOUNT_ID`, practice
host unless `OANDA_ENV=live`). The `oanda_practice` account went **live-on-practice
2026-06-11** (operator-approved; paper money — fxpractice host):
`xauusd_trend_1h` executes practice orders with broker-side
`stopLossOnFill`/`takeProfitOnFill`. Real-money OANDA remains gated
(new keys + `OANDA_ENV=live` + set-account-mode). Runbook:
`docs/runbooks/oanda-integration.md`. **Alpaca** joined as the
US stocks/ETFs broker in M15 Phase 2b (2026-06-11): an `alpaca` branch
dispatches to `src/units/accounts/alpaca_client.py::AlpacaClient`
(**bracket** market orders — entry + TP limit + SL stop atomic; key pair
`ALPACA_API_KEY_ID`/`ALPACA_API_SECRET_KEY`; paper host unless
`ALPACA_ENV=live`). The `alpaca_paper` account went **live-on-paper 2026-06-11**
(operator-approved): `spy_trend_long_1d` / `qqq_trend_long_1d` /
`gld_pullback_1d` execute paper bracket orders during the US session
(builders gate on `market_hours.is_market_open("us_equity")`). **NinjaTrader 8** (NT8-VM-BRIDGE-AND-GOLIVE-LIST, 2026-11-29, PROPOSED, both accounts dry_run): a `ninjatrader` branch QUEUES the bracket in `src/units/accounts/nt8/bridge_store.py` (entry, then OCO STOP+LIMIT released on the entry's FILLED read-back); NT8 runs on the operator's laptop, which pulls `GET /api/bot/nt8/requests` and posts read-backs to `POST /api/bot/nt8/results` (`X-NT8-Bridge-Token`). Design: `docs/research/nt8-vm-bridge-design-2026-11-29.md`. Unattended laptop side (NT8-LAPTOP-SCRIPTS, 2026-11-30): package `deploy/laptop/nt8/` (allow-list bridge/executor, sign-in + Live connect, confirm/popup watchers, keep-awake, installer); each poll also carries `live_state` + account equity (shown on `GET /api/bot/nt8/status`), and an operator-relayed sign-in code goes `POST /api/bot/nt8/code` (device session) or Telegram `/nt8code` -> `GET /api/bot/nt8/code` (bridge token, single use, 3-min TTL, only while the host is `needs_code`).
The real-money `alpaca_live` account (its own `ALPACA_API_KEY_ID_LIVE`/
`ALPACA_API_SECRET_KEY_LIVE` pair + `alpaca_env: live`) went **live
2026-06-25→26** (operator-approved; the host-routing bug where `alpaca_env`
was dropped by the account loaders was fixed #4916) and ran a real-money ETF
subset — incl. the sub-$100 proxies SPLG/IAUM added 2026-07-07 at the
normalized 5% caps / `risk_pct 0.02` — until it was **SHELVED to `mode: dry_run`
on 2026-07-15** (Tier-3, operator-directed): it currently places no real-money
orders (runtime `live.alpaca_live=false`), and the re-arm is gated on the
/performance-review portfolio-vs-bybit benchmark. Runbook:
`docs/runbooks/alpaca-integration.md`.

### Step 7 — Logging and state updates
The runtime records:
- structured signal audit (`runtime_logs/signal_audit.jsonl`),
- pipeline outcomes (`src/runtime/outcomes.py`),
- heartbeat (`runtime_logs/heartbeat.txt`, refreshed every
  `HEARTBEAT_INTERVAL_SECONDS`, default 60s),
- runtime status (`runtime_logs/status.json`),
- trades and order packages (SQLite `trade_journal.db`).

### Step 7.1 — External liveness watchdog (2026-05-11)
The heartbeat file is also watched externally by
[`ict-liveness-watchdog.{service,timer}`](../deploy/), a separate
systemd unit that runs `scripts/check_heartbeat.py` every 60 s.
This is the per-minute dead-man switch on top of the in-process
heartbeat:

- Telegram `[CRITICAL] Trader heartbeat stale` after 5 min of
  stale mtime.
- Autoheal: after 3 consecutive stale checks (~8 min total stall),
  the watchdog dispatches `sudo -n systemctl restart ict-trader-live.service`
  and Telegrams the systemctl exit code. Opt-in via
  `--auto-restart-after N` (currently ON with N=3).
- Boot-grace (`--boot-grace-seconds 600`, 2026-05-28): for the first
  10 min after a host boot the watchdog suppresses the stale/missing
  alert AND autoheal (the trader is expected to be starting under
  systemd) and emits no "recovered" ping — so a VM reboot yields only
  the reboot-vm ping, not heartbeat-stale/recovered spam. Uptime read
  from `/proc/uptime`, fail-open (never suppresses a real post-boot
  stall). A heartbeat still stale once the window closes alerts as a
  genuine failure-to-recover.
- Stdlib-only — runs even when the trader's venv is wedged.
- Full operator runbook: [`docs/runbooks/liveness-watchdog.md`](runbooks/liveness-watchdog.md).

Distinct from `ict-heartbeat.{service,timer}`, which WAS the
once-daily operator status digest at 13:00 UTC — **retired 2026-07-08**
(notification streamlining), superseded by the hourly snapshot
(`ict-hourly-snapshot.timer`, now with a Training/ML section) + the
once-an-hour consolidated prop pulse; `install_systemd_units.sh`
disables it and never re-enables it (unit files kept inert).

The watchdog *restarts* the trader — it does not change the account
mode, and the Mode Mutation Contract does not regulate it. Restarts
are expected and safe; the Prime Directive forbids only the
mode-flip part of an automated response.

### Step 8 — Operator visibility and control
The Telegram bot (`src/bot/telegram_query_bot.py`) plus the FastAPI
diag surface (`src/web/api/routers/diag.py`) expose status, halt and
resume actions, and pending requests. **Two** frontends live in the
`ict-trader-dashboard` repo, and they consume the same unauthenticated Tier-1
endpoints (documented in [`api-tier-policy.md`](api-tier-policy.md)) over
**one transport** since the other two consumers were retired (2026-09-01):

| frontend | host | transport to `:8001` | status |
|---|---|---|---|
| Svelte SPA (`webapp/`) | GitHub Pages | **browser-direct HTTPS via Caddy** on the live VM — `https://ict-bot.duckdns.org` → `reverse_proxy localhost:8001`, Let's Encrypt cert auto-provisioned for the DuckDNS hostname. `/ws/market` upgrades to **WSS** through the same proxy. CORS **is** load-bearing. | ✅ **LIVE — the only consumer** |
| Streamlit dashboard (`streamlit_app.py`) | Streamlit Community Cloud | was **server-side plain HTTP** direct to `http://141.145.193.91:8001`. No tunnel, no proxy. CORS not load-bearing. | 🗄️ **RETIRED 2026-09-01** |
| Android app | device | was plain HTTP to the same `:8001` default (`AppPrefs.DEFAULT_BOT_URL`), cleartext-allowlisted per-host. | 🗄️ **RETIRED 2026-09-01** |

⚠️ **The retired rows are kept for transport archaeology only** — they are not
a consumer set. Operator decision 2026-09-01
(`BL-20260901-RETIRE-ANDROID-AND-STREAMLIT-FROM-THE-LIVE-FEED`): the SPA is
the only live consumer, which is the precondition for gating the read surface
in Phase H.

The SPA path is Caddy-fronted because a mixed-content plain-HTTP fetch from an
HTTPS page is hard-blocked by the browser. Server side:
`deploy/caddy/Caddyfile`, `scripts/ops/install_caddy.sh`, the
`vm-caddy-deploy` workflow. **The React+Vercel stack retired 2026-05-12 is a
different thing entirely** — do not read "the Vercel/CF stack was retired" as
"there is no proxy"; that was true of the retired Streamlit path and is false
of the SPA, which is now the only path there is.

**Observability caveat:** `caddy.service` is not an `ict-*` unit and ships no
`deploy/` unit file (it comes from the Caddy apt package), so it falls outside
`scripts/check_diag_unit_allowlist.py`'s `deploy/*.{service,timer}` glob and no
guard cross-checks it. It is listed in diag's `_CANONICAL_UNITS` **by hand** so
a Caddy outage shows on `/api/diag/services`. A Caddy failure takes the SPA and
the WSS market stream down — and since 2026-09-01 that is **the entire
consumer set**, where it used to leave Streamlit green. Cert expiry and the DuckDNS record are still
unwatched (`BL-20260813-CADDY-HTTPS-TRANSPORT-UNDOCUMENTED-AND-UNWATCHED`).

## Research and Validation Pipeline

1. **Concept generation** — notes / Colab notebooks / exploratory
   backtests in `notebooks/`.
2. **Backtest harness** — `src/backtest/` and dispatched runs via
   `scripts/run_backtest.sh`.
3. **Multi-symbol / multi-timeframe validation** — `experiments/`.
4. **Evidence capture** — `experiments/<sprint>/results/*.json` and
   `runtime_logs/validation.jsonl`.
5. **Repo port** — strategy modules under `src/units/strategies/`,
   wired into `config/strategies.yaml`.
6. **Dry-run / staging** — per-account `mode: dry_run` in
   `config/accounts.yaml`, mutated only via `set-account-mode`.
7. **Promotion decision** — Tier 3, requires explicit operator approval.

### Promotion ladder, mandates and the roadmap loop

*(Written back by the roadmap loop's first pass, 2026-10-11 — this map had no section for the research/decision layer.)*

| Component | Where it lives | What it decides |
|---|---|---|
| Promotion ladder | `docs/plans/OPERATING-PLAN-2026-09-21.md` § 2; accounts and rosters in `config/accounts.yaml`, legs in `config/strategies.yaml` | Stage 0 backtest (full cost stack) → Gate 1 → Stage 1 soak (`bybit_1`, `alpaca_paper`) → Gate 2 → Stage 2 live + mirror. Edge is decided offline first; live results that clear the LIVE BAR (≥ 20 live trades with R on the declared signal-time risk, ΣR > 0, ~80% lower bound > 0) also promote (operator 2026-11-17; OPERATING-PLAN § 2 "Live-performance promotion path"). **The Stage-1 soak is MECHANICAL — 1–2 clean trades, no sample size, no calendar** (operator 2026-10-15; the rule is stated once in OPERATING-PLAN § 2 "The soak is MECHANICAL"): contracts `docs/claude/work/SOAKS.json`, state `scripts/ops/soak_state.py::soak_states()`, guards `soak-contract-guard` + `soak-doctrine-guard`. Realized cost and live-vs-backtest are monitoring. **Prop accounts trade what bybit_2 trades (operator 2026-12-04, "We removed the prop gate"; OPERATING-PLAN § 2):** the 2026-10-15 prop EV/survival superset gate is RETIRED; `comms/prop_survival/<leg>.json` records are history; higher prop confidence thresholds are a future item only if backtesting supports them. Live prop trades count as Stage-1 soak trades (operator 2026-10-15; 1–2 distinct clean signals, `soak_state.grade_prop_signal`; OPERATING-PLAN § 2) and a pass feeds `MD-PROMOTE-S1-S2` after a portfolio-overlap check. **Promotion also needs a holdout pass (operator 2026-10-16, "Require holdout"):** the Stage-0 record carries `holdout_confirmation` (the configuration selected on the earliest ~75% of history, tested once on the held-back latest ~25%, full cost stack), produced by `scripts/research/exit_lever_ablation.py --grade holdout` and read by `mandate_resolver.py` clause `R-HOLDOUT`; demotion does not read it. |
| Mandates | `config/mandates.yaml`, `scripts/ops/mandate_resolver.py` (verdicts `FIRE` / `REFUSE` / `NEEDS_DATA`) | What may be changed without asking. A mandate is not a third execution gate; the two gates stay `accounts.yaml::mode` and `strategies.yaml::execution`. |
| Research queue | `research/queue/*.yaml` (+ `blocked/`), weights in `research/THEMES.yaml`, results in `research/results/` | Questions with a decision rule registered before the run. Mechanics: `research/queue/README.md`, `PLANNING.md`. |
| Work queue | `docs/claude/work/checklist/` (builds), `docs/claude/work/PIPELINE.jsonl` (follow-through intake) | What is being built and by whom; what comes due. |
| Roadmap | `docs/roadmap/milestones.yaml` → generated "Live roadmap" block in `ROADMAP.md` | The plan the two queues are built and prioritised from. |

**The roadmap loop** (contract: `.claude/skills/manager/SKILL.md` § "The roadmap loop"): the roadmap's milestones are the parents of checklist rows and queue units (`roadmap` field on both); a closed row writes its outcome back to the roadmap and to this map (`writeback` field). `python3 scripts/ops/roadmap_map.py --report` shows milestones with no work and work with no milestone; guard `roadmap-map-guard` enforces the links on any diff that touches a row or a queue unit. Architecture sections a milestone touches are listed in its `architecture:` field and checked to exist.

## TP doctrine — no fictional take-profits (operator directive 2026-10-06, binding)

The operator, verbatim, 2026-10-06:

> *"As I have said previously many times, there should be no fictional TPs —
> even if the exit strategy is based on momentum, we need to constantly have a
> prediction about where momentum will run out that is embodied in the TP, and
> this also needs to move as the trade goes on (the prediction is constantly
> updated to the most recent market conditions). This should, at this point, be
> a canonical design doctrine that is measured against the code during audit
> sessions, and any strategies that still don't have this need to be
> prioritized for research and adjustment so that they comply"*

The same requirement was stated on 2026-08-20 and 2026-08-23
([`docs/design/exit-mechanism-construction-PROCESS.md`](design/exit-mechanism-construction-PROCESS.md)
§ E3.6, [`src/runtime/target_expectation.py`](../src/runtime/target_expectation.py))
and sat in `ROADMAP.md` M20 as *"the bracket must carry a predictive expectation
at entry"*. It was in no canonical doc and nothing enforced it. This section is
the doctrine; the guard below is the enforcement.

**Default exit (operator 2026-11-01):** structure-based SL and TP are the default; see § "Active management", "The default exit". Gates this adds or changes: none.

### The four clauses

1. **Every leg's bracket carries a REAL predictive take-profit at entry.** The
   TP is where the strategy expects the move to run out. A sentinel TP (the
   fleet's `tp_r: 50.0` idiom, declared or inherited from a unit's class
   default) and a TP that rests at the venue cap (`entry × 1.099`,
   `src/runtime/tp_venue_cap.py`) are **non-compliant**: the level that rests is
   the exchange's rejection threshold wearing a target's label, not a prediction.
   `tp_intent: {mode: none, reason: trail_is_the_profit_exit}` records a past
   decision honestly and **does not exempt the leg** — see clause 3.
2. **The TP is a LIVE prediction.** It is re-estimated through the trade's life
   from current market conditions and moved through the existing `tp` verdict
   path: `monitor()` returns `{"tp": <level>}` →
   `monitor_verdict.interpret_verdict` → `order_monitor._apply_update` →
   `execute.modify_open_order` (Bybit / IB / Alpaca). Revising a resting level
   is not a fill and costs nothing (§ E3.6 point 3), so revision may be
   frequent; the prediction must be conditioned on the strategy's own thesis
   (§ E3.6 point 4), never on the trade's path alone.
3. **A momentum or trailing exit does not exempt a leg.** A trail decides when
   the thesis has failed; it does not say where the move was expected to end.
   A momentum leg still predicts where momentum runs out, places that
   prediction as its TP, and extends it when price nears the target while the
   exhaustion condition has not fired.
4. **Compliance is MEASURED in audits, not asserted.** The measurement is
   `scripts/ci/check_tp_doctrine.py` (guard `tp-doctrine-guard`, every PR that
   touches a source it reads; `--strict --json` in the `/health-review`
   compliance-audit rotation). It grades every (account, leg) routing in
   `config/accounts.yaml` on two dimensions, never collapsed:
   `entry_tp` (declared · sentinel · no_target · unreachable) and `tp_revision` (a producer of
   `tp` verdicts in the leg's monitor unit AND an exit path that forwards a TP
   amend). Legs that fail are **prioritised for research and adjustment by
   money at stake**: real-money and prop accounts first, then the paper
   mirrors (`paper_role: portfolio`), then paper.

   **The reach floor (TP-REACH-FLOOR, operator-approved 2026-10-14).** A
   finite declared target that the leg's own offline harness trades reach
   less than **10%** of the time grades `entry_tp = unreachable` and FAILS: it
   is the sentinel under another name. The guard reads the per-leg UNCAPPED
   reach curve P(mfe_r ≥ K) from mi307's committed record
   (`docs/research/mi307-offline-mfe-2026-09-18.json`; `REACH_EVIDENCE` in the
   guard), grades only on ≥ 30 uncapped trades, reports a target between grid
   points whose bounds straddle the floor as `unresolved`, and reports a
   declared target with no evidence row as `unmeasured` — counted beside the
   verdict, never counted reachable. Positive control: a target reached by
   ≥ 10% passes. Landed 2026-10-15 (lane BRACKETS-AS-PREDICTIONS); the six prop
   routings' 6 R target was the first to fall below it (re-run the guard for
   the figures). Deriving a REAL target per leg is research:
   `research/queue/RQ-20261015-cab7-01..06` (`scripts/research/tp_prediction_derive.py`:
   K* chosen on the first 60% of a leg's uncapped trades subject to the reach
   floor and the venue cap, graded on the last 40% for calibration and net R
   vs the current bracket; a PASS is a screen whose follow-on is the
   harness-native e35 confirmation before any Tier-3 proposal).

### What the measurement reads today, and how it ratchets

MEASURED by `python3 scripts/ci/check_tp_doctrine.py` on `main` at `233c9c28`
(2026-10-06), population every (account, leg) routing in `config/accounts.yaml`,
all 14 accounts whatever their `mode`:

| class | routings | `entry_tp` FAIL | `tp_revision` FAIL | compliant |
|---|--:|--:|--:|--:|
| real_money (`bybit_2`, `alpaca_live`) | 7 | 4 of 7 | 7 of 7 | 0 of 7 |
| prop (`tradeify_1`, `velotrade_1`, `breakout_1`, `breakout_2`) | 8 | 0 of 8 | 8 of 8 | 0 of 8 |
| mirror (`bybit_portfolio`, `alpaca_portfolio`) | 6 | 3 of 6 | 6 of 6 | 0 of 6 |
| paper | 31 | 19 of 31 | 31 of 31 | 0 of 31 |
| **total** | **52** (26 distinct legs) | **26 of 52** | **52 of 52** | **0 of 52** |

Two structural facts behind the right-hand columns, both read from source
rather than inferred: **no strategy module's `monitor()` has ever returned a
`tp` verdict** (AST-read over `src/units/strategies/`; the `{"tp": float}`
contract has been declared in `_base.monitor`'s docstring since it was written
and `target_extension_soak` is observe-only), and **the prop exit path never
forwards a TP** — `src/prop/prop_trail.py` calls `modify_bracket(…, None)` while
`dxtrade_api.modify_bracket` can PUT one. So the revision half of the doctrine
is a BUILD (a producer, and the prop TP path) before it is a research question;
the entry half is research per leg (`research/queue/`, the exit-refinement
harness). Re-run the guard rather than quoting this table; it moves with every
roster edit.

The guard is a **ratchet**, deliberately. The debt above is carried as one
dated, visible line per routing in `BASELINE_2026_10_06` inside the script —
the `check_soak_registered.py` pattern — and the guard **fails** on a NEW
non-compliant routing (a newly rostered leg with a fictional TP), on debt
GROWTH (a baselined routing failing a dimension it did not fail before), and on
a STALE line (a dimension that became compliant and was not removed, or a
routing that left the roster). The list may only shrink. Adding a baseline
line for a real-money or prop routing is a roster decision the operator owns
(Tier-3); the diff shows who did it. Follow-through for the current debt is
pipeline row `PI-20261006-5FUGHVX8-0001`, which holds the ranked list and a
disposition per leg.

### B1 — the revision contract (2026-10-07, lane TP-DOCTRINE)

The verdict a revising `monitor()` returns is `{"tp": <price>, "tp_reason":
"<rule>: <why>"}`, alone or merged into its SL verdict by
`src/runtime/tp_revision.py::merge_verdict` (a close verdict always wins). The
prediction itself is computed in ONE place, `tp_revision.plan_tp_revision`,
from a rule the leg DECLARES (`tp_revision: <rule>` or `{rule: <rule>, …}` in
`config/strategies.yaml`; undeclared = no revision, and declaring one is
Tier-3). It refuses a TP through the current price and clamps to the venue cap
measured from the CURRENT price, saying so in the reason. Consumers:

- **exchange** — `interpret_verdict` carries `tp_reason` onto
  `VerdictDecision`; `order_monitor._apply_update` forwards `tp` to
  `_send_modify_to_exchange` and names the reason in its log and TRADE UPDATED
  ping. Fail-closed is the existing contract: a leg whose amend did not land
  leaves `order_packages.tp` unchanged so the verdict re-fires.
- **prop, API adapter** — `prop_trail._tp_step` calls the same
  `plan_tp_revision` on a tick with no SL step due, sends a TP-only
  `modify_bracket(page, p, None, tp)`, confirms on re-read and alerts on a
  refusal or an unconfirmed amend (alert on the first failure, retried every
  cycle on a capped backoff, one red flag after `RED_FLAG_AFTER` in a row —
  never given up on, NO-HALT 2026-10-09). Asked
  only of an adapter declaring `TP_AMEND_SUPPORTED = True` — today
  `dxtrade_api` (velotrade_1).
- **prop, browser `dxtrade`** (breakout_1, tradeify_1) — `TP_AMEND_SUPPORTED =
  False`: its rollout guard admits only SL-only tightens
  (`rollout_tighten_mismatch`), so a TP amend would be refused before any
  click. Measured as path `absent`, not hidden.
- **prop, phone** (breakout_2) — contract with lane PROP-TRAIL-PHONE: the phone
  executor calls `plan_tp_revision` and sends its TP over its own amend
  channel; the guard reads the path as `plumbed` only when it does.

**Rule 1 — `donchian_measured_move`** (trend_donchian family; PR 2/2 of B1):
after every closed bar the target is the Donchian measured move — the channel
height (incl. that bar) carried past the channel edge, `hi + width_mult × (hi −
lo)` for a long — taking the most favourable projection since the entry bar
(extend-only: deciding the thesis failed is the trail's job). One pure core,
`tp_revision.measured_move_path`, is called by `trend_donchian.monitor()`, by
the prop trail through `plan_tp_revision`, and by `scripts/backtest_trend.py
--tp-revision` (`tests/test_tp_revision_donchian_rule.py` pins the parity).
**No leg declares it**: it is graded first by `research/queue/RQ-20261007-080`
(`scripts/research/tp_revision_sweep.py`, rule registered before the run), and
declaring it on a leg is Tier-3.

**Rule 2 — `tp_extend`** (htf_pullback family; TPX-PULLBACK-PRODUCER,
2026-10-22): the target starts at the leg's `tp_r` (or a declared `target_r`),
clamped to `entry × (1 ± 0.099)`; after every closed bar on which price has
travelled `approach_frac` of the way to it AND the close is still on the trend
side of the Donchian `trend_lookback` midline (the entry's own thesis; NaN =
never extends), it moves out by `extend_r` R, at most `max_extends` times — the
decision is `target_expectation.evaluate_extension`, the same function
`scripts/research/tp_geometry.TPTracker` calls. One pure core,
`tp_revision.tp_extend_path`, replayed from the bars each tick (no state across
restarts), is called by `htf_pullback_trend_2h.monitor()` (merged into the trail
verdict via `merge_verdict`); `order_package` threads `tp_revision` (and, only
when declared, `trend_lookback`) into meta. `extend_r` has no default. The rule
emits nothing until its first extension: before that, the entry-time TP is the
prediction. `tests/test_tp_revision_pullback_extend.py` pins parity with
`scripts/backtest_pullback.py --tp-target-r 3 --tp-extend-r 1 --tp-approach-frac
0.85 --tp-max-extends 3 --tp-thesis native --tp-cap-pct 0.099` (cell X6) on a
seeded fixture: final target, extension count and every take-profit exit R.
**No leg declares it.** Record for the xrp_pullback_2h X6 declare:
`docs/research/evidence/tpx-xrp-family-read-2026-10-22.json`. A scratch probe
declaring it there moves that leg's 3 routings (bybit_2, bybit_portfolio,
bybit_1) from `no_tp_verdict` to compliant. The declare is Tier-3 and waits on
live closed-bar trades plus operator review (operator, 2026-10-22).

`tp-doctrine-guard` counts a revision only when it is produced AND consumed: the
leg declares a registered rule, its unit's `monitor()` calls
`plan_tp_revision` and returns through `merge_verdict` (a bare `{"tp": …}`
literal no longer counts), and the account's own path — per prop platform, not
one global prop state — forwards it.

**What this does NOT change.** The two execution gates are unchanged (§ Mode
Mutation Contract); the doctrine decides what a bracket must *carry*, not
whether a leg *runs*. Flipping any leg's `tp_r`, adding a `tp` producer to a
monitor, or wiring the prop TP amend remains Tier-3 / Tier-2 work under the
usual evidence standard — this section makes the gap measurable, it does not
license closing it without a record.


## Active management — any evidence-backed move of either bracket (operator directive 2026-10-28, binding)

The operator, verbatim, 2026-10-28 (~21:00Z, relayed by the Manager Session; row `ROADMAP-PRIORITIES-AM-PRINCIPLE`):

> *"active management isn't only tightening - it can be any movement in either bracket triggered by developments in the live market data"*
>
> *"SL tightening is just one lever"*
>
> *"I'll settle for a conservative production ML that will mostly recommend holding outside of edge cases"* (~21:05Z)

And on where it belongs (~21:10Z): *"It shouldn't just be in the manager sessions ... it should be in the design of the roadmap"*.
This section is the design statement; the TP doctrine above is the floor it stands on (clauses 1–3: a real, live TP).

**Directed actions are not reviewer advice** (2026-10-29, TRADE-ACTION-FAST-PATH, operator verbatim *"the action needs to be
immediate"*): a trade action the operator directs (or the manager relays, carrying the operator's verbatim quote) is the operator's
own act, so clause 4's advice-only rule does not gate it; it is refused without that quote, rides `directed/actions` → the VM watcher
→ `live_review_apply.run()` (each account's own RiskManager, venue read-back) and is graded like any other (`src/runtime/directed_actions.py`).

**No count cap on management** (operator 2026-10-29, verbatim *"What's the point of having active management and then
specifically limiting how active that management can be? When was a cap even approved?"*; row `REMOVE-PER-BAR-CAP`): no path
limits how many in-trade actions a package or account may take per bar or per time window. The duplicate guard is idempotency per
`review_id` / directed record id (`live_review_intent.R_DUPLICATE`). Every other guard stands (both brackets, tighten-only where it
applies, the TP doctrine, the fresh-entry check on a widen or add, mechanics match, `could_not_look` never applies, each account's
own RiskManager). Guard: `scripts/ci/check_no_action_rate_cap.py`.

### The four clauses

1. **The action space is the whole bracket, not the stop.** It covers:
   - on the SL: **tighten**, **widen**, and **move to structure** (a swing, FVG or level);
   - on the TP: **extend**, **pull in**, and **revise** (re-estimate the prediction);
   - on the position: a **partial close** or a **full close**;
   - and **hold**, which is a recorded decision, never the absence of one.
2. **Every action is triggered by a development in live market data.** The trigger is market structure, volatility/ATR, momentum,
   regime, a scheduled event, or a liquidity level. It is never the trade's P&L alone, and never the clock alone.
3. **Both brackets always exist.** No action removes the SL or the TP. A widen, a pull-in or a partial close leaves a live,
   predictive SL and TP on what remains (TP doctrine clause 1).
   ⚠️ **Advice-only ENDED 2026-11-14 for reviewed actions** (operator directive, manager chat ~09:25Z, relayed by Manager
   Session 2026-11-13a, verbatim *"Just turn on, like, no advice only. All those decisions should be implemented. And I should
   just get a ping when those changes are implemented based on LTR lane"*). Every in-trade class a reviewed row recommends
   (`route: recommended`) is **APPLIED** under `MD-TRADE-DESK` through the existing path (rows watcher / desk intake →
   `live_review_dispatch.py` → `live_review_apply.py` → each account's own `RiskManager.approve_amend` / `approve_action` →
   venue read-back), with **one trade-update ping per applied leg** (mandate + review_id). `live_review_rows.ADVICE_ONLY_ACTIONS`
   and `MD-TRADE-DESK.functions.in_trade.advice_only` are both empty. Clause 4 below no longer gates execution; it remains the
   per-class grading and reporting rule, and putting a class back is one line in each list. Gates this adds or changes: removes
   the advice-only gate; adds none.
4. **Each action class graduates on its OWN test, under a RISK-ADJUSTED rule** (operator decision 2026-10-29, below). An action
   class is advice-only until a test registered before the run, net of the full cost stack, passes for that class under
   **`RULE-AM-RISK-ADJUSTED-V1`**. Then it may be executed, through the usual Tier-3 / mandate path. One class failing says nothing
   about another: each is judged on its own merits. **The measurement of record is a book-level $ simulation per account at its
   real size**, using the production position sizer and risk caps: concurrency, per-account caps, and `daily_dd_switch` where it is
   armed. That counts three book effects a per-trade R test cannot see: freed risk budget admitting trades the caps would refuse,
   compounding under %-of-equity sizing, and prop survival against daily DD limits. The class passes when, on each arm's whole book:
   - **R1 — small P&L cost.** The change in the book's **net $ and % return** gives up at most a pre-stated amount. V1 states it
     as **0.05 R per baseline trade**, with R per trade reported beside the $ and % figures as the unit.
   - **R2 — material risk cut.** It cuts the book's **max drawdown** or its **worst-5% weekly outcome**, in $ and %, by at least
     **15%** in V1.
   - **R3 — it holds across time.** A majority of calendar folds (V1: 4 of 6) each satisfy the R1 bar without making that fold's
     risk worse.
   - **R4 — it beats chance.** It beats a **matched random-intervention control** of the same class (practice principle T1) on
     both net R and the risk cut. Without a declared control, the class cannot pass.

   A class that clears R1-R4 is better than hold under the objective below, even when its mean net R is a little lower. The
   mechanical form, parameters and verdict states are in `scripts/research/am_risk_adjusted.py` (wired as
   `exit_lever_ablation.py --grade risk_adjusted`). A unit registers the rule id and any changed parameter before its run, and a
   re-grade of an older record is a reading, never a graduation. **Known limitation of V1: no harness yet simulates an
   account's book at real size with the production sizer and caps** (row `BOOK-SIM-REAL-SIZER`). Until one does, the grader's
   per-trade-R reading is a **screen** that ranks candidates, and it never graduates a class. Its % column is a per-trade
   translation (R × `risk.risk_pct`), never the book result.
   **Dated exception:** 2026-10-29 operator decision (row AM-RISK-ADJUSTED-RULE): classes passing the RULE-AM-RISK-ADJUSTED-V1
   re-grade on DESK-LIFECYCLE-S0 graduate on that record; BOOK-SIM-REAL-SIZER, when built, re-grades them and a fail there demotes
   the class back to advice-only. (That re-grade, RQ-20261029-1f39-02, passed no class.)
   **Reported with every verdict, never a pass clause** (operator 2026-10-29 ~12:40Z: *"we need to make sure we're also
   measuring R giveback and overall PNL"*). For the action, hold and the random control, per class, per account and for the
   book, the verdict reports:
   - **R giveback:** peak MFE in R minus realised net R per trade, as a mean and a p95.
   - **Overall net P&L:** in % per account and per book, net of the full cost stack.
   - **Net P&L in $:** only from the book simulation. Balances are never committed to this public repo.

### The default exit: dynamic, structure-based SL and TP (operator, 2026-11-01)

**Gates this adds or changes: none.** The two execution gates, `RULE-AM-RISK-ADJUSTED-V1` and every Tier-3 merge requirement are untouched.

The operator, verbatim, 2026-11-01 ~23:00Z (relayed by Manager Session 2026-11-01a; row `STRUCTURE-EXITS-DEFAULT`):

> *"In general, dynamic structure based sls and tps should be the default for all strategies and mls, until something else is proven better."*

**The rule.** A dynamic SL and TP anchored on market structure (confirmed swing highs/lows, FVG edges, liquidity levels), moving with
structure as the trade develops, is the **default exit for every strategy and every ML**, until a leg's own net-of-cost evidence proves
another exit better. The default sets two things only: **what we TEST FIRST** for a leg, and **what an untested leg is moved TOWARD**.
It is not a live change. Applying it to a leg is leg by leg: a pre-registered test, then a Tier-3 merge (a stop or TP geometry change on
a live leg is strategy logic). Until that merge a leg keeps its declared exit. A leg that has no structure-exit test registered is an
untested leg, and its exit is a debt to test, listed in the scope memo `docs/research/structure-exits-default-scope-2026-11-01.md`.

**How it composes with the clauses above (flagged, not resolved):**
- Clause 4 says an in-trade action class stays advice-only until it passes `RULE-AM-RISK-ADJUSTED-V1`, and the 2026-10-29 re-grade passed no
  class. The default does not override that: a structure exit that MOVES a bracket in-trade is still graded by clause 4 before it
  executes. What the default changes is the priority and the baseline-to-beat's direction (structure first), not the bar. **Operator, if you
  intended "default" to also lower clause 4's bar for the structure class, say so; this text does not.**
- TP doctrine clause 1 requires a real predictive TP; a structure TP (the next opposing liquidity level) is such a TP, and clause 3 (trail
  as profit exit does not exempt a leg) is unchanged.
- An **entry-time** structure SL/TP (initial bracket placed at structure) is entry geometry, a Tier-3 param change by the usual path, not
  an in-trade class.

### The rule's record and the objective it serves (operator, 2026-10-29)

The operator, verbatim, 2026-10-29 ~06:25Z (popup answer, relayed by Manager Session 2026-10-29c; row `AM-RISK-ADJUSTED-RULE`):

> *"Small R cost for big risk cut (Recommended)"* — the option shown: *"Passes if it gives up at most a set amount of R per trade
> (I'd propose 0.05R, fixed before the run) while cutting the book's max drawdown or worst 5% of outcomes materially (e.g. 15%+). <!-- population-ok: verbatim operator quote stating the rule's own pre-registered thresholds, not a measurement -->
> Must hold across time periods and beat a random-intervention control, measured on the whole book."*
>
> *"if we've gotten to a place where we can still find ourselves getting reward while zeroing out the risk of the trade, then that
> seems to me like it's a better trading decision overall than to keep on time and time again just giving back all of the gains."*

And on the objective, ~06:35Z: *"This is an issue of metrics, not an issue of the trade itself ... If nothing else, reducing risk is
always the second most important thing. So if everything else is even, then reducing risk is the right decision to make. And
reducing lots of risk for a small cost in R is also the right decision to make ... the long-term P&L isn't just one trade. It's our
ability to manage risk over time."*

And, sharpening it, ~07:10Z: *"We've been measuring R, which is a good measure, and we need to continue that. But the main goal
isn't most R as much as it's most overall P&L, right? We need to measure P&L and percentage on an absolute numbers because we're
working with small accounts and different accounts of different sizes. But the what we care about is return, not necessarily just
return for risk. We do care about R, which is why we also want to reduce risk when reducing risk will have a small impact on reward.
But what we care about here is the overall amount of money that we make, not the overall amount of money we make necessarily in
relation to the amount of risk that was taken."*

And on how it is measured, ~07:20Z: *"if we're optimizing for R, then that also matters how much risk we're taking. But like,
this is why banking makes sense, because it might not be the best R trade-off, but it will make the most money overall and for
each trade."* At fixed risk per trade, $ = R × risk. Banking can make more money overall only through the book effects named in
clause 4. That is why the rule is graded on the book-level $ simulation.

**The system's trading objective, stated once here; other docs point at it.**
1. **Primary: absolute net P&L**, reported in **$ and as % return per account and per book**. The accounts are small and of
   different sizes. **R stays the per-trade unit of measure.**
2. **Risk reduction is the tie-breaker.** When net P&L is even, the lower-risk choice wins. A large risk cut **for a small,
   pre-stated cost in net P&L** also wins.
3. **Risk-adjusted ratios (Sharpe, return / drawdown) are NOT the objective.** They may be reported, but no rule ranks on them.

`RULE-AM-RISK-ADJUSTED-V1` is this objective's form for in-trade action classes. Its cost leg (R1) is net P&L given up, in R per
trade, and the verdict also reports it as % return per account, from each account's `risk.risk_pct`. It is never a ratio. Other decision rules that grade on mean net R alone are being audited against it
(row `RISK-OBJECTIVE-AUDIT`). Each change to one of them is its own Tier-3 proposal.
   **The one exception is per package and the operator's own act** (2026-10-29, MD-LTR-ADA-AUTO, verbatim *"I want to put a
   standing mandate for ltr lanes recommendations on this trade to be applied automatically"*; popups "Every action", "VM applies
   it directly"): a granted `kind: ltr_auto_apply` entry in `config/mandates.yaml` lets the VM execute the reviewer's call on the
   ONE `order_package_id` it names, every class, bounded by clause 3, a widen never beyond −1R, a review_id applied at most once (no per-bar action cap [removed 2026-10-29, operator, row REMOVE-PER-BAR-CAP]),
   venue read-back and one ping per action (`src/runtime/ltr_auto_mandate.py`). It graduates no class; every other package stays
   advice-only, and the calls it executes are graded like any other.

### What the evidence says today (re-read, never quote forward)

**No action class passes `RULE-AM-RISK-ADJUSTED-V1`'s per-trade-R screen on any landed record.** The book-level $ measurement
does not exist yet. This is a re-grade of committed records, done without re-running anything. It lives at `comms/research/am_risk_adjusted/regrade-2026-10-29.json` and is a reading, not a graduation. Every
class stays advice-only. Numbers live in that record.

- **Tightening fails the new rule as it failed the old one.** DESK-LIFECYCLE-S0 (#20967): Claude's whole-trade management costs far
  more than the R1 bar on both entry sources. The R-armed and predictor-gated tight trails (RQ-20261024-f08c-01, -9a7e-01) cut the
  book's drawdown too little, and the gated arm cut less than its own matched random control. LTR-TIGHTEN-OPTIMIZE (#21003) holds
  aggregates only: some rules clear R1 and the drawdown bar on its test split, and none do on its fresh split.
- **The desk corpus, one class at a time** (RQ-20261029-1f39-02, operator decision 2026-10-29 ~12:40Z "Re-grade, then
  auto-unlock"): Claude's recorded calls on the DESK-LIFECYCLE-S0 corpus were replayed one class at a time, against hold and 100
  matched random draws of that class, on both entry sources. **No class passes.**
  - **Tightening** cuts the worst-5% weekly outcome by about a fifth to a third, but costs far more than R1 allows.
  - **TP moves, partials and closes** cost little but barely move the drawdown.
  - **Widen** never acted.

  So no class is unlocked. Record: `comms/research/RQ-20261029-1f39-02/local-26c2a269/verdict.json`.
- **Partial close at +2R** (RQ-20261022-b7e1-08) cuts neither drawdown nor the worst-5% outcome on `ada_pullback_2h`.
- **The break-even stop comes closest.** On `trend_donchian_eth` (RQ-20261026-ed1c-17), arming break-even at a peak of +0.75 or
  +1.0 R gains R and cuts the book's max drawdown by about a fifth. It holds in only half the folds and had no random control, so
  it does not pass. Its test on the real-money legs is registered as RQ-20261029-1f39-01, blocked on the random-control build (row
  `HARNESS-BE-RANDOM-CONTROL`) and the book-level $ simulator (row `BOOK-SIM-REAL-SIZER`).
- **Widen, move-to-structure, and TP extend / pull-in / revise are UNTESTED as action classes.** Programme 01
  (`docs/research/programmes/01-ACTIVE-TRADE-MANAGEMENT.md`, question Q15) holds their ladders, now graded under this rule.

### What production looks like

A **conservative production model** that recommends **hold** almost all the time, and acts only in the edge cases its graduated
classes cover. A model that seldom acts is the expected shape, not a failure. Every real-money strategy carries the basic
active-management **mechanics** (the live review, the apply path, readback, records) as a standard, whether or not any class
has yet graduated (roadmap milestone `L-AM-STANDARD`).

**What this does NOT change.** The two execution gates are unchanged, and so is the TP doctrine. Moving any leg from advice-only
to executed is still Tier-3 / mandate work on a committed evidence record. This section names the action space, the objective and
the graduation rule; it does not license an action class. The live in-trade procedure is `.claude/skills/live-trade-review/SKILL.md`,
and exit design is `.claude/skills/exit-refinement/SKILL.md`.

**No tighten floor (operator 2026-12-03 ~10:12Z, verbatim: *"there definitely shouldn't be any restrictions on how much tightening a review lane can do if it thinks that that's the right call to make. Ultimately, once we're in a trade, what mostly matters is making sure we're not losing money"* and *"I'm always more in favor of banking."*).** The live-review `min_buffer_atr` noise floor (a review stop sat at least 1 x ATR beyond the mark) is OFF: the VM config overlay holds `1e-06`, and `min_buffer_atr: 0` now reads as "no floor" in code (`live_review_intent.min_buffer_atr_from`; it used to read as the 1.0 default; row `LTR-MIN-BUFFER-ZERO-MEANS-NONE`). Tighten-only, both brackets always, and an account's own `risk.live_review_min_buffer_atr` still apply. Gates this adds or changes: none (one removed).

## Prop ticket flow — one state machine per executor type (operator directive 2026-10-07, binding)

The operator's words (2026-10-07, verbatim):

> "In general, if a ticket expires and I haven't logged a trade, the system
> should assume that the trade wasnt placed and the ticket should be kept
> alive. And the prop accounts should have their own separate flow that isn't
> contaminated by the telegram channels activity."

**Why this exists (MEASURED, 2026-10-07).** velotrade_1's first live signal
(ETH short, 01:59Z) waited on its entry band for all 12 executor ticks. At
expiry the trader's Telegram prompter flipped it to `expiry_prompted`. That
state waits for a human answer, but nobody places tickets on a REST account.
The reticket guard counted it as outstanding for `valid_until` + 24 h, so it
suppressed the next four ETH-short signals for 17 h.

**Every prop account has one executor type.** It is read from
`config/prop_platforms.yaml` by `src.prop.platform.ticket_flow()`:

| type | which accounts | who places the order | how a fill is learned |
|---|---|---|---|
| `rest` | `accounts.<id>.platform` in `API_PLATFORMS` (today: velotrade_1) | the VM executor (`src/prop/prop_executor.py`) over REST | the executor's own read-back → `POST /api/bot/prop/report` |
| `phone` | `phone_accounts.<id>` (today: breakout_2) | the app on the operator's phone (`src/prop/phone_executor.py`) | the phone's read-back → `phone/report` |
| `browser` | `accounts.<id>.ticket_flow: browser` (today: tradeify_1) | the VM browser executor (`prop_executor` over the dxtrade adapter) | the executor's read-back → `POST /api/bot/prop/report` |
| `manual` | `accounts.<id>.ticket_flow: manual` (today: breakout_1, which has no live executor) | a human at the terminal | the human's report: Telegram button or pasted report |

`rest`, `phone` and `browser` are the **machine** types. A REST platform is
always `rest` and a `phone_accounts` entry always `phone`. A browser-terminal
account must declare `ticket_flow`, because whether its executor places the
tickets is VM state (`PROP_EXECUTOR_MODE_<ACCOUNT>`) that git cannot see.
`test_every_prop_account_declares_its_ticket_flow` fails on any
`exchange: breakout` account in `config/accounts.yaml` with no declared flow,
so no account lands in `manual` by omission. At runtime an undeclared account,
or an unreadable file, reads as `manual`. That fallback is safe, because no
state in the `manual` flow blocks a re-ticket once the ticket's validity has
passed.

tradeify_1 is `browser` on MEASURED evidence: every `ict-prop-executor@tradeify_1`
tick logged `env_mode: live` until its feed tripped at 2026-10-06 18:27:45Z
(rc=4 feasibility stop, never retried). While that trip held, its tickets were
notify-only and expired unplaced; a human placing one reports it by pasting the
fill with its ticket id. The trip latch itself is gone (NO-HALT, operator
directive 2026-10-09, PI-20261009-72XUJX8U-0002): the feed now retries on a
capped backoff (`<feed dir>/backoff`, one red flag, one recovery notice) and
the executor tick no longer skips because of the feed's state.

### The rules

1. **Expiry with no logged fill is TERMINAL "not placed", on every path.**
   A ticket that reaches `valid_until` with no fill reported ends in
   `expired`, or on a REST account in `skipped` with reason
   `expired unplaced; last verdict …`. No path parks an expired ticket in a
   state that waits for a human.
2. **The opportunity stays alive.** An expired ticket never blocks. The next
   valid signal for the same (account, symbol, direction) is ticketed normally.
3. **The busy-symbol guard is unchanged.** It still blocks while the key has:
   - an open prop position (newest `prop_fills` row `open`/`filled`);
   - a ticket `placed` or `awaiting_report` (it may be a live position, so
     there is no time limit);
   - a phone ticket `claimed` (an attempt is in flight; the claim watchdog
     ends it within `CLAIM_TIMEOUT_S`);
   - an `emitted`, `expiry_prompted` or `invalidated_prompted` ticket whose
     validity has not passed, or cannot be read (fail-safe). The 24 h
     `STALE_PROMPT_GRACE` that kept an unanswered prompt blocking past its
     validity is retired.

   This is what keeps one account from ever having two live tickets for one
   symbol and direction.

   **One exception: SUPERSEDE of a resting entry** (operator, 2026-10-08
   ~20:03Z, verbatim "Approve as proposed (Recommended)"; pipeline item
   PI-20261008-3QRUJSYR-0001, checklist row PROP-SUPERSEDE). A new signal
   for the same (account, **strategy**, symbol, direction) whose outstanding
   ticket is `placed` is still journaled `suppressed`, but emission marks it
   `meta.supersede` (`breakout_executor._supersede_candidate`). The
   executor that placed the old entry (`prop_executor._supersede_resting`)
   acts only on its own terminal read, and only when that read shows
   nothing on the venue symbol except the old ticket's one resting order
   with its bracket. It also requires the new ticket's entry band to read
   `ok` on the live quote. Then it does four things, in order:
   1. cancels the entry (the #17158/#17167 `cancel_order` path);
   2. re-reads and confirms the order is gone with no position;
   3. reports the old ticket `skipped: superseded by <new id>`;
   4. posts `kind: supersede`, after which `prop_supersede.release`
      rebuilds the new ticket through the `prop-ticket-reissue` checks and
      `rebuild_fields` and flips it to `emitted`.

   Normal intake then takes the new ticket on the next cycle's fresh read.
   Every other case keeps the block and clicks nothing:
   - a position, either side, or a possible partial fill;
   - an open journal position;
   - an unreadable read or quote;
   - an expiry cancel already in flight;
   - another order on the symbol;
   - another strategy or direction;
   - a stale new ticket;
   - a band that is not `ok`.

   A cancel that does not remove the row releases nothing. The 2026-09-29
   rule stands: a doubled position costs more than one lost signal.
4. **Machine accounts are not driven from Telegram.** `rest`, `phone` and
   `browser` tickets never enter `expiry_prompted`, `invalidated_prompted` or
   `awaiting_report`. They get no Yes/No keyboard: not on the ticket, not at
   expiry, not on price invalidation. A `propexp:*` tap naming such a ticket
   is refused and writes nothing. Telegram only notifies for them: the ticket
   itself, fills, refusals, the executor's NOT PLACED alert and the phone
   alerts.
5. **A Telegram tap never overwrites a later state.** `propexp:n` moves a
   ticket to `expired`, and `propexp:y` moves it to `awaiting_report`, only
   from `emitted`, `expiry_prompted`, `invalidated_prompted` or `expired`. Each
   is a compare-and-set on the status read. A tap on a `filled`, `placed` or
   `closed` ticket is refused.

### The states, per type

`T` = the trader tick (`src/prop/prop_expiry_prompt.py::run_prop_expiry_prompts`, once per trader loop).

**manual**

```
emitted ──(human reports open/placed)──────────────▶ filled / placed ─▶ closed
   │ ──(human taps ❌ on the ticket)───────────────▶ expired
   │ ──(human taps ✅ on the ticket)───────────────▶ awaiting_report ─(fill)─▶ filled
   │ ──(T: price left [SL,TP]; warn + ask)─────────▶ invalidated_prompted ─┐
   └──(T: valid_until passed, no fill)─────────────▶ expired ◀────────────┘ (T, at valid_until)
                                                        │
                                       (human taps ✅ "I did place it", or pastes
                                        the fill with the ticket's id) ──▶ awaiting_report / filled
```

At expiry the trader sends one notice: "expired — recorded as NOT placed".
It carries a single ✅ "I did place it" button. The ticket is already
`expired` and blocks nothing. Legacy `expiry_prompted` rows are retired the
same way at the next tick: an unanswered prompt means not placed.

**A late fill on a manual account** is reconciled in one of two ways:
- The human taps ✅ on the expiry notice. The ticket moves `expired →
  awaiting_report` and the report prompt follows.
- The human pastes the fill with the ticket's id, which every rendered ticket
  pre-fills in its report-back block. `match_fill_to_ticket` honours an
  explicit id in any status, so `ingest_report` links the fill and advances
  the ticket to `filled`.

From then on the open `prop_fills` row is what blocks the key. A pasted fill
with no ticket id is journaled but stays unlinked, because the fallback match
never links to an `expired` ticket. The position still blocks re-tickets,
because the guard reads `prop_fills`.

**rest** (and **browser**, the same VM executor over a browser adapter)

```
emitted ──(executor: band ok, guards fit, click + read-back)──▶ filled ─▶ closed
   │ ──(executor: refused / unconfirmed)─────────────────────▶ skipped
   │ ──(executor intake, past valid_until)───────────────────▶ skipped  "expired unplaced; last verdict …"
   └──(T: still emitted at valid_until + MACHINE_EXPIRY_GRACE)─▶ expired  (the executor was off / read_only)
```

**phone**

```
emitted ──(phone claim, before valid_until)──▶ claimed ──(report open)────────▶ placed ─▶ filled / closed
   │                                              │ ──(ticket_result)──────────▶ dry_filled / refused / skipped / mismatch_flattened
   │                                              └──(no report in CLAIM_TIMEOUT_S)─▶ skipped + alert
   └──(T: still emitted at valid_until + MACHINE_EXPIRY_GRACE)──▶ expired  (never claimed)
```

`MACHINE_EXPIRY_GRACE` (30 min) gives the REST executor time to post its own
`skipped` report with its verdict first. Its timer runs every few minutes. The
trader's `expired` write is a compare-and-set on `emitted`, so it cannot
overwrite a claim, a placement or a report.

**Who makes each transition** (no other writer exists):
- the bridge (`breakout_executor.emit_prop_ticket`): `emitted` or `suppressed`;
- the trader tick (`prop_expiry_prompt`, `prop_invalidation_prompt`): the
  expiry and invalidation transitions shown above;
- the Telegram callback (`handle_expiry_callback`): manual accounts only;
- `ingest_report`: fill-driven statuses;
- the REST executor: `skipped`, through `ingest_report`;
- the phone endpoints: `claimed`, the `ticket_result` statuses, `placed`;
- the `prop-ticket-expire` system-action: a REST-only operator escape hatch.
- the `prop-ticket-reissue` system-action (PROP-REISSUE, 2026-10-08): ONE
  `suppressed -> emitted`, only once the ticket that blocked it is terminal,
  rebuilt with the bridge's own sizing so the executor's intake still decides.

**Observation that closes it:** the next ticket on velotrade_1 or breakout_2
that expires unplaced reaches a terminal status, gets no Yes/No prompt, and
does not suppress the next signal for the same key.



**tradeify_1 instrument specs and how to read them (TRADEIFY-INSTR-SPECS, 2026-10-15).** The terminal has only Watchlist and Positions widgets, so the info-panel probe (`instrument-info-*`) cannot open and `link-state-dump` reads no rows. Two read-only paths exist instead: `breakout-login-check` mode `quote-spread` (`DXtradeAdapter.quote_spread` over the executor's own `read_quote`: spread in bps of mid, no click, no account figure) and `velotrade-api-probe` with `account: tradeify_1` (REST login, account-scoped instrument rows: `marginRate`, min order and step, trading hours; GETs retry on 429). The REST row carries no swap or commission field, so those stay firm-declared and unconfirmed. Measured values and run links: `docs/research/tradeify-platforms-2026-10-15.md` § 2c. The watchlist now also holds SILVER/USD, XYZ100/USD, SP500/USD and USOIL/USD (watchlist only; no roster or order path references them).

### One direction per (account, symbol) across legs (manager 2026-11-09 04:07Z)

> Gates this adds or changes: one ticket-emission block, directed by the manager after an incident; nothing else. `breakout_executor.emit_prop_ticket` refuses to ticket
> the OPPOSITE side of a symbol that ANOTHER leg holds on the same prop account: an open position (`prop_fills`) or a live outstanding ticket (`placed` / `awaiting_report` /
> `claimed`, or `emitted` while valid). The row is journaled `suppressed` with `opposite_direction_blocked — <why>` and nothing is pushed. A same-leg reversal is not blocked. An
> unreadable journal blocks that one entry (named `opposite_check_unreadable`) and the next tick retries; nothing halts.

Why: 2026-11-09 04:02Z `ml_entry` fired a SOL LONG against open trend SOL SHORTs on breakout_2, tradeify_1 and velotrade_1. The phone filled the buy form and only the read-back
`cushion_unknown` gate stopped it; the REST executor accounts were stopped by their own terminal "one bracket per symbol" check. The older reticket guard keys on the SAME direction only.
On a netting venue a buy against the short flips the position; on a hedging venue it opens a hedge, which Tradeify forbids. Code: `_opposite_direction_block_reason` in
`src/prop/breakout_executor.py`; tests: `tests/test_prop_opposite_direction_block.py`.

**Claim-time re-check (phone accounts, manager 2026-11-09):** `phone_executor.claim_next` runs the same check just before it claims an entry ticket, because a phone ticket is claimed minutes after emission and a position another leg holds can open in between (other still-`emitted` tickets are ignored there). A blocked ticket becomes terminal `refused` with `meta.claim_block`, and is never re-offered; an unreadable journal only DEFERS the claim (the ticket stays `emitted` and is retried while valid). Server-side, so no APK change. Tests: `tests/test_phone_claim_opposite_block.py`.


## Operator Communication Pipeline

The flow is repo-driven and auditable.

### Flow
1. Claude writes a structured request artifact in `comms/requests/`.
2. The VM pulls (`ict-git-sync.timer`, default 5min interval).
3. The Telegram bot detects pending requests and sends them.
4. Operator answers in Telegram (button, "Other" + text, or free text).
5. Bot writes the answer back, sets `status` to
   `answered` / `partially_answered`, and commits.
6. The VM pushes; Claude reads on the next sync.

### Required properties
- isolated from trading logic (no `src/runtime/` or `src/units/` code
  imports `src.comms`),
- atomic file writes (tmp + rename),
- idempotent and safe on restart,
- resistant to duplicate sends,
- resilient to malformed files (unknown `schema_version` is rejected),
- documented for a non-technical operator
  ([`comms/README.md`](../comms/README.md)).

### State model
Statuses: `pending`, `sent`, `partially_answered`, `answered`,
`acknowledged`, `expired`, `cancelled`. Stuck-request alert and
final pre-expiry alert (M1 P1-B) prevent silent expiry.

### Telegram channels

Outbound Telegram is split into **three channels**, each a separate bot chat
(operator spec 2026-10-09, row `TELEGRAM-CHANNELS`):

| Channel | Bot process that polls it | Carries |
|---|---|---|
| `trades` | `ict-claude-bridge` | trade opened / closed / updated for all accounts; the periodic performance snapshot. No prop ticket prompts (retired 2026-10-09) |
| `system` | `ict-telegram-bot` | the periodic health check, restarts, alerts, no-halt red flags |
| `manager` | `ict-claude-decision-bot` | the periodic manager update, PR merges, decisions taken under authority, questions for the operator |

* **Routing.** `src/runtime/telegram_channels.py` holds the ONE table, event kind
  to channel. An unknown kind routes to `system`; an undeliverable channel falls
  back to `system`; a send that raises on another channel is retried once on
  `system`. `tests/test_telegram_channels.py` fails when a file that sends is not
  in the table. Alert-class kinds (`UNMUTABLE`) can never be muted.
* **Splitting.** `src/runtime/telegram_split.py` splits any message over the
  4096-character cap on block boundaries and delivers the parts in order; a
  non-retryable 4xx is counted and, after `MAX_CLIENT_ERRORS`, moved aside with
  one red flag on `system` instead of being retried forever.
* **Settings.** `src/runtime/telegram_settings.py` is the one store
  (`runtime_state/telegram_settings.json`: `muted`, per-update `cadence`,
  `last_sent`, `updated_at`/`updated_by`) and the one cadence gate (`is_due`);
  `src/bot/notification_settings_menu.py` is the one `/settings` menu mounted in
  all three bots. Defaults are today's behaviour (nothing muted, hourly); an
  absent or unreadable store reads as the defaults. The store is readable
  through `GET /api/diag/log_file?name=telegram_settings`, and the `system`
  health check lists any non-default cadence or mute with who changed it last,
  so a slowed or silenced update is visible without reading the file.
* **Builders.** Manager update: `scripts/ops/work_digest_now.py`
  (`ict-work-digest.timer`) composes a needs-you section (only when there is an
  ask), the research queue (`scripts/ops/research_digest.py`) and the work section
  (`scripts/ops/work_section.py`: blocked, didn't work, in flight / next, then
  shipped and verified, the last two capped at five lines so the 4096 trim cannot
  cut a blocker). Trades snapshot: `src/runtime/trades_snapshot.py`. System health:
  `render_system_health` in `src/runtime/hourly_report.py`.

## Deployment and Sync Pipeline

### Flow
1. Changes merge to `main` on `benbaichmankass/ict-trading-bot`.
2. `ict-git-sync.service` (triggered by `ict-git-sync.timer`, every
   5 min) pulls into `/home/ubuntu/ict-trading-bot` (the working tree).
3. `/opt/ict-trading-bot` is a symlink to the working tree, created by
   `scripts/deploy_diag.sh` on first run.
4. Services reload as designed
   (`ict-trader-live`, `ict-web-api`, `ict-telegram-bot`).
5. Logs in `runtime_logs/` and journalctl confirm whether the update
   applied cleanly.
6. Operator-driven actions go through
   `.github/workflows/system-actions.yml`
   (allowlisted: `status-check`, `pull-latest-logs`, `pull-and-deploy`,
   `restart-bot-service`, `reboot-vm`, `set-account-mode`, plus
   env-toggle and tunnel actions; full list in
   [`claude/system-actions.md`](claude/system-actions.md)).

### Components
| Concern | File |
|---|---|
| Canonical branch | `main` |
| Sync service | `deploy/ict-git-sync.service` |
| Sync timer | `deploy/ict-git-sync.timer` (every 5 min) |
| Trader service | `deploy/ict-trader-live.service` |
| Web API service | `deploy/ict-web-api.service` |
| Telegram bot service | `deploy/ict-telegram-bot.service` |
| Heartbeat timer | `deploy/ict-heartbeat.{service,timer}` — **RETIRED 2026-07-08** (was the once-daily 13:00 UTC operator digest; superseded by the hourly snapshot + consolidated prop pulse; installer disables it, files kept inert) |
| Liveness watchdog | `deploy/ict-liveness-watchdog.{service,timer}` — per-minute dead-man switch on `heartbeat.txt` mtime; alerts within 5 min and autoheals trader after 8 min stall (PRs #950/#956). Runbook: `docs/runbooks/liveness-watchdog.md`. Restarts only; does not change account mode. |
| Hourly snapshot | `deploy/ict-hourly-snapshot.{service,timer}` |
| Smoke once | `deploy/ict-smoke-once.service` |
| Claude bridge | `deploy/ict-claude-bridge.service` |
| Claude decision bot | `deploy/ict-claude-decision-bot.service` — POLLS the DEDICATED Claude bot (`TELEGRAM_CLAUDE_BOT_SECRET`) and registers the `wdec` `CallbackQueryHandler`, which is what makes a work-decision BUTTON answerable rather than merely delivered. ⚠️ **NOT the same bot as `ict-claude-bridge` above**, whose name is historical — that one polls the **PROP** token (and `TELEGRAM_CLAUDE_BOT_TOKEN` drives the prop bot despite its name). Its own unit rather than a second `Application` inside `ict-telegram-bot` because `run_polling()` owns an event loop and two do not compose, and one process is one event loop — a stall in the decision channel would otherwise become a stall in the operator's kill switch. A missing token exits `EX_CONFIG` (78) and `RestartPreventExitStatus` stops it in a visible `failed` state instead of crash-looping. |
| Env-check | `deploy/ict-env-check.service` |
| Web API watchdog | `deploy/ict-web-api-watchdog.{service,timer}` — restarts `ict-web-api.service` when the FastAPI surface is unreachable |
| IB Gateway (isolated VM) | `deploy/ict-ib-gateway-reset.{service,timer}` — headless IB Gateway (Docker + socat) now runs on its **own dedicated Ampere VM** (`ict-ib-gateway`, `10.0.0.251`), off the live trader's micro (gateway-isolation, Plan B, 2026-06-10). Recovery is one deterministic daily `docker restart` (**06:05 UTC**, retimed 2026-07-02 from 05:30 — the earlier time was inside IBKR's own ~03:45–05:45 UTC reset window and raced the outage it existed to fix, BL-20260623-002; gated to the gateway VM by `ConditionPathExists=/etc/ict/ib-gateway-docker.env`), **plus** the reactive ~5-min `ict-ib-gateway-watchdog.{service,timer}` (re-armed 2026-06-22, catches a mid-day wedge the daily reset alone would miss; carries `--suppress-window-utc 03:45-05:45` so it never restarts inside IBKR's own reset window either). The trader-side connect breaker (`IB_PROBE_TIMEOUT_S`/`IB_BREAKER_COOLDOWN_S`) keeps a gateway/network blip off the BTCUSDT loop. Runbook: `docs/runbooks/ib-integration.md` § "Gateway isolation redesign" |
| Health snapshot | `deploy/ict-health-snapshot.{service,timer}` — cron health-check report consumed by `/health-review` |
| Insights generators (M13) | `deploy/ict-insights-generator.{service,timer}` (fast, 15 min) + `deploy/ict-insights-generator-strategies.{service,timer}` (slow, 60 min) — AI-Analyst cache writers behind `/api/bot/insights/*` |
| Shadow-log rotation | `deploy/ict-shadow-log-rotate.{service,timer}` — size/age rotation of `shadow_predictions.jsonl` |
| Claude VM runner | `deploy/claude-vm-runner@.service` — self-hosted-runner wiring for VM-side workflows |
| Deploy script | `scripts/deploy_diag.sh`, `scripts/deploy_pull_restart.sh` |
| VM bootstrap | `scripts/vm_bootstrap.sh` |
| Web API restart wrapper | `scripts/ops/restart_web_api.sh` |
| Mode-flip wrapper | `scripts/ops/set_account_mode.sh` (PR #978, 2026-05-12) |

Rollback / recovery steps and the live-trading deploy procedure live in
[`DEPLOYMENT_LIVE_TRADING.md`](../DEPLOYMENT_LIVE_TRADING.md) and
[`docs/claude/deployment-ops.md`](claude/deployment-ops.md).

## Data Persistence Model (canonical store)

Adopted S-PERSIST-CANON (2026-05-23). Every piece of data the system
produces — on the LIVE trader VM and the TRAINER VM — is persisted into
one central, canonical store that is browsable from the dashboard's
**Data Explorer**. The store is federated across two SQLite files on the
OCI block volume (`/data/bot-data`):

| DB | Producer | Tables | Path resolver |
|---|---|---|---|
| `trade_journal.db` | LIVE trader | `trades`, `order_packages`, `signals` (dual-write, gated by `SIGNAL_DUAL_WRITE_DISABLED`), `backtest_results` (on-demand `/test` runs only), `daily_risk_state`, `strategy_versions` | `src.utils.paths.trade_journal_db_path()` (Python) / `scripts/ops/_lib.sh::runtime_db_path` (shell) |
| `trainer_store.db` | TRAINER (ingested) | `training_cycle`, `dataset_builds`, `db_pulls`, `model_registry`, `experiment_runs`, `backtest_sweeps` | `src.utils.paths.trainer_store_db_path()` |

**Single canonical DB-path resolver.** Both DB paths resolve env-first
(`TRADE_JOURNAL_DB` / `TRAINER_STORE_DB`) → `$DATA_DIR/<file>` →
repo-root, and are **never** a CWD-relative basename. The historical
`os.environ.get("TRADE_JOURNAL_DB") or "trade_journal.db"` idiom resolved
relative to each process's working directory, so any process that started
without the systemd env wrote a fresh DB under its CWD — that is how the
stray duplicate journals appeared on the live VM
(`/home/ubuntu/ict-trading-bot/trade_journal.db`, `…/src/bot/…`). The
`canonical-db-resolver` CI guard (`scripts/check_canonical_db_resolver.py`)
forbids both the CWD-relative fallback and inline `TRADE_JOURNAL_DB`
env-reads outside the resolver, in both shell wrappers and Python.

**Trainer data flow.** The trainer VM rsyncs its JSONL/JSON telemetry
into `runtime_logs/trainer_mirror/` on the live VM
(`scripts/ops/publish_trainer_mirror.sh`). `src/units/db/trainer_store.py`
ingests that mirror into `trainer_store.db` — an idempotent full rebuild,
lazily triggered (mtime-gated) on each Data Explorer read, so the sidecar
is always fresh without a dedicated timer. The sidecar is read-mostly and
deliberately separate from `trade_journal.db` so ingest never contends
with the 24/7 trader. The pre-existing file-based endpoints
(`/api/bot/ml/*`, `/api/bot/backtests/sweeps`) remain; the sidecar makes
the same data SQL-queryable in one place.

**`daily_risk_state` is self-healing.** `RiskManager` rebuilds today's
per-account `daily_pnl` (summed from `trades`) and equity high (from
`runtime_logs/balance_snapshots.json`) on init and on every gate check,
then persists. Before this, `record_trade_result()`/`update_equity()` had
no runtime callers, so the table stayed empty and the daily-loss /
max-drawdown caps reset to 0 on every restart (and never accumulated).
See [`CLAUDE.md`](../CLAUDE.md) § Canonical persistence model.

## GitHub Actions and Automation Layer

GitHub Actions are part of the architecture, not a side note.
The canonical reference is
[`docs/github-actions-workflows.md`](github-actions-workflows.md). It
catalogues every workflow under `.github/workflows/` with trigger,
purpose, secrets, outputs, and the rules for when Claude may modify it.

Current workflows include CI guards. ⚠️ **There are THREE required
contexts, not nine, and most guard names are not workflow files** (corrected
2026-08-21 — this paragraph asserted both, and both were stale in the dangerous
direction). `REQUIRED_CONTEXTS` in `branch-protection-sync.yml` is
`["pytest-collect","pytest-run","guards"]`; **read it there, never here.**

The ~49 static guards (`ruff-lint`, `secret-scan`, `dry-run-guard`,
`env-gate-guard`, `silent-empty-guard`, `canonical-config-loaders`,
`canonical-db-resolver`, `strategy-coverage-guard`, `new-table-wiring-guard`,
`workflow-catalog`, …) are **ids in `scripts/ci/run_guards.py`'s registry**,
all executed by the single `guards.yml` job — consolidated from ~29 separate
workflows by BL-20260806-CI-FANOUT-AMPLIFIES-ACTIONS-OUTAGES. Naming them with
a `.yml` suffix points at files that do not exist; `docs/github-actions-workflows.md`
carried the same confusion until 2026-08-21 and is now guarded against it in
both directions by `workflow-catalog`.

**A guard being outside `REQUIRED_CONTEXTS` no longer means it does not gate.**
`layer-guard`/import-linter (M0a/M0b platform-layering enforcement — see
`ROADMAP_MACRO.md § 1`) was described here as *"NOT yet a required check"*;
since the consolidation it carries no `allow_fail`, so a broken contract fails
the `guards` job, which **is** required — it gates `main` today. Advisory now
means a guard whose own script always exits 0 (`arch-doc-guard`) or one
declared `allow_fail`, not one merely absent from the required list. VM ops
(`system-actions`, `vm-diag-snapshot`,
`vm-web-api-recover`, `vm-net-diag`, `vm-net-fix`, `vm-cloud-fix`),
training (`training-run`, `training-rerun-5m`, `hf-cron`),
inventory/labels (`repo-inventory`, `bootstrap-labels`,
`branch-protection-sync`), and the autonomous follow-on driver
(`continue-work`).

## Repo Responsibility Map

| Area | Path | Notes |
|---|---|---|
| Runtime pipeline | `src/runtime/` | `pipeline.py`, `orders.py`, `validation.py`, `health.py`, `heartbeat.py`, `outcomes.py` |
| Strategies | `src/units/strategies/` | Strategy modules; wired via `config/strategies.yaml`. Two ISOLATED (non-`multi_account_execute`) sleeves live here: `pairs_executor.py`/`pairs_engine.py`/`pairs_sizing.py`/`pairs_venue.py` (M22 2-leg pairs; `pairs_venue.py` is the SESSION-venue adapter for Alpaca equity pairs) and `macro_thesis/` (M28 macro/value thesis former — observe-only tick hook, no order path, import-linter-locked out of Execution). |
| Macro/value + sys-dynamics | `src/units/strategies/macro_thesis/`, `src/sysdyn/` | M28/M29 (NEW 2026-07): thesis former + valuation/event stores + FRED adapter + P4 thesis backtest (`macro_thesis/`); pure system-dynamics engine (`sysdyn/`, not yet tick-wired). Config `config/macro_*.yaml`; file-backed JSONL stores; import-linter-locked out of the order path. |
| Strategy registry | `src/strategy_registry.py` | Single source of truth for which strategies exist |
| Account / risk | `src/units/accounts/` | `risk.py`, `prop_risk.py`, `execute.py`, broker clients (`ib_client.py`/`alpaca_client.py`/`oanda_client.py`), `ib_instruments.py`, `__init__.py` (`load_accounts`). After the safeguards PR follow-on, `_DRY_RUN_OVERRIDES` and `set_account_dry_run()` are deleted; `_resolve_mode()` reads YAML directly. |
| Prop accounts | `src/prop/` | Breakout manual-bridge — `breakout_executor.py` (Telegram-ping prop executor), `account_rulesets.py`, `multi_account_ticket.py`, `montecarlo.py`, `prop_journal.py`, `prop_report.py`; **phone executor** (`phone_executor.py`, 2026-10-05): a prop account declared under `config/prop_platforms.yaml::phone_accounts` is driven by an app on the operator's phone (`tools/phone-executor/`) that claims its tickets over `POST /api/bot/prop/phone/*` with a per-device token (fingerprints in `config/prop_phone_devices.yaml`) — a second consumer of the same ticket/report contract, no change to `multi_account_execute` |
| Exchange connectors | `src/exchange/` | Bybit, Binance, IB market data (`ib_connector.py`) |
| ICT detection | `src/ict_detection/` | Reusable signal-detection components |
| News layer | `src/news/` | `news_pipeline.py` |
| Bot / comms code | `src/bot/`, `src/comms/` | Telegram handlers, comms store, schemas |
| Web API | `src/web/api/` | FastAPI app + routers; runtime status writer at `src/web/runtime_status.py` |
| Comms artifacts | `comms/` | Operator request/response artifacts and schemas |
| Config | `config/` | `accounts.yaml`, `strategies.yaml`, `units.yaml`, env templates. `accounts.yaml` `mode:` mutated only via `set-account-mode`. |
| Deploy | `deploy/` | systemd unit + timer files |
| Scripts / ops | `scripts/`, `scripts/ops/` | Deploy, diag, ops wrappers (incl. `set_account_mode.sh`) |
| Tests | `tests/` | Unit + integration |
| Docs | `docs/` | Canonical docs (this dir), claude operating notes, sprint logs |
| AI-platform doc | [`docs/architecture/ai-model-platform.md`](architecture/ai-model-platform.md) | AI-specific architecture (M9 + M10). Subordinate canonical doc; covers the model layer + deployment tiers + Oracle/HF runtime split. |
| GitHub Actions | `.github/workflows/` | All CI / VM ops / training workflows |

## AI-traders training workflow (separate from live trading)

Live trading is fully deterministic — no model is in the live
path. The AI-traders training pipeline is a **separate concern**
that produces research-only baselines under `ml/`. Operator-driven
training sessions follow the established workflow:

1. **Collect feedstock.** The autonomous `/performance-review` skill
   (split out of `/health-review` 2026-05-26) emits per-decision
   `trade_decision_grades[]` for every order package since the last
   review and persists each one — keyed by `order_package_id` — to
   [`comms/claude_strategy_scores.jsonl`](../comms/claude_strategy_scores.jsonl)
   (the durable, repo-tracked score log; supersedes the older
   `comms/claude_trade_scores.jsonl` keyed by `trade_id`, which carried
   no real rows; retired 2026-10-25). ⚠️ **These grades do NOT flow into
   `ml/` today** (corrected 2026-10-25, CJ-0 F2; this step read "flow into the
   `trade_outcomes` family and the `setup_labels` family as their primary label
   source"). MEASURED: `grep -rn "claude_strategy_scores\|claude_trade_scores" ml/`
   returns nothing, and `trade_outcomes` / `setup_labels` read the journal's
   realized outcomes. 4,127 of 4,347 rows are a deterministic rubric script,
   not Claude judgment. The path is the `claude_judgments` family
   (`ml/datasets/families/claude_judgments.py`, BUILT 2026-10-26 by CJ-2-DATASET,
   built daily by `build_trainer_datasets.sh`): live-review and desk decisions,
   point-in-time, joined to realised net R (package initial stop as the risk
   basis), exclusions counted by reason; the legacy rubric file is not ingested.
   Since 2026-10-26 (CJ-3, #20390) it also reads the **blind-then-reveal post-trade
   grade**: `comms/claude_judgments/blind_grades.jsonl` (T0: graded from a masked
   packet by `scripts/ops/blind_grade.py`, no outcome, symbol, date or absolute
   price) and `revealed_grades.jsonl` (T1 by kind, label-only). Protocol:
   `/performance-review` § "Blind-then-reveal grade". Pilot: 50 + 50 rows, Sonnet,
   MEASURED $0.0158 per trade (`comms/claude_judgments/pilot/cj3-pilot-r1/`).
   Since 2026-10-26 (CJ-7, #20434) the stores also hold the tier-A backfill: 617 blind and
   546 revealed rows in all (`comms/claude_judgments/backfill/tier-a/`). ⚠️ Journal net R is not a
   reliable label for packages whose stop is under 1 ATR (148 of 617); CJ-4 registers its
   exclusion rule before it reads any result.
   No manifest trains on it yet; `claude-judgments-guard` lints any that does.
   Design: [`docs/plans/ml-claude-distillation-DESIGN.md`](plans/ml-claude-distillation-DESIGN.md).
2. **Build datasets.** `python -m ml.datasets build <family>` writes
   versioned artifacts under `<output>/<family>/<scope>/<tf>/<version>/`
   with mandatory metadata + leakage discipline. Buildable families:
   `trade_outcomes`, `backtest_results`, `market_raw`,
   `market_features`, `setup_labels`. Family taxonomy:
   [`docs/data/dataset-taxonomy.md`](data/dataset-taxonomy.md).
3. **Train baselines.** `python -m ml train <manifest>` runs a YAML
   manifest end-to-end (split → fit → evaluate → register). Established
   manifests:
   - [`ml/configs/retired/baseline-trade-outcome-winrate.yaml`](../ml/configs/retired/baseline-trade-outcome-winrate.yaml)
     (WS5-A; per-strategy historical winrate). **Retired from the daily cycle
     2026-06-28** — an intentionally-trivial demo baseline whose `f1=0` is
     by-construction on a sub-50%-win-rate holdout; runnable ad hoc. See
     [`ml/configs/retired/README.md`](../ml/configs/retired/README.md).
   - [`ml/configs/retired/baseline-trade-outcome-global.yaml`](../ml/configs/retired/baseline-trade-outcome-global.yaml)
     (WS4-FU; global-mean sanity baseline). **Retired from the daily cycle
     2026-06-28** alongside its winrate twin (same by-construction `f1=0`).
   - [`ml/configs/baseline-regime-classifier.yaml`](../ml/configs/baseline-regime-classifier.yaml)
     (WS5-B-PART-2; 2-class range/volatile regime classifier on `market_features`).
   - [`ml/configs/baseline-setup-quality.yaml`](../ml/configs/baseline-setup-quality.yaml)
     (WS5-C; setup-quality scorer on `setup_labels`).
4. **Compare runs.** `python -m ml compare <id-a> <id-b>` surfaces
   shared-metric deltas as JSON.
5. **Promotion is decided on offline evidence — no stage step**
   (retired by the operator 2026-11-12, verbatim: *"you're going to retire the step from the ML. Everything goes through the new flow, back testing, live money, and then if it gets demoted, it soaks to still generate data while we iterate on it. That is the only acceptable flow. There is nothing in between proving edge on back testing and real money. Absolutely no steps."*). Since 2026-05-19
   every baseline manifest declares `target_deployment_stage: shadow` and
   `_DEFAULT_STAGE` is `shadow`, so a clean training run logs predictions
   (data collection; decisions unchanged). A model whose committed
   offline evidence clears `ml.promotion.gates` (oos_edge, cost_net,
   non_degenerate, offline sample_sufficiency, cross_run_stability) moves
   to `advisory` directly from `candidate` or `shadow` via
   `python -m ml promote-stage --by <name> --reason <text>`, a data-backed
   Tier-3 change (canonical § "Data-backed Tier-2/3 decisions"). Live-row
   gates are monitoring + demote triggers. A demoted model goes to
   `shadow`, soaking for data while it is iterated on. Models can be parked back at `candidate`
   via the same CLI when an operator wants them out of the shadow
   channel without retraining. (Stage ladder collapsed 7→3 on
   2026-06-16 — canonical `candidate → shadow → advisory`; legacy
   `research_only`/`backtest_approved → candidate` and
   `limited_live`/`live_approved → advisory` alias via
   `ml.manifest.canonical_stage`.)
6. **Cost-net labels and an enforced cost gate** (2026-10-28, row
   `ML-TRAINING-PRINCIPLES-GAPS`, operator Tier-2). Triple-barrier labels
   (`setup_candidates`, `exit_candidates`) are net of fee + slippage +
   funding via `src/runtime/execution_costs.py`. Every `ml train` writes
   `cost_gate.json`: the model's net R per opportunity vs the incumbent and
   take-all / take-none / matched-random on the same eval rows, plus PSR and
   a deflated Sharpe. The registry lands a failing run at `candidate`, keeps
   the incumbent's state on a failing retrain, and `promote-stage` refuses a
   failed or missing evaluation for a family with a net-R value column. The
   `shadow_soak` gate is mechanical (1–2 clean scored predictions, no
   calendar term). Revert: `config/ml_training.yaml::cost_net_labels: false`.

Training sessions MUST use these established baselines + manifests
rather than reinventing. Adding a new baseline follows the
"Adding a new family" / "Adding a new trainer" rules in
[`docs/data/dataset-taxonomy.md`](data/dataset-taxonomy.md) and
[`docs/ml/training-center.md`](ml/training-center.md).

**New strategies + the cycle (S9, 2026-05-24).** The recurring
`run_training_cycle.sh` trains every manifest in `ml/configs/` each
cycle. The `trade_outcomes` manifests are roster-agnostic —
`baseline-trade-outcome-global.yaml` is `symbol_scope: all` (all rows,
strategy ignored) and `baseline-trade-outcome-winrate.yaml` groups by
`strategy_name` — so trades from the new members (`trend_donchian`,
`fade_breakout_4h`, and `squeeze_breakout_4h` once merged) **feed the
datasets automatically with no manifest change**. No per-strategy
manifest is scoped to the new strategies yet, and none is required for
ingestion. The one **new training target** is the cross-strategy
**decider-v2 selection model** ("which signal to trust now" — the
models-in-the-loop belongs here, NOT the per-strategy entry filter,
which failed because the trend edge is exit-driven): it is research-
stage and should be added as a manifest only **once ≥2 members are
live** (until then it has insufficient multi-member feedstock). Design:
[`docs/sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md`](sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md).
The decider remains research-stage (no simulator script wired yet;
research harnesses live under `scripts/research/`).

The full AI-platform architecture (five-layer model, leakage rules,
forbidden behaviors, model registry append-only invariant) lives in
[`docs/architecture/ai-model-platform.md`](architecture/ai-model-platform.md).

### VM topology (CANONICAL — single source of truth; live→Ampere migration COMPLETE 2026-06-14)

> **This table is the single canonical VM topology.** Every other doc,
> skill, runbook, and script should LINK here rather than re-state a VM IP
> or shape. When the topology changes, update THIS table and its mirror in
> `CLAUDE.md` § "VM authority split" — nothing else should hardcode a VM IP.

The "no heavy training on the Oracle live VM" non-negotiable
([`AI-TRADERS-ROADMAP.md`](AI-TRADERS-ROADMAP.md)) is enforced by
**topology**, not just policy. The system spans **three** Ampere VMs in the
same compartment + VCN — the money box is deliberately isolated:

| VM | Shape | Role | Systemd units | Marker file |
|---|---|---|---|---|
| **Live trader** `ict-bot-arm` (`141.145.193.91`) | `VM.Standard.A1.Flex` — **2 OCPU / 12 GB, Ampere aarch64** | Deterministic trade execution; FastAPI dashboard surface (`:8001`) | `ict-trader-live.service`, `ict-web-api.service` | `data-dir-nomount.conf` drop-in (`/data/bot-data` on boot volume) |
| **Training-center** (`158.178.209.121`) | `VM.Standard.A1.Flex` 1 OCPU / 6 GB (Ampere) | Model training, dataset builds, registry writes, experiment runs | `ict-trainer.service` (disabled by default), `ict-trainer.timer` (disabled by default) | `/etc/ict-trainer-vm.role` → `training-center` |
| **IB Gateway** (`ict-ib-gateway`, private IP `10.0.0.251`) | `VM.Standard.A1.Flex` 1 OCPU / 6 GB (Ampere) | Headless IB Gateway (Docker + socat) for MES/IBKR — isolated off the money box | `ict-ib-gateway-reset.{service,timer}` (daily **06:05 UTC** `docker restart`, retimed 2026-07-02 from 05:30 — BL-20260623-002) | `/etc/ict/ib-gateway-docker.env` (gates the reset.service) |

**Ampere Always-Free budget: trainer 1 + gateway 1 + live 2 = 4 of 4 OCPUs
(6 + 6 + 12 = 24 of 24 GB) — the pool is now FULL.** The **live→Ampere
migration COMPLETED 2026-06-14** (`.github/workflows/cutover-live.yml`); the
retired x86 micro `158.178.210.252` (a *separate* AMD Always-Free allocation,
display name `ict-bot`) was **terminated 2026-06-16** and is no longer a
rollback target. The gateway was moved onto its own VM (gateway-isolation,
Plan B) because the heavy Java/Xvfb/IBC gateway sharing the old 1 GB micro
with the trader caused the 2026-06-10 CPU-wedge cascade; the trader now
reaches it across the private subnet
(`config/accounts.yaml::ib_paper.ib_host = 10.0.0.251`). Full topology +
rationale:
[`docs/runbooks/live-vm-migration-ampere.md`](runbooks/live-vm-migration-ampere.md),
[`docs/runbooks/ib-integration.md`](runbooks/ib-integration.md)
§ "Gateway isolation redesign", and `CLAUDE.md` § "VM authority split".

The training-center VM is provisioned via
[`.github/workflows/provision-training-vm.yml`](../.github/workflows/provision-training-vm.yml)
+ [`scripts/ops/provision_training_vm.py`](../scripts/ops/provision_training_vm.py).
Cloud-init bootstraps it from
[`deploy/training-vm-cloud-init.yaml`](../deploy/training-vm-cloud-init.yaml)
with the repo cloned to `/home/ubuntu/ict-trading-bot` and the
trainer systemd unit installed but **disabled** — the operator
opts in to training cycles explicitly, so the Always Free quota
isn't consumed by idle compute.

The **authority split** is documented in
[`docs/claude/trainer-vm-mode.md`](claude/trainer-vm-mode.md): trainer
VM is autonomous-Claude (provision, SSH, install, train, register,
promote up to `advisory`); live VM stays under the restrictive
contract in [`docs/claude/vm-operator-mode.md`](claude/vm-operator-mode.md).

The boundary that prevents trainer autonomy from leaking into live
**decisions** is the **stage** boundary, not the YAML wire-up
(2026-05-19 update). As of the default-flip, any model registered
at `target_deployment_stage: shadow` is auto-wired onto every
strategy's shadow channel — predictions are logged on signals
without operator approval. The cross into live influence is the move
into `advisory` (the former `limited_live`/`live_approved` tiers
collapsed into `advisory` 2026-06-16), decided on committed OFFLINE
evidence with no shadow step (operator, 2026-11-12: *"There is nothing in
between proving edge on back testing and real money. Absolutely no
steps."*) — a data-backed Tier-3 change; and the live-trader's order package is
unaffected by shadow predictions per the WS7 non-negotiable. An operator who
wants a strategy *not* to log against the auto-wired set sets
`shadow_model_ids: []` (explicit opt-out) or provides an explicit
non-empty list in `config/strategies.yaml` to pin specific models.

**Cross-VM data flow** (filed for follow-up — not yet wired):
- Live VM owns `trade_journal.db`. The training center needs
  read access for label feedstock. Options: scheduled rsync from
  live VM, or read via the `/api/diag/*` surface over HTTPS. No
  decision yet.
- Training center owns the registry-store + experiment runs.
  Promoted models flow back to the live VM via
  `git pull` + the operator's deploy workflow (existing
  `system-actions.yml::pull-and-deploy`).

**Cross-VM SSH**: both VMs accept the same `VM_SSH_KEY` (operator
chose key-reuse — same private key, simpler rotation). If the
threat model later requires isolated keys, the workflow accepts
a `TRAINER_VM_SSH_KEY` secret override.

## Evidence and Documentation Flow

Every major code change must produce or update at least one of:
- a sprint log (`docs/sprint-logs/<id>.md`),
- the roadmap (`ROADMAP.md`),
- a canonical doc (this doc, the rules doc, the AI-platform doc, or
  `docs/github-actions-workflows.md`),
- subsystem docs under `docs/claude/`, `docs/operator/`, etc.,
- evidence in `tests/`, `experiments/`, or `runtime_logs/`.

Chat memory and PR descriptions are not the system of record.

## Known Architecture Risks (verified 2026-05-10)

The following risks are observed in the current repo and tracked in the
roadmap rather than silently ignored:

- **Stale repo references**: a number of active docs and scripts still
  reference `the-lizardking/ict-trading-bot`. Inventory is maintained
  in the audit section of `docs/sprint-logs/S-CANON-1.md`.
- **Doc proliferation under `docs/claude/`**: 50+ working notes; the
  canonical-doc set above is the new authoritative apex. Older notes
  remain useful but non-authoritative on policy.
- **Sprint summary divergence**: sprint summaries and sprint prompts
  exist in two folders (`docs/sprint-summaries/`, `docs/sprint-plans/`).
  New work uses `docs/sprint-logs/` with the canonical template.
- **No GitHub Actions reference doc** (now resolved by
  [`github-actions-workflows.md`](github-actions-workflows.md)).
- **Empty / spurious sqlite-connection-named files** in the repo root
  (`<sqlite3.Connection object at 0x...>`). Diagnosed in this audit.
- **AI-scope known gaps** — see
  [`architecture/ai-model-platform.md`](architecture/ai-model-platform.md)
  § Known Gaps. The current `ml/` tree is vestigial; WS3–WS10 deliver
  the target dataset / training / registry / monitoring stack.

## Architecture Update Rule

This document must be reviewed whenever a sprint changes:

- runtime flow,
- subsystem boundaries,
- deployment behavior,
- operator communication behavior,
- GitHub Actions automation,
- or any canonical file path used as part of the operating model.

When the change touches any stage of the trade pipeline (any block in
[`TRADE-PIPELINE.md`](TRADE-PIPELINE.md)), that document must be
updated in the same sprint and the dashboard's **Trade Process** tab
visually verified after merge to `main`. The dashboard fetches the
pipeline doc directly from this repo, so a stale doc means a stale
operator UI.

For AI-scope changes (data → feature → model → orchestration →
control layer boundaries, dataset families, model registry, deployment
tiers, Oracle/HF split) the corresponding doc to update is
[`architecture/ai-model-platform.md`](architecture/ai-model-platform.md).

## Verification Checklist (current state)

> **Note (2026-06-10):** the checklist below is the 2026-05-10 foundational
> snapshot — the named entrypoints/modules are still accurate, but the
> **live strategy roster and service inventory have grown substantially
> since** (5→12 strategies; IB-gateway / web-api / insights / shadow-rotate
> units added). For current state see § "Step 2 — Strategy evaluation" and
> the Deployment "Components" table above, both re-verified against
> `config/strategies.yaml` + `deploy/` on 2026-06-10.

Confirmed against the repo on 2026-05-10:

- [x] Runtime entrypoint: `src/main.py` → `src/runtime/pipeline.py`
- [x] Risk manager: `src/units/accounts/risk.py`
- [x] Order execution: `src/runtime/orders.py` and
      `src/units/accounts/execute.py`
- [x] Strategy registry: `src/strategy_registry.py` driven by
      `config/strategies.yaml`
- [x] Telegram bot entrypoint: `src/bot/telegram_query_bot.py`
- [x] Comms directory: `comms/` with `requests/`, `archive/`, `schema/`
- [x] Deploy scripts: `scripts/deploy_diag.sh`,
      `scripts/deploy_pull_restart.sh`
- [x] systemd files: `deploy/ict-*.{service,timer}`
- [x] Existing GitHub Actions: enumerated in
      [`github-actions-workflows.md`](github-actions-workflows.md)
- [x] Trade pipeline canonical map:
      [`TRADE-PIPELINE.md`](TRADE-PIPELINE.md)
- [x] AI-scope architecture doc:
      [`architecture/ai-model-platform.md`](architecture/ai-model-platform.md)
      (S-AI-WS1, 2026-05-10)
- [x] Mode Mutation Contract (§ above): `scripts/ops/set_account_mode.sh`
      operator action shipped in PR #978 (2026-05-12). Code-level cleanup of
      `_DRY_RUN_OVERRIDES` + `set_account_dry_run` + the breaker auto-flip
      **done** (2026-06-10 dead-code cleanup); a regression test
      (`tests/test_exchange_rejection_circuit_breaker.py`) asserts their
      absence.

---

## Change log

Architecture-impacting changes (per the rubric in
[`architecture/ARCHITECTURE-CHANGE-CHECKLIST.md`](architecture/ARCHITECTURE-CHANGE-CHECKLIST.md))
land a row here. Per-PR ledger sits in
[`ROADMAP.md`](../ROADMAP.md); the table below is curated and
filtered to architecture-level deltas only.

| Date | Sprint | Change | Files touched | Operator impact |
|---|---|---|---|---|
| 2026-12-02 | DESK-EXPANSION-BUILD | Desk AREAS: one Claude desk, several areas (macro follow-through on the macro brief's machine-checkable if-then conditions, US-session ETF, commodities + energy events), each a symbol set + detectors + a brief carried in the trigger packet; run by the live trader's desk trigger thread after the crypto pass and posting the existing `desk-trigger-wake` marker with `area` (manager-forwarded; no routine). New config shape `config/desk_areas.yaml`; diag log name `desk_area_trigger_receipt`. No execution gate added. | `src/runtime/desk_event_trigger.py`, `config/desk_areas.yaml`, `src/web/api/routers/diag.py`, trading-desk skill | More desk wakes (event-driven, no daily cap per operator Q5; ~25/day measuring stick on the area receipt). |
| 2026-05-10 | S-CANON-1 | Canonical-doc adoption: this file supersedes the older `docs/architecture.md` and the architecture sections of root `CLAUDE.md`. Companion rules doc + sprint-log template + canonical workflows doc all stand. | `docs/ARCHITECTURE-CANONICAL.md`, `docs/CLAUDE-RULES-CANONICAL.md`, `docs/SPRINT-LOG-TEMPLATE-CANONICAL.md`, `docs/github-actions-workflows.md` | None — informational. |
| 2026-05-10 | S-AI-WS1..WS4 | AI platform baseline: pipeline stage contracts (`docs/pipeline/stage-contracts.md`), typed dataclasses (`src/pipeline/types.py`), dataset framework (`ml/datasets/`), training center + registry + Predictor + splitters + compare (`ml/`). | `ml/`, `src/pipeline/`, `docs/pipeline/`, `docs/architecture/ai-model-platform.md` | None — research-only. |
| 2026-05-10 | S-AI-WS5-A..F | Six baseline models registered + paired manifests. None promoted past `candidate`. | `ml/configs/*.yaml`, `ml/trainers/`, `ml/datasets/families/`, `ml/registry-store/` | None — research-only. |
| 2026-05-10 | S-AI-WS7-PART-1 | Model registry gains `target_deployment_stage` + canonical stage ladder (`research_only` → `candidate` → `backtest_approved` → `shadow` → `advisory` → `limited_live` → `live_approved`). Append-only `StatusEvent` history; `promote_stage()` requires `--by` + `--reason`. | `ml/registry/`, `ml/promotion/` | None — registry unread by runtime. |
| 2026-05-10 | S-AI-WS7-PART-2..6 | Shadow harness complete. `src/runtime/shadow_adapter.py::with_shadow_pred` + `with_shadow_preds` helpers (per-predictor failure isolation). `ml/shadow/factory.py` resolves `shadow_model_ids` against the registry with a stage gate (`{shadow, advisory, limited_live, live_approved}` allowed; `{research_only, candidate, backtest_approved}` refused). Both production strategies (`vwap` + `turtle_soup`) wired. `Coordinator._shadow_predictors_cache` lifts the factory call to O(reloads). | `src/runtime/shadow_adapter.py`, `ml/shadow/*`, `src/units/strategies/vwap.py`, `src/units/strategies/turtle_soup.py`, `src/core/coordinator.py`, `config/strategies.yaml` | None unless operator sets a non-empty `shadow_model_ids`. |
| 2026-05-10 | S-AI-WS8-PART-1 | Shadow-predictions audit log gains an operator surface: `ml/shadow/inspector.py` (streaming reader + filters + per-(model_id, stage) aggregate + text formatters) + `python -m ml shadow-inspect`/`shadow-stats` CLI subcommands. | `ml/shadow/inspector.py`, `ml/cli.py` | None — diagnostic tooling, read-only. |
| 2026-05-10 | S-AI-WS8-PART-2 | Public API surface: `/api/bot/shadow/{predictions,stats}` Tier-1 endpoints over `runtime_logs/shadow_predictions.jsonl`. Envelope `{log_present, log_path, records[], count}` distinguishes "no records yet" from "log missing". Same `ml.shadow.inspector` backing as the CLI — zero duplicate parsing. | `src/web/api/routers/shadow.py`, `src/web/api/main.py`, CLAUDE.md | None — read-only, additive. Dashboard consumes once UI lands. |
| 2026-05-10 | S-AI-WS8-PART-3 | Drift detector: `ml/shadow/drift.py` (KS statistic + PSI score + window-over-window summary stats). New `GET /api/bot/shadow/drift?model_id=X` endpoint with reference / current window parameters. New `python -m ml shadow-drift` CLI subcommand. | `ml/shadow/drift.py`, `src/web/api/routers/shadow.py`, `ml/cli.py` | None — read-only, additive. |
| 2026-05-10 | S-AI-WS7-FU | Shadow audit-log rotation: `scripts/ops/rotate_shadow_log.py` + `deploy/ict-shadow-log-rotate.{service,timer}` (disabled by default). Size-OR-age thresholds (default 100 MiB / 7 days) with atomic rename + same-day collision handling. | `scripts/ops/rotate_shadow_log.py`, `deploy/ict-shadow-log-rotate.*`, `tests/test_rotate_shadow_log.py` | Operator enables timer when shadow mode activates. |
| 2026-05-10 | S-AI-WS9 | Two-VM topology: training-center VM provisioning via OCI Always Free Ampere A1. New `scripts/ops/provision_training_vm.py`, `.github/workflows/provision-training-vm.yml` (dispatch + issue-trigger), `deploy/training-vm-cloud-init.yaml`, operator runbook. Makes "no heavy training on the live VM" enforced by topology, not just policy. New VM bootstraps with `ict-trainer.service` DISABLED — operator opts in. | `scripts/ops/provision_training_vm.py`, `.github/workflows/provision-training-vm.yml`, `deploy/training-vm-cloud-init.yaml`, `docs/runbooks/training-vm.md`, this file | Operator triggers workflow once to spin up the trainer VM; no impact on live trader. |
| 2026-05-10 | S-AI-WS9-FU | `scripts/ops/run_training_cycle.sh` lands — the body of `ict-trainer.service`. Pulls main, manages venv, iterates `ml/configs/` manifests, emits JSONL events. Stops at `research_only` (the per-PR follow-up `train_and_register_ws5_baselines.sh` walks the ladder). | `scripts/ops/run_training_cycle.sh`, `tests/test_run_training_cycle_sh.py` | Operator can now enable `ict-trainer.service` without the unit failing on missing ExecStart. |
| 2026-05-10 | S-AI-WS10 | Architecture-doc enforcement scaffold. New `docs/architecture/ARCHITECTURE-CHANGE-CHECKLIST.md`, `.github/PULL_REQUEST_TEMPLATE.md` with arch-impact checkboxes, advisory `.github/workflows/arch-doc-guard.yml` (soft `::warning`, never fails). | `docs/architecture/ARCHITECTURE-CHANGE-CHECKLIST.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `.github/workflows/arch-doc-guard.yml`, `scripts/arch_doc_guard.py`, this file | None — informational. |
| 2026-05-10 | S-AI-WS10-FU | WS10 follow-ups: opt-in pre-commit hook `scripts/git-hooks/pre-commit` wrapping the same `arch_doc_guard.py`, weekly `.github/workflows/doc-audit-weekly.yml` that audits the Verification Checklist for broken paths. Both shipped with their own tests. | `scripts/git-hooks/pre-commit`, `scripts/install-hooks.sh`, `.github/workflows/doc-audit-weekly.yml`, `scripts/ops/audit_verification_checklist.py` | None — informational. |
| 2026-05-11 | S-AUTH-SPLIT | Two-VM trust-contract split adopted. New `docs/claude/trainer-vm-mode.md` (autonomous-Claude charter — provision / SSH / train / register / promote without operator-in-the-loop, bounded by hard limits on cross-VM and live-config writes). `docs/claude/vm-operator-mode.md` scoped explicitly to the live VM. Operator-approval gate on model promotions clarified: applies only at the live-VM `shadow_model_ids` YAML wiring, not at registry stage promotion. | `docs/claude/trainer-vm-mode.md` (NEW), `docs/claude/vm-operator-mode.md`, `CLAUDE.md`, `docs/AI-TRADERS-ROADMAP.md`, `docs/runbooks/training-vm.md`, `.github/workflows/provision-training-vm.yml` | None on live VM behaviour. Claude can now operate the trainer end-to-end. |
| 2026-05-11 | S-AI-WS9-AUTORETRY | Inter-process contract: new `.github/workflows/provision-training-vm-auto-retry.yml` fires every 10 min, checks via OCI whether `ict-trainer-vm` exists, dispatches the provision workflow if not. On first detection of `exists=true`, files a one-shot `[trainer-vm-up]` GitHub issue so the operator gets a notification via repo subscription. Bypasses the "OCI Always Free A1 capacity is intermittent" wall without operator polling. | `.github/workflows/provision-training-vm-auto-retry.yml` (NEW) | None — autonomous retry until the trainer VM lands. |
| 2026-05-11 | S-AI-WS5-BOOTSTRAP | New `scripts/ops/train_and_register_ws5_baselines.sh` — the trainer's "first action" once the VM is up. Trains every `baseline-*.yaml`, walks each new model id up the promotion ladder to `TARGET_STAGE` (default `shadow`, the minimum the WS7 factory will load). Emits JSONL to `runtime_logs/trainer/ws5_baseline_kickoff.jsonl`. Distinct from the recurring `run_training_cycle.sh`. | `scripts/ops/train_and_register_ws5_baselines.sh`, `tests/test_train_and_register_ws5_baselines_sh.py`, `docs/runbooks/training-vm.md` | None until the trainer VM is up + the operator runs the script there. |
| 2026-05-11 | S-AI-WS10-CLOSEOUT | WS10 explicitly closed. Change log refreshed to reflect today's S-AUTH-SPLIT, S-AI-WS9-AUTORETRY, S-AI-WS5-BOOTSTRAP plus the previously-missing S-AI-WS8-PART-2/3, S-AI-WS7-FU, S-AI-WS9-FU, S-AI-WS10-FU rows. Known Gaps section pruned (resolved entries removed; new gaps added) so the section reflects today's queue. Roadmap WS10 row marked DONE. | `docs/ARCHITECTURE-CANONICAL.md`, `docs/AI-TRADERS-ROADMAP.md`, `docs/sprint-plans/ai-traders/ws10-arch-doc-enforcement.md` | None — the close-out is itself the verification that WS10 prevents drift. |
| 2026-05-12 | (post-S-CANON) | **Mode Mutation Contract enshrined** (§ above). `set-account-mode` operator action (PR #978) becomes the only path to mutate `config/accounts.yaml` `mode:`. Prime Directive added to CLAUDE-RULES-CANONICAL.md. Follow-on safeguards PR queued to remove the remaining auto-flip vectors: `_DRY_RUN_OVERRIDES` + `set_account_dry_run()` in `src/units/accounts/__init__.py`, the breaker auto-flip in `src/core/coordinator.py:1048-1068`, and the Telegram `/accounts dry\|live` handler (refactored to dispatch `set-account-mode`). | `docs/CLAUDE-RULES-CANONICAL.md`, `docs/ARCHITECTURE-CANONICAL.md`, `docs/claude/trading-mode-flags.md`, `CLAUDE.md`, `.github/workflows/system-actions.yml` (PR #978), `scripts/ops/set_account_mode.sh` (PR #978), `docs/claude/system-actions.md` (PR #978) | The trader stays live by design. Operator dispatches `set-account-mode` to flip mode; per-trade Telegram on every RiskManager rejection arrives in the safeguards PR. |
| 2026-05-19 | (shadow-default-flip) | **Shadow becomes the default deployment stage; auto-wire replaces per-strategy `shadow_model_ids` lists.** `_DEFAULT_STAGE` flipped from `research_only` → `shadow` in `ml/registry/model_registry.py`; all 9 baseline manifests (`ml/configs/baseline-*.yaml`) updated to declare `target_deployment_stage: shadow`; direct one-hop edges added in `_STAGE_TRANSITIONS` (`research_only`/`candidate` → `shadow` plus rollbacks). `ml.shadow.factory.discover_shadow_stage_model_ids()` returns every shadow-stage model id; `Coordinator._get_shadow_predictors` falls back to that discovery when a strategy has no `shadow_model_ids` (or explicit `None`). Strategies opt out with `shadow_model_ids: []` or pin with a non-empty list. New `python -m ml promote-stage` CLI subcommand (with `--all-pre-shadow` bulk helper) for legacy-registry migration. `turtle_soup` and `ict_scalp_5m` flipped to the auto-wire default in `config/strategies.yaml`. The boundary that prevents trainer-VM autonomy from leaking into live decisions moves from the YAML wire-up to the `shadow → advisory` promotion gate; the latter still requires operator approval. | `ml/registry/model_registry.py`, `ml/configs/baseline-*.yaml`, `ml/cli.py`, `ml/shadow/factory.py`, `ml/shadow/__init__.py`, `src/core/coordinator.py`, `config/strategies.yaml`, `docs/ARCHITECTURE-CANONICAL.md`, `scripts/ops/train_and_register_ws5_baselines.sh`, `scripts/ops/run_training_cycle.sh`, plus matching tests. | Live-VM impact: once the trainer-VM registry-store is migrated (separate diag relay) and the live VM next reloads strategy config, every shadow-stage model starts logging predictions on every strategy's signals to `runtime_logs/shadow_predictions.jsonl`. Order package is unaffected (WS7 non-negotiable). |
| 2026-05-19 | (post-flip rollout — PRs #1521 / #1529 / #1530 / #1538 / #1548) | **Five follow-on PRs that landed in the same session, post-shadow-default flip.** PR #1521: `ShadowPredictor` now writes the full signal-time `feature_row` (`strategy_name`, `symbol`, `direction`, `confidence`, `setup_type`, `killzone`, `bias`) alongside the existing `row_keys`; `/api/bot/trades/scores` join filters by `feature_row.symbol == trade.symbol` so concurrent BTC/ETH trades no longer cross-pollinate. PR #1529: `_close_trade_from_order_status` backfills `trade.entry_price` from Bybit's `avg_price` (closes the `execution-quality-baseline-v0` mae=0.0 degeneracy by giving the dataset real signed slippage); `scripts/ops/sync_trainer_data.sh::LIVE_VM_AUDIT_PATH` default updated to `/data/bot-data/runtime_logs/signal_audit.jsonl` (the canonical post-2026-05-12 DATA_DIR path) so `setup_labels_audit` stops freezing. PR #1530: `baseline-backtest-mean.yaml` + `baseline-post-trade-review.yaml` renamed to `.yaml.disabled` until their feedstock pipelines (Telegram `/test` runs + `/health-review` skill output) accumulate enough rows to train on. PR #1538: new `python -m ml backfill-shadow-predictions` CLI replays every historical trade (1,565 on the trainer's synced DB) through every shadow-stage model and writes the results to `runtime_logs/shadow_predictions_backfill.jsonl`; records carry `backfill_kind: "retroactive_decision"` + `trade_id` so `/api/bot/trades/scores` joins them by `trade_id` (deterministic, regardless of timestamp), and the existing real-time symbol+timestamp-window fallback handles non-backfill records. The endpoint envelope gains `backfill_log_present`, `backfill_log_path`, and a per-score `backfill_kind` field. PR #1548: `Coordinator._get_shadow_predictors` resolves the default audit log path through `runtime_logs_dir()` so the trader writes to the same canonical location `trade_scores.py` reads from (closing the writer-vs-reader split where the live trader wrote to `/home/ubuntu/ict-trading-bot/runtime_logs/` while the endpoint read from `/data/bot-data/runtime_logs/`). | `ml/predictors/shadow.py`, `ml/shadow/inspector.py`, `ml/shadow/backfill.py` (NEW), `ml/cli.py`, `src/web/api/routers/trade_scores.py`, `src/core/coordinator.py`, `src/runtime/order_monitor.py`, `scripts/ops/sync_trainer_data.sh`, `ml/configs/baseline-{backtest-mean,post-trade-review}.yaml.disabled`, `CLAUDE.md` (`/api/bot/trades/scores` shape), plus matching tests. | Live-VM impact: the dashboard's `/api/bot/trades/scores` now serves 10,955 retroactive scores (7 shadow models × 1,565 trades) joined deterministically to every historical trade in the trainer-synced DB; future closed trades get the real Bybit fill price recorded; future signals write shadow predictions at the canonical path so they show alongside the backfill. Order package still unaffected. |
| 2026-05-22 | S-MES-GOLIVE | **MES paper trading went LIVE — the bot now trades two symbols (BTCUSDT + MES) every tick.** Market-data intake is multi-source: `connector_for_symbol()` routes MES to `src/exchange/ib_connector.py::IBMarketData` (delayed CME bars via `reqHistoricalData(3)`, no paid real-time sub) and BTCUSDT to Bybit. All three strategies are symbol-parameterized and evaluate both symbols; a symbol→exchange dispatch gate in `coordinator.py` keeps signals on the right account. Execution: `execute._submit_order` `interactive_brokers` branch → `IBClient.place` (native MES bracket, no API keys — auth is the Gateway login session). The IB Gateway runs headless as the gnzsnz Docker image with a **socat relay** (host `127.0.0.1:4002` → container `4004` → gateway `4002`); the paper account logs in with **no 2FA**. Two fixes made it work end-to-end: #1706 mapped the host port to the socat relay (4004) instead of the gateway's localhost-only 4002 (was `TimeoutError`), and #1712 gave `IBClient` a persistent asyncio loop re-asserted on every `connect()` (Telegram alerts' `asyncio.run` nulls the thread loop, which had broken `reqHistoricalData` with "no current event loop"). `ib_paper.ib_port` 7497→4002; `ib_paper.strategies` now lists all three. `ib_live` (real money) stays `mode: dry_run`. | `src/units/accounts/ib_client.py`, `src/exchange/ib_connector.py`, `config/accounts.yaml`, `scripts/install_ib_gateway_docker.sh`, `docs/runbooks/ib-integration.md`, `docs/architecture/multi-strategy-architecture-target.md`, this file, `tests/test_ib_integration.py` | Live VM: MES paper orders now execute against IB paper money alongside live BTCUSDT; real-money `ib_live` untouched (dry_run). Gateway re-provision (`provision-ib-gateway`) is autonomous for paper (no 2FA); IB Python-path changes need only `pull-and-deploy`. |
| 2026-05-21 | (shadow-live-wiring + CI-hardening + triage) | **Shadow predictions made real on the live path; CI turned into a genuine merge gate; ~94 stale tests fixed + real bugs surfaced.** (1) **Shadow auto-wire fix** (#1630): the live multiplexed pipeline runs strategies through `src/runtime/strategy_signal_builders.py`, not `Coordinator.order_package()`, so the 2026-05-19 auto-wire never fired — zero shadow predictions despite 7 shadow-stage models. Added a generic `_resolve_shadow_predictors`/`_emit_shadow_preds` (mirrors `Coordinator._get_shadow_predictors` tri-state) wired into all three builders; made `/api/bot/ml/registry`'s `deployment_bucket` auto-wire-aware so shadow-stage models render SHADOW not OFFLINE. Verified live: all 7 models now log on every actionable signal. (2) **Diag/admin observability relays**: `/api/diag/log_file` allowlist gained `shadow_predictions` + `_backfill` (#1634); new `branch-protection-report.yml` (read GitHub admin state) and `delete-merged-branches.yml` (runner-side branch cleanup — the sandbox proxy blocks `git push --delete`). (3) **`backfill-shadow-predictions` operator action** (#1635/#1639) — replays all history through shadow models onto the live VM. (4) **CI now executes tests**: new `pytest-run.yml` (advisory) runs the full suite (`pytest-collect` only imported); `branch-protection-sync` set to `enforce_admins: true` + promoted `env-gate-guard`/`silent-empty-guard`/`canonical-config-loaders`/`canonical-db-resolver` to required (8 total) — admin/API merges no longer bypass checks. (5) **Test-backlog triage** (#1648/#1649/#1650/#1651): ~94 stale-test fixes across telegram/web-api/order-monitor/accounts; fixed a real bug (`run_monitor_tick` returned `None` despite its dict contract). (6) **Real bugs flagged + fixed**: removed dead `/ui/fragments/{status,pnl}` routers that 500'd in prod (#1654); corrected Bybit V5 spot order semantics in `execute.py` (#1655, dormant path — all live accounts are linear). (7) Deleted 757 merged-PR branches. Dashboard repo (`ict-trader-dashboard`) got its first CI (ruff + import-smoke, #60). | `src/runtime/strategy_signal_builders.py`, `src/web/api/routers/training_center.py`, `src/web/api/routers/diag.py`, `src/units/accounts/execute.py`, `.github/workflows/{pytest-run,branch-protection-sync,branch-protection-report,delete-merged-branches}.yml`, `scripts/ops/backfill_shadow_predictions_action.sh`, `.github/workflows/system-actions.yml`, `docs/claude/{ci-status-checks,system-actions}.md`, `docs/api-tier-policy.md`, `CLAUDE.md`, many `tests/` | Live VM: shadow predictions now flow (real-time + full backfill) with zero order-package effect; CI genuinely gates merges (incl. admins); the `/ui/fragments` 500 is gone. `pytest-run` stays advisory until the remaining ~150-test backlog clears, then it joins `REQUIRED_CONTEXTS`. #1655 (spot semantics) is the only behavioural change to live-order code and is dormant (no spot account). |
| 2026-05-22 | (pytest-run promotion) | **`pytest-run` promoted from advisory to a required status check (9 required contexts total).** The full-suite gate (added 2026-05-21, advisory) had its baseline driven green, then `"pytest-run"` was added to `REQUIRED_CONTEXTS` in `branch-protection-sync.yml` (#1721). Path to green: #1658-1667 cleared the original failure backlog; #1681 fixed order-dependent test-isolation failures + post-IB-merge contract drift (`ib-gateway.service` in `EXPECTED_SERVICES`; the `enable-mes`/`disable-mes`/`gateway-logs` system-action allowlist + wrapper/notify/doc contracts); #1717 fixed the last CI-only failure — `test_deploy_pull_restart_enumeration`'s `sudo` stub (`exit 0`) assumed root uid, so it passed on root dev containers but failed on GitHub's non-root runner, diagnosed via a temporary `pytest-diag` workflow run on the real runner. Closes the gap `pytest-collect` left open (imports only, never executed an assertion). | `.github/workflows/{pytest-run,branch-protection-sync}.yml`, `docs/claude/ci-status-checks.md`, `docs/github-actions-workflows.md`, this file, several `tests/` | None on live-VM behaviour — CI-gating only. Future PRs must keep the full suite green to merge. |
| 2026-05-23 | S-PERSIST-CANON | **Persistence centralized into one federated canonical store + daily_risk_state fixed.** (1) Single canonical Python DB-path resolver `src.utils.paths.trade_journal_db_path()` (env → $DATA_DIR → repo-root, never CWD-relative); ~20 inline `os.environ.get("TRADE_JOURNAL_DB") or "trade_journal.db"` idioms consolidated onto it; `Database()` defaults to it; `canonical-db-resolver` guard extended to forbid the CWD-relative fallback + inline env-reads in Python (not just shell). This eliminates the root cause of the stray duplicate journals. (2) New federated sidecar `trainer_store.db` (`src/units/db/trainer_store.py`) ingests the trainer-mirror JSONL/JSON (training_cycle, dataset_builds, db_pulls, model_registry, experiment_runs, backtest_sweeps); the Data Explorer federates both DBs. (3) `daily_risk_state` self-healing rebuild in `RiskManager` (was empty because record_trade_result/update_equity had no runtime callers) — makes the per-account daily-loss / max-drawdown caps persist across restarts AND actually enforce. (4) `strategy_versions` (was dead) wired to a boot-time content-hashed snapshot of `config/strategies.yaml`. Draft PR; risk-logic change operator-gated. | `src/utils/paths.py`, `src/units/db/{database,trainer_store}.py`, `src/units/accounts/risk.py`, `src/runtime/{boot_audit,risk_counters,…}.py`, `src/web/api/routers/db_explorer.py`, `src/main.py`, `scripts/check_canonical_db_resolver.py`, this file, `CLAUDE.md`, many `tests/` | Live VM: behaviour-preserving for DB-path resolution (systemd env unchanged); the risk-cap change makes configured daily_usd/max_dd_pct enforce for the first time (operator merges when ready); Data Explorer gains the trainer tables. |
| 2026-05-23/24 | S-STRAT-IMPROVE-S8/S9 | **Multi-member book + per-strategy execution gate + single-account decider.** (1) **Per-strategy `execution: live \| shadow` gate** (S9, operator-approved 2026-05-24): a second declared, default-permissive execution gate beside accounts.yaml `mode:`. `shadow` runs + LOGS order packages everywhere (data collection) but never sends a live order — enforced in `Coordinator.multi_account_execute` by folding into the same `effective_dry` resolution as `mode:` (no new order path); fails OPEN on a registry-read error (treats as dry). Read from the registry via `src/strategy_registry.py::execution_mode`; surfaced on `/api/bot/config`. Codified in CLAUDE.md + CLAUDE-RULES-CANONICAL.md Prime Directive. (2) **Roster grew 3 → 5** (squeeze = pending 6th): `trend_donchian` (Donchian-breakout trend-follower) went live on bybit_2 (real money) at 1h (S8) then **migrated 1h → 2h** (S9, +52.5R/6yr, net-positive every year, walk-forward validated); `fade_breakout_4h` (failed-breakout fade, uncorrelated complement, monthly_corr 0.035) wired `execution: shadow` → bybit_1 (demo); `squeeze_breakout_4h` (volatility-squeeze breakout, corr 0.30) built `shadow`, PRs #1907/#1908 pending operator merge. (3) **Single-account decider design** (operator direction 2026-05-24): one pot of capital used maximally, all strategies running, a decider concentrating the fund on the best opportunity each tick — NOT a per-strategy capital split. Supersedes the multi-account-blend design (PR #1902, closed). The intent aggregator IS the decider (crude static-priority today); decider-v2 makes it smart once ≥2 members live. (4) **MES / cross-asset data** sourced + cached: clean 1m S&P 500 via Dukascopy (`data/SPX500_1m.parquet`, 2020–2026, on the trainer), SPX-trend net-positive + near-uncorrelated with BTC (corr 0.009). | `config/strategies.yaml`, `config/accounts.yaml`, `src/strategy_registry.py`, `src/core/coordinator.py`, `src/units/strategies/{trend_donchian,fade_breakout_4h,squeeze_breakout_4h}.py`, `src/runtime/{strategy_signal_builders,pipeline,intent_multiplexer,intents}.py`, `scripts/{backtest_trend,backtest_fade,backtest_squeeze,research_decider}.py`, `scripts/ops/fetch_dukascopy_index.py`, `docs/sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md`, `docs/sprint-logs/S-STRAT-IMPROVE-S9-2026-05-24.md`, `docs/audits/{fade,squeeze}-breakout-complement-2026-05-24.md`, README, `.claude/skills/{new-strategy,health-review}/SKILL.md`, this file | Live VM: `trend_donchian` trades real money on bybit_2 (2h); `vwap` + `fade_breakout_4h` are `execution: shadow` (data-only, no money). bybit_1 (demo) mirrors the full roster for shadow data. Squeeze begins shadow on operator merge of #1907/#1908. MES execution waits on IBKR new-user approval (data + edge already validated). |
| 2026-05-22 | (regime-shadow-wiring + MES-mirror + promotion-tracker) | **Regime shadow models made informative; MES mirror activated config-driven (second gate removed); promotion tracker shipped.** (1) **Regime feature wiring** (#1722): the four regime classifiers (`{btc,mes}-regime-{5m,15m}`) were live-shadowing but emitting a *constant* score — the strategy feature row carried no `vol_bucket`, so each predictor fell back to its training marginal. `RegimeClassifierTrainer` now freezes the quantile bucket edges + vol window + symbol/timeframe into `model_state`; new `src/runtime/regime_shadow.py` computes the live `vol_bucket` per tick from candles and feeds it only to the matching `(symbol, timeframe)` model; the strategy-monocle open-package gates were scoped by symbol. All four models retrained with edges; verified live (`btc-regime-5m` now scores 0.835 on `vol_b2`, not the old 0.7164 constant). Stale 1d v0 regime models demoted to `research_only`. (2) **MES mirror** (#1761): all three strategies now trade BTCUSDT + MES every tick. Tick symbols are derived from `config/accounts.yaml` (`_resolve_tick_symbols` unions every configured account's `symbols`); **`MULTI_SYMBOL_ENABLED` removed** — it was a forbidden second gate that left `ib_paper` (`mode: live`, all three strategies) idle. `mode:` is now the only runtime gate; the `enable-mes`/`disable-mes` operator actions + wrappers were deleted, and "no second gate; nothing defaults to off" was codified as Prime Directive rule 6. Verified live: every tick logs both symbols × three strategies, MES data flows from the IB paper gateway, per-symbol isolation holds (BTC's open vwap package no longer suppresses MES). (3) **Promotion-readiness tracker** (ict-trader-dashboard #62): new 🚦 Promotion page grades each shadow model (prediction volume, days-in-shadow, score range, wired check, KS/PSI drift, win/loss score edge) toward the operator-gated shadow→advisory promotion. | `ml/trainers/regime_classifier.py`, `ml/predictors/{per_bucket_multiclass,shadow}.py`, `src/runtime/{regime_shadow,strategy_signal_builders,intents,pipeline,strategy_monocle}.py`, `src/units/db/database.py`, `src/units/accounts/{account,__init__}.py`, `src/main.py`, `config/{accounts,strategies}.yaml`, `ml/configs/*regime*.yaml`, `.github/workflows/system-actions.yml`, `docs/{CLAUDE-RULES-CANONICAL,claude/system-actions,runbooks/ib-integration}.md`, `CLAUDE.md`, ict-trader-dashboard `streamlit_app.py`, many `tests/` | Live VM: regime shadow predictions now carry a real `vol_bucket` (still observe-only — never touches orders); MES paper trades as a full mirror of BTC across all three strategies; the only runtime gate is each account's `mode:`. |
| 2026-05-25 | (strategy-promotion + watchdog-fix) | **fade/squeeze promoted shadow→live + symmetric bybit roster + timeframe-aware stuck-watchdog.** (1) **Roster fully live** (PR #1995, operator-approved Tier-3): `fade_breakout_4h` + `squeeze_breakout_4h` flipped `execution: shadow`→`live`; both `bybit_1` (demo) and `bybit_2` (real money) now carry the **identical** six-strategy list `[trend_donchian, turtle_soup, ict_scalp_5m, fade_breakout_4h, squeeze_breakout_4h, vwap]` — everything live except `vwap` (stays `execution: shadow`, data-only). Supersedes the 2026-05-23/24 row's "fade/squeeze shadow on demo only" state. fade/squeeze are unvalidated-live (OOS expectancy ~half of train) — accepted operator risk; verify-they-trade-correctly logged as backlog BL-20260525-008. (2) **Timeframe-aware stuck-strategy watchdog** (PR #2002): a package's `updated_at` only advances on a non-None monitor verdict (a Chandelier-trail ratchet), so on a multi-hour strategy a healthy position routinely exceeded the flat 30-min threshold and false-fired the position-alive "still stuck" alert. The position-alive quiet window now scales by the package's own bar interval — `max(floor, mult × timeframe)`, floor `STUCK_STRATEGY_THRESHOLD_MINUTES` (30), mult `STUCK_STRATEGY_TIMEFRAME_MULT` (3); genuine orphans (position flat) still force-clear at the floor. Ghost zero-sized reinforcement packages (the deeper cause) logged as BL-20260525-009. (3) **Docs**: corrected the absolute "never merge" Tier-3 rule in CLAUDE.md + deploy/dropins/README.md to "without explicit operator approval" (matches the canonical tier gate); documented the trend_donchian 50R sentinel TP as expected (BL-20260525-007). | `config/accounts.yaml`, `config/strategies.yaml`, `src/runtime/order_monitor.py`, `tests/test_monitor_reconciler.py`, `CLAUDE.md`, `deploy/dropins/README.md`, `docs/claude/health-review-backlog.json`, this file | Live VM (deployed 2026-05-25): bybit_2 executes `fade`/`squeeze` on real money when their setups fire; both bybit accounts run the same roster; the watchdog no longer false-alerts on healthy 2h/4h positions. No `mode:` flips; `vwap` still data-only. |
| 2026-05-31 | (flip-policy default flip) | **Live execution invariant changed: opposite-side conflict in `compute_execution_delta` now noops by default ("hold") instead of close-and-reopening ("reverse").** Walk-forward verified PASS on both pre-agreed criteria across 24 cells (2 anchored folds × 2 halves × 2 rosters × 3 policies) — `docs/audits/walkforward-flip-policy-2026-05-30.md`. 4-member: `hold` beats `reverse` on net AND maxDD% across all four cells, with OOS lift > train lift on both folds. 6-member: `hold` halves the bleed vs `reverse` OOS in both folds (+$5,171 / +$5,329) — but the 6-member book still bleeds because turtle_soup + ict_scalp_5m lose in-system regardless of conflict policy; decider-v2 selection layer remains the prerequisite for those two members' shadow→live promotion. The policy knob itself (`flip_policy` kwarg + `FLIP_POLICY` env-var resolver + tri-state `{reverse, hold, flat}`) was shipped earlier the same day by the operator-led Cross Zero PR #2441; this row covers the operator-approved default flip in PR #2451 (single-line change at `_DEFAULT_FLIP_POLICY`). Aggregator (`aggregate_intents`) is unchanged — it still produces the same `DesiredPosition` with the same `dropped_intents` audit trail; the hold lives downstream at `compute_execution_delta`, the per-account meet-point of aggregator output + current position, exactly where the walk-forward harness modeled it. Coordinator logs every hold as `intent_noop:flip_suppressed_hold_policy:…` in the trade journal (Prime Directive's "no silent state" rule). Operator rollback path: `FLIP_POLICY=reverse` on the systemd unit, no redeploy needed (same escape valve as `MULTI_STRATEGY_INTENT_LAYER`). New Tier-1 research tooling also landed: `scripts/backtest_system.py` (system/portfolio backtester with `--flip-policy` + 6-member roster coverage) + `scripts/walkforward_flip_policy.py` (24-cell walk-forward driver with pass-criteria checker) + `fade_breakout_4h` 48-bar time-stop (parity/safety fix, system-inert per the audit — not an alpha lever). | `src/runtime/intents.py` (`_DEFAULT_FLIP_POLICY: "reverse" → "hold"`), `scripts/backtest_system.py` (NEW), `scripts/walkforward_flip_policy.py` (NEW), `src/units/strategies/fade_breakout_4h.py`, `config/strategies.yaml` (`fade_breakout_4h.timeout_bars: 48`), `docs/audits/{walkforward-flip-policy,system-portfolio-backtest}-2026-05-30.md`, `docs/sprint-plans/CONFLICT-POLICY-WALKFORWARD-SCOPE-2026-05-30.md`, `docs/sprint-logs/S-STRAT-FVG-RANGE-2026-05-30.md`, `CLAUDE.md` (`FLIP_POLICY` env-var entry), `docs/claude/performance-review-backlog.json::PERF-20260530-001`, plus matching tests in `tests/test_intent_delta_dispatch.py::TestFlipPolicy` + the coordinator-level integration test + the existing flip-dispatch test pinned to `FLIP_POLICY=reverse`. | Live VM (deployed 2026-05-31 via pull-and-deploy issue #2458, HEAD `8d17fdd`): every multi-strategy intent tick where the aggregator's winner opposes the currently-held side now noops at the executor instead of dispatching the close+open flip legs. bybit_1 (demo) and bybit_2 (live) both inherit the new default immediately. No other path changes; PRs #2410 / #2433 / #2439 (Tier-1 research) merged earlier in the same session. **No promotion of `turtle_soup` / `ict_scalp_5m` to `execution: live`** — the 6-member-bleeds finding stands; selection-layer prerequisite per [`DECIDER-SINGLE-ACCOUNT-2026-05-24.md`](sprint-plans/DECIDER-SINGLE-ACCOUNT-2026-05-24.md) v2 step 2/3 remains the next Tier-3 prize. |
| 2026-05-26 | (trade↔package link many-to-one) | **`trades.order_package_id` column closes the "(unlinked)" reconciler-sweep gap on multi-leg fanouts.** Triggered by the 2026-05-26 07:13Z `ict_scalp_5m` short whose 3 fanned-out trade rows (real `bybit_2` entry 1726 + demo `bybit_1` mirror 1724 + `intent_reduce` flip-leg 1725 on `bybit_2`) all came from package `pkg-6ad338849aa345a2` but only 1726 surfaced in the orphan-sweep ping with its package id — 1724/1725 came through as `(unlinked)` and were skipped by `_resolve_linked_package_id` in `src/runtime/order_monitor.py`. Root cause: the only journal-side link was `order_packages.linked_trade_id` (one slot), and every leg of `execute_pkg`'s fanout called `update_order_package(linked_trade_id=<its own row id>)` so only the last writer survived. (1) Additive `trades.order_package_id TEXT` column + idempotent `_migrate_add_order_package_id` (mirrors `_migrate_add_is_demo` / `_migrate_add_account_id` pattern) + reverse-lookup index. Pre-existing rows are left NULL — the resolver falls back to the legacy `order_packages.linked_trade_id` query for them. (2) `src/units/accounts/execute.py::_log_trade_to_journal` now passes `order_package_id` into every `insert_trade` payload; the package's `linked_trade_id` slot is written only by the **primary real-money entry** (`status=='open' AND not intent_reduce AND not is_demo`), keeping `strategy_monocle`'s "primary entry trade" semantics deterministic instead of last-writer-wins. (3) `_resolve_linked_package_id` reads `trades.order_package_id` first and falls back to the legacy lookup for pre-column rows. Tier 2; PR #2046 draft pending CI (held by 2026-05-26 GitHub Actions auth incident). Adjacent to the Known-gap "Reduce-only fill correlation in S-030 monitor" entry but doesn't close it — that gap is about `intent_reduce → parent` join for `position_size` updates, which this PR doesn't touch. | `src/units/db/database.py`, `src/units/accounts/execute.py`, `src/runtime/order_monitor.py`, `tests/test_trades_order_package_id_link.py`, this file | Live VM (after deploy + restart): future multi-leg fanouts have every trade row resolve to its package id, the orphan reconciler can cascade all legs not just the primary, and the orphan-sweep ping shows `Package: pkg-…` on every leg instead of `(unlinked)`. Pre-existing rows keep working via the legacy lookup. No behaviour change for single-leg trades or for the order-path itself. |
| 2026-06-02 | (WS-A metals sleeve + per-strategy symbol scope) | **Meantime Expansion Program WS-A: two backtest-validated futures diversifiers paper-trading on IBKR, plus a per-strategy symbol-scope gate that supersedes the "all account strategies trade all account symbols" behaviour from the 2026-05-22 MES-mirror row.** (1) **Real-money roster → winners-only** (PR #2630, Tier-3 operator-approved): `bybit_2` set to `[trend_donchian, ict_scalp_5m, fvg_range_15m, htf_pullback_trend_2h]` — graduated fvg_range + htf_pullback from demo, dropped turtle_soup/vwap/fade/squeeze from real money (they stay on bybit_1 demo). (2) **WS-A research** (PR #2634, Tier-1): wide futures sweep → re-tune → bootstrap significance → fee-headroom (`docs/research/ws-a-s{1,2,3,3b}-*`, `scripts/research/ws_a_*`). Outcome: **Copper/pullback + Gold/pullback** are statistically-vetted (block-bootstrap p05 expectancy > 0 over 27y), fee-robust (>30bps), BTC-uncorrelated. (3) **Metals paper sleeve** (PR #2634, Tier-3): `mgc_pullback_1d` (MGC) + `mhg_pullback_1d` (MHG) wired on `ib_paper`, `execution: live`, reusing `htf_pullback_trend_2h.order_package` with the validated params; `SUPPORTED_SYMBOLS += {MGC, MHG}`; `instruments.yaml` + `ib_client._build_contract` (COMEX `ContFuture`) extended. COMEX market-data entitlement verified live (candles fetching). (4) **Per-strategy symbol scope** (PR #2643, Tier-3): `intent_multiplexer._collect_intents` skips a strategy on any tick symbol not in its `config/strategies.yaml::symbols:` (permissive on no-`symbols`/unknown/config-error). Gated at intent EMISSION (not dispatch) so a higher-priority off-symbol strategy can't win a symbol's per-symbol aggregation and starve the legitimate owner. Net: each strategy trades only its declared instrument(s) — `mgc_pullback_1d`→MGC, `mhg_pullback_1d`→MHG, `mes_trend_long_1d`→MES; **crypto strategies (`symbols:[BTCUSDT]`) no longer trade MES** (the 2026-05-22 "MES mirror across all three strategies" behaviour is intentionally retired). Real-money `bybit_2` (BTCUSDT-only) is a no-op under the gate. Verified live post-deploy: `mgc_pullback_1d` evaluates MGC-only. Resolves health-backlog `BL-20260602-001`. | `config/{accounts,strategies,instruments}.yaml`, `config/strategy_descriptions.json`, `src/runtime/{intent_multiplexer,intents,pipeline,strategy_signal_builders}.py`, `src/units/accounts/ib_client.py`, `scripts/research/ws_a_*.py`, `docs/research/ws-a-*`, `tests/test_{mgc_mhg_pullback_1d,intent_symbol_scope}.py`, this file | Live VM (deployed 2026-06-02, HEAD `3d35e24`): winners-only roster on real-money `bybit_2`; Copper/Gold pullback paper-trading on `ib_paper` (IBKR paper money) collecting forward-validation data; each strategy scoped to its declared symbol(s); no real-money behaviour change beyond the roster. NinjaTrader as the eventual live-futures venue is a separate future session. |
| 2026-06-04 | (regime router 2-D vol axis + train/serve parity) | **Regime-router observe-only expansion: a second `vol` axis and full train/serve feature parity for every regime head — both observe-only, no order-path reach.** (1) **S15b / PR #2788 (Tier-2, observe-only):** a parallel volatility-regime axis alongside the live ADX-14 trend axis. `src/runtime/regime/vol_detector.py` (2-class `calm`/`volatile`, matching the classifier's existing scheme); the three trend-axis touchpoints gain a vol sibling — `_stamp_regime_on_meta` now tags `vol_regime`/`rolling_log_return_vol`/`vol_regime_source` onto `signal.meta`, `intent_from_signal` lifts them onto `StrategyIntent`, and `aggregate_intents._shadow_regime_gate` logs a 2-D `trend × vol` would-gate (`config/regime_policy.yaml` `schema_version: 2` + empty `trend_vol` block = no enforcement). (2) **S17 / PR #2790 (Tier-2, observe-only):** closes the train/serve gap (`MB-20260604-005`) that blocked promoting ANY regime head past `shadow`. `src/runtime/regime_shadow.feature_row_for_predictor` now emits the full `market_features` superset (four range-vol estimators + log-return + two lags + hour/day-of-week) and buckets `vol_bucket` against the head's own `vol_feature_column` estimator (fixing the yz-head close-to-close mis-bucketing). Shared by both the signal-time `_emit_shadow_preds` and the per-bar `regime_bar_scoring` (S13) callers. | `src/runtime/regime/vol_detector.py` (NEW), `src/runtime/regime/{detector,policy,__init__}.py`, `src/runtime/{regime_shadow,regime_bar_scoring,strategy_signal_builders,intents}.py`, `config/regime_policy.yaml`, `ml/datasets/families/market_features.py`, `ml/trainers/lightgbm_multiclass.py`, `tests/`, `docs/sprint-logs/S-MLOPT-S15b.md` + `S-MLOPT-S17.md`, this file | Live VM (deployed 2026-06-04): order packages now carry `vol_regime`/`vol_regime_source: vol-bucket-edges:btc-regime-5m-baseline-v1` in `signal_logic` (verified in the live diag order_packages pull 2026-06-06); observe-only — no order/risk behaviour change. Promotion of any regime head past `shadow` remains a Tier-3 operator gate. |
| 2026-06-05 | (IB-Gateway wedge isolation — restart-loop incident fix) | **Trader-loop liveness invariant hardened so a wedged/down IB Gateway can never block the BTCUSDT money loop or starve the heartbeat.** Root incident (2026-06-05 ~04:23–17:17Z, issues #2793–#2847): a logged-out IB Gateway accepted sockets then hung; per-tick MES fetches blocked the whole tick; the heartbeat (written only at tick-end) went stale; the liveness watchdog autohealed the trader before it could complete a first tick → a self-perpetuating ~4.5h restart loop, compounded by a ~6.5s VM clock skew breaking Bybit signed requests (pybit ErrCode 10002). Fixes shipped + deployed: (1) **PR #2814** — bound every IB market-data fetch with `IB_FETCH_TIMEOUT_S` (default 8s) so a hung gateway can't stall the tick; added a `sync-clock` system-action for the VM clock skew. (2) **PR #2827** — a post-connect **liveness probe** (`IB_PROBE_TIMEOUT_S`, default 5s, `reqCurrentTime` round-trip) + **circuit breaker** (`IB_BREAKER_COOLDOWN_S`, default 120s) in `IBClient.connect()`: a socket-accept is no longer treated as a usable session; on failure `connect()` raises and the breaker stays open, fast-failing subsequent IB calls so Bybit/BTCUSDT is fully isolated — **and the heartbeat is now written at tick START as well as tick-end** so a slow tick can't starve liveness. (3) **PRs #2806 / #2838** — `pause-autoheal`/`resume-autoheal` system-actions (operator lever to break a loop without disabling the unit by hand) + a `vm-ib-gateway-stop` workflow. | `src/exchange/ib_connector.py`, `src/units/accounts/ib_client.py`, `src/main.py` (heartbeat-at-tick-start), `.github/workflows/{system-actions,vm-ib-gateway-stop}.yml`, `CLAUDE.md` (`IB_FETCH_TIMEOUT_S`/`IB_PROBE_TIMEOUT_S`/`IB_BREAKER_COOLDOWN_S` env entries), `docs/claude/health-review-backlog.json::BL-20260605-00{1..6}`, this file | Live VM (deployed 2026-06-05, HEAD `fde45288`): verified in the 2026-06-06 /health-review diag pull — with the gateway down (port 4002 ConnectionRefused) the breaker trips and suppresses IB calls for 120s while the BTCUSDT loop keeps ticking + heartbeating every 60s; no pybit ErrCode 10002 lines remain. MES/MGC/MHG stay dark (gateway stopped) pending IBKR-login re-provision; autoheal re-armed (`ict-liveness-watchdog.timer` active). |
| 2026-06-11 | (config-driven intent symbol whitelist + /api/bot/config symbols) | **Intent-layer symbol validation is config-driven — adding an instrument to `config/accounts.yaml` never needs a code edit again.** The hand-maintained `SUPPORTED_SYMBOLS` frozenset had drifted behind accounts.yaml: the M15 instruments (XAUUSD on `oanda_practice`, SPY/QQQ/GLD on `alpaca_paper`, all `mode: live` since #3336/#3340) were declared in config but absent from the whitelist, and `intent_from_signal` sits outside the builder try/except in `_collect_intents`, so the first actionable signal from `xauusd_trend_1h` / `spy_trend_long_1d` / `qqq_trend_long_1d` / `gld_pullback_1d` would have raised `ValueError` out of intent collection. Fix: validation goes through `supported_symbols()` = static base ∪ every symbol declared on an account in accounts.yaml (60s cache; fail-safe to the static base on config-load error — never narrower than before; a typo'd symbol is still rejected because no account declares it). Companion Tier-1 change: per-account `symbols` joins `_ACCOUNT_PUBLIC_FIELDS` on `/api/bot/config`, giving consumers the canonical dynamic symbol enumeration — the Streamlit dashboard (ict-trader-dashboard#89) and Android app (ict-trader-android#46) drop their hardcoded chart-symbol lists and derive selectors from the API in the same session. | `src/runtime/intents.py` (`supported_symbols()`), `src/web/api/routers/bot_config.py`, `tests/test_supported_symbols_config_driven.py`, `tests/test_web_api_bot_config.py`, `CLAUDE.md` (API-table row), this file | PR #3358 (Tier-2, order-path adjacent — draft pending operator OK). Once deployed: an actionable XAUUSD/SPY/QQQ/GLD signal constructs its intent instead of raising; future instruments need only the accounts.yaml + instruments.yaml wiring. |
| 2026-06-14 | (per-trade ML scores persisted on the order package) | **The ML decisions a trade was made with are now persisted ON the order package, so consumers read them with a cheap SELECT instead of recompiling per-trade aggregates from `runtime_logs/shadow_predictions.jsonl` on every request.** Before this, per-model scores existed only in the shadow-prediction JSONL and `/api/bot/trades/scores` reconstructed them via a full-log time-window join (the dashboard's "compiled in real time" slowness). Change: (1) `shadow_adapter.capture_shadow_preds()` — score-returning sibling of `with_shadow_preds` (same observe-only contract: one `predict` per model, per-model try/except, **WS7 audit log unchanged**) that RETURNS `{model_id:{stage,score}}`. (2) `strategy_signal_builders._emit_shadow_preds` (the central per-signal scorer for all strategies) captures the scores onto `sig["meta"]["model_scores"]`, which flows signal → intent (`intents.py` copies `dict(signal.meta)`) → `OrderPackage.meta`. (3) New additive `order_packages.model_scores TEXT` column (idempotent `_migrate_add_order_package_model_scores`, mirrors the `_migrate_add_*` pattern); `_log_new_order_package` writes it (kept out of the `meta` blob to avoid duplication). (4) `/api/bot/order-packages` projects it as `modelScores`. **WS7 non-negotiable preserved: the persisted scores are observe-only METADATA on the journal row — the order DECISION / risk path is still byte-identical and never reads them back** (capturing for persistence is fine; acting on them is not). The Streamlit dashboard (ict-trader-dashboard#96) + Android app (ict-trader-android#49) read `modelScores` directly (always-on + fast); the older `/api/bot/trades/scores` JSONL path stays as-is for historical/pre-column trades. | `src/runtime/shadow_adapter.py`, `src/runtime/strategy_signal_builders.py`, `src/units/db/database.py`, `src/core/coordinator.py`, `src/web/api/routers/order_packages.py`, `tests/test_{web_api_order_packages,capture_shadow_preds,real_schema_db_fixture}.py`, `CLAUDE.md` (API-table row), this file | PR #3535 (Tier-2, live signal/order path — observe-only). Deployed 2026-06-14, HEAD `e4a2e54`: trades opened after deploy carry their ML decisions on the order-package row; pre-existing rows stay NULL (consumers render "No model scores recorded"). Order/risk behaviour unchanged. |
| 2026-06-14 | (orphan re-attach to originating strategy + aliased-strategy monitor resolution) | **Two coupled fixes so an adopted exchange orphan is returned to its originating strategy for ACTIVE monitoring instead of sitting on static SL/TP — surfaced by an `orphan_adopt` MHG position on `ib_paper`.** (1) **Aliased-strategy monitor resolution.** The order-monitor loop imports a strategy's module by name to call `monitor()`, but the WS-A metals + M15 equity/fx sleeves (`mgc/mhg/gld/eth_*`, `mes/mgc_trend/xauusd/spy/qqq_*`) and `ict_scalp_5m` have **no same-name module** — they reuse a base unit via the signal builder, so their open positions were never actively monitored (break-even trail, level-cross/thesis exit, time-decay) — only static SL/TP. Each aliased strategy's builder is tagged with its base unit module (a `monitor_unit` attribute, co-located with the builders in `strategy_signal_builders` — the source of truth for which unit they reuse); `pipeline.monitor_unit_for()` derives the mapping from the builder registry (no duplicated map), and `order_monitor._call_strategy_monitor` resolves through it (plain strategies are their own module). Drift guard `tests/test_strategy_monitor_unit_resolution.py` fails CI if a future aliased strategy lacks a resolvable `monitor()`. (2) **Orphan re-attach.** `_adopt_orphan_position` now first recovers the order package that opened the orphan (`_recover_orphan_order_package`: confident symbol + normalised-direction + entry-within-2% match against `get_recent_order_packages_for_symbol`), attributes the adopted trade row to that **originating strategy** carrying the package's stored SL/TP, and **reopens + re-links** the package (`status='open'`, `linked_trade_id`) so the next `run_monitor_tick` runs that strategy's `monitor()` on it. Falls back to the bare `orphan_adopt` row (NULL SL/TP, no fabricated attribution) only when no confident match exists. **No env gate** — re-attach + monitoring are baseline correctness, always on under `ORPHAN_POSITION_POLICY=adopt`; never default-off (Prime Directive). | `src/runtime/pipeline.py` (`monitor_unit_for`), `src/runtime/strategy_signal_builders.py` (per-builder `monitor_unit` tags), `src/runtime/order_monitor.py` (`_call_strategy_monitor`, `_adopt_orphan_position`, `_recover_orphan_order_package`, `_canon_dir`), `src/units/db/database.py` (`get_recent_order_packages_for_symbol`), `tests/test_{orphan_reattach,strategy_monitor_unit_resolution}.py`, this file | PR #3543 (Tier-3 — changes live exit behaviour across the aliased sleeve + adopted orphans). Once deployed: aliased strategies' positions get their real `monitor()` exits, and an adopted orphan with a recoverable package returns to full strategy monitoring instead of static SL/TP. |
| 2026-06-16 | (unified-confidence redesign — foundations + ML stage collapse) | **Two coupled changes: the ML deployment ladder collapsed 7→3, and the unified-confidence architecture's observe-only foundations shipped.** (1) **Stage collapse (PR #3748):** the 7-stage ladder had only 3 distinct runtime behaviours, so it is now canonical `candidate → shadow → advisory`. Backward-compatible — `ml.manifest.canonical_stage` + a permanent `STAGE_ALIASES` map normalize the legacy names (`research_only`/`backtest_approved → candidate`, `limited_live`/`live_approved → advisory`) on every read/write, so existing registry rows / manifests never strand; `advisory` is the single influence stage. (2) **Unified-confidence P0/P1 (PRs #3744, #3739, #3752):** design `docs/unified-confidence-risk-DESIGN.md` — collapse the per-model gates into composite confidence **lenses** that *advise* sizing/arbitration. Shipped offline + observe-only: `ml/calibration/` (per-strategy isotonic/Platt/decile confidence→P(win) calibrators, pure-Python predict), `src/runtime/conviction.py` (v1 blend) + `conviction_inputs.py` (model_scores+confidence→calibrated lens inputs), an **observe-only `conviction` stamp** in `strategy_signal_builders._emit_shadow_preds` (stamps `order_packages.meta.conviction` with provenance — **WS7-style: never read back into the order**, fail-permissive), and the **v2 `conviction-meta-v1`** dataset family + manifest (LightGBM stacker, `candidate` stage) that trains on the soak. Real per-strategy calibrators fit over multiyear data (ECE→~0). Operator decisions: per-trade risk budget 2%, size = conviction × per-trade-risk × available-margin (ceiling + throttle), drop the (dormant) `pos_size` cap, daily-loss + max-dd as the only account guards. | `ml/manifest.py`, `ml/registry/model_registry.py`, `ml/shadow/factory.py`, `ml/promotion/stage_guard.py`, `src/runtime/advisory_sizing.py`, `src/web/api/routers/training_center.py`, `ml/calibration/`, `src/runtime/{conviction,conviction_inputs}.py`, `src/runtime/strategy_signal_builders.py`, `ml/datasets/families/conviction_meta.py`, `ml/configs/conviction-meta-v1.yaml`, `scripts/ml/{build_calibration_corpus,fit_confidence_calibrators}.py`, `docs/unified-confidence-risk-DESIGN.md`, `CLAUDE.md`, `docs/claude/trainer-vm-mode.md`, this file | Deployed to live (`git_sha 022d4332`, verified healthy): stage collapse is live (behaviour identical for every currently-deployed model — only the advisory model influences); the conviction stamp is observe-only (no order/risk change) and now soaks `(lens inputs → outcome)` labels for the v2 meta-model. P2+ live influence (conviction actually driving sizing/arbitration) remains Tier-3, operator-gated, pending the soak. |
| 2026-06-14 | (orphan adopt→close→re-adopt churn — close-on-disappear blip guard) | **An adopted exchange orphan can no longer be closed (and then re-adopted as a fresh orphan) by a single empty exchange-position read — the close-on-disappear pass now requires a SECOND confirming absent observation.** Root-cause investigation of the recurring `ib_paper` MHG orphan (trades #2531→#2539→#2540→#2575→#2578, 2026-06-11..14) traced the churn to a chain whose upstream causes were already fixed and deployed — fractional-contract sizing (`BL-20260611-001`, whole-contract futures sizing + `IB_PLACE_CONFIRM_S`), Error-10349 spurious-cancel (`fix(ib)` explicit TIF on bracket legs), and the **MHGN6-localSymbol / notional-`averageCost` corruption** (`#3490 BL-20260613-IBPOS`: `IBClient.positions()` now emits `contract.symbol` + per-unit `averageCost/multiplier`, so an owned MHG trade reconciles against its own exchange position) — plus our re-attach + self-heal (#3543/#3549). The residual, matching the operator's "orphaned when the IBKR connection was down" hypothesis: a logged-out IB Gateway returns an **empty portfolio (`[]`, not a read failure → not `None`)**, and `_reconcile_orphan_exchange_positions`'s close-on-disappear pass closed the `orphan_adopt` row on that single empty read; the next healthy read re-adopted it as a NEW orphan (the #2540→#2575 adopt→close→re-adopt flip-flop). Fix (`BL-20260614-ORPHANBLIP`): mirror the forward reconciler's `_PENDING_CLOSE_CONFIRM` 2-observation pattern — a disappeared `orphan_adopt` (symbol,side) ARMS a per-trade close-confirm (`_PENDING_ORPHAN_DISAPPEAR_CONFIRM`) on the first absent pass and only closes once it reads absent across a second pass `>= RECONCILER_CLOSE_CONFIRM_SECONDS` later; a snapshot that brings the position back clears the pending close. `positions is None` (read failure) still skips the whole account untouched. Summary gains `pending_disappear`. **No env gate** — the confirm is always on (the env var is a tuning knob for the window, not an enable gate); fail-safe (in-process state, a restart re-arms from scratch and never closes early). | `src/runtime/order_monitor.py` (`_PENDING_ORPHAN_DISAPPEAR_CONFIRM`, close-on-disappear 2-observation guard, `pending_disappear` counter), `tests/test_reverse_reconciler.py`, this file | Tier-2 (reconciler close behaviour, observe-adjacent). Once deployed: a transient empty IB portfolio no longer closes + re-orphans an adopted position; a genuinely-gone position still closes one reconcile cycle later. Closes the "Prevention of the false-orphaning" follow-up flagged in the 2026-06-14 self-heal row. |
| 2026-06-14 | (orphan_adopt self-heal — repair existing rows every reconcile pass) | **`orphan_adopt` is a problem indicator, not a legitimate resting status — the reverse reconciler now repairs EXISTING orphan_adopt rows every pass, not just at adoption time.** PR #3547 re-attached an orphan at *adoption*; a row already sitting as `orphan_adopt` (adopted before the fix, e.g. the live MHG position) stayed unmonitored. New `order_monitor._reattach_adopted_orphans(db, summary)` runs at the top of `_reconcile_orphan_exchange_positions` (on every reconcile pass — the `MONITOR_RECONCILE_ENABLED` gate was removed 2026-06-15, BL-20260615-MGCNAKED, so the reconciler is now unconditional — independent of `ORPHAN_POSITION_POLICY`; repair is always correct): it scans open `strategy_name='orphan_adopt'` trades, and for each whose originating package is now recoverable (`_recover_orphan_order_package`, confident match) restores the trade's strategy + SL/TP and reopens/re-links the package so `run_monitor_tick` governs it. Idempotent; confident-match-or-skip (an unrecoverable orphan is left to keep surfacing as an orphan, never mis-attributed). Summary gains `reattached_existing`. | `src/runtime/order_monitor.py` (`_reattach_adopted_orphans`, called from `_reconcile_orphan_exchange_positions`), `tests/test_orphan_reattach.py`, this file | PR #3549 (Tier-3 — self-healing live-exit repair). Once deployed: the existing MHG orphan (and any pre-fix orphan_adopt with a recoverable origin) re-attaches to its strategy on the next reconcile pass — no manual DB action. Prevention of the false-orphaning that creates these (forward reconciler treating "broker unreachable" as "position flat") is a separate follow-up. |
| 2026-06-15 | (account_class funding-category axis + velotrade purge) | **A config-driven `account_class: paper \| real_money` funding category, orthogonal to the `mode:` execution gate, replaces the overloaded `demo` field as the paper/real reporting axis — AND the dead velotrade / DXtrade / `prop_velotrade_1` prop integration is purged.** (1) **account_class** is declared on every account in `config/accounts.yaml` (CI-guarded by `scripts/check_account_class.py` + `account-class-guard.yml`), parsed in `load_accounts` onto `TradingAccount.account_class` (invalid → coerced `real_money` with a WARNING, never raises), forwarded through the coordinator's `account_cfg`, and stamped by the executor onto a new additive `trades.account_class TEXT` column (idempotent `_migrate_add_account_class`); `is_demo` is kept in sync (= paper) for back-compat. **Fixes the `ib_paper` bug** where paper trades were journaled `is_demo=0` (real money) because the account carried no category stamp. `demo:` stays a **Bybit-ONLY transport flag** (api-demo.bybit.com) — `oanda_practice` / `alpaca_paper` dropped their `demo: true` stamp (superseded by `account_class: paper`). The API additively emits `accountClass` on `/positions`, `/trades/closed`, `/order-packages` (alongside legacy `isDemo`) + exposes it on `/config`; the real-money aggregates (`/stats`, `/pnl/history`, `/performance`) use an `account_class`-aware "not paper" predicate (falls back to `is_demo` for un-backfilled rows); the include-flag is now `include_paper` (`include_demo` = deprecated alias); `/performance` gains a `paper` sub-block (back-compat `demo` alias). One-shot `scripts/ops/backfill_account_class.py` (dry-run default, `--apply` to write) backfills + corrects existing rows. (2) **Velotrade purge**: deleted `dxtrade_client.py`, `velotrade_client_for`, the executor + coordinator + integrator velotrade branches/`EXCHANGE_MAP` entry, the `prop_velotrade_1` accounts.yaml block + `account_state.yaml` + master-template entries, and `tests/test_velotrade_infrastructure.py`. The generic `PropRiskManager` / prop-state infra is KEPT (not velotrade-specific). `breakout` stays a deprecated inert stub. | `config/accounts.yaml`, `config/account_state.yaml`, `config/master-secrets.template.yaml`, `src/units/accounts/{account,__init__,execute,integrator,clients}.py`, `src/units/db/database.py`, `src/core/coordinator.py`, `src/web/api/routers/{dashboard,trades_closed,order_packages,pnl_history,performance,bot_config}.py`, `scripts/check_account_class.py` (NEW), `scripts/ops/backfill_account_class.py` (NEW), `.github/workflows/account-class-guard.yml` (NEW), `CLAUDE.md`, this file, + matching tests | Tier-3 (touches `config/accounts.yaml` + live order-path stamp). Once deployed: every trade row carries its paper/real category; real-money dashboards/PnL exclude paper correctly even before backfill; the dead velotrade integration is gone. Run the backfill (`--apply`) once post-deploy to correct historical `ib_paper` rows. |
| 2026-06-15 | (exit-coverage rebuild — every open trade always has a live exit) | **The invariant that every open trade is, at all times, governed by a live strategy `monitor()` and/or a broker-side backstop — and that the system continuously detects + self-heals any trade out of coverage — is now structurally enforced, with no feature flags in front of it (`BL-20260615-MGCNAKED`; full design `docs/exit-coverage-architecture.md`).** (1) **Sleeve monitor() resolution** (#3662): `pipeline.monitor_unit_for` falls back to the intent-layer roster so the IBKR/FX symbol sleeves (`mgc_trend_1h`, `xauusd_trend_1h`, `spy/qqq/gld/eth_*`) resolve to their engine module's `monitor()` instead of failing to import a same-name module — the root cause of an unmanaged MGC `orphan_adopt`. (2) **Unconditional backstop** (#3674): the naked-position SL/TP re-arm (`_check_naked_positions` → `_attempt_naked_autoprotect` → `IBClient.place_protective`) is baseline — the `NAKED_POSITION_AUTOPROTECT` toggle was removed. (3) **De-gate** (#3676 Phase 1): the `MONITOR_RECONCILE_ENABLED` env gate was REMOVED entirely — the monitor reconciler / self-heal (orphan detect → adopt → reattach → stuck-watchdog → sweeps) runs unconditionally every tick like the core `monitor()` loop. (4) **Reattach-or-close** (#3676 Phase 2): an `orphan_adopt` row with no live monitor first tries to reattach to a recoverable order package; if none exists it is CLOSED (flattened, reusing the reduce-only close path, 2-observation-confirmed, position-aware so a gone position isn't double-handled) — a trade with no rational exit strategy is exited, not rested on a static stop (`_close_unattributable_orphan`). **This SUPERSEDES the earlier "unrecoverable orphan left to keep surfacing" behaviour described in the 2026-06-14 orphan_adopt self-heal row above.** (5) **Monitor-blindness** (#3703 Phase 3): `_call_strategy_monitor` returns `(verdict, status)`; a position whose `monitor()` persistently can't run (module-missing / raised / candles-`None`) fires a one-shot alert (`MONITOR_BLINDNESS_ALERT_TICKS`, default 3) instead of degrading silently. | `src/runtime/order_monitor.py`, `src/runtime/pipeline.py`, `src/runtime/execution_diagnostics.py`, `scripts/render_env_from_master.py`, `docs/exit-coverage-architecture.md` (NEW), `CLAUDE.md`, `docs/runbooks/monitor-reconciler.md`, `docs/claude/trading-mode-flags.md`, this file, + tests | PRs #3662 / #3674 / #3676 / #3703 (Tier-3 — live order/monitor path; operator-approved). Once deployed: no open trade rests without a live exit; un-attributable orphans are flattened; a position losing its dynamic exit is alerted. |
| 2026-06-16 | (live-trade management contract — PnL + management + reconcile made uniform across integrations) | **The two-sided "live-trade management" contract — every strategy monitors + updates its live trade; every integration applies those updates AND reconciles live state — is now real for the non-Bybit live integrations, replacing a Bybit-only implementation. Triggered by `ib_paper` MGC/MHG trades showing `$0.00`; the fix was scoped (operator direction) to the whole-repo structural gap, not the symptom.** Each axis becomes a **declared per-integration capability** (mirroring the 2026-06-15 exit-coverage "baseline, no flag" stance — no kill-switches). (1) **PnL resolution** (#3761): `src/runtime/local_pnl.py` + `order_monitor._sweep_local_pnl_for_unpriced` — *prefer broker truth, else local compute* (`(exit−entry)×qty×contract_value_usd`, mark-to-market exit when no broker fill). Source is declared via `clients.BROKER_PNL_READER_EXCHANGES` (`{bybit}`), default-local; dashboard `_local_unrealised_for_trade` does the same for open positions (`unrealizedPnlSource="markprice_local"`); `coordinator.py` always stamps `order_package_id`. Verified live: orphaned MGC #2596 → +$2600. (2) **Strategy verdict contract** (#3785): `src/runtime/strategy_verdict.py` schema + validator + the `new-strategy` skill step. (3) **Management capability layer** (#3787): `clients.EXCHANGE_MANAGEMENT_CAPS` + `account_supports_management`; the monitor senders return honest `unsupported_op:<op>` instead of `no_client`; Bybit byte-unchanged. (4) **IB + Alpaca close wiring** (#3792): `IBClient.close` (cancel-bracket + opposing reduce sized to the live position) + Alpaca native flatten, routed via `execute.close_open_position` + `_build_account_client`; a strategy's exit verdict now reaches IB/Alpaca. (5) **Universal position-snapshot reconciliation** (#3795): the reverse reconciler closes a DB-open strategy-attributed row on a non-order-status integration when its `(symbol,side)` is confirmed absent from a SUCCESSFUL `account_open_positions` snapshot (2-observation confirm, never on read-failure); Bybit stays on the forward order-status reconciler (the optional declared enhancement — there is NO per-broker default). **IB gateway-health gate**: `account_open_positions` now returns `None` (not `[]`) for a logged-out IB gateway (`net_liquidation` unpopulated), so a sustained logout can't false-close an open position. (6) **De-gate** (#3789): removed the `LOCAL_PNL_COMPUTE_DISABLED` kill-switch — baseline correctness ships ON (Prime Directive). | `src/runtime/{local_pnl,order_monitor,strategy_verdict}.py`, `src/units/accounts/{clients,execute,ib_client}.py`, `src/core/coordinator.py`, `src/web/api/routers/dashboard.py`, `.claude/skills/{new-broker,new-strategy}/SKILL.md`, `docs/audits/{live-trade-management-contract,local-pnl-fallback}-2026-06-16.md`, `docs/sprint-logs/S-LIVETRADE-MGMT-2026-06-16.md`, `CLAUDE.md`, this file, + tests; dashboard #101 + android #53 (paper-open visibility) | Tier-2/3 (live order-management path; each phase operator-reviewed). Deployed via git-sync. Once live: non-Bybit (IB/Alpaca) positions are PnL-priced, managed (close), and reconciled like Bybit's. **Remaining (improvements, not gaps):** trailing-SL `modify` for IB/Alpaca; real/paper metric separation (P4); CI guards enforcing the contract (P5); OANDA management before it leaves dry_run. |
| 2026-06-17 | (prop-accounts scalable architecture — account→ruleset + mandatory compat matrix + per-account ticket) | **Prop-firm accounts made first-class, multi-account, and folded into the STANDARD strategy flow (design: `docs/integrations/prop-accounts-architecture-DESIGN.md`).** (1) **account→ruleset binding** (`src/prop/account_rulesets.py`): every account resolves to a backtest unit — prop accounts → their prop ruleset (`config/prop_rulesets/*.yaml`, + `economics`/BANK-ASAP withdrawal), all others → a `standard` ruleset synthesized from the account `risk` block; reads via the canonical `load_accounts_dict`. (2) **mandatory per-account compatibility matrix** (`scripts/prop/account_compat_matrix.py`, required by the `backtesting` + `new-strategy` skills): one strategy × EVERY account's ruleset → ROUTE/skip, so a strategy is never routed to an account it wasn't evaluated against (prop → cost-aware EV+survival `src/prop/montecarlo.py::run_ev_montecarlo`; standard → net-of-fee performance). (3) **per-account ticket** (`src/prop/multi_account_ticket.py`): one signal → per-account legs + an explicit discrepancy banner so the executing assistant uses the right variation; multi-account from day one. (4) **Telegram-ping execution + cost-aware EV engine** (merged): `src/prop/{montecarlo,breakout_notify}.py`, `event_kinds.PROP_SIGNAL`, `scripts/ops/fetch_binance_vision.py`. Research finding: `trend_donchian` is +EV on high-vol Bybit alts (loser on BTC) — backlog `PB-20260616-004`. | `src/prop/{account_rulesets,multi_account_ticket,montecarlo,breakout_notify,ruleset}.py`, `scripts/prop/{account_compat_matrix,montecarlo_prop}.py`, `config/prop_rulesets/breakout.yaml`, `.claude/skills/{backtesting,new-strategy}/SKILL.md`, `docs/integrations/prop-accounts-architecture-DESIGN.md`, `CLAUDE.md`, this file | Tier-1 (tooling/docs/skills — merged + on PR #3825); the live wiring (alt-variant strategies, prop account in `accounts.yaml`, the Telegram-ping executor) is **Tier-3, DRAFT** — gated on real-venue validation + operator approval. |
| 2026-06-17 | (Breakout prop WIRING — the Tier-3 DRAFT the architecture row above left open: alt variants + prop account + Telegram-ping executor) | **The live wiring that the prop-accounts architecture (row above) deferred is now built on top of that scaffolding** — `breakout` is NO LONGER a deprecated inert stub (SUPERSEDES the "breakout stays a deprecated inert stub" note in the 2026-06-15 account_class row). (1) **Executor** (`src/prop/breakout_executor.py` + `EXCHANGE_MAP["breakout"]`): a prop-routed strategy builds its per-account leg via `src/prop/multi_account_ticket.build_account_leg` and emits `prop_signal` (Telegram/FCM, routed to the prop bot) INSTEAD of a broker API call; `execute_pkg` (breakout branch, before the client-None dry forcing, gated on the caller's resolved dry-ness so `execution: shadow` still suppresses) returns a `prop-manual-<uuid>` marker so the order package journals WITHOUT a phantom exchange position the monitor would manage (it's attributed → never orphan-closed; management honestly no-op'd by the capability layer). POC = Telegram pings only, no DXTrade API. (2) **Alt variants**: `trend_donchian_sol` (execution: live) + `trend_donchian_eth` (execution: shadow) reuse the `trend_donchian` unit on SOLUSDT/ETHUSDT, BOTH-SIDES to match the validation. (3) **Prop account** `config/accounts.yaml::breakout_1`: `exchange: breakout`, `type: prop` (mission-aware `PropRiskManager` tracking the `account_state: evaluation→funded` lifecycle), `account_class: prop` (a THIRD funding category — added to `_VALID_ACCOUNT_CLASSES` + the account-class guard; EXCLUDED from the real-money NOT-paper predicate in all 5 routers so prop never contaminates real-money OR paper KPIs), `mode: live` (ALWAYS-LIVE ping; the operator decides per-signal whether to place — no programmatic order), `backtest_ruleset: prop_rulesets/breakout.yaml`. (4) **Validation** (additive to #3833's Binance-perp run): re-validated on REAL Bybit linear-perp 5m + a Breakout **daily-swap** cost model (~0.09%/day vs Bybit 8h funding) + a 4-fold walk-forward (`src/prop/funding.py`, `scripts/prop/validate_alt_prop.py`) — SOL robust PASS, ETH marginal PASS, BNB excluded. | `src/prop/{funding,breakout_executor}.py`, `src/units/accounts/{execute,integrator,account}.py`, `scripts/check_account_class.py`, `src/runtime/{pipeline,intents,intent_multiplexer,strategy_signal_builders}.py`, `src/web/api/routers/{dashboard,performance,order_packages,pnl_history,trades_closed}.py`, `config/{strategies,accounts}.yaml`, `config/prop_rulesets/breakout_routing.yaml`, `config/strategy_{descriptions,changelog}.json`, `scripts/prop/{validate_alt_prop,run_real_validation.sh}`, `scripts/ops/fetch_bybit_funding.py`, `runtime_logs/prop_eval/2026-06-17-validate-real/`, this file, + tests | Tier-3 (config/strategies.yaml + accounts.yaml + order-path executor). PR #3840; operator-approved 2026-06-17. |
| 2026-06-17 | (prop alt variants — directional A/B → SOL long-only, ETH two-sided) | **The Breakout alt variants are no longer both BOTH-SIDES — `trend_donchian_sol` is now LONG-ONLY (SUPERSEDES the "BOTH-SIDES to match the validation" note in the prop-WIRING row above for SOL).** A Breakout daily-swap long-only A/B (re-running the same gate with `--long-only`, `runtime_logs/prop_eval/2026-06-17-validate-real/`) split the two: **SOL's** edge HOLDS long-only (pre-swap +$1,325 → post +$1,158; funded 12-mo EV +$1,131 @1.5%, 86% P>0; 4/4 OOS folds, cleaner per-fold dispersion), so `trend_donchian_sol` gets `long_only: true`; **ETH's** edge is short-side-dependent — long-only FLIPS it negative (pre +$23 → post −$181; EV@1.5% +$415/66%, only 3/4 folds, fold-1 −$166), so `trend_donchian_eth` stays two-sided (no `long_only`). Enforced live: `_trend_donchian_variant_builder` now honours a per-variant `long_only` flag (mirroring the flagship `trend_donchian` builder — the variant builder previously had no long-only branch, so the YAML flag would have been inert), suppressing shorts + journalling a `short_suppressed_long_only` eval row. Also: the prop ticket drops the DXTrade-symbol scaffolding (`src/prop/breakout_ticket.py` — we trade in the Breakout terminal); and `backtest_system.generate_signal_stream` gains an opt-in `long_only` override so the engine can A/B a strategy's directional discipline (off by default, no change to existing runs). | `config/strategies.yaml`, `src/runtime/strategy_signal_builders.py`, `src/prop/breakout_ticket.py`, `scripts/backtest_system.py`, `scripts/prop/{validate_alt_prop,run_real_validation.sh}`, `runtime_logs/prop_eval/2026-06-17-validate-real/NOTE.md`, `tests/test_trend_donchian_long_only.py`, `tests/test_breakout_prop_wiring.py`, this file | Tier-3 (config/strategies.yaml + order-path builder). PR #3848; operator-approved 2026-06-17. |
| 2026-06-17 | (prop alt variant `trend_donchian_eth` promoted shadow → live) | **`trend_donchian_eth` moved `execution: shadow` → `live` (SUPERSEDES the "execution: shadow" disposition for ETH in the prop-WIRING + directional-A/B rows above).** Operator-approved after the directional A/B confirmed ETH stays two-sided (its edge is short-side-dependent). It now emits supervised prop tickets like `trend_donchian_sol` — for a prop account "live" means the Telegram/FCM ping fires automatically; the operator still gates each placement in the Breakout terminal (no broker API), so promoting a marginal-but-consistent edge (EV@1.5% +$1,050, 92% P>0, 4/4 folds, 57% swap drag) onto a manual-bridge ping is low-risk and reversible (flip back to `shadow` + restart). Both prop variants are now `execution: live`; neither needs a `shadow-guard: allow` marker. SWAP-RATE: operator delegated the call to Claude — keep the validated 0.0009/day (~0.09%/day) model assumption (it doesn't gate the supervised-ping POC); confirm the real per-symbol swap from the Breakout instrument spec before sizing real capital (tracked in `PB-20260616-004`). | `config/strategies.yaml`, `config/strategy_{descriptions,changelog}.json`, `tests/test_breakout_prop_wiring.py`, `docs/claude/performance-review-backlog.json`, this file | Tier-3 (config/strategies.yaml live-execution flip). PR #3852; operator-approved 2026-06-17. |
| 2026-06-27 | (Alpaca options Slice 4+5 — options-expression lifecycle close + defined-risk surfacing) | **The Alpaca debit-vertical options-expression account (`alpaca_options_paper`, Slice 3b) gains a CLOSE path and on-screen surfacing — completing the paper pilot.** (4) **Options-lifecycle reconciler** (`order_monitor._reconcile_options_expiry_and_assignment`, scoped to accounts where `options_overlay.account_expresses_options` is truthy): each monitor tick polls Alpaca `/v2/account/activities` (`AlpacaOptionsExecutor.account_activities`, types EXP/OPASN/OPEXC, lookback `OPTIONS_LIFECYCLE_LOOKBACK_DAYS` default 4d) + the open-option snapshot, and closes a journal row whose structure has **concluded** (`options_lifecycle.structure_concluded`: a broker-confirmed lifecycle event AND no remaining open option position — never mere position-absence, the guard against the 2026-06-27 shared-login adoption incident). Realised PnL is sourced from the activities' cash (`realized_pnl_from_activities`: close cash − open debit; a fully-OTM expiry → full debit loss); these rows are now **deferred** in `_sweep_local_pnl_for_unpriced` so the equity entry×exit×qty formula never mis-prices them (the incident's phantom-PnL class). Ambiguous rows (two open rows share an underlying) are left for manual resolution. An active pre-expiry close path exists (`AlpacaOptionsExecutor.close_structure`, per-leg liquidation) but is not auto-invoked (spreads ride to expiry). (5) **Defined-risk surfacing**: `options_overlay.options_structure_dict` persists the leg/strike/net-debit/max-loss/breakeven/expiration geometry in the trade's `notes.options` at open (`execute._log_trade_to_journal` gains `extra_notes` + an adaptive notes cap), and `/api/bot/positions` exposes it as a nested `options` block (`null` for non-options rows), **connection-free** — per-leg live greeks/PnL are a deliberate follow-up (the endpoint never opens a broker socket). System-review note `BL-20260627-OPTIONS-SEPARATE-ACCT`: revisit a dedicated Alpaca paper login vs the shared `alpaca_paper` keys. | `src/units/accounts/{options_lifecycle,alpaca_options_exec,options_overlay,execute}.py`, `src/runtime/order_monitor.py`, `src/web/api/routers/dashboard.py`, `CLAUDE.md`, `docs/claude/health-review-backlog.json`, this file, + tests; dashboard #125 + android #72 (render the `options` block) | Tier-2 (order-path journaling + monitor close path + additive public-API field). PR #4867. |
| 2026-07-02 | (IB Gateway daily-reset retime — BL-20260623-002 root-cause fix) | **`ict-ib-gateway-reset.timer` retimed 05:30 → 06:05 UTC — the one deterministic restart the gateway's whole recovery design relies on was firing INSIDE IBKR's own documented ~03:45–05:45 UTC overnight reset window, not after it, so it raced the outage it existed to fix (confirmed recurring 2026-06-23 and 2026-07-02 by a `/system-review` session that read the timer's own header comment against its actual `OnCalendar`).** `scripts/check_ib_gateway.py` gains `--suppress-window-utc HH:MM-HH:MM` (wired into `ict-ib-gateway-watchdog.service` as `03:45-05:45`): a wedge detected inside that window is still logged/alerted (visibility preserved) but the streak/restart bookkeeping is frozen — not reset — so it resumes counting the instant the window closes instead of burning a restart attempt (and its 20-min cooldown) on an attempt that can't succeed. Narrowly scoped to this one flag; the mid-day reactive auto-heal (BL-20260622-GATEWAY-MIDDAY-WEDGE) is unaffected outside the window. | `deploy/ict-ib-gateway-reset.timer`, `deploy/ict-ib-gateway-watchdog.{service,timer}`, `scripts/check_ib_gateway.py`, `tests/test_ib_gateway_watchdog.py`, `docs/runbooks/ib-integration.md`, `CLAUDE.md`, `deploy/ict-mes-ibkr-pull.timer`, this file | Tier-2 (timer/service change on the gateway VM). Self-deploys via `ict-git-sync` on merge. |
| 2026-07-02 | (Trainer checkpoint/resume + memory guard — BL-20260702-TRAINER-OOM root-cause fix) | **A same-day OOM kill of `ict-trainer.service` used to strand every not-yet-trained manifest until tomorrow's timer fire — the daily cycle globbed the full `ml/configs/*.yaml` fresh every run with no record of prior progress, and the unit had no memory cap (`OOMPolicy=stop` default kills the whole cgroup on any single manifest's OOM).** `scripts/ops/run_training_cycle.sh` now reads/writes `runtime_logs/trainer/cycle_progress_<UTC-date>.json` (per-manifest pending/running/done/skipped/failed, updated before+after each `python -m ml train` call) and only trains manifests not already `done`/`skipped` today; a `flock` on `runtime_logs/trainer/.cycle.lock` prevents a concurrent invocation from racing the checkpoint file. New `ict-trainer-catchup.timer` (`05:00 UTC`, disabled by default in cloud-init, enabled autonomously by Claude) re-invokes the script same-day — a near-no-op on a clean day, a same-day resume on a killed one. `ict-trainer.service` gains `MemoryHigh=4G`/`MemoryMax=5G`/`OOMPolicy=continue` so a single expensive manifest costs one `failed` row instead of the whole cycle. Verified via `TestCheckpointResume` (4 new tests: same-day no-op, killed-subprocess resume, force-restart, concurrent-lockout). | `scripts/ops/run_training_cycle.sh`, `deploy/training-vm-cloud-init.yaml`, `tests/test_run_training_cycle_sh.py`, `docs/ml/training-center.md`, `docs/runbooks/training-vm.md`, this file | Tier-1 (trainer-VM only, no live-VM/order-path impact). Script change ships via the trainer's normal self-pull of `main`; unit/timer activation (`daemon-reload`, `enable --now ict-trainer-catchup.timer`, the new `ict-trainer.service` resource properties) via an autonomous `trainer-vm-diag-request` post-merge — no operator approval needed per the VM-authority split. |
| 2026-06-07 | S-MLOPT-CLOSEOUT-2026-06-07 | **Retroactive consolidated row for the 2026-06-07 closeout (deferred at session-end per `BL-20260607-006`, filed 2026-07-06 by `/system-review` weekly).** Four items shipped that session without their own arch-log row: (1) **S-MLOPT-S18** — champion-challenger promotion-readiness orchestrator (trainer-side, standalone systemd unit) that surfaces shadow/advisory promotion candidates. (2) **S-MLOPT-S16** — ADWIN drift-triggered retraining tooling (trainer-side): detects feature/score drift and schedules an out-of-cycle retrain instead of waiting for the daily timer. (3) **S-MLOPT-S12 Part B** — new `trade_journal.db::account_context_snapshots` table + a best-effort `Coordinator` writer hook (`src/units/accounts/context_snapshot.py`) capturing per-signal pre-decision account state (equity, daily PnL, daily equity-high, drawdown%, open-trade count); observe-only, gated by `ACCOUNT_CONTEXT_SNAPSHOTS_DISABLED` (default on). (4) **PERF-20260601-006 Phase 3** — the regime-router hard-gate runtime path (`config/regime_policy.yaml` OFF-cell enforcement), at the time gated by `REGIME_ROUTER_ENABLED`/shadow-log-only default (later flipped baseline-on at the Design-A vol-gate go-live, 2026-06-28 — see that row). All four are detailed in `docs/sprint-logs/S-MLOPT-CLOSEOUT-2026-06-07.md`; `CLAUDE.md` Env Variables + API tables were updated in-session for both new env-var gates and the new table. | `ml/` (trainer-side S18/S16 tooling), `src/units/accounts/context_snapshot.py`, `src/core/coordinator.py`, `trade_journal.db::account_context_snapshots` (new table), `config/regime_policy.yaml`, `docs/sprint-logs/S-MLOPT-CLOSEOUT-2026-06-07.md`, this file | No new operator impact beyond what shipped 2026-06-07 (already deployed and stable) — this row only closes the doc-freshness gap so the change log matches what's actually running; `arch-doc-guard` did not block any of the four PRs since none touched an arch-doc path directly. |
| 2026-07-07 | (IBKR equity/ETF STK contract support, steps 1-5) | **New per-symbol IBKR instrument-type resolver — `ib_paper` can now build BOTH futures and equity/ETF contracts on one account/clientId.** `docs/integrations/ibkr-equity-etf-support-DESIGN.md` (operator-approved 2026-07-07: all 10 alpaca ETFs, reuse `ib_paper` rather than a new account, keep the existing Alpaca/yfinance signal-candle source and route only execution to IB). (1) New `config/instruments.yaml::instruments.<SYM>.ib` block (config-driven `{sec_type: FUT\|STK, exchange, primary_exchange, currency}`) + resolver `src/units/accounts/ib_instruments.py::ib_instrument_spec()` — the single source of truth for "is this symbol a FUT or a STK on IBKR, and on which exchange", falling back to the legacy hardcoded `{MES:CME, MGC:COMEX, MHG:COMEX}` map for back-compat. (2) `IBClient._build_contract` gains a STK branch (`Stock(sym,'SMART','USD',primaryExchange=...)` + `qualifyContracts`) alongside the unchanged futures path; the per-symbol contract cache now matters more since one clientId can hold both a FUT and a STK contract. `tick_size_for` resolves the standard equity penny tick instead of falling through to the MES 0.25 default. (3) `Coordinator.multi_account_execute` resolves `market_type`/`whole_units` PER ORDER (symbol-aware, via `ib_instruments.ib_order_market_type()`) instead of trusting the account's static `market_type: futures` — an IB equity order now takes the whole-SHARE sizing path (round-up-to-1-share relaxation + margin/buying-power cap), MES/MGC/MHG keep the unchanged strict whole-contract path. NOT included: the `accounts.yaml` wiring that actually routes ETF strategies onto `ib_paper` (Tier-3, pending the mandatory `scripts/prop/account_compat_matrix.py` evidence run + explicit operator approval) and live paper verification — tracked in `docs/claude/performance-review-backlog.json::PB-20260707-IBKR-STK-ETF-SUPPORT`. | `config/instruments.yaml`, `src/units/accounts/ib_instruments.py` (NEW), `src/units/accounts/ib_client.py`, `src/core/coordinator.py`, `tests/test_ib_instruments.py` (NEW), `tests/test_ib_integration.py`, `tests/test_ib_sizing_and_data.py`, `docs/claude/performance-review-backlog.json`, this file | None on live-VM behaviour yet — purely additive contract-building + sizing-resolution capability; `ib_paper` doesn't route any ETF strategy until the separate Tier-3 accounts.yaml PR merges. MES/MGC/MHG unaffected (same `_build_contract`/whole-contract-sizing path, just resolved from the new per-symbol map instead of a hardcoded dict literal). |
| 2026-07-07 | (IBKR equity/ETF STK contract support, step 6 — `ib_paper` ETF wiring) | **`ib_paper` now trades 4 equity-ETF cells alongside MES/MGC/MHG, gated by the mandatory per-account compatibility matrix.** Completes step 6 of the design (operator-authorized "merge and continue" after the pre-established decisions). `scripts/ops/etf_account_compat.sh`'s `CELLS` array was missing `slv_pullback_1d` + `gdx_pullback_1d` (2 of the 16 alpaca_paper ETF cells) — added, params mirrored from `gld_pullback_1d`. Ran `ACCOUNTS=ib_paper bash scripts/ops/etf_account_compat.sh` on the trainer VM (issue #5908): 13/16 cells scored (3 skipped — no trainer-VM candle CSV for TQQQ/QLD/GDX), and **only 4 scored ROUTE against `ib_paper`'s own ruleset** (`risk_pct: 0.015`, far more aggressive than `alpaca_paper`'s 0.3% per-cell harness assumption): `spy_trend_long_1d`, `qqq_trend_long_1d`, `iwm_trend_long_1d`, `tlt_pullback_1d` (P(breach) 0.005–0.042, survival 1.0 on all four). The other 9 scored cells SKIPPED at that risk_pct — the same failure class as the TQQQ/QLD-on-`alpaca_live` gate in `PB-20260630-002` (a real edge still trips the breach cap at a risk_pct this high). Wired **only the 4 ROUTE cells** onto `ib_paper` (`config/accounts.yaml::ib_paper.strategies` += the 4 names, `.symbols` += `[SPY, QQQ, IWM, TLT]`); the 9 SKIP cells and 3 no-data cells stay off `ib_paper` this pass — full rationale recorded inline in the `accounts.yaml` comment and in the backlog item. Live paper verification (design step 7 — place → journal → monitor → close a real fill) is the remaining follow-up. | `config/accounts.yaml`, `scripts/ops/etf_account_compat.sh`, `tests/test_ib_integration.py`, `docs/claude/performance-review-backlog.json`, this file | Live VM (next deploy): `ib_paper` starts evaluating SPY/QQQ/IWM/TLT signals and can place real IBKR paper-money equity orders for the 4 wired cells, in parallel with the same 4 already trading on `alpaca_paper` — cross-broker fill validation, no new strategy logic. MES/MGC/MHG unaffected. |
| 2026-07-09 | (Full-system audit 2026-07-09 — canonical-doc reconciliation, S-AUDIT-A) | **Reconciled this doc + `ROADMAP.md` against config/code on disk after Phase-0 of the full-system audit found material drift in the #2/#3 yardsticks.** Fixes: the "12 strategies registered (verified 2026-06-10)" count → **48 cells**, and the exhaustive per-cell enumeration in Step 2 replaced with a family-level *shape* + a pointer to the authoritative source (`config/strategies.yaml` / `/api/bot/strategies`) so the prose can't re-drift; the stale per-cell gate claims corrected (`squeeze_breakout_4h` is `execution: live`, re-promoted 2026-06-23 operator-approved, NOT shadow; `turtle_soup`/`ict_scalp_5m` are shadow, not "all live"); the 2026-05-24 "IBKR offline pending approval" note retired (MES/MGC/MHG + the 2026-07-07 ETFs execute live on `ib_paper`); the Step-3 "bybit_1/bybit_2 are mirrors" claim corrected to the 2026-06-02 winners-only divergence; the Step-6 "Real-money Alpaca remains gated" note superseded (`alpaca_live` is a live real-money book, operator-approved). The `_DRY_RUN_OVERRIDES`/`set_account_dry_run()` "deletion never landed" self-contradiction resolved in favour of reality (deleted; regression test asserts absence). Residual tail completed in the follow-up S-AUDIT-A PR: the Step-6 Alpaca prose (still reading "Real-money Alpaca remains gated") corrected to `alpaca_live` live-real-money; the stale breaker line-number (`coordinator.py:1669-1689` → symbol-anchored `_EXCHANGE_REJECTION_COUNTS` reference); the equity-penny-tick note added for `ib_paper`'s STK/ETF cells; the repo-map omissions filled (IB market-data connector, the broker clients, a `src/prop/` prop-executor row); plus the `ROADMAP.md` M15 `alpaca_live` SPLG/IAUM sub-$100-proxy detail (D9) and the stale "next is WS5-B-PART-2" AI-traders queue note (D10 — it closed 2026-05-10). No code/config changed — documentation-hygiene only (field-beats-comment; the field changes were all operator-approved). Audit program doc: `docs/audits/full-system-audit-2026-07-09.md`. | `docs/ARCHITECTURE-CANONICAL.md`, `ROADMAP.md`, `docs/CLAUDE-RULES-CANONICAL.md` (Phase-0 rule fixes R1-R5), `docs/audits/full-system-audit-2026-07-09.md` | Tier-1 (docs only; no runtime/order-path/config change). |
| 2026-07-15 | M22 D2 — market-neutral pairs sleeve (NEW isolated 2-leg order path) | **A NEW order path distinct from `multi_account_execute`.** The winner of the M22 small-TF research is a market-neutral crypto cointegration-pairs sleeve — a pair is TWO simultaneous opposite legs, which does not fit the single-symbol intent model. So it runs as its own once-per-tick hook `src.units.strategies.pairs_executor.run_pairs_tick` (prop-bridge pattern), called from `src/main.py` after `run_monitor_tick` — NOT through the coordinator. Config is a dedicated `config/pairs.yaml` (the 4 validated pairs SOL/BTC, BNB/BTC, ETH/BTC, SOL/ETH; each carries the sanctioned `execution: shadow|live` gate, `account_id`, params). Per closed 1h bar per pair: fetch both legs' candles → reconstruct open-state from journal-durable `order_packages.meta` → `decide_pair` (pure) → for an `execution: live` pair place BOTH legs via `_log_new_order_package` + `execute_pkg` (reusing the validated placement + atomic SL/TP + journal-write), linked by a shared `meta.pairs_group_id`, with a leg-imbalance unwind if the 2nd leg fails; close flattens both legs. Legs are journalled with per-leg strategy names `pairs_<name>_a`/`_b`, which `pipeline.monitor_unit_for` resolves to `pairs_executor` (whose `monitor()` returns None — the executor owns the joint spread-exit; the per-package monitor cleanly no-ops on a pairs leg, the wide per-leg catastrophe SL/TP is the last-resort net). Observe-only soak `src.runtime.pairs_soak` → `runtime_logs/pairs_soak.jsonl`, surfaced Tier-1 read-only at `GET /api/bot/pairs/soak`. `BNBUSDT` added to `config/instruments.yaml` (BNB/BTC leg; reporting/routing only, not in any account's `symbols` roster). Shipped foundation at `execution: shadow` (#6519) then flipped all 4 to `execution: live` on `bybit_1` (Bybit demo / paper venue) operator-approved (#6521). | `src/units/strategies/pairs_executor.py` (NEW), `src/units/strategies/pairs_engine.py` (NEW, #6518), `src/units/strategies/pairs_sizing.py` (NEW, #6518), `src/runtime/pairs_soak.py` (NEW), `src/web/api/routers/pairs.py` (NEW), `src/web/api/main.py`, `src/main.py`, `src/runtime/pipeline.py`, `config/pairs.yaml` (NEW), `config/instruments.yaml`, `CLAUDE.md`, this file | Live VM (next deploy): the pairs sleeve places real 2-leg orders on `bybit_1` **paper** money on a cointegration entry signal — a NEW order path, isolated from the single-symbol flow. Real-money/paper KPIs unaffected (paper account). Rollback: set a pair back to `execution: shadow` in `config/pairs.yaml` (or delete the file) — one-line, no redeploy. Tier-3, operator-approved. |
| 2026-07-16 | S-PAPER-PORTFOLIO — live-portfolio-mirror paper accounts + `paper_role` axis | **Two new PAPER accounts that mirror the *actual live-traded portfolio*, so the real portfolio's performance + risk-management plumbing can be read on paper money without the small-account trading constraints of the real books and without the full soak-roster noise.** (1) `config/accounts.yaml::bybit_portfolio` — Bybit DEMO (paper), `account_class: paper`, mirrors `bybit_2`'s winners-only roster + symbols + linear-perp/3× profile; keys `BYBIT_API_KEY_3`/`_SECRET_3` (reutilized "bybit 3" demo keys, secret auto-derived). (2) `config/accounts.yaml::alpaca_portfolio` — Alpaca PAPER host, `account_class: paper`, dedicated login `ALPACA_API_KEY_PAPER_PORTFOLIO`/`ALPACA_API_SECRET_KEY_PAPER_PORTFOLIO`, mirrors `alpaca_live`'s roster + symbols **minus the affordability proxies** `splg_trend_long_1d`/`iaum_pullback_1d` (SPLG/IAUM) — operator-approved divergence: those proxies exist only for the ~$150 real account's whole-share affordability, so running them alongside the primaries (SPY/GLD) on a large paper balance would double S&P/gold exposure. Both are `mode: live` (paper money executes). No new tick-loop symbols (all already in the union) and no `strategies.yaml` change (rosters are all `execution: live`, except `ict_scalp_5m` which shadow-logs on `bybit_2` too). (3) NEW optional per-account field **`paper_role: portfolio | soak`** (absent ⇒ soak) — distinguishes the live-PORTFOLIO mirror from a data-only SOAK book (`bybit_1`/`alpaca_paper`/`ib_paper`/`alpaca_options_paper`); surfaced on `/api/bot/config` (added to `_ACCOUNT_PUBLIC_FIELDS`). Consumer semantic (operator directive): the dashboard/Android **"Paper" view scopes to `paper_role: portfolio`**; soak books appear only on the Accounts page. (4) `sync-vm-secrets` OPTIONAL set + steps extended with the 4 new secret names. | `config/accounts.yaml`, `src/web/api/routers/bot_config.py`, `.github/workflows/sync-vm-secrets.yml`, this file (+ dashboard/Android UI PRs) | Live VM (next deploy): after `sync-vm-secrets` lands the 4 keys in `.env`, then `pull-and-deploy`, the two paper-portfolio accounts start trading the mirrored rosters on paper money. Real-money KPIs unaffected (paper). Rollback: delete the two account blocks. **Bybit key IP-allowlist: add the live-trader egress IP `141.145.193.91`.** Tier-3 (config/accounts.yaml) — operator-approved. |
| 2026-07-22 | M27 P1 — 15m scalp legs (paper soak) | **Six new ICT-scalp cells wired for a paper soak on `bybit_1`.** The M27 small-TF research added `ict_scalp_{sol,xrp,avax}_5m` + `ict_scalp_{xrp,eth,sol}_15m` (roster 48 → 54). All are `execution: live` + `enabled: true` but routed **only** to `bybit_1` (Bybit demo / **paper**) — absent from real-money `bybit_2`/`bybit_portfolio`, so it is a deliberate paper-soak, not a real-money change. Signal builders registered via the named `_ict_scalp_variant_builder` (`strategy_signal_builders.py`), in the intent roster (`intent_multiplexer.py`) + monitor registry; symbol pinned from each cell's `symbols:`, no hidden gate. Operator-approved paper soak 2026-07-22 (`docs/research/M27-P1-15m-promotion-proposal-2026-07-22.md`). | `config/strategies.yaml`, `config/accounts.yaml` (bybit_1 roster), `src/runtime/strategy_signal_builders.py`, `src/runtime/intent_multiplexer.py`, this file | Live VM: `bybit_1` (paper) evaluates the 6 new scalp legs; real-money KPIs unaffected. Rollback: `enabled: false` on the cells. Tier-3, operator-approved paper soak. |
| 2026-07-23 | M28/M29 — macro/value thesis subsystem + system-dynamics engine (NEW, OFF-VM/observe-only) | **A substantial new, fully ISOLATED subsystem** (no live order path; import-linter-locked out of Execution). **M28** (`src/units/strategies/macro_thesis/` — `thesis_engine`, `thesis_store`, `event_store`, `event_calendar`, `valuation_feed`/`valuation_store`, `fred_adapter`, `thesis_backtest`/`thesis_replay`, `thesis_tick`): a macro/value trade-thesis former — point-in-time valuation snapshots (FRED + non-FRED sources), an event subsystem, a rule-based thesis former, and a no-lookahead P4 thesis backtest. Wired live ONLY as the best-effort once-per-tick `run_macro_thesis_tick` hook in `src/main.py` (places no order — P5 executor unbuilt). Gate `config/macro_theses.yaml::sleeve.execution: shadow`; eventual venue `alpaca_options_paper` (paper). Stores are file-backed JSONL (`comms/macro/`, `runtime_logs/*_soak.jsonl`) via `src.utils.paths` — not yet DB tables. **M29** (`src/sysdyn/`): a pure system-dynamics engine (identify/structure/gas-storage seed) — shipped, import-linter-locked, tested, NOT yet tick-wired (P1a pure package; wiring is backtest-gated P3+). Grading workflows: `m28-value-grade` + `m31/m32/m33/m34-*-grade` + `macro-valuation-{snapshot,backfill}`. Full design: `ROADMAP_MACRO.md`. | `src/units/strategies/macro_thesis/*` (NEW), `src/sysdyn/*` (NEW), `config/macro_{events,theses,valuation}.yaml` (NEW), `scripts/macro/*`, `.importlinter` (macro_thesis/sysdyn purity contracts), `.github/workflows/{m28-value-grade,m3{1,2,3,4}-*-grade,macro-valuation-*}.yml`, `ROADMAP_MACRO.md` | **None on live-VM order path** — observe-only tick hook + off-VM research/grading only. No web-API router (so no `CLAUDE.md` API-table entry). Rollback: the tick hook is best-effort try/except; `sleeve.execution` flip is Tier-3 + P4-gated. |
| 2026-07-26 | Full-system audit 2026-07-26 — canonical-doc + observability reconciliation | **Periodic full-system audit (all 3 repos, both VMs, canonical store).** Verdict: recent infra (M28/M27/M26/M0a-b) is **compliant** (zero Prime-Directive/Tier-3/isolation violations; 19/19 CI guards + ruff green; layer-guard enforcing). Doc/observability fixes landed this pass: (A2) this M28/M29 + M27 change-log documentation + Repo-Map row; (A4) `alpaca_live` corrected to its shelved `dry_run` state (was overstated as live real-money); (A1) strategy count 48 → 54; (A3) `layer-guard`/import-linter + `REQUIRED_CONTEXTS` added to the CI-guard list; (WS-B) diag `_CANONICAL_UNITS` gained the 3 data-ingest timers (`ict-exchange-{fills,funding}-pull`, `ict-mes-ibkr-pull`) + dropped retired `ict-heartbeat.service`; `replay-pregate-nightly` ref → `main`; 2 missing labels bootstrapped. Surfaced to operator (not self-fixed): `ict-mes-ibkr-pull.service` in `failed` state; 352 Claude-pings stranded in the pre-migration repo-path inbox; recurring bybit_2 smoke-test `place_order` NoneType failures. Program doc + per-file coverage: `docs/audits/full-system-audit-2026-07-26.md`. | `docs/ARCHITECTURE-CANONICAL.md`, `src/web/api/routers/diag.py`, `.github/workflows/{replay-pregate-nightly,bootstrap-labels}.yml`, `docs/audits/full-system-audit-2026-07-26.md`, `ROADMAP.md`, the three review backlogs | Tier-1 (docs + diag read-surface observability + CI workflow config). `diag.py` change ships via `ict-git-sync`; makes the 3 ingest timers queryable on `/api/diag/services`. No order-path/config-gate change. |
| 2026-08-12 | M20 exit-loop decouple — **exit evaluation leaves the trader tick for its own daemon thread** | **The trader is no longer a single-threaded loop.** Exit evaluation (`monitor.strategy_monitor_loop`) moved off `src/main.py`'s tick onto a **daemon loop** (`_exit_loop`), period-targeting at `EXIT_LOOP_INTERVAL_SECONDS` (default 30 s). ⚠️ **THE GO-LIVE HEADROOM NO LONGER HOLDS — DO NOT QUOTE IT** (corrected 2026-08-16, `BL-20260816-EXIT-EVAL-INTERVAL-AT-60S-REQUIREMENT`). This row read "re-evaluated every **30.2 s observed** … worst observed interval **34.1 s**, meeting the operator's standing 60 s exit-evaluation ask with 43.1% headroom"; that was the go-live measurement and is now **stale in the dangerous direction**. Measured 2026-08-16T05:39Z over **n=694** passes on one process: `monitor.strategy_monitor_loop` **28852.0 ms mean / 58940.8 ms max**. Since the interval is `max(interval, pass)`, the worst observed inter-evaluation interval is **58.9 s against the 60 s ask — 1.1 s of margin, not 43%**. ⚠️ **The "trend across every reading" this row briefly asserted does NOT hold** (corrected 2026-08-16, same day, against a second process): that series **mixed means with maxima**, and **compared maxima across different n** where a maximum grows with sample size from a fixed distribution anyway. Separated, the means are 22.4 s (n=55) → 30.2 s → 26.6 s (n=219) → 28.9 s (n=694) → **21.6 s (n=32)** — flat and non-monotonic, newest lowest; the maxima are three points (34.1 s, 58.9 s, **41.5 s at n=38**). The 58940.8 ms observation stands and is the reason this matters; the supported reading is a **fat tail finally sampled**, not degradation. **Grade this on the MAX, never the mean** — the earlier row `BL-20260814-EXIT-PASS-SLOWER-THAN-M20` was closed on a mean that looked settled while the max kept growing, and until 2026-08-16 `exit_loop_health` could not catch it either (it graded only `fresh`/`stale` at 180 s, so a 59 s pass read healthy). **It now grades the requirement explicitly**, as a SECOND threshold beside liveness: `EXIT_EVAL_MAX_INTERVAL_SECONDS` (default 60 s) against a MEASURED completion-to-completion `max_interval_ms`, published as a four-state `requirement_state` (`within`/`breached`/`not_measured`/`unknown`, `collapsed-state-guard`-registered) that can read `breached` while liveness reads `fresh`, with a once-per-process alert. The pass is **fetch-bound**, so it shares a root with the tick regression and any TTL/fetch change reaches exit decisions. **Only the EXIT half moved**; the 13 reconcilers/sweeps stay inline on the tick, so `order_monitor` remains a tick hook and the exit-coverage invariant (2026-06-15 row) is unchanged in substance — what changed is the THREAD it is enforced from. **Two structural consequences a future session must not re-derive:** (1) **exit-loop liveness is now its own surface.** The external liveness watchdog measures the tick's heartbeat, and its coverage of exit evaluation was never a probe — it was the fact that exit evaluation ran INLINE on that tick. A stalled exit loop is therefore a condition nothing else observes, so `src/runtime/exit_loop_health.py` writes a four-state liveness record (`unknown`/`never_ran`/`fresh`/`stale`, read via `/api/diag/log_file?name=exit_loop_health`); `never_ran` is emphatically NOT healthy and is also what the rollback flag produces. (2) **per-hook cost accounting is now thread-aware** — `tick_cost` segregates off-thread hooks into a separate `offloop_hooks` table by **thread identity**, excluded from `attributed_pct`, because dividing another loop's duration by the main tick's clock is meaningless. Four coupled prerequisites shipped in the same PR because the split is unsafe without them: the active-close marker was per-TICK and crossed both halves at four sites (now lock-guarded + time-bounded); a `tick_cost` accumulator lock (**defensive only — the race was not reproduced**); the thread-identity segregation above; and an IB **`RLock`** (12 of 17 public `IBClient` methods call `connect()`; a plain `Lock` demonstrably hangs the suite). **Rollback is one env flip, no redeploy:** `EXIT_LOOP_DECOUPLE_DISABLED=1` → no thread, the tick calls `run_monitor_tick`, byte-for-byte the prior behaviour. Live-verified on `git_sha 64ee435f` (`offloop_hooks` populated at n=55 with the child absent from the main table — the direct proof segregation works rather than silently no-op'ing; `attributed_pct` 98.4). ⚠️ The design's own margin figures were derived from n=7/n=18 and are **corrected** at n=172 — whole-monitor-on-a-thread peaks at **61.82 s and FAILS the 60 s ask**, the exit half alone cleared by **41.8%** (not 53%) *at that sample — superseded, see the ⚠️ correction above: at n=694 it clears by 1.8%*, and the live loop measured 34.13 s, within 2.2% of the correction. Record: `docs/sprint-logs/S-M20-EXIT-LOOP-DECOUPLE-2026-08-12.md` + `docs/research/M20-exit-monitor-decouple-evidence-2026-08-10.md` §§ 4e–4f. **This does NOT make the tick faster** — it is still 96.5 s mean / 115.7 s max with `pipeline.signal_build` at 53.7% (`BL-20260810-TICK-CHAIN-260S-PER-TICK`, open). | `src/main.py`, `src/runtime/order_monitor.py`, `src/runtime/tick_cost.py`, `src/units/accounts/ib_client.py`, new `src/runtime/exit_loop_health.py`, `src/web/api/routers/diag.py`, `CLAUDE.md`, `ROADMAP.md` | **Tier-2** (live-service change on the money box — merging IS deploying via `ict-git-sync`), operator-approved in-conversation 2026-08-12. No `config/*.yaml`, no strategy params, no risk caps, no account-mode change; no new order path — the same `run_exit_evaluation_tick` runs, on a different thread. |
| 2026-08-27 | R3 offload transport — **a model trained off-box now has a durable path home, and it is not armed** | `.github/workflows/trainer-offload-train.yml` gains an **opt-in `publish` job** (default `false`, so the existing path is byte-for-byte unchanged) that commits the trained run into a NEW tracked artifact, `ml/offload-inbox/` (`index.jsonl` + `<model_id>/<run_id>/{model_state,metrics,manifest}.json`). The trainer's existing 15-min `trainer_git_sync.sh` force-checkout delivers it; a NEW trainer unit `ict-offload-drain.{service,timer}` consumes it. ⚠️ **The drain carries NO registry entry across machines — it RE-REGISTERS on the trainer**, so `model_state_path.resolve()` is trainer-local by construction. That is the fix for Blocker 1 (`ml/experiments/runner.py:422` records the training machine's absolute path; a copied entry would read `/home/runner/work/...`). It is the same shape `scripts/ml/gpu_burst/ingest_bundle.py` already uses for a rented GPU pod. ⚠️ **UNARMED ON BOTH AXES**: the timer is enabled by no installer or cloud-init, and `OFFLOAD_DRAIN_APPLY` must be exactly `1`. Once armed it registers under a NAMESPACED id (`<model_id>-offload`) at a FORCED `candidate` stage — which `ml.shadow.factory` refuses — because a fresh registration defaults to `shadow`, which auto-wires onto every strategy's predictor list. It refuses to refresh an id an operator has advanced past candidate. **No stage-ladder, registry-contract, mirror or order-path change.** | `.github/workflows/trainer-offload-train.yml`, `scripts/ml/offload/{emit_bundle,drain_inbox}.py`, `scripts/ops/run_offload_drain.sh`, `deploy/trainer/ict-offload-drain.{service,timer}`, `ml/offload-inbox/`, `scripts/ci/run_guards.py`, `tests/scripts/test_offload_transport.py` | **None until deliberately armed.** Publishing is per-run opt-in; the drain writes nothing by default. ⚠️ The moment a runner-trained model first joins the live shadow fleet is **TIER-2** and needs an explicit operator OK — it is not part of this plumbing. ⚠️ Nothing here has run outside a sandbox: see `OI-20260827-OFFLOAD-TRANSPORT-HAS-NEVER-CARRIED-A-MODEL`. The first real dispatch on `main` is EXPECTED to report `pending_merge` (exit 1) because the push retargets off a protected branch. |
| 2026-10-08 | PROP-REISSUE | New writer of prop ticket status: `prop-ticket-reissue` system-action moves ONE `suppressed` ticket to `emitted` once its blocker is terminal, rebuilt with the bridge's own sizing (parity with `emit_prop_ticket` tested). | `scripts/ops/prop_ticket_reissue*.{py,sh}`, `system-actions.yml` | A suppressed prop signal can be brought back by a dry-run-first Tier-2 dispatch instead of raw SQL. |
| 2026-10-08 | PROP-SUPERSEDE (lane, Tier-3 hold; operator "Approve as proposed (Recommended)" ~20:03Z) | **A newer same (account, strategy, symbol, direction) signal supersedes a resting, unfilled `placed` entry** (§ "Prop ticket flow", rule 3's one exception). Emission marks the suppressed row `meta.supersede`; the executor cancels the resting entry on its own read, confirms it gone on a re-read, reports the old ticket `skipped: superseded by <new id>`, then posts the new `kind: supersede` report. `prop_supersede.release` runs the reissue checks and `rebuild_fields` and flips the ticket to `emitted`. The tickets API gains a read-only `supersede` field. Any position, possible partial fill, unreadable read or other doubt keeps the block. | `src/prop/{breakout_executor,prop_executor,prop_supersede,prop_report,prop_journal}.py`, `tests/test_prop_supersede.py` | Merged ≠ deployed: the trader (emission) and `ict-prop-executor@<acct>` both need the new code. Closes on observation: a `superseded by` skip followed by the new ticket `placed` on a live executor account. Revert: `git revert` the merge commit. |
| 2026-10-15 | EXIT-PATH-TELEMETRY-LIVE | New journal table `position_path_history`: the append-only per-bar PATH of each open position (one row per `order_package_id` × `bar_ts`), written by the same `record_position_telemetry` hook on the same exit-loop pass and PROJECTED from the `position_telemetry` record (adds `mae_r`, `sl_r`/`tp_r`, `atr`/`atr_source`/`adx`). Observe-only; no rows after the terminal stamp; 90-day retention pruned on the write path; write failures contained per write. Read path `GET /api/diag/position_path_history` (Tier 2.5). Live side of the in-trade exit model's parity check. | `src/runtime/position_path_history.py`, `src/runtime/position_telemetry.py`, `src/units/db/database.py`, `src/web/api/routers/diag.py`, six strategy monitors (one kwarg each) | None to trading — recording only. Operator OK 2026-10-15 ("Build it (Recommended)"). |
| 2026-11-12 | ML-SHADOW-NO-ORDER-HANDLE (lane ML-SERVING-HYGIENE) | **A shadow-stage model gets no handle to the order path, by construction** (operator 2026-11-12, Gates tab: "This should be handled through structuring the functionality correctly, not with a gate"). The signal emitter now stamps a second block, `order_packages.meta.conviction_influencing`, built from `conviction_inputs.influencing_scores(captured)` (the advisory+ subset; no flag, the filter is the construction). The order path reads only that block: `conviction_sizing` (apply path, and `compute_conviction_sizing`'s default) and `allocator_ev.intent_allocation_score` (slice-account capital weights, which before this read the observe-only blend's `inputs_used`, shadow inputs included). `meta.conviction` stays the observe-only blend (soak + analytics) and the flagless annotator still soaks it; `advisory_sizing` already built its model set from advisory-stage registry entries and is unchanged. `build_conviction_inputs`' `influencing_only` flag and `conviction_sizing._shadow_fed` are removed. | `src/runtime/{conviction_inputs,conviction_sizing,strategy_signal_builders,allocator_ev}.py`, tests, this file | Behaviour-preserving, MEASURED 2026-11-12 on the last 80 live order packages (2026-11-05..11-12): 23 carry model_scores, all shadow-only; old-vs-new replay changes 0 sizing convictions and 0 slice-allocation scores (live stamps' inputs_used were c_strat only on all 23). Tier 2, held for the manager. |

---
| 2026-09-02 | — | **Decision prompts move to the dedicated Claude bot, and that bot becomes POLLED.** New `ict-claude-decision-bot.service` + `src/bot/claude_decision_bot.py` poll `TELEGRAM_CLAUDE_BOT_SECRET` and dispatch `wdec` taps into the SAME `telegram_decisions.handle_decision_callback` (imported, not forked; the API route stays the one owner of every refusal). New cross-process contract `src/runtime/telegram_poll_registry.py`: a heartbeat-backed, three-state answer to *is a tap on this bot received?* — `polled_with_handler` / `token_only_not_polled` (we looked) / `unknown` (we could not look), registered with `collapsed-state-guard`. `answerable_route()` prefers the Claude bot ONLY on positive evidence and otherwise falls back to the trader bot loudly, so the wrong chat is never traded for an outage. **Delivery and answerability are different properties**: a token suffices to SEND, but an inline button is inert unless some process polls that bot — a tap then yields a `callback_query` nobody collects, with no error on any surface. | `src/bot/claude_decision_bot.py`, `deploy/ict-claude-decision-bot.service`, `src/runtime/telegram_poll_registry.py`, `src/runtime/telegram_decisions.py`, `src/bot/telegram_query_bot.py`, `src/web/api/routers/diag.py`, `scripts/install_systemd_units.sh` | **A new unit must be installed + enabled on the live VM, and `TELEGRAM_CLAUDE_BOT_SECRET` must be in its `.env`** — an operator action. Until then decision prompts keep arriving on the trader bot (reported, not silent). UNPROVEN on the fleet: no tap has been made on ClaudeBot. |
| 2026-09-06 | MI-139 / WO-20260906-A-BYBIT-REDUCE-ONLY-CLOSE-IS-REJECTED | **The qty-legalization seam covered SIZING and never CLOSING — a Bybit reduce-only close could not be placed.** `execute.close_open_position` builds its Bybit payload as `{"qty": str(qty)}` from the journal's `position_size` and calls `exchange_client.place_order` **directly**, bypassing `_submit_order` — the only Bybit submission path wired to `qty_legalize`. MEASURED: a `bybit_1`/SOLUSDT close was refused 3 consecutive times at 2026-09-06T03:37:22Z on qty `33.299999999999955` (the IEEE-754 residue of `289.4 − 256.1`; Bybit `Qty invalid`, ErrCode 10001) and the position could not be flattened by the normal path. POPULATION for the incidence: `bybit_*`, non-backtest, `position_size > 0`, `trades` ids 4519–5518 (newest 1000 rows, `/api/diag/journal?table=trades&limit=1000`, read 2026-09-06 ~11:02Z), **n = 631 → 9 off-grid = 1.43%**, including a real-money row on `bybit_2`. **Two parts, neither subsuming the other.** (1) `apply_intent_reduce_partial_close` persisted the residual as a raw float subtraction — the ONLY unrounded `position_size` writer, the two siblings that also subtract already round at 8dp/10dp — now `round(x, 8)`, the identity on every legal quantity (finest Bybit step in play is 0.001). (2) NEW `qty_legalize.snap_artifact_qty` repairs an artifact at the wire, **inside the seam** so `qty-legalization-guard` is satisfied rather than worked around, returning three never-collapsed states `snapped` / `unchanged` / `not_graded` (the last covering both *no rule resolved — we did not look* and *genuinely off-step*, both passing through untouched so a real off-step value keeps failing LOUDLY). ⚠️ **IT SNAPS TO NEAREST AND MUST NEVER BE HARMONISED WITH `legalize_qty`, WHICH FLOORS.** Flooring is correct for an ENTRY (realised risk must not exceed the sized cap) and is the OPPOSITE for a CLOSE: flooring `33.299999999999955` to `33.2` under-closes by a full step and orphans 0.1 SOL with no journal row — a loud failure converted into a silent one. The wire string changes on the `snapped` path and NOWHERE ELSE, so the blast radius is structurally bounded to orders the venue rejects today. Also: `config/instruments.yaml` XRPUSDT `min_qty`/`qty_step` 1.0 → **0.1**, MEASURED from Bybit `/v5/market/instruments-info` (read 2026-09-06T11:03:10Z, trainer-vm-diag #11120, run 34029110078). ⚠️ **AVAXUSDT was suspected wrong and is NOT** — its sub-0.1 journal rows all carry `status='rejected'`, i.e. pre-legalization sizes that never reached the venue. **NOT widened** to the two Bybit sibling paths (`modify_open_order`'s `slSize`/`tpSize`; `_bybit_top_up_partial_sl`'s `uncovered`) — no observed failure and both are *protective* paths where a rejection fails a tightening silently; filed instead. | `src/units/accounts/{execute,qty_legalize}.py`, `config/instruments.yaml`, `tests/test_bybit_close_qty_artifact.py` (NEW), `docs/sizing-legalization-DESIGN.md` (§ 3.4, NEW), `docs/claude/work/OPEN-PRS.json`, `docs/claude/health-review-backlog.json`, this file | PR #11125 — **Tier-3, operator-approved 2026-09-06 (both parts, no condition), DRAFT pending the manager routing the merge.** No live-VM behaviour change until deployed. Nothing is currently unflattenable (0 of 29 open rows, read 2026-09-06 ~10:12Z), so this is a fix for the next occurrence. Rollback is a revert; both parts are fail-safe (unresolvable rule → passthrough, byte-identical to the pre-fix line). |
| 2026-09-22 | E27 | **The `/api/diag/journalctl` allowlist gains `ssh.service`, so the `/health-review` breach sweep's MANDATORY sshd/auth source exists at all.** `_CANONICAL_UNITS` in `src/web/api/routers/diag.py` held only this project's own units, and it is EXACT-MATCH, so `unit=ssh` / `ssh.service` / `sshd` / `sshd.service` all returned HTTP 400 `unknown_unit` (measured 2026-09-22, control `unit=ict-web-api.service` -> 200 with journal lines) and that mandatory source had never been satisfiable. The entry is `ssh.service`, MEASURED on ict-bot-arm (Ubuntu 22.04.5): `sshd.service` is a systemd ALIAS and `journalctl -u sshd.service` returns `-- No entries --`, so the alias would answer 200 with `lines: []` — a sweep reporting CLEAN having read nothing. Only that one unit is added; no new route. Like `caddy.service`, it ships no `deploy/` unit of ours, so `check_diag_unit_allowlist.py` does not cover it — hand-maintained. ⚠️ **Read-surface/privacy change:** sshd journal lines carry source IPs and usernames, readable by anything holding the diag bearer — the cost was stated to the operator and accepted. No WRITE route and no secrets returned, so the closed diag-token rotation decision (`docs/reference/diag-access.md`) is not reopened. | `src/web/api/routers/diag.py`, `tests/test_web_api_diag.py`, `.claude/skills/health-review/SKILL.md`, `docs/ARCHITECTURE-CANONICAL.md` | Tier-2 — it changes a live service's read surface, so it is not in effect until `ict-web-api.service` is pulled and restarted. Closes when the probe that 400s today returns 200 with journal lines against the RUNNING web-api, with the `ict-web-api.service` control alongside. No order path, no config gate, no strategy or risk change. |
| 2026-09-22 | E42 | **`config/accounts.yaml::symbols` stops being an execution gate; the tick fetch set becomes `UNION(roster-implied, declared)`.** `src/main.py::_resolve_tick_symbols` built the per-tick symbol set from each account's `symbols:` list ALONE, so a strategy on an account's `strategies:` roster whose symbol nobody had declared there got no candles, no signal and no order — while reading as wired on every surface. A third execution gate in everything but name (Prime Directive rule 6), and the same shape as the 2026-05 `MULTI_SYMBOL_ENABLED` flag that stranded MES, spelled as an omission instead of a flag. It now unions in `_symbols_for_account(...)`, so the ROSTER is the single source of truth for what trades and `symbols:` is a purely ADDITIVE **data-pull** list that legitimately names instruments nothing trades (21 such entries, measured). `intents.supported_symbols()` is widened identically and NOT optionally: `StrategyIntent.__post_init__` raises on an unaccepted symbol, so widening only the fetch set would have converted a silent no-trade into a `ValueError` on the live path. New guard `roster-symbol-reachability` fails a PR whose pull list has fallen behind a roster, and its message blames the PULL LIST — never the leg. PROVEN ADDITIVE over the checked-in config: the global fetch set is 23 symbols before and the same 23 after (0 added, 0 removed); `supported_symbols()` 24 → 24. The field is documented, not renamed — `/api/bot/config` publishes it and the SPA derives its symbol selectors from it. | `src/main.py`, `src/runtime/intents.py`, `src/web/api/routers/bot_config.py`, `scripts/ci/check_roster_symbol_reachability.py`, `scripts/ci/run_guards.py`, `tests/test_roster_symbol_union.py`, `config/accounts.yaml` (comment-only), `CLAUDE.md`, `docs/CLAUDE-RULES-CANONICAL.md`, `docs/TRADE-PIPELINE.md`, `docs/reference/bot-api-reference.md`, `docs/claude/system-actions.md` | No change to what trades today, and that is measured rather than asserted. What changes is that wiring a leg onto a roster is now SUFFICIENT for it to get data — you no longer have to remember a second list, and forgetting it fails CI instead of failing silently. Tier-2: held for operator approval, not deployed. |
| 2026-09-25 | E35 (Tier-3, landing hold) | **Symbol arbitration is PER ACCOUNT; the global election no longer routes.** `intent_multiplexer` still gates once (`intents.gate_intents`, one `regime_hard_gate` row per candidate per tick) and still elects a global headline (audit, signal writer, allocator soak), but the dispatch is now `arbitration_fanout.plan_per_account_election` over the same gated set: each account elects from its OWN declared candidates, and `pipeline._dispatch_rounds` sends one package per distinct elected strategy with `account_scope` = the accounts that elected it (an account is in at most one round → at most one package per tick; a strategy is one package however many accounts elected it). The four per-strategy monocle gates run PER ROUND on the round's own strategy. Retired: `ARBITRATION_FANOUT_MODE` / `ARBITRATION_FANOUT_ACCOUNTS` (ignored, warned once), the all-or-nothing `accepted_rounds` reader and `_round_order_package` (which stamped the global winner's meta under another strategy's name). `arbitration_fanout_soak` is kept as a v4 record graded against the per-account routing (`starved` = elected but in no round — a defect; `global_would_drop` = what the old routing dropped). Replay over 1000 live soak rows: `scripts/research/e35_per_account_election_replay.py`. |
| 2026-10-05 | PHONE-EXEC-1B | **Phone-executed prop account.** `breakout_2` (Breakout 1-Step Turbo $5k, `mode: dry_run`) emits tickets through the unchanged `exchange: breakout` bridge; because the VM's egress is Cloudflare-blocked from the new terminal, an Android app on the operator's phone claims them (`POST /api/bot/prop/phone/claim`, atomic `emitted→claimed`, one attempt per ticket, 3-min watchdog), fills and reads back the order ticket, and reports via `phone/report` (account forced from a per-device token whose SHA-256 fingerprint is the only thing in git). Submit is `live` only when the account is live AND the device is armed; test tickets are always dry. | `src/prop/phone_executor.py`, `src/web/api/routers/prop.py`, `config/{accounts,prop_platforms,prop_phone_devices}.yaml`, `config/prop_rulesets/breakout_turbo_1step.yaml`, `tools/phone-executor/`, `.github/workflows/phone-executor-apk.yml`, `docs/integrations/breakout-phone-executor-DESIGN.md` § 7.11 | Merged ≠ deployed: nothing runs until the web API is redeployed, a device is paired, and the account is flipped by `set-account-mode`. |
| 2026-10-25 | LTR-2-RECORDS (lane, Tier-1) | **Live trade review records layer.** `comms/live_review/reviews.jsonl` (one row per package per review) and `outcomes.jsonl` (one row per reviewed package at close) are append-only and start empty; schema `comms/schema/live_review.schema.json` carries operator Q1 (apply bound 0.25R plus a recorded shadow 0.5R arm on every review) and the ML fields of `docs/plans/ml-claude-distillation-DESIGN.md` § 4.4. Canonical source stays `order_packages` / `trades`, joined on `order_package_id`; unmeasured values are null, never 0. New guard `live-review-records-guard` (`scripts/ci/check_live_review_records.py`, with `--self-test`). | `comms/schema/live_review.schema.json`, `comms/live_review/`, `scripts/ci/check_live_review_records.py`, `scripts/ci/run_guards.py`, `tests/test_live_review_records.py` | None: docs, record files and a CI guard. No `src/`, config or order-path change. Landed with LTR-3 (#20121), which extended the schema (action `no_recommendation`, basis `record_only`, required per-account `account_reads`; `insufficient_n` is never `hold`) and appended the first 9 real rows, which validate. |
| 2026-10-06 | TP-DOCTRINE (lane, Tier-1) | **The TP doctrine is canonical and measured.** Operator directive 2026-10-06 (verbatim in § "TP doctrine"): no fictional take-profits — every leg's bracket carries a real predictive TP at entry, the prediction is re-estimated through the trade and moved via the `tp` verdict path, a momentum/trailing exit does not exempt a leg, and compliance is measured in audits. New guard `tp-doctrine-guard` (`scripts/ci/check_tp_doctrine.py`) grades every (account, leg) routing on `entry_tp` and `tp_revision` and RATCHETS: day-one debt (52 of 52 routings fail revision, 26 of 52 fail entry, measured at `233c9c28`) is carried in a dated visible baseline; the guard fails on NEW non-compliance, debt growth, or a stale baseline line; `--strict` is the audit shape, wired into the `/health-review` compliance-audit rotation. Research units `RQ-20261006-060/061` sweep finite targets for the real-money sentinel legs; pipeline row `PI-20261006-5FUGHVX8-0001` holds the ranked debt list with a disposition per leg. | `docs/ARCHITECTURE-CANONICAL.md`, `CLAUDE.md`, `.claude/skills/exit-refinement/SKILL.md`, `.claude/skills/health-review/SKILL.md`, `scripts/ci/check_tp_doctrine.py`, `scripts/ci/run_guards.py`, `tests/test_check_tp_doctrine.py`, `research/queue/RQ-20261006-06{0,1}.yaml`, `docs/claude/work/pipeline/` | None to what trades today: docs, a CI guard and research registrations only. No order path, config, strategy or param change. The guard blocks a future PR that rosters a leg with a sentinel / no target or a family that cannot move its TP, unless its debt is added to the baseline as a visible line (Tier-3 on real-money / prop). |
| 2026-10-15 | BRACKETS-AS-PREDICTIONS (lane, research registrations) | **Six pre-registered predictive-TP units** `RQ-20261015-cab7-01..06` (roadmap L-ATM): per real-money Bybit leg (ada/xrp pullback 2h, Donchian xrp/eth 4h), a pooled regime-conditioned unit (entry-vol × ADX terciles), and the alpaca 1d pullback family pooled (RQ-20261006-061's follow-on). Instrument `scripts/research/tp_prediction_derive.py` (uncapped config-exact replay, IS-chosen K*, OOS calibration + net R vs the current bracket). `research-script-run.yml` installs `dukascopy-python` for the equity-daily replay. | `scripts/research/tp_prediction_derive.py`, `tests/test_tp_prediction_{derive,units}.py`, `research/queue/RQ-20261015-cab7-0{1..6}.yaml`, `.github/workflows/research-script-run.yml`, `docs/research/RESEARCH-CAPABILITY-INDEX.md`, this file | None on the order path. Any TP change is a Tier-3 proposal after the e35 harness-native confirmation. |
| 2026-10-15 | TP-REACH-FLOOR (lane BRACKETS-AS-PREDICTIONS, Tier-1) | **TP-REACH-FLOOR: a declared target reached by < 10% of the leg's uncapped harness trades grades `entry_tp = unreachable`** (§ "TP doctrine", clause 4). `check_tp_doctrine.py` reads mi307's per-leg reach curve; positive + negative controls in `--self-test` and pytest; the six prop routings re-baselined R → ER (the guard got stricter, the roster did not change). | `scripts/ci/check_tp_doctrine.py`, `tests/test_check_tp_doctrine.py`, this file | None on the order path: a CI guard. No config, roster or TP changed. |
| 2026-10-07 | TP-DOCTRINE (lane, Tier-3 hold) | **TP doctrine B1 — the TP-revision mechanism.** New `src/runtime/tp_revision.py` owns the verdict contract (`{"tp", "tp_reason"}`), the declared-rule registry and `plan_tp_revision` (through-price refusal, venue-cap clamp from the current price). `monitor_verdict` carries `tp_reason`; `order_monitor` logs and pings it. `prop_trail` gains a TP-only amend step for adapters declaring `TP_AMEND_SUPPORTED` (`dxtrade_api`); browser `dxtrade` declares False (rollout guard). `tp-doctrine-guard` now requires produced-and-consumed (declared registered rule + `plan_tp_revision`/`merge_verdict` in `monitor()` + per-platform prop path). | `src/runtime/tp_revision.py`, `src/runtime/monitor_verdict.py`, `src/runtime/order_monitor.py`, `src/prop/prop_trail.py`, `src/prop/platform/{base,dxtrade,dxtrade_api}.py`, `scripts/ci/check_tp_doctrine.py`, `tests/test_tp_revision_contract.py` | None on merge: no leg declares a `tp_revision` rule, so no TP moves. Guard counts unchanged (52 routings, 0 compliant) except velotrade_1's path now reads `plumbed`. |
| 2026-10-07 | TP-DOCTRINE (lane, Tier-3 hold) | **TP doctrine B1, rule 1 — `donchian_measured_move`.** `tp_revision.measured_move_path` (pure, index-based) + the registered rule; `trend_donchian.monitor()` merges the declared revision into its verdict (trail extracted to `_trail_verdict`, unchanged) and `order_package` threads `tp_revision` into meta; `scripts/backtest_trend.py` gains `--tp-revision/--tp-revision-width-mult` (default off, byte-identical; reports applied and cap-bound revisions); `scripts/research/tp_revision_sweep.py` grades it on the four money legs under `RQ-20261007-080`. | `src/runtime/tp_revision.py`, `src/units/strategies/trend_donchian.py`, `scripts/backtest_trend.py`, `scripts/research/tp_revision_sweep.py`, `research/queue/RQ-20261007-080.yaml`, `tests/test_tp_revision_donchian_rule.py` | None on merge: no leg declares the rule. Guard: the 29 trend_donchian-unit routings read `rule_undeclared` instead of `no_tp_verdict`; 0 compliant, baseline unchanged. |
| 2026-10-22 | TPX-PULLBACK-PRODUCER (lane, Tier-2 hold) | **TP doctrine B1, rule 2 — `tp_extend`.** `tp_revision.tp_extend_path` (pure, bar-replayed) + the registered rule; `htf_pullback_trend_2h.monitor()` merges the declared revision into its trail verdict and `order_package` threads `tp_revision` (+ `trend_lookback` when declared) into meta. Parity with `backtest_pullback.py` cell X6 is pinned on a seeded fixture. | `src/runtime/tp_revision.py`, `src/units/strategies/htf_pullback_trend_2h.py`, `tests/test_tp_revision_pullback_extend.py` | None on merge: no leg declares the rule. Guard: the 20 htf_pullback-unit routings read `rule_undeclared` instead of `no_tp_verdict`; 0 compliant, baseline unchanged. |
| 2026-10-07 | PROP-FLOW-SEPARATION (lane, Tier-2) | **One prop ticket state machine per executor type** (§ "Prop ticket flow"; operator directive 2026-10-07 verbatim there). `src.prop.platform.ticket_flow()` classifies each prop account `rest` / `phone` / `browser` / `manual` from `config/prop_platforms.yaml` (browser accounts declare `ticket_flow`; a test fails on any undeclared prop account). An expired ticket with no logged fill is now terminal `expired` (or the REST executor's `skipped expired unplaced; …`) on every path and never blocks a re-ticket; `STALE_PROMPT_GRACE` is retired. Machine (`rest`/`phone`/`browser`) tickets get no Yes/No keyboard, no expiry or invalidation prompt, and `propexp:*` taps on them are refused. Manual tickets get one "recorded as NOT placed" notice with a single late-fill button. Every sweep write and tap is a compare-and-set (`prop_journal.transition_ticket_status`). The busy-symbol guard keeps blocking on a real open position, `placed` / `awaiting_report`, and now a phone `claimed` attempt. Builds on #16947 (REST expiry terminal). | `src/prop/{platform/__init__,prop_expiry_prompt,prop_invalidation_prompt,breakout_executor,breakout_notify,prop_journal,prop_reconcile}.py`, `tests/test_prop_flow_separation.py`, `tests/test_prop_{expiry_prompt,reticket_stale_prompt}.py`, this file | Merged ≠ deployed: needs a restart of the live trader (the sweep, the guard and the ticket keyboard run there) and of the prop bot for the callback change. Closes on observation: the next unplaced expiry on velotrade_1 or breakout_2 does not suppress the following signal. Revert: `git revert` the merge commit. |
| 2026-10-09 | DAILY-DD-SWITCH | **Account-level daily-drawdown switch** — rule 7's one sanctioned automatic off (operator verbatim in `docs/CLAUDE-RULES-CANONICAL.md`). New `config/accounts.yaml::<acct>.risk.daily_dd_switch` (`armed` defaults `false` in code; every non-retired account carries an explicit block). Per-trade `RiskManager` refusal `DAILY_DD_SWITCH` on NEW entries only (reduce-only passes; never a `mode:` flip); one alert on trip, one on reset, one red flag after 3 unreadable checks. Folds in and retires the always-on DAILY_LOSS_CAP / INTRADAY_DRAWDOWN refusals, the daily-loss sizing clamp and `daily_cap_alert`. Surfaced on `/api/bot/config` `accounts[].daily_dd_switch`. | `src/units/accounts/{daily_dd_switch,risk,prop_risk}.py`, `src/core/coordinator.py`, `src/runtime/execution_diagnostics.py`, `src/web/api/routers/{bot_config,diag}.py`, `config/accounts.yaml`, docs, tests | Disarmed by default: no account refuses on a daily loss until PR 2 arms them; the old caps stop refusing as soon as PR 1 deploys. |
| 2026-10-11 | ROADMAP-LOOP | Roadmap ↔ work-queue ↔ architecture loop written into the manager skill; roadmap made machine-checkable (`docs/roadmap/milestones.yaml`, `scripts/ops/roadmap_map.py`, `roadmap-map-guard`); this map gains § "Promotion ladder, mandates and the roadmap loop". | `docs/ARCHITECTURE-CANONICAL.md`, `ROADMAP.md`, `docs/roadmap/milestones.yaml`, `scripts/ops/roadmap_map.py`, `.claude/skills/manager/SKILL.md` | None on the order path; Tier-1 docs/tooling. |
| 2026-10-12 | PAIRS-ALPACA-BUILD (lane, Tier-3 hold) | **The isolated pairs order path gains a SESSION venue (Alpaca) — GLD/GDX on `alpaca_paper`, Stage-1 soak.** Operator decision 2026-10-12 ("Build, paper soak"), evidence RQ-20261007-025 PASS. Same engine and `decide_pair`; `run_pairs_tick` routes a pair whose account is Alpaca through `src/units/strategies/pairs_venue.py`: decide only inside the last `decision_window_minutes` of RTH (venue clock `AlpacaClient.clock`) on the forming daily bar, because the harness fills at the close; `max_hold_bars` / `cooldown_bars` counted in TRADING bars off candle timestamps; whole shares; short legs refused before sending on account `shorting_enabled` or asset `shortable`/`easy_to_borrow` (`AlpacaClient.asset_short_status`); pair scaled to Reg-T buying power; a pair refused when a leg symbol carries a directional open row (per-symbol netting). New per-pair config keys: `account_id` (already read), `cooldown_bars`, `leg_tp` (`backstop` default · `spread_target` = each leg's TP is the price that closes the predicted reversion gap, revised every bar via `execute.modify_open_order` — TP doctrine), `decision_window_minutes`. Every NEW pair (any venue) now reads the account `daily_dd_switch` (it bypasses `RiskManager.evaluate`) — an intended behaviour change for the Bybit sleeve. Paper-only is enforced in code: `pairs_venue.pairs_account_refusal` refuses any pair whose account is not `account_class: paper` or is a Stage-2 mirror (`paper_role: portfolio`). Session-venue half-open cleanup sends closes only in RTH; the in-window decision bar is always today's session bar (forming bar, else appended from `AlpacaClient.latest_trade`, else no decision). | `src/units/strategies/pairs_venue.py`, `src/units/strategies/pairs_executor.py`, `src/units/strategies/pairs_engine.py`, `src/units/accounts/alpaca_client.py`, `config/pairs.yaml`, `tests/test_pairs_alpaca_venue.py`, `docs/reference/signal-catalog.yaml` | On merge + deploy: `pairs_gld_gdx` decides on `alpaca_paper` (PAPER money) once per session in the close window. Bybit pairs unchanged except the daily-DD read on new opens. Not deployed or observed as of this row. |
| 2026-10-15 | TELEGRAM-RESTART-MSG (lane, Tier-2 hold) | **One trader-restart ping replaces two.** The S-021 flat per-strategy package list and the Sprint A-3 Bybit-only ghost alert become ONE SYSTEM-channel message (kind `restart`): line 1 a ✅/❌ headline with the problem count, line 2 the restart CAUSE, then per-venue `<blockquote expandable>` sections (shared `telegram_format.render_html_fitted`). Every `mode: live` account is reconciled broker ↔ journal (positions / tracked / SL+TP at broker MEASURED from the read-only order surfaces; ghosts, untracked and missing brackets named; an unreadable account is `— (could not read)`, never 0). The unmeasured claim "Bybit holds SL/TP at the broker for every open position" is removed. A clean deploy/manual restart sends a compact two-line form. **New inter-process contract:** `runtime_logs/trader_restart_intent.json`, written by `deploy_pull_restart.sh` (deploy, sha, from), `restart_bot.sh` (manual) and `check_heartbeat.py` (watchdog_autoheal), consumed by `src/runtime/restart_cause.py`, which combines it with systemd's journal record of the previous exit (crash / OOM / clean stop) and host uptime (VM reboot); unresolvable → `cause: unknown`. | `src/runtime/{boot_audit,restart_cause}.py`, `src/main.py`, `scripts/deploy_pull_restart.sh`, `scripts/ops/restart_bot.sh`, `scripts/check_heartbeat.py`, `tests/test_boot_audit.py` | Notify path only — no order path, mode or roster change. Boot waits at most 45 s for the report (daemon thread). landed_unproven until the first real restart ping is observed. |
| 2026-10-15 | DATA-STORE-PARQUET-GC (lane, Tier-2 hold) | **Dataset artifact layout gains an optional derived `data.parquet` beside `data.jsonl`.** Builders with `parquet_sidecar = True` (today `market_features` only) write it after the JSONL; `ml/datasets/parquet_sidecar.py::load_dataset_rows` is the one reader (training runner, `oos_edge`, `live_parity`, `market_sequences`) and prefers the sidecar only while its recorded source-JSONL size matches, else reads JSONL. JSONL remains the source of truth; the sidecar is refused (not written) for ragged or mixed-type columns so a read-back row is type-exact. Parity MEASURED on the trainer (#18162): BTC 1h v003 (43,800 rows) and BTC 15m v513 (175,272 rows) PARITY, 391 MB JSONL -> 20 MB Parquet. `scripts/ops/trainer_dataset_gc.py` keep rules now include metadata-input closure, repo refs and nightly literal paths. | `ml/datasets/parquet_sidecar.py`, `ml/datasets/builder.py`, `ml/datasets/families/market_features.py`, `ml/experiments/runner.py`, `ml/promotion/oos_edge.py`, `ml/promotion/live_parity.py`, `ml/datasets/families/market_sequences.py`, `scripts/ops/trainer_dataset_gc.py` | Trainer only; no live-VM or order path. Not merged as of this row. |
| 2026-10-15 | TRADER-RESTART-GATE (lane, Tier-2 hold; operator "Build it (Recommended)") | **A deploy restarts `ict-trader-live` only when the diff touches something the trader loads.** `scripts/deploy_pull_restart.sh` keeps its runtime/non-runtime rule for every unit; for the trader it then restarts iff a path changed since the TRADER's own deployed sha is (a) a `.py` in the static import closure of `src/main.py` (committed `config/trader_import_closure.txt` UNION a live recompute on the VM tree; AST walk incl. function-level, relative, literal `import_module` imports and any string literal naming a repo module or package prefix such as `f"src.units.strategies.{x}"`), (b) a non-`.py` runtime path, or (c) a `.py` outside `src/` and `scripts/`. A running trader is otherwise left up; a stopped/crashed one is still started. **New per-unit marker** `runtime_logs/deployed_sha_trader.txt` (a skipped trader keeps its older sha); `deployed_sha.txt` now means every other unit. The restart intent's `from` is the trader's own sha. `/api/diag/version` gains `trader_git_sha` (from `runtime_status.json::git_sha_running`), `restart_pending_by_unit` and `deployed_sha_by_unit`; the hourly SYSTEM report's "Trader running sha" now reads `git_sha_running` (it read the checkout before). Fail-safe to RESTART on every unsure path (no/unresolvable marker, unreadable/empty diff, missing/unparsable closure, tool error). Guard `trader-import-closure`. Replay (`trader_import_closure.py replay`, first-parent merges 2026-10-08T09:40Z..10-15T09:40Z, per-merge closure): 879 merges, 711 non-runtime, 168 runtime → 49 trader-skip / 119 restart. | `scripts/deploy_pull_restart.sh`, `scripts/ops/trader_import_closure.py`, `scripts/ci/{check_trader_import_closure,run_guards}.py`, `config/trader_import_closure.txt`, `src/web/api/routers/diag.py`, `src/runtime/{hourly_report,restart_cause}.py`, tests | Deploy path only — no order path, mode or roster change. landed_unproven until one skipped and one taken trader restart are observed in the ict-git-sync deploy log. |
| 2026-10-15 | GH-CAPACITY-PR-CI-FANOUT (lane, Tier-2 hold, #18240) | **The required `pytest-run` check now means different things on PRs and on `main`.** On `pull_request` it runs only the import-graph-affected test files (`scripts/ci/pytest_run_scope.py` `classify_affected`), falling back to the full suite on conftest/requirements/`.github`/`scripts/ci`/guard scripts/config-named or every-test modules/fan-in >50%/selector error. On `main` the full suite still runs on push, and a new 30-min `schedule` backstop (`scripts/ci/pytest_run_backstop.py`) runs it on HEAD whenever HEAD's code has no completed full run. That closes a gap: token-merged commits start no run, and the next push's `before...sha` range starts at them. A red push/schedule run pages via `claude-run-failure-alert`. | `.github/workflows/{pytest-run,claude-run-failure-alert}.yml`, `scripts/ci/{pytest_run_scope,pytest_run_backstop,check_cadence_liveness}.py`, `docs/github-actions-workflows.md`, `tests/test_pytest_run_{affected,backstop,scope}.py` | CI only; no live-VM effect. Context names unchanged. Post-merge detection bound ~30 min + suite time + queueing. Diff-scoped guards keep the token-merge gap (pipeline PI-20261015-N6RCMVTJ-0001). |
| 2026-10-15 | SOAK-REDEFINE (lane, governance + guard, landing hold) | **The Stage-1 soak is a MECHANICAL verification passed on 1–2 clean trades — no sample size, no calendar** (operator, verbatim: "A soak is a mechanical verification that was already proven in backtesting, and nothing needs to soak for more than one or two trades"). `SOAKS.json` contracts now carry a mechanical `checklist` and `n_needed` ≤ 2; `soak-contract-guard` refuses `n_needed` > 2 and `end_date` / `duration_days` / `expected_per_week` / `power`. `soak_state.py` grades each closed trade (signal → package, size/side, at-entry SL+TP real and resting — `exit_plan` stop/final, venue ids stamped on Bybit, no `naked_rearm` repair — management, a clean exit reason with a price, pnl + fee recorded), each shadow package (complete, sized, recorded dry) and each live prop signal (`grade_prop_signal`), and computes `passed` / `mechanical_fail` / `in_progress` / `awaiting_first_trade` / `unknown`. All 50 contracts migrated; PASS dispositions cite their trades and `comms/research/soak_mechanics/2026-10-15.json`. Readers moved to the new states: the brief, the work report, the attention watch, the mandate soak snapshot, `MD-S1-CUT-ON-STAGE0-FAIL` `bar.soak_states` (re-mapped `[ready, overdue]` → `[passed, mechanical_fail]`), `prop-roster-gate-guard` (`prop_live` source = n_needed ≤ 2 + checklist). R3 / R5 / live-vs-backtest become ongoing monitoring. `MD-PROMOTE-S1-S2`'s per-leg R3 `consistent` clause is unchanged; its amendment is PROPOSED (`MD-PROMOTE-S1-S2-SOAK-AMEND`). | `scripts/ops/soak_state.py`, `scripts/ops/soak_mechanics_record.py` (NEW), `scripts/ci/check_soak_contracts.py`, `scripts/ci/check_prop_roster_gate.py`, `scripts/ops/{render_daily_brief,work_report,attention_watch,snapshot_soak_state_for_mandate,mandate_resolver,soak_book_grade}.py`, `config/mandates.yaml`, `docs/claude/work/SOAKS.json`, `comms/research/soak_mechanics/2026-10-15.json`, `docs/plans/OPERATING-PLAN-2026-09-21.md`, `CLAUDE.md`, this file | No order-path change. On merge + deploy the brief / work report / Telegram watch show the mechanical states (computed live on the VM). Not deployed or observed as of this row. |
| 2026-10-16 | PROMOTION-BAR-HOLDOUT-1016 (lane, Tier-3 hold) | **Promotion needs a pass on a held-back span** (operator, verbatim on checklist row PROMOTION-BAR-MULTIPLICITY: "From now on, promotion needs a pass on the held-back 25% you just approved. That's one setting tested once, so no deflation is needed. Live legs are not demoted on this number (live net-of-cost results still govern demotion), but all 8 real-money legs get holdout re-runs first."). `MD-PROMOTE-S0-S1` / `MD-PROMOTE-S1-S2` bars gain `holdout_required` / `holdout_min_n: 25`; resolver clause `R-HOLDOUT`: no valid `holdout_confirmation` or too few held-back trades → `NEEDS_DATA` naming the holdout unit, a valid confirmation that failed → `REFUSE`. The ablation harness gains `--grade holdout` (boundary from entry times only; selection on discovery trades only, guarded; the selected arm read once). Holdout re-runs `RQ-20261016-077e-01..08` for the 8 real-money legs. `MD-DEMOTE-S2-S1` unchanged. | `config/mandates.yaml`, `scripts/ops/mandate_resolver.py`, `scripts/research/exit_lever_ablation.py`, `research/queue/RQ-20261016-077e-0{1..8}.yaml`, `docs/plans/OPERATING-PLAN-2026-09-21.md`, this file | No order-path or roster change. Merged ≠ observed: the clause bites on the next promotion the resolver evaluates. |
| 2026-10-16 | PAIRS-ALPACA-BUILD-1016 (lane, Tier-3-by-path hold) | **The pairs session venue (Alpaca) refuses to size on an inflated R unit.** `pairs_engine.entry_signal` sizes and stops on `risk = stop_z · std` of the log-spread; with `hedge_beta: rolling` that std is taken over a series whose β moves every bar, so β drift × the log-price level inflates it and every leg is undersized by the same factor (checklist PAIRS-R-SCALE: ~775x measured in the harness; ~87x on the planted SOL/ETH-like fixture). New `pairs_engine.fixed_beta_risk` = `stop_z ×` std of `logA − β_entry·logB` over the same shift-1 window, β frozen at entry; `entry_signal` reports `risk_fixed_beta` and `risk_scale_ratio`, and every open/skip_size soak row on every venue carries both. `decide_pair(require_fixed_beta_risk=True)` (passed by `run_pairs_tick` for session venues only) returns `skip_risk_scale` and sizes nothing when the ratio is off 1 by more than `RISK_SCALE_TOLERANCE` (1%). `hedge_beta: one` passes by construction. Not a gate: a per-decision refusal on a measured quantity, like `skip_size`. The Bybit sleeve is unchanged (operator 2026-10-16: its paper legs keep running while PAIRS-R-SCALE is fixed); the full fix (freeze β at entry, read stop/revert on the fixed-β spread) lands with the harness fix. | `src/units/strategies/pairs_engine.py`, `src/units/strategies/pairs_executor.py`, `tests/test_pairs_risk_scale.py` | On merge + deploy: `pairs_gld_gdx` soak rows carry `risk_scale_ratio` 1.0; Bybit rows carry the measured inflation. Not deployed or observed as of this row. |
| 2026-10-16 | PAIRS-R-SCALE-FIX-1016 (lane, Tier-3-by-path hold) | **The pairs engine and harness freeze β at entry (PAIRS-R-SCALE fix).** With `hedge_beta: rolling` the rolling-β z only triggers the entry; the R unit (`stop_z ×` fixed-β std over the shift-1 window, = `fixed_beta_risk`), the stop, the reversion z, the timeout exit spread and the spread-target TP are all read on `logA − β_entry·logB`. `OpenPair.beta_entry` carries β_entry; `_place_pair` stamps it in `order_packages.meta`, `_open_pair_from_meta` and the leg-row rebuild restore it, `_revise_leg_tps` uses it. A package stamped before this change has no `beta_entry` and exits on the legacy rolling-β basis its stop was computed on. The harness uses the same `pairs_engine.fixed_beta_window`/`fixed_beta_bar`, so live = harness (paired replay test). Sizing on every venue moves from the inflated rolling-β R unit to the fixed-β one, so Bybit leg notionals grow by the inflation factor (`risk_rolling_beta / risk` on the soak row); `risk_scale_ratio` reads 1. `hedge_beta: one` is unchanged. Harness re-run (Binance Vision 1h 2026-04-19..10-15, configured params, full cost stack): all four Bybit pairs go from +0.14..+0.38 to −0.11..−0.53 net R per trade; cost per trade 0.0006–0.0014 R → 0.44–0.66 R. Research evidence, not a promotion case. | `src/units/strategies/pairs_engine.py`, `src/units/strategies/pairs_executor.py`, `scripts/backtest_pairs.py`, `tests/test_pairs_risk_scale.py`, `tests/test_pairs_engine.py` | On merge + deploy: the first Bybit pair `open`/`skip_size` soak row with `risk_scale_ratio` ≈ 1 and a `beta_entry` field. Not deployed or observed as of this row. |
| 2026-10-18 | DECISION-BAR-CLOSED-1018 (lane, Tier-2 hold) | **The pullback variant builder honours `decision_bar: closed|forming`** (default forming, byte-identical). Until now only `_trend_donchian_variant_builder` read the key, so a `decision_bar: closed` line on `xrp_pullback_2h` / `ada_pullback_2h` would have been a silent no-op. `_htf_pullback_variant_builder` now runs the same closed-bar path: `_closed_window_skip` (no fetch outside the window), cache-bypassed fetch, `_decision_frame` (forming row dropped), `_record_closed_decision` into the on-disk ledger once the decision completed, and the caught-up price check. Evidence for flipping any pullback leg is the holdout unit RQ-20261018-2a10-01 (separate Tier-3 PRs); this PR flips nothing. | `src/runtime/strategy_signal_builders.py`, `tests/test_pullback_decision_bar.py` | None until a pullback leg declares `decision_bar: closed` (Tier-3, operator approval). Not deployed or observed as of this row. |

| 2026-10-15 | NETTED-SLICES (lane, Tier-2 hold) | **Per-strategy slices on one (account, symbol), replacing pick-one on `position_model: slices` accounts** (§ Step 3). Built by EXTENDING existing modules: `positions.py` Option A → per-slice ledger + `admit_slice` (per-trade refusals, delta basis = own slice); `allocator_ev.intent_allocation_score` = the existing `conviction` blend + c_bt + c_live (weights `config/slice_allocation.yaml`). `accounts_in_more_than_one_round` now allows an account in several rounds only when every one allocates it a share, never twice for one strategy. Brackets: existing qty-scoped Partial TP/SL with per-slice leg ids. Opposite slices are admitted only on hedge books. | `src/runtime/positions.py`, `src/runtime/allocator_ev.py`, `src/runtime/arbitration_fanout.py`, `src/runtime/intent_multiplexer.py`, `src/core/coordinator.py`, `src/units/accounts/__init__.py`, `config/accounts.yaml` (bybit_1), `config/slice_allocation.yaml` | `tests/test_slice_*.py`; mirror test `test_mirror_carries_the_same_position_model_as_live`. Live: 1–2 clean multi-slice trades on bybit_1 before bybit_2 + bybit_portfolio. |
| 2026-10-25 | LTR-6R-APPLY-PATH (lane, Tier-3 hold) | The live trade review's apply path is PER ACCOUNT (operator structural directive 2026-10-25: the review acts at the order-package level and never does per-account risk management). A package-level `LiveReviewIntent` (`tighten_sl` · `flag` · `no_action`, with `new_sl`, `review_id`, `packet_sha`, evidence path, `expected_cost_r`) is decided by EACH account's own `RiskManager.approve_amend(intent, view)` → `approve` / `clip` / `refuse` / `could_not_look` + reason (registered with `collapsed-state-guard`; `could_not_look` applies nothing, retries next cycle, ONE flag after 3 consecutive cycles): tighten-only vs the leg's journal stop and resting venue stop, the `min_buffer_atr` noise floor (the larger of `config/live_trade_review.yaml::min_buffer_atr` and the account's own `risk.live_review_min_buffer_atr`; a too-tight ask is CLIPPED to the floor when that still tightens), one amend per package per closed bar [removed 2026-10-29, operator, row REMOVE-PER-BAR-CAP], `mode: dry_run`, and `execution: shadow` (no action). The daily-DD switch does NOT refuse a tighten (manager decision 2026-10-25: a tighten only reduces risk; `evaluate(..., opening=False)` semantics). Every apply is read back (mismatch = `apply_failed`), and the first refuse / no-op / `apply_failed` on a real-money or prop account sends ONE ping. Never a halt, never a `mode:` write. `scripts/ops/live_review_apply.py` then hands an approved level to that account's EXISTING executor: Bybit = the monitor's modify seam on THAT leg + read-back + `trades.stop_loss`/`notes.sl_amends` (provenance `live_review_mandate`)/`notes.sl_floor`; prop VM = `prop_tickets.meta.sl_floor` (projected on `/api/bot/prop/tickets` as `sl_floor`), which `prop_trail.plan_trail(sl_floor=)` tightens TO; phone = `phone_trail.request_sl_tighten` via the one-slot amend channel; Alpaca/other = refused `no_amend_path`. The shared `order_packages.sl` moves only when every trade leg applied the same level; otherwise `order_monitor._apply_update` skips a looser trail candidate on a floored leg (`held_by_floor`, counted as landed) so the amend is never undone. `apply_mode` (`off` · `recommend` · `apply`, global + per-account, committed as `recommend`) is a `*_MODE` selector, never written at runtime; `apply` additionally requires a GRANTED `MD-LIVE-TIGHTEN-SL`. Outcomes are written in the review row's `account_reads`/`disposition` shape to `runtime_logs/live_review/applied.jsonl`. | `src/runtime/live_review_intent.py`, `src/units/accounts/risk.py`, `scripts/ops/live_review_apply.py`, `src/runtime/order_monitor.py`, `src/prop/prop_trail.py`, `src/prop/phone_trail.py`, `src/prop/prop_journal.py`, `config/live_trade_review.yaml` | None until applied: ships as `recommend`, applies nothing without the operator's mandate grant and an `apply_mode: apply` commit. Order-monitor floor branch is inert until a leg carries `notes.sl_floor`. |
| 2026-10-25 | BRACKET-ADVISOR-SHADOW (lane, Tier-2 hold) | Four observe-only columns on `position_path_history`: `advisor_sl_r` / `advisor_tp_r` (the stop / target a confirmed-but-undeclared rule lever WOULD set on that bar, in R from entry, beside the live `sl_r`/`tp_r`), `advisor_source` (`<lever>@<evidence version>;advisor_v<n>`) and `advisor_state` (`computed` · `declared` · `no_lever` · `unmodelled` · `insufficient_data` · `over_budget` · `registry_unreadable` · `error`, never collapsed; all four NULL = the advisor did not run). Computed on the same monitor pass by `src/runtime/bracket_advisor.py`, which replays `scripts/backtest_trend.py`'s chandelier over the CLOSED bars after the entry bar with `trail_levers.effective_trail_mult` + `momentum_levers.live_adx` (SL side) and calls `tp_revision.plan_tp_revision` (TP side). The leg→lever mapping is a structured `advisor` spec on a `passed_unshipped` cell of `docs/research/exit-refinement-coverage.json` (today: `trend_donchian_eth_4h` RQ-20261016-005/M1, `trend_donchian_xrp_4h` RQ-20261016-015/M2, both ADX trail). No exit or order path reads the columns (pinned by `tests/test_bracket_advisor.py`); never raises; one computation per (package, closed bar). Read path unchanged: `GET /api/diag/position_path_history`. Phase 1 (model outputs) not built. | `src/runtime/bracket_advisor.py`, `src/runtime/position_path_history.py`, `src/runtime/position_telemetry.py`, `src/units/db/database.py` (DDL + `_migrate_add_path_history_advisor`), `src/web/api/routers/diag.py` (docstring), `docs/research/exit-refinement-coverage.json` (two `advisor` specs) | None to trading — recording only. Operator OK 2026-10-25 ("Build it (Recommended)"). Needs a trader restart to take effect. |
| 2026-10-26 | LTR-MECHANICS-VENUE-SNAPSHOT (lane, Tier-2 hold) | New journal table `venue_protection_snapshot` (PK `order_package_id` × `account_id`, latest read wins): the resting stop/target the exit loop's three broker sweeps (`_check_broker_naked_bybit_positions` / `_ib_` / `_equity_`) ALREADY read per open position to grade nakedness, kept instead of discarded. `src/runtime/order_monitor._snapshot_venue_read` passes each sweep's coverage dict to `src/runtime/venue_protection_snapshot.record_read`, timed as `tick_cost` hook `monitor.venue_snapshot`; no new venue call and no new order path (the Bybit / Alpaca coverage dicts gained additive `target_prices` / `stop_prices`, quantity grading unchanged). `read_state` ∈ `measured` · `none_resting` (venue answered: flat or no stop leg) · `could_not_look` (read failed/refused; prices NULL, never 0), never collapsed; `venue_sl` is the resting stop NEAREST the package's own. `src/runtime/live_review_due.venue_events` fires mechanics level `venue_sl_diverges` when `|venue_sl − order_packages.sl| > 0.25 × ATR` (`config/live_trade_review.yaml::due.events.mechanics.venue_sl_tolerance_atr`, registered before first use; ATR = newest `position_path_history` bar else the package's entry ATR, neither → could_not_look); a snapshot older than 60 min, or taken before the package sl moved by more than the tolerance, is could_not_look. `not_evaluated` now names `mechanics_venue_tp` (venue_tp is stored, no TP tolerance registered). Read via `GET /api/diag/venue_protection_snapshot` and the `venue_snapshot` block on `/api/diag/live_review_due`. 30-day retention. Never raises into the exit loop. |
| 2026-10-25 | DESK-0-SCHEMA (lane, Tier-1) | **Trading-desk record layer.** Packet v3 (`comms/schema/desk_packet.schema.json`: kinds entry / in_trade / exit over one envelope; `outcome` is T1 and exit-only; unreadable is null AND named in `meta.missing_inputs`; ML absence explicit) and desk decision / sandbox-touch schemas (`comms/schema/desk_decision.schema.json`: action closed per role, no size / entry / widen / mode / halt in any enum, `external_context` for the decided 'repo feeds + logged exception' with `reproducible=false` on exception rows, `bybit_1` touch records). Records live in `comms/desk/` (`decisions.jsonl`, `touches.jsonl`, `packets/`), append-only, start empty. New guard `desk-records-guard` (`scripts/ci/check_desk_records.py`, `--self-test`), a sibling of `live-review-records-guard`, which is unchanged; v2 packets and `comms/live_review/` rows are not re-validated or rewritten. | `comms/schema/desk_packet.schema.json`, `comms/schema/desk_decision.schema.json`, `comms/desk/`, `scripts/ci/check_desk_records.py`, `scripts/ci/run_guards.py`, `tests/test_desk_records.py` | None: schemas, empty record files, a CI guard and tests. No `src/`, config or order-path change. Nothing writes desk rows yet (DESK-5 skill, DESK-6 pilot). |
| 2026-10-26 | DESK-0B-SCHEMA-V2 (lane, Tier-1, PR #20292) | **Desk schema v2: the desk is a trader.** Packet schema v2 adds kind `scan` (universe full/light tiers, `system_book` with open packages and near-signals under a separate `near_signals_read_state`, `desk_book`, per-symbol x side x horizon forward-R base rates net of the full cost stack, `meta.mode` live / historical_masked / synthetic). Decision schema v2 deletes the v0 `market_watch` veto enum for `entry_generation` (`no_trade` / `propose_entry` / `watch_note`); `propose_entry` carries a full proposal with NO size field and a real predictive TP (geometry, < 50 R sentinel floor, inside `TP_VENUE_CAP_PCT`, `p_hit` >= 0.10), novelty checked against the scan's system_book; every row carries priced `alternatives[]` and a derived `training` marker; `comms/desk/outcomes.jsonl` + `consumed.jsonl` close the id chain packet <- decision -> intent -> package -> trade -> outcome, and `never_trained_on()` is DESK-21's read. Applies: `tighten_sl` any leg (must tighten vs `sl_live`); `tp_revise` / `close` / `partial_close` only on `claude_desk` trades. | `comms/schema/desk_{packet,decision}.schema.json`, `scripts/ci/check_desk_records.py`, `tests/test_desk_records.py`, `comms/desk/{outcomes,consumed}.jsonl` | Tier-1 (schema + guard). Nothing writes desk rows yet: `landed_unproven` until DESK-6 writes a v2 row that validates. |
| 2026-10-26 | DESK-16-SCAN-PACKETS (lane, Tier-1, PR #20295) | **Desk scan-packet builder.** `scripts/ops/desk_scan_packet.py` builds a `scan` packet (schema v2) and refuses to write one failing `desk-records-guard`; `features_at_review` is the guard's projection. Universe = the UNION pull list (`symbol_sets.resolve_symbols`); system_book = the live trade review's open-package union (near-signals `could_not_look` until DESK-16B); desk_book = unresolved `propose_entry` rows; history = forward R over ATR14 net of `resolve_cost_policy` + `roundtrip_fee_bps_for`, counting only pairs whose forward close precedes `info_cutoff_at`. `--as-of` = masked historical packet (aliases, rebased prices, anchored time) with the unmask key written only to `--mask-key-out`. | `scripts/ops/desk_scan_packet.py`, `tests/test_desk_scan_packet.py` | Tier-1, read-only (no order path, config or runtime change). `landed_unproven` until a builder packet is consumed by DESK-6 or DESK-18. |
| 2026-10-26 | DESK-16B-NEAR-SIGNALS (lane, Tier-1) | **Desk near-signal producer.** `scripts/ops/desk_near_signals.py` runs each rostered leg x symbol's OWN strategy unit (`trend_donchian` / `htf_pullback_trend_2h` / `ict_scalp` `order_package`) on its latest closed candles: `bars_to_signal` 0 = the unit fires now, 1 = it would fire if the next bar closed <= 1.5 ATR(14) away (a synthetic-bar probe through the same unit; no re-implemented condition). The builders' own `_resolve_side_filter` applies (`long_only` legs never report a short). `desk_scan_packet.py` injects the result: `near_signals_read_state` is `read` only when EVERY leg x symbol was looked at, else `could_not_look` with the unlooked legs and the N-of-M denominator named in `missing_inputs`. Not reproduced (builders apply them after the unit): regime router, market-hours gates, account-level `side_filter`; legs needing an HTF bias frame or a local off-cell gate are unlooked by name. | `scripts/ops/desk_near_signals.py`, `tests/test_desk_near_signals.py` | Tier-1, read-only (no order path). `landed_unproven` until a desk session reads a scan packet's near-signals and a near-signal later becomes an order package (or not) to check `bars_to_signal`. |
| 2026-10-28 | ML-TRAINING-PRINCIPLES-GAPS (lane, Tier-2) | **Cost-net ML labels + enforced cost-net promotion gate + mechanical model soak.** Triple-barrier labels charge the full venue-correct cost stack through the shared cost model (`ml/datasets/labeling/cost_policy.py` over `src/runtime/execution_costs.py`; per-row `label_cost_basis`); `ml/promotion/cost_gate.py` computes a cost-net decision value per training run vs incumbent + take-all / take-none / matched-random (plus PSR / deflated Sharpe) and the registry ENFORCES it on landing in shadow/advisory, on retrain state swaps and on `promote-stage` / `promote`; `gates.shadow_soak` counts clean scored shadow predictions (1–2) instead of 7 calendar days. One revert value: `config/ml_training.yaml::cost_net_labels`. Regime / direction / execution heads have no net-R value column yet (`not_applicable`, pipeline PI-20261028-V8KBRR5H-0001). | `ml/datasets/labeling/{triple_barrier,cost_policy}.py`, `ml/datasets/families/{setup,exit}_candidates.py`, `ml/experiments/runner.py`, `ml/registry/model_registry.py`, `ml/promotion/{__init__,cost_gate,gates,stage_guard}.py`, `ml/cli.py`, `config/ml_training.yaml`, docs + tests | Trainer-only (no order path). Existing datasets keep the basis they were built with; the frozen setup_candidates datasets need a rebuild to carry cost-net labels (PI-20261028-V8KBRR5H-0004). |
| 2026-10-28 | ROADMAP-PRIORITIES-AM-PRINCIPLE (lane, Tier-1) | **Active management is any evidence-backed move of either bracket.** Operator directive 2026-10-28 (verbatim in § "Active management"): the action space is SL tighten / widen / move-to-structure, TP extend / pull-in / revise, partial / full close, and hold; every action is triggered by live market data; both brackets always exist; each action class graduates from advice-only to executed only on its own registered, net-of-cost test against hold. Evidence to date covers tightening only, which loses (#20967, #21003). Roadmap milestone `L-AM-STANDARD`; Programme 01 Q15 (renumbered from Q12 on 2026-10-29: Q12-Q14 were already node labels). | `docs/ARCHITECTURE-CANONICAL.md`, `docs/roadmap/milestones.yaml`, `ROADMAP.md`, `docs/reference/trading-and-model-practice-principles.md`, `.claude/skills/exit-refinement/SKILL.md`, `.claude/skills/trading-desk/SKILL.md`, `CLAUDE.md` | None to what trades today: docs and roadmap only. No order path, config, mandate or param change. |
| 2026-10-29 | MD-LTR-ADA-AUTO (lane, Tier-2, held) | **A per-package exception to advice-only, keyed on the mandate file.** Operator 2026-10-29, verbatim: "I want to put a standing mandate for ltr lanes recommendations on this trade to be applied automatically" (popups "Every action", "VM applies it directly"). A `kind: ltr_auto_apply` entry under `mandates:` (first: MD-LTR-ADA-AUTO, pkg-465a5d7d27644027) lets the VM rows watcher and `live_review_dispatch` execute that ONE package's `recommended` row of any in-trade class; `live_review_apply` re-reads the grant and enforces its bounds (both brackets, a widen within -1R, a live TP, one action per package per bar [removed 2026-10-29, operator, row REMOVE-PER-BAR-CAP], venue read-back, one ping per action). The due computation emits `mandate_cadence` for the scoped open package so the VM wake poster commits the packet before waking a reviewer (closes the manager-timer `evidence_missing` gap). No new order path, no flag, no third gate; every other package stays advice-only. | `src/runtime/ltr_auto_mandate.py`, `src/runtime/{live_review_rows_watch,live_review_due}.py`, `scripts/ops/{live_review_dispatch,live_review_apply,live_review_wake}.py`, `scripts/ci/check_live_review_records.py`, `config/mandates.yaml`, the live-trade-review + manager skills, this file, + tests | Tier-2 (order path); held for the operator's OK via the manager. |
| 2026-10-30 | LTR-DUE-MIRROR-LAG (lane, Tier-2, held) | **The due computation's prior-review index now includes rows on `live-review/rows` that main lacks.** Measured 2026-10-30: reviewers write to the branch, which reaches main only via the rows mirror + git-sync (~15-20 min), so `live_review_due` re-woke pkg-64d4fa5ab0c34305 three times in 21 min (r_milestone, new_peak vs a stale peak, swing). `live_review_due.read_reviews_merged` adds branch rows by `review_id` (dedupe), reading the LOCAL ref `refs/live-review/live-review/rows` the rows watcher already fetches (no fetch on the request path) via `live_review_rows.read_at`; a failed branch read leaves the main-only index and is reported as `branch_state: could_not_look` on `/api/diag/live_review_due`, never blocking a wake. `scripts/ops/live_review_packet.py` `previous_review` uses the same merged view. Chosen over advancing the index at wake-post time because the review row, not the wake, is the answer, and the branch is the one place every reviewer's row lands first. No order path, config or strategy change. | `src/runtime/live_review_due.py`, `scripts/ops/live_review_packet.py`, `tests/test_live_review_due.py`, this file | Tier-2 (live VM src/runtime); held for the manager's merge and deploy check. Revert: revert the PR. |
| 2026-10-29 | TRADE-ACTION-FAST-PATH (lane, Tier-2, held) | **A fast path for operator-directed trade actions, no PR and no Actions job.** Operator 2026-10-29 verbatim: "It looks like we also need a fast track for trade updates - not really sure why these require a PR at all, but the action needs to be immediate" (MEASURED: #21186/#21193 ~13 min issue->result; #21201 25+ min queued). `scripts/ops/directed_action.py submit` pushes ONE record file (`comms/directed_actions/<id>.json`: directed_by, operator_quote verbatim, order_package_id, scope package / account / trade, action tighten_sl / move_sl / move_tp / close / partial_close, level / fraction, dry_run) to the `directed/actions` branch; the live trader's watcher polls it every 20 s on its own thread and hands each new record to `live_review_apply.run()` with `directed_by` set: the operator's quote replaces the mandate (refused without one), each account's own RiskManager and executor decide and read back, a scoped record touches only its account/trade and never moves the shared package stop, the reviewer's one-action-per-bar guard does not bind. Idempotent per id, stale after 15 min, one receipt (diag `directed_actions`) and one ping per record. No new order path, no flag, no third gate. | `src/runtime/directed_actions.py`, `scripts/ops/directed_action.py`, `src/runtime/{live_review_intent,live_review_rows_watch}.py`, `scripts/ops/live_review_apply.py`, `src/web/api/routers/diag.py`, this file, + tests | Tier-2 (order path); held for the operator's OK via the manager. |
| 2026-10-29 | REMOVE-PER-BAR-CAP (lane, Tier-2, held) | **The per-bar in-trade action cap is removed everywhere.** Operator 2026-10-29 ~10:45Z, verbatim: "Why is there a cap for the reviewer? What's the point of having active management and then specifically limiting how active that management can be? When was a cap even approved?". `live_review_intent.R_RATE` (decide_amend / decide_action, i.e. `RiskManager.approve_amend` / `approve_action` and the prop gate on top) and the auto-mandate bound `one_action_per_bar` (`live_review_apply.auto_bound_refusal`, `apply_state.auto_bar`) are replaced by idempotency per review_id / directed record id (`R_DUPLICATE`; bound `idempotent_per_review_id`). Every other guard unchanged; the `min_buffer_atr` noise floor stays (a distance, not a count). `scripts/ci/check_no_action_rate_cap.py` refuses a re-introduction. | `src/runtime/live_review_intent.py`, `scripts/ops/live_review_apply.py`, `src/runtime/ltr_auto_mandate.py`, `scripts/ops/directed_action.py`, `config/mandates.yaml`, skills, docs | Two different reviews on one bar now both act, each through every account's own gates. Revert: revert the PR. |
| 2026-10-29 | AM-RISK-ADJUSTED-RULE (lane, Tier-3 doctrine the operator decided; landing hold) | **Active management graduates on a RISK-ADJUSTED rule.** Operator decision 2026-10-29 (verbatim in § "Active management"): clause 4's "judged against hold" (mean net R) becomes `RULE-AM-RISK-ADJUSTED-V1`, measured on the whole book. A class passes if R1 it gives up <= 0.05 R per baseline trade, R2 it cuts book max drawdown or the worst-5% weekly outcome by >= 15%, R3 it holds in a fold majority, and R4 it beats a matched random-intervention control. Each class is still judged on its own test, registered before the run and net of the full cost stack. The system's trading objective is stated once: absolute net P&L ($ and % return per account and book) first; risk reduction is the tie-breaker, and it wins when it costs little P&L; ratios are not the objective. Measurement of record: a book-level $ simulation per account with the production sizer and caps. No harness has that yet (row `BOOK-SIM-REAL-SIZER`), so the per-trade-R grader `scripts/research/am_risk_adjusted.py` (also `exit_lever_ablation.py --grade risk_adjusted`) is a screen until one does. Re-grade of landed records: no class passes. Unit RQ-20261029-1f39-01 (break-even after peak, real-money legs) is registered and blocked on rows `HARNESS-BE-RANDOM-CONTROL` and `BOOK-SIM-REAL-SIZER`. | `docs/ARCHITECTURE-CANONICAL.md`, `scripts/research/am_risk_adjusted.py`, `scripts/research/exit_lever_ablation.py`, `tests/test_am_risk_adjusted.py`, `comms/research/am_risk_adjusted/`, `research/queue/blocked/RQ-20261029-1f39-01.yaml`, skills `exit-refinement` / `live-trade-review` / `trading-desk`, `docs/reference/trading-and-model-practice-principles.md`, `docs/plans/OPERATING-PLAN-2026-09-21.md`, `config/mandates.yaml` (comment only) | None to what trades today. Every in-trade class stays advice-only; no order path, config field, mandate or param changes. Graduating a class is still a Tier-3 / mandate change on its own passed record. |
| 2026-10-31 | DESK-HANDOFF-PROTOCOL (lane, Tier 3 operator-approved conditional; landing hold) | **Desk-opened positions get a hand-off chain, and the claude_desk live `max_hold_min` <= 60 cap is removed.** Operator popup 2026-10-30 ~22:30Z, verbatim: *"We can lift it completely if we have a protocol for trade desk hand-offs"*. (a) Every desk `propose_entry` carries `proposal.forecast` (the live-review forecast object; target = tp, p = p_hit, `invalidation_px` between entry and stop) and `proposal.exit_plan`, compiled by `desk_write.py`. (b) The live-review packet for a `claude_desk` package carries `desk_handoff` (opening record, chain tail, `prior_decision_id`); every review row on it carries `handoff` {verdict confirm/revise/exit, `prior_decision_id`, reason, read_state}, validated against the committed packet (one chain per position; `exit` <=> `close`). (c) claude_desk is on the 4h `judgement_cadence` (pinned by test). (d) `attention_watch` `desk_orphan` flags an open desk position with no decision in 4h + 1h (a flag, never a gate). (e) A `could_not_look` hand-off or mechanics read is still judged; any non-hold action routes `operator_ask`; the position keeps its venue SL/TP. `max_hold_min` becomes an optional time stop with no cap. Scope bybit_1 demo + existing paper books; no mode, roster, real-money or prop change; every in-trade class stays advice-only (§ Active management clause 4). | `src/runtime/desk_handoff.py`, `scripts/ops/live_review_packet.py`, `scripts/ci/{check_live_review_records,check_desk_records}.py`, `.claude/skills/trading-desk/{desk_write,short_hold_write}.py`, `comms/schema/{live_review,desk_decision}.schema.json`, `scripts/ops/attention_watch.py`, the desk + LTR briefs, `src/units/strategies/claude_desk.py` (docstring), config comments, this file, + tests | Tier-3 (desk entry cap) + Tier-2 (packet, validator, short-hold writer, probe). PR #21756 (stacked on #21750); landing hold, manager merges. |
| 2026-10-31 | TRIGGER-FIRST-REVIEWS (lane, Tier 2; landing hold) | **Scheduled live-review slots are trigger-first.** Operator 2026-10-31, verbatim: "Maybe in general, that should be the workflow, like, have more trigger-based events and not waste capacity on regular reviews if there's nothing new really to review." `live_review_due.judgement_cadence_event` and the `daily_floor` event no longer fire for a package whose market is closed (`src/runtime/market_hours.py`; unknown class = open, with the reason); `judgement_cadence` additionally needs a new closed bar of the leg's timeframe AND a price move >= `judgement_cadence.min_move_atr` x ATR since the last review. Withheld slots are returned in `skipped_slots` (`skipped_closed_market` / `skipped_nothing_new`), never silent. Event triggers are unchanged. The desk scan wake (`desk_wake_marker.material_change`, `scan_wake_min_move_atr`) wakes only on a material change vs the last woken packet, else receipt `skipped_nothing_new`; the packet still lands hourly. The `desk_orphan` probe bound follows (`desk_handoff.trigger_first_bound`). Design: `docs/plans/live-trade-review-DESIGN.md` § 2. |
| 2026-11-01 | STRUCTURE-EXITS-DEFAULT (lane, Tier-1) | **Dynamic structure-based SL and TP is the default exit for every strategy and ML until a leg's own net-of-cost evidence proves another exit better** (operator 2026-11-01, verbatim in § Active management, 'The default exit'). Sets what is tested first and what an untested leg moves toward; applying it to a leg is a test plus a Tier-3 merge. 15 research units registered (blocked on a shared detector and harness arms), scope memo and project row. | `docs/ARCHITECTURE-CANONICAL.md`, `.claude/skills/exit-refinement/SKILL.md`, `docs/research/structure-exits-default-scope-2026-11-01.md`, `research/queue/blocked/RQ-20261101-5e01-*.yaml` | None to what trades today: docs, research registrations and a checklist row. Gates this adds or changes: none. |
| 2026-11-05 | TICK-STAGE2-RECONCILE-OFFTICK (lane, Tier-2, merged #23200 `c9cd6fa33a`) | **The reconciliation half now leaves the trader tick too.** This supersedes the 2026-08-12 row's "the 13 reconcilers/sweeps stay inline on the tick": `run_reconciliation_tick` (MEASURED 23.6 s of a 47.4 s tick, 78 ticks, 2026-11-05) runs on its own daemon thread `reconciliation-loop` (`src/runtime/reconcile_loop.py`), 60 s start-to-start (`RECONCILE_LOOP_INTERVAL_SECONDS`), same function, same phases, same order. **Ordering invariant kept by a lock, not by the thread:** every pass holds `src/runtime/journal_sync.py`'s re-entrant `journal_sync`, which `Coordinator.multi_account_execute` (place + journal, via `@_journal_synced`) and `run_pairs_tick` also hold, so the reverse reconciler (default `ORPHAN_POSITION_POLICY=adopt`) can never see a fill that is placed but not yet journaled. No halting: a raising pass is logged and retried; the main tick (`order_monitor` hook, now ~0 ms) restarts a dead thread and raises ONE latched SYSTEM flag after 5 consecutive failures or 300 s with no completed pass (`RECONCILE_LOOP_STALE_SECONDS`), cleared by a recovery message. **Exit-thread sqlite bound:** on the `exit-evaluation-loop` thread only, the best-effort writes in `position_telemetry`, `position_path_history` and `venue_protection_snapshot` use a 0.25 s busy timeout (`EXIT_LOOP_DB_WRITE_TIMEOUT_SECONDS`) instead of 5 s, because the 2026-11-05T08:01:12Z EXIT-EVAL breach (71.2 s) was a 42 s exit pass waiting on a journal write lock held elsewhere; verdict writes keep `Database`'s 3 s. Measured surfaces: `tick_cost.offloop_hooks.reconciliation_loop`, `journal_sync.wait` / `journal_sync.hold`. Rollback without redeploy: `RECONCILE_OFFTICK_DISABLED=1` (inline on the tick, still under the lock); `EXIT_LOOP_DB_WRITE_TIMEOUT_SECONDS=5`. The journal lock HOLDER behind the bursts is not identified (`PI-20261105-F2QX97PI-0001`). |
| 2026-11-05 | RESTART-GAP-EXIT-FIRST (lane, Tier-2, merged #23283 `13a2e8d8`) | **The exit loop now starts first at boot, and a stop runs one final exit pass.** `src/main.py::main()` starts the decoupled exit loop right after `enable_wal_mode()`, BEFORE the restart-report join (`boot_audit.REPORT_WAIT_S`), the strategy_versions snapshot, `_apply_per_account_leverage` and the adapter/telegram build. The exit pass needs none of them: it re-reads config, opens the journal and builds its per-account broker clients itself, every pass. A SIGTERM handler (`_on_sigterm`) cuts the exit loop's sleep short, waits up to `EXIT_LOOP_FINAL_PASS_WAIT_S` (20 s) for one final pass, then re-raises SIGTERM with the default disposition, so systemd records the same exit. Rollback: `EXIT_LOOP_FINAL_PASS_DISABLED=1` (default-OFF kill-switch). `deploy/trainer/` joined the non-runtime set in all three lockstep copies, so trainer-only files no longer restart the trader. MEASURED: restart gap 62.7 s (12:23Z, old code) -> **17.1 s** (12:49:35Z, first restart on `33b8d35`; `/api/bot/exit-interval/soak`, n=1 post-fix restart). Side effects, accepted: a close landing during the restart report can show as one ghost/untracked line in that ping; a main thread stuck in a never-returning C call now waits for systemd's 90 s SIGKILL. Evidence: `docs/research/restart-gap-exit-first-2026-11-05.md`. |
| 2026-11-24 | PI-20261124-RORTRAIL-0001 | Package-level actions reach every leg: each order-monitor pass re-amends an open leg whose stored stop is looser than the package stop (and a leg that missed a monitor-moved TP, `meta.last_tp_move`) to the package level (`order_monitor._resync_package_legs`; Tier 2); the live-review dispatcher no longer skips an account for `close` / `partial_close` when its only mechanics mismatch is a bracket level (`per_account.level_only`). | `src/runtime/order_monitor.py`, `scripts/ops/live_review_dispatch.py`, `scripts/ops/live_review_packet.py`, `comms/schema/live_review.schema.json` | Stage-2 mirror stays on the live leg's stops; a package close reaches the mirror. |
| 2026-11-30 | NT8-LAPTOP-SCRIPTS | NinjaTrader laptop runs unattended: repo package `deploy/laptop/nt8/` (account allow-list Sim101 + 1753042, no instrument/qty/type limits per the operator; Google-chooser + DPAPI-credential sign-in; Live connect; confirm watcher presses Yes for 1753042 only on a dialog matching a VM request; keep-awake power plan; scheduled tasks; install/rollback). VM: per-host `live_state` + per-account equity recorded from the bridge poll (`nt8_host_state`, `nt8_equity`), a single-use 3-minute sign-in code relay (`nt8_codes`; `POST`/`GET /api/bot/nt8/code`, Telegram `/nt8code` on the Claude decision bot), ONE high-priority alert (60-min throttle) on entering `needs_human` / `needs_code`. | `deploy/laptop/nt8/`, `src/units/accounts/nt8/bridge_store.py`, `src/web/api/routers/nt8_bridge.py`, `src/bot/nt8_code_command.py`, `src/bot/claude_decision_bot.py` | Operator one-time steps (credential file, auto-logon, run install.ps1); Live connect / grid read / live dialog text UNPROVEN until the first supervised run. |

## Known gaps

Deliberate omissions and queued work. An entry here is a
**contract** between the team and future maintainers: the
architecture doc does not yet reflect this state, by design,
because the work is in flight or out of scope for the current
milestone.

| Gap | Why deferred | Tracking |
|---|---|---|
| **Orphaned mode-override dead code in `src/`** — **RESOLVED (verified 2026-07-09, full-system audit S-AUDIT-E).** The Prime-Directive-violating vectors are gone (breaker auto-flip removed → the rejection path is alert-only; Telegram `/accounts dry\|live` removed in #1933), AND the shim code itself is now **deleted**: `_DRY_RUN_OVERRIDES` + `set_account_dry_run()` (+ the `Coordinator` wrapper) survive only as a removal docstring in `src/units/accounts/__init__.py`, with a regression test asserting their absence (`tests/test_exchange_rejection_circuit_breaker.py` — `assert not hasattr(...)`). The earlier "deletion never landed" note was itself stale. **The `account_state.yaml` dry-only override read (`src/runtime/orders.py::account_state_dry_run`, consumed in `coordinator.py`) was kept here in 2026-07 as an intentional dry-only gate. It was RETIRED on 2026-09-29 by operator decision JC-CA-06** ("Retire it"): the fold, its reader, the file and the `/api/bot/config` field are removed, and the two execution gates are the only ones. | Closed — no action (the "two execution gates" wording should acknowledge `account_state.yaml` as a dry-only override; tracked in the audit findings doc as E1-F3). |
| **Per-trade RiskManager rejection → per-trade Telegram** | The Prime Directive (§ rules doc) requires every refusal to emit its own Telegram with account/symbol/side/qty/reason/exchange-error. Today's path uses aggregate alerts when conditions cluster. The per-trade wiring ships in the safeguards PR. | Safeguards PR. |
| ~~**WS5 baselines not yet at `shadow` in any registry**~~ | **Resolved.** The trainer VM is provisioned and the M14 program has been running training cycles for weeks; baseline + regime heads sit at `shadow` and log predictions live (`runtime_logs/shadow_predictions.jsonl`, surfaced on `/api/bot/shadow/*` + `/api/bot/trades/scores`). | Closed (M14 in progress). |
| **`shadow_model_ids` empty in production strategy YAML** | ~~Operator step~~. **Resolved 2026-05-19 by the default-flip + auto-wire.** Strategies that omit `shadow_model_ids` (or set it to `None`) auto-discover every model at `target_deployment_stage: shadow` and attach them as shadow predictors. The boundary between trainer-VM Claude and live trading moves from `shadow_model_ids` wiring to the move into `advisory` (offline evidence, no shadow step since 2026-11-12; data-backed Tier-3). | Closed. |
| ~~**Trainer VM not yet provisioned**~~ | **Resolved.** `ict-trainer-vm` (`158.178.209.121`) is up and running the ML lifecycle; read it via the `trainer-vm-diag` relay. The M14 ML-Optimization Program (S0–S18) has executed numerous training cycles on it. | Closed. |
| ~~**Trainer VM ↔ live VM data flow not yet wired**~~ | **Resolved.** The trainer pulls live `trade_journal.db` (read-only sync) and publishes its lifecycle artifacts back to the live VM via the trainer mirror (`runtime_logs/trainer_mirror/`), ingested into the federated `trainer_store.db` sidecar (`src/units/db/trainer_store.py`) and surfaced through `/api/bot/ml/*` + `/api/bot/backtests/sweeps`. | Closed (S-PERSIST-CANON). |
| **No open-source model layer (HF transformers as `Predictor`)** | WS6 not started. Per the master plan, defer until the WS8 feedback loop is observable end-to-end (drift detector + dashboard panels are live as of 2026-05-11; missing piece is real shadow predictions in production, which lands when the trainer + YAML wiring resolve). | WS6. |
| **`arch-doc-guard` is advisory, not blocking** | Hard-failing would push the team to bypass it. Upgrade path is a follow-up workstream once the workflow is fluent. The PR-template "Architecture impact: Not applicable" checkbox is the documented escape hatch when a change is contract-preserving. | Filed in S-AI-WS10 sprint log; revisit after ~20 successful PR cycles without bypass. |
| **`arch_doc_guard.py` does not validate a Change-log row was added** | The current heuristic checks "did any arch-doc path get touched"; it does not check "was a new row appended to ARCHITECTURE-CANONICAL.md's Change log". Easy to add but premature without the upgrade-to-blocking decision above. | Filed against WS10; would also need to enforce row-shape. |
| **No automated audit of the AI-TRADERS-ROADMAP.md Change log** | The doc-audit-weekly workflow audits the Verification Checklist for broken paths; it does not yet audit roadmap consistency (e.g., a workstream marked DONE in the roadmap but referenced as in-progress in a sprint plan). | Filed under WS10 follow-ups. |
| **Reduce-only fill correlation in S-030 monitor (Phase-2 follow-up)** | S-MSE-2 (PR #1138) wires reduce / close / flip legs through `execute_pkg(reduce_only=True)` and the dispatcher stamps `setup_type='intent_reduce'` on the journal row so reduce legs are distinguishable. The S-030 monitor loop in `src/runtime/order_monitor.py` still reconciles fills by `symbol + qty + side + timestamp` — a reduce leg lands as its own row in `trade_journal.db::trades` rather than updating the parent open trade's `position_size`. P&L attribution can briefly double-count the same exposure on the tick a reduce fires before the reconciler catches up. Distinguishable via `setup_type='intent_reduce'` and `notes.intent_reduce=True`. **The next `/performance-review` should explicitly grade whether any double-count appeared in the first live conflict between Turtle Soup and VWAP** (or in any session once ICT scalp activates). Fix is an `intent_reduce → parent` join in the reconciler. | S-MSE-3 — file the join + matching tests once a real conflict surfaces it (don't pre-emptively guess the parent-matching heuristic). |
