@echo off
chcp 65001 >nul
cd /d D:\app1\paopao_pet_gateway
"C:\Users\zuo'yu\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" gateway.py
echo.
echo 网关已退出。按任意键关闭这个窗口。
pause >nul
