@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run the Windows setup in README.md first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m backend.launcher
if errorlevel 1 (
    pause
    exit /b 1
)
