@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, sqlmodel, httpx" >nul 2>nul
    if errorlevel 1 (
        echo [LeadDesk] Memperbaiki environment Python setelah perpindahan folder...
        rmdir /s /q ".venv"
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [LeadDesk] Menyiapkan virtual environment Python pertama kali...
    where py >nul 2>nul
    if %errorlevel%==0 (
        py -3.13 -m venv .venv 2>nul || py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if not exist ".venv\Scripts\python.exe" (
        echo [LeadDesk] Gagal membuat .venv. Pastikan Python 3.11+ sudah terpasang.
        pause
        exit /b 1
    )
    echo [LeadDesk] Memasang dependensi proyek...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e ".[dev]"
)

echo [LeadDesk] Menjalankan server lokal di http://127.0.0.1:8000 ...
echo [LeadDesk] Browser akan terbuka otomatis. Tutup jendela ini atau tekan Ctrl+C untuk berhenti.
".venv\Scripts\python.exe" -m leaddesk %*
pause
