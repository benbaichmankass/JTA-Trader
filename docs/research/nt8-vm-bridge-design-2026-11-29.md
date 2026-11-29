# NinjaTrader 8 bridge (VM side): design, Sim101 round-trip definition and test plan (2026-11-29)

> **Doc status:** `unknown` · category `architecture` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

> Lane `NT8-VM-BRIDGE-AND-GOLIVE-LIST` (Manager Session 2026-11-29c, operator directive 2026-11-29 ~14:50Z). Builds on [`ninjatrader-first-pass-2026-11-29.md`](ninjatrader-first-pass-2026-11-29.md) § 5 (Route C, the laptop bridge).
> **Gates this adds or changes: none.** Nothing refuses a new entry or flips a mode. The first-pass memo's two PROPOSED gates (read-back mismatch blocks entries; missed heartbeat blocks entries) are **not built**. Here a mismatch or a silent laptop is a needs-attention row and nothing more. The one per-item rule: an ENTRY the laptop has not picked up within 120 s expires instead of being sent late. That is order hygiene on one request: a market order sent minutes after its signal is a different trade. Exit legs, cancels and changes never expire.

## 1. Transport: the laptop pulls over the existing API

| Choice | Why |
|---|---|
| **Pull over HTTPS through Caddy** (`ict-bot.duckdns.org`, new routes under `/api/bot/nt8/`) | The laptop opens no inbound port, and the VM already serves TLS. One small router; no new service, no new host. |
| **Rejected: git branch as the queue** | It works for the desktop-broker inbox, but each commit adds 5+ minutes of latency (ict-git-sync) and history noise. Order flow needs seconds. |
| **Rejected: WebSocket / push** | The laptop sleeps and drops connections. A poll that reconnects by itself is simpler and more robust. |

Routes (`src/web/api/routers/nt8_bridge.py`). All three check header `X-NT8-Bridge-Token` against the VM env `NT8_BRIDGE_TOKEN` and fail closed (503 when unset, 401 when missing or wrong). The token uses its own header so a proxy-injected `Authorization` can never collide with it. All three are carved out of the site gate because the router does its own check (`auth.py`).

| Route | Purpose |
|---|---|
| `GET /api/bot/nt8/requests?account=Sim101&host=<name>` | REQUESTs to act on. Delivery is at-least-once: a request repeats until the first RESULT for its id arrives. Each poll is also the heartbeat. |
| `POST /api/bot/nt8/results` `{"host","results":[RESULT…]}` | Stores lines once (sha256 of the canonical line) and applies each one to its request. Malformed lines are counted, never fatal. Max 500 lines per post. |
| `GET /api/bot/nt8/status` | Heartbeats, request counts by status, and the needs-attention list. |

Store: `src/units/accounts/nt8/bridge_store.py`, a SQLite file of its own (`paths.nt8_bridge_db_path()`, beside the journal) so a 2-second poll never locks `trade_journal.db`.

## 2. Order packages to REQUESTs

`exchange: ninjatrader` is wired the way new brokers are wired (`.claude/skills/new-broker/SKILL.md`):

| Touch point | What |
|---|---|
| Integrator | `NinjaTraderAPI` + `EXCHANGE_MAP["ninjatrader"]` |
| Caps | `EXCHANGE_MANAGEMENT_CAPS["ninjatrader"] = {modify, close}` |
| Coordinator | `nt8_client_for(account_cfg)` → `NT8BridgeClient` |
| Executor | the `_submit_order`, `modify_open_order` and `close_open_position` branches in `execute.py` |
| Account field | `nt8_account` is the NT8 account name written into the OIF |
| PnL source | none declared (local compute, the default); `contract_value_usd` comes from `config/instruments.yaml` |

- **Bracket at entry (TP doctrine).** One package becomes three REQUESTs:
  - `<base>-E`: MARKET (or LIMIT) PLACE, tif DAY.
  - `<base>-SL`: STOP on the opposite side, tif GTC.
  - `<base>-TP`: LIMIT on the opposite side, tif GTC.

  SL and TP share `oco = <base>-OCO`, so NT8 cancels one when the other fills. The two exit legs are **held until the entry's FILLED is read back**. An exit sent before the fill would open a position on its own. The unprotected window is the laptop's FILLED post plus one poll, about 2–4 s at a 2 s poll. Missing or inverted SL/TP, or a fractional qty, is refused before anything is queued.
- **Contract month.** `nt8_contract_name()` gives `"MES 12-26"`-style names:
  - Metals use the `ib:` `active_months` + `roll_days_before_month` rules in `config/instruments.yaml` (one roll rule shared with IB).
  - Index micros are quarterly and roll 8 days before the 3rd-Friday expiry.
  - Never a per-account symbol map.
  - MEASURED: on 2026-11-29 it returns `MES 12-26`, which matches the laptop's own Sim101 tests.
