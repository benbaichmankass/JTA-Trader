# NinjaTrader — first pass: what we could trade there, the routes, the proof plan, and the decision (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](DOCUMENT-INDEX.md) · **a first-pass draft written 2026-11-29; nobody has verified it. The labels in the text (MEASURED / CLAIM / UNVERIFIED / PROPOSED) are the status of each line.**

> Tier-1 research and design memo. It changes no config, roster, order path or account. **Gates this adds or changes: none in effect. Two are PROPOSED in § 5.3b and need the operator's explicit permission at the decision before any exists:** (1) a read-back mismatch blocks new entries on the account, and (2) a missed executor heartbeat means no new entries on the venue. Both would be per-trade `RiskManager`-style refusals that keep open positions protected, never a `mode:` flip, never an auto-flatten. Nothing in this memo enables either.
> Lane ML-BUILD-RUNNER-ARMS-20261129, operator request in chat 2026-11-29 ("a first pass of the ninja trader build; see if we're already trading something we can trade there; have a broker session prove the portal with the extension; get to a decision and a full design doc before the reset").
> Linked row: `FUTURES-NINJATRADER-LAPTOP-REOPEN` (filed 2026-11-28, due 2026-12-04; this memo pulls its start forward).
> Labels used below: **MEASURED** (read from a file or a page this session), **CLAIM** (a source says so, not checked on an account), **UNVERIFIED** (nobody has looked), **PROPOSED** (a design choice, not a fact).

## 1. Decision requested, and the recommendation

**Question.** Should a real-money futures venue be built on NinjaTrader, and by which route?

**Operator steer (2026-11-29, chat): "We will probably need to trade through the desktop browser or desktop app."** So Routes C (desktop app bridge) and D (desktop browser via the Chrome extension) are the primary candidates, and A/B (APIs) are upside to test, not the plan. The proof in § 4 therefore has to answer a harder question than "does an API exist": *can an unattended desktop-driven route place, protect and reconcile orders safely enough for real money?* Build nothing for the trade path until § 4 returns **PASS** on its exit test.

**Why a decision is possible now.** The instruments question is already answered by our own roster (§ 2). What is not known is the route, and that is a short, observable proof, not a build.

## 2. Are we already trading something we could trade there? **Yes: five legs, all on `ib_paper`, all CME/COMEX micros.**

MEASURED from `config/accounts.yaml::ib_paper` (mode `live`, paper money) and `scripts/ops/strategy_status.py` (all five read `testing`):

| Leg | Symbol | Timeframe class | Status (derived) |
|---|---|---|---|
| `mes_trend_long_1d` | MES (CME Micro E-mini S&P 500) | daily | testing, `ib_paper` |
| `mgc_pullback_1d` | MGC (COMEX Micro Gold) | daily | testing, `ib_paper` |
| `mgc_trend_1h` | MGC | 1h | testing, `ib_paper` |
| `ict_scalp_mgc_15m` | MGC | 15m | testing, `ib_paper` |
| `mhg_pullback_1d` | MHG (COMEX Micro Copper) | daily | testing, `ib_paper` |

- `claude_desk` is also rostered on `ib_paper` and trades what the desk proposes; it is not counted as a futures leg here.
- **Instrument coverage on NinjaTrader: CLAIM.** NinjaTrader's EU pricing table lists MES (CME Micro Indices), MGC and MHG (COMEX metals) ([NinjaTrader pricing](https://ninjatrader.com/eu/en-it/pricing/)); its copper page says Micro copper is 1/10 the standard contract ([NinjaTrader copper](https://ninjatrader.com/futures/futures-contracts/metals/copper)). No US listing was found. The first test in § 4 reads the instrument list inside the real account.
- **Promotion status matters more than venue.** All five are `testing` (Stage 1). Under OPERATING-PLAN s 2, real money needs a Stage-0 pass on a pre-registered rule with a committed evidence record. This memo does not claim any of the five has one; § 6 lists the check. The NinjaTrader work is about having a venue ready, not about promoting a leg.
- **Intraday vs daily.** Three of the five are daily. The two intraday MGC legs need an execution route with low latency to a local clock and reliable stop handling (§ 5.3).

## 3. The routes

