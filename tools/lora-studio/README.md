# LoRA Studio 使用说明

独立的本地语言模型 LoRA SFT 工具，通过 Model Desk 打开。当前支持模型目录扫描、JSONL 校验、环境检测、可选训练加速算子、计划预览、训练任务管理和适配器输出。尚未使用该工具实际运行模型后训练。

网页右上角可切换简体中文和 English，使用手册随之切换。浏览器单独记住 LoRA Studio 的语言。切换不会重置训练表单或已有预览。

## 打开工具

在 Model Desk 桌面或网页的“总览”点击 **LoRA 后训练**，会启动或复用本机服务，并在浏览器打开 http://127.0.0.1:8766 。也可双击工作空间根目录的 `Start LoRA Studio.cmd`。

关闭浏览器不会停止后台服务。启动器状态检查（PowerShell）：

```powershell
$env:LORA_STUDIO_WORKSPACE='D:\AI models'
& '.\tools\python\python.exe' '.\tools\lora-studio\launch.py' --status
```

`--ensure` 只确保服务运行并返回 URL；`--open` 另打开浏览器。服务仅监听回环地址。不要随意结束其他 Python 进程，它们可能属于模型后端。

## 准备目录与扫描模型

默认把文件放在以下位置（一个基础模型一个子目录，保留原始配置和权重文件名）：

```text
D:\AI models\tools\lora-studio\
├─ input-models\
│  └─ Qwen--Qwen3.5-0.8B\   模型配置、分词器和完整权重
├─ datasets\
│  ├─ ui-verification.jsonl  工具验收样本
│  └─ your-data.jsonl        你自行准备的训练数据
├─ output-models\           每次训练使用新的适配器子目录
└─ env\Scripts\python.exe   独立训练解释器
```

`your-data.jsonl` 是文件名示例，工具不会自动生成正式数据。输出子目录由页面建议或自行命名，训练前不要提前创建它。

模型选择仅来自当前“模型目录”的扫描结果。默认扫描 `tools/lora-studio/input-models/`，也可填写工作空间 `shared/` 内的目录；进入页面或修改目录后自动扫描，新增模型后点击“扫描模型”刷新。递归查找模型目录，跳过隐藏目录和符号链接/目录联接；不完整或不支持的模型显示原因且不可选择。只有一个可用模型且无旧选择时自动选中，不支持手动填写单个模型路径。

保存配置会记录 `model_input_dir` 和所选模型。加载配置时重新扫描：模型已移走、不可用或不在所选目录中时清空选择并提示。旧配置没有 `model_input_dir` 时使用默认输入目录，不会自动加入其他目录中的旧模型。预览、任务启动及训练进程都会重新核对目录与模型。

## 从配置到预览

1. 在“模型目录”填写完整目录路径，完成输入并离开输入框后自动扫描，也可点击“扫描模型”。例如 `D:\AI models\tools\lora-studio\input-models`。从“模型”列表选择可用项，核对下方显示的实际路径。
2. 在“数据 JSONL 路径”填写具体文件，例如 `D:\AI models\tools\lora-studio\datasets\your-data.jsonl`，不能只填目录。初始填入现有验收样本；“使用默认测试数据目录”会恢复该目录下 `ui-verification.jsonl` 的完整路径，不是文件选择器。样本不存在时该按钮禁用。
3. Python 可留空使用默认独立环境；如需指定其他环境，填写解释器完整路径。点击“使用默认输出目录”生成新的适配器子目录路径；此操作不会创建目录或启动任务。
4. 核对训练参数，点击“保存配置”。“加载配置”会覆盖当前表单，包括数据路径、参数和模型目录，并重新扫描模型。
5. 依次点击“校验数据”“环境检测”“预览计划”，查看摘要；需要详细信息时展开“检查详情”。修改表单、加载配置或重新扫描后，旧预览失效，须重新预览。
6. 只做准备或检查时，到预览为止。需要实际执行时，才点击“启动真实训练”并在确认框中确认；这一步会加载权重并更新 LoRA 参数。

