@echo off
setlocal
cd /d "%~dp0"

set "VIEW=%~1"
if "%VIEW%"=="" set "VIEW=factors"
if "%PORT%"=="" set "PORT=8765"

where uv >nul 2>nul
if errorlevel 1 (
  echo uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/
  pause
  exit /b 1
)

echo ==^> Syncing Python dependencies...
call uv sync --frozen --all-extras
if errorlevel 1 (
  pause
  exit /b 1
)

if not exist "web\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo web\dist is missing and npm is unavailable. Install Node.js 20+ and retry.
    pause
    exit /b 1
  )
  echo ==^> Building the web workbench...
  call npm --prefix web ci
  if errorlevel 1 (
    pause
    exit /b 1
  )
  call npm --prefix web run build
  if errorlevel 1 (
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" "tools\open_workbench.py" --view "%VIEW%" --port "%PORT%"
if errorlevel 1 pause
endlocal
