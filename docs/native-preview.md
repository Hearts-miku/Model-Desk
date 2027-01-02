# Model Desk Standard · Windows ARM64 本地预览

完整解压到新的可写目录。不要覆盖已有安装。双击 Model Desk.exe，从卡片打开网页管理。
将语言模型 GGUF 和全部分片放在 shared/llm/模型名/，扫描模型库，打开配置启动。
选择 llama.cpp，核对模型名、量化、上下文、GPU 层数，填写唯一 UID，保存并启动。
本版一次运行一个 GGUF 文本模型。停止后再换模型。模型权重和 GPU 驱动另备。

在启动配置中复制 API Key。兼容客户端使用 http://127.0.0.1:18083/v1 和上述 UID。
密钥保存在 configs/private/native-server.key，不要分享。工作台端口 8765 不用于推理。
必须保持工作台运行。退出前请先停止模型。启动失败时检查端口占用及 data/llamacpp-native 日志。
关闭工作台并移走 configs/native-gguf.enabled 可恢复旧启动路径，需要另装并启用 Xinference。

Local preview for Windows ARM64. Extract into a fresh folder. Scan a text GGUF in shared/llm,
configure llama.cpp and start one model. Copy its API key from the launch editor.
Use http://127.0.0.1:18083/v1 with the configured UID. Stop the model before quitting.
