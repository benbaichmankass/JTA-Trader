# nt8-bridge-stub.ps1: LOCAL STUB of the bot connection (Sim101 only). Same JSON shape as the executor queue.
# Intake:  .broker\ninja\stub\in\*.json  -> validated (account must be Sim101) -> .broker\ninja\queue\
# Report:  new lines of results.jsonl    -> .broker\ninja\stub\out\results-<n>.jsonl (stands in for the VM report-back)
# Replace the two marked spots with the real VM source/target once the manager supplies them.
$base='C:\Home\Bentzi\.broker\ninja'; $in="$base\stub\in"; $out="$base\stub\out"; $q="$base\queue"; $res="$base\results.jsonl"
$log='C:\Home\Bentzi\.broker\nt8-bridge.log'; $pos="$base\stub\report.pos"
New-Item -ItemType Directory -Force $in,$out,"$in\rejected" | Out-Null
function L($m){ Add-Content $log ("{0} {1}" -f (Get-Date).ToUniversalTime().ToString('o'),$m) }
$mtx=New-Object Threading.Mutex($false,'Global\nt8-bridge'); if(-not $mtx.WaitOne(0)){ exit 0 }
L 'bridge stub started'
$sent= if(Test-Path $pos){ [int](Get-Content $pos) } else { 0 }
while($true){
  # INTAKE (replace: pull from VM source)
  foreach($f in (Get-ChildItem $in -Filter *.json -File -ErrorAction SilentlyContinue)){
    try{
      $j=Get-Content $f.FullName -Raw | ConvertFrom-Json
      if(-not $j.id -or ([string]$j.action).ToUpper() -notin 'PLACE','CANCEL','CHANGE'){ throw 'bad request shape' }
      if($j.account -and [string]$j.account -ne 'Sim101'){ throw "account '$($j.account)' is not Sim101" }
      Move-Item $f.FullName "$q\$($f.Name)" -Force; L "intake ok: $($j.id) $($j.action)"
    } catch { L "intake REJECTED $($f.Name): $($_.Exception.Message)"; Move-Item $f.FullName "$in\rejected\$($f.Name)" -Force }
  }
  # REPORT-BACK (replace: post to VM target)
  if(Test-Path $res){
    $lines=@(Get-Content $res)
    if($lines.Count -gt $sent){
      $new=$lines[$sent..($lines.Count-1)]
      Set-Content "$out\results-$($lines.Count).jsonl" $new; $sent=$lines.Count; Set-Content $pos $sent; L "reported $($new.Count) result line(s)"
    }
  }
  Start-Sleep 2
}
