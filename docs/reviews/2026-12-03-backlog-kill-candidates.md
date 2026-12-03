# Backlog kill candidates 2026-12-03 (prepared by lane BACKLOG-DRAIN-W49 for the manager's operator sign-off)

**Result: ZERO rows are eligible at 14, 21 or 30 days under the criteria as given.** Nothing here is killed; on an operator sign-off each row would be dropped with terminal_reason `operator bulk kill 2026-12-03 (value unproven; re-open by setting queued)`.

## Method and population

- Source: work store, kind=build, read 2026-12-03 ~06:30Z. Queued rows: **699** = ranked 411, has a lane 50, **unranked and no lane 238** (the manager's population). Age = `created_at` in the work store (not the date inside a row's id).
- Age of that population: oldest 27 days; older than 14 d: 121 rows; older than 21 d: 26 rows; older than 30 d: 0 rows.
- Exclusions applied (any one protects a row): any PR listed; Tier >= 2; text mentions live/real money, order path, bracket, SL/TP, risk, sizing, margin, exposure, prop, venue, reconcile, orphan, executor, journal, deploy, restart, trader, IB/NT8/phone (a deliberately BROAD match: over-protects); desk / live review; ML decision slots D1-D10, ml_entry, ENTRY, HOLD, exit head, active management; roadmap ref in a milestone with status active (21 of 36 milestones, docs/roadmap/milestones.yaml); shadowed-features owner/gap_row (docs/reference/shadowed-features.yaml). The same two files were read for the lists.
- Caveat: the keyword exclusions are regexes over title + extra + summary, not a human read; a row could be mis-protected or (less likely) mis-listed.

## Counts by bucket

| older than | rows in population | eligible | protected, by reason (a row can carry several) | freed if ONE reason is dropped |
|---|---|---|---|---|
| 14 d | 121 | 0 | {'tier>=2': 28, 'money_or_order_path': 107, 'desk_or_review': 23, 'ml_decision_slot': 70, 'active_milestone': 88, 'has_pr': 17, 'has_blockers': 9, 'shadowed_feature': 1} | {'active_milestone': 1, 'money_or_order_path': 5, 'desk_or_review': 1, 'ml_decision_slot': 1} |
| 21 d | 26 | 0 | {'tier>=2': 7, 'money_or_order_path': 25, 'desk_or_review': 10, 'ml_decision_slot': 15, 'active_milestone': 20, 'has_pr': 3, 'shadowed_feature': 1, 'has_blockers': 2} | {'active_milestone': 1, 'money_or_order_path': 1} |
| 30 d | 0 | 0 | {} | none |

## What this means for the target

The queued backlog is young and almost all of it sits on a protected surface: it was filed in sweeps on 2026-11-05, 11-12 and 11-26..12-02, none is older than 27 days, and 88 of the 121 rows older than 14 d map to an active roadmap milestone. A kill list under these criteria is empty. To drop rows anyway the operator would have to relax one of the exclusions (the per-reason 'freed' column shows how few rows each frees: money/order-path words 5, active-milestone 1, desk 1, ML slot 1 at 14 d) or sign a list built on other criteria (e.g. by milestone, or a named set). I can build any of those with per-row data.

## The 121 unranked, laneless queued rows older than 14 days, with why each is protected

