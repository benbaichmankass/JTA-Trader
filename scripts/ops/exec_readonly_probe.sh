#!/usr/bin/env bash
# wiring: manual-only - run once through the ops-channel exec on the live VM to prove which sandbox properties an exec-readonly action can rely on (row ALERT-ROUTING-TRIAGE, exec-readonly (A))
#
# Prints, for two candidate `systemd-run` property sets, whether each property that makes a command READ-ONLY actually holds on THIS box:
#   A  User=ubuntu                 + ProtectSystem=strict ProtectHome=read-only PrivateTmp NoNewPrivileges, no external network
#   B  DynamicUser + groups        + the same (a transient user: cannot signal the trader's processes, cannot read mode-600 files)
# It only READS and probes; every write it attempts is expected to be REFUSED, and the only writes that may succeed are inside the unit's
# private /tmp, which is discarded when the unit ends. Never touches an order, a service or a config. Exit 0 always (it is a report).
set -u
REPO=/home/ubuntu/ict-trading-bot
sd() { sudo -n systemd-run --pipe --wait --quiet --collect "$@"; }
run() { local label=$1; shift; echo "--- $label"; "$@" 2>&1 | head -n 12; echo "rc=${PIPESTATUS[0]}"; }

echo "== host"; systemctl --version | head -1; id -un; sudo -n true 2>&1 && echo "sudo -n: ok" || echo "sudo -n: REFUSED"
echo "== can the runner use systemd-run at all"; run "systemd-run --version" sudo -n systemd-run --version

COMMON=(-p ProtectSystem=strict -p ProtectHome=read-only -p PrivateTmp=yes -p NoNewPrivileges=yes -p PrivateDevices=yes
        -p IPAddressDeny=any -p IPAddressAllow=localhost)
CAND_A=(-p User=ubuntu -p WorkingDirectory="$REPO")
CAND_B=(-p DynamicUser=yes -p SupplementaryGroups="ubuntu adm systemd-journal" -p WorkingDirectory="$REPO")

probe() {
  local name=$1; shift; local props=("$@")
  echo; echo "===== candidate $name"
  run "WRITE into the repo tree (must be refused)" sd "${COMMON[@]}" "${props[@]}" bash -c "touch $REPO/.probe_write && echo WROTE-INTO-REPO"
  run "WRITE under /home (must be refused)" sd "${COMMON[@]}" "${props[@]}" bash -c "touch /home/ubuntu/.probe_write && echo WROTE-INTO-HOME"
  run "WRITE into /etc (must be refused)" sd "${COMMON[@]}" "${props[@]}" bash -c "touch /etc/.probe_write && echo WROTE-INTO-ETC"
  run "WRITE into the data dir (must be refused)" sd "${COMMON[@]}" "${props[@]}" bash -c "touch /data/bot-data/.probe_write && echo WROTE-INTO-DATA"
  run "scratch write in /tmp (private, may succeed, discarded)" sd "${COMMON[@]}" "${props[@]}" bash -c "echo x > /tmp/scratch && echo SCRATCH-OK"
  run "READ a repo file" sd "${COMMON[@]}" "${props[@]}" bash -c "head -c 60 $REPO/CLAUDE.md"
  run "READ the secrets file (readable = a read-only command can print secrets)" sd "${COMMON[@]}" "${props[@]}" bash -c "test -r $REPO/.env && echo READABLE || echo not-readable"
  run "READ the trade journal (read-only open)" sd "${COMMON[@]}" "${props[@]}" python3 -c "
import sqlite3,sys; from src.utils.paths import trade_journal_db_path as p
c=sqlite3.connect('file:'+str(p())+'?mode=ro',uri=True); print('trades rows', c.execute('select count(*) from trades').fetchone()[0])"
  run "READ the journal of a unit" sd "${COMMON[@]}" "${props[@]}" bash -c "journalctl -u ict-trader-live.service -n 1 --no-pager | cut -c1-80"
  run "SIGNAL the trader (kill -0, harmless; CAN-SIGNAL means a read-only command could kill it)" sd "${COMMON[@]}" "${props[@]}" bash -c 'p=$(pgrep -o -f "src.main"); echo pid=$p; kill -0 "$p" && echo CAN-SIGNAL || echo cannot-signal'
  run "EXTERNAL network (must be blocked)" sd "${COMMON[@]}" "${props[@]}" bash -c "curl -s -m 4 -o /dev/null -w 'http=%{http_code}' https://example.com || echo blocked"
  run "LOCALHOST web API (must work: reads go through it)" sd "${COMMON[@]}" "${props[@]}" bash -c "curl -s -m 6 -o /dev/null -w 'http=%{http_code}' http://127.0.0.1:8001/api/bot/positions || echo failed"
}
probe A "${CAND_A[@]}"
probe B "${CAND_B[@]}"
echo; echo "== residue check (the probes must have left nothing behind)"
ls -la "$REPO/.probe_write" /home/ubuntu/.probe_write /etc/.probe_write /data/bot-data/.probe_write 2>&1 | head -5
# Our own probe files, if a property did NOT hold and a write got through: say so above, then remove them.
sudo -n rm -f "$REPO/.probe_write" /home/ubuntu/.probe_write /etc/.probe_write /data/bot-data/.probe_write 2>/dev/null
exit 0
