<#
.SYNOPSIS
  Install the JTA NinjaTrader laptop package (NT8-LAPTOP-SCRIPTS): scripts, scheduled tasks, keep-awake power plan.
.DESCRIPTION
  Run from the package folder in a normal (non-admin) PowerShell, as the Windows user that runs NinjaTrader:
      powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
  It backs up everything it replaces to <BrokerRoot>\backups\nt8-pkg-<stamp>\ (scripts, task XMLs, power values) so
  .\rollback.ps1 can put it all back, then prints what changed. Re-running it is safe (idempotent).
  Elevation: none expected. If Windows refuses a task registration or a power setting for a standard user, the summary
  names the exact step; re-run the same command in an elevated PowerShell for just that.
.PARAMETER BrokerRoot  Where the scripts and their state live (default C:\Home\Bentzi\.broker; scripts go to <root>\ninja).
.PARAMETER ForceConfig Overwrite an existing ninja\nt8-accounts.json with the package's (default: keep the existing one).
.PARAMETER SkipPower   Do not touch the power plan.     .PARAMETER SkipTasks  Do not (re)register scheduled tasks.
.PARAMETER DryRun      Print what would change and change nothing.
#>
[CmdletBinding()]
param(
  [string]$BrokerRoot = 'C:\Home\Bentzi\.broker',
  [switch]$ForceConfig,
  [switch]$SkipPower,
  [switch]$SkipTasks,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$pkg = $PSScriptRoot
$src = Join-Path $pkg 'ninja'
$dst = Join-Path $BrokerRoot 'ninja'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$bk = Join-Path $BrokerRoot "backups\nt8-pkg-$stamp"
$TaskNames = @('JTA-NT8-Ensure', 'JTA-NT8-Bridge', 'JTA-NT8-Exec', 'JTA-NT8-ConfirmWatch', 'JTA-NT8-PopupWatch')
$changed = New-Object System.Collections.ArrayList; $problems = New-Object System.Collections.ArrayList
function Say($m) { Write-Host $m }
function Did($m) { [void]$changed.Add($m); Write-Host "  + $m" }
function Bad($m) { [void]$problems.Add($m); Write-Host "  ! $m" -ForegroundColor Yellow }

# AC power settings: keep the laptop awake on mains, lid close does nothing, disks and USB never sleep.
$PowerSettings = @(
  @{ name = 'sleep after (AC)';            sub = 'SUB_SLEEP';   set = 'STANDBYIDLE';   value = 0 },
  @{ name = 'hibernate after (AC)';        sub = 'SUB_SLEEP';   set = 'HIBERNATEIDLE'; value = 0 },
  @{ name = 'lid close action (AC)';       sub = 'SUB_BUTTONS'; set = 'LIDACTION';     value = 0 },
  @{ name = 'turn off hard disk (AC)';     sub = 'SUB_DISK';    set = 'DISKIDLE';      value = 0 },
  @{ name = 'USB selective suspend (AC)';  sub = '2a737441-1930-4402-8d77-b2bebba308a3'; set = '48e6b7a6-50f5-4782-a5d4-53bb8f07e226'; value = 0 }
)
# Last two hex values in `powercfg /q` output are the current AC and DC indexes (locale-independent).
function Get-PowerAc($s) {
  $out = & powercfg /q SCHEME_CURRENT $s.sub $s.set 2>$null
  if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
  $hex = @($out | ForEach-Object { if ($_ -match ':\s*0x([0-9a-fA-F]+)\s*$') { $Matches[1] } })
  if ($hex.Count -lt 2) { return $null }
  return [Convert]::ToInt32($hex[$hex.Count - 2], 16)
}

Say "JTA NT8 laptop package install  (package: $pkg)"
Say "  scripts -> $dst"
Say "  backup  -> $bk"
if ($DryRun) { Say '  DRY RUN: nothing will be changed' }
if (-not (Test-Path -LiteralPath $src)) { throw "package folder 'ninja' not found next to install.ps1" }

# ---- 1. backup ------------------------------------------------------------------------------------------------------
$manifest = [ordered]@{ created = @(); overwritten = @(); tasks_existed = @(); tasks_new = @(); power = @(); broker_root = $BrokerRoot; stamp = $stamp; addon = $null }
# NinjaScript AddOn (NT8-VM-BALANCE-READER): JtaEquityWriter.cs -> <NT8 user dir>\bin\Custom\AddOns\ (NT8 compiles it).
# Same NT8 user-folder lookup as nt8-common.ps1 Get-NT8DocsDir (not dot-sourced: it loads UI Automation at import).
function Get-NT8DocsDir {
  $cands = @()
  if (Test-Path -LiteralPath "$env:USERPROFILE\OneDrive") {
    $cands += @(Get-ChildItem -LiteralPath "$env:USERPROFILE\OneDrive" -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'NinjaTrader 8' })
    $cands += "$env:USERPROFILE\OneDrive\NinjaTrader 8"
  }
  $cands += (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'NinjaTrader 8')
  $cands += "$env:USERPROFILE\Documents\NinjaTrader 8"
  foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath (Join-Path $c 'incoming'))) { return $c } }
  return $null
}
$addonSrc = Join-Path $pkg 'addon\JtaEquityWriter.cs'
$ntDocs = Get-NT8DocsDir
$addonDst = if ($ntDocs) { Join-Path $ntDocs 'bin\Custom\AddOns\JtaEquityWriter.cs' } else { $null }
if ($addonDst -and (Test-Path -LiteralPath $addonSrc)) {
  $manifest.addon = [ordered]@{ path = $addonDst; existed = [bool](Test-Path -LiteralPath $addonDst) }
}
$files = @(Get-ChildItem -LiteralPath $src -File)
if (-not $DryRun) { New-Item -ItemType Directory -Force (Join-Path $bk 'files'), (Join-Path $bk 'tasks'), $dst | Out-Null }
foreach ($f in $files) {
  $t = Join-Path $dst $f.Name
  if (Test-Path -LiteralPath $t) {
    if ($f.Name -eq 'nt8-accounts.json' -and -not $ForceConfig) { continue }
    $manifest.overwritten += $f.Name
    if (-not $DryRun) { Copy-Item -LiteralPath $t -Destination (Join-Path $bk "files\$($f.Name)") -Force }
  } else { $manifest.created += $f.Name }
}
foreach ($n in $TaskNames) {
  $existing = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  if ($existing) {
    $manifest.tasks_existed += $n
    if (-not $DryRun) { Export-ScheduledTask -TaskName $n | Set-Content -LiteralPath (Join-Path $bk "tasks\$n.xml") -Encoding Unicode }
  } else { $manifest.tasks_new += $n }
}
if (-not $SkipPower) {
  foreach ($s in $PowerSettings) { $manifest.power += [ordered]@{ sub = $s.sub; set = $s.set; name = $s.name; ac = (Get-PowerAc $s) } }
}
if ($manifest.addon -and $manifest.addon.existed -and -not $DryRun) { Copy-Item -LiteralPath $addonDst -Destination (Join-Path $bk 'files\JtaEquityWriter.cs.addon') -Force }
if (-not $DryRun) { ($manifest | ConvertTo-Json -Depth 5) | Set-Content -LiteralPath (Join-Path $bk 'manifest.json') }
Say "Backed up: $($manifest.overwritten.Count) script(s), $($manifest.tasks_existed.Count) task(s), $($manifest.power.Count) power value(s)"

