@echo off
rem Set workspace to the directory of this script
set "WORKSPACE=%~dp0"
set "LORA_STUDIO_WORKSPACE=%WORKSPACE%"
rem Launch LoRA Studio hidden and open browser
"%~dp0tools\python\python.exe" "%~dp0tools\lora-studio\launch.py" --open
