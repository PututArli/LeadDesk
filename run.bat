@echo off
setlocal enabledelayedexpansion
title LeadDesk - Server Lokal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

:: If a prebuilt portable executable already exists next to this folder, offer/use .venv seamlessly.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, sqlmodel, httpx, openpyxl, bs4, dns" >nul 2>nul
    if errorlevel 1 (
        echo [LeadDesk] Environment .venv perlu diperbaiki untuk perangkat ini...
        rmdir /s /q ".venv"
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [LeadDesk] Menyiapkan environment Python pertama kali ^(tidak butuh IDE^)...
    set "PY_CMD="
    for %%P in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do (
        if not defined PY_CMD (
            %%~P -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
            if !errorlevel!==0 set "PY_CMD=%%~P"
        )
    )

    if not defined PY_CMD (
        echo [LeadDesk] Python 3.11+ belum terpasang di laptop ini.
        where winget >nul 2>nul
        if !errorlevel!==0 (
            echo [LeadDesk] Memasang Python 3.13 otomatis lewat winget...
            winget install --id Python.Python.3.13 -e --source winget --accept-package-agreements --accept-source-agreements
            if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
                set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python313\python.exe""
            )
        )
    )

    if not defined PY_CMD (
        echo.
        echo [LeadDesk] Gagal menemukan Python 3.11+ secara otomatis.
        echo Silakan unduh dan pasang Python dari: https://www.python.org/downloads/
        echo Saat instalasi, centang opsi "Add python.exe to PATH", lalu klik dua kali run.bat lagi.
        echo.
        pause
        exit /b 1
    )

    echo [LeadDesk] Membuat virtual environment lokal ^(.venv^)...
    !PY_CMD! -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo [LeadDesk] Gagal membuat .venv. Coba jalankan ulang setelah restart terminal.
        pause
        exit /b 1
    )

    echo [LeadDesk] Memasang paket LeadDesk ^(hanya sekali di perangkat baru^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
    if errorlevel 1 (
        echo [LeadDesk] Gagal memasang paket. Periksa koneksi internet lalu coba lagi.
        pause
        exit /b 1
    )
)

echo.
echo ====================================================================
echo  LeadDesk aktif di browser lokal.
echo  Biarkan jendela ini terbuka selama memakai aplikasi.
echo  Tekan Ctrl+C atau tutup jendela ini untuk mematikan server.
echo ====================================================================
echo.
".venv\Scripts\python.exe" -m leaddesk %*
pause
