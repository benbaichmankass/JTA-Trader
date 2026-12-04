# NinjaTrader laptop: what must be true for an order on 1753042 to fill with nobody there

> **Doc status:** `live` · category `instruction` · last verified `2026-12-04` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

**Gates this adds or changes:** none. This is a checklist of existing settings and a set of read-only checks. It removes no
gate and adds none. Lane `BACKLOG-DRAIN-W49`, rows `NT8-UNATTENDED-EXECUTION` and `NT8-2FA-CODE-RELAY`.

**Scope and honesty.** Everything below is read from the repo (`deploy/laptop/nt8/**`, `src/units/accounts/nt8/**`,
`src/web/api/routers/nt8_bridge.py`, `config/accounts.yaml`, the checklist rows). **Nothing here says what the laptop's
current state is**: no session read the laptop for this document. Each task has a check and an expected value; the
answer to "is it true now?" comes from the desktop broker running the check. Merged is not deployed is not observed.

The goal, the operator's words (2026-12-04, via the manager): a futures decision reaches a **filled, protected, journaled**
order on NinjaTrader account `1753042` (`nt8_live`) through the VM to laptop bridge, with no human at the laptop.

## The chain, and where each link can refuse

```
VM  Coordinator -> nt8_live executor -> BridgeStore.enqueue_bracket (account "1753042")
laptop  nt8-bridge.ps1   polls GET /api/bot/nt8/requests?account=<each allowed account>   [A1 allow-list, A2 token]
        Test-RequestAllowed (nt8-accounts.ps1)  -> REFUSED line if the account is not in nt8-accounts.json   [A1]
        writes live-pending.jsonl, then queue\<id>.json
laptop  nt8-exec.ps1     re-checks the allow-list, needs ATI 127.0.0.1:36973 listening, writes an OIF file   [A3 ATI, A4 NT8 up]
NT8     OIF PLACE;1753042;... -> account must be CONNECTED (Live connection)                              [A5 live connection]
NT8     "Confirm Order" dialog unless "Disable order confirmation" is ticked                             [A6 confirm]
        -> outgoing\1753042_<orderid>.txt (state) -> nt8-exec posts SENT/STATE lines -> nt8-bridge POSTs them
VM  RiskManager sizes from the laptop equity report (refuses an account whose report is over 10 min old)  [A7 equity]
```

Where the repo says the laptop refuses `1753042`, exactly:

1. **`deploy/laptop/nt8/ninja/nt8-accounts.ps1`**, function `Test-RequestAllowed`: returns "account '1753042' is not in the
   allow-list" unless the account is a property of `accounts` in **`<Root>\ninja\nt8-accounts.json`** (the local switch). The
   package's copy of that file lists `Sim101` and `1753042`, both with `{}` (no instrument, quantity or type limit).
2. **`nt8-common.ps1`, `Get-AcctCfg`**: if `nt8-accounts.json` is missing or does not parse, it falls back to **Sim101 only**.
3. **`install.ps1` keeps an existing `ninja\nt8-accounts.json`** unless run with `-ForceConfig`. So a laptop that ever had a
   Sim101-only file keeps refusing `1753042` after a re-install. This is the most likely place for a stale refusal.
