# NinjaTrader end-to-end test, including one real-money round trip (row NT8-E2E-LIVE-ROUNDTRIP)

> **Doc status:** `live` · category `instruction` · last verified `2026-12-02` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

**Gates this adds or changes:** none. This is a test procedure. The order it describes goes through the existing bridge
(`BridgeStore.enqueue_bracket`) by the manager, under the operator's 12-02 instruction quoted below.

Operator, 2026-12-02 ~18:40Z (relayed by Manager Session 2026-12-02a, verbatim): *"we have to get the balance reading
thing figured out. In general, like getting those scripts up and running so that we can have full visibility into
NinjaTrader, very important. And we need to test all of those end to end, including making a small real money trade
for a brief period, just to see that we can execute it correctly."*

## Preconditions (each one checked, not assumed)

| # | Precondition | How to check | Owner |
|---|---|---|---|
| P1 | NT8-VM-BALANCE-READER is **deployed** (merged is not enough) | `/api/bot/version` (or the deploy record) shows the merge sha | manager |
| P2 | Laptop package re-installed with the `JtaEquityWriter` AddOn **compiled** | laptop broker: `<NT8 user dir>\jta-equity\1753042_NetLiquidation.txt` and `Sim101_*.txt` exist and are < 60 s old | laptop broker (inbox ticket) |
| P3 | VM receives equity | `GET /api/bot/nt8/status` → `equity[]` has rows for `Sim101` and `1753042` with `age_s` < 120 | lane |
| P4 | VM balance reader returns it | the journal's next nt8_sim sizing line carries no `balance() returned None`; `/api/diag/accounts`-style balance row for `nt8_sim` and `nt8_live` reads `status ok`, `read_state read` | lane |
| P5 | Live connection up | `nt8_host_state` for the laptop host reads `connected` (same `/api/bot/nt8/status`) | lane |
| P6 | CME open and not in the daily halt | Globex MES trades Sun-Fri 23:00-22:00 UTC (in winter); avoid 21:55-23:05Z and the first/last 15 min of the RTH session | manager |

## Steps: items 1-8 (T084 list on NT8-GOLIVE-EVIDENCE)

| Item | What is proven | How | Pass when |
|---|---|---|---|
| 1 | Scripted **SIM** fill with SL/TP attached | the next rostered nt8_sim package (or the manager's Sim101 MES bracket, same spec as item 2 but `account: Sim101`) | `nt8_results` show entry `FILLED`, then the SL (STOP) and TP (LIMIT) legs `WORKING`, linked by one `oco` |
| 2 | Scripted **LIVE** fill on 1753042 | the order spec below | same as item 1, on 1753042, plus a laptop confirm-dialog match in `nt8-confirm-watch.log` |
| 3 | Token expiry / logon failed | observed, not induced | `nt8-live-state.txt` becomes `needs_human` (not `signing_in`) and ONE alert fires |
| 4 | Equity reaches the VM and sizes | P3 + P4 | balance read for both accounts, `basis net_liq`; the DD switch row on nt8_live stops reading `could_not_look` within one hourly snapshot |
| 5 | Lid close / idle with NT8 connected | observed | live state before and after both `connected`; no missed polls longer than 2 min in `nt8_heartbeat` |
| 6 | 2FA code request | observed (or the fake-host relay test, already passed T089) | relayed code accepted, state back to `connected` |
| 7 | Live order confirm + read-back | part of item 2 | confirm watcher pressed Yes for exactly the matched dialog; read-back state equals NT8 Orders tab |
| 8 | Disconnect then unattended reconnect | observed | `connected` returns with nobody at the laptop, times recorded |

## The real-money round trip (item 2): exact order spec

Sizing note (MEASURED from config): nt8_live has `risk_pct: 0.01` of about $200, a $2 risk budget. One MES contract moves $5
per index point, so **no strategy package can size one micro contract on nt8_live**; this round trip is therefore a fixed
1-contract manual bracket, not a strategy trade. Re-read the balance at P4 before placing.

- **Account:** `nt8_live` → NT8 account `1753042`
- **Instrument:** MES front contract, `nt8_contract_name("MES")` at run time (`MES 12-26` on 2026-12-02; it rolls 8 days
  before the third Friday, i.e. 2026-12-10 → `MES 03-27`).
- **Side / qty / type:** BUY, 1 contract, MARKET, TIF DAY.
- **SL:** last price − 4.00 points (16 ticks; $20 risk, 10% of $200). **TP:** last price + 4.00 points.
  Both are required at entry (the bridge refuses a bracket without them).
- **Margin:** NinjaTrader day margin for MES is $50 per contract (ninjatrader.com margins page, as cited in
  `docs/research/nt8-small-account-contracts-2026-11-29.md`); fits $200 intraday. Do NOT hold into the 22:00Z close.
- **Hold:** at most 5 minutes, or until SL/TP fills.
- **Flatten:** if neither leg has filled after 5 minutes, CANCEL the TP leg, then CHANGE the SL leg to a stop through the market
  (or send a SELL 1 MARKET `close` request and cancel both exit legs). Read back `FILLED` on the exit and both exit legs
  `CANCELLED`/`FILLED`, and NT8 position flat.
- **Path:** ops `exec` (the NTBRT3 pattern): `BridgeStore().enqueue_bracket(account="1753042", instrument=<above>, side="BUY",
  qty=1, sl=<last-4>, tp=<last+4>, entry_type="MARKET", base_id="NTLIVE1")`, then `read_back` every 5 s.
- **Record:** entry/exit fills and times, the three legs' states, realized P&L (venue-measured), the confirm-dialog line,
  and the balance before/after; on NT8-GOLIVE-EVIDENCE (items 2 and 7) and NT8-E2E-LIVE-ROUNDTRIP.

**Expected cost:** 1 round-turn commission + fees (about $1-2 for MES on NinjaTrader's standard plan; CLAIM, read the
fill's commission field) plus at most the $20 stop.

## What would fail it, and what then

- Entry FILLED but no exit legs `WORKING` within 10 s: flatten immediately with a SELL 1 MARKET `close`; file on
  NT8-VM-BRIDGE-AND-GOLIVE-LIST (the held-exit release did not run).
- Confirm dialog not matched: the watcher leaves it; the operator presses No; file the dialog text.
- Balance not read at P4: stop here; the round trip waits for the reader (sizing proof is part of the test).
