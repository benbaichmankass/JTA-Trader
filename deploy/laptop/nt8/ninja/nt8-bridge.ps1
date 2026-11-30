# nt8-bridge.ps1 - VM <-> laptop poller (NT8-LAPTOP-SCRIPTS). Long-running; scheduled task JTA-NT8-Bridge.
# Pulls REQUESTs for every allowed account (nt8-accounts.json), refuses+logs anything outside the allow-list, writes
# live-account PLACE requests to live-pending.jsonl BEFORE queueing (the confirm watcher matches dialogs against it),
# hands requests to nt8-exec via ninja\queue, and posts results.jsonl lines back. Every poll is a heartbeat that carries
# live_state (nt8-live-state.txt) and, once a minute, each account's cash / net liquidation / buying power.
# Also holds the PC awake (SetThreadExecutionState) while it runs, on top of the installer's power plan.
# Token: user env var JTA_NT8_BRIDGE_TOKEN (never logged). Log: <Root>\nt8-bridge.log. Flag: <Root>\nt8-bridge-flag.txt
. (Join-Path $PSScriptRoot 'nt8-common.ps1')
. (Join-Path $PSScriptRoot 'nt8-accounts.ps1')
. (Join-Path $PSScriptRoot 'nt8-equity.ps1')
$q = Join-Path $NinjaDir 'queue'; $res = Join-Path $NinjaDir 'results.jsonl'; $seenF = Join-Path $NinjaDir 'seen-ids.txt'
$offF = Join-Path $NinjaDir 'acked.offset'; $livePend = Join-Path $NinjaDir 'live-pending.jsonl'
$log = Join-Path $Root 'nt8-bridge.log'; $flag = Join-Path $Root 'nt8-bridge-flag.txt'
function L($m) { Write-JtaLog $log $m }

$mtx = New-Object Threading.Mutex($false, 'Global\nt8-bridge'); if (-not $mtx.WaitOne(0)) { exit 0 }
New-Item -ItemType Directory -Force $q | Out-Null

# keep-awake: ES_CONTINUOUS | ES_SYSTEM_REQUIRED for as long as this process lives (no elevation needed)
try {
  Add-Type -Namespace Jta -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);' -ErrorAction Stop
  [void][Jta.Power]::SetThreadExecutionState([uint32]2147483649)
} catch { L "keep-awake call failed: $($_.Exception.Message)" }

$tok = Get-BridgeToken
L 'bridge started'
$seen = @{}; if (Test-Path -LiteralPath $seenF) { Get-Content -LiteralPath $seenF | ForEach-Object { $seen[$_] = 1 } }
$acked = if (Test-Path -LiteralPath $offF) { [int](Get-Content -LiteralPath $offF) } else { 0 }
$back = 2; $lastNoTok = [datetime]::MinValue; $lastEq = [datetime]::MinValue; $eq = @{}; $lastTrim = Get-Date
function Post($body) { Invoke-RestMethod -Method Post -Uri "$ApiRoot/results" -Headers @{ 'X-NT8-Bridge-Token' = $tok } -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 20 }

# live-pending.jsonl only needs the last 24 h (the confirm watcher's window); trim lines older than 48 h hourly.
function Trim-LivePending {
  if (-not (Test-Path -LiteralPath $livePend)) { return }
  $keep = @(Get-Content -LiteralPath $livePend | Where-Object { try { ((Get-Date).ToUniversalTime() - [datetime](($_ | ConvertFrom-Json).t)).TotalHours -lt 48 } catch { $false } })
  Set-Content -LiteralPath $livePend -Value $keep
}

