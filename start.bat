@echo off
setlocal enabledelayedexpansion
title Velocity Launcher
cd /d "%~dp0"

echo(
echo   ============================================
echo     VELOCITY DESIGNER  -  D'Decor Data Platform
echo   ============================================
echo(

where npm >nul 2>nul
if errorlevel 1 (
  echo   [ERROR] Node.js / npm was not found on your PATH.
  echo           Install Node 18+ from https://nodejs.org and try again.
  echo(
  pause
  exit /b 1
)

REM ----------------------- backend DuckDB engine (Docker) -----------------------
where docker >nul 2>nul
if not errorlevel 1 (
  echo   Starting DuckDB engine in Docker ^(first run builds the image, ~2 min^)...
  pushd "%~dp0"
  docker compose up -d --build api
  popd
) else (
  if exist "%~dp0backend\.venv\Scripts\python.exe" (
    echo   [Docker not found] Falling back to local Python engine...
    netstat -ano | findstr ":8000" | findstr "LISTENING" >nul 2>nul
    if errorlevel 1 start "Velocity Engine" cmd /c "cd /d %~dp0backend ^&^& set VELOCITY_DATA=app\data ^&^& .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
  ) else (
    echo   [note] Neither Docker nor a Python venv found - browser-engine mode only.
  )
)

REM --------------------------- frontend UI ----------------------------
cd /d "%~dp0frontend"
if not exist "node_modules\" (
  echo   Installing frontend dependencies ^(first run^)...
  call npm install
  if errorlevel 1 (
    echo   [ERROR] npm install failed. See the messages above.
    pause
    exit /b 1
  )
)

netstat -ano | findstr ":5273" | findstr "LISTENING" >nul 2>nul
if not errorlevel 1 (
  echo   UI already running on http://localhost:5273
  start "" http://localhost:5273
  ping -n 3 127.0.0.1 >nul
  exit /b 0
)

echo   Starting the UI on http://localhost:5273 ...
echo   ^(leave the server windows open; run stop.bat to shut everything down^)
echo(
start "Velocity Dev Server" cmd /c "npm run dev"

set /a tries=0
:waitloop
ping -n 2 127.0.0.1 >nul
powershell -NoProfile -Command "try{(New-Object Net.Sockets.TcpClient).Connect('localhost',5273);exit 0}catch{exit 1}" >nul 2>nul
if errorlevel 1 (
  set /a tries+=1
  if !tries! lss 40 goto waitloop
  echo   [WARN] UI did not respond yet - opening the browser anyway.
)

start "" http://localhost:5273
echo(
echo   Velocity is up. You can close this launcher window.
ping -n 4 127.0.0.1 >nul
exit /b 0
