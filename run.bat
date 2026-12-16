@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist "python\python.exe" (
  echo [ERROR] Не найдена переносимая среда python\python.exe
  pause
  exit /b 1
)

python\python.exe app.py %*
if errorlevel 1 pause
