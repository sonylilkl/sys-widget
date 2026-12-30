@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0widget.py" %*
  exit /b 0
)

where pythonw.exe >nul 2>nul
if not errorlevel 1 (
  start "" pythonw.exe "%~dp0widget.py" %*
  exit /b 0
)

where python.exe >nul 2>nul
if not errorlevel 1 (
  start "" /min python.exe "%~dp0widget.py" %*
  exit /b 0
)

echo Python 3 was not found. Install Python 3.12 x64 and run start.bat again.
pause
exit /b 1
