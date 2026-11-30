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

$mtx=New-Object Threading.Mutex($false,'Global\nt8-ensure'); if(-not $mtx.WaitOne(0)){ L 'another run active, exit'; exit 0 }
try {
 if(Ati){ L 'OK: ATI 36973 listening, nothing to do'; exit 0 }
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
