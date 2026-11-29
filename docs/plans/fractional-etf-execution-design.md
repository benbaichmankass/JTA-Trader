# Fractional-share ETF execution on Alpaca (design, 2026-11-29)

> **Doc status:** `unknown` · category `plan` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · row `FRACTIONAL-ETF-EXECUTION` · supersedes the shape in [`docs/research/fractional-day-bracket-rearm-design-2026-11-23.md`](../research/fractional-day-bracket-rearm-design-2026-11-23.md) (its probe results stand)

**Gates this adds or changes: none.** No flag and no new switch. The roster and the two execution gates decide what trades, as before. The change only replaces a per-trade refusal (`risk_refused: sized_qty=0` when one whole share is unaffordable or over the risk budget) with a fractional order. Nothing halts (Prime Directive rule 7).

## 1. Venue facts this rests on (MEASURED, Alpaca paper)

| Fact | Evidence |
|---|---|
| A fractional order must be `order_class: simple`. Bracket and OCO are refused (HTTP 422) | run 45251691248, 2026-11-23 |
| A resting fractional stop holds every share, so a take-profit limit beside it is refused (HTTP 403, "insufficient qty available") | same run |
| Fractional orders are `time_in_force: day` only (no GTC) | venue doc; research note § 1 |
| A fractional DAY stop placed while the market is closed is accepted (`new`) and read back as an open order | run 45399132227, 2026-11-24 13:02Z |
| All 14 index/leveraged ETF candidates are `fractionable: true` (paper asset master) | run 45250700088 |
| IBKR's API refuses fractional orders (Error 10243), so Alpaca is the only route | run 45258885219 |

Not measured: whether a stop queued before the open triggers correctly at the open (§ 6 says what will settle it).

## 2. Design

**When.** Whole shares are always preferred, because they keep the venue GTC bracket with a resting target. A **fractional long** is used only when the whole-share size is 0 on an Alpaca plain equity/ETF ticker (`risk.fractional_fallback_ok`: Alpaca only, long only, OCC option symbols never match). It gets the same risk budget and the same margin/exposure clamps at the account's precision, and is refused below the venue's $1 minimum notional. By construction it is always under 1 share. Shorts stay whole-share, because Alpaca has no fractional shorts.

**Entry.** `AlpacaClient._place_fractional` sends a simple DAY **market** buy by `qty`, never by `notional`: the journal must hold the exact number the venue fills, or the reconciler reads drift. It confirms the fill like `place()` and, once it sees the fill, posts the DAY stop at once.

**Protection: the venue carries the stop.** `place_protective` (the naked sweep's re-arm) and `place_stop_only` place a simple **DAY STOP** for the exact fractional qty when the row is fractional. The existing sweep (`_check_broker_naked_equity_positions`) re-arms whenever the stop side is absent. A DAY stop lapses at each close, so the sweep re-arms it right after the close and keeps retrying every tick until one rests. Whether Alpaca accepts and queues a DAY stop placed straight after the close is UNMEASURED; one placed pre-market is measured as accepted and queued (run 45399132227), so in the worst case the retries land it in that window. That gives the daily re-arm the operator accepted on 11-23 without a new job, timer or register. The re-arm cancels only this row's own reducing legs (`_scoped_rearm_cancel`, whose sibling-size tolerance is now exact for fractional sizes rather than ±0.5 share) and restores them if the new stop is refused.

**Target: the system carries the take-profit.** The venue cannot rest a target next to a fractional stop. `order_monitor._fractional_tp_watch` runs in the same sweep. In the regular session, a fresh last trade (≤ 120 s old) at or through `trades.take_profit_1` exits the row through `_exit_alpaca_row(reason="tp")`, the trade-scoped close every exit uses: it cancels this row's own stop first and never flattens a sibling. Fractional rows are never graded `target_naked`, because their target is system-held by design. **Why not the reverse** (venue TP, system stop)? A loss is the side that runs away, so protection must live at the venue. A missed TP costs only the overshoot.

**Extended hours.** Stops do not trigger outside the regular session at Alpaca, whether GTC or DAY, so the overnight gap risk is the same as for whole shares. The TP watch sends nothing outside RTH. `_close_extended_hours` now keeps a fractional qty: `int()` read 0.4 shares as 0 and returned "no open position", which was a false exit.

## 3. Failure handling (no halting)

| Failure | What happens |
|---|---|
| Stop refused at entry | `place()` reports it in `protection`; the sweep arms it on the next tick |
| Re-arm refused or the API is down | The sweep retries every tick. The existing per-row re-arm budget and refusal pager raise ONE red flag; a stop already through the market exits via the existing breach path |
| Stop lapses at the close | Expected daily. The sweep re-arms a DAY stop that queues for the next session |
| TP crossed while the market is closed | No order is sent; the stop stays armed. The next RTH sweep exits if price is still through the TP |
| Venue says "not fractionable" | The order is refused, an honest per-trade refusal and the same outcome as today's `sized_qty=0`. Never bumped to 1 share |

## 4. Journal and reconciler (the SH-orphan class cannot recur)

The 0.5-share SH "orphans" on alpaca_paper (row `ALPACA-PAPER-SH-FRACTIONAL-ORPHANS`; trades 8488–8490, adopted 13:02, 13:35 and 14:07Z on 11-24) line up with the 11-24 13:02Z premarket probe (run 45399132227). That probe filled 0.5 SH with no journal row, the reverse reconciler adopted it, and the resolver's close was queued for the open (14:30Z) while the row was booked closed. So it was re-adopted about every 32 minutes until the open. This design avoids it on three counts. A bot fractional entry is journaled with its package at the exact venue qty, so there is nothing to adopt. `AlpacaClient.close` *defers* on a closed market rather than queueing a market order. And the TP watch only exits in RTH.

## 5. TP doctrine

Every fractional row keeps the package's real predictive TP (`take_profit_1`) from entry, and active management's TP moves land on that field, which the watch reads every sweep. The TP is *system-held* rather than venue-resting. That is a deliberate departure from "both legs rest at the venue", forced by the measured venue rule in § 1. `scripts/ci/check_tp_doctrine.py` grades config and is unchanged by this diff. Known gap: `modify_protective` (a live-review amend of venue legs) was not exercised on a fractional row; an SL amend there is the follow-up named in the PR.

## 6. Proof, and what stays open

- **Pre-merge paper proof:** `broker-fractional-probe.yml` phase `client` drives this branch's own `AlpacaClient` on paper in one RTH window: fractional entry, then a DAY stop, then the sweep's re-arm, then the trade-scoped close, ending flat with no residual orders.
- **Not provable pre-merge on alpaca_paper:** an overnight hold. The bot's reverse reconciler adopts any position without a journal row, which is the orphan mechanism in § 4. So the session-open re-arm of a bot-owned row is the **post-merge observation**: on the first fractional row, its DAY stop must read `new` before the next 13:30Z/14:30Z open and the row must reconcile with no `orphan_adopt`.
- **Merging is the real-money switch.** It applies to every alpaca_live rostered long that whole-share sizing refuses today (`ml_entry_eq_struct`, whose 22 of 23 attempts on 11-16/17 were `sized_qty=0`, and any other roster leg below one share). Shorts are unaffected. Roster moves (e.g. QQQM via `AFFORDABILITY-PROXY-QQQM`, owned by ML-PRIMARY) stay separate Tier-3 decisions.