# ---- 2. stop the running JTA-NT8 scripts (they hold mutexes; the new ones start in step 6) --------------------------
Say 'Stopping running JTA-NT8 tasks and their PowerShell processes'
if (-not $DryRun) {
  foreach ($n in $TaskNames) { try { Stop-ScheduledTask -TaskName $n -ErrorAction Stop } catch {} }
  $pat = [regex]::Escape($dst) + '\\nt8-(bridge|exec|ensure|confirm-watch|popup-watch)\.ps1'
  Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match $pat -and $_.ProcessId -ne $PID } |
    ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; Did "stopped pid $($_.ProcessId) ($([regex]::Match($_.CommandLine, 'nt8-[a-z-]+\.ps1').Value))" } catch { Bad "could not stop pid $($_.ProcessId): $($_.Exception.Message)" } }
}

# ---- 3. copy scripts --------------------------------------------------------------------------------------------------
foreach ($f in $files) {
  $t = Join-Path $dst $f.Name
  if ($f.Name -eq 'nt8-accounts.json' -and (Test-Path -LiteralPath $t) -and -not $ForceConfig) { Say "  = kept existing $($f.Name) (use -ForceConfig to replace)"; continue }
  if ($DryRun) { Say "  would copy $($f.Name)"; continue }
  Copy-Item -LiteralPath $f.FullName -Destination $t -Force; Did "copied $($f.Name)"
}

