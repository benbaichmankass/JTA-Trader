<#
.SYNOPSIS
  Undo install.ps1 (NT8-LAPTOP-SCRIPTS): restore the scripts, scheduled tasks and power values it backed up.
.DESCRIPTION
      powershell -NoProfile -ExecutionPolicy Bypass -File .\rollback.ps1                 # newest backup
      powershell -NoProfile -ExecutionPolicy Bypass -File .\rollback.ps1 -BackupDir <dir> # a specific one
  Stops the package's tasks and processes, copies back every script install.ps1 overwrote, deletes every file it
  created (state files such as seen-ids.txt, results.jsonl, queue\ and open-orders.json are kept: they are the order
  path's memory), re-registers the task XMLs that existed before and removes the tasks that did not, restores the AC
  power values, then starts the restored tasks. Prints what it did.
#>
[CmdletBinding()]
param(
  [string]$BrokerRoot = 'C:\Home\Bentzi\.broker',
  [string]$BackupDir,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
if (-not $BackupDir) {
  $BackupDir = Get-ChildItem -LiteralPath (Join-Path $BrokerRoot 'backups') -Directory -Filter 'nt8-pkg-*' -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $BackupDir -or -not (Test-Path -LiteralPath (Join-Path $BackupDir 'manifest.json'))) { throw "no install backup found (looked for $BrokerRoot\backups\nt8-pkg-*\manifest.json)" }
$m = Get-Content -Raw -LiteralPath (Join-Path $BackupDir 'manifest.json') | ConvertFrom-Json
$dst = Join-Path $m.broker_root 'ninja'
$TaskNames = @($m.tasks_existed) + @($m.tasks_new)
function Did($x) { Write-Host "  + $x" }
function Bad($x) { Write-Host "  ! $x" -ForegroundColor Yellow }
Write-Host "Rolling back the NT8 package install of $($m.stamp) from $BackupDir"
if ($DryRun) { Write-Host '  DRY RUN: nothing will be changed' }

# 1. stop
if (-not $DryRun) {
  foreach ($n in $TaskNames) { try { Stop-ScheduledTask -TaskName $n -ErrorAction Stop } catch {} }
  $pat = [regex]::Escape($dst) + '\\nt8-(bridge|exec|ensure|confirm-watch|popup-watch)\.ps1'
  Get-CimInstance Win32_Process -Filter "Name='powershell.exe' OR Name='pwsh.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match $pat -and $_.ProcessId -ne $PID } |
    ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; Did "stopped pid $($_.ProcessId)" } catch { Bad "could not stop pid $($_.ProcessId)" } }
}

# 2. files
foreach ($n in @($m.overwritten)) {
  if ($DryRun) { Write-Host "  would restore $n"; continue }
  Copy-Item -LiteralPath (Join-Path $BackupDir "files\$n") -Destination (Join-Path $dst $n) -Force; Did "restored $n"
}
foreach ($n in @($m.created)) {
  $t = Join-Path $dst $n
  if (-not (Test-Path -LiteralPath $t)) { continue }
  if ($DryRun) { Write-Host "  would delete $n"; continue }
  Remove-Item -LiteralPath $t -Force; Did "deleted $n (did not exist before the install)"
}

if ($m.addon -and $m.addon.path) {
  $ap = [string]$m.addon.path
  if ($DryRun) { Write-Host "  would $(if ($m.addon.existed) { 'restore' } else { 'delete' }) $ap" }
  elseif ($m.addon.existed) { Copy-Item -LiteralPath (Join-Path $BackupDir 'files\JtaEquityWriter.cs.addon') -Destination $ap -Force; Did "restored $ap" }
  elseif (Test-Path -LiteralPath $ap) { Remove-Item -LiteralPath $ap -Force; Did "deleted $ap (NT8 drops the AddOn on its next compile)" }
}

# 3. tasks
foreach ($n in @($m.tasks_existed)) {
  if ($DryRun) { Write-Host "  would re-register $n from the backup"; continue }
  try { Register-ScheduledTask -TaskName $n -Xml (Get-Content -Raw -LiteralPath (Join-Path $BackupDir "tasks\$n.xml")) -Force -ErrorAction Stop | Out-Null; Did "restored task $n" }
  catch { Bad "task ${n}: $($_.Exception.Message) (re-run elevated)" }
}
foreach ($n in @($m.tasks_new)) {
  if ($DryRun) { Write-Host "  would remove task $n"; continue }
  try { Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction Stop; Did "removed task $n (did not exist before)" } catch { Bad "could not remove task ${n}: $($_.Exception.Message)" }
}

# 4. power
foreach ($p in @($m.power)) {
  if ($null -eq $p.ac) { continue }
  if ($DryRun) { Write-Host "  would set $($p.name) back to $($p.ac)"; continue }
  & powercfg /setacvalueindex SCHEME_CURRENT $p.sub $p.set $p.ac 2>$null
  if ($LASTEXITCODE -eq 0) { Did "power: $($p.name) back to $($p.ac)" } else { Bad "power: could not restore $($p.name) (re-run elevated)" }
}
if (-not $DryRun -and @($m.power).Count -gt 0) { & powercfg /setactive SCHEME_CURRENT 2>$null }

# 5. start what was there before
if (-not $DryRun) { foreach ($n in @($m.tasks_existed)) { try { Start-ScheduledTask -TaskName $n -ErrorAction Stop; Did "started $n" } catch {} } }
Write-Host 'Rollback done.'
