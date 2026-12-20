# 智能体模型安装指南

示例工作区为 `D:\AI models`，请按实际环境调整路径。

目标：让新模型放入正确目录，能被目标后端识别，并在 Model Desk 中得到准确展示。本文定义安装流程和目录约定；实际安装范围以用户当次指令为准。

## 1. 安装前先核对

1. 阅读用户要求，明确仓库 ID、用途、版本或 commit、精度、推理后端，以及是否要求实际加载或生成验证。仓库中有多个精度、主模型、LoRA 或示例文件时，只下载选定方案需要的文件。
2. 查看官方模型卡和对应工作流，列出“上游文件 → 本地路径 → 组件作用”。确认下载的是主模型、辅助组件还是适配器；LoRA 不能代替基础模型。
3. 核对目标磁盘可用空间、现有文件及运行任务。大型下载优先复用断点和缓存；不要为同一精度重复下载原始 Diffusers 包与 ComfyUI 拆分包。
4. 核对操作系统、处理器架构、内存预算及后端对模型格式与自定义算子的支持。共享内存设备应避免重复计算 GPU 与系统可用容量。
5. 保留现有独立后端环境。普通权重安装不需要重装 PyTorch、CUDA 或整个后端；确需新增依赖时，在目标后端环境中处理，核对与固定依赖的冲突。

目录与能力的本地依据：

| 文件 | 用途 |
|---|---|
| `configs/comfyui-model-paths.yaml` | ComfyUI 实际共享目录映射，以此为准 |
| `tools/backends/comfyui/launch.py` | ComfyUI 启动参数及数据目录 |
| `tools/backends/xinference/launch.py` | Xinference 本机启动方式 |
| `configs/backend-constraints.txt`、`configs/*-lock.txt` | 当前环境约束及已安装版本 |
| `manager/core.py` | 本地权重扫描规则 |
| `manager/model_suites.py` | ComfyUI 套件与组件归组规则 |

## 2. 完整模型目录：语言、视觉、语音、检索

完整 Hugging Face 模型采用独立目录，保留仓库所需的相对结构。建议目录名为 `<发布者>--<模型名>`；多精度或多版本共存时增加明确后缀。

