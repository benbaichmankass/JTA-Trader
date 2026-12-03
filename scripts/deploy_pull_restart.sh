#!/usr/bin/env bash
# ============================================
# DEPLOY PULL RESTART SCRIPT
# Run on Oracle VM to sync to origin/main and restart services.
#
# IMPORTANT: The VM is a read-only mirror of origin/main. This script uses
# `git fetch && git reset --hard origin/main` rather than `git pull` so any
# accidental local commits or dirty working tree on the VM are wiped out
# on the next sync. Never commit on the VM — always commit through GitHub.
#
# Usage: bash scripts/deploy_pull_restart.sh
#
# Verify locally before merging:
#   bash -n scripts/deploy_pull_restart.sh
#   run shellcheck on this file (the bare word at the start of a comment
#   is parsed as a shellcheck directive and aborts the run)
# ============================================

set -euo pipefail

REPO_DIR="/home/ubuntu/ict-trading-bot"

# ---------------------------------------------------------------------------
# Self-heal a non-writable /dev/null. Self-contained mirror of
# scripts/ops/_lib.sh::heal_devnull — this is the VM deploy/recovery path (also
# run directly by ict-git-sync.timer), so it must NOT depend on _lib.sh.
#
# An OS-level host agent on this OCI VM (suspected oracle-cloud-agent oci-wlp /
# workload-protection FIM) intermittently clobbers /dev/null: variant (a) strips
# the char-device mode to 0444, variant (b) replaces it with a root-owned
# regular file. Either way every `>/dev/null` EACCESes for this non-root user
# and bash aborts the redirected command. Crucially the strip can land MID-RUN
# (healthy at entry, clobbered partway through), which the old entry-only
# `[ -w ]` repair could NOT catch: the 2026-08-02 pull-and-deploy log had
# /dev/null healthy at start (this block printed nothing) then EACCESing from
# install_systemd_units.sh onward, leaving the deploy marker unwritten +
# enumeration degraded to the 3-unit fallback (BL-20260730-DEVNULL-DEPLOY-REDIRECT-FRAGILITY recurrence).
# So heal_devnull() is a re-callable function invoked before each load-bearing
# redirect section below, not just at entry. Best-effort (never aborts the
# deploy): chmod fixes (a), rm+mknod fixes (b); the 60s ict-devnull-guard.timer
# is the periodic belt. The probe's stderr goes to a temp file, never /dev/null.
# ---------------------------------------------------------------------------
heal_devnull() {
    local _probe="${TMPDIR:-/tmp}/.devnull_probe.$$"
    if ( : >/dev/null ) 2>"${_probe}"; then rm -f "${_probe}" 2>&- || true; return 0; fi
    echo ">>> /dev/null not writable (clobbered by a host agent) — self-healing"
    sudo -n chmod 0666 /dev/null 2>"${_probe}" || true
    if ! ( : >/dev/null ) 2>"${_probe}"; then
        sudo -n sh -c 'rm -f /dev/null && mknod -m 666 /dev/null c 1 3' 2>"${_probe}" || true
    fi
    if ! ( : >/dev/null ) 2>"${_probe}"; then
        echo ">>> WARNING: /dev/null STILL not writable after self-heal (ict-devnull-guard.timer heals within 60s)"
        rm -f "${_probe}" 2>&- || true
        return 1
    fi
    echo ">>> /dev/null self-healed; continuing."
    rm -f "${_probe}" 2>&- || true
}
heal_devnull || true

# ---------------------------------------------------------------------------
# Detect sudo capability once at startup and build a reusable helper array.
# Running as root: no sudo needed. Otherwise require NOPASSWD sudo for systemctl.
# ---------------------------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
    SYSTEMCTL=(systemctl)
elif sudo -n systemctl --version >/dev/null 2>&1; then
    SYSTEMCTL=(sudo systemctl)
else
    echo "ERROR: Cannot invoke systemctl. Grant passwordless sudo for systemctl:" >&2
    echo "       ubuntu ALL=(ALL) NOPASSWD: /bin/systemctl" >&2
    exit 1
fi

echo "===== DEPLOY STARTED: $(date) ====="

cd "$REPO_DIR"

# GIT-SYNC-PRUNE-STUCK (manager order 2026-11-16 21:58Z): ONE shared lock around every git mutation of this repo. The
# trainer sync (scripts/ops/trainer_git_sync.sh, own 15-min timer) runs `git fetch` + `git checkout --force` in the
# SAME repo; MEASURED 2026-11-16 21:53:11Z the two collided on .git/index.lock and this script died at the hard-reset
# (exit 128). Both take .git/jta-sync.lock with a bounded wait: a run waits for the other instead of dying; if the
# wait runs out it logs and exits 0 so the next tick retries (never a halt). No flock / unwritable lock file => run as
# before. The lock is held for the whole run and dies with the process.
SYNC_LOCK_FILE="${SYNC_LOCK_FILE:-${REPO_DIR}/.git/jta-sync.lock}"
SYNC_LOCK_WAIT_S="${SYNC_LOCK_WAIT_S:-600}"
if command -v flock >/dev/null 2>&1 && exec {SYNC_LOCK_FD}>>"${SYNC_LOCK_FILE}" 2>/dev/null; then
    echo ">>> [timing] waiting for the shared git sync lock (up to ${SYNC_LOCK_WAIT_S}s)"
    if ! flock -w "${SYNC_LOCK_WAIT_S}" "${SYNC_LOCK_FD}"; then
        echo ">>> WARNING: shared git sync lock still held after ${SYNC_LOCK_WAIT_S}s (another git writer is running); exiting 0, the next tick retries."
        exit 0
    fi
    echo ">>> [timing] shared git sync lock acquired"
fi

# ---------------------------------------------------------------------------
# Capture current HEAD before we sync. Together with the deploy marker
# (runtime_logs/deployed_sha.txt, read at the restart-decision gate below) this
# decides whether to re-install dependencies and restart: the restart is driven
# off the SHA the running processes were last deployed onto, NOT merely whether
# THIS fetch moved HEAD — so a manual `git reset --hard` (or any sync that
# advances HEAD out of band) cannot leave the running Python processes pinned to
# stale code (BL-20260714-DEPLOY-STALE-ON-OOB-SYNC).
# ---------------------------------------------------------------------------
# VM-OVERLAY-RESET-WINDOW: the overlay protect step (below) resets to a SYNTHETIC commit for a moment. A tick that died
# between that reset and `reset --mixed origin/main` leaves HEAD on it; repair it first (HEAD -> its parent, the real
# origin/main of that tick, index only) so PRE_SYNC_HEAD is a real commit and the synthetic sha is never compared or recorded.
OVERLAY_PROTECT_SUBJECT="overlay-protect: origin/main minus overlaid paths"
if [ "$(git log -1 --format=%s HEAD 2>/dev/null || true)" = "${OVERLAY_PROTECT_SUBJECT}" ]; then
    echo ">>> WARNING: [overlay] HEAD is on a synthetic overlay-protect commit (a tick died mid-reset); moving HEAD back to its parent."
    git reset -q --mixed "HEAD^" || git reset -q --mixed origin/main || true
fi
PRE_SYNC_HEAD=$(git rev-parse HEAD 2>/dev/null || echo "unknown")
echo ">>> Pre-sync HEAD: ${PRE_SYNC_HEAD}"

# ---------------------------------------------------------------------------
# PI-20261004-PUQ1APTH-0007 (2): clear a stuck auto-gc before the fetch.
#
# When `git gc --auto` finds more unreachable loose objects than it may prune
# (gc.pruneExpire keeps the last 2 weeks), it writes .git/gc.log and then
# REFUSES to auto-gc again until that file is removed. Every fetch since printed
# "The last gc run reported ... remove .git/gc.log" / "too many unreachable
# loose objects; run git prune" (MEASURED 2026-10-03, ict-git-sync journal), and
# the object store only grows. This clone is a read-only mirror whose only
# object writer is this script, so pruning UNREACHABLE objects is safe; the
# --expire=1.hour.ago margin still spares anything a concurrent writer (a
# pull-and-deploy run overlapping the timer) could have just created.
#
# Bounded and never blocking: runs only when gc.log exists (so once per stuck
# gc, not every tick), is capped by `timeout`, and every failure is only a
# warning -- a prune problem must never stop the pull. gc.log is removed only
# after a successful prune, so a failed prune is retried on the next tick.
# ---------------------------------------------------------------------------
GIT_GC_LOG="${REPO_DIR}/.git/gc.log"
# GIT-SYNC-PRUNE-STUCK (2026-11-16, manager go): this clone is a PARTIAL clone (vm_sparse_bootstrap.sh sets
# remote.origin.promisor=true, and the fetch below uses --filter=blob:limit). `git prune` never finishes inside its
# 300 s cap here (MEASURED: every sync, 5 min, "git prune failed or timed out"; ~1 git process per second printing the
# gc.log warning during that stage, 2026-11-16 19:20-19:29Z) and `git prune-packed` burned its whole 120 s cap too
# (60k loose objects x 4755 packs, 20:24-20:26Z). WHY is NOT proven: a local partial-clone test (git 2.43.0, file://
# remote, blob:limit=1k) showed neither `git prune --expire=now` nor `git repack -a -d` fetching anything, while a
# plain `git rev-list --objects --all` did, so the earlier "prune lazily fetches every missing object" explanation is a
# hypothesis. The gate rests on the measured wait. gc.log is deliberately LEFT in place: it keeps `git gc --auto` from
# starting on every fetch. NOTHING else runs on a partial clone; the real fix is a consolidating repack in a quiet
# window (an operator-approved exec job), not a per-sync prune.
GIT_IS_PARTIAL_CLONE=0
if [ "$(git config --get remote.origin.promisor 2>/dev/null || true)" = "true" ] \
   || [ -n "$(git config --get extensions.partialclone 2>/dev/null || true)" ]; then
    GIT_IS_PARTIAL_CLONE=1
fi
if [ -f "${GIT_GC_LOG}" ] && [ "${GIT_IS_PARTIAL_CLONE}" = "1" ]; then
    echo ">>> ${GIT_GC_LOG} present but this is a partial (promisor) clone: skipping 'git prune' (it never finishes inside its cap on this clone, MEASURED 2026-11-16); leaving gc.log so auto-gc stays off; nothing else runs here (prune-packed burned its whole cap on this pack count too)."
elif [ -f "${GIT_GC_LOG}" ]; then
    echo ">>> ${GIT_GC_LOG} present (auto-gc is stuck) — running a bounded git prune..."
    if timeout "${GIT_PRUNE_TIMEOUT_S:-300}" git prune --expire=1.hour.ago; then
        rm -f "${GIT_GC_LOG}" || true
        echo ">>> git prune done; removed .git/gc.log so auto-gc can run again."
    else
        echo ">>> WARNING: git prune failed or timed out — leaving .git/gc.log; continuing with the pull."
    fi
fi

