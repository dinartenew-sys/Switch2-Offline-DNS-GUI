@echo off
setlocal

rem Optional bundled runtime: if a "python-embed" folder sits next to this
rem launcher with its own pythonw.exe (plus Tcl/Tk files copied in - the
rem embeddable package does not include Tkinter by default), it is used
rem automatically and no separate Python install is needed. See README.txt,
rem "Running without installing Python", for exactly what goes in that folder.
rem Arguments are passed on, so "Open_Switch2_GUI.bat --demo" opens demo mode.
if exist "%~dp0python-embed\pythonw.exe" (
    start "" "%~dp0python-embed\pythonw.exe" -B "%~dp0Switch2_Offline_DNS_GUI.pyw" %*
    exit /b
)

where pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe -B "%~dp0Switch2_Offline_DNS_GUI.pyw" %*
    exit /b
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pyw.exe -3 -B "%~dp0Switch2_Offline_DNS_GUI.pyw" %*
    exit /b
)
echo Python 3 with Tkinter is required to open the Switch 2 GUI.
echo See README.txt, "Running without installing Python", for a portable option.
pause
exit /b 1
