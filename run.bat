@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found at .venv\Scripts\python.exe
    echo Create it first: python -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [ERROR] ffmpeg was not found on PATH.
    echo Install FFmpeg, add its bin folder to PATH, and reopen your terminal.
    pause
    exit /b 1
)

where ffprobe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] ffprobe was not found on PATH.
    echo Install FFmpeg (with ffprobe^), add its bin folder to PATH, and reopen your terminal.
    pause
    exit /b 1
)

if not exist "models\small\model.bin" (
    echo [ERROR] Local Faster-Whisper Small model not found in models\small\
    echo Download it while connected to the internet:
    echo   .venv\Scripts\python.exe scripts\setup_model.py
    pause
    exit /b 1
)

echo Starting Audixa at http://127.0.0.1:5000
".venv\Scripts\python.exe" app.py
if errorlevel 1 (
    echo [ERROR] Audixa exited with an error.
    pause
    exit /b 1
)
