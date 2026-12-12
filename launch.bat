@echo off
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
    echo Secretary needs the "uv" tool, which was not found on this computer.
    echo Install it from https://docs.astral.sh/uv/ and run this file again.
    pause
    exit /b 1
)
echo Starting Secretary. Your browser will open in a moment.
echo Keep this window open while you work; close it to stop the program.
uv run secretary
pause
