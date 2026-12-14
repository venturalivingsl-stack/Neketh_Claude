@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run START-NEKATH.bat once first. & pause & exit /b 1)
".venv\Scripts\python.exe" -m pytest -v tests
pause
