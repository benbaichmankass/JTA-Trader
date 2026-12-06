# SOAK REPORT — open `check_observation` pipeline items

> **Doc status:** `unknown` · category `unknown` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../../DOCUMENT-INDEX.md) · *generated weekly by `scripts/ops/soak_report.py` — the generation time below is its freshness*

> Generated 2026-12-06T03:46:33+00:00 by `scripts/ops/soak_report.py`; companion to [`SOAK-REPORT.md`](SOAK-REPORT.md). 428 rows, every one **could-not-look** (no evaluator reads `clears_when`).

| id | start | days | clears_when | next review | state |
|---|---|---|---|---|---|
| `BL-20260628-PROP-TICKET-UPSERT-NO-OPID-BACKFILL` | 2026-06-28 | 161 | Either confirmed non-issue (ticket ids are always fresh, no same-id re-emit path exists) and recorded as such, or the upsert COALESCEs order | due now | state routed |
| `MB-20260719-PROMOREADY-OOSEDGE-OOM` | 2026-07-19 | 140 | BOTH must hold, measured not inferred: (1) MEMORY — a single head's compute_oos_edge peaks measurably under MemoryMax (4500 MiB) on the trai | due now | state routed |
| `BL-20260721-XRPTPSL-ENTRYCAPTURE-VERIFY` | 2026-07-21 | 138 | A real end-to-end entry→modify→close cycle on the demo account, under `BYBIT_TPSL_MODE=partial`, confirms: the trade row's `sl_order_id`/`tp | due now | state routed |
| `BL-20260730-BYBIT1-XRP-LEG-OVERACCUM-WORSENING` | 2026-07-30 | 129 | Either (a) the one-off cancel-stale-tpsl-legs system-action is run against bybit_1 XRPUSDT and a follow-up bybit-bracket-audit shows coverag | due now | state routed |
| `BL-20260730-SCALP-LONG-HOLDS-UNEXPLAINED` | 2026-07-30 | 129 | BLOCKED BY DECLARATION, and that is deliberate. Closes only when a trustworthy close-time exit price AND a per-close leg-state record exist, | due now | state routed |
| `BL-20260801-NETTING-PARTIAL-CLOSE-ROWS-NEVER-REDUCED` | 2026-08-01 | 127 | Mechanism confirmed in code with the specific close path named; fix designed + operator-approved; after deploy, journal_qty_divergent stays  | due now | state routed |
| `BL-20260806-DUPLICATE-PNL-NETTED-SIBLING-ROWS` | 2026-08-06 | 122 | (1) No unmarked byte-identical pnl cluster remains across sibling rows — a residual cluster that differs beyond 2dp is a rounding collision  | due now | state routed |
| `BL-20260807-BULK-RECONCILER-CLOSE-NO-EXIT-NO-PNL` | 2026-08-07 | 121 | The close path is identified, and either the exit price is recoverable or the rows are explicitly marked as unmeasured rather than silently  | due now | state routed |
| `BL-20260808-FUNDING-PULLER-SAME-RANGE-CAP-EXPOSURE` | 2026-08-08 | 120 | Bybit's funding-history range behaviour is MEASURED for these accounts and recorded here, and either the walk is ported or the puller is doc | due now | state routed |
| `BL-20260810-BANKING-GATE-CANNOT-PASS` | 2026-08-10 | 118 | Closed when the operator has ruled on (b) — either the prop sleeve gains a survival-weighted arm, or the memo records that a net_R-first gat | due now | state routed |
| `BL-20260812-SIGNAL-AUDIT-JSONL-501MB-NO-ROTATION` | 2026-08-12 | 116 | Two points measured before any fix: signal_audit.jsonl size sampled twice at least 24h apart via status-check or /api/diag/log_file, yieldin | due now | state routed |
| `BL-20260813-COVERAGE-MATRIX-BUNDLED-ROW-SURVIVES-AND-CONTRADICTS` | 2026-08-13 | 115 | CLOSE when no matrix row's `strategy` names more than one leg (the `*_prop` wildcard included -- a wildcard row has no countable denominator | due now | state routed |
| `BL-20260815-TRAINER-VM-THRASHING-4GB-SWAP-DEGRADES-EVERY-JOB` | 2026-08-15 | 113 | Either (a) trainer memory/swap is watched — a threshold that fires when swap-in-use or available-RAM crosses a declared bound, verified by a | due now | state routed |
| `BL-20260816-PROP-STATUS-FRESHNESS-NOT-REGISTERED-WITH-COLLAPSED-STATE-GUARD` | 2026-08-16 | 112 | `scripts/ci/check_collapsed_states.py` CONTRACTS contains prop_status.status_freshness; the guard fails if any of ok/stale/absent/unchecked  | due now | state routed |
| `BL-20260821-ICTSCALP-TP-CROSSED-BOOKED-AS-ESTIMATE` | 2026-08-21 | 107 | pnlCoverage over a trailing 7d window is at or above the 30d figure rather than an order of magnitude below it, and a same-day Bybit close r | due now | state routed |
| `PB-20260822-AVAX-SCALP-SIZED-OFF-MARGIN-NOT-RISK` | 2026-08-22 | 106 | a diag pull confirms the deployed config reads atr_sl_buffer_mult=0.50 for ict_scalp_avax_5m, AND a sample of live AVAX signals post-deploy  | due now | state routed |
| `BL-20260823-EXIT-SWEEP-CANNOT-INFER-A-BREACHED-BRACKET` | 2026-08-23 | 105 | Staged, and each stage independently verifiable. (1) The price axis lands in all three venue coverage reads, sharing broker_bracket_reconcil | due now | state routed |
| `BL-20260823-NO-REARM-IB-BRACKET-ACTION` | 2026-08-23 | 105 | A `rearm-ib-bracket` system-action exists that takes account+symbol (or trade_id), reads the journal's stop_loss and take_profit_1, and call | due now | state routed |
| `BL-20260823-PROP-JOURNAL-PNL-DISAGREES-WITH-VENUE-ON-RECENT-ROWS` | 2026-08-23 | 105 | Every prop fill row carries an explicit, never-collapsed pnl BASIS — at minimum `gross` / `net_of_commission` / `unknown` (we could not dete | due now | state routed |
| `BL-20260823-REGISTRY-STATUS-AXIS-IS-VESTIGIAL` | 2026-08-23 | 105 | Either the status axis is retired (removed, or documented in ml/registry/model_registry.py's module docstring as vestigial with target_deplo | due now | state routed |
| `BL-20260823-SCREENSHOT-FALLBACK-REPORTS-ONLY-THE-SECOND-FAILURE` | 2026-08-23 | 105 | STILL OPEN because the 404 itself is unexplained: a 404 from generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateConten | due now | state routed |
| `BL-20260823-TP-CLAMP-HAS-NO-SL-REFERENCE` | 2026-08-23 | 105 | SUPERSEDED BY THE OPERATOR REFRAME - this row no longer resolves by adding a reward-to-risk floor, and MUST NOT be closed by one. It closes  | due now | state routed |
| `BL-20260823-XRP-DECLARED-TARGET-EXCEEDS-VENUE-CAP` | 2026-08-23 | 105 | Either (a) atr_stop_mult moves WITH the target so that tp_r <= cap_r at typical entry ATR for XRPUSDT 2h, verified by re-reading cap_r from  | due now | state routed |
| `BL-20260824-ALPACA-LIVE-GOLIVE-SEQUENCE` | 2026-08-24 | 104 | All four steps complete and the account has placed at least one real fill that reconciles against exchange truth. Do NOT close this on the d | due now | state routed |
| `BL-20260824-E35-SWEEP-FEED-IS-BINANCE-ONLY-FOR-A-MOSTLY-NON-CRYPTO-MATRIX` | 2026-08-24 | 104 | e35-bracket-sweep dispatches and every scheduled leg either fetches candles successfully or is refused BEFORE a runner is spent on it. Eithe | due now | state routed |
| `BL-20260825-CLOSE-SIDE-LEG-CANCEL-IS-WIRED-AT-1-OF-10-CALL-SITES` | 2026-08-25 | 103 | RESOLVED when a pairs close on bybit_1 is followed by a read showing that trade's tracked leg ids NO LONGER resting — measured on a real clo | due now | state routed |
| `BL-20260825-EXIT-PROVENANCE-IS-STRUCTURED-BY-EXIT-PATH-SIX-PATHS-AT-ZERO` | 2026-08-25 | 103 | 1. PUBLISH COVERAGE PER EXIT PATH, not only per strategy. A path that has NEVER been measured must be distinguishable from one below a floor | due now | state routed |
| `BL-20260825-PLACE-PROTECTIVE-COUNTS-THE-CANCEL-CALL-NOT-ITS-EFFECT` | 2026-08-25 | 103 | 1. _cancel_resting_orders_for_symbol reports its EFFECT, not its calls: after cancelling it re-reads account-wide and returns a per-leg thre | due now | state routed |
| `BL-20260825-PROP-FILLS-RECORD-WHEN-THEY-WERE-REPORTED-NOT-WHEN-THEY-TRADED` | 2026-08-25 | 103 | 1. The report-back ingest populates opened_at/closed_at when the source carries them — the terminal screenshot shows trade-history timestamp | due now | state routed |
| `BL-20260825-TRAINER-DISK-AT-91PCT-AND-ITS-OWN-GC-RECLAIMS-ALMOST-NOTHING` | 2026-08-25 | 103 | 1. THE GC'S DOCSTRING IS CORRECTED so the next session does not repeat this. It describes a 15 GB tree of unpinned probe arms; the measured  | due now | state routed |
| `BL-20260830-BROKER-TRUTH-LEDGER-STALE-59-REAL-MONEY-CLOSES-UNRECONCILED` | 2026-08-30 | 98 | (a) A fresh Bybit UM export covering 2026-07-13 -> present is stitched into `comms/broker_truth_ledger.json` via the reviewed `scripts/ops/r | due now | state routed |
| `BL-20260830-CONCURRENCY-PENDING-CANCEL-IS-A-CLASS-ACROSS-THREE-WORKFLOWS` | 2026-08-30 | 98 | Either (a) the three workflows take a PER-REQUEST concurrency group (e.g. group: system-actions-${{ github.event.issue.number }}) so queued  | due now | state routed |
| `BL-20260830-E35-LANDING-ASSERTION-IS-VACUOUS-ON-A-CUMULATIVE-CORPUS` | 2026-08-30 | 98 | The assertion must be demonstrably able to FAIL: a planted control in which the run's rows are absent from the shared ref must produce `pend | due now | state routed |
| `BL-20260830-OPERATOR-FLATTEN-LEAVES-NO-MARKER-ON-THE-JOURNAL-ROW` | 2026-08-30 | 98 | TWO parts, and the first alone does not close it. (1) RETROACTIVE: trades 4904 and 4934 carry exit_reason='operator_flatten_reconciled' + no | due now | state routed |
| `BL-20260830-PROP-FILL-BRACKETS-LIVE-IN-PROSE-SO-THE-SLTP-CROSSING-ALERT-CANNOT-FIRE` | 2026-08-30 | 98 | (1) The prop report path POPULATES sl/tp on every fill that has a bracket — the reporter sends them and the screenshot parser extracts them  | due now | state routed |
| `BL-20260830-TREND-DONCHIAN-SOL-SIGNALS-144-TIMES-AND-JOURNALS-NOTHING-ON-BYBIT-1` | 2026-08-30 | 98 | The cause is NAMED with evidence from the live system (an audit row, a gate row, or the loaded-strategy set), and either the leg journals on | due now | state routed |
| `BL-20260903-AVAX-VENUE-MAX-CEILING-MEASURED-ON-DEMO-BUT-SYMBOL-SCOPED` | 2026-09-03 | 94 | BOTH observable, in either order: (1) `config/instruments.yaml` AVAXUSDT `max_qty` is no longer reachable as a fallback ceiling for an accou | due now | state routed |
| `OI-20260903-CLOSE-WEDGE-LEDGER-MERGED-AND-HAS-NEVER-BEEN-OBSERVED-PRESENT-ON-THE-FLEET` | 2026-09-03 | 94 | BOTH, and they are different facts — say which you cleared rather than clearing on the easier one. (1) After the trader has restarted under  | due now | state routed |
| `BL-20260908-A-FULL-MODE-NAKED-REARM-OVER-PARTIAL-LEGS-DOUBLES-THE-COVER-AND-THE-OVER-COVER-PAGE-IS-BLIND-TO-IT` | 2026-09-08 | 89 | TWO PARTS, and they are different facts — say which you closed. (1) THE BLIND SPOT: over-cover is detectable when a position carries BOTH a  | due now | state routed |
| `BL-20260908-PROP-FILL-ROW-STATUS-READS-AS-POSITION-STATE-AND-IS-WRONG-18-TO-0` | 2026-09-08 | 89 | A reader asking 'what is open on a prop account' can get the answer WITHOUT re-deriving the grouping — EITHER a read surface that reports op | due now | state routed |
| `BL-20260908-THE-GLD-COMPAT-MATRIX-GRADES-RISK-PCT-NOT-THE-ACCOUNT-SO-ITS-11-UNREAD-UNITS-CANNOT-BE-TERMINALLY-DISPOSITIONED` | 2026-09-08 | 89 | EITHER (a) the compat matrix's standard-kind path is shown to consume account_size_usd — verified by two accounts on the SAME risk_pct and d | due now | state routed |
| `BL-20260908-THE-ORPHAN-ADOPT-REATTACH-WRITES-A-STRATEGY-NAME-IT-CANNOT-SUPPORT-AND-THAT-STRATEGY-THEN-ACTS-ON-THE-ROW` | 2026-09-08 | 89 | The adopt path refuses to write a strategy_name it cannot support. Concretely: a quantity check against the claimed strategy's own recent si | due now | state routed |
| `BL-20260908-THREE-OF-ELEVEN-ACCOUNTS-HAVE-NO-VENUE-POSITION-READ-AND-BREAKOUT-1-CAN-NEVER-HAVE-ONE` | 2026-09-08 | 89 | TWO SEPARATE THINGS, and neither substitutes for the other. (a) THE REPORTING HALF: /api/diag/exchange_positions distinguishes WHY a read di | due now | state routed |
| `BL-20260908-TRADES-CLOSED-AND-STRATEGIES-PUBLISH-DIFFERENT-EXIT-TAXONOMIES` | 2026-09-08 | 89 | EITHER (a) both endpoints consume ONE shared normaliser with a class axis (the remedy BL-20260820-STRATEGIES-EXIT-REASON-ROLLUP-BUCKETS-LEVE | due now | state routed |
| `OI-20260908-ALPACA-QUANTITY-COVERAGE-SHIPPED-AND-A-56-SHARE-NAKED-POSITION-IS-STANDING` | 2026-09-08 | 89 | THREE PARTS, and they are different facts — say WHICH you cleared rather than clearing the row on the easiest. (1) DETECTOR OBSERVED: an alp | due now | state routed |
| `BL-20260909-A-DIAG-ROUTE-PASSED-KWARGS-THROUGH-A-POSITIONAL-ONLY-EXECUTOR-HOP-AND-ONLY-A-LIVE-REQUEST-COULD-CATCH-IT` | 2026-09-09 | 88 | A route-level test exists for EVERY /api/diag/* route whose accessor takes keyword-only parameters, asserting the accessor receives those pa | due now | state routed |
| `BL-20260909-TRADES-STOP-LOSS-CAN-UNDERSTATE-THE-LEVEL-RESTING-AT-THE-VENUE-AND-POSITIONS-READS-IT` | 2026-09-09 | 88 | EITHER (a) the 4 rows are explained by a named code path that moves order_packages.sl or the venue stop without syncing the open leg's trade | due now | state routed |
| `OI-20260909-CLOSED-FLAT-INVARIANT-CAN-FINALLY-SPEAK-AND-HAS-NOT-YET-SPOKEN` | 2026-09-09 | 88 | A PLANTED VIOLATION IS OBSERVED BEING REPORTED, end to end on the fleet -- a row on /api/diag/log_file?name=invariant_violations AND the mat | due now | state routed |
| `OI-20260909-POSITION-READ-STATE-SOAK-DECIDES-WHETHER-THE-COLLAPSED-READ-EVER-FIRES` | 2026-09-09 | 88 | EITHER of two OPPOSITE outcomes, and they are different findings -- say which. (a) THE DROP IS REAL: at least one position_read_state_soak r | due now | state routed |
| `BL-20260910-EXIT-EVAL-60S-BREACHES-DID-NOT-CEASE-1216-LIFETIME-MAX-120S-AND-EVERY-PRIOR-READ-WAS-A-TAIL` | 2026-09-10 | 87 | 1. THE OPERATOR ANSWERS DEC-20260910-EXIT-EVAL-60S-REMEDY on WO-20260910-ROOT-CAUSE-THE-EXIT-EVAL-60S-BREACHES. The cause is established; wh | due now | state routed |
| `BL-20260910-THE-ALPACA-LIVE-REACHABLE-SYMBOL-SET-IS-RECORDED-AS-A-CONSTANT-AND-GDX-HAS-SINCE-FALLEN-OUT-OF-IT` | 2026-09-10 | 87 | pr_merged:25330 (comment-only accounts.yaml pointer; option (a) mechanism scripts/ops/account_reachable_set.py already merged in #25248 / 3b | due now | state routed |
| `OI-20260910-F39-STRANDED-PACKAGE-LEGS-DETECTOR-BUILT-AND-THE-REATTACH-AWAITS-AN-OPERATOR-YES-NO` | 2026-09-10 | 87 | THREE PARTS, and they are different facts -- say WHICH you cleared rather than clearing the row on the easiest. (1) #11630 is MERGED, or exp | due now | state routed |
| `BL-20260911-LOSING-STREAK-SIZE-GATE-IS-A-FLEET-WIDE-ABSOLUTE-SO-IT-UNDER-SERVES-A-SMALL-REAL-MONEY-ACCOUNT` | 2026-09-11 | 86 | pr_merged:25314 AND after deploy runtime_logs/losing_streak_alert_state.json carries min_loss_usd_applied + floor_basis per account (outcome | due now | state routed |
| `BL-20260911-THE-DRIFT-GATE-READS-ONE-UNROTATED-FILE-SO-ITS-30-DAY-REFERENCE-WINDOW-COVERS-28-DAYS-AND-71-PERCENT-OF-THE-FLEET-IS-BLOCKED-ON-AN-UNTRUSTWORTHY-VERDICT` | 2026-09-11 | 86 | iter_records reads the rotated archives so the reference window covered matches the window DECLARED, AND the endpoint publishes the COVERED  | due now | state routed |
| `BL-20260912-AN-EMITTED-PROP-TICKET-WITH-NO-VALID-UNTIL-LATCHES-THE-BOOK-FOREVER` | 2026-09-12 | 85 | The `emitted` branch treats an undateable valid_until as NOT blocking a fresh signal, OR bounds it by created_at + PROP_EXPIRY_PROMPT_MAX_AG | due now | state routed |
| `BL-20260912-BYBIT2-SETTLE-COIN-PAGE-RETURNS-FEWER-POSITIONS-THAN-THE-VENUE-HOLDS-SO-A-REAL-MONEY-HEDGE-BOOK-IS-NEVER-FETCHED-AND-SITS-NAKED` | 2026-09-12 | 85 | THREE PARTS, different facts -- say WHICH you cleared. (1) THE READ IS COMPLETE: a bybit_2 position_read_state_soak row shows rows_seen cove | due now | state routed |
| `BL-20260912-JOURNALTRUST-DROPS-THE-LEDGERS-AS-OF-AND-MAGNITUDE-AT-BOTH-WIRE-SURFACES-SO-A-61-DAY-OLD-RECONCILIATION-READS-AS-A-FRESH-ONE` | 2026-09-12 | 85 | A consumer of /api/bot/trades/closed or /api/bot/performance that is told an account is `known_divergent` is told IN THE SAME RESPONSE when  | due now | state routed |
| `BL-20260912-NOTHING-IN-THE-ORDER-PATH-ENFORCES-THE-PROP-DRAWDOWN-FLOOR-AND-THE-RISK-COUNTERS-CANNOT-SEE-PROP-TRADES` | 2026-09-12 | 85 | [!] READ BL-20260911-PROP-TICKET-RISK-IS-75-DOLLARS-AGAINST-87-DOLLARS-OF-DRAWDOWN-FLOOR-SO-TWO-LOSSES-PERMANENTLY-DISABLE-THE-ACCOUNT FIRST | due now | state routed |
| `BL-20260913-NETTING-ATTRIBUTION-REWRITES-POSITION-SIZE-ON-A-ROW-THAT-STAYS-OPEN-SO-THE-EXIT-REASON-FILTER-EVERY-ANALYSIS-USES-CANNOT-SEE-IT` | 2026-09-13 | 84 | TWO PARTS, and they are different facts -- say which. (1) THE SCOPING RULE IS FIXED WHERE IT IS USED: a session excluding or flagging nettin | due now | state routed |
| `OI-20260917-THE-NETTING-POST-FIX-REMEASURE-IS-RUNNABLE-AND-UNDER-POWERED-AND-ITS-N-ARRIVES-ON-A-DATE` | 2026-09-17 | 80 | THE INSTRUMENT IS RE-RUN ON OR AFTER THE DATED THRESHOLD AND RETURNS A GRADED VERDICT -- `fall_persists` or `fall_vanished` -- with the era  | due now | state routed |
| `OI-20260918-THE-TARGET-GEOMETRY-PACKET-EXISTS-AND-ITS-THREE-DECISIONS-ARE-UNANSWERED` | 2026-09-18 | 79 | ALL THREE decisions in section 4 of the packet are RECORDED -- taken, rejected, or explicitly deferred with a reason -- and a decision to ch | due now | state routed |
| `PI-20260921-E16-BALANCE-FETCHER-PROP-BRANCH-RARELY-REACHED` | 2026-09-21 | 76 | The live trader is observed RUNNING code containing merge 34832828 (#13601) (vm-diag-snapshot relay: checkout HEAD contains 34832828 and ict | due now | state routed |
| `PI-20260922-54WQNHJX-0001` | 2026-09-22 | 75 | at least one pairs_* close on bybit_1 carries exit_price_source='exchange_fill' (MEASURED), AND paper pnlCoverage on /api/bot/stats has rise | due now | state routed |
| `PI-20260922-UTN353OZ-0001` | 2026-09-22 | 75 | a diag pull (/api/bot/config or /api/diag/snapshot) confirms these legs read execution: shadow on the live VM. | due now | state routed |
| `PI-20260924-5V6UVR9J-0002` | 2026-09-24 | 73 | either (a) a queue unit declaring needs_gpu: true is graded would_dispatch or dispatched by scripts/research/dispatch_queue.py, at which poi | due now | state routed |
| `PI-20260924-A87KVAFC-0002` | 2026-09-24 | 73 | The rerun reports roundtrip_state == 'measured' for alpaca_live (>=20 entries AND >=20 package-referenced sl/tp exits with a MEASURED exit_p | due now | state routed |
| `PI-20260924-BOFCWBO7-0002` | 2026-09-24 | 73 | (1) The held E62 Tier-2 PR (broker-pnl grace and window keyed on the close) is merged AND deployed AND OBSERVED: at least one post-deploy Al | due now | state routed |
| `PI-20260924-PN2PXMTE-0001` | 2026-09-24 | 73 | EITHER the operator reopens the declined decision and provisions BYBIT_API_KEY_2_SUB/BYBIT_API_SECRET_2_SUB (the live path can then cover SU | due now | state routed |
| `PI-20260925-HVCIFOQV-0001` | 2026-09-25 | 72 | ALL of: (a) DEPLOYED -- /api/diag/version sha contains the E35 merge; (b) arbitration_fanout_soak rows with fanout_schema 4 exist; (c) ROUTE | due now | state routed |
| `PI-20260925-PLUMBING-0001` | 2026-09-25 | 72 | a replay-pregate-nightly run's report shows n_scored == n_models (22) with no partial run | due now | state routed |
| `PI-20260927-2SKAFUF5-0001` | 2026-09-27 | 70 | A replacement/leg-count research unit is committed under research/queue/ with a decision rule registered before its run and graded on the ca | due now | state routed |
| `PI-20260927-3QJJAY5Y-0001` | 2026-09-27 | 70 | 2026-12-02 | due now | state routed |
| `PI-20260927-3QJJAY5Y-0002` | 2026-09-27 | 70 | an apply dispatch of rearm-alpaca-protective has reported state=rearmed (or cancel_unsettled) with market_open recorded, and /api/diag/alpac | due now | state routed |
| `PI-20260927-CSTGV2YT-0001` | 2026-09-27 | 70 | breakout_2 passes (equity >= $5,450) or dies (at/through the $4,850 static floor or the $150 daily-loss limit) AND the operator has been pin | due now | state routed |
| `PI-20260927-NLMC4E9Z-0001` | 2026-09-27 | 70 | trend_donchian_eth's evidence window grows materially past n=107 AND a re-run's alone evidence-CI p5 is positive across at least 4 of 5 seed | due now | state routed |
| `PI-20260927-R1DJ7SUQ-0004` | 2026-09-27 | 70 | deploy/trainer/ict-offload-drain.{service,timer} and ict-orderflow-capture.service are either embedded in cloud-init or reconciled by an aut | due now | state routed |
| `PI-20260927-R1DJ7SUQ-0005` | 2026-09-27 | 70 | a live status-check system-action dispatch (post-deploy) on ict-bot-arm shows the new failed-unit-gate section, confirming scripts/ops/statu | due now | state routed |
| `PI-20260928-E8Y3BGBS-0001` | 2026-09-28 | 69 | At least one gld_pullback_1h close with reason stale_stop on alpaca_paper whose holding period is 24 RTH 1h bars (+/-1), OR a measured Alpac | due now | state routed |
| `PI-20260928-TURC5MJC-0004` | 2026-09-28 | 69 | the first real r4-demotion-gate producer PR after 4df71fb5 is graded by pr-landing-guard R16 in CI with both A7 notes present, 'run <id> ver | due now | state routed |
| `PI-20260928-TURC5MJC-0006` | 2026-09-28 | 69 | the first operator-decided set-account-mode after 2026-09-28 completes steps (1)-(3); done cites the PR, the account-mode-verify run and the | due now | state routed |
| `PI-20260929-2PNSPDNU-0003` | 2026-09-29 | 68 | either a first_row_control_html read shows a wrapper around the trio (then extend CLOSE_ROW_JS: abbreviation tokens rev/inv/chg/amd, the ver | due now | state routed |
| `PI-20260929-BTG1YDOI-0001` | 2026-09-29 | 68 | PR #14174 and #14173 are merged AND items (a)-(d) in `what` are each read on the live VM after the deploy | due now | state routed |
| `PI-20260929-YGGMZWK7-0001` | 2026-09-29 | 68 | PI-20261009-AMMAZHNZ-0001 has cleared (post-#17216 deploy, vol_trail_shadow.jsonl shows atr_pctl_closed non-null on >= 20 forming-bar rows), | due now | state routed |
| `PI-20260930-39SDYWCO-0008` | 2026-09-30 | 67 | (a) the SCHEDULED/keeper run of exit-cell-mandate.yml (cron 23 8 * * *, expect 08:23Z-~09:10Z on 2026-10-01, allow to ~14:30Z) has completed | due now | state routed |
| `PI-20261001-IDQ1HLJD-0001` | 2026-10-01 | 66 | either the dead safe_place_order MAX_* guards and the per-tick risk_counters inject calls are deleted, or a decision to wire specific guards | due now | state routed |
| `PI-20261004-GCFA5DOR-0010` | 2026-10-04 | 63 | Each sub-item fixed or killed with a reason. | due now | state routed |
| `PI-20261004-J4SFBKU9-0001` | 2026-10-04 | 63 | 2026-12-02 | due now | state routed |
| `PI-20261004-PUQ1APTH-0003` | 2026-10-04 | 63 | 7 consecutive days of ict-telegram-bot journal with 0 MIS-ROUTED lines after a named writer is fixed | due now | state routed |
| `PI-20261004-PUQ1APTH-0006` | 2026-10-04 | 63 | deploy_pull_restart.sh's non-runtime regex includes comms/macro/ with a stated import-time proof, or this row records the decision to keep r | due now | state routed |
| `PI-20261004-PUQ1APTH-0007` | 2026-10-04 | 63 | a unit-refreshing deploy logs neither line | due now | state routed |
| `PI-20261004-ZBHFJG6X-0001` | 2026-10-04 | 63 | The rerun prints 0 no-trade packages reading real_money AND the router emits an explicit read-state for the no-trade case (test present), OR | due now | state routed |
| `PI-20261004-ZBHFJG6X-0002` | 2026-10-04 | 63 | The cause of the two never-executed leg-a packages is named from the trader log (or declared unrecoverable because journald retention expire | due now | state routed |
| `PI-20261004-ZBHFJG6X-0006` | 2026-10-04 | 63 | Either the mechanism that flattened 6289 is named from a journal/exchange read and a fix or a declared-by-design note lands, or the reconcil | due now | state routed |
| `PI-20261005-BRKBLOCK-0001` | 2026-10-05 | 62 | The next tradeify_1 ticket whose limit would be marketable logs awaiting_resting_price with reason presubmit_marketable (or presubmit_quote_ | due now | state routed |
| `PI-20261005-OAKGATE1-0001` | 2026-10-05 | 62 | A committed note shows entry-by-entry agreement or names the harness/live gap; verdict flip/kill follows | due now | state routed |
| `PI-20261005-OAKGATE1-0003` | 2026-10-05 | 62 | soak_report applies regime gating (or DEAD verdicts carry a regime_off flag) and eth_pullback_prop_2h silence is root-caused with a diag pul | due now | state routed |
| `PI-20261007-9ARZOHV6-0001` | 2026-10-07 | 60 | 2026-12-02 | due now | state routed |
| `PI-20261007-AKGGTXPM-0001` | 2026-10-07 | 60 | a census run shows tp_amended > 0 on real_money AND the TP-doctrine producer (BUILD B1) is observed live; until then rerun weekly and commit | due now | state routed |
| `PI-20261007-JOHNSXDJ-0003` | 2026-10-07 | 60 | 2026-12-02 | due now | state routed |
| `PI-20261007-QHZ61SUE-0001` | 2026-10-07 | 60 | After the PROP-FLOW-SEPARATION PR is merged AND the live trader + prop bot restarted: the next ticket on velotrade_1 or breakout_2 that expi | due now | state routed |
| `PI-20261009-BKKVRSVQ-0001` | 2026-10-09 | 58 | every armed account shows read_state ok with a non-null day_start_equity on a deployed sha that contains PR 2, AND either a trip+reset pair  | due now | state routed |
| `PI-20261009-CJWUMAVA-0001` | 2026-10-09 | 58 | 2026-12-02 | due now | state routed |
| `PI-20261009-NKGUCEDN-0001` | 2026-10-09 | 58 | 2026-12-02 | due now | state routed |
| `PI-20261009-XQ5RTZKZ-0001` | 2026-10-09 | 58 | 2026-12-02 | due now | state routed |
| `PI-20261010-SABSJT3I-0001` | 2026-10-10 | 57 | 2026-12-02 | due now | state routed |
| `PI-20261010-WQAPZD8B-0001` | 2026-10-10 | 57 | The two closes are root-caused (venue stop present/absent at close, from bybit order history) AND either a fix is merged or each is shown to | due now | state routed |
| `PI-20261010-WQAPZD8B-0003` | 2026-10-10 | 57 | A venue-side read (or the executor's own record) states whether a position was opened on 2026-10-08 for prop-manual-df6e8938ab89, its protec | due now | state routed |
| `PI-20261011-CJWUMAVA-0001` | 2026-10-11 | 56 | an executor journal row with unconfirmed_resolved exists after 2026-10-11 | due now | state routed |
| `PI-20261011-CJWUMAVA-0003` | 2026-10-11 | 56 | a 'superseded by' skip followed by the newer ticket placed on a live executor account (#17176) | due now | state routed |
| `PI-20261011-CJWUMAVA-0004` | 2026-10-11 | 56 | the prop-ticket-reissue system action (#17156) re-issues one suppressed ticket end to end | due now | state routed |
| `PI-20261011-YJAYF7GD-0001` | 2026-10-11 | 56 | 2026-12-02 | due now | state routed |
| `PI-20261012-GNRBKIGG-0001` | 2026-10-12 | 55 | breakout_2's latest account_status raw has positions_state == "read" with the terminal's open positions listed, AND /api/bot/prop/overview s | due now | state routed |
| `PI-20261012-GNRBKIGG-0003` | 2026-10-12 | 55 | 2026-12-02 | due now | state routed |
| `PI-20261012-GNRBKIGG-0004` | 2026-10-12 | 55 | 2026-12-02 | due now | state routed |
| `PI-20261015-FBLTJK1G-0001` | 2026-10-15 | 52 | One bybit_1 slice exit by TP observed with its own sl_order_id NOT resting afterwards and venue net == Σ open slices (or the orphan observed | due now | state routed |
| `PI-20261015-FBLTJK1G-0002` | 2026-10-15 | 52 | Before NETTED-SLICES extends to bybit_2 + bybit_portfolio: the untracked-leg count on bybit_1 slice opens since merge is read and is 0, or t | due now | state routed |
| `PI-20261015-PD85QJEZ-0001` | 2026-10-15 | 52 | the operator acts at the venue on the GLD OCO 2e843e04/891ddff0 (or asks for the reconcile), and alpaca_open_orders shows the GLD position f | due now | state routed |
| `PI-20261015-PD85QJEZ-0004` | 2026-10-15 | 52 | 2026-12-02 | due now | state routed |
| `PI-20261018-ARBVJQYT-0001` | 2026-10-18 | 49 | 2026-12-02 | due now | state routed |
| `PI-20261018-DECAYOBS-0001` | 2026-10-18 | 49 | one eth_4h package on bybit_2 shows the decayed trail in position_path_history (bars_since_peak >= 10 and a tightened stop), or closes on it | due now | state routed |
| `PI-20261022-YZEN5FU2-0001` | 2026-10-22 | 45 | xrp_pullback_2h has >=2 closed live trades decided on the closed bar after 2026-10-22T11:51Z | due now | state routed |
| `PI-20261026-01764UCV-0001` | 2026-10-26 | 41 | comms/live_review/outcomes.jsonl holds >= 30 graded reviews with a realised-vs-hold delta, AND $/R per real-money/prop package is measured | due now | state routed |
| `PI-20261026-VXKMOUTK-0001` | 2026-10-26 | 41 | venue_protection_snapshot has a row for every open (package, account) and live_review_due.venue_snapshot.packages_without_row == 0 | due now | state routed |
| `PI-20261028-FFTW4JNY-0002` | 2026-10-28 | 39 | 2026-12-02 | due now | state routed |
| `PI-20261028-GNVUF1ES-0001` | 2026-10-28 | 39 | resolution_criteria: EITHER (a) a decision-value read for MES-5m exists (P5) and either restores it (value > 0 net on a leg it feeds) or the | due now | state routed |
| `PI-20261028-GNVUF1ES-0002` | 2026-10-28 | 39 | Every shadow/advisory head and the exit head carry a cost_net gate status of pass\|fail (not insufficient_data/not_applicable) on gate-check, | due now | state routed |
| `PI-20261028-KD5SQ3JJ-0003` | 2026-10-28 | 39 | every confidence bucket (<0.6, 0.6-0.7, >0.7) has n >= 20 graded LTR trade actions vs counterfactual hold (live_review_grade.py --live --jso | due now | state routed |
| `PI-20261029-KXR1VUPP-0001` | 2026-10-29 | 38 | 2026-12-02 | due now | state routed |
| `PI-20261029-Q17QWHDZ-0003` | 2026-10-29 | 38 | 2026-12-02 | due now | state routed |
| `PI-20261030-XME2GXW7-0001` | 2026-10-30 | 37 | the observation above is read: close done if the leg was scored and not reduced; if no such package has arrived by due_by, re-date with the  | due now | state routed |
| `PI-20261102-ECANDLES-0001` | 2026-11-02 | 34 | a kaggle_cpu run log shows 'candle dataset: served <feed>' and the unit lands a result | due now | state routed |
| `PI-20261102-JHZ3VJMB-0001` | 2026-11-02 | 34 | plan output shows a numeric Limits API headroom and 'sudo ok', or the substring match / sudoers line is fixed | due now | state routed |
| `PI-20261102-PTDVAI3R-0005` | 2026-11-02 | 34 | manifest remaining == 0 | due now | state routed |
| `PI-20261103-NBYZCENX-0002` | 2026-11-03 | 33 | the close class has n >= 20 applied-or-priced calls graded under RULE-AM-RISK-ADJUSTED-V1, with this trade counted in the population | due now | state routed |
| `PI-20261103-RAM7EH86-0005` | 2026-11-03 | 33 | schedule-event runs of infra-runner-health appear at ~15-min spacing for 2 h, or a root cause is filed and fixed | due now | state routed |
| `PI-20261104-COSTINFRA-0004` | 2026-11-04 | 32 | 2026-12-04 | due now | state routed |
| `PI-20261104-KKPOFDJQ-0002` | 2026-11-04 | 32 | both observations below read on the deployed sha: (1) a new IB trade's first re-arm leaves no parent-linked entry-bracket child resting besi | due now | state routed |
| `PI-20261104-KKPOFDJQ-0004` | 2026-11-04 | 32 | that signal either sizes >=1 contract, or is refused with a reason that names its actual cause; and the refusal text change below is merged  | due now | state routed |
| `PI-20261104-MXMXDI3X-0001` | 2026-11-04 | 32 | 2026-12-02 | due now | state routed |
| `PI-20261104-YUTXA21Z-0002` | 2026-11-04 | 32 | 2026-12-02 | due now | state routed |
| `PI-20261105-1ZKXX7N1-0001` | 2026-11-05 | 31 | one sync-vm-secrets run observed after #23241 merged (2026-11-05T10:58Z), with restart scope matching the changed keys and a named cause/pin | due now | state routed |
| `PI-20261105-BBTN6WTC-0001` | 2026-11-05 | 31 | (a) a bybit_1 close with notes.closed_by=netting_own_leg_fill reads sl/tp + exchange_fill on its first write; AND (b) a reconciler closed-pn | due now | state routed |
| `PI-20261105-LTR-CANDLE-STORE-OBS` | 2026-11-05 | 31 | a live review table dated after the deploy for a 4h trend leg shows >=1 tighten option state=measured (candles not null) | due now | state routed |
| `PI-20261106-5A1BGFHC-0002` | 2026-11-06 | 30 | journalctl on ict-trader-live shows a line containing 'read_state=rate_limited' from src.exchange.alpaca_connector, followed by an ok read o | due now | state routed |
| `PI-20261106-QH1QSHD8-0001` | 2026-11-06 | 30 | a mode=gaps run shows gap_windows empty for dates on or after 2026-10-28 (Binance published the missing archive) OR the 2026-11-12+ weekly g | due now | state routed |
| `PI-20261106-UE1PFQZX-0001` | 2026-11-06 | 30 | at least 3 runner runs carrying 'runner.class_id' have landed and the class_id values are compared with the A/B outcome of their 1h baseline | due now | state routed |
| `PI-20261106-VTIGNIMW-0001` | 2026-11-06 | 30 | the 08:00Z catch-up shows datasets_skipped_cycle_complete with a CPU line under 10 min AND a complete-day trainer cpu_p95 for 2026-11-07 is  | due now | state routed |
| `PI-20261106-Y7JEXUWW-0006` | 2026-11-06 | 30 | each of the three legs has >= 1 clean closed trade on bybit_2 with its bybit_portfolio twin (or a mechanical fault is filed and fixed/revert | due now | state routed |
| `PI-20261111-TX7TX2ZN-0002` | 2026-11-11 | 25 | resolution_criteria: RESTORE (close) if at the next weekly read stage-guard no longer lists the model in summary.demote AND labelled macro_f | due now | state routed |
| `PI-20261112-ARTCHURN-0001` | 2026-11-12 | 24 | (1) and (2) observed after PR #25457 is deployed, or the PR is closed unmerged (then kill with that reason) | due now | state routed |
| `PI-20261112-ARTCHURN-0002` | 2026-11-12 | 24 | the 00:01:27Z caller is named from journal evidence, or a later day shows another restart with intent=None and no deploy/system-action match | due now | state routed |
| `PI-20261112-GERETIRE-0001` | 2026-11-12 | 24 | KS <= 0.20, or KS > 0.20 with RG4 live AUC >= 0.55 and every required capability gate (non_degenerate, sample_sufficiency, cross_run_stabili | due now | state routed |
| `PI-20261112-LDM-0001` | 2026-11-12 | 24 | trade-series answers 200 and a verdict.json reads resolution block=1 for a Stage-2 leg | due now | state routed |
| `PI-20261112-PERFF1-0001` | 2026-11-12 | 24 | a /performance/recent?since= response echoes since, and live_vs_backtest prints config_cut=applied for the three legs (verdicts recorded on  | due now | state routed |
| `PI-20261112-PERFF1-0002` | 2026-11-12 | 24 | research/results/RQ-20261112-d9c0-01/*.jsonl exists and its verdict is acted on as above | due now | state routed |
| `PI-20261112-QBUCEZZU-0002` | 2026-11-12 | 24 | a breakout_2 periodic capture with a position open shows positions read state=read, layout=cards | due now | state routed |
| `PI-20261112-TIONTEST-0001` | 2026-11-12 | 24 | research/results/RQ-20261105-e9a1-01/42166322024.jsonl and research/results/RQ-20261106-e9a1-03/42172553293.jsonl exist on main (emitted by  | due now | state routed |
| `PI-20261113-4HKQYBX8-0001` | 2026-11-13 | 23 | all five reads return 200 well under 30 s in one parallel burst after #25557 is deployed; if any still 502s, measure per-route latency and d | due now | state routed |
| `PI-20261113-B38CQPVI-0003` | 2026-11-13 | 23 | the leaking test file is named and fixed (or the fixture made self-isolating), or 10 consecutive full-suite pytest-runs pass the file | due now | state routed |
| `PI-20261113-SX5INCOP-0001` | 2026-11-13 | 23 | the 5 units no longer appear in `result_disposition_check.py --list` as needs_review_unowned and the producers emit verdict/read_state/popul | due now | state routed |
| `PI-20261113-TFZXAKEK-0001` | 2026-11-13 | 23 | Both the equity-forming regen and the generation-path guard have landed (see conditions). | due now | state routed |
| `PI-20261114-TFZXAKEK-0003` | 2026-11-14 | 22 | 2026-12-02 | due now | state routed |
| `PI-20261115-PWMQY8LM-0001` | 2026-11-15 | 21 | every scripts/research/*.py that calls holdout_lock.claim_read on a research-script-run runner either claims against an out-dir copy of the  | due now | state routed |
| `PI-20261117-ZFRREVN5-0001` | 2026-11-17 | 19 | config/accounts.yaml adds a strategy to a real-money (account, symbol) pair that already rosters >= 1 leg (the 82fd-02 census pairs), and th | due now | state routed |
| `PI-20261118-EFILLW47-0001` | 2026-11-18 | 18 | RQ-20261118-abab-68 has a graded result in research/results/ AND either (a) a near_target PASS names a holdout population that carries a rea | due now | state routed |
| `PI-20261119-FILLW47B-0012` | 2026-11-19 | 17 | RQ-20261120-5d2a-01 has a landed result graded under its registered rule and its pass_action or fail_action is recorded | due now | state routed |
| `PI-20261119-IXACGZFL-0001` | 2026-11-19 | 17 | the next commit touching comms/perf_followup lands on main (expected: the W48 perf-followup, about Wed 2026-11-25) and the VM has deployed i | due now | state routed |
| `PI-20261119-OFUCR5NF-0001` | 2026-11-19 | 17 | the writers record mfe_r including the exit bar (or a documented exit-bar-inclusive companion field), the per-trade corpora that feed TP-rea | due now | state routed |
| `PI-20261119-OFUCR5NF-0002` | 2026-11-19 | 17 | the random-side S3 on level_break_break is re-measured at finer ATR% matching and on gross (cost-free) R, and the result says cost-in-R geom | due now | state routed |
| `PI-20261124-RORTRAIL-0001` | 2026-11-24 | 12 | 2026-11-27 | due now | state routed |
| `EXPORT-HOLD-20261125-PI-20261124-RORTRAIL-0001` | 2026-11-25 | 11 | 2026-11-27 | due now | state routed |
| `EXPORT-HOLD-20261125-PI-20261124-VEANGDN1-0003` | 2026-11-25 | 11 | 2026-11-27 | due now | state routed |
| `EXPORT-HOLD-20261126-AUD-20261028-NO-API-IMPORT-GUARD` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-AUD-20261028-TP-BASELINE-GROWS` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-AUD-20261125-OPTIONS-CLOSE-LEAVES-LEGS` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-AUD-20261126-AUTOMATION-PR-CONFLICT-CLASS` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-BACKTEST-SYSTEM-MONITOR-NATIVE-FRAME` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-BYBIT-10006-BOUNDARY-RESIDUAL` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-CJ-4-RISK-ATR-HAZARD` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-IB-MGC-INACTIVE-1125` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-INDEX-CAPIT-1X-LEG` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-LTR-PACKET-BUILD-TIMEOUT` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-LTR-PACKET-DURING-RESTART` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-LTR-PACKET-PROP-SUPPRESSED-LEGS` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-LTR-VENUE-SL-NETTED-SIBLING-FALSE-DIVERGE` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-ML-ENTRY-DEAD-REF-FLAT-BARS` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-NEWS-ALPHA-EVENT-PVALUE-FLOOR` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260922-JN54P2HH-0006` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260924-GIGNEYV1-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260925-41YPPGWO-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260925-7P3VZ7EJ-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260925-WCUZRAA3-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260927-EPMBGUYB-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260927-ODDTM5QY-0004` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260927-W6PROPO1-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-AQRK6CL1-0010` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-AQRK6CL1-0011` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-EA899ZCS-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-HXO9WPVH-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-HXO9WPVH-0004` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-PR6YRTQY-0004` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260929-UAOAYGBB-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260930-39SDYWCO-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260930-AQRK6CL1-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260930-HYRO502P-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20260930-KZWVN6MG-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261001-EFKI6YYD-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261001-S8DMYMUN-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261002-APBY4NTV-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261002-EFKI6YYD-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261002-EFKI6YYD-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261002-OPFUNNEL-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261002-UBMITVIS-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261003-DEIFYDRY-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261003-ILZMCTFQ-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-FOJGFIZF-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-GCFA5DOR-0007` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-GCFA5DOR-0010` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-GCFA5DOR-0011` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-P24XMV4V-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-P24XMV4V-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-WGO5DRFX-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-ZBHFJG6X-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-ZBHFJG6X-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261004-ZBHFJG6X-0006` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261007-N6TXSAL6-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261010-WQAPZD8B-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261010-WQAPZD8B-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261011-YJAYF7GD-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261015-FBLTJK1G-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261015-FBLTJK1G-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261015-FOYBZ9CV-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261015-KXMANT1S-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261015-WNBZB5WN-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261016-IKK5NFPO-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261016-QOTFUEXV-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261016-QOTFUEXV-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261022-LOWUPW43-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261022-LOWUPW43-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261025-1CZRLDTS-0001-A` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261025-1CZRLDTS-0001-B` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261028-EUSDZERO-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261028-GGKQ4MZL-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261028-KD5SQ3JJ-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-IFMPNGJK-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-IFMPNGJK-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-IFMPNGJK-0005` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-XME2GXW7-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-XME2GXW7-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261029-XME2GXW7-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261030-XME2GXW7-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261101-YHTYFLA8-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261102-ARSESYNC-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261102-ECANDLES-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261102-JHZ3VJMB-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261102-PTDVAI3R-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261103-GVVPXRH2-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261104-KKPOFDJQ-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261104-KKPOFDJQ-0004` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-1ZKXX7N1-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-BBTN6WTC-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-C6CHZ2UP-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-ETXSFXE6-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-ETXSFXE6-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-NCEC8XTW-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-OWGNYFKU-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-RBWVTUT3-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261105-WDWYHZCN-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261106-01AFOLUJ-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261106-01AFOLUJ-0006` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261106-5A1BGFHC-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261111-DW87RB4U-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-G6AU3FAC-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-GDVV9ORF-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-MK2UZULF-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-PMWTVA2I-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-TE74WG5Z-0002` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-TE74WG5Z-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-TE74WG5Z-0004` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-TE74WG5Z-0005` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-TE74WG5Z-0006` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261112-VNNBECNH-0001` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261125-RC8ZZART-0003` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261125-RC8ZZART-0007` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PI-20261125-RC8ZZART-0013` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-PROMOTION-RULE-GRADE-WINDOW` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-RESEARCH-OPS-20261125-1822` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-RESEARCH-UNBLOCK-BUILDS-W48` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261126-SHARED-BRACKET-FIX` | 2026-11-26 | 10 | 2026-11-28 | due now | state routed |
| `EXPORT-HOLD-20261127-CI-WARN-NEW-REFUSAL-REASONS` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261127-DEPLOY-TRADER-SKIPPED-RUNTIME-CHANGE` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261127-GH-API-RATE-LIMIT-1126` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261127-LTR-PROP-CLOSE-FALSE-APPLIED` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261127-ML-STRUCTURE-UNIT-RUNNER` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261127-STRUCTURE-FAMILY-EXPANSION` | 2026-11-27 | 9 | 2026-11-29 | due now | state routed |
| `EXPORT-HOLD-20261128-CAPACITY-MODES-CALIBRATE` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-CFI-NET-OPEN-TRADES` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-COST-STACK-MARKOUT-TERM` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-LATCH-RECONCILE-1125` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-MACRO-EVENT-RANKTILT-ARM` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-MD-DEMOTE-INCUMBENT-ENFORCE` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261128-MLP-D9-WHIPPET` | 2026-11-28 | 8 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261129-ECON-CAL-CONSENSUS-AND-STALE-ROWS` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-HOLD-20261129-LTR-PACKET-TELEMETRY-CROSS-PKG` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-HOLD-20261129-ML-BAKEOFF-NULL-ARM` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-HOLD-20261129-ML-BUILD-RUNNER-ARMS-20261129` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-HOLD-20261129-PI-20261129-RXXYCWZC-0001` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-HOLD-20261129-PI-20261129-RXXYCWZC-0002` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `EXPORT-VALIDATION-20261129` | 2026-11-29 | 7 | 2026-12-01 | due now | state routed |
| `PI-20261129-RXXYCWZC-0001` | 2026-11-29 | 7 | 2026-12-06 | due now | state routed |
| `PI-20261129-RXXYCWZC-0002` | 2026-11-29 | 7 | 2026-12-06 | due now | state routed |
| `PI-20261129-SCHEDULE-0001` | 2026-11-29 | 7 | 2026-11-30 | due now | state routed |
| `EXPORT-HOLD-20261130-AFFORDABILITY-PROXY-QQQM` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-BYBIT2-LOSS-STREAK-20261130` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-EXECUTION-RISK-SIZING-AUDIT` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-EXIT-HEAD-TWINS-BYBIT1` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-FRACTIONAL-ETF-EXECUTION` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-MACRO-ALLOC-RULE-RESEARCH` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-MACRO-APPROVAL-DIRECT-PATH` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-OVERLAY-APPLIED-MULTIPLIER-PERSIST` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-PI-20261129-SCHEDULE-0001` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-REFOCUS-D2-REGIME-CONDITION` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-REFOCUS-D6-ML-HEAD` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `EXPORT-HOLD-20261130-REFOCUS-LIVE-BAR-FIRE` | 2026-11-30 | 6 | 2026-12-02 | due now | state routed |
| `PI-20261130-LPRIMARY-0001` | 2026-11-30 | 6 | 2026-12-03 | due now | state routed |
| `PI-20261130-LPRIMARY-0002` | 2026-11-30 | 6 | 2026-12-03 | due now | state routed |
| `EXPORT-HOLD-20261201-LTR-STALE-RECORD-BLOCKS-APPLY` | 2026-12-01 | 5 | 2026-12-03 | due now | state routed |
| `EXPORT-HOLD-20261201-NT8-LAPTOP-SCRIPTS` | 2026-12-01 | 5 | 2026-12-03 | due now | state routed |
| `PI-20261201-LPRIMARY-0003` | 2026-12-01 | 5 | 2026-12-03 | due now | state routed |
| `PI-20261201-LPRIMARY-0004` | 2026-12-01 | 5 | 2026-12-03 | due now | state routed |
| `PI-20261202-LPRIMARY-0005` | 2026-12-02 | 4 | 2026-12-04 | due now | state routed |
| `PI-20261202-ML2W49-0004` | 2026-12-02 | 4 | desk/decisions carries a decision row for every posted desk-wake marker over 24 h | due now | state routed |
| `EXPORT-HOLD-20261203-AUD-20261019-RESEARCH-SLO-RED` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-AUD-20261202-SCOREBOARD-PCT-FOLDED` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-ERSA-MAKER-ENTRY-WIDEN` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-HEALTH-20261202-LIVE-DISK-TREND` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-MIN-ONE-UNIT-WHOLE-UNIT-SIZING` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-ML-2-W49` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-ML-P1-COSTNET-REBUILD` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-PI-20261202-ML2W49-0003` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-PI-20261202-ML2W49-0004` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-PROP-DAILY-HEADROOM-SIZING` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-UI-CHART-CRYPTO-LIVE` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-UI-TRADING-PUSH` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-UI-UPGRADE-1-AUTH-HARDEN` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-WSD-S4-READERS-FLIP` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-WSD-S6A-PINGS-TO-ALERTS` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `EXPORT-HOLD-20261203-WSD-S6D-RESEARCH-RESULTS` | 2026-12-03 | 3 | 2026-12-05 | due now | state routed |
| `ML-REGISTRY-ROUTE-SLOW` | unknown (no date in id) | — | 5 consecutive probes of /api/bot/ml/registry return 200 under 2 s, or the cause is named and fixed | due now | state routed |
| `MB-20260712-SHADOW-LOG-HISTORY` | 2026-07-12 | 147 | A shadow-log READER resolves the rotated archives, not only the single live file — i.e. some consumer globs `shadow_predictions.????-??-??*` | 2026-12-09 | state routed |
| `BL-20260821-GRADER-CALLS-A-RECONCILER-CLOSE-A-TAKE-PROFIT` | 2026-08-21 | 107 | No graded row carries tp_appropriate/sl_appropriate unless its exit_reason is one of the declared-bracket mechanisms, and the review reports | 2026-12-07 | state routed |
| `BL-20260908-GRADE-CLOSED-TRADES-REPORTS-TRUNCATED-FALSE-WHILE-THE-ISSUE-COMMENT-DROPS-60-PERCENT-OF-THE-DELTA` | 2026-09-08 | 89 | A dispatch whose NDJSON delta exceeds the issue-comment budget reports `truncated: true` with an accurate `more_available`, OR the delta is  | 2026-12-07 | state routed |
| `BL-20260911-DB-EXPLORER-GATE-MERGED-WITH-BOTH-ITS-OWN-HELD-PRECONDITIONS-MEASURED-FALSE` | 2026-09-11 | 86 | A Data Explorer load in the DEPLOYED SPA returns 200 with real rows, observed on the live page. TWO INDEPENDENT PRECONDITIONS MUST BOTH HOLD | 2026-12-09 | state routed |
| `BL-20260911-EXIT-ADJUDICATION-AT-15BP-MISSES-STOP-OUTS-WHOSE-RECONCILER-FILL-LANDS-OUTSIDE-THE-BAND` | 2026-09-11 | 86 | The tolerance is re-derived from MEASURED reconciler fill dispersion rather than chosen, with the population stated, OR exit location is adj | 2026-12-07 | state routed |
| `BL-20260912-EVERY-IB-CLOSE-IN-THE-WINDOW-RECORDS-A-PNL-OF-EXACTLY-ZERO-WHILE-THREE-OF-THEM-MOVED-35-POINTS-ON-DOZENS-OF-LOTS` | 2026-09-12 | 85 | (1) The share of IB closes recording `pnl == 0.0` on a non-trivial price move is MEASURED over a stated window holding at least 20 IB closes | 2026-12-09 | state routed |
| `BL-20260917-A-LANE-IS-RESUMED-BY-DEFAULT-SO-A-FRESH-UNIT-PAYS-THE-PREDECESSORS-WHOLE-CONTEXT-AS-CACHE-READS-EVERY-TURN` | 2026-09-17 | 80 | THE RULE MUST BE CARRIED BY SOMETHING A MANAGER MEETS BEFORE IT DISPATCHES, not by another memo. Clears when BOTH: (a) the spawn-vs-resume t | 2026-12-09 | state routed |
| `PI-20260927-ODDTM5QY-0004` | 2026-09-27 | 70 | a session with real browser access (or a network path Cloudflare does not challenge) fetches https://www.breakoutprop.com/symbols/ successfu | 2026-12-16 | state routed |
| `PI-20260930-HYRO502P-0001` | 2026-09-30 | 67 | A NEW candidate (strategy or entry mechanism) clears a pre-registered test under HyroTrader's rules, INCLUDING the demo-realism flagged-fill | 2026-12-10 | state routed |
| `PI-20261001-S8DMYMUN-0002` | 2026-10-01 | 66 | At least 3 executor-placed ETHUSD fills have closed and each fill's entry price is compared with the quote (bid/ask) read at placement, givi | 2026-12-10 | state routed |
| `PI-20261002-APBY4NTV-0002` | 2026-10-02 | 65 | An automated breakout_1 close lands in prop_fills (source prop_executor) with exit_price, pnl and a reason naming tp / sl / manual read from | 2026-12-14 | state routed |
| `PI-20261003-ILZMCTFQ-0002` | 2026-10-03 | 64 | After the retry-in-band PR merges and deploys: one live tradeify_1 ticket observed in the executor journal going awaiting_resting_price -> r | 2026-12-10 | state routed |
| `PI-20261004-FOJGFIZF-0003` | 2026-10-04 | 63 | the dispatcher's batch-landing step and e35's corpus step re-check main once after the wait before failing (or the wait exceeds the CI durat | 2026-12-10 | state routed |
| `PI-20261004-GCFA5DOR-0011` | 2026-10-04 | 63 | A cancelled system-actions run leaves a comment on its issue (or is auto-re-dispatched), demonstrated once, with a test or a run link. | 2026-12-08 | state routed |
| `PI-20261004-UTBSCEQM-0001` | 2026-10-04 | 63 | 2026-12-09 | — | state routed |
| `PI-20261004-WGO5DRFX-0001` | 2026-10-04 | 63 | the first tradeify_1 ticket emitted after 2026-10-04T09:19Z is taken in by the tradeify_1 executor without a risk-cap refusal (placed, or re | 2026-12-09 | state routed |
| `PI-20261010-SABSJT3I-0002` | 2026-10-10 | 57 | 2026-12-09 | — | state routed |
| `PI-20261013-UOCIHAGG-0001` | 2026-10-13 | 54 | operator confirms scope for the private-repo/VM dispatcher, or kills it with a reason | 2026-12-09 | state routed |
| `PI-20261018-RADE1017-0004` | 2026-10-18 | 49 | research-slo grade_latency_p90_d <= 2 (it is the p90 over units graded in the last 7 d; the 2026-10-15/16/17 backlog gradings carry latencie | — | state routed |
| `PI-20261018-RADE1017-0006` | 2026-10-18 | 49 | research-slo theme_share_min_ratio >= 0.5 (worst theme: infra, then regime) | 2026-12-07 | state routed |
| `PI-20261022-LOWUPW43-0003` | 2026-10-22 | 45 | 2026-12-07 | — | state routed |
| `PI-20261028-OOTCAUSE-0001` | 2026-10-28 | 39 | 2026-12-07 | — | state routed |
| `PI-20261102-ECANDLES-0002` | 2026-11-02 | 34 | 2026-12-09 | — | state routed |
| `PI-20261111-RO2049-0001` | 2026-11-11 | 25 | a unit with routing.why_runner whose crypto feed candle_dataset.covers() is routed to kaggle_cpu and its landed result reads read_state meas | 2026-12-09 | state routed |
| `PI-20261114-7CNK7FHN-0001` | 2026-11-14 | 22 | scripts/research/e4_oi_z_arms.py accepts a horizon or side arm and an iteration-3 unit for e4_oi_shock_1h exists in research/queue/ (or a re | 2026-12-14 | state routed |
| `PI-20261114-KWEHXFPU-0001` | 2026-11-14 | 22 | curl https://ict-bot.duckdns.org/api/bot/work/pipeline-map returns read_state 'read' with last_commit.sha on main, AND a human (the operator | 2026-12-14 | state routed |
| `EXPORT-HOLD-20261120-DUMP-CAPPED-DROPS-PROTECTED` | 2026-11-20 | 16 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261120-IR-VOL-TARGET-SIZING-STAGE0` | 2026-11-20 | 16 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261120-PI-20260929-PR6YRTQY-0003` | 2026-11-20 | 16 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261120-PI-20261118-MANAYJZO-0003` | 2026-11-20 | 16 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261120-PI-20261119-FILLW47B-0012` | 2026-11-20 | 16 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261121-VENUE-FLAT-PENDING-ENTRY-LABELS` | 2026-11-21 | 15 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261122-RESEARCH-FILL-20261122` | 2026-11-22 | 14 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261122-RESEARCH-OPS-20261122-0847` | 2026-11-22 | 14 | 2026-12-14 | — | state routed |
| `EXPORT-HOLD-20261123-CF-C2-HARNESS-REST` | 2026-11-23 | 13 | 2026-12-14 | — | state routed |
| `PI-20261124-VEANGDN1-0003` | 2026-11-24 | 12 | the alerts ledger shows at least one routine_prop_fill suppressed row for velotrade_1 or tradeify_1 and no prop_fill Telegram send for a rou | 2026-12-09 | state routed |
| `PI-20261202-B9D002-REREAD-N60` | 2026-12-02 | 4 | fresh-decision n >= 60 on the bybit_2 symbols: measured accrual ~2.2/day from n=46 at window end 2026-11-27 23:00Z => n 60 ~2026-12-04, 24h  | 2026-12-08 | state routed |
| `EXPORT-HOLD-20261205-ALPACA-CLOSE-BROKER-TRUTH` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ALPACA-PAPER-CASH-SATURATED` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ALPACA-PAPER-SLV-STOP-LAG-1203` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-AUD-20261202-R-DENOMINATOR-ONE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-0B-SCHEMA-V2` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-11-ML-FEED` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-20-OUTCOME-JOIN` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-21-NEVER-TRAINED-DETECTOR` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-AREA-BUILD-INTERRUPTED-ALERT` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-DECISIONS-CONSOLE-DIGEST` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-MERGED-SETUP-BUILD` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-SCAN-ZERO-PROPOSALS-DIAG` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-WAKE-MARKER-GAP-1127` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-DESK-WAKE-SKIP-ALL-NEGATIVE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-LTR-BAR0-MEASURED-OPEN-R-TIGHTEN` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-LTR-CLI-APPLY-ROW-WRITEBACK` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-MACRO-PRIOR-ANTICALIBRATED` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-MACRO-RELEASE-EV-THRESHOLD` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ML-ENTRY-ALL-ACCOUNTS` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ML-ENTRY-DESK-REVIEW-GRADE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ML-ENTRY-DESK-REVIEW-SHADOW` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-ML-ENTRY-WIN-W49` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-NET-R-CALLER-PNL-BASIS-SWEEP` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-NT8-FUTURES-ROUTING` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-OPTIONS-FILLED-ENTRY-ORPHANED` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PNL-GROSS-VS-VENUE-6817` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PROP-FLOOR-ROLLOUT-NO-ALERT` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PROP-OPEN-RISK-GUARD` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PROP-OPEN-SHOWS-TICKET-SL-NOT-VENUE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PROP-VELOTRADE-TP-MISMATCH` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-PROP-WRITEBACK-TIMEOUT-1204` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-REGIME-VOL-SPEC-ADVISORY-ONLY` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-RESEARCH-AUTHOR-20261203` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-STRAT-COOLDOWN16-LIVE-IMPL` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-SYMBOL-GATE-PURGE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-TELEGRAM-ESCALATION-KEY-TOO-COARSE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-TELEGRAM-NOISE-CUT` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-TRADER-STALL-20261204-IB-THREAD` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-UI-OVERVIEW-LOAD-MORE` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `EXPORT-HOLD-20261205-UI-RESEARCH-PIPELINE-VIEW` | 2026-12-05 | 1 | 2026-12-07 | — | state queued |
| `DESK-WAKE-MARKER-GAP-1127` | unknown (no date in id) | — | 2026-12-10 | — | state queued |
| `MACRO-ALLOC-RULE-RESEARCH` | unknown (no date in id) | — | 2026-12-15 | — | state routed |