echo ">>> Fetching latest from origin..."
# BL-20260706-GITSYNC-AUTH-BROKEN: the repo went private 2026-07-06, so the
# plain anonymous HTTPS fetch this script relied on since inception no longer
# authenticates ("could not read Username for 'https://github.com'"). The
# credential lives in a GLOBAL git config value
# (http.https://github.com/.extraheader, a Basic-auth header built from a
# fine-grained Contents:Read-only PAT) set once by the one-shot
# vm-git-credential-bootstrap.yml workflow — NOT per-invocation here.
#
# An earlier version of this fix attached the SAME header again per-call via
# `git -c http...extraheader=X fetch`. http.extraheader is a documented
# MULTI-VALUED git config key, so that -c value ADDED to (never replaced)
# the already-global one — git sent BOTH as separate Authorization headers,
# and GitHub's HTTP layer flat-out rejects that: "remote: Duplicate header:
# Authorization" / 400 (confirmed live, BL-20260706-GITSYNC-AUTH-BROKEN
# follow-up). A `-c ...extraheader=` (empty) does NOT clear a multi-valued
# key's other sources either — verified experimentally, not merely assumed.
# So: exactly ONE source of this credential, ever — the global config —
# and this script trusts whatever git already knows how to authenticate
# with, same as before the repo ever went private.
#
# Re-provisioning a fresh VM needs vm-git-credential-bootstrap.yml re-run
# once (its own header explains why) — the global config doesn't survive a
# fresh clone/home-dir.
#
# VM-SPARSE-SYNC (2026-11-02, operator OK "let's try both fixes - better
# organizing the data"): #22365 put 21.6 GB of research caches on main and this
# fetch + reset filled the 45G root disk, blinding the web API. Two defences:
#   (1) a blob size filter on the fetch, so blobs > VM_FETCH_BLOB_LIMIT never
#       enter .git (the clone becomes a partial clone; a blob the checkout DOES
#       need is lazily fetched by git with the same global credential), and
#   (2) a sparse checkout whose patterns live in ONE versioned file,
#       deploy/vm-sparse-checkout, read from origin/main AFTER the fetch (so the
#       newest patterns apply on this very tick) and re-applied every run, so
#       bulk research artefacts are never written to the working tree.
# Both are contained: a failure is a WARNING and the sync continues with a
# full checkout (no halting — Prime Directive rule 7).
# >>> VM-SPARSE-SYNC begin (extracted + run by tests/test_vm_sparse_checkout.py)
VM_FETCH_BLOB_LIMIT="${VM_FETCH_BLOB_LIMIT:-5m}"
if ! git fetch --prune --filter="blob:limit=${VM_FETCH_BLOB_LIMIT}" origin; then
    echo ">>> WARNING: filtered fetch failed — retrying an unfiltered fetch."
    git fetch --prune origin
fi

SPARSE_SRC="deploy/vm-sparse-checkout"
SPARSE_DST="$(git rev-parse --git-path info/sparse-checkout)"
# GIT-SYNC-PRUNE-STUCK (manager go 2026-11-16): `git read-tree -mu HEAD` below took 2 min 9 s of a 2 min 20 s no-change
# run (MEASURED by the [timing] lines, 21:12:46-21:14:55Z). It only has work to do when the PATTERNS changed (or the
# sparse checkout was just enabled): `reset --hard` already handles every entry it updates. So it runs when the sha of
# the patterns differs from the marker written after the last successful run, when the marker is missing, when sparse
# was just enabled, when the patterns are unreadable (old behaviour), or when the marker is a day old (drift
# self-heals). The marker is written ONLY after read-tree succeeds.
SPARSE_APPLIED_MARKER="${SPARSE_APPLIED_MARKER:-${SPARSE_DST}.applied}"
SPARSE_REAPPLY_MAX_AGE_S="${SPARSE_REAPPLY_MAX_AGE_S:-86400}"
SPARSE_SHA=""
SPARSE_JUST_ENABLED=0
if SPARSE_PATTERNS="$(git show "origin/main:${SPARSE_SRC}" 2>/dev/null)" && [ -n "${SPARSE_PATTERNS}" ]; then
    mkdir -p "$(dirname "${SPARSE_DST}")"
    printf '%s\n' "${SPARSE_PATTERNS}" > "${SPARSE_DST}.tmp" && mv -f "${SPARSE_DST}.tmp" "${SPARSE_DST}"
    SPARSE_SHA="$(printf '%s\n' "${SPARSE_PATTERNS}" | sha256sum | cut -d' ' -f1)"
    if [ "$(git config --bool core.sparseCheckout 2>/dev/null || echo false)" != "true" ]; then
        SPARSE_JUST_ENABLED=1
    fi
    git config core.sparseCheckout true
    git config core.sparseCheckoutCone false
    echo ">>> Sparse checkout patterns applied from origin/main:${SPARSE_SRC}."
else
    echo ">>> WARNING: origin/main:${SPARSE_SRC} unreadable — leaving the current checkout shape unchanged."
fi

# VM-OVERLAY-FIELD-LEVEL: precompute the overlay merges against origin/main BEFORE the reset, so after it the overlaid files
# are put back by one atomic rename (a reader never sees main's un-overlaid copy for the python-startup + merge time, and
# never a torn file). Best effort: a failure here only means the post-reset step computes the merge itself.
OVERLAY_PREP_FILE="${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}/../config-overlay-prepared.json"
rm -f "${OVERLAY_PREP_FILE}" 2>/dev/null || true
if [ -d "${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}/config" ] && [ -f "${REPO_DIR}/src/config/config_overlay.py" ]; then
    ( cd "${REPO_DIR}" && /usr/bin/python3 -m src.config.config_overlay prepare \
        --overlay-dir "${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}" --repo-dir "${REPO_DIR}" \
        --ref origin/main --out "${OVERLAY_PREP_FILE}" ) >/dev/null 2>&1 || true
fi
# VM-OVERLAY-RESET-WINDOW (2026-12-03): keep the reset from touching overlaid files at all. git rewrites every overlaid
# (dirty) file at the START of the ~90 s reset, so readers (trader, web api, a restart) saw main's un-overlaid copy
# (measured 2026-12-03 10:20:05Z-10:25:35Z: 5.5 min, a real-money tighten clipped by main's 1x ATR floor). skip-worktree
# cannot hold under sparse checkout (git clears it), so `protect` writes each prepared merge (overlay over the NEW main)
# atomically, drops the overlaid paths from the INDEX only and builds a synthetic commit = origin/main minus those paths;
# the reset below runs against it (they are untracked files then, which a reset leaves alone) and `reset --mixed origin/main`
# afterwards puts HEAD + index at main (work tree untouched). Best effort: with no commit, or on any failure, it is the plain
# `git reset --hard origin/main` of before and the apply below restores the overlay.
OVERLAY_PROTECT_STATE="$(dirname "${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}")/config-overlay-protected.json"
RESET_TARGET="origin/main"
if [ -f "${REPO_DIR:-${PWD}}/src/config/config_overlay.py" ] && [ -d "${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}/config" ]; then
    _protect_out=$( cd "${REPO_DIR:-${PWD}}" && /usr/bin/python3 -m src.config.config_overlay protect \
        --overlay-dir "${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}" --repo-dir "${REPO_DIR:-${PWD}}" \
        --ref origin/main --prepared "${OVERLAY_PREP_FILE:-/nonexistent}" --state "${OVERLAY_PROTECT_STATE}" 2>/dev/null ) || _protect_out=""
    _protect_commit=$(printf '%s' "${_protect_out}" | /usr/bin/python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("commit") or "")
except Exception: print("")' 2>/dev/null || true)
    if [ -n "${_protect_commit}" ]; then
        RESET_TARGET="${_protect_commit}"
        echo ">>> [overlay] protected overlaid paths from the reset (synthetic commit ${_protect_commit:0:10}): ${_protect_out}"
    else
        echo ">>> WARNING: [overlay] protect made no commit (${_protect_out:-no output}) — the reset will rewrite overlaid files until the apply below."
    fi
fi
echo ">>> Hard-resetting to origin/main (VM is a read-only mirror)..."
git reset --hard "${RESET_TARGET}"
if [ "${RESET_TARGET}" != "origin/main" ]; then
    git reset -q --mixed origin/main || { echo ">>> WARNING: [overlay] reset --mixed origin/main failed — plain hard reset instead."; git reset --hard origin/main; }
fi
# the synthetic commit must never remain HEAD (it would be recorded as the deployed sha)
if [ "$(git log -1 --format=%s HEAD 2>/dev/null || true)" = "${OVERLAY_PROTECT_SUBJECT:-overlay-protect: origin/main minus overlaid paths}" ]; then
    echo ">>> WARNING: [overlay] HEAD is still on the synthetic commit — plain hard reset to origin/main."
    git reset --hard origin/main
fi
echo ">>> [timing] hard-reset done"
# reset --hard only re-evaluates entries it updates; re-apply the patterns to
# the WHOLE index so files already on disk that now match an exclusion are
# removed (the one-time cleanup) and the shape is idempotent every tick.
# `read-tree -mu HEAD` is the portable form of `git sparse-checkout reapply`.
if [ "$(git config --bool core.sparseCheckout 2>/dev/null || echo false)" = "true" ]; then
    SPARSE_RUN_WHY=""
    SPARSE_MARK_SHA=""
    SPARSE_MARK_AT=""
    if [ -r "${SPARSE_APPLIED_MARKER}" ]; then
        read -r SPARSE_MARK_SHA SPARSE_MARK_AT < "${SPARSE_APPLIED_MARKER}" 2>/dev/null || true
    fi
    SPARSE_NOW="$(date +%s)"
    case "${SPARSE_MARK_AT}" in ''|*[!0-9]*) SPARSE_MARK_AT="";; esac
    if [ -z "${SPARSE_SHA}" ]; then
        SPARSE_RUN_WHY="patterns unreadable (old behaviour)"
    elif [ "${SPARSE_JUST_ENABLED}" = "1" ]; then
        SPARSE_RUN_WHY="sparse checkout just enabled"
    elif [ -z "${SPARSE_MARK_SHA}" ] || [ -z "${SPARSE_MARK_AT}" ]; then
        SPARSE_RUN_WHY="no applied marker"
    elif [ "${SPARSE_MARK_SHA}" != "${SPARSE_SHA}" ]; then
        SPARSE_RUN_WHY="patterns changed (${SPARSE_MARK_SHA:0:8} -> ${SPARSE_SHA:0:8})"
    elif [ $(( SPARSE_NOW - SPARSE_MARK_AT )) -ge "${SPARSE_REAPPLY_MAX_AGE_S}" ]; then
        SPARSE_RUN_WHY="periodic safety re-apply (marker $(( SPARSE_NOW - SPARSE_MARK_AT )) s old)"
    fi
    if [ -n "${SPARSE_RUN_WHY}" ]; then
        echo ">>> [timing] sparse re-apply (git read-tree -mu HEAD) start: ${SPARSE_RUN_WHY}"
        if git read-tree -mu HEAD; then
            if [ -n "${SPARSE_SHA}" ]; then
                { printf '%s %s\n' "${SPARSE_SHA}" "${SPARSE_NOW}" > "${SPARSE_APPLIED_MARKER}.tmp" \
                    && mv -f "${SPARSE_APPLIED_MARKER}.tmp" "${SPARSE_APPLIED_MARKER}"; } \
                    || echo ">>> WARNING: could not write the sparse applied marker ${SPARSE_APPLIED_MARKER} — the next run re-applies."
            fi
        else
            echo ">>> WARNING: sparse re-apply (git read-tree -mu HEAD) failed — continuing (marker not written, the next run retries)."
        fi
        echo ">>> [timing] sparse re-apply done"
    else
        echo ">>> [timing] sparse re-apply skipped: patterns unchanged (${SPARSE_SHA:0:8}), last applied $(( SPARSE_NOW - SPARSE_MARK_AT )) s ago"
    fi
fi
# <<< VM-SPARSE-SYNC end

