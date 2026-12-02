# Non-code changes riding PR merges — audit (lane NONCODE-PR-AUDIT, 2026-12-02)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-12-02` · Tier 1 audit · **Gates this adds or changes: none** (every proposal removes friction).
> Operator directives: 11-29 (*"PR merges are for code changes … if it's just filing documents … it definitely doesn't need to be going through all of the CI"*) and 12-01 (*"PRs are for code changes, they're not for configuration changes, they're not for communications"*).

## 1. Population and read-state (RULE ONE)

| Item | Value | Source / read-state |
|---|---|---|
| Window | 2026-11-19 00:00Z → 2026-12-02 ~18:30Z (13.8 d) | MEASURED |
| Commits on `origin/main` in window | **3,163** (squash-merged PRs; 18 are merge commits) | MEASURED (`git log --name-only`, shallow-since fetch) |
| Classified **code** (touches `src/ tests/ scripts/ deploy/ web/ ml/ .github/workflows/`) | **431** (13.6 %) | MEASURED |
| Classified **config** (`config/**` w/o code) / **skills** (`.claude/**` w/o code) | 16 / 7 | MEASURED |
| Classified **non-code** (only `comms/ research/ docs/ .github/pr-*` and similar) | **2,709 (85.6 %)** | MEASURED |
| Non-code authored by automation (git author `Ben` = the bot token) | 2,697 of 2,709 (99.6 %); 12 by sessions | MEASURED |
| PRs created in window (REST `pulls?state=closed`) | 3,795; **385 closed unmerged (10.1 %)**, of which 296 are superseded stamp/receipt PRs | MEASURED; +22 open at read time |

Reconciliation: 3,795 PRs vs 3,163 commits — the difference is 385 unmerged + PRs created before 11-19 00:00Z merged after, and ~250 PRs still open/merging; not separately resolved (UNVERIFIED split).

