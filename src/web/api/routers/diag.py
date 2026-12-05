"""S-051 — Read-only diagnostic endpoints for off-VM Claude / operator scripts.

Token-gated by ``DIAG_READ_TOKEN``. GET-only. Never returns secret material.
The PM-side / web-sandbox session has no mutation authority on the VM by
design — see ``docs/claude/vm-operator-mode.md`` § 9.

Allowlists for tables, systemd units, and log files are hard-coded at module
load. There is no path-traversal or arbitrary-SQL surface: callers pass an
alias which the server resolves via a static mapping. The sqlite connection
is opened with ``mode=ro`` so a downstream bug introducing UPDATE/DELETE
would still fail at the driver level.

Failure modes:
- 503 ``diag_disabled`` if ``DIAG_READ_TOKEN`` is unset (feature off).
- 401 ``missing_token`` / ``invalid_token`` on bad bearer.
- 400 ``unknown_<thing>`` on requests outside the allowlists.
- 503 ``journal_unavailable`` on a structural sqlite3.Error inside
  ``_journal_select`` (S-067 — was previously a silent ``[]``).
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import logging
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from fastapi import APIRouter, HTTPException, Request, status

from src.runtime import telegram_settings as _telegram_settings
from src.runtime.exit_loop_health import (
    STATE_FILE_NAME as EXIT_LOOP_HEALTH_STATE_FILE,
)
from src.utils.paths import repo_root, runtime_logs_dir, trade_journal_db_path
from src.web.api._account_read_executor import (
    is_ib_account,
    run_account_read,
    run_account_read_parallel,
)
from src.web.runtime_status import _resolve_git_sha

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/diag", tags=["diag"])

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DB_PATH = Path(trade_journal_db_path())
# Every runtime-log reader resolves through runtime_logs_dir() so DATA_DIR /
# RUNTIME_LOGS_DIR overrides match the writers (heartbeat.py,
# signal_audit_logger.py, runtime_status.py). The 2026-05-11 silent
# freeze (trader wrote /data/bot-data/runtime_logs/heartbeat.txt while
# diag read /home/ubuntu/ict-trading-bot/runtime_logs/heartbeat.txt) is
# the canonical incident this PR (T2) closes.
_AUDIT_LOG = runtime_logs_dir() / "signal_audit.jsonl"
_BOT_LOG = _REPO_ROOT / "bot.log"
_HEARTBEAT = runtime_logs_dir() / "heartbeat.txt"
_STATUS_JSON = runtime_logs_dir() / "runtime_status.json"
_IB_STATE_JSON = runtime_logs_dir() / "ib_state.json"

class _JournalTable(NamedTuple):
    """How one allowlisted journal table is ORDERED and PAGED.

    ``order_expr`` — the chronological ordering expression (always DESC).

    ``unique_col`` — a column unique within the table. It is BOTH the
        deterministic tiebreaker appended to the ORDER BY (so a page boundary
        can never fall inside a tie) and the column whose first/last values
        are reported back as the range actually returned.

    ``stable_key`` — True when ``unique_col`` IS the ordering key: the sort
        key is then immutable and append-only, so OFFSET paging walks a fixed
        sequence. False when the table is ordered by a MUTABLE column — the
        tiebreaker still makes any SINGLE query a total order, but a row
        updated between two page reads genuinely MOVES, so a multi-page walk
        can skip or repeat it. That is a property of the data, not a defect to
        paper over: it is REPORTED as ``page_stability`` rather than smoothed
        away, because a caller paging ``order_packages`` to reconstruct a
        population needs to know its walk is not snapshot-consistent. Shipping
        ``offset`` without this distinction would have put a NEW silent
        wrongness inside the fix for a silent wrongness.
    """

    order_expr: str
    unique_col: str
    stable_key: bool


_JOURNAL_TABLES: dict[str, _JournalTable] = {
    # updated_at is MUTABLE and non-unique — see _JournalTable.stable_key.
    "order_packages": _JournalTable("datetime(updated_at)", "order_package_id", False),
    "trades": _JournalTable("id", "id", True),
    # 2026-05-29 — M13 AI-analyst tables. Before this, the insights cache
    # had NO read path on the /api/diag/* relay: the cache files
    # (runtime_logs/insights/*.json) aren't in _LOG_FILES, the generator
    # units weren't in _CANONICAL_UNITS, and /api/bot/insights/* lives
    # outside /api/diag/* so the relay can't reach it. A relay-only review
    # session (e.g. /performance-review's M13 cross-check) was therefore
    # blind to the analyst's output AND to whether the generator was even
    # alive. Exposing these two tables (both keyed by autoincrement id) lets
    # a session read the analyst's history + spend via journal?table=...
    # and confirm the generator is writing. Read-only, no secrets.
    "insights_history": _JournalTable("id", "id", True),
    # 2026-11-06 (SCOREBOARD-PNL-FIRST): hourly broker-read account balances (account_id, balance, api_ok, ts) -- the
    # start-of-window equity the scoreboard's % is computed on. Append-only by id; no credential or PII column.
    "balance_snapshots": _JournalTable("id", "id", True),
    "insights_usage": _JournalTable("id", "id", True),
}

# The EXACT set of query parameters /api/diag/journal understands. It is the
# single source for both the signature and the refusal below, so a parameter
# can never be added to one and silently dropped by the other — which is the
# whole defect this set exists to end (MI-298 / MI-301, 2026-09-17/18):
# FastAPI DISCARDS an undeclared query param without a word, so `offset=1000`
# was accepted and ignored and the caller got a confident, specific, WRONG
# population back.
_JOURNAL_QUERY_PARAMS = frozenset({"table", "limit", "offset", "envelope"})

_CANONICAL_UNITS: tuple[str, ...] = (
    # NB: the retired pre-rename trader unit "ict-bot.service" was removed here
    # (2026-06-28 full-system audit) — the live trader is ict-trader-live.service
    # (below). ict-bot.service has no deploy/ file and is not installed, so its
    # presence only made /api/diag/services perpetually report a not-found unit.
    # Do not re-add it.
    "ict-trader-live.service",
    "ict-web-api.service",
    # 2026-08-13 (BL-20260813-CADDY-HTTPS-TRANSPORT-UNDOCUMENTED-AND-UNWATCHED).
    # The HTTPS front for the Svelte SPA: ict-bot.duckdns.org ->
    # reverse_proxy localhost:8001 (deploy/caddy/Caddyfile, installed by
    # scripts/ops/install_caddy.sh). /ws/market streams WSS through it.
    #
    # THIS ENTRY IS HAND-MAINTAINED AND NO GUARD PROTECTS IT. Every other
    # unit here is cross-checked by scripts/check_diag_unit_allowlist.py,
    # but that guard globs deploy/*.service + deploy/*.timer and caddy
    # ships NO unit file of ours (it comes from the Caddy apt package), so
    # caddy.service is outside the guard's scan entirely -- it is neither
    # flagged as uncovered nor flagged as stale if this line is deleted.
    # That invisibility is exactly why it went unwatched: a Caddy outage
    # takes the SPA + WSS down; it used to leave Streamlit (which called the API
    # server-side over plain HTTP) stays green, so nothing else reports it.
    # Do not remove without giving the SPA transport another liveness
    # surface first.
    "caddy.service",
    # 2026-09-22 (E27). The OS sshd unit, here for ONE reason: the
    # `/health-review` skill lists `journalctl` for sshd/auth as a MANDATORY
    # breach-sweep source (§ "Security-breach check", source 5 — "VM host
    # signals (via the diag relay)"), and this allowlist is exact-match, so
    # that source has been UNSATISFIABLE on every day since the skill was
    # written. MEASURED 2026-09-22 against the running web-api:
    # journalctl?unit=ssh / ssh.service / sshd / sshd.service all returned
    # HTTP 400 `unknown_unit`, against a control of unit=ict-web-api.service
    # returning 200 with journal lines. There was no spelling that worked.
    #
    # ⚠️ THE NAME IS `ssh.service` AND THE ALIAS IS A TRAP. Measured on
    # ict-bot-arm (Ubuntu 22.04.5 LTS) via the vm-driver relay:
    #   systemctl list-unit-files 'ssh*' -> ssh.service enabled;
    #                                       sshd.service alias
    #   systemctl show ssh.service       -> Id=ssh.service,
    #                                       Names="ssh.service sshd.service"
    #   journalctl -u ssh.service  -n 3  -> 3 sshd lines
    #   journalctl -u sshd.service -n 3  -> "-- No entries --"
    # systemd resolves the alias for `show`/`is-active`; the JOURNAL MATCH
    # does NOT — `_SYSTEMD_UNIT` records the Id. So allowlisting the alias
    # would have returned HTTP 200 with `lines: []` and `available: true`
    # (rc=0, no stderr), i.e. a breach sweep that reports CLEAN having read
    # nothing. Do not "also add" sshd.service: a second spelling that
    # silently answers empty is worse than the 400 it replaces.
    #
    # ⚠️ PRIVACY COST, STATED AND ACCEPTED (operator decision, 2026-09-22).
    # sshd journal lines carry SOURCE IPs and USERNAMES, and everything
    # holding the diag bearer can now read them. A counts-only summariser and
    # dropping the skill's requirement were both offered and both declined.
    # This is a READ route over host logs — it adds no write route and returns
    # no secrets, so the closed diag-token rotation decision
    # (docs/reference/diag-access.md) is not reopened by it.
    #
    # NOT ours, so the same guard blind spot as caddy.service above: sshd
    # ships no deploy/*.service of ours, so scripts/check_diag_unit_allowlist.py
    # never scans it — this line is hand-maintained and nothing flags its
    # removal. It also now appears in /api/diag/services and /snapshot's
    # `services` list; that list REPORTS state, it does not assert it, and
    # nothing should read ssh.service's presence there as a deploy target.
    "ssh.service",
    "ict-telegram-bot.service",
    # NB: the retired daily-digest unit "ict-heartbeat.service" was removed here
    # (2026-07-26 full-system audit, WS-B). The daily operator digest was retired
    # 2026-07-08 (notification streamlining) — its timer is in _RETIRED_TIMERS in
    # scripts/install_systemd_units.sh and is never re-enabled, so the service is
    # dead/inactive on the VM. Keeping it in this allowlist only made
    # /api/diag/services perpetually report a retired-and-inactive unit as though
    # it were a monitored one. Superseded by ict-hourly-snapshot (below). Do not re-add.
    "ict-git-sync.service",
    "ict-git-sync.timer",
    # VM-OVERLAY-RESET-WINDOW (2026-12-03): ict-trainer-git-sync is installed on the LIVE VM too (not only the trainer, as
    # its old allowlist exemption claimed). Its 15-min `git checkout --force` rewrote the overlaid config files at
    # 18:45:27Z, and nobody could see it because its journal was not queryable here. On this VM it is now a no-op
    # ("VM config overlay present ... no fetch, no checkout"); queryable so that stays verifiable.
    "ict-trainer-git-sync.service",
    "ict-trainer-git-sync.timer",
    # 2026-05-11 — external liveness watchdog (PR #950). Both the
    # oneshot service and its driving timer need to be queryable so
    # the operator (and Claude sessions) can verify the dead-man
    # switch is firing on cadence and inspect its decisions.
    "ict-liveness-watchdog.service",
    "ict-liveness-watchdog.timer",
    # 2026-05-28 — IB Gateway auto-heal watchdog (BL-20260527-003). The
    # oneshot + its driving timer, queryable so a session can verify the
    # MES dead-man switch is enabled and firing on cadence (and read its
    # probe/restart decisions) — same rationale as the liveness-watchdog
    # pair above.
    "ict-ib-gateway-watchdog.service",
    "ict-ib-gateway-watchdog.timer",
    # Web-API self-heal watchdog. The oneshot + its driving timer, queryable
    # so a session can verify the ict-web-api.service dead-man switch is
    # enabled and firing on cadence (and read its probe/restart decisions) —
    # same rationale as the watchdog pairs above.
    "ict-web-api-watchdog.service",
    "ict-web-api-watchdog.timer",
    # 2026-06-17 — DB-integrity checker (dashboard-truth Phase 4). The hourly
    # oneshot + its driving timer, queryable so a session can verify the
    # "alert us when intake breaks" check is enabled and firing on cadence
    # (and tail its WARN/CRITICAL decisions) — same rationale as the watchdog
    # pairs above.
    "ict-db-integrity.service",
    "ict-db-integrity.timer",
    # 2026-05-29 — the Claude update-channel drainer (@claude_ict_comms_bot).
    # ⚠️ CORRECTED 2026-09-01: this said it is "the SOLE consumer of
    # runtime_logs/pending_claude_pings". That stopped being true on
    # 2026-06-22, when the drain was ALSO folded into ict-telegram-bot.service
    # (src/bot/telegram_query_bot.py) because this bridge was dead on the
    # Ampere VM. Two live drainers on one queue is what double-delivered a ping
    # on 2026-09-01 (BL-20260901-CLAUDE-PING-TWO-DRAINERS-ONE-QUEUE); the
    # trader-bot drain is now the grace-gated FAILOVER and this bridge is the
    # OWNER, which is a different claim from being the only consumer. It was
    # never queryable from the diag surface, so when the channel went silent
    # (operator received no pings) there was no read path to see whether the
    # bridge was active or what its send errors were. Adding it here makes
    # `/api/diag/services` report its state and `/api/diag/journalctl?unit=
    # ict-claude-bridge.service` tail its journal (the unit now logs to
    # journald — see deploy/ict-claude-bridge.service).
    "ict-claude-bridge.service",
    # 2026-09-02 — the DEDICATED Claude bot's polling half, which is what makes
    # a work-decision button ANSWERABLE rather than merely delivered (a tap on
    # an unpolled bot produces a callback_query nobody collects, with no error
    # anywhere). Registered in the SAME change that ships the unit, because the
    # failure this service exists to prevent is precisely a SILENT one: if it is
    # not running, prompts fall back to the trader bot and the only way to see
    # that from outside is `/api/diag/services` + this unit's journal, whose
    # startup banner names which token is polled and which prefixes are handled.
    # ⚠️ Despite the adjacent name, this is NOT ict-claude-bridge.service — that
    # one polls the PROP token.
    "ict-claude-decision-bot.service",
    # 2026-05-29 — M13 AI-analyst generator (fast tier every 15 min) + its
    # per-strategy slow tier (every 60 min) and their driving timers. These
    # are the SOLE writers of the insights cache + insights_history/usage
    # tables, but were never queryable from the diag surface — so when
    # /performance-review's M13 cross-check found the cache unreadable, there
    # was no read path to tell whether the generator was alive, stale, or
    # erroring. Adding them makes `/api/diag/services` report state and
    # `/api/diag/journalctl?unit=ict-insights-generator.service` tail the
    # generator log (cadence, budget skips, API errors).
    "ict-insights-generator.service",
    "ict-insights-generator.timer",
    "ict-insights-generator-strategies.service",
    "ict-insights-generator-strategies.timer",
    # 2026-06-13 — the hourly + daily reporter oneshots and their timers.
    # ict-hourly-snapshot is the SOLE writer of runtime_logs/balance_snapshots.json
    # (the dashboard + risk-gate account-balance view); ict-health-snapshot is the
    # SOLE writer of the artifacts/health/* cron snapshots. Both were invisible on
    # the diag surface, so when ict-hourly-snapshot's balance write silently diverged
    # to the repo path at the data-dir migration, the stall hid for ~3 weeks with no
    # read path to catch it (BL-20260611-M15-2). Making them queryable lets a session
    # verify the writer is firing on cadence and tail its journal for errors — same
    # rationale as the watchdog / bridge / insights pairs above.
    "ict-hourly-snapshot.service",
    "ict-hourly-snapshot.timer",
    # FIX-SA-12 (2026-09-29): pushes when the TRAINER root is >= 90% used, read
    # from the published mirror. Queryable so a session can confirm it is firing.
    "ict-trainer-disk-alarm.service",
    "ict-trainer-disk-alarm.timer",
    # SEC-DETECTORS D1 (2026-11-11): SSH login watch. Queryable so a session can
    # confirm it is firing and read what it counted.
    "ict-security-watch.service",
    "ict-security-watch.timer",
    # MANAGER-VM-DIRECT-OPS (2026-11-12): the direct ops channel's runner and
    # its queue watch. Queryable so a session can confirm the path unit is
    # watching and read the runner's journal when a job reads
    # runner_not_picking_up.
    "ict-ops-runner.service",
    "ict-ops-runner.path",
    # MI-83 (2026-09-02). The hourly work digest, moved off GitHub Actions
    # cron onto the VM's own clock: work-digest.yml declares `20 * * * *` and
    # fired 5 times in a day at :19/:10/:33/:47 over its complete run history.
    # Both halves are listed so /api/diag/services can answer "is the cadence
    # alive?" for the timer as well as the run.
    "ict-work-digest.service",
    "ict-work-digest.timer",
    # CONFIG-SOURCE-OF-TRUTH PR 2 (2026-12-05): the overlay-vs-main audit unit; queryable so a session can confirm the timer is on
    # and tail its one-line-per-tick journal without SSH.
    "ict-config-sync-audit.service",
    "ict-config-sync-audit.timer",
    # LTR-DATA-AT-OPEN build (ii) (2026-12-05): the daily LTR coverage + policy-cache job.
    "ict-ltr-option-grid.service",
    "ict-ltr-option-grid.timer",
    # WORK-SYSTEM (2026-10-04). The daily 05:30Z work-report GENERATOR (sends
    # nothing; the hourly digest above is the one Telegram carrier).
    "ict-work-report.service",
    "ict-work-report.timer",
    "ict-health-snapshot.service",
    "ict-health-snapshot.timer",
    # 2026-06-28 (full-system audit Workstream B) — two recurring trader-VM
    # timers that were installed + enabled by scripts/install_systemd_units.sh
    # but missing from the diag allowlist, so /api/diag/services + journalctl
    # could not report them. Both **live-verified enabled+active on the trader**
    # via the status-check enumeration added in #4942 (system-action #4946):
    #   - ict-devnull-guard: re-asserts /dev/null 0666 every 60s (the OCI agent
    #     resets it to 0444, which once wedged auto-deploy for ~16h). Timer
    #     active/waiting, service inactive/dead between fires (the normal
    #     oneshot+timer shape — same as ict-liveness-watchdog).
    #   - ict-shadow-log-rotate: daily rotation of shadow_predictions.jsonl. Its
    #     unit-file header still says "disabled by default", but the installer's
    #     enable-all-non-gateway-timers loop enables it on the trader — the probe
    #     confirmed timer active/enabled (field beats the stale comment).
    "ict-devnull-guard.service",
    "ict-devnull-guard.timer",
    "ict-shadow-log-rotate.service",
    "ict-shadow-log-rotate.timer",
    # 2026-07-26 (full-system audit Workstream B) — three recurring data-ingest
    # timers installed + enabled by scripts/install_systemd_units.sh (deploy/*.timer
    # glob) but missing from this allowlist, so /api/diag/services + journalctl
    # could not report them. Each exists *because* its store silently went empty
    # once, and each is precisely the "silently-skipped scheduled job" class the
    # "if you see something, say something" rule targets — invisible to diag +
    # health-review is how those stalls hid:
    #   - ict-exchange-fills-pull: populates runtime_state/exchange_fills.sqlite
    #     (backs /api/bot/pnl/exchange). Went empty once — BL-20260713.
    #   - ict-exchange-funding-pull: feeds the broker-truth funding/cost sweep —
    #     BL-20260719-FUNDING-NO-TIMER.
    #   - ict-mes-ibkr-pull: keeps the trainer MES base candle set fresh —
    #     BL-20260626-MES-BASE-STALE.
    # Both the oneshot service and its driving timer are queryable so a session
    # can verify the pull is firing on cadence and tail its journal — same
    # rationale as the watchdog / insights / snapshot pairs above.
    "ict-exchange-fills-pull.service",
    "ict-exchange-fills-pull.timer",
    # 2026-09-27 (FIX-CA-OPS2) — Alpaca fills, split off
    # ict-exchange-fills-pull.service so an Alpaca-side failure can never
    # skip the Bybit wallet ledger sharing that unit's ExecStart chain. Same
    # rationale as its Bybit sibling above: queryable so a session can verify
    # the pull is firing on cadence and tail its journal.
    "ict-alpaca-fills-pull.service",
    "ict-alpaca-fills-pull.timer",
    # 2026-11-01 (ML-ENTRY-GOLIVE-UNBLOCK) — the observe-only ML ENTRY decision shadow (every symbol, every 15m
    # close). Queryable so a session can verify it fires on cadence and tail its journal (each pass prints a summary
    # line with rows, read_state split and measured CPU).
    "ict-ml-decision-shadow.service",
    "ict-ml-decision-shadow.timer",
    # 2026-09-28 (W6-PROP-FEED) — the 5-min read-only breakout_1
    # account_status feed; queryable so its tick journal (redacted output,
    # trip/backoff lines) can be tailed without SSH.
    "ict-prop-feed.service",
    "ict-prop-feed.timer",
    # 2026-09-30 (TRADEIFY-WIRE) — the per-account feed INSTANCE for
    # tradeify_1 (template deploy/ict-prop-feed@.service, opt-in timer);
    # queryable so a session can confirm it is on and tail its journal.
    "ict-prop-feed@tradeify_1.service",
    "ict-prop-feed@tradeify_1.timer",
    # 2026-09-28 (PROP-EXEC) — the breakout_1 step-3 executor. Ships NOT
    # enabled (its timer is in deploy/opt-in/); queryable so a session can
    # confirm it is off, and tail its redacted cycle journal once enabled.
    "ict-prop-executor.service",
    "ict-prop-executor.timer",
    # 2026-10-03 (TRADEIFY-EXECUTOR) — the per-account executor INSTANCE for
    # tradeify_1 (template deploy/ict-prop-executor@.service, opt-in timer);
    # queryable so a session can confirm it is on/off and tail its cycle
    # journal (account, env_mode) without SSH.
    "ict-prop-executor@tradeify_1.service",
    "ict-prop-executor@tradeify_1.timer",
    # 2026-10-04 (VELOTRADE-WIRE) — the same two template instances for
    # velotrade_1, queryable before either is enabled so a session can
    # confirm they are off.
    "ict-prop-feed@velotrade_1.service",
    "ict-prop-feed@velotrade_1.timer",
    "ict-prop-executor@velotrade_1.service",
    "ict-prop-executor@velotrade_1.timer",
    "ict-exchange-funding-pull.service",
    "ict-exchange-funding-pull.timer",
    # 2026-10-18 (PHONE-EXEC-OBSERVABLE-1018) — daily purge of phone step
    # captures older than 7 days; queryable so a session can confirm the TTL
    # job fires and tail its one-line result.
    "ict-phone-capture-purge.service",
    "ict-phone-capture-purge.timer",
    "ict-mes-ibkr-pull.service",
    "ict-mes-ibkr-pull.timer",
    # 2026-07-31 (full-system audit P2.4) — the HOURLY IBKR executions pull
    # (feeds exchange_fills_ib.closed_pnl_from_fills, the IB broker-truth PnL
    # reader shipped 2026-07-30). Landed AFTER the 07-26 sweep above and was
    # immediately invisible to /api/diag/services — the THIRD recurrence of
    # the installed-but-unqueryable class, which is why this entry ships
    # together with scripts/check_diag_unit_allowlist.py: from now on a
    # deploy/ unit missing from this tuple (and not explicitly exempted
    # there with a reason) fails CI instead of waiting for the next audit.
    "ict-ib-executions-pull.service",
    "ict-ib-executions-pull.timer",
    # 2026-08-02 (R4 P1) — the daily research→results gate reporter. A oneshot
    # + its driving timer that write the observe-only per-leg measured-net
    # (totalPnlMeasured / pnlCoverage) verdict report under runtime_logs. It is
    # the SOLE writer of runtime_logs/research_results_gate/report-*.json (the
    # R4 evidence trail, design §6 P1) and enforces nothing. Queryable so a
    # session can confirm the reporter is firing on cadence and tail its
    # journal — same rationale as the snapshot / pull pairs above, and it ships
    # with the deploy/ units so check_diag_unit_allowlist.py stays green.
    "ict-research-results-gate.service",
    "ict-research-results-gate.timer",
    # 2026-11-05 (WSD-S2-IMPORTER-PARITY): the work-store shadow importer + parity, every
    # 5 min. Queryable so a session can confirm the 2-day parity clock is actually running
    # (journal + unit state); its report is GET /api/bot/work/parity.
    "ict-work-store-import.service",
    "ict-work-store-import.timer",
)

_ADVISORY_LOG = runtime_logs_dir() / "advisory_decisions.jsonl"
# STRUCTURE-EXITS-DEFAULT (2026-11-03): the live structure-exit move journal
# (src/runtime/structure_exit_live.py JOURNAL_NAME, phase proposed|venue). Written by
# ict-trader-live via runtime_logs_dir(), the same writer/resolver as _AUDIT_LOG, so
# the reader resolves it the same way. Read: log_file?name=structure_exit_moves.
_STRUCTURE_EXIT_MOVES_LOG = runtime_logs_dir() / "structure_exit_moves.jsonl"
_SHADOW_PRED_LOG = runtime_logs_dir() / "shadow_predictions.jsonl"
# One line per distinct (symbol, scored bar, served artifact) from src/runtime/forecast_live.py
# (PI-20261119-K7ZSW5Z7-0005): the window identity of each fc_* block the per-bar scorer served.
_FC_LIVE_SERVES_LOG = runtime_logs_dir() / "forecast_live_serves.jsonl"
_SHADOW_PRED_BACKFILL_LOG = runtime_logs_dir() / "shadow_predictions_backfill.jsonl"
_IBKR_MES_PULL_LOG = runtime_logs_dir() / "ibkr_mes_pull.jsonl"
_NEWS_DECISIONS_LOG = runtime_logs_dir() / "news_decisions.jsonl"
_CONVICTION_SIZING_LOG = runtime_logs_dir() / "conviction_sizing.jsonl"
_CONVICTION_ARBITRATION_LOG = runtime_logs_dir() / "conviction_arbitration.jsonl"
_EXIT_LADDER_SOAK_LOG = runtime_logs_dir() / "exit_ladder_soak.jsonl"
_FC_GEOMETRY_SOAK_LOG = runtime_logs_dir() / "fc_geometry_soak.jsonl"
_EXIT_LEVER_SOAK_LOG = runtime_logs_dir() / "exit_lever_soak.jsonl"
_VOL_TRAIL_SHADOW_LOG = runtime_logs_dir() / "vol_trail_shadow.jsonl"
_ML_DECISION_SHADOW_LOG = runtime_logs_dir() / "ml_decision_shadow.jsonl"
# ML-REAL-MONEY-OVERLAY shadow scoring (src/runtime/overlay_shadow.py): one row per account per scored
# package, annotate-only. Allowlisted in the SAME PR as its writer (the read-surface defect class above).
_OVERLAY_SHADOW_LOG = runtime_logs_dir() / "overlay_shadow.jsonl"
# One row per APPLIED reduce (src/runtime/overlay_shadow._record_overlay_applied), same PR as its writer.
_OVERLAY_APPLIED_LOG = runtime_logs_dir() / "overlay_applied.jsonl"
_TARGET_EXTENSION_SOAK_LOG = runtime_logs_dir() / "target_extension_soak.jsonl"
# The protection RE-ASSERT soak (2026-08-23). At the default `annotate` mode
# this is the exact row list to review before flipping PROTECTION_REASSERT_MODE
# to `apply` — and without an allowlist entry it would be written and
# unreadable on the one surface a relay-bound session can reach, which is the
# defect #8778 shipped with `exit_loop_health`.
_PROTECTION_REASSERT_SOAK_LOG = runtime_logs_dir() / "protection_reassert_soak.jsonl"
# ALPACA-PARTIAL-TP-STOP-GAP: every step of replacing our own partially filled Alpaca target
# (detect -> cancel -> post_cancel_read -> oco | fallback_stop), with the order ids
# (src.runtime.order_monitor._alpaca_partial_tp_log_path).
_ALPACA_PARTIAL_TP_LOG = runtime_logs_dir() / "alpaca_partial_tp_replace.jsonl"
_STRAY_OCA_SOAK_LOG = runtime_logs_dir() / "stray_oca_soak.jsonl"
# MI-150 — the ict_scalp exit-head consumer's staged soak. Allowlisted in the
# SAME commit that ships the writer: an env-gated path whose only observation
# surface cannot be read is BL-20260813-ENV-VARS-SHIP-WITHOUT-A-READ-SURFACE,
# and the one thing a reader most needs from this file today is the
# `decision_state: not_scored` rows that prove the tf guard is refusing.
_ICT_SCALP_EXIT_HEAD_SOAK_LOG = (
    runtime_logs_dir() / "ict_scalp_exit_head_soak.jsonl")
#: The staged Bybit graded-book coverage basis (2026-09-02). Allowlisted in the
#: SAME commit as its writer, deliberately: CLAUDE.md tells a Tier-2 reviewer to
#: read `verdicts_differ` here before widening BYBIT_GRADED_COVERAGE_ACCOUNTS
#: beyond bybit_1, and a soak a reviewer is told to read and cannot reach is the
#: BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE shape
#: (and, for a gate specifically, the stray-OCA row filed the same day:
#: BL-20260831-STRAY-OCA-SWEEP-ANNOTATE-COMPUTES-A-VERDICT-AND-DISCARDS-IT).
_BYBIT_COVERAGE_SOAK_LOG = runtime_logs_dir() / "bybit_coverage_soak.jsonl"
#: MI-222 — the position-read three-state soak. Allowlisted in the SAME commit
#: as its writer (`clients.py::_record_position_read_observation`), because a
#: soak that is written and cannot be read is the
#: BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE shape
#: — and, one level worse here, this file is the ONLY evidence that could ever
#: justify the Tier-3 behaviour change the operator deliberately held back. Its
#: own OPEN-ITEMS row (OI-20260909-POSITION-READ-STATE-SOAK-…) names this route
#: in `clears_when`, so without the entry that row is unfollowable by
#: construction.
_POSITION_READ_STATE_SOAK_LOG = runtime_logs_dir() / "position_read_state_soak.jsonl"
_ALLOCATOR_SOAK_LOG = runtime_logs_dir() / "allocator_soak.jsonl"
#: Lane P/P3 — per-account arbitration fan-out soak. Allowlisted in the SAME
#: commit as its writer: a soak that is written and cannot be read is the
#: BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE shape,
#: and this one is the sole evidence for a Tier-3 routing decision.
_ARBITRATION_FANOUT_SOAK_LOG = runtime_logs_dir() / "arbitration_fanout_soak.jsonl"
_PAIRS_SOAK_LOG = runtime_logs_dir() / "pairs_soak.jsonl"
_EXPOSURE_SOAK_LOG = runtime_logs_dir() / "exposure_soak.jsonl"
_INVARIANT_VIOLATIONS_LOG = runtime_logs_dir() / "invariant_violations.jsonl"
_CLOSED_FLAT_COVERAGE_LOG = runtime_logs_dir() / "closed_flat_coverage.jsonl"
# Two observe-only soaks that shipped a writer and no reader, found 2026-08-31
# by deriving the expected set from the SOAK_LOG_NAME constants rather than
# enumerating it (2 of 10 were unreachable). A soak exists to be READ before
# a mode is flipped, so an unreadable one is the feature ABSENT, not degraded.
_CONFLICT_TAXONOMY_SOAK_LOG = runtime_logs_dir() / "conflict_taxonomy_soak.jsonl"
_MACRO_THESIS_SOAK_LOG = runtime_logs_dir() / "macro_thesis_soak.jsonl"
_NETTING_ATTRIBUTION_SOAK_LOG = (
    runtime_logs_dir() / "netting_attribution_soak.jsonl"
)
# The git sha this PROCESS was loaded from, captured ONCE at import.
#
# BL-20260823-DIAG-VERSION-REPORTS-DISK-SHA-NOT-RUNNING-CODE. `_resolve_git_sha`
# shells `git rev-parse --short HEAD` against the working tree at CALL time, so
# calling it per-request reports what is on DISK -- which a `git pull` advances
# without restarting anything. `/api/diag/version` existed specifically to
# assert "a post-deploy restart actually rolled the running code forward", and
# reading disk is the one thing that cannot answer that: it reports the new sha
# while the old code serves, which IS the 2026-05-09 24h-stale-code state the
# endpoint was built to catch.
#
# Worse, the assertion in scripts/deploy_pull_restart.sh compared this value to
# its own `git rev-parse --short HEAD` over the SAME tree -- X == X, a check
# that could not fail whether or not the service restarted.
#
# Measured 2026-08-23: /api/diag/version reported `fced7279` while the same
# process returned HTTP 400 for an allowlist entry that exists in `fced7279`
# (control: a name allowlisted earlier returned 200). Disk had moved; the
# process had not.
#
# Captured at import so it names the code actually loaded. Resolving it here
# costs one `git rev-parse` per process start, not one per request.
_RUNNING_GIT_SHA: str = _resolve_git_sha()

_ORPHAN_EVENTS_LOG = runtime_logs_dir() / "orphan_events.jsonl"
# Exit-loop liveness state (M20 decouple, #8778). NOT a .jsonl — a single
# small JSON object rewritten atomically by exit_loop_health.write_state_file.
_EXIT_LOOP_HEALTH_STATE = runtime_logs_dir() / EXIT_LOOP_HEALTH_STATE_FILE
# Exit-path leg-coverage latch (2026-08-18). Also a single small JSON object,
# not a soak log: one entry per order package whose open legs the monitor
# cannot reach.
_PACKAGE_LEG_COVERAGE_STATE = (
    runtime_logs_dir() / "package_leg_coverage_state.json"
)
_EXIT_INTERVAL_SOAK_LOG = runtime_logs_dir() / "exit_interval_soak.jsonl"
_CASH_SETTLEMENT_SOAK_LOG = runtime_logs_dir() / "cash_settlement_soak.jsonl"
_WORK_DECISION_TRANSIT_LOG = runtime_logs_dir() / "work_decision_transit.jsonl"
_WORK_DECISION_PROMPTED_STATE = runtime_logs_dir() / "work_decision_prompted.json"
# MI-109 (b). The decision sweep's PER-RUN stats, on a durable surface.
# Written by telegram_decisions.write_sweep_receipt from the same process that
# writes the prompted marker above (ict-telegram-bot.service, which carries the
# data-dir drop-in), so it resolves through runtime_logs_dir() exactly as its
# sibling does — the writer/reader path split of BL-20260611-M15-2 is avoided
# by matching the writer, not by picking a helper.
_WORK_DECISION_SWEEP_RECEIPT = (
    runtime_logs_dir() / "work_decision_sweep_receipt.json"
)
_PROP_TICKET_RISK_SOAK_LOG = (
    runtime_logs_dir() / "prop_ticket_risk_soak.jsonl"
)

# CADENCE + ALERT-LATCH STATE (2026-08-25,
# BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE).
# Every one of these decides whether an operator gets pinged, or how long a
# safety input is allowed to age, and NONE of them was readable. The failure is
# always the same: "the mechanism stopped firing" and "the mechanism fired and
# the condition simply persists" are indistinguishable from outside, so a
# broken cadence looks exactly like a quiet one.
_DAILY_DD_SWITCH_STATE = runtime_logs_dir() / "daily_dd_switch_state.json"
_EXIT_LOOP_HEALTH_ALERT_STATE = (
    runtime_logs_dir() / "exit_loop_health_alert_state.json"
)
_PROP_MONITOR_PULSE_STATE = runtime_logs_dir() / "prop_monitor_pulse.json"
_PROP_SL_TP_ALERT_STATE = runtime_logs_dir() / "prop_sl_tp_alert.json"
_PROP_STATUS_REQUEST_STATE = runtime_logs_dir() / "prop_status_request.json"

# The Claude/operator ping DELIVERY ledger (2026-09-02). One sha256 per
# docs/claude/pending-pings.jsonl line that scripts/notify_on_pull.py has
# successfully enqueued; the drain skips any line whose hash is already here,
# which is what stops old rows re-firing on every subsequent pull.
#
# ⚠️ ANCHORED TO repo_root(), NOT runtime_logs_dir() — deliberately, and the
# difference is the whole point of the entry.
#
# `notify_on_pull.py` hardcodes its own `REPO_ROOT / "runtime_logs"` and never
# calls the path helpers, so it writes to
# /home/ubuntu/ict-trading-bot/runtime_logs/. It runs from
# ict-git-sync.service, which carries no data-dir drop-in. This reader lives in
# ict-web-api.service, which DOES carry deploy/dropins/data-dir.conf, so
# runtime_logs_dir() here resolves to /data/bot-data/runtime_logs (verified
# live: log_file?name=exit_loop_health reports that prefix). Resolving this
# entry through the helper would therefore point the read surface at a path
# NOTHING WRITES, and it would report an eternally-absent file — the
# writer/reader path split that hid the ict-hourly-snapshot balance stall for
# ~3 weeks (BL-20260611-M15-2). The reader must name the writer's real path.
_PENDING_PINGS_DELIVERED = (
    Path(repo_root()) / "runtime_logs" / "pending_pings_delivered.txt"
)

# MI-83. The hourly work-digest receipt — what the VM-side carrier last did,
# stamped on EVERY outcome (`sent` / `skipped_hour_latch` / `window_unresolved`
# / `enqueue_failed` / `dry_run`), because a receipt written only on success
# cannot tell a DEAD timer from a FAILING run.
#
# ⚠️ ANCHORED TO repo_root() FOR THE SAME REASON AS THE ENTRY ABOVE.
# ict-work-digest.service deliberately carries no data-dir drop-in, so its
# writer resolves runtime_logs/ under the repo. Resolving this reader through
# runtime_logs_dir() would point it at /data/bot-data/runtime_logs, which
# NOTHING writes — an eternally-absent file, which is the writer/reader split
# that hid the ict-hourly-snapshot balance stall for ~3 weeks
# (BL-20260611-M15-2).
_WORK_DIGEST_RECEIPT = (
    Path(repo_root()) / "runtime_logs" / "work_digest_receipt.json"
)

# TELEGRAM-CHANNELS-3 (2026-10-11, item 6). The stored Telegram notification
# settings (mutes, per-update cadence, last_sent, updated_at/updated_by). On
# 2026-10-11 the MANAGER update moved from hourly to 4h and nobody could read
# WHO changed it: the file is not otherwise reachable from a session. Holds no
# secrets -- kind names, cadence choices and timestamps. Resolved through the
# store's own path function so reader and writer cannot split.
_TELEGRAM_SETTINGS = _telegram_settings._path()

# WORK-SYSTEM (2026-10-04). The attention pass's receipt — stamped on every
# pass. The pass rides ict-work-digest (no unit of its own), so it is anchored
# to repo_root() for the same reason as the entry above.
_ATTENTION_WATCH_RECEIPT = (
    Path(repo_root()) / "runtime_logs" / "attention_watch_receipt.json"
)

# UNBLOCK-WATCH (2026-11-12). The blocked-item evaluator's receipt: counts per status, alerts planned/appended.
# Rides ict-work-digest (scripts/ops/unblock_watch.py::tick), anchored to repo_root() like the attention receipt.
_UNBLOCK_WATCH_RECEIPT = Path(repo_root()) / "runtime_logs" / "unblock_watch_receipt.json"

# LTR-1B B2b (2026-10-26). The live trader's in-process ltr-wake poster's
# receipt: posted / could_not_post (+ http_code) / already_posted / nothing_due
# / due_could_not_look, so "did not post" and "could not post" are readable
# apart. Holds no credential. Same anchor as the writer
# (src.runtime.live_review_wake_post.receipt_path).
_LTR_WAKE_POST_RECEIPT = (
    Path(repo_root()) / "runtime_logs" / "ltr_wake_post_receipt.json"
)

# DESK-6B (2026-10-26). The live trader's desk packet+wake producer's receipt (builds the packet,
# lands it, posts the wake): posted / already_recorded / awaiting_wake / wake_missing /
# could_not_build / could_not_commit / could_not_post / could_not_look (+ reason). Holds no credential. Same
# anchor as the writer (src.runtime.desk_packet_wake.receipt_path).
_DESK_WAKE_POST_RECEIPT = (
    Path(repo_root()) / "runtime_logs" / "desk_wake_post_receipt.json"
)

# DESK-SHORT-HOLD-LANE (2026-10-27). The live trader's short-hold trigger + 5-min packet producer's receipt:
# idle / tracking (per-package wake_posted / packet_landed / closed_posted / could_not_*) / could_not_look. Holds
# no credential. Same anchor as the writer (src.runtime.short_hold_wake._log_dir).
_SHORT_HOLD_WAKE_RECEIPT = Path(repo_root()) / "runtime_logs" / "short_hold_wake_receipt.json"

# DESK-SHORT-HOLD-LANE item 2 (2026-10-27). The live trader's desk EVENT TRIGGER receipt (quiet / limited / posted /
# could_not_build / could_not_commit / could_not_post / could_not_look, + the cost line) and its label log (every
# firing and its disposition). Hold no credential. Same anchors as the writer (src.runtime.desk_event_trigger).
_DESK_TRIGGER_RECEIPT = Path(repo_root()) / "runtime_logs" / "desk_trigger_receipt.json"
_DESK_TRIGGER_LABELS = Path(repo_root()) / "runtime_logs" / "desk" / "trigger_labels.jsonl"
# DESK-EXPANSION-BUILD (2026-12-02): the desk AREAS' receipt (each area's state, the day's wake count beside the Q5
# measuring stick). Same anchor as the writer (src.runtime.desk_event_trigger.area_receipt_path). Area labels share
# desk_trigger_labels (each line names its `area`).
_DESK_AREA_TRIGGER_RECEIPT = Path(repo_root()) / "runtime_logs" / "desk_area_trigger_receipt.json"

# LTR C1 (2026-10-26). The live trader's rows-branch watcher: one line per new
# live-review/rows row (verdict, per-account venue_after, latencies) and the
# last pass's status (fetched / could_not_fetch / could_not_read). Same anchor
# as the writer (src.runtime.live_review_rows_watch.log_dir).
_LTR_ROWS_WATCH_LOG = Path(repo_root()) / "runtime_logs" / "live_review" / "rows_watch.jsonl"
_LTR_ROWS_WATCH_STATUS = Path(repo_root()) / "runtime_logs" / "live_review" / "rows_watch_status.json"
_LTR_VENUE_CONFIRMATIONS = Path(repo_root()) / "runtime_logs" / "live_review" / "venue_confirmations.jsonl"
_LTR_VENUE_CONFIRM_STATE = Path(repo_root()) / "runtime_logs" / "live_review" / "venue_confirm_state.json"
# DESK-4-INTAKE (2026-10-26): the desk intake's one line per new desk/decisions
# row (dispatched / refused / not_dispatchable / accepted / expired), its last
# pass, and the watcher's desk/decisions fetch state. Same anchors as the
# writers (scripts/ops/desk_intake.py::log_dir, live_review_rows_watch.log_dir).
_DESK_INTAKE_LOG = Path(repo_root()) / "runtime_logs" / "desk" / "intake.jsonl"
_DESK_INTAKE_STATUS = Path(repo_root()) / "runtime_logs" / "desk" / "intake_status.json"
_DESK_INTAKE_MACRO_STATUS = Path(repo_root()) / "runtime_logs" / "desk" / "intake_macro_status.json"
_DESK_WATCH_STATUS = Path(repo_root()) / "runtime_logs" / "live_review" / "desk_watch_status.json"
# TRADE-ACTION-FAST-PATH (2026-10-29): one receipt line per operator/manager-directed trade action (verdict,
# per-account executor result + venue read-back, latencies), the last directed pass, and the watcher's
# directed/actions fetch state. Same anchors as the writers (scripts/ops/directed_action.py::log_dir,
# src.runtime.live_review_rows_watch.directed_log_dir).
_DIRECTED_ACTIONS_LOG = Path(repo_root()) / "runtime_logs" / "directed_actions" / "receipts.jsonl"
_DIRECTED_ACTIONS_STATUS = Path(repo_root()) / "runtime_logs" / "directed_actions" / "pass_status.json"
_DIRECTED_ACTIONS_WATCH_STATUS = Path(repo_root()) / "runtime_logs" / "directed_actions" / "watch_status.json"
# TRADE-ACTION-DIRECT-PATH phase 1: every Telegram Approve/Reject ask and decision.
_TRADE_APPROVALS_LOG = Path(repo_root()) / "runtime_logs" / "trade_approvals" / "journal.jsonl"
_TRADE_APPROVALS_PENDING = Path(repo_root()) / "runtime_logs" / "trade_approvals" / "pending.json"
# DESK-PAPER-ACCOUNTS (2026-10-27): the claude_desk leg's own ledger -- one line per accepted proposal that ended
# without a package (expired_unfilled, e.g. waiting on a closed ETF/CME market; a refused bracket). Written by
# src/units/strategies/claude_desk.py::record (ledger_path()).
_DESK_LEG_LEDGER = Path(repo_root()) / "runtime_logs" / "desk" / "desk_leg.jsonl"
_DESK_LIMIT_WAITING = Path(repo_root()) / "runtime_logs" / "desk" / "limit_waiting.json"   # MACRO-LIMIT-WAIT-VISIBILITY
# E4-DEMO-LEG (2026-10-30): the live open-interest feed's per-symbol status (newest row, age, span,
# read_state fresh/stale/could_not_look; graded by scripts/ops/oi_feed_freshness.py) and the E4 leg's
# one line per decided (symbol, 1h cutoff). Same anchor as the writers (src/runtime/oi_feed.py::store_dir,
# strategy_signal_builders.e4_oi_shock_1h_signal_builder).
_OI_FEED_STATUS = Path(repo_root()) / "runtime_logs" / "oi_feed" / "status.json"
_E4_DECISIONS_LOG = Path(repo_root()) / "runtime_logs" / "oi_feed" / "e4_decisions.jsonl"
# LTR first-proof pings (operator 2026-10-26): which stages are proven / seeded,
# when, the latency from the previous stage. Same anchor as the writer
# (src.runtime.ltr_first_proof.state_path).
_LTR_FIRST_PROOF = Path(repo_root()) / "runtime_logs" / "ltr_first_proof.json"
# LTR-PRACTICE-REDESIGN (2026-10-28): every pre-screen evaluation (flagged or not),
# one line per package per closed bar, for per-trigger grading. Same anchor as the
# writer (src.runtime.live_review_wake_post.prescreen_log_path).
_LTR_PRESCREEN_LOG = Path(repo_root()) / "runtime_logs" / "live_review" / "prescreen.jsonl"
# TRADE-ACTION-DIRECT-PATH phase 3: every live-review routine fire (fired / rate_limited / could_not_fire /
# rate_limited_backoff), with the session id and due -> fire latency. Same anchor as the writer
# (src.runtime.live_review_routine_fire.fires_log_path). Carries no part of the token.
_LTR_FIRES_LOG = Path(repo_root()) / "runtime_logs" / "live_review" / "fires.jsonl"

# TRAIL-OBSERVABILITY (2026-10-07, PI-20261006-KX6ZKFNA-0003). The prop trail's
# former pause latch (`modify_rollout.json`; retired by NO-HALT 2026-10-09, so
# present only if old code wrote it -- the next trail pass moves it aside), its
# last armed step's NON-blocking record (`modify_rollout_last.json`) and the
# per-ticket replay state (`trail_state.json`: fail_streak / next_try_at /
# red_flagged per ticket) live in the executor's state dir on the VM, outside
# runtime_logs/, so a relay-bound session could not otherwise read them. The path mirrors
# the WRITER's resolver (scripts/prop/prop_executor_tick.py::default_state_dir
# and scripts/ops/prop_executor_tick.sh): breakout_1 keeps `<base>/executor`,
# every other account is `<base>/accounts/<account>/executor`. Contents carry no
# secret: the latch is {state, at, symbol, side, from_sl, to_sl, quote | why |
# sl} (why is _mask_public_text-masked) and the state is per-ticket flags.
def _prop_executor_state_dir(account: str) -> Path:
    base = Path(os.environ.get("PROP_BROWSER_BASE")
                or Path.home() / ".cache" / "metis-prop-browser")
    if account == "breakout_1":
        return base / "executor"
    return base / "accounts" / account / "executor"


_LOG_FILES: dict[str, Path] = {
    "audit": _AUDIT_LOG,
    # STRUCTURE-EXITS-DEFAULT closing observation: first phase=venue outcome=applied row per venue.
    "structure_exit_moves": _STRUCTURE_EXIT_MOVES_LOG,
    # MI-83. "Has the hourly digest actually fired?" — answerable by READING,
    # not by trusting an `OnCalendar=` line. This repo has measured that a
    # declared cadence is not a run.
    "work_digest_receipt": _WORK_DIGEST_RECEIPT,
    "telegram_settings": _TELEGRAM_SETTINGS,
    # WORK-SYSTEM. "Did the attention watch run, and what did it send?"
    "attention_watch_receipt": _ATTENTION_WATCH_RECEIPT,
    # UNBLOCK-WATCH: did the evaluator run, what cleared, what did it alert.
    "unblock_watch_receipt": _UNBLOCK_WATCH_RECEIPT,
    # LTR-1B B2b: did the VM post the ltr-wake comment, and if not, why.
    "ltr_wake_post_receipt": _LTR_WAKE_POST_RECEIPT,
    # DESK-6B: did the packet landing post the desk-wake, and if not, why.
    "desk_wake_post_receipt": _DESK_WAKE_POST_RECEIPT,
    "short_hold_wake_receipt": _SHORT_HOLD_WAKE_RECEIPT,
    "desk_trigger_receipt": _DESK_TRIGGER_RECEIPT,
    "desk_trigger_labels": _DESK_TRIGGER_LABELS,
    "desk_area_trigger_receipt": _DESK_AREA_TRIGGER_RECEIPT,
    # LTR C1: did the VM apply a rows-branch row, with what verdict and latency.
    "live_review_rows_watch": _LTR_ROWS_WATCH_LOG,
    "ltr_prescreen": _LTR_PRESCREEN_LOG,
    "live_review_fires": _LTR_FIRES_LOG,
    "live_review_rows_watch_status": _LTR_ROWS_WATCH_STATUS,
    # LTR-PROP-RECEIPT-CONFIRM-WRITEBACK: how each venue_unconfirmed (prop-VM / phone) apply resolved, and what is flagged.
    "live_review_venue_confirmations": _LTR_VENUE_CONFIRMATIONS,
    "live_review_venue_confirm_state": _LTR_VENUE_CONFIRM_STATE,
    # DESK-4-INTAKE: what happened to each desk decision row on the VM, and why.
    "desk_intake": _DESK_INTAKE_LOG,
    "desk_intake_status": _DESK_INTAKE_STATUS,
    "desk_intake_macro_status": _DESK_INTAKE_MACRO_STATUS,   # MACRO-APPROVE-RELEASE-MEMORY: the macro pass status incl. the released-symbol memory
    "desk_watch_status": _DESK_WATCH_STATUS,
    # TRADE-ACTION-FAST-PATH: what happened to each directed trade action on the VM, and how fast.
    "directed_actions": _DIRECTED_ACTIONS_LOG,
    "directed_actions_status": _DIRECTED_ACTIONS_STATUS,
    "directed_actions_watch_status": _DIRECTED_ACTIONS_WATCH_STATUS,
    "trade_approvals": _TRADE_APPROVALS_LOG,
    "trade_approvals_pending": _TRADE_APPROVALS_PENDING,
    "desk_leg": _DESK_LEG_LEDGER,
    "desk_limit_waiting": _DESK_LIMIT_WAITING,
    "oi_feed_status": _OI_FEED_STATUS,
    "e4_decisions": _E4_DECISIONS_LOG,
    "ltr_first_proof": _LTR_FIRST_PROOF,
    "status": _STATUS_JSON,
    "heartbeat": _HEARTBEAT,
    "bot_log": _BOT_LOG,
    # M11 S10: ML advisory-score audit log. Written by
    # Coordinator.log_advisory_scores() when advisory-stage models are active.
    # Empty/absent when no advisory models are wired (expected for most installs).
    "advisory_decisions": _ADVISORY_LOG,
    # WS7 shadow-prediction audit log. Written by with_shadow_preds() on every
    # actionable signal once a shadow-stage model is auto-wired (the default).
    # Exposing the tail here lets a layer-2 health review confirm models are
    # actually logging in real time — the operator's "shadow-or-live, and a
    # non-logging model is a critical error" directive (2026-05-21). Absent
    # only if no shadow predictions have ever been written.
    "shadow_predictions": _SHADOW_PRED_LOG,
    "shadow_predictions_backfill": _SHADOW_PRED_BACKFILL_LOG,
    # Progress log for the operator-gated MES IBKR historical pull
    # (scripts/ops/pull_mes_ibkr_history.sh, run via the pull-mes-ibkr-history
    # system-action). Detached + paced, so this tail is how a session monitors
    # it. Absent until the pull has been run at least once.
    "ibkr_mes_pull": _IBKR_MES_PULL_LOG,
    # M9 news layer soak log. One JSON line per actionable signal the news
    # layer evaluated (decision/adjustment/veto/query/symbol), written by
    # src.news.news_audit only while the layer is active. The LOG is observe-only,
    # but it is NOT the case that the veto can't yet gate live money: when the
    # source is active the veto (pipeline.py) gates a live trade by default
    # (NEWS_VETO_ENABLED default-on; CLAUDE.md "selecting rss is the deliberate
    # activation"). The observe-until-opt-in half is the influence SIZING
    # (NEWS_INFLUENCE_MODE, default off), not the veto.
    # Absent until the news layer is active (NEWS_SOURCE=rss, or newsapi + NEWS_API_KEY).
    "news_decisions": _NEWS_DECISIONS_LOG,
    # Unified-confidence soak logs (observe-only, no order influence). Exposing
    # the tail here is how a session VERIFIES the conviction soak is actually
    # accruing evidence on the live VM before P4/P5 graduate it to driving
    # money. ``conviction_sizing`` (P2, #3796): one line per order — the would-be
    # conviction size vs the RiskManager qty. ``conviction_arbitration`` (P3,
    # #3810): one line per multi-intent aggregation — the would-be conviction
    # winner/target vs the actual priority/max-qty pick. Both written by the
    # observe-only annotators; neither ever changes an order. Absent until the
    # respective code path first runs (sizing: every order; arbitration: only
    # when ≥2 conviction-bearing intents compete on a symbol).
    "conviction_sizing": _CONVICTION_SIZING_LOG,
    "conviction_arbitration": _CONVICTION_ARBITRATION_LOG,
    # Exit-ladder soak (P3, dynamic-take-profit consistency): one line per
    # executed order (venue=api live broker order / venue=prop manual ticket) —
    # the materialized laddered exit that WOULD be used vs the single SL/TP
    # bracket actually placed. Observe-only; never changes an exit. Tail it to
    # verify the soak is accruing before P4 graduates the ladder to the real
    # exit. Absent until the first live opening order runs.
    "exit_ladder_soak": _EXIT_LADDER_SOAK_LOG,
    # fc-geometry soak (M19 D1): one line per live opening order — the SL/TP
    # actually placed next to the decision-time quantile-forecast snapshot
    # (forecast_live's fc_* row). Observe-only; never changes an exit. The
    # fc-scaled counterfactual + censored-aware outcome resolution live
    # trainer-side (scripts/ml/fc_geometry_resolve.py). Tail it to verify the
    # soak is accruing + its fc coverage. Absent until the first live opening
    # order runs post-deploy. Also surfaced at /api/bot/fc-geometry/soak.
    "fc_geometry_soak": _FC_GEOMETRY_SOAK_LOG,
    # Live fc_* serve log (PI-20261119-K7ZSW5Z7-0005, observe-only): per (symbol, scored bar, artifact) the
    # served forecast's as_of_ts, lag_bars and window_closes_sha256, so a live-vs-offline diff can join a
    # shadow-log row to the producer's publish history. Absent until the first bar-checked serve post-deploy.
    "forecast_live_serves": _FC_LIVE_SERVES_LOG,
    # M20 exit-lever annotate soak (observe-only): "the stale-stop would have
    # exited here" rows written by trend_donchian._stale_stop_verdict while a
    # strategy has NOT declared stale_exit_bars in YAML. The pre-declare
    # evidence trail for the Tier-3 stale-stop rollout (memo:
    # docs/research/M20-exit-refinement-2026-07-12.md § 5). Absent until the
    # first would-fire trade.
    "exit_lever_soak": _EXIT_LEVER_SOAK_LOG,
    "vol_trail_shadow": _VOL_TRAIL_SHADOW_LOG,
    # ML ENTRY decision shadow (operator 2026-11-01 ~22:30Z): every Bybit-listed reference symbol scored under
    # ml_entry v1 + ml_entry_v2 at EVERY 15m close (tf_offset 0m = the 1h close; 15m/30m/45m = trailing 1h bars
    # ending there), with the decision it WOULD take, trading_bar, read_state. Observe-only, its own oneshot process
    # (ict-ml-decision-shadow.timer); ~10k rows/day. Grep a bar_close prefix for a window; /log_aggregate for counts.
    "ml_decision_shadow": _ML_DECISION_SHADOW_LOG,
    "overlay_shadow": _OVERLAY_SHADOW_LOG,
    "overlay_applied": _OVERLAY_APPLIED_LOG,
    "target_extension_soak": _TARGET_EXTENSION_SOAK_LOG,
    "protection_reassert_soak": _PROTECTION_REASSERT_SOAK_LOG,
    "alpaca_partial_tp_replace": _ALPACA_PARTIAL_TP_LOG,
    "stray_oca_soak": _STRAY_OCA_SOAK_LOG,
    "ict_scalp_exit_head_soak": _ICT_SCALP_EXIT_HEAD_SOAK_LOG,
    "bybit_coverage_soak": _BYBIT_COVERAGE_SOAK_LOG,
    "position_read_state_soak": _POSITION_READ_STATE_SOAK_LOG,
    # Allocator soak (M18 P0c, portfolio capital allocator): one line per tick
    # with ≥2 actionable candidates — what a capital allocator WOULD pick (the
    # top-ranked candidate of the full opportunity set) vs what the aggregator
    # actually routed, + the regret between them. Observe-only; routing is
    # unchanged. Tail it to verify the soak is accruing regret evidence before
    # M18 P2+ graduates the allocator to actually select the subset. Absent until
    # the first multi-candidate tick runs.
    "allocator_soak": _ALLOCATOR_SOAK_LOG,
    "arbitration_fanout_soak": _ARBITRATION_FANOUT_SOAK_LOG,
    # M22 D2 market-neutral pairs sleeve soak — per-pair spread/z decision +
    # placement/close outcome (also surfaced publicly at /api/bot/pairs/soak).
    "pairs_soak": _PAIRS_SOAK_LOG,
    # Gross-exposure observation soak (also public at /api/bot/exposure/soak).
    "exposure_soak": _EXPOSURE_SOAK_LOG,
    # AUDIT F-13 (2026-09-09), operator-approved Tier-2 the same day. The
    # closed->exchange-flat invariant is the ONE mechanism that can
    # independently contradict "this trade is closed", and its OUTPUT was
    # readable from no surface a session or the operator has: an allowlist scan
    # found 57 names against 23 runtime_logs/*.jsonl writers in src/, leaving 6
    # unreadable -- and of those, 4 had an alternate surface and
    # `invariant_violations` had NONE. Its only mention outside src/runtime/
    # was an SSH-only `tail -f` line in a shell script. The alert was also
    # emitted at Level.WARN, which outcomes.py excludes from Telegram, so a
    # violation reached nobody on any channel. Both halves are fixed; this is
    # the read half.
    "invariant_violations": _INVARIANT_VIOLATIONS_LOG,
    # AUDIT F-12's soak. One row per invariant pass carrying the window
    # actually used, HOW that window was derived (measured cadence vs process
    # bootstrap), the per-state counts, and whether the planted controls held.
    # ⚠️ THIS IS WHAT MAKES A ZERO INTERPRETABLE. The invariant looked back a
    # fixed 60s while its measured invocation period was >= 101.9s, so >= 41%
    # of every period was examined by nobody -- by arithmetic, not by failure --
    # and nothing published the coverage, so the gap was invisible. Read
    # `state_counts.could_not_look` and `cadence_basis` beside any zero before
    # quoting it: a zero over an unread book is not a clean book.
    "closed_flat_coverage": _CLOSED_FLAT_COVERAGE_LOG,
    "conflict_taxonomy_soak": _CONFLICT_TAXONOMY_SOAK_LOG,
    "macro_thesis_soak": _MACRO_THESIS_SOAK_LOG,
    # Netting partial-close ATTRIBUTION soak (BL-20260801). One line per journal
    # row the reconciler would reduce/close to account for a netted partial
    # close, with the SELECTION basis (`leg_gone` / `fifo`) and the PRICE
    # provenance (`anchor_status`) kept as separate fields — they answer
    # different questions and conflating them is how an inferred close starts
    # reading as a measured one. Written in BOTH modes, so at the default
    # `annotate` this is the exact row list to review before flipping
    # NETTING_ATTRIBUTION_MODE=apply. Absent until the first confirmed divergence.
    "netting_attribution_soak": _NETTING_ATTRIBUTION_SOAK_LOG,
    # Exit-loop liveness (M20 decouple, #8778). The exit evaluation now runs on
    # its OWN thread, which took it outside the liveness watchdog's coverage --
    # that coverage was never a probe, it was the fact that exit evaluation ran
    # INLINE on the tick the heartbeat measures. So a stalled exit loop is now a
    # condition nothing else can see, and this is how a relay-bound session sees
    # it. Four states, so the field can say WE DID NOT LOOK: `unknown` (module
    # unreadable) / `never_ran` (loop not started, or decouple disabled --
    # emphatically NOT "healthy") / `fresh` / `stale`. Read `max_pass_ms` beside
    # `passes`: a max over 3 passes is not the claim a max over 3000 is.
    # Shipped WITHOUT this entry in #8778 -- write_state_file's own docstring
    # says "for the diag surface" while the only surface a relay can reach did
    # not serve it, the written-but-not-readable shape of #8665's exposure block.
    # The exit-path leg-coverage latch (2026-08-18). Not a soak log — a small
    # JSON object naming every package whose open legs the monitor cannot
    # manage. Allowlisted in the SAME change that ships the writer: #8778
    # shipped exit_loop_health's writer with no entry here and the state was
    # written and unreadable by the only surface a relay-bound session can
    # reach.
    "package_leg_coverage": _PACKAGE_LEG_COVERAGE_STATE,
    "exit_loop_health": _EXIT_LOOP_HEALTH_STATE,
    # The DURABLE half of the above, and the reason it had to exist: every field
    # in `exit_loop_health` lives in module globals that start empty and are
    # never reloaded, so `max_interval_ms` is scoped to ONE process -- and the
    # trader redeploys off `main` via `ict-git-sync` (FIVE observed processes in
    # ~10h, measured 2026-08-16 from `process_started_utc` -- counting merges
    # instead over-counted it by one, since a merge does not promptly restart
    # the trader). A max over a short window is systematically LOW, so the
    # in-memory grade reads most reassuring exactly when the system is busiest;
    # the only reading that ever approached the 60s requirement came from the
    # one process that survived a quiet overnight window (n=694, 98.2%). This
    # append-only log makes the max a property of the DATA, not of a process's
    # lifetime. One row per completed pass -- `interval_ms: null` marks the
    # first pass of a process (no prior completion to measure from), which is a
    # different fact from an interval of zero and is what makes the process
    # boundary visible instead of being mistaken for a real interval.
    "exit_interval_soak": _EXIT_INTERVAL_SOAK_LOG,
    # PHASE H — the operator DECISION transit log. Truth IN TRANSIT and nothing
    # else: one row per answer submitted from the SPA that has not yet been
    # committed into the work object in the repo.
    #
    # ⚠️ READ IT BESIDE THE STORE, NEVER ALONE. A row here is NOT a decision --
    # `committed` is graded from the `answer` block on the work object in the
    # repo, deliberately, so an answer that never commits leaves its question
    # UNANSWERED (transit fails BACK, never forward). A row still here whose
    # object carries no answer is an OPEN WINDOW, which is a reportable
    # condition, not a decision.
    #
    # Allowlisted in the SAME commit that ships the writer. A committer has to
    # pull this log off the VM to close the round-trip
    # (`scripts/ops/commit_work_decisions.py --transit <file>`), so a transit
    # log with no read surface would mean an answer the operator gave could
    # never become truth -- the exit_loop_health #8778 shape, which this file
    # already records three recurrences of.
    "work_decision_transit": _WORK_DECISION_TRANSIT_LOG,
    # The ASK half's idempotency marker (2026-09-02): which decision requests
    # the Telegram prompt sweep has already put in front of the operator.
    # Allowlisted in the SAME commit that ships the writer. The fourth
    # recurrence of
    # BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE
    # is not one this change is going to add.
    #
    # ⚠️ READ IT BESIDE THE INBOX, NEVER ALONE, and read the two SILENCES
    # apart. A request absent from `prompted` means the sweep has not asked --
    # which is either "it has not run" or "it HELD", and those are opposite
    # facts. The sweep holds deliberately when the API's write gate is closed
    # (a tappable prompt whose taps would 503 is the "reads as dealt with while
    # nothing landed" failure) or when no POLLED bot can carry the buttons; both
    # log a WARNING naming the reason, so journalctl is where a hold is
    # distinguished from an outage. An ABSENT file means the sweep has never
    # prompted anything on this VM -- never that nothing is waiting.
    "work_decision_prompted": _WORK_DECISION_PROMPTED_STATE,
    # MI-109 (b), 2026-09-04 — the sweep's PER-RUN stats, durably.
    #
    # ⚠️ THIS EXISTS BECAUSE MORE JOURNAL LOGGING WAS NOT SUFFICIENT.
    # `_sweep_work_decisions` already emitted the destination and the poll
    # evidence via `logger.info`, and the journal is the surface that
    # evaporated:
    # measured 2026-09-03, a 1500-line pull spanned 14:23:34→14:53:46 — THIRTY
    # MINUTES — so the 14:05:48 send was unreachable 45 minutes later, before
    # anyone had been told there was a problem.
    #
    # ⚠️ IT IS A BOUNDED RING, NOT A ONE-SLOT RECEIPT, and that is deliberate.
    # `work_digest_receipt` keeps only the last run because its carrier is
    # HOURLY; this sweep fires every 300s, so one slot would retain five
    # minutes — worse than the journal it replaces. Read `runs` for the
    # history and `last` for the current state.
    #
    # ⚠️ A row is stamped on EVERY outcome, including `paused`, an unreadable
    # inbox and an unreadable prompt-state — a receipt written only on a send
    # cannot tell a DEAD sweep from a FAILING one (the `work_digest_receipt`
    # lesson). An ABSENT file means the sweep has never run on this VM; it
    # never means nothing is waiting.
    #
    # ⚠️ Rows name the token VARIABLE (`token_from`), never a token value.
    "work_decision_sweep_receipt": _WORK_DECISION_SWEEP_RECEIPT,
    # 2026-09-02 — the POLL CLAIMS behind the decision channel's destination:
    # which token variable a live process says it polls, and which callback
    # prefixes it handles. One file per token VARIABLE (never a shared file, so
    # two pollers cannot race each other's writes and a corrupt entry condemns
    # only its own bot). Allowlisted in the SAME commit that ships the writer —
    # the FIFTH recurrence of
    # BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE is
    # not one this change is going to add either.
    #
    # ⚠️ THIS IS THE FILE THAT DECIDES WHETHER A BUTTON IS DEAD, so it is the
    # one a session needs when the operator says a tap did nothing. A prompt
    # sent to a bot nobody polls ARRIVES, RENDERS and HIGHLIGHTS ON TAP while
    # doing nothing — there is no error anywhere else to read.
    #
    # ⚠️ AN ABSENT FILE IS NOT "NOT POLLED" — it is the state the resolver
    # grades `token_only_not_polled` ONLY when the registry root is reachable;
    # if it is not, the verdict is `unknown` (we could not look) and the two
    # must not be read as the same thing. Read the trader's journal
    # (`journalctl -u ict-claude-decision-bot` / `-u ict-telegram-bot`) for the
    # startup banner naming which token each process actually polls.
    #
    # ⚠️ The entry names the token VARIABLE, never a token value.
    "telegram_poll_claude":
        runtime_logs_dir() / "telegram_pollers" / "TELEGRAM_CLAUDE_BOT_SECRET.json",
    "telegram_poll_trader":
        runtime_logs_dir() / "telegram_pollers" / "TELEGRAM_BOT_TOKEN.json",
    # The alert LATCH for the above, distinct from the state it grades. A
    # breach alerts once per PROCESS (max_interval_ms resets on restart, so a
    # global latch would go silent after the first breach ever) -- which is
    # only checkable if the latch is readable.
    # T+1 CASH-SETTLEMENT soak. Backlog row:
    # BL-20260823-ALPACA-CASH-ACCOUNT-SETTLEMENT-UNMODELLED
    # One row per order-path evaluation on an alpaca account:
    # what the settled basis WOULD be, and whether it actually bound. Added in
    # the SAME change that ships the writer -- a log that gates an order path
    # and cannot be inspected is the exit_loop_health #8778 shape, which this
    # file already records THREE recurrences of.
    #   * `would_have_reduced_usd` is the review figure: how much the gate
    #     would have taken off the sizer's basis. That is the number to read
    #     before flipping ALPACA_CASH_SETTLEMENT_MODE to `apply`.
    #   * Read `state` beside it, and never the money alone: `measured` and
    #     `journal_unreadable` can carry the SAME basis while meaning opposite
    #     things -- the second means we could not establish what is unsettled,
    #     which is NOT evidence that nothing is.
    #   * `applied` is the EFFECTIVE outcome; `global_mode` + `apply_scope` say
    #     why it differs from what was asked, so a held-back row can never be
    #     mistaken for an applied one.
    "cash_settlement_soak": _CASH_SETTLEMENT_SOAK_LOG,
    # PROP TICKET RISK-GATE soak (2026-08-29). The evidence trail for the
    # Tier-3 `PROP_TICKET_RISK_GATE_MODE=enforce` flip: one row per graded
    # ticket, carrying the four never-collapsed states
    # (`within_cushion` / `exceeds_cushion` / `cushion_unknown` /
    # `no_risk_declared`).
    #   * READ `state` BESIDE `annotated`: `annotated` is the EFFECT (did the
    #     caveat reach the operator), `global_mode` the request. A graded
    #     ticket whose caveat never landed must not read as one that did.
    #   * `cushion_usd: null` is *we could not look*, NEVER `0.0` — zero is a
    #     real and terminal reading (the account is AT its floor).
    #   * `would_have_capped` is what `enforce` WOULD have done. It is the
    #     count to read before flipping; at the default `annotate` the
    #     suggested SIZE is unchanged.
    # Registered in the SAME commit as its writer — a gate on the one account
    # that can be PERMANENTLY DISABLED, whose evidence cannot be inspected, is
    # the `exit_loop_health` #8778 shape, and this is the fourth recurrence of
    # BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE.
    # (The id is kept on ONE line deliberately: check_backlog_refs.py reads a
    # line-wrapped id as a reference resolving to NOTHING, which is what a
    # 'tracked by BL-X' that tracks nobody looks like to that guard.)
    "prop_ticket_risk_soak": _PROP_TICKET_RISK_SOAK_LOG,
    # 2026-09-28 (PROP-EXEC): one row per trade RiskManager let through a
    # breach because its account is breach_guards: report (breakout_1).
    "breach_accepted": runtime_logs_dir() / "breach_accepted.jsonl",
    "exit_loop_health_alert_state": _EXIT_LOOP_HEALTH_ALERT_STATE,
    # Daily-cap alert latch.
    # ── The two "liveness watchdog" state files. THEY ARE DIFFERENT THINGS AND
    # THE BACKLOG ROW THAT ASKED FOR THEM CONFLATED THEM
    # (BL-20260823-ALERT-LATCHES-WITHOUT-A-READ-SURFACE, corrected 2026-08-30).
    # That row calls `liveness_watchdog_state.json` "THE MOST SAFETY-RELEVANT OF
    # THE THREE ... the per-episode restart budget (--max-restarts / --cooldown-min)".
    # It is not. Measured by reading both writers:
    #
    #   * `heartbeat_check_state.json`  <- scripts/check_heartbeat.py, the EXTERNAL
    #     dead-man switch behind ict-liveness-watchdog.timer. Its state keys are
    #     `autoheal_attempts`, `autoheal_red_flag_alerted`,
    #     `autoheal_next_backoff_s`, `last_autoheal_attempt_ts`. THIS is the
    #     restart pacing. Since 2026-10-09 (NO-HALT) it never stops restarting:
    #     past --max-restarts it raises one red flag and backs off up to
    #     --max-backoff-min (until then it went EXHAUSTED and alert-only).
    #     Without a read surface "the watchdog will restart the trader if it
    #     stalls" is an assumption, not an observation.
    #
    #   * `liveness_watchdog_state.json` <- src/runtime/liveness_watchdog.py, a
    #     DIFFERENT watchdog (signals-dispatched vs trades-placed). Its state is
    #     one key, `slot_key`, an hourly anti-spam slot. Useful, not safety-critical.
    #
    # Allowlisting only the second — which is what that row literally asks for —
    # would have left the budget unreadable while making it look covered. Both are
    # registered here so the distinction cannot be lost again.
    "heartbeat_check_state":
        runtime_logs_dir() / "heartbeat_check_state.json",
    "liveness_watchdog_state":
        runtime_logs_dir() / "liveness_watchdog_state.json",
    "daily_dd_switch_state": _DAILY_DD_SWITCH_STATE,
    # THE OPERATOR-ALERT RING (BL-20260901-OPERATOR-ALERTS-HAS-NO-READ-SURFACE).
    # `execution_diagnostics._append_operator_alert` writes every alert that
    # reaches the `/api/bot/notifications` banner feed here -- close_failure,
    # orphan, stuck-package-sweep, and siblings. It is bounded but NOT to a fixed
    # 300: `_OPERATOR_ALERTS_KEEP` is 300, yet the trim only fires past 2x that,
    # so the file holds 300-600 rows and the age of its oldest row is not a
    # constant. State the `ts` span you actually got before quoting any rate.
    # It had NO read surface, which is the recurring shape
    # BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE
    # names: the file that decides whether an operator gets pinged is the one
    # nobody can inspect.
    #
    # It is the ONLY place a page RATE is recoverable. `/api/bot/notifications`
    # renders the CURRENT banner and nothing else, and these alerts deliberately
    # do NOT ride `outcomes.jsonl`, so `/api/bot/logs?level=error` returns zero
    # of them -- a silence that reads exactly like "it never fired". Measured
    # 2026-09-01: a live, hours-long `close_failure` condition on alpaca_paper/GLD
    # was rendering on the banner while the 1000-row ERROR/WARN feed held zero
    # matching rows. Without this entry a session cannot grade whether an alarm
    # backoff (here: the exponential one shipped in #10666) is actually working
    # -- which is precisely the desensitised-alarm question CLAUDE.md calls a P1.
    "operator_alerts": runtime_logs_dir() / "operator_alerts.jsonl",
    # STANDING CLOSE WEDGES -- the set of close failures established as
    # unclearable by any bot-side lever, which are DOWNGRADED out of the paging
    # channel and carried in the rolled-up digest instead (operator decision
    # 2026-09-02, MI-34). A single small JSON OBJECT, not JSONL: it is the set of
    # conditions standing RIGHT NOW, and a tail of appends cannot answer that
    # without replaying it (the `exit_loop_health` shape).
    #
    # [!] ALLOWLISTED IN THE SAME COMMIT AS ITS WRITER, and that is load-bearing
    # rather than tidy. This file is how the wedge reaches the operator once the
    # pager has been told to stand down, and `.github/workflows/work-digest.yml`
    # fetches THIS ROUTE to render it -- the digest runs on a GitHub runner from
    # a fresh checkout, and `runtime_logs/` is .gitignore'd and lives on the
    # trader VM, so without this entry the downgraded item would be readable from
    # nowhere at all. That is the exact
    # BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE shape
    # (the `exit_loop_health` #8778 recurrence), and here it would not merely
    # hide a state -- it would convert an operator-approved downgrade into
    # silence.
    #
    # [!] READ `readState` BEFORE `wedges`. An ABSENT file on the trader means no
    # wedge has ever been recorded; an absent file anywhere else means it was
    # never fetched. Those are opposite claims and only one of them is good news.
    "close_wedge_standing": runtime_logs_dir() / "close_wedge_standing.json",
    # PROP CADENCE STATE. The prop bridge is manual, so these three files are
    # the only evidence that the bot is still doing its half of it:
    #   prop_status_request -- when each account was last asked for a balance.
    #     Read it beside /api/bot/prop/status: a `stale` freshness with a RECENT
    #     ask means the operator has not answered (normal), and with a stale or
    #     absent ask means the bot stopped asking (a defect in the input to
    #     prop_balance's sizing-freshness gate AND to the rule-distance panel).
    #     Measured 2026-08-25, status was 47.4h old against a 24h threshold and
    #     those two cases could not be told apart from any surface.
    #   prop_sl_tp_alert -- which positions have been announced as having
    #     crossed a bracket. This is a direct INPUT to prop_fills_staleness's
    #     crossing detector, whose `unknown` state means precisely "no entry
    #     here", so a reader grading that detector cannot see its denominator.
    #   prop_monitor_pulse -- when the consolidated monitoring heartbeat last
    #     went out.
    "prop_status_request": _PROP_STATUS_REQUEST_STATE,
    "prop_sl_tp_alert": _PROP_SL_TP_ALERT_STATE,
    "prop_monitor_pulse": _PROP_MONITOR_PULSE_STATE,
    # Broker-account-down + trainer-down latch state (BL-20260707-DIAG-
    # ALLOWLIST-REACHABILITY-LOG): the health-review skill reads these to see
    # which accounts / whether the trainer are currently latched down —
    # previously referenced by the skill but missing here, forcing reviews to
    # infer down-state from exchange_positions nullness instead. JSON state
    # files (not JSONL) — the tail reader returns the whole file.
    "account_reachability_alert_state":
        runtime_logs_dir() / "account_reachability_alert_state.json",
    "trainer_reachability_alert_state":
        runtime_logs_dir() / "trainer_reachability_alert_state.json",
    # The other three durable alert latches. Two of five were readable and
    # three were not, which is an inconsistency rather than a policy — and the
    # gap matters most for the newest of them. Each of these latches SUPPRESSES
    # an operator page, and each fails LOUD when its state file cannot be read
    # (alerting is the only safe direction for a safety page). So a
    # permanently-unwritable latch reproduces exactly the spam it exists to
    # stop, and from outside the two are indistinguishable: the alert rate
    # looks the same either way. Reading the latch is what tells them apart.
    # BL-20260823-TARGET-NAKED-COOLDOWN-RESETS-ON-EVERY-RESTART shipped the
    # target-naked latch; these entries are its read half.
    "silent_refusal_alert_state":
        runtime_logs_dir() / "silent_refusal_alert_state.json",
    "prop_fills_staleness_state":
        runtime_logs_dir() / "prop_fills_staleness_state.json",
    "prop_trail_latch_breakout_1":
        _prop_executor_state_dir("breakout_1") / "modify_rollout.json",
    "prop_trail_last_step_breakout_1":
        _prop_executor_state_dir("breakout_1") / "modify_rollout_last.json",
    "prop_trail_state_breakout_1":
        _prop_executor_state_dir("breakout_1") / "trail_state.json",
    "prop_trail_latch_breakout_2":
        _prop_executor_state_dir("breakout_2") / "modify_rollout.json",
    "prop_trail_last_step_breakout_2":
        _prop_executor_state_dir("breakout_2") / "modify_rollout_last.json",
    "prop_trail_state_breakout_2":
        _prop_executor_state_dir("breakout_2") / "trail_state.json",
    "prop_trail_latch_tradeify_1":
        _prop_executor_state_dir("tradeify_1") / "modify_rollout.json",
    "prop_trail_last_step_tradeify_1":
        _prop_executor_state_dir("tradeify_1") / "modify_rollout_last.json",
    "prop_trail_state_tradeify_1":
        _prop_executor_state_dir("tradeify_1") / "trail_state.json",
    "prop_trail_latch_velotrade_1":
        _prop_executor_state_dir("velotrade_1") / "modify_rollout.json",
    "prop_trail_last_step_velotrade_1":
        _prop_executor_state_dir("velotrade_1") / "modify_rollout_last.json",
    "prop_trail_state_velotrade_1":
        _prop_executor_state_dir("velotrade_1") / "trail_state.json",
    "target_naked_alert_state":
        runtime_logs_dir() / "target_naked_alert_state.json",
    # Registered IN THE SAME COMMIT that ships its writer. #8778 shipped
    # `exit_loop_health`'s writer with no allowlist entry, so the state was
    # written and unreadable on the one surface a relay-bound session can
    # reach; a latch that suppresses a CRITICAL page and cannot be inspected
    # is strictly worse than no latch.
    "stop_over_cover_alert_state":
        runtime_logs_dir() / "stop_over_cover_alert_state.json",
    # FOURTH recurrence of the shape the comment above describes, found by a
    # /system-review drive 2026-08-30 while trying to CLOSE
    # `BL-20260825-THE-ENTIRE-BYBIT-NAKED-SWEEP-PAGES-NOBODY` — whose criteria
    # require the latch be "readable on /api/diag/log_file", and it was not.
    # `_emit_bybit_over_cover_alert` latches through the shared
    # `_cooldown_admits("bybit_over_cover", ...)`, and `_alert_state_path`
    # resolves that to `<kind>_alert_state.json`, so the file is
    # `bybit_over_cover_alert_state.json` — a DIFFERENT file from its IB
    # sibling above, and it was never registered. Measured the same day:
    # `?name=stop_over_cover_alert_state` returned `present: true` while
    # `?name=bybit_over_cover_alert_state` returned nothing.
    #
    # ⚠️ THIS ONE GATES A MAINNET ACCOUNT. The IB page it was modelled on
    # covers `ib_paper`; `bybit_2` is real money. The Bybit page fires at
    # Level.ERROR (19 real rows measured in /api/bot/logs?level=error on
    # 2026-08-30), so without this entry "the cooldown is holding" and "the
    # cooldown is broken and the condition cleared" are indistinguishable on
    # the one surface a relay-bound session can reach — which is the exact
    # sentence three rows above, written about a different file.
    "bybit_over_cover_alert_state":
        runtime_logs_dir() / "bybit_over_cover_alert_state.json",
    # FIFTH recurrence of the same shape, registered in the SAME COMMIT that
    # ships its writer (MI-176, BL-20260908-ALPACA-COVERAGE-IS-SIDES-NOT-QUANTITY).
    # `_emit_partial_stop_coverage_alert` latches through the shared
    # `_cooldown_admits("partial_stop_coverage", ...)`, so `_alert_state_path`
    # resolves it to `partial_stop_coverage_alert_state.json` — again a
    # DIFFERENT file from every sibling above.
    #
    # ⚠️ THIS ONE SUPPRESSES A `Level.CRITICAL` PAGE ABOUT AN UNPROTECTED
    # QUANTITY — the loudest thing this system says. Its first live exhibit is
    # `alpaca_portfolio`/TLT, 56 of 72 shares carrying no resting stop
    # (measured 2026-09-08T02:17:10Z). `alpaca_live` is REAL MONEY on the same
    # client code. Without this entry "the cooldown is holding" and "the
    # cooldown is broken and the position was repaired" are indistinguishable
    # on the one surface a relay-bound session can reach.
    "partial_stop_coverage_alert_state":
        runtime_logs_dir() / "partial_stop_coverage_alert_state.json",
    # REVIEW-14123 (FIX-SA-03): `_note_protection_unreadable` pages CRITICAL
    # when an Alpaca position's resting-order state stays unreadable, through
    # `_cooldown_admits("alpaca_protection_unreadable", ...)`. Registered in
    # the same commit as its writer, like every sibling above.
    "alpaca_protection_unreadable_alert_state":
        runtime_logs_dir() / "alpaca_protection_unreadable_alert_state.json",
    # PI-20260929-PR6YRTQY-0005: the durable per-row re-arm attempt budget
    # (`_record_rearm_attempt`) and the refusal-page cooldown
    # (`_cooldown_admits("alpaca_rearm_refused", ...)`) — both suppress or
    # gate a money-path action, so both must be readable from outside.
    "alpaca_rearm_attempts_alert_state":
        runtime_logs_dir() / "alpaca_rearm_attempts_alert_state.json",
    "alpaca_rearm_refused_alert_state":
        runtime_logs_dir() / "alpaca_rearm_refused_alert_state.json",
    # MI-276. ⚠️ THE FIRST PUSH REGISTERED ONLY THE TWO COOLDOWN FILES WHILE
    # THIS COMMENT ALREADY CLAIMED ALL FOUR, AND THE TWO IT OMITTED WERE THE
    # ONES THAT MATTER: `OI-20260911-THE-TWO-DETECTORS-...`'s clears_when
    # clause (1) names `losing_streak_observed_state` and
    # `starved_account_observed_state` explicitly, so the row it filed would
    # have been UNCLEARABLE BY ITS OWN CRITERION — the detector's own
    # "a signal nobody can read" defect, reproduced in its read surface.
    # Caught by `test_every_allowlisted_log_file_is_documented` in CI, not
    # locally: `run_guards.py` does not run the pytest suite, and the author
    # ran only the two test files they had written. Field beats comment —
    # the comment was the thing that was wrong.
    #
    # `losing_streak_alert` and `starved_account_alert` each keep TWO files and
    # the pair is not redundant:
    #   * `<kind>_alert_state.json` — the SHARED durable cooldown
    #     (`alert_cooldown.state_path`), i.e. "may this key page now?". Both
    #     fail LOUD when unreadable, so a permanently-unwritable latch
    #     reproduces exactly the spam it exists to stop and is
    #     indistinguishable from a healthy one without reading it.
    #   * `<name>_alert_state.json` written by the detector itself — the last
    #     OBSERVED verdict per account plus `__last_check__`, i.e. "what did we
    #     see, and when did we last look?". Without it a detector that has
    #     never fired reads identically to one that cannot run, which is the
    #     defect BOTH of these modules were built in response to.
    #
    # ⚠️ `starved_account_alert` is itself the reader for a signal that was
    # written correctly for twelve days and consumed by nothing
    # (`arbitration_fanout_soak.starved_accounts`, MI-274). Shipping it without
    # a read surface of its own would reproduce that defect one level up.
    "losing_streak_alert_state":
        runtime_logs_dir() / "losing_streak_alert_state.json",
    "losing_streak_observed_state":
        runtime_logs_dir() / "losing_streak_observed_state.json",
    # ML-ENTRY-LIVE-MONITOR: last observation per account (n, mean, SE, flags at the latest 50-close checkpoint) +
    # __last_check__, so "never fired" and "cannot run" stay distinguishable. Report-only detector.
    "ml_entry_live_monitor_state":
        runtime_logs_dir() / "ml_entry_live_monitor_state.json",
    # MI-303. The latch that rate-limits the DECISION-CHANNEL page. Allowlisted
    # in the SAME commit that shipped the writer, for the reason the
    # `exit_loop_health` #8778 lesson records: a latch that suppresses an
    # operator page and cannot itself be inspected is worse than no latch —
    # "the latch is holding" and "the latch is wedged and nothing will ever
    # page again" are otherwise indistinguishable from outside.
    "decision_channel_alert_state":
        runtime_logs_dir() / "decision_channel_alert_state.json",
    "starved_account_alert_state":
        runtime_logs_dir() / "starved_account_alert_state.json",
    "starved_account_observed_state":
        runtime_logs_dir() / "starved_account_observed_state.json",
    # Same commit, same reason. This one gates the STRATEGY-BUILDER exception
    # page, whose repeat is downgraded ERROR -> WARN; without a read surface,
    # "the latch is holding" and "the latch is broken and everything is WARN"
    # are indistinguishable from outside.
    "strategy_builder_exception_alert_state":
        runtime_logs_dir() / "strategy_builder_exception_alert_state.json",
    # NEW orphan trade rows (operator directive 2026-06-24: orphan is a problem
    # to reconcile, never a resting status). One JSON line per orphan-created
    # event (account/symbol/side/trade_id/origin/ts), written by
    # execution_diagnostics.enqueue_orphan_created_flag at every orphan-row
    # creation. The /health-review (and /system-review) drain this tail into the
    # health-review backlog so every orphan is tracked for reconciliation. Absent
    # until the first orphan row is created.
    "orphan_events": _ORPHAN_EVENTS_LOG,
    # Ping DELIVERY ledger — the sha256 of every pending-pings.jsonl line
    # scripts/notify_on_pull.py has enqueued to the Telegram bridge. Not a
    # .jsonl: one bare hex digest per line, appended after a successful
    # enqueue. This is the ONLY surface on which a session can tell a
    # DELIVERED operator ping from one the drain never ran for — from outside,
    # a silent channel and a working-but-quiet one look identical, which is
    # the BL-20260825-ALERT-AND-CADENCE-STATE-FILES-SHIP-WITHOUT-A-READ-SURFACE
    # shape. To check one line, sha256 the RAW STRIPPED jsonl line (that is
    # what notify_on_pull._line_hash hashes — not the parsed payload) and look
    # for the digest here.
    #
    # ABSENT when the drain has never successfully enqueued anything ON THIS
    # VM. Absence is NOT evidence that a given ping went undelivered: the file
    # is .gitignore'd and VM-local, so a re-provision, a repo re-clone, or a
    # move of the checkout resets it to nothing while the pings it recorded
    # were still sent. A reader may conclude a hash PRESENT here was enqueued;
    # a reader may NOT conclude that a hash missing here was not.
    "pending_pings_delivered": _PENDING_PINGS_DELIVERED,
    # OA-16(b) (PI-20261004-GCFA5DOR-0010): FIX-SA-08's OnFailure handler
    # (scripts/ops/notify_unit_failure.py) appends one row per failed unit
    # here, pinged or suppressed. Without this entry a session could not
    # observe that the handler fired. ABSENT = no unit failure recorded on
    # this VM since the file was last reset (VM-local, not in git).
    "unit_failures": runtime_logs_dir() / "unit_failures.jsonl",
}

_DEFAULT_LIMIT = 100
_MAX_LIMIT = 1000
_DEFAULT_JOURNAL_LINES = 200
_MAX_JOURNAL_LINES = 2000
# 2026-05-18: bumped 10 → 30 after repeated `journalctl?lines=30..300`
# calls timed out on the live VM mid-health-review. Root cause is a
# large persistent journal whose backwards-scan exceeds the prior 10 s
# cap even for small `-n` values. The companion curl --max-time in
# .github/workflows/vm-diag-snapshot.yml was bumped from 20 → 40 so
# the HTTP layer doesn't preempt the new server-side limit. A longer
# tail-scan is bounded by the FastAPI worker thread budget; the read
# is the only path to `order_monitor:` lines (the trader writes to
# journal only — bot.log went stale 2026-05-03) so the diag surface
# stops working entirely if this is too tight.
_JOURNALCTL_TIMEOUT_S = 30
_SYSTEMCTL_TIMEOUT_S = 5

# DIAG-LOG-DEPTH (2026-11-01). Both log readers used to cut the tail silently
# (journalctl -n <=2000, log_file <=1000) so a caller could not tell "pattern
# not found" from "pattern not READ". They now filter (grep) BEFORE the cap and
# always report what was scanned / matched / returned / dropped.
_LOG_SCAN_BUDGET_S = 25.0          # < _JOURNALCTL_TIMEOUT_S: we stop first, and say so
_LOG_SCAN_MAX_LINES = 3_000_000    # journalctl window-scan ceiling (read_state=scan_cap_hit)
_GREP_MAX_LEN = 200
_GREP_MAX_ALTS = 10
_GREP_RE = re.compile(r"^[A-Za-z0-9 _.:@/=|\-\[\]()#,%+*]{1," + str(_GREP_MAX_LEN) + r"}$")


def _parse_grep(grep: str | None) -> list[str] | None:
    """``a|b|c`` -> case-insensitive SUBSTRING alternatives (never a regex:
    no ReDoS surface on a request-thread). None = no filter. 400 if malformed."""
    if grep is None:
        return None
    alts = [a.strip().lower() for a in grep.split("|") if a.strip()]
    if not _GREP_RE.match(grep) or not alts or len(alts) > _GREP_MAX_ALTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "invalid_grep", "got": grep[:_GREP_MAX_LEN],
                    "expected": f"1-{_GREP_MAX_ALTS} case-insensitive substrings "
                                f"joined by '|', <= {_GREP_MAX_LEN} chars"},
        )
    return alts


def _grep_hit(line: str, alts: list[str] | None) -> bool:
    if alts is None:
        return True
    low = line.lower()
    return any(a in low for a in alts)


def _stream_tail(it, n: int, alts: list[str] | None, budget_s: float,
                 max_lines: int | None = None) -> dict[str, Any]:
    """Consume line iterator ``it`` once. Keep the last ``n`` lines that match
    ``alts`` (grep applied BEFORE the cap). Returns the lines plus the counts
    that make the cap visible: ``lines_scanned`` (denominator), ``lines_matched``,
    ``lines_returned``, ``lines_dropped`` (= matched - returned), ``truncated``
    and ``read_state`` (complete | time_budget_hit | scan_cap_hit; the latter two
    mean the scan stopped early and ALL counts are lower bounds)."""
    from collections import deque
    t0 = time.monotonic()
    keep: deque[str] = deque(maxlen=n)
    scanned = matched = 0
    state = "complete"
    for raw in it:
        scanned += 1
        if scanned % 2000 == 0 and time.monotonic() - t0 > budget_s:
            state = "time_budget_hit"
            break
        if max_lines is not None and scanned >= max_lines:
            state = "scan_cap_hit"
            break
        line = raw.rstrip("\n")
        if _grep_hit(line, alts):
            matched += 1
            keep.append(line)
    returned = len(keep)
    dropped = matched - returned
    return {
        "lines": list(keep),
        "lines_scanned": scanned,
        "lines_matched": matched,
        "lines_returned": returned,
        "lines_dropped": dropped,
        "truncated": dropped > 0 or state != "complete",
        "read_state": state,
    }

# Strict ISO-8601 form accepted by /api/diag/journalctl?since=… / ?until=…
# before forwarding to journalctl --since/--until. Matches:
#   2026-05-10T21:13:00            (naive UTC, journalctl assumes local)
#   2026-05-10T21:13:00Z           (explicit UTC)
#   2026-05-10T21:13:00+00:00      (explicit offset)
#   2026-05-10 21:13:00            (space-separated, journalctl-native)
# Rejects everything else — defence in depth even though the subprocess
# is invoked via argv list (no shell). FU-20260511-001.
_ISO_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:?\d{2})?$"
)


#: The dedicated header the diag token may travel in (Authorization: Bearer still works).
DIAG_TOKEN_HEADER = "X-Diag-Token"


def _diag_token() -> str | None:
    tok = os.environ.get("DIAG_READ_TOKEN", "").strip()
    return tok or None


def _require_diag_token(request: Request) -> None:
    expected = _diag_token()
    if expected is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "diag_disabled"},
        )
    # X-Diag-Token (WSD-S1-PROXY-AUTH-COLLISION, 2026-11-05): the same token in its own
    # header. A cloud environment that holds ANY network secret for this host alters
    # the session's Authorization header (measured: 401 from a fresh ICT-env session
    # whose DIAG_READ_TOKEN fingerprint matched the VM's), so sessions send it here.
    # When present it alone decides, so the two carriers can never disagree silently.
    # DIAG-DIRECT-READ (operator 2026-11-12: "you need to be able to read the logs of all the VMs and apps
    # directly, without going through git"): the work-store credential the session proxy injects on every
    # request to this host also opens the read-only diag routes. It already authorizes the ops channel's
    # Tier-2 actions (routers/ops_channel.py), so a read is strictly narrower. Checked first; when that
    # header is present it alone decides.
    ws_tok = request.headers.get("X-Work-Store-Token")
    if ws_tok is not None:
        from src.web.api.routers.work_items import work_store_token_ok  # rotation dual-accept (VM-CHANGE-LEDGER)
        if work_store_token_ok(ws_tok):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_token"},
        )
    header_tok = request.headers.get(DIAG_TOKEN_HEADER)
    if header_tok is not None:
        if not header_tok.strip() or not hmac.compare_digest(header_tok.strip(), expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": "invalid_token"},
            )
        return
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "missing_token"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    presented = auth[len("Bearer "):].strip()
    if not presented or not hmac.compare_digest(presented, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_token"},
            headers={"WWW-Authenticate": "Bearer"},
        )


def _diag_accounts(
    route: str,
    list_accounts: Any,
    account_id: str | None = None,
    *,
    require_known: bool = True,
) -> list[dict[str, Any]]:
    """The configured accounts for a venue-truth diag route, or an HTTP error.

    FIX-CA-12 (CA-A08): these routes used to swallow a failed account read to
    ``accounts = []`` and answer 200, and to answer 200 ``accounts: []`` for an
    ``account_id`` that matches nothing — so *could not look* and *wrong id*
    read exactly like *looked, the venue holds nothing*. Now:

    * ``list_accounts()`` raised, or returned ``[]`` because ``accounts.yaml``
      failed to read -> 503 ``accounts_unreadable``;
    * ``require_known`` and ``account_id`` matches no configured account ->
      404 ``unknown_account_id``.
    """
    try:
        accounts = list_accounts() or []
        unreadable: str | None = None
        if not accounts:
            from src.units.ui.data_loaders import accounts_yaml_read_errors
            errs = accounts_yaml_read_errors()
            if errs:
                unreadable = "; ".join(
                    str(e.get("error") or e) for e in errs)
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        unreadable = f"{type(exc).__name__}: {exc}"
    if unreadable is not None:
        logger.warning("%s: list_accounts failed: %s", route, unreadable)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "accounts_unreadable", "detail": unreadable},
        )
    if require_known and account_id and not any(
            (a or {}).get("account_id") == account_id for a in accounts):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "unknown_account_id",
                "account_id": account_id,
                "configured": sorted(
                    str((a or {}).get("account_id")) for a in accounts),
            },
        )
    return accounts


def _clamp(value: int | None, default: int, max_: int) -> int:
    if value is None or value < 1:
        return default
    return min(value, max_)


def _normalize_unit(unit: str) -> str:
    canonical = unit if "." in unit else f"{unit}.service"
    if canonical not in _CANONICAL_UNITS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "unknown_unit", "allowed": list(_CANONICAL_UNITS)},
        )
    return canonical


def _heartbeat_snapshot() -> dict[str, Any]:
    from src.runtime.heartbeat import heartbeat_label  # local import to keep router cheap
    if not _HEARTBEAT.exists():
        return {"present": False, "mtime": None, "age_seconds": None, "label": "stopped"}
    mtime = _HEARTBEAT.stat().st_mtime
    age = time.time() - mtime
    return {
        "present": True,
        "mtime": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(),
        "age_seconds": round(age, 2),
        "label": heartbeat_label(age),
    }


def _status_json_payload() -> dict[str, Any] | None:
    if not _STATUS_JSON.exists():
        return None
    try:
        with _STATUS_JSON.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        # S-067 borderline: was silently `return None`. Keep the
        # `None` sentinel (callers branch on it) but log so a
        # corrupt status.json is visible in bot.log next time.
        logger.warning(
            "diag: status_json read failed: %s: %s",
            type(exc).__name__, exc,
        )
        return None


def _audit_tail(limit: int) -> list[dict[str, Any]]:
    if not _AUDIT_LOG.exists():
        return []
    try:
        with _AUDIT_LOG.open(encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError as exc:
        # S-067 borderline: was silently `return []`. Log so a
        # signal_audit.jsonl read failure surfaces.
        logger.warning(
            "diag: audit_tail read failed: %s: %s",
            type(exc).__name__, exc,
        )
        return []
    out: list[dict[str, Any]] = []
    for raw in lines[-limit:]:
        if not raw.strip():
            continue
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return out


def _journal_select(
    table: str,
    limit: int,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read one page of an allowlisted journal table, newest-first.

    Returns ``(rows, meta)``. ``meta`` describes WHAT WAS ACTUALLY RETURNED —
    the page key, the range of that key in the rows handed back, the table's
    total row count, and whether more rows exist beyond this page — so a
    caller can tell a COMPLETE population from a TRUNCATED one without
    issuing a second call and without guessing.

    Three never-collapsed states on ``total_rows_state``:

      * ``counted``      — COUNT(*) ran; ``total_rows`` is that number.
      * ``db_absent``    — the journal file does not exist yet (fresh
                           install). ``total_rows`` is None.
      * ``count_failed`` — the COUNT raised. ``total_rows`` is None.

    ``total_rows`` is ``None``, never ``0``, whenever it was not measured:
    zero is a REAL reading (an empty table) and must not be manufactured out
    of a failed look. ``has_more`` is likewise ``None`` — not ``False`` —
    when the total is unknown, because "there is nothing more" and "we could
    not establish whether there is more" are opposite facts and the second one
    is what silently amputated the pre-era research population.

    A COUNT(*) failure deliberately does NOT fail the read: the rows are the
    caller's answer and the count is provenance about them, so losing the
    provenance must not also lose the data. Cost is bounded by the four-entry
    allowlist (largest table ~150k rows, an indexed-free scan of ms).
    """
    if table not in _JOURNAL_TABLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "unknown_table", "allowed": sorted(_JOURNAL_TABLES.keys())},
        )
    spec = _JOURNAL_TABLES[table]
    # The deterministic tiebreaker is appended ONLY when it is not already the
    # ordering key, so `trades` keeps the exact `ORDER BY id DESC` it has
    # always had and `order_packages` gains the total order OFFSET paging
    # needs. Both names come from the hardcoded allowlist above — never from
    # user input — so the f-string carries no injection surface.
    order_by = (
        f"{spec.order_expr} DESC"
        if spec.order_expr == spec.unique_col
        else f"{spec.order_expr} DESC, {spec.unique_col} DESC"
    )
    meta: dict[str, Any] = {
        "table": table,
        "limit": limit,
        "offset": offset,
        "count": 0,
        "order_by": order_by,
        "page_key": spec.unique_col,
        # `stable_key`  — the sort key is immutable, so paging walks a fixed
        #                 sequence and a multi-page read reconstructs the
        #                 table exactly.
        # `mutable_key` — the sort key can CHANGE between page reads, so a
        #                 row may move across a boundary and be skipped or
        #                 repeated. The page is internally consistent; the
        #                 WALK is not snapshot-consistent. Say so.
        "page_stability": "stable_key" if spec.stable_key else "mutable_key",
        "returned_range": None,
        "total_rows": None,
        "total_rows_state": "count_failed",
        "has_more": None,
    }
    if not _DB_PATH.exists():
        # Genuine "DB hasn't been created yet" — distinct from "DB
        # reachable but broken". Keep the empty-rows shape here so a
        # fresh install doesn't 503 out of the gate.
        meta["total_rows_state"] = "db_absent"
        return [], meta
    try:
        # mode=ro guarantees no mutation can happen here even if a future
        # change accidentally introduces an UPDATE/DELETE statement.
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(
                f"SELECT * FROM {table} ORDER BY {order_by} LIMIT ? OFFSET ?",
                (limit, offset),
            )
            rows = [dict(r) for r in cur.fetchall()]
            meta["count"] = len(rows)
            if rows:
                meta["returned_range"] = {
                    "column": spec.unique_col,
                    "first": rows[0].get(spec.unique_col),
                    "last": rows[-1].get(spec.unique_col),
                }
            try:
                total = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except (sqlite3.Error, TypeError, IndexError) as exc:  # allow-silent: the OPPOSITE of silent — the failure is NAMED in the response (`total_rows_state: count_failed`, `total_rows`/`has_more` None = "we could not look", never 0/False) and logged with its type. It must not re-raise: the rows are the caller's answer and the COUNT is provenance ABOUT them, so losing the provenance must not also lose the data. Narrowing past sqlite3.Error is not available — that IS the count's failure mode, plus TypeError/IndexError if fetchone() returns None.
                logger.warning(
                    "diag: _journal_select(table=%s) COUNT(*) failed: %s: %s",
                    table, type(exc).__name__, exc,
                )
            else:
                meta["total_rows"] = int(total)
                meta["total_rows_state"] = "counted"
                meta["has_more"] = (offset + len(rows)) < int(total)
            return rows, meta
        finally:
            conn.close()
    except sqlite3.Error as exc:
        # S-067: "no such table" / schema mismatch / locked DB / corrupt
        # file used to be silently swallowed and surfaced as ``[]`` —
        # indistinguishable from "table empty". The /db_info endpoint
        # was added in #624 specifically to work around this; this is
        # the actual fix. Operator scripts and off-VM Claude sessions
        # now see a real 503 instead of a misleading empty result.
        logger.exception("diag: _journal_select(table=%s) sqlite read failed", table)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "journal_unavailable",
                "table": table,
                "reason": f"sqlite error: {type(exc).__name__}",
            },
        )


