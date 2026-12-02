@echo off
setlocal
cd /d "%~dp0"

echo [CatOS Lite] Starting standalone 1,000 U Paper terminal on http://127.0.0.1:8780 ...
if not exist "frontend\cat-os-vite\dist-lite\lite.html" (
    echo [CatOS Lite] dist-lite not found. Building standalone Lite frontend...
    call npm --prefix frontend\cat-os-vite run build:lite
    if errorlevel 1 (
        echo [CatOS Lite] Frontend build failed.
        pause
        exit /b 1
    )
)

start "" http://127.0.0.1:8780
.venv\Scripts\python.exe -m catos_lite serve --host 127.0.0.1 --port 8780
endlocal
