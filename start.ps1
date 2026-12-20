param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$deskRoot = $PSScriptRoot
$pythonExe = Join-Path $deskRoot 'tools\python\python.exe'
$deskScript = Join-Path $deskRoot 'manager\app.py'
$deskUrl = 'http://127.0.0.1:8765'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Missing portable Python: tools\python\python.exe' }
$running = $false
try {
    $status = Invoke-RestMethod -Uri "$deskUrl/api/state" -TimeoutSec 3
    if ($status.root -ne $deskRoot) { throw "Port 8765 belongs to a different workspace." }
    $running = $true
} catch {
    if ($_.Exception.Message -like '*different workspace*') { throw }
}
if (-not $running) {
    $logDir = Join-Path $deskRoot 'data'
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $arguments = '"' + $deskScript + '" --root "' + $deskRoot + '"'
    $process = Start-Process -FilePath $pythonExe -ArgumentList $arguments -WorkingDirectory $deskRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir 'stdout.log') -RedirectStandardError (Join-Path $logDir 'stderr.log') -PassThru
    for ($i=0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if ($process.HasExited) { throw "Manager exited. See data\stderr.log." }
        try { $status = Invoke-RestMethod -Uri "$deskUrl/api/health" -TimeoutSec 2; if ($status.ok) { $running = $true; break } } catch {}
    }
    if (-not $running) { throw 'Manager did not become ready. See data\manager.log.' }
}
Write-Output "Model Desk: $deskUrl"
if (-not $NoBrowser) { Start-Process $deskUrl }
