@echo off
chcp 65001 >nul
title Yqing Business Platform :8400
cd /d "%~dp0"
set MYSQL=C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe
set JAR=target\yqing-platform-1.0.0.jar

rem ---------- credentials: secrets.local.bat (gitignored; template = secrets.local.bat.example) ----------
if exist secrets.local.bat call secrets.local.bat
if "%MYSQL_PASSWORD%"=="" echo [WARN] MYSQL_PASSWORD not set (secrets.local.bat missing?) - db init will be skipped

rem ---------- already running? ----------
netstat -ano | findstr LISTENING | findstr ":8400 " >nul 2>&1
if %errorlevel%==0 (
  echo [SKIP] Platform already running on :8400
  start "" "http://127.0.0.1:8400"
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

netstat -ano | findstr LISTENING | findstr ":8300 " >nul 2>&1
if %errorlevel%==0 (echo [OK] Engine :8300 online) else (echo [TIP] Engine :8300 offline - submissions will fall back to MANUAL queue)

echo [START] Platform -> http://127.0.0.1:8400   (admin/admin123  or  auditor/audit123)
echo [INFO]  Close this window to stop the service.
start "" powershell -NoProfile -Command "Start-Sleep 8; Start-Process 'http://127.0.0.1:8400'"
java -jar "%JAR%"
pause
