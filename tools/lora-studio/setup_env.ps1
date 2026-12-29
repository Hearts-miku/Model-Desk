<#
.SYNOPSIS
    Creates an isolated LoRA‑Studio environment using the embedded CPython 3.13.9 ARM64 runtime.

.DESCRIPTION
    The script copies only the interpreter binaries, generates a reproducible lock file, and syncs the required binary wheels into the new environment.
    It never touches the global Xinference backend; wheels may be downloaded from the approved NVIDIA and PyPI indexes, with the local cache reused, and performs no training or model loading.
#>

param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvRoot = Join-Path $ScriptRoot 'env'
$ScriptsDir = Join-Path $EnvRoot 'Scripts'
$LibDir = Join-Path $EnvRoot 'Lib\site-packages'
$SrcPython = Join-Path $ScriptRoot '..\..\tools\python'
$UvExe = Join-Path $ScriptRoot '..\..\tools\uv\uv.exe'
$Workspace = [IO.Path]::GetFullPath((Join-Path $ScriptRoot '../..'))
$CacheDir = Join-Path $Workspace 'cache/lora-uv'
$FindLinks = Join-Path $Workspace 'cache/installers'
$CudaLinks = Join-Path $Workspace 'configs/cuda-arm64.html'
$ReqIn = Join-Path $ScriptRoot 'requirements.in'
$ReqLock = Join-Path $ScriptRoot 'requirements.lock'
$RestoreQwenAcceleration = Test-Path (Join-Path $EnvRoot '.qwen-acceleration')
$LoRAConstraints = Join-Path $ScriptRoot 'loara_constraints.txt'

foreach ($required in @($UvExe, $CudaLinks, (Join-Path $SrcPython 'python.exe'), $ReqIn, $LoRAConstraints)) {
    if (!(Test-Path -LiteralPath $required -PathType Leaf)) { throw "Missing $required. Extract the full Windows ARM64 portable ZIP." }
}
& $UvExe --version
if ($LASTEXITCODE) { throw 'Cannot run uv.' }
if ($CheckOnly) { Write-Host "Prerequisites found. Cache: $CacheDir. Wheels: $FindLinks"; exit 0 }
New-Item -ItemType Directory -Force -Path $CacheDir,$FindLinks | Out-Null
# Guard: allow rerun only if installer marker matches expected version
$MarkerPath = Join-Path $EnvRoot '.installer-marker'
if (Test-Path $EnvRoot) {
    if (Test-Path $MarkerPath) {
        $marker = (Get-Content $MarkerPath -Raw -Encoding UTF8).Trim()
        if ($marker -eq "$PSScriptRoot|python313") {
            Write-Host "Existing environment matches this installer – proceeding."
        } else {
            Write-Error "Environment at $EnvRoot exists but was not created by this installer or version mismatch."
            exit 1
        }
    } else {
        Write-Error "Environment at $EnvRoot exists without installer marker – abort to avoid overwriting."
        exit 1
    }
}

# Create directories
New-Item -ItemType Directory -Path $ScriptsDir -Force | Out-Null
New-Item -ItemType Directory -Path $LibDir -Force | Out-Null

# Copy only top‑level interpreter files (binaries, .pyd, .dll, etc.)
$RuntimeFiles = @(
    'python.exe','pythonw.exe','python3.dll','python313.dll','python313.zip','python313._pth','python.cat','LICENSE.txt'
)
# Include all .pyd and .dll files present in tools\python
Get-ChildItem -Path $SrcPython -File | Where-Object { $_.Extension -in '.pyd','.dll' } | ForEach-Object { $RuntimeFiles += $_.Name }

foreach ($file in $RuntimeFiles) {
    $src = Join-Path $SrcPython $file
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination $ScriptsDir -Force
    }
}

# Write minimal python313._pth (ASCII, no BOM)
$pthPath = Join-Path $ScriptsDir 'python313._pth'
@('python313.zip','.', '../Lib/site-packages') | Set-Content -Path $pthPath -Encoding ASCII

# Keep incomplete installations retryable in this dedicated environment.
Set-Content -LiteralPath $MarkerPath -Value "$PSScriptRoot|python313" -Encoding UTF8
# Compile lock file with uv (using the dedicated interpreter)
& $UvExe pip compile $ReqIn `
    --output-file $ReqLock `
    --find-links $CudaLinks `
    --index-url https://pypi.org/simple `
    --python (Join-Path $ScriptsDir 'python.exe') `
    --constraint $LoRAConstraints `
    --generate-hashes `
    --only-binary :all: `
    --find-links $FindLinks `
    --cache-dir $CacheDir `
    --no-python-downloads `
    --no-build-isolation

if ($LASTEXITCODE -ne 0) {
    Write-Error "uv pip compile failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

# Sync packages into the isolated environment
& $UvExe pip sync $ReqLock `
    --python (Join-Path $ScriptsDir 'python.exe') `
    -t $LibDir `
    --require-hashes `
    --link-mode copy `
    --find-links $CudaLinks `
    --index-url https://pypi.org/simple `
    --find-links $FindLinks `
    --cache-dir $CacheDir `
    --no-python-downloads `
    --constraint $LoRAConstraints `
    --only-binary :all:

if ($LASTEXITCODE -ne 0) {
    Write-Error "uv pip sync failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host "✅ Isolated LoRA‑Studio environment created at $EnvRoot"
# pip sync removes packages outside the base lock; restore an explicitly installed profile.
if ($RestoreQwenAcceleration) {
    & (Join-Path $ScriptRoot 'install_qwen_acceleration.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Failed to restore the optional Qwen acceleration profile.' }
}
