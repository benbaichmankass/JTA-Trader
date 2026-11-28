# Local CI on Windows: pytest collection + the guard harness, using the repo .venv.
# Usage (from anywhere):  powershell -File scripts\ci\local_ci.ps1 [-SkipCollect] [-SkipGuards]
# Extra guard args can follow via -GuardArgs, e.g. -GuardArgs '--all'.
param(
    [switch]$SkipCollect,
    [switch]$SkipGuards,
    [string[]]$GuardArgs = @()
)

$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $repo

$env:PYTHONUTF8 = "1"
$gitUsr = "C:\Program Files\Git\usr\bin"
if (Test-Path $gitUsr) { $env:PATH = "$gitUsr;$env:PATH" }

$py = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Error "missing $py - create the venv and install requirements.txt + requirements-test.txt first"
    exit 2
}

$collectRc = $null
$guardsRc = $null

if (-not $SkipCollect) {
    Write-Host "== pytest --co =="
    & $py -m pytest -q --co
    $collectRc = $LASTEXITCODE
}
if (-not $SkipGuards) {
    Write-Host "== scripts/ci/run_guards.py =="
    & $py scripts/ci/run_guards.py @GuardArgs
    $guardsRc = $LASTEXITCODE
}

Write-Host ""
Write-Host "exit codes: collect=$collectRc guards=$guardsRc"
if (($collectRc -ne $null -and $collectRc -ne 0) -or ($guardsRc -ne $null -and $guardsRc -ne 0)) { exit 1 }
exit 0