| Route | What it is | What we know | What blocks or costs it |
|---|---|---|---|
| **A. Tradovate API (REST + WebSocket)** | Order management and market data on NinjaTrader's brokerage stack | CLAIM: Tradovate offers order management, tick/chart/DOM data, a sim/replay environment, REST and WebSocket ([Tradovate API tools](https://www.tradovate.com/platform/custom-indicators-api/)); NinjaTrader's brokerage runs on the Tradovate group. | CLAIM from community threads only: API access may be a paid add-on, and one user could not find the option ([Tradovate community: API access](https://community.tradovate.com/t/api-access/12819)). Eligibility and price for a US retail account are **UNVERIFIED**. A funded account may be required before keys exist. |
| **B. NinjaTrader's REST Trade API** | A newer REST web interface | CLAIM: documented under docs.ninjatrader.com (Getting Started, Authentication). A forum user asked whether the page is still accurate because it still names Tradovate ([NinjaTrader forum](https://forum.ninjatrader.com/forum/ninjatrader-8/strategy-development/1340274-ninjatrader-api-mcp-questions?p=1340589)). | Current status and access terms **UNVERIFIED**. |
| **C. Local bridge on the laptop** | NinjaTrader 8 desktop runs on the Windows laptop; a NinjaScript strategy or the Automated Trading Interface (ATI) takes our orders. | CLAIM: the ATI is "ONLY used for processing trade signals generated from external applications and is NOT a full blown brokerage/market data API"; it is bi-directional ([ATI, NT8 help guide](https://ninjatrader.com/support/helpGuides/nt8/automated_trading_interface_at.htm)). | A desktop app on a personal laptop is not a 24/7 service: sleeps, updates, logins, a human session. It must run under the laptop node's rules (shared ledger, journaled, lease). Window-only fills and local failure modes are the main risk. |
| **D. Desktop browser driven by the Chrome extension** | Operate a NinjaTrader web front end through the extension | UNVERIFIED that a suitable web front end exists for futures order entry on our account. | No stable contract, selectors can change, and fill acknowledgement has to be read off the page. Per the operator steer it is a primary candidate, so it is held to the same exit test as every route, with the extra requirements in § 5.3b. |
| **E. Stay on IB** | `ib_paper` through the IB Gateway | MEASURED: `ib_paper` runs (paper money). MEASURED: an `ib_live` real-money account (IB, futures, symbol MES) exists in `config/accounts.yaml` but is `mode: dry_run` with `strategies: []`, PARKED since 2026-09-28 because its `ib_host/ib_port` (127.0.0.1:7496) name the trader VM, not the isolated gateway box (10.0.0.251), so promoting it would not connect. The reason for looking elsewhere is on record: no clean VM integration for NinjaTrader, and IB Gateway upkeep ([market-alternatives memo](market-alternatives-2026-06-10.md)). | Real money on IB is a re-point of `ib_live` to the real gateway endpoint plus a Tier-3 promotion, which is **UNVERIFIED** as to feasibility today (nobody has re-checked the live gateway). It is the baseline NinjaTrader has to beat on route risk, not a given. |

## 4. The proof the broker session runs (the part that needs the laptop and the extension; P1-P10)

Run by a session with the Chrome extension on the Windows laptop node, **read-only first**. Nothing here places a real order. Output is one file in the repo (`docs/research/ninjatrader-portal-proof-<date>.md`) plus raw captures, with every line labelled MEASURED or UNVERIFIED.

**Preconditions (the operator owns these; see `before-asking-the-operator`).** A NinjaTrader account (sim is enough for P1-P7), and for any funded step the operator's own login; the session never receives or stores credentials, and no key goes in chat.

| # | Test | PASS means | Route it settles |
|---|---|---|---|
| P1 | Portal reachable and logged in through the extension; capture the visible account types (sim, live, funded) | account types listed | all |
| P2 | Instrument list in the account: are **MES, MGC, MHG** present, with tick size, point value, margin shown? | all three present | all (turns the § 2 CLAIM into MEASURED) |
| P3 | Is API access offered to this account? Find the API/add-on/keys page; record price, eligibility, and whether keys are issuable on a sim account | yes/no, with the page captured | A, B |
| P4 | Is a desktop NinjaTrader 8 install available on the laptop; does it connect to the sim feed; does the ATI port appear in the settings | connected, ATI enabled | C |
| P5 | Place and cancel ONE sim limit order on MES through whichever route P3/P4 expose (API call, ATI command file/socket, or the portal UI). Record request, acknowledgement, order id, state transitions and latency | order id returned and the cancel confirmed | A, B, C, D |
| P6 | Place one sim bracket (entry + stop + target) on MGC; confirm all three legs exist at the venue and the stop/target are linked (OCO) | three legs present, linked | A, B, C |
| P7 | Read-back: can we read positions, working orders and fills for the sim account without the UI | read returns the P5/P6 state | A, B, C |
| P8 | Failure drills on sim: disconnect the network mid-order, restart the app, kill the login, close the browser tab, let the laptop sleep. What state do open orders and stops keep? | stops survive at the venue | C, D (A and B by their docs) |
| P10 | Desktop-drive reliability: run 20 sim order cycles (place, read acknowledgement, cancel/fill, read back) through the chosen desktop route; count missed or misread acknowledgements, duplicate submissions, and time per cycle | 0 duplicates, 0 unrecovered misreads, every cycle's venue state equals what we recorded | C, D |
| P9 | Rules: does the account's agreement permit automated order entry from an external program on a real-money account? Capture the clause | clause captured | all |

**Exit test.** A route is **PASS** iff P5, P6, P7 pass on it, P8 shows a stop surviving a client disconnect, and (for C or D) P10 passes. FAIL iff P5 fails, or its access terms (P3, P9) forbid it. Anything else is INCOMPLETE and names the missing observation. The route chosen is the PASS route with the fewest moving parts. Order of preference when more than one passes: A or B (a real API), then C (desktop app), then D (browser). A desktop-driven route (C or D) is acceptable for real money only if it also meets § 5.3b.

**Not in scope for the proof:** a funded real-money order, any strategy signal, any change to `accounts.yaml`.

## 5. Design (PROPOSED; built only after § 4 returns a PASS route)

### 5.1 Shape
A new broker package following `.claude/skills/new-broker/SKILL.md` and the same executor contract the existing venues use: an `EXCHANGE_MAP` entry, an account block with `mode:` and a `strategies:` roster, the symbol-to-venue dispatch gate so a futures signal reaches only a futures venue, an order package that carries entry, stop and target, and a balance and positions read for the snapshot tables. The two execution gates stay the only gates (`accounts.yaml::mode`, `strategies.yaml::execution`); this adds none.

### 5.2 Route-specific adapter
- **A or B (API):** a normal broker client with REST for orders and a WebSocket for fills; credentials as Actions secrets and VM env as in the new-broker skill; the adapter runs on `ict-bot-arm` like the other brokers.
- **C (laptop bridge):** the adapter on the VM cannot reach a desktop app. The bridge is a small local service on the laptop node that (1) pulls order packages from the shared ledger, (2) drives NinjaTrader through NinjaScript or the ATI, (3) writes acknowledgements and fills back to the same ledger, (4) holds the laptop lease. The trader sees one more broker whose transport is the ledger. Journaling and idempotency follow the laptop-node rules.
- **Idempotency and reconcile (all routes):** each order package carries a client order id; a restart re-reads working orders and fills and reconciles before sending anything.

### 5.3 Stops and targets
The TP doctrine applies unchanged: every bracket carries a real predictive target at entry. Stops must rest at the venue, not in our process; P8 decides whether the chosen route can guarantee that. If a route cannot keep a stop alive through a client disconnect it is limited to daily legs with an explicit flat-at-risk rule, or it is rejected.

### 5.3b Desktop-driven execution (Routes C and D): the added requirements
These apply because a desktop app or a browser tab is not a service. They are PROPOSED design rules, each testable in § 4.
1. **Bracket at the venue, always.** The stop and target are placed with the entry as one linked bracket inside the app, never as a follow-up the executor must remember. If a bracket cannot be placed atomically, the route is limited to flat-at-risk daily legs or rejected.
2. **Ledger is the source of truth, the screen is not.** (Contains PROPOSED gate 1; needs the operator's permission.) The executor writes intent to the shared ledger first, acts, then writes the observed venue state. Every cycle ends with a read-back from the app/page; a mismatch raises one red flag and blocks new entries on that account (refuse-new, keep open positions protected), it never auto-flattens.
3. **Idempotency.** One client order id per package; before any send the executor re-reads working orders and positions and refuses to resend what already exists. A retry after a crash is a read first.
4. **Single actor.** One executor holds the laptop lease; a second never drives the same account. The human operator using the same machine is a conflict to detect (focus loss, an unexpected dialog), not to assume away: an unexpected UI state aborts the cycle and flags.
5. **Liveness.** (Contains PROPOSED gate 2; needs the operator's permission.) A heartbeat to the ledger every minute; if it stops, the trader treats the venue as unavailable for new entries (the per-trade `RiskManager` refusal, not a mode flip).
6. **Machine hygiene.** Sleep, updates and screen lock disabled on the node during sessions; NinjaTrader auto-login and connection-loss behaviour recorded in P8.
7. **Size cap.** Real money starts at one micro contract per leg and the smallest account that clears the venue minimum, until P10-style reliability has accrued on real fills (a mechanical soak of 1-2 clean trades per OPERATING-PLAN s 2, then widen).
8. **Rules of the venue.** P9 must show that automated order entry through a local program or browser automation is permitted for the real-money account; browser automation may be restricted by a platform's terms even where an API is allowed, so this is checked per route, not assumed.

### 5.4 Data
Futures data stays on the IB data pipe for research (the existing arrangement); NinjaTrader is the venue. A bar-parity check between the two feeds on the same contract month is part of the build (roll dates, session boundaries).

### 5.5 Rolls, sessions, calendars
Futures have contract rolls and daily maintenance breaks; the symbol layer must name the front contract and roll rule explicitly. **UNVERIFIED** today: how the current `ib_paper` path handles rolls. That read is the first task of the build, not an assumption.

### 5.6 Costs
Fees, margin and exchange fees on NinjaTrader are **UNVERIFIED** here (the EU table lists two unlabelled margin-like columns; its source is not a US account). The cost stack in `src/runtime/execution_costs` needs a NinjaTrader entry measured from real or sim fills before any Stage-0 number is quoted for this venue.

### 5.7 Promotion path
Per OPERATING-PLAN s 2: a leg reaches real money on NinjaTrader only after its Stage-0 evidence net of the full cost stack, with the venue's own measured costs, clears a pre-registered rule on disjoint data; the venue itself needs the 1-2 trade mechanical soak on the demo floor (the sim/paper account) before real money. This memo promotes nothing.

## 6. What this memo does not settle, and the checks that would

| Open item | Check | Owner |
|---|---|---|
| Does any of the five legs have a committed Stage-0 evidence record that would let it go to real money at all? | `python3 scripts/ops/build_strategy_evidence.py` records under `comms/strategy_evidence/`; read per leg | manager / research-ops |
| Does a prop route (FundedNext Futures lists NinjaTrader or Tradovate, flat by 3:10 PM CT; Tradeify lists Tradovate with NinjaTrader) change the target venue? | `docs/research/prop-frontier-2026-11-12.md`, `docs/research/tradeify-futures-frontier-2026-11-12.md`; both mark prices and micro lists UNVERIFIED | manager |
| Real-money capital for futures margin | operator decision, not a data question | operator |
| Laptop node availability and rules | the desktop assistant manager (row `DESKTOP-AM-BROKER`, done) | manager |

## 7. Timeline to the 12-02 reset (PROPOSED)

1. Today: this memo, the proof brief (§ 4) handed to the desktop assistant manager.
2. Before the reset: the broker session runs P1-P10 on sim, files the proof doc. Decision recorded on the row: PASS route, FAIL, or INCOMPLETE with the missing observation.
3. If PASS: the adapter build (§ 5) becomes checklist rows (one per touch point of the new-broker skill) and the first unit is the roll/session read (§ 5.5).
4. If FAIL or INCOMPLETE: the row stays open with the exact missing observation; Route E (IB) remains the futures paper path, and `ib_live` stays parked until its endpoint is re-verified.

## Sources
- [NinjaTrader ATI, NT8 help guide](https://ninjatrader.com/support/helpGuides/nt8/automated_trading_interface_at.htm)
- [Tradovate custom indicators and API tools](https://www.tradovate.com/platform/custom-indicators-api/)
- [Tradovate community: API access](https://community.tradovate.com/t/api-access/12819)
- [NinjaTrader forum: API/MCP questions](https://forum.ninjatrader.com/forum/ninjatrader-8/strategy-development/1340274-ninjatrader-api-mcp-questions?p=1340589)
- [NinjaTrader pricing (EU)](https://ninjatrader.com/eu/en-it/pricing/) and [NinjaTrader copper futures](https://ninjatrader.com/futures/futures-contracts/metals/copper)
- Repo: `config/accounts.yaml` (`ib_paper`), `docs/research/market-alternatives-2026-06-10.md`, `docs/research/tradeable-universe-2026-06-02.md`, `.claude/skills/new-broker/SKILL.md`
