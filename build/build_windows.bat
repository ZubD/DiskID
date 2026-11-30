@echo off
rem ============================================================================
rem  DiskID build script for Windows 10/11 (x64)
rem  Result:  dist\DiskID.exe   (or folder dist\DiskID\ when run as: build_windows.bat onedir)
rem  Needs:   Python 3.8+ from python.org with "tcl/tk and IDLE" and
rem           "Add python.exe to PATH" enabled in the installer.
rem  NOTE:    keep this file ASCII-only with CRLF line endings (cmd.exe requirement).
rem ============================================================================
setlocal
cd /d "%~dp0.."

set "MODE=--onefile"
if /i "%~1"=="onedir" set "MODE=--onedir"

rem --- find Python: "python" from PATH, otherwise the "py" launcher ---
set "PYBASE=python"
python -c "import sys" >nul 2>nul
if errorlevel 1 set "PYBASE=py -3"

%PYBASE% -c "import sys; assert sys.version_info >= (3, 8)" >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python 3.8 or newer was not found.
    echo        Install Python from https://www.python.org/downloads/
    echo        and tick "Add python.exe to PATH" in the installer.
    exit /b 1
)
%PYBASE% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo ERROR: this Python has no Tcl/Tk support.
    echo        Run the Python installer again, choose "Modify"
    echo        and enable "tcl/tk and IDLE".
    exit /b 1
)

rem --- separate virtual environment for PyInstaller ---
if not exist "build\.venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment build\.venv ...
    %PYBASE% -m venv build\.venv
    if errorlevel 1 exit /b 1
) else (
    echo [1/3] Using existing virtual environment build\.venv
)
set "PY=build\.venv\Scripts\python.exe"

echo [2/3] Installing PyInstaller ...
"%PY%" -m pip install --disable-pip-version-check -q -r requirements-build.txt
if errorlevel 1 (
    echo ERROR: pip could not install PyInstaller. Check the internet connection.
    exit /b 1
)

echo [3/3] Building DiskID (%MODE%) ...
"%PY%" -m PyInstaller --noconfirm --clean %MODE% --windowed --workpath build\.work --name DiskID --icon assets\icon.ico --version-file build\version_info.txt diskid_app.py
if errorlevel 1 (
    echo ERROR: PyInstaller failed, see the messages above.
    exit /b 1
)

echo.
if /i "%MODE%"=="--onedir" (
    echo DONE: dist\DiskID\DiskID.exe  - copy the whole dist\DiskID folder.
) else (
    echo DONE: dist\DiskID.exe
)
echo Quick check:  dist\DiskID.exe --diag test.txt
endlocal
exit /b 0