# >>> VM-CONFIG-OVERLAY (operator 2026-12-01, chat to Manager Session 2026-12-01a, verbatim: "When I tell you to do a
# configuration change, there should be a short 5 to 10 minutes ... There should be no code, and I never want to hear
# about another PR push and CI checks for a configuration change"). Config VALUES live on the VM: a file at
# ${OVERLAY_DIR}/config/<path> replaces the repo copy of config/<path> right after the hard reset, every tick, so a
# VM-side config edit (written through the ops channel `exec`, logged in the VM change ledger) is never undone by this
# sync. ONLY config/ is overlaid (code always comes from origin/main). The overlay itself restarts nothing: whoever
# writes it restarts the service that reads it. Remove a file from the overlay to fall back to the repo copy.
OVERLAY_DIR="${VM_CONFIG_OVERLAY_DIR:-/home/ubuntu/ict-runtime-config/overlay}"
# FIELD-LEVEL (VM-OVERLAY-FIELD-LEVEL, 2026-12-02): a *.yaml overlay file holds ONLY the overridden keys and is deep-merged
# over main's file (src/config/config_overlay.py), so later main changes to other keys flow through; other files are still
# copied whole. A malformed overlay logs + alerts and leaves main's file in effect (never an empty config, never a failed
# tick). Report: ${OVERLAY_DIR}/../config-overlay-report.json. Fallback if the module is absent (old checkout): whole-file cp.
if [ -d "${OVERLAY_DIR}/config" ]; then
    if [ -f "${REPO_DIR}/src/config/config_overlay.py" ]; then
        ( cd "${REPO_DIR}" && /usr/bin/python3 -m src.config.config_overlay apply \
            --overlay-dir "${OVERLAY_DIR}" --repo-dir "${REPO_DIR}" \
            --prepared "${OVERLAY_PREP_FILE:-/nonexistent}" ) \
            && echo ">>> [overlay] field-level apply done (report: $(dirname "${OVERLAY_DIR}")/config-overlay-report.json)" \
            || echo ">>> WARNING: [overlay] field-level apply failed — the repo (main) copy stays this tick."
    else
        find "${OVERLAY_DIR}/config" -type f | while read -r _ov_src; do
            _ov_rel="${_ov_src#"${OVERLAY_DIR}"/}"
            mkdir -p "$(dirname "${REPO_DIR}/${_ov_rel}")" \
                && cp -p "${_ov_src}" "${REPO_DIR}/${_ov_rel}" \
                && echo ">>> [overlay] applied ${_ov_rel}" \
                || echo ">>> WARNING: [overlay] could not apply ${_ov_rel} — the repo copy stays this tick."
        done
    fi
fi
# VM-OVERLAY-RESET-WINDOW: the apply above is idempotent over HEAD; verify every protected file still equals its merged value
# (window 0) and clear the state.
if [ -f "${REPO_DIR:-${PWD}}/src/config/config_overlay.py" ] && [ -f "${OVERLAY_PROTECT_STATE:-/nonexistent}" ]; then
    _release_out=$( cd "${REPO_DIR:-${PWD}}" && /usr/bin/python3 -m src.config.config_overlay release --repo-dir "${REPO_DIR:-${PWD}}" \
        --state "${OVERLAY_PROTECT_STATE}" 2>/dev/null ) || true
    [ -n "${_release_out:-}" ] && echo ">>> [overlay] reset window check: ${_release_out}"
fi
# <<< VM-CONFIG-OVERLAY end

if [ "$(git log -1 --format=%s HEAD 2>/dev/null || true)" = "${OVERLAY_PROTECT_SUBJECT:-overlay-protect: origin/main minus overlaid paths}" ]; then
    echo ">>> WARNING: [overlay] HEAD is a synthetic overlay-protect commit at the post-sync check — resetting to origin/main so it is never recorded as deployed."
    git reset --hard origin/main
fi
POST_SYNC_HEAD=$(git rev-parse HEAD 2>/dev/null || echo "unknown")
echo ">>> Post-sync HEAD: ${POST_SYNC_HEAD}"

# ---------------------------------------------------------------------------
# GATEWAY VM short-circuit (BL-20260622-GATEWAY-GIT-SYNC).
#
# The dedicated IB-Gateway VM is a MINIMAL box: it runs only the Docker
# IB-Gateway container + a couple of stdlib-only systemd units
# (ict-ib-gateway-{watchdog,reset}). It deliberately has NO bot venv and NO
# .env. The rest of this script is the TRADER deploy: it `pip install -r
# requirements.txt` (the full bot dependency tree) and restarts every
# enumerated ict-*.service. Neither belongs on the gateway VM — a pip install
# would bloat the minimal box, and the service enumeration could START the
# trader/web-api there (they're copied as unit files but never meant to run).
# So on the gateway, do the gateway-appropriate deploy only: refresh the unit
# FILES (install_systemd_units.sh is idempotent + role-gates its own enables)
# and bounce the gateway timers so a changed cadence/ExecStart takes effect —
# then exit BEFORE the pip + trader-service-restart section. Keyed on the
# /etc/ict-vm-role marker (written by provision_ib_gateway.sh). The live trader
# VM has no marker (correctly — it must NOT enable the gateway watchdog), so
# guard the read with a readability test FIRST: an input redirection `< file`
# that fails is reported by the shell BEFORE the command's `2>/dev/null` takes
# effect, leaking a "No such file or directory" warning every deploy
# (BL-20260623-VMROLE). The `[ -r ]` guard makes a missing marker a clean
# empty-role default (= non-gateway), no noise.
VM_ROLE=""
[ -r /etc/ict-vm-role ] && VM_ROLE="$(tr -d '[:space:]' < /etc/ict-vm-role 2>/dev/null || true)"
if [ "${VM_ROLE}" = "gateway" ]; then
    if [ "${PRE_SYNC_HEAD}" = "${POST_SYNC_HEAD}" ]; then
        echo ">>> [gateway] HEAD unchanged (${POST_SYNC_HEAD:0:7}); nothing to deploy."
        echo "===== DEPLOY COMPLETE (gateway no-op): $(date) ====="
        exit 0
    fi
    echo ">>> [gateway] ${PRE_SYNC_HEAD:0:7} -> ${POST_SYNC_HEAD:0:7}: refreshing units (NO pip, NO trader restart)."
    if bash "${REPO_DIR}/scripts/install_systemd_units.sh"; then
        echo ">>> [gateway] systemd units in sync."
    else
        echo ">>> [gateway] WARNING: install_systemd_units.sh exited nonzero — see journal."
    fi
    # Bounce the gateway timers so a changed OnUnitActiveSec/ExecStart lands now
    # (daemon-reload alone may not reschedule an already-active timer). Tolerant:
    # a unit that isn't installed on this host is simply skipped.
    "${SYSTEMCTL[@]}" restart ict-ib-gateway-watchdog.timer ict-ib-gateway-reset.timer 2>/dev/null \
        || echo ">>> [gateway] note: could not restart one/both gateway timers (may not be installed)."
    echo "===== DEPLOY COMPLETE (gateway): $(date) ====="
    exit 0
fi

# ---------------------------------------------------------------------------
# S-020: Telegram ping fanout, state-file driven.
#
# We compare against the LAST-NOTIFIED head (persisted in
# runtime_logs/notify_state.txt), NOT this run's PRE_SYNC_HEAD. Why:
# during S-019 debugging the operator manually `git reset --hard`d to
# advance HEAD outside the timer's window. PRE_SYNC_HEAD only remembers
# this run, so the next tick sees pre==post and skipped the ping —
# CP-2026-04-30-15 (#226) was permanently lost. The state file fixes
# that: as long as POST_SYNC_HEAD differs from what we last pinged for,
# we ping, regardless of how HEAD got there.
#
# Auto-ping test flag: if runtime_flags/auto_ping_test.flag exists, we
# force a notify_on_pull run with --force-checkpoint, which emits a
# checkpoint ping even if the diff doesn't naturally include
# CHECKPOINT_LOG.md. The flag file is consumed (deleted) on success.
#
# Failures here are logged but do NOT abort the deploy: a broken ping
# channel must not break the deploy channel. The state file is updated
# only on success, so the next tick retries.
# ---------------------------------------------------------------------------
NOTIFY_STATE_DIR="${REPO_DIR}/runtime_logs"
NOTIFY_STATE_FILE="${NOTIFY_STATE_DIR}/notify_state.txt"
AUTO_PING_TEST_FLAG="${REPO_DIR}/runtime_flags/auto_ping_test.flag"
mkdir -p "${NOTIFY_STATE_DIR}"
LAST_NOTIFIED_HEAD=$(cat "${NOTIFY_STATE_FILE}" 2>/dev/null || true)
# Bootstrap: on first run after this fix lands the state file is absent.
# notify_on_pull.py treats "unknown" as a hard short-circuit (no diff,
# no blocker scan), so we'd silently miss the very first checkpoint
# ping. Default to HEAD~1 so the merge commit's diff (which includes
# CHECKPOINT_LOG.md when this PR lands) actually fires a ping.
if [ -z "${LAST_NOTIFIED_HEAD}" ]; then
    LAST_NOTIFIED_HEAD=$(git rev-parse HEAD~1 2>/dev/null || echo "unknown")
    echo ">>> No notify_state.txt — bootstrapping with HEAD~1=${LAST_NOTIFIED_HEAD:0:7}"
fi

NOTIFY_ARGS=(--pre "${LAST_NOTIFIED_HEAD}" --post "${POST_SYNC_HEAD}")
if [ -f "${AUTO_PING_TEST_FLAG}" ]; then
    echo ">>> auto_ping_test.flag detected — adding --force-checkpoint"
    NOTIFY_ARGS+=(--force-checkpoint)
fi

if [ "${LAST_NOTIFIED_HEAD}" != "${POST_SYNC_HEAD}" ] || [ -f "${AUTO_PING_TEST_FLAG}" ]; then
    echo ">>> Sending Telegram pings (last_notified=${LAST_NOTIFIED_HEAD:0:7} -> head=${POST_SYNC_HEAD:0:7})..."
    if /usr/bin/python3 scripts/notify_on_pull.py "${NOTIFY_ARGS[@]}"; then
        echo ">>> Pings dispatched."
        echo "${POST_SYNC_HEAD}" > "${NOTIFY_STATE_FILE}"
        if [ -f "${AUTO_PING_TEST_FLAG}" ]; then
            rm -f "${AUTO_PING_TEST_FLAG}"
            echo ">>> Consumed auto_ping_test.flag."
        fi
    else
        echo ">>> WARNING: notify_on_pull exited nonzero — leaving state file untouched so next tick retries."
    fi
else
    echo ">>> notify state already at HEAD (${POST_SYNC_HEAD:0:7}); no pings to send."
fi

# ---------------------------------------------------------------------------
# Restart only when HEAD actually moved during THIS run.
#
# Originally we restarted unconditionally on every 5-minute git-sync tick,
# reasoning that a no-op restart is cheap. That broke the S-014.5
# Telegram-dispatched VM runner: a /vm invocation that lands within ~30 s
# of the next git-sync tick gets killed by the bot restart (the wrapper
# subprocess is in the bot's cgroup and dies with it).
#
# We now restart ONLY when the new HEAD differs from the pre-sync HEAD.
# Trade-off: if an operator does a manual `git reset --hard` to a different
# revision and the timer happens not to advance HEAD on its next tick,
# the running Python processes will hold the previous in-memory copy
# until the next deploy. That is a rare path and is handled by a manual
# `sudo systemctl restart ict-trader-live ict-telegram-bot ict-web-api`.
#
# Defense in depth: even when HEAD advances, skip the restart if any
# claude-vm-runner@*.service unit is currently active — the next
# git-sync tick (5 min) will pick up the change with no /vm in flight.
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# BL-20260714-DEPLOY-STALE-ON-OOB-SYNC: restart when the RUNNING code is stale,
# not merely when THIS fetch moved HEAD.
#
# The old gate skipped the restart whenever PRE_SYNC_HEAD == POST_SYNC_HEAD —
# "this fetch pulled nothing new". But HEAD can advance on disk WITHOUT these
# long-running Python processes being bounced: a manual `git reset --hard`, or
# any sync path that moved the worktree without a restart. The processes then
# hold the OLD in-memory code while HEAD (and this run's PRE==POST) look clean,
# so the deploy skipped and the change never went live — the exact gap the
# PRE_SYNC_HEAD comment above flagged as "handled by a manual restart".
#
# We record the SHA the services were last (re)started onto in a marker file
# (runtime_logs/deployed_sha.txt — alongside notify_state.txt; both survive the
# `git reset --hard` above because runtime_logs/ is untracked) and drive the
# restart decision off THAT, so drift is caught however HEAD got where it is.
# Fail-safe: an absent/unresolvable marker falls back to PRE_SYNC_HEAD (the
# historical behaviour), so a fresh VM never restart-storms on an unknown —
# only a POSITIVELY-recorded older SHA forces a restart when HEAD didn't move.
# ---------------------------------------------------------------------------
DEPLOYED_SHA_FILE="${REPO_DIR}/runtime_logs/deployed_sha.txt"
LAST_DEPLOYED_SHA="$(tr -d '[:space:]' < "${DEPLOYED_SHA_FILE}" 2>/dev/null || true)"
if [ -n "${LAST_DEPLOYED_SHA}" ] && git rev-parse -q --verify "${LAST_DEPLOYED_SHA}^{commit}" >/dev/null 2>&1; then
    RUNTIME_BASE="${LAST_DEPLOYED_SHA}"
