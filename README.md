# Model Desk

简体中文 · [English](README.en.md) &nbsp; | &nbsp; [下载 Windows ARM64 便携版](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip) · [所有版本](https://github.com/Hearts-miku/Model-Desk/releases) · [MIT](LICENSE)

**Windows 11 ARM64 上的本地 AI 模型工作台。** 在网页里整理模型、检查分片、配置推理后端，跑任务时用桌面卡片随时查看 GPU 和内存占用。

便携版支持中英文切换。桌面卡片右上角点击 **English**，也可在设置中选择界面语言。Model Desk 网页和 LoRA Studio 在右上角选择语言。三个界面分别记住选择，默认使用简体中文。

![网页总览，显示模型数量、资源占用与后端状态](docs/screenshots/overview.png)

截图来自 RTX Spark N1X 上运行的便携版。模型列表使用演示文件，资源读数来自实际设备。

## 三步启动

![下载安装包、叫 AI、替换成本地的 AI 模型](docs/quick-install/zh.png)

**让 AI 协助安装** · 解压后在便携包目录打开 Codex，输入「请读取 skills/model-desk/SKILL.md，按 AI 快速安装流程检查这台电脑，先给我一个适合的本地模型和后端方案」。[完整提示词](skills/model-desk/SKILL.md#ai-快速安装) · [离线检查与可选后端安装](skills/model-desk/references/quick-install.md)

只整理已有模型时，直接按照下面的步骤启动即可。

1. 下载 [v0.10.1 ZIP](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip)（约 38 MiB），将整个压缩包解压到可写的新目录，例如 `D:\ModelDesk`。GitHub 自动生成的 Source code 压缩包只含源码。
2. 双击 **Model Desk.exe**。首次启动会在 `data/` 展开运行时。桌面卡片连接成功后，可从菜单打开[网页管理](http://127.0.0.1:8765)。
3. 将已有模型放入对应目录，例如 `shared/llm/MyModel/model.gguf`，点击 **扫描模型库**。即使没有安装推理后端，也可以查看资源、搜索模型和检查文件。

便携版包含 ARM64 Python、桌面卡片、网页管理、LoRA Studio 界面和 Codex Skill。需要 .NET Framework 4.8.1。EXE 未签名，发布目标为 Windows ARM64，未验证 x64。

> 模型权重、推理后端、GPU 驱动和训练依赖需另行准备。扫描成功只表示文件已被识别，实际加载取决于后端、模型格式和可用内存。

<details>
<summary>校验下载文件 · SHA-256</summary>

```powershell
Get-FileHash .\Model-Desk-0.10.1-windows-arm64.zip -Algorithm SHA256
```

`7cae0fb54a4ff7e026b88d68debf238caaef3a9b735e786207a818829068d7d0`

</details>

## 模型库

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
