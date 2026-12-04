@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found at .venv\Scripts\python.exe
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [ERROR] ffmpeg was not found on PATH.
    pause
    exit /b 1
)

where ffprobe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] ffprobe was not found on PATH.
    pause
    exit /b 1
)

if not exist "models\small\model.bin" (
    echo [ERROR] Local Faster-Whisper Small model not found in models\small\
    echo Download it first: .venv\Scripts\python.exe scripts\setup_model.py
    pause
    exit /b 1
)

if not "%~1"=="" (
    set "AUDIXA_ALLOWED_ORIGINS=%~1"
)

if "%AUDIXA_ALLOWED_ORIGINS%"=="" (
    echo [WARN] AUDIXA_ALLOWED_ORIGINS is not set. Defaulting to http://127.0.0.1:5000,http://localhost:5000
    echo        Pass your Vercel HTTPS origin as an argument, e.g.:
    echo        run_online.bat https://your-project.vercel.app
    set "AUDIXA_ALLOWED_ORIGINS=http://127.0.0.1:5000,http://localhost:5000"
)

set "AUDIXA_ENV=production"
set "AUDIXA_TRUST_PROXY=1"
set "AUDIXA_HOST=127.0.0.1"
set "AUDIXA_PORT=5001"
set "AUDIXA_DATA_DIR=%cd%\demo_data"
set "DATABASE_PATH=%cd%\demo_data\audixa_demo.db"
set "AUDIXA_UPLOAD_DIR=%cd%\demo_data\uploads"
set "AUDIXA_MEDIA_DIR=%cd%\demo_data\processed"
set "AUDIXA_CACHE_DIR=%cd%\demo_data\cache"
set "AUDIXA_MODEL_DIR=%cd%\models\small"
set "AUDIXA_ALLOW_LEGACY_LOCAL=0"
set "AUDIXA_AUTO_DOWNLOAD_MODEL=0"
set "AUDIXA_RETENTION_HOURS=24"
set "AUDIXA_MAX_FILE_BYTES=83886080"
set "AUDIXA_MAX_STORAGE_BYTES=2147483648"

echo Starting Audixa Online Demo Backend (Waitress) on http://127.0.0.1:5001
echo Allowed Origins: %AUDIXA_ALLOWED_ORIGINS%
echo Demo Data Dir:   %AUDIXA_DATA_DIR%
echo.
".venv\Scripts\python.exe" demo_server.py
if errorlevel 1 (
    echo [ERROR] Audixa demo server exited with an error.
    pause
    exit /b 1
)
