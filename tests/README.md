# 测试文件索引

## 自动回归

从项目根目录运行 `powershell -NoProfile -ExecutionPolicy Bypass -File tests/run-unit.ps1`。也可使用原命令 `tools/python/python.exe -B -m unittest discover -s manager/tests -v`。

回归测试保留在 `manager/tests/`，不改变现有导入和发现方式：

- [test_engine_defaults.py](../manager/tests/test_engine_defaults.py)
- [test_gpu_memory.py](../manager/tests/test_gpu_memory.py)
- [test_llamacpp.py](../manager/tests/test_llamacpp.py)
- [test_ltx_lifecycle.py](../manager/tests/test_ltx_lifecycle.py)
- [test_ltx_suite.py](../manager/tests/test_ltx_suite.py)
- [test_management_auth.py](../manager/tests/test_management_auth.py)
- [test_manager.py](../manager/tests/test_manager.py)
- [test_model_budget.py](../manager/tests/test_model_budget.py)
- [test_model_control.py](../manager/tests/test_model_control.py)
- [test_services.py](../manager/tests/test_services.py)
- [test_vllm.py](../manager/tests/test_vllm.py)
- [test_vllm_memory.py](../manager/tests/test_vllm_memory.py)
- [test_vllm_safe_load.py](../manager/tests/test_vllm_safe_load.py)

公共样例位于 [fixtures.py](../manager/tests/fixtures.py)：`uma_sample()` 每次返回独立的内存采样，`write_qwen_suite()` 生成微型套件文件。测试文件之间不互相导入样例。

## 桌面验收

以下脚本会操作界面与服务，需要单独准备测试环境。

- `desktop/test-desktop.ps1`：桌面卡片验收，需要先准备并启动 `-Workspace` 指定的隔离工作区。
- `desktop/test-backends.ps1`：正式桌面的后端操作验收。
- `desktop/test-suites.ps1`：单套件测试环境验收，需显式指定合适的工作区和端口。
