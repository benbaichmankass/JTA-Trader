#!/usr/bin/env bash
# ============================================================================
# Trainer code-sync — keep the trainer VM's checkout on a clean `origin/main`.
#
# WHY THIS EXISTS (BL-20260718-TRAINER-GITSYNC-STALE). The trainer had NO
# dedicated auto-sync: its ONLY path to current code was run_training_cycle.sh's
# once-daily `git checkout --force -B main origin/main` — which sits AFTER a
# heavy-lock early-exit, so a stuck/long heavy job (or a failing cycle) skips the
# git step entirely and the box silently runs stale code. On 2026-07-18 the
# trainer was found **495 commits behind main**, which broke the 15-min forecast
# producer (scripts/ops/run_forecast_producer.sh didn't exist in the stale
# checkout → exit 127 every tick → fc_* features frozen), and meant every
# gate-check / training run was on weeks-old logic.
#
# This decouples code-sync from the training cycle: a tiny, frequent,
# lock-free force-sync so "keep the code current" can never be blocked by "run
# training". CODE-ONLY — the trainer has no live trader/web-api to restart, so
# (unlike the live VM's ict-git-sync → deploy_pull_restart.sh) this restarts
# NOTHING. Python deps still ride the daily cycle's venv step; a code-only sync
# is the minimal fix for the actual failure (a missing script), and avoids a
# pip run hanging the 1-OCPU box every 15 min.
#
# Force-checkout (not a plain `reset --hard`) so the checkout also lands on the
# `main` BRANCH regardless of any stale `claude/*` session branch left behind —
# the same reasoning run_training_cycle.sh documents at its own sync step.
#
# Fail-safe: any error (network blip, transient auth) exits 0 so the timer just
# retries next tick — a sync failure must never leave a failed unit alarming.
# ============================================================================
set -uo pipefail

REPO_ROOT="${REPO_ROOT:-/home/ubuntu/ict-trading-bot}"
cd "$REPO_ROOT" 2>/dev/null || exit 0

# One shared lock with deploy_pull_restart.sh around the git mutations (MEASURED 2026-11-16 21:53:11Z: the two writers
# collided on .git/index.lock). Bounded wait; on timeout exit 0 so the next tick retries. No flock / unwritable lock
# file => run as before.
SYNC_LOCK_FILE="${SYNC_LOCK_FILE:-${REPO_ROOT}/.git/jta-sync.lock}"
SYNC_LOCK_WAIT_S="${SYNC_LOCK_WAIT_S:-300}"
if command -v flock >/dev/null 2>&1 && exec {SYNC_LOCK_FD}>>"${SYNC_LOCK_FILE}" 2>/dev/null; then
    flock -w "${SYNC_LOCK_WAIT_S}" "${SYNC_LOCK_FD}" || { echo "trainer-git-sync: shared git sync lock held after ${SYNC_LOCK_WAIT_S}s; skipping this tick"; exit 0; }
fi

git fetch --quiet origin main 2>/dev/null || exit 0

# VM-OVERLAY-FIELD-LEVEL: this checkout rewrites every overlaid config file with main's un-overlaid copy and, unlike
# deploy_pull_restart.sh, used to leave it that way until the next git-sync tick (MEASURED 2026-12-02: git-sync waited for
# this lock 08:01:17-08:01:34Z; the 08:01:44Z MES wrong-symbol packages read strategies.yaml in that window). So re-apply the
# overlay right after, prepared first so it is one atomic rename. Only where an overlay exists (the trader VM); best effort.
OVERLAY_DIR="${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}"
OVERLAY_PREP_FILE="${OVERLAY_DIR}/../config-overlay-prepared.json"
OVERLAY_LIVE=0
if [ -d "${OVERLAY_DIR}/config" ] && [ -f "${REPO_ROOT}/src/config/config_overlay.py" ]; then
    OVERLAY_LIVE=1
    rm -f "${OVERLAY_PREP_FILE}" 2>/dev/null
    /usr/bin/python3 -m src.config.config_overlay prepare --overlay-dir "${OVERLAY_DIR}" --repo-dir "${REPO_ROOT}" \
        --ref origin/main --out "${OVERLAY_PREP_FILE}" >/dev/null 2>&1 || true
fi
git checkout --quiet --force -B main origin/main 2>/dev/null || exit 0
if [ "${OVERLAY_LIVE}" = "1" ] && [ -f "${REPO_ROOT}/src/config/config_overlay.py" ]; then
    /usr/bin/python3 -m src.config.config_overlay apply --overlay-dir "${OVERLAY_DIR}" --repo-dir "${REPO_ROOT}" \
        --prepared "${OVERLAY_PREP_FILE}" >/dev/null 2>&1 || echo "trainer-git-sync: overlay re-apply failed; git-sync re-applies next tick"
fi

exit 0
