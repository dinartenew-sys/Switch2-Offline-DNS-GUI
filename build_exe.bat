@echo off
rem Builds dist\Switch2_Offline_Toolkit_v<version>.exe - a single file that runs without Python
rem installed. The version comes from APP_VERSION in switch2_build.py.
rem "build_exe.bat onedir" builds dist\Switch2_Offline_Toolkit_v<version>\ instead: a folder with
rem the exe and its files already unpacked, which starts faster because nothing is extracted at launch.
rem Needs the tools in requirements-build.txt:  python -m pip install -r requirements-build.txt
rem Also needs PSScriptAnalyzer:  Install-Module PSScriptAnalyzer -RequiredVersion 1.25.0 -Scope CurrentUser
setlocal
cd /d "%~dp0"
set "NAME="
for /f "delims=" %%n in ('python -c "from switch2_build import EXE_NAME; print(EXE_NAME)"') do set "NAME=%%n"
if not defined NAME (echo Could not read the app version from switch2_build.py - not building. & exit /b 1)
set "MODE=onefile"
set "EXE=dist\%NAME%.exe"
if /i "%~1"=="onedir" (
    set "MODE=onedir"
    set "EXE=dist\%NAME%\%NAME%.exe"
) else if not "%~1"=="" (
    echo Unknown option "%~1". Use build_exe.bat for one file, or build_exe.bat onedir for a folder.
    exit /b 1
)
rem A running copy of the app locks the exe, so PyInstaller could not replace it and the
rem old build would stay in dist. Opening it for append (without writing) fails while it
rem is locked, so stop here before anything is built or stamped.
if exist "%EXE%" (
    2>nul (>>"%EXE%" (call )) || (
        echo The app is open, so Windows has %EXE% locked.
        echo Close the app completely, then run build_exe.bat again. Nothing was built.
        exit /b 1
    )
)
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
rem The manifest lets the exe detect a missing or mismatched helper at start-up.
python switch2_resources.py build\resources.json || (echo A required file is missing - not building. & exit /b 1)
echo Build %BUILD_COMMIT%%BUILD_DIRTY% (%BUILD_DATE%)
rem The app never uses TLS or these compressors, so OpenSSL (7 MB of DLLs) and the
rem bz2, lzma and zstd modules stay out: less to unpack at every one-file launch.
rem hashlib falls back to Python's own SHA-256 when _hashlib is absent.
python -m PyInstaller --noconfirm --clean --%MODE% --windowed ^
    --optimize 2 ^
    --exclude-module _ssl --exclude-module ssl --exclude-module _hashlib ^
    --exclude-module _bz2 --exclude-module bz2 --exclude-module _lzma --exclude-module lzma ^
    --exclude-module _zstd --exclude-module compression.zstd ^
    --name %NAME% ^
    --icon "%~dp0app_icon.ico" ^
    --add-data "%~dp0app_icon.ico;." ^
    --add-data "%~dp0build\build_id.txt;." ^
    --add-data "%~dp0build\resources.json;." ^
    --workpath build --specpath build --distpath dist ^
    --add-data "%~dp0switch2_adapter.ps1;." ^
    --add-data "%~dp0switch2_firewall.ps1;." ^
    --add-data "%~dp0switch2_lan.ps1;." ^
    --add-data "%~dp0README.txt;." ^
    Switch2_Offline_DNS_GUI.pyw || (
        echo PyInstaller failed, so %EXE% was NOT updated.
        exit /b 1
    )
rem Smoke-test the new exe itself: it checks its bundled files and Tk, writes the result
rem and exits, without elevation, a window or any network change.
if exist build\smoke.json del build\smoke.json
start "" /wait "%EXE%" --smoke-test "%~dp0build\smoke.json"
python tools\check_smoke.py build\smoke.json || (echo The built exe failed its smoke test. See build\smoke.json. & exit /b 1)
echo Built %EXE% - build %BUILD_COMMIT%%BUILD_DIRTY% (%BUILD_DATE%).
