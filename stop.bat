@echo off
setlocal enabledelayedexpansion
title Velocity - Stop

echo(
echo   Stopping Velocity (UI :5273 and DuckDB engine)...
echo(

REM stop the Docker engine if present
where docker >nul 2>nul
if not errorlevel 1 (
  pushd "%~dp0"
  docker compose stop >nul 2>nul
  popd
  echo   Docker engine stopped.
)

set "found="
for %%P in (5273 8000) do (
  for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%%P" ^| findstr "LISTENING"') do (
    if not "%%p"=="0" (
      set "found=1"
      echo   Terminating PID %%p ^(port %%P^)
      taskkill /F /PID %%p >nul 2>nul
    )
  )
)

taskkill /FI "WINDOWTITLE eq Velocity Dev Server*" /T /F >nul 2>nul
taskkill /FI "WINDOWTITLE eq Velocity Engine*" /T /F >nul 2>nul

if not defined found (
  echo   UI was not running.
) else (
  echo   Velocity stopped.
)

echo(
ping -n 3 127.0.0.1 >nul
exit /b 0
