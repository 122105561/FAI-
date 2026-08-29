@echo off
cd /d "%~dp0"

set "LOG=build_windows.log"
if exist "%LOG%" del "%LOG%"

echo ============================================
echo  FAI Inspection Tool - Windows Build
echo ============================================
echo.

echo [1/5] Checking Python...
where python >nul 2>nul
if errorlevel 1 (
  echo ERROR: Python not found.
  echo Please install Python 3.9-3.12 from https://www.python.org/downloads/
  echo and check "Add Python to PATH" during installation.
  echo Python not found >> "%LOG%"
  pause
  exit /b 1
)
python --version >nul 2>&1
if errorlevel 1 (
  echo ERROR: Python is not working (probably only a Microsoft Store shortcut).
  echo Please install Python 3.9-3.12 from https://www.python.org/downloads/
  echo and check "Add Python to PATH" during installation.
  echo Python not usable >> "%LOG%"
  pause
  exit /b 1
)

echo [2/5] Preparing virtual environment .venv-win ...
if not exist .venv-win (
  python -m venv .venv-win >> "%LOG%" 2>&1
  if errorlevel 1 (
    echo ERROR: Failed to create virtual environment.
    echo See the last lines of build_windows.log
    pause
    exit /b 1
  )
)
call .venv-win\Scripts\activate.bat

echo [3/5] Installing dependencies (first time takes several minutes)...
python -m pip install --upgrade pip >> "%LOG%" 2>&1
pip install -r requirements_win.txt >> "%LOG%" 2>&1
if errorlevel 1 (
  echo ERROR: Failed to install dependencies.
  echo See the last lines of build_windows.log
  pause
  exit /b 1
)

echo [4/5] Building with PyInstaller (takes a few minutes)...
pyinstaller --noconfirm fai_tool.spec >> "%LOG%" 2>&1
if errorlevel 1 (
  echo ERROR: Build failed.
  echo See the last lines of build_windows.log
  pause
  exit /b 1
)

echo [5/5] Checking the result...
dir /b /s "dist\*.exe" >nul 2>&1
if not errorlevel 1 (
  echo.
  echo BUILD SUCCESS!
  echo The exe is inside the "dist" folder.
  echo Copy the whole dist folder to other computers to use it.
  explorer "dist"
) else (
  echo Build finished but no exe was found.
  echo See the last lines of build_windows.log
)
echo.
echo Log saved to build_windows.log
pause
