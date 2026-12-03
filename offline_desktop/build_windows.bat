@echo off
setlocal enabledelayedexpansion

echo ============================================================================
echo  Elicius Energy — Offline Windows .EXE Builder
echo ============================================================================

cd /d "%~dp0"

echo.
echo [1/4] Building offline React frontend bundle...
pushd frontend
call npm ci
if errorlevel 1 (
    echo ERROR: npm ci failed. Ensure Node.js 20+ is installed.
    exit /b 1
)
call npm run build
if errorlevel 1 (
    echo ERROR: Frontend build failed.
    exit /b 1
)
popd

if exist "backend\frontend_dist" rmdir /s /q "backend\frontend_dist"
xcopy /e /i /y "frontend\dist" "backend\frontend_dist" >nul

echo.
echo [2/4] Setting up isolated Python build virtual environment...
if not exist ".venv_build" (
    python -m venv .venv_build
    if errorlevel 1 (
        echo ERROR: python -m venv failed. Ensure Python 3.11+ is installed.
        exit /b 1
    )
)
call .venv_build\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements-desktop.txt
if errorlevel 1 (
    echo ERROR: pip install failed.
    exit /b 1
)

echo.
echo [3/4] Running headless smoke check and PyInstaller .exe build...
set PYTHONPATH=%CD%\backend
python desktop_main.py --headless-check
if errorlevel 1 (
    echo ERROR: Headless smoke check failed.
    exit /b 1
)

pyinstaller EliciusEnergyOffline.spec --noconfirm --clean
if errorlevel 1 (
    echo ERROR: PyInstaller failed.
    exit /b 1
)

echo.
echo Portable .exe ready at:
echo   %~dp0dist\EliciusEnergyOffline\EliciusEnergyOffline.exe

echo.
echo [4/4] Checking for Inno Setup Compiler (ISCC.exe) to build Setup installer...
set "ISCC_EXE="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"

if defined ISCC_EXE (
    "%ISCC_EXE%" "installer\EliciusOfflineSetup.iss"
    if errorlevel 1 (
        echo WARNING: Inno Setup compilation failed, but portable .exe succeeded.
    ) else (
        echo Installer ready at:
        echo   %~dp0dist_installer\Elicius_Energy_Offline_Setup.exe
    )
) else (
    echo Inno Setup 6 not found — skipping installer wrapper.
    echo You can zip and distribute dist\EliciusEnergyOffline\ directly, or install Inno Setup 6.
)

echo.
echo BUILD COMPLETE!
endlocal