# ---------------------------------------------------------------------------
# Historical audit query (2026-06-01) — the time/event-filtered reader the
# line-capped /audit + /log_file tails cannot provide.
#
# /audit and /log_file?name=audit return only the last _MAX_LIMIT (1000) lines
# of signal_audit.jsonl — on a busy day that is ~15 min of history — so an
# off-VM session cannot retrieve an arbitrary historical window or grep for a
# specific event type (e.g. all `regime_shadow_gate` rows on a given day; the
# PERF-20260601-008/011 regime-router verification needs exactly that). The
# full audit stream is dual-written to trade_journal.db::signals
# (signal_audit_logger._dual_write_to_db, on by default; SIGNAL_DUAL_WRITE_
# DISABLED opts out) with the typed columns PLUS the entire original payload
# as JSON in `meta`. This reader SELECTs that table with since/until (on the
# indexed logged_at_utc) + optional event / strategy / symbol / side filters
# and offset paging, so a historical-window verification is one bounded query
# instead of an unreachable tail.
# ---------------------------------------------------------------------------

# `event` is matched inside the `meta` JSON blob via LIKE; restrict it to a
# safe identifier charset so a caller cannot smuggle LIKE wildcards (% / _) or
# otherwise alter the match. strategy / symbol / side are bound params
# (injection-safe) so they need no charset guard.
_EVENT_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _normalize_utc_bound(iso: str) -> str:
    """Convert a validated ISO-8601 bound to the canonical column format
    (UTC, ``+00:00`` offset) so a plain TEXT comparison against
    ``logged_at_utc`` is correct regardless of whether the caller sent
    ``Z`` / ``+00:00`` / a naive timestamp.

    ``logged_at_utc`` is always written as
    ``datetime.now(timezone.utc).isoformat()`` (fixed ``+00:00`` offset), so
    once the bound is in that same representation a lexicographic ``>=`` /
    ``<=`` is also chronological — and, unlike wrapping the column in SQLite
    ``datetime()``, this does NOT depend on the live SQLite version's support
    for the ``T`` separator / ``Z`` suffix (added only in SQLite 3.42).
    """
    s = iso.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # Already regex-validated upstream; fall back to the raw string.
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _signals_query(
    *,
    since: str | None,
    until: str | None,
    event: str | None,
    strategy: str | None,
    symbol: str | None,
    side: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """Time/event-filtered read of ``trade_journal.db::signals`` (the audit
    dual-write). Newest-first by ``logged_at_utc``. Read-only (``mode=ro``).

    Each returned row carries the typed columns merged with the parsed
    ``meta`` payload, so callers see the same ``event`` / ``regime`` /
    ``adx_14`` / ``enforced`` / ``cell`` fields the JSONL row had. Typed
    columns win on key collision (they are the canonical projection).

    Missing DB or absent ``signals`` table → empty result with a flag
    (not a 503), matching ``_journal_select``'s fresh-install tolerance and
    surfacing the "dual-write never ran / disabled" case explicitly.
    """
    result: dict[str, Any] = {
        "table": "signals",
        "filters": {
            "since": since, "until": until, "event": event,
            "strategy": strategy, "symbol": symbol, "side": side,
        },
        "limit": limit,
        "offset": offset,
        "rows": [],
        "count": 0,
        "dual_write_present": False,
    }
    if not _DB_PATH.exists():
        return result
    where: list[str] = []
    params: list[Any] = []
    # logged_at_utc is stored as an ISO-8601 string with a stable +00:00
    # offset (log_signal stamps datetime.now(timezone.utc).isoformat()), so
    # a lexicographic >=/<= compare is also chronological. Bound params.
    if since:
        where.append("logged_at_utc >= ?")
        params.append(_normalize_utc_bound(since))
    if until:
        where.append("logged_at_utc <= ?")
        params.append(_normalize_utc_bound(until))
    if strategy:
        where.append("strategy = ?")
        params.append(strategy)
    if symbol:
        where.append("symbol = ?")
        params.append(symbol)
    if side:
        where.append("side = ?")
        params.append(side)
    if event:
        # event lives in the meta JSON blob, not a typed column. json.dumps
        # renders it as `"event": "<name>"`; match that substring. event is
        # charset-validated at the route layer so no LIKE-wildcard smuggling.
        where.append("meta LIKE ?")
        params.append(f'%"event": "{event}"%')
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    sql = (
        "SELECT id, logged_at_utc, strategy, symbol, side, qty, status, "
        "reason, meta FROM signals" + clause +
        # logged_at_utc is a fixed +00:00 isoformat string, so a TEXT sort is
        # chronological — and avoids depending on SQLite datetime() T/Z parsing.
        " ORDER BY logged_at_utc DESC, id DESC LIMIT ? OFFSET ?"
    )
    params.extend([limit, offset])
    try:
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:  # allow-silent: not silent — surfaces no-such-table as an explicit error flag and logs + 503s every other sqlite error (mirrors _journal_select)
        # "no such table: signals" => the dual-write has never run (or was
        # disabled before any write). Surface that explicitly as a non-fatal
        # signal rather than a misleading 503, so the caller learns the
        # table is absent (and can check SIGNAL_DUAL_WRITE_DISABLED).
        if "no such table" in str(exc).lower():
            result["error"] = "signals_table_absent"
            return result
        logger.exception("diag: _signals_query sqlite read failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "signals_query_unavailable",
                "reason": f"sqlite error: {type(exc).__name__}",
            },
        )
    result["dual_write_present"] = True
    out: list[dict[str, Any]] = []
    for r in rows:
        row = dict(r)
        meta_raw = row.pop("meta", None)
        if meta_raw:
            try:
                meta = json.loads(meta_raw)
            except (json.JSONDecodeError, TypeError):
                row["meta_raw"] = meta_raw
            else:
                if isinstance(meta, dict):
                    # Full original payload (event/regime/adx_14/enforced/…)
                    # under the canonical typed columns.
                    row = {**meta, **row}
        out.append(row)
    result["rows"] = out
    result["count"] = len(out)
    return result


