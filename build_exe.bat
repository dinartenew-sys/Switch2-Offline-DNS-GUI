@echo off
rem Builds dist\Switch2_Offline_DNS_GUI.exe - a single file that runs without Python installed.
rem Needs Python 3 with PyInstaller and ruff:  python -m pip install pyinstaller ruff
rem Also needs PSScriptAnalyzer:  Install-Module PSScriptAnalyzer -Scope CurrentUser
setlocal
cd /d "%~dp0"
python -m ruff check --select E9,F . || (echo Python lint failed - not building. & exit /b 1)
powershell -NoProfile -ExecutionPolicy Bypass -File tools\lint_ps1.ps1 || (echo PowerShell lint failed - not building. & exit /b 1)
python -m unittest discover -s tests || (echo Tests failed - not building. & exit /b 1)
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --optimize 2 ^
    --name Switch2_Offline_DNS_GUI ^
    --icon "%~dp0app_icon.ico" ^
    --add-data "%~dp0app_icon.ico;." ^
    --workpath build --specpath build --distpath dist ^
    --add-data "%~dp0switch2_adapter.ps1;." ^
    --add-data "%~dp0switch2_firewall.ps1;." ^
    --add-data "%~dp0switch2_lan.ps1;." ^
    --add-data "%~dp0ipc.ps1;." ^
    --add-data "%~dp0README.txt;." ^
    Switch2_Offline_DNS_GUI.pyw