| id | title | age d | roadmap | last update | protected by |
|---|---|---|---|---|---|
| WSD-S6B-DESK-LTR-API | WORK-STORE S6b: desk decisions and live-review rows written through the API (desk_decision | 27 | L-OPS | 2026-12-03 | tier>=2, money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| WEEKLY-PLANNING | Weekly planning session every Wednesday before the usage reset | 27 | L-OPS | 2026-12-02 | has_pr, money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| OPTIONS-IV-HISTORY-GAP | Data gap (filed 2026-11-01): no keyless option-chain or IV-surface history for a priced st | 27 | L-PROGRAMMES | 2026-12-02 | has_pr, money_or_order_path, active_milestone |
| LTR-PACKET-READ-REACH | Live-review packet builder: order reads (bybit/alpaca_open_orders) intermittently 'unreach | 27 | L-DESK | 2026-12-02 | tier>=2, money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| REGIME-PROGRAM | Regime program: know WHEN each strategy is primed to perform (regime ML check-in, wide reg | 27 | unmapped | 2026-12-02 | money_or_order_path, ml_decision_slot, shadowed_feature |
| TP-PREDICT-HEAD | ML head that predicts move extent, to give legs a real predictive take-profit (TP doctrine | 27 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| PERF-CHECKS-SCORECARD | Build the missing /performance-review CHECK instrument: per-leg four-window scorecard (lif | 27 | L-LADDER | 2026-12-02 | active_milestone |
| ML-RUNPOD-RESULT-LANDING | RunPod GPU-fallback runs do not land an E5 result record (research/results/<unit>/<run_id> | 27 | L-OPS,L-DATA | 2026-12-02 | money_or_order_path, active_milestone |
| ML-LEVER-PLAN | ENTRY lever plan: ranked levers, one pre-registered dev-only unit per lever test, one comb | 27 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| ML-DATA-XASSET-1H | Point-in-time 1h bars 2020-2026 for non-crypto asset classes (equity index / rates / commo | 27 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| DESK-MAKER-FILLS | Desk maker fills: can the desk/strategies get MAKER fills on the 6 Bybit desk perps; measu | 27 | L-DESK | 2026-12-02 | has_pr, money_or_order_path, desk_or_review, ml_decision_slot, active_milestone, has_blockers |
| PROP-MISSION-MODEL | Define what the prop-mission policy model should predict (label is degenerate: 0 of 267 mi | 27 | unmapped | 2026-12-02 | tier>=2, money_or_order_path |
| RM-AM-TP-PULLIN-PRODUCER | Live producer for the stall_pull_in TP retarget (src/runtime/tp_revision.py rule + monitor | 27 | L-ATM | 2026-12-02 | tier>=2, money_or_order_path, desk_or_review, active_milestone |
| DESK-EVENT-LISTED-TOKEN-SCOPE | Universe lever: do Binance new-listing announcements move the LISTED token (not the six ma | 27 | L-DESK | 2026-12-02 | money_or_order_path, desk_or_review, active_milestone |
| DESK-EVENT-OI-FORWARD-CHECK | Re-run desk_event_calendar_study.py on data after 2026-09-30 (forward holdout) for C4 OI-s | 27 | L-DESK | 2026-12-02 | money_or_order_path, desk_or_review, active_milestone |
| AMEND-PARITY-OANDA | OANDA: wire modify_open_order SL/TP amend before oanda_practice leaves dry_run | 27 | L-ATM | 2026-12-02 | tier>=2, money_or_order_path, active_milestone |
| WSD-S7-RETIRE-ARCHIVE | WORK-STORE S7: retire mirror workflows and data commit-to-main callers; archive checklist/ | 27 | L-OPS | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone, has_blockers |
| IR-INTRADAY-SEASONALITY-HARNESS | Build: clock-entry harness (enter at a UTC time, exit at a UTC time or bracket) with the f | 27 | M22 | 2026-12-02 | money_or_order_path, ml_decision_slot |
| ML-PROMO-PARITY | [MODEL] B6/B8: shadow parity + serve check for P1 and the ETH head (1-2 clean scored predi | 27 | M25 | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| ML-NETR-RANKER | ML plan (gated): contrastive net-R ranker -- reopen only after cost-label trust is re-meas | 27 | M25 | 2026-12-02 | money_or_order_path, active_milestone |
| ML-SLOT-REPORT | Slot report: lifecycle_slot (D1-D10) on ml-plan-items.yaml + model_names.yaml; ml_plan_sta | 27 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| TF-IGNITION-HARNESS | Build: momentum-ignition breakout harness (scripts/backtest_ignition.py: a range-expansion | 27 | L-TIMEFRAMES,M22 | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| AUD-20261104-ITERATION-ORPHANS | Research iteration loop not followed: of 474 units authored 10-28..11-04, 18.8% cite a par | 27 | L-OPS | 2026-12-02 | money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| LTR-ACCOUNT-SCOPED-ACTIONS | Per-account trade actions belong at the RiskManager level: a live-review/desk mandate or a | 23 | L-OPS | 2026-12-02 | tier>=2, money_or_order_path, desk_or_review, active_milestone |
| RESEARCH-EVIDENCE-AFTER-INPUT | research-script-run.yml: evidence_after input so the 14 fresh-window units can dispatch fr | 23 | unmapped | 2026-12-02 | money_or_order_path |
| FABLE-RESETS-PLAN | Planning: how to use the two Fable usage resets (to be used before March 2027) for the hig | 22 | unmapped | 2026-12-02 | money_or_order_path, desk_or_review, ml_decision_slot |
| ML-LIVE-PARITY-ML-LEGS | Live-vs-replay parity covers the ML legs (ml_entry, ml_entry_eq_struct): replay re-scores  | 21 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| DIAG-LIVE-REVIEW-DUE-SLOW | /api/diag/live_review_due takes ~19 s; find and fix the slow read | 21 | unmapped | 2026-12-02 | has_pr, money_or_order_path, desk_or_review, ml_decision_slot, has_blockers |
| PRACTICE-REFRESH-THURSDAY-SLOT | Thursday planning gives the weekly practice-refresh top 3 proposals a fixed slot each week | 21 | unmapped | 2026-12-02 | money_or_order_path |
| METALABEL-EMIT-REMAINING-FAMILIES | Lever: adopt the harness_decision_v1 --emit-features columns (scripts/research/harness_emi | 21 | M23 | 2026-12-02 | money_or_order_path, active_milestone |
| EVIDENCE-CLASS-BACKFILL | Declare evidence_class (holdout + claim) on the research units that PASSed in the last 30  | 21 | L-ML-MECE | 2026-12-02 | money_or_order_path, active_milestone |
| CJ-7-WEEKLY-20261111 | CJ-7 weekly forward grade 2026-11-11: BLOCKED on journal read (DIAG_READ_TOKEN rotated 18: | 21 | M25 | 2026-12-02 | money_or_order_path, active_milestone, has_blockers |
| PARTIAL-CLOSE-PNL-NOT-JOURNALED | A partial close (live-review reduce, monitor partial) shrinks position_size and books NO r | 20 | L-OPS | 2026-12-03 | has_pr, tier>=2, money_or_order_path, desk_or_review, active_milestone, has_blockers |
| ML-ENTRY-POPULATION-TEST | Population test for ml_entry over the full venue-tradable population (11-04 rule 'An accou | 20 | unmapped | 2026-12-02 | has_pr, money_or_order_path, ml_decision_slot, has_blockers |
| DEMO-EXIT-FIRST-FILL-ATTRIBUTION | Demo pending-pnl sweep prices a row from the FIRST qty-matching close fill (open-ended win | 20 | L-OPS | 2026-12-02 | has_pr, tier>=2, money_or_order_path, ml_decision_slot, active_milestone, has_blockers |
| MLP-F-COVARIATE-TSFM | [ML dev plan line MLP-F-COVARIATE-TSFM] covariate-native forecasters (Chronos-2 / TiRex-2) | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D5-MASTIFF | [ML dev plan line MLP-D5-MASTIFF] how >= 2 packages on one (account, symbol) are split and | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| LIVE-PARITY-CANDLE-MISMATCH-AVAX-1109 | Root-cause the live-parity candle_mismatch on avax_pullback_2h / trend_donchian_avax_4h (2 | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-F-TABULAR-FM | [ML dev plan line MLP-F-TABULAR-FM] small-n tabular bake-off (TabICL / TabPFN / CatBoost v | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-F-SEQUENCE-GRU | [ML dev plan line MLP-F-SEQUENCE-GRU] GRU over windows of engineered features -- stage stu | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| VENUE-PNL-GAPS-BYBIT-PORTFOLIO-UNMATCHED | Standing diagnosis: bybit_portfolio venue-vs-computed P&L unmatched items (operator w11: i | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| VENUE-PNL-GAPS-BYBIT-PORTFOLIO-GAP | Standing diagnosis: bybit_portfolio venue-vs-computed P&L gap items (operator w11: if we h | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| VENUE-PNL-GAPS-BYBIT-1-UNMATCHED | Standing diagnosis: bybit_1 venue-vs-computed P&L unmatched items (operator w11: if we hav | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| VENUE-PNL-GAPS-BYBIT-1-GAP | Standing diagnosis: bybit_1 venue-vs-computed P&L gap items (operator w11: if we have a ga | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| PKG-META-EXEC-DELTA-PER-ACCOUNT | order_packages.meta.execution_delta is one key overwritten by every account in the multi_a | 20 | L-OPS | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot, active_milestone |
| LTR-CALENDAR-CLASSES | Declare economic-calendar event classes for the open-book symbols (TLT, GLD, IAUM, GDX, QQ | 20 | L-ATM | 2026-12-02 | has_pr, tier>=2, money_or_order_path, active_milestone, has_blockers |
| E4-OI-SHOCK-ENTRY-TIME | e4_oi_shock_1h publishes no meta.entry_time: telemetry peak_r is permanently 'unanchored'  | 20 | L-ATM | 2026-12-02 | tier>=2, money_or_order_path, active_milestone |
| MLP-F-BANDIT-EXIT | [ML dev plan line MLP-F-BANDIT-EXIT] offline contextual bandit over exit-ladder arms (doub | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D4-SETUP-METALABEL | [ML dev plan line MLP-D4-SETUP-METALABEL] setup-candidates-metalabel-p2pool-v2 (KEEP for i | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D4-METALABEL-TEST-RESULTS | [ML dev plan line MLP-D4-METALABEL-TEST-RESULTS] within-family take/skip head on the signa | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D4-CONVICTION-META | [ML dev plan line MLP-D4-CONVICTION-META] conviction-meta-v1 (KEEP for its open unit) -- s | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D3-FOXHOUND-4 | [ML dev plan line MLP-D3-FOXHOUND-4] ml-entry-eq-struct-ens5-v1 (Foxhound-4) -- stage prod | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D3-FOXHOUND-3 | [ML dev plan line MLP-D3-FOXHOUND-3] ml-entry-eq-v1 (Foxhound-3) -- stage testing_book; co | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D3-FOXHOUND-2 | [ML dev plan line MLP-D3-FOXHOUND-2] ml-decision-entry-v2 (Foxhound-2) -- stage failed; co | 20 | L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| MLP-D3-FOXHOUND-1 | [ML dev plan line MLP-D3-FOXHOUND-1] ml-decision-entry-v1 / v1r20261106 (Foxhound-1; one l | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D3-ENTRY-ETF-ON-CRYPTO | [ML dev plan line MLP-D3-ENTRY-ETF-ON-CRYPTO] ml_entry (Foxhound-1) on 13 alpaca_paper ETF | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| ML-ENTRY-COST-4H-ARM | Harness: price ml_entry 4h-bar decisions with the 2e3b-01 per-symbol cost stack (unblocks  | 20 | L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| TRADEIFY-PARTIAL-CLOSE-PROBE | tradeify_1 partial close: measure the Close Position modal's lots-to-close field (dry), th | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| PROP-VM-PARTIAL-JOURNAL-QTY | prop VM partial close: the journal fill row keeps the pre-partial qty | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| VENUE-PNL-GAPS-REAL-MONEY | Real-money venue-vs-computed P&L gaps: each gap or venue_unmatched row is its own diagnosi | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| TRADER-DEPLOY-RESTART-BOUNDARY-AWARE | Deploy restarts of ict-trader-live leave the trader blind ~75 s each (MEASURED by TRADER-R | 20 | L-OPS | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot, active_milestone |
| PIPELINE-REDATE-FROZEN-STORE | pipeline.py --redate fails on the frozen work store (STALE SNAPSHOT: redate() reads export | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| PROP-CANDIDATE-REVIEW | Periodic prop-candidate review: rank existing legs for a prop route on survival under firm | 20 | L-PROP | 2026-12-02 | money_or_order_path, active_milestone |
| WORK-GAP-ALERTS | Insight-link gaps and topic-map gaps as NUMBERS routed to the manager's alert path (alert  | 20 | L-ALERT-INTEGRATION | 2026-12-02 | has_pr, money_or_order_path, active_milestone |
| UNBLOCK-WATCH | UNBLOCK-WATCH: every blocked/waiting item carries reason + owner + machine-checkable clear | 20 | L-OPS | 2026-12-02 | has_pr, money_or_order_path, ml_decision_slot, active_milestone, has_blockers |
| DESK-TRIGGER-SCAN-TIMEOUT | desk trigger receipt could_not_build: desk_scan_packet.py subprocess TimeoutExpired at 09: | 20 | L-ATM | 2026-12-02 | has_pr, money_or_order_path, desk_or_review, active_milestone |
| BALANCE-TIP-SCRUB-2 | Finish the balance scrub #25305 left: the writer scripts/research/alpaca_live_book.py (5 h | 20 | L-OPS | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| CI-SPARSE-BOOTSTRAP-FLAKE | test_vm_sparse_bootstrap idempotent second apply refused with valid patterns in CI | 20 | unmapped | 2026-12-02 | has_pr, tier>=2, money_or_order_path |
| LTR-GH-WAKE-CRON-THROTTLED | live-review-wake.yml cron is */5 but GitHub ran it 72 times in total (~4/day); run 72 queu | 20 | L-ATM | 2026-12-02 | money_or_order_path, desk_or_review, active_milestone |
| ALPACA-PAPER-1M-SIZING-BASIS | alpaca_paper sizes off a ~$1.0M paper balance (10x alpaca_options_paper), so its dollar P& | 20 | L-LADDER | 2026-12-02 | money_or_order_path, active_milestone |
| RD-REGISTRY-UI | R&D tab in the SPA rendering GET /api/bot/research/registry (ideas by track x stage, lates | 20 | L-PROGRAMMES | 2026-12-02 | money_or_order_path, active_milestone |
| DOCUMENT-INDEX-CENSUS-STALE | docs/DOCUMENT-INDEX.md census table says live 45 while the rows count 69; and scripts/ops/ | 20 | unmapped | 2026-12-02 | money_or_order_path |
| CF-NEXT-LEVERS | Counterfactuals follow-ups (lane closed 14:52Z after #25301 merged): (1) CF-B1 backtest-co | 20 | unmapped | 2026-12-02 | money_or_order_path, ml_decision_slot |
| API-TIER-COUNT-DRIFT | docs/api-tier-policy.md hand-stated route coverage count goes stale on every route PR and  | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| CI-AUTOMERGE-WORKFLOW-SCOPE | Tier-1 self-land route cannot land PRs that touch .github/workflows/* (App token lacks wor | 20 | unmapped | 2026-12-02 | money_or_order_path |
| DIRECT-OPS-MIGRATION | Move every ACTION/CONFIG path off GitHub onto the direct VM channel (operator 2026-11-12 ~ | 20 | unmapped | 2026-12-02 | has_pr, tier>=2, money_or_order_path, ml_decision_slot |
| LIVE-VM-CPU-SATURATION | Live trader VM CPU near saturation: ~8.7% steady idle, trader tick 56-59 s of its 60 s bud | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, desk_or_review |
| GITSYNC-GC-REPACK | ict-git-sync: git auto-gc keeps tripping on .git/gc.log every deploy; do the underlying pr | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path |
| DEPLOY-RESTART-COALESCE | Coalesce several merge deploys into one trader restart (manager proposal) | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path |
| ML-ENTRY-SERVING-HOLE-GUARD | ml_entry LIVE feature builder: positional rolling features have no contiguity check (bar h | 20 | unmapped | 2026-12-02 | has_pr, tier>=2, money_or_order_path, ml_decision_slot |
| RESEARCH-RUN-FOLLOWUP-LINK-GAP | Research runs: 1,807 of 1,959 (92%) carry no follow-up link on record (what_we_did none_re | 20 | M6 | 2026-12-02 | money_or_order_path, active_milestone |
| ML-OVERLAY-DOC-STALE | overlay_shadow.py module docstring + coordinator comment (record_overlay_shadow) claim ann | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path |
| MAIN-RED-OPS-TESTS-1112 | Two tests are red on origin/main (3392ae015): test_pytest_run_filter env-vars.md coverage  | 20 | L-OPS | 2026-12-02 | money_or_order_path, active_milestone |
| MLP-F-CONFORMAL | [ML dev plan line MLP-F-CONFORMAL] conformal abstention on the advisory regime heads vs pl | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D1-UNIVERSE | [ML dev plan line MLP-D1-UNIVERSE] no model, on purpose. Which legs sit on which book is d | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D2-REVIEW-HEADS | [ML dev plan line MLP-D2-REVIEW-HEADS] the 11 REVIEW heads without a matched Mutt + eth-re | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| MLP-D2-ADVISORY-NO-CONSUMER | [ML dev plan line MLP-D2-ADVISORY-NO-CONSUMER] sol-regime-15m-lgbm-fc-pcv-v2 (Collie-5b),  | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D2-COLLIE-5A | [ML dev plan line MLP-D2-COLLIE-5A] btc-regime-15m-lgbm-fc-pcv-v2 (Collie-5a) -- stage sha | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| MLP-D2-VOLCOMP-FEATURE | [ML dev plan line MLP-D2-VOLCOMP-FEATURE] volume composition (size/count surprise) as a fe | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D2-XRP-5M-FROZEN | [ML dev plan line MLP-D2-XRP-5M-FROZEN] m27-derived-xrpusdt-5m-frozen (not a registry row) | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-F-FRONTIER-SCAN | [ML dev plan line MLP-F-FRONTIER-SCAN] the weekly frontier scan (frontier-research skill)  | 20 | L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| RESEARCH-LOSS-M20-UNLANDED | Research loss detector run 43297292915 (2026-11-12 20:23Z, docs/claude/work/RESEARCH-LOSS- | 20 | unmapped | 2026-12-02 | ml_decision_slot |
| MLP-D2-MULTITF-AGREEMENT | [ML dev plan line MLP-D2-MULTITF-AGREEMENT] multi-timeframe regime-head agreement vs the b | 20 | L-REGIME,L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-D10-BASSET | [ML dev plan line MLP-D10-BASSET] does a per-decision grade (Claude blind grade, forecast  | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| MLP-N-NETR-RANKER | [ML dev plan line MLP-N-NETR-RANKER] contrastive net-R ranker across legs (moved from reti | 20 | L-ML-MECE | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| STATUS-MOVE-AUTO-PAPER-CLOSE | Automatic paper-copy close inside the promotion path, including a per-row Bybit close for  | 20 | unmapped | 2026-12-02 | tier>=2, money_or_order_path |
| CF-FIDELITY-ACTION-REPLAY | Lift cf_bulk_live fidelity above the registered rule (abs_gap_r<=0.10 on >=80%): replay ea | 20 | L-AM-STANDARD | 2026-12-02 | money_or_order_path, active_milestone |
| IB-PAPER-MGC-BRACKET-REFERENCE-MISMATCH | ib_paper MGC trade 6673: open SL 4160.33 sits BELOW the short's recorded fill 4180.9 (brac | 19 | unmapped | 2026-12-02 | money_or_order_path |
| TQQQ-LIVE-FRAME-STALE | tqqq_trend_long_1d (REAL MONEY, forming-bar) decides on stale candle frames 89% of evals ( | 19 | unmapped | 2026-12-02 | money_or_order_path, ml_decision_slot |
| EXIT-HEAD-HARNESS-FIDELITY | Backtest harness omits exit_head_action / exit_head_model / exit_head_threshold, so 3 x 1h | 19 | unmapped | 2026-12-02 | money_or_order_path, ml_decision_slot |
| ML-ENTRY-HOLE-REPAIR | ml_entry serving: repair a 1h bar hole by re-fetching before regrid, and alert on an ancho | 19 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| ML-LEDGER-COULD-NOT-LOOK | [MODEL] ml_learning_ledger first-record findings: desk consumed.jsonl empty (H3=0 while H2 | 19 | M25 | 2026-12-02 | money_or_order_path, desk_or_review, active_milestone |
| RESEARCH-COLLECT-DOUBLE-LAND | collect_runner_results landed the same run's result row twice (RQ-20261113-d18c-01 run 435 | 18 | L-OPS | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| ML-EQ-NOPKG-AUDIT | ml_entry_eq_struct (real money): audit a per-close pool decision row so live-replay parity | 18 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| E4-OI-LEVER-DRIVER | e4_oi_shock_1h iteration 3 has no driver: scripts/research/e4_oi_z_arms.py varies only --a | 17 | L-PROGRAMMES | 2026-12-02 | desk_or_review, active_milestone |
| ML-QUEUED-WITH-RESULTS | 8 ML units status=queued with landed results never graded (re-dispatched); per-unit cause  | 17 | L-ML-MECE | 2026-12-02 | ml_decision_slot, active_milestone |
| RISK-OBJECTIVE-P5-PERF-REPORTING | Add book max drawdown (book_max_dd_r) and weekly p5 (weekly_p5_r) columns, each with a rea | 17 | unmapped | 2026-12-02 | money_or_order_path, desk_or_review |
| WEB-SITE-AUTH-DEVICE-SESSION-TEST | tests/test_web_site_auth.py::test_existing_require_session_also_accepts_a_device_session f | 17 | unmapped | 2026-12-02 | desk_or_review |
| PATHS-CORPUS-WIDEN | Emit paths for every rostered leg whose harness supports --emit-paths (trend and pullback  | 17 | L-DATA | 2026-12-02 | has_pr, ml_decision_slot, active_milestone |
| DESK-LABEL-JOIN | Map desk decisions, LTR rows and DESK-LIFECYCLE-S0 judged packets to bench state_ids with  | 17 | L-DESK | 2026-12-02 | has_pr, desk_or_review, ml_decision_slot, active_milestone |
| DISPATCH-RESULT-LOST-NO-REJECTION-ROW | A dispatch can end with no result and no rejection row: pkg-3d3925fdd57c4bfb (sol_pullback | 17 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| WIRE-ACCOUNTCLASS-NO-TRADE-FALLBACK | order_packages accountClass reads real_money for a package with no linked trade: account_c | 17 | unmapped | 2026-12-02 | money_or_order_path, ml_decision_slot |
| SPY-PULLBACK-1H-PREOPEN-LOOP-1116 | spy_pullback_1h opens and closes ~9 min apart in a loop before the open (trades 7583-7585, | 16 | unmapped | 2026-12-02 | tier>=2, money_or_order_path, ml_decision_slot |
| ML-ENTRY-EQ-NEUTRAL-ARM | Parameterize alpaca_live_book.py section_neutral (c21d-06's ATR-neutral / gross-minus-cost | 15 | L-PROGRAMMES | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
| SLICE-SAME-SIGNAL-VISIBILITY | Nothing detects two legs taking the same signal on a slice account (real money): report-on | 15 | L-LADDER | 2026-12-02 | money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| TREND-SOL-VOL-SKIP-FLIP | trend_donchian_sol: add vol_skip_above_pctl 0.9 (bybit_1 demo floor; data-backed Tier 3, m | 15 | L-LADDER | 2026-12-02 | tier>=2, money_or_order_path, active_milestone |
| EDGE-HOLDOUT-READ-MODE | Holdout-read mode for the edge portfolio harnesses (edge_portfolio_discovery.py carry/tsmo | 15 | L-PROGRAMMES | 2026-12-02 | money_or_order_path, active_milestone |
| PITCH-DECK-V2 | Refresh the investor pitch deck to today's main; emit docs/pitch/slides.json (per-number s | 15 | L-OPS | 2026-12-02 | has_pr, active_milestone |
| E4-EXIT-LEVER-DRIVER | desk_event_entry_replay.py: expose the E4 exit levers (sl_atr, tp ATR, horizon_bars) as ar | 15 | L-PROGRAMMES | 2026-12-02 | money_or_order_path, desk_or_review, ml_decision_slot, active_milestone |
| LTR-ACTION-TIGHTEN-BE | ltr_action_trigger_s0.py: add a tighten_be action (stop to BE + x R at a trigger, >= 1 ATR | 15 | L-ATM | 2026-12-02 | money_or_order_path, desk_or_review, active_milestone |
| ML-ENTRY-STRUCT-LEDGER | ml_entry_tp_revision.py evidence-extend-only --structure-sl: emit ledger_ethsol.jsonl for  | 15 | L-PROP | 2026-12-02 | money_or_order_path, ml_decision_slot, active_milestone |
