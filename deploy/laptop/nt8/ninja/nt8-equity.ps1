# nt8-equity.ps1 - dot-sourced by nt8-bridge.ps1 / nt8-ensure.ps1 (after nt8-common.ps1).
# Reads an account's balances from NinjaTrader 8 so the bridge can post them to the VM with its heartbeat
# (operator 2026-11-30: "wants the equity pulled"). Three sources, first that yields a number wins:
#   1. 'addon' <NT8 user dir>\jta-equity\<account>_<CashValue|NetLiquidation|BuyingPower>.txt, written every 30 s by the
#              JtaEquityWriter NinjaScript AddOn from NT8's own Account.Get(AccountItem.*) (NT8-VM-BALANCE-READER);
#   2. 'file'  NT8 outgoing\ files of the same names, if this NT8 writes them;
#   3. 'grid'  the Control Center "Accounts" grid row for the account (UI Automation; reads headers to find columns).
# A file older than $EquityFileMaxAgeS is ignored (NT8 closed or the account disconnected), so the VM sees the report
# go stale and refuses that account per trade instead of sizing off an old number.
# A value that cannot be read is $null (sent as nothing; the VM stores NULL, never 0). Read-only: the only UI change is
# selecting the Accounts tab when the grid is not realized, and the previously selected tab is re-selected after.
# UNTESTED against a live NT8 grid (written from NT8's documented column names); a miss yields nulls, never a wrong number.

function ConvertTo-Money([string]$s) {
  if (-not $s) { return $null }
  $t = $s.Trim(); $neg = $false
  if ($t -match '^\((.*)\)$') { $neg = $true; $t = $Matches[1] }
  $t = $t -replace '[^0-9\.\-]', ''
  if (-not $t -or $t -eq '-' -or $t -eq '.') { return $null }
  $v = 0.0
  if (-not [double]::TryParse($t, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$v)) { return $null }
  if ($neg) { $v = -$v }
  return $v
}

$script:EquityFileMaxAgeS = 180

function Get-EquityFromFiles([string]$acct, [string]$sub = 'outgoing', [string]$source = 'file', [string]$dir = $null) {
  if (-not $dir) { $nt = Get-NT8DocsDir; if (-not $nt) { return $null }; $dir = Join-Path $nt $sub }
  $out = @{ cash = $null; net_liq = $null; buying_power = $null; source = $source }
  $map = @{ cash = 'Cash ?Value'; net_liq = 'Net ?Liquidation'; buying_power = 'Buying ?Power' }
  $cut = (Get-Date).AddSeconds(-$script:EquityFileMaxAgeS)
  $files = @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "$acct*" -and $_.Extension -eq '.txt' -and $_.LastWriteTime -ge $cut })
  foreach ($k in @($map.Keys)) {
    $f = $files | Where-Object { $_.BaseName -match ("^{0}[_ ]?{1}" -f [regex]::Escape($acct), $map[$k]) } | Select-Object -First 1
    if ($f) { $out[$k] = ConvertTo-Money ((Get-Content -Raw -LiteralPath $f.FullName) -split ';')[0] }
  }
  if ($null -eq $out.cash -and $null -eq $out.net_liq -and $null -eq $out.buying_power) { return $null }
  return $out
}

function Find-AccountRow($cc, [string]$acct) {
  foreach ($el in (Find-AllByName $cc $acct)) {
    $w = [System.Windows.Automation.TreeWalker]::ControlViewWalker; $cur = $el
    for ($i = 0; $i -lt 4 -and $cur; $i++) {
      if ($cur.Current.ControlType -eq [System.Windows.Automation.ControlType]::DataItem) { return $cur }
      $cur = $w.GetParent($cur)
    }
  }
  return $null
}

function Get-CellText($cell) {
  $n = $cell.Current.Name
  if ($n) { return $n }
  $t = $cell.FindFirst('Descendants', (New-Cond $script:A::ControlTypeProperty ([System.Windows.Automation.ControlType]::Text)))
  if ($t) { return $t.Current.Name }
  return $null
}

function Get-EquityFromGrid([string]$acct) {
  $cc = Get-ControlCenter; if (-not $cc) { return $null }
  $row = Find-AccountRow $cc $acct
  $restore = $null
  if (-not $row) {
    $tab = Find-AllByName $cc 'Accounts' | Where-Object { $_.Current.ControlType -eq [System.Windows.Automation.ControlType]::TabItem } | Select-Object -First 1
    if ($tab) {
      $restore = Find-AllByType $cc ([System.Windows.Automation.ControlType]::TabItem) | Where-Object {
        try { $_.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected } catch { $false } } | Select-Object -First 1
      try { $tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); Start-Sleep -Milliseconds 600 } catch {}
      $row = Find-AccountRow $cc $acct
    }
  }
  try {
    if (-not $row) { return $null }
    $w = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $grid = $w.GetParent($row)
    while ($grid -and $grid.Current.ControlType -ne [System.Windows.Automation.ControlType]::DataGrid -and $grid.Current.ControlType -ne [System.Windows.Automation.ControlType]::Table) { $grid = $w.GetParent($grid) }
    if (-not $grid) { return $null }
    $headers = @(Find-AllByType $grid ([System.Windows.Automation.ControlType]::HeaderItem) | ForEach-Object { $_.Current.Name })
    $cells = @($row.FindAll('Children', [System.Windows.Automation.Condition]::TrueCondition))
    if ($headers.Count -eq 0 -or $cells.Count -eq 0) { return $null }
    $out = @{ cash = $null; net_liq = $null; buying_power = $null; source = 'grid' }
    $want = @{ cash = '^Cash value$'; net_liq = '^Net liquidation$'; buying_power = '^Buying power$' }
    foreach ($k in @($want.Keys)) {
      $ix = -1; for ($i = 0; $i -lt $headers.Count; $i++) { if ($headers[$i] -match $want[$k]) { $ix = $i; break } }
      if ($ix -ge 0 -and $ix -lt $cells.Count) { $out[$k] = ConvertTo-Money (Get-CellText $cells[$ix]) }
    }
    if ($null -eq $out.cash -and $null -eq $out.net_liq -and $null -eq $out.buying_power) { return $null }
    return $out
  } finally {
    if ($restore) { try { $restore.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select() } catch {} }
  }
}

# @{cash; net_liq; buying_power; source} or $null when nothing could be read.
function Get-NT8AccountValues([string]$acct) {
  try { $v = Get-EquityFromFiles $acct 'jta-equity' 'addon'; if ($v) { return $v } } catch {}
  try { $v = Get-EquityFromFiles $acct; if ($v) { return $v } } catch {}
  try { $v = Get-EquityFromGrid $acct; if ($v) { return $v } } catch {}
  return $null
}

# Query-string fragment for the bridge poll ('' when unread). Invariant culture so a comma decimal never reaches the VM.
function Get-EquityQuery($vals) {
  if (-not $vals) { return '' }
  $parts = @()
  foreach ($k in 'cash', 'net_liq', 'buying_power') {
    if ($null -ne $vals[$k]) { $parts += ('{0}={1}' -f $k, ([double]$vals[$k]).ToString('0.##', [Globalization.CultureInfo]::InvariantCulture)) }
  }
  if ($parts.Count -eq 0) { return '' }
  $parts += ('equity_source={0}' -f [uri]::EscapeDataString([string]$vals.source))
  return '&' + ($parts -join '&')
}
