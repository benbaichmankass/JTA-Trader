# nt8-login.ps1 - dot-sourced by nt8-ensure.ps1 (after nt8-common.ps1). Answers NinjaTrader / Google sign-in prompts with
# no person present (operator 2026-11-30: "All of those should be scripts, including a script for logging in").
#
# PASSWORD: read from %USERPROFILE%\.jta\nt8-cred.xml (Import-Clixml; DPAPI-encrypted to this Windows user on this PC),
#   created ONCE by the operator (README step 1). Typed with UIA ValuePattern (SendKeys fallback). Never logged, echoed,
#   written to disk or committed; the plain-text copy is dropped right after typing. At most 2 password submissions per
#   hour (a wrong password must not lock the account): the third becomes needs_human.
# CODE (2FA / e-mail / authenticator): sets live_state=needs_code (the VM alerts the operator), polls
#   GET /api/bot/nt8/code?host=<this PC>&live_state=needs_code every 5 s (the VM hands a relayed code out ONCE, only
#   while this host is needs_code, 3-minute TTL), types it, submits, verifies the prompt moved on, drops the code.
# Anything else it cannot answer -> needs_human + nt8-needs-human.txt, window left open, nothing typed.
#
# Result of Invoke-NT8LoginStep: 'none' (no sign-in fields here) | 'submitted' | 'needs_code' | 'needs_human'.

$script:CredPath = Join-Path $env:USERPROFILE '.jta\nt8-cred.xml'
$script:PwAttemptsFile = Join-Path $script:Root 'nt8-login-attempts.txt'
$script:MaxPwPerHour = 2

function Get-SignInEdits($win) {
  @(Find-AllByType $win ([System.Windows.Automation.ControlType]::Edit) | Where-Object {
      $n = $_.Current.Name
      $_.Current.IsEnabled -and -not $_.Current.IsOffscreen -and ($n -notmatch 'Address and search bar|address bar|Search')
    })
}

function Get-WindowText($win) {
  (@(Find-AllByType $win ([System.Windows.Automation.ControlType]::Text) | ForEach-Object { $_.Current.Name }) -join ' ')
}

# Classify the sign-in fields of one window: @{ user; password; code; edits; text }
function Get-LoginFields($win) {
  $edits = Get-SignInEdits $win
  $text = Get-WindowText $win
  $pw = $edits | Where-Object { $_.Current.IsPassword -or $_.Current.Name -match 'password' } | Select-Object -First 1
  $code = $edits | Where-Object { -not $_.Current.IsPassword -and $_.Current.Name -match 'code|verif|2-step|one.time|otp|digit|authenticat|\bpin\b' } | Select-Object -First 1
  if (-not $code -and -not $pw -and $edits.Count -eq 1 -and $text -match '(?i)verification code|2-step|enter (the )?code|authenticator|one-time') { $code = $edits[0] }
  $user = $edits | Where-Object { $_ -ne $pw -and $_ -ne $code -and $_.Current.Name -match 'email|e-mail|user|phone|login|account' } | Select-Object -First 1
  return @{ user = $user; password = $pw; code = $code; edits = $edits; text = $text }
}

function Set-FieldValue($el, [string]$value) {
  try {
    $vp = $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
    $vp.SetValue($value); return $true
  } catch {
    try {
      Add-Type -AssemblyName System.Windows.Forms
      $el.SetFocus(); Start-Sleep -Milliseconds 200
      $esc = ($value.ToCharArray() | ForEach-Object { if ('+^%~(){}[]'.Contains([string]$_)) { '{' + $_ + '}' } else { [string]$_ } }) -join ''
      [System.Windows.Forms.SendKeys]::SendWait($esc); $esc = $null; return $true
    } catch { return $false }
  }
}

function Invoke-Submit($win) {
  $b = Find-AllByType $win ([System.Windows.Automation.ControlType]::Button) | Where-Object { $_.Current.IsEnabled -and $_.Current.Name -match '^(Next|Sign in|Log ?in|Verify|Submit|Continue|Done|Connect|OK)$' } | Select-Object -First 1
  if ($b) { Invoke-El $b; return $b.Current.Name }
  try { Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('{ENTER}'); return 'ENTER' } catch { return $null }
}

function Set-NeedsHuman([string]$why, [string]$Log) {
  Set-Content -LiteralPath $script:NeedsHumanFile -Value ("{0} SIGN-IN NEEDED: {1}" -f (Get-UtcStamp), $why)
  Set-LiveState 'needs_human' $why $Log
}

function Test-PasswordBudget {
  $now = Get-Date; $recent = @()
  if (Test-Path -LiteralPath $script:PwAttemptsFile) { $recent = @(Get-Content -LiteralPath $script:PwAttemptsFile | Where-Object { try { ($now - [datetime]$_).TotalMinutes -lt 60 } catch { $false } }) }
  return @{ ok = ($recent.Count -lt $script:MaxPwPerHour); recent = $recent }
}

