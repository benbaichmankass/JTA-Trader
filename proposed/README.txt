UNATTENDED-LIVE CHANGE SET (T075)  -  PROPOSAL ONLY, NOTHING HERE IS APPLIED
Prepared by the desktop broker, 2026-11-30. No live script was touched.

FILES (this folder)
  unattended-live.diff   unified diff of everything below (orig -> new)
  orig\                  exact copies of the 4 live scripts as they are now
  new\                   the proposed versions + 2 new files (nt8-accounts.ps1, nt8-accounts.json)
Checked: all new\*.ps1 parse; the allow-list function was run on sample requests (see "Guard test" below).
NOT tested: anything that clicks NT8 (ensure.ps1 Live step) or presses a live Confirm dialog. Those need a supervised run.

TO APPLY (operator, in this session, default/non-auto mode), from C:\Home\Bentzi\.broker\ninja:
  1. mkdir backup-pre-unattended ; copy nt8-bridge.ps1 nt8-exec.ps1 nt8-ensure.ps1 nt8-confirm-watch.ps1 into it
  2. copy proposed\new\* over the live folder (6 files: the 4 scripts + nt8-accounts.ps1 + nt8-accounts.json)
  3. restart tasks: JTA-NT8-Bridge, JTA-NT8-Exec, JTA-NT8-ConfirmWatch (Stop-ScheduledTask then Start-ScheduledTask).
     nt8-ensure.ps1 is picked up on its next 15-min run.
TO ROLL BACK: copy backup-pre-unattended\* back over the live folder, delete nt8-accounts.ps1/.json, restart the same 3 tasks.
  (If nt8-accounts.json is missing or invalid the new code falls back to Sim101-only.)

CHANGES
(a) nt8-accounts.ps1 (new, dot-sourced) + nt8-accounts.json (new config) + nt8-bridge.ps1 + nt8-exec.ps1
    - Replaces the hard-coded Sim101 checks (bridge L26/32/34/35, exec L30/31) with an account ALLOW-LIST from nt8-accounts.json.
    - REVISED per operator (T076, 2026-11-30 ~18:50Z): allow-list ONLY. Accounts Sim101 and 1753042, both with no limits: any instrument,
      qty, order type (MARKET allowed), action. Sizing/risk are decided VM-side (each account's RiskManager). The optional
      instruments/max_qty/types fields remain supported in the json if someone ever wants limits again; "{}" = none.
    - Unknown accounts and unsupported actions are refused and logged (bridge log + results.jsonl REFUSED with the reason; exec attention
      file). Every pulled request and every result is still logged. Missing/invalid config falls back to Sim101-only.
    - Bridge polls every allowed account (one GET per account per cycle) and appends "&live_state=<state>" (VM ignores unknown query
      params for now, per manager; keep sending it). It also writes live-account PLACE requests to live-pending.jsonl BEFORE queueing
      (used by (c)).
    - The T059 rule (post only results for ids pulled from the VM) is unchanged.
(b) nt8-ensure.ps1 (Live connection, UNTESTED)
    - Even when ATI is up, runs Ensure-Live: if account 1753042 is not visible in Control Center, clicks Connections > Live (at most
      every 10 min), clicks a saved Google account in the chooser if one is offered, never types anything.
    - Writes nt8-live-state.txt: connected | signing_in | not_connected | needs_human (sent to the VM as live_state).
    - If a window asks for a password/code/2FA: leaves it open, writes nt8-needs-human.txt "SIGN-IN NEEDED: <window> asks for: <fields>",
      sets needs_human. A Claude broker session cannot be woken by a script: the broker reads nt8-needs-human.txt on its next wake
      and messages the manager; the VM sees live_state=needs_human on every poll and can alert the operator itself.
    - Assumptions to verify: (1) "connected" detection by an element named 1753042 in the Control Center Accounts grid; (2) the
      Connections > Live menu click starts the Google sign-in the same way the Welcome-window button does. If either is wrong it
      will report not_connected/needs_human, never place anything.
(c) nt8-confirm-watch.ps1
    - Also presses Yes on a Confirm Order dialog that ends "to account 1753042" ONLY if instrument, side, qty and price in the dialog
      text match a live PLACE request in live-pending.jsonl pulled in the last 24 h. Otherwise: left untouched, logged,
      nt8-confirm-other.txt written (the broker alerts the manager). Sim101 behaviour unchanged. The live dialog text has not been seen;
      the match is strict, so a format surprise means "left alone", not a wrong click.
    - APPLY-SITTING STEP (operator decision T076): tick "Disable order confirmation" ONCE in the next Confirm Order dialog (it applies to ALL
      accounts, incl. live, which is intended). The broker will try this itself in that dialog if this session's classifier allows it
      (UIA click on the checkbox, then the dialog's Yes). IF THE CLASSIFIER REFUSES: the operator ticks it by hand in the next
      Confirm Order dialog, then clicks Yes. After that the watcher still works (it only acts if a dialog appears).
(d) WINDOWS AUTO-LOGON: operator wants it ON (T076). Operator step, needs the Windows password typed by the operator; the broker never
    types, reads or stores it. The tasks start at logon of user shayo; auto-logon is currently OFF, so after a reboot nothing runs.
    Option 1 (built in): press Win+R, run  netplwiz , select user shayo, UNTICK "Users must enter a user name and password to use
      this computer", OK, type the Windows password twice when asked. (If the tickbox is missing: Settings > Accounts > Sign-in options >
      turn OFF "For improved security, only allow Windows Hello sign-in for Microsoft accounts", then reopen netplwiz.)
    Option 2 (Sysinternals): run Autologon.exe from learn.microsoft.com/sysinternals as shayo, enter the password, click Enable (it stores
      the password as an LSA secret instead of plain registry text: preferred).
    Verify: reboot once, wait ~3 min, then check Get-ScheduledTaskInfo JTA-NT8-Ensure (LastRunTime) and that NT8 is up with ATI 36973.
    Trade-off: anyone with physical access to the PC reaches the desktop; consider BitLocker / screen lock after logon.
    Also consider: Windows Update restarts (set active hours) and a power plan that never sleeps.

GUARD TEST (revised nt8-accounts.ps1 + json)
  1753042 PLACE MARKET qty3 ES 12-26 ........ ALLOWED (no limits by decision)
  Sim101 any ................................ ALLOWED
  unknown account X1 ........................ refused (not in the allow-list)

OPEN QUESTIONS FOR THE MANAGER
  - VM follow-up: record live_state from the GET (currently ignored).
