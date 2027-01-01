@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if defined PAOPAO_PYTHON set "PY=%PAOPAO_PYTHON%"
"%PY%" gateway.py
echo.
echo 网关已退出。按任意键关闭这个窗口。
pause >nul
