---
name: model-desk
description: 使用和维护 Windows ARM64 上的 Model Desk 本地模型工作台，包括桌面与网页操作、模型扫描、Xinference 与 ComfyUI 启停、启动参数与资源排错，以及模型安装、套件接入和桌面更新。适用于明确涉及 Model Desk 的任务。
---

# Model Desk

在用户指定的 Model Desk 工作空间操作。本机默认是 `D:\AI models`。执行操作前核对目标根目录与实例。新机器、迁移后或自定义端口的实例以实际配置为准。需要启停、安装或卸载时，先看任务和相关后端队列，再操作指定的模型或服务。

## 按任务读取

- 桌面与网页入口、扫描、筛选、模型与后端启停、LoRA 后训练、任务与导出，读 [日常操作](references/operations.md)。
- 下载、安装、迁移、注册、ComfyUI 工作流依赖或套件展示，先读工作空间的 `AGENTS.md` 和 `MODEL_INSTALLATION.md`，再读 [模型安装与验收](references/model-installation.md)。
- 本机 API、加载排错、引擎配置和更新桌面程序，读 [排错与维护](references/maintenance.md)。

## 在工作空间核实

- `README.md` 汇集使用说明与构建步骤。当前的目录映射、套件、后端参数分别核对 `configs/comfyui-model-paths.yaml`、`manager/model_suites.py` 与 `manager/model_control.py`、实时设置与引擎配置。源码支持某项能力时，仍需核对正式 EXE 是否包含所需版本。
- `shared/` 保存正式权重。完整管线保留目录结构，ComfyUI 拆分文件按实际加载器映射放置。工作台扫描、后端发现、模型加载与推理验证各有独立证据，按实际完成的阶段报告。
- 工作台与推理后端是独立进程。模型路径、实例和待处理任务均检查无误后再写状态。仅在当前授权范围内加载模型、改配置、替换程序或删除文件。令牌与 `configs/private/` 中的凭据应只在认证所需范围内使用。
- `manager/` 是维护入口。正式桌面程序使用构建时内嵌版本，源码更新需构建并重新启动。`data/desktop-runtime/` 是 EXE 释放的运行副本，修改应回到源码。
