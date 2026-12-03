# Equity/ETF gap-through-stop cost and backtest fidelity (EQUITY-GAP-THROUGH-STOP-FIDELITY)

Doc status: live · measured 2026-12-03 by lane BACKLOG-DRAIN-W49 · Tier 1 (measurement, no config change)

## Trigger
alpaca_paper SLV short 8943: stop 40.647, filled at the 12-03 open at 41.702 = -4.13R vs planned -1R (ALPACA-PAPER-SLV-STOP-LAG-1203).
SLV traded 41.70-42.03 in the 13:00-13:20Z premarket bars; a regular-hours resting stop could only trigger after the 14:30Z open.

## (1) Realised R of stop exits
Population (MEASURED): `trades` rows read via `/api/diag/journal?table=trades` (9,052 rows, every page), account in alpaca_paper, alpaca_portfolio,
alpaca_live, ib_paper (alpaca_options_paper excluded), status closed, not backtest, exit_reason in (sl, sl_cross), valid geometry
(stop on the loss side of entry; 49 rows were dropped because the journal stop sat on the wrong side of entry, all legacy ib_paper mgc_trend_1h rows,
which had read as -7R median and are a data defect, not a gap). n = 137 valid.
R = signed (exit_price - entry)/|entry - stop_loss|, price R, gross of fees, against the journal's stop_loss (a trailed stop would understate risk; not separable here).
Segments are by the exit's New York clock: open = 09:30-09:40 ET, intraday = 09:40-16:00 ET, outside = otherwise.

| population | n | median R | mean R | worst R | exits worse than stop by >0.25R | by >1R |
|---|---|---|---|---|---|---|
| alpaca_* (ETF/equity) all | 104 | -1.02 | -1.36 | -12.6 | 24 | 9 |
| broker stop leg (`sl`), open | 16 | -1.09 | -1.35 | -4.1 | 5 (31%) | 1 |
| broker stop leg (`sl`), intraday | 47 | -1.01 | -1.08 | -3.2 | 3 (6%) | 1 |
| bot close on cross (`sl_cross`), open | 9 | -1.20 | -1.53 | -4.4 | 4 | 1 |
| bot close on cross (`sl_cross`), intraday | 13 | -1.04 | -1.89 | -12.6 | 3 | 1 |
| bot close on cross (`sl_cross`), outside RTH | 17 | -1.33 | -1.69 | -3.4 | 9 (53%) | 5 |
| ib_paper futures, all | 33 | -1.08 | -1.11 | -1.9 | 4 | 0 |

Read: broker stop legs filled at the open miss the stop by more than 0.25R in 31% of cases against 6% intraday (n=16 and n=47; small, but the direction and the SLV case agree).
Bot-side `sl_cross` closes outside regular hours are the worst segment (53% over 0.25R, 5 of 17 over 1R). Futures (near-24h) show no such gap tail (0 of 33 over 1R).
alpaca_live has only n=4 such exits, so the real-money exposure is inferred from the same legs, not measured on it.
Per leg (stop exits, n>=7): gld_pullback_1h mean -2.55R (worst -12.6, n=8), tlt_pullback_1h -1.60 (n=9), uso_trend_1h -1.70 (n=12), spy_pullback_1h -1.16 (n=7), qqq_pullback_1h -1.13 (n=14).

## (2) Stage-0 harness fidelity
- `scripts/backtest_trend.py` `_stop_or_target` fills a stop on a bar that OPENS beyond it at the open (min(stop, open) long, max short; HARNESS-TRAIL-GAPFILL, the cf_core rule). Faithful.
- `scripts/backtest_pullback.py` `_stop_or_target` (lines ~895-905) returns `trail` (the stop price) whenever the bar's range touches it, with no open comparison. A stop gapped through at the open is filled AT THE STOP, i.e. -1R, where the live book takes the open. This is the harness behind gld/tlt/spy/qqq/slv/ief/gdx/iaum/mhg/mgc pullback legs, the same legs that carry the worst live stop exits above.
- Direction of bias: optimistic (gapped losses booked at -1R). Size: NOT measured here; it needs the pullback harness re-run with the open-fill rule on the same data and cost stack, compared on net R.

## (3) Proposal (Tier 3 shape, not decided here)
No config change proposed from n=16/n=47. One measurement to run first: re-run the pullback legs' registered Stage-0 evidence with gap fills at the open (rule registered before the run: a leg whose net-of-cost edge falls below its original bar after the change is flagged for the manager, not auto-demoted). Filed as a checklist row.
Separate design question (equity legs held through the close/open gap, flatten-before-close vs size for gap) stays with the manager.