**Classification caveat.** A PR counts as non-code if *no* changed path is in the code set. Every bot PR also carries 3 landing-meta files (`.github/merge-slots/*`, `.github/pr-landing/*`, `.github/pr-automerge-requests/*`); they were excluded from classification and are themselves a finding (§4 #8).

**CI cost estimate (ESTIMATED, not measured over the full population).** For each of the 25 bot buckets with ≥10 PRs I took 3 sample PRs (newest, median, oldest), summed `completed_at − started_at` over the required check-runs on the PR head (always 3: `pytest-collect`, `pytest-run`, `guards`) and multiplied by the bucket count. Sample = 75 PRs. Result: **~52,500 check-minutes over 2,428 bucketed PRs** (≈ 21.6 min/PR, range 11–30), ≈ 58,000 including the unbucketed tail ≈ **~4,200 check-min/day**. Run-time only: queue wait before start is *not* captured (not measurable from this endpoint), and the extra push/`workflow_run` jobs each merge triggers are excluded. Sample time-to-merge (PR created→merged): median ≈ 9–11 min, p-max seen 62 min; the 3-hour config PR (#30789) is the same machinery.

## 2. Population by class (non-code PRs, window)

| Class (bucket) | PRs | est. check-min | Files/PR | Current path | Consumers (grep of `src scripts .github .claude`) |
|---|--:|--:|--:|---|---|
| research-queue **dispatch stamp** (`research/queue/RQ-*.yaml` `last_dispatched_at`) | 457 (+209 closed-unmerged) | ~12,000 | 6.8 | auto PR | `src/runtime/research_catalog.py`, `blocker_watch`, `render_daily_brief`, `sweep_stale_automation_prs`, `resolve_stamp_conflicts` |
| research **batch-land / result** (`research/results/**`, `comms/research/**`) | 489 + 157 | ~15,300 | 33 / 4 | auto PR | research-ops, queue_grade, grading |
| research-queue **liveness receipt** (`docs/claude/work/research-queue-dispatch-receipt.json`) | 309 (+87 unmerged) | ~4,700 | 4.7 | auto PR | `check_research_queue_dispatch_liveness`, `run_guards`, `queue_grade` |
| research-slo status (`comms/research/health/<day>.json`) | 172 | ~3,500 | 4 | auto PR | research-ops |
| research-watchdog ledger (`comms/research/ops/watchdog_incidents.jsonl`) | 144 | ~3,100 | 4 | auto PR | `research_watchdog`, `research_loss_detector` |
| forecast-grade (`comms/desk/forecast_grade.json`, `am_judgement_grade.json`, `forecast_ledger.jsonl`) | 147 | ~3,000 | 5.5 | auto PR | `work-digest`, `branch-sync` |
| **desk decisions mirror** (`desk/decisions` branch → `comms/desk/**`) | 132 (+19 unmerged) | ~2,500 | 4.3 | branch → mirror PR | desk, macro, daily brief |
| **live-review mirror** (`live-review/rows` → `comms/live_review/**`) | 72 | ~1,600 | 5.9 | branch → mirror PR | grading; the apply reads the branch directly |
| mechanical grading / counterfactual / corpus sweep / loss-detector | 44+40+28+24 | ~2,900 | 4–30 | auto PR | research-ops |
| trainer capture-watch receipt (`docs/claude/work/TRAINER-CAPTURE-WATCH.json`) | 74 | ~830 | 4 | auto PR | `schedule_keeper`, `check_cadence_liveness`, `check_trainer_capture_watch` |
| work-store export (`docs/claude/work/checklist/**`, `EXPORT-STAMPS.json`) | 13 | ~300 | up to 1,708 | auto PR | `checklist_store`, `GET /api/bot/work/checklist` |
| daily ledgers / snapshots (utilisation, afford, live-bar, m28, m7 packets, parity, kaggle stamp, news-alpha, closed-trade grades) | ~120 | ~2,700 | 4–9 | auto PR | per-ledger scripts |
| handoffs / usage readings / macro briefs / register notes | ~20 | ~450 | 4–10 | session PR | manager, desk |
| **TOTAL non-code** | **2,709** | **~58,000** | | | |

Top-3 classes (dispatch stamps, results/batch-land, liveness receipts) = **~58 % of non-code PRs and ~55 % of the check-minutes**.

## 3. Stuck / conflict incidents

* **Superseded-PR churn is the dominant failure:** 385 PRs closed unmerged in the window, 296 of them stamp/receipt PRs superseded by the next stamp (stamp PRs rewrite the same hot file, so each one conflicts with the next).
* The repo carries **bespoke tooling whose only job is to unclog these PRs** — `scripts/ops/sweep_stale_automation_prs.py`, `scripts/ops/resolve_stamp_conflicts.py`, `scripts/research/refresh_stamp_prs.py`, `scripts/research/stamp_pr_triage.py`, `scripts/ops/pr_landing_hold_alarm.py`, workflow `pr-landing-hold-merge-alarm.yml` (existence verified; their invocation counts were not measured).
* At read time (18:30Z) 7 of 22 open PRs are bot ledgers/receipts queued behind the code PRs, including `#30955` (liveness receipt) and `#30953` (dispatch stamps); 3 held `docs(research)` Tier-3 candidate packets (#29912/#29914/#29916) have sat open since 11-28 (~3.5 d) because a PR is the wrong carrier for a "decision pending" document.
* Config: #30789 (prop rosters) — 3.5 h, 2 refused guard edits, 18 test pins, vs the 35 s ops-channel job (manager SKILL § "Config changes go direct").
* NOT measured: GitHub merge-queue wait time (no per-PR queue timestamps available through REST), runner-pool contention.

## 4. Findings, ranked (top 8)

1. **85.6 % of main's commits are non-code; ~58 k check-min / 14 d (~4.2 k/day, ESTIMATED) is spent re-running pytest + guards on files no code reads at CI time.** The required checks are path-agnostic by design (`guards.yml`: "NO `paths:` filter — a required check must never be left pending").
2. **Research queue stamps + liveness receipts = ~16.7 k check-min and 766 PRs + 296 discarded** for two fields (`last_dispatched_at`, a receipt timestamp). They are runtime state, not source. Move to the VM/work store (`work.py`) or a data branch; keep only the *schema* in the repo.
3. **Research results / batch-land (646 PRs, ~15 k check-min)** write append-only `jsonl`/result files; consumers read them as data. Land them on a guard-free `research/results` data branch; `research-ops` reads that branch (as the live-review apply already does).
4. **Branch→main "mirror" PRs defeat their own branches:** `live-review/rows` and `desk/decisions` were created to avoid main PRs, then a workflow opens a *main PR* to copy rows back (204 PRs, ~4 k check-min). Make consumers read the branch (or the VM API) and drop the mirror, or mirror to a second unprotected branch.
5. **Daily ledgers/snapshots (~120 PRs) and `comms/research/health|ops|utilization` (172+144+…)** are append-only telemetry → same data-branch path.
6. **Held decision packets as PRs (#29912/29914/29916):** a held, human-decision document should be a file on a data branch or an artifact/work-store row, not an open PR that rots (and reads as "unmerged code").
7. **Work-store exports (13 PRs but up to 1,708 files each)** are a *copy* of the VM work store; the VM store is the source (`GET /api/bot/work/checklist`). Retire the export PR or push it to a data branch.
8. **Every bot PR carries 3 landing-meta files** (`merge-slots`, `pr-landing`, `pr-automerge-requests`) — ~3 of ~4–7 changed files, per-PR bookkeeping for a merge that needs no human. A data-branch push needs none of them.

## 5. Per class: direct path, cost to move, what must stay a PR

Direct paths that already exist and work (verified by reading the workflows/skill): the **ops-channel `exec`/system-actions** (`POST /api/bot/ops/actions`; VM config overlay, manager SKILL § "Config changes go direct"), the **work store** (`scripts/ops/work.py`, rows served by the API), **protected-but-guard-free data branches** (`live-review/rows`, `desk/decisions`, `desktop-broker/inbox` orphan), and **`ArtifactData`** for UI-shown records. The cheapest reuse is the existing data-branch pattern: an **unprotected orphan branch per data domain** (no required checks, no PR), written by the automation token, read by consumers via `git fetch`/API.

| Class | Proposed direct path | Cost to move | Stays on a PR? / isolation |
|---|---|---|---|
| dispatch stamps + liveness receipt | VM-local work-store fields (state) + `research-queue-dispatch-receipt` on `data/research-state` branch | M: repoint 6 readers + `check_research_queue_dispatch_liveness` to read the branch/store | No. The queue **yaml schema/specs** stay a PR; the stamp fields leave the yaml |
| research results / batch-land / grading ledgers | `data/research` orphan branch, same file layout | M–L: dispatcher push step + readers' checkout ref | No (results are data). Evidence **records cited in a promotion** must still be on main — a small "promote record" PR when a leg is promoted |
| slo / watchdog / utilisation / health / ledgers / snapshots / grades | `data/telemetry` orphan branch | S per ledger (change the commit step) | No |
| desk + live-review mirrors | consumers read `desk/decisions` / `live-review/rows` directly; delete mirror workflows | M (readers inventory) | No |
| config values | ops-channel exec + VM overlay (exists) → later runtime config store (row already filed) | done / L for the store | Config **schema** only |
| work-store export | stop exporting; API is the source (row `WORK-STORE-*` readers audit) | S–M | No |
| handoffs, usage readings, briefs, held packets | work-store notes / `data/notes` branch / artifact | S | No |
| **must stay a PR** | `src/ scripts/ tests/ .github/workflows/ deploy/ web/ ml/`, config *schema*, `.claude/skills`, canonical docs, strategy/risk/Tier-3 changes | — | Isolate with a **path-gated lightweight check** (see below) so a docs-only PR never waits for code CI |

**Isolation for what must stay a PR.** The required `guards` job already decides relevance internally; the missing piece is the same inside `pytest-run` (fast-green when the diff touches no code path), plus a distinct landing lane/label so docs-only PRs bypass the code merge slot. Do **not** add a new required context (gate): reuse the existing three contexts and short-circuit them. UNVERIFIED: whether `pytest-run` already short-circuits — samples show ~20 min on 4-file ledger PRs, which suggests it does not.

## 6. Ranked migration plan (by check-minutes saved, ESTIMATED)

| Rank | Row id | Move | Saves (check-min / 14 d) | Cost |
|--:|---|---|--:|---|
| 1 | `NCPR-DATA-BRANCH-RESEARCH` | research results + batch-land + grading to `data/research` | ~15,000 | M–L |
| 2 | `NCPR-RQ-STATE-OFF-REPO` | dispatch stamps + liveness receipt off the repo | ~16,700 | M |
| 3 | `NCPR-TELEMETRY-BRANCH` | slo, watchdog, forecast-grade, utilisation, health, snapshots, grades | ~10,000 | S–M |
| 4 | `NCPR-DROP-MIRRORS` | desk/live-review mirror PRs → read the branch | ~4,100 | M |
| 5 | `NCPR-DOCS-ONLY-FASTLANE` | short-circuit pytest/guards on non-code diffs; own landing lane | all residual | S |
| 6 | `NCPR-WORKSTORE-EXPORT-RETIRE` | stop export PRs; API is source | ~300 + 1,708-file PRs | S |
| 7 | `NCPR-HELD-PACKETS-OFF-PR` | held decision packets to data branch/artifact | n/a (hygiene) | S |

Items 1–3 together ≈ 41 k of the ~58 k check-min. Row ids above are filed (owner manager, due_by 2026-12-10, roadmap unmapped pending Thursday planning).

## 7. What this audit did not do

No full-population CI measurement (sample of 75 PRs, 3 per bucket); no queue-wait times; no consumer-by-consumer read-path proof (greps list candidate readers, not exhaustive); the data-branch approach assumes the automation token can push to an unprotected branch (the existing `live-review/rows` pattern is evidence, not proof for new branches).

## 8. Scope extension (operator 12-02 ~18:35Z, relayed by Manager 12-02a): config is the VM's record, and everything must read it

Operator direction (excerpts): PRs only for changing code; "it's just the configuration … That's still code on the VM, and you … need to make sure that the review session can see it as well … This information needs to be clear and apparent to you and the other sessions and to me."

Findings carried in from the manager's brief (relayed, NOT re-verified by this lane): the deep audit found 5 accounts whose rosters on the VM differ from the repo (breakout_2, tradeify_1, velotrade_1, nt8_live, nt8_sim), and the TP-doctrine, prop-roster, mirror-equality and strategy_status guards read the repo copy of `config/accounts.yaml` / `config/strategies.yaml`, so they cannot see the live roster. Prop model to encode: only velotrade_1 is active and trades bybit_2's strategies (confidence-scoring threshold tests decide exclusions); breakout_2 and tradeify_1 are dry run.

Required design (no new gate):
1. **Record of config** = VM overlay `/home/ubuntu/ict-runtime-config/overlay/config/**` + the accounts override (`ACCOUNTS_YAML_PATH`); the repo copy is the schema and a default.
2. **One live reader:** guards, review skills and sessions read `/api/bot/config` (or a synced read-only export on a data branch refreshed on each overlay change), never the repo YAML, for roster questions. CI guards that need rosters take the export as input and report "could not look" when it is absent (never pass silently).
3. **Change record + visibility:** every config exec job writes the VM change ledger entry (who, operator_quote, before/after hash); expose it at a read route and on the SPA/console so the operator and review sessions see current config and its history.

Rows filed from this section: `NCPR-LIVE-CONFIG-READERS` (rank 2: repoint guards/skills to the live config; drift report for the 5 accounts), `NCPR-CONFIG-LEDGER-VISIBILITY` (rank 3: change ledger route + UI), `NCPR-PROP-MODEL-IN-CODE` (rank 4: encode the active/dry-run prop model).
