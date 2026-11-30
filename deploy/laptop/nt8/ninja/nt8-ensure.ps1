# nt8-ensure.ps1 - keeps NinjaTrader 8 up, signed in, and connected to Simulation AND Live (NT8-LAPTOP-SCRIPTS).
# Scheduled task JTA-NT8-Ensure: at logon + every 15 min (limit 14 min). User level, no elevation. Mutex-guarded.
#  1. NT8 not running -> start it.
#  2. Startup sign-in until ATI 36973 listens: OK on NT8 message boxes; Google chooser -> click the saved account;
#     Continue/Allow; Welcome window -> "Sign in with Google" then Simulation/Continue; password / code / e-mail prompts
#     -> nt8-login.ps1 (NT8's own login form from the DPAPI credential file; codes relayed from the VM; a Google
#     credential page is never filled -> needs_human).
#  3. Live: when account 1753042 is not in the Control Center, click Connections > Live (at most every 10 min, 30 after needs_human,
#     unless a sign-in is in flight), answer the sign-in the same way, and wait up to 3 min for 1753042 to appear.
#  4. Write nt8-live-state.txt every run: connected | signing_in | not_connected | needs_human | needs_code.
# It opens only the Connections menu and collapses it again (finally). It never closes NT8's own sign-in windows: a
# prompt it cannot answer is left open for a person, with nt8-needs-human.txt saying what it asks for.
# UNTESTED until the first supervised run: the Live menu path, the 1753042 Control Center detection, Live-connect 2FA.
. (Join-Path $PSScriptRoot 'nt8-common.ps1')
. (Join-Path $PSScriptRoot 'nt8-login.ps1')
$log = Join-Path $Root 'nt8-ensure.log'
function L($m) { Write-JtaLog $log $m }
$liveTry = Join-Path $Root 'nt8-live-lastclick.txt'
$liveAcct = @(Get-LiveAccounts) | Select-Object -First 1
if (-not $liveAcct) { $liveAcct = '1753042' }

function Test-LiveConnected {
  $cc = Get-ControlCenter; if (-not $cc) { return $false }
  return [bool](Find-AllByName $cc $liveAcct | Select-Object -First 1)
}

# A Google / NinjaTrader sign-in window (any process: the WebView2 host may not be NinjaTrader.exe).
# Also any NinjaTrader window holding a password field (NT8's own login / Dashboard login, whatever its title).
function Get-SignInWindow([int]$NtPid) {
  $w = Get-TopWindows | Where-Object {
    $n = $_.Current.Name
    ($n -match 'Google Accounts|Sign in|Verify|Log ?In|Login|2-Step|Verification') -and ($_.Current.ProcessId -eq $NtPid -or $n -match 'Google')
  } | Select-Object -First 1
  if ($w) { return $w }
  Get-NT8Windows $NtPid | Where-Object {
    $_.Current.AutomationId -ne 'ControlCenter' -and (@(Find-AllByType $_ ([System.Windows.Automation.ControlType]::Edit) | Where-Object { $_.Current.IsPassword }).Count -gt 0)
  } | Select-Object -First 1
}

# One pass over a sign-in window: chooser click / Continue / login step. Returns the login result or 'clicked' / 'none'.
function Step-SignIn($g) {
  $all = @($g.FindAll('Descendants', [System.Windows.Automation.Condition]::TrueCondition))
  $hasEdits = (Get-SignInEdits $g).Count -gt 0
  if (-not $hasEdits) {
    $acct = $all | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Hyperlink -and $_.Current.Name -match '@' } | Select-Object -First 1
    if ($acct) { Invoke-El $acct; L 'clicked the saved Google account in the chooser'; Start-Sleep 6; return 'clicked' }
    $cont = $all | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and $_.Current.Name -match '^(Continue|Allow)$' } | Select-Object -First 1
    if ($cont) { Invoke-El $cont; L "clicked $($cont.Current.Name) on the sign-in page"; Start-Sleep 5; return 'clicked' }
    return 'none'
  }
  return (Invoke-NT8LoginStep $g $log)
}

function Invoke-LiveMenu($cc) {
  $menu = Find-ById $cc 'ControlCenterMenuItemConnections'
  try {
    if ($menu) { try { $menu.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand(); Start-Sleep 1 } catch {} }
    $live = Find-AllByName $cc 'Live' | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::MenuItem } | Select-Object -First 1
    if (-not $live) { $live = Find-AllByName $script:A::RootElement 'Live' | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::MenuItem -and $_.Current.ProcessId -eq $cc.Current.ProcessId } | Select-Object -First 1 }
    if ($live) { Invoke-El $live; L 'clicked Connections > Live'; return $true }
    # some builds show Live / Playback / Simulation as buttons on an NT8 window instead of menu items
    $p = Get-NT8Process
    foreach ($w in (Get-NT8Windows $p.Id)) {
      $b = Find-ById $w 'btnLive'
      if (-not $b) { $b = Find-AllByName $w 'Live' | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button } | Select-Object -First 1 }
      if ($b) { Invoke-El $b; L "clicked the Live button on '$($w.Current.Name)'"; return $true }
    }
    return $false
  } finally {
    if ($menu) { try { $menu.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Collapse() } catch {} }
  }
}

