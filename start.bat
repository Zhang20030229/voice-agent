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
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8320
pause
