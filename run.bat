@echo off
rem Starts the app from .venv, asking for administrator rights (diskpart needs them).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup.bat first.
    pause
    exit /b 1
)
net session >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
".venv\Scripts\python.exe" main.py
if errorlevel 1 pause
