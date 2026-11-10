@echo off
rem Builds dist\Switch2_Offline_DNS_GUI.exe - a single file that runs without Python installed.
rem Needs Python 3 with PyInstaller and ruff:  python -m pip install pyinstaller ruff
rem Also needs PSScriptAnalyzer:  Install-Module PSScriptAnalyzer -Scope CurrentUser
setlocal
cd /d "%~dp0"
python -m ruff check --select E9,F . || (echo Python lint failed - not building. & exit /b 1)
powershell -NoProfile -ExecutionPolicy Bypass -File tools\lint_ps1.ps1 || (echo PowerShell lint failed - not building. & exit /b 1)
python -m unittest discover -s tests || (echo Tests failed - not building. & exit /b 1)
rem Stamp the build with its commit and date; a + after the commit means uncommitted
rem changes went in. The stamp lives in build\ rather than next to the sources so that
rem a copy run from source keeps saying "dev" instead of repeating the last exe's stamp.
set "BUILD_COMMIT=unknown"
set "BUILD_DIRTY="
for /f "delims=" %%i in ('git rev-parse --short HEAD 2^>nul') do set "BUILD_COMMIT=%%i"
for /f "delims=" %%i in ('git status --porcelain 2^>nul') do set "BUILD_DIRTY=+"
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "BUILD_DATE=%%i"
if not exist build mkdir build
>build\build_id.txt echo %BUILD_COMMIT%%BUILD_DIRTY% (%BUILD_DATE%)
echo Build %BUILD_COMMIT%%BUILD_DIRTY% (%BUILD_DATE%)
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --optimize 2 ^
    --name Switch2_Offline_DNS_GUI ^
    --icon "%~dp0app_icon.ico" ^
    --add-data "%~dp0app_icon.ico;." ^
    --add-data "%~dp0build\build_id.txt;." ^
    --workpath build --specpath build --distpath dist ^
    --add-data "%~dp0switch2_adapter.ps1;." ^
    --add-data "%~dp0switch2_firewall.ps1;." ^
    --add-data "%~dp0switch2_lan.ps1;." ^
    --add-data "%~dp0ipc.ps1;." ^
    --add-data "%~dp0README.txt;." ^
    Switch2_Offline_DNS_GUI.pyw
