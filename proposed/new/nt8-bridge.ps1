# nt8-bridge.ps1: VM <-> laptop poller (Sim101 only). Pulls REQUESTs, hands them to nt8-exec via ninja\queue, posts results.jsonl lines back.
# Token: user env var JTA_NT8_BRIDGE_TOKEN (never logged). Log: .broker\nt8-bridge.log. Flags: .broker\nt8-bridge-flag.txt
$base='C:\Home\Bentzi\.broker\ninja'; $q="$base\queue"; $res="$base\results.jsonl"; $seenF="$base\seen-ids.txt"; $offF="$base\acked.offset"
$log='C:\Home\Bentzi\.broker\nt8-bridge.log'; $flag='C:\Home\Bentzi\.broker\nt8-bridge-flag.txt'
$root='https://ict-bot.duckdns.org/api/bot/nt8'; $hostn=$env:COMPUTERNAME
. 'C:\Home\Bentzi\.broker\ninja\nt8-accounts.ps1'   # allow-list + guard (config: nt8-accounts.json)
$livePend='C:\Home\Bentzi\.broker\ninja\live-pending.jsonl'   # live-account requests pulled from the VM (read by the confirm watcher)
function L($m){ Add-Content $log ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
function Ati { try { $c=New-Object Net.Sockets.TcpClient; $r=$c.BeginConnect('127.0.0.1',36973,$null,$null); $ok=$r.AsyncWaitHandle.WaitOne(1000); $up=$ok -and $c.Connected; $c.Close(); $up } catch { $false } }
$mtx=New-Object Threading.Mutex($false,'Global\nt8-bridge'); if(-not $mtx.WaitOne(0)){ exit 0 }
New-Item -ItemType Directory -Force $q | Out-Null
$tok=[Environment]::GetEnvironmentVariable('JTA_NT8_BRIDGE_TOKEN','User'); if(-not $tok){ $tok=$env:JTA_NT8_BRIDGE_TOKEN }
L 'bridge started'
$seen=@{}; if(Test-Path $seenF){ Get-Content $seenF | % { $seen[$_]=1 } }
$acked= if(Test-Path $offF){ [int](Get-Content $offF) } else { 0 }
$back=2; $lastNoTok=[datetime]::MinValue
function Post($body){ Invoke-RestMethod -Method Post -Uri "$root/results" -Headers @{'X-NT8-Bridge-Token'=$tok} -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 20 }
function ResultsFor($id){ if(Test-Path $res){ Get-Content $res | ? { $_ -match [regex]::Escape('"id":"'+$id+'"') } } }
while($true){
  try{
    if(-not $tok){ $tok=[Environment]::GetEnvironmentVariable('JTA_NT8_BRIDGE_TOKEN','User') }
    if(-not $tok){
      if(((Get-Date)-$lastNoTok).TotalMinutes -ge 10){ $lastNoTok=Get-Date; L 'RED: JTA_NT8_BRIDGE_TOKEN env var missing'; Set-Content $flag ("{0} token env var missing" -f (Get-Date).ToUniversalTime().ToString('o')) }
      Start-Sleep 60; continue
    }
    $up=Ati
    # PULL (each poll is a heartbeat)
    $ls='unknown'; try{ $ls=(Get-Content -Raw 'C:\Home\Bentzi\.broker\nt8-live-state.txt').Trim() }catch{}
    $reqs=@(); foreach($pa in (Get-AllowedAccounts)){ $r=Invoke-RestMethod -Uri "$root/requests?account=$pa&host=$hostn&live_state=$ls" -Headers @{'X-NT8-Bridge-Token'=$tok} -TimeoutSec 20; $reqs+=@($r.requests) }
    foreach($rq in $reqs){
      if(-not $rq -or -not $rq.id){ continue }
      $id=[string]$rq.id
      if($seen[$id]){ continue }
      Add-Content $seenF $id; $seen[$id]=1          # durable BEFORE handing over
      $acct= if($rq.account){ [string]$rq.account } else { 'Sim101' }
      $act=([string]$rq.action).ToUpper()
      $why=Test-RequestAllowed $rq $acct
      if($why){
        Add-Content $res (@{t=(Get-Date).ToUniversalTime().ToString('o');id=$id;event='REFUSED';reason=$why} | ConvertTo-Json -Compress); L "refused $id $why"; continue
      }
      if($acct -ne 'Sim101'){ Add-Content $livePend (@{t=(Get-Date).ToUniversalTime().ToString('o');id=$id;account=$acct;action=$act;instrument=[string]$rq.instrument;side=[string]$rq.side;qty=[int]$rq.qty;type=[string]$rq.type;limit=$rq.limit;stop=$rq.stop} | ConvertTo-Json -Compress) }   # BEFORE queueing
      ($rq | ConvertTo-Json -Compress) | Set-Content -Encoding UTF8 "$q\$id.json"; L "queued $id $acct $act"
    }
    Remove-Item $flag -ErrorAction SilentlyContinue
    $back=2
    # POST unacked result lines (VM dedupes by content)
    if(Test-Path $res){
      $lines=@(Get-Content $res)
      if($lines.Count -gt $acked){
        $new=$lines[$acked..($lines.Count-1)]
        # only results for ids that came from the VM pull (seen); local/pre-bridge test ids are skipped (T059)
        $objs=@($new | % { $_ | ConvertFrom-Json } | ? { $_.id -and $seen[[string]$_.id] })
        if($objs.Count -gt 0){
          $body=@{host=$hostn;results=$objs} | ConvertTo-Json -Depth 6 -Compress
          $p=Post $body; L "posted $($objs.Count) line(s): accepted=$($p.accepted) dup=$($p.duplicate)"
        }
        $acked=$lines.Count; Set-Content $offF $acked
      }
    }
    Start-Sleep -Seconds $(if($up){ 2 } else { 15 })
  } catch {
    $code=$null; try{ $code=[int]$_.Exception.Response.StatusCode }catch{}
    if($code -in 401,503){ L "RED: HTTP $code"; Set-Content $flag ("{0} HTTP {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$code); Start-Sleep 60 }
    else { L "error (backoff ${back}s): $($_.Exception.Message)"; Start-Sleep $back; $back=[Math]::Min(60,$back*2) }
  }
}