def _db_info_payload() -> dict[str, Any]:
    """Return DB metadata for diagnostic cross-referencing of trader vs
    web-api. Resolves the same ``_DB_PATH`` the journal endpoint reads,
    plus inode + size + table list + per-table row count.

    The 2026-05-09 ``order_packages returns []`` mystery surfaced
    because the existing ``journal`` endpoint silently swallowed
    ``sqlite3.Error`` (returns ``[]``) — so a "no such table" or schema
    mismatch was indistinguishable from "table empty". S-067 fixed the
    journal endpoint itself; this endpoint stays as the
    failure-surfacing companion (it returns the per-table error string
    even when the journal endpoint already 503s on the same condition).

    Best-effort: every step is wrapped so a single failure never
    aborts the whole payload. ``error_per_table`` is only populated
    when a SELECT raised; missing keys mean the count succeeded.
    """
    payload: dict[str, Any] = {
        "db_path": str(_DB_PATH),
        "db_path_resolved": None,
        "exists": False,
        "size_bytes": None,
        "inode": None,
        "tables": [],
        "row_counts": {},
        "error_per_table": {},
        "load_error": None,
    }
    try:
        payload["db_path_resolved"] = str(_DB_PATH.resolve())
    except Exception as exc:  # noqa: BLE001
        payload["load_error"] = f"resolve: {type(exc).__name__}: {exc}"
        return payload

    if not _DB_PATH.exists():
        return payload
    payload["exists"] = True
    try:
        st = os.stat(_DB_PATH)
        payload["size_bytes"] = st.st_size
        payload["inode"] = st.st_ino
    except OSError as exc:
        payload["load_error"] = f"stat: {type(exc).__name__}: {exc}"

    try:
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            tables = [
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "ORDER BY name"
                ).fetchall()
            ]
            payload["tables"] = tables
            for tbl in tables:
                try:
                    cur = conn.execute(f"SELECT COUNT(*) FROM {tbl}")
                    payload["row_counts"][tbl] = int(cur.fetchone()[0])
                except sqlite3.Error as exc:
                    payload["error_per_table"][tbl] = (
                        f"{type(exc).__name__}: {exc}"
                    )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        payload["load_error"] = f"connect: {type(exc).__name__}: {exc}"

    return payload


