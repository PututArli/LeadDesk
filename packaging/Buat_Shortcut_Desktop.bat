@echo off
setlocal
cd /d "%~dp0"

if not exist "%~dp0LeadDesk.exe" (
    echo.
    echo [LeadDesk] LeadDesk.exe tidak ditemukan di folder ini.
    echo Pastikan file ZIP sudah diekstrak dulu dengan "Extract All...",
    echo lalu jalankan Buat_Shortcut_Desktop.bat dari folder hasil ekstrak.
    echo.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desk 'LeadDesk.lnk')); $lnk.TargetPath = '%~dp0LeadDesk.exe'; $lnk.WorkingDirectory = '%~dp0'; $lnk.Description = 'LeadDesk - Riset Mendalam dan Data Lokal'; $lnk.Save()"

if errorlevel 1 (
    echo [LeadDesk] Gagal membuat shortcut di Desktop.
    pause
    exit /b 1
)

echo.
echo [LeadDesk] Berhasil! Ikon "LeadDesk" sudah dibuat di Desktop kamu.
echo Selanjutnya cukup klik dua kali ikon LeadDesk di Desktop untuk membuka aplikasi.
echo.
pause
