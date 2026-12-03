# nt8-exec.ps1 - local NT8 order executor (NT8-LAPTOP-SCRIPTS). Long-running; scheduled task JTA-NT8-Exec.
# Watches ninja\queue\*.json, re-checks the allow-list, writes OIF files into NT8's incoming\, reads outgoing\ state back
# and appends JSON lines to ninja\results.jsonl (the bridge posts them). Anything wrong -> <Root>\nt8-exec-attention.txt.
# Request: {"id","action":"PLACE|CANCEL|CHANGE","account","instrument","side":"BUY|SELL","qty",
#           "type":"LIMIT|MARKET|STOPMARKET|STOPLIMIT","limit","stop","tif","oco","orderid"}   (CANCEL needs only id/orderid)
# NT8 OIF order types are exactly MARKET, LIMIT, STOPMARKET, STOPLIMIT. A plain "STOP" (older VM requests) is mapped to
# STOPMARKET here: NT8 silently drops an OIF line with "STOP" (no state file), which left the 2026-12-03 06:51Z live
# round trip on 1753042 with no stop at the venue.
# Open orders being read back are persisted to ninja\open-orders.json, so a restart (install, crash) keeps reporting
# their FILLED/CANCELLED instead of losing them.
. (Join-Path $PSScriptRoot 'nt8-common.ps1')
. (Join-Path $PSScriptRoot 'nt8-accounts.ps1')
$q = Join-Path $NinjaDir 'queue'; $done = Join-Path $q 'done'; $res = Join-Path $NinjaDir 'results.jsonl'
$openF = Join-Path $NinjaDir 'open-orders.json'
$log = Join-Path $Root 'nt8-exec.log'; $att = Join-Path $Root 'nt8-exec-attention.txt'
New-Item -ItemType Directory -Force $q, $done | Out-Null
function L($m) { Write-JtaLog $log $m }
function Res($o) { $o.t = (Get-UtcStamp); Add-Content -LiteralPath $res ($o | ConvertTo-Json -Compress) }
function Attn($m) { L "ATTENTION: $m"; Write-JtaLog $att $m }
$mtx = New-Object Threading.Mutex($false, 'Global\nt8-exec'); if (-not $mtx.WaitOne(0)) { exit 0 }
$nt = Get-NT8DocsDir
function SendOif($line) { $f = Join-Path $nt ("incoming\oif_" + (Get-Date -f yyyyMMddHHmmssfff) + ".txt"); [IO.File]::WriteAllText($f, $line + "`r`n"); L "OIF written: $line" }
function RejectDetail($oid) {
  try {
    $lf = Get-ChildItem -LiteralPath "$nt\log" -Filter 'log.*.en.txt' | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not $lf) { return $null }
    $ls = @(Get-Content -LiteralPath $lf.FullName -Tail 200); $i = -1
    for ($n = $ls.Count - 1; $n -ge 0; $n--) { if ($ls[$n] -match "OIF, '[^']*;$([regex]::Escape($oid));;' processing") { $i = $n; break } }
    $seg = if ($i -ge 0) { $ls[$i..($ls.Count - 1)] } else { $ls }
    $m = $seg | Where-Object { $_ -match "New state='Rejected'" -and $_ -match "Native error='([^']+)'" } | Select-Object -First 1
    if ($m) { [void]($m -match "Native error='([^']+)'"); return ("NT8: " + $Matches[1]) }
    $m2 = $seg | Where-Object { $_ -match 'Rejected|rejected' } | Select-Object -First 1; if ($m2) { return ("NT8 log: " + $m2) }
  } catch {}
  return $null
}
function State($acct, $oid) { $f = Join-Path $nt "outgoing\${acct}_$oid.txt"; if (Test-Path -LiteralPath $f) { (Get-Content -LiteralPath $f -Raw).Trim() } else { $null } }
function Save-Open {
  $o = @{}; foreach ($k in @($open.Keys)) { $v = $open[$k]; $o[$k] = @{ acct = $v.acct; oid = $v.oid; act = $v.act; last = $v.last; t0 = $v.t0.ToUniversalTime().ToString('o') } }
  try { ($o | ConvertTo-Json -Depth 4 -Compress) | Set-Content -LiteralPath $openF } catch { L "could not save open-orders.json: $($_.Exception.Message)" }
}
$open = @{}
try {
  if (Test-Path -LiteralPath $openF) {
    $j = Get-Content -Raw -LiteralPath $openF | ConvertFrom-Json
    foreach ($p in $j.PSObject.Properties) { $v = $p.Value; $open[$p.Name] = @{ acct = [string]$v.acct; oid = [string]$v.oid; act = [string]$v.act; last = [string]$v.last; t0 = ([datetime]$v.t0).ToLocalTime() } }
  }
} catch { L "open-orders.json unreadable, starting empty: $($_.Exception.Message)" }
L "executor started (NT8 dir: $nt; $($open.Count) open order(s) restored)"
while ($true) {
  if (-not $nt) { $nt = Get-NT8DocsDir; if (-not $nt) { Attn 'NinjaTrader 8 user folder not found'; Start-Sleep 30; continue } }
  $changed = $false
  foreach ($rq in (Get-ChildItem -LiteralPath $q -Filter *.json -File -ErrorAction SilentlyContinue | Sort-Object Name)) {
    try {
      $j = Get-Content -LiteralPath $rq.FullName -Raw | ConvertFrom-Json
      $id = [string]$j.id; $oid = if ($j.orderid) { [string]$j.orderid } else { $id }
      $acct = if ($j.account) { [string]$j.account } else { 'Sim101' }
      $bad = Test-RequestAllowed $j $acct
      if ($bad) { Attn "request ${id} refused: $bad"; Res @{ id = $id; event = 'REFUSED'; reason = $bad }; Move-Item -LiteralPath $rq.FullName -Destination (Join-Path $done $rq.Name) -Force; continue }
      if (-not (Test-Ati)) { Attn "request ${id} waiting: ATI 36973 not listening (nt8-ensure restores it)"; continue }
      $act = ([string]$j.action).ToUpper()
      switch ($act) {
        'PLACE' { $ot = ([string]$j.type).ToUpper(); if ($ot -eq 'STOP') { $ot = 'STOPMARKET' }
                  $line = "PLACE;$acct;$($j.instrument);$(([string]$j.side).ToUpper());$($j.qty);$ot;$($j.limit);$($j.stop);$(if($j.tif){$j.tif}else{'DAY'});$($j.oco);$oid;;" }
        'CANCEL' { $line = "CANCEL;;;;;;;;;;$oid;;" }
        'CHANGE' { $line = "CHANGE;;;;$($j.qty);;$($j.limit);$($j.stop);;;$oid;;" }
        default { throw "unknown action '$act'" }
      }
      SendOif $line; Res @{ id = $id; event = 'SENT'; oif = $line }
      $open[$id] = @{ acct = $acct; oid = $oid; act = $act; last = ''; t0 = (Get-Date) }; $changed = $true
      Move-Item -LiteralPath $rq.FullName -Destination (Join-Path $done $rq.Name) -Force
    } catch { Attn "request $($rq.Name) error: $($_.Exception.Message)"; Res @{ id = $rq.BaseName; event = 'ERROR'; reason = $_.Exception.Message }; Move-Item -LiteralPath $rq.FullName -Destination (Join-Path $done "$($rq.Name).err") -Force }
  }
  # read-back pass (PLACE tracked up to 24 h so a later FILLED/CANCELLED is seen; CANCEL/CHANGE 60 s)
  foreach ($k in @($open.Keys)) {
    $o = $open[$k]; $s = State $o.acct $o.oid
    if ($s -and $s -ne $o.last) {
      $o.last = $s; $changed = $true; $p = $s -split ';'; $ev = @{ id = $k; event = 'STATE'; state = $p[0]; filled = $p[1]; avg = $p[2] }
      if ($p[0] -match 'REJECTED') { Start-Sleep -Milliseconds 800; $d = RejectDetail $o.oid; if ($d) { $ev.detail = $d } }
      Res $ev; L "state ${k}: $s"
      if ($p[0] -match 'FILLED|CANCELLED|REJECTED') { $open.Remove($k); continue }
    }
    $age = ((Get-Date) - $o.t0).TotalSeconds
    if (-not $o.last -and $age -gt 60) { Attn "request ${k}: no state file after 60s (dialog? connection?)"; Res @{ id = $k; event = 'NO_STATE' }; $open.Remove($k); $changed = $true }
    elseif ($o.act -ne 'PLACE' -and $age -gt 60) { $open.Remove($k); $changed = $true }
    elseif ($age -gt 86400) { $open.Remove($k); $changed = $true }
  }
  if ($changed) { Save-Open }
  # positions snapshot on demand: queue\positions.req
  if (Test-Path -LiteralPath "$q\positions.req") {
    Remove-Item -LiteralPath "$q\positions.req" -Force; $o = @{ event = 'POSITIONS' }
    Get-ChildItem -LiteralPath "$nt\outgoing" -File | Where-Object { $_.Name -match 'position' } | ForEach-Object { $o[$_.Name] = (Get-Content -LiteralPath $_.FullName -Raw).Trim() }; Res $o
  }
  Start-Sleep -Milliseconds 700
}
