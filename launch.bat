@echo off
py "%~dp0app.py" %*
if errorlevel 1 pause
