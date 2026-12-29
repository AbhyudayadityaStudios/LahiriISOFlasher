@echo off
rem Builds dist\LahiriISOFlasher.exe using the packages in .venv
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup.bat first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" build.py
pause