while ($true) {
  try {
    if (-not $tok) { $tok = Get-BridgeToken }
    if (-not $tok) {
      if (((Get-Date) - $lastNoTok).TotalMinutes -ge 10) { $lastNoTok = Get-Date; L 'RED: JTA_NT8_BRIDGE_TOKEN env var missing'; Set-Content $flag ("{0} token env var missing" -f (Get-UtcStamp)) }
      Start-Sleep 60; continue
    }
    $up = Test-Ati 1000
    $accounts = Get-AllowedAccounts
    if (((Get-Date) - $lastEq).TotalSeconds -ge 60) {
      $lastEq = Get-Date; $eq = @{}
      if (Get-NT8Process) { foreach ($a in $accounts) { $eq[$a] = Get-NT8AccountValues $a } }
    }
    # PULL (each poll is the heartbeat: host + live_state + equity when read)
    $ls = Get-LiveState
    $reqs = @()
    foreach ($pa in $accounts) {
      $uri = "$ApiRoot/requests?account=$([uri]::EscapeDataString($pa))&host=$([uri]::EscapeDataString($HostName))&live_state=$ls" + (Get-EquityQuery $eq[$pa])
      $r = Invoke-RestMethod -Uri $uri -Headers @{ 'X-NT8-Bridge-Token' = $tok } -TimeoutSec 20
      $reqs += @($r.requests)
    }
    foreach ($rq in $reqs) {
      if (-not $rq -or -not $rq.id) { continue }
      $id = [string]$rq.id
      if ($seen[$id]) { continue }
      Add-Content -LiteralPath $seenF $id; $seen[$id] = 1          # durable BEFORE handing over (at-least-once from the VM)
      $acct = if ($rq.account) { [string]$rq.account } else { 'Sim101' }
      $act = ([string]$rq.action).ToUpper()
      $why = Test-RequestAllowed $rq $acct
      if ($why) {
        Add-Content -LiteralPath $res (@{ t = (Get-UtcStamp); id = $id; event = 'REFUSED'; reason = $why } | ConvertTo-Json -Compress); L "refused $id $why"; continue
      }
      if ((Get-LiveAccounts) -contains $acct) {   # BEFORE queueing: the confirm watcher presses Yes only for these
        Add-Content -LiteralPath $livePend (@{ t = (Get-UtcStamp); id = $id; account = $acct; action = $act; instrument = [string]$rq.instrument; side = [string]$rq.side; qty = [int]$rq.qty; type = [string]$rq.type; limit = $rq.limit; stop = $rq.stop } | ConvertTo-Json -Compress)
      }
      ($rq | ConvertTo-Json -Compress) | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $q "$id.json"); L "queued $id $acct $act"
    }
    Remove-Item $flag -ErrorAction SilentlyContinue
    $back = 2
    # POST unacked result lines (the VM dedupes by content)
    if (Test-Path -LiteralPath $res) {
      $lines = @(Get-Content -LiteralPath $res)
      if ($lines.Count -gt $acked) {
        $new = $lines[$acked..($lines.Count - 1)]
        # only results for ids that came from the VM pull (seen); local test ids are skipped (T059)
        $objs = @($new | ForEach-Object { try { $_ | ConvertFrom-Json } catch { $null } } | Where-Object { $_ -and $_.id -and $seen[[string]$_.id] })
        if ($objs.Count -gt 0) {
          $body = @{ host = $HostName; results = $objs } | ConvertTo-Json -Depth 6 -Compress
          $p = Post $body; L "posted $($objs.Count) line(s): accepted=$($p.accepted) dup=$($p.duplicate)"
        }
        $acked = $lines.Count; Set-Content -LiteralPath $offF $acked
      }
    }
    if (((Get-Date) - $lastTrim).TotalMinutes -ge 60) { $lastTrim = Get-Date; Trim-LivePending }
    Start-Sleep -Seconds $(if ($up) { 2 } else { 15 })
  } catch {
    $code = $null; try { $code = [int]$_.Exception.Response.StatusCode } catch {}
    if ($code -in 401, 503) { L "RED: HTTP $code"; Set-Content $flag ("{0} HTTP {1}" -f (Get-UtcStamp), $code); Start-Sleep 60 }
    else { L "error (backoff ${back}s): $($_.Exception.Message)"; Start-Sleep $back; $back = [Math]::Min(60, $back * 2) }
  }
}
