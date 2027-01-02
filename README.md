<h1 align="center">Model Desk</h1>

<p align="center"><strong>在 Windows 上管理本地模型，让常用 AI 助手调用它们。</strong></p>

<p align="center">
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/tag/v0.10.1"><img alt="Release v0.10.1" src="https://img.shields.io/badge/Release-v0.10.1-167864"></a>
  <img alt="Windows 11 ARM64" src="https://img.shields.io/badge/Windows_11-ARM64-1769aa">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-455468"></a>
</p>

<p align="center">
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.2-preview.1/Model-Desk-Standard-preview-arm64.zip"><strong>下载标准预览版 · llama.cpp · 515 MiB</strong></a> &nbsp; · &nbsp;
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip"><strong>轻量稳定版 · 38 MiB</strong></a> &nbsp; · &nbsp;
  <a href="#setup">让 AI 协助安装</a> &nbsp; · &nbsp;
  <a href="#custom">定制开发</a> &nbsp; · &nbsp;
  <a href="https://github.com/Hearts-miku/Model-Desk/releases">发行说明</a> &nbsp; · &nbsp;
  <a href="README.en.md">English</a>
</p>

**Windows 11 ARM64 上的本地 AI 模型工作台。** 在网页里整理模型、检查分片、配置推理后端，跑任务时用桌面卡片随时查看 GPU 和内存占用。

![网页总览，显示模型数量、资源占用与后端状态](docs/screenshots/overview.png)

_截图来自 RTX Spark N1X 上运行的便携版。模型列表使用演示文件，资源读数来自实际设备。_

**标准预览版** 内置 llama.cpp，一次可启动一个 GGUF 文本模型。请解压到新目录，使用 GGUF 无需安装 Xinference。启动后从模型启动配置复制密钥，接口为 `http://127.0.0.1:18083/v1`。[操作指南](docs/native-preview.md)

`SHA-256 796b2aa0952164d8503daeded5b140313c1d43dce5ba95364fae7ca92c3de48b`

<a name="setup"></a>

## 让 AI 协助安装

![下载安装包、叫 AI、替换成本地的 AI 模型](docs/quick-install/zh.png)

### 1. 下载并解压工作台

先打开 Windows 的 **设置 → 系统 → 系统信息**，在“系统类型”中确认处理器为 ARM64。当前便携版面向 Windows 11 ARM64，尚未验证 x64。

点击上方 **下载标准预览版**，右键 ZIP 选择 **全部解压**，放到新文件夹，例如 `D:\ModelDesk`。打开文件夹，找到同时包含 `Model Desk.exe` 和 `skills` 的那一层。请保留整个目录，后续操作都从这里开始。

### 2. 让 AI 安装、添加并启动模型

用你平时的 AI 工具（也叫 Harness，例如 Codex、Claude Code 或 OpenCode）打开这个文件夹。图形界面选择 **打开文件夹**，命令行工具则在该文件夹空白处右键选择 **在终端中打开**，再启动工具。先保留当前云端模型，让它帮你完成配置。

任何能读写本地文件并执行命令的工具都可以协助安装。无需预装 Skill，直接把下面整段复制到对话框发送。只有网页聊天权限的助手可以指导你手动操作。

```text
我是第一次使用 Model Desk。请读取 skills/model-desk/SKILL.md 和
skills/model-desk/references/quick-install.md，带我完成安装。
先检查系统、显卡、驱动、内存、硬盘空间和已有模型，问我主要想用 AI 做什么。
推荐一个适合这台电脑的语言模型和一个后端（用来运行模型的程序）。
告诉我下载来源、大小和保存位置，等我确认再下载。优先复用已有文件。
启动 Model Desk，安装或连接后端，添加模型并扫描模型库。
配置启动参数，加载模型，发送一句“你好”，把实际回复、接口地址和模型 ID 给我。
如果某一步失败，请告诉我卡在哪里，先不要修改当前 AI 工具的配置。
```

**怎样算成功？** 网页里能看到模型，说明文件已被识别。收到本地后端的实际回答，才说明模型能运行。模型权重和完整推理环境需要单独准备。

### 3. 把当前工具从云端切到本地

保持本地模型运行，在同一个对话里继续发送下面这段话。接口地址是工具向模型发送请求的地方，模型 ID 是后端识别它的名称。不要把工作台网页地址 `http://127.0.0.1:8765` 当作推理接口。

```text
请检查我正在使用的 AI 工具是否支持上一步的本地接口、模型和工具调用。
如果不兼容，保留原配置并说明原因。如果兼容，先备份配置，保留云端选项。
使用刚才验证的接口地址和模型 ID 新建本地配置，不要把云端密钥发给本地服务。
告诉我如何恢复原配置，等我确认后再把默认模型切到本地。
如果需要重启，请先告诉我重启后如何选择模型和验证连接。
```

新建对话，发送“请只回复 OK”，同时查看本地后端日志，确认有对应请求。再让助手读取当前目录的 `README.md` 并说出第一个标题，检查工具能否实际读取文件。若失败，切回保留的云端配置。需要全程离线时，还要检查工具是否会自动回退到云端。

<a name="custom"></a>

## 用自带 Skill 定制自己的工作台