function Ensure-Live {
  if (Test-LiveConnected) {
    Set-LiveState 'connected' "$liveAcct visible in Control Center" $log
    Remove-Item -LiteralPath $NeedsHumanFile -ErrorAction SilentlyContinue; return
  }
  $p = Get-NT8Process; if (-not $p) { Set-LiveState 'not_connected' 'NT8 not running' $log; return }
  $cur = Get-LiveState
  $g = Get-SignInWindow $p.Id
  $inFlight = $g -or ($cur -in 'signing_in', 'needs_code')
  $retryMin = if ($cur -eq 'needs_human') { 30 } else { 10 }   # a prompt only a person can answer: retry less often
  if (-not $inFlight -and (Test-Path -LiteralPath $liveTry) -and ((Get-Date) - (Get-Item -LiteralPath $liveTry).LastWriteTime).TotalMinutes -lt $retryMin) {
    if ($cur -notin 'needs_human') { Set-LiveState 'not_connected' 'waiting for the 10-min Live retry' $log } else { Set-LiveState $cur 'unchanged' $log }
    return
  }
  if (-not $g) {
    $cc = Get-ControlCenter; if (-not $cc) { Set-LiveState 'not_connected' 'Control Center not found' $log; return }
    Set-Content -LiteralPath $liveTry -Value (Get-UtcStamp)
    Set-LiveState 'signing_in' 'clicking Connections > Live' $log
    if (-not (Invoke-LiveMenu $cc)) { Set-NeedsHuman 'Live connection menu item / button not found in NinjaTrader' $log; return }
  }
  $until = (Get-Date).AddMinutes(3)
  while ((Get-Date) -lt $until) {
    Start-Sleep 5
    if (Test-LiveConnected) { Set-LiveState 'connected' "$liveAcct visible in Control Center" $log; Remove-Item -LiteralPath $NeedsHumanFile -ErrorAction SilentlyContinue; return }
    $g = Get-SignInWindow $p.Id
    if ($g) {
      $r = Step-SignIn $g
      if ($r -in 'needs_human', 'needs_code') { return }   # state already written by the login step
      if ($r -eq 'submitted') { $until = (Get-Date).AddMinutes(3) }
    }
  }
  Set-LiveState 'not_connected' 'timeout waiting for the live connection' $log
}

$mtx = New-Object Threading.Mutex($false, 'Global\nt8-ensure'); if (-not $mtx.WaitOne(0)) { L 'another run active, exit'; exit 0 }
try {
  if (Test-Ati) { Ensure-Live; L ("OK: ATI 36973 listening (live state: {0})" -f (Get-LiveState)); exit 0 }
  $p = Get-NT8Process
  if (-not $p) {
    L 'NT8 not running: launching'; Set-LiveState 'not_connected' 'NT8 starting' $log
    $exe = 'C:\Program Files\NinjaTrader 8\bin\NinjaTrader.exe'
    if (-not (Test-Path -LiteralPath $exe)) { $exe = 'C:\Program Files (x86)\NinjaTrader 8\bin\NinjaTrader.exe' }
    Start-Process $exe; Start-Sleep 20; $p = Get-NT8Process
  }
  if (-not $p) { L 'FAIL: NT8 did not start'; Set-NeedsHuman 'NinjaTrader did not start' $log; exit 1 }
  $ntpid = $p.Id; L "NT8 pid $ntpid"
  $deadline = (Get-Date).AddMinutes(10)
  while ((Get-Date) -lt $deadline) {
    if (Test-Ati) { L 'DONE: ATI 36973 listening'; Ensure-Live; exit 0 }
    foreach ($w in (Get-NT8Windows $ntpid)) { $ok = Find-ById $w 'NTMessageBoxOKButton'; if ($ok) { L "clicked OK on NT8 message box '$($w.Current.Name)'"; Invoke-El $ok; Start-Sleep 2 } }
    $g = Get-SignInWindow $ntpid
    if ($g) {
      $r = Step-SignIn $g
      if ($r -eq 'needs_human') { exit 2 }
      if ($r -ne 'none') { continue }
    }
    foreach ($w in (Get-NT8Windows $ntpid)) {
      $sim = Find-ById $w 'btnSimulation'
      if ($sim) { Invoke-El $sim; L 'clicked Simulation/Continue'; Start-Sleep 15; continue }
      $login = Find-ById $w 'btnLogin'
      if ($login -and -not $g) {
        $btns = Find-AllByType $w ([System.Windows.Automation.ControlType]::Button)
        $gb = $btns | Where-Object { -not $_.Current.Name -and -not $_.Current.AutomationId -and $_.Current.BoundingRectangle.Width -gt 100 } | Select-Object -First 1
        if ($gb) { Invoke-El $gb; L 'clicked Sign in with Google'; Start-Sleep 8 }
      }
    }
    Start-Sleep 3
  }
  L 'FAIL: timeout, ATI not listening'; Set-LiveState 'not_connected' 'NT8 sign-in timed out (ATI not listening)' $log; exit 1
} finally { $mtx.ReleaseMutex() }
