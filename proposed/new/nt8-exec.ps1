# nt8-exec.ps1: local NT8 order executor (sim only). Watches .broker\ninja\queue\*.json, writes OIF directly, reads outgoing\ state back,
# appends JSON lines to .broker\ninja\results.jsonl. Anything wrong -> .broker\nt8-exec-attention.txt. Log: .broker\nt8-exec.log
# Request file (JSON): {"id":"X1","action":"PLACE|CANCEL|CHANGE","account":"Sim101","instrument":"MES 12-26","side":"BUY|SELL","qty":1,
#   "type":"LIMIT|MARKET|STOP|STOPLIMIT","limit":0,"stop":0,"tif":"DAY","oco":"","orderid":"<defaults to id>"}  (CANCEL needs only id/orderid)
# Accounts: only those in nt8-accounts.json (Sim101 + guarded 1753042); everything else is refused and logged.
$base='C:\Home\Bentzi\.broker'; $q="$base\ninja\queue"; $done="$base\ninja\queue\done"; $res="$base\ninja\results.jsonl"
$log="$base\nt8-exec.log"; $att="$base\nt8-exec-attention.txt"
New-Item -ItemType Directory -Force $q,$done | Out-Null
function L($m){ Add-Content $log ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
function Res($o){ $o.t=(Get-Date).ToUniversalTime().ToString('o'); Add-Content $res ($o | ConvertTo-Json -Compress) }
function Attn($m){ L "ATTENTION: $m"; Add-Content $att ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
. 'C:\Home\Bentzi\.broker\ninja\nt8-accounts.ps1'   # allow-list + guard (config: nt8-accounts.json)
$mtx=New-Object Threading.Mutex($false,'Global\nt8-exec'); if(-not $mtx.WaitOne(0)){ exit 0 }
$nt=(Get-ChildItem "$env:USERPROFILE\OneDrive" -Directory | % { Join-Path $_.FullName 'NinjaTrader 8' } | ? { Test-Path -LiteralPath $_ } | select -First 1)
function Ati { try { $c=New-Object Net.Sockets.TcpClient; $r=$c.BeginConnect('127.0.0.1',36973,$null,$null); $ok=$r.AsyncWaitHandle.WaitOne(1500); $up=$ok -and $c.Connected; $c.Close(); $up } catch { $false } }
function SendOif($line){ $f=Join-Path $nt ("incoming\oif_"+(Get-Date -f yyyyMMddHHmmssfff)+".txt"); [IO.File]::WriteAllText($f,$line+"`r`n"); L "OIF written: $line" }
function RejectDetail($oid){ try{ $lf=Get-ChildItem -LiteralPath "$nt\log" -Filter 'log.*.en.txt' | sort LastWriteTime -desc | select -First 1; if(-not $lf){return $null}
  $ls=@(Get-Content -LiteralPath $lf.FullName -Tail 200); $i=-1; for($n=$ls.Count-1;$n -ge 0;$n--){ if($ls[$n] -match "OIF, '[^']*;$([regex]::Escape($oid));;' processing"){ $i=$n; break } }
  $seg= if($i -ge 0){ $ls[$i..($ls.Count-1)] } else { $ls }
  $m=$seg | ? { $_ -match "New state='Rejected'" -and $_ -match "Native error='([^']+)'" } | select -First 1
  if($m){ [void]($m -match "Native error='([^']+)'"); return ("NT8: "+$Matches[1]) }
  $m2=$seg | ? { $_ -match 'Rejected|rejected' } | select -First 1; if($m2){ return ("NT8 log: "+$m2) } } catch {}; $null }
function State($acct,$oid){ $f=Join-Path $nt "outgoing\${acct}_$oid.txt"; if(Test-Path -LiteralPath $f){ (Get-Content -LiteralPath $f -Raw).Trim() } else { $null } }
L 'executor started'
$open=@{}
while($true){
  foreach($rq in (Get-ChildItem $q -Filter *.json -File -ErrorAction SilentlyContinue | sort Name)){
    try{
      $j=Get-Content $rq.FullName -Raw | ConvertFrom-Json
      $id=[string]$j.id; $oid= if($j.orderid){ [string]$j.orderid } else { $id }
      $acct= if($j.account){ [string]$j.account } else { 'Sim101' }
      $bad=Test-RequestAllowed $j $acct
      if($bad){ Attn "request ${id} refused: $bad"; Res @{id=$id;event='REFUSED';reason=$bad}; Move-Item $rq.FullName "$done\$($rq.Name)" -Force; continue }
      if(-not (Ati)){ Attn "request ${id} waiting: ATI 36973 not listening (nt8-ensure should restore it)"; continue }
      $act=([string]$j.action).ToUpper()
      switch($act){
        'PLACE' { $line="PLACE;$acct;$($j.instrument);$(([string]$j.side).ToUpper());$($j.qty);$(([string]$j.type).ToUpper());$($j.limit);$($j.stop);$(if($j.tif){$j.tif}else{'DAY'});$($j.oco);$oid;;" }
        'CANCEL' { $line="CANCEL;;;;;;;;;;$oid;;" }
        'CHANGE' { $line="CHANGE;;;;$($j.qty);;$($j.limit);$($j.stop);;;$oid;;" }
        default { throw "unknown action '$act'" }
      }
      SendOif $line; Res @{id=$id;event='SENT';oif=$line}
      # non-blocking: track this id in $open; the read-back pass below reports every state change
      $open[$id]=@{acct=$acct;oid=$oid;act=$act;last='';t0=(Get-Date)}
      Move-Item $rq.FullName "$done\$($rq.Name)" -Force
    } catch { Attn "request $($rq.Name) error: $($_.Exception.Message)"; Res @{id=$rq.Name;event='ERROR';reason=$_.Exception.Message}; Move-Item $rq.FullName "$done\$($rq.Name).err" -Force }
  }
  # read-back pass for all open ids (PLACE tracked up to 24h so a later FILLED/CANCELLED is seen; others 60s)
  foreach($k in @($open.Keys)){
    $o=$open[$k]; $s=State $o.acct $o.oid
    if($s -and $s -ne $o.last){ $o.last=$s; $p=$s -split ';'; $ev=@{id=$k;event='STATE';state=$p[0];filled=$p[1];avg=$p[2]}; if($p[0] -match 'REJECTED'){ Start-Sleep -Milliseconds 800; $d=RejectDetail $o.oid; if($d){ $ev.detail=$d } }; Res $ev; L "state ${k}: $s"
      if($p[0] -match 'FILLED|CANCELLED|REJECTED'){ $open.Remove($k); continue } }
    $age=((Get-Date)-$o.t0).TotalSeconds
    if(-not $o.last -and $age -gt 60){ Attn "request ${k}: no state file after 60s (dialog? connection?)"; Res @{id=$k;event='NO_STATE'}; $open.Remove($k) }
    elseif($o.act -ne 'PLACE' -and $age -gt 60){ $open.Remove($k) }
    elseif($age -gt 86400){ $open.Remove($k) }
  }
  # positions snapshot on demand: queue\positions.req
  if(Test-Path "$q\positions.req"){ Remove-Item "$q\positions.req" -Force; $o=@{event='POSITIONS'}; Get-ChildItem -LiteralPath "$nt\outgoing" -File | ? { $_.Name -match 'position' -or $_.Name -notmatch '_[A-Za-z0-9]+\.txt$' } | % { $o[$_.Name]=(Get-Content -LiteralPath $_.FullName -Raw).Trim() }; Res $o }
  Start-Sleep -Milliseconds 700
}
