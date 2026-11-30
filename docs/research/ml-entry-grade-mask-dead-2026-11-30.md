# ENTRY promotion grader: the table mismatch behind PR #30245 (2026-11-30)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

Row `ML-ENTRY-GRADE-TABLE-MASK-DEAD`. Operator 2026-11-30 ~12:25Z via Manager 30c, verbatim: **"Hold; explain mismatch first (Recommended)"**.

**Question.** Held PR #30245 (promote `ml_decision_entry_v1r20261129`, ml-entry-retrain run 46264746335) graded PASS under RULE-ENTRY-PROMOTE-20261106 but its
`grade_evidence.json` says `refit_reproduces_retrain_candidate=false`. Why, does the shipped file equal the graded one, and is the gap benign?

**Population / method.** Local reproduction at the CI commit `4a058d6190` (`lightgbm` 4.6.0, `scikit-learn` 1.7.2, pandas 3.1.1 here), same Binance Vision data (retrain
train_rows 788,543 and 127,036 masked dead bars, both equal to CI's), window 2026-11-15..2026-11-28 (selection ..11-21, confirmation 11-22..), tau 0.1.

| finding | evidence | read |
|---|---|---|
| shipped = graded | sha256 of `ml/served/ml_decision_entry_v1r20261129/model.json` on #30245 head d20ab97706 = `cf3d5994...` = `graded_model_sha256`; same bytes as `promote/` in the run artifact | MEASURED |
| the CI grade reproduces | unmasked grade here: candidate n=161 mean -0.35533777357610696, served n=200 -0.523382228610734, verdict pass: equal to CI to every digit | MEASURED |
| booster text is not reproducible | two machines, identical data: 306 of 5,860 lines differ (last-digit float noise); two refits on ONE machine, same table, n_jobs=4: long 3 of 5,860, short 11 of 5,860 lines differ | MEASURED; benign for decisions (net R identical) |
| the grader used a DIFFERENT table than the retrain | `ml_entry_retrain.py` builds with `mask_dead=True` (zero-volume bars of delisted perps leave the cross-section, as the live path drops them); `ml_entry_candidate_grade._read_tab` used the unmasked default | code read; MEASURED effect below |
| the verdict depends on it | graded on the masked table: candidate n=156 mean -0.7613 vs served n=231 -0.7033, verdict **FAIL** (record `comms/research/ml_entry_grade/regrade-46264746335-masked/`, ledger read 6, 24 variants on the window) | MEASURED, one window |

**Reading.** The flag false is uninformative: it is true by construction (different tables) and would stay false from LightGBM multithread nondeterminism alone. The shipped
file is the graded one, so the PASS is real *for the unmasked table*. It is not real for the table the live path and the retrain use: there the candidate is worse than
the served model. Both are deeply negative in absolute terms (a relative-only read either way).

**Fix.** `_read_tab` now passes `mask_dead=True` (`MASK_DEAD`), the evidence records `table_mask_dead`, and `tests/test_ml_entry_grade_table.py` fails on the old read.

**Not claimed.** One window, n 156-231 on the confirmation half; masking was the only change tested; the served model was trained unmasked (c692-01) and is scored here on masked
features, as it is live. No alternative candidate was graded. The rule text is unchanged.