| 模型用途 | 安装目录示例 |
|---|---|
| 文本生成、代码、多模态聊天主力 | `D:\AI models\shared\llm\Qwen--Qwen3.8-27B\` |
| 专用视觉理解、OCR | `D:\AI models\shared\vision\<发布者>--<模型名>\` |
| ASR、TTS、声音生成 | `D:\AI models\shared\audio\<发布者>--<模型名>\` |
| 文本或多模态 Embedding | `D:\AI models\shared\embedding\<发布者>--<模型名>\` |
| Reranker | `D:\AI models\shared\rerank\<发布者>--<模型名>\` |
| 完整图像 Diffusers 管线 | `D:\AI models\shared\image\diffusers\<发布者>--<模型名>\` |
| 完整视频管线，供支持该格式的后端使用 | `D:\AI models\shared\video\<发布者>--<模型名>\` |

完整模型通常需要：全部选定权重分片、分片索引、`config.json`、tokenizer、processor、generation config 等模型卡指定文件。不能只下载一个权重分片，也不能把整个模型的多级目录压平。

Diffusers 管线要保留 `model_index.json` 和各组件子目录。工作台会将该目录识别为一个完整管线资产；这不表示 ComfyUI 拆分加载节点能直接加载它。

GGUF 放入对应类型的独立模型目录，保留分片命名。视觉 GGUF 如需额外投影权重，按引擎说明补齐；当前索引不会自动理解所有 GGUF 辅助文件的依赖关系。先核对本机 GGUF 引擎是否可用。

可在独立模型目录写入 `model.meta.json`：

```json
{
  "name": "模型显示名称",
  "type": "llm",
  "source": "https://huggingface.co/发布者/模型名",
  "version": "实际版本或commit",
  "quantization": "BF16"
}
```

类型可选：`llm`、`vision`、`image`、`video`、`audio`、`embedding`、`rerank`、`unknown`。此文件只标注资产，不创建跨目录组件关系。不要给公共 `diffusion_models`、`text_encoders`、`vae` 目录写某一套模型专用的目录级元数据。

## 3. ComfyUI 拆分组件：按组件类型放置

官方文档中的 `ComfyUI/models/<类型>/文件`，应映射到下表的工作空间路径。不要直接把整个 Comfy-Org 仓库下载到一个普通模型目录，也不要在本地多保留一层 `split_files/`，导致组件找不到。

| ComfyUI 组件类型 | 当前本地安装目录 |
|---|---|
| `checkpoints` | `D:\AI models\shared\image\checkpoints\` |
| 图像 `diffusion_models` | `D:\AI models\shared\image\diffusion_models\` |
| 视频 `diffusion_models` | `D:\AI models\shared\video\diffusion_models\` |
| 图像 `text_encoders` | `D:\AI models\shared\image\text_encoders\` |
| 视频 `text_encoders` | `D:\AI models\shared\video\text_encoders\` |
| 图像及视频 `vae` | **`D:\AI models\shared\image\vae\`** |
| 图像 `loras` | `D:\AI models\shared\image\loras\` |
| 视频 `loras` | `D:\AI models\shared\video\loras\` |
| `controlnet` | `D:\AI models\shared\image\controlnet\` |
| `clip_vision` | `D:\AI models\shared\vision\clip_vision\` |
| `upscale_models` | `D:\AI models\shared\image\upscale_models\` |
| `embeddings`，指图像 Textual Inversion | `D:\AI models\shared\image\embeddings\` |
| `audio_encoders` | `D:\AI models\shared\audio\audio_encoders\` |
| `diffusers`，仅供支持完整管线的加载器 | `D:\AI models\shared\image\diffusers\<模型名>\` |

特别注意：

- 当前没有配置 `shared/video/vae`。视频 VAE 也应放到表中的 `shared/image/vae`。
- `image/embeddings` 是图像工作流组件目录；知识库向量模型放到 `shared/embedding`，两者不同。
- 同一编码器、VAE 可供多个套件使用；确认来源、版本和精度一致后复用，不为每套模型复制一份。
- 保留上游文件名，工作流和当前套件规则可能按文件名匹配。遇到同名但内容不同的组件，使用后端支持的子目录隔离，并同步更新工作流引用及套件规则，不能直接覆盖现有文件。
- 当前套件自动识别依赖组件的直接父目录，例如 `diffusion_models`。自行增加子目录时，需同时核对后端加载和工作台归组规则，不能只验证其中一项。

### 尚未映射的新组件类型

例如 `model_patches`、`latent_upscale_models`、`style_models` 等，当前配置未列出。模型需要这类组件时：

1. 从已安装 ComfyUI 或对应自定义节点源码核对准确目录键和支持的格式，不根据名字猜测。
2. 在 `shared/` 的合适分类下创建目录，并在 `configs/comfyui-model-paths.yaml` 中增加对应键与路径。
3. 修改前备份配置。保持现有目录映射；配置生效需要重启 ComfyUI 时，先确认队列和运行任务状态，避免中断用户工作。
4. 重启后核对实际加载节点能列出该文件。必要时更新工作台的组件类型与套件规则。

**仅创建新目录不会让 ComfyUI 自动识别。**

## 4. 下载、缓存和数据位置

| 内容 | 放置位置与规则 |
|---|---|
| 最终模型权重 | `shared/` 下对应目录 |
| 下载暂存、断点与模型缓存 | `cache/model-downloads/` 下的模型专属目录；按需创建 |
| 软件依赖安装包 | `cache/installers/`，与模型权重区分 |
| ComfyUI 自定义节点 | `data/comfyui/custom_nodes/`，按节点文档安装依赖到 ComfyUI 环境 |
| ComfyUI 工作流 | `data/comfyui/user/` 下实际用户的 `workflows/` 目录；先核对当前用户目录 |
| 输入、输出与临时生成数据 | `data/comfyui/input/`、`output/`、`temp/` |
| 安装记录 | `data/model-installations/<模型名>-<时间>.json`，按需创建 |

下载程序应显式指定本地目录或缓存路径，避免大型权重落入 C 盘默认用户缓存。不要把最终模型装进 `tools/`、后端虚拟环境、`data/desktop-runtime/` 或 ComfyUI 自带源码目录。

可以在 `cache/model-downloads/` 暂存。验证下载完成后，将文件放入最终目录再扫描；暂存过程不要让工作台把未完成的 `.safetensors` 当作可用权重。移动或清理时先验证源、目标绝对路径位于本工作空间内。

不要使用符号链接或目录联接代替安装位置：当前工作台扫描器会跳过它们。已有同名文件先核对大小、来源和上游校验信息，不能无条件覆盖。扫描只判断文件存在及部分分片完整性；有上游 SHA-256 时才可据此确认下载内容一致。

## 5. 工作台套件归组与后端接入

目前 `manager/model_suites.py` 内置 **Qwen-Image-2.1 / Turbo** 的准确文件名规则，并非对所有 ComfyUI 仓库自动归组。其他模型文件位置正确，也可能先显示为独立组件。

安装任务包含“接入工作台、显示为一套模型”时，在安装范围内补齐对应套件规则：

1. 明确主模型、必需组件和可选组件；不把同目录内不相关文件归入同一套件。
2. 为主模型建立稳定标识和正式显示名称。区分版本及精度；记录组件角色、实际路径、大小和缺失状态。
3. 保留共享编码器或 VAE 的复用关系，磁盘总量按实际文件去重。缺失组件不能标记为齐全。
4. 同步验证旧索引迁移、搜索、展开状态以及桌面和网页展示，避免把旧目录条目遗留成重复或“缺失”的模型卡片。
5. 运行相关测试，并重新构建桌面 EXE；只修改源码不会更新已经运行的内嵌管理服务。

ComfyUI 套件通过工作流选择各组件，模型页也支持已适配套件的预加载/卸载；新套件要一键启停，还需在 `manager/model_control.py` 中添加加载配方并验证 `manager/comfy_control.py` 控制节点。不能把公共 `shared/image` 目录当成完整模型传给 Xinference。Xinference 模型使用已扫描的独立本地目录，并按其实际支持的引擎配置。工作台 API 不接受远程 `model_path` 或 `trust_remote_code`；不要为了安装模型绕过这些接口约束。

修改源码后的检查与构建入口：

```powershell
Set-Location -LiteralPath 'D:\AI models'
& '.\tools\python\python.exe' -m unittest discover -s '.\manager\tests' -v
powershell -NoProfile -ExecutionPolicy Bypass -File '.\manager\desktop\build.ps1' `
  -OutputPath 'D:\AI models\data\model-install-build\Model Desk.exe'
```