else
    RUNTIME_BASE="${PRE_SYNC_HEAD}"
fi

if [ "${RUNTIME_BASE}" = "${POST_SYNC_HEAD}" ]; then
    echo ">>> Running processes already deployed at ${POST_SYNC_HEAD:0:7}; nothing to deploy."
    echo "===== DEPLOY COMPLETE: $(date) ====="
    exit 0
fi
if [ "${PRE_SYNC_HEAD}" = "${POST_SYNC_HEAD}" ]; then
    echo ">>> This fetch moved nothing (HEAD ${POST_SYNC_HEAD:0:7}), but running code is at ${RUNTIME_BASE:0:7} — deploying to clear drift."
fi

# ---------------------------------------------------------------------------
# BL-20260529-002: skip the disruptive restart for NON-RUNTIME commits.
#
# A docs/comms-only commit (a session-end handoff, a health-review backlog
# touch, a sprint log) used to run the full dependency-install + systemd
# unit-refresh + restart-every-ict-*-service path — bouncing the live
# money-path trader (and blinding the web-api read surface for ~5-7 min)
# for a change that touches no code the running processes load. Observed
# three /health-reviews running (2026-05-29 x2, 2026-06-01) where a pure
# docs commit reset the trader uptime.
#
# We diff PRE..POST and, if EVERY changed path is in a known-safe,
# non-runtime set (docs/, tests/, .claude/, .github/, and top-level *.md),
# skip the restart entirely: the working tree was already synced by the
# hard-reset above and the Telegram pings already fired. .github/ is safe
# because Actions workflows run on GitHub-hosted runners, never on this VM,
# so the long-running Python processes never load them — a workflow-only
# merge (the bulk of the diag/ops PRs; 2026-06-15 had a full day of them,
# each triggering a needless restart attempt) must not bounce the live
# trader. ANYTHING else — src/, ml/,
# config/, deploy/, scripts/, comms/ (read at runtime by the insights /
# order-package / comms-handler paths), requirements*, pyproject, etc. —
# falls through to the normal restart below.
#
# RESTART-SAFE (2026-10-03, PI-20261003-OJTPWGCC-0001) widened the safe set by
# six paths no long-running process imports or caches: research/ (queue units +
# results), runtime_logs/ (CI-committed artifacts such as replay_pregate/),
# scripts/research/ and scripts/ci/ (offline tools and CI guards — src/ imports
# only scripts.ops and scripts.ml), comms/research/ and comms/strategy_evidence/
# (evidence records; no src/ reader). MEASURED over 2026-09-30T15:58Z..
# 2026-10-03T06:00Z: all 112 ict-trader-live process starts were this script's
# restarts (soak process boundaries vs this unit's journal), and 45 of them
# changed nothing outside the widened set. Each restart can land inside a
# leg's decision window, so a needless one is not free. comms/ OUTSIDE the
# subdirectories listed in the regex stays runtime (claude_strategy_scores.jsonl
# and strategy_reviews/ have src/ readers).
#
# comms/macro/ joined the safe set on 2026-10-04 (PI-20261004-PUQ1APTH-0006): a
# workflow append to comms/macro/valuation_snapshots.jsonl alone restarted the
# trader on 2026-10-03T13:31Z. IMPORT-TIME PROOF (grep of src/, scripts/ops,
# scripts/ml and scripts/*.py on 2026-10-04, for `comms/macro`,
# `"comms", "macro"`, `/ "macro"` and every basename under comms/macro/):
#   - The ONLY long-running-process reader is
#     src/units/strategies/macro_thesis/valuation_store.py
#     (COMMITTED_SNAPSHOT_SUBPATH = ("comms", "macro", "valuation_snapshots.jsonl")).
#     read_snapshot_records() opens the file on EVERY call. There is no
#     module-level read, no lru_cache and no module global holding its content.
#   - Its one runtime caller is thesis_tick.run_macro_thesis_tick(), which
#     src/main.py calls once per trader tick (cadence-gated). So the next due
#     tick reads the new rows without a restart.
#   - No src/web router reads comms/macro. The only other hits are
#     scripts/ops/check_artifact_validity.py and sweep_stale_automation_prs.py,
#     which are per-invocation CLIs that src/ never imports.
# Re-run the grep before adding an import-time cache of any comms/macro file.
#
# DEPLOY-RESTART-ON-DATA-MIRRORS (2026-11-04, Tier 2, operator pre-approval
# "Pre-approve (Recommended)"; finding in docs/plans/WORK-STORE-DESIGN-2026-11.md
# § 5 / Appendix B): all 21 trader restarts on 11-04 followed a bot DATA merge
# (desk mirror, live-review mirror, forecast-grade, ...), none a human code
# merge. Fifteen bot-written comms/ data trees joined the safe set:
#   comms/{desk,live_review,live_parity,cloud,prop_survival,claude_judgments,
#   reviews,ops,ci,ml-plan,news_alpha,strategy_reviews,reports,data_lake,backups,live_bar,mandate_evidence,perf_followup}/
#   and the one file comms/claude_strategy_scores.jsonl (anchored with $).
# IMPORT-TIME PROOF (AST scan of src/, scripts/{ops,ml,prop}/, scripts/*.py,
# ml/, bin/ for every string naming these trees, plus an `open` audit hook
# while importing src.main, src.web.api.main and the three src.bot entry
# points with the scripts.ops modules the web-api imports in-process):
#   - No module opens any of them at import (audit hook: 0 opens; positive
#     control caught a planted comms/ read). No reference sits in a function
#     with an lru_cache/cache decorator or one that writes a `global`.
#   - Readers in long-running units, all per call / per request:
#     comms/live_review/reviews.jsonl -- live_review_due.read_reviews() opens
#       it per call; live_review_rows.py reads `git show <ref>:` per call.
#     comms/desk/* -- desk_packet_wake / desk_event_trigger fetch it from the
#       desk/decisions BRANCH via the GitHub contents API per call (not the
#       tree); desk_scan_packet.PACKETS_DIR is a write target.
#     comms/claude_strategy_scores.jsonl -- order_packages._load_claude_scores()
#       per request; insights data_sources._read_strategy_scores() per call
#       (ict-insights-generator is a oneshot).
#     comms/live_parity/latest.json -- render_daily_brief._live_parity_line()
#       per brief render.
#     comms/strategy_reviews/, comms/reports/ -- their web-api routers resolve
#       the dir and read it per request.
#   - The rest have no reader in any long-running unit (only per-invocation
#     scripts/ops CLIs, scripts/ci guards, scripts/research, ml/ on the trainer).
# comms/ outside these trees stays runtime, e.g. comms/ml_universe/ (trader
# input with an mtime-keyed cache), broker_truth_ledger.json, gpu_spend_ledger.
# Re-run the scan before adding an import-time read or cache of any of them.
#
# tools/phone-executor/ and tools/phone-probe/ joined the safe set on 2026-10-15
# (TRADER-RESTART-GATE, manager finding): they are Android app sources, built
# into an APK by .github/workflows/phone-executor-apk.yml on a GitHub runner and
# installed on the operator's phone. MEASURED by grep of src/, scripts/ (outside
# research/ci), deploy/, bin/, ml/, utils/, sim/ and the top-level *.sh: no
# reader (the one hit, src/prop/phone_reconcile.py, is a docstring). The VM talks
# to the phone over its API, never through these files. Over 2026-10-08..10-15
# tools/phone-executor/ was among the paths forcing 17 of the 119 replayed
# trader restarts (trader_import_closure.py replay, merges per forcing area).
#
# deploy/trainer/ joined the safe set on 2026-11-05 (RESTART-GAP-EXIT-FIRST):
# trainer-VM-only units + the trainer console Caddyfile. The 10:58Z trader
# restart that day was forced by deploy/trainer/Caddyfile.console alone
# ("non_py_runtime"). MEASURED by `git grep` of every tracked file outside
# docs/tests/research: the readers are the trainer-console-ingress workflow
# (a GitHub runner scp to the trainer), scripts/ops/install_trainer_*.sh (run
# ON the trainer via trainer-vm-diag), and comments. install_systemd_units.sh
# globs deploy/*.service non-recursively, so the live VM never installs them.
#
# EXCEPTION (OA-16(d), PI-20261004-GCFA5DOR-0010): scripts/research/ is
# non-runtime EXCEPT the modules the web-api's /api/bot/work/brief imports
# IN-PROCESS. src/web/api/routers/work.py imports
# scripts.ops.render_daily_brief, which imports
# scripts.research.queue_throughput (render_daily_brief.py:334/365). Python
# caches them in sys.modules, so only a restart loads a change. The list below
# is that import closure, MEASURED by building and rendering the brief and
# collecting every loaded module file under scripts/research/.
# tests/test_deploy_pull_restart_runtime_gate.py re-measures the closure and
# fails if a module the brief loads is missing from the list.
# src/web/api/routers/diag.py carries the same two patterns for restart_pending,
# and tests/test_diag_restart_pending_lockstep.py pins them equal.
#
# FAIL-SAFE: if the diff cannot be computed, or comes back empty while HEAD
# moved, we DO restart. An unnecessary restart is the prior status quo; a
# MISSED restart would pin the running processes to stale code. Only a
# non-empty, fully-safe diff is allowed to skip. Override: set
# DEPLOY_FORCE_RESTART=1 to force the restart path regardless of the diff.
# ---------------------------------------------------------------------------
if [ "${DEPLOY_FORCE_RESTART:-0}" != "1" ]; then
    # Diff from RUNTIME_BASE (the SHA the running code is actually on) rather
    # than PRE_SYNC_HEAD, so a drift deploy (HEAD didn't move this fetch, but
    # the marker is behind) evaluates the files that changed since the running
    # processes started — not an empty PRE..POST diff.
    # --no-renames: a rename is reported as BOTH paths, so moving a runtime file
    # into a non-runtime directory (src/x.py -> scripts/research/x.py) still
    # restarts — rename detection would otherwise show only the new path.
    echo ">>> [timing] runtime gate (git diff ${RUNTIME_BASE:0:7}..${POST_SYNC_HEAD:0:7}) start"
    CHANGED_FILES="$(git diff --no-renames --name-only "${RUNTIME_BASE}" "${POST_SYNC_HEAD}" 2>/dev/null || true)"
    echo ">>> [timing] runtime gate git diff done"
    if [ -n "${CHANGED_FILES}" ]; then
        # Strip the known-safe non-runtime paths; anything left needs a restart.
        RUNTIME_CHANGES="$(printf '%s\n' "${CHANGED_FILES}" \
            | grep -vE '^(docs/|tests/|\.claude/|\.github/|[^/]+\.md$|research/|runtime_logs/|scripts/research/|scripts/ci/|comms/research/|comms/strategy_evidence/|comms/macro/|comms/(desk|live_review|live_parity|cloud|prop_survival|claude_judgments|reviews|ops|ci|ml-plan|news_alpha|strategy_reviews|reports|data_lake|backups|live_bar|mandate_evidence|perf_followup)/|comms/claude_strategy_scores\.jsonl$|tools/phone-executor/|tools/phone-probe/|deploy/trainer/|\.gitignore$|\.gitattributes$)' || true)"
        # Add back the scripts/research modules the web-api imports in-process
        # (the EXCEPTION above). Without this the brief serves stale code.
        IN_PROCESS_CHANGES="$(printf '%s\n' "${CHANGED_FILES}" \
            | grep -E '^scripts/research/(dispatch_queue|e35_bracket_geometry_sweep|m20_fleet_exit_sweep|m20_wf_effective|queue_grade|queue_replenish|queue_throughput|research_queue)\.py$' || true)"
        RUNTIME_CHANGES="${RUNTIME_CHANGES}${IN_PROCESS_CHANGES}"
        if [ -z "${RUNTIME_CHANGES}" ]; then
            echo ">>> Non-runtime commit (${RUNTIME_BASE:0:7} -> ${POST_SYNC_HEAD:0:7}): only non-runtime paths changed (docs/tests/.claude/.github/top-level-md/research/runtime_logs/scripts/{research,ci}/comms/{research,strategy_evidence,macro,desk,live_review,live_parity,cloud,prop_survival,claude_judgments,reviews,ops,ci,ml-plan,news_alpha,strategy_reviews,reports,data_lake,backups,live_bar,mandate_evidence,perf_followup}/comms/claude_strategy_scores.jsonl/tools/{phone-executor,phone-probe}/deploy/trainer/.gitignore/.gitattributes)"
            echo ">>> Code synced + pings sent; skipping dependency install, unit refresh, and service restart (BL-20260529-002)."
            printf '%s\n' "${CHANGED_FILES}" | sed 's/^/>>>   changed: /'
            # The running processes' RUNTIME code already matches POST (only
            # non-loaded files differ), so record it as deployed — otherwise
            # this skip would re-fire every 5-min tick while the marker lags HEAD.
            heal_devnull || true  # same marker-write 2>/dev/null bug on the docs-only skip path
            printf '%s\n' "${POST_SYNC_HEAD}" > "${DEPLOYED_SHA_FILE}" 2>/dev/null || true
            echo "===== DEPLOY COMPLETE (no runtime change; restart skipped): $(date) ====="
            exit 0
        fi
    fi
