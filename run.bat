@echo off
setlocal enabledelayedexpansion
title LeadDesk - Server Lokal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

:: Cegah kesalahan umum: user mengklik run.bat langsung dari dalam file ZIP tanpa Extract All
if not exist "src\leaddesk\main.py" (
    echo.
    echo ====================================================================
    echo  [LeadDesk] Folder belum diekstrak dari file ZIP!
    echo.
    echo  Cara yang benar:
    echo  1. Tutup jendela ini.
    echo  2. Klik kanan file .zip LeadDesk, lalu pilih "Extract All...".
    echo  3. Buka folder hasil ekstrak tersebut, lalu klik dua kali "run.bat".
    echo ====================================================================
    echo.
    pause
    exit /b 1
)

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
    set "PY_EXE="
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
                set "PY_EXE=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
            ) else if exist "%ProgramFiles%\Python313\python.exe" (
                set "PY_EXE=%ProgramFiles%\Python313\python.exe"
            )
        )
    )

    if not defined PY_CMD if not defined PY_EXE (
        echo.
        echo [LeadDesk] Gagal menemukan Python 3.11+ secara otomatis.
        echo Silakan unduh dan pasang Python dari: https://www.python.org/downloads/
        echo Saat instalasi, centang opsi "Add python.exe to PATH", lalu klik dua kali run.bat lagi.
        echo.
        pause
        exit /b 1
    )

    echo [LeadDesk] Membuat virtual environment lokal ^(.venv^)...
    if defined PY_EXE (
        "%PY_EXE%" -m venv .venv
    ) else (
        !PY_CMD! -m venv .venv
    )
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