# S-067 follow-up #9: vm_health implementation moved to
# src/web/api/_vm_health.py to remove the diag.py / dashboard.py
# fork. Re-exported under the legacy ``_vm_health`` name so
# tests (e.g. tests/test_web_api_diag.py + the monkeypatching in
# the S-067 silent-empty regression tests) keep working without
# modification.
from src.web.api._vm_health import vm_health as _vm_health  # noqa: E402


def _is_active_batch(units: list[str]) -> dict[str, str]:
    if not units:
        return {}
    try:
        proc = subprocess.run(
            ["systemctl", "is-active", *units],
            capture_output=True,
            text=True,
            timeout=_SYSTEMCTL_TIMEOUT_S,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {u: "unknown" for u in units}
    states = (proc.stdout or "").splitlines()
    return {
        u: (states[i].strip() if i < len(states) else "unknown")
        for i, u in enumerate(units)
    }


def _normalize_journalctl_timestamp(ts: str) -> str:
    """Convert a validated ISO-8601 string into journalctl's universal form.

    journalctl 245 (Ubuntu 20.04) rejects ISO-8601 with the ``T`` separator
    or trailing ``Z`` — it expects ``YYYY-MM-DD HH:MM:SS`` and optionally a
    timezone word like ``UTC``. journalctl 252+ accepts both forms, but the
    live VM still runs the older binary, so passing ``2026-05-11T15:40:00Z``
    verbatim returns rc=1 with no log lines (issue #930).

    Normalize:
      ``2026-05-11T15:40:00Z``        → ``2026-05-11 15:40:00 UTC``
      ``2026-05-11T15:40:00+00:00``   → ``2026-05-11 15:40:00 UTC``
      ``2026-05-11T15:40:00-05:00``   → ``2026-05-11 15:40:00 -05:00``
      ``2026-05-11T15:40:00``         → ``2026-05-11 15:40:00`` (naive, local)
      ``2026-05-11 15:40:00``         → ``2026-05-11 15:40:00`` (passthrough)

    The input is already validated by _ISO_TIMESTAMP_RE at the route layer,
    so we know it's well-formed.
    """
    # T → space
    out = ts.replace("T", " ", 1)
    # Z (or +00:00 / +0000) → UTC suffix (journalctl-native)
    if out.endswith("Z"):
        out = out[:-1] + " UTC"
    elif out.endswith("+00:00") or out.endswith("+0000"):
        # Strip the offset, replace with the UTC word
        out = out.rsplit("+", 1)[0].rstrip() + " UTC"
    return out


def _journalctl_tail(
    unit: str,
    lines: int,
    since: str | None = None,
    until: str | None = None,
    grep: list[str] | None = None,
) -> dict[str, Any]:
    """Journal lines for an allowlisted unit.

    Two modes, both reporting what the cap cost (DIAG-LOG-DEPTH 2026-11-01):

    * TAIL (no since/until/grep): ``journalctl -n lines+1`` -- one extra line so
      "more existed" is detectable. Fast backwards scan, as before.
    * WINDOW (any of since/until/grep): the window is STREAMED forward, ``grep``
      is applied BEFORE the ``lines`` cap, and the last ``lines`` matches are
      kept. ``lines_scanned`` is the denominator, so "0 matches" is distinguishable
      from "did not read" (``read_state`` != ``complete`` => counts are lower bounds).

    Every result carries ``truncated`` (True when any cap dropped matching lines
    or the scan stopped early) plus ``lines_returned`` / ``lines_dropped``.
    """
    canonical = _normalize_unit(unit)
    cmd = ["journalctl", "-u", canonical, "--no-pager", "--output=short-iso"]
    window_mode = bool(since or until or grep)
    if since:
        cmd.extend(["--since", _normalize_journalctl_timestamp(since)])
    if until:
        cmd.extend(["--until", _normalize_journalctl_timestamp(until)])
    base: dict[str, Any] = {"unit": canonical, "lines_requested": lines,
                            "mode": "window" if window_mode else "tail"}
    if since:
        base["since"] = since
    if until:
        base["until"] = until
    if grep:
        base["grep"] = grep
        base["grep_mode"] = "substring_any_ci"

    if window_mode:
        return _journalctl_window(cmd, canonical, lines, grep, base)

    cmd.extend(["-n", str(lines + 1)])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_JOURNALCTL_TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        return {**base, "available": False, "reason": "journalctl_not_found", "lines": []}
    except subprocess.TimeoutExpired:
        return {**base, "available": False, "reason": "timeout", "lines": []}
    output = proc.stdout or ""
    stderr = (proc.stderr or "").strip()
    all_lines = output.splitlines() if output else []
    out_lines = all_lines[-lines:]
    # journalctl rc=1 has overloaded semantics:
    #   * rc=0, stdout=N lines      -> matches found
    #   * rc=1, stdout="", stderr="" -> query valid, just no matching entries
    #   * rc=1, stdout="", stderr=X -> real failure (bad args, perm, etc.)
    #   * rc=0, stdout=""           -> unit has no entries at all
    # Treat empty-stderr rc=1 as "available, just empty" so a legitimate
    # zero-match window doesn't get misreported as a unit-unavailable
    # failure (issue #930).
    available = proc.returncode == 0 or (proc.returncode == 1 and not stderr)
    result: dict[str, Any] = {
        **base,
        "available": available,
        "returncode": proc.returncode,
        "lines": out_lines,
        "lines_returned": len(out_lines),
        # We asked for lines+1: an extra line back means older entries exist
        # beyond this tail. Count of how many is unknown in tail mode (None, not 0).
        "truncated": len(all_lines) > lines,
        "lines_dropped": None if len(all_lines) > lines else 0,
        "hint": ("tail capped; pass since=/until=/grep= to read a window"
                 if len(all_lines) > lines else None),
    }
    if not available and stderr:
        result["stderr"] = stderr[:500]  # truncate; defensive
    return result


def _journalctl_window(cmd: list[str], canonical: str, lines: int,
                       grep: list[str] | None, base: dict[str, Any]) -> dict[str, Any]:
    import tempfile
    import threading
    try:
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errf:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf, text=True,
                                    encoding="utf-8", errors="replace")
            timer = threading.Timer(_JOURNALCTL_TIMEOUT_S, proc.kill)
            timer.start()
            try:
                res = _stream_tail(proc.stdout, lines, grep, _LOG_SCAN_BUDGET_S,
                                   _LOG_SCAN_MAX_LINES)
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                if proc.stdout:
                    proc.stdout.close()
            errf.seek(0)
            stderr = errf.read(2000).strip()
    except FileNotFoundError:
        return {**base, "available": False, "reason": "journalctl_not_found", "lines": []}
    rc = proc.returncode
    stopped_early = res["read_state"] != "complete"
    # rc is -9 when WE killed it after hitting a cap; that is not a failure.
    available = stopped_early or rc == 0 or (rc == 1 and not stderr)
    out: dict[str, Any] = {**base, "available": available, "returncode": rc, **res}
    if res["truncated"]:
        if res["lines_dropped"]:
            out["hint"] = (
                "matching lines were dropped by the lines= cap (oldest dropped); "
                f"narrow since/until/grep or raise lines (max {_MAX_JOURNAL_LINES})"
            )
        else:
            out["hint"] = (
                f"scan stopped early ({res['read_state']}); counts are LOWER BOUNDS "
                "- narrow the window"
            )
    if not available and stderr:
        out["stderr"] = stderr[:500]
    return out


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/snapshot")
def get_snapshot(request: Request, limit: int = _DEFAULT_LIMIT) -> dict[str, Any]:
    _require_diag_token(request)
    n = _clamp(limit, _DEFAULT_LIMIT, _MAX_LIMIT)
    states = _is_active_batch(list(_CANONICAL_UNITS))
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "heartbeat": _heartbeat_snapshot(),
        "status": _status_json_payload(),
        "audit_tail": _audit_tail(n),
        # `/snapshot` keeps its historical bare-list shape for these two
        # keys; the paging provenance is available on `/journal` itself.
        "order_packages": _journal_select("order_packages", n)[0],
        "trades": _journal_select("trades", n)[0],
        "vm_health": _vm_health(),
        "services": [{"unit": u, "state": states.get(u, "unknown")} for u in _CANONICAL_UNITS],
    }


# ---------------------------------------------------------------------------
# BL-20260821-NO-READ-SURFACE-FOR-TIMER-SCHEDULE (workplan 0.6)
#
# Every surface that reports systemd timers reports STATE, never SCHEDULE.
# `/api/diag/services` returns {unit, state, sub_state, active_enter_iso}, so
# `ict-exchange-fills-pull.timer` reads "active" whether it fires HOURLY or
# DAILY -- and the difference between those two was a real, measured defect
# (BL-20260821-ICTSCALP-TP-CROSSED-BOOKED-AS-ESTIMATE: a real-money trade
# crossed its take-profit and was booked at candle_at_close because the fills
# store held nothing recent enough). `systemctl list-timers` is the one command
# that shows the next elapse and it appears in this repo only inside four
# scripts, each scoped to its own single unit, none reachable as a general read.
#
# So a relay-bound session could not answer "how often does this fire" at all,
# and inferred it from unit files that may not match what is installed.
#
# THREE STATES, NEVER COLLAPSED, and the distinction is not academic here:
# MOST of these timers are MONOTONIC (OnBootSec / OnUnitActiveSec), so an empty
# `TimersCalendar` is the CORRECT answer for them, not a failure. Collapsing
# "no calendar" into "could not read" would report two-thirds of the fleet as
# broken; collapsing the other way would report a genuinely unreadable timer as
# scheduleless. Both spellings are therefore read and reported.
_TIMER_PROPS = (
    "TimersCalendar",
    "TimersMonotonic",
    "NextElapseUSecRealtime",
    "NextElapseUSecMonotonic",
    "LastTriggerUSec",
    "ActiveState",
)


def _timer_units() -> list[str]:
    return [u for u in _CANONICAL_UNITS if u.endswith(".timer")]


def _systemctl_show(units: list[str], props: tuple[str, ...]) -> dict[str, dict[str, str]]:
    """`systemctl show -p ... unit...` parsed per unit.

    Returns {} on a missing binary or a timeout -- the CALLER turns that into an
    explicit `could_not_look`, never into an empty schedule. Multiple units emit
    blank-line-separated blocks in the order requested.
    """
    if not units:
        return {}
    args = ["systemctl", "show"]
    for prop in props:
        args += ["-p", prop]
    try:
        proc = subprocess.run(args + units, capture_output=True, text=True,
                              timeout=_SYSTEMCTL_TIMEOUT_S, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {}
    out: dict[str, dict[str, str]] = {}
    blocks = (proc.stdout or "").split("\n\n")
    for i, unit in enumerate(units):
        if i >= len(blocks):
            break
        parsed: dict[str, str] = {}
        for line in blocks[i].splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                parsed[k.strip()] = v.strip()
        if parsed:
            out[unit] = parsed
    return out


@router.get("/timers")
def get_timers(request: Request) -> dict[str, Any]:
    """Per allowlisted timer: its SCHEDULE, not merely its state. Read-only."""
    _require_diag_token(request)
    units = _timer_units()
    shown = _systemctl_show(units, _TIMER_PROPS)
    rows: list[dict[str, Any]] = []
    for unit in units:
        props = shown.get(unit)
        if not props:
            # We could not look. NOT "this timer has no schedule".
            rows.append({
                "unit": unit,
                "read_state": "could_not_look",
                "schedule_state": "unknown",
                "on_calendar": None, "on_monotonic": None,
                "next_elapse_realtime": None, "next_elapse_monotonic": None,
                "last_trigger": None, "state": None,
            })
            continue
        cal = props.get("TimersCalendar") or ""
        mono = props.get("TimersMonotonic") or ""
        if cal:
            schedule_state = "calendar"
        elif mono:
            schedule_state = "monotonic"
        else:
            # Read cleanly and it declares neither -- a real, reportable state.
            schedule_state = "no_schedule"
        rows.append({
            "unit": unit,
            "read_state": "read",
            "schedule_state": schedule_state,
            "on_calendar": cal or None,
            "on_monotonic": mono or None,
            "next_elapse_realtime": props.get("NextElapseUSecRealtime") or None,
            "next_elapse_monotonic": props.get("NextElapseUSecMonotonic") or None,
            "last_trigger": props.get("LastTriggerUSec") or None,
            "state": props.get("ActiveState") or None,
        })
    by_schedule: dict[str, int] = {}
    for r in rows:
        by_schedule[r["schedule_state"]] = by_schedule.get(r["schedule_state"], 0) + 1
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "count": len(rows),
        # Read `read` beside `count`: an all-`could_not_look` payload is a
        # systemctl failure, and must not read as a fleet with no schedules.
        "summary": {"by_schedule_state": by_schedule,
                    "read": sum(1 for r in rows if r["read_state"] == "read"),
                    "could_not_look": sum(1 for r in rows
                                          if r["read_state"] == "could_not_look")},
        "timers": rows,
    }


