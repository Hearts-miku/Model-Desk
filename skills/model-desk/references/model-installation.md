# 模型安装与验收

## 确认安装范围

先读目标工作空间的 `MODEL_INSTALLATION.md`。以官方模型卡、具体版本和目标工作流核对精度、权重分片、配置、分词器、编码器、VAE、适配器或自定义节点。列清上游文件、用途和最终路径。确认磁盘空间、已装资产和 Windows ARM64 / NVIDIA CUDA 的实际引擎、精度与算子支持，只下载用户所选方案的必需文件。使用现有独立后端环境及 `configs/*-lock.txt`，按需处理新增依赖。

## 放置与识别

| 资产 | 工作空间路径与约定 |
| --- | --- |
| 语言、视觉、音频、向量、重排 | `shared/llm`、`shared/vision`、`shared/audio`、`shared/embedding`、`shared/rerank` 下各自的独立模型目录。可用 `<发布者>--<模型名>` 命名。保留配置、分片索引、分词器、处理器与模型相对布局。 |
| GGUF | 对应类别下独立目录，保留分片名，按实际引擎补齐视觉投影等辅助文件。 |
| 完整 Diffusers | `shared/image/diffusers/<模型目录>`，保留 `model_index.json` 和组件子目录。先确认目标加载器支持完整管线。其他完整视频管线归 `shared/video/<模型目录>`，以实际后端支持为准。 |
| ComfyUI 拆分组件 | 按加载器目录键和 `configs/comfyui-model-paths.yaml` 安装。保留上游文件名，按配置使用组件目录，避免额外的 `split_files/` 层。 |

本机映射核对时注意以下路径。新增键以节点实际支持为准。

| 组件 | 路径 |
| --- | --- |
| `diffusion_models`、`text_encoders`、`loras` | 分别在 `shared/image/` 与 `shared/video/` 下同名目录 |
| `vae` | 图像和视频共用 `shared/image/vae` |
| `checkpoints`、`controlnet`、`upscale_models`、`embeddings` | `shared/image/` 下同名目录。这里的 `embeddings` 用于图像 Textual Inversion。 |
| `clip_vision`、`audio_encoders` | `shared/vision/clip_vision`、`shared/audio/audio_encoders` |
| `latent_upscale_models`、`frame_interpolation` | `shared/video/` 下同名目录。额外节点仍应核对其实际加载路径。 |

- 将大型下载暂存到 `cache/model-downloads/<模型目录>`，显式指定下载位置与缓存。完整性确认后再放正式位置，避免扫描未完成的权重。移动前检查源和目标的绝对路径。扫描器会跳过符号链接和目录联接。
- 仅在独立模型目录按需写 `model.meta.json`。支持 `name`、`type`、`source`、`version`、`quantization`。套件的跨目录关系由源码定义，公共组件目录应保留给多个模型使用。
- 共用编码器或 VAE 先核对来源、版本、精度及内容，再复用。遇到同名异内容时，保留已有文件，选择加载器支持的隔离方式并核对工作流与索引规则。部分套件依赖直接父目录名，调整子目录后检查套件展示。
- 新组件类型先从已安装的 ComfyUI 或节点源码确认目录键和格式，再按需更新映射。自定义节点位于 `data/comfyui/custom_nodes/`，依赖安装到对应环境。工作流放到 `data/comfyui/user/` 下实际用户的 `workflows/`。映射或节点需要重启时先检查队列，重启后检查具体加载器的文件选项。

## 工作台接入

- 单文件和完整模型由扫描规则识别。精确文件名套件见 `manager/model_suites.py`，当前源码有 Qwen-Image-2.1 / Turbo、LTX-2.5 Distilled 与 SeedVR2 的规则。未匹配的组件可能单独出现。新增套件按任务要求区分主模型、精度、必需与可选组件，验证缺失提示、共享文件去重和旧索引迁移。
- 套件展示和一键启停各有入口。新增一键控制时核对 `manager/model_control.py` 的加载配方和 `manager/comfy_control.py` 的控制节点。测试新增行为并按 [排错与维护](maintenance.md) 验证桌面版本。Xinference 仅在其支持指定引擎、模型类型和格式时使用扫描到的本地模型。

## 验收与记录

安装后点击“扫描模型库”或用 [扫描 API](maintenance.md#扫描-api)，确认目标模型、实际路径、精度、分片与组件状态。需要验证后端识别时，检查对应的 ComfyUI 加载节点或 Xinference 配置及模型列表。用户要求实际运行时，以最小输入验证加载和推理并记录输出。只安装或扫描时，报告实际完成的阶段。

按需在 `data/model-installations/` 保存安装记录。记下仓库 ID、revision、精度、后端、文件来源和路径、校验依据、组件关系、索引和推理验证结果。凭据留在本机认证配置中。
