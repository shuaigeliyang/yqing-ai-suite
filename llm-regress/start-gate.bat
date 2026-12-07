@echo off
title LLM Regress Gate Console :8600
cd /d "%~dp0"
set PY=D:\ano\envs\venv_ml\Scripts\python.exe

rem ---------- already running? ----------
netstat -ano | findstr LISTENING | findstr ":8600 " >nul 2>&1
if %errorlevel%==0 (
  echo [SKIP] Gate console already running on :8600
  start "" "http://127.0.0.1:8600"
  %SystemRoot%\System32\timeout.exe /t 2 /nobreak >nul
  exit /b 0
)

if not exist "webapp.py" (
  echo [ERROR] webapp.py not found in this directory.
  pause & exit /b 1
)

echo [START] Gate console -> http://127.0.0.1:8600
echo [INFO]  Viewing history reports needs nothing extra.
echo [INFO]  Live runs: TARGET=svm costs nothing; TARGET=rag needs .env key + engine deps.
echo [INFO]  Close this window to stop the service.
start "" powershell -NoProfile -Command "Start-Sleep 5; Start-Process 'http://127.0.0.1:8600'"
"%PY%" -m uvicorn webapp:app --host 127.0.0.1 --port 8600
pause
