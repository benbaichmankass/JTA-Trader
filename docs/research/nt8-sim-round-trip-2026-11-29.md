# NinjaTrader bridge: Sim101 round trip, results (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

> Lane `NT8-VM-BRIDGE-AND-GOLIVE-LIST`. This doc records the results of the test plan in [`nt8-vm-bridge-design-2026-11-29.md`](nt8-vm-bridge-design-2026-11-29.md) § 4 (R0–R7). The bridge is PR #30293, merged 2026-11-29 17:34Z as `7d193e5eb9`. Tier-1 evidence. **Gates this adds or changes: none.**

## Scope

**What this proves:** VM bridge queue → laptop poller → NinjaTrader 8 (Sim101) → read-back posted to the VM.

**What it does not prove:** that the bot can originate the order. The bot-originated leg is coordinator → `execute_pkg` → `nt8_sim`, recorded as `broker_order_id`. Here the test orders were queued directly into `BridgeStore` through the ops channel. That leg gets its own check (R7) once a leg is rostered on `nt8_sim`, together with row `NT8-JOURNAL-RECONCILE` (manager condition, 2026-11-29 17:36Z).

Every test order is Sim101 only. The laptop refuses any other account locally.

## Results

| Step | What | Observed (MEASURED) | Verdict |
|---|---|---|---|
| R0 | Deploy + token | Operator set `NT8_BRIDGE_TOKEN` (Actions secret + laptop env var, laptop reports length 40). Sync-vm-secrets issue #30319 opened 17:35Z. `GET /api/bot/nt8/status` returns **401** without the token at 17:39:59Z (404 at 17:35Z before deploy; `/api/health` 200 as the positive control). | PASS |
| R1 | Laptop poller heartbeat | `/status` at 17:42:13Z: host `SHAY`, account Sim101, heartbeat age **2 s**, 47 polls | PASS |
| R2a | Plumbing run, CME closed | Ops job `OPS-20261129T174057Z-exec-c1f2f1` queued `NTBRT1` (Sim101 MES 12-26 BUY 1 LIMIT 5000, SL 4990 / TP 5010 held) into `/data/bot-data/nt8_bridge.db`. Read-back job `OPS-20261129T174142Z-exec-333fa3` at 17:42:13Z: `NTBRT1-E` state **REJECTED** (event STATE, laptop t 17:41:23.495Z), request terminal (`rejected`). The held SL/TP were retired with it (Sim101 terminal count 3). | PASS: the full chain VM → laptop → NT8 → VM works. The REJECTED is expected while CME is closed ("no market data", the same as the laptop's 13:48Z local test). |
| R2b | Real run after the CME open | Ops job `OPS-20261129T230923Z-exec-12f295` queued `NTBRT2` at 23:09:24Z (Sim101 MES 12-26 BUY 1 LIMIT 5000). Laptop results for `NTBRT2-E`: **SENT** 23:09:24.608Z (OIF `PLACE;Sim101;MES 12-26;BUY;1;LIMIT;5000.0;0;DAY;;NTBRT2-E;;`) → **SUBMITTED** 23:09:26.743Z (request acked) → **REJECTED** 23:09:48.000Z (request terminal, `rejected`; the RESULT carried **no reason text**). Heartbeat healthy (host SHAY, age 0.1 s). | **FAIL (not WORKING).** VM → laptop → NT8 → VM ran end to end in 24 s, but NT8 rejected the order. Cause not yet known; see Findings. Re-run as `NTBRT3` once it is. |
| R3 | Cancel | Not possible: `NTBRT2-E` was already terminal (REJECTED) | blocked on R2b |
| R4–R6 | Market bracket fill, OCO legs, CHANGE, close | — | not run yet |
| R7 | Bot-originated order via `nt8_sim` | — | waits on a rostered leg + `NT8-JOURNAL-RECONCILE` |

**Latency (R2a).** Queued at about 17:40:57Z (job time). The laptop's REJECTED read-back is stamped 17:41:23.5Z, about 27 s end to end, and that figure includes the ops runner picking up the job. It is an upper bound, not the bridge's own latency.

## Findings

- **R2b rejected. Cause CONFIRMED: no market data.** NT8 log at 23:09:47Z (laptop broker, inbox T062): `Native error='There is no market data available to drive the simulation engine.'`
  - The operator's NT8 user has **no market-data entitlement** (`User2MarketDataEntitlement` is empty).
  - Sim101 runs on the `Simulation` connection, which has no feed behind it.
  - NTBRT1 and every earlier laptop test were rejected the same way. So the plumbing run's REJECTED at 17:41Z had this cause too, not only "CME closed".
  - The other candidates (contract month, price distance) are not needed to explain it. The OIF field order matched NT8's documented PLACE format and NT8 reported SUBMITTED, so it was never the cause.
  - **No simulated-feed fix exists for this NT8 build.** The broker found this (T063 reply, ~23:20Z). The build offers only Live, Playback and Simulation connections. The Simulation mode that drives Sim101 takes its data from NinjaTrader's servers and needs a CME entitlement, and there is no simulated-data connection to add. That corrects the "Simulated feed now" plan relayed at ~23:15Z.
  - **Current plan:** the operator funds the NinjaTrader Brokerage account. The operator said (~23:18Z): *"I will also fund the account which should give access to the data fees."* NinjaTrader's public pages say funded accounts get complimentary Level-1 CME data, but that is not yet verified in this account. The broker watches for the entitlement and a live MES 12-26 price (T064). Then `NTBRT3` rests a limit about 2% below that price, so it should read back WORKING and then CANCELLED after the cancel (R2b/R3 re-run).
  - **R2b/R3 are therefore blocked on the operator's funding and the data entitlement**, likely not tonight. The bridge itself is not the blocker: VM → laptop → NT8 → VM has run end to end twice.
- **Laptop-side hardening added during the run:**
  - NT8's reject reason now rides in each RESULT's `detail` field (executor restarted 23:12:57Z). The VM stores the whole line, so the reason is visible in `nt8_results.raw`.
  - A popup watcher, `JTA-NT8-PopupWatch`, handles NT8 dialogs.
- **Bridge gap found (filed on `NT8-JOURNAL-RECONCILE`):** an ENTRY that reads back REJECTED retires its held legs, but it does **not** raise a needs-attention row. Only REFUSED/ERROR events and exit-leg rejects do. So a rejected entry shows only in `read_back`. That should be an `entry_rejected` attention row carrying the RESULT line.

- **`result_for_unknown_id` × 2 (N1, N2).** These are the laptop's pre-bridge local test results from about 15:00Z, re-posted on its first upload. Stored and flagged as designed (needs-attention), and harmless. The laptop is being told to skip pre-bridge history (manager, 17:42Z).
- **The DB path resolved as designed:** `/data/bot-data/nt8_bridge.db`, beside the journal, read under the web API's own `DATA_DIR`.
- **Mechanics:** the lane's own session could not submit ops-channel `exec` jobs (its permission classifier refused them). The manager submitted them under the operator's 14:50Z directive.