先验证新包，再备份现用 EXE。管理器无活动任务时，用现用 EXE 的 `--exit` 正常退出，确认管理服务也已退出，再替换正式 `D:\AI models\Model Desk.exe` 并重开。桌面快捷方式仍指向该路径。不要为了更新管理界面而终止独立推理后端；不要编辑释放到 `data/desktop-runtime/` 的代码副本。

## 6. 安装后扫描与验收

### 扫描工作台

打开 Model Desk，点击“扫描模型库”。智能体也可调用当前管理 API；以下示例只扫描，不加载或下载模型：

```powershell
$deskApi = 'http://127.0.0.1:8765'
$deskState = Invoke-RestMethod "$deskApi/api/state"
if ($deskState.root -ne 'D:\AI models') { throw '连接到了其他工作空间' }
$scanJob = Invoke-RestMethod "$deskApi/api/jobs" -Method Post `
  -ContentType 'application/json' `
  -Headers @{'X-Desk-Token' = $deskState.token} `
  -Body '{"kind":"scan","payload":{}}'
$scanDeadline = (Get-Date).AddMinutes(2)
do {
    Start-Sleep -Seconds 1
    $deskState = Invoke-RestMethod "$deskApi/api/state"
    $scanStatus = $deskState.jobs | Where-Object { $_.id -eq $scanJob.id }
} while ($scanStatus.state -in @('queued','running','waiting') -and (Get-Date) -lt $scanDeadline)
if ($scanStatus.state -ne 'succeeded') { throw "扫描未成功：$($scanStatus.state) $($scanStatus.message)" }
$deskState.models | Select-Object name,format,quantization,complete,missing,path
```

管理端口可能由启动参数更改，使用实际端口。`/api/state` 包含会话令牌，只按需读取，不把完整响应或令牌写入公开日志和安装记录。

### 验收要求

- **文件**：来源和选定版本明确；所需权重、配置、分词器或辅助组件齐全；记录大小与可用的上游校验结果。
- **索引**：工作台显示准确名称、精度、数量和路径，没有重复旧条目；套件展开可查看各组件，缺失项标记准确。
- **后端识别**：ComfyUI 对应加载节点能找到组件；Xinference 使用本地路径并实际支持所选模型类型与引擎。服务 HTTP 正常不等于模型已安装成功。
- **运行验证**：用户要求运行或生成时，使用最小输入实际验证，记录输出和错误；仅下载或索引时，明确标注“尚未加载 / 推理未验证”，不自动启动大型推理任务。
- **兼容性限制**：依赖不兼容、许可要求登录或接受条款、模型格式暂未支持等情况如实记录；不声称放入目录就能直接运行。
- **安装记录**：至少保存仓库 ID、revision、选定精度、后端、文件来源和最终路径、校验结果、组件关系、索引结果、实际推理是否执行。记录中不包含访问令牌或私有认证信息。

## 7. 可直接交给智能体的任务示例

> 请先阅读 `D:\AI models\AGENTS.md` 和 `D:\AI models\MODEL_INSTALLATION.md`，将 Hugging Face 的 `<发布者>/<模型名>` 安装到此工作空间，使用 `<精度>` 和 `<ComfyUI / Xinference>`。只下载该方案必要的文件，复用已有兼容组件。完成目录映射、工作台扫描和组件检查；如果需要新的套件规则，请更新源码并重新打包桌面 EXE。最后列出实际文件路径、组件和验证结果。本次 `<只安装，不加载 / 需要最小推理验证>`。
