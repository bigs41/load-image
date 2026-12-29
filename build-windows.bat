@echo off
cd /d "%~dp0"
set "PROJECT_ROOT=%CD%"
if not exist "venv\Scripts\python.exe" python -m venv venv
if errorlevel 1 exit /b 1
"venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1
set "DATA_ROOT=%PROJECT_ROOT%\dist\LoadImage"
set "VERSION="
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss-fff"') do set "VERSION=%%i"
if not defined VERSION exit /b 1
set "STAGE_ROOT=%PROJECT_ROOT%\build\package-stage\%VERSION%"
if exist "%STAGE_ROOT%" exit /b 1
if exist "%DATA_ROOT%\app\%VERSION%" exit /b 1

"venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onedir --name LoadImage --distpath "%STAGE_ROOT%" --collect-all selenium --hidden-import scraper --hidden-import translate gui.py
if errorlevel 1 exit /b 1
if not exist "%DATA_ROOT%\app\%VERSION%" mkdir "%DATA_ROOT%\app\%VERSION%"
robocopy "%STAGE_ROOT%\LoadImage" "%DATA_ROOT%\app\%VERSION%" /E /NFL /NDL /NJH /NJS
if errorlevel 8 exit /b 1
powershell -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%\set-launcher.ps1" -ProjectRoot "%PROJECT_ROOT%" -TargetExe "%DATA_ROOT%\app\%VERSION%\LoadImage.exe"
if errorlevel 1 exit /b 1
echo Built: dist\LoadImage\app\%VERSION%\LoadImage.exe
echo Default user files: Documents\LoadImage\downloads and Documents\LoadImage\output
