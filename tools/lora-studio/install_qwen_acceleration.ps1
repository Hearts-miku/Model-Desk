# Install only the optional, hash-pinned operators into LoRA Studio's own runtime.
$ErrorActionPreference = 'Stop'
$StudioRoot = $PSScriptRoot
$WorkspaceRoot = (Resolve-Path (Join-Path $StudioRoot '../..')).Path
$PythonExe = Join-Path $StudioRoot 'env/Scripts/python.exe'
$LibDir = Join-Path $StudioRoot 'env/Lib/site-packages'
$Marker = Join-Path $StudioRoot 'env/.installer-marker'
if (!(Test-Path $Marker) -or (Get-Content $Marker -Raw).Trim() -ne "$StudioRoot|python313") {
    throw 'Run setup_env.ps1 first; the isolated environment marker does not match.'
}
& $PythonExe -c "import platform,sys,importlib.metadata as m; assert sys.platform=='win32' and platform.machine().upper()=='ARM64'; assert sys.version_info[:2]==(3,13); expected={'torch':'2.14.0+cu134','transformers':'5.10.4','peft':'0.21.2','accelerate':'1.15.0'}; assert all(m.version(k)==v for k,v in expected.items()), 'Core versions differ; review operator compatibility before installing'"
if ($LASTEXITCODE -ne 0) { throw 'Python platform or core dependency compatibility check failed.' }
# Triton JIT needs CPython headers/import libraries absent from the embedded zip.
# Reuse only the matching local SDK files; never import packages from Xinference.
$SdkRoot = Join-Path $WorkspaceRoot 'tools/backends/xinference/env'
$SourceDll = Join-Path $SdkRoot 'python313.dll'
$TargetDll = Join-Path $StudioRoot 'env/Scripts/python313.dll'
if (!(Test-Path (Join-Path $SdkRoot 'include/Python.h')) -or
    !(Test-Path (Join-Path $SdkRoot 'libs/python313.lib')) -or
    (Get-FileHash $SourceDll).Hash -ne (Get-FileHash $TargetDll).Hash -or
    !(Select-String -LiteralPath (Join-Path $SdkRoot 'include/patchlevel.h') -Pattern '#define PY_VERSION\s+"3.13.9"' -Quiet)) {
    throw 'Matching CPython 3.13.9 ARM64 headers/import libraries not found. Supply the official matching SDK before installing.'
}
Copy-Item -LiteralPath (Join-Path $SdkRoot 'include') -Destination (Join-Path $StudioRoot 'env/Scripts') -Recurse -Force
Copy-Item -LiteralPath (Join-Path $SdkRoot 'libs') -Destination (Join-Path $StudioRoot 'env/Scripts') -Recurse -Force
$WheelDir = Join-Path $WorkspaceRoot 'cache/installers'
New-Item -ItemType Directory -Path $WheelDir -Force | Out-Null
# Explicit official artifacts avoid selecting a slow remote candidate over a local wheel.
$Wheels = @(
    @('flash_linear_attention-0.6.0-py3-none-any.whl', '3c/c1/ad271e49528b06c7032c35e6dca85592f96ef8390e6ce1b803d6b23eae0a', '6dec9735f8454523c13553622e98aff30152dde6586b4ac7d88010fbb7a06b5f'),
    @('fla_core-0.6.0-py3-none-any.whl', '23/08/a1a16725117cddded90bb11afed4b31f23d97f7f554775e66af998818ef9', 'b0708b70e0b119cd58a0a5146ea56cb175cef6ed969d8ac60267e3e077ce3ebd'),
    @('einops-0.8.2-py3-none-any.whl', '2a/09/f8d8f8f31e4483c10a906437b4ce31bdf3d6d417b73fe33f1a8b59e34228', '54058201ac7087911181bfec4af6091bb59380360f069276601256a76af08193'),
    @('triton_windows-3.9.0.post30-cp312-abi3-win_arm64.whl', '45/87/f8610ecc3e492cd36de45a7bacfa2bacdc624d36d633035329724c94ed08', '14efee65f0ae116996696fd3b22f8319002894d0772f8c6055f879fac814f0e1')
)
foreach ($Wheel in $Wheels) {
    $WheelPath = Join-Path $WheelDir $Wheel[0]
    if (!(Test-Path $WheelPath)) {
        Invoke-WebRequest -Uri ('https://files.pythonhosted.org/packages/' + $Wheel[1] + '/' + $Wheel[0]) -OutFile ($WheelPath + '.download') -TimeoutSec 180
        if ((Get-FileHash -LiteralPath ($WheelPath + '.download')).Hash -ne $Wheel[2]) { throw ('Wheel hash mismatch: ' + $Wheel[0]) }
        Move-Item -LiteralPath ($WheelPath + '.download') -Destination $WheelPath
    }
    if ((Get-FileHash -LiteralPath $WheelPath).Hash -ne $Wheel[2]) { throw ('Cached wheel hash mismatch: ' + $Wheel[0]) }
}
& (Join-Path $WorkspaceRoot 'tools/uv/uv.exe') pip install `
    --python $PythonExe --target $LibDir `
    --requirements (Join-Path $StudioRoot 'requirements-qwen-windows.lock') `
    --no-deps --require-hashes --only-binary :all: --link-mode copy `
    --no-index --find-links $WheelDir `
    --cache-dir (Join-Path $WorkspaceRoot 'cache/lora-uv') `
    --no-python-downloads
if ($LASTEXITCODE -ne 0) { throw 'Optional Qwen operator installation failed.' }
Set-Content -LiteralPath (Join-Path $StudioRoot 'env/.qwen-acceleration') -Value 'qwen_fla' -Encoding ASCII
Write-Host 'Qwen FLA packages installed. Use the operator check in LoRA Studio before training.'
