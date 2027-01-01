@echo off
cd /d "%~dp0"
set "PYW=pythonw"
if exist "%~dp0..\gateway\.venv\Scripts\pythonw.exe" set "PYW=%~dp0..\gateway\.venv\Scripts\pythonw.exe"
if defined PAOPAO_PYTHONW set "PYW=%PAOPAO_PYTHONW%"
start "" "%PYW%" "%~dp0paopao_pet.py"
