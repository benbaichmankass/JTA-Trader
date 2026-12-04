# NinjaTrader laptop package (unattended trading for account 1753042)

> Row `NT8-LAPTOP-SCRIPTS` (parent `NT8-UNATTENDED-EXECUTION`). Tier 2: this is the real-money order path.
> Source: the laptop scripts snapshot on branch `desktop-broker/nt8-scripts` (commit `30c0baab8`), rebuilt into one
> package with the operator's 2026-11-30 decisions applied.

**Gates this adds or changes:** it removes two. The bridge, executor and confirm watcher used to accept **Sim101
only**. They now accept every account in `ninja/nt8-accounts.json` (`Sim101`, `1753042`). Nothing limits instrument,
quantity or order type, and MARKET orders are allowed. The operator's words: *"All actions are allowed under my
standing mandate, no unrequited gates!"* Sizing stays with the VM's per-account RiskManager. The "Disable order
confirmation" box gets ticked once, which the operator approved. The package adds no new gate. Unknown accounts are
refused and logged, which is the same behaviour the scripts already had.

## What runs, and what each part does

| Scheduled task | Script | Runs | Job |
|---|---|---|---|
| `JTA-NT8-Ensure` | `nt8-ensure.ps1` (+ `nt8-login.ps1`) | at logon + every 15 min (limit 14 min) | Starts NT8. Signs in through the Google chooser (it clicks the saved account). Connects Simulation, then **Live** (Connections > Live). Treats the connection as up when account `1753042` shows in the Control Center. Writes `nt8-live-state.txt`. |
| `JTA-NT8-Bridge` | `nt8-bridge.ps1` (+ `nt8-equity.ps1`) | long-running, restarted on failure | Pulls VM requests for each allowed account and refuses and logs anything else. Writes live requests to `live-pending.jsonl` **before** queueing them. Posts results back. Every poll doubles as the heartbeat and carries `live_state`; once a minute it also carries each account's cash, net liquidation and buying power (read from `<NT8 user dir>\jta-equity\`, written by the `JtaEquityWriter` AddOn; files older than 3 min are ignored). The VM sizes NT8 trades from it and refuses an account whose report is over 10 min old. It keeps the PC awake while it runs. |
| `JTA-NT8-Exec` | `nt8-exec.ps1` | long-running | Writes OIF files from the queue and reads order state back from NT8's `outgoing\` folder. It saves open orders to `open-orders.json` so a restart does not lose their fills. |
| `JTA-NT8-ConfirmWatch` | `nt8-confirm-watch.ps1` | long-running | Presses **Yes** on a Confirm Order dialog for Sim101. For `1753042` it presses Yes **only** when the dialog matches a VM request in `live-pending.jsonl`; each request confirms one dialog. On the first matched live dialog it ticks **Disable order confirmation** once. It leaves every other dialog alone and flags it. |
| `JTA-NT8-PopupWatch` | `nt8-popup-watch.ps1` | long-running | Dismisses NT8 order-rejection popups after logging them, and flags any other popup. Behaviour is unchanged. |

