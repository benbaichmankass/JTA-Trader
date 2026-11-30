# One-shot post-open proof on Sim101: place far-from-market limit, read WORKING/ACCEPTED, cancel, read CANCELLED. Results: results.jsonl (ids R1, R1c)
$q='C:\Home\Bentzi\.broker\ninja\queue'
'{"id":"R1","action":"PLACE","account":"Sim101","instrument":"MES 12-26","side":"BUY","qty":1,"type":"LIMIT","limit":4000,"tif":"DAY"}' | Set-Content "$q\R1.json" -Encoding ASCII
Start-Sleep 75
'{"id":"R1c","action":"CANCEL","orderid":"R1"}' | Set-Content "$q\R1c.json" -Encoding ASCII
'retest queued '+(Get-Date).ToUniversalTime().ToString('o') | Add-Content C:\Home\Bentzi\.broker\nt8-retest.log
