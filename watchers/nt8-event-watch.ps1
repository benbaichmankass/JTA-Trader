# nt8-event-watch.ps1 - READ-ONLY NT8 event watcher (T086). Observes only: never writes NT8 config, never
# clicks/kills/restarts, never touches scheduled tasks or orders. Its only writes are its own state file.
# Polls every -IntervalSec (default 45). When a T084 event is seen it prints "NT8_EVENT <TYPE> <redacted detail>"
# lines and EXITS, so a parent (the broker's background task) is woken; the broker reports it and restarts the script.
# Debounce: at most one wake per event type per -DebounceMin (default 10) minutes; repeats inside the window are dropped.
# Events: SIM_FILL, LIVE_FILL, TOKEN_POPUP, LIVE_STATE_CHANGE (DISCONNECT/RECONNECT), CODE_REQUEST, CONFIRM_ORDER, SLEEP_GAP, POWER_EVENT.
# Not observable from laptop logs: bridge live_state/equity posts (the bridge does not log successful polls).
param([string]$Root = "C:\Home\Bentzi\.broker", [int]$IntervalSec = 45, [int]$DebounceMin = 10)
$ErrorActionPreference = 'SilentlyContinue'
$stateFile = Join-Path $Root 'nt8-event-watch.state.json'
$files = @{
  results = Join-Path $Root 'ninja\results.jsonl'
  popup   = Join-Path $Root 'nt8-popup.log'
  confirm = Join-Path $Root 'nt8-confirm.log'
  ensure  = Join-Path $Root 'nt8-ensure.log'
}
function Redact([string]$s) {
  if (-not $s) { return '' }
  $s = $s -replace '(?i)(token|password|passwd|secret|code|key)\s*[:=]\s*\S+', '$1=<redacted>'
  $s = $s -replace '\b[A-Za-z0-9_\-]{32,}\b', '<redacted>'
  if ($s.Length -gt 300) { $s = $s.Substring(0, 300) }
  $s
}
function Size($p) { if (Test-Path $p) { (Get-Item $p).Length } else { 0 } }
function NewLines($key) {
  $p = $files[$key]; $len = Size $p; $off = [long]$st.off.$key
  if ($len -lt $off) { $off = 0 }                       # file rotated/truncated
  if ($len -eq $off) { return @() }
  $fs = [IO.File]::Open($p, 'Open', 'Read', 'ReadWrite')
  try { $fs.Seek($off, 'Begin') | Out-Null; $sr = New-Object IO.StreamReader($fs); $txt = $sr.ReadToEnd() } finally { $fs.Close() }
  $st.off.$key = $len
  @($txt -split "`r?`n" | Where-Object { $_ })
}
function ReadTxt($p) { if (Test-Path $p) { (Get-Content $p -Raw).Trim() } else { '' } }
function Fresh() { [pscustomobject]@{ off = [pscustomobject]@{}; last = [pscustomobject]@{}; fired = [pscustomobject]@{}; live = ''; acct = [pscustomobject]@{}; needs = ''; at = (Get-Date).ToUniversalTime().ToString('o') } }

if (Test-Path $stateFile) { $st = Get-Content $stateFile -Raw | ConvertFrom-Json } else { $st = $null }
if (-not $st -or -not $st.off) {
  $st = Fresh
  foreach ($k in $files.Keys) { $st.off | Add-Member -NotePropertyName $k -NotePropertyValue (Size $files[$k]) -Force }   # start at "now": no history replay
  $st.live = ReadTxt (Join-Path $Root 'nt8-live-state.txt')
  $st.needs = (@('nt8-needs-code.txt','nt8-needs-human.txt','nt8-confirm-other.txt') | ?{ Test-Path (Join-Path $Root $_) } | %{ (Get-Item (Join-Path $Root $_)).LastWriteTimeUtc.Ticks }) -join ','
  $st.at = (Get-Date).ToUniversalTime().ToString('o')
}
foreach ($k in $files.Keys) { if ($null -eq $st.off.$k) { $st.off | Add-Member -NotePropertyName $k -NotePropertyValue (Size $files[$k]) -Force } }
function Save() { $st | ConvertTo-Json -Depth 5 | Set-Content -Path $stateFile -Encoding UTF8 }
function Debounced($type) {
  $l = $st.last.$type
  if ($l -and (((Get-Date).ToUniversalTime() - [datetime]::Parse($l).ToUniversalTime()).TotalMinutes -lt $DebounceMin)) { return $true }
  $false
}
function Mark($type) { $st.last | Add-Member -NotePropertyName $type -NotePropertyValue ((Get-Date).ToUniversalTime().ToString('o')) -Force }

