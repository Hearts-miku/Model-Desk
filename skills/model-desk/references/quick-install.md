# 便携版安装和验证

1. 在实际解压目录读取 AGENTS.md、MODEL_INSTALLATION.md 和本目录的 model-installation.md。核对版本、硬件、空闲空间、端口和已有服务。不要打印完整 API 状态。只有源码时先获取对应发行 ZIP 并按发布页 SHA-256 校验。不要从 data/desktop-runtime 运行安装器。
2. 在工作空间根目录用 PowerShell 执行以下离线检查。命令只检查便携文件和工具。失败时先检查是否完整解压以及平台是否为 Windows 11 ARM64。

~~~powershell
.\tools\python\python.exe .\manager\install_backends.py check
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\lora-studio\setup_env.ps1 -CheckOnly
~~~

3. 只需整理已有模型时直接启动 Model Desk.exe，添加额外目录并扫描即可。若用户需要推理，先核对现有后端、驱动和 CUDA 兼容性。已有后端优先验证连接。新环境只选所需的一条命令，使用独立可写的新目录。安装会访问 PyPI、NVIDIA 软件源，ComfyUI 还需 GitHub，可能下载数 GB 依赖。不要同时运行安装器。先核对锁文件和模型来源再估算容量。

~~~powershell
# 图像、音视频工作流
.\tools\python\python.exe .\manager\install_backends.py setup comfyui
# 模型服务
.\tools\python\python.exe .\manager\install_backends.py setup xinference
# 仅在需要训练时单独安装
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\lora-studio\setup_env.ps1
~~~

4. 后端使用各自的 tools/backends/<名称>/env，依赖按 configs 中对应锁文件安装。缓存放在工作空间 cache 下。安装器只登记通过导入及 CUDA 分配检查的环境。缺少兼容 wheel 时记录包名和平台，核对来源与校验值后可把匹配的 wheel 放入 cache/installers 再试。保留原环境，不要手填 ready。首次使用 Xinference 需单独初始化管理员并配置仅限本机的服务凭据，先检查 configs/private 权限，已有账号不得覆盖。参考 [维护指南](maintenance.md)。
5. 在后端页启动所选服务，核对本机实例及接口。ComfyUI 检查 /system_stats 和所需节点，Xinference 用授权访问 /v1/models。按 [模型安装与验收](model-installation.md) 处理权重。核对任务队列，一次只运行一个推理请求。记录文件、索引、后端、实际输出四项结果。LoRA 环境检查不等于完成训练。
6. 用户要求将客户端改为本地 AI 时，先记录原配置，确认目标客户端和模型 UID，验证本地端点确实兼容后再切换并复测。失败时恢复原配置。仅安装工作台不会自动切换客户端。
