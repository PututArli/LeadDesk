@echo off
setlocal
cd /d "%~dp0"

set "TARGET=%~dp0run.bat"
set "WORKDIR=%~dp0"
if exist "%~dp0dist\LeadDesk\LeadDesk.exe" (
    set "TARGET=%~dp0dist\LeadDesk\LeadDesk.exe"
    set "WORKDIR=%~dp0dist\LeadDesk"
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $lnk = $ws.CreateShortcut((Join-Path $desk 'LeadDesk.lnk')); $lnk.TargetPath = '%TARGET%'; $lnk.WorkingDirectory = '%WORKDIR%'; $lnk.Description = 'LeadDesk - Riset Mendalam dan Data Lokal'; $lnk.Save()"

if errorlevel 1 (
    echo [LeadDesk] Gagal membuat shortcut Desktop.
    pause
    exit /b 1
)

echo [LeadDesk] Shortcut "LeadDesk" berhasil dibuat di Desktop!
echo Sekarang kamu bisa membuka LeadDesk langsung dari Desktop tanpa IDE.
pause