function Invoke-PasswordStep($win, $f, [string]$Log) {
  if (-not (Test-Path -LiteralPath $script:CredPath)) { Set-NeedsHuman "password prompt in '$($win.Current.Name)' but no credential file ($script:CredPath); see README step 1" $Log; return 'needs_human' }
  $b = Test-PasswordBudget
  if (-not $b.ok) { Set-NeedsHuman "password asked again after $($script:MaxPwPerHour) submissions in the last hour (wrong password? locked?); not retrying" $Log; return 'needs_human' }
  $cred = $null; $pw = $null
  try {
    $cred = Import-Clixml -LiteralPath $script:CredPath
    if ($f.user -and -not (Get-FieldText $f.user)) { [void](Set-FieldValue $f.user $cred.UserName); Write-JtaLog $Log "login: typed the user name into '$($f.user.Current.Name)'" }
    $pw = $cred.GetNetworkCredential().Password
    if (-not (Set-FieldValue $f.password $pw)) { Set-NeedsHuman "could not type into the password field of '$($win.Current.Name)'" $Log; return 'needs_human' }
  } catch {
    Set-NeedsHuman "credential file unreadable ($($_.Exception.GetType().Name)); recreate it (README step 1)" $Log; return 'needs_human'
  } finally { $pw = $null; $cred = $null; [GC]::Collect() }
  Set-Content -LiteralPath $script:PwAttemptsFile -Value (@($b.recent) + (Get-Date).ToString('o'))
  $s = Invoke-Submit $win
  Write-JtaLog $Log "login: typed the password into '$($f.password.Current.Name)' and pressed $s"   # never the value
  Start-Sleep 6
  return 'submitted'
}

# Google's "choose an account" page asks for an e-mail only: answer it from the credential file's user name.
function Invoke-UserStep($win, $f, [string]$Log) {
  if (-not (Test-Path -LiteralPath $script:CredPath)) { Set-NeedsHuman "user-name prompt in '$($win.Current.Name)' but no credential file; see README step 1" $Log; return 'needs_human' }
  try { $cred = Import-Clixml -LiteralPath $script:CredPath; [void](Set-FieldValue $f.user $cred.UserName) } catch { Set-NeedsHuman 'credential file unreadable; recreate it (README step 1)' $Log; return 'needs_human' } finally { $cred = $null }
  $s = Invoke-Submit $win; Write-JtaLog $Log "login: typed the user name and pressed $s"; Start-Sleep 5
  return 'submitted'
}

function Get-FieldText($el) { try { return $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } catch { return '' } }

# Waits up to $WaitMin for the operator's code (Telegram /nt8code or the SPA), types it, verifies.
function Invoke-CodeStep($win, $f, [string]$Log, [int]$WaitMin = 8) {
  $tok = Get-BridgeToken
  if (-not $tok) { Set-NeedsHuman 'code prompt, but JTA_NT8_BRIDGE_TOKEN is not set so the code cannot be fetched' $Log; return 'needs_human' }
  Set-LiveState 'needs_code' "code prompt in '$($win.Current.Name)'" $Log
  Set-Content -LiteralPath $script:NeedsHumanFile -Value ("{0} CODE NEEDED: send it with /nt8code <code> (prompt: {1})" -f (Get-UtcStamp), $win.Current.Name)
  $until = (Get-Date).AddMinutes($WaitMin)
  while ((Get-Date) -lt $until) {
    $code = $null
    try {
      $r = Invoke-RestMethod -Uri "$ApiRoot/code?host=$([uri]::EscapeDataString($HostName))&live_state=needs_code" -Headers @{ 'X-NT8-Bridge-Token' = $tok } -TimeoutSec 15
      $code = [string]$r.code
    } catch { Write-JtaLog $Log "login: code poll failed: $($_.Exception.Message)" }
    if ($code) {
      $f2 = Get-LoginFields $win; $field = if ($f2.code) { $f2.code } else { $f.code }
      $ok = Set-FieldValue $field $code
      $code = $null; $r = $null; [GC]::Collect()
      if (-not $ok) { Set-NeedsHuman "could not type the relayed code into '$($win.Current.Name)'" $Log; return 'needs_human' }
      $s = Invoke-Submit $win
      Write-JtaLog $Log "login: typed the relayed code and pressed $s"   # never the value
      Start-Sleep 8
      $after = $null; try { $after = Get-LoginFields $win } catch {}
      if (-not $after -or -not $after.code) {
        Remove-Item -LiteralPath $script:NeedsHumanFile -ErrorAction SilentlyContinue
        Set-LiveState 'signing_in' 'code accepted (prompt moved on)' $Log; return 'submitted'
      }
      Write-JtaLog $Log 'login: the code prompt is still there (wrong/expired code?); waiting for another code'
    }
    Start-Sleep 5
  }
  Write-JtaLog $Log "login: no code arrived in $WaitMin min; prompt left open, state stays needs_code (next nt8-ensure run keeps waiting)"
  return 'needs_code'
}

# One pass over a sign-in window. Never types anything it did not classify.
function Invoke-NT8LoginStep($win, [string]$Log) {
  $f = Get-LoginFields $win
  if ($f.edits.Count -eq 0) { return 'none' }
  if ($f.password) { return (Invoke-PasswordStep $win $f $Log) }
  if ($f.code) { return (Invoke-CodeStep $win $f $Log) }
  if ($f.user -and -not (Get-FieldText $f.user)) { return (Invoke-UserStep $win $f $Log) }
  $names = ($f.edits | ForEach-Object { $_.Current.Name } | Where-Object { $_ }) -join ', '
  Set-NeedsHuman "'$($win.Current.Name)' asks for fields the login script does not know: $names" $Log
  return 'needs_human'
}