@router.get("/audit")
def get_audit(request: Request, limit: int = _DEFAULT_LIMIT) -> list[dict[str, Any]]:
    _require_diag_token(request)
    return _audit_tail(_clamp(limit, _DEFAULT_LIMIT, _MAX_LIMIT))


@router.get("/journal")
def get_journal(
    request: Request,
    table: str,
    limit: int = _DEFAULT_LIMIT,
    offset: int = 0,
    envelope: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    """Newest-first page of an allowlisted journal table.

    Params — and this list is EXHAUSTIVE, enforced rather than described
    (see ``_JOURNAL_QUERY_PARAMS``): anything else is a **400**, never a
    silent no-op.

      * ``table``    — one of ``_JOURNAL_TABLES``.
      * ``limit``    — rows per page, clamped to ``_MAX_LIMIT`` (1000).
      * ``offset``   — rows to skip. **This is how you reach history older
                       than the newest page.**
      * ``envelope`` — ``true`` wraps the rows in a dict that also states
                       what was returned (range, total, has_more). Default
                       ``false`` returns the historical bare array.

    **Why this exists (MI-298 / MI-301, measured 2026-09-17 and 2026-09-18).**
    This route took ``table`` + ``limit`` only. FastAPI DISCARDS an undeclared
    query parameter in silence, so ``offset=1000`` was accepted and ignored
    and the caller got a confident, specific, WRONG population — with nothing
    in the response saying so. That is ``UNPROVENANCED DIAGNOSTIC OUTPUT``
    sub-class B (implicit input selection) on the surface most sessions grade
    populations from. Because ids are monotonic and the window is the newest
    ``limit`` rows, the window's FLOOR RISES as the table grows, so the
    reachable population lost its OLDEST rows a little more each day: the
    ``trades`` floor moved 4653 (2026-09-10) → 4701 (09-12) → 4891 (09-18),
    i.e. 238 ids of pre-era history walked out of reach in 8 days while every
    before/after study depended on them.

    **THE 1000-ROW CLAMP IS DELIBERATE AND STAYS.** It is not the bug. It is
    a real bound on an unbounded read against the web-api that shares a
    2-OCPU box with the live trader, and this repo has paid for unbounded
    reads twice (the June 2026 wedges). Measured on the live VM: one
    ``limit=1000`` page of ``order_packages`` is already **4.8 MB**, so a
    5000-row page would be ~24 MB in a single response. The fix is therefore
    PAGING WITHIN the clamp, which is exactly what ``/audit_query`` — in this
    same file — already chose for the same problem: *"``limit`` (≤
    ``_MAX_LIMIT``) + ``offset`` — page back through the full table."* This
    route simply never got that treatment.

    **There is deliberately no ``since``/``until`` here**, and that is a
    refusal rather than an omission. These tables have no single unambiguous
    time column — ``trades`` carries ``timestamp``, ``created_at`` AND
    ``closed_at``; ``order_packages`` carries ``created_at`` AND
    ``updated_at`` — so a date filter would have to PICK one implicitly, which
    is the very sub-class B defect this change exists to remove. A caller who
    passes them is TOLD, and pointed at ``/audit_query``, which filters
    ``signals`` on a single declared column. Adding a date filter here needs
    the column named in the request, and that is a separate decision.

    ⚠️ ``page_stability`` is not decoration. ``order_packages`` is ordered by
    the MUTABLE ``updated_at``, so a multi-page walk of it is not
    snapshot-consistent — a row updated mid-walk moves and can be skipped or
    repeated. Every other table is ordered by its immutable ``id`` and pages
    exactly. Read it before treating a paged pull as a census.
    """
    _require_diag_token(request)
    # Refuse an unsupported parameter rather than discarding it. Ordered
    # AFTER the token check so an unauthenticated caller learns nothing about
    # the vocabulary.
    unsupported = sorted(set(request.query_params.keys()) - _JOURNAL_QUERY_PARAMS)
    if unsupported:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "unsupported_parameter",
                "unsupported": unsupported,
                "supported": sorted(_JOURNAL_QUERY_PARAMS),
                "hint": (
                    "This route pages with limit+offset (newest-first). It has "
                    "no date filter on purpose: these tables carry more than "
                    "one timestamp column, so filtering would have to choose "
                    "one implicitly. For a time-filtered read of the audit "
                    "stream use /api/diag/audit_query, which declares the "
                    "column it filters (signals.logged_at_utc)."
                ),
            },
        )
    effective_limit = _clamp(limit, _DEFAULT_LIMIT, _MAX_LIMIT)
    # Three states, not a boolean: "you got what you asked for", "your ask
    # exceeded the deliberate cap", and "your ask was invalid so the default
    # was substituted" are different facts, and the last one is the quiet way
    # a caller ends up reading a population it never requested.
    if effective_limit == limit:
        limit_state = "as_requested"
    elif limit is not None and limit >= 1:
        limit_state = "clamped_to_max"
    else:
        limit_state = "defaulted_invalid"
    effective_offset = max(0, offset)
    rows, meta = _journal_select(table, effective_limit, effective_offset)
    if not envelope:
        # Default stays a BARE ARRAY, byte-identical to the historical shape.
        # ~15 in-repo consumers parse this response as a JSON array
        # (scripts/ops/system_invariants.py, scripts/research/*, …), so
        # flipping the default would trade one breakage for another. The
        # envelope is opt-in and is named in the 400 above so it is
        # discoverable from the surface itself.
        return rows
    return {
        **meta,
        "limit_requested": limit,
        "limit_state": limit_state,
        "limit_max": _MAX_LIMIT,
        "offset_requested": offset,
        "rows": rows,
    }


@router.get("/audit_query")
def get_audit_query(
    request: Request,
    since: str | None = None,
    until: str | None = None,
    event: str | None = None,
    strategy: str | None = None,
    symbol: str | None = None,
    side: str | None = None,
    limit: int = _DEFAULT_LIMIT,
    offset: int = 0,
) -> dict[str, Any]:
    """Historical, time/event-filtered audit read backed by the
    ``trade_journal.db::signals`` dual-write.

    Unlike ``/audit`` and ``/log_file?name=audit`` — which tail only the last
    ``_MAX_LIMIT`` (1000) lines of ``signal_audit.jsonl`` (~15 min on a busy
    day) — this reaches arbitrary history because the full audit stream is
    mirrored to the indexed ``signals`` table. Use it to pull a specific
    window (``since`` / ``until``) or every row of one event type
    (``event=regime_shadow_gate``) without the tail cap.

    Params:
      * ``since`` / ``until`` — ISO-8601 (``2026-06-01T15:00:00Z``); filter on
        ``logged_at_utc``. Validated against ``_ISO_TIMESTAMP_RE``.
      * ``event`` — match the audit ``event`` field (stored in the ``meta``
        JSON), e.g. ``regime_shadow_gate``, ``vwap_eval``. Charset
        ``[A-Za-z0-9_]+``.
      * ``strategy`` / ``symbol`` / ``side`` — exact-match typed columns.
      * ``limit`` (≤ ``_MAX_LIMIT``) + ``offset`` — page back through the
        full table.

    Rows are newest-first and carry the typed columns merged with the parsed
    ``meta`` payload (``regime`` / ``adx_14`` / ``enforced`` / ``cell`` …).
    Empty ``rows`` with ``dual_write_present: false`` / ``error:
    signals_table_absent`` means the dual-write hasn't populated the table
    (check ``SIGNAL_DUAL_WRITE_DISABLED``).
    """
    _require_diag_token(request)
    for label, value in (("since", since), ("until", until)):
        if value is not None and not _ISO_TIMESTAMP_RE.match(value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "invalid_timestamp",
                    "param": label,
                    "expected": "ISO-8601 like 2026-06-01T15:00:00Z",
                    "got": value,
                },
            )
    if event is not None and not _EVENT_NAME_RE.match(event):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_event",
                "expected": "identifier matching [A-Za-z0-9_]+",
                "got": event,
            },
        )
    return _signals_query(
        since=since,
        until=until,
        event=event,
        strategy=strategy,
        symbol=symbol,
        side=side,
        limit=_clamp(limit, _DEFAULT_LIMIT, _MAX_LIMIT),
        offset=max(0, offset),
    )


@router.get("/db_info")
def get_db_info(request: Request) -> dict[str, Any]:
    """Diagnostic — resolved DB path, inode, table list, row counts.

    Companion to ``/journal``. Surfaces the per-table error string when
    a SELECT raises (``journal`` swallows it as ``[]``). Trader vs
    web-api inode mismatch on the same logical path is the canonical
    signature for the 2026-05-09 ``order_packages returns []`` mystery.
    """
    _require_diag_token(request)
    return _db_info_payload()


@router.get("/status")
def get_status(request: Request) -> dict[str, Any]:
    _require_diag_token(request)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "heartbeat": _heartbeat_snapshot(),
        "status": _status_json_payload(),
        "vm_health": _vm_health(),
    }


@router.get("/services")
def get_services(request: Request) -> list[dict[str, str]]:
    _require_diag_token(request)
    states = _is_active_batch(list(_CANONICAL_UNITS))
    return [{"unit": u, "state": states.get(u, "unknown")} for u in _CANONICAL_UNITS]


@router.get("/ib_state")
def get_ib_state(request: Request) -> dict[str, Any]:
    """IB connection-state legibility (BL-20260707-IB-STATE-LEGIBILITY).

    Read-only view of ``runtime_logs/ib_state.json`` — the per-tick snapshot
    the TRADER process writes of each live ``IBClient``'s connection state
    (``src.units.accounts.ib_client.write_ib_state_file``). Answers, at a
    glance, the question that kept being confusing: is IB connected, and is a
    current failure a TRANSITORY circuit-breaker backoff (``state:breaker_open``,
    ``likely_wedged:false`` — auto-recovers) or a REAL wedge
    (``likely_wedged:true`` — needs a look)?

    ``present:false`` when the trader hasn't written the file yet (e.g. it has
    not dispatched to an IB account since the last restart) or the file is
    unreadable. ``age_seconds`` is how stale the snapshot is — a large value
    while the trader is otherwise ticking means the writer hook isn't running
    (deploy check). Never opens a socket; pure file read. Tier 1.
    """
    _require_diag_token(request)
    out: dict[str, Any] = {
        "present": False,
        "path": str(_IB_STATE_JSON),
        "generated_at": None,
        "age_seconds": None,
        "clients": [],
    }
    if not _IB_STATE_JSON.exists():
        return out
    try:
        with _IB_STATE_JSON.open(encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("diag: ib_state read failed: %s: %s", type(exc).__name__, exc)
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    out["present"] = True
    out["generated_at"] = payload.get("generated_at")
    out["clients"] = payload.get("clients", [])
    # age_seconds is a derived convenience field; a malformed/absent
    # generated_at (ValueError from fromisoformat, TypeError from arithmetic on
    # a non-str) must leave it None, not fail the read. Narrow types only —
    # the payload was already parsed as valid JSON above.
    try:
        gen = payload.get("generated_at")
        if gen:
            out["age_seconds"] = round(
                (datetime.now(timezone.utc) - datetime.fromisoformat(gen)).total_seconds(),
                1,
            )
    except (ValueError, TypeError) as exc:
        logger.warning("diag: ib_state age_seconds compute failed: %s: %s",
                       type(exc).__name__, exc)
    return out


@router.get("/journalctl")
def get_journalctl(
    request: Request,
    unit: str,
    lines: int = _DEFAULT_JOURNAL_LINES,
    since: str | None = None,
    until: str | None = None,
    grep: str | None = None,
) -> dict[str, Any]:
    """Tail systemd-journal lines for an allowlisted unit.

    ``grep`` (DIAG-LOG-DEPTH): ``a|b`` case-insensitive substrings, applied
    BEFORE the ``lines`` cap on the VM side. Response always carries
    ``truncated`` + ``lines_scanned/matched/returned/dropped`` + ``read_state``;
    ``truncated: true`` means matching lines existed that you were not given.

    ``since`` / ``until`` accept ISO-8601 timestamps (``2026-05-10T21:13:00Z``
    or ``2026-05-10 21:13:00``) and forward to journalctl's native
    ``--since`` / ``--until`` flags. Format is strictly validated against
    ``_ISO_TIMESTAMP_RE`` before being passed to the subprocess argv —
    arbitrary strings are rejected with HTTP 400. Without these params
    the endpoint preserves the pre-FU-20260511-001 tail-only behaviour
    (max 2000 lines, recent end of the journal). FU-005 / FU-008 style
    historical-window evidence needs ``?since=`` to reach back hours.
    """
    _require_diag_token(request)
    for label, value in (("since", since), ("until", until)):
        if value is not None and not _ISO_TIMESTAMP_RE.match(value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "invalid_timestamp",
                    "param": label,
                    "expected": "ISO-8601 like 2026-05-10T21:13:00Z",
                    "got": value,
                },
            )
    return _journalctl_tail(
        unit,
        _clamp(lines, _DEFAULT_JOURNAL_LINES, _MAX_JOURNAL_LINES),
        since=since,
        until=until,
        grep=_parse_grep(grep),
    )


# Paths deploy_pull_restart.sh does NOT restart for (its RUNTIME_CHANGES filter).
# Keep in lock-step with that regex: `restart_pending` must mean "a commit the
# deploy would restart for is not loaded", not "the shas differ".
# #15830 widened the deploy's set and this copy was not updated, so
# restart_pending read True on research-only commits (OPS-AUDIT 2026-10-04,
# OA-14); tests/test_diag_restart_pending_lockstep.py now pins the two equal.
_NON_RUNTIME_PATHS_RE = re.compile(
    r"^(docs/|tests/|\.claude/|\.github/|[^/]+\.md$|research/|runtime_logs/"
    r"|scripts/research/|scripts/ci/|comms/research/|comms/strategy_evidence/|comms/macro/"
    r"|comms/(desk|live_review|live_parity|cloud|prop_survival|claude_judgments|reviews|ops|ci|ml-plan|news_alpha|strategy_reviews|reports|data_lake|backups|live_bar|mandate_evidence|perf_followup)/"
    r"|comms/claude_strategy_scores\.jsonl$"
    r"|tools/phone-executor/|tools/phone-probe/|deploy/trainer/|\.gitignore$|\.gitattributes$)"
)
# ...except these scripts/research modules, which the web-api's brief imports
# in-process (OA-16(d), PI-20261004-GCFA5DOR-0010). They stay runtime. Mirrors
# the deploy's IN_PROCESS_CHANGES grep. Same lock-step test as above.
_IN_PROCESS_RUNTIME_PATHS_RE = re.compile(
    r"^scripts/research/(dispatch_queue|e35_bracket_geometry_sweep|m20_fleet_exit_sweep|m20_wf_effective|queue_grade|queue_replenish|queue_throughput|research_queue)\.py$"
)


def _is_runtime_path(line: str) -> bool:
    return bool(line) and (
        not _NON_RUNTIME_PATHS_RE.match(line) or bool(_IN_PROCESS_RUNTIME_PATHS_RE.match(line))
    )


def _restart_pending(running: str, on_disk: str) -> bool | None:
    """True when a RUNTIME path differs between the loaded sha and the checkout.

    Three-way: None means we could not look (unknown sha, or the diff failed,
    e.g. the running sha is absent from a shallow clone) -- never False.
    """
    if running == "unknown" or on_disk == "unknown":
        return None
    if running == on_disk:
        return False
    try:
        out = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", running, on_disk],
            cwd=str(repo_root()),
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("restart_pending: git diff could not run: %s", exc)
        return None
    if out.returncode != 0:
        return None
    return any(_is_runtime_path(line) for line in out.stdout.splitlines())


TRADER_UNIT = "ict-trader-live.service"
WEB_API_UNIT = "ict-web-api.service"


def _trader_running_sha() -> str:
    """The sha the TRADER process loaded (``runtime_status.json::git_sha_running``,
    written by the trader itself). ``"unknown"`` when unreadable -- never the
    checkout, which is what ``git_sha`` in that file means."""
    try:
        st = json.loads((runtime_logs_dir() / "runtime_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unknown"
    sha = st.get("git_sha_running") if isinstance(st, dict) else None
    return str(sha) if sha else "unknown"


@functools.lru_cache(maxsize=4)
def _trader_closure_for(on_disk: str):
    """The deploy's trader closure (committed file UNION a live walk) for the
    checkout at ``on_disk``; cached per sha because the walk takes ~2 s."""
    from scripts.ops.trader_import_closure import deploy_closure
    closure, _notes = deploy_closure(repo_root())
    return closure


def _trader_restart_pending(running: str, on_disk: str) -> bool | None:
    """Per-unit (TRADER-RESTART-GATE): True when the deploy WOULD restart the
    trader for the diff between what the trader loaded and the checkout --
    the same rule as scripts/deploy_pull_restart.sh's trader gate. Three-way:
    None = could not look."""
    if running == "unknown" or on_disk == "unknown":
        return None
    if running == on_disk:
        return False
    try:
        out = subprocess.run(
            ["git", "diff", "--no-renames", "--name-only", running, on_disk],
            cwd=str(repo_root()),
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("trader restart_pending: git diff could not run: %s", exc)
        return None
    if out.returncode != 0:
        return None
    changed = [ln for ln in out.stdout.splitlines() if ln]
    try:
        from scripts.ops.trader_import_closure import classify_path
        closure = _trader_closure_for(on_disk)
    except Exception as exc:  # noqa: BLE001  # allow-silent: no closure is NOT empty -- it falls to the deploy's any-runtime-path restart rule below
        logger.debug("trader restart_pending: closure unavailable: %s", exc)
        closure = None
    if closure is None:
        # The deploy restarts the trader on ANY runtime path when it has no closure.
        return any(not _NON_RUNTIME_PATHS_RE.match(p) for p in changed)
    return any(classify_path(p, closure, _NON_RUNTIME_PATHS_RE) for p in changed)


def _deployed_sha_by_unit() -> dict[str, str | None]:
    """The deploy markers: ``deployed_sha.txt`` (every unit but the trader) and
    ``deployed_sha_trader.txt`` (the trader, TRADER-RESTART-GATE). None = absent.

    Read from ``<repo>/runtime_logs/`` -- where scripts/deploy_pull_restart.sh
    writes them (``${REPO_DIR}/runtime_logs``) -- NOT ``runtime_logs_dir()``,
    which on the live VM resolves to the data dir. OBSERVED 2026-10-15T12:17Z
    (diag issue #18314): reading runtime_logs_dir() returned null for both."""
    out: dict[str, str | None] = {}
    marker_dir = Path(repo_root()) / "runtime_logs"
    for unit, name in ((WEB_API_UNIT, "deployed_sha.txt"), (TRADER_UNIT, "deployed_sha_trader.txt")):
        try:
            out[unit] = (marker_dir / name).read_text(encoding="utf-8").strip() or None
        except OSError:
            out[unit] = None
    return out


_UNIT_CONFIG_PROPS = ("FragmentPath", "DropInPaths", "ActiveEnterTimestamp", "NeedDaemonReload")

#: DIAG-VERSION-TELEGRAM-BOT-SHA: the units whose own start time /api/diag/version reports. The telegram bot runs the ping drainer
#: (src/bot/cloud_notifier.py), so "did it restart on this deploy" is a start-time question; only the web-api and the trader have a
#: running-sha marker, so no sha is claimed for the others.
TELEGRAM_BOT_UNIT = "ict-telegram-bot.service"
VERSION_STARTED_UNITS = (WEB_API_UNIT, TRADER_UNIT, TELEGRAM_BOT_UNIT)


def _parse_systemd_ts(value: str) -> datetime | None:
    """``Thu 2026-11-12 10:20:54 UTC`` -> aware datetime; None when empty/unparseable."""
    parts = (value or "").split()
    # Only UTC is parsed (the VMs run UTC); another zone is "could not look", never a guess.
    if len(parts) != 4 or parts[3] != "UTC":
        return None
    try:
        return datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _unit_started_at(units: list[str], show: Any = None) -> dict[str, str | None]:
    """Per unit, the time systemd last started it (``ActiveEnterTimestamp``) as a UTC ISO string, or None = could not look (no systemctl, a
    timeout, a unit never started, another time zone, an unparseable value). Three-way, never a guess; never raises."""
    show = show or _systemctl_show
    try:
        shown = show(list(units), ("ActiveEnterTimestamp",)) or {}
    except Exception as exc:  # noqa: BLE001  # allow-silent: every unit reads None = could not look
        logger.debug("unit_started_at: systemctl read failed: %s", exc)
        return {u: None for u in units}
    out: dict[str, str | None] = {}
    for unit in units:
        ts = _parse_systemd_ts((shown.get(unit) or {}).get("ActiveEnterTimestamp", ""))
        out[unit] = ts.isoformat() if ts else None
    return out


def _unit_config_pending(units: list[str],
                         show: Any = None,
                         mtime: Any = None) -> dict[str, bool | None]:
    """DEPLOY-UNIT-RESTART-DETECT: per unit, True when its INSTALLED unit file or a
    drop-in is newer than the running process (or systemd says a daemon-reload is
    pending), i.e. the process runs a launch config it never loaded.

    MEASURED 2026-11-12 (#25185): web-api restarted at 10:08:33 on the OLD unit,
    install_systemd_units rewrote it later, and ``restart_pending`` read False
    because running sha == checkout sha. The sha diff cannot see this; the unit
    file's mtime against ``ActiveEnterTimestamp`` can. Three-way, never collapsed:
    None = could not look (no systemctl, unparseable start time, unreadable file).
    """
    show = show or _systemctl_show
    mtime = mtime or (lambda path: os.stat(path).st_mtime)
    shown = show(units, _UNIT_CONFIG_PROPS)
    out: dict[str, bool | None] = {}
    for unit in units:
        props = shown.get(unit)
        if not props:
            out[unit] = None
            continue
        if props.get("NeedDaemonReload", "").lower() == "yes":
            out[unit] = True
            continue
        started = _parse_systemd_ts(props.get("ActiveEnterTimestamp", ""))
        paths = [p for p in [props.get("FragmentPath", "")] + props.get("DropInPaths", "").split() if p]
        if started is None or not paths:
            out[unit] = None
            continue
        try:
            newest = max(mtime(p) for p in paths)
        except OSError:
            out[unit] = None
            continue
        # systemd timestamps are whole seconds: a file written in the same second
        # as the start is not counted as newer.
        out[unit] = newest >= started.timestamp() + 1
    return out


def _either_pending(code: bool | None, config: bool | None) -> bool | None:
    """The code verdict, escalated to True when the launch config says pending.

    A config check that could not look (``None``, e.g. no systemctl) never
    downgrades a known code verdict -- it is reported on its own in
    ``unit_config_pending_by_unit`` -- so the per-unit flag keeps its meaning."""
    if config is True:
        return True
    return code


@router.get("/exit_head_mirror")
def get_exit_head_mirror(request: Request, symbol: str | None = None) -> dict[str, Any]:
    """Read-only listing of the exit-head artifacts the live VM actually holds.

    ``publish_trainer_mirror.sh`` rsyncs ``exit_head/*.json`` from the trainer;
    nothing else could say whether a newly published head ARRIVED, so a session
    waited on a trade to find out. One row per ``*.json`` under
    ``runtime_logs/trainer_mirror/exit_head``: name, size, mtime and (when it
    parses) model_id / tf / family / stage / n_symbols, plus ``has_symbol`` when
    ``symbol`` is given (None = the artifact declares no symbol list, i.e. it is
    not symbol-restricted; never read as False). ``read_state`` is ``complete``
    only when the directory was listed; a missing directory is ``dir_absent`` and
    an unreadable one ``could_not_look`` -- never an empty list."""
    _require_diag_token(request)
    import json as _json

    root = runtime_logs_dir() / "trainer_mirror" / "exit_head"
    out: dict[str, Any] = {"path": str(root), "symbol": symbol, "artifacts": []}
    if not root.exists():
        out["read_state"] = "dir_absent"
        return out
    try:
        files = sorted(root.glob("*.json"))
    except OSError as exc:
        out["read_state"] = "could_not_look"
        out["error"] = str(exc)
        return out
    for f in files:
        row: dict[str, Any] = {"file": f.name}
        try:
            st = f.stat()
            row["size_bytes"] = st.st_size
            row["mtime_utc"] = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
            art = _json.loads(f.read_text(encoding="utf-8"))
            syms = art.get("symbols")
            row.update(
                model_id=art.get("model_id"), tf=art.get("tf"), family=art.get("family"),
                stage=art.get("stage"), n_symbols=len(syms) if syms else None,
            )
            if symbol:
                row["has_symbol"] = (str(symbol).upper() in syms) if syms else None
            row["read_state"] = "parsed"
        except (OSError, ValueError) as exc:
            row["read_state"] = "could_not_parse"
            row["error"] = str(exc)[:200]
        out["artifacts"].append(row)
    out["n_files"] = len(files)
    out["read_state"] = "complete"
    return out


@router.get("/version")
def get_version(request: Request) -> dict[str, Any]:
    """Diagnostic — git SHA + captured timestamp of the running web-api
    process. Used by ``scripts/deploy_pull_restart.sh`` to assert that
    a post-deploy restart actually rolled the running code forward
    (the 2026-05-09 24h-stale-code incident shipped because nothing
    in the deploy chain confirmed the running web-api had rebooted).

    Returns ``git_sha`` resolved by the same helper that powers
    ``runtime_logs/runtime_status.json::git_sha`` so the value is consistent
    between read sources. ``"unknown"`` is a legitimate value on
    sandbox / dev hosts without git available; the deploy script
    treats ``unknown`` as a soft failure.
    """
    _require_diag_token(request)
    on_disk = _resolve_git_sha()
    # Three-way, never collapsed: None = we could not look (see _restart_pending).
    restart_pending = _restart_pending(_RUNNING_GIT_SHA, on_disk)
    trader_sha = _trader_running_sha()
    trader_pending = _trader_restart_pending(trader_sha, on_disk)
    unit_cfg = _unit_config_pending([WEB_API_UNIT, TRADER_UNIT])
    return {
        # The sha the RUNNING process was loaded from -- captured once at
        # import. This is what the field name and this endpoint's whole
        # purpose have always claimed, and what deploy_pull_restart.sh
        # compares against.
        "git_sha": _RUNNING_GIT_SHA,
        # The sha currently checked out in the working tree, resolved live.
        # A pull advances this WITHOUT restarting anything.
        "git_sha_on_disk": on_disk,
        # True when a RUNTIME-path change (not docs/tests/.claude/.github/
        # top-level md) sits between the running sha and the checkout -- the
        # 2026-05-09 incident state. False when the shas differ only by files
        # the deploy skips restarts for (FIX-SA-11). None = could not look.
        "restart_pending": restart_pending,
        # PER UNIT (TRADER-RESTART-GATE): the deploy may leave the trader on an
        # older sha whose loaded code is identical, so the trader has its own
        # running sha and its own pending flag. Same three-way None.
        "trader_git_sha": trader_sha,
        # A unit is pending when its CODE differs (sha diff above) OR its installed
        # launch config (unit file / drop-in) is newer than the running process
        # (DEPLOY-UNIT-RESTART-DETECT; the cause is in unit_config_pending_by_unit).
        "restart_pending_by_unit": {
            WEB_API_UNIT: _either_pending(restart_pending, unit_cfg.get(WEB_API_UNIT)),
            TRADER_UNIT: _either_pending(trader_pending, unit_cfg.get(TRADER_UNIT)),
        },
        "unit_config_pending_by_unit": unit_cfg,
        "deployed_sha_by_unit": _deployed_sha_by_unit(),
        # DIAG-VERSION-TELEGRAM-BOT-SHA: when systemd last started each unit (None = could not look); the telegram bot is listed here because it
        # runs the ping drainer and has no running-sha marker of its own.
        "unit_started_at_by_unit": _unit_started_at(list(VERSION_STARTED_UNITS)),
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/alerts")
def get_alerts_ledger(
    request: Request,
    since: str | None = None,
    kind: str | None = None,
    channel: str | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    """Mirror of ``GET /api/bot/alerts`` (the alert ledger, ALERT-LEDGER-TO-MANAGER)
    for ``diag_fetch.sh``. ``read_state`` first: ``could_not_look`` is never 0 alerts."""
    _require_diag_token(request)
    from src.web.api.routers.alerts import read_ledger
    return read_ledger(since, kind, channel, limit)


@router.get("/nt8_queue")
def get_nt8_queue(
    request: Request,
    account: str | None = None,
    status_filter: str | None = None,
    trade_id: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """READ-ONLY view of the NinjaTrader bridge queue (the VM<->laptop order queue) for ``diag_fetch.sh``.

    ``GET /api/bot/nt8/requests`` and ``/results`` need the laptop's ``X-NT8-Bridge-Token`` and are not a read surface
    for sessions: ``requests`` is also the laptop's heartbeat and marks work delivered. This route only SELECTs
    (``mode=ro``): every request with its stored RESULT lines, counts, heartbeats, host live state, equity and open
    needs-attention rows. ``read_state`` is ``read`` | ``absent`` | ``could_not_look`` (never an empty queue)."""
    _require_diag_token(request)
    from src.units.accounts.nt8.bridge_store import read_queue
    return read_queue(account=account, status=status_filter, trade_id=trade_id, limit=limit)


@router.get("/log_file")
def get_log_file(
    request: Request,
    name: str,
    lines: int = _DEFAULT_LIMIT,
    grep: str | None = None,
) -> dict[str, Any]:
    """Tail of an allowlisted log file.

    ``grep`` (DIAG-LOG-DEPTH): ``a|b`` case-insensitive substrings applied BEFORE
    the ``lines`` cap (a timestamp prefix such as ``2026-11-01T11`` selects a
    window in the timestamped logs). The file is STREAMED, not slurped, and the
    response always says what the cap cost: ``truncated`` (True => matching lines
    existed that are not in ``lines``), ``lines_scanned`` (whole-file
    denominator), ``lines_matched``, ``lines_returned``, ``lines_dropped``,
    ``limit_state`` and ``read_state`` (!= ``complete`` => counts are lower bounds).
    """
    _require_diag_token(request)
    if name not in _LOG_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "unknown_log_file", "allowed": sorted(_LOG_FILES.keys())},
        )
    alts = _parse_grep(grep)
    n = _clamp(lines, _DEFAULT_LIMIT, _MAX_LIMIT)
    if n == lines:
        limit_state = "as_requested"
    elif lines is not None and lines >= 1:
        limit_state = "clamped_to_max"
    else:
        limit_state = "defaulted_invalid"
    path = _LOG_FILES[name]
    if not path.exists():
        return {"name": name, "path": str(path), "present": False, "lines": []}
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            res = _stream_tail(fh, n, alts, _LOG_SCAN_BUDGET_S)
    except OSError as exc:
        return {
            "name": name,
            "path": str(path),
            "present": True,
            "error": str(exc),
            "lines": [],
        }
    out: dict[str, Any] = {
        "name": name,
        "path": str(path),
        "present": True,
        "size_bytes": path.stat().st_size,
        "lines_requested": lines,
        "limit_state": limit_state,
        "limit_max": _MAX_LIMIT,
        **res,
    }
    if alts:
        out["grep"] = alts
        out["grep_mode"] = "substring_any_ci"
    if res["truncated"]:
        out["hint"] = ("older matching lines were dropped by the lines= cap; add grep= "
                       "(e.g. a timestamp prefix) to narrow, or /log_aggregate for counts"
                       if res["lines_dropped"] else
                       "scan stopped early; counts are LOWER BOUNDS")
    return out


# ---------------------------------------------------------------------------
# /log_aggregate (PI-20261004-4GA8WQPA-0003) -- the multi-day reader a 1000-line
# /log_file TAIL cannot be. bybit_coverage_soak.jsonl (83 MB) and
# position_read_state_soak.jsonl (136 MB) grow far faster than 1000 lines per
# day, so their tail spans ONE UTC day while their closing criteria are
# multi-day ("rows across >= 3 distinct UTC days", "at least one
# verdicts_differ=true row"). Until this existed those soaks could only be
# graded could-not-look. It streams the WHOLE file once and returns counts only
# -- never row content -- so it is no wider a read than /log_file.
# ---------------------------------------------------------------------------
_AGG_FIELD_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_AGG_MAX_FIELDS = 6
_AGG_MAX_VALUES = 20          # distinct values kept per field before "(other)"
_AGG_TIME_BUDGET_S = 25.0     # whole-file scan must not hold a worker forever
_AGG_DAY_KEYS = ("logged_at_utc", "ts", "logged_at", "timestamp")


def _agg_day(row: dict) -> str | None:
    for k in _AGG_DAY_KEYS:
        v = row.get(k)
        if isinstance(v, str) and len(v) >= 10 and v[4] == "-" and v[7] == "-":
            return v[:10]
    return None


def aggregate_jsonl(path: Path, fields: list[str], count_true: list[str],
                    account_key: str = "account_id",
                    time_budget_s: float = _AGG_TIME_BUDGET_S) -> dict[str, Any]:
    """Stream ``path`` once; per UTC day count rows, per account, the value
    distribution of each of ``fields`` and the rows where each of ``count_true``
    is truthy-and-nonzero.

    ``read_state`` is ``complete`` or ``time_budget_hit``; the latter means the
    counts are a LOWER BOUND over the lines scanned, never the whole file, and a
    caller must not read an absent day as "no rows that day". Lines that are not
    a JSON object are counted in ``unparseable_lines`` and rows with no
    parseable timestamp in ``rows_without_day`` -- neither is silently dropped.
    """
    t0 = time.monotonic()
    days: dict[str, dict[str, Any]] = {}
    scanned = unparseable = no_day = 0
    state = "complete"
    # Rotated siblings (oldest first, gz or plain) then the live file, so a
    # multi-day aggregate survives writer-side rotation (VM-DISK-GROWTH-20261102).
    from src.utils.jsonl_rotate import open_rotated, rotated_siblings
    handles = [(p, True) for p in rotated_siblings(path)] + [(path, False)]

    def _rows():
        for hp, rot in handles:
            try:
                fh = open_rotated(hp) if rot else hp.open("rb")
            except OSError:
                if rot:
                    continue  # rotated file gzipped/pruned between glob and open
                raise
            with fh:
                try:
                    yield from fh
                except (OSError, EOFError):
                    continue  # truncated gz (still being written) -- partial rows counted

    for raw in _rows():
        scanned += 1
        if scanned % 2000 == 0 and time.monotonic() - t0 > time_budget_s:
            state = "time_budget_hit"
            break
        try:
            row = json.loads(raw)
        except ValueError:
            unparseable += 1
            continue
        if not isinstance(row, dict):
            unparseable += 1
            continue
        day = _agg_day(row)
        if day is None:
            no_day += 1
            continue
        d = days.setdefault(day, {"rows": 0, "by_account": {}, "values": {}, "true_counts": {}})
        d["rows"] += 1
        acct = row.get(account_key)
        if acct is not None:
            d["by_account"][str(acct)] = d["by_account"].get(str(acct), 0) + 1
        for f in fields:
            if f in row:
                bucket = d["values"].setdefault(f, {})
                key = json.dumps(row[f], sort_keys=True) if not isinstance(row[f], str) else row[f]
                if key not in bucket and len(bucket) >= _AGG_MAX_VALUES:
                    key = "(other)"
                bucket[key] = bucket.get(key, 0) + 1
        for f in count_true:
            v = row.get(f)
            if v is True or (isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0):
                d["true_counts"][f] = d["true_counts"].get(f, 0) + 1
    return {
        "read_state": state,
        "scanned_lines": scanned,
        "unparseable_lines": unparseable,
        "rows_without_day": no_day,
        "distinct_utc_days": len(days),
        "first_day": min(days) if days else None,
        "last_day": max(days) if days else None,
        "days": {k: days[k] for k in sorted(days)},
        "elapsed_s": round(time.monotonic() - t0, 3),
    }


@router.get("/log_aggregate")
def get_log_aggregate(
    request: Request,
    name: str,
    fields: str = "",
    count_true: str = "",
    account_key: str = "account_id",
) -> dict[str, Any]:
    """Whole-file, counts-only aggregate of an allowlisted ``.jsonl`` log,
    grouped by UTC day (see the block comment above). ``fields`` and
    ``count_true`` are CSV lists of top-level keys (``[A-Za-z0-9_]``, at most 6
    each); e.g. ``name=bybit_coverage_soak&fields=mode,binding&count_true=
    verdicts_differ``. Row content is never returned."""
    _require_diag_token(request)
    if name not in _LOG_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "unknown_log_file", "allowed": sorted(_LOG_FILES.keys())},
        )
    f_list = [x.strip() for x in fields.split(",") if x.strip()]
    t_list = [x.strip() for x in count_true.split(",") if x.strip()]
    for k in (*f_list, *t_list, account_key):
        if not _AGG_FIELD_RE.match(k):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail={"error": "bad_field_name", "field": k})
    if len(f_list) > _AGG_MAX_FIELDS or len(t_list) > _AGG_MAX_FIELDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"error": "too_many_fields", "max": _AGG_MAX_FIELDS})
    path = _LOG_FILES[name]
    if not path.exists():
        return {"name": name, "path": str(path), "present": False}
    if path.suffix != ".jsonl":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"error": "not_jsonl", "name": name})
    try:
        agg = aggregate_jsonl(path, f_list, t_list, account_key)
    except OSError as exc:
        return {"name": name, "path": str(path), "present": True, "error": str(exc)}
    return {"name": name, "path": str(path), "present": True,
            "size_bytes": path.stat().st_size, **agg}


