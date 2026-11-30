# nt8-confirm-watch.ps1: answers NT8's "Confirm Order" dialog with Yes ONLY when the text names account Sim101 exactly.
# Any other account (e.g. Live) is left untouched, logged and flagged in .broker\nt8-confirm-other.txt. Log: .broker\nt8-confirm.log
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$log='C:\Home\Bentzi\.broker\nt8-confirm.log'
function L($m){ Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
$mtx=New-Object Threading.Mutex($false,'Global\nt8-confirm-watch'); if(-not $mtx.WaitOne(0)){ exit 0 }
$A=[Windows.Automation.AutomationElement]; $seen=@{}
L 'watcher started'
while($true){
  try{
    $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1
    if($p){
      $btn=$null
      foreach($w in ($A::RootElement.FindAll('Children',[Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ProcessId -eq $p.Id })){
        $b=$w.FindFirst('Descendants',(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,'ConfirmOrderPlacementYesButton')))
        if($b){ $btn=$b; $win=$w; break }
      }
      if($btn){
        $txt=($win.FindAll('Descendants',(New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty,[Windows.Automation.ControlType]::Text))) | % { $_.Current.Name } | ? { $_ -match 'to account' }) -join ' '
        if($txt -match '\sto account Sim101\s*$'){
          $btn.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke(); L "CONFIRMED (Sim101): $txt"
          Start-Sleep 1
        } else {
          if(-not $seen[$txt]){ $seen[$txt]=1; L "LEFT UNTOUCHED (not Sim101): $txt"; Set-Content 'C:\Home\Bentzi\.broker\nt8-confirm-other.txt' ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$txt) }
        }
      }
    }
  } catch { L "error: $($_.Exception.Message)" }
  Start-Sleep -Milliseconds 700
}
