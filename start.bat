@echo off
rem Start the backend and the frontend in the background. This window can be closed afterwards.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\app.ps1" start %*
if errorlevel 1 pause
