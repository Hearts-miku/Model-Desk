---
name: model-desk
description: 使用和维护 Windows ARM64 上的 Model Desk 本地模型工作台，包括桌面与网页操作、模型扫描、Xinference 与 ComfyUI 启停、启动参数与资源排错，以及模型安装、套件接入和桌面更新。适用于明确涉及 Model Desk 的任务。
---

# Model Desk

## AI 快速安装

解压完整的 Windows ARM64 便携包，在该目录打开 Codex，复制以下提示词。若未安装 Skill，请让助手直接读取本文件。纯网页聊天助手只能指导操作，自动检查需要本机文件和命令执行权限。

> 请读取当前目录的 skills/model-desk/SKILL.md，帮我安装并验证 Model Desk。先做离线检查，确认系统架构、GPU、驱动、内存、剩余磁盘和已有模型。优先复用已有环境，问清我想做什么，推荐一个兼容的后端和一个适合我的模型。说明下载来源、大小、目标路径和风险。已授权的操作直接继续，未授权的大文件下载、覆盖和切换现有服务先问我。安装后检查目录扫描、后端连接并用最小请求验证推理，逐项报告成功、失败和未验证的步骤。不要泄露密钥或改动我原来的模型。

**English prompt**

> Read skills/model-desk/SKILL.md in this extracted folder and help me set up Model Desk. Check Windows architecture, GPU, drivers, memory, disk and existing models offline. Ask about my use case. Recommend one compatible backend and model with sources, sizes, paths and risks. Reuse existing installations. Ask before any unapproved large download, overwrite or service switch. Verify indexing, connectivity and a minimal inference separately. Report failures and skipped checks. Keep credentials private and preserve existing models.

执行快速安装时先定位包含 `Model Desk.exe` 的真实目录，读取 [安装步骤](references/quick-install.md)。如果 Skill 已复制到用户技能目录，从用户指定的工作空间读取项目文档和执行命令。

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
