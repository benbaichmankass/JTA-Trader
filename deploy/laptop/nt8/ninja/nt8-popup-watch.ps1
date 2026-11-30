# nt8-popup-watch.ps1 (T063, unchanged behaviour; NT8-LAPTOP-SCRIPTS package): presses OK on NT8 ORDER-REJECTION error
# popups (title 'Error', text contains 'affected Order') after logging the text. Any other NT8 message box is left
# alone, logged once and flagged in <Root>\nt8-popup-other.txt. Never ticks "Don't show this message again".
# Opens no windows. Log: <Root>\nt8-popup.log. Long-running; scheduled task JTA-NT8-PopupWatch.
. (Join-Path $PSScriptRoot 'nt8-common.ps1')
$log = Join-Path $Root 'nt8-popup.log'; $other = Join-Path $Root 'nt8-popup-other.txt'
function L($m) { Write-JtaLog $log $m }
$mtx = New-Object Threading.Mutex($false, 'Global\nt8-popup-watch'); if (-not $mtx.WaitOne(0)) { exit 0 }
$seen = @{}
L 'popup watcher started'
while ($true) {
  try {
    $p = Get-NT8Process
    if ($p) {
      foreach ($w in @($A::RootElement.FindAll('Children', (New-Cond $A::AutomationIdProperty 'NTMessageBox')))) {
        if ($w.Current.ProcessId -ne $p.Id) { continue }
        $title = $w.Current.Name
        $t = Find-ById $w 'txtScrollBar'
        $txt = if ($t) { $t.Current.Name } else { '' }
        $ok = Find-ById $w 'NTMessageBoxOKButton'
        if ($title -eq 'Error' -and $txt -match 'affected Order' -and $ok) {
          Invoke-El $ok; L "DISMISSED rejection popup: $txt"; Start-Sleep -Milliseconds 400
        } else {
          $k = "$title|$txt"
          if (-not $seen[$k]) { $seen[$k] = 1; L "LEFT ALONE ($title): $txt"; Set-Content -LiteralPath $other -Value ("{0} [{1}] {2}" -f (Get-UtcStamp), $title, $txt) }
        }
      }
    }
  } catch { L "error: $($_.Exception.Message)" }
  Start-Sleep -Milliseconds 700
}