- **Modify** queues a CHANGE for the trade's own `-SL` / `-TP`. The CHANGE id carries a hash of the new price, so asking twice for the same move is one request.
- **Close** queues a CANCEL for each resting leg, then a MARKET on the opposite side. That market leg is held until both cancels read back CANCELLED. If a protective leg already FILLED, the close is retired, because a market order there would open a new position.
- **Idempotency.**
  - The request id is the primary key, and the laptop dedupes by id.
  - A RESULT is stored once.
  - The journal's `broker_order_id` is the base id, and `sl_order_id` / `tp_order_id` are `<base>-SL` / `<base>-TP`.

## 3. Read-back, reconcile, needs-attention, no halting

- An order's state is the laptop's read-back from NT8 `outgoing\` (`BridgeStore.order_state`). It is never what we sent. No result yet is `read_state: no_result_yet`, never 0.
- Needs-attention (`/status`):
  - Recorded per item: `refused`, `error`, `exit_leg_rejected` (the position may be unprotected), `close_rejected`, `entry_expired`, `no_state`, `result_for_unknown_id` (a hand-placed order).
  - Computed: `delivered_no_result` (no RESULT after 90 s), `laptop_silent` (requests pending and no poll for 120 s).
- Every failure is contained to its own request and the queue keeps serving the rest. Nothing flips a mode or blocks other entries.
- **Not yet built:**
  1. Order-monitor reconcile of the journal from RESULTs: entry fill price, close on an SL/TP FILLED, close reason.
  2. A red-flag poster that sends needs-attention to the operator alert channel.

  Both are filed as row `NT8-JOURNAL-RECONCILE`. Both are needed before any leg is rostered on `nt8_sim`, and not for the round-trip proof.

## 4. The Sim101 round trip: definition and test plan

**Definition (operator's "full pipeline round trip"):**
1. A bot-originated Sim101 order goes VM → laptop intake → NT8.
2. It is confirmed, and WORKING is read back.
3. The RESULT is posted to the VM.
4. A cancel (or a close) runs with the same read-back.
5. No hands at any step.

**Steps:**

| # | Step | PASS means | Who |
|---|---|---|---|
| R0 | Deploy this PR. The operator originates `NT8_BRIDGE_TOKEN` (GitHub Actions secret + the laptop user env `JTA_NT8_BRIDGE_TOKEN`). `sync-vm-secrets` mirrors it. | `GET /status` returns 200 with the token, 401 without | VM lane / operator (value only) |
| R1 | The laptop poller (inbox T053) runs | `/status` heartbeat age < 10 s | laptop |
| R2 | The VM queues `NTB-RT1`: a LIMIT bracket on Sim101 MES, entry far from market (via `BridgeStore.enqueue_bracket`, run on the VM through the ops channel) | the laptop posts SENT → SUBMITTED/ACCEPTED → **WORKING** for `NTB-RT1-E`; the VM stores them | VM + laptop |
| R3 | The VM queues `enqueue_cancel(orderid=NTB-RT1-E)` | **CANCELLED** read back for `NTB-RT1-E`; the cancel request is terminal; the held SL/TP are retired | VM + laptop |
| R4 | MARKET bracket on 1 MES (Sim101), during RTH | entry FILLED → SL+TP released → both WORKING (OCO) | VM + laptop |
| R5 | `enqueue_change` moves the SL by 1 tick, then back | WORKING read back for each CHANGE (new price visible in NT8) | VM + laptop |
| R6 | `enqueue_close` | both legs CANCELLED, then the MX market leg FILLED; NT8 position flat | VM + laptop |
| R7 | Through the executor: put `nt8_sim` on `mode: live` with one leg, or use a smoke package through `execute_pkg` | the journal row has `broker_order_id = <base>` and the queue has the bracket | after `NT8-JOURNAL-RECONCILE` |

R2–R3 is the operator's "round trip". R4–R6 cover new-broker's six capabilities except **read balance / positions**: the laptop contract has no positions or balance read yet, which is a gap to close in a later inbox task. Every row records its timestamps (the latency of each hop) in `docs/research/nt8-sim-round-trip-<date>.md`.

## 5. What goes to the operator

- One value to originate: `NT8_BRIDGE_TOKEN` (any random 40+ char string), put into both the Actions secret and the laptop env var. Nothing else.
- Funding and the go-live list: [`nt8-golive-list-2026-11-29.md`](nt8-golive-list-2026-11-29.md).
