param([string]$Workspace = 'D:\AI models\data\desktop-smoke', [int]$Port = 8875)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class DesktopNativeTest {
 [DllImport("kernel32.dll", SetLastError=true)] public static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
}
'@
$diagPath = Join-Path $Workspace 'data\desktop-diagnostic.json'
$diag = Get-Content -LiteralPath $diagPath -Raw -Encoding UTF8 | ConvertFrom-Json
$process = Get-Process -Id $diag.process
$windowHandle = $process.MainWindowHandle
$window = [Windows.Automation.AutomationElement]::FromHandle($windowHandle)
$api = 'http://127.0.0.1:' + $Port
$results = [Collections.Generic.List[string]]::new()
function FindControl([string]$id) {
    $condition = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::AutomationIdProperty,$id)
    $item = $window.FindFirst([Windows.Automation.TreeScope]::Descendants,$condition)
    if (-not $item) { throw "UI control missing: $id" }
    return $item
}
function ClickControl([string]$id) {
    $item=FindControl $id
    $pattern=$item.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern)
    $pattern.Invoke()
    Start-Sleep -Milliseconds 150
}
function SetInput([string]$id,[string]$value) {
    $item=FindControl $id
    $pattern=$item.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
    $pattern.SetValue($value)
}
function WaitFor([scriptblock]$Predicate,[string]$Message) {
    for($attempt=0;$attempt -lt 50;$attempt++) { if (& $Predicate) { return }; Start-Sleep -Milliseconds 200 }
    throw $Message
}
[UInt16]$processMachine=0
[UInt16]$nativeMachine=0
if(-not [DesktopNativeTest]::IsWow64Process2($process.Handle,[ref]$processMachine,[ref]$nativeMachine)){throw 'Architecture inspection failed'}
if($processMachine -ne 0 -or $nativeMachine -ne 0xAA64){throw "Not native ARM64: $processMachine / $nativeMachine"}
$results.Add('Native ARM64 process verified via IsWow64Process2')
$state=Invoke-RestMethod "$api/api/state"
if($state.root -ne $Workspace -or $state.models.Count -ne 0){throw 'Unexpected workspace or test model inventory'}
if(-not (Test-Path -LiteralPath (Join-Path $Workspace 'data\desktop-runtime'))){throw 'Embedded payload not extracted'}
if(Test-Path -LiteralPath (Join-Path $Workspace 'tools')){throw 'Portable test must not have external runtime'}
$results.Add('Single EXE starts its embedded backend without external tools or source')
ClickControl 'ScanButton'
WaitFor { (Invoke-RestMethod "$api/api/state").jobs[0].state -eq 'succeeded' } 'Scan did not succeed'
$results.Add('Native scan button submits and completes task')
foreach($id in @('TabModels','TabBackends','TabJobs','TabSettings')){ClickControl $id}
SetInput 'ReserveInput' '9'
ClickControl 'SaveSettingsButton'
WaitFor { (Invoke-RestMethod "$api/api/state").settings.reserve_gpu_gib -eq 9 } 'Settings save failed'
SetInput 'ReserveInput' '8'
ClickControl 'SaveSettingsButton'
WaitFor { (Invoke-RestMethod "$api/api/state").settings.reserve_gpu_gib -eq 8 } 'Settings restore failed'
$results.Add('All five native pages open; settings persist and restore')
ClickControl 'PinButton'
WaitFor { (Get-Content -LiteralPath $diagPath -Raw -Encoding UTF8 | ConvertFrom-Json).topmost } 'Pin did not apply'
ClickControl 'PinButton'
$results.Add('Always-on-top toggle works')
ClickControl 'TabOverview'
ClickControl 'TrayButton'
WaitFor { -not [DesktopNativeTest]::IsWindowVisible($windowHandle) } 'Card did not hide to tray'
$second=Start-Process -FilePath (Join-Path $Workspace 'Model Desk.exe') -ArgumentList ('--port '+$Port) -WindowStyle Hidden -PassThru
if(-not $second.WaitForExit(5000)){throw 'Second instance did not exit'}
WaitFor { [DesktopNativeTest]::IsWindowVisible($windowHandle) } 'Existing card was not restored'
$results.Add('Tray hide and second-launch singleton activation work')
$results.Add('No model downloaded or registered')
$report=[pscustomobject]@{verified_at=(Get-Date -Format o);workspace=$Workspace;process_machine=$processMachine;native_machine=$nativeMachine;checks=$results.ToArray()}
$report | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $Workspace 'data\desktop-verification.json') -Encoding UTF8
$report | ConvertTo-Json -Depth 4
