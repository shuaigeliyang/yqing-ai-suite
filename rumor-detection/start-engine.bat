@echo off
title Rumor Detection Engine Console :8300
cd /d "%~dp0"
set PY=D:\ano\envs\venv_ml\Scripts\python.exe

rem ---------- already running? ----------
netstat -ano | findstr LISTENING | findstr ":8300 " >nul 2>&1
if %errorlevel%==0 (
  echo [SKIP] Engine already running on :8300
  start "" "http://127.0.0.1:8300"
  %SystemRoot%\System32\timeout.exe /t 2 /nobreak >nul
  exit /b 0
)

if not exist ".env" (
  echo [WARN] .env not found - RAG screening needs ZHIPUAI_API_KEY
  pause
)

echo [START] Engine Console -> http://127.0.0.1:8300   (SPA: screen/deep/batch/history/stats)
echo [INFO]  Login uses platform accounts (admin/auditor), or use offline mode.
echo [INFO]  Close this window to stop the service.
start "" powershell -NoProfile -Command "Start-Sleep 6; Start-Process 'http://127.0.0.1:8300'"
"%PY%" -m uvicorn app_api:app --host 127.0.0.1 --port 8300
pause
