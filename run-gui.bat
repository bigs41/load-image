@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" python -m venv venv
if errorlevel 1 goto failed
"venv\Scripts\python.exe" -c "import tkinter, requests, bs4, selenium" >nul 2>&1
if errorlevel 1 (
    "venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
start "" "venv\Scripts\pythonw.exe" "gui.py"
exit /b 0
:failed
echo Unable to prepare Python environment.
pause
exit /b 1
