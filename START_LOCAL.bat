@echo off
cd /d "%~dp0"
echo AGEB ONLINE SCHOOL - Local setup
echo Make sure you backed up the original database first.
if not exist .venv\Scripts\python.exe (
  py -m venv .venv
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m flask --app app create-admin
if errorlevel 1 goto failed
echo Open http://127.0.0.1:5000
.venv\Scripts\python.exe -m flask --app app run
pause
exit /b 0
:failed
echo Setup could not complete. Copy the error message for assistance.
pause
exit /b 1
