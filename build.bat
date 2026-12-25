@echo off
rem Makes "dist\SF Meta Exporter.exe". Double-click this file, or run it in a terminal.
cd /d "%~dp0"

if not exist venv\Scripts\python.exe (
    echo Making a clean Python folder...
    py -3 -m venv venv 2>nul || python -m venv venv
)
if not exist venv\Scripts\python.exe (
    echo.
    echo Python was not found. Install it from https://www.python.org/downloads/ and start this file again.
    pause
    exit /b 1
)

echo Installing the packages...
venv\Scripts\python -m pip install --quiet --upgrade pip
venv\Scripts\python -m pip install --quiet -r requirements-build.txt || goto failed

echo Building the exe. This takes one or two minutes...
venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --windowed --name "SF Meta Exporter" --icon=app_icon.ico main.py || goto failed

echo.
echo Ready: dist\SF Meta Exporter.exe
explorer dist
pause
exit /b 0

:failed
echo.
echo It did not work. The reason is in the lines above. Often the old exe is still open: close it and try again.
pause
exit /b 1
