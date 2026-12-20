@echo off
rem BuddySpeak launcher - double click to open the control panel.
setlocal
cd /d "%~dp0"

set "PY="
if exist "%~dp0.venv\Scripts\pythonw.exe" set "PY=%~dp0.venv\Scripts\pythonw.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\pythonw.exe" set "PY=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python313\pythonw.exe" set "PY=%LocalAppData%\Programs\Python\Python313\pythonw.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python311\pythonw.exe" set "PY=%LocalAppData%\Programs\Python\Python311\pythonw.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python310\pythonw.exe" set "PY=%LocalAppData%\Programs\Python\Python310\pythonw.exe"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python314\pythonw.exe" set "PY=%LocalAppData%\Programs\Python\Python314\pythonw.exe"
if not defined PY (
    for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PY set "PY=%%i"
)
if not defined PY (
    echo Python not found. Install Python 3.10+ first: https://www.python.org/downloads/
    pause
    exit /b 1
)

start "" "%PY%" "%~dp0panel_server.py" %*
exit /b 0
