# Active-management venue audit — 2026-12-05

> Read-only audit, DESK-OPS-W49 (session_01AFoLuL7TqaTkeSTL4pq2Ya), at the operator's request relayed by Manager Session 2026-12-05a.
> Question: does every announced bracket change actually reach the broker, on every account carrying the package?

## Answer

**Yes, on every account the mechanics allow.** All 6 current real-money and mirror legs (bybit_2 ×3, bybit_portfolio ×3) and both alpaca XLU legs rest at the venue at the latest announced SL/TP, to the tick. velotrade_1's BTC leg matches too.

There are exactly **two mismatches**, both on velotrade_1's ETH short and both already known:

1. **TP capped.** The TP is clamped to the 9.9% venue cap: 1273.87 = package entry 1413.84 × 0.901.
2. **SL not tightened.** The SL tighten to 1431 was skipped by the per-account mechanics gate *because of* the TP mismatch.

No announced change failed to reach a venue for any other reason.

## Populations and sources

| Source | Population | Read at (UTC) |
|---|---|---|
| Alerts ledger `/api/diag/alerts?since=2026-12-05T00:00Z&kind=trade-update` | 153 rows, read_state `read`, not truncated | 12:23 |
| LTR applies: `log_file?name=live_review_rows_watch` (400 lines), verdict `dispatched` on 12-05 | 11 dispatches (10 closes, 1 SL tighten) | 12:0x |
| Venue, bybit: `/api/diag/bybit_open_orders` and `exchange_positions` (bybit_2 needed `deadline_s=30`; the default 8 s/15 s timed out) | bybit_2, bybit_portfolio | 12:24–12:27 |
| Venue, alpaca: `/api/diag/alpaca_open_orders` and `exchange_positions` | alpaca_live, alpaca_portfolio | 12:26 |
| Venue, velotrade: `/api/bot/prop/status?account_id=velotrade_1` (positions_source `venue_terminal`, MEASURED) | velotrade_1 | 12:23:20 |
| Announced state: journal `trades` (200 most recent rows, back to 12-04 19:09Z), open rows | open legs | 12:24 |

Kinds `trade_update` and `bracket` were queried separately: read_state `read`, 0 rows each since 12-05 00:00Z.

### The 153 trade-update alerts by delivery

- 80 `telegram_ok`, all bybit_2.
- 4 `batched` and 1 `raised` (bybit_2).
- 66 suppressed by policy:
  - 55 bybit_2 `duplicate_package_event`, a second announcement of the same package change. This is why consecutive delivered pings' "from" value often does not equal the previous "to".
  - 5 bybit_portfolio `covered_by_real_money_ping`.
  - 4 bybit_1 `testing_paper_suppressed`.
  - 2 velotrade_1 `duplicate_package_event`.
- 2 batch-header rows.

Almost all delivered bracket pings are the trend_donchian_eth_4h `donchian_measured_move` TP re-targeting, roughly every 5–10 minutes. Those are the leg's own TP-doctrine moves, not desk actions.

## Open packages: announced vs venue

| Package | Account | Announced SL / TP | Venue SL / TP | Match |
|---|---|---|---|---|
| pkg-e2784b0411434895 ETH short (trend_donchian_eth_4h) | bybit_2 (10380, venue 0.05) | 1431 (LTR floor 11:54Z) / 1203.6459 (12:23:35Z ping) | 1431.0 / 1203.65 | **y** |
| same | bybit_portfolio (10381, 17.38) | 1431 / 1203.6459 | 1431.0 / 1203.65 | **y** |
| same | velotrade_1 (0.13) | 1431 / 1203.65 | 1488.2 / 1273.87 | **n**: TP cap clamp (known); SL tighten skipped as mechanics_mismatch (known, PROP-VELOTRADE-TP-MISMATCH) |
| pkg-3d4dde02d83c4de0 XRP short (trend_donchian_xrp_4h) | bybit_2 (10387, 74) | 0.79354643 / 0.6620548 (no 12-05 change) | 0.7935 / 0.6621 | **y** |
| same | bybit_portfolio (10388, 21,982.6) | same | 0.7935 / 0.6621 | **y** |
| pkg-916aea82960d494d BTC long (ml_entry, opened 12:03Z) | bybit_2 (10432, 0.001) | 41,250.2875 (12:04:35Z ping, 39,790.8 → 41,250.287) / 48,911.05 | 41,250.3 / 48,911.1 | **y** |
| same | bybit_portfolio (10433, 0.35) | same | 41,250.3 / 48,911.1 | **y** |
| same | velotrade_1 (0.002, guard-shrunk) | same | 41,250.29 / 48,911.05 | **y** |
| pkg-237c66ee2c864f76 XLU long (claude_desk_macro) | alpaca_live (3) | 43.8 / 45.9 | stop 43.8 (held) / limit 45.9 (new), bracket | **y** |
| same | alpaca_portfolio (3,186) | 43.8 / 45.9 | stop 43.8 / limit 45.9, bracket | **y** |

nt8_live: no open package. The nt8 queue's newest request is still NTLIVE1-0929 (12-03, closed filled). exchange_positions has no position model for nt8_live, so its venue state is could_not_look.

## Closed packages: flat at the venue

All 12-05 LTR closes are verified flat. bybit_2 now holds only BTC 0.001, ETH 0.05 and XRP 74, all owned above; bybit_portfolio likewise; velotrade_1 holds only BTC 0.002 and ETH 0.13.

| Package | Close (UTC) | Accounts | Venue now |
|---|---|---|---|
| pkg-4049019ec6af4544 ETH ml_entry short | 10:08:52 | bybit_2 | flat (the ETH 0.05 that remains is e278's) |
| pkg-9c0a819c71ed450c SOL ml_entry short | 10:10 | bybit_2, bybit_portfolio, velotrade_1 (ticket "closed") | no SOL anywhere: flat |
| pkg-8faa954a340d4cce ADA ml_entry long | 10:35:08 | bybit_2, bybit_portfolio | no ADA: flat |
| pkg-b3219932be1140cb BTC ml_entry long | 10:35:35 | bybit_2, bybit_portfolio | flat; the only BTC is the new 916a leg |
| pkg-c7f3631b367545b4 (01:46Z), pkg-f4eb27263d1443ea (04:08Z) | earlier | bybit_2 (+ mirror/velotrade) | no residual position on any account |

Not covered: pkg-ea47b0e493a94e02 (bybit_1 demo) and pkg-900a6ceea7384af3 (QQQ alpaca_paper, deferred until Monday's open). Both are paper/testing, outside this audit's real-money and prop scope.

## Limits

- **Point-in-time comparison.** The audit proves the latest announced level of each leg is resting at the venue now. Intermediate TP re-targets are evidenced only indirectly: each later ping's "from" equals the venue-resting value that the next move replaced, and the latest one is at the venue. No per-amend venue receipts were read.
- **Journal window.** The 200 most recent journal rows reach back to 12-04 19:09Z. Older open legs are covered by the venue position reads, which show nothing unowned on bybit_2, bybit_portfolio, alpaca_live or alpaca_portfolio.

## Follow-ups (already filed)

- **PROP-VELOTRADE-TP-MISMATCH** (state done; manager asked to reopen): the TP-cap mismatch blocks SL-only tightens on velotrade.
- **LTR-MECH-FLOOR-SETTLE-RACE:** the 11:54Z venue_sl_diverges alarm, true on velotrade_1.
- **UI vs API (operator report: Telegram shows the changes, the UI does not):** the API (`/api/bot/positions`, 11:56Z per the manager) and the venue both hold the new values. The gap is in the SPA's refresh, not the trade path. Not investigated here.
