# 工作空间与开发说明

[返回项目首页](../README.md)

## EXE 二次开发与构建

后端可调默认值现独立保存在 `configs/engine-defaults.json`；字段与生效时机见 [配置说明](../configs/engine-defaults.README.md)。首次更新到支持此文件的程序后，修改已支持的缓存与批大小参数无需再次替换 EXE，也不会自动重启模型。模型上下文与 KV 精度等继续通过工作台保存到 `configs/manager.json`。新增功能或修改程序逻辑仍需构建。

原生卡片代码位于 `manager/desktop/Desktop.cs`，布局在 `Card.xaml`。使用 Windows 自带的 .NET Framework 编译器，将界面、图标、Python 与后端打包成约 10 MB 的单个 EXE：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "D:\AI models\manager\desktop\build.ps1"
```

重新构建前先退出正在运行的卡片。程序资源按内容哈希释放，升级不会覆盖模型或配置；旧版运行时保留在 data 中，方便回退。可从“打开网页管理”继续使用原先的网页页面。

## 目录

```text
shared/llm/          语言模型（GGUF 或完整 Hugging Face 目录）
shared/vision/       视觉理解模型
shared/image/        图片生成模型、Diffusers 管线
shared/video/        视频模型
shared/audio/        语音、音频模型
shared/embedding/    向量模型
shared/rerank/       重排模型
xinference/         Xinference 注册、认证、缓存与日志
cache/              下载工具缓存（本程序不下载模型）
configs/manager.json 端点、GPU 预留与模型启动配置
data/               SQLite 历史、轮转日志
manager/            可二次开发的程序源码
tools/python/       官方 Python 3.13.9 ARM64 便携运行时
tools/backends/     Xinference / ComfyUI 独立运行环境与源码
configs/private/   受 NTFS 权限保护的本机登录信息与管理密钥
```

手动下载模型到对应目录后点击“扫描模型库”。未检测到模型时保持空白，程序不提供假数据或预置权重。

扫描整个根目录，跳过 tools / manager / data / configs / cache、环境目录、符号链接与目录联接。不执行或反序列化模型文件。GGUF 按量化文件分组并聚合分片；普通 Safetensors / PyTorch 等按目录分组；Diffusers 按 model_index.json 聚合管线。分片检查依赖 GGUF 命名或 HF 索引；“已索引”不等于验证权重内容或模型可运行。下载完成后再扫描。SHA-256 是本地指纹，没有上游基准时不宣称来源校验通过。

### 模型套件与组件

套件规则位于 `manager/model_suites.py`，通过准确文件名匹配，支持 BF16 / INT8 主模型和配套编码器。不同主模型版本保留独立套件；共用编码器或 VAE 时，总览磁盘占用按文件去重。未识别的 ComfyUI 组件按单个文件保留，避免将同一目录内不相关模型合并。后续模型可在该模块添加组件规则。

可在权重所在目录写 `model.meta.json`，例如：

```json
{"name":"自定义显示名称","type":"audio","source":"上游地址","version":"版本号","quantization":"FP16"}
```

允许类型：llm、vision、image、video、audio、embedding、rerank、unknown。

## 后端接入

打开卡片的“后端”页可启动、停止、打开界面和查看日志。退出卡片会保留已启动的推理后端；重启电脑后，在卡片中点击对应后端的“启动”。没有设置系统开机自启动。后端有已加载模型、运行或排队任务时，停止操作会被拒绝；管理器只终止自己创建的进程树。

### Xinference

默认地址为 http://127.0.0.1:9997 。新版默认要求认证，请先初始化管理员账号。卡片中的“登录信息”会打开 `configs/private/xinference-login.json`，其中是浏览器登录使用的账号和随机密码；可在 Xinference 界面中修改密码。不要把 private 目录提交到代码仓库或分享给别人。

管理器使用独立服务账号的 API Key，仅授予 `models:list`、`models:read`、`models:write`，不具备用户管理权限。密钥保存在受限目录，不通过 `/api/state` 或导出接口返回；仅发送到绑定的 127.0.0.1:9997 端点。修改管理员密码不会影响这个专用密钥。适配器使用 `GET /v1/models`、`POST /v1/models`、`DELETE /v1/models/{uid}`。

启动器设置 `XINFERENCE_HOME`、Hugging Face / ModelScope 缓存目录和离线变量，并关闭模型虚拟环境自动安装。所有数据留在本工作空间；启动不会预加载模型。后续手动下载时，请一并下载 tokenizer、配置和必要的辅助文件。

在模型详情中填写后端支持的 model_name、model_type、model_engine、model_format、量化/大小等参数。管理器强制使用已扫描的本地路径，禁止远程 model_path 和 trust_remote_code 参数。GGUF 传首个分片的路径，目录模型传目录。不同 Xinference 版本和模型引擎的 model_path 接受形式可能不同；适配集中在 manager/adapters.py。

执行加载前校验文件是否变化、重复 UID、最近 GPU 空闲内存和用户预算；内存不足则排队。加载请求响应后检查模型是否出现在后端列表；这不是推理测试。长请求超时后的任务可能已经在引擎端完成，不自动重试；先核对后端状态。所有加载任务串行，卸载可越过等待加载任务。该队列无法锁定外部应用资源，不能保证绝不 OOM。

### ComfyUI

默认 http://127.0.0.1:8188 。通过 `/system_stats` 和 `/queue` 监控服务及队列数量；工作流在 ComfyUI 自己的界面中编辑和执行。

ComfyUI 的模型目录映射见 [路径配置](../configs/comfyui-model-paths.yaml)。

## 二次开发

- `manager/core.py`：目录识别、资产索引、SQLite 任务与采样。
- `manager/telemetry.py`：系统采集，可新增 NVML、温度来源等。
- `manager/adapters.py`：后端协议与认证请求；新增引擎应隔离在这里。
- `manager/services.py`：本地后端进程守护、日志与 Windows Job 生命周期。
- `manager/app.py`：本机 HTTP API、串行任务执行、GPU 预算检查。
- `manager/web/`：无依赖中文 UI，添加页面直接编辑 HTML / CSS / JS。


测试命令及桌面验收步骤见 [测试说明](../tests/README.md)。
