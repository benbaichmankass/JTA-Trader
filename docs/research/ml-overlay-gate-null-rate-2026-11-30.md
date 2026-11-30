# ML overlay gate: false-pass rate on a null corpus (ML-LINE-S3-GATE station metric)

Measured 2026-11-30 by `scripts/research/ml_overlay_null_rate.py --k 100` (local run, ~6 min, commit of this file).

- **Population:** 100 independent synthetic corpora, 1 leg each, ~660 trades, outcomes drawn independent of every feature
  (win prob 0.378, +2R/-1R, fee 0.05R), gate = `ml_overlay_noninferior.run_family` with its default grid and 2000 same-rate random draws.
- **Result:** the gate returned PASS on 14 of 100 null corpora: false-pass rate 0.14, one-sided 95% upper bound 0.21, against the
  rule's stated alpha 0.05 (the station metric asks <= alpha).
- **Why (read from the code, not tested separately):** check (c) is "delta above the 90th percentile of the random-reduce
  distribution", which alone admits ~10% of null draws; (a), (b), (d), (e) then thin that, and the grid is searched.
- **What this does NOT say:** nothing here changes any graded unit; every committed overlay verdict was issued under the rule as registered.
  It says a PASS under RULE-ML-OVERLAY-NONINFERIOR-V1 carries a ~14% null false-pass rate, so a lone PASS is weaker than alpha 0.05
  implies; PASS rows already rest on holdout / multi-family replication, which this does not touch.
- **Open decision (Tier-3 / rule change, not made here):** tighten (c) to the 95th percentile or Sidak over the grid, versus keep and
  require holdout confirmation for every PASS. Route: manager.
