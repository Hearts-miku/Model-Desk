param([string]$Workspace = 'D:\AI models', [int]$Port = 8765)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$api = 'http://127.0.0.1:' + $Port
$state = Invoke-RestMethod "$api/api/state"
if ([version]$state.version -lt [version]'0.4.0' -or $state.models.Count -ne 1) { throw 'Expected suite-aware API with one suite' }
$model = $state.models[0]
if ($model.name -ne 'Qwen-Image-2.1' -or $model.components.Count -ne 3 -or -not $model.complete) { throw 'Unexpected suite components' }
$exe = Join-Path $Workspace 'Model Desk.exe'
$process = Get-Process | Where-Object { $_.Path -eq $exe } | Select-Object -First 1
if (-not $process) { throw 'Desktop process missing' }
$window = [Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
function FindControl([string]$id) {
    $condition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::AutomationIdProperty,$id)
    $item = $null
    for ($attempt=0; $attempt -lt 50; $attempt++) {
        $item = $window.FindFirst([Windows.Automation.TreeScope]::Descendants,$condition)
        if ($item) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $item) { throw "UI control missing: $id" }
    return $item
}
(FindControl 'TabModels').GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
Start-Sleep -Milliseconds 500
$id = 'components-' + $model.id
(FindControl $id).GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
Start-Sleep -Seconds 6
$expanded = (FindControl $id).GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Current.ExpandCollapseState
if ($expanded -ne [Windows.Automation.ExpandCollapseState]::Expanded) { throw 'Expansion lost after refresh' }
$condition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,[Windows.Automation.ControlType]::Text)
$labels = @($window.FindAll([Windows.Automation.TreeScope]::Descendants,$condition) | ForEach-Object { $_.Current.Name })
foreach ($component in $model.components) { if ($labels -notcontains $component.name) { throw "Missing component label: $($component.name)" } }
$report = [pscustomobject]@{
    verified_at = (Get-Date -Format o)
    version = $state.version
    executable = $exe
    executable_sha256 = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    models = $state.models.Count
    name = $model.name
    components = $model.components.Count
    bytes = $model.bytes
    summary = (FindControl 'ModelSummary').Current.Name
    expanded_after_refresh = [string]$expanded
    files = @($model.components | Select-Object role,name,path,bytes,missing)
}
$report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $Workspace 'data/model-suite-verification.json') -Encoding UTF8
$report | ConvertTo-Json -Depth 5