# ---- 3a. NinjaScript AddOn: equity writer (read only; NT8 compiles it on NinjaScript Editor F5 or its next start) -----
if (-not $addonDst) { Bad 'NT8 user folder (Documents\NinjaTrader 8) not found: JtaEquityWriter AddOn not installed, so the VM gets no equity (NT8 accounts cannot size)' }
elseif ($DryRun) { Say "  would copy addon\JtaEquityWriter.cs -> $addonDst" }
else {
  $same = (Test-Path -LiteralPath $addonDst) -and ((Get-FileHash -LiteralPath $addonDst).Hash -eq (Get-FileHash -LiteralPath $addonSrc).Hash)
  if ($same) { Say '  = JtaEquityWriter AddOn already current' }
  else {
    New-Item -ItemType Directory -Force (Split-Path -Parent $addonDst) | Out-Null
    Copy-Item -LiteralPath $addonSrc -Destination $addonDst -Force
    Did "copied JtaEquityWriter AddOn -> $addonDst (NT8 must compile it: NinjaScript Editor, F5, or restart NT8; then <NT8 user dir>\jta-equity\ fills every 30 s)"
  }
}

# ---- 3b. carry open orders over: seed open-orders.json from recent SENT lines with no terminal state ---------------
$res = Join-Path $dst 'results.jsonl'; $openF = Join-Path $dst 'open-orders.json'
if ((Test-Path -LiteralPath $res) -and -not (Test-Path -LiteralPath $openF)) {
  $open = @{}; $cut = (Get-Date).ToUniversalTime().AddHours(-24)
  foreach ($ln in (Get-Content -LiteralPath $res -Tail 5000)) {
    try { $o = $ln | ConvertFrom-Json } catch { continue }
    if (-not $o.id) { continue }
    $id = [string]$o.id
    if ($o.event -eq 'SENT' -and $o.oif -like 'PLACE;*') {
      try { if ([datetime]$o.t -lt $cut) { continue } } catch { continue }
      $p = ([string]$o.oif) -split ';'
      if ($p.Count -ge 11) { $open[$id] = @{ acct = $p[1]; oid = $p[10]; act = 'PLACE'; last = ''; t0 = [string]$o.t } }
    } elseif ($open.ContainsKey($id) -and ($o.event -in 'REFUSED', 'ERROR' -or [string]$o.state -match 'FILLED|CANCELLED|REJECTED')) { $open.Remove($id) }
  }
  if ($open.Count -gt 0) {
    if ($DryRun) { Say "  would carry $($open.Count) open order(s) into open-orders.json" }
    else { ($open | ConvertTo-Json -Depth 4 -Compress) | Set-Content -LiteralPath $openF; Did "carried $($open.Count) open order(s) into open-orders.json (the new executor keeps reading them back)" }
  }
}

