@echo off
chcp 65001 >nul
cd /d %~dp0
title 遇己 · 声音分身
echo ============================================
echo   遇己 · 用你的声音陪你聊天
echo   服务地址: http://127.0.0.1:8320
echo   本地克隆引擎会自动启动（首次加载约 30-60 秒）
echo ============================================
start "" http://127.0.0.1:8320
rem 有 .venv 就用它（见 README「从零安装」），否则用 PATH 里的 python
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -m uvicorn backend.app:app --host 127.0.0.1 --port 8320
pause
