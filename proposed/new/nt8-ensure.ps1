# nt8-ensure.ps1: if NT8 is not up/signed in/ATI listening, launch it and sign in (Google chooser -> Simulation/Continue).
# User-level, no elevation. Never touches the Live mode card. Logs to C:\Home\Bentzi\.broker\nt8-ensure.log
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$log='C:\Home\Bentzi\.broker\nt8-ensure.log'
function L($m){ Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
function Ati { try { $c=New-Object Net.Sockets.TcpClient; $r=$c.BeginConnect('127.0.0.1',36973,$null,$null); $ok=$r.AsyncWaitHandle.WaitOne(1500); $up=$ok -and $c.Connected; $c.Close(); $up } catch { $false } }
$A=[Windows.Automation.AutomationElement]
function ById($root,$id){ $root.FindFirst('Descendants',(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,$id))) }
function Inv($el){ $el.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() }
function NtWins($ntpid){ $A::RootElement.FindAll('Children',[Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ProcessId -eq $ntpid } }

# ---- Live connection (T075 proposal; UNTESTED, needs a supervised dry run) ----------------------------------------------
# State goes to nt8-live-state.txt: connected | signing_in | not_connected | needs_human   (the bridge sends it as live_state=)
# Detection: account 1753042 present in NT8's Accounts (the Control Center Accounts tab / log "Connected" line) is the signal for connected.
# Never types a credential. On a password/code/2FA prompt: leaves the window open, writes nt8-needs-human.txt, sets needs_human;
# the broker session (and the VM via live_state) report "SIGN-IN NEEDED: <what it asks>" to the manager.
$liveState='C:\Home\Bentzi\.broker\nt8-live-state.txt'; $liveTry='C:\Home\Bentzi\.broker\nt8-live-lastclick.txt'
function Set-LiveState($s,$detail){ Set-Content $liveState $s; L "live state: $s $detail" }
function Test-LiveConnected {
  $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1; if(-not $p){ return $false }
  $cc=NtWins $p.Id | ? { $_.Current.AutomationId -eq 'ControlCenter' } | select -First 1; if(-not $cc){ return $false }
  # connected when an account row named 1753042 is exposed in the Control Center Accounts grid
  [bool]($cc.FindAll('Descendants',(New-Object Windows.Automation.PropertyCondition($A::NameProperty,'1753042'))) | select -First 1)
}
function Ensure-Live {
  if(Test-LiveConnected){ Set-LiveState 'connected' ''; Remove-Item 'C:\Home\Bentzi\.broker\nt8-needs-human.txt' -ErrorAction SilentlyContinue; return }
  # retry the click at most every 10 min
  if((Test-Path $liveTry) -and ((Get-Date)-(Get-Item $liveTry).LastWriteTime).TotalMinutes -lt 10){ return }
  Set-Content $liveTry (Get-Date).ToUniversalTime().ToString('o')
  $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1; if(-not $p){ return }
  $cc=NtWins $p.Id | ? { $_.Current.AutomationId -eq 'ControlCenter' } | select -First 1; if(-not $cc){ return }
  Set-LiveState 'signing_in' 'clicking Connections > Live'
  $m=ById $cc 'ControlCenterMenuItemConnections'; if($m){ $m.GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Expand(); Start-Sleep 1 }
  $live=$cc.FindAll('Descendants',(New-Object Windows.Automation.PropertyCondition($A::NameProperty,'Live'))) | ? { $_.Current.ControlType -eq [Windows.Automation.ControlType]::MenuItem } | select -First 1
  if($live){ Inv $live } else { Set-LiveState 'needs_human' 'Live menu item not found'; return }
  $until=(Get-Date).AddMinutes(3)
  while((Get-Date) -lt $until){
    Start-Sleep 5
    if(Test-LiveConnected){ Set-LiveState 'connected' ''; return }
    # any sign-in / verification window: describe it, never type into it
    $g=$A::RootElement.FindAll('Children',[Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.Name -match 'Google Accounts|Sign in|Verify|Log In|Login' -and ($_.Current.ProcessId -eq $p.Id -or $_.Current.Name -match 'Google') } | select -First 1
    if($g){
      $asks=($g.FindAll('Descendants',(New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty,[Windows.Automation.ControlType]::Edit))) | % { $_.Current.Name } | ? { $_ }) -join ', '
      $acct=$g.FindAll('Descendants',[Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Hyperlink' -and $_.Current.Name -match '@' } | select -First 1
      if($acct -and -not $asks){ Inv $acct; L 'live: clicked Google account in chooser'; continue }   # saved-session path, no credential
      if($asks){ Set-Content 'C:\Home\Bentzi\.broker\nt8-needs-human.txt' ("{0} SIGN-IN NEEDED: {1} asks for: {2}" -f (Get-Date).ToUniversalTime().ToString('o'),$g.Current.Name,$asks); Set-LiveState 'needs_human' "asks for: $asks"; return }
    }
  }
  Set-LiveState 'not_connected' 'timeout waiting for live connection'
}

$mtx=New-Object Threading.Mutex($false,'Global\nt8-ensure'); if(-not $mtx.WaitOne(0)){ L 'another run active, exit'; exit 0 }
try {
 if(Ati){ Ensure-Live; L 'OK: ATI 36973 listening (live state: ' + (Get-Content -Raw $liveState -ErrorAction SilentlyContinue).Trim() + ')'; exit 0 }
 $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1
 if(-not $p){ L 'NT8 not running: launching'; Start-Process 'C:\Program Files\NinjaTrader 8\bin\NinjaTrader.exe'; Start-Sleep 20; $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1 }
 if(-not $p){ L 'FAIL: NT8 did not start'; exit 1 }
 $ntpid=$p.Id; L "NT8 pid $ntpid"
 $deadline=(Get-Date).AddMinutes(5); $step=''
 while((Get-Date) -lt $deadline){
  if(Ati){ L 'DONE: ATI 36973 listening'; Remove-Item 'C:\Home\Bentzi\.broker\nt8-needs-code.txt' -ErrorAction SilentlyContinue; exit 0 }
  # Warning/OneDrive dialog
  foreach($w in (NtWins $ntpid)){ $ok=ById $w 'NTMessageBoxOKButton'; if($ok){ Inv $ok; L 'clicked OK on NT8 message box'; Start-Sleep 2 } }
  # Google sign-in window (webview2)
  $g=$A::RootElement.FindAll('Children',[Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.Name -match 'Google Accounts' } | select -First 1
  if($g){
    $all=$g.FindAll('Descendants',[Windows.Automation.Condition]::TrueCondition)
    $edits=$all | ? { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit' -and $_.Current.Name -notmatch 'Address' }
    if($edits){
      $isPw=$all | ? { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit' -and $_.Current.Name -match 'password' }
      if($isPw){ L 'PASSWORD_PROMPT: stopping'; Set-Content 'C:\Home\Bentzi\.broker\nt8-needs-human.txt' ("{0} Google password prompt" -f (Get-Date).ToUniversalTime().ToString('o')); exit 2 }
      if(-not (Test-Path 'C:\Home\Bentzi\.broker\nt8-needs-code.txt')){ $ts=(Get-Date).ToUniversalTime().ToString('o'); Set-Content 'C:\Home\Bentzi\.broker\nt8-needs-code.txt' "CODE_PROMPT at $ts"; L "CODE_PROMPT appeared at $ts; prompt left open, waiting for the code to be entered" }
      Start-Sleep 5; continue
    }
    $acct=$all | ? { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Hyperlink' -and $_.Current.Name -match '@' } | select -First 1
    if($acct){ Inv $acct; L 'clicked Google account in chooser'; Start-Sleep 6; continue }
    $cont=$all | ? { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' -and $_.Current.Name -match '^(Continue|Allow)$' } | select -First 1
    if($cont){ Inv $cont; L "clicked $($cont.Current.Name) on Google page"; Start-Sleep 5; continue }
  }
  foreach($w in (NtWins $ntpid)){
    $sim=ById $w 'btnSimulation'
    if($sim){ Inv $sim; L 'clicked Simulation/Continue'; Start-Sleep 15; continue }
    $login=ById $w 'btnLogin'
    if($login -and -not $g){
      $btns=$w.FindAll('Descendants',(New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty,[Windows.Automation.ControlType]::Button)))
      $gb=$btns | ? { -not $_.Current.Name -and -not $_.Current.AutomationId -and $_.Current.BoundingRectangle.Width -gt 100 } | select -First 1
      if($gb){ Inv $gb; L 'clicked Sign in with Google'; Start-Sleep 8 }
    }
  }
  Start-Sleep 3
 }
 L 'FAIL: timeout, ATI not listening'; exit 1
} finally { $mtx.ReleaseMutex() }
