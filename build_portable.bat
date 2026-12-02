@echo off
setlocal
title LeadDesk - Build Paket Portable Siap Kirim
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

echo [LeadDesk] Menyalin panduan pengguna awam dan pembuat shortcut Desktop...
copy /y "packaging\BACA_DULU_CARA_PAKAI.txt" "dist\LeadDesk\BACA_DULU_CARA_PAKAI.txt" >nul
copy /y "packaging\Buat_Shortcut_Desktop.bat" "dist\LeadDesk\Buat_Shortcut_Desktop.bat" >nul

echo [LeadDesk] Mengemas folder menjadi 1 file ZIP siap kirim...
if exist "dist\LeadDesk-Portable-Windows.zip" del /f /q "dist\LeadDesk-Portable-Windows.zip"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path 'dist\LeadDesk' -DestinationPath 'dist\LeadDesk-Portable-Windows.zip' -Force"

if errorlevel 1 (
    echo [LeadDesk] Peringatan: ZIP otomatis gagal dibuat, tapi folder dist\LeadDesk tetap siap dipakai.
) else (
    echo [LeadDesk] File ZIP siap kirim dibuat di: dist\LeadDesk-Portable-Windows.zip
)

echo.
echo ====================================================================
echo  PAKET PORTABLE SIAP DIBAGIKAN!
echo  File siap kirim : %~dp0dist\LeadDesk-Portable-Windows.zip
echo  Folder uji lokal: %~dp0dist\LeadDesk\LeadDesk.exe
echo.
echo  Cara membagikan ke laptop orang awam ^(tanpa IDE dan tanpa Python^):
echo  1. Kirim file "LeadDesk-Portable-Windows.zip" via Google Drive,
echo     Telegram, WhatsApp ^(Dokumen^), flashdisk, atau GitHub Releases.
echo  2. Di laptop penerima: klik kanan ZIP -> pilih "Extract All...".
echo  3. Buka folder "LeadDesk" hasil ekstrak -> klik dua kali "LeadDesk.exe".
echo  4. ^(Opsional^) Klik "Buat_Shortcut_Desktop.bat" agar muncul di Desktop.
echo ====================================================================
echo.
pause