fi

# ---------------------------------------------------------------------------
# TRADER-RESTART-GATE (operator decision 2026-10-15, "Build it (Recommended)",
# Phase 1): a runtime diff restarts EVERY long-running unit below, but the
# trader only needs a restart when the diff touches something IT loads.
# MEASURED over the 879 first-parent merges 2026-10-08T09:40Z..2026-10-15T09:40Z:
# of 168 runtime merges, 42 changed only src/ or scripts/ .py files outside the
# trader's import closure (web-api routers, ops CLIs) and bounced the trader for
# nothing. scripts/ops/trader_import_closure.py replay regenerates the split.
#
# The trader restarts iff a path changed since the TRADER's own deployed sha is
#   (a) a .py in its static import closure from src.main
#       (config/trader_import_closure.txt UNION a live recompute on this tree),
#   (b) a non-.py path outside the non-runtime set above, or
#   (c) a .py outside src/ and scripts/ outside that set.
# Every other unit keeps the rule above, unchanged.
#
# Per-unit marker: runtime_logs/deployed_sha_trader.txt is the sha the trader
# was last (re)started onto. A skipped trader KEEPS its older sha, so the next
# deploy diffs from what the trader really loaded and a change it skipped can
# never be lost; deployed_sha.txt keeps meaning "every other unit".
#
# FAIL-SAFE: restart unless the gate positively says SKIP. A missing/unreadable
# trader marker, a diff that fails or is empty, a missing closure file, a closure
# file that does not parse, any python error: RESTART. A trader that is not
# active is never skipped (the deploy's revive of a crashed trader is kept).
# DEPLOY_FORCE_RESTART=1 bypasses the gate.
# ---------------------------------------------------------------------------
echo ">>> [timing] trader restart gate (import closure) start"
TRADER_DEPLOYED_SHA_FILE="${REPO_DIR}/runtime_logs/deployed_sha_trader.txt"
TRADER_RESTART=1
TRADER_GATE_NOTE="restart (default)"
TRADER_BASE="${RUNTIME_BASE}"
LAST_TRADER_SHA="$(tr -d '[:space:]' < "${TRADER_DEPLOYED_SHA_FILE}" 2>/dev/null || true)"
if [ "${DEPLOY_FORCE_RESTART:-0}" = "1" ]; then
    TRADER_GATE_NOTE="restart (DEPLOY_FORCE_RESTART=1)"
elif [ -z "${LAST_TRADER_SHA}" ] || ! git rev-parse -q --verify "${LAST_TRADER_SHA}^{commit}" >/dev/null 2>&1; then
    TRADER_GATE_NOTE="restart (no resolvable trader deploy marker)"
else
    TRADER_BASE="${LAST_TRADER_SHA}"
    if [ "${TRADER_BASE}" = "${POST_SYNC_HEAD}" ]; then
        TRADER_CHANGED=""
        TRADER_GATE_NOTE="skip (trader already deployed at ${POST_SYNC_HEAD:0:7})"
        TRADER_RESTART=0
    elif ! TRADER_CHANGED="$(git diff --no-renames --name-only "${TRADER_BASE}" "${POST_SYNC_HEAD}" 2>/dev/null)" \
            || [ -z "${TRADER_CHANGED}" ]; then
        TRADER_GATE_NOTE="restart (trader diff ${TRADER_BASE:0:7}..${POST_SYNC_HEAD:0:7} unreadable or empty)"
    else
        TRADER_DECISION="$(printf '%s\n' "${TRADER_CHANGED}" \
            | /usr/bin/python3 "${REPO_DIR}/scripts/ops/trader_import_closure.py" decide --root "${REPO_DIR}" 2>&1 || true)"
        TRADER_VERDICT="${TRADER_DECISION%%$'\n'*}"  # line 1, no pipe (pipefail-safe)
        TRADER_REASONS="$(printf '%s\n' "${TRADER_DECISION}" | sed -n '2,6p' | tr '\n' ';' | sed 's/;$//')"
        if [ "${TRADER_VERDICT}" = "SKIP" ]; then
            TRADER_RESTART=0
            TRADER_GATE_NOTE="skip (${TRADER_BASE:0:7}..${POST_SYNC_HEAD:0:7}: ${TRADER_REASONS})"
        else
            TRADER_GATE_NOTE="restart (${TRADER_BASE:0:7}..${POST_SYNC_HEAD:0:7}: ${TRADER_REASONS:-no verdict})"
        fi
    fi
fi
echo ">>> Trader restart gate: ${TRADER_GATE_NOTE}"

echo ">>> Code changed (${PRE_SYNC_HEAD:0:7} -> ${POST_SYNC_HEAD:0:7}). Installing/updating dependencies..."
/usr/bin/python3 -m pip install -r requirements.txt --quiet

# ---------------------------------------------------------------------------
# S-018 fix: auto-refresh systemd units from deploy/.
#
# Closes the gap that caused operator frustration: new .service / .timer
# files used to require manual `sudo cp ... && systemctl daemon-reload`.
# The installer is idempotent (compares each unit against /etc/systemd
# /system; only copies + reloads on diff) and never restarts anything —
# the existing flow below handles restarts for long-running units.
# ---------------------------------------------------------------------------
heal_devnull || true  # install_systemd_units.sh is where the mid-run strip first bit (2026-08-02)
echo ">>> Refreshing systemd units from deploy/..."
if bash "${REPO_DIR}/scripts/install_systemd_units.sh"; then
    echo ">>> Systemd units in sync."
else
    echo ">>> WARNING: install_systemd_units.sh exited nonzero — see journal."
fi

# VM-CHANGE-LEDGER fold-back: host config that lives in deploy/ (not a unit) converges here, so a rebuilt VM
# matches. Best-effort and idempotent (a VM that already matches is a no-op); a failure is printed, never fatal.
if [ -x "${REPO_DIR}/scripts/ops/install_syslog_cap.sh" ]; then
    REPO_DIR="${REPO_DIR}" bash "${REPO_DIR}/scripts/ops/install_syslog_cap.sh" \
        || echo ">>> WARN: install_syslog_cap.sh failed (non-fatal; the deploy continues)"
fi

heal_devnull || true  # re-heal before the unit enumeration (its 2>/dev/null degraded to the 3-unit fallback on 2026-08-02)
if "${SYSTEMCTL[@]}" list-units 'claude-vm-runner@*.service' --state=active --no-legend 2>/dev/null | grep -q .; then
    echo ">>> A claude-vm-runner unit is active — deferring service restart to the next sync tick to avoid killing an in-flight /vm invocation."
    echo "===== DEPLOY COMPLETE (restart deferred): $(date) ====="
    exit 0
fi

