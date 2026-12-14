@echo off
rem Builds the client book (data pages + chapters) in one step.
rem Usage:  MAKE-BOOK.bat clients\1981-11-05_kavinda.json
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage: MAKE-BOOK.bat clients\your-client.json
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Run START-NEKATH.bat once first, so the program is installed.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m app.book %*
echo.
pause
