# S0b — trader and web-api profile, first measured pass (read-only, wall time)

> **Doc status:** `unknown` · category `plan` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · written 2026-11-28 by lane INFRA-BUILD-20261128 for row COMPUTE-TOPOLOGY-REVIEW (item S0b of [`compute-topology-design-2026-11-28.md`](compute-topology-design-2026-11-28.md) § 5); a measurement note, no fix is made or proposed for deploy here
>
> **Gates this adds or changes:** none.

## 1. What was measured, and what it is not

**Source:** `GET /api/diag/tick_cost` (the existing hooks), read at 2026-11-28 11:44Z. **Population:** the trader process started 10:47:29Z; `ticks_measured` 58 ticks (≈ 57 minutes, one tick a minute); 62 builder names in `builders` (2,436 `pipeline.signal_build` calls = 42 per tick; a name can be called several times a tick); `hooks_attributed_pct` 93.0 (7 % of the tick is outside any hook). **These are WALL milliseconds, not CPU.** A hook that waits on a venue API counts the whole wait. The hooks cannot say how much of any line is CPU, so **no line below is a CPU share of the 2 OCPU**; that needs a sampled profile (§ 5). The web-api has **no** timing route (`/api/diag/request_latency`, `route_timings`, `process_cpu` do not exist: the host answered and the route is absent), so the web-api rows are outside-in timings of a few GETs.

## 2. The trader tick (n = 58, mean 18.73 s, max 37.74 s)

| Rank | Hook | n | mean | share of tick (wall) | What it is |
|---|---|---|---|---|---|
| 1 | `pipeline.signal_build` | 2,436 | 198 ms | 41.2 % | every strategy builder, every tick (42 calls x 58 ticks) |
| 2 | `fetchby.signal_build` (nested in 1) | 3,368 | 83 ms | 23.8 % | candle fetches made by the builders (venue: alpaca 13.4 %, bybit 10.3 %, IB 2.2 %) |
| 3 | `pipeline.regime_bar_scoring` | 2,436 | 21 ms | 4.4 % | regime scoring per builder |
| 4 | `journal_sync.wait` | 59 | 481 ms | 2.4 % | waiting for the journal lock |

**Per-builder cost** (`builders`, mean ms per call x calls per tick = `per_tick_ms`; the 62 names sum to **7.74 s of the 18.73 s tick**):

| Builder | per tick | Note |
|---|---|---|
| `e4_oi_shock_1h` | 1,261 ms | 6 calls/tick at 210 ms |
| `ml_entry` | 966 ms | 18 calls/tick at 54 ms |
| `ict_scalp_xrp_5m` / `_sol_5m` / `_avax_5m` / `ict_scalp_5m` | 259-307 ms each | 4 legs ≈ 1.1 s |
| `turtle_soup` | 271 ms | |
| 23 builders named `*_1d` or `*_4h` | **1,927 ms together** | each runs **every tick** (n = 58 in 58 ticks) |

The 1d and 4h builders ran 58 times in 58 ticks. Whether each does the work again or returns early when its bar has not advanced is **not visible in the hooks**; the 115 ms mean of a daily-bar leg suggests it recomputes, but that is an inference.

## 3. The reconciliation loop (off the tick; n = 57, mean 21.33 s, max 27.23 s)

`reconciliation_loop` runs once a minute and takes about 21 s of wall time. Its parts (all `offloop_hooks`): `prefetch_equity_sweep_reads` 7.84 s, `reconcile_orphan_exchange_positions` 6.31 s, `reconcile_open_trades` 2.91 s, `watchdog_stuck_strategies` 1.96 s, `check_broker_naked_bybit_positions` 1.30 s, `reconcile_netting_partial_closes` 0.59 s. These are venue-API reads (wait, not compute), so they are a **latency and rate-limit** cost more than a CPU cost, **unverified**.

## 4. web-api (outside-in, one sample each; TTFB from the sandbox, so it includes network)

| Route | TTFB | Size | Note |
|---|---|---|---|
| `/api/bot/work/checklist` | 2.36 s cold, then 0.18-0.39 s (3 repeats) | 7.75 MB | cold once, then served warm; **not a hot spot on repeat** (my first read of 2.36 s was the cold call) |
| `/api/bot/performance` | 1.10 s, 0.79 s | 201 KB | the slowest warm route sampled |
| `/api/bot/strategies` | 0.41 s | 155 KB | |
| `/api/bot/config` | 0.38 s | 46 KB | |
| `/api/bot/positions` | 0.23 s | 0.8 KB | |

Nothing here shows what the handlers cost in CPU. Two cheap facts for later: the checklist response is **7.75 MB per call** (bandwidth and JSON encode, even when warm), and `/api/bot/performance` costs 0.8-1.1 s per call on a path the SPA polls.

## 5. Ranked hypotheses (none is a finding yet) and what would settle each

| # | Hypothesis | Evidence so far | Settled by | Fix tier if confirmed |
|---|---|---|---|---|
| H1 | The 23 daily/4h builders recompute every minute although their bar changes once a day / 4 h (≈ 1.9 s of the 18.7 s tick) | 58 calls in 58 ticks, 115 ms mean | read the builder for an early return on an unchanged bar; a sampled CPU profile of one tick | **order path** (the signal builder feeds dispatch): Tier-2/3, an Opus lane |
| H2 | `e4_oi_shock_1h` (6 calls/tick) and `ml_entry` (18 calls/tick) are the two most expensive builders | 1.26 s and 0.97 s per tick | the same | order path |
| H3 | The 18.7 s tick is mostly I/O wait, so a tick's CPU is far below its wall time | fetch hooks are 23.8 % of the tick; builders 41.2 % includes them | `py-spy dump` / `top -H` samples over a few ticks | measurement only |
| H4 | The reconciliation loop's 21 s is venue-API wait and sets the rate-limit footprint | its hooks are venue reads | CPU time vs wall for that thread | none (not CPU) |
| H5 | web-api CPU is dominated by large JSON responses | 7.75 MB checklist, 201 KB performance | a per-route timing hook or a sampled profile of uvicorn | non-order path: Tier-1/2 |

**The measurement that is missing** is process-level CPU by thread (py-spy or `/proc/<pid>/task/*/stat` deltas) over a few ticks. `py-spy` is not installed on the live VM, and installing it is a Tier-2 change; the `/proc` read alone is read-only and would split CPU from wait for H3. **I have not done it.** The manager's call: authorize a one-time `/proc` thread-CPU sample through a system action, or install py-spy.

## 6. What this does not claim

No CPU percentage of the 2 OCPU is stated for any hook. The 38 % and 15 % trader/web-api shares in the topology doc come from the journal's completed-run CPU accounting, not from here. No fix is proposed for deploy; H1 and H2 are order-path code and need their own tier and lane.
