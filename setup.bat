@echo off
rem Creates the .venv folder and installs everything into it. Safe to run again.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" py -3.13 -m venv .venv
if not exist ".venv\Scripts\python.exe" goto nopython
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
if errorlevel 1 goto failed
echo.
echo Setup finished. Double-click run.bat to start the app.
pause
exit /b 0
:nopython
echo Could not create .venv. Install Python 3.13 from python.org, then try again.
pause
exit /b 1
:failed
echo Installing the packages failed. See the messages above.
pause
exit /b 1
