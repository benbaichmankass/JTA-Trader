# RQ-20261203-b493-02 — ada_pullback_2h Stage-0 after the pullback harness gap-fill fix

**Result: RULE-D1 PASS, no gap effect.** net_r_oos **+27.0819** (n 67, 4 of 4 folds positive: +11.27 / +8.38 / +0.39 / +7.05) vs committed **+27.0889** (n 67). Fee-only 29.2129. Record `evidence/ada_pullback_2h.json` (faithful, measured); workflow run 47159451345.

- **Rule (registered before the run):** RULE-ADA2H-GAPFILL-20261203 = RULE-D1, net_r_oos > 0 net of the full cost stack (fee 11 + slippage 3 bps round trip + funding 1 bp per window); same window as the committed record (2025-11-06 .. 2026-11-05 22:00, 365 d, 4 folds).
- **Why no gap effect:** ADAUSDT trades 24/7 on 2h bars, so bars rarely open through a stop; the open-fill rule moved net_r_oos by -0.007R.
- **Workflow status note:** the workflow marks the run failed ("record read_state producer_failed") only because the wrapper `scripts/research/pullback_gapfill_rerun.py` writes `result.json` rather than the verdict.json the unit's lands step reads; the numbers are in `evidence/ada_pullback_2h.json` and `result.json` (before/after side by side).
- Changes no config, roster or order.