# ---------------------------------------------------------------------------
# S-067 follow-up #5: enumerate ict-* services from systemd rather than
# carrying a fixed list. The 2026-05-09 24+h-stale-code incident
# happened because ict-web-api.service was added to the deploy unit
# inventory after the script was last touched, and the script's
# explicit list silently missed it. Enumeration closes that class of
# bug — any new ict-*.service file dropped under /etc/systemd/system/
# is automatically restarted on the next deploy.
#
# Skip-list (DEPLOY_RESTART_SKIP, space-separated unit names) is the
# escape hatch for one-shot units (ict-smoke-once.service has a
# dedicated trigger below) and any unit the operator wants to manage
# out-of-band. The default skip-list covers the units that should not
# be restarted on every deploy.
#
# ict-smoke-once.service is a oneshot — restarting it would re-run the
# smoke test on every deploy; gated below by the run_smoke_once.flag
# instead.
# ict-env-check.service is a oneshot run on bootup; re-running on
# every deploy is wasteful and may produce confusing duplicate alerts.
# ict-hourly-snapshot.service is gated by its timer.
# ict-heartbeat.service is gated by its timer.
# ict-git-sync.service is the sync timer's payload — restarting it
# from inside its own run causes systemd to refuse the request.
# ict-mes-ibkr-pull.service is a oneshot owned by ict-mes-ibkr-pull.timer
# (daily) — restarting it on every deploy would fire an unscheduled ~20-30 min
# IBKR gateway pull each time (flock/heartbeat-guarded, but wasteful). Let the
# timer own it (BL-20260626-MES-BASE-STALE).
# ict-exchange-fills-pull.service is a oneshot owned by
# ict-exchange-fills-pull.timer (daily) — restarting it on every deploy would
# fire an unscheduled Bybit fills pull each time (cheap + idempotent, but
# needless). Let the timer own it (BL-20260713-EXCHANGE-FILLS-STORE-EMPTY).
# ict-alpaca-fills-pull.service is a oneshot owned by
# ict-alpaca-fills-pull.timer (hourly), split off ict-exchange-fills-pull on
# 2026-09-27 (FIX-CA-OPS2) — same reasoning as its Bybit sibling: let the
# timer own it rather than firing an unscheduled Alpaca pull on every deploy.
# ict-prop-feed.service is a oneshot owned by ict-prop-feed.timer (5 min,
# W6-PROP-FEED). Each fire LOGS IN to a live prop account, so a deploy restart
# would be an unscheduled extra login outside the lock/backoff cadence. Let
# the timer own it.
# ict-prop-executor.service (PROP-EXEC 2026-09-28) is a oneshot owned by its
# OPT-IN timer. A cycle can PLACE ORDERS on a live prop account when
# PROP_EXECUTOR_MODE=live, so a deploy must never fire one: only its timer or
# an explicit system-action runs it.
# ict-phone-capture-purge.service (PHONE-EXEC-OBSERVABLE-1018) is a daily
# oneshot owned by its timer; a deploy never fires an unscheduled purge.
# ict-ib-executions-pull.service is a oneshot owned by
# ict-ib-executions-pull.timer (hourly) — restarting it on every deploy would
# open an unscheduled IB GATEWAY connection each time. That is the costliest
# of these three to fire needlessly: the gateway is the component with the
# wedge history (BL-20260609 / BL-20260709), and a deploy can land inside
# IBKR's ~03:45-05:45 UTC reset window. Let the timer own it.
# ict-trainer-disk-alarm.service (FIX-SA-12) is a oneshot owned by
# ict-trainer-disk-alarm.timer (hourly). A deploy restart would only fire an
# unscheduled extra check; let the timer own it.
# ict-security-watch.service (SEC-DETECTORS D1): same shape, 5-min timer.
# ict-ops-runner.service (MANAGER-VM-DIRECT-OPS) is a oneshot owned by
# ict-ops-runner.path. It MUST be skipped: a `sync-now` ops job runs THIS script
# from inside that unit, and restarting it here would kill the job mid-deploy.
# ict-work-digest.service (MI-83, 5-min timer) and ict-work-report.service
# (WORK-SYSTEM, daily 05:30Z timer) are timer-owned oneshots. `systemctl
# restart` on a oneshot runs it to completion INSIDE this loop: MEASURED
# 2026-11-12 in the ict-git-sync journal, work-digest held the loop 6m38s and
# 6m23s and work-report 7m32s and 7m36s (17:05-17:19Z and 18:05-18:19Z), so
# every deploy that restarts units took ~18 min and a 900 s `sync-now` ops job
# timed out holding the single runner (GITSYNC-SLOW-ONESHOTS). Their timers
# run them on the new code at the next tick; let the timers own them.
# ict-trainer-git-sync.service (15-min timer) runs `git fetch` + `git checkout --force -B main origin/main` in THIS
# repo (scripts/ops/trainer_git_sync.sh, lock-free). Since #26569 made oneshot restarts --no-block, restarting it here
# overlapped the NEXT ict-git-sync run and the two git writers collided on .git/index.lock (MEASURED 2026-11-16 21:53:11Z:
# 'Unable to create .git/index.lock', exit 128, OnFailure fired, HEAD moved by the other writer). Its timer owns it.
# ict-web-api-watchdog.service (2-min timer): a --no-block restart ran it DURING the web-api restart (MEASURED
# 2026-11-16 21:52:29Z: probe 'Connection refused', false 'wedge detected' alert, exit 2, OnFailure). Its timer owns it.
# ict-notify-failure@<unit>.service instances (FIX-SA-08) are NOT listed here
# because instance names vary: the restart loop below skips every `@` unit
# outright, since restarting one would send a bogus "unit FAILED" ping.
# ---------------------------------------------------------------------------
DEFAULT_SKIP="ict-smoke-once.service ict-env-check.service ict-hourly-snapshot.service ict-heartbeat.service ict-git-sync.service ict-mes-ibkr-pull.service ict-exchange-fills-pull.service ict-alpaca-fills-pull.service ict-ib-executions-pull.service ict-prop-feed.service ict-prop-executor.service ict-trainer-disk-alarm.service ict-security-watch.service ict-phone-capture-purge.service ict-ml-decision-shadow.service ict-ops-runner.service ict-work-digest.service ict-work-report.service ict-trainer-git-sync.service ict-web-api-watchdog.service"
SKIP_LIST="${DEPLOY_RESTART_SKIP:-${DEFAULT_SKIP}}"

# list-units --all surfaces inactive units too; --type=service excludes
# .timer/.socket/etc. so we don't try to "restart" a timer (systemctl
# refuses). Some platforms emit padding spaces — awk handles both. Anchor
# the awk output to real ict-*.service names so a stray header/blank line
# can't sneak in.
mapfile -t ICT_UNITS < <(
    "${SYSTEMCTL[@]}" list-units --all --type=service --plain --no-legend 'ict-*.service' \
        2>/dev/null | awk '{print $1}' | grep -E '^ict-.*\.service$' | sort -u
)

# BL-20260615-DEPLOY-NOOP: on the Ampere live VM, `list-units 'ict-*.service'`
# was observed returning ZERO matches even though the units are active — so
# every code deploy printed "enumeration: 0 ict-* unit(s)" and restarted
# NOTHING, silently pinning the live trader to stale code (and forcing manual
# restart-bot-service / pull-and-deploy actions all day, which looked like a
# restart loop). A deploy must NEVER silently restart nothing. Fall back to
# the unit-FILE view (independent of runtime load state), then to an explicit
# canonical long-running-unit list as a last resort.
if [ "${#ICT_UNITS[@]}" -eq 0 ]; then
    echo ">>> list-units matched no ict-*.service; falling back to list-unit-files."
    mapfile -t ICT_UNITS < <(
        "${SYSTEMCTL[@]}" list-unit-files --type=service --plain --no-legend 'ict-*.service' \
            2>/dev/null | awk '{print $1}' | grep -E '^ict-.*\.service$' | sort -u
    )
fi
if [ "${#ICT_UNITS[@]}" -eq 0 ]; then
    echo ">>> WARNING: neither list-units nor list-unit-files matched ict-*.service."
    echo ">>>   Using the explicit canonical long-running-unit list so the deploy"
    echo ">>>   never silently restarts nothing (BL-20260615-DEPLOY-NOOP)."
    ICT_UNITS=(ict-trader-live.service ict-web-api.service ict-telegram-bot.service)
fi

# ---------------------------------------------------------------------------
# PI-20260927-YDVVYLKH-0002: `systemctl restart` STARTS an inactive unit, so this
# loop used to revive a trader the operator had stopped on purpose. MEASURED
# 2026-09-27: stop-bot-service stopped ict-trader-live at 14:15:23Z; this script
# restarted it at 14:16:59Z and 14:22:27Z, and the forced IB cancels the stop
# was taken for hit Error 326 (clientId 497 held by the revived trader).
#
# Two holds, neither of which gives up the stale-code redeploy of a RUNNING
# trader (BL-20260714-DEPLOY-STALE-ON-OOB-SYNC):
#
#   1. ict-trader-live: stop_bot.sh writes TRADER_STOP_MARKER; start/restart-
#      bot-service and pull-and-deploy clear it. While it exists AND the trader
#      is not active, skip it -- never start it from here. A marker with an
#      ACTIVE trader is either a stop in progress (marker younger than
#      TRADER_STOP_MARKER_GRACE_S, default 300 s: skip, do not restart) or stale
#      (older: someone started the trader by another path -- remove it and
#      restart as before). Without a marker the behaviour is unchanged,
#      including reviving a crashed/failed trader. A held trader still gets the
#      deploy marker written below: nothing restarts it here, and whatever
#      starts it next (start/restart-bot-service, pull-and-deploy) loads the
#      synced tree, so it is not left on stale code.
#      Path must match scripts/ops/_lib.sh::TRADER_STOP_MARKER (this script
#      cannot source _lib.sh; a test pins the two).
#   2. ict-liveness-watchdog.service is the timer's ONESHOT payload
#      (check_heartbeat.py, which can itself `systemctl restart` the trader).
#      Restarting it runs one watchdog check, so doing that while
#      pause-autoheal has stopped its timer re-arms the dead-man switch the
#      operator paused. Skip it whenever the timer is not active; when the
#      timer is active it fires within 60 s anyway.
# ---------------------------------------------------------------------------
TRADER_UNIT="ict-trader-live.service"
TRADER_STOP_MARKER="${REPO_DIR}/runtime_logs/trader_operator_stop.json"
TRADER_STOP_MARKER_GRACE_S="${TRADER_STOP_MARKER_GRACE_S:-300}"
WATCHDOG_ONESHOT="ict-liveness-watchdog.service"
WATCHDOG_TIMER="ict-liveness-watchdog.timer"

# ---------------------------------------------------------------------------
# GITSYNC-REVIVE (PI-20260927-YDVVYLKH-0002, second half): a first version held
# EVERY long-running unit that read inactive/deactivating after running since
# boot. Review (2026-09-30) found that systemd cannot tell a human's raw
# `systemctl stop` from its OWN stops, and that holding on state alone
# regressed the Prime Directive in two measured paths:
#   - a RequiresMountsFor=/data/bot-data drop stops the trader cleanly
#     (inactive, Result=success -- identical to a manual stop);
#   - a `systemctl reset-failed` turns a start-limit-`failed` trader into
#     `inactive` with a non-zero ActiveEnterTimestamp.
# Both used to be revived here and must still be. Result= does not separate
# them (a manual stop is Result=success too), and a paused autoheal is not a
# stop signal (pause_autoheal.sh is for a trader that keeps RUNNING).
# So the ONLY hold is an explicit operator signal: TRADER_STOP_MARKER above,
# written by stop-bot-service (which also pauses the liveness watchdog -- that
# watchdog restarts a raw-stopped trader within minutes on its own, so a raw
# stop never stayed stopped regardless of this script).
# What this adds for every other case is the logged CAUSE: a stopped
# long-running unit that this deploy is about to START is named, with its
# state, so a revive is visible in the ict-git-sync journal instead of
# reading as an ordinary restart.
# Read-only; any unreadable field just means no note. Adds no stop.
# ---------------------------------------------------------------------------
stopped_unit_note() {
    local unit="$1" state utype entered
    state="$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)"
    case "${state}" in
        inactive|deactivating) ;;
        *) return 1;;
    esac
    utype="$("${SYSTEMCTL[@]}" show -p Type "${unit}" 2>/dev/null | cut -d= -f2- || true)"
    if [ -z "${utype}" ] || [ "${utype}" = "oneshot" ]; then
        return 1
    fi
    entered="$("${SYSTEMCTL[@]}" show -p ActiveEnterTimestampMonotonic "${unit}" 2>/dev/null | cut -d= -f2- || true)"
    case "${entered}" in
        ''|0|*[!0-9]*) return 1;;
    esac
    printf "unit is '%s' after running since boot (Type=%s) and carries no operator-stop signal; a raw stop, a mount drop and a reset-failed crash look identical, so it is STARTED as before" "${state}" "${utype}"
}

# ---------------------------------------------------------------------------
# JC-CA-05 (docs/audits/code-audit-2026-09-27.md §6, `CA-A10-300`, operator
# decision 2026-09-28: "Loud alert, manual" — option B only).
#
# CA-A10-300: this script has no rollback-on-failure. If a deploy leaves a
# money-path unit crash-looping on the new code, nothing here reverts the
# working tree — the restart loop below only WARNS and continues, and the
# version assertion further down only `exit 4`s, by which point `git reset
# --hard`, `pip install`, and every unit restart have already run against the
# new, broken code. Recovery was entirely silent and out-of-band.
#
# Option A (auto-revert: `git reset --hard <DEPLOYED_SHA_FILE>` + re-restart)
# was REJECTED — it risks compounding one bad deploy with a second risky
# git/restart cycle while the trader may be mid-restart or holding open
# positions. Option B (this): no auto-revert, keep every existing exit code
# and continue-on-warning behaviour byte-for-byte, but the INSTANT a
# money-path unit's restart fails or the version assertion mismatches, send a
# ping distinct from a clean deploy's Telegram pings (S-020 above, and the
# per-unit summary at "Service status") naming the failing unit, the new SHA,
# the last KNOWN-GOOD sha (DEPLOYED_SHA_FILE's content before this run,
# captured in ${LAST_DEPLOYED_SHA} above — untouched at either failure point,
# since the marker is only overwritten on full success far below), and how a
# human rolls back.
#
# ⚠️ WHY THE ROLLBACK INSTRUCTION NAMES `pull-and-deploy`, NOT A RAW VM-LOCAL
# RESET: this VM is a read-only mirror of `origin/main` (see the file header)
# and `ict-git-sync.timer` re-runs this exact script every ~5 min. A bare
# `git reset --hard <good-sha>` run BY HAND on the VM would be silently undone
# by the next tick, which would re-deploy the same broken commit and
# re-produce this exact alert — so the only durable rollback is to revert the
# bad commit(s) on `main` (the source of truth) and then dispatch the
# existing `pull-and-deploy` system-action (docs/claude/system-actions.md),
# which is the wrapper around this very script.
#
# Money-path = the two units CA-A10-300's `fix` field names explicitly:
# ict-trader-live (the order-package/execution pipeline) and ict-web-api (the
# surface /api/bot/* and /api/diag/* read from — a stale/crash-looping
# web-api blinds the operator's own read path onto the failure).
MONEY_PATH_UNITS="ict-trader-live.service ict-web-api.service"

