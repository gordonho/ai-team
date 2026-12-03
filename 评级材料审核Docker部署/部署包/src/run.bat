@echo off
title emr-audit v1.2.0
REM Start the local web service on Windows (ASCII only on purpose)
cd /d "%~dp0"
python app.py
pause
