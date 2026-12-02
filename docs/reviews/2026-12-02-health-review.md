# Health review 2026-12-02 — the new VM config overlay rewrites strategies.yaml non-atomically, and a tick that reads it mid-write runs gold and bond legs on ADAUSDT and MES; real-money exits stayed clean

> **Doc status:** `unknown` · category `evidence` · last verified `2026-12-02` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane `HEALTH-REVIEW-20261202` (session_01AFoLuMhVkeD3exxFFMXztZ, dispatched by Manager Session 2026-12-02a) · window 2026-11-25 18:30Z → 2026-12-02 18:45Z · record [`comms/reviews/health/2026-12-02-health-review.json`](../../comms/reviews/health/2026-12-02-health-review.json)

**Grade: investigate.** 6 concerns (H4, H5, H8, H10, H12, H15), 6 watches, 4 could_not_look (H7, H11, H13, H16), 2 stalled calls. Direct diag worked.

## S. Scoreboard (`/api/bot/performance?window=7d`, since 11-25 18:12Z)

| book | n | net $ | net R | PF | P&L coverage |
|---|---|---|---|---|---|
| Real money (bybit_2, alpaca_live) | 42 | −27.76 | −15.63 | 0.20 | 97.6% (bybit_2 known-divergent) |
| Mirror (bybit_portfolio, alpaca_portfolio) | 44 | −10,282 | −15.31 | 0.17 | 93.2% |
| General paper | 119 | −42,051 | −39.56 | 0.26 | 93.3% |

% per book: "—". **Sceptical quant:** ml_entry is 35 of the 42 real-money closes (−9.27 R). Its offline record (expR +0.0271, 95% CI [−0.042, +0.099], n 907; quoted from PI-20261104-PREP1104-0001, not re-run) spans zero, so no. All three books lost money this week.

## 0. Prior calls (11-25 record)

