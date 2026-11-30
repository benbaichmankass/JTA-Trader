param([string]$Cmd,[int]$WaitMs=1500)
$c=New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1',36973)
$s=$c.GetStream(); $b=[Text.Encoding]::ASCII.GetBytes($Cmd+"`n")
$t0=Get-Date; $s.Write($b,0,$b.Length); $s.Flush()
$buf=New-Object byte[] 4096; $out=''
$end=(Get-Date).AddMilliseconds($WaitMs)
while((Get-Date) -lt $end){ if($s.DataAvailable){ $n=$s.Read($buf,0,4096); $out+=[Text.Encoding]::ASCII.GetString($buf,0,$n) } else { Start-Sleep -Milliseconds 50 } }
$c.Close()
"sent=[$Cmd] at $($t0.ToUniversalTime().ToString('o')) reply=[$($out.Trim())]"