三个检查的含义不同：**校验数据**检查 JSONL 格式和必需字段；**环境检测**检查解释器、基础依赖是否存在及版本；**预览计划**检查所选目录、模型文件、数据、输出路径和环境。它们不会执行训练，也不证明显存足够、所有算子可用或训练效果达标。

## 参数速查

以下是页面初始值，不是针对所有模型的训练方案；加载已保存配置后以表单显示为准。

| 参数 | 页面初始值 | 含义 |
| --- | --- | --- |
| LoRA r / alpha / dropout | 8 / 16 / 0 | 适配器秩、缩放和 dropout |
| target_modules | 空 | Qwen3.5 完整目录默认 `all-linear`，仅作用于文本模型；其他模型由 PEFT 处理。也可填写逗号分隔的实际层名 |
| learning_rate / epochs | 0.0001 / 1 | 学习率及数据遍历轮数，epochs 可为小数 |
| batch_size / gradient_accumulation | 1 / 1 | 单设备批量和梯度累积步数；单进程有效批量为两者乘积 |
| max_length | 512 | 单条样本最大 token 数，超出截断 |
| precision | fp16 | 可选 fp16、bf16、fp32，请根据模型和硬件选择 |
| save_steps | 100 | 每隔多少个更新步保存检查点 |

## 任务与输出

任务列表每 5 秒刷新，可查看日志或取消运行中的任务。`running` 表示运行中；`completed` 要求进程成功退出且适配器文件存在；`failed` 请查看日志；`interrupted` 表示服务重启后发现遗留运行记录，工具不会自动续训。

完成后在适配器列表查看结果，输出通常含 `adapter_config.json`、`adapter_model.safetensors` 及分词器文件。这是需要配合基础模型使用的 LoRA 适配器，不是已合并的完整模型；工具不自动评测、合并或注册到推理后端。取消任务保留已有文件，重试需使用新的输出子目录。关闭网页不会停止后台服务或训练。

## 数据格式

每行一个 JSON 对象，UTF-8 编码。支持指令格式（output 必须非空；instruction/input 如存在也须非空）与含 assistant 回复的 messages 格式：

```jsonl
{"instruction":"回答问题","input":"一加一是多少？","output":"二。"}
{"messages":[{"role":"user","content":"你好"},{"role":"assistant","content":"你好！"}]}
```

messages 支持 system/user/assistant，需要基础模型 tokenizer 提供可用的 chat template。当前采用全序列语言建模损失，仅屏蔽 padding，并非仅对 assistant 回复计算损失。超过最大长度会截断；应预先整理数据。

正式训练需自行准备与目标任务相符的数据；本工具当前没有单独的验证集输入项或自动效果评估。

## 路径与依赖

以下路径均相对于工作空间根目录 `D:\AI models`：

- 程序：`tools/lora-studio/`。
- 配置：`data/lora-studio/config.json`；包含本机写操作令牌，请勿分享原文件。
- 默认数据输入目录：`tools/lora-studio/datasets/`；验收合成样本为 `ui-verification.jsonl`，已从 `data/lora-studio/datasets/` 迁入。样本仅用于工具验收，不代表正式训练数据；样本不存在时页面保留空数据路径。
- 启动日志：`data/lora-studio/launch.log`。
- 任务快照、元数据及日志：`data/lora-studio/jobs/<id>/`。
- 适配器：`tools/lora-studio/output-models/<新子目录>/` 或 `shared/loras/<新目录>/`；拒绝覆盖已有输出目录。输出为 LoRA 适配器权重，非合并后的完整模型。
- 默认独立训练 Python：`tools/lora-studio/env/Scripts/python.exe`，已于 2026‑11‑13 安装完毕。
- 若在配置中 `python_exe` 留空，则使用环境变量 `LORA_STUDIO_PYTHON` 指定的解释器（若未设则使用默认 `tools/lora-studio/env/Scripts/python.exe`）；若提供显式路径则优先使用该路径。
- 默认模型输入目录：`tools/lora-studio/input-models/`（可放置基础模型子目录），为空时表示无可用模型。
- 默认适配器输出目录：`tools/lora-studio/output-models/`（每次训练在此创建新子目录），不覆盖已有内容。