@router.get("/shadow_stats")
def get_shadow_stats(
    request: Request,
    model_id: str | None = None,
    stage: str | None = None,
    since: str | None = None,
) -> dict[str, Any]:
    """Token-gated mirror of GET /api/bot/shadow/stats for diag-relay access.

    FU-20260516-001: /api/bot/shadow/stats is not under /api/diag/ so the
    vm-diag-snapshot relay cannot reach it. This endpoint exposes the same
    aggregate shadow-prediction stats through the authenticated diag surface
    so Layer-2 health reviews can cross-tab audit actionable signals against
    shadow prediction counts without requiring SSH.

    DELEGATES to the public handler rather than re-deriving the rows
    (BL-20260812-DIAG-SHADOW-STATS-MISSING-SOAK-BASIS). This route used to build
    its own row dicts, and when #8774 added the soak-start disclosure
    (`soak_start_basis`) plus the registry-sourced recovery (`soak_started_at` /
    `soak_days`) to the public handler, THIS mirror silently kept serving the
    undisclosed `first_seen` -- on the ONLY surface a relay-bound session can
    reach, which is the surface this endpoint exists for. Measured live on
    2026-08-12 (diag #8800): all 30 models reported `first_seen` inside a
    ~2-minute band at the log's rotation boundary, and BOTH advisory heads had
    been promoted BEFORE it (sol-...-fc-pcv-v2 2026-08-02, btc-...-fc-pcv-v2
    2026-08-04), so their soak read ~6.0 days against a genuinely longer one --
    exactly the `log_censored` case, invisible here.

    A second copy of "what is a soak start" would be free to drift from the one
    the promotion gate reads, so there is now one definition and this is a thin
    auth wrapper around it.
    """
    _require_diag_token(request)
    try:
        from src.web.api.routers.shadow import stats as _shadow_stats
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "shadow_inspector_unavailable", "detail": str(exc)},
        ) from exc
    # The public handler owns `since` parsing (and its 400 on a bad value), the
    # log-path resolution, the log_coverage envelope, and the registry lookup.
    return _shadow_stats(model_id=model_id, stage=stage, since=since)


@router.get("/exchange_positions")
async def get_exchange_positions(
    request: Request,
    account_id: str | None = None,
    symbol: str | None = None,
    deadline_s: float = 8.0,
) -> dict[str, Any]:
    """Read-only **exchange-side** open positions per account — the BROKER's
    truth, not the journal.

    Added 2026-06-19 (BL-20260618-RECONCILE-DUP residual / BL-20260619): a
    web/PM session has no other way to confirm whether a journal orphan
    actually exists on the broker before any cleanup. This mirrors
    ``get_account_balances`` exactly — it opens a brief read-only client per
    account via ``account_open_positions`` (the same primitive the live
    reconciler calls each tick), so it adds no new connection class and places
    NO order. The call is offloaded to the dedicated single-worker
    account-read executor (``src.web.api._account_read_executor``) rather
    than invoked directly — ``account_open_positions``'s IB branch is a
    synchronous, event-loop-driving call that is unsafe to run directly on
    this coroutine's thread (uvicorn's already-running loop); see that
    module's docstring for the full incident writeup
    (BL-20260706-IBCONCURRENCY).

    ``account_id`` filters to one account. Per-account ``positions`` is:
      * ``null``  — could-not-read (logged-out IB gateway / missing creds /
        SDK error). NOT the same as flat.
      * ``[]``    — genuinely flat on the exchange.
      * ``[{symbol, side, size, entry_price, unrealised_pnl}, ...]`` — live.

    ``symbol`` (OI-20260913-A-BYBIT2-HEDGE-BOOK-IS-NEVER-FETCHED, 2026-09-27)
    narrows to one instrument AND changes how it is read. Before it existed an
    appended ``&symbol=`` was accepted and IGNORED — the payload was
    byte-identical — so a session that did not diff the two responses would
    have "checked" a symbol on nothing. Now, per account:

      * **Bybit** — ``symbol_books`` carries a symbol-scoped venue read
        (``account_bybit_symbol_books``): every book on the symbol, zero-size
        rows included, with ``books_read`` naming which ``positionIdx`` the
        venue answered with (both 1 and 2 on a hedge symbol) and
        ``hedge_books_missing`` naming any it did not. This does NOT go
        through the settleCoin page, which is the read that omits a hedge
        symbol's second book. ``positions`` is the normal account read,
        filtered to the symbol, so the two can be compared in one response.
      * **Other venues** — ``positions`` filtered to the symbol;
        ``symbol_books`` is ``null`` with ``symbol_read`` saying why.

    ``requested_symbol`` is echoed so a reader can prove the parameter was
    honoured. Still places, modifies and cancels nothing.

    **Parallel, with a per-account deadline** (row DIAG-EXCHANGE-POSITIONS-SLOW,
    2026-11-14). Accounts used to be read one after another, and the all-accounts
    form passed the proxy's 30 s upstream limit (HTTP 502 for every caller). Now
    non-IB accounts are read side by side on ``run_account_read_parallel``. IB
    accounts stay on the single-worker ``run_account_read`` lane
    (BL-20260706-IBCONCURRENCY), concurrently with the rest. Each account gets
    ``deadline_s`` (default 8, clamped 1..25), and each row carries
    ``read_state``:
      * ``ok``: read answered with a position list (``[]`` = flat);
      * ``could_not_look``: read answered but ``positions`` is ``null`` (the
        venue helper could not read, or does not model the venue);
      * ``timed_out``: no answer within the deadline (positions ``null``);
      * ``error``: the read raised (``error`` names it).
    ``elapsed_s`` is per account. One slow account never fails or stalls the call.

    Tier 1 — read-only, token-gated, best-effort per account.
    """
    _require_diag_token(request)
    want_symbol = (symbol or "").strip().upper() or None
    try:
        from src.units.accounts.clients import account_bybit_symbol_books
        from src.units.ui.data_loaders import account_open_positions, list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_exchange_positions: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_exchange_positions", list_accounts, account_id)
    try:
        deadline = min(max(float(deadline_s), 1.0), 25.0)
    except (TypeError, ValueError):
        deadline = 8.0

    async def _read(acc: Any, fn: Any, *args: Any) -> Any:
        # Offloaded (BL-20260706-IBCONCURRENCY): IB on the single-worker lane,
        # everything else on the parallel lane. Never call the helper directly.
        runner = run_account_read if is_ib_account(acc) else run_account_read_parallel
        return await asyncio.wait_for(runner(fn, acc, *args), timeout=deadline)

    async def _one(acc: Any) -> dict[str, Any]:
        aid = (acc or {}).get("account_id")
        t0 = time.monotonic()
        positions: Any = None
        err: str | None = None
        read_state = "ok"
        try:
            positions = await _read(acc, account_open_positions)
        except asyncio.TimeoutError:
            read_state = "timed_out"
            err = f"timed_out after {deadline:g}s"
            logger.warning("get_exchange_positions: %s timed out after %ss", aid, deadline)
        except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (read_state error + positions=null), logged; one account must not fail the call
            read_state = "error"
            err = f"{type(exc).__name__}: {exc}"
            logger.warning("get_exchange_positions: %s raised %s", aid, exc)
        row: dict[str, Any] = {
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
        }
        if want_symbol is not None:
            if isinstance(positions, list):
                positions = [
                    p for p in positions
                    if str((p or {}).get("symbol") or "").upper() == want_symbol
                ]
            is_bybit = ((acc or {}).get("exchange") or "").lower() == "bybit"
            books: Any = None
            books_err: str | None = None
            if is_bybit:
                try:
                    books = await _read(acc, account_bybit_symbol_books, want_symbol)
                except asyncio.TimeoutError:
                    books_err = f"timed_out after {deadline:g}s"
                    logger.warning(
                        "get_exchange_positions: %s symbol read %s timed out", aid, want_symbol)
                except Exception as exc:  # noqa: BLE001  # allow-silent: surfaced in the row (symbol_read=could_not_look + error), logged
                    books_err = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "get_exchange_positions: %s symbol read %s raised %s",
                        aid, want_symbol, exc)
            # collapsed-state: could_not_look — forwards the venue helper's
            # `query_state` VERBATIM into `symbol_read` (rows_returned / no_rows
            # reach the response unchanged); the one branch of its own is the
            # raised-read `could_not_look`.
            row["symbol_read"] = (
                "not_bybit" if not is_bybit
                else (books or {}).get("query_state") if isinstance(books, dict)
                else "could_not_look"
            )
            row["symbol_books"] = books
            row["symbol_books_error"] = books_err
        # null = could-not-read; [] = flat; list = live positions.
        row["positions"] = positions
        row["count"] = len(positions) if isinstance(positions, list) else None
        # collapsed-state: could_not_look — the read returned but the venue
        # helper gave no position list (None = could not read, or a venue it
        # does not model, e.g. ninjatrader). Labelling that "ok" read as a clean
        # read (HEALTH-20261202-NT8-HEALTH-VISIBILITY (a)).
        if read_state == "ok" and positions is None:
            read_state = "could_not_look"
            err = err or "venue helper returned no position list (could not read, or venue not modelled)"
        row["error"] = err
        row["read_state"] = read_state
        row["elapsed_s"] = round(time.monotonic() - t0, 3)
        return row

    wanted = [acc for acc in accounts
              if not account_id or (acc or {}).get("account_id") == account_id]
    out: list[dict[str, Any]] = list(await asyncio.gather(*(_one(acc) for acc in wanted)))
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "requested_symbol": want_symbol,
        "deadline_s": deadline,
        "accounts": out,
    }


@router.get("/venue_session")
async def get_venue_session(
    request: Request,
    account_id: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Read-only **IB venue-session verdict + the evidence behind it**.

    Closes BL-20260817-VENUE-SESSION-HAS-NO-READ-SURFACE. The venue gate
    (`src/runtime/ib_trading_hours.py`, shipped #9693) is fail-permissive on
    ``unknown`` — it PLACES and logs a WARNING — and it runs ONLY on a close.
    So on a book that is holding rather than exiting it can be permanently
    unknown while behaving indistinguishably from a working gate on an open
    venue: measured 2026-08-17 as ~24h deployed with zero closes attempted, so
    the question that matters most about the change was unanswerable by waiting.

    **``tz_source`` is the field this route exists for.** ``zoneinfo`` and
    ``pytz`` both yield a working tzinfo, so ``state: "open"`` proves the
    timezone resolved but not THROUGH WHAT. ``US/Eastern`` and ``US/Central``
    are tzdata legacy links absent from slim installs — measured raising in this
    repo's sandbox while ``America/New_York`` resolves — and COMEX/CME report
    precisely those, so on such a host every futures contract rides the ``pytz``
    fallback. That is fine today and one dependency prune from the gate going
    permanently ``unknown``. ``tz_resolved_name`` shows the alias that actually
    worked, so ``US/Eastern`` served as ``America/New_York`` is visible rather
    than assumed.

    ``graded_field`` / ``close_would_send_outside_rth`` report the FUT/STK split
    the close applies (a future is graded on ``tradingHours`` and transmits
    ``outsideRth=True``; an equity is graded on ``liquidHours`` and does not), so
    the verdict can be checked against the flag the order actually carries rather
    than assumed to match.

    Per-account ``session`` is three-state, never collapsed, with ``read_state``
    naming which: ``not_ib`` (nothing to read) · ``could_not_look``
    (``session: null`` — gateway unreachable, dry/shelved, breaker open) ·
    ``session_read`` (a real verdict, itself one of open/closed/unknown).
    A ``could_not_look`` is NOT a closed venue.

    Opens a brief read-only client, places NO order, and cannot refuse a trade.
    Offloaded to the single-worker account-read executor for the same reason
    ``ib_open_orders`` is (BL-20260706-IBCONCURRENCY). Tier 1.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_ib_venue_session
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_venue_session: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_venue_session", list_accounts, account_id)

    out: list[dict[str, Any]] = []
    for acc in accounts:
        aid = (acc or {}).get("account_id")
        if account_id and aid != account_id:
            continue
        ex = ((acc or {}).get("exchange") or "unknown").lower()
        is_ib = ex in ("interactive_brokers", "ib")
        sess: Any = None
        err: str | None = None
        if is_ib:
            try:
                sess = await run_account_read(account_ib_venue_session, acc, symbol)
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (error + session=null), logged; one account must not fail the call
                err = f"{type(exc).__name__}: {exc}"
                logger.warning("get_venue_session: %s raised %s", aid, exc)
        out.append({
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
            "mode": (acc or {}).get("mode"),
            "read_state": (
                "not_ib" if not is_ib
                else "session_read" if isinstance(sess, dict)
                else "could_not_look"
            ),
            "session": sess,
            "error": err,
        })
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "requested_symbol": symbol,
        "count": len(out),
        "accounts": out,
    }


# The id lives in a module constant so it is never split across a line break.
# A wrapped backlog id reads as a DANGLING REFERENCE to artifact-validity-guard,
# and "tracked by BL-X" where BL-X resolves to nothing is worse than silence.
_STALE_READ_BACKLOG_ID = "BL-20260826-DIAG-IB-OPEN-ORDERS-SERVES-A-STALE-MONOTONIC-ORDER-VIEW"


@router.get("/ib_open_orders")
async def get_ib_open_orders(
    request: Request,
    account_id: str | None = None,
) -> dict[str, Any]:
    """Read-only **IB open orders** per account — what the broker is actually
    holding, not a verdict derived from it.

    Closes BL-20260814-NO-IB-OPEN-ORDERS-READ-SURFACE. IB order state had two
    consumers in the codebase and both REDUCE it before anyone sees it:
    ``IBClient.has_protective_orders`` → a boolean, ``protection_coverage`` →
    a covered quantity. Neither can be contradicted from outside, so when the
    MGC take-profit was silently cancelled the coverage read said "covered"
    and no session could ask which orders existed. That stripped take-profit
    sat undetected for seven days. This endpoint reduces nothing.

    Per-account ``orders`` is three-state, never collapsed:

    * ``null``  — **could not look** (non-IB account, gateway unreachable,
      breaker open, ``ib_port`` unset, or a dry/shelved account we never
      dial). NOT the same as "no orders".
    * ``[]``    — the read succeeded and returned no rows. ⚠️ NOT "a confirmed
      clean read" — see the staleness caveat below.
    * ``[{...}]`` — the rows: ``symbol``/``local_symbol``/``sec_type``,
      ``order_id``/``perm_id``, ``order_type``, ``action``,
      ``total_quantity``, ``aux_price``/``lmt_price``, ``oca_group``, ``tif``,
      ``parent_id``, ``status``, ``filled``/``remaining``.

    ``read_state`` names WHICH of the three a row is (``orders_read`` /
    ``could_not_look`` / ``not_ib``) so a consumer never has to infer it from
    a null, and ``count`` is ``null`` — never ``0`` — when we could not look.

    ⚠️ **THIS ROUTE CAN RETURN ORDERS THAT ARE ALREADY CANCELLED.** Until that
    is fixed, ``orders_read`` means "we read this client's order book", NEVER
    "this is what the broker currently holds". Measured 2026-08-26 on
    ``ib_paper``: after order 447 was cancelled, four reads here kept returning
    it while two fresh-client reads did not — the two views differed by exactly
    the cancelled pair and agreed on all six other orders.

    Mechanism and the specified fix:
    ``BL-20260826-DIAG-IB-OPEN-ORDERS-SERVES-A-STALE-MONOTONIC-ORDER-VIEW``.
    ``IBClient._open_trades`` reads ib_insync's ACCUMULATED ``Trade`` cache and
    ``reqAllOpenOrders`` only ADDS — nothing prunes an order absent from the
    response — so a cancel this client did not submit never updates its local
    status and the view only ever GROWS.

    The envelope carries ``stale_read_caveat`` so a MACHINE consumer sees this
    too, not only a human reading a docstring. Removing that field is part of
    the fix's done-condition.

    The ENFORCING path is unaffected, and the distinction matters:
    ``order_monitor._check_broker_naked_ib_positions`` grades with
    ``ib_client_for(readonly=False)`` — the trader's OWN client, which
    submitted the brackets and does receive their cancel callbacks. Naked
    detection and the over-cover page are sound; what is affected is any human
    or session reasoning about live IB order state from this route.

    Reads account-wide via ``reqAllOpenOrders`` (IB order visibility is
    per-client-session, so a readonly client's own ``openTrades()`` would miss
    the trader's brackets entirely). Opens a brief read-only client per
    account and places NO order. Offloaded to the single-worker account-read
    executor for the same reason ``exchange_positions`` is — the IB branch
    drives ib_insync's own event loop and is unsafe on this coroutine's thread
    (BL-20260706-IBCONCURRENCY).

    Tier 1 — read-only, token-gated, best-effort per account.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_ib_open_orders
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_ib_open_orders: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_ib_open_orders", list_accounts, account_id)

    out: list[dict[str, Any]] = []
    for acc in accounts:
        aid = (acc or {}).get("account_id")
        if account_id and aid != account_id:
            continue
        ex = ((acc or {}).get("exchange") or "unknown").lower()
        is_ib = ex in ("interactive_brokers", "ib")
        orders: Any = None
        err: str | None = None
        if is_ib:
            try:
                orders = await run_account_read(account_ib_open_orders, acc)
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (error + orders=null), logged; one account must not fail the call
                err = f"{type(exc).__name__}: {exc}"
                logger.warning("get_ib_open_orders: %s raised %s", aid, exc)
        out.append({
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
            "mode": (acc or {}).get("mode"),
            # Three states, never collapsed — a null `orders` means we could
            # not look, and `count` stays null rather than reporting 0 orders
            # on an account we never reached.
            "read_state": (
                "not_ib" if not is_ib
                else "orders_read" if isinstance(orders, list)
                else "could_not_look"
            ),
            "orders": orders,
            "count": (len(orders) if isinstance(orders, list) else None),
            "error": err,
        })
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "count": len(out),
        "accounts": out,
        # A KNOWN-DEFECTIVE-ROUTE marker, not a permanent field: this view
        # can carry orders that were already cancelled, so `orders_read`
        # means "we read the order book", never "this is what the broker
        # holds now". DELETE THIS KEY as part of landing the fresh-client
        # fix tracked by _STALE_READ_BACKLOG_ID; a caveat that outlives its
        # defect is the desensitized-alarm shape.
        "stale_read_caveat": (
            "may include orders already cancelled by another client - "
            "verify a specific order against a fresh client before acting "
            "on its absence or presence (see " + _STALE_READ_BACKLOG_ID + ")"
        ),
    }


# ---------------------------------------------------------------------------
# BL-20260821-NO-BYBIT-ACCOUNT-IDENTITY-READ-SURFACE (workplan 0.6)
#
# THE GATING QUESTION for T.2 (pairs hedge mode): `bybit_portfolio` is ALSO
# demo. If it shares a demo UID with `bybit_1`, switching a symbol's position
# mode on `bybit_1` hits BOTH books -- so the hedge-mode design's "scope it
# per-symbol on bybit_1" safety argument would not hold.
#
# config/accounts.yaml cannot settle it. Distinct key ENV VARS prove two key
# pairs exist; they do NOT prove two ACCOUNTS. Two keys can be issued under one
# UID, and a sub-account key carries its own key id while sharing its parent's
# book. So the question was answerable only by asking the venue -- and nothing
# asked it. That is why a prior handoff carried this as "operator-blocked" when
# it is a missing Tier-1 read.
#
# THREE STATES, NEVER COLLAPSED: identity_read / could_not_look / not_bybit.
# And the null discipline is explicit here because Bybit will hand back an
# EMPTY STRING for a field it declines to populate: an empty string or a zero
# is normalised to None and graded could_not_look, never reported as a UID. A
# falsy-but-present UID compared against another falsy-but-present UID would
# read as "these two accounts share an identity", which is the precise wrong
# answer this route exists to prevent.
_IDENTITY_READ = "identity_read"
_IDENTITY_COULD_NOT_LOOK = "could_not_look"
_IDENTITY_NOT_BYBIT = "not_bybit"


def _clean_uid(value: Any) -> str | None:
    """A UID, or None. `""`, `"0"`, `0` and whitespace are NOT identities."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "0":
        return None
    return text


def _bybit_identity(client: Any) -> dict[str, Any]:
    """`userID` + `parentUid` for one bybit account. Read-only; places no order.

    `get_api_key_information` -> /v5/user/query-api. A partial answer (one field
    present, the other blank) is still `identity_read` for what it got, with the
    missing half None -- reporting the whole read as failed would discard a UID
    the venue did give us.
    """
    try:
        resp = client.get_api_key_information()
    except Exception as exc:  # noqa: BLE001  # allow-silent: surfaced in the row
        return {"read_state": _IDENTITY_COULD_NOT_LOOK, "user_id": None,
                "parent_uid": None, "is_sub_account": None,
                "error": f"{type(exc).__name__}: {exc}"}
    result = ((resp or {}).get("result") or {})
    uid = _clean_uid(result.get("userID"))
    parent = _clean_uid(result.get("parentUid"))
    if uid is None and parent is None:
        # The call answered and carried no identity at all -- we still cannot
        # say who this account is, so it is could_not_look, not a clean read.
        return {"read_state": _IDENTITY_COULD_NOT_LOOK, "user_id": None,
                "parent_uid": None, "is_sub_account": None,
                "error": "no_uid_in_response"}
    return {
        "read_state": _IDENTITY_READ,
        "user_id": uid,
        "parent_uid": parent,
        # A sub-account reports a parentUid DIFFERENT from its own userID.
        # None when either half is missing -- never guessed from one.
        "is_sub_account": (parent != uid) if (uid and parent) else None,
        "error": None,
    }


@router.get("/broker_account_status")
def get_broker_account_status(
    request: Request,
    account_id: str | None = None,
) -> dict[str, Any]:
    """Read-only **broker account authorization** flags per account — answers
    *"can this account actually place an order?"*, distinct from whether its
    creds merely authenticate for reads.

    Added 2026-07-01 (BL-20260701-ALPACA-STATUS-VISIBILITY): when an Alpaca
    order returned 401/403 ``unauthorized`` while ``/api/bot/accounts/balances``
    showed ``api_ok:true``, no read path exposed WHY — the balance snapshot only
    proves ``GET /v2/account`` succeeded, NOT that the account is trade-enabled.
    This surfaces the account object's authorization flags so a "reads OK,
    orders blocked" split is one diag call instead of a code trace.

    ``status_flags`` is populated for **Alpaca** accounts (the broker whose
    account object carries these flags): ``status`` (ACTIVE / restricted),
    ``trading_blocked``, ``account_blocked``, ``trade_suspended_by_user``,
    ``transfers_blocked``, ``shorting_enabled``, ``crypto_status``. Other
    exchanges return ``supported:false`` (no analogous per-account flag set).
    Per account:

      * ``status_flags`` ``null`` + ``error`` — could-not-read (creds/host/SDK).
      * ``status_flags`` populated — the broker's live authorization state.

    **Bybit arm (added 2026-08-13, BL-20260701-BYBIT-AVAILABLE-FIELD).** Bybit
    has no analogous flag set, so ``status_flags`` stays null and ``supported``
    stays false — but a bybit row carries ``available_margin``, the answer to a
    question that previously had **no read surface anywhere**: which branch the
    available-margin read took. That value is the input to the sizer's margin
    pre-flight cap, and when it is not the venue's own figure the cap silently
    sizes from total equity — counting the initial margin already pledged to
    open positions as though it were free. Three states, never collapsed:

      * ``read_state: "venue_available"`` (``is_broker_truth``) — the
        account-level ``totalAvailableBalance``. The only measured one.
      * ``read_state: "deprecated_withdrawable"`` (``is_substitute``) — the
        account-level field was absent and the per-coin ``availableToWithdraw``
        was used: a withdrawal-eligibility figure Bybit deprecated for UNIFIED
        accounts on 2025-01-09, standing in for new-order margin.
      * ``read_state: "unavailable"`` (``could_not_look``) — the call raised or
        neither field was present. **Not** "the account has no margin".

    Opens a brief read-only client per account via ``alpaca_client_for`` /
    ``bybit_client_for`` (the same factories the executor uses, so each
    resolves the account's OWN live key+secret pair); places NO order —
    ``get_wallet_balance`` is a read. Tier 1 — read-only, token-gated.
    """
    _require_diag_token(request)
    try:
        from src.units.ui.data_loaders import list_accounts
        from src.units.accounts.clients import alpaca_client_for
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_broker_account_status: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_broker_account_status", list_accounts, account_id)

    out: list[dict[str, Any]] = []
    for acc in accounts:
        aid = (acc or {}).get("account_id")
        if account_id and aid != account_id:
            continue
        exchange = ((acc or {}).get("exchange") or "").lower()
        row: dict[str, Any] = {
            "account_id": aid,
            "exchange": exchange,
            "mode": (acc or {}).get("mode"),
            "account_class": (acc or {}).get("account_class"),
            # NOTE: `supported` means "this exchange exposes an account-
            # authorization FLAG SET", i.e. it qualifies `status_flags` and
            # nothing else. It is deliberately NOT widened to cover the Bybit
            # arm below — a bybit row carries `available_margin` while
            # `status_flags` genuinely stays null, so flipping `supported` true
            # for bybit would make the field describe a payload it is not
            # about (sub-class A of the diagnostic-provenance rule). Read
            # `available_margin is not None` for the bybit half.
            "supported": exchange == "alpaca",
            "status_flags": None,
            "available_margin": None,
            # BL-20260821-NO-BYBIT-ACCOUNT-IDENTITY-READ-SURFACE. `not_bybit`
            # is "there is nothing to read here", which is a different fact
            # from "we tried and failed" -- a non-bybit row must never read as
            # an unreadable bybit one.
            "identity": {"read_state": _IDENTITY_NOT_BYBIT, "user_id": None,
                         "parent_uid": None, "is_sub_account": None,
                         "error": None},
            "error": None,
        }
        if exchange == "alpaca":
            try:
                client = alpaca_client_for(acc)
                if client is None:
                    row["error"] = "not_configured"  # creds env unset
                else:
                    row["status_flags"] = client.account_status()
                    if row["status_flags"] is None:
                        row["error"] = "read_failed"
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row; one account must not fail the call
                row["error"] = f"{type(exc).__name__}: {exc}"
                logger.warning("get_broker_account_status: %s raised %s", aid, exc)
        elif exchange == "bybit":
            # Bybit has no account-authorization flag set like Alpaca's, so
            # `status_flags` stays null here. What it DOES have — and what had
            # no read surface at all until 2026-08-13 — is which branch the
            # available-margin read took. That is the input to the sizer's
            # margin pre-flight cap, and when it is not the venue figure the
            # cap silently sizes from total equity, counting initial margin
            # already pledged to open positions as if it were free.
            #
            # Three states, never collapsed (see execute.read_linear_available_
            # balance): venue_available = broker truth; deprecated_withdrawable
            # = a SUBSTITUTE wearing the label; unavailable = we could not look.
            # A caller reading only `available_usd` cannot tell them apart,
            # which is exactly why establishing what had happened on bybit_2
            # took a proof by contradiction across four diag pulls — see
            # BL-20260813-ICTSCALP-BTC-BYBIT2-BALANCE-REJECTS (whole id on one
            # line: artifact-validity-guard reads a wrapped id as a DIFFERENT,
            # unfiled id, and it is right to).
            #
            # Read-only: get_wallet_balance places no order.
            try:
                from src.units.accounts.clients import bybit_client_for
                from src.units.accounts.execute import (
                    AVAILABLE_STATE_DEPRECATED,
                    AVAILABLE_STATE_UNAVAILABLE,
                    AVAILABLE_STATE_COIN_DERIVED,
                    AVAILABLE_STATE_VENUE,
                    read_linear_available_balance,
                    read_linear_margin_fields,
                )

                client = bybit_client_for(acc)
                if client is None:
                    row["error"] = "not_configured"  # creds env unset
                    row["identity"] = {
                        "read_state": _IDENTITY_COULD_NOT_LOOK,
                        "user_id": None, "parent_uid": None,
                        "is_sub_account": None, "error": "not_configured"}
                else:
                    row["identity"] = _bybit_identity(client)
                    value, read_state, detail = read_linear_available_balance(client)
                    row["available_margin"] = {
                        "read_state": read_state,
                        "available_usd": value,
                        "detail": detail,
                        # Spelled out per state so a reader never has to infer
                        # the semantics from the enum name alone. These four
                        # PARTITION the read states — adding a state without a
                        # flag here would make it read as "none of the above",
                        # which is the collapse this contract exists to stop.
                        "is_broker_truth": read_state == AVAILABLE_STATE_VENUE,
                        "is_coin_derived": read_state == AVAILABLE_STATE_COIN_DERIVED,
                        "is_substitute": read_state == AVAILABLE_STATE_DEPRECATED,
                        "could_not_look": read_state == AVAILABLE_STATE_UNAVAILABLE,
                    }
                    # Margin fields + the per-coin block are reported on EVERY
                    # read, not only when the available read failed
                    # (BYBIT1-AVAILABLE-USD-ZERO, 2026-10-28): bybit_1 reads a
                    # valid venue_available figure of 0.00 while equity is ~122k
                    # and positionIM is ~12k, and with the fields shown only on
                    # failure nothing could say where the other ~100k went.
                    # Read-only; the sizer still does not consume them.
                    fields, ferr = read_linear_margin_fields(client)
                    row["margin_fields"] = fields
                    row["margin_fields_error"] = ferr
                    if read_state == AVAILABLE_STATE_UNAVAILABLE:
                        row["error"] = "available_margin_unreadable"
                        # On a FAILED read these matter most: bybit_2's
                        # response carries totalAvailableBalance PRESENT-but-
                        # EMPTY next to a populated totalEquity and
                        # totalInitialMargin — so the inputs for a derived
                        # available figure are already on the wire. Reported
                        # here so that derivation can be CHECKED against the
                        # independently-reconstructed journal figure before
                        # any code is built on it. Nothing computes from these
                        # yet; interpreting them is an order-path change.
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row; one account must not fail the call
                row["error"] = f"{type(exc).__name__}: {exc}"
                logger.warning("get_broker_account_status: %s raised %s", aid, exc)
        out.append(row)
    # T.2 STEP 0 answered by MEASUREMENT rather than inference: group the
    # accounts that were actually read by the UID the venue reported. Only rows
    # with read_state == identity_read participate -- an unreadable account
    # cannot be shown to share OR not share a UID, and lumping it in either
    # direction would manufacture the answer. `unread_bybit_accounts` is the
    # denominator that keeps a partial grouping from reading as complete.
    uid_groups: dict[str, list[str]] = {}
    unread: list[str] = []
    for r in out:
        if r["exchange"] != "bybit":
            continue
        ident = r.get("identity") or {}
        if ident.get("read_state") != _IDENTITY_READ:
            unread.append(r["account_id"])
            continue
        uid = ident.get("user_id")
        if uid:
            uid_groups.setdefault(uid, []).append(r["account_id"])
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "accounts": out,
        "bybit_identity_summary": {
            "uid_groups": uid_groups,
            "shared_uid_groups": {u: a for u, a in uid_groups.items() if len(a) > 1},
            "unread_bybit_accounts": unread,
        },
    }


