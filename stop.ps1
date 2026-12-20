$ErrorActionPreference = 'Stop'
$deskUrl = 'http://127.0.0.1:8765'
$state = Invoke-RestMethod -Uri "$deskUrl/api/state" -TimeoutSec 3
if ($state.root -ne $PSScriptRoot) { throw 'This server belongs to another workspace.' }
Invoke-RestMethod -Uri "$deskUrl/api/shutdown" -Method Post -Headers @{'X-Desk-Token'=$state.token} -ContentType 'application/json' -Body '{}' | Out-Null
Write-Output 'Model Desk stopped. External inference engines remain running.'
