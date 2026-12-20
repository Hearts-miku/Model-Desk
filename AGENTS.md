# Model Desk 工作空间指引

本工作空间用于管理本地 AI 模型，根目录为 `D:\AI models`。

涉及模型下载、安装、迁移、注册、ComfyUI 工作流依赖或模型套件展示时，先阅读根目录的 [MODEL_INSTALLATION.md](MODEL_INSTALLATION.md)，再执行操作。

- 模型权重统一保存在 `shared/`；按安装指南区分完整模型目录和 ComfyUI 拆分组件。
- 以 `configs/comfyui-model-paths.yaml` 的实际映射为准；新增目录不代表 ComfyUI 自动识别。
- 下载前核对模型来源、版本、所需文件及当前 Windows ARM64 推理后端兼容性。只安装本次用户指定的模型及必要组件。
- 沿用现有模型文件名与配置，复用经过核对的共用组件。安装完成后扫描工作台并检查模型和组件状态。
- 若修改 `manager/` 源码，正式桌面程序需要重新构建并重启才能使用新的内嵌代码；不要修改 `data/desktop-runtime/` 中释放的副本。
- 用户当前明确指令优先于文档。此文件不要求对已获授权的普通下载、目录创建、接入或验证反复请求确认。

日常使用和开发说明见 [README.md](README.md)。
