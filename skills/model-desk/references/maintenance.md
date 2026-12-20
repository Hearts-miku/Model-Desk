# 排错与维护

## 从症状定位

| 症状 | 检查顺序 |
| --- | --- |
| 桌面显示“服务未连接” | 查 `data/desktop.log`、`data/manager.log`、实际端口的 `/api/health` 与 `/api/state` 中的 `root`。端口属于其他实例时，为目标工作空间指定独立端口。 |
| 扫描后找不到模型 | 确认下载已完成、最终路径与扩展名、分片和索引、路径是否为链接。检查扫描任务结果。套件缺失时对照 `manager/model_suites.py` 的准确文件名和 `configs/comfyui-model-paths.yaml`。 |
| ComfyUI 节点未列出文件或卡片无启动按钮 | 先确认该节点实际使用的目录键、格式以及重启后生效的映射，再查套件是否有 `manager/model_control.py` 的加载配方、控制节点是否部署。生成队列忙时等当前工作完成。 |
| Xinference 加载超时或报错 | 查任务阶段、后端日志、目标 UID 和真实模型列表。核对相应本机 worker、引擎、模型格式、配置预览与管理认证。管理服务负责保存工作台配置，Xinference 使用自己的认证。当前凭据仅用于绑定的本机服务。 |
| 等待资源或内存保护停止 | 核对新鲜采样、GPU 安全可用、系统可用物理内存和提交余量，以及当前模型、队列和外部应用的占用。检查上下文、KV 精度、并发、副本与批大小。分别判断各项门槛，分页文件只影响提交额度。以相同负载实测可用配置，保留工作台和后端的保护机制。 |

## 引擎和配置

- 模型启动参数通过工作台保存到 `configs/manager.json`。运行中的工作台建议使用界面或 API 保存，避免直接编辑配置。`/api/profile/preview` 校验并显示启动请求，`/api/profile/estimate` 计算预算。两者均可用于确认下一次加载的参数。
- Windows 原生 llama.cpp 的本机入口见 `tools/backends/llama.cpp/WINDOWS_NATIVE.md` 与 `configs/llamacpp-worker.json`。Worker 状态可用 `tools/backends/llama.cpp/worker.ps1 -Action status` 查看，日志在 `data/llamacpp-native/`。缓存和批大小默认值见 `configs/engine-defaults.json` 及 `configs/engine-defaults.README.md`。支持该文件的客户端在下次加载使用新值。固定关闭 mmap 的实现细节以原生启动器为准。
- vLLM 的 WSL Worker 由 Xinference 管理，具体引擎与模型组合从保存的配置和后端状态核对。`/opt/modeldesk/models/` 是以 `shared/` 为源的可重建加速缓存。首载会占用额外磁盘空间，排错时可查 `data/vllm/` 中的启动、复制与保护记录。保留 Windows 后端与 WSL 的独立依赖环境。

## 扫描 API

管理接口使用实际回环端口。`GET /api/state` 提供工作空间、索引、后端与任务，且包含用于写操作的会话令牌。`GET /api/history` 提供历史采样，`GET /api/export` 提供模型、任务和硬件清单。POST 使用 JSON 及 `X-Desk-Token`。输出时选择必要字段，避免完整打印 state。

以下 PowerShell 示例仅提交扫描任务。替换为实际工作空间和端口，等待任务按 ID 完成。

```powershell
$deskRoot = (Resolve-Path -LiteralPath 'D:\AI models' -ErrorAction Stop).Path
$deskApi = 'http://127.0.0.1:8765'
$deskState = Invoke-RestMethod "$deskApi/api/state" -TimeoutSec 5 -ErrorAction Stop
$activeRoot = [IO.Path]::GetFullPath($deskState.root).TrimEnd('\')
if ($activeRoot -ne $deskRoot.TrimEnd('\')) {
    throw '管理接口属于另一个工作空间。'
}

$scan = Invoke-RestMethod "$deskApi/api/jobs" -Method Post -TimeoutSec 5 `
    -Headers @{'X-Desk-Token' = $deskState.token} -ContentType 'application/json' `
    -Body '{"kind":"scan","payload":{}}' -ErrorAction Stop
$deadline = (Get-Date).AddMinutes(2)
do {
    Start-Sleep -Seconds 1
    $deskState = Invoke-RestMethod "$deskApi/api/state" -TimeoutSec 5 -ErrorAction Stop
    $job = $deskState.jobs | Where-Object { $_.id -eq $scan.id } | Select-Object -First 1
} while (($null -eq $job -or $job.state -in @('queued','running','waiting')) -and (Get-Date) -lt $deadline)

if ($null -eq $job -or $job.state -in @('queued','running','waiting')) {
    throw "未在时限内看到扫描完成，请在任务页核对 $($scan.id)。"
}
if ($job.state -ne 'succeeded') {
    throw "扫描 $($job.state)。$($job.message)"
}
$deskState.models | Select-Object name,format,quantization,complete,missing,path
```

其他任务查 `manager/app.py`。`POST /api/jobs` 的 `model_start` 与 `model_stop` 使用索引的 `payload.model_id`，不同于客户端推理使用的 UID。取消排队任务使用 `POST /api/jobs/cancel` 和任务 `id`。读取当前目标和后端状态后再操作，使用任务结果与后端状态确认完成。

## 开发与更新桌面

- 扫描规则在 `manager/core.py`，管理 API 在 `manager/app.py`，后端协议与进程管理在 `manager/adapters.py` 和 `manager/services.py`。桌面界面在 `manager/desktop/Desktop.cs` 与 `Card.xaml`，网页在 `manager/web/`。开发时可从根目录用 `start.ps1 -NoBrowser` 启动源码服务，用 `stop.ps1` 停止。先检查默认端口是否已有桌面服务。
- 在目标根目录运行 `powershell -NoProfile -ExecutionPolicy Bypass -File '.\tests\run-unit.ps1'`。桌面 UI 验收的实际脚本及隔离要求见 `tests/README.md`。按任务选择验证，尽量使用隔离工作空间和端口。
- 先构建到新文件，再做验收。可用 `powershell -NoProfile -ExecutionPolicy Bypass -File '.\manager\desktop\build.ps1' -OutputPath '.\data\model-desk-build\Model Desk.exe'`。只有任务包括更新正式程序时，才在无活动任务的时机退出旧桌面、确认旧管理服务已经关闭、备份现用 EXE、替换并重开。独立推理服务沿用其已有生命周期。
- 汇报时记录已验证的源码、构建文件和实际运行的正式程序。核对完整路径、进程或实际行为，`/api/health` 只用于检查管理服务可响应。
