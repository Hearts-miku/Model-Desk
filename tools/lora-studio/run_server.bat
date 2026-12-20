@echo off
REM 启动 LoRA Studio 服务（隐藏窗口）
set PYTHONIOENCODING=utf-8
pushd "%~dp0"
"D:\AI models\tools\python\python.exe" -B server.py
popd
exit /B