All of these run as the logged-in user with no elevation. State and logs stay where they were before
(`C:\Home\Bentzi\.broker\`: `seen-ids.txt`, `results.jsonl`, `acked.offset`, `queue\` and the `nt8-*.log` files), so the
switch-over does not re-run old requests. The only window any script opens is NT8's Connections menu, and
`nt8-ensure` closes it again. No script closes NT8's own sign-in windows. If a prompt cannot be answered, the window
stays open and `nt8-needs-human.txt` says what it asks for.

### Sign-in with nobody at the laptop

- **Google account chooser:** the script clicks the saved account, and no credential is involved. This is the usual
  path. The Google session renews itself hourly while NT8 runs.
- **NinjaTrader's own login window (Dashboard login: user name + password):** this is the fallback when the
  chooser click doesn't apply. The script fills the form from `%USERPROFILE%\.jta\nt8-cred.xml`, which holds NT8's
  Google-linked user name (`Google:<digits>:NTB`) and the **NinjaTrader** password, and types it through UI
  Automation. It never logs, echoes, writes or commits the password or the user name's digits. It submits a password
  at most twice an hour; a third request sets `needs_human` so a wrong password cannot lock the account.
- **A Google page asking for an e-mail or password** is **never** filled with this credential. The script sets
  `needs_human` instead.
- **Code field (2FA, e-mail or authenticator):** the script sets `live_state=needs_code`, and the VM pings you **once**.
  Reply with **`/nt8code 123456`** in the System bot chat where the alert arrived (the Claude bot accepts it too). The bot deletes your message, and the VM
  holds the code for 3 minutes for one use. The laptop collects it, types it, checks that the prompt moved on, and
  then drops it. A field in the web app is planned for after the reset (row `NT8-2FA-CODE-RELAY`).
- **Anything else:** the script sets `needs_human`, and the VM pings you once an hour at most.

You can see the state on the VM at `GET /api/bot/nt8/status`, which lists `hosts[]` (live state, when it last
changed, whether a code is waiting) and `equity[]` (cash, net liquidation and buying power for each account; a value
the laptop could not read shows as null, never 0).

## Your one-time steps (operator)

1. **NinjaTrader login saved on the laptop, encrypted** (done 2026-11-30). The file
   `%USERPROFILE%\.jta\nt8-cred.xml` holds the NT8 user name (`Google:<digits>:NTB`) and the **NinjaTrader** password,
   not the Google one. Windows encrypts it (DPAPI) so only your Windows user on this PC can read it, and it never goes to
   GitHub. To change it, run this in a normal PowerShell:
   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\.jta"; Get-Credential -Message "NinjaTrader login" | Export-Clixml "$env:USERPROFILE\.jta\nt8-cred.xml"
   ```
2. **Turn on Windows auto-logon.** Without it, nothing runs after a reboot until someone logs in. Pick one option:
   - Built into Windows: press Win+R and run `netplwiz`. Select your user, untick "Users must enter a user name and
     password to use this computer", click OK, and type the Windows password twice. If the tickbox is missing, go to
     Settings > Accounts > Sign-in options and turn off "only allow Windows Hello sign-in", then reopen `netplwiz`.
   - Sysinternals **Autologon** (preferred, because it stores the password as an LSA secret instead of in the
     registry): download it from learn.microsoft.com/sysinternals, run it, enter the password and click Enable.

   The trade-off is that anyone holding the laptop reaches the desktop. Consider BitLocker.
3. **Install the package.** In a normal PowerShell, from this folder, run:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
   ```
   To see the plan without changing anything, add `-DryRun`. The installer does the following:
   - backs up the current scripts, the `JTA-NT8-*` task definitions and the power values to
     `C:\Home\Bentzi\.broker\backups\nt8-pkg-<stamp>\`
   - stops the old scripts and copies the new ones into `C:\Home\Bentzi\.broker\ninja\`; it keeps an existing
     `nt8-accounts.json` unless you pass `-ForceConfig`
   - carries any open orders over into `open-orders.json`
   - registers the five tasks for your user, with no battery stop and restart on failure
   - sets the power plan for mains power: never sleep or hibernate, lid close does nothing, disk and USB never sleep
   - starts the tasks
   - prints what changed, plus checks for the bridge token, the credential file, auto-logon and the NT8 install

   If Windows refuses a step for a standard user, the summary names it. Re-run only that part in an **elevated**
   PowerShell (`-SkipPower` or `-SkipTasks`).
4. **Watch the first live connect once.** The Live menu path, the `1753042` Control Center detection, the account
   grid read and the live Confirm Order dialog text were written from the laptop's earlier findings and have **not
   run yet**. Each one fails safe: a miss reports `not_connected` or `needs_human`, or leaves the dialog alone. It
   never clicks the wrong thing. Afterwards check `nt8-ensure.log`, `nt8-confirm.log` and `/api/bot/nt8/status`.

**Undo:** `powershell -NoProfile -ExecutionPolicy Bypass -File .\rollback.ps1` restores the newest backup: scripts,
tasks and power values. Pass `-BackupDir <dir>` to choose a different one. It keeps the order-path state files.

## Files

```
install.ps1  rollback.ps1  README.md
ninja/   nt8-common.ps1 (paths, logging, UIA helpers, live state)   nt8-accounts.ps1 + nt8-accounts.json (allow-list)
         nt8-bridge.ps1  nt8-exec.ps1  nt8-ensure.ps1  nt8-login.ps1  nt8-equity.ps1  nt8-confirm-watch.ps1  nt8-popup-watch.ps1
tasks/   JTA-NT8-{Ensure,Bridge,Exec,ConfirmWatch,PopupWatch}.xml   (templates; install fills SID, user, start time, folder)
addon/   JtaEquityWriter.cs   (NinjaScript AddOn, read only: every 30 s writes each connected account's Account.Get(CashValue /
         NetLiquidation / BuyingPower) to <NT8 user dir>\jta-equity\. install copies it to bin\Custom\AddOns; NT8 compiles it
         on NinjaScript Editor F5 or its next start)
```

The old one-off `JTA-NT8-RetestOpen` task and the helpers `ati.ps1`, `send-oif.ps1`, `q.py` and `nt8-bridge-stub.ps1`
are not part of the package, and the installer leaves them as they are.

Tests: `tests/test_nt8_laptop_package.py` checks the files are ASCII-only, the task XMLs and their resilience
settings, that no secrets are present, and that the login script never logs a secret. Where `pwsh` exists, as on
GitHub's ubuntu runners, it also checks that every script parses and that the allow-list, money parsing, equity query,
live-state staleness and confirm-dialog matching behave as intended. VM side: `tests/test_nt8_laptop_relay.py`.