[随包 Skill](skills/model-desk/SKILL.md) 记录了工作台的目录、配置和验证方法。可以让助手只调整本机设置，也可以在[项目源码](https://github.com/Hearts-miku/Model-Desk/tree/main)的独立副本中开发新功能。修改内嵌界面后需要重新构建并重启，直接编辑 `data/desktop-runtime/` 中的文件会被覆盖。

```text
请先读 skills/model-desk/SKILL.md。我想让桌面卡片只显示 GPU 温度和内存占用。
先检查现有设置能否实现。如果需要改源码，先列出要改的文件和回退方法。
我确认后在独立副本里修改、测试并重新构建，保留原来的程序、模型和配置。
```

## 手动启动与下载校验

只想整理已有模型或查看硬件占用，可以跳过 AI 配置。

1. 下载 [v0.10.1 ZIP](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip)（约 38 MiB），将整个压缩包解压到可写的新目录，例如 `D:\ModelDesk`。GitHub 自动生成的 Source code 压缩包只含源码。
2. 双击 **Model Desk.exe**。首次启动会在 `data/` 展开运行时。桌面卡片连接成功后，可从菜单打开[网页管理](http://127.0.0.1:8765)。
3. 将已有模型放入对应目录，例如 `shared/llm/MyModel/model.gguf`，点击 **扫描模型库**。即使没有安装推理后端，也可以查看资源、搜索模型和检查文件。

便携版包含 ARM64 Python、桌面卡片、网页管理、LoRA Studio 界面和 Codex Skill。需要 .NET Framework 4.8.1。EXE 未签名，发布目标为 Windows ARM64，未验证 x64。

> 模型权重、推理后端、GPU 驱动和训练依赖需另行准备。扫描成功只表示文件已被识别，实际加载取决于后端、模型格式和可用内存。

<details>
<summary>轻量稳定版校验 · SHA-256</summary>

```powershell
Get-FileHash .\Model-Desk-0.10.1-windows-arm64.zip -Algorithm SHA256
```

`7cae0fb54a4ff7e026b88d68debf238caaef3a9b735e786207a818829068d7d0`

</details>

## 模型库

便携版支持中英文切换。桌面卡片右上角点击 **English**，也可在设置中选择界面语言。Model Desk 网页和 LoRA Studio 在右上角选择语言。三个界面分别记住选择，默认使用简体中文。

按名称、路径或格式查找模型。工作台会合并 GGUF 分片，按目录识别 Safetensors 权重，并将已适配的 ComfyUI 主模型、编码器和 VAE 归入套件。多个套件共用的文件只计算一次磁盘占用。

![模型库分类、搜索与启动设置](docs/screenshots/models.png)

| 模型类型 | 工作空间目录 |
| --- | --- |
| 语言、视觉理解 | `shared/llm/` · `shared/vision/` |
| 图片、视频、音频 | `shared/image/` · `shared/video/` · `shared/audio/` |
| 向量、重排 | `shared/embedding/` · `shared/rerank/` |

在 **设置 → 额外模型根目录 → 添加目录** 中选择或输入本机绝对路径，点击 **保存设置** 后自动扫描。例如添加 `E:\Models`，可直接识别 `E:\Models\llm\MyModel\model.gguf`，也支持目录下已有的 `shared\llm\…` 结构。可以添加多个目录，目录之间及其与工作空间不能重叠。

额外目录保存在 `configs/manager.json` 的 `extra_model_roots` 中。移除目录只清理索引，保留文件和启动配置。移动硬盘重新接入后请再次扫描。ComfyUI 按现有 YAML 映射查找组件，目录变更后请在空闲时重启 ComfyUI。每套组件应放在同一个根目录中。

保留上游目录结构与文件名。扫描会跳过符号链接和目录联接。删除模型前请核对文件预览，确认后会永久删除对应文件。

## 桌面卡片与任务

<img align="right" width="235" src="docs/screenshots/desktop.png" alt="Model Desk desktop card">

**总览** 显示 GPU 温度、功耗、专用显存、CPU 和系统内存。可用指标取决于硬件与驱动。在设置中调整置顶、透明度和刷新频率。

**运行后端** 查看 Xinference、ComfyUI 和 vLLM 的连接状态。配置对应环境后，可预览支持的启动参数与内存预算，再加载模型。llama.cpp 等引擎需要匹配的运行环境。

**任务与记录** 查看扫描、哈希计算和模型启停进度。关闭卡片会收起到托盘。通过菜单退出或运行 `Stop Model Desk.cmd`，独立推理后端可继续运行。

**LoRA 后训练** 从总览进入，先检查数据和环境，再预览计划。开始训练前请阅读 [LoRA Studio 说明](tools/lora-studio/README.md)。

<br clear="right">

## 工作空间与故障排查

- **端口占用** 在解压目录运行下方命令，随后访问 `http://127.0.0.1:8875`。退出自定义实例时使用相同参数并追加 `--exit`。
- **服务未连接** 查看 `data/desktop.log` 与 `data/manager.log`。管理服务仅监听本机回环地址。
- **迁移和隐私** 保留 `shared/`、`configs/` 和 `data/`。提交问题前请遮盖令牌和私人路径，避免分享 `configs/private/` 或完整状态响应。

```powershell
& ".\Model Desk.exe" --workspace "$PWD" --port 8875
```

## Codex 与开发

将整个 [skills/model-desk](skills/model-desk/SKILL.md) 目录复制到 `~/.codex/skills/`，保留 `references/`。可让 Codex 检查工作空间、诊断后端或核对模型组件。

从源码构建时，将便携包的 `tools/python/` 复制到仓库相同位置。在 Windows 11 ARM64 的项目根目录执行以下命令。构建输出为根目录的 `Model Desk.exe`，请先退出同目录的运行实例。

```powershell
.\tools\python\python.exe -B -m unittest discover -s manager/tests
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\manager\desktop\build.ps1
```

[模型安装](MODEL_INSTALLATION.md) · [工作空间与构建](docs/workspace.md) · [测试](tests/README.md) · [反馈问题](https://github.com/Hearts-miku/Model-Desk/issues)