$prevTick = Get-Date
$lastPower = (Get-Date).ToUniversalTime()
while ($true) {
  $ev = New-Object System.Collections.ArrayList
  $now = Get-Date
  # sleep / lid / long-idle: a poll that arrives far later than scheduled means the machine was suspended
  if (($now - $prevTick).TotalSeconds -gt ($IntervalSec * 4)) {
    [void]$ev.Add(@('SLEEP_GAP', ("loop gap {0:n0}s, from {1:o} to {2:o}; live state now '{3}'" -f ($now - $prevTick).TotalSeconds, $prevTick.ToUniversalTime(), $now.ToUniversalTime(), (ReadTxt (Join-Path $Root 'nt8-live-state.txt')))))
  }
  $prevTick = $now
  # power events (read-only System log): resume / suspend / lid
  $pw = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-Kernel-Power','Microsoft-Windows-Power-Troubleshooter'; StartTime=$lastPower.ToLocalTime()} -MaxEvents 10 2>$null | ?{ $_.Id -in 1,42,107,506,507 }
  $lastPower = (Get-Date).ToUniversalTime()
  foreach ($e in $pw) { [void]$ev.Add(@('POWER_EVENT', ("{0:o} kernel/power event id {1}" -f $e.TimeCreated.ToUniversalTime(), $e.Id))) }
  # order results: fills
  foreach ($ln in (NewLines 'results')) {
    $o = $ln | ConvertFrom-Json
    if ($o.event -eq 'SENT' -and $o.oif -and $o.id) { $a = ($o.oif -split ';')[1]; $st.acct | Add-Member -NotePropertyName ([string]$o.id) -NotePropertyValue $a -Force }
    elseif ($o.event -eq 'STATE' -and ($o.state -match 'FILL' -or ([double]$o.filled) -gt 0)) {
      $acct = $st.acct.([string]$o.id)
      $type = if ($acct -eq '1753042') { 'LIVE_FILL' } elseif ($acct -match '^Sim') { 'SIM_FILL' } else { $null }
      if ($type) {
        $first = -not $st.fired.$type
        [void]$ev.Add(@($type, ("{0} id={1} acct={2} state={3} filled={4} avg={5} t={6}" -f $(if ($first) {'FIRST'} else {'repeat'}), $o.id, $acct, $o.state, $o.filled, $o.avg, $o.t)))
      }
    }
  }
  # popups: token expiry / logon failed
  foreach ($ln in (NewLines 'popup')) {
    if ($ln -match '(?i)token|logon failed|log on failed|expired|authenticat|invalid') { [void]$ev.Add(@('TOKEN_POPUP', (Redact $ln))) }
  }
  # order confirmations / read-back
  foreach ($ln in (NewLines 'confirm')) { [void]$ev.Add(@('CONFIRM_ORDER', (Redact $ln))) }
  # ensure log: live-state transitions are checked from the state file below; just keep the offset moving
  [void](NewLines 'ensure')
  # live state transitions
  $live = ReadTxt (Join-Path $Root 'nt8-live-state.txt')
  if ($live -ne $st.live) {
    $kind = if ($live -eq 'connected') { 'RECONNECT' } elseif ($st.live -eq 'connected') { 'DISCONNECT' } else { 'TRANSITION' }
    [void]$ev.Add(@('LIVE_STATE_CHANGE', ("{0}: '{1}' -> '{2}' at {3:o}" -f $kind, $st.live, $live, (Get-Date).ToUniversalTime())))
    $st.live = $live
  }
  # code / human-needed flag files
  $needs = (@('nt8-needs-code.txt','nt8-needs-human.txt','nt8-confirm-other.txt') | ?{ Test-Path (Join-Path $Root $_) } | %{ $n = $_; "$n=" + (Get-Item (Join-Path $Root $n)).LastWriteTimeUtc.Ticks }) -join ','
  if ($needs -ne $st.needs) {
    if ($needs) { [void]$ev.Add(@('CODE_REQUEST', ("flag file(s) changed: " + (($needs -split ',' | %{ ($_ -split '=')[0] }) -join ', ') + " (contents not read)"))) }
    $st.needs = $needs
  }
  # emit (debounced per type), then exit so the parent wakes
  $out = @()
  foreach ($e in $ev) {
    $type = $e[0]
    if (Debounced $type) { continue }
    Mark $type
    if ($type -eq 'SIM_FILL' -or $type -eq 'LIVE_FILL') { $st.fired | Add-Member -NotePropertyName $type -NotePropertyValue $true -Force }
    $out += ("NT8_EVENT {0} {1}" -f $type, $e[1])
  }
  Save
  if ($out.Count -gt 0) { $out; exit 0 }
  Start-Sleep -Seconds $IntervalSec
}
