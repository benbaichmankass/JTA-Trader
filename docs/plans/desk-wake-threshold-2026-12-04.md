# Desk wake threshold (replaces the crypto daily cap) — 2026-12-04

> **Doc status:** `proposal` · lane `DESK-WAKE-THRESHOLD` · dispatched by Manager Session 2026-12-04b on the operator's words of 2026-12-04 ~08:10Z

**Gates this adds or changes:** a **data-driven wake threshold REPLACES the crypto `max_per_day` cap** (the cap was removed ~08:07Z by the operator's choice). Under Option A a crypto trigger firing whose own packet shows no net-positive evidence stops waking the desk. It is still detected, still lands its packet, and still gets an automatic `no_trade` row as a label. It adds **no** execution gate and touches no order path, and `max_per_hour` / `cooldown_min` stay. The 4-hourly scan wake and the desk AREAS are not changed. Nothing here is merged or enabled: the code is a held draft PR and the values go through the VM overlay only after the operator picks an option.

> **Operator (verbatim, 2026-12-04 ~08:10Z):** *"there shouldn't be a cap as much as there should be a threshold so that we know that we're using the desk correctly, but that it is always available to us when we actually need it for a trade and that we're not wasting it ... instead of having like just a arbitrary cap, we need to have like a data-driven threshold for when it's worth using that tool."*

## 1. What the data says

**Populations.**
- **Labels:** `runtime_logs/desk/trigger_labels.jsonl` on the VM, via `/api/diag/log_file` in hourly windows. 8,774 of the 17,097 lines, 2026-11-20 01:10Z → 2026-12-04 08:01Z. `read_state: complete`, no window truncated. Lines before 11-20 were not pulled.
- **Decisions and outcomes:** `comms/desk/decisions.jsonl` and `outcomes.jsonl`, 305 desk decisions, 2026-10-26 → 12-04 06:14Z.
- **Packets:** the 305 packets in `comms/desk/packets/`.
- **Today after the cap removal:** NOT MEASURED. The newest label is 08:01Z, before the removal. The 08:10Z receipt still shows `usd_ceiling_per_day 3.44` and 8 wakes today. I could not observe a post-removal rate; the figures below are a replay of the real firing stream with no cap.

**The funnel (firing → wake → decision → proposal → released → filled → net R).**

| stage | scans (`bar_close`, the 4-hourly + hourly packets) | event-trigger wakes (all families) |
|---|---|---|
| wakes with a decision row | 194 | **111** (liquidity_sweep 41, atr_burst 32, level_break 23, momentum_burst 10, near_signal 3, brief_condition 2) |
| `propose_entry` | **32** (16.5%) | **0** |
| released (`route: submitted`) | 20 | 0 |
| outcome replayed, net of full cost stack | 26 rows, ΣR **+12.28**, mean **+0.47 R** (in-sample) | none to measure |

- Every desk proposal in the record is a scan proposal; the last one is 2026-11-19. The scan is what earns the desk its keep, and this doc leaves it alone.
- Of the 111 event wakes, 90 are crypto (all five families; 72 before 11-18, 18 since 12-02) and 21 are desk-area wakes. All 111 ended `no_trade`.
- **Label stream.** Of the 8,774 retrieved lines, 8,007 are `label_only`, 362 `day_cap`, 111 `hour_cap`, 93 `not_strongest`, 79 `cooldown`, 41 `posted`, 42 `interrupted`, 34 `market_closed`, 4 `could_not_build`, 1 `auto_skipped`.
- **Daily rate.** The first wake-eligible crypto firing in the stream was 12-02 21:06Z. A replay of the distinct crypto firings since then, under `cooldown_min 30` and `max_per_hour 2` with no daily cap, gives about **4 wakes on 12-02 (partial day), 39 on 12-03 and 12 on 12-04 up to 08Z**. At the measured $0.30–0.47 a wake (state line: $0.43), 39 wakes is about $17 a day. 12-03's actual crypto wakes were 8, capped, with 288 firings cut by `day_cap` that day.
- **Context.** The 90 crypto event wakes were spread over BTC 31, AVAX 21, ADA 11, SOL 11, ETH 8, XRP 8; 60 of 90 sat on a symbol where a system leg was already open. With 0 positives no context can be shown to separate wakes that pay from wakes that don't. **Reading the field, not the prose:** in 90 of 90 crypto trigger packets the best net row for the trigger symbol at the trigger timeframe is negative (max −0.108 R, median −0.513 R). That is the whole reason the desk says no.

**Why the existing auto-skip never fires.** `desk_auto_skip` (12-03) skips only when *every* history row in the packet is negative. A trigger packet always carries positive 4h/1d drift rows for other symbols and horizons (the desk's own rationales say so: *"best short row 4h h30 +0.48R is unconditional drift, not a trigger edge"*). It is also blocked by a standing `system_book.near_signals` gap on 94 of the 111 packets. Replayed on the 111 packets, it would skip 1. `auto_skips_today` reads 0.

## 2. The wake score and the threshold

**Score (per firing, computed on the packet the VM already builds, before the marker is posted):**

`S = max over history rows on the trigger symbol(s) at the packet's own timeframe, n ≥ the packet's n floor, of mean net R after the full cost stack`

Rows on other symbols or other timeframes belong to the 4-hourly scan, not to this wake. The packet's `net_of_full_cost_stack` flag is already required.

**Threshold, declared before any held-out day is looked at:** **θ = 0.0 R.** A firing wakes only if `S ≥ 0`. A packet with any could-not-look part of its own rows still wakes ("when in doubt, wake"). A deterministic **1-in-20 canary** of below-threshold crypto firings wakes anyway, so the miss rate stays measured rather than assumed. `near_signal` firings and the desk AREAS use the existing rule unchanged.

**Why θ = 0 and not a fitted number.** The wake is worth its cost when P(releasable proposal) × expected net value > $0.43. A wake whose own trigger-timeframe evidence is net-negative has no row on which the desk can justify an entry, and θ = 0 is the sign test the packet already prices. It is not tuned on the 111 packets. **Break-even P(proposal) per wake = $0.43 / ($ per R × 0.47 R):** 9.1% at $10 per R, 3.6% at $25 per R, 1.8% at $50 per R. The measured yield of event wakes is 0 of 111, so the 95% upper bound is **2.7%** (rule of three). It clears break-even only if a proposal is worth more than ≈ $34 per R. **The $ per R of a `claude_desk` entry is not measured here** (demo mechanics run; UNVERIFIED), so the manager should check it before treating the break-even as settled.

**What it would have done over the 111 recorded event wakes (a replay on the same window that chose the rule, so not a promotion basis):**

Replayed through the code path in the held PR (`desk_auto_skip.assess_trigger`, θ = 0.0), all 111 packets:

| | crypto event wakes (90: 72 pre-12-02, 18 since) | area wakes (21; not changed by this doc) |
|---|---|---|
| best own-symbol, own-timeframe net row ≥ 0 (would wake) | **0** | 6 |
| would skip (auto `no_trade` row, no wake) | **90** (no packet defect in any) | 15 |
| actual proposals / releases / fills among them | **0 / 0 / 0** | 0 / 0 / 0 |
| **missed proposals** | **0** | 0 |

All 32 real proposals are scans, so the scan packets cannot be missed by a rule that only touches trigger wakes. **Caveat:** zero positives means this replay cannot show that `S` *separates* proposals from non-proposals, only that nothing was lost. The separation test is the canary, below.

**Held-out evaluation, pre-registered here:** from the day the threshold is enabled, every below-threshold firing is logged with its score (`auto_skipped`) and the 1-in-20 canary wakes. After **14 days**: (a) **keep** θ = 0 if released proposals among skipped-or-canary wakes = 0 and ≥ 40 canary wakes exist (0 of 40 gives an upper 95% bound of 7%); (b) **lower θ** to the lowest `S` of any canary wake that produced a released, net-positive proposal; (c) if the canary yields a proposal at a rate above break-even, the family is a candidate for full waking. No other number changes the threshold.

## 3. Options (recommended first)

| | Option | What happens to a crypto trigger firing | Cost per day (crypto) | Missed proposals (replay, 111 event wakes) |
|---|---|---|---|---|
| **A (recommended)** | **Scored threshold, θ = 0.0 R, 1-in-20 canary** | wakes if its own symbol/timeframe evidence is net-positive (or canary or defect); otherwise lands with an auto `no_trade` row | **≈ $0.4–1.4** (0 of 90 passed, 95% upper bound 3.3% of 12–39 wakes, plus the canary at 5%; worst day ≈ 3 wakes) | **0** |
| B | **Family label-only plus the canary** (`wake: false` for the four families, the canary samples 1-in-10) | nothing wakes except `near_signal` and the canary | **≈ $0.5–1.7** | **0** |
| C | Restore a count cap (8/day as in the 12-03 VM overlay) | the first 8 wake, the rest are cut | **$3.44** flat | **0** (nothing to miss) |
| (reference) | No cap and no threshold (today's state) | up to 2/hour per the cooldown | **≈ $5 on a quiet day, ≈ $17 on 12-03's volume** | 0 |

- **A vs B.** A keeps the desk reachable for a crypto trigger that *does* have evidence (the thing the operator asked for: "available when we actually need it"). B is simpler but would silence those too. A is also the only option that scores each firing on its own evidence rather than its family.
- **Area wakes** (commodities_energy, us_etf, macro_followthrough) are outside this proposal: 21 wakes, 0 proposals, about $4.7 on 12-03 against the operator's 25-a-day measuring stick. If the operator wants the same threshold there, it is a second decision, and it needs a fix for the `history.1d.<symbol>` gaps that put 18 of the 21 area packets under a defect.

## 4. What is built (held, not for merge yet)

- A held **draft PR** (Tier 2) adds `desk_auto_skip.trigger_scope`, `assess_trigger` (θ passed in) and `canary`, plus a `wake_score:` block read by `desk_event_trigger.run_once`. **It is OFF by default** (`enabled` absent = no behaviour change on merge), so merging it does not itself change anything on the VM. 4 new tests; the 50 tests in the two touched test files pass. `scripts/ci/prepush.py` was run before the push.
- The scoped rule drops the standing `system_book.near_signals` gap *for non-`near_signal` triggers only* and keeps every other defect a wake (none of the 90 crypto packets had another). `near_signal` firings are excluded from the scored path altogether. The operator should know this is the one judgement call: a near-signal gap can no longer force a wake on a packet whose own evidence is negative.
- **VM overlay values (applied only after the operator picks):** `wake_score: {enabled: true, theta_net_r: 0.0, canary_every: 20}`.
- Firings below threshold keep every label. The 6-hourly scan, the area passes and the data path are untouched.

## 5. Not established

- Post-removal rate today: not observed (see §1).
- `$ per R` of a desk entry: not measured, so the break-even is a table, not a number.
- Merged ≠ deployed ≠ observed: nothing here is merged, deployed or observed on the VM.
- 8,323 label lines before 2026-11-20 were not read.