- **Hit:** C2, the closed-flat alerter (fixed #28878, row done). C7, the trainer (row done).
- **Miss / stalled ≥ 3 reviews:** C5, the research floor. It was red on 102 of 102 runs, and breaches per run rose from 4.8 to 6.2.
- **Stalled (2nd review):** C8. `HEALTH-20261118-OOH-FALSE-FLAT` is still queued past due, though its fix is evidenced. The note on the row says to close it.
- **Unresolved:** C1 (MGC now enters: 8851 open 12-02 14:11Z; no stop fill since, so pricing is ungraded), C3, C4, C6 (not re-read).

*Footer: 2 hit · 1 miss · 4 unresolved · 2 stalled. Brier is INDETERMINATE. Follow-through: the cohort is 11 filed / 2 done, and the backlog is 77 open with a median age of 94 d.*

## 1. CHECKS

- **H1 watch.** Units are active, and the heartbeat is 28 s old. Of 671 snapshots, 522 were ok and 149 watch: 89 git_drift and 58 accounts_api (nt8). Restarts: 12-01 11:26Z, 12:19Z and 12:45Z (the overlay deploy).
- **H2 watch.** The code matches: the VM runs `c76e5f6` (#30803), main is `7a4fdb4`, and 0 src/config files differ. Config does not: the VM overlays strategies/instruments/prop_platforms.yaml on every sync, and the NT8 accounts run live while main's accounts.yaml has them `dry_run`.
- **H3 watch.** 8 of 10 probed accounts are api_ok. nt8_sim and nt8_live are not (balance None).
- **H4 concern.** INV-PROTECT-STOP **FAIL**: ib_paper GLD 3225 sh (trade 8757) has a TP at 345 and no stop. 7 pass, 4 NOT-MEASURED (prop ×2, exit-interval: the route is absent, flatten-intent).
- **H5 concern.** 6 packages carried a symbol the strategy does not declare, all on 12-02 (0 in the prior 16 days). Also: bybit_2 hit 110007 on the 4th same-tick order at 16:03Z, and mgc_trend_1h re-emits every ~4 min while open (62 rejects, noise).
- **H6 watch.** Real money: all 42 closes priced (sl / live_review / sl_cross). Paper: the IEF 7702 and TLT 7587 closes at 14:36Z are unpriced, plus 5 others. mirror-orphan-watch was red on 12-01 and 12-02 on the same affordability case (GLD 48 on alpaca_portfolio; live refused at $31 available).
- **H7 could_not_look.** The integrity script needs the VM DB. The proxy reads "db SELECT 1 ok".
- **H8 concern.** cot_snapshots is 306 h stale (limit 240 h). news_decisions is could_not_look for the 6th week.
- **H9 watch.** The paper criticals at 14:32–14:35Z went to the manager by policy. 110007 and the conflicting-exposure alert reached Telegram. 12 RUN-failure alerts read `delivered: unknown`.
- **H10 concern.** Breaches per run: 4.8 → 6.2. research_ops_age_h has been red on every run since 11-29. fires_24h and collector_age_h are newly red.
- **H11 could_not_look.** The relay was not fired. The proxy: trainer heartbeat green, 0 cycles in the 16:00Z hour.
- **H12 concern.** Live disk free: 32.3% → 29.7% → **22.0%**. At this rate it crosses 10% around 12-13. The trainer disk was not read.
- **H13 could_not_look.** No ssh sweep or secret scan this run.
- **H14 watch.** 106 of 1,856 commits touched Tier-2/3 paths, and every config commit was held with a record. **New blind spot:** config changes now land in the VM overlay, never on main.
- **H15 concern.** The gate set is 245 items. 63 are unrouted (was 140), but the oldest unrouted is 9 d old (alarm at 7 d). The walk was not run.
- **H16 could_not_look.** Not graded.

## 2. ANALYSIS

**Trend.** Research SLO breaches have worsened for 4 reviews. Live disk has fallen for 3. Paper protection breaks every week: TLT 11-04, MGC 11-25, and GLD plus IEF/TLT this week. Real-money exits have been priced and clean for 5 reviews.

**Q1. Why did gold and bond legs emit on ADAUSDT and MES?**
- At 17:52:08.712 the trader logged "mgc_pullback_1d: sell signal at ADAUSDT". Then gld, slv, mhg, tlt, ief, gdx and iaum all did the same.
- In the same second, ict-git-sync logged "HEAD is now at 7a4fdb4" and "[overlay] applied config/strategies.yaml".
- Survivor, **p 0.7**: `git reset --hard` writes the repo copy and `cp -p` then truncates and rewrites it. `_strategy_symbol_scope()` (`intent_multiplexer.py:494`) parses a truncated file whose later legs have no `symbols:`, and the gate at `:755` is permissive for a missing entry.
- Eliminated:
  - A config-load exception: there is no "scope unavailable" warning in either window.
  - An empty tick symbol: the builder and the gate read the same key.
- Open: the 08:01:44Z event falls between syncs (07:56:37 and 08:03:37).
- Effect: alpaca_paper **sent** an ADAUSDT order (rejected: asset not found). ib_paper's MES order was stopped only by the exposure cap. Every leg after the truncation point is exposed, real-money legs included.

**Q2. Is the 110007 a margin bug or noise?** Three ml_entry shorts filled at 16:02–16:03Z, and the 4th (ADA) was refused at the venue. This is the same-tick stale-available class. p 0.85, on an existing row that is 2 days past due.

**Q3. Is NT8 on the health surfaces?** Only partly.
- Visible: accounts_api warns.
- Wrong: exchange_positions labels a null read `ok`.
- Blind: the armed DD switch reads could_not_look (unreadable streak 829 on real-money nt8_live).
- Broken: every NT8 package fails sizing with "balance() returned None" (8923).
- Hidden from repo checks: the overlay.

**Q4. Was there a real naked window on alpaca_paper at 14:32Z?** TLT reported "resting_stop_not_executing" 2 min after the open, and IEF reported its stop at 0 of 519. The venue then flattened both, and the journal booked them unpriced.
- Venue did not trigger stops on opening prints: p 0.5.
- Stop cancelled by a partial TP: p 0.4.
- The discriminating read (alpaca order history) is on the row.

**Correlation.** One mechanism explains both foreign-symbol events. The mgc_trend_1h re-emission is a separate, harmless loop.
**Hunt.** I diffed every package's symbol against its strategy's declared symbols (500 packages, 16 days). No check covers this.
**Surprise.** The pullback builders never check their own symbol. They rely entirely on the multiplexer gate.

## 3. Decisions (ranked by money at risk)

| call | decision | tier | check | ending · due_by |
|---|---|---|---|---|
| C1 overlay torn read → wrong-symbol legs | Atomic overlay apply (temp + mv; skip-worktree on overlaid paths) + scope gate fails closed for a roster leg missing from the read | 2 | 0 foreign-symbol packages in 72 h | HEALTH-20261202-CONFIG-OVERLAY-TORN-READ · 12-04 |
| C2 ib_paper GLD naked | Re-arm the 326 stop via the desk apply path; find why the bracket lacked it | 2 | INV-PROTECT-STOP pass | HEALTH-20261202-IBPAPER-GLD-NAKED · 12-03 |
| C3 NT8 unmeasurable | Bridge read-state on health; null → could_not_look; overlay files on status | 1 | nt8 read_state ≠ ok while null | HEALTH-20261202-NT8-HEALTH-VISIBILITY · 12-05 |
| C4 bybit_2 110007 same-tick | Decrement available per same-tick order | 2 | 0 × 110007 in 7 d | BYBIT2-MARGIN-PREFLIGHT-SAME-TICK (note; past due 11-30) |
| C5 mirror-orphan-watch red ×2 | Grade affordability refusals as superset | 1 | next run green | MIRROR-ORPHAN-CHECK-AFFORDABILITY-SUPERSET (note) · 12-03 |
| C6 alpaca_paper open-stop exits unpriced | Read the order history; price the reconciler close | 2 | next stop fill priced | JOURNAL-PNL-TRUTH (note) |
| C7 live disk −7.7 pts/week | Name the grower, rotate | 1 | free ≥ 22% | HEALTH-20261202-LIVE-DISK-TREND · 12-06 |
| C8 research floor, stalled ×4 | Planning re-scopes or retires | 1 | green once or retired | HEALTH-20261125-RESEARCH-SLO-STALL (note) · 12-03 |
| C9 COT producer stale | Re-fire the cron, find the failure | 1 | cot < 240 h | HEALTH-20261202-COT-STALE · 12-05 |

**Premortem C1.** With skip-worktree, a real repo edit to an overlaid file is silently ignored. The overlay README must say so, and the status route should list the overlaid files (C3). A fail-closed gate also drops a leg for one tick on a torn read; that costs one tick, never a wrong order.
**Premortem C2.** A re-armed stop already below market fills at once. Check the price before re-arming.

## 4. Not done

- The open-set walk (0 of 245).
- H7 (DB integrity), H11 (trainer relay), H13 (ssh sweep, secret scan, collaborators), H16 (soaks).
- Re-reading C3, C4 and C6 from 11-25.
- verify_running_roster (fastapi is not installed here).
- The 08:01Z writer.
- Alerts before 12-01 03:08Z (the ledger page is capped at 500 rows).
