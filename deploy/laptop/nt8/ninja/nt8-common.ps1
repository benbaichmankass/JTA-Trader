# nt8-common.ps1 - dot-sourced by every JTA-NT8 script (NT8-LAPTOP-SCRIPTS). Windows PowerShell 5.1, user level, ASCII only.
# Layout: <Root>\ninja\<script>.ps1 ; state + logs live in <Root> (default C:\Home\Bentzi\.broker), exactly where the
# pre-package scripts kept them, so seen-ids.txt / acked.offset / results.jsonl / queue\ survive the switch-over.
$script:NinjaDir = $PSScriptRoot
$script:Root     = Split-Path -Parent $PSScriptRoot
$script:ApiRoot  = if ($env:JTA_NT8_API) { $env:JTA_NT8_API.TrimEnd('/') } else { 'https://ict-bot.duckdns.org/api/bot/nt8' }
$script:HostName = $env:COMPUTERNAME
$script:LiveStateFile = Join-Path $script:Root 'nt8-live-state.txt'
$script:NeedsHumanFile = Join-Path $script:Root 'nt8-needs-human.txt'
$script:LiveStates = @('connected','signing_in','not_connected','needs_human','needs_code','unknown','stale')

function Write-JtaLog([string]$Log, [string]$Msg) {
  try { Add-Content -LiteralPath $Log -Value ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'), $Msg) } catch {}
}
function Get-UtcStamp { (Get-Date).ToUniversalTime().ToString('o') }

function Test-Ati([int]$TimeoutMs = 1500) {
  try {
    $c = New-Object Net.Sockets.TcpClient
    $r = $c.BeginConnect('127.0.0.1', 36973, $null, $null)
    $ok = $r.AsyncWaitHandle.WaitOne($TimeoutMs); $up = $ok -and $c.Connected; $c.Close(); return $up
  } catch { return $false }
}

# The bridge token: user env var JTA_NT8_BRIDGE_TOKEN (the operator set it once). Never logged.
function Get-BridgeToken {
  $t = [Environment]::GetEnvironmentVariable('JTA_NT8_BRIDGE_TOKEN', 'User')
  if (-not $t) { $t = $env:JTA_NT8_BRIDGE_TOKEN }
  return $t
}

function Get-NT8Process { Get-Process NinjaTrader -ErrorAction SilentlyContinue | Select-Object -First 1 }

# NT8 user folder (OneDrive-redirected Documents first, then plain Documents).
function Get-NT8DocsDir {
  $cands = @()
  if (Test-Path -LiteralPath "$env:USERPROFILE\OneDrive") {
    $cands += @(Get-ChildItem -LiteralPath "$env:USERPROFILE\OneDrive" -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'NinjaTrader 8' })
    $cands += "$env:USERPROFILE\OneDrive\NinjaTrader 8"
  }
  $cands += (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'NinjaTrader 8')
  $cands += "$env:USERPROFILE\Documents\NinjaTrader 8"
  foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath (Join-Path $c 'incoming'))) { return $c } }
  foreach ($c in $cands) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
  return $null
}

# ---- live state (ensure / login write it; the bridge sends it to the VM on every poll) ------------------------------
function Set-LiveState([string]$State, [string]$Detail, [string]$Log) {
  if ($script:LiveStates -notcontains $State) { $State = 'unknown' }
  Set-Content -LiteralPath $script:LiveStateFile -Value $State
  if ($Log) { Write-JtaLog $Log ("live state: {0} {1}" -f $State, $Detail) }
}
# 'stale' when nothing refreshed the file for $MaxAgeMin (nt8-ensure runs every 15 min and rewrites it each run).
function Get-LiveState([int]$MaxAgeMin = 35) {
  try {
    $f = Get-Item -LiteralPath $script:LiveStateFile -ErrorAction Stop
    $s = (Get-Content -Raw -LiteralPath $script:LiveStateFile).Trim()
    if (((Get-Date) - $f.LastWriteTime).TotalMinutes -gt $MaxAgeMin -and $s -ne 'needs_code') { return 'stale' }
    if ($script:LiveStates -contains $s) { return $s } else { return 'unknown' }
  } catch { return 'unknown' }
}

# ---- account config (nt8-accounts.json; the allow-list) ----------------------------------------------------------------
$script:AcctCfgPath = Join-Path $script:NinjaDir 'nt8-accounts.json'
function Get-AcctCfg {
  try { $c = Get-Content -Raw -LiteralPath $script:AcctCfgPath | ConvertFrom-Json; if ($c.accounts) { return $c } } catch {}
  return ('{"accounts":{"Sim101":{}}}' | ConvertFrom-Json)   # missing/invalid config => Sim101 only (fails safe)
}
function Get-AllowedAccounts { @((Get-AcctCfg).accounts.PSObject.Properties | ForEach-Object { $_.Name }) }
# Live (real-money) accounts = allowed accounts that are not simulation accounts.
function Get-LiveAccounts { @(Get-AllowedAccounts | Where-Object { $_ -notmatch '^Sim' }) }

# ---- UI Automation helpers -----------------------------------------------------------------------------------------
function Initialize-Uia {
  if (-not ('System.Windows.Automation.AutomationElement' -as [type])) {
    try { Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes -ErrorAction Stop } catch {}   # absent off Windows (CI tests)
  }
}
Initialize-Uia
$script:A = 'System.Windows.Automation.AutomationElement' -as [type]
function New-Cond($Prop, $Val) { New-Object System.Windows.Automation.PropertyCondition($Prop, $Val) }
function Get-TopWindows { @($script:A::RootElement.FindAll('Children', [System.Windows.Automation.Condition]::TrueCondition)) }
function Get-NT8Windows([int]$NtPid) { @(Get-TopWindows | Where-Object { $_.Current.ProcessId -eq $NtPid }) }
function Find-ById($Root, [string]$Id) { $Root.FindFirst('Descendants', (New-Cond $script:A::AutomationIdProperty $Id)) }
function Find-AllByName($Root, [string]$Name) { @($Root.FindAll('Descendants', (New-Cond $script:A::NameProperty $Name))) }
function Find-AllByType($Root, $ControlType) { @($Root.FindAll('Descendants', (New-Cond $script:A::ControlTypeProperty $ControlType))) }
function Invoke-El($El) { $El.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke() }
function Get-ControlCenter {
  $p = Get-NT8Process; if (-not $p) { return $null }
  Get-NT8Windows $p.Id | Where-Object { $_.Current.AutomationId -eq 'ControlCenter' } | Select-Object -First 1
}
