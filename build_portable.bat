@echo off
setlocal
title LeadDesk - Build Portable EXE
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

if not exist ".venv\Scripts\python.exe" (
    echo [LeadDesk] Jalankan run.bat minimal satu kali dulu untuk menyiapkan .venv.
    pause
    exit /b 1
)

echo [LeadDesk] Memeriksa PyInstaller...
".venv\Scripts\python.exe" -m pip show pyinstaller >nul 2>nul
if errorlevel 1 (
    echo [LeadDesk] Memasang PyInstaller di .venv...
    ".venv\Scripts\python.exe" -m pip install pyinstaller
)

echo [LeadDesk] Membangun paket portable dist\LeadDesk\LeadDesk.exe ...
".venv\Scripts\python.exe" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --name LeadDesk ^
    --specpath build ^
    --paths src ^
    --add-data "src\leaddesk\static;leaddesk\static" ^
    --collect-all playwright ^
    --hidden-import playwright.async_api ^
    --hidden-import uvicorn.logging ^
    --hidden-import uvicorn.loops.auto ^
    --hidden-import uvicorn.protocols.http.auto ^
    --hidden-import uvicorn.protocols.websockets.auto ^
    --hidden-import uvicorn.lifespan.on ^
    --hidden-import sqlmodel ^
    --hidden-import openpyxl ^
    --hidden-import dns.resolver ^
    --hidden-import dns.reversename ^
    leaddesk_entry.py

if errorlevel 1 (
    echo [LeadDesk] Build portable gagal. Periksa pesan error di atas.
    pause
    exit /b 1
)

echo.
echo ====================================================================
echo  Build portable selesai!
echo  Hasil: %~dp0dist\LeadDesk\LeadDesk.exe
echo.
echo  Cara pakai di laptop lain ^(tanpa IDE dan tanpa Python^):
echo  1. ZIP folder "dist\LeadDesk" lalu kirim ke laptop tujuan.
echo  2. Ekstrak folder ZIP tersebut di laptop tujuan.
echo  3. Klik dua kali "LeadDesk.exe" -> browser langsung terbuka!
echo ====================================================================
echo.
pause
