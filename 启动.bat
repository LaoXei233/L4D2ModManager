@echo off
cd /d "%~dp0"
if exist "dist\L4D2ModManager.exe" (
    start "" "dist\L4D2ModManager.exe"
) else (
    start "" pyw -3 "%~dp0l4d2_manager.py"
)
