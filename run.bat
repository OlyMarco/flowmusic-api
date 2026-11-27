@echo off
REM Start the FlowMusic API on Windows (development).
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment...
    python -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -q -e . || goto :error
)

if not exist ".env" (
    echo [info] .env not found, copying .env.example
    copy /y .env.example .env >nul
    echo [warn] Edit .env and set FLOWMUSIC_API_KEY before exposing this service.
)

echo Starting FlowMusic API on http://127.0.0.1:8000 ... dashboard at /
".venv\Scripts\python.exe" -m flowmusic_api %*
goto :eof

:error
echo Failed to start. Check the messages above.
exit /b 1
