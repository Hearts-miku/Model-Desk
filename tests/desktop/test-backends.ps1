$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$deskRoot = 'D:\AI models'
$api = 'http://127.0.0.1:8765/api/state'
$process = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq (Join-Path $deskRoot 'Model Desk.exe') } | Select-Object -First 1
if (-not $process) { throw 'Desktop is not running' }
$window = [Windows.Automation.AutomationElement]::FromHandle((Get-Process -Id $process.ProcessId).MainWindowHandle)
$tabCondition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::AutomationIdProperty, 'TabBackends')
$tab = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $tabCondition)
$tab.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
Start-Sleep -Milliseconds 400

function InvokeBackendButton([string]$Name, [string]$Label) {
    $condition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::AutomationIdProperty, ($Name+'-'+$Label))
    $button = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $condition)
    if (-not $button) { throw "Backend button missing: $Name / $Label" }
    $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}

function WaitJob([string]$Kind, [string]$Backend, [double]$After) {
    $deadline = (Get-Date).AddSeconds(150)
    while ((Get-Date) -lt $deadline) {
        $state = Invoke-RestMethod $api
        $job = $state.jobs | Where-Object { $_.kind -eq $Kind -and $_.payload.backend -eq $Backend -and $_.created -ge $After } | Select-Object -First 1
        if ($job -and $job.state -eq 'failed') { throw $job.message }
        if ($job -and $job.state -eq 'succeeded') { return $job }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for $Kind / $Backend"
}

$checks = [Collections.Generic.List[object]]::new()
foreach ($backend in @('comfyui','xinference')) {
    $name = if ($backend -eq 'comfyui') { 'ComfyUI' } else { 'Xinference' }
    $state = Invoke-RestMethod $api
    $current = $state.backends.$backend
    if (-not $current.online -or -not $current.service.managed) { throw "$name is not ready" }
    if ($current.running -or $current.pending -or $current.models.Count) { throw "$name has active workloads" }
    $ids = [Collections.Generic.HashSet[int]]::new()
    $null = $ids.Add([int]$current.service.pid)
    $processes = Get-CimInstance Win32_Process
    do {
        $added = $false
        foreach ($p in $processes) {
            if ($ids.Contains([int]$p.ParentProcessId) -and $ids.Add([int]$p.ProcessId)) { $added = $true }
        }
    } while ($added)
    InvokeBackendButton $backend 'stop'
    $stopped = WaitJob 'backend_stop' $backend ([double]$state.now - 1)
    Start-Sleep -Milliseconds 800
    foreach ($pidValue in $ids) {
        if (Get-Process -Id $pidValue -ErrorAction SilentlyContinue) { throw "Owned descendant survived: $pidValue" }
    }
    Write-Output "$name stop verified; all owned descendants exited."
    # The desktop refreshes every five seconds; allow the new Start button to render.
    Start-Sleep -Seconds 6
    $state = Invoke-RestMethod $api
    InvokeBackendButton $backend 'start'
    $started = WaitJob 'backend_start' $backend ([double]$state.now - 1)
    $state = Invoke-RestMethod $api
    if (-not $state.backends.$backend.online) { throw "$name is not online after start" }
    $checks.Add([pscustomobject]@{backend=$backend;stop_job=$stopped.id;start_job=$started.id;owned_process_count=$ids.Count;online=$true})
    Write-Output "$name start verified through the native desktop button."
}
$report = [pscustomobject]@{verified_at=(Get-Date -Format o);checks=$checks.ToArray();model_count=(Invoke-RestMethod $api).models.Count}
$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $deskRoot 'data/backend-lifecycle-verification.json') -Encoding UTF8
$report | ConvertTo-Json -Depth 6
