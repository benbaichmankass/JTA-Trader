# NinjaTrader live account 1753042: the go-live list and the funding it needs (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

> Lane `NT8-VM-BRIDGE-AND-GOLIVE-LIST`. Answers the operator's 2026-11-29 ~14:50Z questions: *"when I should fund the live account ... and what exactly is going to be going live there."* Tier-1 evidence read. It promotes nothing and changes no roster. **Gates this adds or changes: none.**
> Population: every strategy in `config/strategies.yaml` whose symbol is a CME/COMEX future (MES, MGC, MHG; nothing else is rostered). Read 2026-11-29 from `comms/strategy_evidence/<leg>.json` (all generated 2026-09-24 by `scripts/ops/build_strategy_evidence.py`; config fingerprints re-computed today and still match), `comms/live_bar/latest.json` (generated 2026-11-29T14:36Z) and `scripts/ci/check_tp_doctrine.py` (run today).

## Answer

**No futures leg passes today. Do not fund account 1753042 yet.** Money in it would sit idle, because no leg is allowed to trade there.

The bridge (the trade path) can be ready this week. The thing holding up real money is that no futures leg has the evidence yet.

## The legs

The bar a leg must clear, per OPERATING-PLAN § 2:
- A Stage-0 pass net of the FULL cost stack, on a rule registered before the run, with adequate n.
- The number measured on data DISJOINT from the window that chose the parameters.
- A real predictive TP (TP doctrine).
- Or, instead of Stage 0, the live bar: ≥ 20 trades, ΣR > 0 and an 80% lower bound > 0.

| Leg | Contract | TF | Stage-0 net of full cost (fee 7.5 + slip 5 bps) | n OOS | Disjoint-data / param provenance | Live bar (ib_paper) | TP doctrine (guard today) | **Verdict** |
|---|---|---|---|---|---|---|---|---|
| `mgc_trend_1h` | MGC | 1h | **+25.6R** (rule D1 "pass"), 2/4 folds positive, max DD 16.2R | 118 | `param_selection_provenance: not_established` | n 24, ΣR +1.63, lcb80 −0.12 → **fail** | FAIL (`tp_r: 50` sentinel) | **does not pass** (closest) |
| `mgc_pullback_1d` | MGC | 1d | +3.87R ("pass"), 3/4 folds | **8** (low-n warning: "not a basis for a verdict") | not established; record measured WITHOUT the live `structure_exit` (omitted lever) | n 2 → n_short | FAIL (`tp_revision`; entry TP 6R declared) | **does not pass** |
| `mhg_pullback_1d` | MHG | 1d | +4.10R ("pass"), 2/4 folds, fidelity approximate | 10 | not established; 2 omitted levers + structure_exit | n 6, ΣR −2.63 → n_short | FAIL (`tp_r: 50`, `tp_intent: none`) | **does not pass** |
| `mes_trend_long_1d` | MES | 1d | **−1.00R** (rule D1 **fail**) | 5 | — | n 4, ΣR −1.16 | FAIL | **does not pass** |
| `ict_scalp_mgc_15m` | MGC | 15m | **none**: harness failed (no 15m GC data over 365 d) | — | — | n 22, ΣR −4.11, lcb80 −0.30 → **fail** | FAIL | **does not pass** |

On cost: the evidence cost stack is bps of notional (fee 7.5 + slippage 5 bps round trip). For one MGC at about $40k notional that is about $50 per round trip. The real NinjaTrader cost for a micro is a few dollars of commission plus exchange fees (UNVERIFIED until measured from Sim fills), so the stack is conservative, not missing. Still, a venue-specific entry in `execution_costs` is needed before any number is quoted for this venue (first-pass memo § 5.6).

## What would make a leg pass (closest first)

1. **`mgc_trend_1h`**, three steps:
   - Give it a real predictive TP and re-run Stage 0 with that exit. The TP doctrine blocks it on `tp_r: 50` before any edge question.
   - Re-run on a held-out / out-of-time window the parameters never saw. That settles the "grading window" rule; `not_established` today.
   - The live path is also open: ~20 confirmed trades with ΣR > 0 and lcb80 > 0 on ib_paper / nt8_sim (today: 24 trades, lcb80 −0.12).
2. **`mgc_pullback_1d` / `mhg_pullback_1d`**: re-measure WITH the live `structure_exit` (the record omits it). At 8–10 OOS trades on daily bars, more history is needed (a longer window), not more folds.
3. `mes_trend_long_1d` fails Stage 0. `ict_scalp_mgc_15m` has no Stage-0 record at all (no data) and fails the live bar.

Filed as checklist row `NT8-GOLIVE-EVIDENCE` (research units to author), not a wait; the journal reconcile the bridge still needs is row `NT8-JOURNAL-RECONCILE`.

## Funding, once a leg passes

Futures size in whole contracts and the sizer **refuses** a trade where one contract's stop risk exceeds `risk_pct × equity` (`risk.py`, BL-20260611-001: futures never round up). The minimum equity to take a leg's signals is therefore its stop risk per contract divided by `risk_pct`.

Stop risk per contract, MEASURED from the evidence trade rows (|entry − sl| × multiplier: MGC 10, MHG 2,500, MES 5):

| Leg | median stop $/contract | max | equity for the median signal at 1% / 1.5% risk | for every signal at 1% / 1.5% |
|---|---|---|---|---|
| `mgc_trend_1h` | $485 | $1,932 | $48.5k / $32.3k | $193k / $129k |
| `mhg_pullback_1d` | $550 | $1,095 | $55.0k / $36.7k | $110k / $73k |
| `mes_trend_long_1d` | $1,251 | $1,569 | $125k / $83k | $157k / $105k |
| `mgc_pullback_1d` | $2,039 | $3,783 | $204k / $136k | $378k / $252k |

Margin per contract at NinjaTrader is **UNVERIFIED**. It is read on the laptop from the instrument list (first-pass P2) and goes into this table before a funding number is final. Overnight (exchange initial) margin applies to daily legs, and is normally well below the equity a 1–1.5% risk cap already requires. So for these legs the **risk cap, not margin, sets the minimum**.

With the daily-DD switch armed at 3% of day-start equity (the `nt8_live` proposal), a single max-stop loss on the smallest viable account is 1–1.5%, so the switch trips only after two to three full losses in a day.

**Smallest sensible first funding, IF `mgc_trend_1h` alone passes:** about **$35–50k** (1.5% / 1% risk, median signal). Below that most of its signals are refused. A smaller account is only possible with a Tier-3 change to that account's `risk_pct`, which is the operator's call and not proposed here.

## When to fund

Fund when all four hold:
1. The Sim101 round trip (design doc § 4, R2–R6) has passed.
2. `NT8-JOURNAL-RECONCILE` has landed.
3. One leg above passes its bar on a committed record.
4. The laptop has been told to accept account 1753042, which is today refused locally on purpose.

The manager reports each of these as it lands.
