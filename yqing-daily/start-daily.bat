@echo off
chcp 65001 >nul
title Yqing Daily Report :8500
cd /d "%~dp0"
set MYSQL=C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe
set JAR=target\yqing-daily-1.0.0.jar

rem ---------- credentials: secrets.local.bat (gitignored; template = secrets.local.bat.example) ----------
if exist secrets.local.bat call secrets.local.bat
if "%ZHIPUAI_API_KEY%"=="" echo [WARN] ZHIPUAI_API_KEY not set - AI report will fall back to rule template

rem ---------- already running? ----------
netstat -ano | findstr LISTENING | findstr ":8500 " >nul 2>&1
if %errorlevel%==0 (
  echo [SKIP] Daily service already running on :8500
  start "" "http://127.0.0.1:8500"
  %SystemRoot%\System32\timeout.exe /t 2 /nobreak >nul
  exit /b 0
)

rem ---------- preflight ----------
where java >nul 2>&1
if not %errorlevel%==0 (
  echo [ERROR] java not found in PATH
  pause & exit /b 1
)
if not exist "%JAR%" (
  echo [ERROR] %JAR% not found. Build first:  mvn package -DskipTests
  pause & exit /b 1
)
netstat -ano | findstr LISTENING | findstr ":3306 " >nul 2>&1
if not %errorlevel%==0 (
  echo [ERROR] MySQL not running on :3306. Start service MySQL80 first.
  pause & exit /b 1
)

rem ---------- ensure database (idempotent) ----------
if "%MYSQL_PASSWORD%"=="" (
  echo [WARN] MYSQL_PASSWORD not set - skip database init
) else (
  "%MYSQL%" -uroot -p%MYSQL_PASSWORD% -e "source sql/init.sql" >nul 2>&1
  if not errorlevel 1 (echo [OK] Database ready) else (echo [WARN] DB init returned non-zero, continuing...)
)

netstat -ano | findstr LISTENING | findstr ":8400 " >nul 2>&1
if %errorlevel%==0 (echo [OK] Platform :8400 online) else (echo [WARN] Platform :8400 offline - report will be a degraded one)

echo [START] Daily report service -> http://127.0.0.1:8500
echo [INFO]  Click "Generate Today Report" on the page. Close this window to stop.
start "" powershell -NoProfile -Command "Start-Sleep 6; Start-Process 'http://127.0.0.1:8500'"
java -jar "%JAR%"
pause