4. The pre-package scripts (checked 2026-11-30 per row `NT8-UNATTENDED-EXECUTION`: `nt8-bridge.ps1` lines 26/32/34/35,
   `nt8-exec.ps1` lines 30/31, the confirm watcher's Sim101 text match) were Sim101-only. The package replaces all three.
5. `config/accounts.yaml::nt8_live` still carries the comment "the laptop refuses it locally until told otherwise". That is
   stale relative to the package (the package allow-lists `1753042`); it is a comment, not a gate. (Not changed here:
   `config/accounts.yaml` is a Tier-3 file; fixing a comment alone is not worth a Tier-3 diff.)

There is no VM-side "refuse until told" switch for `1753042` in repo code: `client.py` has no account list, and the router
accepts any `account` for a valid bridge token. VM-side items that DO stop an `nt8_live` order are listed at the end.

## Discrete laptop tasks

Each task is self-contained: paste it to the desktop broker. Unless a task says otherwise it is **read-only**. Use a normal
(non-admin) PowerShell as the Windows user that runs NinjaTrader. `$R` = `C:\Home\Bentzi\.broker`. Never print, paste or
report any password, token, sign-in code or the digits in the NT8 user name.

### L1. Is the current package installed? (read-only)

Check: the five scripts on the laptop match the repo package at the commit the manager names.
```powershell
$R='C:\Home\Bentzi\.broker'
Get-ChildItem "$R\ninja\nt8-*.ps1" | Select Name,Length,LastWriteTime
Select-String -Path "$R\ninja\nt8-exec.ps1" -Pattern 'STOPMARKET' -Quiet     # informational only: the string is ABSENT on the live laptop (T101, 2026-12-04) and that is fine, nt8-exec passes the VM's order type through and STOPMARKET worked live 2026-12-03
Select-String -Path "$R\ninja\nt8-confirm-watch.ps1" -Pattern 'ConfirmOrderPlacementYesButton' -Quiet   # True = package watcher
Get-ChildItem "$R\backups" -Directory | Sort Name | Select -Last 3 Name
```
Expected: all five `nt8-*.ps1` plus `nt8-login.ps1`, `nt8-equity.ps1`, `nt8-accounts.ps1`, `nt8-common.ps1` present; the
`ConfirmOrderPlacementYesButton` check `True` (the `STOPMARKET` check is informational: it reads False on the live laptop, which is
fine). Report: the file list with sizes, the two booleans, and the newest backup folder name.
If the `ConfirmOrderPlacementYesButton` check is False: do L2 first, then re-run `install.ps1` from the repo package (`powershell -NoProfile -ExecutionPolicy
Bypass -File .\install.ps1 -DryRun`, read the plan, then without `-DryRun`) and report its printed summary.

### L2. The local switch: is `1753042` in the allow-list? (read-only, then one fix if needed)

Check:
```powershell
Get-Content -Raw 'C:\Home\Bentzi\.broker\ninja\nt8-accounts.json'
```
Expected: JSON whose `accounts` object has the keys `Sim101` and `1753042`, each `{}`.
Fix only if `1753042` is absent or the file does not parse: back it up, then run `install.ps1 -ForceConfig` from the repo
package (or copy `deploy/laptop/nt8/ninja/nt8-accounts.json` over it). Do not add `instruments`, `max_qty` or `types`
keys: the operator removed those limits (2026-11-30). Report: the file content after the fix (it holds no secrets) and
whether `-ForceConfig` was needed.

### L3. Does the bridge poll `1753042`, with a valid token? (read-only)

Check on the laptop:
```powershell
$R='C:\Home\Bentzi\.broker'
[bool][Environment]::GetEnvironmentVariable('JTA_NT8_BRIDGE_TOKEN','User')        # True; do NOT print the value
Get-Content "$R\nt8-bridge.log" -Tail 30
Test-Path "$R\nt8-bridge-flag.txt"                                              # False
Get-Process powershell | % { (Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)").CommandLine } | ? { $_ -match 'nt8-bridge' }
```
Expected: token `True`; log has `bridge started` and recent lines without `RED:` or repeating `error (backoff`; no flag file; one
powershell running `nt8-bridge.ps1`. The script iterates `Get-AllowedAccounts`, so it polls every account in L2's file.
**The VM-side proof is the manager's**, not the laptop's: `GET /api/bot/nt8/status` must list heartbeat rows for BOTH
`Sim101` and `1753042` with small ages (a heartbeat for `1753042` is what proves the poll list). Report: token boolean, last
10 log lines (scrub nothing needed; the log has no secrets), flag file boolean, process count.

### L4. Equity reaches the VM (read-only)

Without a fresh equity report the VM refuses to size the account (report over 10 minutes old is refused).
```powershell
$ud = (Get-ChildItem "$env:USERPROFILE\OneDrive\*\NinjaTrader 8","$env:USERPROFILE\Documents\NinjaTrader 8" -Directory -ErrorAction SilentlyContinue | Select -First 1).FullName
Get-ChildItem "$ud\jta-equity" | Select Name,LastWriteTime
Test-Path "$ud\bin\Custom\AddOns\JtaEquityWriter.cs"
```
Expected: files for `1753042` (cash, net liquidation, buying power) and `Sim101`, each `LastWriteTime` under 60 s old while NT8
is connected (the AddOn writes every 30 s; the bridge ignores files older than 3 min). If the folder is missing or empty: in
NT8 open NinjaScript Editor, press F5 (compiles the AddOn), then re-check. Report: the file names and ages (not values).

### L5. All five scheduled tasks exist, are enabled and running (read-only)

```powershell
'JTA-NT8-Ensure','JTA-NT8-Bridge','JTA-NT8-Exec','JTA-NT8-ConfirmWatch','JTA-NT8-PopupWatch' | % {
  $t = Get-ScheduledTask -TaskName $_ -ErrorAction SilentlyContinue
  [pscustomobject]@{ Task=$_; Exists=[bool]$t; State=$t.State; LastResult=(Get-ScheduledTaskInfo -TaskName $_ -ErrorAction SilentlyContinue).LastTaskResult } }
```
Expected: `Exists` True for all; `State` `Running` for Bridge, Exec, ConfirmWatch, PopupWatch (Ensure is `Ready` between its
15-minute runs). The task XMLs set start at logon, a repeating trigger, restart on failure (999 times) and no battery stop.
If one is missing or `Disabled`: re-run `install.ps1 -SkipPower` (elevated if Windows refuses). Report the table.

### L6. NT8 is up, ATI is listening, and the Live connection is up (read-only)

```powershell
$R='C:\Home\Bentzi\.broker'
Get-Process NinjaTrader -ErrorAction SilentlyContinue | Select Id,StartTime
(New-Object Net.Sockets.TcpClient).Connect('127.0.0.1',36973); 'ATI port 36973 open'
Get-Content "$R\nt8-live-state.txt"; (Get-Item "$R\nt8-live-state.txt").LastWriteTime
Get-Content "$R\nt8-ensure.log" -Tail 15
Test-Path "$R\nt8-needs-human.txt"
```
Expected: a NinjaTrader process; `ATI port 36973 open`; `nt8-live-state.txt` reads `connected` and was written within the last
15 minutes (the ensure task rewrites it every run; the bridge reports `stale` to the VM after 35 minutes); no
`nt8-needs-human.txt`. In NT8's Control Center the Accounts tab shows `1753042`; the script treats the connection as up
only when that name is visible. If the state is `not_connected`: read `nt8-ensure.log` for `clicked Connections > Live`; if
the Live menu item was not found the log says so and the state is `needs_human`. **The README marks the Live click path,
the Control Center detection and Live-connect 2FA as UNTESTED until the first supervised run**; report exactly what the log
shows. If it is `needs_code`: that is the 2FA path, task L11.

### L7. Order confirmation does not block (read-only first; one-time tick only if needed)

NT8 raises a "Confirm Order" dialog per order unless the global "Disable order confirmation" box is ticked.
```powershell
$R='C:\Home\Bentzi\.broker'
Test-Path "$R\nt8-confirm-disabled.txt"; Get-Content "$R\nt8-confirm-disabled.txt" -ErrorAction SilentlyContinue
Get-Content "$R\nt8-confirm.log" -Tail 20
Test-Path "$R\nt8-confirm-other.txt"; Get-Content "$R\nt8-confirm-other.txt" -ErrorAction SilentlyContinue
```
Expected, one of: (a) the marker exists (the watcher ticked the box once, operator-approved 2026-11-30) and the log shows
`ticked`; or (b) no marker yet because no live order has been sent, and the log shows only `watcher started`. **Not
acceptable:** `nt8-confirm-other.txt` containing `LIVE confirm without a matching VM request`. The watcher presses Yes for
`1753042` only when the dialog text matches a PLACE request the bridge pulled in the last 24 hours (instrument, side,
quantity, and price for priced orders) and leaves any other live dialog untouched, so an unmatched dialog blocks that
order until a person acts. If that file exists, report its full text (it has no secrets); the manager decides the fix.
To remove the dependency without a code change, the operator or broker ticks "Disable order confirmation" once in any
Confirm Order dialog (the operator approved this on 2026-11-30: *"if we can get the broker to click that once and disable it
on its own that would be also a deal"*); then the marker file records it. Report: marker contents, last log lines.

### L8. The laptop stays awake (read-only)

```powershell
powercfg /q SCHEME_CURRENT SUB_SLEEP STANDBYIDLE
powercfg /q SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE
powercfg /q SCHEME_CURRENT SUB_BUTTONS LIDACTION
powercfg /q SCHEME_CURRENT SUB_DISK DISKIDLE
powercfg /requests
```
Expected: in each of the first four, the line "Current AC Power Setting Index" reads `0x00000000` (never sleep, never
hibernate, lid close does nothing, disk never off). `powercfg /requests` lists `PowerShell` (or `powershell.exe`) under
SYSTEM while `nt8-bridge.ps1` runs (it holds `SetThreadExecutionState`). These are AC values only: the laptop must be on mains.
If a value is not `0x0`: re-run `install.ps1 -SkipTasks` (elevated). Report the four index values and whether the bridge appears under SYSTEM.

### L9. Windows auto-logon is on, so a reboot recovers (read-only; the fix is the operator's)

```powershell
$k = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
"AutoAdminLogon=$($k.AutoAdminLogon)"; "DefaultUserName set: $([bool]$k.DefaultUserName)"
```
Do not print `DefaultPassword`. Expected: `AutoAdminLogon=1` and a default user name. On 2026-11-30 it was `0` (row
`NT8-UNATTENDED-EXECUTION`, laptop fact 4). If it is not `1`, this is an **operator** step: no session may type the Windows
password. Operator: Win+R, `netplwiz`, untick "Users must enter a user name and password...", OK, enter the Windows password
twice (or use Sysinternals Autologon, which stores it as an LSA secret). Report the two lines only.

### L10. NT8 starts itself after logon, and the saved credential exists (read-only)

NT8 is not in the Startup folder by design: `JTA-NT8-Ensure` starts it at logon and every 15 minutes.
```powershell
Get-ScheduledTask JTA-NT8-Ensure | % { $_.Triggers | Select @{n='Trigger';e={$_.CimClass.CimClassName}} }
Test-Path "$env:USERPROFILE\.jta\nt8-cred.xml"
Test-Path 'C:\Program Files\NinjaTrader 8\bin\NinjaTrader.exe'
```
Expected: a logon trigger and a time trigger; the credential file `True` (it holds NT8's user name and the NinjaTrader password,
DPAPI-encrypted; do not open or print it); NinjaTrader.exe `True`. Report the three results.

### L11. Sign-in code relay (operator action; observed, not induced)

Only when NT8 shows a code prompt (a restart or a Live reconnect). The laptop script sets `live_state=needs_code`, the VM
sends ONE alert in the **System bot** chat, and the operator replies in that same chat with `/nt8code 123456` (the Claude bot
accepts the same command; since 2026-12-04 both do, once the fix below is deployed). The VM holds the code 3 minutes, single
use; the laptop fetches it with `GET /api/bot/nt8/code`, types it and checks the prompt moved on. Broker task: after a real
prompt, report `nt8-ensure.log` lines containing `login:` (they never contain the code) and whether `nt8-live-state.txt`
returned to `connected`. Unproven until a real prompt has been relayed.

### L12. The reboot drill (item 8 of the T084 list; run once, after L1-L10 pass)

Operator-timed, no one at the keyboard after the reboot. Record the reboot time (UTC), then read at +5, +10 and +20 minutes:
```powershell
$R='C:\Home\Bentzi\.broker'
Get-Process NinjaTrader -EA SilentlyContinue | Select StartTime
Get-Content "$R\nt8-live-state.txt"; Get-Content "$R\nt8-ensure.log" -Tail 10; Get-Content "$R\nt8-bridge.log" -Tail 5
```
Expected: auto-logon, NT8 started by the ensure task, ATI listening, `connected` returns (or `needs_code`, answered by L11), the
bridge resumes polling, and the VM `/api/bot/nt8/status` shows `1753042` heartbeat age under 15 s. Report the times and any
`needs_human` text. This is the end-to-end proof that the chain survives a restart.

### L13. One report-back bundle (read-only, after any change)

```powershell
$R='C:\Home\Bentzi\.broker'
"live_state: " + (Get-Content "$R\nt8-live-state.txt" -EA SilentlyContinue)
"allow-list: " + ((Get-Content -Raw "$R\ninja\nt8-accounts.json" | ConvertFrom-Json).accounts.PSObject.Properties.Name -join ',')
"confirm-disabled marker: " + (Test-Path "$R\nt8-confirm-disabled.txt")
"needs-human file: " + (Test-Path "$R\nt8-needs-human.txt") + "; confirm-other: " + (Test-Path "$R\nt8-confirm-other.txt") + "; exec-attention: " + (Test-Path "$R\nt8-exec-attention.txt")
Get-Content "$R\ninja\results.jsonl" -Tail 5
```
Expected: `connected`; `Sim101,1753042`; any marker state per L7; the three attention files absent; the last results show
`SENT`, `STATE` ... `FILLED` for the latest order. Report the output verbatim (none of it is secret).

## What the VM side must also have (manager checks; not laptop tasks)

| Item | Where | Today in the repo |
|---|---|---|
| `nt8_live` takes orders | `config/accounts.yaml::nt8_live` | `mode: dry_run` and `strategies: []`: no decision reaches the bridge until a leg is rostered and the account is switched live. Both are Tier-3 acts; the go-live list (`docs/research/nt8-golive-list-2026-11-29.md`) says no futures leg passes its bar. |
| Sizing | `RiskManager.position_size` | Futures size below 1 contract is refused (BL-20260611-001). At about $200 and `risk_pct` 0.01, one MES contract's stop risk exceeds the budget, so a strategy package sizes 0. The 12-02 round trip is therefore a fixed 1-contract bracket (`docs/runbooks/nt8-e2e-live-roundtrip-2026-12-02.md`). |
| Equity report fresh | `JtaEquityWriter` AddOn, L4 | an account report over 10 minutes old is refused |
| Bracket has SL and TP at entry | `BridgeStore.enqueue_bracket` | the bridge refuses a bracket without them; the stop goes out as `STOPMARKET` (NT8 drops a plain `STOP` line) |
| 2FA alert reaches a bot that answers | `nt8_bridge._alert_text`, `telegram_query_bot.py` | fixed 2026-12-04: the alert goes out on SYSTEM and now says to reply in that chat; `/nt8code` is accepted by both the System bot and the Claude bot |

## Open risks stated, not hidden

- The package's Live click path, Control Center detection and Live-connect 2FA are marked UNTESTED in
  `deploy/laptop/nt8/README.md`; the 2026-12-03 06:51Z live round trip (referenced in a code comment in `nt8-exec.ps1`)
  is not documented on the rows read for this runbook, so what it proved about them is unknown to this document.
- The confirm watcher's "match a VM request" rule for live dialogs is the one place a live order can wait on a person if the
  dialog text does not match. L7 is how to see it and the one-time tick is how to remove the dependency.
- No script can type the Windows password for auto-logon (L9) or enter a first-time Google or NinjaTrader password; those stay
  operator steps by design.
