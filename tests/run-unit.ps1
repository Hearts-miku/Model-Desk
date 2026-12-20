$ErrorActionPreference = 'Stop'
$workspaceRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $workspaceRoot
try {
    & (Join-Path $workspaceRoot 'tools\python\python.exe') -B -m unittest discover -s (Join-Path $workspaceRoot 'manager\tests') -v
    $testExitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $testExitCode
