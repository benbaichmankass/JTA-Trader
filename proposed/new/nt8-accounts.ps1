# nt8-accounts.ps1 (dot-sourced by nt8-bridge.ps1 and nt8-exec.ps1): account allow-list (+ OPTIONAL per-account limits).
# Operator decision 2026-11-30: allow-list ONLY, no instrument/qty/type limits; sizing/risk are decided VM-side. A rule object may still
# carry instruments / max_qty / types if someone adds them later; an empty {} means no limits.
# Config: C:\Home\Bentzi\.broker\ninja\nt8-accounts.json (edit there, not in the scripts). Missing/invalid config => Sim101 only.
$script:AcctCfgPath='C:\Home\Bentzi\.broker\ninja\nt8-accounts.json'
function Get-AcctCfg {
  try { $c=Get-Content -Raw -LiteralPath $script:AcctCfgPath | ConvertFrom-Json; if($c.accounts){ return $c } } catch {}
  return ('{"accounts":{"Sim101":{}}}' | ConvertFrom-Json)
}
function Get-AllowedAccounts { @((Get-AcctCfg).accounts.PSObject.Properties | % { $_.Name }) }
# Returns $null when the request is allowed, else the refusal reason (callers log + post REFUSED).
function Test-RequestAllowed($rq,$acct){
  $cfg=(Get-AcctCfg).accounts
  $rule=$cfg.PSObject.Properties | ? { $_.Name -eq $acct } | select -First 1
  if(-not $rule){ return "account '$acct' is not in the allow-list" }
  $r=$rule.Value; $act=([string]$rq.action).ToUpper()
  if($act -notin 'PLACE','CANCEL','CHANGE'){ return "unsupported action '$act'" }
  if($act -eq 'PLACE'){
    if($r.instruments -and ($r.instruments -notcontains [string]$rq.instrument)){ return "$acct guard: instrument '$($rq.instrument)' not allowed (allowed: $($r.instruments -join ', '))" }
    if($r.max_qty -and ([int]$rq.qty -gt [int]$r.max_qty -or [int]$rq.qty -lt 1)){ return "$acct guard: qty $($rq.qty) outside 1..$($r.max_qty)" }
    $t=([string]$rq.type).ToUpper()
    if($r.types -and ($r.types -notcontains $t)){ return "$acct guard: order type '$t' not allowed (allowed: $($r.types -join ', '))" }
  }
  return $null
}
