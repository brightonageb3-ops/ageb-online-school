@echo off
title AGEB ONLINE SCHOOL Website
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
 echo Python was not found. Install it from https://www.python.org/downloads/
 echo During installation, tick Add Python to PATH.
 pause
 exit /b 1
)
py -m pip install -r requirements.txt
if errorlevel 1 (echo Package installation failed. Check internet and try again.& pause & exit /b 1)
echo Keep this window open while using the website.
echo Open http://127.0.0.1:5000 in Chrome or Edge.
py app.py
pause
