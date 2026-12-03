# NT8-E2E-LIVE-ROUNDTRIP — run results (2026-12-03)

Source: the ops exec job records (job ids below) as relayed by Manager Session 2026-12-02c to lane NT8-VM-BALANCE-READER.
The raw JSON stdout lives in each job's ops-exec record on the VM; this file is the relayed summary, not the raw output.
Account 1753042 is real money (NinjaTrader); Sim101 is paper. Instrument MES front month.

| Attempt | Job | Script | Result |
|---|---|---|---|
| 1 | `OPS-20261203T065005Z-exec-6c082c` | v1 (sha df9310…b3bf) | **FAILED**, exit 4. Long had no stop at the venue; operator flattened by hand |
| 2 | `OPS-20261203T082753Z-exec-ee2cf2` | v1, runtime with #31136 | **Partial**, exit 3. Entry, legs and flatten PASS; bracket amend FAIL on read-back |
| 3 | `OPS-20261203T092642Z-exec-f1e995` | v2 (sha 842fcb99…8187) | **PASSED**, Sim101 first, then live; LIVE_EXIT 0 |

## Attempt 1 — 06:51Z, 1753042

- **Fill:** 06:51:37Z, BUY 1 filled at 7411.
- **Exit legs:** sent 06:51:39Z, SL `STOP` 7399 and TP `LIMIT` 7419. The TP read back WORKING 06:51:40Z; the SL never produced a STATE.
- **Flatten:** 06:51:51Z, the script flattened. The TP cancel read back CANCELLED, the SL cancel never did, and the held `-MX` SELL stayed held.
- **Outcome:** the long sat with **no working orders** until the operator closed it by hand around 06:57Z, at about −$12.50 plus fees.
- **Root causes:**
  - (a) `STOP` is not an NT8 OIF order type (the valid ones are MARKET, LIMIT, STOPMARKET, STOPLIMIT), so NT8 dropped the line and the stop never existed.
  - (b) `enqueue_close` held its flatten forever waiting for a cancel read-back.
  - Both fixed in PR #31136, merged 08:17:28Z.

## Attempt 2 — 08:28Z, 1753042 (VM 544f135563, includes #31136)

- **Fill:** 08:28:41Z, BUY 1 filled at 7400.25.
- **Exit legs:** both read back WORKING within 5 s (SL 7397.75 **STOPMARKET**, TP 7417.75). The STOPMARKET fix was confirmed live.
- **Bracket move:** at 08:28:49Z, CHANGE to 7396.25 / 7404.25 was sent.
  - NT8 applied both by 08:28:52Z (broker watcher).
  - The v1 script read only at +0 s and +5 s, never at its 10 s deadline, so it missed the read-back and flattened. (The read-back latency was later measured at ≤5 s in attempt 3; an earlier ~7–9 s figure was an estimate, not a measurement.)
- **Flatten:** both legs CANCELLED at 08:29:02Z; MX SELL filled 7401.25 at 08:29:07Z; flat, net about +1 pt.
- **Cause:** a script bug, fixed in v2 (1 s polling, final read at every deadline, 30 s change window).

## Attempt 3 — about 09:27–09:35Z (v2)

- **Sim101:** the TP filled at 7389.5, and the SL sibling was cancelled.
- **1753042 (live):**
  - BUY 1 filled at 7389.75.
  - The bracket CHANGE to fill ∓ 4 was confirmed within 5 s.
  - It was held 300 s, then flattened on time: both legs read back CANCELLED.
  - The close filled at 7392.75, flat at 09:35:10Z. **LIVE_EXIT 0.**

Mechanics proven end to end on real money: VM → `BridgeStore.enqueue_bracket` → laptop bridge → NT8 entry fill, STOPMARKET and LIMIT exit legs WORKING, bracket amend, venue-side cancels, MARKET flatten, read-back of every step. Rows: NT8-E2E-LIVE-ROUNDTRIP (done), NT8-GOLIVE-EVIDENCE, NT8-STOP-TYPE-AND-CLOSE-RELEASE (done).
