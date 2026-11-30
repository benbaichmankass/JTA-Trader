# nt8-popup-watch.ps1 (T063): auto-dismisses NT8 ORDER-REJECTION error popups (title 'Error', text contains 'affected Order') by pressing OK,
# after logging the text. Any other NT8 message box is left alone, logged once and flagged in .broker\nt8-popup-other.txt.
# Never ticks "Don't show this message again". Log: .broker\nt8-popup.log. Mutex-guarded; run by scheduled task JTA-NT8-PopupWatch.
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$log='C:\Home\Bentzi\.broker\nt8-popup.log'
function L($m){ Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
$mtx=New-Object Threading.Mutex($false,'Global\nt8-popup-watch'); if(-not $mtx.WaitOne(0)){ exit 0 }
$A=[Windows.Automation.AutomationElement]; $seen=@{}
L 'popup watcher started'
while($true){
  try{
    $p=Get-Process NinjaTrader -ErrorAction SilentlyContinue | select -First 1
    if($p){
      foreach($w in @($A::RootElement.FindAll('Children',(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,'NTMessageBox'))))){
        if($w.Current.ProcessId -ne $p.Id){ continue }
        $title=$w.Current.Name
        $t=$w.FindFirst('Descendants',(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,'txtScrollBar')))
        $txt= if($t){ $t.Current.Name } else { '' }
        $ok=$w.FindFirst('Descendants',(New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty,'NTMessageBoxOKButton')))
        if($title -eq 'Error' -and $txt -match 'affected Order' -and $ok){
          $ok.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke(); L "DISMISSED rejection popup: $txt"; Start-Sleep -Milliseconds 400
        } else {
          $k="$title|$txt"
          if(-not $seen[$k]){ $seen[$k]=1; L "LEFT ALONE ($title): $txt"; Set-Content 'C:\Home\Bentzi\.broker\nt8-popup-other.txt' ("{0} [{1}] {2}" -f (Get-Date).ToUniversalTime().ToString('o'),$title,$txt) }
        }
      }
    }
  } catch { L "error: $($_.Exception.Message)" }
  Start-Sleep -Milliseconds 700
}
