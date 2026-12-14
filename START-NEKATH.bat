@echo off
title Nekath Workstation
cd /d "%~dp0"

rem Swiss Ephemeris (pyswisseph) only ships ready-made Windows builds for Python 3.10 and 3.11.
if exist ".venv\installed.ok" (
  fc /b requirements.txt ".venv\requirements.installed.txt" >nul 2>nul && goto run
  echo Updating packages for the new version...
  ".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt || goto updatefailed
  copy /y requirements.txt ".venv\requirements.installed.txt" >nul
  goto run
)

if exist ".venv" (
  echo Removing an incomplete setup from an earlier attempt...
  rmdir /s /q ".venv"
)

set "PY="
py -3.11 -c "import sys" >nul 2>nul && set "PY=py -3.11"
if not defined PY py -3.10 -c "import sys" >nul 2>nul && set "PY=py -3.10"
if not defined PY goto nopython

echo First run: installing packages with %PY%. This takes a few minutes, once.
%PY% -m venv .venv || goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt || goto failed
echo ok> ".venv\installed.ok"
copy /y requirements.txt ".venv\requirements.installed.txt" >nul

:run
start "" cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8765/"
echo.
echo Nekath Workstation is running at http://127.0.0.1:8765/
echo Close this window to stop it.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
pause
exit /b 0

:nopython
echo.
echo Python 3.11 was not found on this PC.
echo Install the latest Python 3.11 "Windows installer (64-bit)" from the page that opens now,
echo then double-click START-NEKATH.bat again. Other Python versions can stay installed.
start "" https://www.python.org/downloads/windows/
pause
exit /b 1

:updatefailed
echo.
echo Package update failed. Send a screenshot of this window for support.
pause
exit /b 1

:failed
echo.
echo Setup failed. Send a screenshot of this window for support.
if exist ".venv" rmdir /s /q ".venv"
pause
exit /b 1