@router.get("/bybit_wallet_truth")
def get_bybit_wallet_truth(
    request: Request,
    account_id: str | None = None,
    days: int = 30,
    by_day: bool = False,
) -> dict[str, Any]:
    """**Live** account-level wallet truth for Bybit, from the venue's own
    transaction log — the read surface for the API figure that replaced a
    hand-pasted CSV (operator directive 2026-08-31).

    ``src/runtime/broker_truth.py`` records the authoritative realized figure
    for an account whose per-row journal cannot be trusted, and it was populated
    from an operator's UM export — so it FROZE on 2026-07-13 while ``bybit_2``
    kept trading, leaving 59 closed real-money trades with no wallet-truth
    counterpart (``BL-20260830-BROKER-TRUTH-LEDGER-STALE-59-REAL-MONEY-CLOSES-UNRECONCILED``).
    The rows are now pulled hourly by
    ``scripts/ops/pull_bybit_transaction_log.py``; this route recomputes the
    same quantity from them on demand.

    ⚠️ **THIS IS THE COMMITTED LEDGER'S LIVE SIBLING, NOT ITS REPLACEMENT IN
    THE CONSUMER PATH — YET.** ``/api/bot/trades/closed``'s ``journalTrust``
    still reads the frozen file. Switching that read is a separate, reviewable
    change that should follow a first live pull being INSPECTED here; shipping
    both at once would swap the authority for a number nobody had looked at.

    ⚠️ **Read ``state``, never the money alone.** Four states, never collapsed
    (``src/runtime/bybit_wallet_truth.py``): ``measured_api`` · ``no_rows_in_window``
    (we looked; the window is empty — a real observation) · ``unreadable``
    (we could not look) · ``not_pulled`` (nothing has ever been stored for this
    account — emphatically NOT "no P&L"). ``realized_usd`` is ``None``, never
    ``0.0``, unless the state is ``measured_api``; a genuinely flat window
    reports a measured ``0.0``, which is a different fact.

    ⚠️ ``non_usd_rows`` / ``currencies_seen`` are the denominator for the USD
    figure: coin rows are COUNTED and REPORTED, never converted (a rate we do
    not hold would be FABRICATED precision) — so a partial answer can never read
    as a complete one.

    Pure read: one read-only SQLite open on the venue-truth store, no socket, no
    order path, cannot refuse a trade. Tier 1.
    """
    _require_diag_token(request)
    import time as _time

    out: list[dict[str, Any]] = []
    try:
        from src.runtime import bybit_wallet_truth as _wt
        from src.runtime.exchange_accounts import live_bybit_fill_accounts
        from src.runtime.exchange_fills_store import list_transaction_log

        end_ms = int(_time.time() * 1000)
        start_ms = end_ms - max(int(days), 1) * 86_400_000
        accounts = [
            a for a in live_bybit_fill_accounts()
            if account_id is None or a.account_id == account_id
        ]
        for acct in accounts:
            try:
                rows = list_transaction_log(
                    acct.account_id, since_ms=start_ms, until_ms=end_ms
                )
            except Exception as exc:  # noqa: BLE001  # allow-silent: this is the OPPOSITE of a silent empty -- the failure is converted into the DECLARED `unreadable` state carrying its reason, never into [] or 0.0. Collapsing 'we could not read the store' into 'the account was flat' is the exact defect bybit_wallet_truth's four states exist to prevent, and one account's store error must not blind the others.
                out.append(
                    _wt.compute_wallet_truth(
                        acct.account_id, None,
                        window_start_ms=start_ms, window_end_ms=end_ms,
                        unreadable_reason=f"store_read_failed: {exc}",
                    ).as_dict()
                )
                continue
            v = _wt.compute_wallet_truth(
                acct.account_id, rows,
                window_start_ms=start_ms, window_end_ms=end_ms,
            )
            d = v.as_dict()
            if by_day:
                # Per-UTC-day series for the journal-vs-wallet delta
                # (LEDGER-REFRESH); sums to the headline `realized_usd`.
                d["daily"] = _wt.daily_buckets(rows)
            if not rows:
                # The store holding nothing for this account is ambiguous from
                # the store alone: never pulled, or pulled and genuinely empty.
                # The puller has run for zero accounts before first deploy, so
                # NOT_PULLED is the honest reading until a row exists.
                d["state"] = _wt.STATE_NOT_PULLED
                d["reason"] = "no rows stored for this account in this window"
            out.append(d)
    except Exception as exc:  # noqa: BLE001  # allow-silent: returns `error` + `count: None` (never 0, never an empty accounts list read as 'no accounts'), so a broken route is distinguishable from a venue with nothing to report. A diag read must not 500 the surface an operator uses to diagnose.
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "error": f"{type(exc).__name__}: {exc}",
            "accounts": [],
            "count": None,
        }
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "window_days": days,
        "count": len(out),
        "accounts": out,
    }


