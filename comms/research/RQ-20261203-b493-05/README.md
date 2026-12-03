# RQ-20261203-b493-05: gap fill on/off for xrp_pullback_2h (HARNESS-PULLBACK-GAPFILL)

Graded by hand against **RULE-XRP2H-GAPFILL-AB-20261203** (registered 2026-12-03 before the run). Source run: research-script-run 47184195856 (artifact `research-script-run-RQ-20261203-b493-05-47184195856`; `result.json` here is its output unchanged). The run was recorded `producer_failed` only because the script wrote no `verdict.json` (fixed in PR #31329); the measurement itself completed (`read_state: read`, build_rc 0 on both arms).

Population: `xrp_pullback_2h` (paper leg bybit_1), `build_strategy_evidence` over the committed record's window and folds, run twice on the same data, harness cost stack as in the committed record.

| arm | net_r_oos | n_trades_oos | folds_positive | fidelity | RULE-D1 (net_r_oos > 0) |
|---|---|---|---|---|---|
| committed record | +6.5558 | 53 | 2 | faithful | pass |
| old at-the-level fill (`JTA_PULLBACK_GAP_FILL=0`) | +7.0774 | 52 | 2 | faithful | pass |
| fill at the bar open (default, PR 31261) | +7.0774 | 52 | 2 | faithful | pass |

**Verdict: no_action_warranted.** Both arms are measured/faithful with n 52 >= 10. Delta (on - off) = **0.0000**; RULE-D1 passes on both arms, so there is no pass -> fail flip to flag.

What it says: the gap-fill change does not move this crypto leg at all (identical trade count and net R), consistent with a 24/7 market having no gap-through-stop events; the equity/ETF pullback legs it did move are in RQ-20261203-b493-01..04.

What it does not say / open point: both rerun arms differ from the committed record (+7.0774, n 52 vs +6.5558, n 53; one trade fewer, +0.52 R). The cause was not established here (candidate: the data pull at run time differs from the pull the committed record was built on; not checked). It does not change the D1 verdict (all three pass), but the committed record is not exactly reproducible today. The rule is a sign test on the pooled net, not a significance test (power basis on the unit: t 0.72 on the matching L35 arm), so this carries no claim that the edge is distinguishable from zero.

Changes no config, roster or order; writes no `comms/strategy_evidence` record.
