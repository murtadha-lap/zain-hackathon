@echo off
rem Stop the backend and the frontend that start.bat started.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\app.ps1" stop
if errorlevel 1 pause