@router.get("/funding_settlements")
def get_funding_settlements(
    request: Request,
    account_id: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """Last ``limit`` per-settlement funding rows per Bybit account, with each
    store's last-pulled-at and a ``read_state`` (BYBIT2-FUNDING-SETTLEMENT-READ).

    Projects over the EXISTING venue-truth store (no new table): primary source
    ``bybit_transaction_log`` rows of type SETTLEMENT (hourly puller), cross-read
    against ``exchange_funding`` (daily puller). ``read_state`` is one of
    ``measured`` | ``no_rows_in_window`` | ``not_pulled`` | ``unreadable`` --
    a count/sum is ``None`` unless measured, never ``0``. ``last_pulled_at`` is the
    funding puller's last RUN time (marker file; ``None`` = unknown), and
    ``newest_insert_at`` the store's newest ``inserted_at`` (a quiet account
    inserts nothing, so that alone reads stale).

    Pure read (read-only SQLite open); no socket, no order path. Tier 1.
    """
    _require_diag_token(request)
    import sqlite3 as _sqlite3

    limit = max(1, min(int(limit), 200))
    out: list[dict[str, Any]] = []
    try:
        from src.runtime.exchange_accounts import live_bybit_fill_accounts
        from src.runtime.exchange_fills_store import get_fills_db_path

        db = get_fills_db_path()
        try:
            import json as _json
            run_at = _json.loads((db.parent / "exchange_funding_last_run.json").read_text()).get("run_at")
        except Exception:  # noqa: BLE001  # allow-silent: marker absent/unreadable -> run_at None, reported as such
            run_at = None
        accounts = [
            a for a in live_bybit_fill_accounts()
            if account_id is None or a.account_id == account_id
        ]
        for acct in accounts:
            aid = acct.account_id
            row: dict[str, Any] = {"account_id": aid}
            try:
                conn = _sqlite3.connect(f"file:{db}?mode=ro", uri=True)
                conn.row_factory = _sqlite3.Row
                try:
                    pulled = conn.execute(
                        "SELECT MAX(inserted_at) m, COUNT(*) n FROM bybit_transaction_log "
                        "WHERE account_id=?", (aid,)).fetchone()
                    rows = conn.execute(
                        "SELECT txn_time, txn_time_ms, funding, change_usd, symbol "
                        "FROM bybit_transaction_log WHERE account_id=? AND "
                        "UPPER(txn_type)='SETTLEMENT' ORDER BY txn_time_ms DESC LIMIT ?",
                        (aid, limit)).fetchall()
                    fpulled = conn.execute(
                        "SELECT MAX(inserted_at) m, COUNT(*) n, MAX(funding_time) t "
                        "FROM exchange_funding WHERE account_id=?", (aid,)).fetchone()
                    frows = conn.execute(
                        "SELECT funding_time, funding_usd, symbol FROM exchange_funding "
                        "WHERE account_id=? ORDER BY datetime(funding_time) DESC LIMIT ?",
                        (aid, limit)).fetchall()
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001  # allow-silent: converted to the declared `unreadable` state carrying its reason; one account must not blind the others
                row.update(read_state="unreadable", reason=f"{type(exc).__name__}: {exc}",
                           last_pulled_at=None, settlements=None)
                out.append(row)
                continue
            import time as _t
            now_ms = int(_t.time() * 1000)
            settlements = [
                {"funding_time": r["txn_time"], "txn_time_ms": r["txn_time_ms"],
                 "funding_usd": r["funding"] if r["funding"] is not None else r["change_usd"],
                 "symbol": r["symbol"]} for r in rows]
            if not pulled["n"]:
                state = "not_pulled"
            elif not settlements:
                state = "no_rows_in_window"
            else:
                state = "measured"
            newest = settlements[0]["txn_time_ms"] if settlements else None
            row.update(
                read_state=state,
                last_pulled_at=pulled["m"],
                newest_settlement_age_h=(
                    round((now_ms - newest) / 3_600_000, 2) if newest else None),
                settlements_last_24h=(
                    sum(1 for s in settlements
                        if s["txn_time_ms"] and now_ms - s["txn_time_ms"] <= 86_400_000)
                    if state == "measured" else None),
                settlements=settlements if state == "measured" else None,
                exchange_funding={
                    "read_state": ("not_pulled" if not fpulled["n"] else "measured"),
                    "last_pulled_at": run_at,
                    "newest_insert_at": fpulled["m"],
                    "newest_funding_time": fpulled["t"],
                    "rows": [dict(r) for r in frows] if fpulled["n"] else None,
                },
            )
            out.append(row)
    except Exception as exc:  # noqa: BLE001  # allow-silent: returns `error` + `count: None`, never an empty list read as 'no accounts'
        return {"captured_at": datetime.now(timezone.utc).isoformat(),
                "error": f"{type(exc).__name__}: {exc}", "accounts": [], "count": None}
    return {"captured_at": datetime.now(timezone.utc).isoformat(),
            "requested_account_id": account_id, "limit": limit,
            "count": len(out), "accounts": out}


@router.get("/exposure")
def get_exposure(
    request: Request,
    account_id: str | None = None,
) -> dict[str, Any]:
    """Per-account **gross exposure** — the measurement, served from a path
    enforcement never reads.

    Added 2026-08-09. PR #8665 made ``RiskManager.report()["exposure"]`` emit
    ALWAYS (rather than only once a ceiling was declared) so that an operator
    choosing ``max_gross_exposure_pct`` could see the number FIRST. It shipped
    without a read surface: the block reached ``TradingAccount.status()`` via
    ``**risk_report`` and the sole consumer — the Telegram ``/accounts_status``
    renderer — never referenced the key. Written and never read, which is worse
    than absent, because a reviewer sees the field and assumes something acts on
    it (the shape ``provenance-consumer-guard`` exists to catch). This route is
    the missing half.

    Serves the **identical** ``report()["exposure"]`` dict from the real
    ``TradingAccount`` objects — deliberately NOT a reconstruction from balances
    + open rows. A parallel computation would be a second definition of
    "exposure" free to drift from the enforcing one, and would be reported under
    a label describing the code path it is NOT (sub-class B of the
    diagnostic-provenance rule).

    Three states, never collapsed — mirroring
    ``src/units/accounts/exposure.py``:

      * ``policy_declared: false`` — no ceiling declared. There may still be a
        measurement; that is the useful case and the reason this exists.
      * ``measured: false`` — we could not look. ``unmeasured_reason`` names the
        missing input. **Not** the same as flat.
      * ``exposure_multiple: 0.0`` — we looked; the account is flat.

    **Connection-free**: ``observe_exposure()`` reads equity from the balance
    snapshot and notional from the journal, so this opens no broker socket and
    places no order. Cannot refuse a trade — it never consults policy to
    compute, only to report what was declared. Tier 1, token-gated.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts import load_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_exposure: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "accounts_unavailable", "detail": str(exc)},
        ) from exc

    try:
        accounts = load_accounts() or []
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_exposure: load_accounts failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "load_accounts_failed", "detail": str(exc)},
        ) from exc

    out: list[dict[str, Any]] = []
    for acct in accounts:
        aid = getattr(acct, "name", None) or getattr(acct, "account_id", "?")
        if account_id and aid != account_id:
            continue
        row: dict[str, Any] = {
            "account_id": aid,
            "exchange": getattr(acct, "exchange", None),
            "account_class": getattr(acct, "account_class", None),
            "exposure": None,
            "error": None,
        }
        try:
            rm = getattr(acct, "risk_manager", None)
            if rm is None:
                row["error"] = "no_risk_manager"
            else:
                # The SAME call the enforcing side reports through. If this ever
                # needs to become something else, the fix is in report(), not a
                # second copy here.
                row["exposure"] = rm.report().get("exposure")
        except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row; one account must not fail the call
            row["error"] = f"{type(exc).__name__}: {exc}"
            logger.warning("get_exposure: %s raised %s", aid, exc)
        out.append(row)

    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "count": len(out),
        "accounts": out,
    }


@router.get("/position_telemetry")
def get_position_telemetry(
    request: Request,
    limit: int = 500,
    strategy: str | None = None,
) -> dict[str, Any]:
    """M31 **P3** — the read half of the position-telemetry record.

    P2 shipped the writer and NOTHING read it back. That is the
    ``exit_price_source`` shape this repo already paid for (written in 12 files,
    branched on in one, and it produced a "-$6,358 exit leak" that did not
    exist), and §8 of the M31 decisions doc names it as P3's own failure signal:
    *"rows accruing a month with no consumer."* This route is the first
    consumer.

    It is deliberately **not** a second copy of
    ``/api/bot/db/table/position_telemetry`` — that already dumps the rows. It
    adds the three things the TABLE CANNOT SAY, resolved through
    ``src.runtime.position_telemetry`` so this surface and ``/api/bot/positions``
    can never drift into two answers:

    * **``lifecycle``** — is this row FINAL? The table is UPSERT-on-
      ``order_package_id`` with **no status column**: when a trade closes its row
      simply stops being updated, so a closed row is byte-shaped like an open
      one. The only in-table hint is a staler ``updated_at``, which is **not a
      signal** — a quiet leg and a closed leg both go stale. Measured 2026-08-17:
      14 rows, **13 open + 1 closed**, and the closed one (trade 4697,
      ``trend_donchian_sol_4h``) was findable only via this join. Four states,
      never collapsed: ``open`` / ``closed`` / ``unknown_no_trade_id`` (the
      package never filled) / ``unknown_trade_absent`` (a trade id the trades
      table does not have).
    * **``finality_source``** — WHICH evidence decided that, which is a
      different question from the verdict and must not be folded into it.
      ``"stamped"`` = the close path wrote ``terminal_state='final'`` on the row
      itself (the Tier-2 terminal writer, 2026-08-17, closing
      ``PB-20260817-TELEMETRY-HAS-NO-TERMINAL-SNAPSHOT``) · ``"derived_join"`` =
      finality came only from the ``trades`` join, so the row PREDATES the
      writer · ``"not_final"`` = still in flight · ``"unknown"`` = we could not
      look (no trade id, or a trade id ``trades`` does not have).
      **Read ``summary.by_finality_source`` beside ``final_rows``:** a
      ``final_rows`` count that is entirely ``derived_join`` on rows closed
      AFTER the writer deployed means the close hook is not firing — a
      condition the split makes visible and a bare count hides. A consumer
      reading the table DIRECTLY (Data Explorer, an ad-hoc query, a future
      lever) sees only the stamp, never the join, which is exactly why the
      stamp had to exist.
    * **``peak_pct_of_cap``** — how close the trade EVER got to its venue
      ceiling. The stored ``pct_of_cap`` is computed from ``open_r``, i.e. where
      it is NOW. Both are right for what they name; only this one answers "was
      the ceiling ever approached", which is the M31 P4 Check-A quantity.
    * **``arm_reach``** — can this row's declared lever arm be reached under
      this row's own ceiling at all? ``arm_r > cap_r`` means the lever cannot
      fire on this trade however it goes
      (``BL-20260816-TRAIL-DECAY-ARM-R-SITS-ABOVE-THE-VENUE-TP-CAP``). Four
      states: ``reachable`` / ``unreachable`` / ``no_arm_declared`` /
      ``unmeasured``.

    ⚠️ **``peak_r`` is a LOWER BOUND on true MFE, on every row** — the last
    write precedes the close by up to one exit-loop pass, and a bar extreme
    cannot see an intrabar excursion (hence ``peak_provenance: estimated``,
    never ``measured``). ``peak_r_is_lower_bound: true`` is stamped on every row
    so a consumer cannot average or gate on it without meeting that fact.

    Read ``summary.final_rows`` beside any distribution claim — the
    ``max_multiple``/``measured_n`` discipline. A statistic over closed rows is
    not a statistic over the fleet.

    **Observe-only.** Reads one read-only SQLite connection, opens no socket,
    places no order, and cannot refuse a trade. A lever that READS this to
    change an exit is **M31 P5 and Tier-3**. Tier 1, token-gated.
    """
    _require_diag_token(request)
    try:
        from src.runtime.position_telemetry import read_records
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503
        logger.warning("get_position_telemetry: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "telemetry_unavailable", "detail": str(exc)},
        ) from exc
    return read_records(limit=limit, strategy=strategy)


@router.get("/open_packages")
def get_open_packages(request: Request) -> dict[str, Any]:
    """LTR-11 -- every OPEN order package and every OPEN trade row, in one cheap read.

    ``/journal?table=trades`` is newest-first with a 1000-row clamp, so finding an open trade that
    opened months ago meant paging ~1.4 MB per page to offset 2000 (measured by hand on 2026-10-25:
    the costliest step of assembling the live-review decision packet). This filters in SQL.

    * ``packages`` -- ``order_packages`` rows with ``status = 'open'`` (id, leg, symbol, direction,
      entry/sl/tp, ``meta``, timestamps).
    * ``open_trades`` -- ``trades`` rows with ``status = 'open'`` (one per account carrying a package).
    * ``counts`` and ``db_state`` say what was read; ``db_state: db_absent`` is "could not look", never
      an empty set.

    A package that is closed in ``order_packages`` while an account still holds it (a prop ticket, a
    missed close) appears here only through its ``open_trades`` row, so the caller reconciles the two.
    One read-only SQLite connection, no socket, no order path. Tier 1, token-gated.
    """
    _require_diag_token(request)
    if not _DB_PATH.exists():
        return {"db_state": "db_absent", "packages": [], "open_trades": [], "counts": None}
    pkg_cols = ("order_package_id, strategy_name, symbol, direction, entry, sl, tp, status, close_reason, "
                "created_at, updated_at, linked_trade_id, meta")
    trade_cols = ("id, order_package_id, account_id, account_class, strategy_name, symbol, direction, "
                  "entry_price, stop_loss, take_profit_1, timestamp, status")
    try:
        conn = sqlite3.connect(f"file:{_DB_PATH}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            packages = [dict(r) for r in conn.execute(
                f"SELECT {pkg_cols} FROM order_packages WHERE status = 'open' ORDER BY updated_at DESC")]
            trades = [dict(r) for r in conn.execute(
                f"SELECT {trade_cols} FROM trades WHERE status = 'open' ORDER BY id DESC")]
        finally:
            conn.close()
    except sqlite3.Error as exc:  # allow-silent: not silent -- logged with its stack and re-raised as a 503 (mirrors _journal_select); never folded into an empty set
        logger.exception("diag: open_packages sqlite read failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "open_packages_unavailable", "detail": f"{type(exc).__name__}: {exc}"},
        ) from exc
    return {"db_state": "read", "packages": packages, "open_trades": trades,
            "counts": {"packages": len(packages), "open_trades": len(trades)}}


@router.get("/position_path_history")
def get_position_path_history(
    request: Request,
    order_package_id: str | None = None,
    trade_id: str | None = None,
    strategy: str | None = None,
    since: str | None = None,
    limit: int = 2000,
) -> dict[str, Any]:
    """EXIT-PATH-TELEMETRY-LIVE — the per-bar PATH of each open position.

    ``position_telemetry`` (above) holds ONE upserted row per package, so a
    trade's trajectory is overwritten bar by bar. ``position_path_history`` is
    its append-only twin: one row per (package, bar), projected from the same
    record on the same pass, plus ``mae_r``, ``sl_r``/``tp_r`` and ATR/ADX. It
    is the live side of the in-trade exit model's parity check (row
    IN-TRADE-EXIT-MODEL).

    Filter by ``order_package_id`` or ``trade_id`` to get one trade's path in
    BAR order; otherwise rows are newest-written first. ``present: false`` =
    the table does not exist yet (not "no rows"). ``peak_r``/``mae_r`` are
    bar-extreme reconstructions — ESTIMATED, never measured. ``passes`` says
    how many exit-loop passes a bar row summarises; ``atr_source`` says
    whether ATR is the trail's own (``monitor``), recomputed
    (``computed_wilder14``), or ``unavailable``.

    BRACKET-ADVISOR-SHADOW: ``advisor_sl_r``/``advisor_tp_r`` are the stop and
    target a confirmed-but-undeclared lever WOULD set on that bar (same harness
    functions; ``src/runtime/bracket_advisor.py``), ``advisor_source`` names the
    lever and its evidence version, and ``advisor_state`` says why a value is
    absent (enum in the envelope's ``advisor_states``). All four NULL = the
    advisor did not run on that row. No exit path reads them.

    Observe-only: one read-only SQLite connection, no socket, no order path.
    Tier 2.5, token-gated.
    """
    _require_diag_token(request)
    try:
        from src.runtime.position_path_history import read_history
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503
        logger.warning("get_position_path_history: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "path_history_unavailable", "detail": str(exc)},
        ) from exc
    return read_history(order_package_id=order_package_id, trade_id=trade_id,
                        strategy=strategy, since=since, limit=limit)


@router.get("/venue_protection_snapshot")
def get_venue_protection_snapshot(
    request: Request,
    order_package_id: str | None = None,
    account_id: str | None = None,
    limit: int = 2000,
) -> dict[str, Any]:
    """LTR-MECHANICS-VENUE-SNAPSHOT -- what the venue was resting per open package.

    The exit loop's broker sweeps (Bybit / IB / Alpaca) read each open position's
    resting stop and target to decide whether it is naked; this keeps the prices
    they read, one row per (``order_package_id``, ``account_id``), latest read
    wins. ``read_state`` is never collapsed: ``measured`` (a stop price was read;
    ``venue_sl`` is the resting stop nearest the package's own), ``none_resting``
    (the venue answered: flat or no stop leg) and ``could_not_look`` (the read
    failed or was refused; ``read_reason`` says why, prices are NULL, never 0).
    ``present: false`` = the table does not exist yet, which is not ``count: 0``.
    ``live_review_due`` reads it to fire mechanics ``venue_sl_diverges``.

    Observe-only: one read-only SQLite connection, no socket, no order path.
    Tier 1, token-gated.
    """
    _require_diag_token(request)
    try:
        from src.runtime.venue_protection_snapshot import read_snapshots
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503
        logger.warning("get_venue_protection_snapshot: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "venue_snapshot_unavailable", "detail": str(exc)},
        ) from exc
    return read_snapshots(order_package_id=order_package_id, account_id=account_id, limit=limit)


@router.get("/live_review_due")
def get_live_review_due(request: Request) -> dict[str, Any]:
    """LTR-1 -- which OPEN order packages are due for a live trade review now.

    The L0 of ``docs/plans/live-trade-review-DESIGN.md``: joins the open
    ``position_telemetry`` rows to the declared thresholds
    (``config/live_trade_review.yaml``) and subtracts what
    ``comms/live_review/reviews.jsonl`` already covers, returning each due
    package with the event that made it due (``r_milestone`` / ``new_peak`` /
    ``giveback`` / ``near_target`` / ``daily_floor``) and the closed bar it
    belongs to.

    ``read_state`` is ``looked`` or ``could_not_look``, never collapsed:
    ``due_count`` is ``null`` -- not ``0`` -- when we could not look, and a
    caller must not treat that as "nothing due". Market triggers
    (LTR-1B): ``swing`` / ``vol_regime`` from ``position_path_history``,
    ``funding`` from ``exchange_funding``, ``calendar`` from
    ``config/economic_calendar.yaml``, ``mechanics`` (journal half) from
    telemetry rows whose trade is absent. Each due package lists the events it
    could not evaluate in ``events_could_not_look`` with the reason;
    ``event_coverage`` repeats that for EVERY open package, due or not
    (``events_looked`` = evaluated, quiet means nothing fired;
    ``events_could_not_look`` = blind, with the reason) and
    ``could_not_look_summary`` counts packages per event and masked reason;
    ``events_not_evaluated`` names the design clauses not read at all
    (``mechanics_venue_tp``, ``vol_regime_cell``). The mechanics VENUE half
    (``venue_sl_diverges``) reads ``venue_protection_snapshot``. ``reviews_state`` (absent /
    read / unreadable) states whether the dedupe log was there.

    Pure read: read-only SQLite connections (journal + funding store) and three
    file reads; no socket, no order path, writes nothing. Tier 1, token-gated.
    """
    _require_diag_token(request)
    from src.runtime.live_review_due import live_review_due
    from src.runtime.local_pnl import last_mark_price  # prop uPnL estimate feed, same as the dashboard's
    return live_review_due(mark_fn=last_mark_price)


def _ml_pool_snapshot_dir() -> Path:
    """Where the ml_entry_eq* pool snapshots live (``ML_ENTRY_EQ_SNAPSHOT`` overrides the live file, as in the refresher; the archive sits beside it)."""
    env = os.environ.get("ML_ENTRY_EQ_SNAPSHOT")
    if env:
        return Path(env).parent
    from src.utils.paths import data_dir
    return Path(data_dir()) / "ml_entry_eq"


_ML_POOL_BAR_RE = re.compile(r"^\d{8}T\d{4}Z$")


@router.get("/ml_pool_snapshots")
def get_ml_pool_snapshots(request: Request, bar: str | None = None, limit: int = 40) -> dict[str, Any]:
    """The ARCHIVED ml_entry_eq* pool snapshots (row ML-LIVE-PARITY-ML-LEGS), the input the live-vs-replay parity job re-scores.

    No ``bar``: the index, newest first -- ``{bar, bytes, bar_close, built_at, covered, pool_size}`` per ``history/<bar>.json`` (``limit`` <= 200).
    ``bar=20261111T1900Z``: that one snapshot, verbatim. ``read_state`` is ``looked`` / ``could_not_look``; ``snapshots`` is ``null`` -- not ``[]`` --
    when the directory could not be read, and ``present: false`` says the archive does not exist (yet). Pure file read, no socket, no order path. Tier 1.
    """
    _require_diag_token(request)
    hist = _ml_pool_snapshot_dir() / "history"
    if bar is not None:
        if not _ML_POOL_BAR_RE.match(bar):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"error": "bad_bar", "want": "YYYYMMDDTHHMMZ"})
        f = hist / f"{bar}.json"
        try:
            return {"read_state": "looked", "bar": bar, "snapshot": json.loads(f.read_text(encoding="utf-8"))}
        except FileNotFoundError:
            return {"read_state": "looked", "bar": bar, "snapshot": None, "present": False}
        except (OSError, ValueError) as exc:
            return {"read_state": "could_not_look", "bar": bar, "snapshot": None, "error": f"{type(exc).__name__}: {exc}"}
    n = _clamp(limit, 40, 200)
    if not hist.is_dir():
        return {"read_state": "looked", "present": False, "snapshots": [], "count": 0}
    try:
        files = sorted(hist.glob("*.json"), reverse=True)
    except OSError as exc:
        return {"read_state": "could_not_look", "present": None, "snapshots": None, "error": f"{type(exc).__name__}: {exc}"}
    rows: list[dict[str, Any]] = []
    for f in files[:n]:
        row: dict[str, Any] = {"bar": f.stem, "bytes": f.stat().st_size}
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            row.update({k: d.get(k) for k in ("bar_close", "built_at", "covered", "pool_size")})
        except (OSError, ValueError) as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"
        rows.append(row)
    return {"read_state": "looked", "present": True, "snapshots": rows, "count": len(rows), "total_in_archive": len(files)}


@router.get("/tick_cost")
def get_tick_cost(request: Request) -> dict[str, Any]:
    """Per-tick wall-clock cost of the trader's hook chain (2026-08-09).

    ``src/main.py``'s tick runs a dozen best-effort hooks — order monitor,
    pairs executor, macro thesis, five prop prompts, two reachability alerts,
    the IB-state dump, the exposure soak. Each is individually bounded and
    documented as cheap; **nothing measured the SUM**, which is the shape of
    both June 2026 wedges (each new component cheap in isolation, the total
    never watched).

    Read ``max_ms`` beside ``ticks_measured``: the max is the statistic that
    matters (a mean that looks fine while the peak freezes the heartbeat is
    exactly the 2026-06-09 incident), and a max over 3 ticks is not the claim a
    max over 3000 is. ``max_at_utc`` dates the peak. Counters are per-PROCESS,
    so a restart resets them — ``process_started_utc`` says from when.

    **Measurement only — no budget is enforced.** A cap with no distribution
    behind it is the exposure-ceiling mistake (`gross-exposure-governance-DESIGN.md`
    § 6): a ceiling below normal operation silently throttles correct work.

    ``present:false`` until the trader has written the file (persisted on the
    ``TICK_COST_WRITE_SECONDS`` cadence, default 300s). A large ``age_seconds``
    while the trader is otherwise ticking means the writer is not running.
    Pure file read — no socket, no order path. Tier 1.
    """
    _require_diag_token(request)
    from src.runtime.tick_cost import read_state
    return read_state()


@router.get("/bybit_open_orders")
async def get_bybit_open_orders(
    request: Request,
    account_id: str | None = None,
    deadline_s: float = 15.0,
) -> dict[str, Any]:
    """Read-only **Bybit resting orders + position-level protection**.

    The Bybit sibling of ``/api/diag/ib_open_orders``, and it exists for the
    same reason one level up: every consumer of Bybit protection state REDUCES
    it before anyone sees it. ``order_monitor._bybit_position_protection``
    returns a covered QUANTITY; its Full-mode branch returns
    ``covered_qty == size`` on any ``pos["stopLoss"]`` that is merely non-empty
    and not ``"0"``. So the *string* is the whole test, the PRICE is never read,
    and a position whose stop sits anywhere at all grades fully covered.

    That is criterion 5 of BL-20260820-PROTECTION-COVERAGE-IS-PRICE-BLIND, which
    was written about IB and explicitly left Bybit unchecked. It is checked now,
    and the blast radius is larger than the row's: the IB instance is
    ``ib_paper``, whereas **``bybit_2`` is mainnet**.

    ⚠️ **BOTH collections are the protection; reading one is reading half.**
    Under ``BYBIT_TPSL_MODE=full`` there is NO resting order -- the stop lives
    on the position row as ``stopLoss``. A surface that dumped only open orders
    would report zero legs for a correctly-protected position and a consumer
    would grade it naked, which would drive a re-arm on a position that is
    already protected. ``positions[]`` carries the Full-mode levels;
    ``orders[]`` carries the Partial-mode legs with their trigger prices.

    Per-account ``result`` is three-state, never collapsed:

    * ``null``  -- **could not look** (non-Bybit account, creds missing, a spot
      account with no derivative position to protect, or an SDK error). NOT the
      same as "nothing is resting".
    * ``{...}`` -- a confirmed clean read; empty lists mean genuinely nothing.

    ``read_state`` names WHICH (``orders_read`` / ``could_not_look`` /
    ``not_bybit``) so a consumer never infers it from a null, and
    ``order_count`` / ``position_count`` stay ``null`` -- never ``0`` -- when we
    could not look. An unset venue price is reported ``null``, never ``0.0``:
    a zero would read as a stop AT zero and compare as hugely divergent from a
    declared level, when the truth is that no stop is set.

    Grades nothing, re-arms nothing, opens no order path, cannot refuse a
    trade. Whether ``_bybit_position_protection`` itself should carry the price
    axis is that row's criterion 4 -- a Tier-2/3 change to the ENFORCING path,
    and deliberately not proposed here.

    **Parallel, with a per-account deadline** (row DIAG-BYBIT-OPEN-ORDERS-SLOW, 2026-11-15). The accounts were read
    one after another through the single-worker account lane: one account answers in ~6 s, the all-accounts call took
    21-31 s and 502'd at the proxy, and the live-review packet's venue-order read failed (``timed_out_after_connect``
    2/2 on 2026-11-15) for real-money packages. Bybit accounts are now read side by side on
    ``run_account_read_parallel`` (the DIAG-EXCHANGE-POSITIONS-SLOW lane), each bounded by ``deadline_s`` (default 15,
    clamped 1..25, under the proxy's 30 s). A slow account reads ``read_state: "timed_out"`` with ``result`` null;
    ``elapsed_s`` is per account. Values of ``read_state`` other than ``orders_read`` mean could-not-look.

    Tier 1 -- read-only, token-gated, best-effort per account.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_bybit_open_orders
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_bybit_open_orders: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_bybit_open_orders", list_accounts, account_id)
    try:
        deadline = min(max(float(deadline_s), 1.0), 25.0)
    except (TypeError, ValueError):
        deadline = 15.0

    async def _one(acc: Any) -> dict[str, Any]:
        aid = (acc or {}).get("account_id")
        is_bybit = ((acc or {}).get("exchange") or "unknown").lower() == "bybit"
        result: Any = None
        err: str | None = None
        timed_out = False
        t0 = time.monotonic()
        if is_bybit:
            try:
                result = await asyncio.wait_for(run_account_read_parallel(account_bybit_open_orders, acc),
                                                timeout=deadline)
            except asyncio.TimeoutError:
                timed_out = True
                err = f"timed_out after {deadline:g}s"
                logger.warning("get_bybit_open_orders: %s timed out after %ss", aid, deadline)
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (error + result=null), logged; one account must not fail the call
                err = f"{type(exc).__name__}: {exc}"
                logger.warning("get_bybit_open_orders: %s raised %s", aid, exc)
        ok = isinstance(result, dict)
        return {
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
            "mode": (acc or {}).get("mode"),
            "account_class": (acc or {}).get("account_class"),
            "read_state": (
                "not_bybit" if not is_bybit
                else "orders_read" if ok
                else "timed_out" if timed_out
                else "could_not_look"
            ),
            "result": result if ok else None,
            "position_count": (len(result.get("positions") or []) if ok else None),
            "order_count": (len(result.get("orders") or []) if ok else None),
            "elapsed_s": round(time.monotonic() - t0, 3) if is_bybit else None,
            "error": err,
        }

    wanted = [acc for acc in accounts if not account_id or (acc or {}).get("account_id") == account_id]
    out: list[dict[str, Any]] = list(await asyncio.gather(*(_one(acc) for acc in wanted)))
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "deadline_s": deadline,
        "count": len(out),
        "accounts": out,
    }


@router.get("/bybit_raw_order_history")
async def get_bybit_raw_order_history(
    request: Request,
    account_id: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> dict[str, Any]:
    """The RAW Bybit ``get_order_history`` records for one symbol and window.

    ⚠️ **THIS ANSWERS THE ONE QUESTION NO SURFACE COULD ASK: when was a
    protective leg cancelled, and why?** ``trades.sl_order_id`` /
    ``tp_order_id`` record that a leg WAS placed at entry, and
    ``/api/diag/bybit_open_orders`` shows what rests NOW. Between them there
    was no way to ask what became of a leg that no longer rests — consumed at
    the close (the position was protected throughout) or cancelled days earlier
    (it ran naked). On a real-money position those are OPPOSITE findings and
    nothing could tell them apart.

    ⚠️ Its nearest existing caller, ``account_order_status``, NORMALISES the
    answer away: it returns ``{order_id, status, filled_qty, avg_price,
    exec_time}`` and drops ``createdTime``, ``updatedTime``, ``cancelType``,
    ``triggerPrice`` and ``stopOrderType`` — exactly the fields that answer
    *when* and *why*. It is also per-orderId, so it cannot surface a leg the
    journal never recorded.

    ``cancel_type`` is the load-bearing field: Bybit distinguishes a user
    cancel from a venue-side clear (e.g. the Partial legs being cleared when
    the position closes), which is the whole difference between the two
    findings above.

    Three-state, never collapsed: ``rows_returned`` / ``no_rows`` (the venue
    answered EMPTY — a real positive measurement) / ``could_not_look`` (the
    call raised — says nothing about the world), with ``record_count``
    **`null`, never `0`**, on the last. ``pages_truncated`` reports a spent
    page bound so a truncated read can never present as complete.

    Read-only, token-gated. Places no order; grades nothing.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_bybit_raw_order_history
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_bybit_raw_order_history: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    # Unknown account_id keeps its explicit read_state below; only an
    # unreadable account list is an error here (FIX-CA-12).
    accounts = _diag_accounts("get_bybit_raw_order_history", list_accounts, account_id,
                              require_known=False)

    acc = next((a for a in accounts if (a or {}).get("account_id") == account_id), None)
    if acc is None:
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "account_id": account_id,
            "read_state": "unknown_account",
            "result": None,
            "error": None,
        }
    if ((acc.get("exchange") or "unknown").lower() != "bybit"):
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "account_id": account_id,
            "read_state": "not_bybit",
            "result": None,
            "error": None,
        }
    result: Any = None
    err: str | None = None
    try:
        # `run_account_read(fn, *args)` is POSITIONAL-ONLY (it forwards to
        # loop.run_in_executor, which takes no kwargs), so the keyword-only
        # window is bound with functools.partial BEFORE the hop. Passing them
        # as kwargs raises TypeError at REQUEST time and never at import or in
        # an accessor-level test --
        # BL-20260909-A-DIAG-ROUTE-PASSED-KWARGS-THROUGH-A-POSITIONAL-ONLY-EXECUTOR-HOP-AND-ONLY-A-LIVE-REQUEST-COULD-CATCH-IT.
        result = await run_account_read(
            functools.partial(
                account_bybit_raw_order_history,
                symbol=symbol, start_ms=start_ms, end_ms=end_ms,
            ),
            acc,
        )
    except Exception as exc:  # noqa: BLE001  # allow-silent: surfaced in the row (error + result=null), logged
        err = f"{type(exc).__name__}: {exc}"
        logger.warning("get_bybit_raw_order_history: %s raised %s", account_id, exc)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "mode": acc.get("mode"),
        "account_class": acc.get("account_class"),
        # `could_not_look` is NEVER folded into an empty result: a read we
        # could not make is not a venue with no record.
        "read_state": "order_history_read" if isinstance(result, dict) else "could_not_look",
        "result": result if isinstance(result, dict) else None,
        "error": err,
    }


@router.get("/bybit_raw_closed_pnl")
async def get_bybit_raw_closed_pnl(
    request: Request,
    account_id: str,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> dict[str, Any]:
    """The RAW Bybit ``get_closed_pnl`` records for one symbol and window.

    ⚠️ **THE SECOND, INDEPENDENT VENUE ENDPOINT.** Every existing question
    about whether a position closed goes through ``/v5/position/list``, and
    this repo has been wrong about that endpoint's answer twice in two days
    (``BL-20260908-...-ROWS0`` and MI-221). ``/v5/position/closed-pnl`` asks a
    DIFFERENT question of the venue — *did it book a realised close?* — sharing
    no filter, dedupe, cursor or ``size`` field with the position path, so it
    can confirm or refute a close independently.

    ⚠️ **Its only existing caller REDUCES it to one record.**
    ``_bybit_closed_pnl_lookup`` scores records against a trade's side, qty,
    entry price and time and returns the single best match, dropping the rest.
    So *"the venue booked no close"*, *"it booked one we could not match"* and
    *"we could not ask"* are ONE observation to every consumer today.

    Three-state, never collapsed: ``rows_returned`` / ``no_rows`` (the venue
    answered EMPTY — a real measurement) / ``could_not_look`` (the call raised;
    says nothing about the world). ``record_count`` is ``None``, never ``0``,
    when we could not look. ``pages_truncated`` reports a spent page bound so a
    truncated read can never present as complete.

    Read-only, token-gated. Places no order; matches nothing; grades nothing.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_bybit_raw_closed_pnl
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_bybit_raw_closed_pnl: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    # Unknown account_id keeps its explicit read_state below; only an
    # unreadable account list is an error here (FIX-CA-12).
    accounts = _diag_accounts("get_bybit_raw_closed_pnl", list_accounts, account_id,
                              require_known=False)

    acc = next((a for a in accounts if (a or {}).get("account_id") == account_id), None)
    if acc is None:
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "account_id": account_id,
            "read_state": "unknown_account",
            "result": None,
            "error": None,
        }
    if ((acc.get("exchange") or "unknown").lower() != "bybit"):
        return {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "account_id": account_id,
            "read_state": "not_bybit",
            "result": None,
            "error": None,
        }
    result: Any = None
    err: str | None = None
    try:
        # `run_account_read(fn, *args)` is POSITIONAL-ONLY -- it forwards to
        # loop.run_in_executor, which takes no kwargs. The accessor's window
        # arguments are keyword-only, so they are bound with functools.partial
        # BEFORE the hop rather than passed through it.
        # BL-20260909-A-DIAG-ROUTE-PASSED-KWARGS-THROUGH-A-POSITIONAL-ONLY-EXECUTOR-HOP-AND-ONLY-A-LIVE-REQUEST-COULD-CATCH-IT:
        # the first version passed them as kwargs, which raises TypeError at
        # REQUEST time and never at import or in an accessor-level test.
        result = await run_account_read(
            functools.partial(
                account_bybit_raw_closed_pnl,
                symbol=symbol, start_ms=start_ms, end_ms=end_ms,
            ),
            acc,
        )
    except Exception as exc:  # noqa: BLE001  # allow-silent: surfaced in the row (error + result=null), logged
        err = f"{type(exc).__name__}: {exc}"
        logger.warning("get_bybit_raw_closed_pnl: %s raised %s", account_id, exc)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "mode": acc.get("mode"),
        "account_class": acc.get("account_class"),
        # `could_not_look` is NEVER folded into an empty result: a read we
        # could not make is not a venue that booked nothing.
        "read_state": "closed_pnl_read" if isinstance(result, dict) else "could_not_look",
        "result": result if isinstance(result, dict) else None,
        "error": err,
    }


@router.get("/bybit_raw_positions")
async def get_bybit_raw_positions(
    request: Request,
    account_id: str | None = None,
) -> dict[str, Any]:
    """The RAW Bybit ``get_positions`` payload — **un-deduped, un-filtered,
    zero-size rows INCLUDED**, every row carrying ``position_idx`` and ``size``.

    ⚠️ **THIS EXISTS TO ANSWER ONE QUESTION THAT NO OTHER SURFACE CAN:
    does the VENUE not return a position, or does the BOT drop it after the
    read?** Every other Bybit position reader answers a REDUCED version — both
    ``account_open_positions`` and ``account_bybit_open_orders`` skip
    ``size <= 0`` — so *"genuinely flat"*, *"a zero-size hedge-mode sibling
    book was returned"* and *"no row was returned at all"* are ONE observation
    to every consumer in the system.

    ⚠️ **CORRECTED 2026-09-12 (MI-283).** This said both readers *"skip
    ``size <= 0`` AND dedupe by SYMBOL"*. The dedupe half is no longer true:
    both now key on ``(symbol, position_idx)``, because the symbol-only key
    dropped a hedge symbol's second LIVE book on 376 of 376 ``bybit_1`` reads
    and false-closed two live positions. **The ``size <= 0`` half is
    UNCHANGED**, so this route's reason to exist is undiminished — a zero-size
    row is still invisible to both readers, which is the collapse above.

    That collapse is not theoretical and it is not new: it blocked root-cause
    on **two real-money P1 investigations one day apart**.
    ``BL-20260908-BYBIT-POSITION-PROTECTION-GRADES-A-SYMBOL-OFF-ROWS0-SO-A-HEDGE-BOOK-READS-FLAT-AND-A-LIVE-POSITION-IS-CLOSED``
    records verbatim *"NOT ESTABLISHED: which of `_flat`'s two triggers fired …
    No repo surface exposes the raw get_positions payload; saying which would
    be a guess"*, and MI-221 hit the identical wall on a different function.
    An instrument gap that has stopped two investigations at the same step will
    stop the third.

    **It reduces NOTHING.** The ``settleCoin=USDT`` page AND a symbol-scoped
    read for every configured symbol are BOTH run — even for symbols the page
    already returned, because the disagreement between the two views is the
    finding (``BL-20260713-BYBIT2-BTC-SETTLECOIN-BLIND``), and a ``sym in seen``
    skip would hide exactly that. Each row is tagged with the query that
    produced it, so a duplicate is visible rather than merged.

    ``size`` is reported twice: ``size_raw`` (the venue's string) beside the
    float, with ``size_parsed`` saying which. ``_f``-style coercion turns an
    unparseable size into ``0.0``, which would MANUFACTURE the flat reading
    this route exists to distinguish.

    Per-query ``query_state`` is three-way and never collapsed —
    ``rows_returned`` / ``no_rows`` (the venue answered EMPTY: a real positive
    measurement) / ``could_not_look`` (the call raised: says nothing about the
    world). Per-account ``read_state`` ∈ ``not_bybit`` / ``could_not_look`` /
    ``raw_read``; counts are ``null``, never ``0``, when we could not look.

    Grades nothing, re-arms nothing, opens no order path, cannot refuse a
    trade, and returns no credential material. Tier 1 — read-only, token-gated,
    best-effort per account.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_bybit_raw_positions
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_bybit_raw_positions: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_bybit_raw_positions", list_accounts, account_id)

    out: list[dict[str, Any]] = []
    for acc in accounts:
        aid = (acc or {}).get("account_id")
        if account_id and aid != account_id:
            continue
        is_bybit = ((acc or {}).get("exchange") or "unknown").lower() == "bybit"
        result: Any = None
        err: str | None = None
        if is_bybit:
            try:
                result = await run_account_read(account_bybit_raw_positions, acc)
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (error + result=null), logged; one account must not fail the call
                err = f"{type(exc).__name__}: {exc}"
                logger.warning("get_bybit_raw_positions: %s raised %s", aid, exc)
        ok = isinstance(result, dict)
        out.append({
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
            "mode": (acc or {}).get("mode"),
            "account_class": (acc or {}).get("account_class"),
            "read_state": (
                "not_bybit" if not is_bybit
                else "raw_read" if ok
                else "could_not_look"
            ),
            "result": result,
            "row_count": (result.get("row_count") if ok else None),
            "nonzero_size_rows": (result.get("nonzero_size_rows") if ok else None),
            "zero_size_rows": (result.get("zero_size_rows") if ok else None),
            "error": err,
        })
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "count": len(out),
        "accounts": out,
    }


@router.get("/alpaca_order_history")
async def get_alpaca_order_history(
    request: Request,
    account_id: str,
    order_ids: str | None = None,
    after: str | None = None,
    until: str | None = None,
    symbols: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Read-only **Alpaca order history**: every status, bracket legs nested.

    FIX-SA-03 step 1 (E75 audit). ``/alpaca_open_orders`` says what rests NOW;
    this says what rested THEN -- each order's ``status`` and lifecycle
    timestamps (``canceled_at``, ``replaced_at``, ``filled_at`` ...) with its
    bracket/OCO legs under ``legs``. It is the read that decides whether a
    position the naked sweep re-armed was actually naked at the broker.

    Params: ``account_id`` (required, one Alpaca account), ``order_ids``
    (comma-separated Alpaca order ids, looked up one by one), ``after`` /
    ``until`` (ISO-8601), ``symbols`` (comma-separated), ``limit`` (1-500).
    A malformed argument is a **400**, never forwarded to the broker.

    ``read_state``: ``not_alpaca`` / ``could_not_look`` (``result: null``) /
    ``orders_read``. Per-id lookups carry their own read_state in
    ``result.by_id``. Places, patches and cancels NOTHING. Tier 2.5.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_alpaca_order_history
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_alpaca_order_history: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_alpaca_order_history", list_accounts, account_id)
    acc = next((a for a in accounts if (a or {}).get("account_id") == account_id), None)
    if acc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "unknown_account", "account_id": account_id},
        )
    is_alpaca = ((acc or {}).get("exchange") or "unknown").lower() == "alpaca"
    ids = [i for i in (order_ids or "").split(",") if i.strip()]
    syms = [s for s in (symbols or "").split(",") if s.strip()]
    result: Any = None
    err: str | None = None
    if is_alpaca:
        try:
            result = await run_account_read(
                functools.partial(
                    account_alpaca_order_history, order_ids=ids, after=after,
                    until=until, symbols=syms, limit=limit,
                ),
                acc,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error": "bad_argument", "detail": str(exc)},
            ) from exc
        except Exception as exc:  # noqa: BLE001  # allow-silent: surfaced in the payload (error + result=null), logged
            err = f"{type(exc).__name__}: {exc}"
            logger.warning("get_alpaca_order_history: %s raised %s", account_id, exc)
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "exchange": (acc or {}).get("exchange"),
        "mode": (acc or {}).get("mode"),
        "account_class": (acc or {}).get("account_class"),
        "read_state": (
            "not_alpaca" if not is_alpaca
            else "orders_read" if isinstance(result, dict)
            else "could_not_look"
        ),
        "result": result,
        "error": err,
    }


@router.get("/alpaca_open_orders")
async def get_alpaca_open_orders(
    request: Request,
    account_id: str | None = None,
) -> dict[str, Any]:
    """Read-only **Alpaca resting orders + open positions**.

    The third and last sibling of ``/api/diag/ib_open_orders`` and
    ``/api/diag/bybit_open_orders``, closing the Alpaca half of
    BL-20260818-NO-BRACKET-READ-SURFACE-FOR-BYBIT-OR-ALPACA. Measured on
    2026-08-25, Alpaca was the entire remaining gap: of 15 open trades whose
    broker-bracket state ``scripts/ops/exit_path_coverage.py`` could not
    observe, **12 were alpaca** (``alpaca_paper`` 6, ``alpaca_portfolio`` 6) and
    the other 3 were an ``ib_paper`` gateway that was not answering.

    Every existing consumer of Alpaca order state REDUCES it first --
    ``has_protective_orders`` to a boolean, ``protection_state`` to a pair of
    booleans -- so no session could contradict either verdict. These are the
    rows they get checked against. This route grades nothing and re-arms
    nothing.

    ⚠️ **ALPACA HAS NO POSITION-LEVEL PROTECTION.** Do not read this payload as
    the Bybit one: there, Full mode puts ``stopLoss``/``takeProfit`` on the
    position row, so reading only orders reads half. Here ``/v2/positions``
    carries no protective level at all and the resting ORDERS are the whole
    story. ``position_level_protection_supported: false`` says so in the
    payload rather than leaving it to be inferred from an absence.

    Per-account ``result`` is three-state, never collapsed, with ``read_state``
    naming which so a consumer never infers it from a null:

    * ``not_alpaca``     -- nothing to read here; NOT a failure.
    * ``could_not_look`` -- ``result: null``; creds missing or the ORDERS read
      failed. Emphatically not "the account holds nothing".
    * ``orders_read``    -- a confirmed clean read; an empty ``orders`` list
      genuinely means nothing rests.

    ``order_count`` is ``null`` -- never ``0`` -- when we could not look.
    ``position_count`` is ``null`` whenever the positions half specifically
    could not be read, **even on an otherwise clean orders read**: the two
    sub-reads fail independently, and a positions outage must not be rendered
    as a flat account. ``result.positions_state`` names that inner state.
    An unset price is ``null``, never ``0.0``.

    Opens a brief read-only client per account and places NO order. Tier 1 --
    read-only, token-gated, best-effort per account.
    """
    _require_diag_token(request)
    try:
        from src.units.accounts.clients import account_alpaca_open_orders
        from src.units.ui.data_loaders import list_accounts
    except Exception as exc:  # noqa: BLE001  # allow-silent: logged + re-raised as 503 (not swallowed)
        logger.warning("get_alpaca_open_orders: import failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "data_loaders_unavailable", "detail": str(exc)},
        ) from exc

    accounts = _diag_accounts("get_alpaca_open_orders", list_accounts, account_id)

    out: list[dict[str, Any]] = []
    for acc in accounts:
        aid = (acc or {}).get("account_id")
        if account_id and aid != account_id:
            continue
        is_alpaca = ((acc or {}).get("exchange") or "unknown").lower() == "alpaca"
        result: Any = None
        err: str | None = None
        if is_alpaca:
            try:
                result = await run_account_read(account_alpaca_open_orders, acc)
            except Exception as exc:  # noqa: BLE001  # allow-silent: per-account error surfaced in the row (error + result=null), logged; one account must not fail the call
                err = f"{type(exc).__name__}: {exc}"
                logger.warning("get_alpaca_open_orders: %s raised %s", aid, exc)
        ok = isinstance(result, dict)
        positions_ok = ok and result.get("positions") is not None
        out.append({
            "account_id": aid,
            "exchange": (acc or {}).get("exchange"),
            "mode": (acc or {}).get("mode"),
            "account_class": (acc or {}).get("account_class"),
            "read_state": (
                "not_alpaca" if not is_alpaca
                else "orders_read" if ok
                else "could_not_look"
            ),
            "result": result,
            # null, never 0, when THAT half could not be read -- independently
            # of the orders half, which may well have succeeded.
            "position_count": (len(result["positions"]) if positions_ok else None),
            "order_count": (len(result.get("orders") or []) if ok else None),
            "error": err,
        })
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requested_account_id": account_id,
        "count": len(out),
        "accounts": out,
    }


# ---------------------------------------------------------------------------
# Phone step captures (PHONE-EXEC-OBSERVABLE-1018, operator 2026-10-18): the
# manager's read side of what the Breakout phone executor recorded at each step
# of a flow (off-screen WebView bitmap + sanitized DOM snapshot, posted to
# POST /api/bot/prop/phone/capture, stored on the VM data volume, 7-day TTL).
# Token-gated like every diag read; file reads are name-validated and never
# leave the run's directory (src.prop.phone_captures.read_file).
# ---------------------------------------------------------------------------


@router.get("/phone_captures")
def get_phone_captures(request: Request, account_id: str = "breakout_2", limit: int = 20) -> dict[str, Any]:
    """Capture runs for a phone account, newest first: run_id, flow, step count, failed steps, ticket, app
    version, bytes. ``present: false`` = no capture directory yet (the phone never posted one), distinct from an
    empty list."""
    _require_diag_token(request)
    from src.prop import phone_captures as pcap
    try:
        return pcap.list_runs(account_id, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/phone_capture")
def get_phone_capture(request: Request, run_id: str, account_id: str = "breakout_2") -> dict[str, Any]:
    """One run: every step's meta (seq, step, ok, note, image/dom file names) in order."""
    _require_diag_token(request)
    from src.prop import phone_captures as pcap
    try:
        run = pcap.get_run(account_id, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if run is None:
        raise HTTPException(status_code=404, detail="no such capture run")
    return run


@router.get("/phone_capture_file")
def get_phone_capture_file(request: Request, run_id: str, name: str, account_id: str = "breakout_2"):
    """One stored file of a run (the step's image or its DOM snapshot JSON), raw, with its content type."""
    from fastapi.responses import Response
    _require_diag_token(request)
    from src.prop import phone_captures as pcap
    try:
        got = pcap.read_file(account_id, run_id, name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if got is None:
        raise HTTPException(status_code=404, detail="no such capture file")
    data, ctype = got
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "no-store"})


@router.get("/phone_drill")
def get_phone_drill(request: Request, account_id: str = "breakout_2", limit: int = 20) -> dict[str, Any]:
    """The phone executor's REHEARSAL drills (PHONE-EXEC-OBSERVABLE-1018): the pending request (requested /
    claimed, or null), the live sheet-edit gate (`enabled`, `source` config|drills, consecutive `passes` toward
    `passes_to_arm`), and the recent results newest first (per-step pass/fail, failed steps, the capture run id to
    read on /api/diag/phone_capture). Pure file read."""
    _require_diag_token(request)
    from src.prop import phone_drill
    try:
        return phone_drill.status(account_id, limit=max(1, min(int(limit), 200)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/phone_exec_js")
def get_phone_exec_js(request: Request) -> dict[str, Any]:
    """The signed remote exec.js state (PHONE-EXEC-OBSERVABLE-1018): the working tree's version/sha256, the stored
    CI signature record (never the signature itself), and `served` -- whether GET /phone/exec.js would hand the
    phone a script right now. Pure file read; no script body."""
    _require_diag_token(request)
    from src.prop import phone_exec_js
    return phone_exec_js.status()
