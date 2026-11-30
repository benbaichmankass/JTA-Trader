# nt8-accounts.ps1 - dot-sourced by nt8-bridge.ps1 and nt8-exec.ps1 (after nt8-common.ps1): the request allow-list.
# Operator decision 2026-11-30 (row NT8-UNATTENDED-EXECUTION): "All actions are allowed under my standing mandate, no
# unrequited gates!" -> account allow-list ONLY; no instrument/qty/type limits; MARKET allowed; sizing stays with the VM
# RiskManager. A rule object MAY carry instruments / max_qty / types if someone adds them later; {} means no limits.
# Config: nt8-accounts.json next to this file. Missing/invalid config => Sim101 only.

# Returns $null when the request is allowed, else the refusal reason (callers log it and post REFUSED).
function Test-RequestAllowed($rq, [string]$acct) {
  $cfg = (Get-AcctCfg).accounts
  $rule = $cfg.PSObject.Properties | Where-Object { $_.Name -eq $acct } | Select-Object -First 1
  if (-not $rule) { return "account '$acct' is not in the allow-list" }
  $r = $rule.Value; $act = ([string]$rq.action).ToUpper()
  if ($act -notin 'PLACE', 'CANCEL', 'CHANGE') { return "unsupported action '$act'" }
  if ($act -eq 'PLACE') {
    if ($r.instruments -and ($r.instruments -notcontains [string]$rq.instrument)) { return "$acct guard: instrument '$($rq.instrument)' not allowed" }
    if ($r.max_qty -and ([int]$rq.qty -gt [int]$r.max_qty -or [int]$rq.qty -lt 1)) { return "$acct guard: qty $($rq.qty) outside 1..$($r.max_qty)" }
    $t = ([string]$rq.type).ToUpper()
    if ($r.types -and ($r.types -notcontains $t)) { return "$acct guard: order type '$t' not allowed" }
  }
  return $null
}
