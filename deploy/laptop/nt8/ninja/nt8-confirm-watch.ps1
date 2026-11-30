# nt8-confirm-watch.ps1 - answers NT8's "Confirm Order" dialog (NT8-LAPTOP-SCRIPTS). Long-running; task JTA-NT8-ConfirmWatch.
#  * Sim accounts in the allow-list (Sim101): Yes, as before.
#  * A LIVE account in the allow-list (1753042): Yes ONLY when the dialog matches a PLACE request the bridge pulled from
#    the VM in the last 24 h (live-pending.jsonl: account, instrument, side, qty, and price for priced orders); each
#    request confirms at most one dialog. On the FIRST matched live dialog it also ticks "Disable order confirmation"
#    (operator-approved 2026-11-30), so later orders raise no dialog at all; marker <Root>\nt8-confirm-disabled.txt.
#  * Anything else: left untouched, logged once, flagged in <Root>\nt8-confirm-other.txt.
# Opens no windows. Log: <Root>\nt8-confirm.log
. (Join-Path $PSScriptRoot 'nt8-common.ps1')
$log = Join-Path $Root 'nt8-confirm.log'; $other = Join-Path $Root 'nt8-confirm-other.txt'
$livePend = Join-Path $NinjaDir 'live-pending.jsonl'; $disabledMarker = Join-Path $Root 'nt8-confirm-disabled.txt'
function L($m) { Write-JtaLog $log $m }
$mtx = New-Object Threading.Mutex($false, 'Global\nt8-confirm-watch'); if (-not $mtx.WaitOne(0)) { exit 0 }
$seen = @{}; $used = @{}
L 'watcher started'

function Get-PendingLive([string]$acct) {
  $out = @()
  try {
    $out = @(Get-Content -LiteralPath $livePend -ErrorAction Stop | ForEach-Object { try { $_ | ConvertFrom-Json } catch { $null } } | Where-Object {
        $_ -and $_.action -eq 'PLACE' -and [string]$_.account -eq $acct -and -not $used[[string]$_.id] -and
        ((Get-Date).ToUniversalTime() - [datetime]$_.t).TotalHours -lt 24 })
  } catch {}
  return $out
}

function Test-DialogMatch([string]$txt, $pr) {
  $side = if ([string]$pr.side -match 'SELL') { 'sell' } else { 'buy' }
  if ($txt -inotmatch [regex]::Escape([string]$pr.instrument)) { return $false }
  if ($txt -inotmatch "\b$side\b") { return $false }
  if ($txt -notmatch "\b$([int]$pr.qty)\b") { return $false }
  $type = ([string]$pr.type).ToUpper()
  if ($type -eq 'MARKET') { return $true }           # a market order has no price in its dialog to compare
  $px = if ($pr.limit -and [double]$pr.limit -ne 0) { [double]$pr.limit } else { [double]$pr.stop }
  if ($px -eq 0) { return $false }
  $inv = [Globalization.CultureInfo]::InvariantCulture
  foreach ($fmt in '0.00', '0.0', '0', '0.000', '0.0000', '#,##0.00', '#,##0.0', '#,##0') {
    $s = $px.ToString($fmt, $inv)
    if ([double]::Parse($s, [Globalization.NumberStyles]::Number, $inv) -ne $px) { continue }   # a format that rounds the price never matches
    if ($txt -match ('(?<![\d.,])' + [regex]::Escape($s) + '(?![\d]|[.,]\d)')) { return $true }
  }
  return $false
}

function Disable-ConfirmationOnce($win) {
  if (Test-Path -LiteralPath $disabledMarker) { return }
  $cb = Find-AllByType $win ([System.Windows.Automation.ControlType]::CheckBox) | Where-Object { $_.Current.Name -match '(?i)disable.*confirm|confirm.*disable|do not (show|confirm)' } | Select-Object -First 1
  if (-not $cb) { L 'no "Disable order confirmation" checkbox found in the dialog; will try on the next one'; return }
  try {
    $tp = $cb.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
    if ($tp.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::On) { $tp.Toggle() }
    Set-Content -LiteralPath $disabledMarker -Value ("{0} ticked '{1}'" -f (Get-UtcStamp), $cb.Current.Name)
    L "ticked '$($cb.Current.Name)' (operator-approved: NT8 stops asking for order confirmation on every account)"
  } catch { L "could not tick the confirmation checkbox: $($_.Exception.Message)" }
}

while ($true) {
  try {
    $p = Get-NT8Process
    if ($p) {
      $btn = $null; $win = $null
      foreach ($w in (Get-NT8Windows $p.Id)) {
        $b = Find-ById $w 'ConfirmOrderPlacementYesButton'
        if ($b) { $btn = $b; $win = $w; break }
      }
      if ($btn) {
        $txt = (@(Find-AllByType $win ([System.Windows.Automation.ControlType]::Text) | ForEach-Object { $_.Current.Name } | Where-Object { $_ -match 'to account' }) -join ' ')
        $acct = if ($txt -match '\sto account (\S+)\s*$') { $Matches[1] } else { '' }
        $allowed = Get-AllowedAccounts; $liveAccts = Get-LiveAccounts
        if ($acct -and ($liveAccts -contains $acct)) {
          $hit = $null
          foreach ($pr in (Get-PendingLive $acct)) { if (Test-DialogMatch $txt $pr) { $hit = $pr; break } }
          if ($hit) {
            $used[[string]$hit.id] = 1
            Disable-ConfirmationOnce $win
            Invoke-El $btn; L "CONFIRMED ($acct, matches VM request $($hit.id)): $txt"; Start-Sleep 1
          } elseif (-not $seen[$txt]) {
            $seen[$txt] = 1; L "LIVE DIALOG NOT MATCHED, left untouched: $txt"
            Set-Content -LiteralPath $other -Value ("{0} LIVE confirm without a matching VM request: {1}" -f (Get-UtcStamp), $txt)
          }
        } elseif ($acct -and ($allowed -contains $acct) -and $acct -match '^Sim') {
          Invoke-El $btn; L "CONFIRMED ($acct): $txt"; Start-Sleep 1
        } elseif (-not $seen[$txt]) {
          $seen[$txt] = 1; L "LEFT UNTOUCHED (account '$acct' not allowed): $txt"
          Set-Content -LiteralPath $other -Value ("{0} {1}" -f (Get-UtcStamp), $txt)
        }
      }
    }
  } catch { L "error: $($_.Exception.Message)" }
  Start-Sleep -Milliseconds 700
}
