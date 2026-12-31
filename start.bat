@echo off
chcp 65001 >nul
cd /d %~dp0
title Yuji Voice
echo ============================================
echo   Yuji - chat with your own voice
echo   URL  http://127.0.0.1:8320
echo   The local voice-clone engine starts by itself (first load ~30-60 s)
echo ============================================
start "" http://127.0.0.1:8320
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -m uvicorn backend.app:app --host 127.0.0.1 --port 8320
pause