界面服务使用工作空间自带 Python 和标准库。实际训练需要在指定的独立 Python 环境准备兼容的 torch、transformers、peft、accelerate；工具不会自动安装依赖或下载模型。

## 支持范围和当前状态

已适配 `Qwen3_5ForConditionalGeneration` 格式的 Qwen3.5 完整模型目录，使用 Transformers 的 `Qwen3_5ForCausalLM` 仅加载文本部分，不训练视觉或 MTP。文本权重缺失或不匹配时拒绝继续。

Qwen3.5 的 `target_modules` 留空时默认 `all-linear`，作用于文本模型的线性层；也可显式填写目标层。默认数据仍是验收样本，应另行准备正式数据。预览、任务启动与训练进程统一接受 `input-models/` 或 `shared/` 中的模型，以及 `output-models/` 或 `shared/loras/` 下的新输出子目录；拒绝越界、链接和已存在输出目录。

文本加载方式依据：[Transformers Qwen3.5 文档](https://huggingface.co/docs/transformers/main/model_doc/qwen3_5)。独立环境缺少可选快速算子时可回退 PyTorch 实现。

支持本地、非量化 Hugging Face causal LM 目录，要求配置、tokenizer 和 safetensors 权重及其索引引用的分片完整，禁止远程自定义模型代码。GGUF、MXFP4 和其他量化模型，以及图像/视频 LoRA，不在当前范围内。



## 可选训练加速算子

在“训练参数 → 训练加速算子”选择方案，点击“检测加速算子”，再生成预览。选择会随配置保存、加载并进入任务快照。默认 `none`，旧配置仍可使用；不会因安装了包而自动切换到加速模式。

| 方案 | 适用范围 | 实际行为 |
| --- | --- | --- |
| 不启用额外算子（`none`） | 所有已支持的模型 | Qwen3.5 的可选 FLA/causal-conv1d 算子明确关闭，使用 PyTorch 参考实现；其他架构沿用原模型实现 |
| Qwen3.5 · FLA / Triton（`qwen_fla`） | Qwen3.5 文本架构、NVIDIA CUDA、FP16 / BF16 | 启用 DeltaNet 与 FusedRMSNormGated；卷积固定使用 PyTorch，未启用 causal-conv1d；不适用于 Qwen2/3 或其他架构 |

来源：[Transformers 的 Qwen3.5 实现说明](https://huggingface.co/docs/transformers/en/model_doc/qwen3_5)、[FLA](https://github.com/fla-org/flash-linear-attention)、[Triton Windows](https://github.com/triton-lang/triton-windows)。这是 Qwen 实现集成的开源算子方案，由 fla-org / Triton 社区维护，并非全部由 Qwen 厂商开发。当前只提供这一个厂商适配方案，其他方案需先完成架构接入与兼容性验证。

### 安装到本机独立环境

在工作空间根目录执行：

```powershell
& '.\tools\lora-studio\install_qwen_acceleration.ps1'
```

脚本仅支持本工作空间的 CPython 3.13.9 Windows ARM64 独立环境，使用官方 PyPI 包和 `requirements-qwen-windows.lock` 中固定的 SHA-256；安装 `flash-linear-attention==0.6.0`、`fla-core==0.6.0`、`einops==0.8.2`、`triton-windows==3.9.0.post30`。不会升级 torch / transformers / peft / accelerate。该环境的 Triton JIT 还需要匹配的 CPython 头文件与导入库：脚本核对 Python DLL 哈希及版本后，只从本机 Xinference 环境复用这两类 SDK 文件，不引用其训练包，不修改该环境。对应 SDK 不存在时会明确停止。

安装成功记录 `env/.qwen-acceleration`；以后重新执行 `setup_env.ps1` 同步基础依赖后，会恢复此方案。更换 Python 路径时，应在所选环境单独准备兼容依赖；此安装脚本不会修改页面指定的任意环境。

加速探针与训练进程会在导入算子前，将当前进程的 `CC` / `CUDA_PATH` 指向所选环境 Triton wheel 自带的 TinyCC 与 CUDA 编译文件（已显式设置的环境变量保留），解决默认 `sysconfig` 包路径与实际目录不同的问题。这些设置不会写入系统环境或修改其他工具。

### 检测范围与失败处理

- 基础“环境检测”仅检查核心包。“检测加速算子”使用所选 Python，在独立子进程中执行小型随机 CUDA 张量的前向、梯度有限值检查及与 PyTorch 参考实现的输出比较。测试包含 128 维注意力头，匹配当前 Qwen3.5-0.8B；不加载权重、不创建 Trainer/优化器、不更新模型参数、不创建输出适配器。
- 首次 Triton 编译可能耗时数分钟，后续复用 `cache/lora-triton/` 编译缓存；单次算子检查超时为 180 秒。超时、缺包、无 CUDA、架构或精度不匹配都返回失败并阻止加速方案启动，不静默退回另一方案。可修复环境后重试，或明确选择“不启用额外算子”。
- 预览和任务启动前都会重新检查；工作进程在构建模型层前应用同一选择。修改表单或模型目录后，旧检测与预览失效。
- 如未安装 `causal-conv1d`：PyPI 未提供匹配的 Windows ARM64 wheel，此方案保留 PyTorch 卷积。完整 fast path 标记为 `false` 不代表 FLA 未启用。上游可能仍提示“fast path 不完整”，应结合检测报告中的实际启用范围判断。
- 算子通过不等于完整后训练通过，也不代表实际速度或显存收益已经验证。仍需正式数据与用户明确启动训练。



## HTTP API 使用说明

本节仅供脚本或其他本机程序接入，不在网页内手册展示。接口与页面使用同一份配置、模型目录和任务记录；通过 API 启动的任务也会显示在页面中。

### 地址、启动与鉴权

- 默认地址：`http://127.0.0.1:8766`。仅监听本机回环地址，不支持其他电脑直接连接。
- 使用前从 Model Desk 打开工具，或在工作空间执行下面的启动命令；`--ensure` 不启动训练。
- 请求地址使用 `127.0.0.1`，不要替换成 `localhost`：服务校验 `Host` 必须为 `127.0.0.1:<端口>`。若发送 `Origin`，须为同端口的 `http://127.0.0.1:<端口>`；普通本机脚本可不发送 Origin。
- GET 接口不要求 Bearer 令牌。调用 `GET /token` 获得 `{"token":"..."}` 后，所有 POST 携带 `Authorization: Bearer <token>`；不要将真实令牌写进共享脚本或日志。
- POST 请求体使用 UTF-8 JSON，建议发送 `Content-Type: application/json`，单次请求体不超过 2 MiB。数据集通过本地文件路径引用，不把 JSONL 内容整体上传给接口；2 MiB 是请求体限制，不是数据文件大小限制。

```powershell
# 在 D:\AI models 中运行；仅启动/复用界面服务。
$env:LORA_STUDIO_WORKSPACE = 'D:\AI models'
& '.\tools\python\python.exe' '.\tools\lora-studio\launch.py' --ensure
```

### 接口一览

| 方法与路径 | 请求参数 / 请求体 | 正常响应与说明 |
| --- | --- | --- |
| `GET /health` | 无 | `status`、`service`、`workspace`，用于确认连接的是目标工作空间 |
| `GET /token` | 无 | `token`，供本机 POST 鉴权 |
| `GET /defaults` | 无 | `model_input_dir`、`model_output_dir`、`data_input_dir`、`default_train_file`、`default_python_exe`；样本不存在时 `default_train_file` 为空 |
| `GET /models` | 可选查询参数 `model_input_dir`，值须 URL 编码 | 数组，每项为 `name`、`path`、`supported`、`reason`；不传目录时只扫描默认 input-models，不混入其他目录 |
| `GET /config` | 无 | 上次保存的配置对象，不包含令牌 |
| `POST /config` | 配置对象；须含 `model_path`、`train_file`，其他字段见下文 | `{"status":"saved"}`；提交字段合并入保存配置，未提交字段保留。不会启动训练，也不代表模型/数据已通过预览 |
| `POST /validate` | `{"train_file":"数据文件完整路径"}` | `valid`、`errors`，正常解析时另有 `total`；格式错误通常在 `errors` 中给出行号，文件异常可能返回错误字符串 |
| `GET /env` | 可选查询参数 `python_exe`，值须 URL 编码 | `ready`、`packages`、`missing`，异常时可能含 `error`；仅基础依赖检查 |
| `GET /accelerators` | 无 | 方案数组：`id`、`name`、`vendor`、`description`，Qwen 方案含 `source` 与 `sources` |
| `POST /acceleration/check` | 配置对象，含 `model_path`、`train_file`、`precision`、`acceleration`；可含 `model_input_dir`、`python_exe` | `ready`、`mode`；成功时含包版本、GPU、检查范围等，失败时含 `error`。只检查小型算子，不启动后训练；建议 HTTP 超时至少 210 秒 |
| `POST /preview` | 直接提交配置对象 | `plan`、`ready`、`blockers`、`command`；只预览，不保存配置、不创建输出目录、不启动训练 |
| `POST /jobs/start` | `{"confirm":true,"config":{...}}` | `job_id`、`status`；实际创建任务。启动失败也可能返回 `status:"failed"`，应继续查询状态和日志 |
| `GET /jobs` | 无 | 任务对象数组，包含 `id`、`status`、`start_time`、`end_time`、`exit_code`、`output_dir`、日志及配置路径等；按 `id` 筛选目标任务 |
| `GET /jobs/<id>/log` | 路径中替换任务 ID | UTF-8 纯文本日志，不是 JSON；未知任务返回 404 |
| `POST /jobs/<id>/cancel` | 空 JSON 对象 `{}` 即可 | `{"canceled":true}`；只可取消运行中的任务，保留已有输出 |
| `GET /adapters` | 无 | 已发现的适配器目录路径数组，扫描 output-models 和 shared/loras 下的适配器 |

路径参数指服务所在机器上的文件。`model_input_dir` 只能位于工作空间 `input-models` 或 `shared` 下，`model_path` 必须来自该目录当前可用的扫描结果。预览、任务启动和训练进程都会重新核对，旧路径或目录外模型不能绕过选择限制。`output_dir` 必须是 output-models 或 shared/loras 下尚不存在的新子目录。

配置中的数值参数沿用前面的“参数速查”：`lora_r`、`lora_alpha`、`lora_dropout`、`learning_rate`、`epochs`、`batch_size`、`gradient_accumulation`、`max_length`、`precision`、`save_steps`。`target_modules` 可用逗号分隔字符串、字符串数组或特殊值 `"all-linear"`；需要模型默认目标层时省略该字段，不要发送空数组。`python_exe` 省略或留空时使用环境变量或默认独立解释器。

配置还支持 `acceleration: "none"`（省略时默认）或 `"qwen_fla"`。选 Qwen 时须同时设置 `precision: "bf16"` 或 `"fp16"`。`POST /preview` 在 `plan.acceleration` 返回算子检查结果；失败会加入 `blockers`，`POST /jobs/start` 也会重新校验。`none` 不运行 CUDA 探针。所有 API 文档仅放在本文件，不在网页手册展示。

### PowerShell：扫描、校验和预览（不训练）

下面示例通过当前目录扫描结果选择 Qwen3.5-0.8B。正式使用时替换模型名和数据文件；这里的两条验收样本不代表正式训练数据。示例不会保存配置或启动训练。

```powershell
$ErrorActionPreference = 'Stop'
$apiBase = 'http://127.0.0.1:8766'
$health = Invoke-RestMethod "$apiBase/health"
if ($health.service -ne 'lora-studio' -or $health.workspace -ne 'D:\AI models') {
    throw '连接到了其他服务或工作空间'
}
$defaults = Invoke-RestMethod "$apiBase/defaults"
$apiToken = (Invoke-RestMethod "$apiBase/token").token
$apiHeaders = @{ Authorization = "Bearer $apiToken" }

function Invoke-LoRAPost([string]$Route, [object]$Payload) {
    $jsonBody = $Payload | ConvertTo-Json -Depth 12
    Invoke-RestMethod -Uri "$apiBase$Route" -Method Post -Headers $apiHeaders `
        -ContentType 'application/json; charset=utf-8' `
        -Body ([Text.Encoding]::UTF8.GetBytes($jsonBody))
}

$modelRoot = $defaults.model_input_dir
$encodedRoot = [Uri]::EscapeDataString($modelRoot)
$models = Invoke-RestMethod "$apiBase/models?model_input_dir=$encodedRoot"
$selectedModels = @($models | Where-Object { $_.supported -and $_.name -eq 'Qwen--Qwen3.5-0.8B' })
if ($selectedModels.Count -ne 1) { throw '当前目录中没有唯一可用的目标模型，请检查扫描结果' }

$cfg = @{
    model_input_dir = $modelRoot
    model_path = $selectedModels[0].path
    train_file = $defaults.default_train_file
    python_exe = $defaults.default_python_exe
    output_dir = Join-Path $defaults.model_output_dir ('adapter-' + [guid]::NewGuid().ToString('N'))
    lora_r = 8
    lora_alpha = 16
    lora_dropout = 0.0
    target_modules = 'all-linear'
    learning_rate = 0.0001
    epochs = 1
    batch_size = 1
    gradient_accumulation = 1
    max_length = 512
    precision = 'bf16'
    save_steps = 100
}
if (-not $cfg.train_file) { throw '验收样本不存在，请填写 train_file' }
$validation = Invoke-LoRAPost '/validate' @{ train_file = $cfg.train_file }
if (-not $validation.valid) { throw ($validation.errors | ConvertTo-Json -Compress) }
$encodedPython = [Uri]::EscapeDataString($cfg.python_exe)
$environment = Invoke-RestMethod "$apiBase/env?python_exe=$encodedPython"
if (-not $environment.ready) { throw ($environment | ConvertTo-Json -Depth 6) }
$preview = Invoke-LoRAPost '/preview' $cfg
if (-not $preview.ready -or -not $preview.plan.dataset.valid) {
    throw ($preview | ConvertTo-Json -Depth 12)
}
$preview | ConvertTo-Json -Depth 12
# 到此只完成检查，没有启动训练，也没有创建输出目录。
```

`plan` 包含 `model`、`dataset`、`config`、`environment`。Qwen3.5 文本适配的模型信息含 `loader:"qwen3_5_text"`、`training_scope:"text_only"`。`command` 是计划展示，其中 `<snapshot_path>` 为占位符，不能直接复制执行。训练请走 `/jobs/start`，由服务创建实际配置快照。

### 保存配置、启动、查看和取消任务

保存配置是可选操作，预览和启动均使用请求中提交的配置，不会自动采用之前保存的表单：

```powershell
# 可选：保存当前配置，会影响页面下次“加载配置”的内容。
Invoke-LoRAPost '/config' $cfg
```

**下面的启动示例会实际加载权重并运行训练。仅在决定执行真实训练时单独运行。** 修改配置后应先重新校验和预览。API 不会弹出网页确认框，`confirm:true` 即调用方的执行确认。

```powershell
$job = Invoke-LoRAPost '/jobs/start' @{ confirm = $true; config = $cfg }
$jobId = $job.job_id
$job
```

启动响应不代表训练完成；轮询任务列表中的目标 ID，并查看日志。当前没有独立的 `GET /jobs/<id>` 接口。

```powershell
$jobs = Invoke-RestMethod "$apiBase/jobs"
$jobs | Where-Object { $_.id -eq $jobId }
Invoke-RestMethod "$apiBase/jobs/$jobId/log"
Invoke-RestMethod "$apiBase/adapters"
# 需要取消运行中的任务时，单独执行：
# Invoke-LoRAPost "/jobs/$jobId/cancel" @{}
```

任务状态为 `running`、`completed`、`failed`、`canceled` 或 `interrupted`。同一时间仅接受一个运行中的训练任务；已有输出目录不能复用。客户端超时后先查 `/jobs`，不要盲目重发启动请求：接口没有幂等键，任务可能已被创建。

### 错误处理与验证范围

| HTTP 状态 / 响应 | 含义 |
| --- | --- |
| 200 且 `valid:false` / `ready:false` | 请求被处理，但数据、环境或预览未通过。必须继续检查业务字段，不能只看 HTTP 状态；数据校验还应检查 `plan.dataset.valid` |
| 400 | 参数、目录、模型、确认字段或任务状态不符合要求 |
| 401 | POST 缺少 Bearer 鉴权头 |
| 403 | 令牌错误，或 Host、Origin、来源地址不符合本机限制 |
| 404 | 路由或日志任务不存在 |
| 413 | POST 请求体超过 2 MiB |

错误响应可能是纯文本，也可能是 JSON（如扫描目录错误），客户端按实际 Content-Type 处理。`ready:true` 不保证实际训练的显存、硬件算子兼容性或效果。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 模型列表为空 | 核对模型目录是否正确，把配置、分词器与权重放在同一完整模型目录中，新增文件后点击“扫描模型”。空文件夹不是模型 |
| 模型显示“不可用” | 查看目录下方的具体原因，补齐文件或选择受支持格式；GGUF/MXFP4 不能直接作为本工具的训练模型 |
| 加载配置后模型没有恢复 | 保存的模型不在当前扫描目录中、已经移动或已不可用。选择正确的模型目录，重新扫描并选择，再保存配置 |
| 启动按钮灰色 | 先选择模型并完成预览；按阻塞原因修正。修改配置或重新扫描后必须重新预览 |
| 环境检测通过，执行时仍报错 | 环境检测不加载模型、不检验全部硬件算子。查看任务日志中的首个错误，核对模型支持、依赖版本和可用内存 |
| 数据校验报行号 / Chat template 错误 | 检查 JSONL 对应行和必需字段；messages 格式还需要模型分词器的可用聊天模板 |
| 输出目录已存在 | 点击“使用默认输出目录”或填写另一个新的子目录，不删除已有结果来绕过保护 |
| 日志退出成功但任务失败 | 除退出码外，还要求输出目录有适配器配置和权重文件；检查日志与实际输出 |

## 环境检查命令（不训练）

在 `D:\AI models` 打开 PowerShell。已有环境无需反复安装；下面的检查脚本会导入依赖并做 CUDA 小张量求导检查，不加载基础模型、不执行真实训练或优化器更新。

```powershell
& '.\tools\lora-studio\env\Scripts\python.exe' '.\tools\lora-studio\check_environment.py' --output '.\data\lora-studio\environment-report.json'
```

报告包含解释器、平台、实际依赖版本、CUDA 设备与 FP32/FP16/BF16 检查结果。此检查比页面的基础依赖检测更深入，仍不等于实际模型训练验收。
