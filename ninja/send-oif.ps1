param([Parameter(Mandatory)][string]$Line)
# Writes one OIF command DIRECTLY as incoming\oif_<ts>.txt (never rename: NT8 ignores renamed files).
$nt=(Get-ChildItem "$env:USERPROFILE\OneDrive" -Directory | % { Join-Path $_.FullName 'NinjaTrader 8' } | ? { Test-Path -LiteralPath $_ } | select -First 1)
$f=Join-Path $nt ("incoming\oif_"+(Get-Date -f yyyyMMddHHmmssfff)+".txt")
[IO.File]::WriteAllText($f,$Line+"`r`n"); "wrote oif at "+(Get-Date).ToUniversalTime().ToString('o')
