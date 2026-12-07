@echo off
chcp 65001 >nul
cd /d "%~dp0"

REM 优先用打包好的 EXE，否则走开发模式
if exist "dist\古生物简报.exe" (
    start "" "dist\古生物简报.exe"
) else (
    set PYTHONIOENCODING=utf-8
    python main.py
    if errorlevel 1 pause
)
