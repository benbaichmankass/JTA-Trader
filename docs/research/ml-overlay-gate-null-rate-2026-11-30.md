# ML overlay gate: false-pass rate on a null corpus (ML-LINE-S3-GATE station metric)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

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
- **Decision (manager 2026-11-30, both Tier 1, neither new policy):**
  (a) A gate PASS is a CANDIDATE; promotion needs the disjoint read (OPERATING-PLAN section 2, "A number measured only over the
  grading window never promotes"). Check of committed rows (population: research/results rows naming RULE-ML-OVERLAY-NONINFERIOR-V1/V2,
  2 found): 5785-01 INDETERMINATE (V1); 5785-02 TD family PASS was the holdout-window run (the harness labels the holdout verdict "-V2"),
  so the only PASS on file already rests on a disjoint read.
  (b) Check (c) variant `RULE-ML-OVERLAY-NONINFERIOR-V1-SIDAK` (random-arm percentile 1 - 0.10/len(GRID)), DEFAULT ON for every unit authored from now on
  (manager follow-up, an opt-in would be forgotten); `--legacy-v1` restores V1 for the units registered before today that are still ungraded
  (5785-02, b18a-02), and their verdict's rule id stays V1. Not named V2 because the harness already
  uses "-V2" for the holdout verdict. Re-measured null false-pass rate: see the SIDAK line below.
- **SIDAK re-measure (same 100 corpora seeds, now the default):** 5 of 100 PASS, false-pass rate 0.05, ub95 0.102 (V1: 0.14, ub95 0.21). The point
  estimate now equals alpha; the script's own bar (rate <= alpha and ub95 <= 2*alpha) reads "fail" by 0.002 on the bound, reported as is, not re-cut.
  Net: SIDAK removes ~2/3 of V1's null false passes; it does not prove the rate is below alpha at k=100.