# Best-effort: a broken ping channel must never mask (or worse, ABORT via
# `set -e`) the deploy-failure condition it exists to report, so every
# internal step is `|| true`'d and the function itself is always called
# `|| true` at each call site.
send_deploy_failure_ping() {
    local what="$1"
    local rollback_sha="${LAST_DEPLOYED_SHA:-unknown}"
    local msg="DEPLOY FAILURE (JC-CA-05): ${what}. unit-of-concern SHA new=${POST_SYNC_HEAD:0:7} last-known-good=${rollback_sha:0:7}. Roll back: revert main to ${rollback_sha} and dispatch the pull-and-deploy system-action (a VM-local git reset alone would be undone by the next ict-git-sync tick)."
    echo ">>> ALERT: ${msg}"
    heal_devnull || true
    if /usr/bin/python3 "${REPO_DIR}/scripts/send_ping.py" --priority urgent --target trader "${msg}" >/dev/null 2>&1; then
        echo ">>> Deploy-failure ping sent."
    else
        echo ">>> WARNING: could not send deploy-failure ping (send_ping.py failed) -- see the ALERT line above, which is why it is printed regardless."
    fi
}

echo ">>> [timing] trader restart gate done"
echo ">>> Restarting services (enumeration: ${#ICT_UNITS[@]} ict-* unit(s))..."
RESTARTED_UNITS=()
for unit in "${ICT_UNITS[@]}"; do
    # FIX-SA-08: a template INSTANCE (ict-notify-failure@<failed-unit>.service,
    # loaded after any OnFailure= fire) is fired only by systemd. Restarting it
    # runs the notifier for a unit that did not fail. Unlike DEFAULT_SKIP this
    # cannot be overridden away by DEPLOY_RESTART_SKIP.
    case "${unit}" in
        *@*) echo ">>>   skip ${unit} (template instance; fired only by OnFailure=)"; continue;;
    esac
    skip=0
    for skip_unit in ${SKIP_LIST}; do
        if [ "${unit}" = "${skip_unit}" ]; then
            skip=1
            break
        fi
    done
    if [ "${skip}" -eq 1 ]; then
        echo ">>>   skip ${unit} (in DEPLOY_RESTART_SKIP)"
        continue
    fi
    if [ "${unit}" = "${TRADER_UNIT}" ] && [ "${TRADER_RESTART}" -eq 0 ]; then
        # TRADER-RESTART-GATE: only a RUNNING trader is left alone; a stopped or
        # crashed one falls through to the rules below exactly as before.
        trader_state="$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)"
        if [ "${trader_state}" = "active" ]; then
            echo ">>>   skip ${unit} (trader restart gate: ${TRADER_GATE_NOTE}; trader stays on ${TRADER_BASE:0:7})"
            continue
        fi
        echo ">>>   trader restart gate said skip, but ${unit} is '${trader_state:-unknown}' — not skipping it."
    fi
    if [ "${unit}" = "${TRADER_UNIT}" ] && [ -f "${TRADER_STOP_MARKER}" ]; then
        trader_state="$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)"
        if [ "${trader_state}" != "active" ]; then
            echo ">>>   hold ${unit} (operator stop marker present, unit '${trader_state:-unknown}') — NOT starting it; start-bot-service releases the hold."
            # Whatever starts it next loads the synced tree (see the hold note above).
            printf '%s\n' "${POST_SYNC_HEAD}" > "${TRADER_DEPLOYED_SHA_FILE}" 2>&- || true
            continue
        fi
        # Active + marker. stop_bot.sh writes the marker a few seconds BEFORE its
        # `systemctl stop`, so a FRESH marker on an active trader is a stop in
        # progress, not a stale one: deleting it and restarting here is exactly
        # the race that would revive the stop. Only a marker older than the grace
        # window is stale (the trader was started by some other path).
        marker_mtime="$(stat -c %Y "${TRADER_STOP_MARKER}" 2>/dev/null || echo 0)"
        marker_age=$(( $(date +%s) - marker_mtime ))
        if [ "${marker_age}" -lt "${TRADER_STOP_MARKER_GRACE_S}" ]; then
            echo ">>>   skip ${unit} (operator stop marker is ${marker_age}s old — a stop is in progress; not restarting it)"
            printf '%s\n' "${POST_SYNC_HEAD}" > "${TRADER_DEPLOYED_SHA_FILE}" 2>&- || true
            continue
        fi
        echo ">>>   ${unit} is active with a ${marker_age}s-old operator stop marker — marker is stale; removing it and restarting as normal."
        rm -f "${TRADER_STOP_MARKER}" 2>/dev/null || true
    fi
    if [ "${unit}" = "${WATCHDOG_ONESHOT}" ]; then
        wd_timer_state="$("${SYSTEMCTL[@]}" is-active "${WATCHDOG_TIMER}" 2>/dev/null || true)"
        if [ "${wd_timer_state}" != "active" ]; then
            echo ">>>   skip ${unit} (${WATCHDOG_TIMER} is '${wd_timer_state:-unknown}' — autoheal paused; not re-running the watchdog)"
            continue
        fi
    fi
    if stop_note="$(stopped_unit_note "${unit}")"; then
        echo ">>>   starting stopped ${unit} (${stop_note}). To keep the trader stopped use stop-bot-service."
    fi
    # TRADER-DEPLOY-RESTART-BOUNDARY-AWARE (2026-12-03): a deploy restart leaves the trader blind ~75 s (MEASURED: 36 restarts in
    # 18.5 h, docs/reviews/2026-11-12-trader-restart-accounting.md). Do not start one inside [close-30 s, close+90 s] of a rostered bar
    # grid (live legs, >= 15m): skip THIS tick without recording the trader's deployed sha, so the next git-sync tick (~5 min) re-diffs
    # from the trader's own base and restarts ONCE for every deploy batch that arrived meanwhile. Bounded (2 consecutive deferrals / 15 min,
    # then it goes), never for a stopped unit, a manual DEPLOY_FORCE_RESTART=1, or when the helper fails (prints go). No gate, no halting.
    if [ "${unit}" = "${TRADER_UNIT}" ] && [ "${DEPLOY_FORCE_RESTART:-0}" != "1" ] \
            && [ -f "${REPO_DIR:-${PWD}}/scripts/ops/restart_boundary.py" ] \
            && [ "$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)" = "active" ]; then
        _rb="$(cd "${REPO_DIR:-${PWD}}" && /usr/bin/python3 scripts/ops/restart_boundary.py --check \
            --state "runtime_logs/trader_restart_deferred.json" 2>/dev/null || true)"
        case "${_rb}" in
            *'"action": "defer"'*)
                echo ">>>   defer ${unit} (boundary-aware restart: ${_rb}); the next git-sync tick restarts it once for every deploy batch since"
                continue ;;
            *) if [ -n "${_rb}" ]; then echo ">>>   restart boundary: ${_rb}"; fi ;;
        esac
    fi
    TRADER_LOCK_FD=""
    if [ "${unit}" = "${TRADER_UNIT}" ] && command -v flock >/dev/null 2>&1 \
            && ( : >> "${REPO_DIR}/runtime_logs/trader_restart.lock" ) 2>&-; then
        # TRADER-DEPLOY-DOUBLE-RESTART: ict-git-sync and the pull-and-deploy system
        # action both run THIS script, and the trader marker is only written AFTER
        # the restart, so two overlapping runs both read a stale marker and both
        # bounced the trader for one deploy batch. Dedupe on the deployed sha, no
        # delay or wait: a non-blocking lock held across restart+marker. A run that
        # finds it held skips (the holder is restarting the trader right now, onto
        # this or a newer sha; a missed newer sha is re-diffed from the marker on
        # the next tick). A run that gets it re-reads the marker first: if the sha
        # is already running, skip. The lock dies with its holder, so it can never
        # strand a restart. No flock / unwritable lock file => restart as before.
        exec {TRADER_LOCK_FD}>>"${REPO_DIR}/runtime_logs/trader_restart.lock"
        if ! flock -n "${TRADER_LOCK_FD}"; then
            echo ">>>   skip ${unit} (another deploy run is restarting the trader right now; not restarting it twice)"
            exec {TRADER_LOCK_FD}>&-
            continue
        fi
        if [ "${DEPLOY_FORCE_RESTART:-0}" != "1" ] \
                && [ "$(tr -d '[:space:]' < "${TRADER_DEPLOYED_SHA_FILE}" 2>/dev/null || true)" = "${POST_SYNC_HEAD}" ] \
                && [ "$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)" = "active" ]; then
            echo ">>>   skip ${unit} (already restarted onto ${POST_SYNC_HEAD:0:7} by a concurrent deploy run)"
            exec {TRADER_LOCK_FD}>&-
            continue
        fi
    fi
    if [ "${unit}" = "${TRADER_UNIT}" ]; then
        # TELEGRAM-RESTART-MSG: tell the trader's boot ping WHY it is starting
        # (src/runtime/restart_cause.py reads + consumes this). Best-effort.
        # "from" is the TRADER's own deployed sha (TRADER-RESTART-GATE), so the
        # cause line counts the commits the trader actually moves across.
        printf '{"cause": "deploy", "sha": "%s", "from": "%s", "unit": "%s", "at": %s}\n' \
            "${POST_SYNC_HEAD}" "${TRADER_BASE}" "${TRADER_UNIT}" "$(date +%s)" \
            > "${REPO_DIR}/runtime_logs/trader_restart_intent.json" 2>&- || true
    fi
    # GIT-SYNC-PRUNE-STUCK (manager order 2026-11-16 21:58Z): `systemctl restart` on a Type=oneshot runs the job to
    # completion INSIDE this loop (MEASURED 2026-11-16: ict-trainer-git-sync held it 4 min 22 s) and, with --no-block,
    # overlaps the NEXT sync (ict-trainer-git-sync: index.lock clash 21:53:11Z; ict-web-api-watchdog: false wedge alert
    # 21:52:29Z). A oneshot is skipped here: its timer/path runs it on the new code at its next fire. Every other unit
    # type keeps the blocking restart and the health check after it. A type that cannot be read keeps the restart.
    RESTART_FLAGS=()
    RESTART_MODE=""
    unit_type="$("${SYSTEMCTL[@]}" show -p Type --value "${unit}" 2>/dev/null | tr -d '[:space:]' || true)"
    if [ "${unit_type}" = "oneshot" ]; then
        echo ">>>   skip ${unit} (Type=oneshot: its own timer runs it on the new code; not restarted inside the deploy loop)"
        continue
    fi
    if "${SYSTEMCTL[@]}" restart ${RESTART_FLAGS[@]+"${RESTART_FLAGS[@]}"} "${unit}"; then
        echo ">>>   restarted ${unit}${RESTART_MODE}"
        RESTARTED_UNITS+=("${unit}")
        if [ "${unit}" = "${TRADER_UNIT}" ]; then
            # Per-unit marker, written the moment the trader is on POST: a later
            # failure (version assertion exit 4) must not make it lie older.
            if printf '%s\n' "${POST_SYNC_HEAD}" > "${TRADER_DEPLOYED_SHA_FILE}" 2>&-; then
                echo ">>>   recorded trader deploy marker: ${POST_SYNC_HEAD:0:7}"
            else
                echo ">>>   WARNING: could not write trader deploy marker ${TRADER_DEPLOYED_SHA_FILE} (next deploy restarts the trader)"
            fi
        fi
    else
        echo ">>>   WARNING: restart ${unit} failed (continuing)"
        for money_unit in ${MONEY_PATH_UNITS}; do
            if [ "${unit}" = "${money_unit}" ]; then
                send_deploy_failure_ping "restart of money-path unit ${unit} failed" || true
                break
            fi
        done
    fi
    if [ -n "${TRADER_LOCK_FD}" ]; then exec {TRADER_LOCK_FD}>&-; fi