# ---- 4. scheduled tasks -------------------------------------------------------------------------------------------------
if (-not $SkipTasks) {
  $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
  $uid = "$env:USERDOMAIN\$env:USERNAME"
  $start = (Get-Date).AddMinutes(1).ToString('yyyy-MM-ddTHH:mm:ss')
  foreach ($n in $TaskNames) {
    $xml = Get-Content -Raw -LiteralPath (Join-Path $pkg "tasks\$n.xml")
    $xml = $xml.Replace('__USER_SID__', $sid).Replace('__USER_ID__', [Security.SecurityElement]::Escape($uid)).Replace('__START__', $start).Replace('__NINJA_DIR__', [Security.SecurityElement]::Escape($dst))
    if ($DryRun) { Say "  would register $n"; continue }
    try { Register-ScheduledTask -TaskName $n -Xml $xml -Force -ErrorAction Stop | Out-Null; Did "registered task $n" }
    catch { Bad "task $n not registered ($($_.Exception.Message)); re-run install.ps1 -SkipPower in an ELEVATED PowerShell" }
  }
}

# ---- 5. power plan (keep-awake) -------------------------------------------------------------------------------------------
if (-not $SkipPower) {
  foreach ($s in $PowerSettings) {
    $cur = Get-PowerAc $s
    if ($null -eq $cur) { Bad "power setting '$($s.name)' not readable on this PC (hidden or absent); skipped"; continue }
    if ($cur -eq $s.value) { Say "  = $($s.name) already $($s.value)"; continue }
    if ($DryRun) { Say "  would set $($s.name): $cur -> $($s.value)"; continue }
    & powercfg /setacvalueindex SCHEME_CURRENT $s.sub $s.set $s.value 2>$null
    if ($LASTEXITCODE -eq 0) { Did "power: $($s.name) $cur -> $($s.value)" } else { Bad "power: could not set '$($s.name)' (exit $LASTEXITCODE); re-run install.ps1 -SkipTasks in an ELEVATED PowerShell" }
  }
  if (-not $DryRun) { & powercfg /setactive SCHEME_CURRENT 2>$null }
}

# ---- 6. start ----------------------------------------------------------------------------------------------------------------
if (-not $SkipTasks -and -not $DryRun) {
  foreach ($n in $TaskNames) { try { Start-ScheduledTask -TaskName $n -ErrorAction Stop; Did "started $n" } catch { Bad "could not start ${n}: $($_.Exception.Message)" } }
}

# ---- 7. what is still the operator's (checked, never changed here) -----------------------------------------------------
Say ''
Say 'Checks (read only):'
$tok = [Environment]::GetEnvironmentVariable('JTA_NT8_BRIDGE_TOKEN', 'User')
if ($tok) { Say '  ok   bridge token env var JTA_NT8_BRIDGE_TOKEN is set' } else { Bad 'bridge token env var JTA_NT8_BRIDGE_TOKEN is NOT set (the bridge cannot reach the VM)' }
$cred = Join-Path $env:USERPROFILE '.jta\nt8-cred.xml'
if (Test-Path -LiteralPath $cred) { Say "  ok   credential file $cred exists" } else { Bad "no credential file $cred : a password prompt will become needs_human (README step 1)" }
try { $al = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' -ErrorAction Stop).AutoAdminLogon } catch { $al = $null }
if ("$al" -eq '1') { Say '  ok   Windows auto-logon is ON' } else { Bad 'Windows auto-logon is OFF: after a reboot nothing runs until someone logs in (README step 2)' }
if ((Test-Path 'C:\Program Files\NinjaTrader 8\bin\NinjaTrader.exe') -or (Test-Path 'C:\Program Files (x86)\NinjaTrader 8\bin\NinjaTrader.exe')) { Say '  ok   NinjaTrader 8 is installed' } else { Bad 'NinjaTrader.exe not found under Program Files' }

Say ''
Say ("Changed: {0} item(s). Problems: {1}." -f $changed.Count, $problems.Count)
if (-not $DryRun) { Say "Undo everything above with:  powershell -NoProfile -ExecutionPolicy Bypass -File `"$pkg\rollback.ps1`" -BackupDir `"$bk`"" }
