# DESK-MACRO-VS-SCAN-TEST — arm B (scan desk), 2026-12-03

> Record only. desk_write.py was not run (not even `--check`), nothing was written to `desk/decisions`, and nothing was sent to a venue.
> Info cutoff: 2026-12-03T19:15Z. Base packet: `DP-20261203T1901Z-scan-1h` (sha `47e192e8…`, cutoff 19:01Z), the latest VM-built 1h scan.
> Files: `packet-orig.json` (as built) · `packet-handfixed.json` · `changes.json` · `arm-B-candidates.json` (every candidate, both passes).

## Results

| pass | packet | decision |
|---|---|---|
| 1 | hand-fixed (near-signals, ML, 4h/1d rows) | **propose EWC long, about 5 sessions**: market 58.65 / SL 57.60 / TP 60.70, p_hit 0.36, E[R] about +0.08, suggestive, novelty `unverifiable`. Marginal. **desk_write.py would refuse it**: no 1h history row prices a 5-session hold. |
| 2 | unmodified | **propose ADAUSDT short, 12 × 1h**: market 0.1378 / SL 0.1406 / TP 0.1321, p_hit 0.38, E[R] about +0.15, priced on 1h h12 short (n 973, +0.37 ATR net), novelty `unverifiable` |

**The hand-fixes reverse the trade.** Pass 2's ADA short is the trade pass 1 rejects. Its only support is the 1h h12 row. The added longer-window row at the same 12h horizon (4h × 3, n 982) is −0.05, and 1d × 1 is −0.01. Both served entry models score ADA long. The recovered near-signals also show that system legs are already firing the crypto shorts (ETH, BTC, AVAX, SOL).

## What the hand-fixes exposed (the measuring stick)

1. **The 1h base-rate window is short, and it was a bear market (MEASURED).** The packet says `up to 3000 closed 1h bars`, but the candle route caps at `limit=1000`, so n ≈ 937–984. For crypto that is 2026-10-23 → 12-03 (BTC 81 549 → 51 646, −37%). For ETFs it is about 6 months (SLV −29%, IAUM −19%, QQQ −8%). So 19 of 41 symbols show "short h48 positive" (+0.6 to +2.8 ATR), and almost every long row is negative. That is the window's drift, not timing. The desk's own replay already said so (PR #20626). On the 4h (2025-09…2026-06 → now) and 1d (2022/2024 → now) windows, the sign often flips. Examples: IAUM 1h h48 short +2.35 vs 4h h30 long +1.74; BTC 1h h12 short +0.49 vs 4h h3 short −0.13.
2. **Near-signals are computed and then thrown away.** `desk_near_signals.py` looked at 27 of 272 legs. It found 6 near-signals (eth_pullback_2h ×2, sol_pullback_2h and avax_pullback_2h short, bars 0; trend_donchian_1h BTC short and slv_trend_1h long, bars 1). It withholds all of them because `read` requires 272/272. The 245 unlooked legs are mostly ml_entry*/index_capitulation (unit unknown to the probe) and *_1d legs (the probe fetches no 1d candles). A `partial` state carrying the found items would turn several `unverifiable` labels into `duplicates_near_signal`.
3. **ML scores exist and are served. The builder just never reads them.** `/api/diag/log_file?name=ml_decision_shadow` has pred_long/pred_short per symbol every 15 min for ml_entry (v1) and ml_entry_v2. At 19:00Z both models were long above tau on all six crypto perps. Context the desk should see beside those scores: v1 is 437 days stale, and its live real-money record on bybit_2 is n 103, mean −0.31 R, se 0.10 (`ml_entry_live_monitor_state`). Equity ml_entry_eq scores are not exposed. `/api/diag/ml_pool_snapshots` has features only.
4. **The schema can't carry a multi-day trade.** Horizons are 1h × {1,4,12,48}, and `desk_write.py` requires the proposal's row on the universe timeframe. For ETFs, the brief's market-close rule means any `max_hold_min` longer than one session blocks the entry, so a multi-day ETF trade cannot have a time stop. The operator's "several hours or even several days" needs (a) 4h/1d rows in the packet, (b) a row key that includes the timeframe, and (c) an ETF time stop counted in sessions.
5. Funding, spread, calendar and regime_cell are `could_not_look` for every symbol (unchanged; not hand-filled).

## Hand-fix list (also in `changes.json`)

- (a) `system_book`: +6 near-signal items recovered from `desk_near_signals.py`, run locally with cutoff 19:01Z and its withheld items captured. +10 ml_entry/ml_entry_v2 items (bars_to_signal 1, side_at_tau with pred > tau, traded symbols) from `ml_decision_shadow` bar 19:00Z. `near_signals_read_state` → `partial_read_hand_fill` (not a schema value) with the denominator. For this test, a found item → `duplicates_near_signal`; otherwise `unverifiable`.
- (b) `ml[]`: 12 served predictions (6 crypto × v1/v2) with tau, the unit (predicted net R at the artifact bracket, 24h) and an `ml_context` block (staleness, live record). Not filled: ml_entry_eq (no score route).
- (c) `history`: +714 rows from the builder's own `base_rates` (same cost stack, funding over hold hours) on 4h (h 3/6/12/18/30 = 12h…5d) and 1d (h 1/2/3/5) bars from `/api/bot/candles` (limit 1000, closed before 19:01Z), plus `universe_htf` (close, ATR14, htf_trend per timeframe). MES/MGC/MHG have no 1d candles on the route.

## Judgement notes

The brief's own evidence bar applied, with no added "when in doubt, no_trade". Pass 1 considered BTC short and long, ETH short, ADA short, GLD long, QQQ long and EWC long. QQQ was runner-up: the desk already holds SPY long and SMH long, and the system holds QLD and TQQQ long, so a third US-beta long is concentration. Pass 2 considered BTC, ETH, ADA, SLV and IAUM/GLD shorts, and longs in general. Each candidate's entry, stop, TP, row and reason is in `arm-B-candidates.json`. Market context the packet does not state: crypto fell about 12% on the day (BTC 59.2k → 51.8k) with a failed 15:00Z bounce, and gold and silver gapped up 2.6% and 3.8%.

## Wall time and cost

Wall time: 19:05Z → about 19:35Z (about 30 min). Session cost: `get_session` returns no usage/cost field, so it is UNVERIFIED and not readable from inside the session. The $12 ceiling is not believed to be at risk.