done

# ---------------------------------------------------------------------------
# S-017 T7: one-shot smoke trigger. If a sandbox/operator session committed
# `runtime_flags/run_smoke_once.flag`, fire the smoke now via the
# ict-smoke-once.service oneshot unit. The unit's wrapper deletes the
# flag after running so a no-op re-pull does not refire.
#
# Per CLAUDE.md "Autonomous live-trading rule": this fires without
# per-trade operator confirmation. Safety is enforced by the hard qty
# cap in scripts/smoke_test_trade.py (MAX_SAFE_QTY=0.001 BTC) and the
# per-account mode in config/accounts.yaml (operator directive 2026-05-03;
# ALLOW_LIVE_TRADING env var removed per BUG-055).
# ---------------------------------------------------------------------------
if [ -f "${REPO_DIR}/runtime_flags/run_smoke_once.flag" ]; then
    if [ -f /etc/systemd/system/ict-smoke-once.service ]; then
        echo ">>> Smoke trigger flag detected — starting ict-smoke-once.service"
        "${SYSTEMCTL[@]}" start ict-smoke-once.service || true
    else
        echo ">>> Smoke trigger flag detected but ict-smoke-once.service is not installed."
        echo ">>> Operator: copy deploy/ict-smoke-once.service to /etc/systemd/system/ and 'systemctl daemon-reload'."
    fi
fi

# Compact one-line-per-unit summary (is-active only). The previous
# `systemctl status <unit> --no-pager` for every restarted unit read the
# journal per unit and emitted ~10 lines each; on a CPU-constrained VM the
# 14-unit dump ran long enough to push the whole pull-and-deploy past the
# 15-min Actions job timeout → the job was cancelled and reported a
# false-failure even though the deploy + restarts had succeeded. is-active
# is instant and bounded. (oneshot/timer units legitimately read "inactive"
# after a clean run — that's not a failure.)
heal_devnull || true  # re-heal before the is-active status dump (2>/dev/null)
echo ">>> Service status (is-active; oneshot/timer units show inactive after a clean run):"
for unit in "${RESTARTED_UNITS[@]}"; do
    printf '>>>   %-48s %s\n' "${unit}" "$("${SYSTEMCTL[@]}" is-active "${unit}" 2>/dev/null || true)"
done

# ---------------------------------------------------------------------------
# S-067 follow-up #5: post-deploy version round-trip assertion.
#
# Hits /api/diag/version on the local web-api and checks that its
# reported git_sha matches POST_SYNC_HEAD's short SHA. Catches the
# 2026-05-09 incident class — web-api advertised "running" via systemd
# but its in-process git SHA was 24+h stale because nothing in the
# deploy chain restarted it.
#
# ⚠️ THIS ASSERTION WAS VACUOUS UNTIL 2026-08-23 and could not catch that
# class — BL-20260823-DIAG-VERSION-REPORTS-DISK-SHA-NOT-RUNNING-CODE.
# /api/diag/version resolved git_sha by shelling `git rev-parse --short HEAD`
# at REQUEST time, against the same working tree EXPECTED_SHA is read from
# three lines below. So both sides of the comparison were the same `git
# rev-parse` over the same tree — X == X, a check that passes whether or not
# the service restarted, including during the very incident it cites.
# The endpoint now reports the sha captured at process IMPORT, so this
# compares DISK (post-pull) against RUNNING and differs exactly when the
# restart did not happen. The comparison below is unchanged; what changed is
# that it now means something.
#
# Soft failure: if web-api isn't installed, DIAG_READ_TOKEN isn't
# set, or curl is missing, we log and move on. Hard failure: the
# endpoint is reachable AND advertises a different SHA than HEAD.
# ---------------------------------------------------------------------------
WEB_API_HOST="${WEB_API_HOST:-127.0.0.1}"
WEB_API_PORT="${WEB_API_PORT:-8001}"
DIAG_TOKEN_FILE="${DIAG_TOKEN_FILE:-/etc/ict-trading-bot/diag_token}"
DIAG_TOKEN="${DIAG_READ_TOKEN:-}"
if [ -z "${DIAG_TOKEN}" ] && [ -r "${DIAG_TOKEN_FILE}" ]; then
    DIAG_TOKEN="$(cat "${DIAG_TOKEN_FILE}")"
fi
# Overridable (same pattern as DIAG_TOKEN_FILE above), added alongside JC-CA-05
# so this gate -- and the failure ping behind it -- can be black-box tested
# without writing into the real /etc/systemd/system.
WEB_API_UNIT_FILE="${WEB_API_UNIT_FILE:-/etc/systemd/system/ict-web-api.service}"

# Two abbreviated SHAs name the same commit when one is a prefix of the other
# (both hex, both >= 7 chars). `git rev-parse --short` auto-sizes the
# abbreviation per process, so the deploy shell and ict-web-api can print the
# same commit at different lengths: 2026-11-08 20:10Z the deploy expected
# 9ab32c9f3 while web-api reported 9ab32c9f34 (both 9ab32c9f3421...), and the
# exact-string compare raised a false URGENT DEPLOY FAILURE that recommended a
# rollback of a healthy deploy. JC-CA-05 still fails on a genuinely different
# or unreachable SHA.
sha_same_commit() {
    local a="$1" b="$2"
    [ -n "$a" ] && [ "$a" = "$b" ] && return 0
    case "$a" in (*[!0-9a-f]*|'') return 1 ;; esac
    case "$b" in (*[!0-9a-f]*|'') return 1 ;; esac
    [ "${#a}" -ge 7 ] && [ "${#b}" -ge 7 ] || return 1
    case "$a" in ("$b"*) return 0 ;; esac
    case "$b" in ("$a"*) return 0 ;; esac
    return 1
}

if ! command -v curl >/dev/null 2>&1; then
    echo ">>> Skipping post-deploy version assertion (curl not installed)."
elif [ ! -f "${WEB_API_UNIT_FILE}" ]; then
    echo ">>> Skipping post-deploy version assertion (ict-web-api.service not installed)."
elif [ -z "${DIAG_TOKEN}" ]; then
    echo ">>> Skipping post-deploy version assertion (DIAG_READ_TOKEN unset and ${DIAG_TOKEN_FILE} not readable)."
else
    echo ">>> Asserting web-api git_sha matches HEAD..."
    EXPECTED_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    # GIT-SYNC-PRUNE-STUCK (manager order 2026-11-16 23:03Z): wait up to ~3 min (backoff) for the freshly-restarted web-api. MEASURED
    # 2026-11-16 22:01-22:02Z on this saturated VM: systemd "Started" 22:01:24, uvicorn "Started server process" 22:02:34 (70 s of Python
    # start before the app even binds), first served request 22:02:56. The old 6 x 5 s window ended 22:02:08, 26 s BEFORE the port was
    # bound, and paged a false "DEPLOY FAILURE" (exit 4). The schedule is a count (not a wall-clock deadline) so the sleep stub in the
    # tests stays instant; override with ASSERT_SLEEPS="5 5 ..." (seconds before each attempt). A real mismatch still pages and exits 4.
    ASSERT_SLEEPS="${ASSERT_SLEEPS:-5 5 10 10 15 15 20 20 20 20 20 20}"
    ASSERT_OK=0
    attempt=0
    for ASSERT_SLEEP_S in ${ASSERT_SLEEPS}; do
        attempt=$((attempt + 1))
        sleep "${ASSERT_SLEEP_S}"
        # A mid-loop /dev/null strip would EACCES the curl/python 2>/dev/null
        # below → all 6 attempts "fail" → a false `exit 4`. Re-heal each pass.
        heal_devnull || true
        VERSION_JSON="$(curl -fsS --max-time 5 \
            -H "Authorization: Bearer ${DIAG_TOKEN}" \
            "http://${WEB_API_HOST}:${WEB_API_PORT}/api/diag/version" 2>/dev/null || true)"
        if [ -z "${VERSION_JSON}" ]; then
            echo ">>>   attempt ${attempt}: /api/diag/version not yet reachable"
            continue
        fi
        REPORTED_SHA="$(printf '%s' "${VERSION_JSON}" \
            | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("git_sha","unknown"))' 2>/dev/null || echo parse_error)"
        if sha_same_commit "${REPORTED_SHA}" "${EXPECTED_SHA}"; then
            echo ">>>   web-api git_sha=${REPORTED_SHA} matches HEAD — OK"
            ASSERT_OK=1
            break
        fi
        echo ">>>   attempt ${attempt}: web-api reports git_sha=${REPORTED_SHA}, expected ${EXPECTED_SHA}"
    done
    if [ "${ASSERT_OK}" -ne 1 ]; then
        echo ">>> ERROR: post-deploy version round-trip failed."
        echo ">>>   expected SHA: ${EXPECTED_SHA}"
        echo ">>>   This usually means ict-web-api.service didn't actually restart."
        send_deploy_failure_ping "post-deploy version assertion failed (web-api expected git_sha=${EXPECTED_SHA}, last reported ${REPORTED_SHA:-unreachable})" || true
        exit 4
    fi
fi

# Record the SHA the services were just (re)started onto, so the NEXT run can
# tell whether the running code is current even if HEAD later advances out of
# band (BL-20260714-DEPLOY-STALE-ON-OOB-SYNC — see the restart-decision gate
# above). Written only after a successful restart (and version assertion when
# it ran) — a hard assertion failure exit 4's above and leaves the marker stale
# so the next tick retries the restart.
heal_devnull || true  # the marker write's own 2>/dev/null EACCESed on 2026-08-02 → "could not write deploy marker" → redeploy drift (BL-20260714)
if printf '%s\n' "${POST_SYNC_HEAD}" > "${DEPLOYED_SHA_FILE}" 2>/dev/null; then
    echo ">>> Recorded deploy marker: ${POST_SYNC_HEAD:0:7}"
else
    echo ">>> WARNING: could not write deploy marker ${DEPLOYED_SHA_FILE}"
fi

# STATUS-MOVE-AUTO-PAPER-CLOSE (2026-11-14): a sync that changed config/accounts.yaml may have PROMOTED a leg. Close
# the general-paper copy of any trade also open on real money / the mirror (OPERATING-PLAN 2 "Open positions on a
# book move"), per row, through the existing directed-action -> live_review_apply path. Paper books only (the script
# refuses a real-money or mirror target). Bounded, and it never fails the deploy: a close that does not run is
# logged and re-tried on the next roster sync; the daily status-move read still lists it.
if printf '%s\n' "${CHANGED_FILES:-}" | grep -qx 'config/accounts.yaml'; then
    echo ">>> config/accounts.yaml changed: running the status-move paper close (scripts/ops/status_move_apply.py --apply)"
    timeout 300 /usr/bin/python3 "${REPO_DIR}/scripts/ops/status_move_apply.py" --apply 2>&1 | sed 's/^/>>>   /' \
        || echo ">>>   status-move paper close did not complete (deploy unaffected)"
fi

echo "===== DEPLOY COMPLETE: $(date) ====="
